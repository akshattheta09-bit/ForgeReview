"""Unit tests for external tool runners (Ruff and Bandit) using mock subprocess outputs."""

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from forgereview.core.models import Severity
from forgereview.scanners.external_tools import (
    map_bandit_confidence,
    map_bandit_severity,
    map_ruff_severity,
    run_bandit,
    run_ruff,
)


class TestRuffSeverityMapping:
    """Tests for Ruff diagnostic code to Severity mapping."""

    def test_syntax_and_fatal_errors(self) -> None:
        assert map_ruff_severity("E999") == Severity.CRITICAL
        assert map_ruff_severity("F821") == Severity.MEDIUM
        assert map_ruff_severity("F822") == Severity.MEDIUM
        assert map_ruff_severity("F823") == Severity.MEDIUM

    def test_security_codes(self) -> None:
        assert map_ruff_severity("S105") == Severity.HIGH
        assert map_ruff_severity("S608") == Severity.HIGH
        assert map_ruff_severity("S101") == Severity.MEDIUM

    def test_bugbear_and_pyflakes(self) -> None:
        assert map_ruff_severity("B008") == Severity.MEDIUM
        assert map_ruff_severity("F401") == Severity.MEDIUM

    def test_style_and_refactor(self) -> None:
        assert map_ruff_severity("E501") == Severity.LOW
        assert map_ruff_severity("W291") == Severity.LOW
        assert map_ruff_severity("I001") == Severity.INFO
        assert map_ruff_severity("D100") == Severity.INFO


class TestBanditSeverityAndConfidenceMapping:
    """Tests for Bandit severity and confidence mappings."""

    def test_severity_mapping(self) -> None:
        assert map_bandit_severity("HIGH") == Severity.HIGH
        assert map_bandit_severity("MEDIUM") == Severity.MEDIUM
        assert map_bandit_severity("LOW") == Severity.LOW
        assert map_bandit_severity("UNDEFINED") == Severity.INFO

    def test_confidence_mapping(self) -> None:
        assert map_bandit_confidence("HIGH") == 1.0
        assert map_bandit_confidence("MEDIUM") == 0.75
        assert map_bandit_confidence("LOW") == 0.5
        assert map_bandit_confidence("UNKNOWN") == 1.0


class TestRunRuff:
    """Tests for run_ruff runner with mock subprocess outputs."""

    RUFF_SAMPLE_OUTPUT = [
        {
            "code": "F401",
            "message": "`os` imported but unused",
            "location": {"row": 1, "column": 8},
            "end_location": {"row": 1, "column": 10},
            "fix": {"message": "Remove unused import `os`"},
        },
        {
            "code": "S105",
            "message": "Possible hardcoded password: 'secret'",
            "location": {"row": 15, "column": 1},
            "end_location": {"row": 15, "column": 25},
            "fix": None,
        },
        {
            "code": "E501",
            "message": "Line too long (125 > 100 characters)",
            "location": {"row": 40, "column": 101},
            "end_location": {"row": 40, "column": 125},
            "fix": None,
        },
    ]

    @patch("subprocess.run")
    def test_run_ruff_parses_findings_and_filters_lines(
        self, mock_run: MagicMock, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "app.py"
        test_file.write_text("import os\n" + "\n" * 45, encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=["ruff"],
            returncode=1,
            stdout=json.dumps(self.RUFF_SAMPLE_OUTPUT),
            stderr="",
        )

        # Filter only changed lines: line 15
        findings = run_ruff(test_file, changed_lines={15})
        assert len(findings) == 1
        finding = findings[0]
        assert finding.tool == "ruff"
        assert finding.rule_id == "S105"
        assert finding.severity == Severity.HIGH
        assert finding.line_number == 15

        # No filter (all findings returned)
        all_findings = run_ruff(test_file, changed_lines=None)
        assert len(all_findings) == 3
        rule_ids = [f.rule_id for f in all_findings]
        assert rule_ids == ["F401", "S105", "E501"]
        assert all_findings[0].suggested_fix == "Remove unused import `os`"

    @patch("subprocess.run")
    def test_run_ruff_handles_clean_output(self, mock_run: MagicMock, tmp_path: Path) -> None:
        test_file = tmp_path / "clean.py"
        test_file.write_text("x = 1\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=["ruff"],
            returncode=0,
            stdout="",
            stderr="",
        )

        findings = run_ruff(test_file)
        assert findings == []

    def test_run_ruff_handles_missing_file(self, tmp_path: Path) -> None:
        missing_file = tmp_path / "does_not_exist.py"
        findings = run_ruff(missing_file)
        assert findings == []

    @patch("subprocess.run")
    def test_run_ruff_handles_invalid_json(self, mock_run: MagicMock, tmp_path: Path) -> None:
        test_file = tmp_path / "file.py"
        test_file.write_text("x = 1\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=["ruff"],
            returncode=2,
            stdout="error: Invalid arguments or syntax error",
            stderr="",
        )

        findings = run_ruff(test_file)
        assert findings == []

    @patch("subprocess.run")
    def test_run_ruff_handles_timeout(self, mock_run: MagicMock, tmp_path: Path) -> None:
        test_file = tmp_path / "file.py"
        test_file.write_text("x = 1\n", encoding="utf-8")

        mock_run.side_effect = subprocess.TimeoutExpired(cmd=["ruff"], timeout=30)
        findings = run_ruff(test_file)
        assert findings == []


class TestRunBandit:
    """Tests for run_bandit runner with mock subprocess outputs."""

    BANDIT_SAMPLE_PAYLOAD = {
        "errors": [],
        "generated_at": "2026-09-07T09:00:00Z",
        "results": [
            {
                "code": "assert user.is_authenticated\n",
                "filename": "src/auth.py",
                "issue_confidence": "HIGH",
                "issue_severity": "HIGH",
                "issue_text": "Use of assert detected.",
                "line_number": 42,
                "line_range": [42, 44],
                "more_info": "https://bandit.readthedocs.io/rules/B101.html",
                "test_id": "B101",
                "test_name": "assert_used",
            },
            {
                "code": "subprocess.Popen(cmd, shell=True)\n",
                "filename": "src/auth.py",
                "issue_confidence": "HIGH",
                "issue_severity": "MEDIUM",
                "issue_text": "Starting a process with a partial executable path or shell=True",
                "line_number": 80,
                "line_range": [80],
                "more_info": "https://bandit.readthedocs.io/rules/B602.html",
                "test_id": "B602",
                "test_name": "subprocess_popen_with_shell_equals_true",
            },
        ],
    }

    @patch("subprocess.run")
    def test_run_bandit_parses_findings_and_line_ranges(
        self, mock_run: MagicMock, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "auth.py"
        test_file.write_text("code\n" * 100, encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=["bandit"],
            returncode=1,
            stdout=json.dumps(self.BANDIT_SAMPLE_PAYLOAD),
            stderr="",
        )

        # Target line 43 (inside span 42-44 of B101)
        findings = run_bandit(test_file, changed_lines={43})
        assert len(findings) == 1
        finding = findings[0]
        assert finding.tool == "bandit"
        assert finding.rule_id == "B101"
        assert finding.severity == Severity.HIGH
        assert finding.confidence == 1.0
        assert finding.line_number == 42
        assert finding.end_line_number == 44
        assert "Use of assert detected" in finding.raw_message
        assert finding.code_snippet == "assert user.is_authenticated"
        assert "B101.html" in (finding.suggested_fix or "")

    @patch("subprocess.run")
    def test_run_bandit_filters_out_unrelated_lines(
        self, mock_run: MagicMock, tmp_path: Path
    ) -> None:
        test_file = tmp_path / "auth.py"
        test_file.write_text("code\n" * 100, encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=["bandit"],
            returncode=1,
            stdout=json.dumps(self.BANDIT_SAMPLE_PAYLOAD),
            stderr="",
        )

        # Line 10 is untouched
        findings = run_bandit(test_file, changed_lines={10})
        assert findings == []

    def test_run_bandit_handles_missing_file(self, tmp_path: Path) -> None:
        missing_file = tmp_path / "missing.py"
        findings = run_bandit(missing_file)
        assert findings == []

    @patch("subprocess.run")
    def test_run_bandit_handles_invalid_json(self, mock_run: MagicMock, tmp_path: Path) -> None:
        test_file = tmp_path / "file.py"
        test_file.write_text("code\n", encoding="utf-8")

        mock_run.return_value = subprocess.CompletedProcess(
            args=["bandit"],
            returncode=2,
            stdout="Syntax error while parsing python file",
            stderr="",
        )

        findings = run_bandit(test_file)
        assert findings == []

    @patch("subprocess.run")
    def test_run_bandit_handles_timeout(self, mock_run: MagicMock, tmp_path: Path) -> None:
        test_file = tmp_path / "file.py"
        test_file.write_text("code\n", encoding="utf-8")

        mock_run.side_effect = subprocess.TimeoutExpired(cmd=["bandit"], timeout=30)
        findings = run_bandit(test_file)
        assert findings == []
