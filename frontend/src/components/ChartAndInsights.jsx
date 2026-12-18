/**
 * Client-side chart type switcher and query insights panel.
 */

import React, { useEffect, useMemo, useState } from "react";

const CHART_OPTIONS = [
  { id: "none", label: "None" },
  { id: "bar", label: "Bar" },
  { id: "horizontal_bar", label: "Horizontal Bar" },
  { id: "line", label: "Line" },
  { id: "area", label: "Area" },
  { id: "pie", label: "Pie" },
  { id: "donut", label: "Donut" },
  { id: "scatter", label: "Scatter" },
  { id: "histogram", label: "Histogram" },
];

const PALETTE = [
  "#6D4AFF",
  "#3B82F6",
  "#16A34A",
  "#F59E0B",
  "#8B5CF6",
  "#0EA5E9",
  "#14B8A6",
  "#EF4444",
  "#6366F1",
  "#84CC16",
];

function toNumber(val) {
  if (typeof val === "number" && Number.isFinite(val)) return val;
  if (typeof val === "string") {
    const cleaned = val.replace(/[£$€,%\s]/g, "");
    if (!cleaned) return null;
    const num = Number(cleaned);
    return Number.isFinite(num) ? num : null;
  }
  return null;
}

function formatValue(val) {
  if (typeof val !== "number" || !Number.isFinite(val)) return String(val ?? "");
  if (Math.abs(val) >= 1000) {
    return val.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  return Number.isInteger(val) ? String(val) : val.toFixed(2);
}

function buildPoints(rows, chartData, labelCol, valueCol) {
  if (Array.isArray(rows) && rows.length > 0 && labelCol && valueCol) {
    return rows
      .map((row, idx) => {
        const num = toNumber(row[valueCol]);
        if (num === null) return null;
        const rawLabel = row[labelCol];
        const label =
          rawLabel === null || rawLabel === undefined || String(rawLabel).trim() === ""
            ? `Row ${idx + 1}`
            : String(rawLabel);
        return { label, value: num };
      })
      .filter(Boolean)
      .slice(0, 40);
  }

  if (Array.isArray(chartData) && chartData.length > 0) {
    return chartData
      .map((item, idx) => {
        const num = toNumber(item.value ?? item.y ?? item.count ?? item.total);
        if (num === null) return null;
        return {
          label: String(item.label ?? item.name ?? item.category ?? `Item ${idx + 1}`),
          value: num,
        };
      })
      .filter(Boolean)
      .slice(0, 40);
  }

  return [];
}

function buildHistogramBins(values, binCount = 8) {
  if (!values.length) return [];
  const min = Math.min(...values);
  const max = Math.max(...values);
  if (min === max) {
    return [{ label: formatValue(min), count: values.length }];
  }
  const width = (max - min) / binCount;
  const bins = Array.from({ length: binCount }, (_, i) => {
    const start = min + i * width;
    const end = i === binCount - 1 ? max : start + width;
    return {
      label: `${formatValue(start)} - ${formatValue(end)}`,
      count: 0,
    };
  });

  for (const v of values) {
    const rawIdx = Math.floor((v - min) / width);
    const idx = Math.min(Math.max(rawIdx, 0), binCount - 1);
    bins[idx].count += 1;
  }
  return bins;
}

function polarToCartesian(cx, cy, r, angleInDegrees) {
  const angleInRadians = ((angleInDegrees - 90) * Math.PI) / 180.0;
  return {
    x: cx + r * Math.cos(angleInRadians),
    y: cy + r * Math.sin(angleInRadians),
  };
}

function describeArc(cx, cy, r, startAngle, endAngle) {
  const start = polarToCartesian(cx, cy, r, endAngle);
  const end = polarToCartesian(cx, cy, r, startAngle);
  const largeArcFlag = endAngle - startAngle <= 180 ? "0" : "1";
  return [
    "M",
    start.x,
    start.y,
    "A",
    r,
    r,
    0,
    largeArcFlag,
    0,
    end.x,
    end.y,
  ].join(" ");
}

export function ChartAndInsights({
  rows = [],
  chartData = [],
  insights = [],
}) {
  const columns = useMemo(() => {
    if (!Array.isArray(rows) || rows.length === 0) return [];
    return Object.keys(rows[0]);
  }, [rows]);

  const numericColumns = useMemo(() => {
    if (!Array.isArray(rows) || rows.length === 0) return [];
    return columns.filter((col) =>
      rows.some((r) => toNumber(r?.[col]) !== null)
    );
  }, [rows, columns]);

  const dimensionColumns = useMemo(() => {
    const nonNumeric = columns.filter((col) => !numericColumns.includes(col));
    return nonNumeric.length > 0 ? nonNumeric : columns;
  }, [columns, numericColumns]);

  const [chartType, setChartType] = useState("bar");
  const [xAxis, setXAxis] = useState("");
  const [yAxis, setYAxis] = useState("");
  const [scatterX, setScatterX] = useState("");
  const [scatterY, setScatterY] = useState("");

  useEffect(() => {
    setXAxis(dimensionColumns[0] || columns[0] || "");
    setYAxis(numericColumns[0] || "");
    setScatterX(numericColumns[0] || "");
    setScatterY(numericColumns[1] || numericColumns[0] || "");
  }, [columns, dimensionColumns, numericColumns]);

  const points = useMemo(
    () => buildPoints(rows, chartData, xAxis, yAxis),
    [rows, chartData, xAxis, yAxis]
  );

  const histogramBins = useMemo(() => {
    const rawVals =
      Array.isArray(rows) && rows.length > 0 && yAxis
        ? rows.map((r) => toNumber(r[yAxis])).filter((v) => v !== null)
        : points.map((p) => p.value);
    return buildHistogramBins(rawVals, 8);
  }, [rows, yAxis, points]);

  const scatterPoints = useMemo(() => {
    if (!Array.isArray(rows) || rows.length === 0 || !scatterX || !scatterY) {
      return [];
    }
    return rows
      .map((r, idx) => {
        const x = toNumber(r[scatterX]);
        const y = toNumber(r[scatterY]);
        if (x === null || y === null) return null;
        const lbl = xAxis ? String(r[xAxis] ?? `Row ${idx + 1}`) : `Row ${idx + 1}`;
        return { x, y, label: lbl };
      })
      .filter(Boolean)
      .slice(0, 100);
  }, [rows, scatterX, scatterY, xAxis]);

  const hasInsights = Array.isArray(insights) && insights.length > 0;
  const canRenderChart =
    points.length > 0 || histogramBins.length > 0 || scatterPoints.length > 0;

  if (!hasInsights && !canRenderChart) {
    return null;
  }

  function renderChart() {
    if (chartType === "none") {
      return (
        <div className="rounded-[9px] border border-dashed border-[#E5E7EB] bg-[#F6F7FB] py-8 text-center text-[12px] text-[#64748B]">
          Chart hidden (set to{" "}
          <span className="font-semibold text-[#111827]">None</span>). Select any
          chart type above to view client-side.
        </div>
      );
    }

    if (chartType === "bar") {
      const maxVal = Math.max(...points.map((p) => Math.max(0, p.value)), 1);
      return (
        <div className="space-y-2 rounded-[10px] border border-[#E5E7EB] bg-[#F6F7FB]/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
            <span className="font-semibold text-[#111827]">
              Bar Chart: {yAxis || "Value"} by {xAxis || "Category"}
            </span>
            <span className="font-mono text-[11px] text-[#64748B]">
              Max: {formatValue(maxVal)}
            </span>
          </div>

          <div className="flex items-end gap-3 overflow-x-auto border-b border-[#E5E7EB] pt-4 pb-2">
            {points.map((pt, idx) => {
              const pct = Math.max(
                4,
                Math.min(100, (Math.max(0, pt.value) / maxVal) * 100)
              );
              const color = PALETTE[idx % PALETTE.length];
              return (
                <div
                  key={`${pt.label}-${idx}`}
                  title={`${xAxis || "Label"}: ${pt.label} | ${yAxis || "Value"}: ${formatValue(pt.value)}`}
                  className="flex min-w-[76px] flex-1 flex-col items-center gap-1.5"
                >
                  <span className="font-mono text-[10px] font-medium text-[#334155]">
                    {formatValue(pt.value)}
                  </span>
                  <div className="flex h-44 w-full items-end justify-center rounded-t-[6px] bg-white/80 px-2 ring-1 ring-[#E5E7EB]/60">
                    <div
                      style={{ height: `${pct}%`, backgroundColor: color }}
                      className="w-full max-w-[44px] rounded-t-[6px] transition-all duration-200"
                    />
                  </div>
                  <span className="w-full break-words text-center text-[11px] font-medium text-[#334155]">
                    {pt.label}
                  </span>
                </div>
              );
            })}
          </div>

          <div className="flex items-center justify-between text-[11px] text-[#64748B]">
            <span>X Axis: {xAxis || "Category"}</span>
            <span>Y Axis: {yAxis || "Value"}</span>
          </div>
        </div>
      );
    }

    if (chartType === "horizontal_bar") {
      const maxVal = Math.max(...points.map((p) => Math.max(0, p.value)), 1);
      return (
        <div className="space-y-3 rounded-[10px] border border-[#E5E7EB] bg-[#F6F7FB]/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
            <span className="font-semibold text-[#111827]">
              Horizontal Bar: {yAxis || "Value"} by {xAxis || "Category"}
            </span>
            <span className="font-mono text-[11px] text-[#64748B]">
              Max: {formatValue(maxVal)}
            </span>
          </div>

          <div className="max-h-72 space-y-2.5 overflow-y-auto pr-1">
            {points.map((pt, idx) => {
              const widthPct = Math.max(
                2,
                (Math.max(0, pt.value) / maxVal) * 100
              );
              const color = PALETTE[idx % PALETTE.length];
              return (
                <div key={`${pt.label}-${idx}`} className="space-y-1">
                  <div className="flex items-center justify-between gap-2 text-[12px]">
                    <span className="font-medium text-[#334155]" title={pt.label}>
                      {pt.label}
                    </span>
                    <span className="shrink-0 font-mono text-[#334155]">
                      {yAxis ? `${yAxis}: ` : ""}
                      {formatValue(pt.value)}
                    </span>
                  </div>
                  <div className="h-3 w-full overflow-hidden rounded-full bg-[#E5E7EB]">
                    <div
                      style={{ width: `${widthPct}%`, backgroundColor: color }}
                      className="h-full rounded-full transition-all duration-200"
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      );
    }

    if (chartType === "line" || chartType === "area") {
      const svgW = 680;
      const svgH = 250;
      const padL = 56;
      const padR = 20;
      const padT = 20;
      const padB = 42;
      const plotW = svgW - padL - padR;
      const plotH = svgH - padT - padB;

      const vals = points.map((p) => p.value);
      const minVal = Math.min(...vals, 0);
      const maxVal = Math.max(...vals, 1);
      const span = maxVal - minVal || 1;

      const coords = points.map((pt, i) => {
        const x =
          points.length === 1
            ? padL + plotW / 2
            : padL + (i / (points.length - 1)) * plotW;
        const y = padT + plotH - ((pt.value - minVal) / span) * plotH;
        return { x, y, ...pt };
      });

      const linePath = coords
        .map(
          (c, i) => `${i === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`
        )
        .join(" ");

      const baseY = padT + plotH;
      const areaPath =
        coords.length > 0
          ? `${linePath} L ${coords[coords.length - 1].x.toFixed(1)} ${baseY.toFixed(
              1
            )} L ${coords[0].x.toFixed(1)} ${baseY.toFixed(1)} Z`
          : "";

      const chartTitle =
        chartType === "area"
          ? `Area Chart: ${yAxis || "Value"} by ${xAxis || "Category"}`
          : `Line Chart: ${yAxis || "Value"} by ${xAxis || "Category"}`;

      return (
        <div className="space-y-2 rounded-[10px] border border-[#E5E7EB] bg-[#F6F7FB]/70 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-[12px]">
            <span className="font-semibold text-[#111827]">{chartTitle}</span>
            <span className="font-mono text-[11px] text-[#64748B]">
              {xAxis || "Label"} vs {yAxis || "Value"}
            </span>
          </div>

          <div className="overflow-x-auto">
            <svg
              viewBox={`0 0 ${svgW} ${svgH}`}
              className="h-60 w-full min-w-[460px]"
            >
              <line
                x1={padL}
                y1={baseY}
                x2={svgW - padR}
                y2={baseY}
                stroke="#cbd5e1"
                strokeWidth="1"
              />
              <line
                x1={padL}
                y1={padT}
                x2={padL}
                y2={baseY}
                stroke="#cbd5e1"
                strokeWidth="1"
              />
              <text
                x={padL - 8}
                y={padT + 4}
                textAnchor="end"
                fontSize="10"
                fill="#64748B"
              >
                {formatValue(maxVal)}
              </text>
              <text
                x={padL - 8}
                y={baseY}
                textAnchor="end"
                fontSize="10"
                fill="#64748B"
              >
                {formatValue(minVal)}
              </text>

              {chartType === "area" && areaPath && (
                <path d={areaPath} fill="#6D4AFF" fillOpacity="0.16" />
              )}

              {linePath && (
                <path
                  d={linePath}
                  fill="none"
                  stroke="#6D4AFF"
                  strokeWidth="2.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              )}

              {coords.map((c, idx) => (
                <g key={`${c.label}-${idx}`}>
                  <circle cx={c.x} cy={c.y} r="4" fill="#6D4AFF">
                    <title>{`${c.label}: ${formatValue(c.value)}`}</title>
                  </circle>
                  {idx % Math.max(1, Math.ceil(coords.length / 8)) === 0 && (
                    <text
                      x={c.x}
                      y={baseY + 16}
                      textAnchor="middle"
                      fontSize="10"
                      fill="#475569"
                    >
                      {c.label.length > 12 ? `${c.label.slice(0, 12)}…` : c.label}
                    </text>
                  )}
                </g>
              ))}

              <text
                x={padL + plotW / 2}
                y={svgH - 4}
                textAnchor="middle"
                fontSize="11"
                fontWeight="600"
                fill="#475569"
              >
                {xAxis || "Category"}
              </text>
            </svg>
          </div>
        </div>
      );
    }

    if (chartType === "pie" || chartType === "donut") {
      const pieItems = points.filter((p) => p.value > 0).slice(0, 10);
      const total = pieItems.reduce((acc, p) => acc + p.value, 0) || 1;
      const cx = 130;
      const cy = 120;
      const outerR = 92;
      const innerR = chartType === "donut" ? 50 : 0;

      let currentAngle = 0;
      const slices = pieItems.map((item, idx) => {
        const angle = (item.value / total) * 360;
        const start = currentAngle;
        const end = currentAngle + angle;
        currentAngle = end;
        const pct = ((item.value / total) * 100).toFixed(1);
        return {
          ...item,
          start,
          end,
          pct,
          color: PALETTE[idx % PALETTE.length],
        };
      });

      const chartTitle =
        chartType === "donut"
          ? `Donut Chart: ${yAxis || "Value"} share by ${xAxis || "Category"}`
          : `Pie Chart: ${yAxis || "Value"} share by ${xAxis || "Category"}`;

      return (
        <div className="space-y-3 rounded-[10px] border border-[#E5E7EB] bg-[#F6F7FB]/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
            <span className="font-semibold text-[#111827]">{chartTitle}</span>
            <span className="font-mono text-[11px] text-[#64748B]">
              Total: {formatValue(total)}
            </span>
          </div>

          <div className="flex flex-col items-center gap-6 sm:flex-row sm:justify-center">
            <svg viewBox="0 0 260 240" className="h-56 w-60 shrink-0">
              {slices.map((s, idx) => {
                if (chartType === "donut") {
                  return (
                    <path
                      key={`${s.label}-${idx}`}
                      d={describeArc(
                        cx,
                        cy,
                        (outerR + innerR) / 2,
                        s.start,
                        s.end
                      )}
                      fill="none"
                      stroke={s.color}
                      strokeWidth={outerR - innerR}
                    >
                      <title>{`${s.label}: ${formatValue(s.value)} (${s.pct}%)`}</title>
                    </path>
                  );
                }
                const p1 = polarToCartesian(cx, cy, outerR, s.end);
                const p2 = polarToCartesian(cx, cy, outerR, s.start);
                const largeArc = s.end - s.start <= 180 ? "0" : "1";
                const d = [
                  "M",
                  cx,
                  cy,
                  "L",
                  p2.x,
                  p2.y,
                  "A",
                  outerR,
                  outerR,
                  0,
                  largeArc,
                  1,
                  p1.x,
                  p1.y,
                  "Z",
                ].join(" ");
                return (
                  <path key={`${s.label}-${idx}`} d={d} fill={s.color}>
                    <title>{`${s.label}: ${formatValue(s.value)} (${s.pct}%)`}</title>
                  </path>
                );
              })}
            </svg>

            <div className="grid w-full max-w-sm grid-cols-1 gap-2 sm:grid-cols-2">
              {slices.map((s, idx) => (
                <div
                  key={`${s.label}-legend-${idx}`}
                  className="flex items-center justify-between gap-2 rounded-[8px] border border-[#E5E7EB] bg-white px-2.5 py-1.5 text-[12px]"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      style={{ backgroundColor: s.color }}
                      className="h-2.5 w-2.5 shrink-0 rounded-full"
                    />
                    <span className="truncate text-[#334155]" title={s.label}>
                      {s.label}
                    </span>
                  </div>
                  <span className="shrink-0 font-mono font-medium text-[#111827]">
                    {s.pct}%
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      );
    }

    if (chartType === "scatter") {
      const svgW = 680;
      const svgH = 260;
      const padL = 62;
      const padR = 24;
      const padT = 20;
      const padB = 44;
      const plotW = svgW - padL - padR;
      const plotH = svgH - padT - padB;

      const xs = scatterPoints.map((p) => p.x);
      const ys = scatterPoints.map((p) => p.y);
      const minX = xs.length ? Math.min(...xs) : 0;
      const maxX = xs.length ? Math.max(...xs) : 1;
      const minY = ys.length ? Math.min(...ys) : 0;
      const maxY = ys.length ? Math.max(...ys) : 1;
      const spanX = maxX - minX || 1;
      const spanY = maxY - minY || 1;

      const midX = minX + spanX / 2;
      const midY = minY + spanY / 2;

      return (
        <div className="space-y-2 rounded-[10px] border border-[#E5E7EB] bg-[#F6F7FB]/70 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-[12px]">
            <span className="font-semibold text-[#111827]">
              Scatter Plot: {scatterY || "Y"} vs {scatterX || "X"}
            </span>
            <span className="font-mono text-[11px] text-[#64748B]">
              {scatterPoints.length} points
            </span>
          </div>

          <div className="overflow-x-auto">
            <svg
              viewBox={`0 0 ${svgW} ${svgH}`}
              className="h-64 w-full min-w-[460px]"
            >
              <line
                x1={padL}
                y1={padT + plotH}
                x2={svgW - padR}
                y2={padT + plotH}
                stroke="#cbd5e1"
                strokeWidth="1.2"
              />
              <line
                x1={padL}
                y1={padT}
                x2={padL}
                y2={padT + plotH}
                stroke="#cbd5e1"
                strokeWidth="1.2"
              />

              <text
                x={padL - 8}
                y={padT + 4}
                textAnchor="end"
                fontSize="10"
                fill="#64748B"
              >
                {formatValue(maxY)}
              </text>
              <text
                x={padL - 8}
                y={padT + plotH / 2 + 3}
                textAnchor="end"
                fontSize="10"
                fill="#64748B"
              >
                {formatValue(midY)}
              </text>
              <text
                x={padL - 8}
                y={padT + plotH}
                textAnchor="end"
                fontSize="10"
                fill="#64748B"
              >
                {formatValue(minY)}
              </text>

              <text
                x={padL}
                y={padT + plotH + 15}
                textAnchor="start"
                fontSize="10"
                fill="#64748B"
              >
                {formatValue(minX)}
              </text>
              <text
                x={padL + plotW / 2}
                y={padT + plotH + 15}
                textAnchor="middle"
                fontSize="10"
                fill="#64748B"
              >
                {formatValue(midX)}
              </text>
              <text
                x={padL + plotW}
                y={padT + plotH + 15}
                textAnchor="end"
                fontSize="10"
                fill="#64748B"
              >
                {formatValue(maxX)}
              </text>

              {scatterPoints.map((pt, idx) => {
                const cx = padL + ((pt.x - minX) / spanX) * plotW;
                const cy = padT + plotH - ((pt.y - minY) / spanY) * plotH;
                return (
                  <circle
                    key={`${pt.label}-${idx}`}
                    cx={cx}
                    cy={cy}
                    r="5"
                    fill="#3B82F6"
                    fillOpacity="0.85"
                    stroke="#1D4ED8"
                    strokeWidth="1"
                  >
                    <title>{`${pt.label} — ${scatterX}: ${formatValue(pt.x)}, ${scatterY}: ${formatValue(pt.y)}`}</title>
                  </circle>
                );
              })}

              <text
                x={padL + plotW / 2}
                y={svgH - 4}
                textAnchor="middle"
                fontSize="11"
                fontWeight="600"
                fill="#475569"
              >
                X Axis: {scatterX || "Metric X"}
              </text>
            </svg>
          </div>

          <div className="flex items-center justify-between px-1 text-[11px] text-[#64748B]">
            <span>X Metric: {scatterX || "Metric X"}</span>
            <span>Y Metric: {scatterY || "Metric Y"}</span>
          </div>
        </div>
      );
    }

    const maxCount = Math.max(...histogramBins.map((b) => b.count), 1);
    return (
      <div className="space-y-2 rounded-[10px] border border-[#E5E7EB] bg-[#F6F7FB]/70 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[12px]">
          <span className="font-semibold text-[#111827]">
            Histogram: Distribution of {yAxis || "Value"}
          </span>
          <span className="font-mono text-[11px] text-[#64748B]">
            Y Axis: Row Count (Max bin: {maxCount})
          </span>
        </div>

        <div className="flex items-end gap-2.5 overflow-x-auto border-b border-[#E5E7EB] pt-4 pb-2">
          {histogramBins.map((bin, idx) => {
            const heightPct =
              bin.count === 0
                ? 0
                : Math.max(8, Math.min(100, (bin.count / maxCount) * 100));
            return (
              <div
                key={`${bin.label}-${idx}`}
                title={`${yAxis || "Value"} range ${bin.label}: ${bin.count} rows`}
                className="flex min-w-[78px] flex-1 flex-col items-center gap-1.5"
              >
                <span className="font-mono text-[11px] font-medium text-[#334155]">
                  {bin.count} {bin.count === 1 ? "row" : "rows"}
                </span>
                <div className="flex h-44 w-full items-end justify-center rounded-t-[6px] bg-white/80 px-2 ring-1 ring-[#E5E7EB]/60">
                  <div
                    style={{ height: `${heightPct}%`, backgroundColor: "#8B5CF6" }}
                    className="w-full max-w-[46px] rounded-t-[6px] transition-all duration-200"
                  />
                </div>
                <span className="w-full break-words text-center text-[10px] font-medium text-[#334155]">
                  {bin.label}
                </span>
              </div>
            );
          })}
        </div>

        <div className="flex items-center justify-between text-[11px] text-[#64748B]">
          <span>Bucket Range: {yAxis || "Value"}</span>
          <span>Bar Height: Row Count</span>
        </div>
      </div>
    );
  }

  return (
    <section
      aria-label="Insights and Visualization"
      className="space-y-4 rounded-[12px] border border-[#E5E7EB] bg-white p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5E7EB] pb-3">
        <h2 className="text-[14px] font-semibold text-[#111827]">
          Insights &amp; Visualization
        </h2>
        <span className="rounded-full bg-[#F6F7FB] px-2.5 py-0.5 text-[11px] font-medium text-[#64748B]">
          Client-side switcher
        </span>
      </div>

      {hasInsights && (
        <ul className="space-y-2">
          {insights.map((item, idx) => (
            <li
              key={`insight-${idx}`}
              className="flex items-start gap-2.5 rounded-[9px] border border-[#E5E7EB] bg-[#F6F7FB]/70 px-3.5 py-2.5 text-[12px] text-[#334155]"
            >
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#6D4AFF]" />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      )}

      {canRenderChart && (
        <div className="space-y-3 pt-1">
          <div className="flex flex-wrap items-center gap-1.5">
            {CHART_OPTIONS.map((opt) => {
              const active = chartType === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setChartType(opt.id)}
                  className={`cursor-pointer rounded-[8px] px-3 py-1.5 text-[12px] font-medium transition ${
                    active
                      ? "bg-[#6D4AFF] text-white shadow-2xs"
                      : "border border-[#E5E7EB] bg-white text-[#334155] hover:border-[#6D4AFF]/40 hover:bg-[#6D4AFF]/5"
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>

          {columns.length > 0 && chartType !== "none" && (
            <div className="flex flex-wrap items-center gap-3 text-[12px] text-[#64748B]">
              {chartType === "scatter" ? (
                <>
                  <label className="flex items-center gap-1.5">
                    <span>X Metric:</span>
                    <select
                      value={scatterX}
                      onChange={(e) => setScatterX(e.target.value)}
                      className="rounded-[8px] border border-[#E5E7EB] bg-white px-2 py-1 font-mono text-[12px] text-[#111827]"
                    >
                      {numericColumns.map((col) => (
                        <option key={col} value={col}>
                          {col}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex items-center gap-1.5">
                    <span>Y Metric:</span>
                    <select
                      value={scatterY}
                      onChange={(e) => setScatterY(e.target.value)}
                      className="rounded-[8px] border border-[#E5E7EB] bg-white px-2 py-1 font-mono text-[12px] text-[#111827]"
                    >
                      {numericColumns.map((col) => (
                        <option key={col} value={col}>
                          {col}
                        </option>
                      ))}
                    </select>
                  </label>
                </>
              ) : (
                <>
                  {chartType !== "histogram" && (
                    <label className="flex items-center gap-1.5">
                      <span>Label:</span>
                      <select
                        value={xAxis}
                        onChange={(e) => setXAxis(e.target.value)}
                        className="rounded-[8px] border border-[#E5E7EB] bg-white px-2 py-1 font-mono text-[12px] text-[#111827]"
                      >
                        {columns.map((col) => (
                          <option key={col} value={col}>
                            {col}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  {numericColumns.length > 0 && (
                    <label className="flex items-center gap-1.5">
                      <span>
                        {chartType === "histogram"
                          ? "Distribution Column:"
                          : "Value:"}
                      </span>
                      <select
                        value={yAxis}
                        onChange={(e) => setYAxis(e.target.value)}
                        className="rounded-[8px] border border-[#E5E7EB] bg-white px-2 py-1 font-mono text-[12px] text-[#111827]"
                      >
                        {numericColumns.map((col) => (
                          <option key={col} value={col}>
                            {col}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                </>
              )}
            </div>
          )}

          {renderChart()}
        </div>
      )}
    </section>
  );
}

export default ChartAndInsights;