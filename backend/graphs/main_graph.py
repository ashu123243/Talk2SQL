"""LangGraph workflow orchestrating Talk2SQL planning, SQL, execution, and analytics."""

from typing import Any

from langgraph.graph import END, StateGraph

from backend.agents.query_planner import QueryPlanner
from backend.agents.result_analyzer import ResultAnalyzer
from backend.agents.sql_explainer import SQLExplainer
from backend.agents.sql_generator import SQLGenerator
from backend.agents.visualization_agent import VisualizationAgent
from backend.core.logging_config import get_logger
from backend.database.engine import DatabaseEngine
from backend.database.relationship_analyzer import RelationshipAnalysis
from backend.database.schema_extractor import DatabaseSchema
from backend.exceptions.custom_exceptions import (
    DatabaseException,
    SQLValidationException,
    Talk2SQLException,
)
from backend.llm.provider_manager import ProviderManager
from backend.sql.sql_executor import SQLExecutor
from backend.sql.sql_parser import SQLParser
from backend.sql.sql_security import SQLSecurityChecker
from backend.sql.sql_validator import SQLValidator
from backend.state.graph_state import GraphState
from backend.vectorstore.query_history_store import QueryHistoryVectorStore
from backend.vectorstore.schema_vector_store import SchemaVectorStore


def _format_similar_queries_block(similar_items: list[dict[str, Any]]) -> str:
    """Format similar past queries into a compact reference block."""

    if not similar_items:
        return ""

    lines: list[str] = [
        "SIMILAR PAST QUERIES IN THIS DATASET (reference only; adapt to current request):"
    ]
    for idx, item in enumerate(similar_items, start=1):
        q = str(item.get("question") or "").strip()
        sql = str(item.get("sql") or "").strip()
        if not q and not sql:
            continue
        lines.append(f"{idx}. Question: {q}")
        if sql:
            lines.append(f"   SQL: {sql}")
    return "\n".join(lines) if len(lines) > 1 else ""


class Talk2SQLGraphOrchestrator:
    """Build and execute the Talk2SQL LangGraph workflow over GraphState."""

    def __init__(
        self,
        provider_manager: ProviderManager,
        engine: DatabaseEngine | None = None,
        database_schema: DatabaseSchema | None = None,
        relationship_analysis: RelationshipAnalysis | None = None,
        formatted_schema: str | None = None,
        schema_vector_store: SchemaVectorStore | None = None,
        schema_top_k: int = 5,
        default_dialect: str = "mysql",
        max_retries: int = 2,
        max_rows: int = 500,
        query_history_store: QueryHistoryVectorStore | None = None,
        active_dataset: str | None = None,
        similar_query_top_k: int = 3,
    ) -> None:
        """Initialize workflow agents, SQL pipeline components, and graph settings."""

        self._logger = get_logger("graphs.main_graph")

        if not isinstance(provider_manager, ProviderManager):
            raise Talk2SQLException(
                "provider_manager must be a valid ProviderManager instance.",
                error_code="INVALID_PROVIDER_MANAGER",
            )

        if engine is not None and not isinstance(engine, DatabaseEngine):
            raise DatabaseException(
                "engine must be a valid DatabaseEngine instance or None.",
                error_code="INVALID_DATABASE_ENGINE",
            )

        if (
            isinstance(max_retries, bool)
            or not isinstance(max_retries, int)
            or max_retries < 0
        ):
            raise SQLValidationException(
                "max_retries must be a non-negative integer.",
                error_code="INVALID_MAX_RETRIES",
            )

        if (
            isinstance(schema_top_k, bool)
            or not isinstance(schema_top_k, int)
            or schema_top_k < 1
        ):
            raise SQLValidationException(
                "schema_top_k must be a positive integer.",
                error_code="INVALID_SCHEMA_TOP_K",
            )

        clean_dialect = (
            default_dialect.strip().lower()
            if isinstance(default_dialect, str) and default_dialect.strip()
            else "mysql"
        )

        self.provider_manager = provider_manager
        self.engine = engine
        self.database_schema = database_schema
        self.relationship_analysis = relationship_analysis
        self.formatted_schema = formatted_schema
        self.schema_vector_store = schema_vector_store
        self.schema_top_k = schema_top_k
        self.default_dialect = clean_dialect
        self.max_retries = max_retries
        self.query_history_store = query_history_store
        self.active_dataset = active_dataset
        self.similar_query_top_k = max(1, int(similar_query_top_k or 3))

        self.parser = SQLParser(default_dialect=clean_dialect)
        self.security_checker = SQLSecurityChecker(default_dialect=clean_dialect)
        self.validator = SQLValidator(
            default_dialect=clean_dialect,
            parser=self.parser,
            security_checker=self.security_checker,
        )
        self.executor = (
            SQLExecutor(
                engine=engine,
                validator=self.validator,
                default_dialect=clean_dialect,
                max_rows=max_rows,
                enforce_validation=False,
            )
            if engine is not None
            else None
        )

        self.query_planner = QueryPlanner(provider_manager=provider_manager)
        self.sql_generator = SQLGenerator(
            provider_manager=provider_manager,
            default_dialect=clean_dialect,
            parser=self.parser,
        )
        self.sql_explainer = SQLExplainer(
            provider_manager=provider_manager,
            default_dialect=clean_dialect,
            parser=self.parser,
        )
        self.result_analyzer = ResultAnalyzer(provider_manager=provider_manager)
        self.visualization_agent = VisualizationAgent()

        self._logger.info(
            "Talk2SQLGraphOrchestrator initialized (dialect='%s', max_retries=%d, has_engine=%s, has_vector_store=%s, has_history_store=%s).",
            self.default_dialect,
            self.max_retries,
            self.executor is not None,
            self.schema_vector_store is not None,
            self.query_history_store is not None,
        )

    def _retrieve_similar_queries(self, question: str) -> list[dict[str, Any]]:
        """Retrieve semantically similar past queries for the active dataset."""

        target_ds = (self.active_dataset or "").strip()
        if (
            self.query_history_store is None
            or not target_ds
            or not (question or "").strip()
        ):
            return []
        try:
            return self.query_history_store.search_similar_queries(
                dataset=target_ds,
                query=question.strip(),
                top_k=self.similar_query_top_k,
            )
        except Exception as exc:
            self._logger.warning(
                "Query history vector lookup skipped for dataset '%s': %s",
                target_ds,
                type(exc).__name__,
            )
            return []

    def _resolve_schema_text(self, state: GraphState) -> str:
        """Obtain formatted schema text from retrieved snapshot, config, or DB schema."""

        base_text = "Default relational database schema."
        snapshot = state.get("schema_snapshot")
        if isinstance(snapshot, dict):
            snap_formatted = snapshot.get("formatted_schema")
            if isinstance(snap_formatted, str) and snap_formatted.strip():
                base_text = snap_formatted.strip()
            else:
                tables = snapshot.get("tables")
                if isinstance(tables, dict):
                    lines: list[str] = []
                    for tbl_name, tbl_info in tables.items():
                        cols = (
                            tbl_info.get("columns", [])
                            if isinstance(tbl_info, dict)
                            else []
                        )
                        col_names = [
                            c.get("name", str(c)) if isinstance(c, dict) else str(c)
                            for c in cols
                        ]
                        lines.append(f"TABLE {tbl_name}: {', '.join(col_names)}")
                    if lines:
                        base_text = "\n".join(lines)
                elif snapshot:
                    base_text = str(snapshot)
        elif self.formatted_schema and self.formatted_schema.strip():
            base_text = self.formatted_schema.strip()
        elif self.database_schema is not None:
            table_names = [
                getattr(t, "table_name", str(t))
                for t in getattr(self.database_schema, "tables", [])
            ]
            if table_names:
                base_text = "Tables: " + ", ".join(table_names)

        similar_items = state.get("similar_queries")
        if isinstance(similar_items, list) and similar_items:
            history_block = _format_similar_queries_block(similar_items)
            if history_block:
                return f"{base_text}\n\n{history_block}"

        return base_text

    def retrieve_schema_node(self, state: GraphState) -> dict[str, Any]:
        """Retrieve relevant schema chunks and similar past queries before planning."""

        question = (state.get("user_question") or "").strip()
        self._logger.info("Running retrieve_schema_node.")
        similar_queries = self._retrieve_similar_queries(question)

        if self.schema_vector_store is not None and question:
            try:
                retrieval = self.schema_vector_store.retrieve_relevant_schema(
                    query=question,
                    top_k=self.schema_top_k,
                )
                if retrieval.formatted_context.strip():
                    existing_tables = list(state.get("relevant_tables") or [])
                    merged_tables = list(existing_tables)
                    for tbl in retrieval.relevant_tables:
                        if tbl not in merged_tables:
                            merged_tables.append(tbl)

                    return {
                        "relevant_tables": merged_tables,
                        "similar_queries": similar_queries,
                        "schema_snapshot": {
                            "formatted_schema": retrieval.formatted_context,
                            "retrieved_tables": retrieval.relevant_tables,
                            "document_count": len(retrieval.documents),
                        },
                        "status": "schema_retrieved",
                        "next_step": "plan_query",
                    }
            except Exception as exc:
                self._logger.warning(
                    "SchemaVectorStore retrieval failed, using fallback schema: %s",
                    type(exc).__name__,
                )

        fallback_schema = self._resolve_schema_text(
            {**state, "similar_queries": similar_queries}
        )
        return {
            "similar_queries": similar_queries,
            "schema_snapshot": {
                "formatted_schema": fallback_schema,
                "retrieved_tables": list(state.get("relevant_tables") or []),
                "document_count": 0,
            },
            "status": "schema_resolved",
            "next_step": "plan_query",
        }

    def plan_query_node(self, state: GraphState) -> dict[str, Any]:
        """Plan intent, relevant tables, metrics, dimensions, and filters."""

        question = state.get("user_question", "")
        self._logger.info("Running plan_query_node.")

        plan_result = self.query_planner.plan(user_question=question)
        plan_dict = (
            plan_result.model_dump()
            if hasattr(plan_result, "model_dump")
            else dict(plan_result)
        )

        merged_tables: list[str] = []
        for tbl in list(state.get("relevant_tables") or []) + list(
            plan_dict.get("relevant_tables") or []
        ):
            if tbl and tbl not in merged_tables:
                merged_tables.append(tbl)

        return {
            "intent": str(plan_dict.get("intent") or "analytics"),
            "query_plan": plan_dict,
            "relevant_tables": merged_tables,
            "required_metrics": list(
                plan_dict.get("metrics") or plan_dict.get("required_metrics") or []
            ),
            "required_dimensions": list(
                plan_dict.get("dimensions") or plan_dict.get("required_dimensions") or []
            ),
            "filters": list(plan_dict.get("filters") or []),
            "retry_count": int(state.get("retry_count") or 0),
            "max_retries": int(
                state.get("max_retries")
                if state.get("max_retries") is not None
                else self.max_retries
            ),
            "status": "planned",
            "next_step": "generate_sql",
        }

    def generate_sql_node(self, state: GraphState) -> dict[str, Any]:
        """Generate or refine SQL using QueryPlanner context and any prior feedback."""

        question = state.get("user_question", "")
        schema_text = self._resolve_schema_text(state)
        retry_count = int(state.get("retry_count") or 0)
        attempt_number = retry_count + 1
        previous_sql = state.get("generated_sql")
        error_feedback = state.get("retry_reason") or None
        if not error_feedback and state.get("validation_errors"):
            error_feedback = "; ".join(state["validation_errors"])
        elif not error_feedback and state.get("execution_error"):
            error_feedback = state["execution_error"]

        self._logger.info("Running generate_sql_node (attempt=%d).", attempt_number)

        gen_result = self.sql_generator.generate_sql(
            user_query=question,
            formatted_schema=schema_text,
            dialect=self.default_dialect,
            query_plan=state.get("query_plan"),
            error_feedback=error_feedback,
            previous_sql=previous_sql if retry_count > 0 else None,
            attempt_number=attempt_number,
        )

        return {
            "generated_sql": gen_result.generation.sql,
            "validated_sql": "",
            "sql_valid": False,
            "validation_errors": [],
            "execution_error": None,
            "confidence_score": gen_result.generation.confidence,
            "status": "sql_generated",
            "next_step": "validate_sql",
        }

    def validate_sql_node(self, state: GraphState) -> dict[str, Any]:
        """Validate generated SQL for read-only safety and schema/join validity."""

        sql = state.get("generated_sql", "")
        self._logger.info("Running validate_sql_node.")

        try:
            self.security_checker.enforce_read_only(sql, dialect=self.default_dialect)
        except (SQLValidationException, Talk2SQLException) as exc:
            msg = str(exc)
            return {
                "sql_valid": False,
                "validated_sql": "",
                "validation_errors": [msg],
                "retry_reason": msg,
                "status": "sql_invalid",
                "next_step": "retry_or_fail",
            }

        if self.database_schema is not None:
            val_result = self.validator.validate_sql(
                sql=sql,
                database_schema=self.database_schema,
                relationship_analysis=self.relationship_analysis,
                dialect=self.default_dialect,
            )
            if not val_result.is_valid:
                errs = [err.message for err in val_result.errors] or [
                    "SQL schema validation failed."
                ]
                return {
                    "sql_valid": False,
                    "validated_sql": "",
                    "validation_errors": errs,
                    "retry_reason": "; ".join(errs),
                    "status": "sql_invalid",
                    "next_step": "retry_or_fail",
                }
            normalized = val_result.normalized_sql or sql
        else:
            parsed = self.parser.parse(sql, dialect=self.default_dialect)
            normalized = parsed.normalized_sql

        return {
            "sql_valid": True,
            "validated_sql": normalized,
            "validation_errors": [],
            "retry_reason": "",
            "status": "sql_validated",
            "next_step": "execute_sql",
        }

    def execute_sql_node(self, state: GraphState) -> dict[str, Any]:
        """Execute validated SQL via SQLExecutor or accept pre-supplied rows."""

        sql = state.get("validated_sql") or state.get("generated_sql", "")
        self._logger.info("Running execute_sql_node.")

        if self.executor is None:
            pre_rows = list(state.get("query_result") or [])
            return {
                "query_result": pre_rows,
                "execution_time": float(state.get("execution_time") or 0.0),
                "execution_metrics": {
                    "row_count": len(pre_rows),
                    "truncated": False,
                    "mode": "offline_or_prepopulated",
                },
                "execution_error": None,
                "status": "executed",
                "next_step": "analyze",
            }

        try:
            exec_res = self.executor.execute(
                sql=sql,
                database_schema=self.database_schema,
                relationship_analysis=self.relationship_analysis,
                dialect=self.default_dialect,
            )
            return {
                "query_result": exec_res.rows,
                "execution_time": exec_res.execution_time_ms / 1000.0,
                "execution_metrics": {
                    "columns": exec_res.columns,
                    "row_count": exec_res.row_count,
                    "truncated": exec_res.truncated,
                    "execution_time_ms": exec_res.execution_time_ms,
                },
                "execution_error": None,
                "status": "executed",
                "next_step": "analyze",
            }
        except (DatabaseException, SQLValidationException, Talk2SQLException) as exc:
            err_msg = str(exc)
            self._logger.warning("execute_sql_node failed: %s", err_msg)
            return {
                "execution_error": err_msg,
                "retry_reason": err_msg,
                "status": "execution_failed",
                "next_step": "retry_or_fail",
            }

    def increment_retry_node(self, state: GraphState) -> dict[str, Any]:
        """Increment retry counter before looping back to generate_sql."""

        next_retry = int(state.get("retry_count") or 0) + 1
        self._logger.info("Incrementing retry_count to %d.", next_retry)
        return {
            "retry_count": next_retry,
            "status": "retrying",
            "next_step": "generate_sql",
        }

    def analyze_and_visualize_node(self, state: GraphState) -> dict[str, Any]:
        """Explain SQL, analyze returned rows, and render Matplotlib/Seaborn chart."""

        question = state.get("user_question", "")
        sql = state.get("validated_sql") or state.get("generated_sql", "")
        rows = list(state.get("query_result") or [])
        metrics = state.get("execution_metrics") or {}
        columns = list(metrics.get("columns") or [])
        if not columns and rows:
            columns = list(rows[0].keys())
        if not columns:
            columns = ["result"]

        self._logger.info("Running analyze_and_visualize_node (rows=%d).", len(rows))

        explanation_text = ""
        try:
            exp_res = self.sql_explainer.explain_sql(
                sql=sql,
                user_query=question,
                formatted_schema=self._resolve_schema_text(state),
                dialect=self.default_dialect,
                row_count=len(rows),
            )
            explanation_text = exp_res.explanation.summary
        except Exception as exc:
            self._logger.warning("SQLExplainer fallback triggered: %s", type(exc).__name__)
            explanation_text = f"Executed read-only query returning {len(rows)} row(s)."

        analysis_res = self.result_analyzer.analyze_results(
            columns=columns,
            rows=rows,
            user_query=question,
            sql=sql,
            truncated=bool(metrics.get("truncated", False)),
            use_llm=True,
        )

        vis_res = self.visualization_agent.from_recommendation(
            columns=columns,
            rows=rows,
            recommendation=analysis_res.analysis.chart_recommendation,
        )

        chart_items: list[dict[str, Any]] = []
        if vis_res.renderable and vis_res.chart_payload:
            chart_entry = dict(vis_res.chart_payload)
            if vis_res.image_base64:
                chart_entry["image_base64"] = vis_res.image_base64
            chart_items.append(chart_entry)

        summary_line = analysis_res.analysis.executive_summary
        insights_list = list(analysis_res.analysis.key_findings)
        report_parts = [
            f"Summary: {summary_line}",
            f"SQL Explanation: {explanation_text}",
        ]
        if insights_list:
            report_parts.append("Key Findings: " + " | ".join(insights_list))

        return {
            "analysis_result": analysis_res.model_dump(),
            "chart_data": chart_items,
            "insights": insights_list,
            "verification_passed": True,
            "verification_warnings": list(analysis_res.analysis.anomalies_or_notes),
            "final_report": "\n".join(report_parts),
            "report_status": "completed",
            "status": "completed",
            "next_step": "end",
            "error": None,
        }

    def finalize_error_node(self, state: GraphState) -> dict[str, Any]:
        """Set final error and report state when retries are exhausted or fatal error hits."""

        reason = (
            state.get("retry_reason")
            or state.get("execution_error")
            or "; ".join(state.get("validation_errors") or [])
            or state.get("error")
            or "Workflow failed without a specific error message."
        )
        self._logger.error("Finalizing workflow error: %s", reason)
        return {
            "verification_passed": False,
            "final_report": f"Unable to complete request: {reason}",
            "report_status": "failed",
            "status": "failed",
            "next_step": "end",
            "error": reason,
        }

    @staticmethod
    def _route_after_validation(state: GraphState) -> str:
        """Route to execute_sql if valid, retry if budget remains, else error."""

        if state.get("sql_valid"):
            return "execute_sql"
        retry_count = int(state.get("retry_count") or 0)
        max_retries = int(
            state.get("max_retries")
            if state.get("max_retries") is not None
            else 2
        )
        if retry_count < max_retries:
            return "increment_retry"
        return "finalize_error"

    @staticmethod
    def _route_after_execution(state: GraphState) -> str:
        """Route to analysis on success, or retry/error if execution failed."""

        if not state.get("execution_error"):
            return "analyze_and_visualize"
        retry_count = int(state.get("retry_count") or 0)
        max_retries = int(
            state.get("max_retries")
            if state.get("max_retries") is not None
            else 2
        )
        if retry_count < max_retries:
            return "increment_retry"
        return "finalize_error"

    def build_graph(self):
        """Construct and compile the Talk2SQL LangGraph StateGraph."""

        builder = StateGraph(GraphState)

        builder.add_node("retrieve_schema", self.retrieve_schema_node)
        builder.add_node("plan_query", self.plan_query_node)
        builder.add_node("generate_sql", self.generate_sql_node)
        builder.add_node("validate_sql", self.validate_sql_node)
        builder.add_node("execute_sql", self.execute_sql_node)
        builder.add_node("increment_retry", self.increment_retry_node)
        builder.add_node("analyze_and_visualize", self.analyze_and_visualize_node)
        builder.add_node("finalize_error", self.finalize_error_node)

        builder.set_entry_point("retrieve_schema")
        builder.add_edge("retrieve_schema", "plan_query")
        builder.add_edge("plan_query", "generate_sql")
        builder.add_edge("generate_sql", "validate_sql")

        builder.add_conditional_edges(
            "validate_sql",
            self._route_after_validation,
            {
                "execute_sql": "execute_sql",
                "increment_retry": "increment_retry",
                "finalize_error": "finalize_error",
            },
        )

        builder.add_conditional_edges(
            "execute_sql",
            self._route_after_execution,
            {
                "analyze_and_visualize": "analyze_and_visualize",
                "increment_retry": "increment_retry",
                "finalize_error": "finalize_error",
            },
        )

        builder.add_edge("increment_retry", "generate_sql")
        builder.add_edge("analyze_and_visualize", END)
        builder.add_edge("finalize_error", END)

        return builder.compile()

    def invoke(
        self,
        user_question: str,
        initial_state: dict[str, Any] | None = None,
    ) -> GraphState:
        """Run the compiled LangGraph workflow for a user question."""

        if not isinstance(user_question, str) or not user_question.strip():
            raise SQLValidationException(
                "user_question must be a non-empty string.",
                error_code="EMPTY_USER_QUERY",
            )

        graph = self.build_graph()
        state_input: dict[str, Any] = dict(initial_state or {})
        state_input["user_question"] = user_question.strip()
        state_input.setdefault("retry_count", 0)
        state_input.setdefault("max_retries", self.max_retries)

        final_state = graph.invoke(state_input)  # type: ignore[arg-type]
        return final_state  # type: ignore[return-value]


def build_main_graph(
    provider_manager: ProviderManager,
    engine: DatabaseEngine | None = None,
    database_schema: DatabaseSchema | None = None,
    relationship_analysis: RelationshipAnalysis | None = None,
    formatted_schema: str | None = None,
    schema_vector_store: SchemaVectorStore | None = None,
    schema_top_k: int = 5,
    default_dialect: str = "mysql",
    max_retries: int = 2,
    max_rows: int = 500,
    query_history_store: QueryHistoryVectorStore | None = None,
    active_dataset: str | None = None,
    similar_query_top_k: int = 3,
):
    """Convenience factory returning a compiled LangGraph workflow."""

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
        similar_query_top_k=similar_query_top_k,
    )
    return orchestrator.build_graph()