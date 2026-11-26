"""External CLI tool runners for Ruff and Bandit static analysis."""

from __future__ import annotations

import json
import logging
import subprocess  # nosec B404
import sys
from pathlib import Path

from forgereview.core.models import Finding, Severity

logger = logging.getLogger(__name__)


def map_ruff_severity(code: str) -> Severity:
    """Map a Ruff diagnostic rule code to normalized Severity."""
    code_upper = code.strip().upper()

    # Syntax errors
    if code_upper.startswith("E9"):
        return Severity.CRITICAL

    # Flake8-bandit security issues
    if code_upper.startswith("S"):
        # High severity security rules (e.g. hardcoded credentials, SQL injections)
        if code_upper in {"S105", "S106", "S107", "S608", "S307"}:
            return Severity.HIGH
        return Severity.MEDIUM

    # Bugbear and Pyflakes errors/bugs
    if code_upper.startswith(("B", "F")):
        return Severity.MEDIUM

    # Style and code standard issues (PEP8)
    if code_upper.startswith(("E", "W")):
        return Severity.LOW

    # Refactor, docstrings, imports, conventions
    return Severity.INFO


def map_bandit_severity(severity_str: str) -> Severity:
    """Map Bandit issue severity string to normalized Severity."""
    normalized = severity_str.strip().upper()
    match normalized:
        case "HIGH":
            return Severity.HIGH
        case "MEDIUM":
            return Severity.MEDIUM
        case "LOW":
            return Severity.LOW
        case _:
            return Severity.INFO


def map_bandit_confidence(confidence_str: str) -> float:
    """Map Bandit confidence string to a normalized float score."""
    normalized = confidence_str.strip().upper()
    confidence_map = {
        "HIGH": 1.0,
        "MEDIUM": 0.75,
        "LOW": 0.5,
    }
    return confidence_map.get(normalized, 1.0)


def _matches_changed_lines(
    line_number: int,
    end_line_number: int | None,
    changed_lines: set[int] | None,
) -> bool:
    """Check if the finding line range intersects with changed lines."""
    if changed_lines is None:
        return True
    end = end_line_number if end_line_number is not None else line_number
    finding_span = set(range(line_number, end + 1))
    return bool(finding_span.intersection(changed_lines))


def run_ruff(
    file_path: Path | str,
    changed_lines: set[int] | None = None,
    timeout: int = 30,
    *,
    strict: bool = False,
) -> list[Finding]:
    """Execute Ruff check on a file and return mapped Findings within changed lines.

    CLI execution is guarded against missing files, syntax errors, and subprocess crashes.
    """
    path = Path(file_path)
    if not path.is_file():
        logger.warning("Ruff target file does not exist: %s", path)
        return []

    cmd = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        str(path),
        "--output-format=json",
    ]

    try:
        proc = subprocess.run(  # nosec B603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as err:
        if strict:
            raise RuntimeError(f"Ruff could not finish scanning {path.name}.") from err
        logger.error("Ruff failed for %s: %s", path, err)
        return []

    if strict and proc.returncode not in (0, 1):
        raise RuntimeError(f"Ruff could not scan {path.name} (exit {proc.returncode}).")

    raw_output = proc.stdout.strip()
    if not raw_output:
        # Ruff returns 0 with no stdout if no diagnostics found
        return []

    try:
        diagnostics = json.loads(raw_output)
    except json.JSONDecodeError as err:
        if strict:
            raise RuntimeError(f"Ruff returned an invalid report for {path.name}.") from err
        logger.error("Failed to parse Ruff JSON output: %s", raw_output)
        return []

    if not isinstance(diagnostics, list):
        return []

    findings: list[Finding] = []
    source_lines: list[str] | None = None

    for item in diagnostics:
        if not isinstance(item, dict):
            continue

        rule_code = item.get("code") or "RUFF"
        location = item.get("location") or {}
        end_location = item.get("end_location") or {}

        line_num = max(1, location.get("row", 1))
        end_line_num = max(line_num, end_location.get("row", line_num))

        if not _matches_changed_lines(line_num, end_line_num, changed_lines):
            continue

        message = item.get("message") or f"Ruff diagnostic {rule_code}"

        # Extract code snippet from source if file is readable
        snippet = None
        if source_lines is None:
            try:
                source_lines = path.read_text(encoding="utf-8").splitlines()
            except Exception:
                source_lines = []

        if source_lines and 1 <= line_num <= len(source_lines):
            snippet_slice = source_lines[line_num - 1 : min(end_line_num, len(source_lines))]
            snippet = "\n".join(snippet_slice).strip()

        suggested_fix = None
        fix_info = item.get("fix")
        if isinstance(fix_info, dict) and fix_info.get("message"):
            suggested_fix = str(fix_info["message"])

        findings.append(
            Finding(
                tool="ruff",
                rule_id=rule_code,
                file_path=str(path),
                line_number=line_num,
                end_line_number=end_line_num,
                severity=map_ruff_severity(rule_code),
                raw_message=message,
                code_snippet=snippet,
                confidence=1.0,
                suggested_fix=suggested_fix,
            )
        )

    return findings


def run_bandit(
    file_path: Path | str,
    changed_lines: set[int] | None = None,
    timeout: int = 30,
    *,
    strict: bool = False,
) -> list[Finding]:
    """Execute Bandit security scan on a file and return mapped Findings within changed lines.

    CLI execution is guarded against missing files, syntax errors, and subprocess crashes.
    """
    path = Path(file_path)
    if not path.is_file():
        logger.warning("Bandit target file does not exist: %s", path)
        return []

    cmd = [
        sys.executable,
        "-m",
        "bandit",
        "-f",
        "json",
        "-q",
        str(path),
    ]

    try:
        proc = subprocess.run(  # nosec B603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as err:
        if strict:
            raise RuntimeError(f"Bandit could not finish scanning {path.name}.") from err
        logger.error("Bandit failed for %s: %s", path, err)
        return []

    if strict and proc.returncode not in (0, 1):
        raise RuntimeError(f"Bandit could not scan {path.name} (exit {proc.returncode}).")

    raw_output = proc.stdout.strip()
    if not raw_output:
        if strict:
            raise RuntimeError(f"Bandit returned no report for {path.name}.")
        return []

    try:
        payload = json.loads(raw_output)
    except json.JSONDecodeError as err:
        if strict:
            raise RuntimeError(f"Bandit returned an invalid report for {path.name}.") from err
        logger.error("Failed to parse Bandit JSON output: %s", raw_output)
        return []

    if not isinstance(payload, dict):
        return []

    results = payload.get("results")
    if not isinstance(results, list):
        return []

    findings: list[Finding] = []

    for item in results:
        if not isinstance(item, dict):
            continue

        test_id = item.get("test_id") or "BANDIT"
        line_num = max(1, item.get("line_number", 1))

        line_range = item.get("line_range")
        if isinstance(line_range, list) and line_range:
            end_line_num = max(line_num, line_range[-1])
        else:
            end_line_num = line_num

        if not _matches_changed_lines(line_num, end_line_num, changed_lines):
            continue

        severity_str = item.get("issue_severity", "LOW")
        confidence_str = item.get("issue_confidence", "HIGH")
        issue_text = item.get("issue_text") or f"Bandit security finding {test_id}"
        code_snippet = (item.get("code") or "").strip() or None

        more_info = item.get("more_info")
        suggested_fix = f"Refer to security guideline: {more_info}" if more_info else None

        findings.append(
            Finding(
                tool="bandit",
                rule_id=test_id,
                file_path=str(path),
                line_number=line_num,
                end_line_number=end_line_num,
                severity=map_bandit_severity(severity_str),
                raw_message=issue_text,
                code_snippet=code_snippet,
                confidence=map_bandit_confidence(confidence_str),
                suggested_fix=suggested_fix,
            )
        )

    return findings
