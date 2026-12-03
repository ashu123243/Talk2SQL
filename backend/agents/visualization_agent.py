"""Matplotlib and Seaborn visualization builder agent for Talk2SQL query results."""

import base64
from datetime import date, datetime
from decimal import Decimal
import io
import json
from typing import Any, Literal

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field
import seaborn as sns

from backend.agents.result_analyzer import ChartRecommendation
from backend.core.logging_config import get_logger
from backend.exceptions.custom_exceptions import (
    SQLValidationException,
    Talk2SQLException,
)

ChartType = Literal["none", "bar", "line", "scatter", "pie", "table"]


class VisualizationSpec(BaseModel):
    """Configuration specification for rendering a result visualization."""

    model_config = ConfigDict(extra="forbid")

    chart_type: ChartType = "table"
    x_column: str | None = None
    y_column: str | None = None
    series_column: str | None = None
    title: str | None = None
    max_points: int = Field(default=200, ge=1)


class VisualizationResult(BaseModel):
    """Structured visualization output using Matplotlib/Seaborn and base64 PNG."""

    model_config = ConfigDict(extra="forbid")

    renderable: bool
    chart_type: ChartType
    title: str = Field(min_length=1)
    x_column: str | None = None
    y_column: str | None = None
    points_plotted: int = Field(default=0, ge=0)
    image_base64: str | None = None
    chart_payload: dict[str, Any] | None = None
    notes: list[str] = Field(default_factory=list)


class VisualizationAgent:
    """Build Matplotlib/Seaborn charts and tabular renders from SQL result rows."""

    _ALLOWED_CHART_TYPES: frozenset[str] = frozenset(
        {"none", "bar", "line", "scatter", "pie", "table"}
    )

    def __init__(self, default_max_points: int = 200) -> None:
        """Initialize the visualization agent."""

        self._logger = get_logger("agents.visualization_agent")
        self.default_max_points = self._validate_max_points(default_max_points)
        sns.set_theme(style="whitegrid")

        self._logger.info(
            "VisualizationAgent initialized with matplotlib/seaborn (default_max_points=%d).",
            self.default_max_points,
        )

    @staticmethod
    def _validate_max_points(max_points: int) -> int:
        """Validate maximum plotted data points."""

        if (
            isinstance(max_points, bool)
            or not isinstance(max_points, int)
            or max_points < 1
        ):
            raise SQLValidationException(
                "max_points must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_POINTS",
            )
        return max_points

    @staticmethod
    def _validate_data_inputs(
        columns: list[str],
        rows: list[dict[str, Any]],
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """Validate columns and rows inputs."""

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

    @classmethod
    def _normalize_chart_type(cls, chart_type: str) -> ChartType:
        """Validate and normalize requested chart type."""

        if not isinstance(chart_type, str) or not chart_type.strip():
            raise SQLValidationException(
                "chart_type must be a non-empty string.",
                error_code="INVALID_CHART_TYPE",
            )
        normalized = chart_type.strip().lower()
        if normalized not in cls._ALLOWED_CHART_TYPES:
            raise SQLValidationException(
                f"Unsupported chart_type '{chart_type}'. Allowed: {sorted(cls._ALLOWED_CHART_TYPES)}.",
                error_code="INVALID_CHART_TYPE",
            )
        return normalized  # type: ignore[return-value]

    @staticmethod
    def _to_json_primitive(value: Any) -> Any:
        """Convert NumPy/Pandas/date/Decimal values into JSON-safe primitives."""

        if value is None:
            return None
        if isinstance(value, (np.bool_, bool)):
            return bool(value)
        if isinstance(value, (np.integer, int)):
            return int(value)
        if isinstance(value, (np.floating, float)):
            return None if np.isnan(value) or np.isinf(value) else float(value)
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, (datetime, date, pd.Timestamp)):
            return value.isoformat()
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        try:
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            pass
        return value

    @staticmethod
    def _match_column(
        requested: str | None,
        columns: list[str],
    ) -> str | None:
        """Resolve a requested column name against available columns (case-insensitive)."""

        if not requested or not isinstance(requested, str):
            return None
        target = requested.strip()
        if not target:
            return None
        if target in columns:
            return target
        lowered_map = {col.lower(): col for col in columns}
        return lowered_map.get(target.lower())

    def _resolve_axes(
        self,
        columns: list[str],
        rows: list[dict[str, Any]],
        chart_type: ChartType,
        x_column: str | None,
        y_column: str | None,
    ) -> tuple[str | None, str | None, list[str]]:
        """Resolve x and y columns for the requested chart type."""

        notes: list[str] = []
        if chart_type in {"none", "table"}:
            return None, None, notes

        df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
        numeric_cols: list[str] = []
        non_numeric_cols: list[str] = []

        for col in columns:
            series = df[col].dropna() if not df.empty else pd.Series(dtype=object)
            converted = pd.to_numeric(series, errors="coerce").dropna()
            if (
                len(series) > 0
                and len(converted) == len(series)
                and not pd.api.types.is_bool_dtype(series)
            ):
                numeric_cols.append(col)
            else:
                non_numeric_cols.append(col)

        resolved_x = self._match_column(x_column, columns)
        if x_column and resolved_x is None:
            notes.append(f"Requested x_column '{x_column}' not found; selecting fallback.")

        if resolved_x is None:
            if chart_type == "scatter":
                resolved_x = numeric_cols[0] if numeric_cols else columns[0]
            else:
                resolved_x = non_numeric_cols[0] if non_numeric_cols else columns[0]

        resolved_y = self._match_column(y_column, columns)
        if y_column and resolved_y is None:
            notes.append(f"Requested y_column '{y_column}' not found; selecting fallback.")

        if resolved_y is None:
            if chart_type == "scatter" and len(numeric_cols) >= 2:
                resolved_y = (
                    numeric_cols[1] if numeric_cols[1] != resolved_x else numeric_cols[0]
                )
            elif numeric_cols:
                resolved_y = (
                    numeric_cols[0]
                    if numeric_cols[0] != resolved_x
                    else (numeric_cols[1] if len(numeric_cols) > 1 else numeric_cols[0])
                )
            elif len(columns) > 1:
                resolved_y = columns[1] if columns[1] != resolved_x else columns[0]
            else:
                resolved_y = resolved_x

        return resolved_x, resolved_y, notes

    def _render_matplotlib_seaborn(
        self,
        chart_type: ChartType,
        title: str,
        x_col: str | None,
        y_col: str | None,
        series_col: str | None,
        sampled_rows: list[dict[str, Any]],
        columns: list[str],
    ) -> tuple[str | None, dict[str, Any] | None, bool, int]:
        """Render a figure with Matplotlib/Seaborn and return base64 PNG + payload."""

        if not sampled_rows or chart_type == "none":
            return None, None, False, 0

        normalized_rows = [
            {col: self._to_json_primitive(r.get(col)) for col in columns}
            for r in sampled_rows
        ]
        df = pd.DataFrame(normalized_rows, columns=columns)
        points_plotted = len(df)
        matched_series = self._match_column(series_col, columns)
        hue_arg = (
            matched_series
            if matched_series and matched_series not in {x_col, y_col}
            else None
        )

        fig, ax = plt.subplots(figsize=(8.0, 4.5), dpi=120)

        try:
            if chart_type == "table":
                ax.axis("off")
                display_rows = df.fillna("").astype(str).values.tolist()
                tbl = ax.table(
                    cellText=display_rows,
                    colLabels=columns,
                    loc="center",
                )
                tbl.auto_set_font_size(False)
                tbl.set_fontsize(8)
                tbl.scale(1.0, 1.25)
                ax.set_title(title)
            elif chart_type == "pie":
                assert x_col is not None and y_col is not None
                pie_df = df.copy()
                pie_df[y_col] = pd.to_numeric(pie_df[y_col], errors="coerce").fillna(0.0)
                labels = pie_df[x_col].fillna("Other").astype(str).tolist()
                values = pie_df[y_col].clip(lower=0.0).tolist()
                ax.pie(values, labels=labels, autopct="%1.1f%%", startangle=140)
                ax.set_title(title)
            elif chart_type == "bar":
                assert x_col is not None and y_col is not None
                plot_df = df.copy()
                plot_df[y_col] = pd.to_numeric(plot_df[y_col], errors="coerce")
                sns.barplot(data=plot_df, x=x_col, y=y_col, hue=hue_arg, ax=ax)
                ax.set_title(title)
                ax.tick_params(axis="x", rotation=25)
            elif chart_type == "line":
                assert x_col is not None and y_col is not None
                plot_df = df.copy()
                plot_df[y_col] = pd.to_numeric(plot_df[y_col], errors="coerce")
                sns.lineplot(
                    data=plot_df,
                    x=x_col,
                    y=y_col,
                    hue=hue_arg,
                    marker="o",
                    ax=ax,
                )
                ax.set_title(title)
                ax.tick_params(axis="x", rotation=25)
            elif chart_type == "scatter":
                assert x_col is not None and y_col is not None
                plot_df = df.copy()
                plot_df[x_col] = pd.to_numeric(plot_df[x_col], errors="coerce")
                plot_df[y_col] = pd.to_numeric(plot_df[y_col], errors="coerce")
                sns.scatterplot(data=plot_df, x=x_col, y=y_col, hue=hue_arg, ax=ax)
                ax.set_title(title)

            fig.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format="png", bbox_inches="tight")
            buf.seek(0)
            b64_str = base64.b64encode(buf.read()).decode("ascii")
        finally:
            plt.close(fig)

        raw_payload = {
            "engine": "matplotlib+seaborn",
            "chart_type": chart_type,
            "title": title,
            "x_column": x_col,
            "y_column": y_col,
            "series_column": hue_arg,
            "points_plotted": points_plotted,
        }
        safe_payload = json.loads(json.dumps(raw_payload, default=self._to_json_primitive))
        return b64_str, safe_payload, True, points_plotted

    def build_visualization(
        self,
        columns: list[str],
        rows: list[dict[str, Any]],
        chart_type: str = "table",
        x_column: str | None = None,
        y_column: str | None = None,
        series_column: str | None = None,
        title: str | None = None,
        max_points: int | None = None,
    ) -> VisualizationResult:
        """Build a Matplotlib/Seaborn visualization result from tabular query rows."""

        clean_columns, clean_rows = self._validate_data_inputs(columns, rows)
        normalized_type = self._normalize_chart_type(chart_type)
        effective_max_points = (
            self._validate_max_points(max_points)
            if max_points is not None
            else self.default_max_points
        )

        clean_title = (
            title.strip()
            if isinstance(title, str) and title.strip()
            else f"{normalized_type.capitalize()} View"
        )

        notes: list[str] = []
        if not clean_rows:
            notes.append("No data rows available to render a visualization.")
            result = VisualizationResult(
                renderable=False,
                chart_type="none",
                title=clean_title,
                x_column=None,
                y_column=None,
                points_plotted=0,
                image_base64=None,
                chart_payload=None,
                notes=notes,
            )
            self._logger.info(
                "Visualization skipped due to empty rows (title='%s').",
                clean_title,
            )
            return result

        sampled_rows = clean_rows[:effective_max_points]
        if len(clean_rows) > effective_max_points:
            notes.append(
                f"Plotted first {effective_max_points} of {len(clean_rows)} rows."
            )

        resolved_x, resolved_y, axis_notes = self._resolve_axes(
            columns=clean_columns,
            rows=sampled_rows,
            chart_type=normalized_type,
            x_column=x_column,
            y_column=y_column,
        )
        notes.extend(axis_notes)

        try:
            b64_png, payload, renderable, plotted = self._render_matplotlib_seaborn(
                chart_type=normalized_type,
                title=clean_title,
                x_col=resolved_x,
                y_col=resolved_y,
                series_col=series_column,
                sampled_rows=sampled_rows,
                columns=clean_columns,
            )
        except SQLValidationException:
            raise
        except Exception as exc:
            self._logger.error(
                "Failed to build Matplotlib/Seaborn figure: %s",
                type(exc).__name__,
            )
            raise Talk2SQLException(
                "Failed to construct Matplotlib/Seaborn visualization figure.",
                error_details=exc,
                error_code="VISUALIZATION_BUILD_ERROR",
            ) from exc

        result = VisualizationResult(
            renderable=renderable,
            chart_type=normalized_type,
            title=clean_title,
            x_column=resolved_x,
            y_column=resolved_y,
            points_plotted=plotted,
            image_base64=b64_png,
            chart_payload=payload,
            notes=notes,
        )

        self._logger.info(
            "Visualization built (type=%s, renderable=%s, points=%d).",
            result.chart_type,
            result.renderable,
            result.points_plotted,
        )
        return result

    def from_recommendation(
        self,
        columns: list[str],
        rows: list[dict[str, Any]],
        recommendation: ChartRecommendation | dict[str, Any],
        series_column: str | None = None,
        max_points: int | None = None,
    ) -> VisualizationResult:
        """Build a visualization directly from a ChartRecommendation object or dict."""

        if isinstance(recommendation, ChartRecommendation):
            rec_data = recommendation.model_dump()
        elif isinstance(recommendation, dict):
            rec_data = recommendation
        else:
            raise SQLValidationException(
                "recommendation must be a ChartRecommendation instance or dictionary.",
                error_code="INVALID_CHART_RECOMMENDATION",
            )

        return self.build_visualization(
            columns=columns,
            rows=rows,
            chart_type=str(rec_data.get("chart_type") or "table"),
            x_column=rec_data.get("x_column"),
            y_column=rec_data.get("y_column"),
            series_column=series_column,
            title=rec_data.get("title"),
            max_points=max_points,
        )