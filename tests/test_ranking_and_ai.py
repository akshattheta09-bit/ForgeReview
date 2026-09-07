"""Unit tests for finding deduplication, ranking, truncation, and AI enrichment."""

import json
from unittest.mock import MagicMock

from forgereview.ai.enricher import AIEnricher, extract_surrounding_context
from forgereview.core.models import Finding, Severity
from forgereview.core.ranking import (
    deduplicate_findings,
    process_findings,
    rank_and_truncate_findings,
)


class TestDeduplicationAndRanking:
    """Tests for deduplication, severity sorting, and comment capping."""

    def test_deduplicate_same_line_multiple_tools(self) -> None:
        bandit_finding = Finding(
            tool="bandit",
            rule_id="B608",
            file_path="src/query.py",
            line_number=42,
            severity=Severity.HIGH,
            raw_message="Possible SQL injection vector through string formatting.",
            confidence=0.8,
            code_snippet="query = f'SELECT * FROM users WHERE id = {uid}'",
        )
        ast_finding = Finding(
            tool="ast_scanner",
            rule_id="DANGEROUS_SQL_FSTRING",
            file_path="src/query.py",
            line_number=42,
            severity=Severity.HIGH,
            raw_message="Potential SQL injection detected in f-string.",
            confidence=0.95,
            code_snippet="query = f'SELECT * FROM users WHERE id = {uid}'",
            suggested_fix="cursor.execute('SELECT * FROM users WHERE id = %s', (uid,))",
        )

        deduped = deduplicate_findings([bandit_finding, ast_finding])

        assert len(deduped) == 1
        merged = deduped[0]
        assert merged.file_path == "src/query.py"
        assert merged.line_number == 42
        # Merged tool & rules
        assert "bandit" in merged.tool
        assert "ast_scanner" in merged.tool
        assert "B608" in merged.rule_id
        assert "DANGEROUS_SQL_FSTRING" in merged.rule_id
        # Preserves highest severity & highest confidence
        assert merged.severity == Severity.HIGH
        assert merged.confidence == 0.95
        # Preserved suggested fix
        assert merged.suggested_fix is not None

    def test_deduplicate_preserves_highest_severity(self) -> None:
        low_finding = Finding(
            tool="ruff",
            rule_id="E501",
            file_path="src/app.py",
            line_number=10,
            severity=Severity.LOW,
            raw_message="Line too long",
            confidence=0.7,
        )
        critical_finding = Finding(
            tool="bandit",
            rule_id="B105",
            file_path="src/app.py",
            line_number=10,
            severity=Severity.CRITICAL,
            raw_message="Hardcoded password string",
            confidence=1.0,
        )

        deduped = deduplicate_findings([low_finding, critical_finding])
        assert len(deduped) == 1
        assert deduped[0].severity == Severity.CRITICAL
        assert deduped[0].confidence == 1.0

    def test_ranking_by_severity_and_confidence(self) -> None:
        findings = [
            Finding(tool="t", rule_id="r1", file_path="a.py", line_number=1, severity=Severity.LOW, raw_message="m"),
            Finding(tool="t", rule_id="r2", file_path="b.py", line_number=2, severity=Severity.CRITICAL, raw_message="m", confidence=0.8),
            Finding(tool="t", rule_id="r3", file_path="c.py", line_number=3, severity=Severity.HIGH, raw_message="m"),
            Finding(tool="t", rule_id="r4", file_path="d.py", line_number=4, severity=Severity.CRITICAL, raw_message="m", confidence=1.0),
            Finding(tool="t", rule_id="r5", file_path="e.py", line_number=5, severity=Severity.MEDIUM, raw_message="m"),
        ]

        ranked = rank_and_truncate_findings(findings)

        expected_rules = ["r4", "r2", "r3", "r5", "r1"]
        actual_rules = [f.rule_id for f in ranked]
        assert actual_rules == expected_rules

    def test_truncation_max_comments(self) -> None:
        findings = [
            Finding(tool="t", rule_id=f"r{i}", file_path="a.py", line_number=i, severity=Severity.MEDIUM, raw_message="m")
            for i in range(1, 10)
        ]

        capped = rank_and_truncate_findings(findings, max_comments=3)
        assert len(capped) == 3

        uncapped = rank_and_truncate_findings(findings, max_comments=None)
        assert len(uncapped) == 9

    def test_process_findings_pipeline(self) -> None:
        # Two on same line, one distinct
        f1 = Finding(tool="t1", rule_id="r1", file_path="x.py", line_number=1, severity=Severity.LOW, raw_message="m1")
        f2 = Finding(tool="t2", rule_id="r2", file_path="x.py", line_number=1, severity=Severity.HIGH, raw_message="m2")
        f3 = Finding(tool="t3", rule_id="r3", file_path="y.py", line_number=2, severity=Severity.CRITICAL, raw_message="m3")

        result = process_findings([f1, f2, f3], max_comments=1)
        assert len(result) == 1
        assert result[0].rule_id == "r3"
        assert result[0].severity == Severity.CRITICAL


class TestAIEnricher:
    """Tests for AIEnricher with mocked Gemini API client."""

    def test_extract_surrounding_context(self) -> None:
        source = "\n".join([f"line_{i} = {i}" for i in range(1, 30)])
        context = extract_surrounding_context(source, line_number=15, context_lines=3)

        assert "->   15 | line_15 = 15" in context
        assert "     12 | line_12 = 12" in context
        assert "     18 | line_18 = 18" in context
        assert "line_5" not in context

    def test_ignores_non_critical_or_high_findings(self) -> None:
        mock_client = MagicMock()
        enricher = AIEnricher(client=mock_client)

        medium_finding = Finding(
            tool="ruff",
            rule_id="B008",
            file_path="src/main.py",
            line_number=10,
            severity=Severity.MEDIUM,
            raw_message="Do not perform function call in argument defaults",
        )

        result = enricher.enrich_finding(medium_finding)
        assert result == medium_finding
        mock_client.models.generate_content.assert_not_called()

    def test_enriches_high_finding_successfully(self) -> None:
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.text = json.dumps({
            "short_explanation": "Direct string interpolation in SQL queries allows attackers to execute arbitrary database commands.",
            "suggested_fix": "cursor.execute('SELECT * FROM users WHERE id = %s', (user_id,))",
        })
        mock_client.models.generate_content.return_value = mock_response

        enricher = AIEnricher(client=mock_client)

        high_finding = Finding(
            tool="ast_scanner",
            rule_id="DANGEROUS_SQL_FSTRING",
            file_path="src/db.py",
            line_number=25,
            severity=Severity.HIGH,
            raw_message="Potential SQL injection detected",
            code_snippet="query = f'SELECT * FROM users WHERE id = {user_id}'",
        )

        source_code = "def get_user(user_id):\n    query = f'SELECT * FROM users WHERE id = {user_id}'\n"
        enriched = enricher.enrich_finding(high_finding, source_code=source_code)

        assert enriched != high_finding
        assert "Direct string interpolation" in enriched.raw_message
        assert enriched.suggested_fix == "cursor.execute('SELECT * FROM users WHERE id = %s', (user_id,))"
        mock_client.models.generate_content.assert_called_once()

    def test_fallback_when_api_key_missing(self) -> None:
        # Client initialized with None
        enricher = AIEnricher(client=None)
        enricher.client = None

        critical_finding = Finding(
            tool="bandit",
            rule_id="B105",
            file_path="src/secrets.py",
            line_number=5,
            severity=Severity.CRITICAL,
            raw_message="Hardcoded password",
        )

        result = enricher.enrich_finding(critical_finding)
        assert result == critical_finding

    def test_fallback_when_gemini_call_fails(self) -> None:
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = RuntimeError("API quota exceeded or network timeout")

        enricher = AIEnricher(client=mock_client)

        critical_finding = Finding(
            tool="bandit",
            rule_id="B105",
            file_path="src/secrets.py",
            line_number=5,
            severity=Severity.CRITICAL,
            raw_message="Hardcoded password",
        )

        # Should not crash, returns original finding intact
        result = enricher.enrich_finding(critical_finding)
        assert result == critical_finding

    def test_batch_enrich_findings(self) -> None:
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.text = json.dumps({
            "short_explanation": "Security defect fixed.",
            "suggested_fix": "fixed_code()",
        })
        mock_client.models.generate_content.return_value = mock_response

        enricher = AIEnricher(client=mock_client)

        findings = [
            Finding(tool="t", rule_id="r1", file_path="a.py", line_number=1, severity=Severity.LOW, raw_message="msg1"),
            Finding(tool="t", rule_id="r2", file_path="b.py", line_number=2, severity=Severity.CRITICAL, raw_message="msg2"),
        ]

        enriched = enricher.enrich_findings(findings, file_sources={"b.py": "x = 1\n"})
        assert len(enriched) == 2
        # LOW untouched
        assert enriched[0] == findings[0]
        # CRITICAL enriched
        assert "Security defect fixed." in enriched[1].raw_message
        assert enriched[1].suggested_fix == "fixed_code()"
        assert mock_client.models.generate_content.call_count == 1
