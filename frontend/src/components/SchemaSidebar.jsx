/**
 * Sidebar component displaying API/DB readiness, semantic schema search, and tables.
 */

import React from "react";

export function SchemaSidebar({
  health = null,
  schema = null,
  searchQuery = "",
  onSearchChange = () => {},
  onSearchSubmit = () => {},
  onResetSchema = () => {},
  isSearching = false,
}) {
  const safeSchema = schema || {
    database_ready: false,
    table_count: 0,
    tables: [],
    formatted_schema: null,
  };

  const tables = Array.isArray(safeSchema.tables) ? safeSchema.tables : [];
  const tableCount =
    typeof safeSchema.table_count === "number" ? safeSchema.table_count : tables.length;
  const llmReady = Boolean(health && health.llm_ready);
  const dbReady = Boolean(
    safeSchema.database_ready || (health && health.database_ready)
  );

  function handleFormSubmit(event) {
    event.preventDefault();
    onSearchSubmit(searchQuery);
  }

  return (
    <aside
      aria-label="Schema Explorer"
      className="w-full lg:w-80 shrink-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm flex flex-col gap-4"
    >
      <div className="flex items-center justify-between border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-800">
            Schema Explorer
          </h2>
          <p className="text-xs text-slate-500">
            {health?.default_dialect
              ? `Dialect: ${String(health.default_dialect).toUpperCase()}`
              : "Database & vector context"}
          </p>
        </div>

        <div className="flex items-center gap-1.5">
          <span
            data-testid="llm-status"
            className={`rounded-full px-2 py-0.5 text-xs font-medium ${
              llmReady
                ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                : "bg-amber-50 text-amber-700 border border-amber-200"
            }`}
          >
            {llmReady ? "LLM Ready" : "LLM Offline"}
          </span>
          <span
            data-testid="db-status"
            className={`rounded-full px-2 py-0.5 text-xs font-medium ${
              dbReady
                ? "bg-sky-50 text-sky-700 border border-sky-200"
                : "bg-slate-100 text-slate-600 border border-slate-200"
            }`}
          >
            {dbReady ? "DB Ready" : "No Live DB"}
          </span>
        </div>
      </div>

      <form onSubmit={handleFormSubmit} className="space-y-2">
        <label
          htmlFor="schema-search-input"
          className="block text-xs font-medium text-slate-700"
        >
          Semantic Schema Search
        </label>
        <div className="flex gap-2">
          <input
            id="schema-search-input"
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="e.g. revenue, region, orders..."
            className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={isSearching}
            className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {isSearching ? "..." : "Find"}
          </button>
        </div>
        {searchQuery && (
          <button
            type="button"
            onClick={onResetSchema}
            className="text-xs font-medium text-indigo-600 hover:underline"
          >
            Reset to full schema
          </button>
        )}
      </form>

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold uppercase tracking-wide text-slate-600">
            Tables
          </span>
          <span
            data-testid="table-count"
            className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700"
          >
            {tableCount}
          </span>
        </div>

        {tables.length === 0 ? (
          <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-500">
            No tables loaded yet. Connect a MySQL database or pass schema context.
          </p>
        ) : (
          <ul className="max-h-56 overflow-y-auto divide-y divide-slate-100 rounded-lg border border-slate-200">
            {tables.map((tableName) => (
              <li
                key={String(tableName)}
                className="px-3 py-2 text-xs font-mono text-slate-800 hover:bg-slate-50"
              >
                {String(tableName)}
              </li>
            ))}
          </ul>
        )}
      </div>

      {safeSchema.formatted_schema && (
        <div className="space-y-1.5">
          <span className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
            Schema Context
          </span>
          <pre className="max-h-48 overflow-auto rounded-lg bg-slate-900 p-2.5 text-[11px] leading-relaxed text-slate-100 whitespace-pre-wrap">
            {safeSchema.formatted_schema}
          </pre>
        </div>
      )}
    </aside>
  );
}

export default SchemaSidebar;