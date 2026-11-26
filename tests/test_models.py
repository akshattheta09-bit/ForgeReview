"""Unit tests for ForgeReview core data models (Severity, Finding, ReviewSummary)."""

import pytest
from pydantic import ValidationError

from forgereview.core.models import Finding, ReviewStatus, ReviewSummary, Severity


class TestSeverity:
    """Test suite for Severity enum behavior."""

    def test_severity_values_exist(self) -> None:
        expected = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"}
        actual = {s.value for s in Severity}
        assert actual == expected

    def test_severity_case_insensitive_lookup(self) -> None:
        assert Severity("critical") == Severity.CRITICAL
        assert Severity("High") == Severity.HIGH
        assert Severity("medium") == Severity.MEDIUM
        assert Severity("low") == Severity.LOW
        assert Severity("info") == Severity.INFO
        assert Severity("  critical  ") == Severity.CRITICAL

    def test_invalid_severity_raises(self) -> None:
        with pytest.raises(ValueError):
            Severity("UNKNOWN_SEVERITY")

    def test_severity_ranking(self) -> None:
        assert Severity.CRITICAL.rank > Severity.HIGH.rank
        assert Severity.HIGH.rank > Severity.MEDIUM.rank
        assert Severity.MEDIUM.rank > Severity.LOW.rank
        assert Severity.LOW.rank > Severity.INFO.rank


class TestFinding:
    """Test suite for Finding Pydantic model validation and constraints."""

    def test_valid_finding_creation(self, sample_finding: Finding) -> None:
        assert sample_finding.tool == "bandit"
        assert sample_finding.rule_id == "B101"
        assert sample_finding.line_number == 42
        assert sample_finding.end_line_number == 45
        assert sample_finding.severity == Severity.HIGH
        assert sample_finding.confidence == 0.95
        assert sample_finding.suggested_fix is not None

    def test_default_confidence(self) -> None:
        finding = Finding(
            tool="ruff",
            rule_id="E501",
            file_path="src/main.py",
            line_number=10,
            severity=Severity.INFO,
            raw_message="Line too long",
        )
        assert finding.confidence == 1.0
        assert finding.end_line_number is None
        assert finding.code_snippet is None
        assert finding.suggested_fix is None

    def test_invalid_line_number(self) -> None:
        with pytest.raises(ValidationError) as exc_info:
            Finding(
                tool="ruff",
                rule_id="E501",
                file_path="src/main.py",
                line_number=0,  # ge=1 required
                severity=Severity.INFO,
                raw_message="Line too long",
            )
        assert "line_number" in str(exc_info.value)

    def test_end_line_before_start_line_raises(self) -> None:
        with pytest.raises(ValidationError) as exc_info:
            Finding(
                tool="ruff",
                rule_id="E501",
                file_path="src/main.py",
                line_number=50,
                end_line_number=40,
                severity=Severity.INFO,
                raw_message="Line too long",
            )
        assert "end_line_number" in str(exc_info.value)

    def test_confidence_bounds(self) -> None:
        with pytest.raises(ValidationError):
            Finding(
                tool="ruff",
                rule_id="E501",
                file_path="src/main.py",
                line_number=1,
                severity=Severity.INFO,
                raw_message="Line too long",
                confidence=1.5,
            )

        with pytest.raises(ValidationError):
            Finding(
                tool="ruff",
                rule_id="E501",
                file_path="src/main.py",
                line_number=1,
                severity=Severity.INFO,
                raw_message="Line too long",
                confidence=-0.1,
            )

    def test_json_roundtrip(self, sample_finding: Finding) -> None:
        serialized = sample_finding.model_dump_json()
        reconstructed = Finding.model_validate_json(serialized)
        assert reconstructed == sample_finding


class TestReviewSummary:
    """Test suite for ReviewSummary aggregation and status logic."""

    def test_summary_from_empty_findings(self) -> None:
        summary = ReviewSummary.from_findings([])
        assert summary.total_findings == 0
        assert summary.status == ReviewStatus.PASSED
        assert all(count == 0 for count in summary.counts_by_severity.values())

    def test_summary_from_diverse_findings(self, sample_findings_list: list[Finding]) -> None:
        summary = ReviewSummary.from_findings(sample_findings_list)
        assert summary.total_findings == 5
        assert summary.counts_by_severity[Severity.CRITICAL] == 1
        assert summary.counts_by_severity[Severity.HIGH] == 1
        assert summary.counts_by_severity[Severity.MEDIUM] == 1
        assert summary.counts_by_severity[Severity.LOW] == 1
        assert summary.counts_by_severity[Severity.INFO] == 1
        # CRITICAL finding present -> status should be BLOCKED
        assert summary.status == ReviewStatus.BLOCKED

    def test_summary_action_required_status(self) -> None:
        findings = [
            Finding(
                tool="ruff",
                rule_id="F401",
                file_path="src/app.py",
                line_number=5,
                severity=Severity.HIGH,
                raw_message="Unused import",
            ),
            Finding(
                tool="ast_rules",
                rule_id="STYLE",
                file_path="src/app.py",
                line_number=20,
                severity=Severity.LOW,
                raw_message="Minor style issue",
            ),
        ]
        summary = ReviewSummary.from_findings(findings)
        assert summary.total_findings == 2
        assert summary.status == ReviewStatus.ACTION_REQUIRED

    def test_summary_passed_status_for_low_severities(self) -> None:
        findings = [
            Finding(
                tool="ruff",
                rule_id="I001",
                file_path="src/app.py",
                line_number=1,
                severity=Severity.LOW,
                raw_message="Import block unsorted",
            ),
            Finding(
                tool="ruff",
                rule_id="D100",
                file_path="src/app.py",
                line_number=1,
                severity=Severity.INFO,
                raw_message="Missing module docstring",
            ),
        ]
        summary = ReviewSummary.from_findings(findings)
        assert summary.total_findings == 2
        assert summary.status == ReviewStatus.PASSED

    def test_summary_custom_blocking_rules(self) -> None:
        findings = [
            Finding(
                tool="ruff",
                rule_id="I001",
                file_path="src/app.py",
                line_number=1,
                severity=Severity.LOW,
                raw_message="Import block unsorted",
            )
        ]
        # Treat LOW as blocking
        summary = ReviewSummary.from_findings(findings, blocking_severities={Severity.LOW})
        assert summary.status == ReviewStatus.BLOCKED

    def test_summary_json_roundtrip(self, sample_findings_list: list[Finding]) -> None:
        summary = ReviewSummary.from_findings(sample_findings_list)
        serialized = summary.model_dump_json()
        reconstructed = ReviewSummary.model_validate_json(serialized)
        assert reconstructed == summary


def test_risk_score_tracks_highest_severity_not_finding_volume():
    from forgereview.core.models import ReviewStatus, ReviewSummary, Severity

    summary = ReviewSummary(
        total_findings=1000,
        status=ReviewStatus.PASSED,
        counts_by_severity={Severity.LOW: 1000},
    )
    assert summary.risk_score == 20
    summary.counts_by_severity[Severity.CRITICAL] = 1
    assert summary.risk_score == 90
    assert ReviewSummary.from_findings([]).risk_score == 0
