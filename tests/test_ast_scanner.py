"""Unit tests for AST rule engine and custom AST rules (BareExcept, Print, SQL F-String)."""

from forgereview.core.models import Severity
from forgereview.scanners.ast_scanner import (
    ASTEngine,
    BareExceptRule,
    DangerousSQLFStringRule,
    PrintStatementRule,
)


class TestBareExceptRule:
    """Tests for BareExceptRule."""

    def test_flags_bare_except(self) -> None:
        code = """
try:
    do_something()
except:
    pass
"""
        engine = ASTEngine(rules=[BareExceptRule])
        findings = engine.run(code, file_path="sample.py")

        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "BARE_EXCEPT"
        assert finding.severity == Severity.MEDIUM
        assert finding.line_number == 4
        assert "Bare 'except:'" in finding.raw_message
        assert finding.code_snippet is not None
        assert "except:" in finding.code_snippet

    def test_ignores_typed_except(self) -> None:
        code = """
try:
    do_something()
except ValueError as err:
    log_error(err)
except (IOError, KeyError):
    recover()
except Exception:
    fallback()
"""
        engine = ASTEngine(rules=[BareExceptRule])
        findings = engine.run(code, file_path="sample.py")
        assert len(findings) == 0


class TestPrintStatementRule:
    """Tests for PrintStatementRule."""

    def test_flags_print_calls(self) -> None:
        code = """
def handler():
    print("Debug message")
    x = 10
    print(f"Value: {x}")
"""
        engine = ASTEngine(rules=[PrintStatementRule])
        findings = engine.run(code, file_path="handler.py")

        assert len(findings) == 2
        assert all(f.rule_id == "PRINT_STATEMENT" for f in findings)
        assert all(f.severity == Severity.LOW for f in findings)
        assert findings[0].line_number == 3
        assert findings[1].line_number == 5

    def test_ignores_method_print_and_other_calls(self) -> None:
        code = """
class Printer:
    def print(self, msg):
        pass

printer = Printer()
printer.print("Hello")
custom_print("Hello")
"""
        engine = ASTEngine(rules=[PrintStatementRule])
        findings = engine.run(code, file_path="sample.py")
        assert len(findings) == 0


class TestDangerousSQLFStringRule:
    """Tests for DangerousSQLFStringRule."""

    def test_flags_sql_fstring_with_variables(self) -> None:
        code = """
user_id = 42
query = f"SELECT * FROM users WHERE id = {user_id}"
cursor.execute(query)
"""
        engine = ASTEngine(rules=[DangerousSQLFStringRule])
        findings = engine.run(code, file_path="db.py")

        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "DANGEROUS_SQL_FSTRING"
        assert finding.severity == Severity.HIGH
        assert finding.line_number == 3
        assert "SQL injection" in finding.raw_message

    def test_flags_various_sql_commands(self) -> None:
        code = """
q1 = f"INSERT INTO logs VALUES ({log_val})"
q2 = f"update accounts set balance = {bal} where id = {uid}"
q3 = f"DELETE FROM sessions WHERE token = '{token}'"
q4 = f"DROP TABLE {table_name}"
"""
        engine = ASTEngine(rules=[DangerousSQLFStringRule])
        findings = engine.run(code, file_path="queries.py")

        assert len(findings) == 4
        assert [f.line_number for f in findings] == [2, 3, 4, 5]

    def test_ignores_fstring_without_sql_keywords(self) -> None:
        code = """
greeting = f"Hello, {username}! Welcome back."
path = f"/api/v1/users/{user_id}/profile"
"""
        engine = ASTEngine(rules=[DangerousSQLFStringRule])
        findings = engine.run(code, file_path="urls.py")
        assert len(findings) == 0

    def test_ignores_static_fstring_without_variables(self) -> None:
        code = """
# Static f-string with no runtime interpolation variables
query = f"SELECT * FROM static_table"
"""
        engine = ASTEngine(rules=[DangerousSQLFStringRule])
        findings = engine.run(code, file_path="static.py")
        assert len(findings) == 0


class TestASTEngineCoordinator:
    """Tests for ASTEngine execution, rule filtering, and changed lines mapping."""

    def test_clean_code_yields_no_findings(self) -> None:
        code = """
import logging

logger = logging.getLogger(__name__)

def query_user(cursor, user_id: int):
    try:
        cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
        return cursor.fetchone()
    except Exception as err:
        logger.error("Database query failed: %s", err)
        raise
"""
        engine = ASTEngine()
        findings = engine.run(code, file_path="clean.py")
        assert len(findings) == 0

    def test_filters_by_changed_lines(self) -> None:
        code = """def process(user_id):
    print("starting")                           # Line 2 (PRINT_STATEMENT)
    try:                                         # Line 3
        q = f"SELECT * FROM u WHERE id={user_id}"# Line 4 (DANGEROUS_SQL_FSTRING)
    except:                                      # Line 5 (BARE_EXCEPT)
        pass                                     # Line 6
"""
        engine = ASTEngine()

        # Target only line 4
        findings_line_4 = engine.run(code, file_path="process.py", changed_lines={4})
        assert len(findings_line_4) == 1
        assert findings_line_4[0].rule_id == "DANGEROUS_SQL_FSTRING"

        # Target lines 2 and 5
        findings_lines_2_5 = engine.run(code, file_path="process.py", changed_lines={2, 5})
        assert len(findings_lines_2_5) == 2
        rule_ids = {f.rule_id for f in findings_lines_2_5}
        assert rule_ids == {"PRINT_STATEMENT", "BARE_EXCEPT"}

        # Target unimpacted line
        findings_line_1 = engine.run(code, file_path="process.py", changed_lines={1})
        assert len(findings_line_1) == 0

    def test_handles_syntax_error_gracefully(self) -> None:
        code = """
def broken_syntax(
    # Missing closing paren and body
"""
        engine = ASTEngine()

        # If changed lines include line 2 (the syntax error line)
        findings = engine.run(code, file_path="broken.py", changed_lines={2})
        assert len(findings) == 1
        assert findings[0].rule_id == "SYNTAX_ERROR"
        assert findings[0].severity == Severity.CRITICAL

        # If changed lines do not include the syntax error line
        findings_excluded = engine.run(code, file_path="broken.py", changed_lines={100})
        assert len(findings_excluded) == 0
