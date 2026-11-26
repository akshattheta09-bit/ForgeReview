"""End-to-end pipeline orchestrator connecting Git diffs, scanners, ranking, and AI."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from forgereview.ai.enricher import AIEnricher
from forgereview.core.models import Finding, ReviewSummary
from forgereview.core.ranking import process_findings
from forgereview.git.diff_parser import is_line_commentable, parse_diff_detailed
from forgereview.git.github_client import (
    GitHubAppClient,
    format_review_comment,
    format_summary_markdown,
)
from forgereview.scanners.ast_scanner import ASTEngine
from forgereview.scanners.external_tools import run_bandit, run_ruff
from forgereview.worker.sources import source_path

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """Consolidated outcome of the pull request review pipeline."""

    findings: list[Finding] = field(default_factory=list)
    summary: ReviewSummary = field(default_factory=lambda: ReviewSummary.from_findings([]))
    summary_markdown: str = ""
    review_payload: dict[str, Any] = field(default_factory=dict)
    github_response: dict[str, Any] | None = None
    scanned_files: list[str] = field(default_factory=list)
    file_findings: dict[str, dict[str, int]] | None = None


async def run_review_pipeline(
    repo_path: Path | str,
    patch_text: str,
    repo_full_name: str = "owner/repo",
    pr_number: int = 1,
    commit_sha: str = "HEAD",
    installation_id: int | None = None,
    github_client: GitHubAppClient | None = None,
    ai_enricher: AIEnricher | None = None,
    ast_engine: ASTEngine | None = None,
    max_comments: int | None = 25,
    submit_to_github: bool = False,
    progress: Callable[[str], None] | None = None,
) -> PipelineResult:
    """Execute the full multi-layered review pipeline.

    Workflow:
    1. Parse patch text to identify changed files and modified lines.
    2. Execute ASTEngine, Ruff, and Bandit on changed lines.
    3. Filter findings to commentable lines within diff hunks.
    4. Deduplicate overlapping findings and prioritize by severity & confidence.
    5. Enrich HIGH and CRITICAL findings using Gemini AI.
    6. Generate the Markdown summary and GitHub batch review payload.
    7. Optionally post the review to GitHub via GitHubAppClient.
    """
    root_path = Path(repo_path)
    engine = ast_engine or ASTEngine()
    enricher = ai_enricher or AIEnricher()
    update = progress or (lambda _: None)

    # Step 1: Parse diff
    update("Mapping changed Python lines")
    detailed_diffs = parse_diff_detailed(patch_text)
    if not detailed_diffs:
        logger.info("Empty or invalid patch text provided. Skipping review.")
        empty_summary = ReviewSummary.from_findings([])
        empty_md = format_summary_markdown([], summary=empty_summary)
        return PipelineResult(
            findings=[],
            summary=empty_summary,
            summary_markdown=empty_md,
            review_payload={
                "commit_id": commit_sha,
                "body": empty_md,
                "event": "COMMENT",
                "comments": [],
            },
        )

    raw_findings: list[Finding] = []
    file_sources: dict[str, str] = {}

    # Step 2: Run scanners across all modified Python files
    for rel_path, file_diff in detailed_diffs.items():
        if file_diff.is_deleted or not rel_path.endswith(".py"):
            continue

        changed_lines = file_diff.changed_lines
        if not changed_lines:
            continue
        target_file = source_path(root_path, rel_path)
        if not target_file.is_file():
            raise ValueError(f"Source is missing for {rel_path}.")

        missing = [tool for tool in ("ruff", "bandit") if find_spec(tool) is None]
        if missing:
            raise RuntimeError(f"Install the development dependencies to use {', '.join(missing)}.")

        update(f"Scanning {rel_path} with AST, Ruff, and Bandit")
        source_code = target_file.read_text(encoding="utf-8")
        source_lines = source_code.split("\n")
        if any(
            line < 1 or line > len(source_lines) or source_lines[line - 1] != added
            for line, added in file_diff.added_text.items()
        ):
            raise ValueError(
                f"The source does not match the added lines in the diff for {rel_path}."
            )
        file_sources[rel_path] = source_code

        # 2a. Custom AST Engine
        ast_findings = engine.run(
            source_code=source_code,
            file_path=rel_path,
            changed_lines=changed_lines,
        )
        raw_findings.extend(ast_findings)

        # 2b. Ruff runner
        ruff_findings = run_ruff(
            file_path=target_file,
            changed_lines=changed_lines,
            strict=True,
        )
        # Normalize file_path to be repo-relative
        for rf in ruff_findings:
            rf.file_path = rel_path
        raw_findings.extend(ruff_findings)

        # 2c. Bandit runner
        bandit_findings = run_bandit(
            file_path=target_file,
            changed_lines=changed_lines,
            strict=True,
        )
        for bf in bandit_findings:
            bf.file_path = rel_path
        raw_findings.extend(bandit_findings)

    # Step 3: Guard against GitHub 422 errors by filtering to commentable lines
    commentable_findings = []
    for finding in raw_findings:
        line = finding.line_number
        if not is_line_commentable(finding.file_path, line, detailed_diffs):
            continue
        end = finding.end_line_number
        hunk_lines = detailed_diffs[finding.file_path].hunk_lines
        if end and any(n not in hunk_lines for n in range(line, end + 1)):
            finding = finding.model_copy(update={"end_line_number": None})
        commentable_findings.append(finding)

    # Step 4: Deduplicate and rank findings
    update("Ranking findings and combining duplicates")
    all_findings = process_findings(commentable_findings)
    file_findings: dict[str, dict[str, int]] = {}
    for finding in all_findings:
        counts = file_findings.setdefault(finding.file_path, {})
        severity = finding.severity.value
        counts[severity] = counts.get(severity, 0) + 1
    ranked_findings = (
        all_findings[:max_comments] if max_comments and max_comments > 0 else all_findings
    )

    # Step 5: Enrich top vulnerabilities with Gemini AI
    if enricher.client is not None and any(f.severity.rank >= 4 for f in ranked_findings):
        update("Preparing AI explanations for higher severity findings")
    enriched_findings = enricher.enrich_findings(ranked_findings, file_sources=file_sources)

    # Step 6: Generate summary report and batch review payload
    update("Building the review report")
    summary = ReviewSummary.from_findings(all_findings)
    summary_md = format_summary_markdown(enriched_findings, summary=summary)
    if not file_sources:
        summary_md = "## ForgeReview\n\nNo added or modified Python lines to review."
    elif len(ranked_findings) < len(all_findings):
        summary_md += f"\n\nShowing {len(ranked_findings)} of {len(all_findings)} findings as inline comments."
    inline_comments = [format_review_comment(f) for f in enriched_findings]

    review_payload: dict[str, Any] = {
        "commit_id": commit_sha,
        "body": summary_md,
        "event": "COMMENT",
        "comments": inline_comments,
    }

    # Step 7: Post to GitHub if requested
    github_response = None
    if submit_to_github and github_client is not None:
        try:
            token = None
            if installation_id:
                token = await github_client.get_installation_access_token(installation_id)

            github_response = await github_client.post_pull_request_review(
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                commit_sha=commit_sha,
                findings=enriched_findings,
                summary_markdown=summary_md,
                token=token,
            )
        except Exception as err:
            logger.error("Failed to submit review to GitHub: %s", err)

    return PipelineResult(
        findings=enriched_findings,
        summary=summary,
        summary_markdown=summary_md,
        review_payload=review_payload,
        github_response=github_response,
        scanned_files=list(file_sources),
        file_findings=file_findings,
    )
