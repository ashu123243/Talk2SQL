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

export function buildSchemaUrl(
  { query = "", topK = 5, dataset = "" } = {},
  baseUrl = getApiBaseUrl()
) {
  const params = new URLSearchParams();
  if (typeof query === "string" && query.trim()) {
    params.set("query", query.trim());
  }
  const safeTopK = Number.isInteger(topK) && topK >= 1 ? topK : 5;
  params.set("top_k", String(safeTopK));
  if (typeof dataset === "string" && dataset.trim()) {
    params.set("dataset", dataset.trim());
  }
  return `${baseUrl}/api/schema?${params.toString()}`;
}

export function buildQueryPayload({
  question,
  conversationId = null,
  maxRetries = null,
  sampleRows = null,
  dataset = null,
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
  if (typeof dataset === "string" && dataset.trim()) {
    payload.dataset = dataset.trim();
  }

  return payload;
}

async function parseJsonResponse(response) {
  let body = {};
  try {
    body = await response.json();
  } catch {
    body = {};
  }

  if (!response.ok) {
    const message =
      body.detail ||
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
  signal,
} = {}) {
  const response = await fetchImpl(`${baseUrl}/health`, {
    method: "GET",
    cache: "no-store",
    headers: { Accept: "application/json" },
    signal,
  });
  return parseJsonResponse(response);
}

export async function fetchDatasets({
  baseUrl = getApiBaseUrl(),
  fetchImpl = fetch,
  signal,
} = {}) {
  const response = await fetchImpl(`${baseUrl}/api/datasets`, {
    method: "GET",
    cache: "no-store",
    headers: { Accept: "application/json" },
    signal,
  });
  return parseJsonResponse(response);
}

export async function switchDataset(
  dataset,
  { baseUrl = getApiBaseUrl(), fetchImpl = fetch, signal } = {}
) {
  if (typeof dataset !== "string" || !dataset.trim()) {
    throw new Error("Dataset name must be a non-empty string.");
  }

  const response = await fetchImpl(`${baseUrl}/api/dataset`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ dataset: dataset.trim() }),
    signal,
  });
  return parseJsonResponse(response);
}

export async function fetchSchema({
  query = "",
  topK = 5,
  dataset = "",
  baseUrl = getApiBaseUrl(),
  fetchImpl = fetch,
  signal,
} = {}) {
  const url = buildSchemaUrl({ query, topK, dataset }, baseUrl);
  const response = await fetchImpl(url, {
    method: "GET",
    cache: "no-store",
    headers: { Accept: "application/json" },
    signal,
  });
  return parseJsonResponse(response);
}

export async function fetchQueryHistory({
  dataset = "",
  baseUrl = getApiBaseUrl(),
  fetchImpl = fetch,
  signal,
} = {}) {
  const params = new URLSearchParams();
  if (typeof dataset === "string" && dataset.trim()) {
    params.set("dataset", dataset.trim());
  }
  const qs = params.toString();
  const url = `${baseUrl}/api/history${qs ? `?${qs}` : ""}`;
  const response = await fetchImpl(url, {
    method: "GET",
    cache: "no-store",
    headers: { Accept: "application/json" },
    signal,
  });
  return parseJsonResponse(response);
}

export async function deleteQueryHistory({
  dataset = "",
  all = false,
  baseUrl = getApiBaseUrl(),
  fetchImpl = fetch,
  signal,
} = {}) {
  const params = new URLSearchParams();
  if (all) {
    params.set("all", "true");
  } else if (typeof dataset === "string" && dataset.trim()) {
    params.set("dataset", dataset.trim());
  }
  const qs = params.toString();
  const url = `${baseUrl}/api/history${qs ? `?${qs}` : ""}`;
  const response = await fetchImpl(url, {
    method: "DELETE",
    headers: { Accept: "application/json" },
    signal,
  });
  return parseJsonResponse(response);
}

export async function runAnalyticsQuery({
  question,
  conversationId = null,
  maxRetries = null,
  sampleRows = null,
  dataset = null,
  baseUrl = getApiBaseUrl(),
  fetchImpl = fetch,
  signal,
} = {}) {
  const payload = buildQueryPayload({
    question,
    conversationId,
    maxRetries,
    sampleRows,
    dataset,
  });

  const response = await fetchImpl(`${baseUrl}/api/query`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
    signal,
  });

  return parseJsonResponse(response);
}