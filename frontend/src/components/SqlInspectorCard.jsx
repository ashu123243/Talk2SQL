/**
 * SQL and summary report inspector card for Talk2SQL results.
 */

import React, { useState } from "react";

function formatSqlMultiLine(rawSql) {
  if (!rawSql || typeof rawSql !== "string") {
    return "";
  }

  const normalized = rawSql.replace(/\s+/g, " ").trim();
  if (!normalized) {
    return "";
  }

  let formatted = normalized.replace(
    /\b(WITH|SELECT|FROM|LEFT OUTER JOIN|RIGHT OUTER JOIN|FULL OUTER JOIN|INNER JOIN|LEFT JOIN|RIGHT JOIN|CROSS JOIN|JOIN|WHERE|GROUP BY|HAVING|ORDER BY|LIMIT|OFFSET|UNION ALL|UNION)\b/gi,
    (match) => `\n${match.toUpperCase()}`
  );

  formatted = formatted.replace(/(^SELECT\s+)([\s\S]*?)(\nFROM\b|$)/i, (_, kw, cols, tail) => {
    const indentedCols = cols
      .split(",")
      .map((c) => `  ${c.trim()}`)
      .join(",\n");
    return `${kw.trim()}\n${indentedCols}${tail}`;
  });

  formatted = formatted.replace(
    /(\nGROUP BY\s+)([\s\S]*?)(\nHAVING\b|\nORDER BY\b|\nLIMIT\b|\nOFFSET\b|$)/i,
    (_, kw, items, tail) => {
      const indentedItems = items
        .split(",")
        .map((item) => `  ${item.trim()}`)
        .join(",\n");
      return `${kw.trim()}\n${indentedItems}${tail}`;
    }
  );

  formatted = formatted.replace(
    /(\nORDER BY\s+)([\s\S]*?)(\nLIMIT\b|\nOFFSET\b|$)/i,
    (_, kw, items, tail) => {
      const indentedItems = items
        .split(",")
        .map((item) => `  ${item.trim()}`)
        .join(",\n");
      return `${kw.trim()}\n${indentedItems}${tail}`;
    }
  );

  formatted = formatted.replace(
    /(\n(?:LEFT OUTER JOIN|RIGHT OUTER JOIN|FULL OUTER JOIN|INNER JOIN|LEFT JOIN|RIGHT JOIN|CROSS JOIN|JOIN)\s+[^\n]+?)(\s+ON\b)/gi,
    "$1\n    ON"
  );

  formatted = formatted.replace(
    /(\n(?:WHERE|HAVING)\s+)([\s\S]*?)(\nGROUP BY\b|\nORDER BY\b|\nLIMIT\b|\nOFFSET\b|$)/i,
    (_, kw, conds, tail) => {
      const splitConds = conds.replace(
        /\s+\b(AND|OR)\b\s+/gi,
        (_, conj) => `\n  ${conj.toUpperCase()} `
      );
      return `${kw.trim()}\n  ${splitConds.trim()}${tail}`;
    }
  );

  return formatted.trim();
}

function cleanMetricNumbers(text) {
  return text.replace(/-?\d+\.\d{3,}/g, (match) => {
    const num = Number(match);
    if (!Number.isFinite(num)) return match;
    return num.toLocaleString(undefined, { maximumFractionDigits: 2 });
  });
}

function parseSummaryReport(rawReport) {
  if (!rawReport || typeof rawReport !== "string") {
    return { summary: "", explanation: "", findings: [], raw: "" };
  }

  const trimmed = rawReport.trim();
  const summaryMatch = trimmed.match(
    /Summary:\s*([\s\S]*?)(?=\n?SQL Explanation:|\n?Key Findings:|$)/i
  );
  const explanationMatch = trimmed.match(
    /SQL Explanation:\s*([\s\S]*?)(?=\n?Key Findings:|$)/i
  );
  const findingsMatch = trimmed.match(/Key Findings:\s*([\s\S]*?)$/i);

  const summary = summaryMatch ? cleanMetricNumbers(summaryMatch[1].trim()) : "";
  const explanation = explanationMatch
    ? cleanMetricNumbers(explanationMatch[1].trim())
    : "";

  const findings = findingsMatch
    ? findingsMatch[1]
        .split("|")
        .map((part) => cleanMetricNumbers(part.trim().replace(/\.$/, "")))
        .filter(Boolean)
    : [];

  return {
    summary,
    explanation,
    findings,
    raw: trimmed,
  };
}

function highlightSqlLine(line) {
  const tokenRegex =
    /('[^']*'|\b(?:SELECT|FROM|WHERE|JOIN|INNER|LEFT|RIGHT|FULL|OUTER|CROSS|ON|GROUP|BY|ORDER|HAVING|LIMIT|OFFSET|WITH|AS|AND|OR|NOT|IN|IS|NULL|DESC|ASC|DISTINCT|UNION|ALL|CASE|WHEN|THEN|ELSE|END)\b|\b(?:SUM|COUNT|AVG|MIN|MAX|ROUND|COALESCE|DATE_SUB|DATE_ADD|DATE_FORMAT|EXTRACT|YEAR|MONTH|DAY|CAST|IFNULL|CURRENT_DATE|NOW)\b)/gi;

  const parts = line.split(tokenRegex);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (/^'[^']*'$/.test(part)) {
      return (
        <span key={idx} className="text-[#86EFAC]">
          {part}
        </span>
      );
    }
    if (
      /^(SELECT|FROM|WHERE|JOIN|INNER|LEFT|RIGHT|FULL|OUTER|CROSS|ON|GROUP|BY|ORDER|HAVING|LIMIT|OFFSET|WITH|AS|AND|OR|NOT|IN|IS|NULL|DESC|ASC|DISTINCT|UNION|ALL|CASE|WHEN|THEN|ELSE|END)$/i.test(
        part
      )
    ) {
      return (
        <span key={idx} className="font-semibold text-[#60A5FA]">
          {part}
        </span>
      );
    }
    if (
      /^(SUM|COUNT|AVG|MIN|MAX|ROUND|COALESCE|DATE_SUB|DATE_ADD|DATE_FORMAT|EXTRACT|YEAR|MONTH|DAY|CAST|IFNULL|CURRENT_DATE|NOW)$/i.test(
        part
      )
    ) {
      return (
        <span key={idx} className="text-[#C084FC]">
          {part}
        </span>
      );
    }
    return <span key={idx}>{part}</span>;
  });
}

export function SqlInspectorCard({ result }) {
  const [copied, setCopied] = useState(false);
  const [showSimilar, setShowSimilar] = useState(false);

  if (!result || typeof result !== "object") {
    return null;
  }

  const sqlText = result.validated_sql || result.generated_sql || "";
  const formattedSql = formatSqlMultiLine(sqlText);
  const sqlLines = (formattedSql || "No SQL generated.").split("\n");
  const status = result.status || "completed";
  const intent = result.intent || "data_query";
  const requestId = result.request_id || "";
  const reportText = result.final_report || "";
  const parsedReport = parseSummaryReport(reportText);
  const similarQueries = Array.isArray(result.similar_queries)
    ? result.similar_queries
    : Array.isArray(result.similarQueries)
    ? result.similarQueries
    : [];

  async function handleCopySql() {
    if (!sqlText) return;
    try {
      await navigator.clipboard.writeText(formattedSql || sqlText);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }

  const isCompleted = String(status).toLowerCase() === "completed";
  const hasStructuredSections = Boolean(
    parsedReport.summary || parsedReport.explanation || parsedReport.findings.length > 0
  );

  return (
    <section
      aria-label="SQL and Report"
      className="space-y-4 rounded-[12px] border border-[#E5E7EB] bg-white p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E5E7EB] pb-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`flex h-6 w-6 items-center justify-center rounded-full text-[11px] font-bold text-white ${
              isCompleted ? "bg-[#16A34A]" : "bg-[#F59E0B]"
            }`}
          >
            {isCompleted ? "✓" : "!"}
          </span>
          <h2 className="text-[16px] font-semibold tracking-tight text-[#111827]">
            SQL &amp; Report
          </h2>
          <span
            className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
              isCompleted
                ? "border border-[#16A34A]/30 bg-[#16A34A]/10 text-[#15803D]"
                : "border border-[#F59E0B]/30 bg-[#F59E0B]/10 text-[#B45309]"
            }`}
          >
            {status}
          </span>
          {intent && (
            <span className="rounded-full border border-[#3B82F6]/30 bg-[#3B82F6]/10 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[#1D4ED8]">
              {intent}
            </span>
          )}
          {similarQueries.length > 0 && (
            <button
              type="button"
              onClick={() => setShowSimilar((prev) => !prev)}
              className="cursor-pointer rounded-full border border-[#6D4AFF]/30 bg-[#6D4AFF]/10 px-2.5 py-0.5 text-[11px] font-semibold text-[#5B21B6] transition hover:bg-[#6D4AFF]/15"
            >
              {similarQueries.length} similar{" "}
              {similarQueries.length === 1 ? "query" : "queries"}
            </button>
          )}
        </div>

        {requestId && (
          <span className="rounded-[8px] bg-[#F6F7FB] px-2.5 py-1 font-mono text-[11px] text-[#64748B]">
            Request ID: {requestId}
          </span>
        )}
      </div>

      {similarQueries.length > 0 && showSimilar && (
        <div className="space-y-2 rounded-[10px] border border-[#6D4AFF]/20 bg-[#6D4AFF]/5 p-3.5 text-[12px]">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#5B21B6]">
            Retrieved Similar Past Queries
          </div>
          <ul className="space-y-2">
            {similarQueries.map((item, idx) => {
              const qText =
                typeof item === "string"
                  ? item
                  : item?.question || item?.query || "";
              const qSql =
                typeof item === "object" && item !== null
                  ? item?.sql || item?.validated_sql || ""
                  : "";
              return (
                <li
                  key={`sim-${idx}`}
                  className="rounded-[8px] border border-[#E5E7EB] bg-white p-2.5 text-[#111827]"
                >
                  {qText && <div className="font-medium text-[#111827]">{qText}</div>}
                  {qSql && (
                    <pre className="mt-1.5 overflow-x-auto rounded-[6px] bg-[#111827] px-2.5 py-1.5 font-mono text-[11px] text-[#86EFAC]">
                      {qSql}
                    </pre>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-[12px] font-semibold uppercase tracking-wider text-[#334155]">
            Validated SQL
          </h3>
          <button
            type="button"
            onClick={handleCopySql}
            disabled={!sqlText}
            className="cursor-pointer rounded-[8px] border border-[#E5E7EB] bg-white px-3 py-1 text-[12px] font-medium text-[#334155] transition hover:bg-[#F6F7FB] disabled:cursor-not-allowed disabled:opacity-40"
          >
            {copied ? "Copied!" : "Copy SQL"}
          </button>
        </div>

        <div className="max-h-72 overflow-auto rounded-[10px] border border-[#1E293B] bg-[#111827] p-4 font-mono text-[13px] leading-relaxed text-[#E5E7EB]">
          {sqlLines.map((line, i) => (
            <div key={i} className="flex gap-4">
              <span className="w-6 shrink-0 select-none text-right text-[#64748B]">
                {i + 1}
              </span>
              <span className="whitespace-pre">{highlightSqlLine(line)}</span>
            </div>
          ))}
        </div>
      </div>

      {reportText && (
        <div className="space-y-2.5">
          <h3 className="text-[12px] font-semibold uppercase tracking-wider text-[#15803D]">
            Summary Report (Overview)
          </h3>

          {hasStructuredSections ? (
            <div className="space-y-2.5 rounded-[10px] border border-[#16A34A]/25 bg-[#16A34A]/5 p-4 text-[13px] leading-relaxed text-[#334155]">
              {parsedReport.summary && (
                <div className="space-y-1">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[#15803D]">
                    Overview
                  </div>
                  <p className="text-[#111827]">{parsedReport.summary}</p>
                </div>
              )}

              {parsedReport.explanation && (
                <div className="space-y-1 border-t border-[#16A34A]/15 pt-2.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[#5B21B6]">
                    SQL Explanation
                  </div>
                  <p className="text-[#334155]">{parsedReport.explanation}</p>
                </div>
              )}

              {parsedReport.findings.length > 0 && (
                <div className="space-y-1.5 border-t border-[#16A34A]/15 pt-2.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[#1D4ED8]">
                    Key Findings
                  </div>
                  <ul className="space-y-1.5">
                    {parsedReport.findings.map((finding, idx) => (
                      <li
                        key={`finding-${idx}`}
                        className="flex items-start gap-2 rounded-[8px] border border-[#E5E7EB] bg-white px-3 py-2 font-mono text-[11px] text-[#111827]"
                      >
                        <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#16A34A]" />
                        <span>{finding}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ) : (
            <div className="rounded-[10px] border border-[#16A34A]/25 bg-[#16A34A]/5 p-3.5 text-[13px] leading-relaxed whitespace-pre-line text-[#111827]">
              {cleanMetricNumbers(reportText)}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default SqlInspectorCard;