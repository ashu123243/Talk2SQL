/**
 * Tabular results component displaying returned SQL rows and row count.
 */

import React from "react";

export function ResultsTable({ rows = [], rowCount = null }) {
  const safeRows = Array.isArray(rows) ? rows : [];
  const totalCount =
    typeof rowCount === "number" ? rowCount : safeRows.length;

  const columns =
    safeRows.length > 0 && typeof safeRows[0] === "object" && safeRows[0] !== null
      ? Object.keys(safeRows[0])
      : [];

  return (
    <section
      aria-label="Query Results Table"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm space-y-3"
    >
      <div className="flex items-center justify-between border-b border-slate-100 pb-2">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-800">
          Query Results
        </h2>
        <span className="rounded-md bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
          {totalCount} {totalCount === 1 ? "row" : "rows"}
        </span>
      </div>

      {safeRows.length === 0 || columns.length === 0 ? (
        <p className="rounded-lg bg-slate-50 p-4 text-xs text-slate-500">
          No result rows to display.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50 text-slate-700">
              <tr>
                {columns.map((col) => (
                  <th
                    key={col}
                    scope="col"
                    className="px-3 py-2 font-semibold uppercase tracking-wider whitespace-nowrap"
                  >
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white text-slate-800">
              {safeRows.map((row, rIdx) => (
                <tr key={rIdx} className="hover:bg-slate-50">
                  {columns.map((col) => {
                    const val = row[col];
                    const displayVal =
                      val === null || val === undefined
                        ? ""
                        : typeof val === "object"
                        ? JSON.stringify(val)
                        : String(val);
                    return (
                      <td
                        key={`${rIdx}-${col}`}
                        className="px-3 py-2 font-mono whitespace-nowrap"
                      >
                        {displayVal}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default ResultsTable;