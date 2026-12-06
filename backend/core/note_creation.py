"""Single notes from profile entities: Quick-Capture and quick actions (docs 03 2.2).

The flow of docs 01 3.2 and 03 2.2 as plain functions on ``NoteCreator``:

1. resolve the form of the active profile (an entity or a ``quick_actions`` item);
2. convert the submitted values to the declared types and apply ``default`` and
   ``default_query`` (the keys the server filled are ``auto_filled``);
3. decide the folder and the file name (01 4), with ``{seq}`` taken inside
   ``WriteBatch.create_with_sequence``;
4. ``KnapRunner.render``, ``check_rendered`` and ``fill_required`` in this order;
5. create the note exclusively through ``VaultWriter`` (or only preview it).

A ``patch`` quick action skips knap: the form values become line patches and the
empty required keys of the form are written as ``⟦?⟧`` by the caller, here.

The API (``backend/api/templates.py``) and, later, batch import and workers use
these functions. Errors carry the docs 05 1.2 ``code`` and the offending field.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import ClassVar, Final, Literal, TypeAlias

from backend.core.clock import now_local, today_local
from backend.core.filter_expr import FilterError, FilterExpr, parse_filter
from backend.core.guardrails import WriteOrigin
from backend.core.knap_runner import KnapDiagnostic, KnapRunner, check_rendered
from backend.core.note_file import (
    LIST_FIELD_TYPES,
    UNCERTAIN,
    PatchValue,
    decode_note,
    fill_required,
    is_empty_value,
    parse_note,
    patch_frontmatter,
)
from backend.core.paths import is_safe_name, resolve_vault_path
from backend.core.profile_model import (
    EntityDef,
    FieldDef,
    LocalizedText,
    ProfileSnapshot,
    QuickAction,
)
from backend.core.profile_registry import ProfileRegistry
from backend.core.profile_rules import (
    CLIP_VARIABLES,
    FIELD_TOKEN_PATTERN,
    TEMPLATES_DIR,
    TOKEN_PATTERN,
    field_types,
)
from backend.core.vault_indexer import Indexer
from backend.core.vault_writer import (
    NameConflictError,
    NoteExistsError,
    SequenceScope,
    VaultWriter,
    WriteBatch,
)
from backend.plugin_api import JsonValue

__all__ = [
    "ORIGIN_DETAIL",
    "UNCERTAIN",
    "EntityForm",
    "FormKind",
    "FormNotFoundError",
    "FormRef",
    "InvalidNameError",
    "LinkOption",
    "LinkOptions",
    "NamePatternMismatchError",
    "NameTokenMissingError",
    "NoteCreationError",
    "NoteCreator",
    "ParamInvalidError",
    "RenderPreview",
    "RenderRequest",
    "RenderResult",
    "UnknownLinkTargetError",
    "form_field_keys",
    "name_token_keys",
]

ORIGIN_DETAIL: Final = "api:templates.render"
DATETIME_FORMAT: Final = "%Y-%m-%dT%H:%M:%S"
TODAY_DEFAULT: Final = "$today"
NOW_DEFAULT: Final = "$now"
MD_SUFFIX: Final = ".md"
SEPARATOR: Final = "/"
WIKILINK_OPEN: Final = "[["
WIKILINK_CLOSE: Final = "]]"
SEQ_TOKEN: Final = "seq"
SEQ_GROUP: Final = r"(?P<seq>[0-9]+)"
ANY_VALUE_PATTERN: Final = ".+"
LABEL_FORMAT: Final = "label"
DATE_TOKEN_FORMATS: Final[Mapping[str, str]] = {
    "YYYY-MM-DD": "%Y-%m-%d",
    "YYMMDD": "%y%m%d",
    "YYYYMMDD": "%Y%m%d",
}
SEQ_WIDTH_PATTERN: Final = re.compile(r"0([1-6])d")
MAX_NAME_FOR_PATTERN: Final = 255
"""``id_pattern`` is applied only to basenames up to this length (01 2.3)."""
DEFAULT_OPTIONS_LIMIT: Final = 50
NOTE_QUERY_MAX_ROWS: Final = 200_000
"""Rows per page of ``NoteLookup.notes``; larger results are read page by page."""
ROW_OFFSET_PARAM: Final = "row_offset"
LINK_FIELD_TYPES: Final = frozenset({"link", "link_list"})
STATUS_KEY: Final = "status"
TARGET_FIELD: Final = "target"
NAME_FIELD: Final = "name"
FORM_OWNER: Final = "human"
PLUGIN_OWNER: Final = "plugin"

FormKind: TypeAlias = Literal["entity", "action"]
FormAction: TypeAlias = Literal["create", "patch"]

EMPTY_BY_TYPE: Final[Mapping[str, JsonValue]] = {
    "text": "",
    "enum": "",
    "path": "",
    "date": "",
    "datetime": "",
    "link": "",
    "number": None,
    "bool": None,
    "link_list": [],
    "list": [],
}
"""The template variable of an empty field (01 3.1)."""


# --- errors -------------------------------------------------------------------------


class NoteCreationError(Exception):
    """A form request the server refuses; ``code`` is the docs 05 1.2 code."""

    code: ClassVar[str] = "param_invalid"

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field

    @property
    def details(self) -> dict[str, object] | None:
        return {"field": self.field} if self.field is not None else None


class FormNotFoundError(NoteCreationError):
    code = "form_not_found"


class ParamInvalidError(NoteCreationError):
    code = "param_invalid"


class UnknownLinkTargetError(NoteCreationError):
    code = "unknown_link_target"


class NameTokenMissingError(NoteCreationError):
    code = "name_token_missing"


class InvalidNameError(NoteCreationError):
    code = "invalid_name"


class NamePatternMismatchError(NoteCreationError):
    code = "name_pattern_mismatch"


# --- requests and results -------------------------------------------------------------


@dataclass(frozen=True)
class FormRef:
    """``entity`` forms are named by type, ``action`` forms by quick action id."""

    kind: FormKind
    id: str


@dataclass(frozen=True)
class RenderRequest:
    """``RenderRequest`` of docs 05 3.4; link values are names without brackets."""

    form: FormRef
    values: Mapping[str, JsonValue] = field(default_factory=dict)
    name: str | None = None
    target: str | None = None


@dataclass(frozen=True)
class RenderPreview:
    """What ``render`` would write (05 3.4 ``RenderPreview``); nothing is written."""

    name: str
    path: str
    text: str
    filled_keys: tuple[str, ...]
    auto_filled: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class RenderResult:
    """05 3.4 ``RenderResult``: the created or patched note."""

    op: FormAction
    path: str
    name: str
    sha256: str | None
    filled_keys: tuple[str, ...]
    auto_filled: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class LinkOption:
    name: str
    path: str
    title: str | None
    type: str | None
    status: str | None


@dataclass(frozen=True)
class LinkOptions:
    """Choices of one link field, ``default_query``'s pick and its ties (01 3.3)."""

    options: tuple[LinkOption, ...]
    preferred: tuple[str, ...]
    default: str | None


# --- forms (01 3.2) -------------------------------------------------------------------


@dataclass(frozen=True)
class EntityForm:
    """One form of the active profile: an entity or a quick action."""

    ref: FormRef
    action: FormAction
    entity_type: str
    entity: EntityDef
    profile: ProfileSnapshot
    title: LocalizedText
    field_keys: tuple[str, ...]
    target_filter: str | None = None

    @property
    def fields(self) -> list[FieldDef]:
        return [self.field(key) for key in self.field_keys]

    def field(self, key: str) -> FieldDef:
        declared = self.entity.field(key)
        if declared is None:
            raise ParamInvalidError(f"{key!r} is not declared", field=key)
        return declared

    @property
    def name_input(self) -> bool:
        """A create form whose entity has no ``filename_template`` asks for a name."""
        return self.action == "create" and self.entity.filename_template is None


def form_field_keys(entity: EntityDef) -> tuple[str, ...]:
    """The input fields of an entity form: ``owner: human``, ``in_form: true``."""
    return tuple(
        item.key for item in entity.fields if item.owner == FORM_OWNER and item.in_form
    )


def name_token_keys(entity: EntityDef) -> frozenset[str]:
    """Fields used as tokens of the file name or of the folder (01 4)."""
    keys = {
        token.partition(":")[0]
        for token in TOKEN_PATTERN.findall(entity.filename_template or "")
    }
    for segment in entity.folder.split(SEPARATOR)[1:]:
        keys.update(TOKEN_PATTERN.findall(segment))
    keys.discard(SEQ_TOKEN)
    return frozenset(keys)


def _entity_form(profile: ProfileSnapshot, ref: FormRef) -> EntityForm:
    entity = profile.entities.get(ref.id)
    if entity is None or not entity.quick_capture:
        raise FormNotFoundError(f"no entity form {ref.id!r}")
    return EntityForm(
        ref=ref,
        action="create",
        entity_type=ref.id,
        entity=entity,
        profile=profile,
        title=entity.label,
        field_keys=form_field_keys(entity),
    )


def _action_form(profile: ProfileSnapshot, ref: FormRef) -> EntityForm:
    action = _quick_action(profile, ref.id)
    entity = profile.entities.get(action.entity)
    if entity is None:
        raise FormNotFoundError(f"quick action {ref.id!r} names no entity")
    return EntityForm(
        ref=ref,
        action=action.action,
        entity_type=action.entity,
        entity=entity,
        profile=profile,
        title=action.title,
        field_keys=action.fields,
        target_filter=action.target_filter,
    )


def _quick_action(profile: ProfileSnapshot, action_id: str) -> QuickAction:
    for action in profile.quick_actions:
        if action.id == action_id:
            return action
    raise FormNotFoundError(f"no quick action {action_id!r}")


def resolve_form(profile: ProfileSnapshot, ref: FormRef) -> EntityForm:
    if ref.kind == "entity":
        return _entity_form(profile, ref)
    return _action_form(profile, ref)


# --- small value helpers --------------------------------------------------------------


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _fold(text: str) -> str:
    return _nfc(_nfc(text).casefold())


def _link_text(name: str) -> str:
    return f"{WIKILINK_OPEN}{name}{WIKILINK_CLOSE}"


def _strip_link(text: str) -> str:
    stripped = _nfc(text).strip()
    if stripped.startswith(WIKILINK_OPEN) and stripped.endswith(WIKILINK_CLOSE):
        stripped = stripped[len(WIKILINK_OPEN) : -len(WIKILINK_CLOSE)].strip()
    return stripped.split("|", 1)[0].strip()


def _note_name(path: str) -> str:
    basename = path.rpartition(SEPARATOR)[2]
    return basename[: -len(MD_SUFFIX)] if basename.endswith(MD_SUFFIX) else basename


def _today() -> str:
    return today_local().isoformat()


def _now() -> str:
    return now_local().strftime(DATETIME_FORMAT)


def _diagnostic_text(item: KnapDiagnostic) -> str:
    return f"{item.line}:{item.column} {item.code}: {item.message}"


def _is_date(text: str) -> bool:
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def _is_datetime(text: str) -> bool:
    try:
        return datetime.strptime(text, DATETIME_FORMAT).strftime(DATETIME_FORMAT) == (
            text
        )
    except ValueError:
        return False


# --- the index as a note lookup -------------------------------------------------------


@dataclass(frozen=True)
class NoteRecord:
    """One indexed note with its properties read back from the ``props`` view."""

    path: str
    name: str
    title: str | None
    type: str | None
    values: Mapping[str, JsonValue]


def _cell_value(prop_type: str, text: str | None, num: float | None) -> JsonValue:
    if text is None and num is None:
        return None
    if prop_type == "number":
        return num
    if prop_type == "bool":
        return text == "true"
    return text


class NoteLookup:
    """Read-only queries over the documented index views (02 9.2)."""

    def __init__(self, indexer: Indexer) -> None:
        self._indexer = indexer

    def notes(self, types: Sequence[str] | None) -> list[NoteRecord]:
        """Notes of ``types`` (all notes for ``None``) with their typed values.

        Every row is read: a result past ``NOTE_QUERY_MAX_ROWS`` is read in pages
        of that size (the order is total, so pages neither overlap nor skip).
        """
        params: dict[str, object] = {}
        where = ""
        if types is not None:
            if not types:
                return []
            names = [f":t{number}" for number in range(len(types))]
            params = {f"t{number}": name for number, name in enumerate(types)}
            where = f" WHERE n.type IN ({', '.join(names)})"
        sql = (
            "SELECT n.path, n.name, n.title, n.type, p.key, p.type, p.text, p.num,"
            " p.idx FROM notes n LEFT JOIN props p ON p.note_id = n.note_id"
            f"{where} ORDER BY n.path, p.key, p.idx"
            f" LIMIT -1 OFFSET :{ROW_OFFSET_PARAM}"
        )
        rows: list[tuple[object, ...]] = []
        while True:
            result = self._indexer.run_preset_sql(
                sql,
                {**params, ROW_OFFSET_PARAM: len(rows)},
                max_rows=NOTE_QUERY_MAX_ROWS,
            )
            rows.extend(result.rows)
            if not result.truncated:
                return list(_records(rows))

    def types_of(self, paths: Sequence[str]) -> dict[str, str | None]:
        """The ``type`` of each path that is an indexed note (others are absent)."""
        if not paths:
            return {}
        params = {f"p{number}": path for number, path in enumerate(paths)}
        marks = ", ".join(f":{name}" for name in params)
        result = self._indexer.run_preset_sql(
            f"SELECT path, type FROM notes WHERE path IN ({marks})", params
        )
        return {str(path): _opt_str(note_type) for path, note_type in result.rows}

    def paths_named(self, name: str) -> list[str]:
        return self._indexer.find_by_name(name)


def _records(rows: Sequence[tuple[object, ...]]) -> Iterator[NoteRecord]:
    current: tuple[str, str, str | None, str | None] | None = None
    values: dict[str, JsonValue] = {}
    for row in rows:
        path, name, title, note_type, key, prop_type, text, num, idx = row
        head = (str(path), str(name), _opt_str(title), _opt_str(note_type))
        if head != current:
            if current is not None:
                yield NoteRecord(*current, values)
            current, values = head, {}
        if isinstance(key, str) and isinstance(prop_type, str):
            cell = _cell_value(prop_type, _opt_str(text), _opt_float(num))
            _put_value(values, key, cell, idx)
    if current is not None:
        yield NoteRecord(*current, values)


def _put_value(
    values: dict[str, JsonValue], key: str, cell: JsonValue, idx: object
) -> None:
    if idx is None:
        values[key] = cell
        return
    items = values.setdefault(key, [])
    if isinstance(items, list) and cell is not None:
        items.append(cell)


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _opt_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


# --- value conversion (03 2.2 step 1, 01 3.1) -----------------------------------------


class ValueConverter:
    """Submitted JSON to the declared type of one field; links become note names."""

    def __init__(self, entity: EntityDef, lookup: NoteLookup) -> None:
        self._entity = entity
        self._lookup = lookup

    def convert(self, declared: FieldDef, raw: object) -> JsonValue:
        if is_empty_value(raw):
            return EMPTY_BY_TYPE[declared.type]
        kind = declared.type
        if kind in LIST_FIELD_TYPES:
            return self._convert_list(declared, raw)
        if kind == "number":
            return self._number(declared, raw)
        if kind == "bool":
            if not isinstance(raw, bool):
                raise ParamInvalidError("expected a boolean", field=declared.key)
            return raw
        text = self._text(declared, raw)
        if kind == "link":
            return self.link_name(declared, text)
        self._check_text(declared, text)
        return text

    def _convert_list(self, declared: FieldDef, raw: object) -> JsonValue:
        if not isinstance(raw, list):
            raise ParamInvalidError("expected a list", field=declared.key)
        items = [self._text(declared, item) for item in raw if not is_empty_value(item)]
        if declared.type == "link_list":
            return [self.link_name(declared, item) for item in items]
        return list(items)

    @staticmethod
    def _number(declared: FieldDef, raw: object) -> JsonValue:
        valid = isinstance(raw, int | float) and not isinstance(raw, bool)
        if not valid or not math.isfinite(float(raw)):  # type: ignore[arg-type]
            raise ParamInvalidError("expected a finite number", field=declared.key)
        return raw  # type: ignore[return-value]

    @staticmethod
    def _text(declared: FieldDef, raw: object) -> str:
        if not isinstance(raw, str):
            raise ParamInvalidError("expected a string", field=declared.key)
        return _nfc(raw)

    def _check_text(self, declared: FieldDef, text: str) -> None:
        kind = declared.type
        if kind == "enum" and text not in self._entity.allowed_values(declared.key):
            raise ParamInvalidError(f"{text!r} is not allowed", field=declared.key)
        if kind == "date" and not _is_date(text):
            raise ParamInvalidError("expected YYYY-MM-DD", field=declared.key)
        if kind == "datetime" and not _is_datetime(text):
            raise ParamInvalidError("expected YYYY-MM-DDTHH:MM:SS", field=declared.key)

    def link_name(self, declared: FieldDef, text: str) -> str:
        """The name of the indexed note ``text`` names, of a ``link_to`` type."""
        wanted = _strip_link(text)
        paths = self._lookup.paths_named(wanted) if wanted else []
        allowed = declared.link_to
        if paths and allowed != "any":
            wanted_types = set(allowed or ())
            typed = self._lookup.types_of(paths)
            paths = [path for path in paths if typed.get(path) in wanted_types]
        if not paths:
            raise UnknownLinkTargetError(
                f"{wanted!r} is not a note this field can link", field=declared.key
            )
        return _note_name(paths[0])


def default_value(declared: FieldDef) -> JsonValue:
    """``default`` with ``$today`` and ``$now`` resolved; ``None`` when absent."""
    value = declared.default
    if value == TODAY_DEFAULT:
        return _today()
    if value == NOW_DEFAULT:
        return _now()
    return value


# --- filters over indexed notes (01 3.3) ----------------------------------------------


def _target_entity(profile: ProfileSnapshot, declared: FieldDef) -> EntityDef | None:
    link_to = declared.link_to
    if isinstance(link_to, tuple) and len(link_to) == 1:
        return profile.entities.get(link_to[0])
    return None


def _parse(text: str, entity: EntityDef | None) -> FilterExpr:
    try:
        return parse_filter(text, field_types(entity) if entity else None)
    except FilterError as error:
        raise ParamInvalidError(f"filter {text!r}: {error}") from error


def _matching(
    records: Sequence[NoteRecord],
    expression: str | None,
    entity: EntityDef | None,
    variables: Mapping[str, JsonValue],
) -> list[NoteRecord]:
    if expression is None:
        return list(records)
    expr = _parse(expression, entity)
    return [
        record
        for record in records
        if expr.matches(record.values, variables, note_name=record.name)
    ]


# --- file names (01 4) ----------------------------------------------------------------


@dataclass(frozen=True)
class _Literal:
    text: str


@dataclass(frozen=True)
class _Value:
    text: str
    in_scope: bool


@dataclass(frozen=True)
class _Seq:
    width: int


_NamePart: TypeAlias = _Literal | _Value | _Seq


@dataclass(frozen=True)
class NamePlan:
    """Folder and name of a new note; ``scope`` is set when the name has ``{seq}``."""

    folder: str
    parts: tuple[_NamePart, ...]
    scope: SequenceScope | None

    def name(self, seq: int | None) -> str:
        pieces: list[str] = []
        for part in self.parts:
            if isinstance(part, _Seq):
                pieces.append(f"{seq or 0:0{part.width}d}")
            else:
                pieces.append(part.text)
        return "".join(pieces)

    def path(self, name: str) -> str:
        return f"{self.folder}{SEPARATOR}{name}{MD_SUFFIX}"


def _token_value(entity: EntityDef, key: str, fmt: str, value: JsonValue) -> str:
    """The text of one ``{field}`` or ``{field:format}`` token (01 4 table)."""
    if is_empty_value(value) or not isinstance(value, str):
        raise NameTokenMissingError(f"{key!r} is empty", field=key)
    if fmt == LABEL_FORMAT:
        return _file_label(entity.field(key), value)
    if fmt in DATE_TOKEN_FORMATS:
        return date.fromisoformat(value).strftime(DATE_TOKEN_FORMATS[fmt])
    return value


def _file_label(declared: FieldDef | None, value: str) -> str:
    for item in declared.values or () if declared is not None else ():
        if not isinstance(item, str) and item.value == value:
            return item.file_label or value
    return value


def _name_parts(
    entity: EntityDef, values: Mapping[str, JsonValue]
) -> tuple[_NamePart, ...]:
    template = entity.filename_template or ""
    scope = set(entity.sequence.scope) if entity.sequence is not None else set()
    parts: list[_NamePart] = []
    position = 0
    for match in TOKEN_PATTERN.finditer(template):
        if match.start() > position:
            parts.append(_Literal(template[position : match.start()]))
        key, _, fmt = match.group(1).partition(":")
        if key == SEQ_TOKEN:
            width = SEQ_WIDTH_PATTERN.fullmatch(fmt)
            parts.append(_Seq(int(width.group(1)) if width else 1))
        else:
            text = _token_value(entity, key, fmt, values.get(key))
            parts.append(_Value(text, key in scope))
        position = match.end()
    if position < len(template):
        parts.append(_Literal(template[position:]))
    return tuple(parts)


def _scope(parts: Sequence[_NamePart]) -> SequenceScope | None:
    if not any(isinstance(part, _Seq) for part in parts):
        return None
    pieces: list[str] = []
    for part in parts:
        if isinstance(part, _Seq):
            pieces.append(SEQ_GROUP)
        elif isinstance(part, _Value) and not part.in_scope:
            pieces.append(ANY_VALUE_PATTERN)
        else:
            pieces.append(re.escape(part.text))
    return SequenceScope("".join(pieces))


def _folder(
    entity: EntityDef, profile: ProfileSnapshot, values: Mapping[str, JsonValue]
) -> str:
    segments = entity.folder.split(SEPARATOR)
    role = FIELD_TOKEN_PATTERN.fullmatch(segments[0])
    if role is not None and role.group(1) in profile.folders:
        segments[0] = profile.folders[role.group(1)]
    resolved: list[str] = []
    for index, segment in enumerate(segments):
        if index > 0:
            segment = TOKEN_PATTERN.sub(
                lambda m: _token_value(entity, m.group(1), "", values.get(m.group(1))),
                segment,
            )
        resolved.extend(segment.split(SEPARATOR))
    for segment in resolved:
        if not is_safe_name(segment):
            raise InvalidNameError(f"folder segment {segment!r} is not allowed")
    return SEPARATOR.join(resolved)


def _check_name(entity: EntityDef, name: str) -> None:
    if not is_safe_name(name) or not is_safe_name(name + MD_SUFFIX):
        raise InvalidNameError(
            f"{name!r} is not an allowed note name", field=NAME_FIELD
        )
    pattern = entity.id_pattern
    if pattern is None or len(name) > MAX_NAME_FOR_PATTERN:
        return
    if re.fullmatch(pattern, name) is None:
        raise NamePatternMismatchError(
            f"{name!r} does not match {pattern!r}", field=NAME_FIELD
        )


def name_plan(
    entity: EntityDef,
    profile: ProfileSnapshot,
    values: Mapping[str, JsonValue],
    requested_name: str | None,
) -> NamePlan:
    """Folder and name rule of one note (01 4); raises the form codes."""
    folder = _folder(entity, profile, values)
    if entity.filename_template is None:
        name = _nfc(requested_name or "").strip()
        if not name:
            raise InvalidNameError("a note name is required", field=NAME_FIELD)
        return NamePlan(folder, (_Literal(name),), None)
    if requested_name:
        raise ParamInvalidError("this entity names its notes itself", field=NAME_FIELD)
    parts = _name_parts(entity, values)
    return NamePlan(folder, parts, _scope(parts))


# --- prepared notes -------------------------------------------------------------------


@dataclass(frozen=True)
class PreparedNote:
    """Steps 1-2 of 03 2.2: typed values, the name rule and the template."""

    form: EntityForm
    values: Mapping[str, JsonValue]
    auto_filled: tuple[str, ...]
    plan: NamePlan
    template: Path
    is_import: bool


@dataclass(frozen=True)
class RenderedNote:
    path: str
    name: str
    text: str
    filled_keys: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class PatchPlan:
    form: EntityForm
    path: str
    text: str
    changes: Mapping[str, PatchValue]
    filled_keys: tuple[str, ...]

    @property
    def name(self) -> str:
        return _note_name(self.path)


# --- the creator ----------------------------------------------------------------------


class NoteCreator:
    """Forms, link options, previews and single-note writes of the active profile."""

    def __init__(
        self,
        *,
        registry: ProfileRegistry,
        knap: KnapRunner,
        indexer: Indexer,
        writer: VaultWriter,
    ) -> None:
        self._registry = registry
        self._knap = knap
        self._lookup = NoteLookup(indexer)
        self._writer = writer

    # --- forms ------------------------------------------------------------------

    def form(self, ref: FormRef) -> EntityForm:
        """The form of the active profile; ``NoActiveProfileError`` without one."""
        return resolve_form(self._registry.active(), ref)

    def link_options(
        self,
        ref: FormRef,
        field_key: str,
        values: Mapping[str, JsonValue],
        *,
        q: str | None = None,
        limit: int = DEFAULT_OPTIONS_LIMIT,
    ) -> LinkOptions:
        """``options_filter`` choices and the ``default_query`` pick (05 3.4)."""
        form = self.form(ref)
        declared = form.field(field_key)
        if declared.type not in LINK_FIELD_TYPES or field_key not in form.field_keys:
            raise ParamInvalidError("not a link field of this form", field=field_key)
        variables = self._lenient_values(form, values)
        records = self._link_candidates(form.profile, declared, variables)
        picks = self._default_matches(form.profile, declared, variables)
        default = picks[0].name if len(picks) == 1 else None
        preferred = tuple(r.name for r in picks) if len(picks) > 1 else ()
        return LinkOptions(
            options=_ordered_options(records, preferred, q, limit),
            preferred=preferred,
            default=default,
        )

    def _lenient_values(
        self, form: EntityForm, values: Mapping[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """Form values for ``$name`` while the form is edited; bad ones are empty."""
        converter = ValueConverter(form.entity, self._lookup)
        typed: dict[str, JsonValue] = {}
        for key, raw in values.items():
            declared = form.entity.field(key)
            if declared is None:
                continue
            try:
                typed[key] = converter.convert(declared, raw)
            except NoteCreationError:
                typed[key] = EMPTY_BY_TYPE[declared.type]
        return typed

    def _link_candidates(
        self,
        profile: ProfileSnapshot,
        declared: FieldDef,
        variables: Mapping[str, JsonValue],
    ) -> list[NoteRecord]:
        link_to = declared.link_to
        types = None if link_to == "any" else list(link_to or ())
        records = self._lookup.notes(types)
        target = _target_entity(profile, declared)
        return _matching(records, declared.options_filter, target, variables)

    def _default_matches(
        self,
        profile: ProfileSnapshot,
        declared: FieldDef,
        variables: Mapping[str, JsonValue],
    ) -> list[NoteRecord]:
        query = declared.default_query
        if query is None:
            return []
        records = self._lookup.notes([query.entity])
        entity = profile.entities.get(query.entity)
        return _matching(records, query.where, entity, variables)

    # --- create: steps 1-2 --------------------------------------------------------

    def prepare(self, request: RenderRequest) -> PreparedNote:
        """Typed values, defaults and the name rule of a ``create`` form."""
        form = self.form(request.form)
        if form.action != "create":
            raise ParamInvalidError("this form patches a note", field=TARGET_FIELD)
        values, auto_filled = self._create_values(form, request.values)
        plan = name_plan(form.entity, form.profile, values, request.name)
        literature = form.profile.literature
        return PreparedNote(
            form=form,
            values=values,
            auto_filled=auto_filled,
            plan=plan,
            template=self._template_path(form),
            is_import=literature is not None
            and literature.import_entity == form.entity_type,
        )

    def _create_values(
        self, form: EntityForm, submitted: Mapping[str, JsonValue]
    ) -> tuple[dict[str, JsonValue], tuple[str, ...]]:
        converted = self._form_values(form, submitted)
        values: dict[str, JsonValue] = {}
        auto_filled: list[str] = []
        for declared in form.entity.fields:
            if declared.owner == PLUGIN_OWNER:
                continue
            value = converted.get(declared.key, EMPTY_BY_TYPE[declared.type])
            if is_empty_value(value) and declared.default is not None:
                value = default_value(declared)
                if declared.owner == FORM_OWNER:
                    auto_filled.append(declared.key)
            values[declared.key] = value
        auto_filled += self._apply_default_queries(form, values)
        return values, tuple(auto_filled)

    def _form_values(
        self, form: EntityForm, submitted: Mapping[str, JsonValue]
    ) -> dict[str, JsonValue]:
        """03 2.2 step 1: only the form's own fields; others are ``param_invalid``."""
        converter = ValueConverter(form.entity, self._lookup)
        converted: dict[str, JsonValue] = {}
        for raw_key, raw in submitted.items():
            key = _nfc(raw_key)
            declared = form.entity.field(key)
            if declared is None or key not in form.field_keys:
                raise ParamInvalidError(
                    f"{key!r} is not a field of this form", field=key
                )
            converted[key] = converter.convert(declared, raw)
        return converted

    def _apply_default_queries(
        self, form: EntityForm, values: dict[str, JsonValue]
    ) -> list[str]:
        filled: list[str] = []
        for declared in form.entity.fields:
            if declared.default_query is None or declared.owner == PLUGIN_OWNER:
                continue
            if not is_empty_value(values.get(declared.key)):
                continue
            matches = self._default_matches(form.profile, declared, values)
            if len(matches) == 1:
                name = matches[0].name
                values[declared.key] = [name] if declared.type == "link_list" else name
                filled.append(declared.key)
        return filled

    def _template_path(self, form: EntityForm) -> Path:
        for report in self._registry.reports():
            if report.id == form.profile.id:
                return Path(report.dir) / TEMPLATES_DIR / form.entity.template
        raise FormNotFoundError(f"profile {form.profile.id!r} is not discovered")

    # --- create: step 4 -----------------------------------------------------------

    def render_note(self, prepared: PreparedNote, seq: int | None) -> RenderedNote:
        """Render, check and fill one note; writes nothing (03 2.2 step 4)."""
        form = prepared.form
        name = prepared.plan.name(seq)
        _check_name(form.entity, name)
        variables = self._variables(prepared, name, seq)
        rendered = self._knap.render(prepared.template, variables)
        expected = {key: variables[key] for key in prepared.values if key in variables}
        check_rendered(
            rendered.output,
            note_type=form.entity_type,
            expected=expected,
            allowed_keys=[item.key for item in form.entity.fields],
        )
        text, filled = self._fill_required(form, rendered.output)
        return RenderedNote(
            path=prepared.plan.path(name),
            name=name,
            text=text,
            filled_keys=filled,
            warnings=tuple(_diagnostic_text(item) for item in rendered.warnings),
        )

    def _variables(
        self, prepared: PreparedNote, name: str, seq: int | None
    ) -> dict[str, JsonValue]:
        variables: dict[str, JsonValue] = dict(prepared.values)
        id_field = prepared.form.entity.id_field
        if id_field is not None:
            variables[id_field] = name
        variables.update({"note_name": name, "seq": seq, "today": _today()})
        variables["now"] = _now()
        if prepared.is_import:
            variables.update(dict.fromkeys(CLIP_VARIABLES, ""))
        return variables

    def _fill_required(
        self, form: EntityForm, text: str
    ) -> tuple[str, tuple[str, ...]]:
        """``fill_required`` with the keys ``required_keys`` gives for ``text``."""
        types = field_types(form.entity)
        values = dict(parse_note(text, types=types).values())
        required = self._registry.required_keys(form.entity_type, values)
        lists = [key for key, kind in types.items() if kind in LIST_FIELD_TYPES]
        return fill_required(text, required, list_keys=lists)

    # --- create: steps 3 and 5 ----------------------------------------------------

    def preview_note(self, prepared: PreparedNote) -> RenderPreview:
        """The note ``create_note`` would write now; the number may change later."""
        scope = prepared.plan.scope
        seq = self._writer.peek_sequence(scope) if scope is not None else None
        rendered = self.render_note(prepared, seq)
        return RenderPreview(
            name=rendered.name,
            path=rendered.path,
            text=rendered.text,
            filled_keys=rendered.filled_keys,
            auto_filled=prepared.auto_filled,
            warnings=rendered.warnings,
        )

    def create_note(self, batch: WriteBatch, prepared: PreparedNote) -> RenderResult:
        """Exclusive creation in ``batch``; a taken name is ``name_conflict``."""
        rendered: list[RenderedNote] = []

        def render(seq: int | None) -> tuple[str, str]:
            note = self.render_note(prepared, seq)
            rendered.append(note)
            return note.path, note.text

        scope = prepared.plan.scope
        try:
            if scope is None:
                write = batch.create(*render(None))
            else:
                write = batch.create_with_sequence(scope, render)
        except NoteExistsError as error:
            raise NameConflictError(_note_name(error.path), error.path) from error
        note = rendered[-1]
        return RenderResult(
            op="create",
            path=write.path,
            name=note.name,
            sha256=write.after_sha256,
            filled_keys=write.filled_keys,
            auto_filled=prepared.auto_filled,
            warnings=note.warnings,
        )

    # --- patch quick actions (03 2.2, 01 3.2 item 3) ----------------------------------

    def plan_patch(self, request: RenderRequest) -> PatchPlan:
        form = self.form(request.form)
        if form.action != "patch":
            raise ParamInvalidError("this form creates a note", field=TARGET_FIELD)
        path, text = self._read_target(form, request.target)
        types = field_types(form.entity)
        current = dict(parse_note(text, types=types).values())
        self._check_target_filter(form, path, current, request.values)
        converted = self._form_values(form, request.values)
        changes: dict[str, PatchValue] = {
            key: _patch_value(form.field(key), value)
            for key, value in converted.items()
        }
        after = {**current, **converted}
        required = self._registry.required_keys(form.entity_type, after)
        filled = tuple(
            key
            for key in required
            if key in form.field_keys and is_empty_value(after.get(key))
        )
        for key in filled:
            changes[key] = (
                [UNCERTAIN] if form.field(key).type in LIST_FIELD_TYPES else UNCERTAIN
            )
        return PatchPlan(form, path, text, changes, filled)

    def preview_patch(self, plan: PatchPlan) -> RenderPreview:
        types = field_types(plan.form.entity)
        patched = patch_frontmatter(plan.text, plan.changes, types=types)
        return RenderPreview(
            name=plan.name,
            path=plan.path,
            text=patched,
            filled_keys=plan.filled_keys,
            auto_filled=(),
            warnings=(),
        )

    def apply_patch(
        self, batch: WriteBatch, plan: PatchPlan, *, if_match: str | None
    ) -> RenderResult:
        write = batch.patch_frontmatter(plan.path, plan.changes, if_match=if_match)
        return RenderResult(
            op="patch",
            path=write.path,
            name=plan.name,
            sha256=write.after_sha256,
            filled_keys=plan.filled_keys,
            auto_filled=(),
            warnings=(),
        )

    def _read_target(self, form: EntityForm, target: str | None) -> tuple[str, str]:
        path = self._target_path(target)
        resolved = resolve_vault_path(path, purpose="read", config=self._writer.paths)
        try:
            text = decode_note(resolved.abs_path.read_bytes())
        except (OSError, ValueError) as error:
            raise ParamInvalidError(
                "the target cannot be read", field=TARGET_FIELD
            ) from (error)
        if parse_note(text).note_type != form.entity_type:
            raise ParamInvalidError(
                f"the target is not a {form.entity_type!r} note", field=TARGET_FIELD
            )
        return resolved.rel, text

    def _target_path(self, target: str | None) -> str:
        wanted = _nfc(target or "").strip()
        if not wanted:
            raise ParamInvalidError("a target note is required", field=TARGET_FIELD)
        if wanted.endswith(MD_SUFFIX) and SEPARATOR in wanted:
            paths = [p for p in self._lookup.paths_named(_note_name(wanted))]
            paths = [p for p in paths if _fold(p) == _fold(wanted)]
        else:
            paths = self._lookup.paths_named(_strip_link(wanted))
        if len(paths) != 1:
            raise ParamInvalidError("the target note is not found", field=TARGET_FIELD)
        return paths[0]

    def _check_target_filter(
        self,
        form: EntityForm,
        path: str,
        current: Mapping[str, JsonValue],
        submitted: Mapping[str, JsonValue],
    ) -> None:
        if form.target_filter is None:
            return
        expr = _parse(form.target_filter, form.entity)
        variables = self._lenient_values(form, submitted)
        if not expr.matches(current, variables, note_name=_note_name(path)):
            raise ParamInvalidError(
                "the target does not match the form", field=TARGET_FIELD
            )

    # --- the two requests of 05 3.4 -----------------------------------------------

    def preview(self, request: RenderRequest) -> RenderPreview:
        """``POST /api/templates/preview``: steps 1-4, nothing is written."""
        if self.form(request.form).action == "patch":
            return self.preview_patch(self.plan_patch(request))
        return self.preview_note(self.prepare(request))

    def render(
        self,
        request: RenderRequest,
        *,
        if_match: str | None = None,
        origin_detail: str = ORIGIN_DETAIL,
    ) -> RenderResult:
        """``POST /api/templates/render``: one ``human_edit`` batch, one note."""
        form = self.form(request.form)
        if form.action == "patch":
            plan = self.plan_patch(request)
            action = f"patch {form.entity_type} {plan.name}"
            with self._writer.batch(WriteOrigin.HUMAN_EDIT, origin_detail, action) as b:
                return self.apply_patch(b, plan, if_match=if_match)
        prepared = self.prepare(request)
        action = f"create {form.entity_type}"
        with self._writer.batch(WriteOrigin.HUMAN_EDIT, origin_detail, action) as b:
            return self.create_note(b, prepared)


def _patch_value(declared: FieldDef, value: JsonValue) -> PatchValue:
    """A typed form value as the line patcher writes it (links in brackets)."""
    if declared.type == "link":
        return _link_text(value) if isinstance(value, str) and value else ""
    if declared.type == "link_list" and isinstance(value, list):
        return [_link_text(str(item)) for item in value]
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, dict):
        raise ParamInvalidError("nested values are not allowed", field=declared.key)
    return value


def _ordered_options(
    records: Sequence[NoteRecord],
    preferred: Sequence[str],
    q: str | None,
    limit: int,
) -> tuple[LinkOption, ...]:
    """Options matching ``q`` by name, ``preferred`` first, then by name."""
    needle = _fold(q or "").strip()
    first = {_fold(name) for name in preferred}
    kept = [r for r in records if not needle or needle in _fold(r.name)]
    kept.sort(key=lambda r: (_fold(r.name) not in first, _fold(r.name), r.path))
    return tuple(
        LinkOption(
            name=r.name,
            path=r.path,
            title=r.title,
            type=r.type,
            status=_status(r.values.get(STATUS_KEY)),
        )
        for r in kept[:limit]
    )


def _status(value: JsonValue) -> str | None:
    return value if isinstance(value, str) and not is_empty_value(value) else None
