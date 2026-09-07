"""AI-driven code review enricher leveraging Gemini structured outputs."""

from __future__ import annotations

import logging
import os
from typing import Any

try:
    from google import genai
    from google.genai import types
except (ImportError, AttributeError):
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]

from pydantic import BaseModel, Field

from forgereview.core.config import settings
from forgereview.core.models import Finding, Severity

logger = logging.getLogger(__name__)


class EnrichmentResult(BaseModel):
    """Structured response schema returned by Gemini for finding enrichment."""

    short_explanation: str = Field(
        ...,
        description="Concise explanation of why this is an issue, maximum 2 sentences.",
    )
    suggested_fix: str = Field(
        ...,
        description="Code block containing the suggested replacement code or fix.",
    )


def extract_surrounding_context(
    source_code: str | None,
    line_number: int,
    context_lines: int = 10,
) -> str:
    """Extract code context centered around line_number with line indicators."""
    if not source_code:
        return "<Source code unavailable>"

    lines = source_code.splitlines()
    if not lines:
        return "<Empty source file>"

    start_idx = max(1, line_number - context_lines)
    end_idx = min(len(lines), line_number + context_lines)

    numbered_lines: list[str] = []
    for i in range(start_idx, end_idx + 1):
        marker = "-> " if i == line_number else "   "
        numbered_lines.append(f"{marker}{i:4d} | {lines[i - 1]}")

    return "\n".join(numbered_lines)


class AIEnricher:
    """Enriches HIGH and CRITICAL review findings with Gemini-powered fixes and explanations."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-2.5-flash",
        client: Any | None = None,
    ) -> None:
        self.model = model
        resolved_key = api_key or settings.gemini_api_key or os.environ.get("GEMINI_API_KEY")

        if client is not None:
            self.client = client
        elif resolved_key and genai is not None:
            self.client = genai.Client(api_key=resolved_key)
        else:
            self.client = None

    def enrich_finding(
        self,
        finding: Finding,
        source_code: str | None = None,
    ) -> Finding:
        """Enrich a single HIGH or CRITICAL finding with structured explanation and fix.

        If finding is not HIGH/CRITICAL, API key is missing, or API fails, returns the
        original finding intact.
        """
        # Enforce rule: only HIGH and CRITICAL findings are enriched
        if finding.severity not in {Severity.HIGH, Severity.CRITICAL}:
            return finding

        # Graceful fallback if API key or genai library is not configured
        if self.client is None or types is None:
            logger.warning(
                "Gemini client or SDK unavailable. Skipping enrichment for %s.",
                finding.rule_id,
            )
            return finding

        context = extract_surrounding_context(
            source_code or finding.code_snippet,
            finding.line_number,
            context_lines=10,
        )

        prompt = (
            "You are an expert security and code quality review assistant.\n"
            "Analyze the following code defect and generate a concise explanation and fix.\n\n"
            f"Finding Metadata:\n"
            f"- Tool: {finding.tool}\n"
            f"- Rule: {finding.rule_id}\n"
            f"- File: {finding.file_path}\n"
            f"- Line: {finding.line_number}\n"
            f"- Severity: {finding.severity.value}\n"
            f"- Scanner Message: {finding.raw_message}\n\n"
            f"Surrounding Code Context (line {finding.line_number} marked with ->):\n"
            f"```python\n{context}\n```\n\n"
            "Requirements:\n"
            "1. short_explanation: Maximum 2 sentences clearly explaining the security or reliability risk.\n"
            "2. suggested_fix: A precise replacement code block fixing the problem."
        )

        try:
            config = types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=EnrichmentResult,
                temperature=0.2,
            )
            response = self.client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=config,
            )

            raw_text = response.text or ""
            parsed = EnrichmentResult.model_validate_json(raw_text)

            enriched_message = f"{finding.raw_message}\n\nAI Explanation: {parsed.short_explanation}"
            return finding.model_copy(
                update={
                    "raw_message": enriched_message,
                    "suggested_fix": parsed.suggested_fix,
                }
            )
        except Exception as err:
            logger.error("Failed to enrich finding %s via Gemini: %s", finding.rule_id, err)
            # Fallback gracefully
            return finding

    def enrich_findings(
        self,
        findings: list[Finding],
        file_sources: dict[str, str] | None = None,
    ) -> list[Finding]:
        """Batch-enrich findings using provided file source contents."""
        sources = file_sources or {}
        enriched: list[Finding] = []

        for finding in findings:
            source_code = sources.get(finding.file_path)
            enriched.append(self.enrich_finding(finding, source_code=source_code))

        return enriched
