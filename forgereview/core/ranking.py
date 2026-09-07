"""Deduplication, severity ranking, and comment truncation for review findings."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from forgereview.core.models import Finding


def deduplicate_findings(findings: Sequence[Finding]) -> list[Finding]:
    """Deduplicate findings occurring on the same file and line.

    When multiple tools (e.g. Bandit B608 and custom AST DangerousSQLFStringRule)
    trigger on the same file and line, collapse them into a single finding
    preserving the highest severity and highest confidence.
    """
    if not findings:
        return []

    # Group by (file_path, line_number)
    grouped: dict[tuple[str, int], list[Finding]] = defaultdict(list)
    for finding in findings:
        grouped[(finding.file_path, finding.line_number)].append(finding)

    deduped: list[Finding] = []

    for group in grouped.values():
        if len(group) == 1:
            deduped.append(group[0])
            continue

        # Multiple tools triggered on the same location
        # Select highest severity
        max_severity = max(group, key=lambda f: f.severity.rank).severity
        # Select highest confidence
        max_confidence = max(f.confidence for f in group)

        # Primary finding is the one with highest severity, then highest confidence
        primary = max(group, key=lambda f: (f.severity.rank, f.confidence))

        # Combine tools and rule IDs if distinct
        tools = sorted({f.tool for f in group})
        rule_ids = sorted({f.rule_id for f in group})

        combined_tool = "+".join(tools)
        combined_rule_id = "+".join(rule_ids)

        # Maximum end line if present
        end_line_candidates = [f.end_line_number for f in group if f.end_line_number is not None]
        max_end_line = max(end_line_candidates) if end_line_candidates else None

        # Best snippet and suggested fix
        snippet = primary.code_snippet or next((f.code_snippet for f in group if f.code_snippet), None)
        fix = primary.suggested_fix or next((f.suggested_fix for f in group if f.suggested_fix), None)

        # Combine distinct messages cleanly
        messages: list[str] = []
        for f in group:
            if f.raw_message not in messages:
                messages.append(f.raw_message)
        combined_message = " | ".join(messages)

        deduped.append(
            Finding(
                tool=combined_tool,
                rule_id=combined_rule_id,
                file_path=primary.file_path,
                line_number=primary.line_number,
                end_line_number=max_end_line,
                severity=max_severity,
                raw_message=combined_message,
                code_snippet=snippet,
                confidence=max_confidence,
                suggested_fix=fix,
            )
        )

    return deduped


def rank_and_truncate_findings(
    findings: Sequence[Finding],
    max_comments: int | None = None,
) -> list[Finding]:
    """Sort findings by severity (CRITICAL down to INFO) and confidence, capped by max_comments."""
    # Sort order:
    # 1. Severity rank descending (5 = CRITICAL down to 1 = INFO)
    # 2. Confidence score descending (1.0 down to 0.0)
    # 3. File path ascending
    # 4. Line number ascending
    sorted_findings = sorted(
        findings,
        key=lambda f: (
            -f.severity.rank,
            -f.confidence,
            f.file_path,
            f.line_number,
        ),
    )

    if max_comments is not None and max_comments > 0:
        return sorted_findings[:max_comments]

    return sorted_findings


def process_findings(
    findings: Sequence[Finding],
    max_comments: int | None = None,
) -> list[Finding]:
    """Deduplicate, prioritize by severity, and cap total findings in a single pipeline pass."""
    deduped = deduplicate_findings(findings)
    return rank_and_truncate_findings(deduped, max_comments=max_comments)
