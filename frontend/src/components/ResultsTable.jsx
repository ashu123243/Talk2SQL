/**
 * Tabular results component displaying returned SQL rows, row count, and CSV export.
 */

import React, { useState } from "react";

const PREVIEW_ROW_LIMIT = 5;

function formatCellValue(val) {
  if (val === null || val === undefined) {
    return { text: "NULL", isNull: true, isNumber: false };
  }
  if (typeof val === "number") {
    if (!Number.isFinite(val)) {
      return { text: String(val), isNull: false, isNumber: false };
    }
    const formatted = Number.isInteger(val)
      ? val.toLocaleString()
      : val.toLocaleString(undefined, {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        });
    return { text: formatted, isNull: false, isNumber: true };
  }
  if (typeof val === "object") {
    return { text: JSON.stringify(val), isNull: false, isNumber: false };
  }
  return { text: String(val), isNull: false, isNumber: false };
}

function escapeCsvCell(val) {
  if (val === null || val === undefined) {
    return "";
  }
  const raw = typeof val === "object" ? JSON.stringify(val) : String(val);
  if (/[",\n\r]/.test(raw)) {
    return `"${raw.replace(/"/g, '""')}"`;
  }
  return raw;
}

function exportRowsToCsv(rows, columns, datasetName = "") {
  if (!Array.isArray(rows) || rows.length === 0 || !Array.isArray(columns) || columns.length === 0) {
    return;
  }

  const headerRow = columns.map(escapeCsvCell).join(",");
  const bodyRows = rows.map((row) =>
    columns.map((col) => escapeCsvCell(row?.[col])).join(",")
  );
  const csvString = [headerRow, ...bodyRows].join("\r\n");

  const blob = new Blob([csvString], { type: "text/csv;charset=utf-8;" });
  const objectUrl = URL.createObjectURL(blob);
  const safePrefix =
    String(datasetName || "talk2sql_results")
      .trim()
      .replace(/[^a-zA-Z0-9_-]+/g, "_") || "talk2sql_results";

  const link = document.createElement("a");
  link.href = objectUrl;
  link.setAttribute("download", `${safePrefix}_results.csv`);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(objectUrl);
}

export function ResultsTable({
  rows = [],
  rowCount = null,
  datasetName = "",
}) {
  const [showAllRows, setShowAllRows] = useState(false);

  const safeRows = Array.isArray(rows) ? rows : [];
  const totalCount =
    typeof rowCount === "number" ? rowCount : safeRows.length;

  const columns =
    safeRows.length > 0 && typeof safeRows[0] === "object" && safeRows[0] !== null
      ? Object.keys(safeRows[0])
      : [];

  const canExport = safeRows.length > 0 && columns.length > 0;
  const visibleRows = showAllRows
    ? safeRows
    : safeRows.slice(0, PREVIEW_ROW_LIMIT);

  return (
    <section
      aria-label="Query Results Table"
      className="space-y-3.5 rounded-[12px] border border-[#E5E7EB] bg-white p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5E7EB] pb-3">
        <div className="flex items-center gap-2">
          <h2 className="text-[14px] font-semibold tracking-tight text-[#111827]">
            Query Results
          </h2>
          <span className="rounded-full bg-[#F6F7FB] px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[#64748B]">
            {totalCount} {totalCount === 1 ? "row" : "rows"}
          </span>
        </div>

        <button
          type="button"
          onClick={() => exportRowsToCsv(safeRows, columns, datasetName)}
          disabled={!canExport}
          className="cursor-pointer rounded-[8px] border border-[#E5E7EB] bg-white px-3 py-1 text-[12px] font-medium text-[#334155] transition hover:bg-[#F6F7FB] disabled:cursor-not-allowed disabled:opacity-40"
        >
          Export CSV
        </button>
      </div>

      {safeRows.length === 0 || columns.length === 0 ? (
        <p className="rounded-[9px] border border-dashed border-[#E5E7EB] bg-[#F6F7FB] p-4 text-[12px] text-[#64748B]">
          No result rows to display.
        </p>
      ) : (
        <>
          <div className="overflow-x-auto rounded-[9px] border border-[#E5E7EB]">
            <table className="min-w-full divide-y divide-[#E5E7EB] text-[13px]">
              <thead className="bg-[#F6F7FB] text-[#334155]">
                <tr>
                  {columns.map((col) => (
                    <th
                      key={col}
                      scope="col"
                      className="whitespace-nowrap px-3.5 py-2.5 text-left text-[11px] font-semibold uppercase tracking-wider"
                    >
                      {col}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E5E7EB] bg-white text-[#111827]">
                {visibleRows.map((row, rIdx) => (
                  <tr
                    key={rIdx}
                    className="transition odd:bg-white even:bg-[#F6F7FB]/60 hover:bg-[#6D4AFF]/5"
                  >
                    {columns.map((col) => {
                      const { text, isNull, isNumber } = formatCellValue(row[col]);
                      return (
                        <td
                          key={`${rIdx}-${col}`}
                          className={`whitespace-nowrap px-3.5 py-2.5 font-mono text-[12px] tabular-nums ${
                            isNumber ? "text-right font-medium text-[#111827]" : "text-left"
                          }`}
                        >
                          {isNull ? (
                            <span className="rounded bg-[#F59E0B]/15 px-1.5 py-0.5 text-[10px] font-semibold text-[#B45309]">
                              {text}
                            </span>
                          ) : (
                            text
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {safeRows.length > PREVIEW_ROW_LIMIT && (
            <div className="flex items-center justify-between text-[12px] text-[#64748B]">
              <span>
                Showing {visibleRows.length} of {safeRows.length} rows
              </span>
              <button
                type="button"
                onClick={() => setShowAllRows((prev) => !prev)}
                className="cursor-pointer font-semibold text-[#6D4AFF] transition hover:text-[#5B3DF5]"
              >
                {showAllRows ? "Show preview" : `Show all ${safeRows.length} rows`}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

export default ResultsTable;