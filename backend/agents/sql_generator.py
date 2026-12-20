"""LLM-backed SQL generation and error-guided SQL refinement for Talk2SQL."""

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field

from backend.core.logging_config import get_logger
from backend.exceptions.custom_exceptions import (
    SQLValidationException,
    Talk2SQLException,
)
from backend.llm.provider_manager import ProviderManager
from backend.sql.sql_parser import SQLParser


class SQLGenerationOutput(BaseModel):
    """Structured SQL output produced by the SQL generator agent."""

    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1)
    explanation: str = Field(min_length=1)
    tables_used: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class SQLGenerationResult(BaseModel):
    """Complete result from a SQL generation attempt including provider metadata."""

    model_config = ConfigDict(extra="forbid")

    generation: SQLGenerationOutput
    raw_response: str = Field(min_length=1)
    provider_used: str | None = None
    model_used: str | None = None
    attempt_number: int = Field(default=1, ge=1)


class SQLGenerator:
    """Generate read-only SQL queries from natural language and database schema context."""

    _CODE_FENCE_PATTERN = re.compile(
        r"^\s*```(?:sql|json|mysql)?\s*\n?(.*?)\n?\s*```\s*$",
        flags=re.IGNORECASE | re.DOTALL,
    )

    def __init__(
        self,
        provider_manager: ProviderManager,
        default_dialect: str = "mysql",
        parser: SQLParser | None = None,
    ) -> None:
        """Initialize the SQL generator agent."""

        self._logger = get_logger("agents.sql_generator")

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
        self.parser = (
            parser
            if parser is not None
            else SQLParser(default_dialect=clean_dialect)
        )

        self._logger.info(
            "SQLGenerator initialized (default_dialect='%s').",
            self.default_dialect,
        )

    @classmethod
    def _extract_sql_from_text(cls, raw_text: str) -> str:
        """Strip Markdown code fences and whitespace to isolate SQL text."""

        if not isinstance(raw_text, str) or not raw_text.strip():
            raise SQLValidationException(
                "Generated SQL output is empty.",
                error_code="EMPTY_GENERATED_SQL",
            )

        candidate = raw_text.strip()
        match = cls._CODE_FENCE_PATTERN.match(candidate)
        if match:
            candidate = match.group(1).strip()

        if not candidate:
            raise SQLValidationException(
                "Generated SQL output contained no query text.",
                error_code="EMPTY_GENERATED_SQL",
            )

        return candidate

    @staticmethod
    def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
        """Attempt to parse a JSON object directly or from a fenced/braced substring."""

        cleaned = raw_text.strip()
        fence_match = SQLGenerator._CODE_FENCE_PATTERN.match(cleaned)
        if fence_match:
            cleaned = fence_match.group(1).strip()

        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                return parsed[0]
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

    def _parse_model_output(
        self,
        raw_text: str,
        tables_hint: list[str] | None = None,
    ) -> SQLGenerationOutput:
        """Parse structured JSON or plain SQL output into SQLGenerationOutput."""

        json_payload = self._extract_json_object(raw_text)
        fallback_tables = [
            t.strip() for t in (tables_hint or []) if isinstance(t, str) and t.strip()
        ]

        if json_payload is not None:
            raw_sql = json_payload.get("sql", "")
            clean_sql = self._extract_sql_from_text(str(raw_sql))

            explanation = str(json_payload.get("explanation") or "").strip()
            if not explanation:
                explanation = "Generated read-only SQL query for the requested analytics task."

            raw_tables = json_payload.get("tables_used")
            if isinstance(raw_tables, list):
                tables_used = [
                    str(item).strip()
                    for item in raw_tables
                    if isinstance(item, str) and item.strip()
                ]
            else:
                tables_used = fallback_tables

            raw_assumptions = json_payload.get("assumptions")
            assumptions = (
                [
                    str(item).strip()
                    for item in raw_assumptions
                    if isinstance(item, str) and item.strip()
                ]
                if isinstance(raw_assumptions, list)
                else []
            )

            raw_confidence = json_payload.get("confidence", 0.8)
            try:
                confidence = float(raw_confidence)
            except (TypeError, ValueError):
                confidence = 0.8
            confidence = max(0.0, min(1.0, confidence))

            return SQLGenerationOutput(
                sql=clean_sql,
                explanation=explanation,
                tables_used=tables_used,
                assumptions=assumptions,
                confidence=confidence,
            )

        clean_sql = self._extract_sql_from_text(raw_text)
        return SQLGenerationOutput(
            sql=clean_sql,
            explanation="Generated read-only SQL query from model output.",
            tables_used=fallback_tables,
            assumptions=[],
            confidence=0.7,
        )

    def _build_prompt(
        self,
        user_query: str,
        formatted_schema: str,
        dialect: str,
        query_plan: dict[str, Any] | None = None,
        join_hints: list[str] | None = None,
        error_feedback: str | None = None,
        previous_sql: str | None = None,
    ) -> str:
        """Assemble a deterministic SQL generation or retry-refinement prompt."""

        sections: list[str] = [
            f"Target SQL Dialect: {dialect.upper()}",
            "Rules:",
            "- Output ONLY a read-only SELECT or WITH query.",
            "- NEVER use INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, TRUNCATE, GRANT, REVOKE, or INTO OUTFILE/DUMPFILE.",
            "- Use ONLY table and column names present in the schema below.",
            "- Prefer explicit column names over SELECT *.",
            "- Wrap identifiers containing hyphens or spaces in backticks (e.g., `players-data`).",
            "- For human, player, team, city, or product name filters, DO NOT assume exact full-name equality when the database may store abbreviations (e.g., 'V Kohli' instead of 'Virat Kohli'). Use LIKE with wildcards such as `LOWER(col) LIKE LOWER('v%kohli%')` or `LOWER(col) LIKE LOWER('%kohli%')` when matching a full name.",
            "- Wrap numeric aggregations like SUM(...) in COALESCE(SUM(...), 0) so empty matches return 0 instead of NULL.",
            "- Inside the JSON `sql` string, use standard SQL single quotes without double-escaping them.",
            "- Return valid JSON with keys: sql, explanation, tables_used, assumptions, confidence.",
            "",
            "Database Schema:",
            formatted_schema.strip(),
        ]

        if query_plan:
            sections.extend(
                [
                    "",
                    "Query Plan Context:",
                    json.dumps(query_plan, indent=2, default=str),
                ]
            )

        if join_hints:
            clean_hints = [
                h.strip() for h in join_hints if isinstance(h, str) and h.strip()
            ]
            if clean_hints:
                sections.extend(
                    [
                        "",
                        "Suggested Join Paths:",
                        *[f"- {hint}" for hint in clean_hints],
                    ]
                )

        if previous_sql and previous_sql.strip():
            sections.extend(
                [
                    "",
                    "Previous SQL Attempt:",
                    self._extract_sql_from_text(previous_sql),
                ]
            )

        if error_feedback and error_feedback.strip():
            sections.extend(
                [
                    "",
                    "Validation / Execution Feedback to Fix:",
                    error_feedback.strip(),
                ]
            )

        sections.extend(
            [
                "",
                "User Question:",
                user_query.strip(),
            ]
        )

        return "\n".join(sections)

    @staticmethod
    def _coerce_content_to_text(content: Any) -> str:
        """Flatten LangChain string or list-of-blocks content into plain text."""

        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            return "".join(parts)
        return str(content or "")

    @staticmethod
    def _extract_provider_metadata(
        response: Any,
    ) -> tuple[str | None, str | None, str]:
        """Extract raw text, provider name, and model name from a provider response."""

        if isinstance(response, str):
            return None, None, response

        response_meta = getattr(response, "response_metadata", None)
        provider_name = (
            getattr(response, "provider", None)
            or getattr(response, "provider_name", None)
            or (response.get("provider") if isinstance(response, dict) else None)
            or (response_meta.get("provider") if isinstance(response_meta, dict) else None)
        )
        model_name = (
            getattr(response, "model", None)
            or getattr(response, "model_name", None)
            or (response.get("model") if isinstance(response, dict) else None)
            or (response_meta.get("model_name") if isinstance(response_meta, dict) else None)
        )
        raw_content = (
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

        raw_text = SQLGenerator._coerce_content_to_text(raw_content)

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
        return clean_provider, clean_model, raw_text

    def generate_sql(
        self,
        user_query: str,
        formatted_schema: str,
        dialect: str | None = None,
        query_plan: dict[str, Any] | None = None,
        join_hints: list[str] | None = None,
        error_feedback: str | None = None,
        previous_sql: str | None = None,
        attempt_number: int = 1,
        system_prompt: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> SQLGenerationResult:
        """Generate a SQL query via ProviderManager and return a structured result."""

        if not isinstance(user_query, str) or not user_query.strip():
            raise SQLValidationException(
                "user_query must be a non-empty string.",
                error_code="EMPTY_USER_QUERY",
            )

        if not isinstance(formatted_schema, str) or not formatted_schema.strip():
            raise SQLValidationException(
                "formatted_schema must be a non-empty string.",
                error_code="EMPTY_SCHEMA_CONTEXT",
            )

        if (
            isinstance(attempt_number, bool)
            or not isinstance(attempt_number, int)
            or attempt_number < 1
        ):
            raise SQLValidationException(
                "attempt_number must be an integer greater than or equal to 1.",
                error_code="INVALID_ATTEMPT_NUMBER",
            )

        target_dialect = (
            dialect.strip().lower()
            if isinstance(dialect, str) and dialect.strip()
            else self.default_dialect
        )

        prompt = self._build_prompt(
            user_query=user_query,
            formatted_schema=formatted_schema,
            dialect=target_dialect,
            query_plan=query_plan,
            join_hints=join_hints,
            error_feedback=error_feedback,
            previous_sql=previous_sql,
        )

        effective_system_prompt = (
            system_prompt.strip()
            if isinstance(system_prompt, str) and system_prompt.strip()
            else (
                "You are a precise SQL analytics engineer. Generate safe, "
                "read-only SQL queries strictly aligned with the provided schema."
            )
        )

        tables_hint: list[str] | None = None
        if isinstance(query_plan, dict):
            candidate_tables = query_plan.get("relevant_tables") or query_plan.get(
                "tables"
            )
            if isinstance(candidate_tables, list):
                tables_hint = [str(t) for t in candidate_tables if t is not None]

        try:
            messages = [
                SystemMessage(content=effective_system_prompt),
                HumanMessage(content=prompt),
            ]
            invoke_kwargs: dict[str, Any] = {}
            if temperature is not None:
                invoke_kwargs["temperature"] = temperature
            if max_tokens is not None:
                invoke_kwargs["max_tokens"] = max_tokens

            response = self.provider_manager.invoke(
                messages,
                **invoke_kwargs,
            )
        except SQLValidationException:
            raise
        except Talk2SQLException:
            self._logger.error(
                "ProviderManager failed during SQL generation (attempt=%d).",
                attempt_number,
            )
            raise
        except Exception as exc:
            self._logger.error(
                "Unexpected error calling ProviderManager: %s",
                type(exc).__name__,
            )
            raise Talk2SQLException(
                "Failed to generate SQL due to an unexpected LLM error.",
                error_details=exc,
                error_code="SQL_GENERATION_LLM_ERROR",
            ) from exc

        provider_used, model_used, raw_text = self._extract_provider_metadata(
            response
        )
        generation = self._parse_model_output(
            raw_text=raw_text,
            tables_hint=tables_hint,
        )

        result = SQLGenerationResult(
            generation=generation,
            raw_response=raw_text,
            provider_used=provider_used,
            model_used=model_used,
            attempt_number=attempt_number,
        )

        self._logger.info(
            "SQL generation complete (attempt=%d, provider=%s, tables=%d, confidence=%.2f).",
            result.attempt_number,
            result.provider_used or "unknown",
            len(result.generation.tables_used),
            result.generation.confidence,
        )
        return result