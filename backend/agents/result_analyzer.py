"""Data-backed query result analysis and chart recommendation agent for Talk2SQL."""

import json
import re
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from backend.core.logging_config import get_logger
from backend.exceptions.custom_exceptions import (
    SQLValidationException,
    Talk2SQLException,
)
from backend.llm.provider_manager import ProviderManager


class ChartRecommendation(BaseModel):
    """Suggested visualization configuration for a query result set."""

    model_config = ConfigDict(extra="forbid")

    chart_type: Literal["none", "bar", "line", "scatter", "pie", "table"] = "table"
    x_column: str | None = None
    y_column: str | None = None
    title: str | None = None
    reason: str = ""


class ResultAnalysisOutput(BaseModel):
    """Structured insights and visualization guidance derived from query rows."""

    model_config = ConfigDict(extra="forbid")

    executive_summary: str = Field(min_length=1)
    key_findings: list[str] = Field(default_factory=list)
    anomalies_or_notes: list[str] = Field(default_factory=list)
    chart_recommendation: ChartRecommendation = Field(
        default_factory=ChartRecommendation
    )


class ResultAnalysisResult(BaseModel):
    """Complete result from analyzing query rows including metadata."""

    model_config = ConfigDict(extra="forbid")

    analysis: ResultAnalysisOutput
    row_count: int = Field(ge=0)
    column_count: int = Field(ge=0)
    raw_response: str | None = None
    provider_used: str | None = None
    model_used: str | None = None


class ResultAnalyzer:
    """Analyze SQL result sets for insights, statistics, and chart recommendations."""

    _CODE_FENCE_PATTERN = re.compile(
        r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$",
        flags=re.IGNORECASE | re.DOTALL,
    )
    _TEMPORAL_NAME_TOKENS = (
        "date",
        "time",
        "month",
        "year",
        "week",
        "day",
        "quarter",
        "period",
        "timestamp",
    )
    _ALLOWED_CHART_TYPES: frozenset[str] = frozenset(
        {"none", "bar", "line", "scatter", "pie", "table"}
    )

    def __init__(
        self,
        provider_manager: ProviderManager | None = None,
        max_sample_rows: int = 25,
    ) -> None:
        """Initialize the result analyzer agent."""

        self._logger = get_logger("agents.result_analyzer")

        if provider_manager is not None and not isinstance(
            provider_manager, ProviderManager
        ):
            raise Talk2SQLException(
                "provider_manager must be a ProviderManager instance or None.",
                error_code="INVALID_PROVIDER_MANAGER",
            )

        if (
            isinstance(max_sample_rows, bool)
            or not isinstance(max_sample_rows, int)
            or max_sample_rows < 1
        ):
            raise SQLValidationException(
                "max_sample_rows must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_SAMPLE_ROWS",
            )

        self.provider_manager = provider_manager
        self.max_sample_rows = max_sample_rows

        self._logger.info(
            "ResultAnalyzer initialized (has_llm=%s, max_sample_rows=%d).",
            self.provider_manager is not None,
            self.max_sample_rows,
        )

    @staticmethod
    def _validate_inputs(
        columns: list[str],
        rows: list[dict[str, Any]],
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """Validate and normalize columns and rows inputs."""

        if (
            not isinstance(columns, list)
            or len(columns) == 0
            or not all(isinstance(c, str) and c.strip() for c in columns)
        ):
            raise SQLValidationException(
                "columns must be a non-empty list of column name strings.",
                error_code="INVALID_RESULT_COLUMNS",
            )

        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise SQLValidationException(
                "rows must be a list of dictionaries.",
                error_code="INVALID_RESULT_ROWS",
            )

        clean_columns = [c.strip() for c in columns]
        clean_rows = [dict(r) for r in rows]
        return clean_columns, clean_rows

    def _compute_column_profile(
        self,
        columns: list[str],
        rows: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Compute lightweight summary statistics per column using Pandas/NumPy."""

        if not columns:
            return {}

        df = pd.DataFrame(rows, columns=columns)
        profile: dict[str, dict[str, Any]] = {}

        for col in columns:
            series = df[col]
            null_count = int(series.isna().sum())
            non_null_series = series.dropna()
            non_null_count = int(len(non_null_series))

            try:
                distinct_count = int(non_null_series.nunique(dropna=True))
            except TypeError:
                distinct_count = int(
                    len({str(v) for v in non_null_series.tolist()})
                )

            numeric_series = pd.to_numeric(non_null_series, errors="coerce").dropna()
            is_numeric = (
                non_null_count > 0
                and len(numeric_series) == non_null_count
                and not pd.api.types.is_bool_dtype(non_null_series)
            )

            col_info: dict[str, Any] = {
                "kind": "numeric" if is_numeric else "categorical_or_text",
                "non_null_count": non_null_count,
                "null_count": null_count,
                "distinct_count": distinct_count,
            }

            if is_numeric and len(numeric_series) > 0:
                arr = numeric_series.to_numpy(dtype=float)
                col_info["min"] = float(np.min(arr))
                col_info["max"] = float(np.max(arr))
                col_info["mean"] = round(float(np.mean(arr)), 4)
                col_info["sum"] = round(float(np.sum(arr)), 4)

            profile[col] = col_info

        return profile

    @classmethod
    def _is_temporal_column(cls, col_name: str) -> bool:
        """Heuristically identify date/time/period column names."""

        lowered = col_name.lower()
        return any(token in lowered for token in cls._TEMPORAL_NAME_TOKENS)

    def _heuristic_chart_recommendation(
        self,
        columns: list[str],
        rows: list[dict[str, Any]],
        profile: dict[str, dict[str, Any]],
    ) -> ChartRecommendation:
        """Select a sensible default visualization from result shape and types."""

        if not rows or not columns:
            return ChartRecommendation(
                chart_type="none",
                x_column=None,
                y_column=None,
                title=None,
                reason="No rows returned to visualize.",
            )

        if len(rows) == 1 and len(columns) <= 2:
            return ChartRecommendation(
                chart_type="table",
                x_column=columns[0],
                y_column=columns[1] if len(columns) > 1 else None,
                title="Query Summary",
                reason="Single-row result is clearest as a table or summary card.",
            )

        numeric_cols = [
            col for col in columns if profile.get(col, {}).get("kind") == "numeric"
        ]
        non_numeric_cols = [
            col
            for col in columns
            if profile.get(col, {}).get("kind") != "numeric"
        ]

        if non_numeric_cols and numeric_cols:
            x_col = non_numeric_cols[0]
            y_col = numeric_cols[0]
            if self._is_temporal_column(x_col):
                return ChartRecommendation(
                    chart_type="line",
                    x_column=x_col,
                    y_column=y_col,
                    title=f"{y_col} over {x_col}",
                    reason="Temporal x-axis with numeric metric suits a line trend.",
                )
            distinct_x = profile.get(x_col, {}).get("distinct_count", 0)
            y_min = profile.get(y_col, {}).get("min", 0.0)
            if 2 <= distinct_x <= 6 and isinstance(y_min, (int, float)) and y_min >= 0:
                return ChartRecommendation(
                    chart_type="pie",
                    x_column=x_col,
                    y_column=y_col,
                    title=f"{y_col} share by {x_col}",
                    reason="Small number of non-negative categories suits a pie breakdown.",
                )
            return ChartRecommendation(
                chart_type="bar",
                x_column=x_col,
                y_column=y_col,
                title=f"{y_col} by {x_col}",
                reason="Categorical dimension with numeric value suits a bar chart.",
            )

        if len(numeric_cols) >= 2:
            return ChartRecommendation(
                chart_type="scatter",
                x_column=numeric_cols[0],
                y_column=numeric_cols[1],
                title=f"{numeric_cols[1]} vs {numeric_cols[0]}",
                reason="Two numeric columns allow comparing correlation or distribution.",
            )

        return ChartRecommendation(
            chart_type="table",
            x_column=columns[0],
            y_column=numeric_cols[0] if numeric_cols else None,
            title="Query Results",
            reason="Tabular layout best presents the returned columns.",
        )

    @staticmethod
    def _build_deterministic_fallback(
        user_query: str | None,
        columns: list[str],
        rows: list[dict[str, Any]],
        profile: dict[str, dict[str, Any]],
        truncated: bool,
        chart_rec: ChartRecommendation,
    ) -> ResultAnalysisOutput:
        """Build factual summary, findings, and notes without requiring an LLM."""

        row_total = len(rows)
        if row_total == 0:
            summary = (
                f"No matching rows were returned for '{user_query.strip()}'."
                if user_query and user_query.strip()
                else "No matching rows were returned by the query."
            )
            notes = ["Result set is empty (0 rows)."]
            if truncated:
                notes.append("Query output was marked as truncated.")
            return ResultAnalysisOutput(
                executive_summary=summary,
                key_findings=[],
                anomalies_or_notes=notes,
                chart_recommendation=chart_rec,
            )

        summary = (
            f"Returned {row_total} row(s) across {len(columns)} column(s) "
            f"({', '.join(columns[:4])}{'...' if len(columns) > 4 else ''})."
        )
        if user_query and user_query.strip():
            summary = f"{summary} Addressed question: '{user_query.strip()}'."

        findings: list[str] = [f"Total rows inspected: {row_total}."]
        notes: list[str] = []

        for col in columns:
            stats = profile.get(col, {})
            nulls = stats.get("null_count", 0)
            if nulls > 0:
                notes.append(f"Column '{col}' has {nulls} null value(s).")
            if stats.get("kind") == "numeric":
                findings.append(
                    f"Numeric '{col}': min={stats.get('min')}, max={stats.get('max')}, "
                    f"avg={stats.get('mean')}, sum={stats.get('sum')}."
                )

        if truncated:
            notes.append(
                "Results were truncated to the maximum row limit; totals reflect returned rows only."
            )

        return ResultAnalysisOutput(
            executive_summary=summary,
            key_findings=findings[:6],
            anomalies_or_notes=notes,
            chart_recommendation=chart_rec,
        )

    @classmethod
    def _extract_json_object(cls, raw_text: str) -> dict[str, Any] | None:
        """Extract a JSON object from raw LLM output if present."""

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
        """Normalize a list into clean non-empty strings."""

        if not isinstance(value, list):
            return []
        return [
            str(item).strip()
            for item in value
            if isinstance(item, (str, int, float)) and str(item).strip()
        ]

    def _parse_llm_analysis(
        self,
        raw_text: str,
        fallback: ResultAnalysisOutput,
    ) -> ResultAnalysisOutput:
        """Parse LLM JSON response into ResultAnalysisOutput or fall back safely."""

        payload = self._extract_json_object(raw_text)
        if payload is None:
            return fallback

        summary = str(payload.get("executive_summary") or "").strip()
        if not summary:
            summary = fallback.executive_summary

        findings = self._clean_string_list(payload.get("key_findings"))
        if not findings:
            findings = fallback.key_findings

        notes = self._clean_string_list(payload.get("anomalies_or_notes"))
        if not notes:
            notes = fallback.anomalies_or_notes

        raw_chart = payload.get("chart_recommendation")
        chart_rec = fallback.chart_recommendation
        if isinstance(raw_chart, dict):
            ctype = str(raw_chart.get("chart_type") or "").strip().lower()
            if ctype not in self._ALLOWED_CHART_TYPES:
                ctype = fallback.chart_recommendation.chart_type

            x_col = raw_chart.get("x_column")
            y_col = raw_chart.get("y_column")
            title = raw_chart.get("title")
            reason = raw_chart.get("reason")

            chart_rec = ChartRecommendation(
                chart_type=ctype,  # type: ignore[arg-type]
                x_column=str(x_col).strip() if isinstance(x_col, str) and x_col.strip() else fallback.chart_recommendation.x_column,
                y_column=str(y_col).strip() if isinstance(y_col, str) and y_col.strip() else fallback.chart_recommendation.y_column,
                title=str(title).strip() if isinstance(title, str) and title.strip() else fallback.chart_recommendation.title,
                reason=str(reason).strip() if isinstance(reason, str) and reason.strip() else fallback.chart_recommendation.reason,
            )

        return ResultAnalysisOutput(
            executive_summary=summary,
            key_findings=findings,
            anomalies_or_notes=notes,
            chart_recommendation=chart_rec,
        )

    def _build_prompt(
        self,
        user_query: str | None,
        sql: str | None,
        columns: list[str],
        sample_rows: list[dict[str, Any]],
        profile: dict[str, dict[str, Any]],
        total_rows: int,
        truncated: bool,
    ) -> str:
        """Build a structured prompt for summarizing query results."""

        sections: list[str] = [
            "Task: Analyze the SQL query result rows and provide concise business insights.",
            "Return valid JSON with keys: executive_summary, key_findings, anomalies_or_notes, chart_recommendation.",
            "Allowed chart_type values: none, bar, line, scatter, pie, table.",
            f"Total Rows Returned: {total_rows}",
            f"Truncated: {truncated}",
            f"Columns: {', '.join(columns)}",
        ]

        if user_query and user_query.strip():
            sections.extend(["", "User Question:", user_query.strip()])

        if sql and sql.strip():
            sections.extend(["", "Executed SQL:", sql.strip()])

        sections.extend(
            [
                "",
                "Column Profile:",
                json.dumps(profile, indent=2, default=str),
                "",
                f"Sample Rows (up to {len(sample_rows)}):",
                json.dumps(sample_rows, indent=2, default=str),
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

    def analyze_results(
        self,
        columns: list[str],
        rows: list[dict[str, Any]],
        user_query: str | None = None,
        sql: str | None = None,
        truncated: bool = False,
        use_llm: bool = True,
        system_prompt: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ResultAnalysisResult:
        """Analyze tabular SQL results and return structured findings and chart advice."""

        clean_columns, clean_rows = self._validate_inputs(columns, rows)
        profile = self._compute_column_profile(clean_columns, clean_rows)
        chart_rec = self._heuristic_chart_recommendation(
            clean_columns,
            clean_rows,
            profile,
        )
        fallback = self._build_deterministic_fallback(
            user_query=user_query,
            columns=clean_columns,
            rows=clean_rows,
            profile=profile,
            truncated=bool(truncated),
            chart_rec=chart_rec,
        )

        raw_response_str: str | None = None
        provider_used: str | None = None
        model_used: str | None = None
        final_analysis = fallback

        if use_llm and self.provider_manager is not None and clean_rows:
            sample_rows = clean_rows[: self.max_sample_rows]
            prompt = self._build_prompt(
                user_query=user_query,
                sql=sql,
                columns=clean_columns,
                sample_rows=sample_rows,
                profile=profile,
                total_rows=len(clean_rows),
                truncated=bool(truncated),
            )
            effective_system = (
                system_prompt.strip()
                if isinstance(system_prompt, str) and system_prompt.strip()
                else (
                    "You are a sharp data analyst. Summarize query results accurately "
                    "using only the provided rows and statistics."
                )
            )
            try:
                call_kwargs: dict[str, Any] = {
                    "prompt": prompt,
                    "system_prompt": effective_system,
                }
                if temperature is not None:
                    call_kwargs["temperature"] = temperature
                if max_tokens is not None:
                    call_kwargs["max_tokens"] = max_tokens

                response = self.provider_manager.generate(**call_kwargs)
                provider_used, model_used, raw_text = self._extract_provider_metadata(
                    response
                )
                if raw_text.strip():
                    raw_response_str = raw_text
                    final_analysis = self._parse_llm_analysis(raw_text, fallback)
            except Talk2SQLException as exc:
                self._logger.warning(
                    "LLM analysis skipped due to provider error (%s); using deterministic summary.",
                    exc.error_code,
                )
            except Exception as exc:
                self._logger.warning(
                    "Unexpected error during LLM result analysis (%s); using deterministic summary.",
                    type(exc).__name__,
                )

        result = ResultAnalysisResult(
            analysis=final_analysis,
            row_count=len(clean_rows),
            column_count=len(clean_columns),
            raw_response=raw_response_str,
            provider_used=provider_used,
            model_used=model_used,
        )

        self._logger.info(
            "Result analysis complete (rows=%d, cols=%d, chart=%s).",
            result.row_count,
            result.column_count,
            result.analysis.chart_recommendation.chart_type,
        )
        return result