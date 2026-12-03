/**
 * Inspector card displaying workflow status, SQL query, and final analytical report.
 */

import React, { useState } from "react";

export function SqlInspectorCard({ result = null }) {
  const [copied, setCopied] = useState(false);

  if (!result) {
    return null;
  }

  const sqlText = result.validated_sql || result.generated_sql || "";
  const status = result.status || "unknown";
  const intent = result.intent || "analytics";
  const requestId = result.request_id || "";
  const finalReport = result.final_report || "";

  async function handleCopySql() {
    if (!sqlText || typeof navigator === "undefined" || !navigator.clipboard) {
      return;
    }
    try {
      await navigator.clipboard.writeText(sqlText);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  }

  return (
    <section
      aria-label="SQL Inspector"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-800">
            SQL &amp; Report
          </h2>
          <span
            className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
              status === "completed"
                ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                : status === "failed"
                ? "bg-rose-50 text-rose-700 border border-rose-200"
                : "bg-slate-100 text-slate-700 border border-slate-200"
            }`}
          >
            {status}
          </span>
          <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-medium text-indigo-700 border border-indigo-200">
            {intent}
          </span>
        </div>

        {requestId && (
          <span className="font-mono text-[11px] text-slate-400">
            id: {requestId}
          </span>
        )}
      </div>

      {sqlText ? (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              {result.validated_sql ? "Validated SQL" : "Generated SQL"}
            </span>
            <button
              type="button"
              onClick={handleCopySql}
              className="rounded-md border border-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {copied ? "Copied" : "Copy SQL"}
            </button>
          </div>
          <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 font-mono text-xs leading-relaxed text-emerald-300">
            {sqlText}
          </pre>
        </div>
      ) : (
        <p className="text-xs text-slate-500">No SQL statement generated yet.</p>
      )}

      {finalReport && (
        <div className="space-y-1 pt-1">
          <span className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
            Summary Report
          </span>
          <div className="rounded-lg bg-slate-50 p-3 text-xs leading-relaxed text-slate-700 whitespace-pre-line">
            {finalReport}
          </div>
        </div>
      )}
    </section>
  );
}

export default SqlInspectorCard;