"""Shared pytest fixtures and test utilities."""

import pytest

from forgereview.core.models import Finding, Severity


@pytest.fixture
def sample_finding() -> Finding:
    """Fixture providing a standard valid Finding."""
    return Finding(
        tool="bandit",
        rule_id="B101",
        file_path="src/auth.py",
        line_number=42,
        end_line_number=45,
        severity=Severity.HIGH,
        raw_message="Use of assert detected. The enclosed code will be removed when compiling to optimised byte code.",
        code_snippet="assert user.is_authenticated",
        confidence=0.95,
        suggested_fix="if not user.is_authenticated:\n    raise PermissionDenied()",
    )


@pytest.fixture
def sample_findings_list() -> list[Finding]:
    """Fixture providing a diverse set of findings across severity levels."""
    return [
        Finding(
            tool="bandit",
            rule_id="B105",
            file_path="src/config.py",
            line_number=10,
            severity=Severity.CRITICAL,
            raw_message="Hardcoded password string found.",
            code_snippet="PASSWORD = 'supersecret'",
            confidence=1.0,
        ),
        Finding(
            tool="ruff",
            rule_id="F401",
            file_path="src/utils.py",
            line_number=3,
            severity=Severity.LOW,
            raw_message="'os' imported but unused.",
            code_snippet="import os",
            confidence=1.0,
            suggested_fix="Remove unused import 'os'",
        ),
        Finding(
            tool="ast_rules",
            rule_id="SQL_INJECTION_RISK",
            file_path="src/db.py",
            line_number=88,
            end_line_number=90,
            severity=Severity.HIGH,
            raw_message="Unsanitized string formatting in database query.",
            code_snippet="cursor.execute(f'SELECT * FROM users WHERE id = {user_id}')",
            confidence=0.85,
        ),
        Finding(
            tool="gemini",
            rule_id="PERF_N_PLUS_ONE",
            file_path="src/services.py",
            line_number=120,
            severity=Severity.MEDIUM,
            raw_message="Potential N+1 database query inside loop.",
            confidence=0.75,
        ),
        Finding(
            tool="ruff",
            rule_id="D103",
            file_path="src/main.py",
            line_number=1,
            severity=Severity.INFO,
            raw_message="Missing docstring in public function.",
            confidence=1.0,
        ),
    ]
