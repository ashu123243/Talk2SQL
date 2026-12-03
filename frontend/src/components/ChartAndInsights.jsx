/**
 * Visualization and analytical insights panel for query results.
 */

import React from "react";

export function ChartAndInsights({ chartData = [], insights = [] }) {
  const safeCharts = Array.isArray(chartData) ? chartData : [];
  const safeInsights = Array.isArray(insights) ? insights : [];
  const renderableCharts = safeCharts.filter(
    (item) => item && typeof item.image_base64 === "string" && item.image_base64.trim()
  );

  if (renderableCharts.length === 0 && safeInsights.length === 0) {
    return null;
  }

  return (
    <section
      aria-label="Chart and Insights"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm space-y-4"
    >
      <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-800 border-b border-slate-100 pb-2">
        Insights &amp; Visualization
      </h2>

      {safeInsights.length > 0 && (
        <ul className="space-y-1.5 text-sm text-slate-700 list-disc pl-5">
          {safeInsights.map((finding, idx) => (
            <li key={`${idx}-${String(finding)}`} className="leading-snug">
              {String(finding)}
            </li>
          ))}
        </ul>
      )}

      {renderableCharts.length > 0 && (
        <div className="grid grid-cols-1 gap-4">
          {renderableCharts.map((chart, idx) => (
            <div
              key={`${chart.title || "chart"}-${idx}`}
              className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-2"
            >
              {chart.title && (
                <div className="text-xs font-semibold text-slate-800">
                  {chart.title}
                </div>
              )}
              <img
                src={`data:image/png;base64,${chart.image_base64}`}
                alt={chart.title || `Query visualization ${idx + 1}`}
                className="mx-auto max-h-96 w-auto rounded bg-white"
              />
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

export default ChartAndInsights;
