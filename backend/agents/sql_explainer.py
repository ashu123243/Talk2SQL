"""Plain-language SQL explanation agent for Talk2SQL."""

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logging_config import get_logger
from backend.exceptions.custom_exceptions import (
    SQLValidationException,
    Talk2SQLException,
)
from backend.llm.provider_manager import ProviderManager
from backend.sql.sql_parser import ParsedSQLResult, SQLParser


class SQLExplanationOutput(BaseModel):
    """Structured explanation of a SQL query's behavior and assumptions."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1)
    step_by_step: list[str] = Field(default_factory=list)
    tables_referenced: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)


class SQLExplanationResult(BaseModel):
    """Complete result from explaining a SQL query including provider metadata."""

    model_config = ConfigDict(extra="forbid")

    explanation: SQLExplanationOutput
    raw_response: str = Field(min_length=1)
    provider_used: str | None = None
    model_used: str | None = None


class SQLExplainer:
    """Generate human-readable explanations for SQL queries using ProviderManager."""

    _CODE_FENCE_PATTERN = re.compile(
        r"^\s*```(?:json|sql)?\s*\n?(.*?)\n?\s*```\s*$",
        flags=re.IGNORECASE | re.DOTALL,
    )

    def __init__(
        self,
        provider_manager: ProviderManager,
        default_dialect: str = "mysql",
        parser: SQLParser | None = None,
    ) -> None:
        """Initialize the SQL explainer agent."""

        self._logger = get_logger("agents.sql_explainer")

        if not isinstance(provider_manager, ProviderManager):
            raise Talk2SQLException(
                "provider_manager must be a valid ProviderManager instance.",
                error_code="INVALID_PROVIDER_MANAGER",
            )

        if not isinstance(default_dialect, str) or not default_dialect.strip():
            raise SQLValidationException(
                "default_dialect must be a non-empty string.",
                error_code="INVALID_SQL_DIALECT",
            )

        if parser is not None and not isinstance(parser, SQLParser):
            raise SQLValidationException(
                "parser must be a valid SQLParser instance or None.",
                error_code="INVALID_SQL_PARSER",
            )

        clean_dialect = default_dialect.strip().lower()
        self.provider_manager = provider_manager
        self.default_dialect = clean_dialect
        self.parser = parser if parser is not None else SQLParser(
            default_dialect=clean_dialect
        )

        self._logger.info(
            "SQLExplainer initialized (default_dialect='%s').",
            self.default_dialect,
        )

    @classmethod
    def _extract_json_object(cls, raw_text: str) -> dict[str, Any] | None:
        """Extract a JSON object directly or from Markdown fences / braces."""

        if not isinstance(raw_text, str) or not raw_text.strip():
            return None

        cleaned = raw_text.strip()
        fence_match = cls._CODE_FENCE_PATTERN.match(cleaned)
        if fence_match:
            cleaned = fence_match.group(1).strip()

        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        start_idx = cleaned.find("{")
        end_idx = cleaned.rfind("}")
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            snippet = cleaned[start_idx : end_idx + 1]
            try:
                parsed = json.loads(snippet)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return None

        return None

    @staticmethod
    def _clean_string_list(value: Any) -> list[str]:
        """Normalize an arbitrary list value into non-empty trimmed strings."""

        if not isinstance(value, list):
            return []
        return [
            str(item).strip()
            for item in value
            if isinstance(item, (str, int, float)) and str(item).strip()
        ]

    @staticmethod
    def _fallback_steps_from_ast(parsed_sql: ParsedSQLResult | None) -> list[str]:
        """Derive basic explanation steps from parsed SQL AST metadata."""

        if parsed_sql is None:
            return []

        steps: list[str] = []
        if parsed_sql.tables:
            names = ", ".join(t.table_name for t in parsed_sql.tables)
            steps.append(f"Reads data from table(s): {names}.")
        if parsed_sql.has_joins:
            steps.append("Joins multiple tables to combine related records.")
        if parsed_sql.has_aggregations:
            steps.append("Computes aggregate metrics or grouped summaries.")
        if parsed_sql.limit_value is not None:
            steps.append(f"Limits returned rows to {parsed_sql.limit_value}.")
        return steps

    def _parse_explanation_output(
        self,
        raw_text: str,
        parsed_sql: ParsedSQLResult | None,
    ) -> SQLExplanationOutput:
        """Convert JSON or plain-text model output into SQLExplanationOutput."""

        if not isinstance(raw_text, str) or not raw_text.strip():
            raise Talk2SQLException(
                "LLM returned an empty SQL explanation.",
                error_code="EMPTY_SQL_EXPLANATION",
            )

        ast_tables = (
            [t.table_name for t in parsed_sql.tables if not t.is_cte]
            if parsed_sql is not None
            else []
        )
        json_payload = self._extract_json_object(raw_text)

        if json_payload is not None:
            summary = str(json_payload.get("summary") or "").strip()
            if not summary:
                summary = "Explains the SQL query logic and returned fields."

            steps = self._clean_string_list(json_payload.get("step_by_step"))
            if not steps:
                steps = self._fallback_steps_from_ast(parsed_sql)

            tables_ref = self._clean_string_list(json_payload.get("tables_referenced"))
            if not tables_ref:
                tables_ref = ast_tables

            caveats = self._clean_string_list(json_payload.get("caveats"))

            return SQLExplanationOutput(
                summary=summary,
                step_by_step=steps,
                tables_referenced=tables_ref,
                caveats=caveats,
            )

        plain_text = raw_text.strip()
        first_line = plain_text.splitlines()[0].strip() if plain_text else ""
        summary = first_line if first_line else plain_text
        steps = self._fallback_steps_from_ast(parsed_sql)
        if not steps and len(plain_text.splitlines()) > 1:
            steps = [
                line.strip(" -*\t")
                for line in plain_text.splitlines()[1:]
                if line.strip(" -*\t")
            ]

        return SQLExplanationOutput(
            summary=summary,
            step_by_step=steps,
            tables_referenced=ast_tables,
            caveats=[],
        )

    def _build_prompt(
        self,
        sql: str,
        dialect: str,
        user_query: str | None = None,
        formatted_schema: str | None = None,
        parsed_sql: ParsedSQLResult | None = None,
        row_count: int | None = None,
    ) -> str:
        """Assemble a structured prompt for explaining a SQL query."""

        sections: list[str] = [
            f"SQL Dialect: {dialect.upper()}",
            "Task: Explain the following SQL query clearly for a business/analytics user.",
            "Return valid JSON with keys: summary, step_by_step, tables_referenced, caveats.",
            "",
            "SQL Query:",
            sql.strip(),
        ]

        if user_query and user_query.strip():
            sections.extend(
                [
                    "",
                    "Original User Question:",
                    user_query.strip(),
                ]
            )

        if row_count is not None:
            sections.extend(
                [
                    "",
                    f"Rows Returned: {row_count}",
                ]
            )

        if parsed_sql is not None:
            ast_summary = {
                "statement_type": parsed_sql.statement_type,
                "tables": [t.table_name for t in parsed_sql.tables],
                "has_joins": parsed_sql.has_joins,
                "has_aggregations": parsed_sql.has_aggregations,
                "limit": parsed_sql.limit_value,
            }
            sections.extend(
                [
                    "",
                    "Parsed Query Metadata:",
                    json.dumps(ast_summary, indent=2),
                ]
            )

        if formatted_schema and formatted_schema.strip():
            sections.extend(
                [
                    "",
                    "Schema Reference:",
                    formatted_schema.strip(),
                ]
            )

        return "\n".join(sections)

    @staticmethod
    def _extract_provider_metadata(
        response: Any,
    ) -> tuple[str | None, str | None, str]:
        """Extract provider name, model name, and raw text from a provider response."""

        if isinstance(response, str):
            return None, None, response

        provider_name = (
            getattr(response, "provider", None)
            or getattr(response, "provider_name", None)
            or (response.get("provider") if isinstance(response, dict) else None)
        )
        model_name = (
            getattr(response, "model", None)
            or getattr(response, "model_name", None)
            or (response.get("model") if isinstance(response, dict) else None)
        )
        raw_text = (
            getattr(response, "content", None)
            if hasattr(response, "content")
            else getattr(response, "text", None)
            if hasattr(response, "text")
            else (
                response.get("content") or response.get("text") or ""
                if isinstance(response, dict)
                else str(response)
            )
        )

        clean_provider = (
            str(provider_name).strip()
            if isinstance(provider_name, str) and provider_name.strip()
            else None
        )
        clean_model = (
            str(model_name).strip()
            if isinstance(model_name, str) and model_name.strip()
            else None
        )
        return clean_provider, clean_model, str(raw_text or "")

    def explain_sql(
        self,
        sql: str,
        user_query: str | None = None,
        formatted_schema: str | None = None,
        dialect: str | None = None,
        row_count: int | None = None,
        system_prompt: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> SQLExplanationResult:
        """Explain a SQL query via ProviderManager and return a structured result."""

        if not isinstance(sql, str) or not sql.strip():
            raise SQLValidationException(
                "SQL query must be a non-empty string.",
                error_code="EMPTY_SQL_QUERY",
            )

        if row_count is not None and (
            isinstance(row_count, bool)
            or not isinstance(row_count, int)
            or row_count < 0
        ):
            raise SQLValidationException(
                "row_count must be a non-negative integer when provided.",
                error_code="INVALID_ROW_COUNT",
            )

        target_dialect = (
            dialect.strip().lower()
            if isinstance(dialect, str) and dialect.strip()
            else self.default_dialect
        )

        parsed_sql: ParsedSQLResult | None = None
        try:
            parsed_sql = self.parser.parse(sql, dialect=target_dialect)
        except SQLValidationException:
            self._logger.debug(
                "Proceeding with explanation despite SQL parser note for dialect '%s'.",
                target_dialect,
            )

        prompt = self._build_prompt(
            sql=sql,
            dialect=target_dialect,
            user_query=user_query,
            formatted_schema=formatted_schema,
            parsed_sql=parsed_sql,
            row_count=row_count,
        )

        effective_system_prompt = (
            system_prompt.strip()
            if isinstance(system_prompt, str) and system_prompt.strip()
            else (
                "You are a clear data analytics assistant. Explain SQL queries "
                "accurately in plain language without inventing facts."
            )
        )

        try:
            call_kwargs: dict[str, Any] = {
                "prompt": prompt,
                "system_prompt": effective_system_prompt,
            }
            if temperature is not None:
                call_kwargs["temperature"] = temperature
            if max_tokens is not None:
                call_kwargs["max_tokens"] = max_tokens

            response = self.provider_manager.generate(**call_kwargs)
        except SQLValidationException:
            raise
        except Talk2SQLException:
            self._logger.error("ProviderManager failed during SQL explanation.")
            raise
        except Exception as exc:
            self._logger.error(
                "Unexpected error calling ProviderManager during explanation: %s",
                type(exc).__name__,
            )
            raise Talk2SQLException(
                "Failed to explain SQL due to an unexpected LLM error.",
                error_details=exc,
                error_code="SQL_EXPLANATION_LLM_ERROR",
            ) from exc

        provider_used, model_used, raw_text = self._extract_provider_metadata(
            response
        )
        explanation = self._parse_explanation_output(
            raw_text=raw_text,
            parsed_sql=parsed_sql,
        )

        result = SQLExplanationResult(
            explanation=explanation,
            raw_response=raw_text,
            provider_used=provider_used,
            model_used=model_used,
        )

        self._logger.info(
            "SQL explanation complete (provider=%s, steps=%d, caveats=%d).",
            result.provider_used or "unknown",
            len(result.explanation.step_by_step),
            len(result.explanation.caveats),
        )
        return result