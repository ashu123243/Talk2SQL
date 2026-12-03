/**
 * Main application shell for Talk2SQL analytics UI.
 */

import React, { useEffect, useRef, useState } from "react";
import { fetchHealth, fetchSchema, runAnalyticsQuery } from "./api/talk2sqlApi";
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

export function App() {
  const [health, setHealth] = useState(null);
  const [schema, setSchema] = useState(EMPTY_SCHEMA);
  const [searchQuery, setSearchQuery] = useState("");
  const [isSearchingSchema, setIsSearchingSchema] = useState(false);

  const [question, setQuestion] = useState("");
  const [maxRetries, setMaxRetries] = useState(2);
  const [isRunningQuery, setIsRunningQuery] = useState(false);
  const [queryResult, setQueryResult] = useState(null);
  const [errorMessage, setErrorMessage] = useState(null);

  const conversationIdRef = useRef(
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `conv-${Date.now()}`
  );

  useEffect(() => {
    let active = true;

    async function loadInitialState() {
      try {
        const healthData = await fetchHealth();
        if (active) {
          setHealth(healthData);
        }
      } catch {
        if (active) {
          setHealth(null);
        }
      }

      try {
        const schemaData = await fetchSchema();
        if (active && schemaData && typeof schemaData === "object") {
          setSchema({
            database_ready: Boolean(schemaData.database_ready),
            table_count:
              typeof schemaData.table_count === "number"
                ? schemaData.table_count
                : Array.isArray(schemaData.tables)
                ? schemaData.tables.length
                : 0,
            tables: Array.isArray(schemaData.tables) ? schemaData.tables : [],
            formatted_schema: schemaData.formatted_schema || null,
          });
        }
      } catch {
        if (active) {
          setSchema(EMPTY_SCHEMA);
        }
      }
    }

    loadInitialState();
    return () => {
      active = false;
    };
  }, []);

  async function handleSchemaSearch(nextQuery) {
    setIsSearchingSchema(true);
    setErrorMessage(null);
    try {
      const schemaData = await fetchSchema({ query: nextQuery, topK: 5 });
      setSchema({
        database_ready: Boolean(schemaData.database_ready),
        table_count:
          typeof schemaData.table_count === "number"
            ? schemaData.table_count
            : Array.isArray(schemaData.tables)
            ? schemaData.tables.length
            : 0,
        tables: Array.isArray(schemaData.tables) ? schemaData.tables : [],
        formatted_schema: schemaData.formatted_schema || null,
      });
    } catch (err) {
      setErrorMessage(err?.message || "Failed to search schema.");
    } finally {
      setIsSearchingSchema(false);
    }
  }

  async function handleResetSchema() {
    setSearchQuery("");
    await handleSchemaSearch("");
  }

  async function handleRunQuery(submittedQuestion) {
    setIsRunningQuery(true);
    setErrorMessage(null);
    try {
      const data = await runAnalyticsQuery({
        question: submittedQuestion,
        conversationId: conversationIdRef.current,
        maxRetries,
      });
      setQueryResult(data);
      if (data && data.error) {
        setErrorMessage(String(data.error));
      }
    } catch (err) {
      setErrorMessage(err?.message || "Failed to execute query.");
    } finally {
      setIsRunningQuery(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-100 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-4 py-3">
          <div>
            <h1 className="text-lg font-bold tracking-tight text-slate-900">
              Talk2SQL
            </h1>
            <p className="text-xs text-slate-500">
              Natural Language to SQL Analytics Workbench
            </p>
          </div>
          {health?.environment && (
            <span className="rounded-md bg-slate-100 px-2.5 py-1 font-mono text-xs text-slate-600">
              {health.environment}
            </span>
          )}
        </div>
      </header>

      <main className="mx-auto flex max-w-7xl flex-col lg:flex-row gap-6 px-4 py-6">
        <SchemaSidebar
          health={health}
          schema={schema}
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          onSearchSubmit={handleSchemaSearch}
          onResetSchema={handleResetSchema}
          isSearching={isSearchingSchema}
        />

        <div className="flex-1 min-w-0 space-y-5">
          <QueryComposer
            question={question}
            onQuestionChange={setQuestion}
            maxRetries={maxRetries}
            onMaxRetriesChange={setMaxRetries}
            isLoading={isRunningQuery}
            onSubmit={handleRunQuery}
          />

          {errorMessage && (
            <div
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
            >
              {errorMessage}
            </div>
          )}

          {queryResult && (
            <>
              <SqlInspectorCard result={queryResult} />
              <ChartAndInsights
                chartData={queryResult.chart_data}
                insights={queryResult.insights}
              />
              <ResultsTable
                rows={queryResult.rows}
                rowCount={queryResult.row_count}
              />
            </>
          )}
        </div>
      </main>
    </div>
  );
}

export default App;