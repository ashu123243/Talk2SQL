/**
 * Query composer component for entering natural language questions and SQL retry limits.
 */

import React from "react";

const SAMPLE_QUESTIONS = [
  "Show total revenue by region for the last 6 months",
  "List top 10 customers by total order value",
  "Compare monthly order counts and average order size",
];

export function QueryComposer({
  question = "",
  onQuestionChange = () => {},
  maxRetries = 2,
  onMaxRetriesChange = () => {},
  isLoading = false,
  onSubmit = () => {},
}) {
  const trimmedQuestion = typeof question === "string" ? question.trim() : "";
  const canSubmit = Boolean(trimmedQuestion) && !isLoading;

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
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-800">
            Ask Your Data
          </h2>
          <p className="text-xs text-slate-500">
            Press Ctrl+Enter to run through the LangGraph SQL pipeline.
          </p>
        </div>

        <label className="flex items-center gap-2 text-xs font-medium text-slate-700">
          <span>Max Retries</span>
          <select
            aria-label="Max Retries"
            value={maxRetries}
            disabled={isLoading}
            onChange={(e) => onMaxRetriesChange(Number(e.target.value))}
            className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none disabled:opacity-50"
          >
            {[0, 1, 2, 3, 4, 5].map((count) => (
              <option key={count} value={count}>
                {count}
              </option>
            ))}
          </select>
        </label>
      </div>

      <form onSubmit={handleFormSubmit} className="space-y-3">
        <textarea
          rows={3}
          value={question}
          disabled={isLoading}
          onChange={(e) => onQuestionChange(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Ask a question about your tables, metrics, trends, or comparisons..."
          className="w-full rounded-lg border border-slate-300 p-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
        />

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {SAMPLE_QUESTIONS.map((sample) => (
              <button
                key={sample}
                type="button"
                disabled={isLoading}
                onClick={() => onQuestionChange(sample)}
                className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-700 hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700 disabled:opacity-50"
              >
                {sample}
              </button>
            ))}
          </div>

          <button
            type="submit"
            disabled={!canSubmit}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isLoading ? "Running Query..." : "Run Query"}
          </button>
        </div>
      </form>
    </section>
  );
}

export default QueryComposer;