"""In-memory schema caching and drift detection for Talk2SQL."""

import hashlib
import json
import time

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logging_config import get_logger
from backend.database.schema_extractor import DatabaseSchema
from backend.exceptions.custom_exceptions import DatabaseException


class CacheEntryMetadata(BaseModel):
    """Metadata describing a cached DatabaseSchema entry."""

    model_config = ConfigDict(extra="forbid")

    cache_key: str = Field(min_length=1)
    dialect: str = Field(min_length=1)
    table_count: int = Field(ge=0)
    view_count: int = Field(ge=0)
    schema_fingerprint: str = Field(min_length=1)
    created_at_epoch: float = Field(ge=0.0)
    expires_at_epoch: float | None = Field(default=None, ge=0.0)
    hit_count: int = Field(default=0, ge=0)


class CacheStatsSchema(BaseModel):
    """Snapshot of SchemaCache usage and lifecycle metrics."""

    model_config = ConfigDict(extra="forbid")

    total_entries: int = Field(ge=0)
    max_entries: int = Field(ge=1)
    hits: int = Field(ge=0)
    misses: int = Field(ge=0)
    evictions: int = Field(ge=0)
    invalidations: int = Field(ge=0)


class SchemaCache:
    """Cache extracted DatabaseSchema objects with TTL expiration and capacity bounds."""

    def __init__(
        self,
        ttl_seconds: float | None = 300.0,
        max_entries: int = 16,
    ) -> None:
        """Initialize the schema cache."""

        self._logger = get_logger("database.schema_cache")
        self.ttl_seconds = self._validate_ttl(ttl_seconds)
        self.max_entries = self._validate_max_entries(max_entries)

        self._entries: dict[str, tuple[CacheEntryMetadata, DatabaseSchema]] = {}
        self._hits: int = 0
        self._misses: int = 0
        self._evictions: int = 0
        self._invalidations: int = 0

        self._logger.info(
            "SchemaCache initialized (ttl_seconds=%s, max_entries=%d).",
            self.ttl_seconds,
            self.max_entries,
        )

    @staticmethod
    def _validate_ttl(ttl_seconds: float | None) -> float | None:
        """Validate cache time-to-live configuration."""

        if ttl_seconds is None:
            return None

        if isinstance(ttl_seconds, bool) or not isinstance(
            ttl_seconds, (int, float)
        ):
            raise DatabaseException(
                "ttl_seconds must be a positive number or None.",
                error_code="INVALID_CACHE_TTL",
            )

        ttl_value = float(ttl_seconds)
        if ttl_value <= 0.0:
            raise DatabaseException(
                "ttl_seconds must be greater than 0.",
                error_code="INVALID_CACHE_TTL",
            )

        return ttl_value

    @staticmethod
    def _validate_max_entries(max_entries: int) -> int:
        """Validate maximum cache capacity."""

        if isinstance(max_entries, bool) or not isinstance(max_entries, int):
            raise DatabaseException(
                "max_entries must be an integer greater than or equal to 1.",
                error_code="INVALID_CACHE_MAX_ENTRIES",
            )

        if max_entries < 1:
            raise DatabaseException(
                "max_entries must be greater than or equal to 1.",
                error_code="INVALID_CACHE_MAX_ENTRIES",
            )

        return max_entries

    @staticmethod
    def _validate_cache_key(cache_key: str) -> str:
        """Validate and normalize a non-empty cache key."""

        if not isinstance(cache_key, str) or not cache_key.strip():
            raise DatabaseException(
                "cache_key must be a non-empty string.",
                error_code="INVALID_CACHE_KEY",
            )

        return cache_key.strip()

    @staticmethod
    def _validate_schema(database_schema: DatabaseSchema) -> DatabaseSchema:
        """Validate that a value is a DatabaseSchema instance."""

        if not isinstance(database_schema, DatabaseSchema):
            raise DatabaseException(
                "database_schema must be a valid DatabaseSchema instance.",
                error_code="INVALID_SCHEMA_INPUT",
            )

        return database_schema

    @staticmethod
    def _compute_schema_fingerprint(database_schema: DatabaseSchema) -> str:
        """Compute a deterministic SHA-256 fingerprint for a DatabaseSchema."""

        serialized = json.dumps(
            database_schema.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _is_expired(metadata: CacheEntryMetadata, now_epoch: float) -> bool:
        """Return True if the cache entry has passed its expiration timestamp."""

        if metadata.expires_at_epoch is None:
            return False

        return now_epoch >= metadata.expires_at_epoch

    def _prune_expired(self, now_epoch: float) -> int:
        """Remove all expired entries and record invalidations."""

        expired_keys = [
            key
            for key, (metadata, _) in self._entries.items()
            if self._is_expired(metadata, now_epoch)
        ]

        for key in expired_keys:
            del self._entries[key]
            self._invalidations += 1
            self._logger.debug("Expired and removed cache entry '%s'.", key)

        return len(expired_keys)

    def _evict_if_needed(self, now_epoch: float) -> None:
        """Prune expired entries and evict oldest entries when at capacity."""

        self._prune_expired(now_epoch)

        while len(self._entries) >= self.max_entries:
            oldest_key = min(
                self._entries.keys(),
                key=lambda k: (self._entries[k][0].created_at_epoch, k),
            )
            del self._entries[oldest_key]
            self._evictions += 1
            self._logger.info(
                "Evicted oldest cache entry '%s' to maintain max_entries=%d.",
                oldest_key,
                self.max_entries,
            )

    def build_cache_key(
        self,
        namespace: str,
        identifier: str | None = None,
    ) -> str:
        """Build a normalized cache key from a namespace and optional identifier."""

        if not isinstance(namespace, str) or not namespace.strip():
            raise DatabaseException(
                "namespace must be a non-empty string.",
                error_code="INVALID_CACHE_KEY",
            )

        clean_namespace = namespace.strip()

        if identifier is not None and identifier.strip():
            return f"{clean_namespace}::{identifier.strip()}"

        return clean_namespace

    def get(self, cache_key: str) -> DatabaseSchema | None:
        """Retrieve a cached DatabaseSchema if present and not expired."""

        clean_key = self._validate_cache_key(cache_key)
        entry = self._entries.get(clean_key)

        if entry is None:
            self._misses += 1
            self._logger.debug("Schema cache miss for key '%s'.", clean_key)
            return None

        metadata, cached_schema = entry
        now_epoch = time.time()

        if self._is_expired(metadata, now_epoch):
            del self._entries[clean_key]
            self._misses += 1
            self._invalidations += 1
            self._logger.info(
                "Schema cache entry expired for key '%s'.",
                clean_key,
            )
            return None

        metadata.hit_count += 1
        self._hits += 1
        self._logger.debug(
            "Schema cache hit for key '%s' (hits=%d).",
            clean_key,
            metadata.hit_count,
        )
        return cached_schema

    def set(
        self,
        cache_key: str,
        database_schema: DatabaseSchema,
        ttl_seconds: float | None = None,
    ) -> CacheEntryMetadata:
        """Store a DatabaseSchema in the cache and return its entry metadata."""

        clean_key = self._validate_cache_key(cache_key)
        validated_schema = self._validate_schema(database_schema)
        effective_ttl = (
            self._validate_ttl(ttl_seconds)
            if ttl_seconds is not None
            else self.ttl_seconds
        )

        now_epoch = time.time()

        if clean_key not in self._entries:
            self._evict_if_needed(now_epoch)

        fingerprint = self._compute_schema_fingerprint(validated_schema)
        expires_at = (
            now_epoch + effective_ttl if effective_ttl is not None else None
        )

        metadata = CacheEntryMetadata(
            cache_key=clean_key,
            dialect=validated_schema.dialect,
            table_count=len(validated_schema.tables),
            view_count=len(validated_schema.views),
            schema_fingerprint=fingerprint,
            created_at_epoch=now_epoch,
            expires_at_epoch=expires_at,
            hit_count=0,
        )

        self._entries[clean_key] = (metadata, validated_schema)
        self._logger.info(
            "Cached schema for key '%s' (dialect='%s', tables=%d, views=%d).",
            clean_key,
            metadata.dialect,
            metadata.table_count,
            metadata.view_count,
        )
        return metadata

    def invalidate(self, cache_key: str) -> bool:
        """Invalidate a single cache entry if present."""

        clean_key = self._validate_cache_key(cache_key)
        removed = self._entries.pop(clean_key, None)

        if removed is not None:
            self._invalidations += 1
            self._logger.info("Invalidated schema cache key '%s'.", clean_key)
            return True

        self._logger.debug(
            "Invalidate requested for missing cache key '%s'.",
            clean_key,
        )
        return False

    def clear(self) -> int:
        """Clear all entries from the cache and return how many were removed."""

        count = len(self._entries)
        self._entries.clear()
        self._invalidations += count
        self._logger.info("Cleared %d schema cache entries.", count)
        return count

    def has_schema_changed(
        self,
        cache_key: str,
        candidate_schema: DatabaseSchema,
    ) -> bool:
        """Return True if no valid cached schema exists or its fingerprint differs."""

        validated_candidate = self._validate_schema(candidate_schema)
        cached_schema = self.get(cache_key)

        if cached_schema is None:
            return True

        candidate_fingerprint = self._compute_schema_fingerprint(validated_candidate)
        entry = self._entries.get(self._validate_cache_key(cache_key))
        if entry is None:
            return True

        cached_fingerprint = entry[0].schema_fingerprint
        return candidate_fingerprint != cached_fingerprint

    def get_stats(self) -> CacheStatsSchema:
        """Return current cache counters and capacity metrics."""

        self._prune_expired(time.time())

        return CacheStatsSchema(
            total_entries=len(self._entries),
            max_entries=self.max_entries,
            hits=self._hits,
            misses=self._misses,
            evictions=self._evictions,
            invalidations=self._invalidations,
        )