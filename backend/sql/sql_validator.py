"""Schema-aware SQL validation for tables, columns, aliases, and joins in Talk2SQL."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logging_config import get_logger
from backend.database.relationship_analyzer import RelationshipAnalysis
from backend.database.schema_extractor import DatabaseSchema, TableSchema
from backend.exceptions.custom_exceptions import SQLValidationException
from backend.sql.sql_parser import ParsedSQLResult, SQLParser
from backend.sql.sql_security import SQLSecurityChecker, SQLSecurityReport


class ValidationIssueSchema(BaseModel):
    """Represent a schema or relationship validation issue found in a SQL query."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    severity: Literal["warning", "error"] = "error"


class SQLValidationReport(BaseModel):
    """Structured schema validation report for a SQL statement."""

    model_config = ConfigDict(extra="forbid")

    is_valid: bool
    normalized_sql: str | None = None
    referenced_tables: list[str] = Field(default_factory=list)
    referenced_columns: list[str] = Field(default_factory=list)
    security_report: SQLSecurityReport
    errors: list[ValidationIssueSchema] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SQLValidator:
    """Validate parsed SQL statements against database schema and relationships."""

    def __init__(
        self,
        parser: SQLParser | None = None,
        security_checker: SQLSecurityChecker | None = None,
        default_dialect: str = "mysql",
        allow_inferred_joins: bool = True,
    ) -> None:
        """Initialize the schema-aware SQL validator."""

        self._logger = get_logger("sql.sql_validator")

        if parser is not None and not isinstance(parser, SQLParser):
            raise SQLValidationException(
                "parser must be a valid SQLParser instance or None.",
                error_code="INVALID_SQL_PARSER",
            )

        if security_checker is not None and not isinstance(
            security_checker, SQLSecurityChecker
        ):
            raise SQLValidationException(
                "security_checker must be a valid SQLSecurityChecker instance or None.",
                error_code="INVALID_SECURITY_CHECKER",
            )

        self.parser = parser if parser is not None else SQLParser(
            default_dialect=default_dialect
        )
        self.security_checker = (
            security_checker
            if security_checker is not None
            else SQLSecurityChecker(
                parser=self.parser,
                default_dialect=self.parser.default_dialect,
            )
        )
        self.allow_inferred_joins = bool(allow_inferred_joins)

        self._logger.info(
            "SQLValidator initialized (dialect='%s', allow_inferred_joins=%s).",
            self.parser.default_dialect,
            self.allow_inferred_joins,
        )

    @staticmethod
    def _build_schema_index(
        database_schema: DatabaseSchema,
    ) -> tuple[dict[str, TableSchema], set[str], dict[str, set[str]]]:
        """Build case-normalized table, view, and column lookup indexes."""

        tables_by_lower: dict[str, TableSchema] = {}
        columns_by_table_lower: dict[str, set[str]] = {}

        for table in database_schema.tables:
            t_lower = table.table_name.lower()
            tables_by_lower[t_lower] = table
            columns_by_table_lower[t_lower] = {
                col.name.lower() for col in table.columns
            }

        view_names_lower: set[str] = set()
        for view in database_schema.views:
            v_lower = view.view_name.lower()
            view_names_lower.add(v_lower)
            columns_by_table_lower[v_lower] = {
                col.name.lower() for col in view.columns
            }

        return tables_by_lower, view_names_lower, columns_by_table_lower

    @staticmethod
    def _resolve_table_aliases(
        parsed: ParsedSQLResult,
        tables_by_lower: dict[str, TableSchema],
        view_names_lower: set[str],
    ) -> tuple[dict[str, str], list[str], set[str], list[ValidationIssueSchema]]:
        """Map table/alias qualifiers to schema objects and check referenced tables."""

        alias_to_target_lower: dict[str, str] = {}
        referenced_tables: list[str] = []
        seen_ref_tables: set[str] = set()
        cte_names_lower: set[str] = {name.lower() for name in parsed.cte_names}
        errors: list[ValidationIssueSchema] = []

        for tbl in parsed.tables:
            t_lower = tbl.table_name.lower()

            if tbl.is_cte or t_lower in cte_names_lower:
                if tbl.alias:
                    alias_to_target_lower[tbl.alias.lower()] = t_lower
                continue

            if t_lower not in tables_by_lower and t_lower not in view_names_lower:
                errors.append(
                    ValidationIssueSchema(
                        code="UNKNOWN_TABLE",
                        message=f"Table or view '{tbl.table_name}' does not exist in schema.",
                        severity="error",
                    )
                )
                continue

            canonical_name = (
                tables_by_lower[t_lower].table_name
                if t_lower in tables_by_lower
                else tbl.table_name
            )
            if t_lower not in seen_ref_tables:
                seen_ref_tables.add(t_lower)
                referenced_tables.append(canonical_name)

            alias_to_target_lower[t_lower] = t_lower
            if tbl.alias:
                alias_to_target_lower[tbl.alias.lower()] = t_lower

        return (
            alias_to_target_lower,
            referenced_tables,
            cte_names_lower,
            errors,
        )

    @staticmethod
    def _validate_columns(
        parsed: ParsedSQLResult,
        alias_to_target_lower: dict[str, str],
        columns_by_table_lower: dict[str, set[str]],
        cte_names_lower: set[str],
    ) -> tuple[list[str], list[ValidationIssueSchema], list[str]]:
        """Validate column qualifiers and names against tables in query scope."""

        referenced_columns: list[str] = []
        seen_cols: set[str] = set()
        errors: list[ValidationIssueSchema] = []
        warnings: list[str] = []

        scope_targets: list[str] = []
        seen_scope: set[str] = set()
        for tbl in parsed.tables:
            t_lower = tbl.table_name.lower()
            if tbl.is_cte or t_lower in cte_names_lower:
                continue
            if t_lower in columns_by_table_lower and t_lower not in seen_scope:
                seen_scope.add(t_lower)
                scope_targets.append(t_lower)

        for col in parsed.columns:
            col_lower = col.column_name.lower()
            if col_lower not in seen_cols:
                seen_cols.add(col_lower)
                referenced_columns.append(col.column_name)

            qualifier = col.table_qualifier.lower() if col.table_qualifier else None

            if qualifier is not None:
                if qualifier in cte_names_lower:
                    continue

                target_lower = alias_to_target_lower.get(qualifier)
                if target_lower is None:
                    errors.append(
                        ValidationIssueSchema(
                            code="UNKNOWN_TABLE_QUALIFIER",
                            message=(
                                f"Table or alias qualifier '{col.table_qualifier}' "
                                f"is not defined in query scope for column '{col.column_name}'."
                            ),
                            severity="error",
                        )
                    )
                    continue

                known_cols = columns_by_table_lower.get(target_lower, set())
                if known_cols and col_lower not in known_cols:
                    errors.append(
                        ValidationIssueSchema(
                            code="UNKNOWN_COLUMN",
                            message=(
                                f"Column '{col.column_name}' does not exist in "
                                f"'{target_lower}'."
                            ),
                            severity="error",
                        )
                    )
            else:
                if parsed.cte_names and not scope_targets:
                    continue

                matching_targets = [
                    target
                    for target in scope_targets
                    if col_lower in columns_by_table_lower.get(target, set())
                ]

                if len(matching_targets) == 0:
                    errors.append(
                        ValidationIssueSchema(
                            code="UNKNOWN_COLUMN",
                            message=(
                                f"Column '{col.column_name}' was not found in "
                                "any referenced table."
                            ),
                            severity="error",
                        )
                    )
                elif len(matching_targets) > 1:
                    warnings.append(
                        f"Column '{col.column_name}' appears in multiple referenced "
                        f"tables ({', '.join(matching_targets)}); qualify it explicitly."
                    )

        return referenced_columns, errors, warnings

    def _validate_joins(
        self,
        parsed: ParsedSQLResult,
        relationship_analysis: RelationshipAnalysis | None,
        alias_to_target_lower: dict[str, str],
        cte_names_lower: set[str],
    ) -> list[ValidationIssueSchema]:
        """Verify that joined tables have known relationships when analysis is provided."""

        errors: list[ValidationIssueSchema] = []

        if not parsed.has_joins or relationship_analysis is None:
            return errors

        joined_targets: list[str] = []
        seen_targets: set[str] = set()
        for tbl in parsed.tables:
            t_lower = tbl.table_name.lower()
            if tbl.is_cte or t_lower in cte_names_lower:
                continue
            resolved = alias_to_target_lower.get(t_lower, t_lower)
            if resolved not in seen_targets:
                seen_targets.add(resolved)
                joined_targets.append(resolved)

        if len(joined_targets) < 2:
            return errors

        connected_pairs: set[frozenset[str]] = set()
        for rel in relationship_analysis.explicit_relationships:
            connected_pairs.add(
                frozenset({rel.source_table.lower(), rel.target_table.lower()})
            )

        if self.allow_inferred_joins:
            for rel in relationship_analysis.inferred_relationships:
                connected_pairs.add(
                    frozenset({rel.source_table.lower(), rel.target_table.lower()})
                )

        anchor = joined_targets[0]
        for other in joined_targets[1:]:
            pair = frozenset({anchor, other})
            if pair not in connected_pairs:
                # Check if connected transitively via any other table in the join set
                has_bridge = any(
                    frozenset({anchor, mid}) in connected_pairs
                    and frozenset({mid, other}) in connected_pairs
                    for mid in joined_targets
                    if mid not in {anchor, other}
                )
                if not has_bridge:
                    errors.append(
                        ValidationIssueSchema(
                            code="UNRELATED_JOIN_TABLES",
                            message=(
                                f"Tables '{anchor}' and '{other}' do not have a "
                                "known relationship in the schema graph."
                            ),
                            severity="error",
                        )
                    )

        return errors

    def validate_sql(
        self,
        sql: str,
        database_schema: DatabaseSchema,
        relationship_analysis: RelationshipAnalysis | None = None,
        dialect: str | None = None,
    ) -> SQLValidationReport:
        """Validate SQL security, syntax, tables, columns, and join relationships."""

        if not isinstance(database_schema, DatabaseSchema):
            raise SQLValidationException(
                "database_schema must be a valid DatabaseSchema instance.",
                error_code="INVALID_SCHEMA_INPUT",
            )

        if relationship_analysis is not None and not isinstance(
            relationship_analysis, RelationshipAnalysis
        ):
            raise SQLValidationException(
                "relationship_analysis must be a RelationshipAnalysis instance or None.",
                error_code="INVALID_RELATIONSHIP_ANALYSIS",
            )

        security_report = self.security_checker.check_sql(sql, dialect=dialect)
        parsed = self.parser.parse(sql, dialect=dialect)

        errors: list[ValidationIssueSchema] = []
        warnings: list[str] = list(security_report.warnings)

        for violation in security_report.violations:
            errors.append(
                ValidationIssueSchema(
                    code=violation.code,
                    message=violation.message,
                    severity="error",
                )
            )

        tables_by_lower, view_names_lower, columns_by_table_lower = (
            self._build_schema_index(database_schema)
        )

        (
            alias_to_target_lower,
            referenced_tables,
            cte_names_lower,
            table_errors,
        ) = self._resolve_table_aliases(
            parsed,
            tables_by_lower,
            view_names_lower,
        )
        errors.extend(table_errors)

        referenced_columns, col_errors, col_warnings = self._validate_columns(
            parsed,
            alias_to_target_lower,
            columns_by_table_lower,
            cte_names_lower,
        )
        errors.extend(col_errors)
        warnings.extend(col_warnings)

        join_errors = self._validate_joins(
            parsed,
            relationship_analysis,
            alias_to_target_lower,
            cte_names_lower,
        )
        errors.extend(join_errors)

        is_valid = security_report.is_safe and len(errors) == 0

        report = SQLValidationReport(
            is_valid=is_valid,
            normalized_sql=parsed.normalized_sql if is_valid else None,
            referenced_tables=referenced_tables,
            referenced_columns=referenced_columns,
            security_report=security_report,
            errors=errors,
            warnings=warnings,
        )

        self._logger.info(
            "SQL validation complete (is_valid=%s, errors=%d, warnings=%d).",
            report.is_valid,
            len(report.errors),
            len(report.warnings),
        )
        return report

    def enforce_valid_sql(
        self,
        sql: str,
        database_schema: DatabaseSchema,
        relationship_analysis: RelationshipAnalysis | None = None,
        dialect: str | None = None,
    ) -> SQLValidationReport:
        """Validate SQL and raise SQLValidationException if any error exists."""

        report = self.validate_sql(
            sql=sql,
            database_schema=database_schema,
            relationship_analysis=relationship_analysis,
            dialect=dialect,
        )

        if not report.is_valid:
            codes = ", ".join(err.code for err in report.errors)
            messages = "; ".join(err.message for err in report.errors)
            raise SQLValidationException(
                f"SQL validation failed [{codes}]: {messages}",
                error_code="SQL_SCHEMA_VALIDATION_FAILED",
            )

        return report