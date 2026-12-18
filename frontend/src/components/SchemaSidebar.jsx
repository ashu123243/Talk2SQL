/**
 * Sidebar component displaying API/DB readiness, semantic schema search, and tables.
 */

import React, { useState } from "react";

function extractTableSchemaBlock(formattedSchema, tableName) {
  if (!formattedSchema || typeof formattedSchema !== "string" || !tableName) {
    return null;
  }
  const escaped = String(tableName).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = formattedSchema.match(
    new RegExp(
      `(?:^|\\n)TABLE:\\s*${escaped}\\b([\\s\\S]*?)(?=\\n(?:TABLE:|VIEW:)\\s*|$)`,
      "i"
    )
  );
  if (!match) {
    return null;
  }
  return `TABLE: ${tableName}${match[1]}`.trim();
}

export function SchemaSidebar({
  health = null,
  schema = null,
  searchQuery = "",
  selectedTable = "",
  onSelectTable = () => {},
  onSearchChange = () => {},
  onSearchSubmit = () => {},
  onResetSchema = () => {},
  isSearching = false,
}) {
  const [explorerOpen, setExplorerOpen] = useState(true);
  const [tablesOpen, setTablesOpen] = useState(true);

  const safeSchema = schema || {
    database_ready: false,
    table_count: 0,
    tables: [],
    formatted_schema: null,
  };

  const allTables = Array.isArray(safeSchema.tables) ? safeSchema.tables : [];
  const activeTable =
    selectedTable &&
    allTables.some(
      (t) => String(t).toLowerCase() === String(selectedTable).toLowerCase()
    )
      ? allTables.find(
          (t) => String(t).toLowerCase() === String(selectedTable).toLowerCase()
        )
      : "";

  const visibleTables = activeTable ? [activeTable] : allTables;
  const displayCount = activeTable
    ? 1
    : typeof safeSchema.table_count === "number"
    ? safeSchema.table_count
    : visibleTables.length;

  const displayedSchemaContext = activeTable
    ? extractTableSchemaBlock(safeSchema.formatted_schema, activeTable) ||
      safeSchema.formatted_schema
    : safeSchema.formatted_schema;

  const dialect = health?.default_dialect
    ? String(health.default_dialect).toUpperCase()
    : "MYSQL";
  const llmReady = Boolean(health && health.llm_ready);
  const dbReady = Boolean(
    safeSchema.database_ready || (health && health.database_ready)
  );

  function handleFormSubmit(event) {
    event.preventDefault();
    onSearchSubmit(searchQuery);
  }

  return (
    <section
      aria-label="Schema Explorer"
      className="flex w-full flex-col gap-4 text-slate-200"
    >
      {/* Collapsible Header */}
      <button
        type="button"
        onClick={() => setExplorerOpen((prev) => !prev)}
        className="flex w-full cursor-pointer items-center justify-between text-left"
      >
        <span className="flex items-center gap-2 text-[12px] font-semibold uppercase tracking-wider text-slate-300">
          <svg
            className="h-3.5 w-3.5 text-[#60A5FA]"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
          >
            <rect x="3" y="3" width="7" height="7" rx="1" />
            <rect x="14" y="3" width="7" height="7" rx="1" />
            <rect x="14" y="14" width="7" height="7" rx="1" />
            <rect x="3" y="14" width="7" height="7" rx="1" />
          </svg>
          Schema Explorer
        </span>
        <span className="text-[11px] text-slate-400">
          {explorerOpen ? "⌃" : "⌄"}
        </span>
      </button>

      {explorerOpen && (
        <div className="space-y-4">
          {/* Dialect & Status */}
          <div className="space-y-2.5 rounded-[10px] border border-white/10 bg-[#17223B] p-3">
            <div className="flex items-center justify-between text-[12px]">
              <span className="text-slate-400">Dialect</span>
              <span className="font-mono text-[11px] font-semibold text-white">
                {dialect}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <span
                data-testid="llm-status"
                className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                  llmReady
                    ? "border border-[#16A34A]/35 bg-[#16A34A]/15 text-[#86EFAC]"
                    : "border border-[#F59E0B]/35 bg-[#F59E0B]/15 text-[#FCD34D]"
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    llmReady ? "bg-[#16A34A]" : "bg-[#F59E0B]"
                  }`}
                />
                {llmReady ? "LLM Ready" : "LLM Offline"}
              </span>

              <span
                data-testid="db-status"
                className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                  dbReady
                    ? "border border-[#3B82F6]/35 bg-[#3B82F6]/15 text-[#93C5FD]"
                    : "border border-white/10 bg-white/5 text-slate-400"
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    dbReady ? "bg-[#3B82F6]" : "bg-slate-500"
                  }`}
                />
                {dbReady ? "DB Ready" : "No Live DB"}
              </span>
            </div>
          </div>

          {/* Semantic Schema Search */}
          <form onSubmit={handleFormSubmit} className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label
                htmlFor="schema-search-input"
                className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400"
              >
                Semantic Schema Search
              </label>
              {(searchQuery || activeTable) && (
                <button
                  type="button"
                  onClick={onResetSchema}
                  className="cursor-pointer rounded bg-white/10 px-1.5 py-0.5 text-[10px] font-semibold text-[#C4B5FD] transition hover:bg-white/15"
                >
                  Reset
                </button>
              )}
            </div>

            <div className="flex gap-1.5">
              <input
                id="schema-search-input"
                type="text"
                value={searchQuery}
                onChange={(e) => onSearchChange(e.target.value)}
                placeholder="Search revenue, region, orders..."
                className="min-w-0 flex-1 rounded-[8px] border border-white/10 bg-[#17223B] px-2.5 py-1.5 text-[12px] text-white placeholder:text-slate-500 focus:border-[#6D4AFF] focus:outline-none"
              />
              <button
                type="submit"
                disabled={isSearching}
                className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-[8px] bg-[#6D4AFF] px-2.5 py-1.5 text-[12px] font-semibold text-white transition hover:bg-[#5B3DF5] disabled:cursor-not-allowed disabled:opacity-50"
              >
                {isSearching ? (
                  "..."
                ) : (
                  <>
                    <svg
                      className="h-3 w-3"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.5"
                    >
                      <circle cx="11" cy="11" r="7" />
                      <path d="M21 21l-4.3-4.3" strokeLinecap="round" />
                    </svg>
                    Find
                  </>
                )}
              </button>
            </div>
          </form>

          {/* Tables List */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setTablesOpen((prev) => !prev)}
                  className="flex cursor-pointer items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400"
                >
                  Tables
                  <span className="text-[10px]">{tablesOpen ? "⌃" : "⌄"}</span>
                </button>
                {activeTable && (
                  <button
                    type="button"
                    onClick={() => onSelectTable("")}
                    className="cursor-pointer rounded bg-[#6D4AFF]/20 px-1.5 py-0.5 text-[10px] font-semibold text-[#C4B5FD] hover:bg-[#6D4AFF]/30"
                  >
                    Show all
                  </button>
                )}
              </div>
              <span
                data-testid="table-count"
                className="rounded-full bg-[#17223B] px-2 py-0.5 font-mono text-[10px] font-semibold text-slate-300"
              >
                {displayCount}
              </span>
            </div>

            {tablesOpen &&
              (visibleTables.length === 0 ? (
                <p className="rounded-[8px] border border-dashed border-white/10 bg-[#17223B]/60 p-3 text-[11px] leading-relaxed text-slate-400">
                  No tables loaded yet. Connect a MySQL database or pass schema context.
                </p>
              ) : (
                <ul className="max-h-56 space-y-1 overflow-y-auto pr-0.5">
                  {visibleTables.map((tableName) => {
                    const nameStr = String(tableName);
                    const isSelected = activeTable === nameStr;
                    return (
                      <li key={nameStr}>
                        <button
                          type="button"
                          aria-pressed={isSelected}
                          onClick={() =>
                            onSelectTable(isSelected ? "" : nameStr)
                          }
                          className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-[8px] border px-2.5 py-1.5 text-left font-mono text-[12px] transition ${
                            isSelected
                              ? "border-[#6D4AFF]/50 bg-[#6D4AFF]/25 font-semibold text-white"
                              : "border-transparent bg-transparent text-slate-300 hover:bg-[#17223B] hover:text-white"
                          }`}
                        >
                          <span className="flex min-w-0 items-center gap-2">
                            <svg
                              className={`h-3.5 w-3.5 shrink-0 ${
                                isSelected ? "text-[#C4B5FD]" : "text-slate-400"
                              }`}
                              viewBox="0 0 24 24"
                              fill="none"
                              stroke="currentColor"
                              strokeWidth="2"
                            >
                              <rect x="3" y="3" width="18" height="18" rx="2" />
                              <path d="M3 9h18M9 21V9" />
                            </svg>
                            <span className="truncate">{nameStr}</span>
                          </span>
                          <span
                            className={`shrink-0 rounded px-1.5 py-0.5 font-sans text-[10px] font-medium ${
                              isSelected
                                ? "bg-[#6D4AFF] text-white"
                                : "text-slate-500"
                            }`}
                          >
                            {isSelected ? "Filtered" : "Only"}
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              ))}
          </div>

          {/* Schema Context */}
          {displayedSchemaContext && (
            <div className="space-y-1.5">
              <span className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Schema Context
              </span>
              <pre className="max-h-52 overflow-auto rounded-[10px] border border-white/10 bg-[#0B1220] p-3 font-mono text-[11px] leading-relaxed text-slate-300 whitespace-pre-wrap">
                {displayedSchemaContext}
              </pre>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default SchemaSidebar;