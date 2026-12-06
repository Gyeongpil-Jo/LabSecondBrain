"""Tables of notes and the cross-query presets (docs 05 3.8, 01 chapter 6, D-21).

``TableService.query()`` answers ``POST /api/tables/query`` and MCP's
``query_table``: the notes of one type (or all notes), filtered with the shared
evaluator of ``filter_expr.py`` (01 3.3), sorted with blank values last and cut to
a page. Values are the 02 2.2 property values (links keep their brackets); a
property whose issue is ``uncertain`` shows ``⟦?⟧`` in the result rows, while
filters and sorting treat it as blank (02 9.2).

``TableService.run()`` runs one preset of the four kinds:

- ``table``: filter, columns or ``group_by`` with aggregates, sort and limit.
- ``sql``: one statement on ``Indexer.run_preset_sql()``: the read-only
  connection that reads only the three views, with ``:name`` parameters bound by
  SQLite (never interpolated), 2 s and 5000 rows (01 chapter 6, 02 9.2).
- ``lineage``: the root note's sub-graph from ``LineageService``.
- ``backlinks``: the notes linking to a target note.

Everything is read through the views ``notes``, ``props`` and ``links``; the
``uncertain`` marks of the query rows come from ``Indexer.raw_properties_of()``.
"""

from __future__ import annotations

import math
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from operator import itemgetter
from typing import Final, Literal, TypeVar, cast

from pydantic import JsonValue

from backend.core.filter_expr import (
    CONTAINS_OP,
    IS_EMPTY_OP,
    IS_NOT_EMPTY_OP,
    UNCERTAIN_MARKER,
    Clause,
    ClauseOp,
    FilterError,
    FilterExpr,
    LiteralValue,
    parse_filter,
)
from backend.core.lineage_service import (
    LineageService,
    in_params,
    localized_text,
    name_order_key,
    nfc,
    read_views,
)
from backend.core.note_file import UNCERTAIN
from backend.core.profile_loader import EntityDef, ProfileRegistry, QueryPreset
from backend.core.profile_model import (
    Aggregate,
    BacklinksSpec,
    LineageSpec,
    PresetParam,
    SqlSpec,
    TableSpec,
)
from backend.core.vault_indexer import (
    PRESET_MAX_ROWS,
    PRESET_TIME_LIMIT_S,
    Indexer,
    PresetQueryError,
    PropertyRaw,
)

FilterOp = Literal["eq", "ne", "lt", "le", "gt", "ge", "contains", "exists"]
SortDirection = Literal["asc", "desc"]

# 05 3.8: query paging.
DEFAULT_QUERY_LIMIT: Final = 500
MAX_QUERY_LIMIT: Final = 5000

NAME_COLUMN: Final = "name"
NAME_LABEL: Final = {"ko": "이름", "en": "Name"}
# Every row carries the note's ``type`` already; it is not a default column.
TYPE_KEY: Final = "type"
NUMBER_COLUMN_TYPE: Final = "number"
TEXT_COLUMN_TYPE: Final = "text"
LINK_COLUMN_TYPE: Final = "link"
LIST_PROP_TYPES: Final[Mapping[str, str]] = {"link": "link_list", "text": "list"}
INTEGER_TEXT: Final = re.compile(r"[+-]?\d+")
MARKDOWN_SUFFIX: Final = ".md"
BYTES_ENCODING: Final = "hex"
SQLITE_INTEGER_MIN: Final = -(2**63)
SQLITE_INTEGER_MAX: Final = 2**63 - 1

# 05 3.8: the operators of a table query map onto the filter grammar (01 3.3).
COMPARISON_BY_OP: Final[Mapping[str, ClauseOp]] = {
    "eq": "==",
    "ne": "!=",
    "lt": "<",
    "le": "<=",
    "gt": ">",
    "ge": ">=",
    "contains": CONTAINS_OP,
}
EXISTS_OP: Final = "exists"

# 01 chapter 6: the three fixed leading columns of a backlinks result.
BACKLINK_NOTE_COLUMN: Final = "note"
BACKLINK_TYPE_COLUMN: Final = "type"
BACKLINK_LINK_COLUMN: Final = "link"
LINK_KIND_SEPARATOR: Final = ":"

UNCERTAIN_ISSUE: Final = "uncertain"
"""``idx_props.issue`` of a ``⟦?⟧`` value (02 9.2)."""

PARAM_INVALID: Final = "param_invalid"
PRESET_NOT_FOUND: Final = "preset_not_found"


# --- errors -----------------------------------------------------------------------


class TableServiceError(Exception):
    """Base class; ``code`` is the API error code (05 1.2)."""

    code: str = "internal"

    def __init__(
        self, message: str, details: Mapping[str, object] | None = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = dict(details) if details is not None else None


class ParamInvalidError(TableServiceError):
    """A query filter or preset parameter that does not fit (05: 422)."""

    code = PARAM_INVALID


class PresetNotFoundError(TableServiceError):
    """No preset with that id in the active profile (05: 404)."""

    code = PRESET_NOT_FOUND


# --- requests and results ---------------------------------------------------------


@dataclass(frozen=True)
class TableFilter:
    field: str
    op: FilterOp
    value: JsonValue = None


@dataclass(frozen=True)
class TableSort:
    field: str
    direction: SortDirection = "asc"


@dataclass(frozen=True)
class TableQuery:
    """``TableQuery`` of 05 3.8; ``type`` ``None`` means every note."""

    type: str | None
    filters: tuple[TableFilter, ...] = ()
    columns: tuple[str, ...] | None = None
    sort: tuple[TableSort, ...] = ()
    limit: int = DEFAULT_QUERY_LIMIT
    offset: int = 0


@dataclass(frozen=True)
class TableColumn:
    key: str
    type: str
    label: dict[str, str]
    unit: str | None
    declared: bool

    def to_json(self) -> dict[str, object]:
        return {
            "key": self.key,
            "type": self.type,
            "label": dict(self.label),
            "unit": self.unit,
            "declared": self.declared,
        }


@dataclass(frozen=True)
class TableRow:
    path: str
    name: str
    type: str | None
    values: dict[str, JsonValue]

    def to_json(self) -> dict[str, object]:
        return {
            "path": self.path,
            "name": self.name,
            "type": self.type,
            "values": dict(self.values),
        }


@dataclass(frozen=True)
class TableResult:
    columns: tuple[TableColumn, ...]
    rows: tuple[TableRow, ...]
    total: int
    truncated: bool

    def to_json(self) -> dict[str, object]:
        return {
            "columns": [column.to_json() for column in self.columns],
            "rows": [row.to_json() for row in self.rows],
            "total": self.total,
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class TypeCount:
    type: str
    label: dict[str, str] | None
    profile_id: str | None
    count: int

    def to_json(self) -> dict[str, object]:
        return {
            "type": self.type,
            "label": dict(self.label) if self.label is not None else None,
            "profile_id": self.profile_id,
            "count": self.count,
        }


@dataclass(frozen=True)
class PresetColumn:
    key: str
    label: str
    type: str
    note: bool

    def to_json(self) -> dict[str, object]:
        return {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "note": self.note,
        }


# --- notes read from the views ----------------------------------------------------


@dataclass
class _Note:
    note_id: int
    path: str
    name: str
    type: str | None
    values: dict[str, JsonValue] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)  # key → observed field type


@dataclass
class _PropCells:
    prop_type: str
    scalar: JsonValue = None
    items: list[tuple[int, JsonValue]] = field(default_factory=list)


def _number_value(text: str | None, num: float | None) -> JsonValue:
    if num is None:
        return None
    if text is not None and INTEGER_TEXT.fullmatch(text.strip()):
        return int(num)
    return num


def _cell_value(prop_type: str, text: str | None, num: float | None) -> JsonValue:
    """One ``props`` row as the 02 2.2 ``value``: links keep their brackets."""
    if text is None and num is None:
        return None
    if prop_type == "number":
        return _number_value(text, num)
    if prop_type == "bool":
        return bool(num) if num is not None else text == "true"
    if prop_type == "link":
        return f"[[{text}]]"
    return text


def _load_notes(
    connection: sqlite3.Connection, where: str, params: Mapping[str, object]
) -> list[_Note]:
    """Notes matching ``where`` (a fixed clause on alias ``n``), in path order."""
    rows = connection.execute(
        f"SELECT n.note_id, n.path, n.name, n.type FROM notes n WHERE {where}"
        " ORDER BY n.path",
        dict(params),
    ).fetchall()
    notes = {int(row[0]): _Note(int(row[0]), row[1], row[2], row[3]) for row in rows}
    cells: dict[int, dict[str, _PropCells]] = {}
    for note_id, key, prop_type, text, num, idx in connection.execute(
        "SELECT p.note_id, p.key, p.type, p.text, p.num, p.idx FROM props p"
        f" JOIN notes n ON n.note_id = p.note_id WHERE {where}",
        dict(params),
    ):
        by_key = cells.setdefault(int(note_id), {})
        entry = by_key.setdefault(key, _PropCells(prop_type))
        value = _cell_value(prop_type, text, num)
        if idx is None:
            entry.scalar = value
        else:
            entry.items.append((int(idx), value))
    for note_id, by_key in cells.items():
        note = notes[note_id]
        for key, entry in by_key.items():
            if entry.items:
                note.values[key] = [value for _, value in sorted(entry.items)]
                note.kinds[key] = LIST_PROP_TYPES.get(entry.prop_type, "list")
            else:
                note.values[key] = entry.scalar
                note.kinds[key] = entry.prop_type
    return list(notes.values())


# --- value helpers ----------------------------------------------------------------


def _is_blank(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() in ("", UNCERTAIN_MARKER)
    if isinstance(value, list):
        return all(_is_blank(item) for item in value)
    return False


SortKey = tuple[int, float | str]
RowT = TypeVar("RowT")


def _sort_key(value: object) -> SortKey:
    """A total order over cell values: numbers first, then text (NFC casefold)."""
    if isinstance(value, list):
        first = next((item for item in value if not _is_blank(item)), None)
        return _sort_key(first)
    if isinstance(value, bool):
        return 0, float(value)
    if isinstance(value, int | float):
        return 0, float(value)
    if isinstance(value, Mapping):
        return _sort_key(value.get(NAME_COLUMN))
    return 1, name_order_key(str(value))


def _sorted_rows(
    rows: Sequence[RowT],
    keys: Sequence[tuple[Callable[[RowT], object], bool]],
) -> list[RowT]:
    """Stable multi-key sort; blank values go last in both directions."""
    ordered = list(rows)
    for value_of, descending in reversed(keys):
        filled = [row for row in ordered if not _is_blank(value_of(row))]
        blank = [row for row in ordered if _is_blank(value_of(row))]
        filled.sort(key=lambda row: _sort_key(value_of(row)), reverse=descending)
        ordered = filled + blank
    return ordered


def _note_value(note: _Note, key: str) -> JsonValue:
    return note.name if key == NAME_COLUMN else note.values.get(key)


def _finite_float(value: int | float) -> float | None:
    """``value`` as a finite float; ``None`` when no float holds it."""
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _literal_text(value: JsonValue, field_key: str) -> str:
    """A filter value as the evaluator's literal; empty and composite values fail."""
    if isinstance(value, bool):
        return "true" if value else "false"
    number = _finite_float(value) if isinstance(value, int | float) else None
    if number is not None:
        return str(int(number)) if number.is_integer() else repr(number)
    if isinstance(value, str) and not _is_blank(value):
        return nfc(value)
    raise ParamInvalidError(
        f"filter on {field_key!r} needs a non-empty scalar value",
        {"field": field_key},
    )


def _clause(table_filter: TableFilter) -> Clause:
    if table_filter.op == EXISTS_OP:
        if not isinstance(table_filter.value, bool):
            raise ParamInvalidError(
                "'exists' takes true or false", {"field": table_filter.field}
            )
        op: ClauseOp = IS_NOT_EMPTY_OP if table_filter.value else IS_EMPTY_OP
        return Clause(table_filter.field, op)
    literal = _literal_text(table_filter.value, table_filter.field)
    return Clause(
        table_filter.field,
        COMPARISON_BY_OP[table_filter.op],
        (LiteralValue(literal),),
    )


def _query_filter(
    filters: Sequence[TableFilter], field_types: Mapping[str, str]
) -> FilterExpr | None:
    """The AND of the filters; an operator that misfits a known field type is 422.

    A field no note has stays unchecked: it is empty everywhere.
    """
    if not filters:
        return None
    clauses = tuple(_clause(item) for item in filters)
    for clause in clauses:
        if clause.field != NAME_COLUMN and clause.field not in field_types:
            continue
        try:
            FilterExpr(clauses=(clause,)).check_types(field_types)
        except FilterError as error:
            raise ParamInvalidError(
                error.message, {"field": clause.field, "reason": error.code}
            ) from None
    return FilterExpr(clauses=clauses, field_types=dict(field_types))


def _field_types(entity: EntityDef | None, notes: Iterable[_Note]) -> dict[str, str]:
    """Declared field types, then observed types of undeclared keys."""
    types = {item.key: item.type for item in entity.fields} if entity else {}
    for note in notes:
        for key, kind in note.kinds.items():
            types.setdefault(key, kind)
    return types


def _default_columns(entity: EntityDef | None, notes: Iterable[_Note]) -> list[str]:
    """Declared fields in order, then undeclared keys in first-seen order (05 3.8)."""
    keys = [item.key for item in entity.fields] if entity else []
    seen = {*keys, TYPE_KEY}
    for note in notes:
        for key in note.values:
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return keys


def _table_column(
    key: str, entity: EntityDef | None, field_types: Mapping[str, str]
) -> TableColumn:
    if key == NAME_COLUMN:
        return TableColumn(key, TEXT_COLUMN_TYPE, dict(NAME_LABEL), None, False)
    declared = entity.field(key) if entity is not None else None
    if declared is not None:
        label = localized_text(declared.label if declared.label else key)
        return TableColumn(key, declared.type, label, declared.unit, True)
    kind = field_types.get(key, TEXT_COLUMN_TYPE)
    return TableColumn(key, kind, localized_text(key), None, False)


UncertainPlaces = Mapping[str, frozenset[int | None]]
"""Property key → the uncertain places: ``None`` for the scalar, else item indexes."""


def _uncertain_places(rows: Iterable[PropertyRaw]) -> UncertainPlaces:
    places: dict[str, set[int | None]] = {}
    for row in rows:
        if row.issue != UNCERTAIN_ISSUE:
            continue
        # A list holding ``⟦?⟧`` marks every item; only the ``⟦?⟧`` item counts.
        if row.idx is None or nfc(row.raw) == UNCERTAIN:
            places.setdefault(row.key, set()).add(row.idx)
    return {key: frozenset(found) for key, found in places.items()}


def _shown_value(value: JsonValue, places: frozenset[int | None]) -> JsonValue:
    """``value`` with ``⟦?⟧`` at its uncertain places (05 3.8 rows)."""
    if not places:
        return value
    if None in places:
        return UNCERTAIN
    if isinstance(value, list):
        return [
            UNCERTAIN if index in places else item for index, item in enumerate(value)
        ]
    return value


def _row_values(
    note: _Note, keys: Sequence[str], places: UncertainPlaces
) -> dict[str, JsonValue]:
    no_places: frozenset[int | None] = frozenset()
    return {
        key: (
            note.name
            if key == NAME_COLUMN
            else _shown_value(note.values.get(key), places.get(key, no_places))
        )
        for key in keys
    }


def _sort_spec(
    sort: Sequence[TableSort],
) -> list[tuple[Callable[[_Note], object], bool]]:
    return [
        (lambda note, key=item.field: _note_value(note, key), item.direction == "desc")
        for item in sort
    ]


# --- presets ----------------------------------------------------------------------


@dataclass(frozen=True)
class _ResolvedNote:
    note_id: int
    path: str
    name: str
    type: str | None


@dataclass(frozen=True)
class _BoundParams:
    sql: dict[str, object]  # ``:name`` values; ``note`` parameters as note_id
    filter: dict[str, object]  # ``$name`` values; ``note`` parameters as note name
    notes: dict[str, _ResolvedNote]


def preset_view(preset: QueryPreset) -> dict[str, object] | None:
    """``PresetInfo.view``: ``{type: table}`` by default for table and sql (01 6)."""
    if preset.kind not in ("table", "sql"):
        return None
    view = preset.view
    if view is None or view.type == "table":
        return {"type": "table"}
    return {"type": "bar", "x": view.x, "y": view.y}


def param_def(param: PresetParam) -> dict[str, object]:
    """``ParamDef``: the keys of 01 chapter 6 ``params[]`` with nulls."""
    return {
        "name": param.name,
        "label": localized_text(param.label) if param.label is not None else None,
        "type": param.type,
        "default": param.default,
        "required": param.required,
        "values": list(param.values) if param.values is not None else None,
        "note_types": list(param.note_types) if param.note_types is not None else None,
        "min": param.min,
        "max": param.max,
    }


def preset_info(preset: QueryPreset) -> dict[str, object]:
    """``PresetInfo`` of 05 3.8."""
    return {
        "id": preset.id,
        "title": localized_text(preset.title),
        "description": (
            localized_text(preset.description)
            if preset.description is not None
            else None
        ),
        "kind": preset.kind,
        "params": [param_def(param) for param in preset.params],
        "view": preset_view(preset),
    }


def _invalid_param(name: str, message: str) -> ParamInvalidError:
    return ParamInvalidError(message, {"param": name})


def _check_range(param: PresetParam, number: float) -> None:
    if param.min is not None and number < param.min:
        raise _invalid_param(param.name, f"{param.name} is below {param.min}")
    if param.max is not None and number > param.max:
        raise _invalid_param(param.name, f"{param.name} is above {param.max}")


def _fits_sqlite_integer(value: int) -> bool:
    return SQLITE_INTEGER_MIN <= value <= SQLITE_INTEGER_MAX


def _number_param(param: PresetParam, value: object) -> int | float:
    """A bindable number: an ``integer`` within SQLite's 64 bits, a ``number``
    that a float holds (an integer past 64 bits is bound as that float)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _invalid_param(param.name, f"{param.name} must be a number")
    number = _finite_float(value)
    if number is None:
        raise _invalid_param(param.name, f"{param.name} must be finite")
    if param.type == "integer":
        if not number.is_integer():
            raise _invalid_param(param.name, f"{param.name} must be an integer")
        value = int(value)
        if not _fits_sqlite_integer(value):
            raise _invalid_param(param.name, f"{param.name} is out of range")
    elif isinstance(value, int) and not _fits_sqlite_integer(value):
        value = number
    _check_range(param, value)
    return value


def _text_param(param: PresetParam, value: object) -> str:
    if not isinstance(value, str):
        raise _invalid_param(param.name, f"{param.name} must be text")
    text = nfc(value)
    if param.type == "enum" and text not in (param.values or ()):
        raise _invalid_param(param.name, f"{param.name} is not an allowed value")
    if param.type == "date":
        try:
            date.fromisoformat(text)
        except ValueError:
            raise _invalid_param(
                param.name, f"{param.name} must be YYYY-MM-DD"
            ) from None
    return text


class TableService:
    """Table queries and presets over the index views (05 3.8)."""

    def __init__(
        self,
        indexer: Indexer,
        registry: ProfileRegistry,
        lineage: LineageService | None = None,
        *,
        preset_time_limit_s: float = PRESET_TIME_LIMIT_S,
        preset_max_rows: int = PRESET_MAX_ROWS,
    ) -> None:
        self._indexer = indexer
        self._registry = registry
        self._lineage = lineage or LineageService(indexer, registry)
        self._preset_time_limit_s = preset_time_limit_s
        self._preset_max_rows = preset_max_rows

    # --- types and queries ----------------------------------------------------------

    def types(self) -> list[TypeCount]:
        """Every ``type`` value in the index with its count (05 3.8)."""
        with read_views(self._indexer) as connection:
            rows = connection.execute(
                "SELECT type, COUNT(*) FROM notes WHERE type IS NOT NULL"
                " GROUP BY type ORDER BY type"
            ).fetchall()
        counts = []
        for note_type, count in rows:
            found = self._registry.entity_for_type(note_type)
            label = localized_text(found[1].label) if found else None
            counts.append(
                TypeCount(note_type, label, found[0] if found else None, int(count))
            )
        return counts

    def query(self, query: TableQuery) -> TableResult:
        """``POST /api/tables/query`` and MCP ``query_table`` (05 3.8, 04 5.2)."""
        entity = self._entity(query.type)
        with read_views(self._indexer) as connection:
            notes = self._notes_of_type(connection, query.type)
        field_types = _field_types(entity, notes)
        expr = _query_filter(query.filters, field_types)
        matched = [
            note
            for note in notes
            if expr is None or expr.matches(note.values, note_name=note.name)
        ]
        ordered = _sorted_rows(matched, _sort_spec(query.sort))
        if query.columns is not None:
            keys = list(query.columns)
        elif query.type is None:
            keys = []
        else:
            keys = _default_columns(entity, notes)
        page = ordered[query.offset : query.offset + query.limit]
        places = self._uncertain_places_of(page) if keys else {}
        return TableResult(
            columns=tuple(_table_column(key, entity, field_types) for key in keys),
            rows=tuple(
                TableRow(
                    note.path,
                    note.name,
                    note.type,
                    _row_values(note, keys, places.get(note.path, {})),
                )
                for note in page
            ),
            total=len(matched),
            truncated=query.offset + len(page) < len(matched),
        )

    def _uncertain_places_of(
        self, notes: Sequence[_Note]
    ) -> dict[str, UncertainPlaces]:
        raws = self._indexer.raw_properties_of(note.path for note in notes)
        return {path: _uncertain_places(rows) for path, rows in raws.items()}

    def _entity(self, note_type: str | None) -> EntityDef | None:
        if note_type is None:
            return None
        found = self._registry.entity_for_type(note_type)
        return found[1] if found is not None else None

    @staticmethod
    def _notes_of_type(
        connection: sqlite3.Connection, note_type: str | None
    ) -> list[_Note]:
        if note_type is None:
            return _load_notes(connection, "1", {})
        return _load_notes(connection, "n.type = :type", {"type": note_type})

    # --- presets --------------------------------------------------------------------

    def presets(self) -> dict[str, object]:
        """``{profile_id, items: PresetInfo[]}`` of the active profile."""
        snapshot = self._registry.active()
        return {
            "profile_id": snapshot.id,
            "items": [preset_info(preset) for preset in snapshot.query_presets],
        }

    def run_preset(
        self, preset_id: str, params: Mapping[str, JsonValue]
    ) -> dict[str, object]:
        """Run a preset of the active profile by id (``preset_not_found`` if none)."""
        snapshot = self._registry.active()
        preset = next((p for p in snapshot.query_presets if p.id == preset_id), None)
        if preset is None:
            raise PresetNotFoundError(f"no preset {preset_id!r} in {snapshot.id!r}")
        return self.run(preset, params)

    def run(
        self, preset: QueryPreset, params: Mapping[str, JsonValue]
    ) -> dict[str, object]:
        """``PresetResult`` of 05 3.8 for one preset."""
        bound = self._bind(preset, params)
        spec = preset.spec
        if isinstance(spec, SqlSpec):
            return self._run_sql(preset, spec, bound)
        if isinstance(spec, TableSpec):
            return self._run_table(preset, spec, bound)
        if isinstance(spec, LineageSpec):
            return self._run_lineage(spec, bound)
        return self._run_backlinks(cast(BacklinksSpec, spec), bound)

    def _bind(
        self, preset: QueryPreset, params: Mapping[str, JsonValue]
    ) -> _BoundParams:
        declared = {param.name: param for param in preset.params}
        unknown = sorted(set(params) - set(declared))
        if unknown:
            raise _invalid_param(unknown[0], f"unknown parameter {unknown[0]!r}")
        sql: dict[str, object] = {}
        variables: dict[str, object] = {}
        notes: dict[str, _ResolvedNote] = {}
        for name, param in declared.items():
            value = params.get(name)
            if value is None:
                value = param.default
            if value is None:
                if param.required:
                    raise _invalid_param(name, f"{name} is required")
                sql[name] = variables[name] = None
                continue
            if param.type == "note":
                note = self._resolve_note(param, value)
                notes[name] = note
                sql[name], variables[name] = note.note_id, note.name
            elif param.type in ("number", "integer"):
                sql[name] = variables[name] = _number_param(param, value)
            else:
                sql[name] = variables[name] = _text_param(param, value)
        return _BoundParams(sql, variables, notes)

    def _resolve_note(self, param: PresetParam, value: object) -> _ResolvedNote:
        """A note name or vault path → the note (05 3.8); 422 when it is none."""
        if not isinstance(value, str) or not value.strip():
            raise _invalid_param(param.name, f"{param.name} must name a note")
        text = nfc(value.strip())
        path = text if text.endswith(MARKDOWN_SUFFIX) else None
        if path is None:
            target = self._indexer.resolve_link(text)
            path = target.path
        found = self._note_by_path(path) if path is not None else None
        if found is None:
            raise _invalid_param(param.name, f"{param.name}: no note {text!r}")
        if param.note_types and found.type not in param.note_types:
            raise _invalid_param(
                param.name, f"{param.name}: {found.name!r} has the wrong type"
            )
        return found

    def _note_by_path(self, path: str) -> _ResolvedNote | None:
        with read_views(self._indexer) as connection:
            row = connection.execute(
                "SELECT note_id, path, name, type FROM notes WHERE path = :path",
                {"path": path},
            ).fetchone()
        return _ResolvedNote(int(row[0]), row[1], row[2], row[3]) if row else None

    def _note_path(self, name: str, cache: dict[str, str | None]) -> str | None:
        """The path of the one note a name resolves to, else ``None``."""
        if name not in cache:
            target = self._indexer.resolve_link(name)
            path = target.path
            cache[name] = path if path and path.endswith(MARKDOWN_SUFFIX) else None
        return cache[name]

    def _note_cell(
        self, value: object, cache: dict[str, str | None]
    ) -> dict[str, object] | None:
        """``{name, path}`` of a ``note: true`` cell (05 3.8)."""
        if _is_blank(value) or isinstance(value, list | dict):
            return None
        text = str(value)
        name = text[2:-2] if text.startswith("[[") and text.endswith("]]") else text
        name = name.split("|", 1)[0].split("#", 1)[0]
        return {"name": name, "path": self._note_path(name, cache)}

    # --- sql ------------------------------------------------------------------------

    def _run_sql(
        self, preset: QueryPreset, spec: SqlSpec, bound: _BoundParams
    ) -> dict[str, object]:
        try:
            result = self._indexer.run_preset_sql(
                spec.sql,
                bound.sql,
                max_rows=self._preset_max_rows,
                time_limit_s=self._preset_time_limit_s,
            )
        except PresetQueryError as error:
            if error.code == PARAM_INVALID:
                raise ParamInvalidError(str(error), {"param": None}) from None
            raise
        note_columns = set(spec.note_columns)
        cache: dict[str, str | None] = {}
        rows: list[list[JsonValue]] = []
        for raw in result.rows:
            row: list[JsonValue] = []
            for name, cell in zip(result.columns, raw, strict=True):
                if name in note_columns:
                    row.append(cast(JsonValue, self._note_cell(cell, cache)))
                else:
                    row.append(_sql_cell(cell))
            rows.append(row)
        columns = [
            PresetColumn(
                name,
                name,
                LINK_COLUMN_TYPE if name in note_columns else _sql_type(raw_column),
                name in note_columns,
            )
            for name, raw_column in zip(
                result.columns,
                _transpose(result.rows, len(result.columns)),
                strict=True,
            )
        ]
        return _preset_result(preset, columns, rows, len(rows), result.truncated)

    # --- table ----------------------------------------------------------------------

    def _run_table(
        self, preset: QueryPreset, spec: TableSpec, bound: _BoundParams
    ) -> dict[str, object]:
        entity = self._entity(spec.entity)
        with read_views(self._indexer) as connection:
            notes = self._notes_of_type(connection, spec.entity)
        field_types = _field_types(entity, notes)
        where = parse_filter(spec.where, field_types) if spec.where else None
        matched = [
            note
            for note in notes
            if where is None
            or where.matches(note.values, bound.filter, note_name=note.name)
        ]
        if spec.group_by is not None:
            return self._grouped(preset, spec, matched, field_types)
        keys = list(spec.columns or _default_columns(entity, notes))
        sort = [TableSort(item.by, item.dir) for item in spec.sort]
        ordered = _sorted_rows(matched, _sort_spec(sort))
        cache: dict[str, str | None] = {}
        note_keys = {
            key
            for key in keys
            if key == NAME_COLUMN or field_types.get(key) == LINK_COLUMN_TYPE
        }
        rows: list[list[JsonValue]] = []
        for note in ordered[: spec.limit]:
            row: list[JsonValue] = []
            for key in keys:
                if key == NAME_COLUMN:
                    row.append({"name": note.name, "path": note.path})
                elif key in note_keys:
                    cell = self._note_cell(note.values.get(key), cache)
                    row.append(cast(JsonValue, cell))
                else:
                    row.append(note.values.get(key))
            rows.append(row)
        columns = [
            PresetColumn(
                key,
                key,
                (
                    LINK_COLUMN_TYPE
                    if key in note_keys
                    else field_types.get(key, TEXT_COLUMN_TYPE)
                ),
                key in note_keys,
            )
            for key in keys
        ]
        return _preset_result(
            preset, columns, rows, len(matched), len(matched) > spec.limit
        )

    def _grouped(
        self,
        preset: QueryPreset,
        spec: TableSpec,
        notes: Sequence[_Note],
        field_types: Mapping[str, str],
    ) -> dict[str, object]:
        group_key = cast(str, spec.group_by)
        groups = _group_notes(notes, group_key)
        rows: list[list[JsonValue]] = [
            [value, *(_aggregate(item, members) for item in spec.aggregates)]
            for value, members in groups
        ]
        names = [group_key, *(item.as_ for item in spec.aggregates)]
        sort_keys = [(item.by, item.dir == "desc") for item in spec.sort] or [
            (group_key, False)
        ]
        keyed = [
            (
                itemgetter(names.index(by)),
                descending,
            )
            for by, descending in sort_keys
            if by in names
        ]
        rows = _sorted_rows(rows, keyed)
        cache: dict[str, str | None] = {}
        is_link = field_types.get(group_key) in (LINK_COLUMN_TYPE, "link_list")
        if is_link:
            rows = [
                [cast(JsonValue, self._note_cell(row[0], cache)), *row[1:]]
                for row in rows
            ]
        group_type = (
            LINK_COLUMN_TYPE
            if is_link
            else field_types.get(group_key, TEXT_COLUMN_TYPE)
        )
        columns = [
            PresetColumn(group_key, group_key, group_type, is_link),
            *(
                PresetColumn(item.as_, item.as_, NUMBER_COLUMN_TYPE, False)
                for item in spec.aggregates
            ),
        ]
        total = len(rows)
        return _preset_result(
            preset, columns, rows[: spec.limit], total, total > spec.limit
        )

    # --- lineage and backlinks ------------------------------------------------------

    def _run_lineage(self, spec: LineageSpec, bound: _BoundParams) -> dict[str, object]:
        root = bound.notes[spec.root_param]
        graph = self._lineage.subgraph(
            root.path, spec.direction, spec.max_depth, spec.include_types
        )
        return {"kind": "lineage", "root": root.path, "graph": graph.to_json()}

    def _run_backlinks(
        self, spec: BacklinksSpec, bound: _BoundParams
    ) -> dict[str, object]:
        target = bound.notes[spec.target_param]
        kinds_sql, kind_params = in_params("k", spec.link_kinds)
        params: dict[str, object] = {"target": target.note_id, **kind_params}
        source_filter = ""
        if spec.source_types:
            types_sql, type_params = in_params("t", spec.source_types)
            source_filter = f" AND n.type IN ({types_sql})"
            params.update(type_params)
        where = (
            "n.note_id IN (SELECT src_id FROM links WHERE dst_id = :target"
            f" AND kind IN ({kinds_sql})){source_filter}"
        )
        with read_views(self._indexer) as connection:
            sources = {
                note.note_id: note for note in _load_notes(connection, where, params)
            }
            links = connection.execute(
                "SELECT DISTINCT src_id, kind, field FROM links"
                f" WHERE dst_id = :target AND kind IN ({kinds_sql})",
                params,
            ).fetchall()
        found = [
            (sources[int(src)], kind, link_field)
            for src, kind, link_field in links
            if int(src) in sources
        ]
        found.sort(
            key=lambda item: (
                name_order_key(item[0].name),
                item[0].path,
                item[1],
                item[2] or "",
            )
        )
        total = len(found)
        rows: list[list[JsonValue]] = [
            [
                {"name": note.name, "path": note.path},
                note.type,
                f"{kind}{LINK_KIND_SEPARATOR}{link_field}" if link_field else kind,
                *(note.values.get(key) for key in spec.columns),
            ]
            for note, kind, link_field in found[: self._preset_max_rows]
        ]
        field_types = _field_types(None, sources.values())
        columns = [
            PresetColumn(
                BACKLINK_NOTE_COLUMN, BACKLINK_NOTE_COLUMN, LINK_COLUMN_TYPE, True
            ),
            PresetColumn(
                BACKLINK_TYPE_COLUMN, BACKLINK_TYPE_COLUMN, TEXT_COLUMN_TYPE, False
            ),
            PresetColumn(
                BACKLINK_LINK_COLUMN, BACKLINK_LINK_COLUMN, TEXT_COLUMN_TYPE, False
            ),
            *(
                PresetColumn(key, key, field_types.get(key, TEXT_COLUMN_TYPE), False)
                for key in spec.columns
            ),
        ]
        return {
            "kind": "backlinks",
            "columns": [column.to_json() for column in columns],
            "rows": rows,
            "total": total,
            "truncated": total > self._preset_max_rows,
            "view": None,
        }


# --- result helpers -----------------------------------------------------------------


def _preset_result(
    preset: QueryPreset,
    columns: Sequence[PresetColumn],
    rows: list[list[JsonValue]],
    total: int,
    truncated: bool,
) -> dict[str, object]:
    return {
        "kind": preset.kind,
        "columns": [column.to_json() for column in columns],
        "rows": rows,
        "total": total,
        "truncated": truncated,
        "view": preset_view(preset),
    }


def _sql_cell(cell: object) -> JsonValue:
    if isinstance(cell, bytes):
        return cell.hex()
    if isinstance(cell, float) and not math.isfinite(cell):
        return None
    return cast(JsonValue, cell)


def _transpose(rows: Sequence[tuple[object, ...]], width: int) -> list[list[object]]:
    return [[row[index] for row in rows] for index in range(width)]


def _sql_type(cells: Sequence[object]) -> str:
    """``number`` when every non-null cell is numeric, else ``text``."""
    values = [cell for cell in cells if cell is not None]
    if values and all(
        isinstance(cell, int | float) and not isinstance(cell, bool) for cell in values
    ):
        return NUMBER_COLUMN_TYPE
    return TEXT_COLUMN_TYPE


def _group_notes(
    notes: Sequence[_Note], key: str
) -> list[tuple[JsonValue, list[_Note]]]:
    """Groups in first-seen order; list items each form a group, blanks one group."""
    groups: dict[object, tuple[JsonValue, list[_Note]]] = {}
    for note in notes:
        value = _note_value(note, key)
        items = value if isinstance(value, list) else [value]
        filled = [item for item in items if not _is_blank(item)]
        for item in dict.fromkeys(filled) if filled else [None]:
            groups.setdefault(_group_identity(item), (item, []))[1].append(note)
    return list(groups.values())


def _group_identity(value: object) -> object:
    if isinstance(value, bool):
        return ("bool", value)
    return value


def _aggregate(aggregate: Aggregate, notes: Sequence[_Note]) -> JsonValue:
    if aggregate.fn == "count":
        return len(notes)
    numbers = [
        float(item)
        for note in notes
        for item in _as_list(note.values.get(aggregate.field or ""))
        if isinstance(item, int | float) and not isinstance(item, bool)
    ]
    if not numbers:
        return None
    if aggregate.fn == "sum":
        return sum(numbers)
    if aggregate.fn == "avg":
        return sum(numbers) / len(numbers)
    return min(numbers) if aggregate.fn == "min" else max(numbers)


def _as_list(value: object) -> list[object]:
    return value if isinstance(value, list) else [value]
