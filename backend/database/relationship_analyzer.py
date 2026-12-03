"""Relationship and join-path analysis for Talk2SQL database schemas."""

from collections import deque
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.core.logging_config import get_logger
from backend.database.schema_extractor import (
    DatabaseSchema,
    ForeignKeySchema,
    TableSchema,
)
from backend.exceptions.custom_exceptions import DatabaseException

CardinalityType = Literal[
    "one_to_one",
    "many_to_one",
    "one_to_many",
    "many_to_many",
]


class RelationshipSchema(BaseModel):
    """Represent a directional relationship between two tables."""

    model_config = ConfigDict(extra="forbid")

    source_table: str = Field(min_length=1)
    source_columns: list[str] = Field(min_length=1)
    target_table: str = Field(min_length=1)
    target_columns: list[str] = Field(min_length=1)
    cardinality: CardinalityType
    is_inferred: bool = False
    constraint_name: str | None = None
    junction_table: str | None = None

    @model_validator(mode="after")
    def validate_column_mapping(self) -> "RelationshipSchema":
        """Ensure source and target column lists align."""

        if any(not col.strip() for col in self.source_columns):
            raise ValueError("source_columns cannot contain blank column names.")

        if any(not col.strip() for col in self.target_columns):
            raise ValueError("target_columns cannot contain blank column names.")

        if not self.is_inferred and len(self.source_columns) != len(
            self.target_columns
        ):
            raise ValueError(
                "Explicit relationship source_columns and target_columns "
                "must have the same length."
            )

        return self


class JoinStepSchema(BaseModel):
    """Represent a single join step along a relationship graph."""

    model_config = ConfigDict(extra="forbid")

    from_table: str = Field(min_length=1)
    from_columns: list[str] = Field(min_length=1)
    to_table: str = Field(min_length=1)
    to_columns: list[str] = Field(min_length=1)
    cardinality: CardinalityType
    is_inferred: bool = False
    is_reverse: bool = False
    constraint_name: str | None = None


class JoinPathSchema(BaseModel):
    """Represent a candidate join path from a source table to a target table."""

    model_config = ConfigDict(extra="forbid")

    source_table: str = Field(min_length=1)
    target_table: str = Field(min_length=1)
    steps: list[JoinStepSchema] = Field(min_length=1)
    hop_count: int = Field(ge=1)
    has_inferred_steps: bool = False
    has_reverse_steps: bool = False

    @model_validator(mode="after")
    def validate_hop_count(self) -> "JoinPathSchema":
        """Ensure hop_count matches the number of join steps."""

        if self.hop_count != len(self.steps):
            raise ValueError("hop_count must equal the number of join steps.")

        return self


class AmbiguousJoinSchema(BaseModel):
    """Represent multiple candidate join paths between two tables."""

    model_config = ConfigDict(extra="forbid")

    source_table: str = Field(min_length=1)
    target_table: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    paths: list[JoinPathSchema] = Field(min_length=2)


class RelationshipAnalysis(BaseModel):
    """Complete structural relationship analysis for a database schema."""

    model_config = ConfigDict(extra="forbid")

    dialect: str = Field(min_length=1)
    tables: list[str] = Field(default_factory=list)
    explicit_relationships: list[RelationshipSchema] = Field(default_factory=list)
    inferred_relationships: list[RelationshipSchema] = Field(default_factory=list)
    connected_components: list[list[str]] = Field(default_factory=list)
    disconnected_tables: list[str] = Field(default_factory=list)
    ambiguous_joins: list[AmbiguousJoinSchema] = Field(default_factory=list)


class RelationshipAnalyzer:
    """Analyze table relationships, connectivity, and join paths deterministically."""

    def __init__(
        self,
        database_schema: DatabaseSchema,
        max_path_length: int = 6,
        max_paths: int = 10,
    ) -> None:
        """Initialize the analyzer with a validated DatabaseSchema."""

        self._logger = get_logger("database.relationship_analyzer")

        if not isinstance(database_schema, DatabaseSchema):
            self._logger.error(
                "Invalid database_schema type passed to RelationshipAnalyzer: %s",
                type(database_schema).__name__,
            )
            raise DatabaseException(
                "database_schema must be a valid DatabaseSchema instance.",
                error_code="INVALID_SCHEMA_INPUT",
            )

        if isinstance(max_path_length, bool) or max_path_length < 1:
            raise DatabaseException(
                "max_path_length must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_PATH_LENGTH",
            )

        if isinstance(max_paths, bool) or max_paths < 1:
            raise DatabaseException(
                "max_paths must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_PATHS",
            )

        self.schema = database_schema
        self.max_path_length = max_path_length
        self.max_paths = max_paths
        self._tables_by_name: dict[str, TableSchema] = {
            table.table_name: table for table in database_schema.tables
        }

        self._explicit_relationships: list[RelationshipSchema] = []
        self._inferred_relationships: list[RelationshipSchema] = []
        self._graph: dict[str, list[JoinStepSchema]] = {
            table_name: [] for table_name in self._tables_by_name
        }

        self._logger.info(
            "RelationshipAnalyzer initialized for dialect '%s' with %d tables.",
            self.schema.dialect,
            len(self._tables_by_name),
        )

    def _get_unique_column_sets(self, table: TableSchema) -> list[frozenset[str]]:
        """Return all complete column sets that uniquely identify a row in a table."""

        unique_sets: list[frozenset[str]] = []
        seen_sets: set[frozenset[str]] = set()

        def _add_set(columns: list[str]) -> None:
            cleaned = [col.strip() for col in columns if col and col.strip()]
            if not cleaned:
                return
            col_set = frozenset(cleaned)
            if col_set not in seen_sets:
                seen_sets.add(col_set)
                unique_sets.append(col_set)

        if table.primary_keys:
            _add_set(table.primary_keys)

        for constraint in table.unique_constraints:
            _add_set(constraint.column_names)

        for index in table.indexes:
            if index.is_unique:
                _add_set(index.column_names)

        return unique_sets

    def _determine_relationship_type(
        self,
        table: TableSchema,
        foreign_key: ForeignKeySchema,
    ) -> Literal["one_to_one", "many_to_one"]:
        """Determine whether a foreign key represents a one-to-one or many-to-one link."""

        if not foreign_key.column_names or not foreign_key.referenced_columns:
            raise DatabaseException(
                f"Foreign key on table '{table.table_name}' is missing column mappings.",
                error_code="INVALID_FOREIGN_KEY_METADATA",
            )

        if len(foreign_key.column_names) != len(foreign_key.referenced_columns):
            raise DatabaseException(
                f"Foreign key on table '{table.table_name}' has mismatched column counts.",
                error_code="MISMATCHED_FOREIGN_KEY_COLUMNS",
            )

        fk_column_set = frozenset(foreign_key.column_names)
        unique_column_sets = self._get_unique_column_sets(table)

        if fk_column_set in unique_column_sets:
            return "one_to_one"

        return "many_to_one"

    def _extract_explicit_relationships(self) -> list[RelationshipSchema]:
        """Extract explicit relationships from declared foreign keys."""

        relationships: list[RelationshipSchema] = []

        for table in self.schema.tables:
            for foreign_key in table.foreign_keys:
                referenced_table = foreign_key.referenced_table

                if referenced_table not in self._tables_by_name:
                    raise DatabaseException(
                        f"Foreign key on table '{table.table_name}' references "
                        f"unknown table '{referenced_table}'.",
                        error_code="MISSING_REFERENCED_TABLE",
                    )

                cardinality = self._determine_relationship_type(table, foreign_key)

                relationship = RelationshipSchema(
                    source_table=table.table_name,
                    source_columns=list(foreign_key.column_names),
                    target_table=referenced_table,
                    target_columns=list(foreign_key.referenced_columns),
                    cardinality=cardinality,
                    is_inferred=False,
                    constraint_name=foreign_key.constraint_name,
                    junction_table=None,
                )
                relationships.append(relationship)

        return relationships

    def _get_reverse_relationship(
        self,
        relationship: RelationshipSchema,
    ) -> JoinStepSchema:
        """Create a reverse navigation join step for traversing in the opposite direction."""

        reverse_cardinality_map: dict[CardinalityType, CardinalityType] = {
            "many_to_one": "one_to_many",
            "one_to_one": "one_to_one",
            "one_to_many": "many_to_one",
            "many_to_many": "many_to_many",
        }

        return JoinStepSchema(
            from_table=relationship.target_table,
            from_columns=list(relationship.target_columns),
            to_table=relationship.source_table,
            to_columns=list(relationship.source_columns),
            cardinality=reverse_cardinality_map[relationship.cardinality],
            is_inferred=relationship.is_inferred,
            is_reverse=True,
            constraint_name=relationship.constraint_name,
        )

    def _is_candidate_junction_table(
        self,
        table: TableSchema,
        outgoing_fks: list[RelationshipSchema],
    ) -> bool:
        """Conservatively evaluate whether a table acts as a many-to-many junction table."""

        if len(outgoing_fks) < 2:
            return False

        distinct_targets = {
            rel.target_table
            for rel in outgoing_fks
            if rel.target_table != table.table_name
        }
        if len(distinct_targets) < 2:
            return False

        # Avoid treating tables whose outgoing FKs are strictly 1:1 as M:N bridges.
        if all(rel.cardinality == "one_to_one" for rel in outgoing_fks):
            return False

        fk_columns = {
            col for rel in outgoing_fks for col in rel.source_columns
        }
        pk_columns = set(table.primary_keys)
        unique_cols = {
            col
            for uc in table.unique_constraints
            for col in uc.column_names
        }
        allowed_utility_columns = {
            "id",
            "created_at",
            "updated_at",
            "assigned_at",
            "quantity",
            "role",
            "status",
        }

        extra_columns = [
            col.name
            for col in table.columns
            if col.name not in fk_columns
            and col.name not in pk_columns
            and col.name not in unique_cols
            and col.name.lower() not in allowed_utility_columns
        ]

        # If a table carries substantial domain attributes beyond linking keys,
        # treat it as a regular entity rather than an automatic M:N bridge.
        return len(extra_columns) <= 1

    def _detect_many_to_many_relationships(
        self,
        explicit_relationships: list[RelationshipSchema],
    ) -> list[RelationshipSchema]:
        """Infer many-to-many relationships across qualifying junction tables."""

        inferred: list[RelationshipSchema] = []
        seen_pairs: set[tuple[str, str, str]] = set()

        outgoing_by_table: dict[str, list[RelationshipSchema]] = {
            table_name: [] for table_name in self._tables_by_name
        }
        for rel in explicit_relationships:
            outgoing_by_table.setdefault(rel.source_table, []).append(rel)

        for table in self.schema.tables:
            outgoing_fks = outgoing_by_table.get(table.table_name, [])
            if not self._is_candidate_junction_table(table, outgoing_fks):
                continue

            # Group outgoing FKs by target table (preserving first seen order).
            by_target: dict[str, RelationshipSchema] = {}
            for rel in outgoing_fks:
                if rel.target_table != table.table_name and rel.target_table not in by_target:
                    by_target[rel.target_table] = rel

            target_names = sorted(by_target.keys())
            for i in range(len(target_names)):
                for j in range(i + 1, len(target_names)):
                    left_name = target_names[i]
                    right_name = target_names[j]
                    left_rel = by_target[left_name]
                    right_rel = by_target[right_name]

                    dedup_key = (left_name, right_name, table.table_name)
                    if dedup_key in seen_pairs:
                        continue
                    seen_pairs.add(dedup_key)

                    inferred.append(
                        RelationshipSchema(
                            source_table=left_name,
                            source_columns=list(left_rel.target_columns),
                            target_table=right_name,
                            target_columns=list(right_rel.target_columns),
                            cardinality="many_to_many",
                            is_inferred=True,
                            constraint_name=None,
                            junction_table=table.table_name,
                        )
                    )

        return inferred

    def _build_graph(
        self,
        explicit_relationships: list[RelationshipSchema],
        inferred_relationships: list[RelationshipSchema],
    ) -> dict[str, list[JoinStepSchema]]:
        """Build adjacency edges from explicit relationships and reverse navigation steps."""

        adjacency: dict[str, list[JoinStepSchema]] = {
            table_name: [] for table_name in sorted(self._tables_by_name.keys())
        }

        for rel in explicit_relationships:
            forward_step = JoinStepSchema(
                from_table=rel.source_table,
                from_columns=list(rel.source_columns),
                to_table=rel.target_table,
                to_columns=list(rel.target_columns),
                cardinality=rel.cardinality,
                is_inferred=False,
                is_reverse=False,
                constraint_name=rel.constraint_name,
            )
            reverse_step = self._get_reverse_relationship(rel)

            adjacency[rel.source_table].append(forward_step)
            adjacency[rel.target_table].append(reverse_step)

        self._explicit_relationships = list(explicit_relationships)
        self._inferred_relationships = list(inferred_relationships)
        self._graph = adjacency
        return adjacency

    def _find_connected_components(self) -> list[list[str]]:
        """Find connected table components using breadth-first traversal."""

        visited: set[str] = set()
        components: list[list[str]] = []

        for start_table in sorted(self._tables_by_name.keys()):
            if start_table in visited:
                continue

            component: list[str] = []
            queue: deque[str] = deque([start_table])
            visited.add(start_table)

            while queue:
                current = queue.popleft()
                component.append(current)

                for edge in self._graph.get(current, []):
                    neighbor = edge.to_table
                    if neighbor not in visited and neighbor in self._tables_by_name:
                        visited.add(neighbor)
                        queue.append(neighbor)

            components.append(sorted(component))

        return components

    def _find_disconnected_tables(
        self,
        connected_components: list[list[str]],
    ) -> list[str]:
        """Identify tables that have no connections to any other table."""

        disconnected: list[str] = []

        for component in connected_components:
            if len(component) == 1:
                table_name = component[0]
                has_external_edge = any(
                    edge.to_table != table_name
                    for edge in self._graph.get(table_name, [])
                )
                if not has_external_edge:
                    disconnected.append(table_name)

        return sorted(disconnected)

    def find_join_paths(
        self,
        source_table: str,
        target_table: str,
        max_length: int | None = None,
        max_paths: int | None = None,
    ) -> list[JoinPathSchema]:
        """Find join paths between source_table and target_table using per-path visited sets."""

        if source_table not in self._tables_by_name:
            raise DatabaseException(
                f"Source table '{source_table}' does not exist in schema.",
                error_code="UNKNOWN_SOURCE_TABLE",
            )

        if target_table not in self._tables_by_name:
            raise DatabaseException(
                f"Target table '{target_table}' does not exist in schema.",
                error_code="UNKNOWN_TARGET_TABLE",
            )

        path_limit = max_length if max_length is not None else self.max_path_length
        count_limit = max_paths if max_paths is not None else self.max_paths

        if isinstance(path_limit, bool) or path_limit < 1:
            raise DatabaseException(
                "max_length must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_PATH_LENGTH",
            )

        if isinstance(count_limit, bool) or count_limit < 1:
            raise DatabaseException(
                "max_paths must be an integer greater than or equal to 1.",
                error_code="INVALID_MAX_PATHS",
            )

        if source_table == target_table:
            return []

        found_paths: list[JoinPathSchema] = []
        queue: deque[tuple[str, list[JoinStepSchema], frozenset[str]]] = deque(
            [(source_table, [], frozenset([source_table]))]
        )

        while queue and len(found_paths) < count_limit:
            current_table, current_steps, visited_in_path = queue.popleft()

            if len(current_steps) >= path_limit:
                continue

            for step in self._graph.get(current_table, []):
                next_table = step.to_table
                if next_table in visited_in_path:
                    continue

                next_steps = [*current_steps, step]

                if next_table == target_table:
                    found_paths.append(
                        JoinPathSchema(
                            source_table=source_table,
                            target_table=target_table,
                            steps=next_steps,
                            hop_count=len(next_steps),
                            has_inferred_steps=any(s.is_inferred for s in next_steps),
                            has_reverse_steps=any(s.is_reverse for s in next_steps),
                        )
                    )
                    if len(found_paths) >= count_limit:
                        break
                else:
                    queue.append(
                        (
                            next_table,
                            next_steps,
                            visited_in_path | {next_table},
                        )
                    )

        return found_paths

    def detect_ambiguous_relationships(self) -> list[AmbiguousJoinSchema]:
        """Detect table pairs that have more than one candidate join path."""

        ambiguous_joins: list[AmbiguousJoinSchema] = []
        table_names = sorted(self._tables_by_name.keys())

        for source_table in table_names:
            for target_table in table_names:
                if source_table == target_table:
                    continue

                paths = self.find_join_paths(source_table, target_table)
                if len(paths) > 1:
                    ambiguous_joins.append(
                        AmbiguousJoinSchema(
                            source_table=source_table,
                            target_table=target_table,
                            reason=(
                                f"Found {len(paths)} candidate join paths between "
                                f"'{source_table}' and '{target_table}'."
                            ),
                            paths=paths,
                        )
                    )

        return ambiguous_joins

    def analyze(self) -> RelationshipAnalysis:
        """Run full relationship analysis and return a validated RelationshipAnalysis."""

        self._logger.info(
            "Starting relationship analysis for dialect '%s'.",
            self.schema.dialect,
        )

        try:
            explicit_relationships = self._extract_explicit_relationships()
            inferred_relationships = self._detect_many_to_many_relationships(
                explicit_relationships
            )
            self._build_graph(explicit_relationships, inferred_relationships)

            connected_components = self._find_connected_components()
            disconnected_tables = self._find_disconnected_tables(connected_components)
            ambiguous_joins = self.detect_ambiguous_relationships()

            analysis = RelationshipAnalysis(
                dialect=self.schema.dialect,
                tables=sorted(self._tables_by_name.keys()),
                explicit_relationships=explicit_relationships,
                inferred_relationships=inferred_relationships,
                connected_components=connected_components,
                disconnected_tables=disconnected_tables,
                ambiguous_joins=ambiguous_joins,
            )

            self._logger.info(
                "Relationship analysis complete: %d explicit, %d inferred, "
                "%d components, %d disconnected, %d ambiguous pairs.",
                len(explicit_relationships),
                len(inferred_relationships),
                len(connected_components),
                len(disconnected_tables),
                len(ambiguous_joins),
            )

            return analysis

        except DatabaseException:
            raise

        except Exception as exc:
            self._logger.error(
                "Unexpected error during relationship analysis: %s",
                type(exc).__name__,
            )
            raise DatabaseException(
                "Unable to analyze database relationships.",
                error_details=exc,
                error_code="RELATIONSHIP_ANALYSIS_ERROR",
            ) from exc