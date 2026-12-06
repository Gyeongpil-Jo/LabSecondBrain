"""Lineage graphs computed from the index on every request (docs 05 3.9, D-07, D-22).

Edges come from one place: the active profile's ``parent_link_fields``
(``ProfileRegistry.lineage_edges()``), plus the ``ppt_import`` edges the core adds
for the ``ppt_target_entities`` (docs 01 chapter 5). ``source`` is the parent's
path and ``target`` the child's. Columns follow ``lineage_chain``; ``ppt_import``
comes after the last column.

The service reads only the three documented views (``notes``, ``props``,
``links``, docs 02 9.2) through ``Indexer.open_preset_connection()``. Node filters
use the shared evaluator of ``filter_expr.py`` (docs 01 3.3). Traversals keep a
visited set, so a graph with a cycle (possible only through links of the wrong
parent type) still terminates; ``summary()`` reports such links with the integrity
codes of docs 01 chapter 5.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Final, Literal

from backend.core.filter_expr import (
    CONTAINS_OP,
    IN_OP,
    Clause,
    FilterExpr,
    LiteralValue,
)
from backend.core.profile_loader import (
    EntityDef,
    LocalizedText,
    ProfileRegistry,
    ProfileSnapshot,
)
from backend.core.vault_indexer import Indexer, QueryTimeoutError

Direction = Literal["ancestors", "descendants", "both"]
DIRECTIONS: Final[tuple[Direction, ...]] = ("ancestors", "descendants", "both")

# 05 3.9 (검토 필요): node cap of a graph, default and largest depth.
MAX_GRAPH_NODES: Final = 2000
DEFAULT_DEPTH: Final = 10
MAX_DEPTH: Final = 10
# 06 3.x: how many children of one kind a lineage summary lists.
SUMMARY_CHILD_ITEMS: Final = 20
# Reads of the views for a whole graph; the SQL preset limit (2 s) is for presets.
VIEW_READ_TIME_LIMIT_S: Final = 10.0

PPT_IMPORT_TYPE: Final = "ppt_import"
PPT_TARGET_FIELD: Final = "target"
PPT_IMPORT_LABEL: Final = {"ko": "PPT 가져오기", "en": "PPT import"}
STATUS_KEY: Final = "status"
PROPERTY_LINK: Final = "property"
INVERSE_SEPARATOR: Final = "."
NFC: Final = "NFC"

# Node filter fields: the evaluator compares these like note fields (01 3.3).
TYPE_FIELD: Final = "type"
NAME_FIELD: Final = "name"
NODE_FILTER_TYPES: Final[Mapping[str, str]] = {
    TYPE_FIELD: "text",
    STATUS_KEY: "text",
    NAME_FIELD: "text",
}

IntegrityCode = Literal[
    "missing_parent",
    "broken_parent",
    "wrong_parent_type",
    "bad_cardinality",
    "inverse_mismatch",
]


# --- shared helpers -----------------------------------------------------------


def localized_text(text: LocalizedText) -> dict[str, str]:
    """``LocalizedText`` as the ``{ko, en}`` object every response uses (05 1.1)."""
    if isinstance(text, str):
        return {"ko": text, "en": text}
    return {"ko": text.ko, "en": text.en}


def nfc(text: str) -> str:
    return unicodedata.normalize(NFC, text)


def name_order_key(name: str) -> str:
    """The NFC casefold of a name: the row order of lineage columns (05 5.4)."""
    return nfc(name).casefold()


@contextmanager
def read_views(
    indexer: Indexer, *, time_limit_s: float = VIEW_READ_TIME_LIMIT_S
) -> Iterator[sqlite3.Connection]:
    """A read-only connection that sees only ``notes``, ``props`` and ``links``.

    ``IndexNotReadyError`` while the index builds; an interrupted read becomes
    ``QueryTimeoutError``.
    """
    connection = indexer.open_preset_connection(time_limit_s=time_limit_s)
    try:
        yield connection
    except sqlite3.OperationalError as error:
        if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
            raise QueryTimeoutError() from None
        raise
    finally:
        connection.close()


def in_params(prefix: str, values: Sequence[object]) -> tuple[str, dict[str, object]]:
    """``:p0, :p1, …`` placeholders and their bound values for an ``IN`` list."""
    names = [f"{prefix}{number}" for number in range(len(values))]
    placeholders = ", ".join(f":{name}" for name in names) or "NULL"
    return placeholders, dict(zip(names, values, strict=True))


# --- results ------------------------------------------------------------------


@dataclass(frozen=True)
class LineageFilter:
    """``LineageFilter`` of 05 3.9; ``root`` is a vault path."""

    types: tuple[str, ...] = ()
    statuses: tuple[str, ...] = ()
    q: str | None = None
    root: str | None = None
    direction: Direction = "both"
    depth: int = DEFAULT_DEPTH
    include_ppt: bool = True


@dataclass(frozen=True)
class LineageColumn:
    type: str
    label: dict[str, str]

    def to_json(self) -> dict[str, object]:
        return {"type": self.type, "label": dict(self.label)}


@dataclass(frozen=True)
class LineageNode:
    path: str
    name: str
    type: str
    title: str
    status: str | None
    color: str | None
    column: int

    def to_json(self) -> dict[str, object]:
        return {
            "path": self.path,
            "name": self.name,
            "type": self.type,
            "title": self.title,
            "status": self.status,
            "color": self.color,
            "column": self.column,
        }


@dataclass(frozen=True)
class GraphEdge:
    """One parent → child edge; ``field`` is the child's link field (D-07)."""

    source: str
    target: str
    field: str

    def to_json(self) -> dict[str, object]:
        return {"source": self.source, "target": self.target, "field": self.field}


@dataclass(frozen=True)
class MissingParent:
    """A parent link whose target is not a note (05 3.9 ``missing``)."""

    from_path: str
    field: str
    target_name: str

    def to_json(self) -> dict[str, object]:
        return {
            "from_path": self.from_path,
            "field": self.field,
            "target_name": self.target_name,
        }


@dataclass(frozen=True)
class LineageGraph:
    profile_id: str
    columns: tuple[LineageColumn, ...]
    nodes: tuple[LineageNode, ...]
    edges: tuple[GraphEdge, ...]
    missing: tuple[MissingParent, ...]
    truncated: bool

    def to_json(self) -> dict[str, object]:
        return {
            "profile_id": self.profile_id,
            "columns": [column.to_json() for column in self.columns],
            "nodes": [node.to_json() for node in self.nodes],
            "edges": [edge.to_json() for edge in self.edges],
            "missing": [item.to_json() for item in self.missing],
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class LineageTrace:
    """``LineageGraph & {root, ancestors, descendants}`` of 05 3.9."""

    graph: LineageGraph
    root: str
    ancestors: tuple[str, ...]
    descendants: tuple[str, ...]

    def to_json(self) -> dict[str, object]:
        return {
            **self.graph.to_json(),
            "root": self.root,
            "ancestors": list(self.ancestors),
            "descendants": list(self.descendants),
        }


# --- the full graph of the active profile ----------------------------------------


@dataclass(frozen=True)
class _EdgeKind:
    child: str
    field: str


@dataclass
class _Universe:
    """Every lineage node and edge of the active profile, in node order."""

    profile_id: str
    columns: tuple[LineageColumn, ...]
    nodes: dict[str, LineageNode]
    edges: list[GraphEdge]
    missing: list[MissingParent]
    parents_of: dict[str, list[str]] = field(default_factory=dict)
    children_of: dict[str, list[str]] = field(default_factory=dict)

    def order(self, paths: Collection[str]) -> list[str]:
        return [path for path in self.nodes if path in paths]


def _node_sort_key(node: LineageNode) -> tuple[int, str, str]:
    return node.column, name_order_key(node.name), node.path


def _status_color(entity: EntityDef | None, status: str | None) -> str | None:
    if entity is None or status is None or not entity.status_colors:
        return None
    return entity.status_colors.get(status)


def _ppt_targets(snapshot: ProfileSnapshot) -> frozenset[str]:
    return frozenset(target.entity for target in snapshot.ppt_target_entities)


class LineageService:
    """Lineage graphs, traces and per-note summaries (05 3.9, 3.2, 5.4)."""

    def __init__(
        self,
        indexer: Indexer,
        registry: ProfileRegistry,
        *,
        max_nodes: int = MAX_GRAPH_NODES,
    ) -> None:
        self._indexer = indexer
        self._registry = registry
        self._max_nodes = max_nodes

    # --- public -------------------------------------------------------------------

    def graph(self, lineage_filter: LineageFilter | None = None) -> LineageGraph:
        """The filtered graph of the lineage view (``GET /api/lineage/graph``)."""
        wanted = lineage_filter or LineageFilter()
        universe = self._universe(include_ppt=wanted.include_ppt)
        if wanted.root is None:
            selected: list[str] = list(universe.nodes)
            keep: str | None = None
        else:
            root = nfc(wanted.root)
            if root not in universe.nodes:
                return self._graph_of(universe, [], truncated=False)
            selected = self._around(
                universe, root, wanted.direction, wanted.depth, include_types=None
            )
            keep = root
        expr = _node_filter(wanted)
        if expr is not None:
            selected = [
                path for path in selected if _node_matches(expr, universe.nodes[path])
            ]
        return self._cut(universe, selected, keep)

    def trace(
        self,
        path: str,
        direction: Direction = "both",
        depth: int = DEFAULT_DEPTH,
        *,
        max_nodes: int | None = None,
        include_types: Collection[str] | None = None,
    ) -> LineageTrace:
        """The sub-graph around one note and the paths to highlight (05 3.9)."""
        universe = self._universe(include_ppt=True)
        root = nfc(path)
        if root not in universe.nodes:
            empty = self._graph_of(universe, [], truncated=False)
            return LineageTrace(empty, root, (), ())
        ancestors, descendants = self._reach_both(
            universe, root, direction, depth, include_types
        )
        selected = universe.order({root, *ancestors, *descendants})
        graph = self._cut(universe, selected, root, max_nodes=max_nodes)
        kept = {node.path for node in graph.nodes}
        return LineageTrace(
            graph,
            root,
            tuple(p for p in universe.order(ancestors) if p in kept),
            tuple(p for p in universe.order(descendants) if p in kept),
        )

    def subgraph(
        self,
        root: str,
        direction: Direction,
        depth: int,
        include_types: Collection[str] | None = None,
    ) -> LineageGraph:
        """The graph a ``lineage`` preset shows (01 chapter 6)."""
        return self.trace(root, direction, depth, include_types=include_types).graph

    def summary(self, path: str) -> dict[str, object]:
        """``LineageSummary`` of 05 3.2 (``GET /api/notes/lineage-summary``)."""
        with read_views(self._indexer) as connection:
            return _Summary(connection, self._registry).build(nfc(path))

    # --- building -----------------------------------------------------------------

    def _universe(self, *, include_ppt: bool) -> _Universe:
        snapshot = self._registry.active()
        chain = list(snapshot.lineage_chain)
        columns = [
            LineageColumn(t, localized_text(snapshot.entities[t].label))
            for t in chain
            if t in snapshot.entities
        ]
        edge_kinds = [
            _EdgeKind(edge.child, edge.field) for edge in self._registry.lineage_edges()
        ]
        ppt_targets = _ppt_targets(snapshot) if include_ppt else frozenset()
        if ppt_targets:
            chain.append(PPT_IMPORT_TYPE)
            columns.append(LineageColumn(PPT_IMPORT_TYPE, dict(PPT_IMPORT_LABEL)))
            edge_kinds.append(_EdgeKind(PPT_IMPORT_TYPE, PPT_TARGET_FIELD))
        with read_views(self._indexer) as connection:
            nodes, ids = _load_nodes(connection, snapshot, chain)
            links = _load_parent_links(connection, chain)
        universe = _Universe(snapshot.id, tuple(columns), nodes, [], [])
        _connect(universe, ids, links, edge_kinds, ppt_targets)
        return universe

    def _around(
        self,
        universe: _Universe,
        root: str,
        direction: Direction,
        depth: int,
        include_types: Collection[str] | None,
    ) -> list[str]:
        ancestors, descendants = self._reach_both(
            universe, root, direction, depth, include_types
        )
        return universe.order({root, *ancestors, *descendants})

    @staticmethod
    def _reach_both(
        universe: _Universe,
        root: str,
        direction: Direction,
        depth: int,
        include_types: Collection[str] | None,
    ) -> tuple[list[str], list[str]]:
        allowed = frozenset(include_types) if include_types is not None else None
        ancestors = (
            _reach(universe, root, universe.parents_of, depth, allowed)
            if direction in ("ancestors", "both")
            else []
        )
        descendants = (
            _reach(universe, root, universe.children_of, depth, allowed)
            if direction in ("descendants", "both")
            else []
        )
        return ancestors, descendants

    def _cut(
        self,
        universe: _Universe,
        selected: Sequence[str],
        keep: str | None,
        *,
        max_nodes: int | None = None,
    ) -> LineageGraph:
        limit = self._max_nodes if max_nodes is None else max_nodes
        kept = list(selected)
        truncated = len(kept) > limit
        if truncated:
            rest = [path for path in kept if path != keep]
            head = [keep] if keep is not None and keep in kept else []
            kept = universe.order({*head, *rest[: limit - len(head)]})
        return self._graph_of(universe, kept, truncated=truncated)

    @staticmethod
    def _graph_of(
        universe: _Universe, kept: Sequence[str], *, truncated: bool
    ) -> LineageGraph:
        paths = set(kept)
        return LineageGraph(
            profile_id=universe.profile_id,
            columns=universe.columns,
            nodes=tuple(universe.nodes[path] for path in kept),
            edges=tuple(
                edge
                for edge in universe.edges
                if edge.source in paths and edge.target in paths
            ),
            missing=tuple(item for item in universe.missing if item.from_path in paths),
            truncated=truncated,
        )


def _load_nodes(
    connection: sqlite3.Connection, snapshot: ProfileSnapshot, chain: Sequence[str]
) -> tuple[dict[str, LineageNode], dict[int, str]]:
    """Lineage nodes in node order and ``note_id`` → path."""
    placeholders, params = in_params("t", chain)
    rows = connection.execute(
        "SELECT n.note_id, n.path, n.name, n.type, n.title, s.text FROM notes n"
        " LEFT JOIN props s ON s.note_id = n.note_id AND s.key = 'status'"
        f" AND s.idx IS NULL WHERE n.type IN ({placeholders})",
        params,
    ).fetchall()
    column_of = {note_type: number for number, note_type in enumerate(chain)}
    found: list[LineageNode] = []
    ids: dict[int, str] = {}
    for note_id, path, name, note_type, title, status in rows:
        entity = snapshot.entities.get(note_type)
        ids[int(note_id)] = path
        found.append(
            LineageNode(
                path=path,
                name=name,
                type=note_type,
                title=title if title is not None else name,
                status=status,
                color=_status_color(entity, status),
                column=column_of[note_type],
            )
        )
    found.sort(key=_node_sort_key)
    return {node.path: node for node in found}, ids


@dataclass(frozen=True)
class _ParentLinkRow:
    src_id: int
    src_type: str
    field: str
    dst_name: str
    dst_id: int | None
    dst_is_note: bool


def _load_parent_links(
    connection: sqlite3.Connection, chain: Sequence[str]
) -> list[_ParentLinkRow]:
    """Every property link of a lineage note, with whether its target is a note."""
    placeholders, params = in_params("t", chain)
    rows = connection.execute(
        "SELECT l.src_id, s.type, l.field, l.dst_name, l.dst_id, d.note_id IS NOT NULL"
        " FROM links l JOIN notes s ON s.note_id = l.src_id"
        " LEFT JOIN notes d ON d.note_id = l.dst_id"
        f" WHERE l.kind = 'property' AND s.type IN ({placeholders})",
        params,
    ).fetchall()
    return [
        _ParentLinkRow(int(src), src_type, field_key, name, dst, bool(is_note))
        for src, src_type, field_key, name, dst, is_note in rows
    ]


def _connect(
    universe: _Universe,
    ids: Mapping[int, str],
    links: Sequence[_ParentLinkRow],
    edge_kinds: Sequence[_EdgeKind],
    ppt_targets: frozenset[str],
) -> None:
    """Turn parent links into edges, ``missing`` entries and adjacency lists.

    A link whose target is a lineage node becomes an edge even when the target
    has the wrong type (``summary`` reports ``wrong_parent_type``); a ``ppt_import``
    edge needs a target of a ``ppt_target_entities`` type.
    """
    declared = {(kind.child, kind.field) for kind in edge_kinds}
    order = {path: number for number, path in enumerate(universe.nodes)}
    edges: set[GraphEdge] = set()
    missing: set[MissingParent] = set()
    for link in links:
        if (link.src_type, link.field) not in declared:
            continue
        child = ids[link.src_id]
        parent = ids.get(link.dst_id) if link.dst_id is not None else None
        if not link.dst_is_note:
            missing.add(MissingParent(child, link.field, link.dst_name))
            continue
        if parent is None or parent == child:
            continue
        if link.src_type == PPT_IMPORT_TYPE:
            if universe.nodes[parent].type not in ppt_targets:
                continue
        edges.add(GraphEdge(parent, child, link.field))
    universe.edges = sorted(
        edges, key=lambda e: (order[e.source], order[e.target], e.field)
    )
    universe.missing = sorted(
        missing, key=lambda m: (order[m.from_path], m.field, m.target_name)
    )
    for edge in universe.edges:
        _append_once(universe.parents_of, edge.target, edge.source)
        _append_once(universe.children_of, edge.source, edge.target)


def _append_once(table: dict[str, list[str]], key: str, value: str) -> None:
    values = table.setdefault(key, [])
    if value not in values:
        values.append(value)


def _reach(
    universe: _Universe,
    root: str,
    neighbours: Mapping[str, Sequence[str]],
    depth: int,
    allowed: frozenset[str] | None,
) -> list[str]:
    """Breadth-first up to ``depth`` hops; the visited set makes cycles safe."""
    seen = {root}
    frontier = [root]
    found: list[str] = []
    for _ in range(max(depth, 0)):
        following: list[str] = []
        for path in frontier:
            for other in neighbours.get(path, ()):
                if other in seen:
                    continue
                if allowed is not None and universe.nodes[other].type not in allowed:
                    continue
                seen.add(other)
                found.append(other)
                following.append(other)
        if not following:
            break
        frontier = following
    return found


def _node_filter(lineage_filter: LineageFilter) -> FilterExpr | None:
    """``types``, ``statuses`` and ``q`` as one expression for the evaluator."""
    clauses: list[Clause] = []
    if lineage_filter.types:
        operands = tuple(LiteralValue(item) for item in lineage_filter.types)
        clauses.append(Clause(TYPE_FIELD, IN_OP, operands))
    if lineage_filter.statuses:
        operands = tuple(LiteralValue(item) for item in lineage_filter.statuses)
        clauses.append(Clause(STATUS_KEY, IN_OP, operands))
    query = (lineage_filter.q or "").strip()
    if query:
        operand = LiteralValue(name_order_key(query))
        clauses.append(Clause(NAME_FIELD, CONTAINS_OP, (operand,)))
    if not clauses:
        return None
    return FilterExpr(clauses=tuple(clauses), field_types=NODE_FILTER_TYPES)


def _node_matches(expr: FilterExpr, node: LineageNode) -> bool:
    values = {TYPE_FIELD: node.type, STATUS_KEY: node.status}
    return expr.matches(values, note_name=name_order_key(node.name))


# --- per-note summary (05 3.2 LineageSummary) -------------------------------------


@dataclass(frozen=True)
class _NoteRef:
    note_id: int
    path: str
    name: str
    type: str | None


@dataclass(frozen=True)
class _OutLink:
    field: str
    name: str
    path: str | None
    type: str | None
    status: str | None


class _Summary:
    """One note's parents, children and lineage warnings, read from the views."""

    def __init__(
        self, connection: sqlite3.Connection, registry: ProfileRegistry
    ) -> None:
        self._connection = connection
        self._registry = registry

    def build(self, path: str) -> dict[str, object]:
        note = self._note(path)
        found = (
            self._registry.entity_for_type(note.type)
            if note is not None and note.type is not None
            else None
        )
        if note is None or found is None:
            return _empty_summary(note.type if note is not None else None)
        profile_id, entity = found
        snapshot = self._registry.get(profile_id)
        links = self._out_links(note.note_id)
        props = self._prop_shapes(note.note_id)
        parents = [
            {
                "field": link.field,
                "parent_type": link.parent,
                "cardinality": link.cardinality,
                "required": link.required,
                "items": [
                    {
                        "name": item.name,
                        "path": item.path,
                        "type": item.type,
                        "status": item.status,
                    }
                    for item in links
                    if item.field == link.field
                ],
            }
            for link in entity.parent_link_fields
        ]
        warnings = _parent_warnings(entity, links, props)
        warnings.extend(self._inverse_warnings(note, entity, links))
        return {
            "type": note.type,
            "profile_id": profile_id,
            "in_active_profile": self._registry.active_id() == profile_id,
            "parents": parents,
            "children": self._children(note, snapshot),
            "warnings": warnings,
        }

    def _note(self, path: str) -> _NoteRef | None:
        row = self._connection.execute(
            "SELECT note_id, path, name, type FROM notes WHERE path = :path",
            {"path": path},
        ).fetchone()
        return _NoteRef(int(row[0]), row[1], row[2], row[3]) if row else None

    def _out_links(self, note_id: int) -> list[_OutLink]:
        rows = self._connection.execute(
            "SELECT l.field, l.dst_name, d.path, d.type, s.text FROM links l"
            " LEFT JOIN notes d ON d.note_id = l.dst_id"
            " LEFT JOIN props s ON s.note_id = d.note_id AND s.key = 'status'"
            " AND s.idx IS NULL"
            " WHERE l.src_id = :id AND l.kind = 'property'",
            {"id": note_id},
        ).fetchall()
        return [_OutLink(*row) for row in rows]

    def _prop_shapes(self, note_id: int) -> dict[str, tuple[bool, bool]]:
        """key → (has a non-empty value, is a list) from the ``props`` view."""
        rows = self._connection.execute(
            "SELECT key, text, num, idx FROM props WHERE note_id = :id",
            {"id": note_id},
        ).fetchall()
        shapes: dict[str, tuple[bool, bool]] = {}
        for key, text, num, idx in rows:
            filled, listed = shapes.get(key, (False, False))
            shapes[key] = (
                filled or text is not None or num is not None,
                listed or idx is not None,
            )
        return shapes

    def _children(
        self, note: _NoteRef, snapshot: ProfileSnapshot
    ) -> list[dict[str, object]]:
        kinds = [
            (child_type, link.field)
            for child_type, child in snapshot.entities.items()
            for link in child.parent_link_fields
            if link.parent == note.type
        ]
        if note.type in _ppt_targets(snapshot):
            kinds.append((PPT_IMPORT_TYPE, PPT_TARGET_FIELD))
        groups = []
        for child_type, link_field in kinds:
            items = self._child_items(note.note_id, child_type, link_field)
            if items:
                groups.append(
                    {
                        "type": child_type,
                        "field": link_field,
                        "total": len(items),
                        "items": items[:SUMMARY_CHILD_ITEMS],
                    }
                )
        return groups

    def _child_items(
        self, note_id: int, child_type: str, link_field: str
    ) -> list[dict[str, object]]:
        rows = self._connection.execute(
            "SELECT DISTINCT c.name, c.path, s.text FROM links l"
            " JOIN notes c ON c.note_id = l.src_id AND c.type = :type"
            " LEFT JOIN props s ON s.note_id = c.note_id AND s.key = 'status'"
            " AND s.idx IS NULL"
            " WHERE l.dst_id = :id AND l.kind = 'property' AND l.field = :field",
            {"id": note_id, "type": child_type, "field": link_field},
        ).fetchall()
        ordered = sorted(rows, key=lambda row: (name_order_key(row[0]), row[1]))
        return [
            {"name": name, "path": path, "status": status}
            for name, path, status in ordered
        ]

    def _inverse_warnings(
        self, note: _NoteRef, entity: EntityDef, links: Sequence[_OutLink]
    ) -> list[dict[str, object]]:
        warnings: list[dict[str, object]] = []
        for declared in entity.fields:
            if declared.inverse_of is None:
                continue
            child_type, _, child_field = declared.inverse_of.partition(
                INVERSE_SEPARATOR
            )
            listed = {
                item.path or f"?{item.name}"
                for item in links
                if item.field == declared.key
            }
            actual = {
                str(item["path"])
                for item in self._child_items(note.note_id, child_type, child_field)
            }
            if listed != actual:
                warnings.append(_warning("inverse_mismatch", declared.key))
        return warnings


def _parent_warnings(
    entity: EntityDef,
    links: Sequence[_OutLink],
    props: Mapping[str, tuple[bool, bool]],
) -> list[dict[str, object]]:
    """``missing_parent``, ``broken_parent``, ``wrong_parent_type`` and
    ``bad_cardinality`` of docs 01 chapter 5 for one note."""
    warnings: list[dict[str, object]] = []
    for link in entity.parent_link_fields:
        targets = [item for item in links if item.field == link.field]
        filled, listed = props.get(link.field, (False, False))
        if link.required and not filled and not targets:
            warnings.append(_warning("missing_parent", link.field))
        if any(item.path is None for item in targets):
            warnings.append(_warning("broken_parent", link.field))
        if any(item.path is not None and item.type != link.parent for item in targets):
            warnings.append(_warning("wrong_parent_type", link.field))
        if link.cardinality == "one" and listed:
            warnings.append(_warning("bad_cardinality", link.field))
    return warnings


def _warning(code: IntegrityCode, field_key: str | None) -> dict[str, object]:
    return {"code": code, "field": field_key}


def _empty_summary(note_type: str | None) -> dict[str, object]:
    return {
        "type": note_type,
        "profile_id": None,
        "in_active_profile": False,
        "parents": [],
        "children": [],
        "warnings": [],
    }
