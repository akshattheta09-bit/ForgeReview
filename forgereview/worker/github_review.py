"""Shared GitHub pull request acquisition for the dashboard and webhook."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from urllib.parse import quote

import httpx

from forgereview.git.diff_parser import parse_diff_detailed
from forgereview.git.github_client import (
    DEFAULT_GITHUB_API_URL,
    GITHUB_API_VERSION,
    GitHubAppClient,
)
from forgereview.worker.pipeline import PipelineResult, run_review_pipeline
from forgereview.worker.sources import stage_source


class ReviewInputError(ValueError):
    """The requested PR could not be reviewed as a consistent snapshot."""


class StaleReview(ReviewInputError):
    """The PR moved to a newer revision before the review finished."""


def github_headers(token: str | None) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": GITHUB_API_VERSION}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def is_rate_limited(response: httpx.Response) -> bool:
    return response.status_code == 429 or (
        response.status_code == 403
        and (
            response.headers.get("x-ratelimit-remaining") == "0"
            or "retry-after" in response.headers
            or "rate limit" in response.text.lower()
        )
    )


def rate_limit_message(response: httpx.Response) -> str:
    try:
        seconds = int(response.headers.get("retry-after", "0"))
        if not seconds:
            seconds = int(response.headers["x-ratelimit-reset"]) - int(time())
    except (KeyError, ValueError):
        seconds = 0
    retry = (
        f" Try again in about {(seconds + 59) // 60} min." if seconds > 0 else " Try again later."
    )
    return "GitHub’s API request limit was reached." + retry


def _public_head(repo: str, number: int) -> str:
    ref = f"refs/pull/{number}/head"
    result = subprocess.run(
        [
            "git",
            "-c",
            "credential.helper=",
            "ls-remote",
            "--exit-code",
            f"https://github.com/{repo}.git",
            ref,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=4,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    sha, found_ref = result.stdout.strip().split("\t", 1)
    if found_ref != ref or not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ReviewInputError("Could not resolve the public PR commit.")
    return sha


def get_github_head(repo: str, number: int, token: str | None) -> str:
    response = httpx.get(
        f"{DEFAULT_GITHUB_API_URL}/repos/{repo}/pulls/{number}",
        headers=github_headers(token),
        timeout=5,
    )
    if not token and is_rate_limited(response):
        try:
            return _public_head(repo, number)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise ReviewInputError("Could not check the public PR commit.") from exc
    response.raise_for_status()
    return response.json()["head"]["sha"]


async def review_github_pr(
    repo: str,
    number: int,
    *,
    token: str | None = None,
    expected_sha: str | None = None,
    publisher: GitHubAppClient | None = None,
    max_comments: int = 25,
    progress: Callable[[str], None] | None = None,
) -> PipelineResult:
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo) or number < 1:
        raise ReviewInputError("Enter a valid GitHub pull request URL.")
    if repo.split("/")[1] in {".", ".."}:
        raise ReviewInputError("Enter a valid GitHub repository name.")

    update = progress or (lambda _: None)
    base = publisher.base_url if publisher else DEFAULT_GITHUB_API_URL
    repo_url = f"{base}/repos/{repo}"
    pr_url = f"{repo_url}/pulls/{number}"
    async with httpx.AsyncClient(headers=github_headers(token), timeout=8) as client:

        async def get(url: str, **kwargs) -> httpx.Response:
            response = await client.get(url, **kwargs)
            response.raise_for_status()
            return response

        async def revision() -> tuple[str, str, int]:
            data = (await get(pr_url)).json()
            return data["head"]["sha"], data["base"]["sha"], data["changed_files"]

        update("Fetching pull request and diff")
        try:
            sha, base_sha, changed_count = await revision()
        except httpx.HTTPStatusError as exc:
            if token or publisher or expected_sha or not is_rate_limited(exc.response):
                raise
            update("GitHub API rate limit reached. Trying the public diff.")
            try:
                return await _review_public_pr(repo, number, max_comments, progress)
            except StaleReview:
                raise
            except (httpx.HTTPError, OSError, subprocess.SubprocessError, ValueError) as err:
                raise ReviewInputError(
                    rate_limit_message(exc.response)
                    + " GitHub’s public diff was also unavailable. You can retry with a token or run the offline example."
                ) from err
        if expected_sha and expected_sha != sha:
            raise StaleReview("A newer commit already exists on this pull request.")

        patch = (await get(pr_url, headers={"Accept": "application/vnd.github.diff"})).text
        diffs = parse_diff_detailed(patch)
        if changed_count > 3000:
            raise ReviewInputError("GitHub cannot provide the full changed-file list for this PR.")

        with TemporaryDirectory(prefix="forgereview-") as workspace:
            root = Path(workspace)
            seen = set()
            if changed_count:
                for page in range(1, (changed_count + 99) // 100 + 1):
                    files = (
                        await get(f"{pr_url}/files", params={"per_page": 100, "page": page})
                    ).json()
                    for item in files:
                        name = item["filename"]
                        seen.add(name)
                        if (
                            not name.endswith(".py")
                            or item["status"] == "removed"
                            or not item["additions"]
                        ):
                            continue
                        if name not in diffs or len(diffs[name].changed_lines) != item["additions"]:
                            raise ReviewInputError(
                                f"GitHub did not provide an analyzable diff for {name}."
                            )
                        blob = item["sha"]
                        if not re.fullmatch(r"[a-fA-F0-9]{40,64}", blob):
                            raise ReviewInputError(
                                f"GitHub did not provide a valid blob for {name}."
                            )
                        update(f"Loading {name}")
                        source = await get(
                            f"{repo_url}/git/blobs/{blob}",
                            headers={"Accept": "application/vnd.github.raw+json"},
                        )
                        try:
                            content = source.content.decode("utf-8-sig")
                        except UnicodeDecodeError as exc:
                            raise ReviewInputError(f"{name} is not UTF-8 encoded.") from exc
                        stage_source(root, name, content)

            if await revision() != (sha, base_sha, changed_count):
                raise StaleReview(
                    "The pull request changed while files were loading. Run the review again."
                )
            if len(seen) != changed_count:
                raise ReviewInputError("GitHub returned an incomplete changed-file list.")

            # Keep the API event loop responsive. Streamlit progress callbacks run on its script thread.
            options = {
                "repo_path": root,
                "patch_text": patch,
                "commit_sha": sha,
                "max_comments": max_comments,
                "progress": progress,
            }
            if progress is None:
                result = await asyncio.to_thread(_run_pipeline, options)
            else:
                result = await run_review_pipeline(**options)

        if publisher:
            if await revision() != (sha, base_sha, changed_count):
                raise StaleReview("The pull request changed before the review could be published.")
            result.github_response = await publisher.post_pull_request_review(
                repo,
                number,
                sha,
                result.findings,
                result.summary_markdown,
                token=token,
            )
        return result


def _run_pipeline(options: dict) -> PipelineResult:
    return asyncio.run(run_review_pipeline(**options))


async def _review_public_pr(
    repo: str, number: int, max_comments: int, progress: Callable[[str], None] | None
) -> PipelineResult:
    """Preview a public PR through GitHub's diff, Git, and raw file endpoints."""
    sha = await asyncio.to_thread(_public_head, repo, number)
    async with httpx.AsyncClient(timeout=6, follow_redirects=True) as client:
        diff = await client.get(f"https://github.com/{repo}/pull/{number}.diff")
        diff.raise_for_status()
        if not diff.text.startswith("diff --git "):
            raise ReviewInputError("GitHub did not return a public diff.")
        with TemporaryDirectory(prefix="forgereview-public-") as workspace:
            for name, change in parse_diff_detailed(diff.text).items():
                if not name.endswith(".py") or change.is_deleted or not change.changed_lines:
                    continue
                if progress:
                    progress(f"Loading {name}")
                source = await client.get(
                    f"https://raw.githubusercontent.com/{repo}/{sha}/{quote(name)}"
                )
                source.raise_for_status()
                stage_source(Path(workspace), name, source.content.decode("utf-8-sig"))
            if await asyncio.to_thread(_public_head, repo, number) != sha:
                raise StaleReview("The PR changed while files were loading. Run the review again.")

            options = {
                "repo_path": workspace,
                "patch_text": diff.text,
                "commit_sha": sha,
                "max_comments": max_comments,
                "progress": progress,
            }
            if progress is None:
                return await asyncio.to_thread(_run_pipeline, options)
            return await run_review_pipeline(**options)
