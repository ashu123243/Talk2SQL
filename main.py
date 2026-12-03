"""FastAPI entry point for Talk2SQL natural-language-to-SQL analytics."""

from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.config import settings
from backend.core.logging_config import configure_logging, get_logger
from backend.database.engine import DatabaseEngine
from backend.database.metadata_manager import MetadataManager
from backend.exceptions.custom_exceptions import (
    DatabaseException,
    SQLValidationException,
    Talk2SQLException,
)
from backend.graphs.main_graph import Talk2SQLGraphOrchestrator
from backend.llm.provider_manager import ProviderManager
from backend.vectorstore.schema_vector_store import SchemaVectorStore

logger = get_logger("api.main")


class QueryRequest(BaseModel):
    """Request payload for running a natural language analytics query."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1)
    conversation_id: str | None = None
    max_retries: int | None = Field(default=None, ge=0, le=5)
    sample_rows: list[dict[str, Any]] | None = None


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
    llm_ready: bool
    database_ready: bool


class SchemaOverviewResponse(BaseModel):
    """Schema metadata summary response."""

    model_config = ConfigDict(extra="forbid")

    database_ready: bool
    table_count: int
    tables: list[str]
    formatted_schema: str | None = None


def _build_runtime_services() -> dict[str, Any]:
    """Initialize settings, LLM provider manager, optional DB/metadata, vector store, and graph."""

    default_dialect = str(getattr(settings, "sql_dialect", "mysql") or "mysql").lower()
    environment = "development" if getattr(settings, "debug", False) else "production"
    max_retries = int(getattr(settings, "max_sql_retries", 2) or 2)
    max_rows = int(getattr(settings, "max_query_rows", 500) or 500)
    schema_top_k = int(getattr(settings, "schema_top_k", 5) or 5)

    provider_manager: ProviderManager | None = None
    try:
        provider_manager = ProviderManager()
        logger.info("ProviderManager initialized for Talk2SQL API.")
    except Exception as exc:
        logger.warning(
            "ProviderManager unavailable at startup: %s",
            type(exc).__name__,
        )

    engine: DatabaseEngine | None = None
    metadata_manager: MetadataManager | None = None
    database_schema = None
    relationship_analysis = None
    formatted_schema: str | None = None

    try:
        engine = DatabaseEngine()
        metadata_manager = MetadataManager(engine=engine)
        bundle = metadata_manager.get_metadata()
        database_schema = getattr(bundle, "schema", None)
        relationship_analysis = getattr(bundle, "relationships", None)
        formatted_schema = getattr(bundle, "formatted_schema", None)
        logger.info("DatabaseEngine and MetadataManager initialized.")
    except Exception as exc:
        logger.warning(
            "Database metadata not loaded at startup (%s); running without live DB.",
            type(exc).__name__,
        )
        if engine is not None:
            try:
                engine.dispose()
            except Exception:
                pass
            engine = None

    schema_vector_store: SchemaVectorStore | None = None
    if database_schema is not None:
        try:
            persist_dir = getattr(settings, "chroma_persist_dir", "data/chroma_schema")
            collection_name = getattr(settings, "chroma_collection_name", "talk2sql_schema")
            schema_vector_store = SchemaVectorStore(
                persist_directory=persist_dir,
                collection_name=collection_name,
            )
            schema_vector_store.index_schema(
                database_schema=database_schema,
                relationship_analysis=relationship_analysis,
                reset_existing=True,
            )
            logger.info("SchemaVectorStore indexed at startup.")
        except Exception as exc:
            logger.warning(
                "SchemaVectorStore unavailable at startup (%s); continuing without vector store.",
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
        )

    return {
        "environment": environment,
        "default_dialect": default_dialect,
        "provider_manager": provider_manager,
        "engine": engine,
        "metadata_manager": metadata_manager,
        "database_schema": database_schema,
        "formatted_schema": formatted_schema,
        "schema_vector_store": schema_vector_store,
        "orchestrator": orchestrator,
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage FastAPI startup and shutdown resources."""

    configure_logging()
    logger.info("Starting Talk2SQL FastAPI application.")
    services = _build_runtime_services()
    for key, value in services.items():
        setattr(app.state, key, value)

    try:
        yield
    finally:
        logger.info("Shutting down Talk2SQL FastAPI application.")
        engine = getattr(app.state, "engine", None)
        if engine is not None:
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
        allow_origins=["*"],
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
            llm_ready=provider_manager is not None,
            database_ready=engine is not None,
        )

    @app.get("/api/schema", response_model=SchemaOverviewResponse)
    async def get_schema(
        request: Request,
        query: str | None = Query(default=None),
        top_k: int = Query(default=5, ge=1, le=20),
    ) -> SchemaOverviewResponse:
        """Return loaded database table names, schema summary, or semantic search context."""

        engine = getattr(request.app.state, "engine", None)
        db_schema = getattr(request.app.state, "database_schema", None)
        formatted = getattr(request.app.state, "formatted_schema", None)
        vector_store: SchemaVectorStore | None = getattr(
            request.app.state, "schema_vector_store", None
        )

        table_names: list[str] = []
        if db_schema is not None:
            raw_tables = getattr(db_schema, "tables", [])
            if isinstance(raw_tables, dict):
                table_names = list(raw_tables.keys())
            elif isinstance(raw_tables, list):
                table_names = [
                    getattr(t, "table_name", str(t)) for t in raw_tables
                ]

        if query and query.strip() and vector_store is not None:
            retrieval = vector_store.retrieve_relevant_schema(
                query=query.strip(),
                top_k=top_k,
            )
            matched_tables = retrieval.relevant_tables or table_names
            return SchemaOverviewResponse(
                database_ready=engine is not None,
                table_count=len(matched_tables),
                tables=matched_tables,
                formatted_schema=retrieval.formatted_context,
            )

        return SchemaOverviewResponse(
            database_ready=engine is not None,
            table_count=len(table_names),
            tables=table_names,
            formatted_schema=formatted,
        )

    @app.post("/api/query", response_model=QueryResponse)
    async def run_query(payload: QueryRequest, request: Request) -> QueryResponse:
        """Execute a natural language analytics query through the LangGraph pipeline."""

        request_id = str(uuid4())
        orchestrator: Talk2SQLGraphOrchestrator | None = getattr(
            request.app.state, "orchestrator", None
        )

        if orchestrator is None:
            return JSONResponse(
                status_code=503,
                content={
                    "request_id": request_id,
                    "error_code": "LLM_PROVIDER_UNAVAILABLE",
                    "message": "No LLM provider is configured to run Talk2SQL queries.",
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

        final_state = orchestrator.invoke(
            user_question=payload.question,
            initial_state=initial_state,
        )

        rows = list(final_state.get("query_result") or [])
        return QueryResponse(
            request_id=request_id,
            status=str(final_state.get("status") or "unknown"),
            intent=final_state.get("intent"),
            generated_sql=final_state.get("generated_sql"),
            validated_sql=final_state.get("validated_sql"),
            row_count=len(rows),
            rows=rows,
            insights=list(final_state.get("insights") or []),
            chart_data=list(final_state.get("chart_data") or []),
            final_report=final_state.get("final_report"),
            error=final_state.get("error"),
        )

    return app


app = create_app()