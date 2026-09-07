"""Custom Python AST rule engine for static analysis on changed PR lines."""

from __future__ import annotations

import ast
import re
from abc import ABC
from collections.abc import Sequence

from forgereview.core.models import Finding, Severity

# Regex matching common SQL command verbs as standalone words
_SQL_KEYWORDS_PATTERN = re.compile(
    r"\b(SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|DROP\s+TABLE|ALTER\s+TABLE|TRUNCATE)\b",
    re.IGNORECASE,
)


class BaseASTRule(ast.NodeVisitor, ABC):
    """Abstract base class for all AST-based lint and security inspection rules."""

    rule_id: str = "BASE_AST_RULE"
    severity: Severity = Severity.INFO
    description: str = "Base AST rule"
    tool_name: str = "ast_scanner"

    def __init__(self, file_path: str, source_lines: list[str]) -> None:
        super().__init__()
        self.file_path = file_path
        self.source_lines = source_lines
        self.findings: list[Finding] = []

    def get_snippet(self, line_number: int, end_line_number: int | None = None) -> str | None:
        """Extract lines of code as a trimmed snippet."""
        if not self.source_lines or line_number < 1 or line_number > len(self.source_lines):
            return None

        end = end_line_number if end_line_number is not None else line_number
        end = min(end, len(self.source_lines))
        snippet_lines = self.source_lines[line_number - 1 : end]
        return "\n".join(snippet_lines).strip()

    def add_finding(
        self,
        node: ast.AST,
        message: str,
        end_node: ast.AST | None = None,
        suggested_fix: str | None = None,
        confidence: float = 1.0,
    ) -> None:
        """Record a finding for the given AST node."""
        start_line = getattr(node, "lineno", 1)
        end_line = getattr(end_node or node, "end_lineno", start_line)
        snippet = self.get_snippet(start_line, end_line)

        self.findings.append(
            Finding(
                tool=self.tool_name,
                rule_id=self.rule_id,
                file_path=self.file_path,
                line_number=start_line,
                end_line_number=end_line,
                severity=self.severity,
                raw_message=message,
                code_snippet=snippet,
                confidence=confidence,
                suggested_fix=suggested_fix,
            )
        )


class BareExceptRule(BaseASTRule):
    """Rule: Flags bare 'except:' clauses lacking an explicit exception class.

    Catching broad exceptions or using bare excepts masks system exits, keyboard interrupts,
    and unexpected bugs.
    """

    rule_id = "BARE_EXCEPT"
    severity = Severity.MEDIUM
    description = "Flags bare except: without an explicit exception class."

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.type is None:
            self.add_finding(
                node=node,
                message=(
                    "Bare 'except:' found. Catching all exceptions without specification "
                    "hides bugs, system exits, and KeyboardInterrupts."
                ),
                suggested_fix="except Exception as err:\n    # handle error explicitly",
                confidence=1.0,
            )
        self.generic_visit(node)


class PrintStatementRule(BaseASTRule):
    """Rule: Flags calls to print() in production code.

    Production services should use structured logging instead of raw stdout printing.
    """

    rule_id = "PRINT_STATEMENT"
    severity = Severity.LOW
    description = "Flags calls to print() in production code."

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id == "print":
            self.add_finding(
                node=node,
                message="Call to 'print()' found. Use a structured logger instead.",
                suggested_fix="logger.info(...)",
                confidence=1.0,
            )
        self.generic_visit(node)


class DangerousSQLFStringRule(BaseASTRule):
    """Rule: Inspects ast.JoinedStr (f-strings) for SQL keywords interpolated with variables.

    F-strings formatting user variables directly into SQL statements introduce critical
    SQL injection vulnerabilities.
    """

    rule_id = "DANGEROUS_SQL_FSTRING"
    severity = Severity.HIGH
    description = (
        "Inspects f-strings containing SQL statements interpolated with runtime expressions."
    )

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        # Check if the f-string contains any variable interpolation (ast.FormattedValue)
        has_interpolation = any(isinstance(v, ast.FormattedValue) for v in node.values)
        if not has_interpolation:
            self.generic_visit(node)
            return

        # Concatenate string literals inside the f-string to check for SQL intent
        literal_parts = [v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)]
        literal_text = " ".join(literal_parts)

        if _SQL_KEYWORDS_PATTERN.search(literal_text):
            self.add_finding(
                node=node,
                message=(
                    "Potential SQL injection detected: f-string combines SQL keywords "
                    "with interpolated variable expressions."
                ),
                suggested_fix="Use parameterized queries (e.g. cursor.execute('SELECT ... WHERE id = %s', (user_id,)))",
                confidence=0.9,
            )

        self.generic_visit(node)


class ASTEngine:
    """Coordinator that parses source code, executes AST rules, and filters by changed lines."""

    def __init__(self, rules: Sequence[type[BaseASTRule]] | None = None) -> None:
        if rules is None:
            self.rule_classes: list[type[BaseASTRule]] = [
                BareExceptRule,
                PrintStatementRule,
                DangerousSQLFStringRule,
            ]
        else:
            self.rule_classes = list(rules)

    def run(
        self,
        source_code: str,
        file_path: str = "snippet.py",
        changed_lines: set[int] | None = None,
    ) -> list[Finding]:
        """Parse source code, execute all registered rules, and return findings.

        If changed_lines is provided, only findings whose line span intersects
        changed_lines will be returned.
        """
        source_lines = source_code.splitlines()

        try:
            tree = ast.parse(source_code, filename=file_path)
        except SyntaxError as err:
            err_line = err.lineno or 1
            # If changed lines are specified and the syntax error is outside, skip it;
            # otherwise report it as a CRITICAL finding.
            if changed_lines is not None and err_line not in changed_lines:
                return []

            snippet = None
            if 1 <= err_line <= len(source_lines):
                snippet = source_lines[err_line - 1].strip()

            return [
                Finding(
                    tool="ast_scanner",
                    rule_id="SYNTAX_ERROR",
                    file_path=file_path,
                    line_number=err_line,
                    end_line_number=err.end_lineno or err_line,
                    severity=Severity.CRITICAL,
                    raw_message=f"SyntaxError while parsing AST: {err.msg}",
                    code_snippet=snippet,
                    confidence=1.0,
                )
            ]

        all_findings: list[Finding] = []

        for rule_cls in self.rule_classes:
            rule = rule_cls(file_path=file_path, source_lines=source_lines)
            rule.visit(tree)
            all_findings.extend(rule.findings)

        # Filter by changed_lines if provided
        if changed_lines is None:
            return all_findings

        filtered_findings: list[Finding] = []
        for finding in all_findings:
            end_line = finding.end_line_number or finding.line_number
            # Check if any line in finding span is in changed_lines
            finding_lines = set(range(finding.line_number, end_line + 1))
            if finding_lines.intersection(changed_lines):
                filtered_findings.append(finding)

        return filtered_findings
