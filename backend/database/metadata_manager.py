"""Unified metadata bundle and graph-state helpers for Talk2SQL."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logging_config import get_logger
from backend.database.database_inspector import DatabaseInspector
from backend.database.relationship_analyzer import (
    JoinPathSchema,
    RelationshipAnalysis,
    RelationshipAnalyzer,
)
from backend.database.schema_extractor import DatabaseSchema, TableSchema
from backend.exceptions.custom_exceptions import DatabaseException


class TableMetadataSummary(BaseModel):
    """Compact structural summary of a single database table."""

    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1)
    column_names: list[str] = Field(default_factory=list)
    primary_keys: list[str] = Field(default_factory=list)
    foreign_key_count: int = Field(ge=0)
    unique_constraint_count: int = Field(ge=0)
    index_count: int = Field(ge=0)


class DatabaseMetadataBundle(BaseModel):
    """Complete schema, relationship, and summary metadata bundle."""

    model_config = ConfigDict(extra="forbid")

    dialect: str = Field(min_length=1)
    database_name: str | None = None
    connected: bool
    db_schema: DatabaseSchema
    relationships: RelationshipAnalysis
    formatted_schema: str
    table_summaries: dict[str, TableMetadataSummary] = Field(
        default_factory=dict
    )
    view_names: list[str] = Field(default_factory=list)


class MetadataManager:
    """Coordinate database metadata bundles, table subsets, and graph state projections."""

    def __init__(self, inspector: DatabaseInspector) -> None:
        """Initialize the metadata manager with a DatabaseInspector."""

        self._logger = get_logger("database.metadata_manager")

        if not isinstance(inspector, DatabaseInspector):
            raise DatabaseException(
                "inspector must be a valid DatabaseInspector instance.",
                error_code="INVALID_DATABASE_INSPECTOR",
            )

        self.inspector = inspector
        self._logger.info("MetadataManager initialized successfully.")

    def _build_table_summaries(
        self,
        database_schema: DatabaseSchema,
    ) -> dict[str, TableMetadataSummary]:
        """Build per-table summary records from a DatabaseSchema."""

        summaries: dict[str, TableMetadataSummary] = {}

        for table in database_schema.tables:
            summaries[table.table_name] = TableMetadataSummary(
                table_name=table.table_name,
                column_names=[col.name for col in table.columns],
                primary_keys=list(table.primary_keys),
                foreign_key_count=len(table.foreign_keys),
                unique_constraint_count=len(table.unique_constraints),
                index_count=len(table.indexes),
            )

        return summaries

    def get_metadata_bundle(
        self,
        force_refresh: bool = False,
    ) -> DatabaseMetadataBundle:
        """Collect schema, relationships, formatted text, and table summaries."""

        self._logger.info(
            "Building database metadata bundle (force_refresh=%s).",
            force_refresh,
        )

        report = self.inspector.inspect_all(
            include_relationships=True,
            include_formatted=True,
            force_refresh=force_refresh,
        )

        if report.relationships is None:
            report.relationships = self.inspector.analyze_relationships(
                database_schema=report.db_schema
            )

        formatted_schema = (
            report.formatted_schema
            if report.formatted_schema is not None
            else self.inspector.get_formatted_schema(
                force_refresh=force_refresh
            )
        )

        table_summaries = self._build_table_summaries(report.db_schema)

        bundle = DatabaseMetadataBundle(
            dialect=report.overview.dialect,
            database_name=report.overview.database_name,
            connected=report.overview.connected,
            db_schema=report.db_schema,
            relationships=report.relationships,
            formatted_schema=formatted_schema,
            table_summaries=table_summaries,
            view_names=list(report.overview.view_names),
        )

        self._logger.info(
            "Metadata bundle built (tables=%d, views=%d, explicit_rels=%d, inferred_rels=%d).",
            len(bundle.db_schema.tables),
            len(bundle.view_names),
            len(bundle.relationships.explicit_relationships),
            len(bundle.relationships.inferred_relationships),
        )
        return bundle

    def filter_schema_for_tables(
        self,
        database_schema: DatabaseSchema,
        table_names: list[str],
    ) -> DatabaseSchema:
        """Return a DatabaseSchema restricted to the requested table names."""

        if not isinstance(database_schema, DatabaseSchema):
            raise DatabaseException(
                "database_schema must be a valid DatabaseSchema instance.",
                error_code="INVALID_SCHEMA_INPUT",
            )

        if not isinstance(table_names, list):
            raise DatabaseException(
                "table_names must be a list of table name strings.",
                error_code="INVALID_TABLE_NAME_LIST",
            )

        tables_by_name: dict[str, TableSchema] = {
            table.table_name: table for table in database_schema.tables
        }

        selected_tables: list[TableSchema] = []
        seen_names: set[str] = set()

        for raw_name in table_names:
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise DatabaseException(
                    "Each entry in table_names must be a non-empty string.",
                    error_code="INVALID_TABLE_NAME",
                )

            clean_name = raw_name.strip()
            if clean_name not in tables_by_name:
                raise DatabaseException(
                    f"Table '{clean_name}' was not found in database schema.",
                    error_code="TABLE_NOT_FOUND",
                )

            if clean_name not in seen_names:
                seen_names.add(clean_name)
                selected_tables.append(tables_by_name[clean_name])

        return DatabaseSchema(
            dialect=database_schema.dialect,
            tables=selected_tables,
            views=list(database_schema.views),
        )

    def get_join_paths_between(
        self,
        source_table: str,
        target_table: str,
        force_refresh: bool = False,
    ) -> list[JoinPathSchema]:
        """Discover candidate join paths between source_table and target_table."""

        schema = self.inspector.get_schema(force_refresh=force_refresh)
        analyzer = RelationshipAnalyzer(
            schema,
            max_path_length=self.inspector.max_path_length,
            max_paths=self.inspector.max_paths,
        )
        analyzer.analyze()
        return analyzer.find_join_paths(source_table, target_table)

    def to_graph_state_dict(
        self,
        bundle: DatabaseMetadataBundle | None = None,
        relevant_tables: list[str] | None = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Project metadata into dictionary fields compatible with GraphState."""

        metadata_bundle = (
            bundle
            if bundle is not None
            else self.get_metadata_bundle(force_refresh=force_refresh)
        )

        all_table_names = [
            table.table_name for table in metadata_bundle.db_schema.tables
        ]

        if relevant_tables is not None:
            selected_tables: list[str] = []
            seen: set[str] = set()
            for raw_name in relevant_tables:
                if not isinstance(raw_name, str) or not raw_name.strip():
                    raise DatabaseException(
                        "Each entry in relevant_tables must be a non-empty string.",
                        error_code="INVALID_TABLE_NAME",
                    )
                clean_name = raw_name.strip()
                if clean_name not in metadata_bundle.table_summaries:
                    raise DatabaseException(
                        f"Table '{clean_name}' is not present in metadata bundle.",
                        error_code="TABLE_NOT_FOUND",
                    )
                if clean_name not in seen:
                    seen.add(clean_name)
                    selected_tables.append(clean_name)
        else:
            selected_tables = all_table_names

        foreign_keys: list[dict[str, Any]] = []
        constraints: list[dict[str, Any]] = []

        for table in metadata_bundle.db_schema.tables:
            if table.table_name not in selected_tables:
                continue

            for fk in table.foreign_keys:
                foreign_keys.append(
                    {
                        "table_name": table.table_name,
                        "constraint_name": fk.constraint_name,
                        "column_names": list(fk.column_names),
                        "referenced_table": fk.referenced_table,
                        "referenced_columns": list(fk.referenced_columns),
                    }
                )

            for uc in table.unique_constraints:
                constraints.append(
                    {
                        "table_name": table.table_name,
                        "constraint_type": "UNIQUE",
                        "constraint_name": uc.constraint_name,
                        "column_names": list(uc.column_names),
                    }
                )

            for cc in table.check_constraints:
                constraints.append(
                    {
                        "table_name": table.table_name,
                        "constraint_type": "CHECK",
                        "constraint_name": cc.constraint_name,
                        "sql_expression": cc.sql_expression,
                    }
                )

        relationships_payload = [
            rel.model_dump(mode="json")
            for rel in metadata_bundle.relationships.explicit_relationships
        ] + [
            rel.model_dump(mode="json")
            for rel in metadata_bundle.relationships.inferred_relationships
        ]

        schema_snapshot: dict[str, Any] = {
            "dialect": metadata_bundle.dialect,
            "database_name": metadata_bundle.database_name,
            "connected": metadata_bundle.connected,
            "view_names": list(metadata_bundle.view_names),
            "table_summaries": {
                name: summary.model_dump(mode="json")
                for name, summary in metadata_bundle.table_summaries.items()
            },
            "formatted_schema": metadata_bundle.formatted_schema,
            "schema": metadata_bundle.db_schema.model_dump(mode="json"),
            "relationships": metadata_bundle.relationships.model_dump(
                mode="json"
            ),
        }

        return {
            "schema_snapshot": schema_snapshot,
            "relevant_tables": selected_tables,
            "table_relationships": relationships_payload,
            "foreign_keys": foreign_keys,
            "constraints": constraints,
        }

    def refresh_metadata(self) -> DatabaseMetadataBundle:
        """Invalidate cached schema metadata and build a fresh bundle."""

        self.inspector.invalidate_cache()
        return self.get_metadata_bundle(force_refresh=True)