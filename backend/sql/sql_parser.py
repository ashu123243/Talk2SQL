"""SQLGlot-based SQL parsing and AST metadata extraction for Talk2SQL."""

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
import sqlglot
from sqlglot import expressions as exp
from sqlglot.errors import ParseError, TokenError

from backend.core.logging_config import get_logger
from backend.exceptions.custom_exceptions import SQLValidationException

_FENCE_RE = re.compile(r"```(?:sql|mysql)?\s*([\s\S]*?)```", re.IGNORECASE)
_LEADING_COMMENT_RE = re.compile(r"^\s*(?:--[^\n]*\n|/\*[\s\S]*?\*/\s*)+")
_SELECT_START_RE = re.compile(r"^(?:SELECT|WITH)\b", re.IGNORECASE)
_SQL_FIELD_RE = re.compile(
    r'["\']?sql["\']?\s*:\s*"((?:\\.|[^"\\])*)"',
    re.IGNORECASE | re.DOTALL,
)
_TRAILING_JSON_TAIL_RE = re.compile(
    r'",\s*\\?n?\s*"(?:explanation|tables_used|assumptions|confidence)\b[\s\S]*$',
    re.IGNORECASE,
)
_ESCAPED_SINGLE_QUOTE_RE = re.compile(r"\\+(?=')")
_ESCAPED_DOUBLE_QUOTE_RE = re.compile(r'\\+(?=")')


def _normalize_sql_escapes(sql: str) -> str:
    """Fix over-escaped quotes emitted inside JSON-wrapped LLM SQL strings."""

    cleaned = sql
    cleaned = _ESCAPED_SINGLE_QUOTE_RE.sub("", cleaned)
    cleaned = _ESCAPED_DOUBLE_QUOTE_RE.sub("", cleaned)
    return cleaned


def _decode_json_string_fragment(raw_fragment: str) -> str:
    """Decode JSON escape sequences inside a captured SQL field."""

    try:
        decoded = json.loads(f'"{raw_fragment}"')
        if isinstance(decoded, str):
            return decoded.strip()
    except json.JSONDecodeError:
        pass

    return (
        raw_fragment.replace('\\"', '"')
        .replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\t", "\t")
        .strip()
    )


def extract_sql_candidate(raw_sql: str) -> str:
    """Extract and unwrap a candidate SQL query from raw LLM or JSON output."""

    text = raw_sql.strip()
    if not text:
        return ""

    # 1. Extract content from SQL/Markdown code fences if present.
    fence_match = _FENCE_RE.search(text)
    candidate = fence_match.group(1).strip() if fence_match else text

    # 2. Unwrap JSON list/object payloads (e.g. ["SELECT ..."] or {"sql": "..."}).
    if candidate.startswith(("[", "{")):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            parsed = None

        if isinstance(parsed, list) and parsed:
            first = parsed[0]
            if isinstance(first, str):
                candidate = first.strip()
            elif isinstance(first, dict):
                for key in ("sql", "query", "statement"):
                    if isinstance(first.get(key), str) and first[key].strip():
                        candidate = first[key].strip()
                        break
        elif isinstance(parsed, dict):
            for key in ("sql", "query", "statement"):
                if isinstance(parsed.get(key), str) and parsed[key].strip():
                    candidate = parsed[key].strip()
                    break

    # 3. Recover SQL from partial/escaped JSON wrappers containing metadata keys.
    if '"explanation"' in candidate or '\\"explanation\\"' in candidate:
        field_match = _SQL_FIELD_RE.search(candidate)
        if field_match:
            candidate = _decode_json_string_fragment(field_match.group(1))
        else:
            candidate = _TRAILING_JSON_TAIL_RE.sub("", candidate).strip()

    # 4. Trim leading prose/comments and trailing JSON tails or semicolons.
    candidate = (
        _TRAILING_JSON_TAIL_RE.sub("", candidate)
        .strip()
        .rstrip(";")
        .strip()
        .strip('"')
        .strip()
    )
    head_without_comments = _LEADING_COMMENT_RE.sub("", candidate).lstrip()
    if not _SELECT_START_RE.match(head_without_comments):
        sql_match = re.search(
            r"\b(?:WITH|SELECT)\b[\s\S]*",
            candidate,
            re.IGNORECASE,
        )
        if sql_match:
            candidate = (
                _TRAILING_JSON_TAIL_RE.sub("", sql_match.group(0))
                .strip()
                .rstrip(";")
                .strip()
                .strip('"')
                .strip()
            )

    candidate = _normalize_sql_escapes(candidate)
    return candidate


class ParsedTableReference(BaseModel):
    """Represent a table or CTE reference discovered in a SQL statement."""

    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1)
    schema_name: str | None = None
    alias: str | None = None
    is_cte: bool = False


class ParsedColumnReference(BaseModel):
    """Represent a column reference discovered in a SQL statement."""

    model_config = ConfigDict(extra="forbid")

    column_name: str = Field(min_length=1)
    table_qualifier: str | None = None
    alias: str | None = None


class ParsedSQLResult(BaseModel):
    """Structured AST summary produced by parsing a SQL query."""

    model_config = ConfigDict(extra="forbid")

    original_sql: str = Field(min_length=1)
    normalized_sql: str = Field(min_length=1)
    dialect: str = Field(min_length=1)
    statement_type: str = Field(min_length=1)
    is_select_or_with: bool
    statement_count: int = Field(ge=1)
    tables: list[ParsedTableReference] = Field(default_factory=list)
    columns: list[ParsedColumnReference] = Field(default_factory=list)
    cte_names: list[str] = Field(default_factory=list)
    has_joins: bool = False
    has_aggregations: bool = False
    has_group_by: bool = False
    has_having: bool = False
    has_order_by: bool = False
    limit_value: int | None = None


class SQLParser:
    """Parse SQL queries into structured metadata using SQLGlot."""

    def __init__(self, default_dialect: str = "mysql") -> None:
        """Initialize the SQL parser with a target SQL dialect."""

        self._logger = get_logger("sql.sql_parser")

        if not isinstance(default_dialect, str) or not default_dialect.strip():
            raise SQLValidationException(
                "default_dialect must be a non-empty string.",
                error_code="INVALID_SQL_DIALECT",
            )

        self.default_dialect = default_dialect.strip().lower()
        self._logger.info(
            "SQLParser initialized with default_dialect='%s'.",
            self.default_dialect,
        )

    @staticmethod
    def _validate_sql_input(sql: str) -> str:
        """Validate, unwrap, and return a read-only SQL candidate string."""

        if not isinstance(sql, str) or not sql.strip():
            raise SQLValidationException(
                "SQL query must be a non-empty string.",
                error_code="EMPTY_SQL_QUERY",
            )

        candidate = extract_sql_candidate(sql)
        if not candidate:
            raise SQLValidationException(
                "SQL query must be a non-empty string.",
                error_code="EMPTY_SQL_QUERY",
            )

        head_without_comments = _LEADING_COMMENT_RE.sub("", candidate).lstrip()
        if not _SELECT_START_RE.match(head_without_comments):
            raise SQLValidationException(
                "Extracted output is not a read-only SELECT or WITH statement.",
                error_code="NON_SELECT_SQL_OUTPUT",
            )

        return candidate

    def _resolve_dialect(self, dialect: str | None) -> str:
        """Resolve and validate the SQL dialect to parse against."""

        if dialect is None:
            return self.default_dialect

        if not isinstance(dialect, str) or not dialect.strip():
            raise SQLValidationException(
                "SQL dialect must be a non-empty string.",
                error_code="INVALID_SQL_DIALECT",
            )

        return dialect.strip().lower()

    def _parse_expressions(
        self,
        clean_sql: str,
        dialect: str,
    ) -> list[exp.Expression]:
        """Parse SQL text into SQLGlot AST expression nodes."""

        try:
            raw_expressions = sqlglot.parse(clean_sql, read=dialect)
        except (ParseError, TokenError) as exc:
            preview = " ".join(clean_sql.split())[:240]
            self._logger.warning(
                "SQL %s for dialect '%s': %s | preview=%r",
                type(exc).__name__,
                dialect,
                exc,
                preview,
            )
            raise SQLValidationException(
                f"Failed to parse SQL query ({type(exc).__name__}).",
                error_details=exc,
                error_code="SQL_PARSE_ERROR",
            ) from exc
        except Exception as exc:
            preview = " ".join(clean_sql.split())[:240]
            self._logger.error(
                "Unexpected SQL parser failure: %s (%s) | preview=%r",
                type(exc).__name__,
                exc,
                preview,
            )
            raise SQLValidationException(
                "Unable to parse SQL query.",
                error_details=exc,
                error_code="SQL_PARSER_ERROR",
            ) from exc

        expressions = [expr for expr in raw_expressions if expr is not None]
        if not expressions:
            raise SQLValidationException(
                "SQL query produced no valid AST expressions.",
                error_code="EMPTY_SQL_AST",
            )

        return expressions

    @staticmethod
    def _extract_cte_names(expression: exp.Expression) -> list[str]:
        """Extract ordered, deduplicated CTE names defined in the statement."""

        cte_names: list[str] = []
        seen: set[str] = set()

        for cte in expression.find_all(exp.CTE):
            alias_name = cte.alias_or_name.strip()
            if alias_name:
                lower_name = alias_name.lower()
                if lower_name not in seen:
                    seen.add(lower_name)
                    cte_names.append(alias_name)

        return cte_names

    @staticmethod
    def _extract_tables(
        expression: exp.Expression,
        cte_names: list[str],
    ) -> list[ParsedTableReference]:
        """Extract table and CTE references from a parsed SQL expression."""

        cte_lookup = {name.lower() for name in cte_names}
        tables: list[ParsedTableReference] = []
        seen: set[tuple[str, str | None, str | None, bool]] = set()

        for table_node in expression.find_all(exp.Table):
            table_name = (table_node.name or "").strip()
            if not table_name:
                continue

            schema_name = (table_node.db or "").strip() or None
            alias = (table_node.alias or "").strip() or None
            is_cte = table_name.lower() in cte_lookup

            key = (table_name.lower(), schema_name, alias, is_cte)
            if key not in seen:
                seen.add(key)
                tables.append(
                    ParsedTableReference(
                        table_name=table_name,
                        schema_name=schema_name,
                        alias=alias,
                        is_cte=is_cte,
                    )
                )

        return tables

    @staticmethod
    def _extract_columns(
        expression: exp.Expression,
    ) -> list[ParsedColumnReference]:
        """Extract column references and optional aliases from an AST."""

        alias_by_column_id: dict[int, str] = {}
        for alias_node in expression.find_all(exp.Alias):
            alias_name = (alias_node.alias or "").strip()
            inner = alias_node.this
            if alias_name and isinstance(inner, exp.Column):
                alias_by_column_id[id(inner)] = alias_name

        columns: list[ParsedColumnReference] = []
        seen: set[tuple[str, str | None, str | None]] = set()

        for col_node in expression.find_all(exp.Column):
            if isinstance(col_node.this, exp.Star):
                continue

            col_name = (col_node.name or "").strip()
            if not col_name or col_name == "*":
                continue

            table_qualifier = (col_node.table or "").strip() or None
            alias = alias_by_column_id.get(id(col_node))

            key = (col_name.lower(), table_qualifier, alias)
            if key not in seen:
                seen.add(key)
                columns.append(
                    ParsedColumnReference(
                        column_name=col_name,
                        table_qualifier=table_qualifier,
                        alias=alias,
                    )
                )

        return columns

    @staticmethod
    def _detect_clauses(
        expression: exp.Expression,
    ) -> tuple[bool, bool, bool, bool, bool, int | None]:
        """Detect joins, aggregations, GROUP BY, HAVING, ORDER BY, and LIMIT."""

        has_joins = any(True for _ in expression.find_all(exp.Join))

        has_aggregations = False
        for node in expression.walk():
            if isinstance(
                node,
                (
                    exp.AggFunc,
                    exp.Count,
                    exp.Sum,
                    exp.Avg,
                    exp.Min,
                    exp.Max,
                ),
            ):
                has_aggregations = True
                break

        has_group_by = expression.args.get("group") is not None
        has_having = expression.args.get("having") is not None
        has_order_by = expression.args.get("order") is not None

        limit_value: int | None = None
        limit_node = expression.args.get("limit")
        if isinstance(limit_node, exp.Limit) and isinstance(
            limit_node.expression, exp.Literal
        ):
            try:
                parsed_limit = int(limit_node.expression.this)
                if parsed_limit >= 0:
                    limit_value = parsed_limit
            except (TypeError, ValueError):
                limit_value = None

        return (
            has_joins,
            has_aggregations,
            has_group_by,
            has_having,
            has_order_by,
            limit_value,
        )

    def parse(
        self,
        sql: str,
        dialect: str | None = None,
    ) -> ParsedSQLResult:
        """Parse a single SQL statement and return structured AST details."""

        clean_sql = self._validate_sql_input(sql)
        target_dialect = self._resolve_dialect(dialect)

        self._logger.debug("Parsing SQL statement for dialect '%s'.", target_dialect)

        expressions = self._parse_expressions(clean_sql, target_dialect)

        if len(expressions) > 1:
            raise SQLValidationException(
                "Multiple SQL statements are not permitted in a single query.",
                error_code="MULTIPLE_SQL_STATEMENTS",
            )

        statement = expressions[0]
        statement_type = type(statement).__name__.upper()
        is_select_or_with = isinstance(statement, (exp.Select, exp.With))

        try:
            normalized_sql = statement.sql(dialect=target_dialect, pretty=False)
        except Exception as exc:
            raise SQLValidationException(
                "Unable to normalize parsed SQL expression.",
                error_details=exc,
                error_code="SQL_NORMALIZATION_ERROR",
            ) from exc

        cte_names = self._extract_cte_names(statement)
        tables = self._extract_tables(statement, cte_names)
        columns = self._extract_columns(statement)
        (
            has_joins,
            has_aggregations,
            has_group_by,
            has_having,
            has_order_by,
            limit_value,
        ) = self._detect_clauses(statement)

        result = ParsedSQLResult(
            original_sql=clean_sql,
            normalized_sql=normalized_sql,
            dialect=target_dialect,
            statement_type=statement_type,
            is_select_or_with=is_select_or_with,
            statement_count=len(expressions),
            tables=tables,
            columns=columns,
            cte_names=cte_names,
            has_joins=has_joins,
            has_aggregations=has_aggregations,
            has_group_by=has_group_by,
            has_having=has_having,
            has_order_by=has_order_by,
            limit_value=limit_value,
        )

        self._logger.info(
            "Parsed SQL query (type=%s, tables=%d, columns=%d, joins=%s, aggs=%s).",
            result.statement_type,
            len(result.tables),
            len(result.columns),
            result.has_joins,
            result.has_aggregations,
        )
        return result

    def is_valid_syntax(
        self,
        sql: str,
        dialect: str | None = None,
    ) -> bool:
        """Return True if the SQL string parses cleanly as a single statement."""

        try:
            self.parse(sql, dialect=dialect)
            return True
        except SQLValidationException:
            return False