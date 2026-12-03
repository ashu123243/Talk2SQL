"""High-level database schema and relationship inspection facade for Talk2SQL."""

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logging_config import get_logger
from backend.database.engine import DatabaseEngine
from backend.database.relationship_analyzer import (
    RelationshipAnalysis,
    RelationshipAnalyzer,
)
from backend.database.schema_cache import SchemaCache
from backend.database.schema_extractor import (
    DatabaseSchema,
    SchemaExtractor,
    TableSchema,
)
from backend.exceptions.custom_exceptions import (
    ConfigurationException,
    DatabaseException,
)


class DatabaseOverviewSchema(BaseModel):
    """High-level connectivity and object summary for a database."""

    model_config = ConfigDict(extra="forbid")

    dialect: str = Field(min_length=1)
    database_name: str | None = None
    connected: bool
    table_count: int = Field(ge=0)
    view_count: int = Field(ge=0)
    table_names: list[str] = Field(default_factory=list)
    view_names: list[str] = Field(default_factory=list)


class InspectionReportSchema(BaseModel):
    """Combined schema, relationship, and optional text representation output."""

    model_config = ConfigDict(extra="forbid")

    overview: DatabaseOverviewSchema
    db_schema: DatabaseSchema
    relationships: RelationshipAnalysis | None = None
    formatted_schema: str | None = None


class DatabaseInspector:
    """Coordinate schema extraction, caching, formatting, and relationship analysis."""

    def __init__(
        self,
        engine: DatabaseEngine,
        cache: SchemaCache | None = None,
        cache_ttl_seconds: float | None = 300.0,
        max_path_length: int = 6,
        max_paths: int = 10,
    ) -> None:
        """Initialize the inspector without opening a live connection."""

        self._logger = get_logger("database.database_inspector")

        if not isinstance(engine, DatabaseEngine):
            raise DatabaseException(
                "engine must be a valid DatabaseEngine instance.",
                error_code="INVALID_DATABASE_ENGINE",
            )

        if cache is not None and not isinstance(cache, SchemaCache):
            raise DatabaseException(
                "cache must be a valid SchemaCache instance or None.",
                error_code="INVALID_SCHEMA_CACHE",
            )

        if isinstance(max_path_length, bool) or max_path_length < 1:
            raise DatabaseException(
                "max_path_length must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_PATH_LENGTH",
            )

        if isinstance(max_paths, bool) or max_paths < 1:
            raise DatabaseException(
                "max_paths must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_PATHS",
            )

        self.engine = engine
        self.cache = (
            cache
            if cache is not None
            else SchemaCache(ttl_seconds=cache_ttl_seconds)
        )
        self.max_path_length = max_path_length
        self.max_paths = max_paths
        self._extractor: SchemaExtractor | None = None

        self._logger.info("DatabaseInspector initialized successfully.")

    def _get_extractor(self) -> SchemaExtractor:
        """Lazily create and return a SchemaExtractor bound to the SQLAlchemy engine."""

        sqlalchemy_engine = self.engine.get_engine()

        if (
            self._extractor is None
            or self._extractor.engine is not sqlalchemy_engine
        ):
            self._extractor = SchemaExtractor(sqlalchemy_engine)

        return self._extractor

    def _get_database_name(self) -> str | None:
        """Safely read the target database name without exposing credentials."""

        sqlalchemy_engine = self.engine.engine
        if sqlalchemy_engine is None:
            return None

        url_obj = getattr(sqlalchemy_engine, "url", None)
        database_name = getattr(url_obj, "database", None)
        if isinstance(database_name, str) and database_name.strip():
            return database_name.strip()

        return None

    def _resolve_cache_key(self) -> str:
        """Build a non-sensitive cache key for the inspected database."""

        sqlalchemy_engine = self.engine.get_engine()
        dialect = sqlalchemy_engine.dialect.name
        db_name = self._get_database_name() or "default"
        return self.cache.build_cache_key(dialect, db_name)

    def check_connectivity(self) -> bool:
        """Check whether the database connection is healthy."""

        connected = self.engine.check_connection()
        self._logger.info("Database connectivity check result: %s", connected)
        return connected

    def get_schema(
        self,
        force_refresh: bool = False,
        ttl_seconds: float | None = None,
    ) -> DatabaseSchema:
        """Return extracted DatabaseSchema, using SchemaCache unless refreshed."""

        cache_key = self._resolve_cache_key()

        if not force_refresh:
            cached_schema = self.cache.get(cache_key)
            if cached_schema is not None:
                self._logger.debug(
                    "Returning cached schema for key '%s'.",
                    cache_key,
                )
                return cached_schema

        try:
            extractor = self._get_extractor()
            schema = extractor.extract_schema()
            self.cache.set(cache_key, schema, ttl_seconds=ttl_seconds)
            self._logger.info(
                "Extracted and cached schema for key '%s' (tables=%d, views=%d).",
                cache_key,
                len(schema.tables),
                len(schema.views),
            )
            return schema

        except (ConfigurationException, DatabaseException):
            raise

        except Exception as exc:
            self._logger.error(
                "Unexpected error while inspecting schema: %s",
                type(exc).__name__,
            )
            raise DatabaseException(
                "Unable to inspect database schema.",
                error_details=exc,
                error_code="DATABASE_INSPECTION_ERROR",
            ) from exc

    def analyze_relationships(
        self,
        database_schema: DatabaseSchema | None = None,
        force_refresh: bool = False,
    ) -> RelationshipAnalysis:
        """Run RelationshipAnalyzer on provided or extracted DatabaseSchema."""

        target_schema = (
            database_schema
            if database_schema is not None
            else self.get_schema(force_refresh=force_refresh)
        )

        analyzer = RelationshipAnalyzer(
            target_schema,
            max_path_length=self.max_path_length,
            max_paths=self.max_paths,
        )
        return analyzer.analyze()

    def get_table_details(
        self,
        table_name: str,
        force_refresh: bool = False,
    ) -> TableSchema:
        """Retrieve detailed TableSchema metadata for a single table."""

        if not isinstance(table_name, str) or not table_name.strip():
            raise DatabaseException(
                "table_name must be a non-empty string.",
                error_code="INVALID_TABLE_NAME",
            )

        clean_name = table_name.strip()
        schema = self.get_schema(force_refresh=force_refresh)

        for table in schema.tables:
            if table.table_name == clean_name:
                return table

        raise DatabaseException(
            f"Table '{clean_name}' was not found in the inspected schema.",
            error_code="TABLE_NOT_FOUND",
        )

    def get_formatted_schema(self, force_refresh: bool = False) -> str:
        """Return an LLM-friendly text representation of the database schema."""

        schema = self.get_schema(force_refresh=force_refresh)
        extractor = self._get_extractor()
        return extractor.format_schema_for_llm(schema)

    def get_overview(self, force_refresh: bool = False) -> DatabaseOverviewSchema:
        """Return connectivity status and high-level table/view summary."""

        connected = self.check_connectivity()
        schema = self.get_schema(force_refresh=force_refresh)

        table_names = sorted(table.table_name for table in schema.tables)
        view_names = sorted(view.view_name for view in schema.views)

        return DatabaseOverviewSchema(
            dialect=schema.dialect,
            database_name=self._get_database_name(),
            connected=connected,
            table_count=len(table_names),
            view_count=len(view_names),
            table_names=table_names,
            view_names=view_names,
        )

    def inspect_all(
        self,
        include_relationships: bool = True,
        include_formatted: bool = False,
        force_refresh: bool = False,
    ) -> InspectionReportSchema:
        """Run a full inspection returning overview, schema, and optional extras."""

        connected = self.check_connectivity()
        schema = self.get_schema(force_refresh=force_refresh)

        table_names = sorted(table.table_name for table in schema.tables)
        view_names = sorted(view.view_name for view in schema.views)

        overview = DatabaseOverviewSchema(
            dialect=schema.dialect,
            database_name=self._get_database_name(),
            connected=connected,
            table_count=len(table_names),
            view_count=len(view_names),
            table_names=table_names,
            view_names=view_names,
        )

        relationships = (
            self.analyze_relationships(database_schema=schema)
            if include_relationships
            else None
        )
        formatted = (
            self._get_extractor().format_schema_for_llm(schema)
            if include_formatted
            else None
        )

        return InspectionReportSchema(
            overview=overview,
            db_schema=schema,
            relationships=relationships,
            formatted_schema=formatted,
        )

    def invalidate_cache(self) -> bool:
        """Invalidate the cached schema entry for the current database."""

        cache_key = self._resolve_cache_key()
        return self.cache.invalidate(cache_key)