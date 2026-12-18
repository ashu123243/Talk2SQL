/**
 * Query composer component for entering natural language questions and SQL retry limits.
 */

import React from "react";

const DEFAULT_SAMPLES = [
  "Show total revenue by region for the last 6 months",
  "List top 10 customers by total order value",
  "Compare monthly order counts and average order size",
];

const FLIGHT_SAMPLES = [
  "List all airports with their city and code",
  "Count total airports by city",
  "Show available records in the date table",
];

export function QueryComposer({
  question = "",
  activeDataset = "",
  selectedTable = "",
  onQuestionChange = () => {},
  maxRetries = 2,
  onMaxRetriesChange = () => {},
  isLoading = false,
  onSubmit = () => {},
}) {
  const trimmedQuestion = typeof question === "string" ? question.trim() : "";
  const canSubmit = Boolean(trimmedQuestion) && !isLoading;

  const isFlightDataset = String(activeDataset || "")
    .toLowerCase()
    .includes("flight");

  const samples = isFlightDataset
    ? FLIGHT_SAMPLES
    : selectedTable
    ? [`Show rows from ${selectedTable}`, ...DEFAULT_SAMPLES.slice(0, 2)]
    : DEFAULT_SAMPLES;

  function handleFormSubmit(event) {
    event.preventDefault();
    if (!canSubmit) {
      return;
    }
    onSubmit(trimmedQuestion);
  }

  function handleKeyDown(event) {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && canSubmit) {
      event.preventDefault();
      onSubmit(trimmedQuestion);
    }
  }

  return (
    <section
      aria-label="Query Composer"
      className="rounded-[12px] border border-[#E5E7EB] bg-white p-5 shadow-xs"
    >
      <form onSubmit={handleFormSubmit} className="space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[#6D4AFF]/10 text-[#6D4AFF]">
              <svg
                className="h-4 w-4"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
              >
                <path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2L12 3z" />
              </svg>
            </span>
            <h2 className="text-[16px] font-semibold tracking-tight text-[#111827]">
              Ask Your Data
            </h2>
            {selectedTable && (
              <span className="rounded-md bg-[#6D4AFF]/10 px-2 py-0.5 font-mono text-[11px] font-medium text-[#6D4AFF]">
                table: {selectedTable}
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            {question && !isLoading && (
              <button
                type="button"
                onClick={() => onQuestionChange("")}
                className="cursor-pointer rounded-[8px] border border-[#E5E7EB] bg-white px-3 py-1.5 text-[12px] font-medium text-[#334155] transition hover:bg-[#F6F7FB]"
              >
                Clear
              </button>
            )}

            <label className="flex items-center gap-1.5 rounded-[8px] border border-[#E5E7EB] bg-[#F6F7FB] px-2.5 py-1.5 text-[12px] font-medium text-[#64748B]">
              <span>Max Retries:</span>
              <select
                aria-label="Max Retries"
                value={maxRetries}
                disabled={isLoading}
                onChange={(e) => onMaxRetriesChange(Number(e.target.value))}
                className="cursor-pointer bg-transparent font-mono font-semibold text-[#111827] focus:outline-none disabled:opacity-50"
              >
                {[0, 1, 2, 3, 4, 5].map((count) => (
                  <option key={count} value={count}>
                    {count}
                  </option>
                ))}
              </select>
            </label>

            <button
              type="submit"
              disabled={!canSubmit}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-[9px] bg-[#6D4AFF] px-4 py-1.5 text-[13px] font-semibold text-white shadow-xs transition hover:bg-[#5B3DF5] disabled:cursor-not-allowed disabled:opacity-45"
            >
              {isLoading ? "Running..." : "Run Query"}
              {!isLoading && (
                <svg
                  className="h-3.5 w-3.5"
                  viewBox="0 0 24 24"
                  fill="currentColor"
                >
                  <path d="M8 5v14l11-7z" />
                </svg>
              )}
            </button>
          </div>
        </div>

        <p className="flex items-center gap-1.5 text-[12px] text-[#64748B]">
          <svg
            className="h-3.5 w-3.5 shrink-0 text-[#3B82F6]"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
          >
            <circle cx="12" cy="12" r="10" />
            <path d="M12 16v-4M12 8h.01" strokeLinecap="round" />
          </svg>
          <span>
            Press{" "}
            <kbd className="rounded border border-[#E5E7EB] bg-[#F6F7FB] px-1.5 py-0.5 font-mono text-[11px] font-medium text-[#111827]">
              Ctrl+Enter
            </kbd>{" "}
            to run through the LangGraph SQL pipeline.
          </span>
        </p>

        <div className="relative">
          <textarea
            rows={2}
            value={question}
            disabled={isLoading}
            onChange={(e) => onQuestionChange(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              selectedTable
                ? `Ask a question about ${selectedTable}...`
                : "Ask a question about your tables, metrics, trends, or comparisons..."
            }
            className="w-full resize-y rounded-[9px] border border-[#E5E7EB] bg-[#F6F7FB]/50 px-3.5 py-3 pr-12 text-[14px] leading-relaxed text-[#111827] placeholder-[#94A3B8] transition focus:border-[#6D4AFF] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#6D4AFF]/15 disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={!canSubmit}
            title="Run Query"
            aria-label="Send query"
            className="absolute right-2.5 bottom-3 flex h-8 w-8 cursor-pointer items-center justify-center rounded-[8px] bg-[#6D4AFF] text-white transition hover:bg-[#5B3DF5] disabled:cursor-not-allowed disabled:opacity-40"
          >
            <svg
              className="h-3.5 w-3.5"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
            >
              <path d="M22 2L11 13" />
              <path d="M22 2L15 22l-4-9-9-4 20-7z" />
            </svg>
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-0.5">
          {samples.map((sample) => (
            <button
              key={sample}
              type="button"
              disabled={isLoading}
              onClick={() => onQuestionChange(sample)}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-[#6D4AFF]/20 bg-[#6D4AFF]/5 px-3 py-1 text-[12px] font-medium text-[#5B21B6] transition hover:border-[#6D4AFF]/40 hover:bg-[#6D4AFF]/10 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <svg
                className="h-3 w-3 shrink-0 text-[#8B5CF6]"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
              >
                <path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2L12 3z" />
              </svg>
              {sample}
            </button>
          ))}
        </div>
      </form>
    </section>
  );
}

export default QueryComposer;