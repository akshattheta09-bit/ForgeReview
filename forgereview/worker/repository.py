"""Review the default branch of a public GitHub repository without the REST API."""

from __future__ import annotations

import asyncio
import gzip
import re
import tarfile
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from forgereview.worker.github_review import ReviewInputError
from forgereview.worker.pipeline import PipelineResult, run_review_pipeline
from forgereview.worker.sources import stage_source

ARCHIVE_LIMIT = 20 * 1024 * 1024
EXTRACT_LIMIT = 80 * 1024 * 1024
PYTHON_LIMIT = 2 * 1024 * 1024
FILE_LIMIT = 150


class BoundedArchive:
    def __init__(self, source: gzip.GzipFile) -> None:
        self.source = source
        self.remaining = EXTRACT_LIMIT

    def read(self, size: int) -> bytes:
        chunk = self.source.read(min(size, self.remaining + 1))
        self.remaining -= len(chunk)
        if self.remaining < 0:
            raise ReviewInputError(
                "This repository is too large for a dashboard scan. Review a PR instead."
            )
        return chunk


async def review_public_repository(
    repo: str, max_comments: int, progress: Callable[[str], None]
) -> PipelineResult:
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo) or repo.split("/")[1] in {
        ".",
        "..",
    }:
        raise ReviewInputError("Enter a GitHub repository URL.")

    with TemporaryDirectory(prefix="forgereview-repository-") as workspace:
        root = Path(workspace) / "source"
        archive = Path(workspace) / "source.tar.gz"
        progress("Downloading the public repository")
        async with (
            asyncio.timeout(12),
            httpx.AsyncClient(timeout=6) as client,
            client.stream("GET", f"https://codeload.github.com/{repo}/tar.gz/HEAD") as response,
        ):
            response.raise_for_status()
            size = 0
            with archive.open("wb") as output:
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > ARCHIVE_LIMIT:
                        raise ReviewInputError(
                            "This repository is too large for a dashboard scan. Review a PR instead."
                        )
                    output.write(chunk)
        progress("Preparing Python files")

        patch: list[str] = []
        files = total_bytes = 0
        try:
            with (
                gzip.open(archive, "rb") as stream,
                tarfile.open(fileobj=BoundedArchive(stream), mode="r|") as source,
            ):
                for member in source:
                    if not member.isfile() or not member.name.endswith(".py"):
                        continue
                    _, separator, name = member.name.partition("/")
                    if not separator or not name:
                        continue
                    files += 1
                    total_bytes += member.size
                    if files > FILE_LIMIT or total_bytes > PYTHON_LIMIT:
                        raise ReviewInputError(
                            "This repository has too much Python code for a dashboard scan. Review a PR instead."
                        )
                    file = source.extractfile(member)
                    if file is None:
                        continue
                    with file:
                        content = file.read().decode("utf-8-sig")
                    lines = content.split("\n")
                    if lines[-1] == "":
                        lines.pop()
                    if not lines:
                        continue
                    stage_source(root, name, content)
                    patch.extend(
                        (
                            f"diff --git a/{name} b/{name}",
                            "--- /dev/null",
                            f"+++ b/{name}",
                            f"@@ -0,0 +1,{len(lines)} @@",
                            *(f"+{line}" for line in lines),
                        )
                    )
        except (tarfile.TarError, UnicodeDecodeError, EOFError, gzip.BadGzipFile) as exc:
            raise ReviewInputError(
                "The repository archive could not be read as UTF-8 Python source."
            ) from exc

        result = await run_review_pipeline(
            root,
            "\n".join(patch),
            max_comments=max_comments,
            progress=progress,
        )
        # A default branch snapshot has no PR diff coordinates.
        result.review_payload = {"commit_id": "HEAD"}
        return result
