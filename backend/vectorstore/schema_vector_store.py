"""ChromaDB-backed schema vector store for semantic table and relationship retrieval."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.core.logging_config import get_logger
from backend.database.relationship_analyzer import RelationshipAnalysis
from backend.database.schema_extractor import DatabaseSchema
from backend.exceptions.custom_exceptions import (
    DatabaseException,
    SQLValidationException,
    Talk2SQLException,
)

try:
    import chromadb
except Exception:  # pragma: no cover - optional runtime dependency check
    chromadb = None  # type: ignore[assignment]


@dataclass
class SchemaDocument:
    """Indexed schema chunk representing a database table or relationship."""

    doc_id: str
    doc_type: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SchemaRetrievalResult:
    """Result returned when querying the ChromaDB schema collection."""

    query: str
    documents: list[SchemaDocument] = field(default_factory=list)
    relevant_tables: list[str] = field(default_factory=list)
    formatted_context: str = ""


class SchemaVectorStore:
    """Store and retrieve MySQL schema and relationship chunks using ChromaDB."""

    def __init__(
        self,
        persist_directory: str | Path = "data/chroma_schema",
        collection_name: str = "talk2sql_schema",
        client: Any | None = None,
    ) -> None:
        """Initialize ChromaDB client and schema collection."""

        self._logger = get_logger("vectorstore.schema_vector_store")

        if not isinstance(collection_name, str) or not collection_name.strip():
            raise SQLValidationException(
                "collection_name must be a non-empty string.",
                error_code="INVALID_COLLECTION_NAME",
            )

        self.persist_path = Path(persist_directory)
        self.collection_name = collection_name.strip()

        if client is not None:
            self._client = client
        else:
            if chromadb is None:
                raise Talk2SQLException(
                    "chromadb package is not installed in the active environment.",
                    error_code="CHROMADB_NOT_INSTALLED",
                )
            try:
                self.persist_path.mkdir(parents=True, exist_ok=True)
                self._client = chromadb.PersistentClient(path=str(self.persist_path))
            except Exception as exc:
                self._logger.error(
                    "Failed to initialize ChromaDB PersistentClient: %s",
                    type(exc).__name__,
                )
                raise DatabaseException(
                    f"Unable to initialize ChromaDB at '{self.persist_path}'.",
                    error_code="CHROMA_INIT_FAILED",
                ) from exc

        self._collection = self._get_or_create_collection(self.collection_name)
        self._logger.info(
            "SchemaVectorStore initialized (collection='%s', path='%s').",
            self.collection_name,
            self.persist_path,
        )

    def _get_or_create_collection(self, name: str):
        """Return existing collection or create one configured for cosine similarity."""

        try:
            return self._client.get_or_create_collection(
                name=name,
                metadata={"hnsw:space": "cosine"},
            )
        except Exception as exc:
            self._logger.error(
                "Failed to get or create ChromaDB collection '%s': %s",
                name,
                type(exc).__name__,
            )
            raise DatabaseException(
                f"Unable to access ChromaDB collection '{name}'.",
                error_code="CHROMA_COLLECTION_ERROR",
            ) from exc

    @staticmethod
    def _extract_tables(database_schema: DatabaseSchema) -> list[Any]:
        """Normalize table containers from DatabaseSchema into a list."""

        if database_schema is None:
            return []
        raw_tables = getattr(database_schema, "tables", None)
        if isinstance(raw_tables, dict):
            return list(raw_tables.values())
        if isinstance(raw_tables, list):
            return raw_tables
        return []

    def build_schema_documents(
        self,
        database_schema: DatabaseSchema,
        relationship_analysis: RelationshipAnalysis | None = None,
    ) -> list[SchemaDocument]:
        """Build table and relationship documents from schema and relationship objects."""

        if database_schema is None:
            raise SQLValidationException(
                "database_schema cannot be None.",
                error_code="MISSING_DATABASE_SCHEMA",
            )

        documents: list[SchemaDocument] = []
        tables = self._extract_tables(database_schema)

        for tbl in tables:
            table_name = str(getattr(tbl, "table_name", "") or getattr(tbl, "name", "")).strip()
            if not table_name:
                continue

            table_comment = getattr(tbl, "comment", None) or getattr(tbl, "description", None)
            raw_cols = getattr(tbl, "columns", None) or []
            if isinstance(raw_cols, dict):
                col_items = list(raw_cols.values())
            else:
                col_items = list(raw_cols)

            col_lines: list[str] = []
            col_names: list[str] = []
            for col in col_items:
                if isinstance(col, dict):
                    c_name = str(col.get("name", ""))
                    c_type = str(col.get("data_type") or col.get("type") or "ANY")
                    nullable = col.get("nullable", True)
                    is_pk = bool(col.get("primary_key", False))
                    c_comment = col.get("comment") or col.get("description")
                else:
                    c_name = str(getattr(col, "name", ""))
                    c_type = str(
                        getattr(col, "data_type", None)
                        or getattr(col, "column_type", None)
                        or getattr(col, "type", "ANY")
                    )
                    nullable = getattr(col, "nullable", True)
                    is_pk = bool(getattr(col, "primary_key", False) or getattr(col, "is_primary_key", False))
                    c_comment = getattr(col, "comment", None) or getattr(col, "description", None)

                if not c_name:
                    continue
                col_names.append(c_name)
                flags: list[str] = []
                if is_pk:
                    flags.append("PK")
                if not nullable:
                    flags.append("NOT NULL")
                if c_comment:
                    flags.append(str(c_comment))
                flag_suffix = f" ({', '.join(flags)})" if flags else ""
                col_lines.append(f"  - {c_name}: {c_type}{flag_suffix}")

            header = f"Table: {table_name}"
            if table_comment:
                header += f" — {table_comment}"
            body = "\n".join([header, "Columns:", *col_lines]) if col_lines else header

            documents.append(
                SchemaDocument(
                    doc_id=f"table:{table_name}",
                    doc_type="table",
                    content=body,
                    metadata={
                        "doc_type": "table",
                        "table_name": table_name,
                        "column_count": len(col_names),
                        "columns_csv": ", ".join(col_names),
                    },
                )
            )

        if relationship_analysis is not None:
            rels = (
                getattr(relationship_analysis, "relationships", None)
                or getattr(relationship_analysis, "foreign_keys", None)
                or []
            )
            for idx, rel in enumerate(rels):
                if isinstance(rel, dict):
                    src_tbl = str(rel.get("source_table") or rel.get("from_table") or "")
                    src_col = str(rel.get("source_column") or rel.get("from_column") or "")
                    tgt_tbl = str(rel.get("target_table") or rel.get("to_table") or "")
                    tgt_col = str(rel.get("target_column") or rel.get("to_column") or "")
                    rel_type = str(rel.get("relationship_type") or rel.get("type") or "join")
                else:
                    src_tbl = str(
                        getattr(rel, "source_table", None)
                        or getattr(rel, "from_table", "")
                    )
                    src_col = str(
                        getattr(rel, "source_column", None)
                        or getattr(rel, "from_column", "")
                    )
                    tgt_tbl = str(
                        getattr(rel, "target_table", None)
                        or getattr(rel, "to_table", "")
                    )
                    tgt_col = str(
                        getattr(rel, "target_column", None)
                        or getattr(rel, "to_column", "")
                    )
                    rel_type = str(
                        getattr(rel, "relationship_type", None)
                        or getattr(rel, "type", "join")
                    )

                if src_tbl and tgt_tbl:
                    content = (
                        f"Relationship ({rel_type}): {src_tbl}.{src_col} "
                        f"connects to {tgt_tbl}.{tgt_col}"
                    )
                    documents.append(
                        SchemaDocument(
                            doc_id=f"rel:{idx}:{src_tbl}->{tgt_tbl}",
                            doc_type="relationship",
                            content=content,
                            metadata={
                                "doc_type": "relationship",
                                "source_table": src_tbl,
                                "target_table": tgt_tbl,
                                "relationship_type": rel_type,
                            },
                        )
                    )

        return documents

    def index_schema(
        self,
        database_schema: DatabaseSchema,
        relationship_analysis: RelationshipAnalysis | None = None,
        reset_existing: bool = True,
    ) -> int:
        """Index schema documents into ChromaDB and return number of indexed items."""

        documents = self.build_schema_documents(
            database_schema=database_schema,
            relationship_analysis=relationship_analysis,
        )

        if reset_existing:
            try:
                self._client.delete_collection(name=self.collection_name)
            except Exception:
                pass
            self._collection = self._get_or_create_collection(self.collection_name)

        if not documents:
            self._logger.warning("No schema documents produced during index_schema.")
            return 0

        ids = [doc.doc_id for doc in documents]
        contents = [doc.content for doc in documents]
        metadatas = [doc.metadata for doc in documents]

        try:
            if hasattr(self._collection, "upsert"):
                self._collection.upsert(ids=ids, documents=contents, metadatas=metadatas)
            else:
                self._collection.add(ids=ids, documents=contents, metadatas=metadatas)
        except Exception as exc:
            self._logger.error("Failed to upsert schema documents: %s", type(exc).__name__)
            raise DatabaseException(
                "Failed to index schema documents in ChromaDB.",
                error_code="CHROMA_INDEX_FAILED",
            ) from exc

        self._logger.info("Indexed %d schema documents into '%s'.", len(documents), self.collection_name)
        return len(documents)

    def retrieve_relevant_schema(
        self,
        query: str,
        top_k: int = 5,
    ) -> SchemaRetrievalResult:
        """Retrieve relevant table and relationship chunks for a natural language query."""

        if not isinstance(query, str) or not query.strip():
            raise SQLValidationException(
                "query must be a non-empty string.",
                error_code="EMPTY_SCHEMA_QUERY",
            )

        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise SQLValidationException(
                "top_k must be a positive integer.",
                error_code="INVALID_TOP_K",
            )

        clean_query = query.strip()
        try:
            raw = self._collection.query(
                query_texts=[clean_query],
                n_results=top_k,
                include=["documents", "metadatas"],
            )
        except Exception as exc:
            self._logger.error("ChromaDB query failed: %s", type(exc).__name__)
            raise DatabaseException(
                "Failed to query schema vector store.",
                error_code="CHROMA_QUERY_FAILED",
            ) from exc

        ids_batch = (raw.get("ids") or [[]])[0] if isinstance(raw, dict) else []
        docs_batch = (raw.get("documents") or [[]])[0] if isinstance(raw, dict) else []
        metas_batch = (raw.get("metadatas") or [[]])[0] if isinstance(raw, dict) else []

        retrieved_docs: list[SchemaDocument] = []
        relevant_tables: list[str] = []

        for idx, text in enumerate(docs_batch):
            doc_id = str(ids_batch[idx]) if idx < len(ids_batch) else f"doc_{idx}"
            meta = dict(metas_batch[idx]) if idx < len(metas_batch) and isinstance(metas_batch[idx], dict) else {}
            doc_type = str(meta.get("doc_type") or ("relationship" if doc_id.startswith("rel:") else "table"))

            retrieved_docs.append(
                SchemaDocument(
                    doc_id=doc_id,
                    doc_type=doc_type,
                    content=str(text or ""),
                    metadata=meta,
                )
            )

            for key in ("table_name", "source_table", "target_table"):
                val = meta.get(key)
                if isinstance(val, str) and val.strip() and val.strip() not in relevant_tables:
                    relevant_tables.append(val.strip())

        formatted_context = "\n\n".join(
            doc.content for doc in retrieved_docs if doc.content.strip()
        )

        return SchemaRetrievalResult(
            query=clean_query,
            documents=retrieved_docs,
            relevant_tables=relevant_tables,
            formatted_context=formatted_context,
        )