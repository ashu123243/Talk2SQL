/**
 * Main application shell for Talk2SQL analytics UI with dataset threads and query history.
 */

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  deleteQueryHistory,
  fetchDatasets,
  fetchHealth,
  fetchQueryHistory,
  fetchSchema,
  runAnalyticsQuery,
  switchDataset,
} from "./api/talk2sqlApi";
import { ChartAndInsights } from "./components/ChartAndInsights";
import { QueryComposer } from "./components/QueryComposer";
import { ResultsTable } from "./components/ResultsTable";
import { SchemaSidebar } from "./components/SchemaSidebar";
import { SqlInspectorCard } from "./components/SqlInspectorCard";

const EMPTY_SCHEMA = {
  database_ready: false,
  table_count: 0,
  tables: [],
  formatted_schema: null,
};

const PIPELINE_STAGES = [
  "Understanding question",
  "Schema retrieval",
  "SQL generation",
  "SQL validation",
  "Execution",
  "Report generation",
];

function normalizeSchema(schemaData) {
  if (!schemaData || typeof schemaData !== "object") {
    return EMPTY_SCHEMA;
  }
  return {
    database_ready: Boolean(schemaData.database_ready),
    table_count:
      typeof schemaData.table_count === "number"
        ? schemaData.table_count
        : Array.isArray(schemaData.tables)
        ? schemaData.tables.length
        : 0,
    tables: Array.isArray(schemaData.tables) ? schemaData.tables : [],
    formatted_schema: schemaData.formatted_schema || null,
  };
}

function formatFriendlyError(rawError) {
  const text = String(rawError || "").trim();
  const upper = text.toUpperCase();

  if (/\bDROP\b/.test(upper)) {
    return "Your query cannot be executed because DROP commands are not allowed in read-only analytics mode.";
  }
  if (/\bDELETE\b/.test(upper)) {
    return "Your query cannot be executed because DELETE commands are not allowed in read-only analytics mode.";
  }
  if (/\b(INSERT|UPDATE|ALTER|TRUNCATE|CREATE|REPLACE)\b/.test(upper)) {
    return "Your query cannot be executed because data or schema modification commands are not allowed.";
  }
  if (upper.includes("SQL_VALIDATION") || upper.includes("READ_ONLY")) {
    return "Your query was blocked by read-only SQL safety rules.";
  }
  if (upper.includes("INVALID_QUERY_PLAN_RESPONSE")) {
    return "We couldn't plan a safe read-only query for that request. Try rephrasing it as a data question.";
  }
  if (upper.includes("ALL_PROVIDERS_FAILED") || upper.includes("MODEL_UNAVAILABLE")) {
    return "All configured AI providers are currently unavailable. Please check your Gemini API keys or ensure Ollama is running locally.";
  }

  const cleaned = text
    .replace(/Error occurred in file:.*?Error message:\s*/i, "")
    .replace(/\s*\(File:.*?, line \d+\)/i, "")
    .trim();

  return cleaned || "Unable to complete your query. Please try again.";
}

function historyItemToResult(item) {
  return {
    request_id: item.id,
    status: item.status || "completed",
    intent: item.intent || "data_query",
    generated_sql: item.sql || null,
    validated_sql: item.sql || null,
    row_count: item.row_count || 0,
    rows: Array.isArray(item.rows) ? item.rows : [],
    insights: Array.isArray(item.insights) ? item.insights : [],
    chart_data: Array.isArray(item.chart_data) ? item.chart_data : [],
    final_report: item.final_report || null,
    error: item.error || null,
    question: item.question || "",
    similar_queries: Array.isArray(item.similar_queries) ? item.similar_queries : [],
  };
}

function isHealthReady(healthData) {
  return Boolean(
    healthData &&
      healthData.startup_ready !== false &&
      healthData.llm_ready
  );
}

export function App() {
  const [health, setHealth] = useState(null);
  const [schema, setSchema] = useState(EMPTY_SCHEMA);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedTable, setSelectedTable] = useState("");
  const [isSearchingSchema, setIsSearchingSchema] = useState(false);

  const [datasets, setDatasets] = useState([]);
  const [activeDataset, setActiveDataset] = useState("");
  const [isSwitchingDataset, setIsSwitchingDataset] = useState(false);

  const [threadHistory, setThreadHistory] = useState([]);
  const [activeHistoryId, setActiveHistoryId] = useState("");
  const [isDeletingHistory, setIsDeletingHistory] = useState(false);
  const [confirmDeleteThread, setConfirmDeleteThread] = useState(false);

  const [question, setQuestion] = useState("");
  const [maxRetries, setMaxRetries] = useState(2);
  const [isRunningQuery, setIsRunningQuery] = useState(false);
  const [activeStageIndex, setActiveStageIndex] = useState(0);
  const [queryResult, setQueryResult] = useState(null);
  const [errorState, setErrorState] = useState(null);
  const [showErrorDetails, setShowErrorDetails] = useState(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);

  const conversationIdRef = useRef(
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `conv-${Date.now()}`
  );

  useEffect(() => {
    if (!isRunningQuery) {
      setActiveStageIndex(0);
      return;
    }
    const timer = setInterval(() => {
      setActiveStageIndex((prev) =>
        prev < PIPELINE_STAGES.length - 1 ? prev + 1 : prev
      );
    }, 1800);
    return () => clearInterval(timer);
  }, [isRunningQuery]);

  const setFriendlyError = useCallback((raw) => {
    const rawText = String(raw || "Failed to execute query.");
    setShowErrorDetails(false);
    setErrorState({
      summary: formatFriendlyError(rawText),
      details: rawText,
    });
  }, []);

  const clearError = useCallback(() => {
    setErrorState(null);
    setShowErrorDetails(false);
  }, []);

  const loadHistoryForDataset = useCallback(async (datasetName) => {
    if (!datasetName) {
      setThreadHistory([]);
      setActiveHistoryId("");
      setConfirmDeleteThread(false);
      return [];
    }
    try {
      const payload = await fetchQueryHistory({ dataset: datasetName });
      const items = Array.isArray(payload?.items) ? payload.items : [];
      setThreadHistory(items);
      return items;
    } catch {
      setThreadHistory([]);
      return [];
    }
  }, []);

  const refreshHealthAndSchema = useCallback(
    async (queryText = "", datasetName = "") => {
      try {
        const healthData = await fetchHealth();
        setHealth(healthData);
      } catch {
        // Keep previous health state on transient refresh errors.
      }

      const schemaData = await fetchSchema({
        query: queryText,
        topK: 5,
        dataset: datasetName,
      });
      setSchema(normalizeSchema(schemaData));
    },
    []
  );

  useEffect(() => {
    let active = true;

    async function loadInitialState() {
      let currentDataset = "";
      try {
        const dsPayload = await fetchDatasets();
        if (active && dsPayload && typeof dsPayload === "object") {
          const list = Array.isArray(dsPayload.datasets)
            ? dsPayload.datasets
            : [];
          setDatasets(list);
          currentDataset =
            dsPayload.active_dataset ||
            (typeof list[0] === "string" ? list[0] : list[0]?.name) ||
            "";
          setActiveDataset(currentDataset);
        }
      } catch {
        // Fallback if /api/datasets is unavailable
      }

      try {
        const healthData = await fetchHealth();
        if (active) setHealth(healthData);
      } catch {
        if (active) setHealth(null);
      }

      try {
        const schemaData = await fetchSchema({
          query: "",
          topK: 5,
          dataset: currentDataset,
        });
        if (active) setSchema(normalizeSchema(schemaData));
      } catch {
        if (active) setSchema(EMPTY_SCHEMA);
      }

      if (active && currentDataset) {
        await loadHistoryForDataset(currentDataset);
      }
    }

    loadInitialState();
    return () => {
      active = false;
    };
  }, [loadHistoryForDataset]);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    let timer = null;

    const pollHealth = async () => {
      try {
        const data = await fetchHealth({ signal: controller.signal });
        if (!active) return;
        setHealth(data);
        timer = window.setTimeout(pollHealth, isHealthReady(data) ? 30000 : 4000);
      } catch (err) {
        if (!active || err?.name === "AbortError") return;
        timer = window.setTimeout(pollHealth, 6000);
      }
    };

    timer = window.setTimeout(pollHealth, 4000);

    return () => {
      active = false;
      controller.abort();
      if (timer) window.clearTimeout(timer);
    };
  }, []);

  async function handleDatasetChange(nextDataset) {
    if (!nextDataset || nextDataset === activeDataset || isSwitchingDataset) {
      return;
    }

    const previousDataset = activeDataset;
    setIsSwitchingDataset(true);
    clearError();
    setQueryResult(null);
    setActiveHistoryId("");
    setConfirmDeleteThread(false);
    setSearchQuery("");
    setSelectedTable("");

    try {
      const result = await switchDataset(nextDataset);
      const confirmedDataset = result?.active_dataset || nextDataset;
      setActiveDataset(confirmedDataset);
      await refreshHealthAndSchema("", confirmedDataset);
      await loadHistoryForDataset(confirmedDataset);
    } catch (err) {
      setActiveDataset(previousDataset);
      setFriendlyError(err?.message || "Failed to switch dataset.");
    } finally {
      setIsSwitchingDataset(false);
    }
  }

  async function handleDeleteHistory() {
    if (!activeDataset || isDeletingHistory) return;
    if (!confirmDeleteThread) {
      setConfirmDeleteThread(true);
      return;
    }

    setIsDeletingHistory(true);
    clearError();
    try {
      await deleteQueryHistory({ dataset: activeDataset });
      setThreadHistory([]);
      setActiveHistoryId("");
      setConfirmDeleteThread(false);
      setQueryResult(null);
    } catch (err) {
      setFriendlyError(err?.message || "Failed to delete history.");
    } finally {
      setIsDeletingHistory(false);
    }
  }

  function handleSelectHistoryItem(item) {
    if (!item) return;
    clearError();
    setActiveHistoryId(item.id);
    setQuestion(item.question || "");
    if (item.error) {
      setQueryResult(null);
      setFriendlyError(item.error);
    } else {
      setQueryResult(historyItemToResult(item));
    }
  }

  function handleQuestionChange(nextQuestion) {
    setQuestion(nextQuestion);
    if (errorState) {
      clearError();
    }
  }

  async function handleSchemaSearch(nextQuery) {
    setIsSearchingSchema(true);
    clearError();
    try {
      const schemaData = await fetchSchema({
        query: nextQuery,
        topK: 5,
        dataset: activeDataset,
      });
      setSchema(normalizeSchema(schemaData));
    } catch (err) {
      setFriendlyError(err?.message || "Failed to search schema.");
    } finally {
      setIsSearchingSchema(false);
    }
  }

  async function handleResetSchema() {
    setSearchQuery("");
    setSelectedTable("");
    await handleSchemaSearch("");
  }

  async function handleRunQuery(submittedQuestion) {
    setIsRunningQuery(true);
    setActiveStageIndex(0);
    setConfirmDeleteThread(false);
    clearError();
    setQueryResult(null);
    try {
      const data = await runAnalyticsQuery({
        question: submittedQuestion,
        conversationId: conversationIdRef.current,
        maxRetries,
        dataset: activeDataset,
      });
      await loadHistoryForDataset(activeDataset);
      if (data && data.error) {
        setQueryResult(null);
        setFriendlyError(data.error);
      } else {
        setQueryResult({ ...data, question: submittedQuestion });
        if (data?.request_id) {
          setActiveHistoryId(data.request_id);
        }
      }
    } catch (err) {
      setQueryResult(null);
      setFriendlyError(err?.message || "Failed to execute query.");
    } finally {
      setIsRunningQuery(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-[#F6F7FB] font-sans text-[#111827] antialiased">
      <header className="sticky top-0 z-30 h-[68px] border-b border-white/10 bg-[#111827] text-white shadow-sm">
        <div className="flex h-full w-full items-center justify-between gap-4 px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileSidebarOpen((v) => !v)}
              aria-label="Toggle sidebar"
              title="Toggle sidebar"
              className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-lg border border-white/10 bg-[#17223B] text-slate-200 transition hover:bg-white/10 lg:hidden"
            >
              <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M4 6h16M4 12h16M4 18h16" strokeLinecap="round" />
              </svg>
            </button>

            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] bg-gradient-to-br from-[#6D4AFF] to-[#8B5CF6] text-xs font-black tracking-tight text-white shadow-md shadow-[#6D4AFF]/30">
              SQL
            </div>

            <div className="min-w-0">
              <div className="flex items-center gap-2.5">
                <h1 className="truncate text-[19px] font-bold leading-tight tracking-tight text-white">
                  Talk2SQL
                </h1>
                {activeDataset && (
                  <span className="hidden items-center gap-1 rounded-md border border-[#6D4AFF]/40 bg-[#6D4AFF]/20 px-2 py-0.5 font-mono text-[11px] font-medium text-[#C4B5FD] sm:inline-flex">
                    <span className="text-[#8B5CF6]">#</span>
                    thread: {activeDataset}
                  </span>
                )}
              </div>
              <p className="truncate text-[12px] text-[#94A3B8]">
                Dataset-Threaded SQL Chatbot &amp; Vector Query Memory
              </p>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2.5">
            {datasets.length > 0 && (
              <label className="flex items-center gap-2 rounded-[9px] border border-white/15 bg-[#17223B] px-3 py-1.5 text-[12px] font-medium text-slate-200 transition hover:border-white/25">
                <svg className="h-3.5 w-3.5 text-[#8B5CF6]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <ellipse cx="12" cy="5" rx="9" ry="3" />
                  <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
                  <path d="M3 12c0 1.66 4 3 9 3s9-1.34 9-3" />
                </svg>
                <span className="hidden text-[#94A3B8] sm:inline">Dataset:</span>
                <select
                  aria-label="Dataset"
                  value={activeDataset}
                  disabled={isSwitchingDataset || isRunningQuery}
                  onChange={(e) => handleDatasetChange(e.target.value)}
                  className="cursor-pointer bg-transparent font-mono text-[12px] font-semibold text-white focus:outline-none disabled:opacity-50"
                >
                  {datasets.map((ds) => {
                    const value = typeof ds === "string" ? ds : ds.name;
                    const label = typeof ds === "string" ? ds : ds.label || ds.name;
                    return (
                      <option key={value} value={value} className="bg-[#111827] text-white">
                        {label}
                      </option>
                    );
                  })}
                </select>
              </label>
            )}

            {health?.environment && (
              <span className="hidden items-center gap-1.5 rounded-full border border-[#16A34A]/35 bg-[#16A34A]/15 px-2.5 py-1 text-[11px] font-semibold text-[#86EFAC] sm:inline-flex">
                <span className="h-1.5 w-1.5 rounded-full bg-[#16A34A]" />
                {health.environment}
              </span>
            )}
          </div>
        </div>
      </header>

      <div className="flex flex-1 w-full bg-[#F6F7FB]">
        <aside
          className={`${
            mobileSidebarOpen ? "fixed inset-y-[68px] left-0 z-20 flex" : "hidden lg:flex"
          } h-[calc(100vh-68px)] w-[300px] shrink-0 flex-col gap-5 overflow-y-auto border-r border-white/10 bg-[#111827] p-4 text-slate-200 lg:sticky lg:top-[68px] lg:w-[320px]`}
        >
          {datasets.length > 0 && (
            <section aria-label="Dataset Threads" className="w-full space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <h2 className="flex items-center gap-2 text-[12px] font-semibold uppercase tracking-wider text-slate-300">
                  <svg className="h-3.5 w-3.5 text-[#8B5CF6]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                  </svg>
                  Dataset Threads
                </h2>

                <button
                  type="button"
                  onClick={handleDeleteHistory}
                  disabled={isDeletingHistory || threadHistory.length === 0}
                  title={confirmDeleteThread ? "Confirm delete thread history" : "Delete thread history"}
                  className={`flex h-7 w-7 cursor-pointer items-center justify-center rounded-md border transition disabled:cursor-not-allowed disabled:opacity-35 ${
                    confirmDeleteThread
                      ? "border-[#EF4444] bg-[#EF4444] text-white"
                      : "border-white/10 bg-[#17223B] text-slate-400 hover:border-[#EF4444]/50 hover:text-[#FCA5A5]"
                  }`}
                >
                  <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <polyline points="3 6 5 6 21 6" />
                    <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
                    <path d="M10 11v6M14 11v6" />
                  </svg>
                </button>
              </div>

              <button
                type="button"
                onClick={handleDeleteHistory}
                disabled={isDeletingHistory || threadHistory.length === 0}
                className={`flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-[9px] border px-3 py-1.5 text-[12px] font-medium transition disabled:cursor-not-allowed disabled:opacity-40 ${
                  confirmDeleteThread
                    ? "border-[#EF4444] bg-[#EF4444] text-white hover:bg-red-600"
                    : "border-white/10 bg-[#17223B] text-slate-300 hover:border-[#EF4444]/40 hover:bg-[#EF4444]/10 hover:text-[#FCA5A5]"
                }`}
              >
                {isDeletingHistory
                  ? "Deleting..."
                  : confirmDeleteThread
                  ? "Confirm Delete History"
                  : "Delete History"}
              </button>

              {confirmDeleteThread && (
                <button
                  type="button"
                  onClick={() => setConfirmDeleteThread(false)}
                  className="w-full cursor-pointer rounded-[9px] border border-white/10 bg-transparent px-3 py-1 text-[11px] font-medium text-slate-400 hover:bg-white/5 hover:text-white"
                >
                  Cancel
                </button>
              )}

              <div className="w-full space-y-1.5 pt-0.5">
                {datasets.map((ds) => {
                  const dsName = typeof ds === "string" ? ds : ds.name;
                  const dsLabel = typeof ds === "string" ? ds : ds.label || ds.name;
                  const isCurrent = dsName === activeDataset;
                  return (
                    <button
                      key={dsName}
                      type="button"
                      disabled={isSwitchingDataset || isRunningQuery}
                      onClick={() => {
                        handleDatasetChange(dsName);
                        setMobileSidebarOpen(false);
                      }}
                      className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-[9px] px-3 py-2.5 text-left text-[12px] font-medium transition ${
                        isCurrent
                          ? "border border-[#6D4AFF]/50 bg-[#6D4AFF]/20 text-white"
                          : "border border-white/5 bg-[#17223B]/60 text-slate-300 hover:bg-[#17223B] hover:text-white"
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <span
                          className={`h-2 w-2 shrink-0 rounded-full ${
                            isCurrent ? "bg-[#8B5CF6]" : "bg-slate-500"
                          }`}
                        />
                        <span className="truncate font-mono">{dsLabel}</span>
                      </span>
                      <span
                        className={`shrink-0 rounded-md px-1.5 py-0.5 text-[10px] font-medium ${
                          isCurrent
                            ? "bg-[#6D4AFF]/30 text-[#DDD6FE]"
                            : "bg-white/5 text-slate-400"
                        }`}
                      >
                        {isCurrent ? `${threadHistory.length} stored` : "thread"}
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>
          )}

          <div className="border-t border-white/10" />

          <SchemaSidebar
            health={health}
            schema={schema}
            searchQuery={searchQuery}
            selectedTable={selectedTable}
            onSelectTable={setSelectedTable}
            onSearchChange={setSearchQuery}
            onSearchSubmit={handleSchemaSearch}
            onResetSchema={handleResetSchema}
            isSearching={isSearchingSchema || isSwitchingDataset}
          />
        </aside>

        <main className="min-w-0 flex-1 p-4 sm:p-6">
          <div className="mx-auto max-w-[1360px] space-y-5">
            {threadHistory.length > 0 && (
              <section
                aria-label="Thread Query History"
                className="rounded-[12px] border border-[#E5E7EB] bg-white p-4 shadow-xs"
              >
                <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <svg className="h-4 w-4 text-[#6D4AFF]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
                      <path d="M3 3v5h5" />
                      <path d="M12 7v5l3 3" />
                    </svg>
                    <h2 className="text-[14px] font-semibold tracking-tight text-[#111827]">
                      Vector History —{" "}
                      <span className="uppercase">{activeDataset || "thread"}</span>{" "}
                      <span className="font-mono text-[12px] font-medium text-[#64748B]">
                        ({threadHistory.length})
                      </span>
                    </h2>
                  </div>
                  <span className="text-[12px] text-[#64748B]">
                    Click a prompt to inspect SQL &amp; results
                  </span>
                </div>

                <div className="max-h-40 space-y-1.5 overflow-y-auto pr-1">
                  {threadHistory.map((item) => {
                    const selected = item.id === activeHistoryId;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => handleSelectHistoryItem(item)}
                        className={`flex w-full cursor-pointer items-center justify-between gap-3 rounded-[9px] border px-3 py-2 text-left text-[13px] transition ${
                          selected
                            ? "border-[#6D4AFF]/40 bg-[#6D4AFF]/5 font-medium text-[#111827]"
                            : "border-[#E5E7EB] bg-[#F6F7FB]/70 text-[#334155] hover:border-[#6D4AFF]/30 hover:bg-[#6D4AFF]/5"
                        }`}
                      >
                        <span className="flex min-w-0 flex-1 items-center gap-2">
                          <span
                            className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                              item.error ? "bg-[#EF4444]" : "bg-[#3B82F6]"
                            }`}
                          />
                          <span className="truncate">{item.question}</span>
                        </span>
                        <span className="flex shrink-0 items-center gap-2 font-mono text-[11px] text-[#64748B]">
                          {item.error ? (
                            <span className="text-[#EF4444]">error</span>
                          ) : (
                            <span>
                              ({item.row_count ?? 0}{" "}
                              {(item.row_count ?? 0) === 1 ? "row" : "rows"})
                            </span>
                          )}
                          <span className="text-slate-400">›</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </section>
            )}

            <QueryComposer
              question={question}
              activeDataset={activeDataset}
              selectedTable={selectedTable}
              onQuestionChange={handleQuestionChange}
              maxRetries={maxRetries}
              onMaxRetriesChange={setMaxRetries}
              isLoading={isRunningQuery || isSwitchingDataset}
              onSubmit={handleRunQuery}
            />

            {isRunningQuery && (
              <section
                aria-label="Execution Progress"
                className="rounded-[12px] border border-[#6D4AFF]/25 bg-white p-5 shadow-xs"
              >
                <div className="mb-3 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-[13px] font-semibold text-[#111827]">
                    <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-[#6D4AFF]" />
                    Running LangGraph SQL Pipeline...
                  </div>
                  <span className="font-mono text-[11px] text-[#64748B]">
                    Step {activeStageIndex + 1} of {PIPELINE_STAGES.length}
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
                  {PIPELINE_STAGES.map((stage, idx) => {
                    const isDone = idx < activeStageIndex;
                    const isActive = idx === activeStageIndex;
                    return (
                      <div
                        key={stage}
                        className={`rounded-[8px] border px-2.5 py-2 text-[11px] font-medium transition ${
                          isDone
                            ? "border-[#16A34A]/30 bg-[#16A34A]/10 text-[#15803D]"
                            : isActive
                            ? "border-[#6D4AFF]/40 bg-[#6D4AFF]/10 text-[#5B21B6]"
                            : "border-[#E5E7EB] bg-[#F6F7FB] text-[#64748B]"
                        }`}
                      >
                        {stage}
                      </div>
                    );
                  })}
                </div>

                <div className="mt-4 space-y-2 animate-pulse">
                  <div className="h-3 w-2/3 rounded bg-slate-200" />
                  <div className="h-16 w-full rounded-[9px] bg-slate-100" />
                </div>
              </section>
            )}

            {errorState && !isRunningQuery && (
              <div
                role="alert"
                className="rounded-[12px] border border-[#EF4444]/30 bg-[#FEF2F2] px-4 py-3.5 text-[13px] text-[#991B1B] shadow-xs"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-2.5">
                    <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-[#EF4444]" />
                    <p className="font-medium leading-relaxed">{errorState.summary}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowErrorDetails((prev) => !prev)}
                    aria-expanded={showErrorDetails}
                    className="shrink-0 cursor-pointer rounded-[8px] border border-[#EF4444]/30 bg-white px-2.5 py-1 text-[11px] font-semibold text-[#B91C1C] transition hover:bg-red-50"
                  >
                    {showErrorDetails ? "Hide details" : "Details"}
                  </button>
                </div>
                {showErrorDetails && (
                  <pre className="mt-3 overflow-x-auto rounded-[9px] border border-[#EF4444]/25 bg-[#111827] p-3 font-mono text-[12px] whitespace-pre-wrap text-[#FCA5A5]">
                    {errorState.details}
                  </pre>
                )}
              </div>
            )}

            {!queryResult && !errorState && !isRunningQuery && (
              <section className="rounded-[12px] border border-dashed border-[#E5E7EB] bg-white px-6 py-10 text-center">
                <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-xl bg-[#6D4AFF]/10 text-[#6D4AFF]">
                  <svg className="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <ellipse cx="12" cy="5" rx="9" ry="3" />
                    <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
                    <path d="M3 12c0 1.66 4 3 9 3s9-1.34 9-3" />
                  </svg>
                </div>
                <h3 className="text-[15px] font-semibold text-[#111827]">
                  Ready to query {activeDataset || "your database"}
                </h3>
                <p className="mx-auto mt-1 max-w-md text-[13px] text-[#64748B]">
                  Ask a question above or click one of the quick prompts to generate, validate, and execute read-only SQL through the LangGraph pipeline.
                </p>
              </section>
            )}

            {queryResult && !errorState && !isRunningQuery && (
              <div className="space-y-5">
                <SqlInspectorCard result={queryResult} />
                <ChartAndInsights
                  rows={queryResult.rows}
                  chartData={queryResult.chart_data}
                  insights={queryResult.insights}
                />
                <ResultsTable
                  rows={queryResult.rows}
                  rowCount={queryResult.row_count}
                  datasetName={activeDataset}
                />
              </div>
            )}

            <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E5E7EB] pt-4 text-[12px] text-[#64748B]">
              <span>Built with Talk2SQL • Powered by LangGraph</span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-[#16A34A]" />
                {health?.environment
                  ? `${health.environment.charAt(0).toUpperCase()}${health.environment.slice(1)} Environment`
                  : "Analytics Workspace"}
              </span>
            </footer>
          </div>
        </main>
      </div>
    </div>
  );
}

export default App;