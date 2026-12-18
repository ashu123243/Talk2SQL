"""Dataset-scoped vector and history store for past Talk2SQL queries."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import threading
from typing import Any
from uuid import uuid4

from backend.core.logging_config import get_logger

try:
    import chromadb  # type: ignore
except Exception:  # pragma: no cover
    chromadb = None


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_]+", (text or "").lower())


def _compute_bag_vector(text: str, dim: int = 256) -> list[float]:
    vec = [0.0] * dim
    tokens = _tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.md5(tok.encode("utf-8")).hexdigest()
        idx = int(digest[:8], 16) % dim
        sign = -1.0 if (int(digest[8:10], 16) % 2) else 1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


class QueryHistoryVectorStore:
    """Persist and semantically search query history per dataset thread."""

    def __init__(
        self,
        persist_directory: str = "data/query_history",
        chroma_directory: str = "data/chroma_query_history",
    ) -> None:
        self._logger = get_logger("vectorstore.query_history")
        self._lock = threading.Lock()
        self.persist_dir = Path(persist_directory)
        self.persist_dir.mkdir(parents=True, exist_ok=True)

        self._chroma_client = None
        if chromadb is not None:
            try:
                chroma_path = Path(chroma_directory)
                chroma_path.mkdir(parents=True, exist_ok=True)
                self._chroma_client = chromadb.PersistentClient(path=str(chroma_path))
            except Exception as exc:
                self._logger.warning(
                    "Chroma persistent client unavailable for query history (%s); using local vector index.",
                    type(exc).__name__,
                )
                self._chroma_client = None

    @staticmethod
    def _safe_dataset_slug(dataset: str) -> str:
        clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (dataset or "default").strip())
        return clean[:48] or "default"

    def _history_file(self, dataset: str) -> Path:
        return self.persist_dir / f"{self._safe_dataset_slug(dataset)}.json"

    def _read_records(self, dataset: str) -> list[dict[str, Any]]:
        path = self._history_file(dataset)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _write_records(self, dataset: str, records: list[dict[str, Any]]) -> None:
        path = self._history_file(dataset)
        path.write_text(json.dumps(records, indent=2, default=str), encoding="utf-8")

    def _get_chroma_collection(self, dataset: str, create: bool = True):
        if self._chroma_client is None:
            return None
        col_name = f"qhist_{self._safe_dataset_slug(dataset)}"
        try:
            if create:
                return self._chroma_client.get_or_create_collection(name=col_name)
            return self._chroma_client.get_collection(name=col_name)
        except Exception:
            return None

    def record_query(
        self,
        dataset: str,
        question: str,
        sql: str | None = None,
        status: str = "completed",
        row_count: int = 0,
        rows: list[dict[str, Any]] | None = None,
        insights: list[str] | None = None,
        chart_data: list[dict[str, Any]] | None = None,
        final_report: str | None = None,
        error: str | None = None,
        intent: str | None = None,
    ) -> dict[str, Any]:
        """Store a query turn in dataset history and index its embedding in the vector DB."""

        clean_dataset = (dataset or "default").strip()
        clean_question = (question or "").strip()
        if not clean_question:
            raise ValueError("question must be non-empty")

        entry_id = str(uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        clean_sql = (sql or "").strip()
        embedding = _compute_bag_vector(
            f"{clean_question}\n{clean_sql}\n{final_report or ''}"
        )

        record: dict[str, Any] = {
            "id": entry_id,
            "dataset": clean_dataset,
            "thread_name": clean_dataset,
            "created_at": created_at,
            "question": clean_question,
            "intent": intent,
            "sql": clean_sql or None,
            "status": status,
            "row_count": int(row_count or 0),
            "rows": list(rows or []),
            "insights": list(insights or []),
            "chart_data": list(chart_data or []),
            "final_report": final_report,
            "error": error,
            "embedding": embedding,
        }

        with self._lock:
            records = self._read_records(clean_dataset)
            records.append(record)
            self._write_records(clean_dataset, records)

            col = self._get_chroma_collection(clean_dataset, create=True)
            if col is not None:
                try:
                    doc_text = (
                        f"Question: {clean_question}\n"
                        f"SQL: {clean_sql}\n"
                        f"Summary: {final_report or error or ''}"
                    )
                    col.upsert(
                        ids=[entry_id],
                        documents=[doc_text],
                        embeddings=[embedding],
                        metadatas=[
                            {
                                "dataset": clean_dataset,
                                "created_at": created_at,
                                "status": str(status),
                                "row_count": int(row_count or 0),
                            }
                        ],
                    )
                except Exception as exc:
                    self._logger.warning(
                        "Failed upserting query into Chroma collection (%s).",
                        type(exc).__name__,
                    )

        return {k: v for k, v in record.items() if k != "embedding"}

    def list_queries(self, dataset: str) -> list[dict[str, Any]]:
        """Return all stored queries for a dataset thread in chronological order."""

        clean_dataset = (dataset or "default").strip()
        with self._lock:
            records = self._read_records(clean_dataset)
        return [{k: v for k, v in rec.items() if k != "embedding"} for rec in records]

    def search_similar_queries(
        self,
        dataset: str,
        query: str,
        top_k: int = 3,
    ) -> list[dict[str, Any]]:
        """Retrieve top-k semantically similar past queries for a dataset."""

        clean_dataset = (dataset or "default").strip()
        if not (query or "").strip():
            return []

        query_vec = _compute_bag_vector(query.strip())
        with self._lock:
            records = self._read_records(clean_dataset)

        if not records:
            return []

        scored: list[tuple[float, dict[str, Any]]] = []
        for rec in records:
            emb = rec.get("embedding")
            if not isinstance(emb, list) or not emb:
                emb = _compute_bag_vector(
                    f"{rec.get('question', '')}\n{rec.get('sql', '')}"
                )
            score = _cosine_similarity(query_vec, emb)
            scored.append((score, {k: v for k, v in rec.items() if k != "embedding"}))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[: max(1, top_k)] if item[0] > 0.0]

    def delete_history(self, dataset: str | None = None, delete_all: bool = False) -> int:
        """Delete query history and vector entries for one dataset or all datasets."""

        removed_count = 0
        with self._lock:
            if delete_all:
                targets = [
                    p.stem for p in self.persist_dir.glob("*.json")
                ]
                for slug in targets:
                    path = self.persist_dir / f"{slug}.json"
                    if path.exists():
                        try:
                            existing = json.loads(path.read_text(encoding="utf-8"))
                            removed_count += len(existing) if isinstance(existing, list) else 0
                        except Exception:
                            pass
                        path.unlink(missing_ok=True)
                    if self._chroma_client is not None:
                        try:
                            self._chroma_client.delete_collection(name=f"qhist_{slug}")
                        except Exception:
                            pass
                return removed_count

            if not dataset or not dataset.strip():
                return 0

            clean_dataset = dataset.strip()
            slug = self._safe_dataset_slug(clean_dataset)
            path = self._history_file(clean_dataset)
            if path.exists():
                try:
                    existing = json.loads(path.read_text(encoding="utf-8"))
                    removed_count = len(existing) if isinstance(existing, list) else 0
                except Exception:
                    removed_count = 0
                path.unlink(missing_ok=True)

            if self._chroma_client is not None:
                try:
                    self._chroma_client.delete_collection(name=f"qhist_{slug}")
                except Exception:
                    pass

        return removed_count