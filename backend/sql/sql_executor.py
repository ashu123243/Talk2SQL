"""Safe bounded SQL query execution for Talk2SQL."""

from datetime import date, datetime
from decimal import Decimal
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
import sqlglot
from sqlglot import expressions as exp

from backend.core.logging_config import get_logger
from backend.database.engine import DatabaseEngine
from backend.database.relationship_analyzer import RelationshipAnalysis
from backend.database.schema_extractor import DatabaseSchema
from backend.exceptions.custom_exceptions import (
    ConfigurationException,
    DatabaseException,
    SQLValidationException,
)
from backend.sql.sql_parser import SQLParser
from backend.sql.sql_validator import SQLValidator


class SQLExecutionResult(BaseModel):
    """Structured result returned after executing a SQL query."""

    model_config = ConfigDict(extra="forbid")

    sql_executed: str = Field(min_length=1)
    dialect: str = Field(min_length=1)
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = Field(ge=0)
    truncated: bool = False
    execution_time_ms: float = Field(ge=0.0)


class SQLExecutor:
    """Execute validated SQL queries against a DatabaseEngine with row limits."""

    def __init__(
        self,
        engine: DatabaseEngine,
        validator: SQLValidator | None = None,
        default_dialect: str = "mysql",
        max_rows: int = 500,
        enforce_validation: bool = False,
    ) -> None:
        """Initialize the SQL executor."""

        self._logger = get_logger("sql.sql_executor")

        if not isinstance(engine, DatabaseEngine):
            raise DatabaseException(
                "engine must be a valid DatabaseEngine instance.",
                error_code="INVALID_DATABASE_ENGINE",
            )

        if validator is not None and not isinstance(validator, SQLValidator):
            raise SQLValidationException(
                "validator must be a valid SQLValidator instance or None.",
                error_code="INVALID_SQL_VALIDATOR",
            )

        if not isinstance(default_dialect, str) or not default_dialect.strip():
            raise SQLValidationException(
                "default_dialect must be a non-empty string.",
                error_code="INVALID_SQL_DIALECT",
            )

        self.max_rows = self._validate_max_rows(max_rows)
        self.engine = engine
        self.validator = (
            validator
            if validator is not None
            else SQLValidator(default_dialect=default_dialect.strip().lower())
        )
        self.default_dialect = default_dialect.strip().lower()
        self.enforce_validation = bool(enforce_validation)

        self._logger.info(
            "SQLExecutor initialized (dialect='%s', max_rows=%d, enforce_validation=%s).",
            self.default_dialect,
            self.max_rows,
            self.enforce_validation,
        )

    @staticmethod
    def _validate_max_rows(max_rows: int) -> int:
        """Validate row cap parameter."""

        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
            raise DatabaseException(
                "max_rows must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_ROWS",
            )

        return max_rows

    @staticmethod
    def _normalize_cell(value: Any) -> Any:
        """Convert database driver values into clean JSON/DataFrame-friendly values."""

        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value

    def _normalize_row_values(
        self,
        raw_mappings: list[Any],
        column_names: list[str],
    ) -> list[dict[str, Any]]:
        """Convert SQLAlchemy row mappings into ordered dictionaries."""

        normalized_rows: list[dict[str, Any]] = []
        for mapping in raw_mappings:
            row_dict: dict[str, Any] = {}
            for col in column_names:
                row_dict[col] = self._normalize_cell(mapping.get(col))
            normalized_rows.append(row_dict)

        return normalized_rows

    def _prepare_bounded_sql(
        self,
        sql: str,
        dialect: str,
        effective_max_rows: int,
    ) -> tuple[str, bool]:
        """Ensure a SELECT/WITH query respects effective_max_rows."""

        parser = SQLParser(default_dialect=dialect)
        parsed = parser.parse(sql, dialect=dialect)

        if not parsed.is_select_or_with:
            return parsed.normalized_sql, False

        if (
            parsed.limit_value is not None
            and parsed.limit_value <= effective_max_rows
        ):
            return parsed.normalized_sql, False

        was_capped = (
            parsed.limit_value is None
            or parsed.limit_value > effective_max_rows
        )

        expression = sqlglot.parse_one(parsed.normalized_sql, read=dialect)
        if isinstance(expression, (exp.Select, exp.With)):
            bounded_expr = expression.limit(effective_max_rows)
            bounded_sql = bounded_expr.sql(dialect=dialect, pretty=False)
            return bounded_sql, was_capped

        return parsed.normalized_sql, False

    def execute(
        self,
        sql: str,
        database_schema: DatabaseSchema | None = None,
        relationship_analysis: RelationshipAnalysis | None = None,
        dialect: str | None = None,
        max_rows: int | None = None,
        params: dict[str, Any] | None = None,
    ) -> SQLExecutionResult:
        """Execute a SQL query and return structured rows and timing metrics."""

        if not isinstance(sql, str) or not sql.strip():
            raise SQLValidationException(
                "SQL query must be a non-empty string.",
                error_code="EMPTY_SQL_QUERY",
            )

        target_dialect = (
            dialect.strip().lower()
            if isinstance(dialect, str) and dialect.strip()
            else self.default_dialect
        )
        effective_max_rows = (
            self._validate_max_rows(max_rows)
            if max_rows is not None
            else self.max_rows
        )

        if self.enforce_validation:
            if database_schema is None:
                raise SQLValidationException(
                    "database_schema is required when enforce_validation is True.",
                    error_code="MISSING_SCHEMA_FOR_VALIDATION",
                )
            self.validator.enforce_valid_sql(
                sql=sql,
                database_schema=database_schema,
                relationship_analysis=relationship_analysis,
                dialect=target_dialect,
            )

        bounded_sql, was_capped = self._prepare_bounded_sql(
            sql=sql,
            dialect=target_dialect,
            effective_max_rows=effective_max_rows,
        )

        start_perf = time.perf_counter()

        try:
            with self.engine.connect() as conn:
                result_proxy = conn.execute(text(bounded_sql), params or {})
                column_names = list(result_proxy.keys()) if result_proxy.returns_rows else []
                raw_mappings = (
                    result_proxy.mappings().fetchmany(effective_max_rows)
                    if result_proxy.returns_rows
                    else []
                )
                extra_row = (
                    result_proxy.mappings().fetchone()
                    if result_proxy.returns_rows
                    else None
                )

            elapsed_ms = round((time.perf_counter() - start_perf) * 1000.0, 3)
            rows = self._normalize_row_values(raw_mappings, column_names)
            truncated = was_capped or (extra_row is not None) or (len(rows) >= effective_max_rows and result_proxy.returns_rows)

            execution_result = SQLExecutionResult(
                sql_executed=bounded_sql,
                dialect=target_dialect,
                columns=column_names,
                rows=rows,
                row_count=len(rows),
                truncated=truncated,
                execution_time_ms=elapsed_ms,
            )

            self._logger.info(
                "Executed SQL query (rows=%d, truncated=%s, time_ms=%.3f).",
                execution_result.row_count,
                execution_result.truncated,
                execution_result.execution_time_ms,
            )
            return execution_result

        except (ConfigurationException, DatabaseException, SQLValidationException):
            raise

        except SQLAlchemyError as exc:
            self._logger.error(
                "SQL execution failed with SQLAlchemyError: %s",
                type(exc).__name__,
            )
            raise DatabaseException(
                "Failed to execute SQL query against database.",
                error_details=exc,
                error_code="SQL_EXECUTION_ERROR",
            ) from exc

        except Exception as exc:
            self._logger.error(
                "Unexpected error during SQL execution: %s",
                type(exc).__name__,
            )
            raise DatabaseException(
                "Unexpected failure while executing SQL query.",
                error_details=exc,
                error_code="SQL_EXECUTION_UNEXPECTED_ERROR",
            ) from exc