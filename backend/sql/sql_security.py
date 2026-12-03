"""Read-only SQL security validation and AST threat checks for Talk2SQL."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
import sqlglot
from sqlglot import expressions as exp
from sqlglot.errors import ParseError

from backend.core.logging_config import get_logger
from backend.exceptions.custom_exceptions import SQLValidationException
from backend.sql.sql_parser import SQLParser


class SecurityViolationSchema(BaseModel):
    """Represent a single security rule violation found in a SQL query."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    severity: Literal["high", "critical"] = "critical"


class SQLSecurityReport(BaseModel):
    """Structured security assessment result for a SQL statement."""

    model_config = ConfigDict(extra="forbid")

    is_safe: bool
    statement_type: str = Field(min_length=1)
    violations: list[SecurityViolationSchema] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    checked_dialect: str = Field(min_length=1)


class SQLSecurityChecker:
    """Enforce read-only SQL semantics and block unsafe AST constructs."""

    _DISALLOWED_AST_TYPES: tuple[tuple[type[exp.Expression], str, str], ...] = (
        (exp.Insert, "DISALLOWED_INSERT", "INSERT statements are not permitted."),
        (exp.Update, "DISALLOWED_UPDATE", "UPDATE statements are not permitted."),
        (exp.Delete, "DISALLOWED_DELETE", "DELETE statements are not permitted."),
        (exp.Drop, "DISALLOWED_DROP", "DROP statements are not permitted."),
        (exp.Alter, "DISALLOWED_ALTER", "ALTER statements are not permitted."),
        (exp.Create, "DISALLOWED_CREATE", "CREATE statements are not permitted."),
        (
            exp.TruncateTable,
            "DISALLOWED_TRUNCATE",
            "TRUNCATE statements are not permitted.",
        ),
        (exp.Grant, "DISALLOWED_GRANT", "GRANT statements are not permitted."),
        (exp.Revoke, "DISALLOWED_REVOKE", "REVOKE statements are not permitted."),
        (exp.Command, "DISALLOWED_COMMAND", "Raw database commands are not permitted."),
        (exp.Into, "DISALLOWED_INTO", "SELECT INTO / OUTFILE / DUMPFILE is not permitted."),
        (exp.Lock, "DISALLOWED_LOCK", "LOCK statements are not permitted."),
        (exp.Merge, "DISALLOWED_MERGE", "MERGE statements are not permitted."),
    )

    _DANGEROUS_FUNCTION_NAMES: frozenset[str] = frozenset(
        {
            "load_file",
            "benchmark",
            "sleep",
            "pg_sleep",
            "sys_exec",
            "sys_eval",
            "xp_cmdshell",
        }
    )

    _FILE_EXPORT_PATTERN = re.compile(
        r"\bINTO\s+(?:OUTFILE|DUMPFILE)\b",
        flags=re.IGNORECASE,
    )

    def __init__(
        self,
        parser: SQLParser | None = None,
        default_dialect: str = "mysql",
        strict_read_only: bool = True,
    ) -> None:
        """Initialize the SQL security checker."""

        self._logger = get_logger("sql.sql_security")

        if parser is not None and not isinstance(parser, SQLParser):
            raise SQLValidationException(
                "parser must be a valid SQLParser instance or None.",
                error_code="INVALID_SQL_PARSER",
            )

        self.parser = parser if parser is not None else SQLParser(
            default_dialect=default_dialect
        )
        self.strict_read_only = bool(strict_read_only)

        self._logger.info(
            "SQLSecurityChecker initialized (dialect='%s', strict_read_only=%s).",
            self.parser.default_dialect,
            self.strict_read_only,
        )

    def _parse_single_ast(
        self,
        normalized_sql: str,
        dialect: str,
    ) -> exp.Expression:
        """Parse normalized SQL into a single SQLGlot AST node for inspection."""

        try:
            expression = sqlglot.parse_one(normalized_sql, read=dialect)
        except ParseError as exc:
            raise SQLValidationException(
                "Unable to construct SQL AST for security inspection.",
                error_details=exc,
                error_code="SQL_AST_PARSE_ERROR",
            ) from exc
        except Exception as exc:
            raise SQLValidationException(
                "Unexpected failure while inspecting SQL AST.",
                error_details=exc,
                error_code="SQL_AST_INSPECTION_ERROR",
            ) from exc

        if expression is None:
            raise SQLValidationException(
                "SQL AST inspection produced an empty expression.",
                error_code="EMPTY_SQL_AST",
            )

        return expression

    def _scan_disallowed_ast_nodes(
        self,
        expression: exp.Expression,
    ) -> list[SecurityViolationSchema]:
        """Inspect all AST nodes for DML, DDL, administrative, or write constructs."""

        violations: list[SecurityViolationSchema] = []
        seen_codes: set[str] = set()

        for node in expression.walk():
            for ast_cls, code, message in self._DISALLOWED_AST_TYPES:
                if isinstance(node, ast_cls) and code not in seen_codes:
                    seen_codes.add(code)
                    violations.append(
                        SecurityViolationSchema(
                            code=code,
                            message=message,
                            severity="critical",
                        )
                    )

            if isinstance(node, (exp.Anonymous, exp.Func)):
                func_name = (getattr(node, "name", "") or "").strip().lower()
                if (
                    func_name in self._DANGEROUS_FUNCTION_NAMES
                    and "DANGEROUS_SQL_FUNCTION" not in seen_codes
                ):
                    seen_codes.add("DANGEROUS_SQL_FUNCTION")
                    violations.append(
                        SecurityViolationSchema(
                            code="DANGEROUS_SQL_FUNCTION",
                            message=(
                                f"Disallowed SQL function '{func_name}' detected."
                            ),
                            severity="critical",
                        )
                    )

        return violations

    def _scan_suspicious_patterns(
        self,
        raw_sql: str,
        expression: exp.Expression | None,
    ) -> tuple[list[SecurityViolationSchema], list[str]]:
        """Check for file-export directives and emit warnings for risky patterns."""

        violations: list[SecurityViolationSchema] = []
        warnings: list[str] = []

        if self._FILE_EXPORT_PATTERN.search(raw_sql):
            violations.append(
                SecurityViolationSchema(
                    code="DISALLOWED_FILE_EXPORT",
                    message=(
                        "File export clauses (INTO OUTFILE / DUMPFILE) are forbidden."
                    ),
                    severity="critical",
                )
            )

        if expression is not None:
            has_star = any(True for _ in expression.find_all(exp.Star))
            if has_star:
                warnings.append(
                    "Query uses wildcard SELECT *; explicit column selection is preferred."
                )

        return violations, warnings

    def check_sql(
        self,
        sql: str,
        dialect: str | None = None,
    ) -> SQLSecurityReport:
        """Analyze a SQL string for read-only compliance and security violations."""

        resolved_dialect = (
            dialect.strip().lower()
            if isinstance(dialect, str) and dialect.strip()
            else self.parser.default_dialect
        )

        try:
            parsed = self.parser.parse(sql, dialect=dialect)
        except SQLValidationException as exc:
            if (
                exc.error_code == "SQL_PARSE_ERROR"
                and isinstance(sql, str)
                and self._FILE_EXPORT_PATTERN.search(sql)
            ):
                violations, warnings = self._scan_suspicious_patterns(sql, None)
                return SQLSecurityReport(
                    is_safe=False,
                    statement_type="SELECT",
                    violations=violations,
                    warnings=warnings,
                    checked_dialect=resolved_dialect,
                )
            raise

        expression = self._parse_single_ast(
            parsed.normalized_sql,
            parsed.dialect,
        )

        violations: list[SecurityViolationSchema] = []
        warnings: list[str] = []

        if self.strict_read_only and not isinstance(
            expression, (exp.Select, exp.With)
        ):
            violations.append(
                SecurityViolationSchema(
                    code="NON_READ_ONLY_STATEMENT",
                    message=(
                        f"Statement type '{parsed.statement_type}' is not allowed "
                        "in read-only mode."
                    ),
                    severity="critical",
                )
            )

        violations.extend(self._scan_disallowed_ast_nodes(expression))
        pattern_violations, pattern_warnings = self._scan_suspicious_patterns(
            parsed.original_sql,
            expression,
        )
        violations.extend(pattern_violations)
        warnings.extend(pattern_warnings)

        is_safe = len(violations) == 0

        if not is_safe:
            self._logger.warning(
                "SQL security check blocked query (statement=%s, violations=%d).",
                parsed.statement_type,
                len(violations),
            )
        else:
            self._logger.debug(
                "SQL security check passed for statement=%s (warnings=%d).",
                parsed.statement_type,
                len(warnings),
            )

        return SQLSecurityReport(
            is_safe=is_safe,
            statement_type=parsed.statement_type,
            violations=violations,
            warnings=warnings,
            checked_dialect=parsed.dialect,
        )

    def enforce_read_only(
        self,
        sql: str,
        dialect: str | None = None,
    ) -> SQLSecurityReport:
        """Validate SQL security and raise SQLValidationException if unsafe."""

        report = self.check_sql(sql, dialect=dialect)
        if not report.is_safe:
            codes = ", ".join(v.code for v in report.violations)
            messages = "; ".join(v.message for v in report.violations)
            raise SQLValidationException(
                f"SQL security check failed [{codes}]: {messages}",
                error_code="SQL_SECURITY_VIOLATION",
            )

        return report