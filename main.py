"""FastAPI entry point for Talk2SQL natural-language-to-SQL analytics."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
import threading
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.engine import make_url

from backend.config import Settings, settings
from backend.core.logging_config import configure_logging, get_logger
from backend.database.database_inspector import DatabaseInspector
from backend.database.engine import DatabaseEngine
from backend.database.metadata_manager import MetadataManager
from backend.exceptions.custom_exceptions import (
    DatabaseException,
    SQLValidationException,
    Talk2SQLException,
)
from backend.graphs.main_graph import Talk2SQLGraphOrchestrator
from backend.llm.provider_manager import ProviderManager
from backend.vectorstore.query_history_store import QueryHistoryVectorStore
from backend.vectorstore.schema_vector_store import SchemaVectorStore

logger = get_logger("api.main")
_DATASET_LOCK = threading.Lock()


class QueryRequest(BaseModel):
    """Request payload for running a natural language analytics query."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1)
    conversation_id: str | None = None
    max_retries: int | None = Field(default=None, ge=0, le=5)
    sample_rows: list[dict[str, Any]] | None = None
    dataset: str | None = None


class QueryResponse(BaseModel):
    """Response payload returned after executing the Talk2SQL graph."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    status: str
    intent: str | None = None
    generated_sql: str | None = None
    validated_sql: str | None = None
    row_count: int = 0
    rows: list[dict[str, Any]] = Field(default_factory=list)
    insights: list[str] = Field(default_factory=list)
    chart_data: list[dict[str, Any]] = Field(default_factory=list)
    final_report: str | None = None
    error: str | None = None


class HealthResponse(BaseModel):
    """Health status payload for Talk2SQL API."""

    model_config = ConfigDict(extra="forbid")

    status: str
    environment: str
    default_dialect: str
    startup_ready: bool = False
    llm_ready: bool
    database_ready: bool


class SchemaOverviewResponse(BaseModel):
    """Schema metadata summary response."""

    model_config = ConfigDict(extra="forbid")

    database_ready: bool
    table_count: int
    tables: list[str]
    formatted_schema: str | None = None


class DatasetOption(BaseModel):
    """Metadata describing an allowlisted dataset."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    database: str | None = None


class DatasetsResponse(BaseModel):
    """Available datasets and the currently active dataset."""

    model_config = ConfigDict(extra="forbid")

    active_dataset: str | None = None
    datasets: list[DatasetOption] = Field(default_factory=list)


class DatasetSwitchRequest(BaseModel):
    """Request payload to switch the active dataset at runtime."""

    model_config = ConfigDict(extra="forbid")

    dataset: str = Field(min_length=1)


class DatasetSwitchResponse(BaseModel):
    """Response returned after switching the active dataset."""

    model_config = ConfigDict(extra="forbid")

    active_dataset: str
    database_ready: bool
    table_count: int
    tables: list[str]


class QueryHistoryItem(BaseModel):
    """Stored query turn within a dataset thread."""

    model_config = ConfigDict(extra="forbid")

    id: str
    dataset: str
    thread_name: str
    created_at: str
    question: str
    intent: str | None = None
    sql: str | None = None
    status: str = "completed"
    row_count: int = 0
    rows: list[dict[str, Any]] = Field(default_factory=list)
    insights: list[str] = Field(default_factory=list)
    chart_data: list[dict[str, Any]] = Field(default_factory=list)
    final_report: str | None = None
    error: str | None = None


class QueryHistoryResponse(BaseModel):
    """History entries for a dataset thread."""

    model_config = ConfigDict(extra="forbid")

    dataset: str
    thread_name: str
    count: int
    items: list[QueryHistoryItem] = Field(default_factory=list)


class DeleteHistoryResponse(BaseModel):
    """Result of deleting query history."""

    model_config = ConfigDict(extra="forbid")

    deleted_count: int
    dataset: str | None = None
    all_deleted: bool = False


def _get_allowed_origins() -> list[str]:
    """Build CORS allowlist from CORS_ALLOW_ORIGINS env var plus local Vite dev."""

    origins = ["http://localhost:5173"]
    raw_origins = os.getenv("CORS_ALLOW_ORIGINS", "")
    for item in raw_origins.split(","):
        cleaned = item.strip().rstrip("/")
        if cleaned and cleaned not in origins:
            origins.append(cleaned)
    return origins


def _swap_database_in_url(raw_url: str, target_db: str) -> str:
    """Return a SQLAlchemy URL pointing to target_db while preserving connection settings."""

    url_obj = make_url(raw_url)
    return url_obj.set(database=target_db).render_as_string(hide_password=False)


def _discover_dataset_registry() -> dict[str, dict[str, str]]:
    """Build an allowlisted mapping of dataset keys to connection URLs and labels."""

    registry: dict[str, dict[str, str]] = {}

    base_url_str = ""
    if settings.database_url is not None:
        base_url_str = settings.database_url.get_secret_value().strip()

    default_db_name: str | None = None
    if base_url_str:
        try:
            parsed = make_url(base_url_str)
            if parsed.database:
                default_db_name = parsed.database
                registry[parsed.database] = {
                    "name": parsed.database,
                    "label": parsed.database,
                    "database": parsed.database,
                    "url": base_url_str,
                }
        except Exception:
            logger.warning("Could not parse default database_url for dataset registry.")

    raw_json = (
        getattr(settings, "talk2sql_datasets_json", None)
        or os.getenv("TALK2SQL_DATASETS_JSON")
        or os.getenv("DATASETS_JSON")
        or ""
    ).strip()

    if raw_json:
        try:
            parsed_map = json.loads(raw_json)
            if isinstance(parsed_map, dict):
                for key, spec in parsed_map.items():
                    clean_key = str(key).strip()
                    if not clean_key:
                        continue

                    if isinstance(spec, str):
                        val = spec.strip()
                        if val.startswith("mysql"):
                            db_name = make_url(val).database or clean_key
                            registry[clean_key] = {
                                "name": clean_key,
                                "label": clean_key,
                                "database": db_name,
                                "url": val,
                            }
                        elif base_url_str:
                            registry[clean_key] = {
                                "name": clean_key,
                                "label": clean_key,
                                "database": val,
                                "url": _swap_database_in_url(base_url_str, val),
                            }
                    elif isinstance(spec, dict):
                        label = str(spec.get("label") or clean_key).strip()
                        explicit_url = str(spec.get("url") or "").strip()
                        db_name = str(spec.get("database") or clean_key).strip()
                        if explicit_url:
                            resolved_db = make_url(explicit_url).database or db_name
                            registry[clean_key] = {
                                "name": clean_key,
                                "label": label,
                                "database": resolved_db,
                                "url": explicit_url,
                            }
                        elif base_url_str:
                            registry[clean_key] = {
                                "name": clean_key,
                                "label": label,
                                "database": db_name,
                                "url": _swap_database_in_url(base_url_str, db_name),
                            }
        except Exception as exc:
            logger.warning(
                "Failed to parse dataset registry JSON (%s); using default dataset only.",
                type(exc).__name__,
            )

    if not registry and default_db_name is None and base_url_str:
        registry["default"] = {
            "name": "default",
            "label": "Default Dataset",
            "database": None,
            "url": base_url_str,
        }

    return registry


def _build_dataset_settings(dataset_url: str) -> Settings:
    """Create a Settings view overriding database_url for a specific dataset."""

    return settings.model_copy(update={"database_url": SecretStr(dataset_url)})


def _sanitize_collection_name(dataset_name: str) -> str:
    """Return a Chroma-safe collection name scoped to a dataset."""

    base = str(getattr(settings, "chroma_collection_name", "talk2sql_schema") or "talk2sql_schema")
    cleaned = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in dataset_name).strip("_")
    return f"{base}_{cleaned}" if cleaned else base


def _build_db_and_orchestrator(
    provider_manager: ProviderManager | None,
    dataset_url: str | None = None,
    query_history_store: QueryHistoryVectorStore | None = None,
    active_dataset: str | None = None,
) -> dict[str, Any]:
    """Initialize DB engine, inspector, cache, metadata, vector store, and orchestrator."""

    default_dialect = str(getattr(settings, "sql_dialect", "mysql") or "mysql").lower()
    max_retries = int(getattr(settings, "max_sql_retries", 2) or 2)
    max_rows = int(getattr(settings, "max_query_rows", 500) or 500)
    schema_top_k = int(getattr(settings, "schema_top_k", 5) or 5)

    db_settings = _build_dataset_settings(dataset_url) if dataset_url else settings

    engine: DatabaseEngine | None = None
    inspector: DatabaseInspector | None = None
    metadata_manager: MetadataManager | None = None
    database_schema = None
    relationship_analysis = None
    formatted_schema: str | None = None

    try:
        engine = DatabaseEngine(config=db_settings)
        if not engine.check_connection():
            raise DatabaseException(
                "Database connectivity check failed.",
                error_code="DATABASE_CONNECTION_FAILED",
            )
        inspector = DatabaseInspector(engine)
        inspector.invalidate_cache()
        metadata_manager = MetadataManager(inspector)
        bundle = metadata_manager.get_metadata_bundle(force_refresh=True)
        database_schema = getattr(bundle, "db_schema", None)
        relationship_analysis = getattr(bundle, "relationships", None)
        formatted_schema = getattr(bundle, "formatted_schema", None)
        logger.info("DatabaseEngine and MetadataManager initialized for '%s'.", active_dataset)
    except Exception as exc:
        logger.warning(
            "Database metadata not loaded for '%s' (%s); running without live DB.",
            active_dataset,
            type(exc).__name__,
        )
        if engine is not None:
            try:
                engine.dispose()
            except Exception:
                pass
            engine = None
        inspector = None
        metadata_manager = None

    schema_vector_store: SchemaVectorStore | None = None
    if database_schema is not None:
        try:
            persist_dir = getattr(settings, "chroma_persist_dir", "data/chroma_schema")
            collection_name = _sanitize_collection_name(active_dataset or "default")
            schema_vector_store = SchemaVectorStore(
                persist_directory=persist_dir,
                collection_name=collection_name,
            )
            schema_vector_store.index_schema(
                database_schema=database_schema,
                relationship_analysis=relationship_analysis,
                reset_existing=True,
            )
            logger.info("SchemaVectorStore indexed for '%s'.", active_dataset)
        except Exception as exc:
            logger.warning(
                "SchemaVectorStore unavailable for '%s' (%s); continuing without vector store.",
                active_dataset,
                type(exc).__name__,
            )
            schema_vector_store = None

    orchestrator: Talk2SQLGraphOrchestrator | None = None
    if provider_manager is not None:
        orchestrator = Talk2SQLGraphOrchestrator(
            provider_manager=provider_manager,
            engine=engine,
            database_schema=database_schema,
            relationship_analysis=relationship_analysis,
            formatted_schema=formatted_schema,
            schema_vector_store=schema_vector_store,
            schema_top_k=schema_top_k,
            default_dialect=default_dialect,
            max_retries=max_retries,
            max_rows=max_rows,
            query_history_store=query_history_store,
            active_dataset=active_dataset,
        )

    return {
        "engine": engine,
        "inspector": inspector,
        "metadata_manager": metadata_manager,
        "database_schema": database_schema,
        "formatted_schema": formatted_schema,
        "schema_vector_store": schema_vector_store,
        "orchestrator": orchestrator,
    }


def _apply_dataset_switch(
    app: FastAPI,
    dataset_name: str,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Activate target dataset using a per-dataset in-memory cache."""

    registry: dict[str, dict[str, str]] = getattr(app.state, "dataset_registry", {})
    if dataset_name not in registry:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown or disallowed dataset '{dataset_name}'.",
        )

    cache: dict[str, dict[str, Any]] = getattr(app.state, "dataset_cache", {})
    entry = registry[dataset_name]

    if force_refresh and dataset_name in cache:
        old_entry = cache.pop(dataset_name)
        old_engine = old_entry.get("engine")
        if old_engine is not None:
            try:
                old_engine.dispose()
            except Exception:
                pass

    cached = cache.get(dataset_name)
    if cached is None:
        provider_manager: ProviderManager | None = getattr(app.state, "provider_manager", None)
        query_history_store: QueryHistoryVectorStore | None = getattr(
            app.state, "query_history_store", None
        )
        cached = _build_db_and_orchestrator(
            provider_manager=provider_manager,
            dataset_url=entry.get("url"),
            query_history_store=query_history_store,
            active_dataset=dataset_name,
        )
        cache[dataset_name] = cached
        app.state.dataset_cache = cache

    for key, value in cached.items():
        setattr(app.state, key, value)
    app.state.active_dataset = dataset_name

    return cached


def _build_runtime_services() -> dict[str, Any]:
    """Initialize settings, LLM provider manager, dataset registry, DB, history, and graph."""

    default_dialect = str(getattr(settings, "sql_dialect", "mysql") or "mysql").lower()
    environment = "development" if getattr(settings, "debug", False) else "production"

    provider_manager: ProviderManager | None = None
    try:
        provider_manager = ProviderManager()
        logger.info("ProviderManager initialized for Talk2SQL API.")
    except Exception as exc:
        logger.warning(
            "ProviderManager unavailable at startup: %s",
            type(exc).__name__,
        )

    query_history_store: QueryHistoryVectorStore | None = None
    try:
        query_history_store = QueryHistoryVectorStore()
        logger.info("QueryHistoryVectorStore initialized.")
    except Exception as exc:
        logger.warning(
            "QueryHistoryVectorStore unavailable (%s).",
            type(exc).__name__,
        )

    dataset_registry = _discover_dataset_registry()
    active_dataset = next(iter(dataset_registry.keys()), None)
    active_url = (
        dataset_registry[active_dataset]["url"]
        if active_dataset and active_dataset in dataset_registry
        else None
    )

    db_services = _build_db_and_orchestrator(
        provider_manager=provider_manager,
        dataset_url=active_url,
        query_history_store=query_history_store,
        active_dataset=active_dataset,
    )

    dataset_cache: dict[str, dict[str, Any]] = {}
    if active_dataset:
        dataset_cache[active_dataset] = dict(db_services)

    return {
        "environment": environment,
        "default_dialect": default_dialect,
        "provider_manager": provider_manager,
        "query_history_store": query_history_store,
        "dataset_registry": dataset_registry,
        "dataset_cache": dataset_cache,
        "active_dataset": active_dataset,
        **db_services,
    }


def _extract_table_names(app: FastAPI) -> list[str]:
    """Extract table names from the currently loaded schema on app.state."""

    db_schema = getattr(app.state, "database_schema", None)
    table_names: list[str] = []
    if db_schema is not None:
        raw_tables = getattr(db_schema, "tables", [])
        if isinstance(raw_tables, dict):
            table_names = list(raw_tables.keys())
        elif isinstance(raw_tables, list):
            table_names = [getattr(t, "table_name", str(t)) for t in raw_tables]
    return table_names


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage FastAPI startup and shutdown resources without blocking port bind."""

    configure_logging()
    logger.info("Starting Talk2SQL FastAPI application.")

    dataset_registry = _discover_dataset_registry()
    app.state.environment = "development" if getattr(settings, "debug", False) else "production"
    app.state.default_dialect = str(getattr(settings, "sql_dialect", "mysql") or "mysql").lower()
    app.state.startup_ready = False
    app.state.provider_manager = None
    app.state.query_history_store = None
    app.state.dataset_registry = dataset_registry
    app.state.dataset_cache = {}
    app.state.active_dataset = next(iter(dataset_registry.keys()), None)
    app.state.engine = None
    app.state.inspector = None
    app.state.metadata_manager = None
    app.state.database_schema = None
    app.state.formatted_schema = None
    app.state.schema_vector_store = None
    app.state.orchestrator = None

    async def _warmup() -> None:
        try:
            services = await asyncio.to_thread(_build_runtime_services)
            with _DATASET_LOCK:
                for key, value in services.items():
                    setattr(app.state, key, value)
                app.state.startup_ready = True
            logger.info("Talk2SQL background services initialized.")
        except Exception as exc:
            logger.warning("Background startup failed: %s", type(exc).__name__)

    warmup_task = asyncio.create_task(_warmup())

    try:
        yield
    finally:
        warmup_task.cancel()
        logger.info("Shutting down Talk2SQL FastAPI application.")
        cache: dict[str, dict[str, Any]] = getattr(app.state, "dataset_cache", {})
        disposed_ids: set[int] = set()
        for entry in cache.values():
            eng = entry.get("engine")
            if eng is not None and id(eng) not in disposed_ids:
                disposed_ids.add(id(eng))
                try:
                    eng.dispose()
                except Exception as exc:
                    logger.warning("Error disposing cached DB engine: %s", type(exc).__name__)
        engine = getattr(app.state, "engine", None)
        if engine is not None and id(engine) not in disposed_ids:
            try:
                engine.dispose()
            except Exception as exc:
                logger.warning("Error disposing database engine: %s", type(exc).__name__)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""

    app = FastAPI(
        title=getattr(settings, "app_name", "Talk2SQL API"),
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_get_allowed_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(SQLValidationException)
    async def _sql_validation_handler(
        request: Request,
        exc: SQLValidationException,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "error_code": exc.error_code or "SQL_VALIDATION_ERROR",
                "message": str(exc),
            },
        )

    @app.exception_handler(DatabaseException)
    async def _database_exception_handler(
        request: Request,
        exc: DatabaseException,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error_code": exc.error_code or "DATABASE_ERROR",
                "message": str(exc),
            },
        )

    @app.exception_handler(Talk2SQLException)
    async def _talk2sql_exception_handler(
        request: Request,
        exc: Talk2SQLException,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error_code": exc.error_code or "TALK2SQL_ERROR",
                "message": str(exc),
            },
        )

    @app.get("/health", response_model=HealthResponse)
    async def health(request: Request) -> HealthResponse:
        """Return API health and dependency readiness."""

        provider_manager = getattr(request.app.state, "provider_manager", None)
        engine = getattr(request.app.state, "engine", None)
        return HealthResponse(
            status="ok",
            environment=getattr(request.app.state, "environment", "development"),
            default_dialect=getattr(request.app.state, "default_dialect", "mysql"),
            startup_ready=bool(getattr(request.app.state, "startup_ready", False)),
            llm_ready=provider_manager is not None,
            database_ready=engine is not None,
        )

    @app.get("/api/datasets", response_model=DatasetsResponse)
    async def list_datasets(request: Request) -> DatasetsResponse:
        """Return allowlisted datasets and the currently active dataset."""

        registry: dict[str, dict[str, str]] = getattr(
            request.app.state, "dataset_registry", {}
        )
        active_dataset = getattr(request.app.state, "active_dataset", None)
        options = [
            DatasetOption(
                name=item["name"],
                label=item["label"],
                database=item.get("database"),
            )
            for item in registry.values()
        ]
        return DatasetsResponse(
            active_dataset=active_dataset,
            datasets=options,
        )

    @app.post("/api/dataset", response_model=DatasetSwitchResponse)
    async def switch_dataset(
        payload: DatasetSwitchRequest,
        request: Request,
    ) -> DatasetSwitchResponse:
        """Switch active dataset at runtime using cached metadata when available."""

        target = payload.dataset.strip()

        def _do_switch() -> tuple[bool, list[str]]:
            with _DATASET_LOCK:
                _apply_dataset_switch(request.app, target)
                engine = getattr(request.app.state, "engine", None)
                tables = _extract_table_names(request.app)
                return engine is not None, tables

        db_ready, tables = await asyncio.to_thread(_do_switch)

        return DatasetSwitchResponse(
            active_dataset=target,
            database_ready=db_ready,
            table_count=len(tables),
            tables=tables,
        )

    @app.get("/api/schema", response_model=SchemaOverviewResponse)
    async def get_schema(
        request: Request,
        query: str | None = Query(default=None),
        top_k: int = Query(default=5, ge=1, le=20),
        dataset: str | None = Query(default=None),
    ) -> SchemaOverviewResponse:
        """Return loaded database table names, schema summary, or semantic search context."""

        def _load_schema_state() -> tuple[bool, list[str], str | None, SchemaVectorStore | None]:
            with _DATASET_LOCK:
                if dataset and dataset.strip():
                    clean_ds = dataset.strip()
                    if clean_ds != getattr(request.app.state, "active_dataset", None):
                        _apply_dataset_switch(request.app, clean_ds)

                engine = getattr(request.app.state, "engine", None)
                formatted = getattr(request.app.state, "formatted_schema", None)
                vector_store: SchemaVectorStore | None = getattr(
                    request.app.state, "schema_vector_store", None
                )
                table_names = _extract_table_names(request.app)
                return engine is not None, table_names, formatted, vector_store

        db_ready, table_names, formatted, vector_store = await asyncio.to_thread(
            _load_schema_state
        )

        if query and query.strip() and vector_store is not None:
            retrieval = await asyncio.to_thread(
                vector_store.retrieve_relevant_schema,
                query=query.strip(),
                top_k=top_k,
            )
            matched_tables = retrieval.relevant_tables or table_names
            return SchemaOverviewResponse(
                database_ready=db_ready,
                table_count=len(matched_tables),
                tables=matched_tables,
                formatted_schema=retrieval.formatted_context,
            )

        return SchemaOverviewResponse(
            database_ready=db_ready,
            table_count=len(table_names),
            tables=table_names,
            formatted_schema=formatted,
        )

    @app.get("/api/history", response_model=QueryHistoryResponse)
    async def get_query_history(
        request: Request,
        dataset: str | None = Query(default=None),
    ) -> QueryHistoryResponse:
        """Return stored query history for a dataset thread."""

        target_dataset = (
            dataset
            or getattr(request.app.state, "active_dataset", None)
            or "default"
        ).strip()
        history_store: QueryHistoryVectorStore | None = getattr(
            request.app.state, "query_history_store", None
        )
        items = (
            await asyncio.to_thread(history_store.list_queries, target_dataset)
            if history_store
            else []
        )
        return QueryHistoryResponse(
            dataset=target_dataset,
            thread_name=target_dataset,
            count=len(items),
            items=[QueryHistoryItem(**item) for item in items],
        )

    @app.delete("/api/history", response_model=DeleteHistoryResponse)
    async def delete_query_history(
        request: Request,
        dataset: str | None = Query(default=None),
        all: bool = Query(default=False),
    ) -> DeleteHistoryResponse:
        """Delete stored query history for a dataset thread or across all datasets."""

        history_store: QueryHistoryVectorStore | None = getattr(
            request.app.state, "query_history_store", None
        )
        if all:
            deleted = (
                await asyncio.to_thread(history_store.delete_history, delete_all=True)
                if history_store
                else 0
            )
            return DeleteHistoryResponse(
                deleted_count=deleted,
                dataset=None,
                all_deleted=True,
            )

        target_dataset = (
            dataset
            or getattr(request.app.state, "active_dataset", None)
            or "default"
        ).strip()
        deleted = (
            await asyncio.to_thread(history_store.delete_history, dataset=target_dataset)
            if history_store
            else 0
        )
        return DeleteHistoryResponse(
            deleted_count=deleted,
            dataset=target_dataset,
            all_deleted=False,
        )

    @app.post("/api/query", response_model=QueryResponse)
    async def run_query(payload: QueryRequest, request: Request) -> QueryResponse:
        """Execute a natural language analytics query through the LangGraph pipeline."""

        request_id = str(uuid4())

        def _prepare_query() -> tuple[str, Talk2SQLGraphOrchestrator | None, QueryHistoryVectorStore | None]:
            with _DATASET_LOCK:
                target_dataset = (
                    payload.dataset
                    or getattr(request.app.state, "active_dataset", None)
                    or "default"
                ).strip()
                if payload.dataset and payload.dataset.strip():
                    clean_ds = payload.dataset.strip()
                    if clean_ds != getattr(request.app.state, "active_dataset", None):
                        _apply_dataset_switch(request.app, clean_ds)

                orchestrator: Talk2SQLGraphOrchestrator | None = getattr(
                    request.app.state, "orchestrator", None
                )
                history_store: QueryHistoryVectorStore | None = getattr(
                    request.app.state, "query_history_store", None
                )
                return target_dataset, orchestrator, history_store

        target_dataset, orchestrator, history_store = await asyncio.to_thread(
            _prepare_query
        )

        if orchestrator is None:
            return JSONResponse(
                status_code=503,
                content={
                    "request_id": request_id,
                    "error_code": "LLM_PROVIDER_UNAVAILABLE",
                    "message": "No LLM provider is configured or startup is still warming up.",
                },
            )  # type: ignore[return-value]

        initial_state: dict[str, Any] = {
            "request_id": request_id,
        }
        if payload.conversation_id:
            initial_state["conversation_id"] = payload.conversation_id
        if payload.max_retries is not None:
            initial_state["max_retries"] = payload.max_retries
        if payload.sample_rows is not None:
            initial_state["query_result"] = payload.sample_rows

        final_state = await asyncio.to_thread(
            orchestrator.invoke,
            user_question=payload.question,
            initial_state=initial_state,
        )

        rows = list(final_state.get("query_result") or [])
        status_val = str(final_state.get("status") or "unknown")
        intent_val = final_state.get("intent")
        gen_sql = final_state.get("generated_sql")
        val_sql = final_state.get("validated_sql")
        insights_list = list(final_state.get("insights") or [])
        charts_list = list(final_state.get("chart_data") or [])
        report_val = final_state.get("final_report")
        err_val = final_state.get("error")

        if history_store is not None:
            try:
                await asyncio.to_thread(
                    history_store.record_query,
                    dataset=target_dataset,
                    question=payload.question,
                    sql=val_sql or gen_sql,
                    status=status_val,
                    row_count=len(rows),
                    rows=rows,
                    insights=insights_list,
                    chart_data=charts_list,
                    final_report=report_val,
                    error=err_val,
                    intent=intent_val,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to record query history for dataset '%s' (%s).",
                    target_dataset,
                    type(exc).__name__,
                )

        return QueryResponse(
            request_id=request_id,
            status=status_val,
            intent=intent_val,
            generated_sql=gen_sql,
            validated_sql=val_sql,
            row_count=len(rows),
            rows=rows,
            insights=insights_list,
            chart_data=charts_list,
            final_report=report_val,
            error=err_val,
        )

    return app


app = create_app()