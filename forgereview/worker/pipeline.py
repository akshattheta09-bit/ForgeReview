"""End-to-end pipeline orchestrator connecting Git diffs, scanners, ranking, and AI."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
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

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """Consolidated outcome of the pull request review pipeline."""

    findings: list[Finding] = field(default_factory=list)
    summary: ReviewSummary = field(
        default_factory=lambda: ReviewSummary.from_findings([])
    )
    summary_markdown: str = ""
    review_payload: dict[str, Any] = field(default_factory=dict)
    github_response: dict[str, Any] | None = None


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

    # Step 1: Parse diff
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

        target_file = root_path / rel_path
        if not target_file.is_file():
            logger.warning("Target file does not exist in repo workspace: %s", target_file)
            continue

        try:
            source_code = target_file.read_text(encoding="utf-8")
        except Exception as err:
            logger.error("Failed to read %s: %s", target_file, err)
            continue

        file_sources[rel_path] = source_code
        changed_lines = file_diff.changed_lines
        if not changed_lines:
            continue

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
        )
        # Normalize file_path to be repo-relative
        for rf in ruff_findings:
            rf.file_path = rel_path
        raw_findings.extend(ruff_findings)

        # 2c. Bandit runner
        bandit_findings = run_bandit(
            file_path=target_file,
            changed_lines=changed_lines,
        )
        for bf in bandit_findings:
            bf.file_path = rel_path
        raw_findings.extend(bandit_findings)

    # Step 3: Guard against GitHub 422 errors by filtering to commentable lines
    commentable_findings = [
        f
        for f in raw_findings
        if is_line_commentable(f.file_path, f.line_number, detailed_diffs)
    ]

    # Step 4: Deduplicate and rank findings
    ranked_findings = process_findings(commentable_findings, max_comments=max_comments)

    # Step 5: Enrich top vulnerabilities with Gemini AI
    enriched_findings = enricher.enrich_findings(ranked_findings, file_sources=file_sources)

    # Step 6: Generate summary report and batch review payload
    summary = ReviewSummary.from_findings(enriched_findings)
    summary_md = format_summary_markdown(enriched_findings, summary=summary)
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
    )
