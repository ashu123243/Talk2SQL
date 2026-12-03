/**
 * API client helpers for communicating with the Talk2SQL FastAPI backend.
 */

const DEFAULT_API_BASE_URL = "http://localhost:8000";

export function getApiBaseUrl() {
  const configured =
    typeof import.meta !== "undefined" &&
    import.meta.env &&
    import.meta.env.VITE_API_BASE_URL;
  if (typeof configured === "string" && configured.trim()) {
    return configured.trim().replace(/\/+$/, "");
  }
  return DEFAULT_API_BASE_URL;
}

export function buildSchemaUrl({ query = "", topK = 5 } = {}, baseUrl = getApiBaseUrl()) {
  const params = new URLSearchParams();
  if (typeof query === "string" && query.trim()) {
    params.set("query", query.trim());
  }
  const safeTopK = Number.isInteger(topK) && topK >= 1 ? topK : 5;
  params.set("top_k", String(safeTopK));
  return `${baseUrl}/api/schema?${params.toString()}`;
}

export function buildQueryPayload({
  question,
  conversationId = null,
  maxRetries = null,
  sampleRows = null,
}) {
  if (typeof question !== "string" || !question.trim()) {
    throw new Error("Question must be a non-empty string.");
  }

  const payload = {
    question: question.trim(),
  };

  if (typeof conversationId === "string" && conversationId.trim()) {
    payload.conversation_id = conversationId.trim();
  }
  if (Number.isInteger(maxRetries) && maxRetries >= 0 && maxRetries <= 5) {
    payload.max_retries = maxRetries;
  }
  if (Array.isArray(sampleRows)) {
    payload.sample_rows = sampleRows;
  }

  return payload;
}

async function parseJsonResponse(response, fetchImpl = fetch) {
  let body = {};
  try {
    body = await response.json();
  } catch {
    body = {};
  }

  if (!response.ok) {
    const message =
      body.message ||
      body.error ||
      `HTTP ${response.status}: Request to Talk2SQL API failed.`;
    const err = new Error(message);
    err.status = response.status;
    err.errorCode = body.error_code || null;
    throw err;
  }

  return body;
}

export async function fetchHealth({
  baseUrl = getApiBaseUrl(),
  fetchImpl = fetch,
} = {}) {
  const response = await fetchImpl(`${baseUrl}/health`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  return parseJsonResponse(response, fetchImpl);
}

export async function fetchSchema({
  query = "",
  topK = 5,
  baseUrl = getApiBaseUrl(),
  fetchImpl = fetch,
} = {}) {
  const url = buildSchemaUrl({ query, topK }, baseUrl);
  const response = await fetchImpl(url, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  return parseJsonResponse(response, fetchImpl);
}

export async function runAnalyticsQuery({
  question,
  conversationId = null,
  maxRetries = null,
  sampleRows = null,
  baseUrl = getApiBaseUrl(),
  fetchImpl = fetch,
} = {}) {
  const payload = buildQueryPayload({
    question,
    conversationId,
    maxRetries,
    sampleRows,
  });

  const response = await fetchImpl(`${baseUrl}/api/query`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
  });

  return parseJsonResponse(response, fetchImpl);
}