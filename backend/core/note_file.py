"""The note file model (docs 02 chapter 2, the hashing rules of chapter 4, and 10.2).

A note is read as bytes, decoded as strict UTF-8 and split into five parts that
join back to the exact input. The frontmatter is composed into a YAML node tree
with the safe C loader; values are read from the scalar source text by the rules
of 02 2.2, never by PyYAML's YAML 1.1 guesses. Existing notes are changed only
through ``patch_frontmatter``, which replaces the lines of the keys it changes
and leaves every other byte alone (D-08).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Final, Literal, TypeAlias

import yaml

# --- names shared with other modules ------------------------------------------------

UNCERTAIN: Final = "⟦?⟧"
GENERATED_BY_KEY: Final = "generated_by"
BODY_SHA256_KEY: Final = "body_sha256"
STAMP_KEYS: Final = (GENERATED_BY_KEY, BODY_SHA256_KEY)

FmState = Literal["ok", "none", "error"]
FmError = Literal[
    "encoding",
    "unterminated_fence",
    "yaml_syntax",
    "not_block_mapping",
    "duplicate_key",
    "alias_or_tag",
]
PatchErrorCode = Literal[
    "encoding",
    "unterminated_fence",
    "yaml_syntax",
    "not_block_mapping",
    "duplicate_key",
    "alias_or_tag",
    "target_multiline",
    "target_nested",
    "comment_between_key_and_value",
    "invalid_key",
    "invalid_value",
    "verification_failed",
]
PropertyIssue = Literal[
    "type_mismatch", "uncertain", "unquoted_wikilink", "nested", "multiline"
]

Scalar: TypeAlias = str | int | float | bool | None
PropertyValue: TypeAlias = Scalar | list[Scalar]

SCALAR_FIELD_TYPES: Final = frozenset(
    {"text", "enum", "path", "date", "datetime", "number", "bool", "link"}
)
LIST_FIELD_TYPES: Final = frozenset({"link_list", "list"})
FIELD_TYPES: Final = SCALAR_FIELD_TYPES | LIST_FIELD_TYPES
UNSUPPORTED_TYPE: Final = "unsupported"
TEXT_TYPE: Final = "text"
LIST_TYPE: Final = "list"
LINK_LIST_TYPE: Final = "link_list"
STRING_FIELD_TYPES: Final = frozenset(
    {"text", "enum", "path", "date", "datetime", "link"}
)

# --- lexical constants ----------------------------------------------------------------

BOM: Final = "﻿"
FENCE: Final = "---"
LF: Final = "\n"
CRLF: Final = "\r\n"
NFC: Final = "NFC"
MAX_KEY_LENGTH: Final = 100
MAX_INTEGER_DIGITS: Final = len(str(int(sys.float_info.max)))
"""Digits of the largest integer a float holds (309); longer ones are text."""
SHA256_HEX_LENGTH: Final = 64
LIST_ITEM_PREFIX: Final = "  - "
EMPTY_FLOW_LIST: Final = "[]"
MERGE_KEY: Final = "<<"
BLOCK_SCALAR_STYLES: Final = frozenset({"|", ">"})
QUOTED_STYLES: Final = frozenset({"'", '"'})
NULL_WORDS: Final = frozenset({"", "~", "null", "Null", "NULL"})
BOOL_WORDS: Final = {"true": True, "false": False}
KEY_INDICATOR_CHARS: Final = frozenset(":#,[]{}&*!|>'\"%@`")
KEY_FORBIDDEN_PREFIXES: Final = ("-", "?")

# YAML (libyaml) breaks lines on these; fences use only CR, LF and CRLF.
YAML_BREAK_CHARS: Final = "\n\r\x85  "

_OPEN_FENCE = re.compile(r"---[ \t]*(?:\r\n|\n|\r)")
_FENCE_LINE = re.compile(r"---[ \t]*(?:\r\n|\n|\r|\Z)")
_FENCE_BREAK = re.compile(r"\r\n|\n|\r")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_INTEGER = re.compile(r"[+-]?[0-9]+")
_ZERO_PADDED_INTEGER = re.compile(r"[+-]?0[0-9]+")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DATETIME = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?"
)
_WIKILINK = re.compile(r"\[\[[^\[\]\r\n]+\]\]")
_FORBIDDEN_VALUE_CHARS = re.compile("[\r\n\x85  \x7f-\x84\x86-\x9f\ud800-\udfff﻿￾￿]")
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
LINE_END_BLANKS: Final = " \t"
"""Blanks ``normalize_body`` drops at the end of each line (a linear rstrip, not a
backtracking regex)."""

_YAML_LOADER: Final = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


# --- errors ---------------------------------------------------------------------------


class NoteEncodingError(Exception):
    """The note bytes are not strict UTF-8 (``fm_error`` ``encoding``)."""

    code: Final = "encoding"

    def __init__(self, reason: str) -> None:
        super().__init__(f"encoding: {reason}")


class FrontmatterPatchError(Exception):
    """``patch_frontmatter`` refused the change (docs 02 2.3)."""

    def __init__(self, code: PatchErrorCode, key: str | None = None) -> None:
        super().__init__(code if key is None else f"{code}: {key!r}")
        self.code: PatchErrorCode = code
        self.key = key


# --- 2.1 split ------------------------------------------------------------------------


@dataclass(frozen=True)
class NoteParts:
    bom: str  # "" or "﻿"
    open_fence: str  # "---" + trailing blanks + newline; "" without frontmatter
    yaml_text: str | None  # text between the fences; None without frontmatter
    close_fence: str  # "---" + trailing blanks + newline (none at end of file)
    body: str  # everything else


def decode_note(data: bytes) -> str:
    """Strict UTF-8; a BOM stays in the text as U+FEFF."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise NoteEncodingError(str(error)) from None


def split_note(text: str) -> NoteParts:
    bom = BOM if text.startswith(BOM) else ""
    rest = text[len(bom) :]
    opening = _OPEN_FENCE.match(rest)
    if opening is None:
        return NoteParts(bom, "", None, "", rest)
    closing = _find_close_fence(rest, opening.end())
    if closing is None:
        return NoteParts(bom, "", None, "", rest)
    return NoteParts(
        bom=bom,
        open_fence=rest[: opening.end()],
        yaml_text=rest[opening.end() : closing.start()],
        close_fence=closing.group(0),
        body=rest[closing.end() :],
    )


def join_note(parts: NoteParts) -> str:
    return (
        parts.bom
        + parts.open_fence
        + (parts.yaml_text or "")
        + parts.close_fence
        + parts.body
    )


def _find_close_fence(text: str, position: int) -> re.Match[str] | None:
    while position < len(text):
        fence = _FENCE_LINE.match(text, position)
        if fence is not None:
            return fence
        line_break = _FENCE_BREAK.search(text, position)
        if line_break is None:
            return None
        position = line_break.end()
    return None


# --- 2.1 safe loading -----------------------------------------------------------------


@dataclass(frozen=True)
class _Scalar:
    text: str  # the scalar with quotes and escapes resolved
    quoted: bool  # quoted or block style: the YAML author wrote a string
    multiline: bool


@dataclass(frozen=True)
class _Entry:
    """One top-level key with positions inside ``yaml_text``."""

    key: str  # NFC
    line_start: int
    colon_end: int
    value_start: int
    value_end: int
    line_end: int
    kind: Literal["scalar", "list", "nested"]
    scalar: _Scalar | None
    items: tuple[_Scalar, ...]
    flow: bool
    multiline: bool
    wikilink_like: bool
    raw: str


def _nfc(text: str) -> str:
    return unicodedata.normalize(NFC, text)


def _is_plain(node: yaml.ScalarNode) -> bool:
    return node.style in (None, "")


def _scalar_of(node: yaml.ScalarNode, source: str) -> _Scalar:
    span = source[node.start_mark.index : node.end_mark.index]
    block = node.style in BLOCK_SCALAR_STYLES
    multiline = block or any(char in YAML_BREAK_CHARS for char in span.rstrip())
    return _Scalar(text=node.value, quoted=not _is_plain(node), multiline=multiline)


def _node_end(node: yaml.Node) -> int:
    """End index of a node; block collections end at their last child."""
    if isinstance(node, yaml.SequenceNode | yaml.MappingNode):
        if not node.flow_style and node.value:
            last = node.value[-1]
            return _node_end(last[1] if isinstance(last, tuple) else last)
    return node.end_mark.index


def _line_start(text: str, position: int) -> int:
    while position > 0 and text[position - 1] not in YAML_BREAK_CHARS:
        position -= 1
    return position


def _line_end(text: str, start: int, end: int) -> int:
    """Index after the line break that ends the line holding ``end``."""
    if end > start and text[end - 1] in YAML_BREAK_CHARS:
        return end
    position = end
    while position < len(text) and text[position] not in YAML_BREAK_CHARS:
        position += 1
    if text.startswith(CRLF, position):
        return position + len(CRLF)
    return min(position + 1, len(text))


def _make_entry(
    key_node: yaml.ScalarNode, value_node: yaml.Node, source: str
) -> _Entry:
    colon_end = source.index(":", key_node.end_mark.index) + 1
    value_start = value_node.start_mark.index
    value_end = _node_end(value_node)
    is_empty_plain = (
        isinstance(value_node, yaml.ScalarNode)
        and _is_plain(value_node)
        and value_node.value == ""
    )
    if is_empty_plain or value_end < colon_end:
        value_start = value_end = colon_end
    line_start = _line_start(source, key_node.start_mark.index)
    raw = source[value_start:value_end].rstrip(YAML_BREAK_CHARS)
    kind: Literal["scalar", "list", "nested"]
    scalar: _Scalar | None = None
    items: tuple[_Scalar, ...] = ()
    flow = False
    if isinstance(value_node, yaml.ScalarNode):
        kind = "scalar"
        scalar = _scalar_of(value_node, source)
        multiline = scalar.multiline
    else:
        flow = bool(value_node.flow_style)
        multiline = flow and any(char in YAML_BREAK_CHARS for char in raw)
        nested_items = isinstance(value_node, yaml.MappingNode) or any(
            not isinstance(item, yaml.ScalarNode) for item in value_node.value
        )
        if nested_items:
            kind = "nested"
        else:
            kind = "list"
            items = tuple(_scalar_of(item, source) for item in value_node.value)
            multiline = multiline or any(item.multiline for item in items)
    return _Entry(
        key=_nfc(key_node.value),
        line_start=line_start,
        colon_end=colon_end,
        value_start=value_start,
        value_end=value_end,
        line_end=_line_end(source, line_start, max(value_end, colon_end)),
        kind=kind,
        scalar=scalar,
        items=items,
        flow=flow,
        multiline=multiline,
        wikilink_like=kind == "nested" and _looks_like_wikilinks(value_node, source),
        raw=raw,
    )


def _looks_like_wikilinks(node: yaml.Node, source: str) -> bool:
    """``[[X]]`` written without quotes, alone or as block-list items."""

    def is_link(child: yaml.Node) -> bool:
        span = source[child.start_mark.index : child.end_mark.index]
        return _WIKILINK.fullmatch(span.strip()) is not None

    if isinstance(node, yaml.SequenceNode) and node.flow_style:
        return is_link(node)
    if isinstance(node, yaml.SequenceNode):
        return all(
            isinstance(item, yaml.ScalarNode) or is_link(item) for item in node.value
        )
    return False


def _has_anchor_or_tag(source: str) -> bool:
    for event in yaml.parse(source, Loader=_YAML_LOADER):
        if isinstance(event, yaml.AliasEvent):
            return True
        if getattr(event, "anchor", None) is not None:
            return True
        if getattr(event, "tag", None) is not None:
            return True
    return False


def _has_merge_key(node: yaml.Node) -> bool:
    if isinstance(node, yaml.MappingNode):
        for key_node, value_node in node.value:
            if (
                isinstance(key_node, yaml.ScalarNode)
                and _is_plain(key_node)
                and key_node.value == MERGE_KEY
            ):
                return True
            if _has_merge_key(key_node) or _has_merge_key(value_node):
                return True
    if isinstance(node, yaml.SequenceNode):
        return any(_has_merge_key(item) for item in node.value)
    return False


def _load_entries(source: str) -> tuple[tuple[_Entry, ...], FmError | None]:
    try:
        if _has_anchor_or_tag(source):
            return (), "alias_or_tag"
        root = yaml.compose(source, Loader=_YAML_LOADER)
    except (yaml.YAMLError, RecursionError):
        return (), "yaml_syntax"
    if root is None:
        return (), None
    if (
        not isinstance(root, yaml.MappingNode)
        or root.flow_style
        or root.start_mark.column != 0
        or any(not isinstance(key, yaml.ScalarNode) for key, _ in root.value)
    ):
        return (), "not_block_mapping"
    if _has_merge_key(root):
        return (), "alias_or_tag"
    entries = tuple(_make_entry(key, value, source) for key, value in root.value)
    keys = [entry.key for entry in entries]
    if len(set(keys)) != len(keys):
        return (), "duplicate_key"
    return entries, None


# --- 2.2 reading values -----------------------------------------------------------


@dataclass(frozen=True)
class NoteProperty:
    """One frontmatter property in the shape of the note API (docs 02 2.2)."""

    key: str
    type: str
    value: PropertyValue
    raw: str
    declared: bool
    issue: PropertyIssue | None

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "type": self.type,
            "value": self.value,
            "raw": self.raw,
            "declared": self.declared,
            "issue": self.issue,
        }


class _NotThisType:
    """Marks a scalar that does not read as the requested type."""


_NOT_THIS_TYPE: Final = _NotThisType()


def _fits_float(value: int) -> bool:
    """Whether an integer has a float value (indexes and tables keep numbers as
    floats); a larger one is read as text."""
    try:
        float(value)
    except OverflowError:
        return False
    return True


def _read_integer(text: str) -> int | _NotThisType:
    if len(text.lstrip("+-")) > MAX_INTEGER_DIGITS:
        return _NOT_THIS_TYPE
    value = int(text)
    return value if _fits_float(value) else _NOT_THIS_TYPE


def _read_number(text: str) -> int | float | _NotThisType:
    if _NUMBER.fullmatch(text) is None:
        return _NOT_THIS_TYPE
    if _INTEGER.fullmatch(text) is not None:
        return _read_integer(text)
    number = float(text)
    return number if math.isfinite(number) else _NOT_THIS_TYPE


def _read_date(text: str) -> str | _NotThisType:
    if _DATE.fullmatch(text) is None:
        return _NOT_THIS_TYPE
    try:
        date.fromisoformat(text)
    except ValueError:
        return _NOT_THIS_TYPE
    return text


def _read_datetime(text: str) -> str | _NotThisType:
    match = _DATETIME.fullmatch(text)
    if match is None:
        return _NOT_THIS_TYPE
    day, hour, minute, second = match.groups()
    normalized = f"{day}T{hour}:{minute}:{second or '00'}"
    try:
        datetime.fromisoformat(normalized)
    except ValueError:
        return _NOT_THIS_TYPE
    return normalized


def _read_as(field_type: str, text: str) -> Scalar | _NotThisType:
    if field_type == "number":
        return _read_number(text)
    if field_type == "bool":
        return BOOL_WORDS.get(text.lower(), _NOT_THIS_TYPE)
    if field_type == "date":
        return _read_date(text)
    if field_type == "datetime":
        return _read_datetime(text)
    if field_type == "link":
        return _nfc(text) if _WIKILINK.fullmatch(text) else _NOT_THIS_TYPE
    if field_type in STRING_FIELD_TYPES:
        return _nfc(text)
    return _NOT_THIS_TYPE


def _infer_scalar(scalar: _Scalar) -> tuple[str, Scalar]:
    text = scalar.text
    if not scalar.quoted:
        if _ZERO_PADDED_INTEGER.fullmatch(text) is None:
            number = _read_number(text)
            if not isinstance(number, _NotThisType):
                return "number", number
        if text.lower() in BOOL_WORDS:
            return "bool", BOOL_WORDS[text.lower()]
    if not isinstance(_read_date(text), _NotThisType):
        return "date", text
    if scalar.quoted and _WIKILINK.fullmatch(text) is not None:
        return "link", _nfc(text)
    return TEXT_TYPE, _nfc(text)


def _empty_scalar_value(scalar: _Scalar) -> Scalar | _NotThisType:
    if not scalar.quoted and scalar.text in NULL_WORDS:
        return None
    if scalar.text == "":
        return ""
    return _NOT_THIS_TYPE


def _read_scalar(
    scalar: _Scalar, declared: str | None
) -> tuple[str, Scalar, PropertyIssue | None]:
    empty = _empty_scalar_value(scalar)
    if not isinstance(empty, _NotThisType):
        return declared or TEXT_TYPE, empty, None
    if _nfc(scalar.text) == UNCERTAIN:
        return declared or TEXT_TYPE, UNCERTAIN, "uncertain"
    if declared is None:
        inferred, value = _infer_scalar(scalar)
        return inferred, value, None
    value = (
        _NOT_THIS_TYPE
        if declared in LIST_FIELD_TYPES
        else _read_as(declared, scalar.text)
    )
    if isinstance(value, _NotThisType):
        return TEXT_TYPE, _nfc(scalar.text), "type_mismatch"
    return declared, value, None


def _read_item(scalar: _Scalar) -> Scalar:
    empty = _empty_scalar_value(scalar)
    if not isinstance(empty, _NotThisType):
        return empty
    return _nfc(scalar.text)


def _read_list(
    items: tuple[_Scalar, ...], declared: str | None
) -> tuple[str, PropertyValue, PropertyIssue | None]:
    values = [_read_item(item) for item in items]
    if is_empty_value(values):
        issue: PropertyIssue | None = "uncertain" if UNCERTAIN in values else None
        return declared or LIST_TYPE, values, issue
    all_links = all(
        isinstance(value, str) and _WIKILINK.fullmatch(value) for value in values
    )
    quoted_links = all_links and all(item.quoted for item in items)
    if declared is None:
        return (LINK_LIST_TYPE if quoted_links else LIST_TYPE), values, None
    if declared == LIST_TYPE or (declared == LINK_LIST_TYPE and all_links):
        return declared, values, None
    return (LINK_LIST_TYPE if quoted_links else LIST_TYPE), values, "type_mismatch"


def _read_entry(entry: _Entry, declared: str | None) -> NoteProperty:
    issue: PropertyIssue | None
    value: PropertyValue
    if entry.kind == "nested":
        issue = "unquoted_wikilink" if entry.wikilink_like else "nested"
        return NoteProperty(
            entry.key, UNSUPPORTED_TYPE, None, entry.raw, declared is not None, issue
        )
    if entry.scalar is not None:
        field_type, value, issue = _read_scalar(entry.scalar, declared)
    else:
        field_type, value, issue = _read_list(entry.items, declared)
    if entry.multiline:
        issue = "multiline"
    return NoteProperty(
        entry.key, field_type, value, entry.raw, declared is not None, issue
    )


def _declared_types(types: Mapping[str, str] | None) -> dict[str, str]:
    if not types:
        return {}
    unknown = sorted(set(types.values()) - FIELD_TYPES)
    if unknown:
        raise ValueError(f"unknown field types: {unknown}")
    return {_nfc(key): field_type for key, field_type in types.items()}


def is_empty_value(value: object) -> bool:
    """Empty per 01 3.1: null, ``""``, ``[]`` and the marker (also as list items)."""
    if value is None:
        return True
    if isinstance(value, str):
        return value in ("", UNCERTAIN)
    if isinstance(value, list):
        return all(
            not isinstance(item, list) and is_empty_value(item) for item in value
        )
    return False


@dataclass(frozen=True)
class ParsedNote:
    parts: NoteParts
    fm_state: FmState
    fm_error: FmError | None
    properties: tuple[NoteProperty, ...]
    _entries: tuple[_Entry, ...] = field(default=(), repr=False, compare=False)

    @property
    def body(self) -> str:
        return self.parts.body

    @property
    def body_offset(self) -> int:
        """Index of the body in the text (BOM included)."""
        parts = self.parts
        return (
            len(parts.bom)
            + len(parts.open_fence)
            + len(parts.yaml_text or "")
            + len(parts.close_fence)
        )

    @property
    def note_type(self) -> str | None:
        prop = self.get("type")
        if prop is None or not isinstance(prop.value, str):
            return None
        return None if is_empty_value(prop.value) else prop.value

    def get(self, key: str) -> NoteProperty | None:
        wanted = _nfc(key)
        return next((prop for prop in self.properties if prop.key == wanted), None)

    def values(self) -> dict[str, PropertyValue]:
        return {prop.key: prop.value for prop in self.properties}

    def with_types(self, types: Mapping[str, str] | None) -> ParsedNote:
        """The same note read with another set of declared field types."""
        declared = _declared_types(types)
        properties = tuple(
            _read_entry(entry, declared.get(entry.key)) for entry in self._entries
        )
        return replace(self, properties=properties)


def parse_note(text: str, *, types: Mapping[str, str] | None = None) -> ParsedNote:
    """Split ``text`` and read its frontmatter; ``types`` maps keys to 01 3.1 types."""
    parts = split_note(text)
    if parts.yaml_text is None:
        unterminated = _FENCE_LINE.match(parts.body) is not None
        if unterminated:
            return ParsedNote(parts, "error", "unterminated_fence", ())
        return ParsedNote(parts, "none", None, ())
    entries, error = _load_entries(parts.yaml_text)
    if error is not None:
        return ParsedNote(parts, "error", error, ())
    return ParsedNote(parts, "ok", None, (), entries).with_types(types)


# --- 2.3 line patcher ---------------------------------------------------------------


class _Delete:
    _instance: _Delete | None = None

    def __new__(cls) -> _Delete:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "DELETE"


DELETE: Final = _Delete()
PatchScalar: TypeAlias = str | int | float | bool
PatchValue: TypeAlias = PatchScalar | None | list[PatchScalar] | _Delete

_Canonical: TypeAlias = tuple[object, ...]


def format_number(value: int | float) -> str:
    """Integers as is; floats as ``repr`` with ``.`` in the mantissa and a signed
    exponent (``1.0e-10``) so YAML 1.1 readers see a number too."""
    if isinstance(value, int):
        return str(value)
    text = repr(value)
    if "e" not in text:
        return text
    mantissa, exponent = text.split("e")
    if "." not in mantissa:
        mantissa += ".0"
    if exponent[0] not in "+-":
        exponent = "+" + exponent
    return f"{mantissa}e{exponent}"


def _format_scalar(value: PatchScalar) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return format_number(value)
    return json.dumps(value, ensure_ascii=False)


def _format_tail(value: PatchScalar | None | list[PatchScalar], newline: str) -> str:
    """Everything after ``key:`` for a value written on its own lines."""
    if value is None:
        return newline
    if isinstance(value, list):
        if not value:
            return f" {EMPTY_FLOW_LIST}{newline}"
        items = "".join(
            f"{LIST_ITEM_PREFIX}{_format_scalar(item)}{newline}" for item in value
        )
        return newline + items
    return f" {_format_scalar(value)}{newline}"


def _written_scalar(value: PatchScalar) -> _Scalar:
    """The scalar a reader sees after ``_format_scalar(value)`` is written."""
    if isinstance(value, str):
        return _Scalar(value, quoted=True, multiline=False)
    return _Scalar(_format_scalar(value), quoted=False, multiline=False)


def _canonical_value(value: PropertyValue) -> _Canonical:
    if value is None:
        return ("null",)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int | float):
        return ("number", float(value))
    if isinstance(value, list):
        return ("list", tuple(_canonical_item(item) for item in value))
    return ("str", value)


def _canonical_item(item: Scalar) -> _Canonical:
    return ("null",) if item is None else ("str", str(item))


def _canonical_property(prop: NoteProperty | None) -> _Canonical | None:
    if prop is None or prop.type == UNSUPPORTED_TYPE:
        return None
    return _canonical_value(prop.value)


def _canonical_request(value: PatchValue, declared: str | None) -> _Canonical:
    if value is None or isinstance(value, _Delete):
        return ("null",)
    if isinstance(value, list):
        items = [_read_item(_written_scalar(item)) for item in value]
        return ("list", tuple(_canonical_item(item) for item in items))
    _, read_value, _ = _read_scalar(_written_scalar(value), declared)
    return _canonical_value(read_value)


def _check_new_key(key: str) -> None:
    invalid = (
        not key
        or len(key) > MAX_KEY_LENGTH
        or key.startswith(KEY_FORBIDDEN_PREFIXES)
        or any(
            char.isspace()
            or char in KEY_INDICATOR_CHARS
            or unicodedata.category(char) == "Cc"
            for char in key
        )
    )
    if invalid:
        raise FrontmatterPatchError("invalid_key", key)


def _check_scalar(key: str, value: object) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, float) and not math.isfinite(value):
        raise FrontmatterPatchError("invalid_value", key)
    if isinstance(value, int) and not _fits_float(value):
        raise FrontmatterPatchError("invalid_value", key)
    if isinstance(value, int | float):
        return
    if not isinstance(value, str) or _FORBIDDEN_VALUE_CHARS.search(value):
        raise FrontmatterPatchError("invalid_value", key)


def _matches_declared(value: PatchScalar, declared: str) -> bool:
    if declared == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if declared == "bool":
        return isinstance(value, bool)
    return declared in STRING_FIELD_TYPES and isinstance(value, str)


def _check_value(key: str, value: object, declared: str | None) -> None:
    if value is None:
        return
    if isinstance(value, list):
        if declared is not None and declared not in LIST_FIELD_TYPES:
            raise FrontmatterPatchError("invalid_value", key)
        for item in value:
            _check_scalar(key, item)
            if declared is not None and not isinstance(item, str):
                raise FrontmatterPatchError("invalid_value", key)
        return
    _check_scalar(key, value)
    if isinstance(value, str) and _nfc(value) == UNCERTAIN:
        return
    if declared is not None and not _matches_declared(value, declared):  # type: ignore[arg-type]
        raise FrontmatterPatchError("invalid_value", key)


def _check_target(entry: _Entry, source: str) -> None:
    if entry.multiline:
        raise FrontmatterPatchError("target_multiline", entry.key)
    if entry.kind == "nested" and not (entry.wikilink_like and entry.flow):
        raise FrontmatterPatchError("target_nested", entry.key)
    if "#" in source[entry.colon_end : entry.value_start]:
        raise FrontmatterPatchError("comment_between_key_and_value", entry.key)


def _break_before(text: str, end: int) -> str:
    """The CR/LF/CRLF that ends ``text[:end]``, or LF."""
    if text.endswith(CRLF, 0, end):
        return CRLF
    if end > 0 and text[end - 1] in "\r\n":
        return text[end - 1]
    return LF


def _last_break(text: str, default: str) -> str:
    breaks = _FENCE_BREAK.findall(text)
    return breaks[-1] if breaks else default


def _replacement(
    source: str, entry: _Entry, value: PatchScalar | None | list[PatchScalar]
) -> tuple[int, int, str]:
    scalar_in_place = entry.kind != "list" and not isinstance(value, list)
    if scalar_in_place:
        text = "" if value is None else " " + _format_scalar(value)
        return entry.colon_end, entry.value_end, text
    prefix = source[entry.line_start : entry.colon_end]
    newline = _break_before(source, entry.line_end)
    return entry.line_start, entry.line_end, prefix + _format_tail(value, newline)


def _new_block(
    parts: NoteParts,
    additions: list[tuple[str, PatchScalar | None | list[PatchScalar]]],
) -> str:
    breaks = _FENCE_BREAK.findall(parts.body)
    newline = CRLF if breaks and all(item == CRLF for item in breaks) else LF
    lines = "".join(
        key + ":" + _format_tail(value, newline) for key, value in additions
    )
    return parts.bom + FENCE + newline + lines + FENCE + newline + parts.body


def _apply_to_yaml(
    parts: NoteParts,
    edits: list[tuple[int, int, str]],
    additions: list[tuple[str, PatchScalar | None | list[PatchScalar]]],
) -> str:
    source = parts.yaml_text or ""
    for start, end, text in sorted(edits, reverse=True):
        source = source[:start] + text + source[end:]
    if additions:
        newline = _last_break(parts.yaml_text or "", _last_break(parts.open_fence, LF))
        source += "".join(
            key + ":" + _format_tail(value, newline) for key, value in additions
        )
    return join_note(replace(parts, yaml_text=source))


def _verify(
    before: ParsedNote,
    after_text: str,
    touched: Mapping[str, PatchValue],
    declared: Mapping[str, str],
) -> None:
    after = parse_note(after_text, types=declared)
    if after.fm_state != "ok":
        raise FrontmatterPatchError("verification_failed")
    old, new = before.parts, after.parts
    same_envelope = new.bom == old.bom and new.body == old.body
    if before.fm_state == "ok":
        same_envelope = (
            same_envelope
            and new.open_fence == old.open_fence
            and new.close_fence == old.close_fence
        )
    if not same_envelope:
        raise FrontmatterPatchError("verification_failed")
    old_keys = [prop.key for prop in before.properties]
    expected = [key for key in old_keys if not isinstance(touched.get(key), _Delete)]
    expected += [
        key
        for key, value in touched.items()
        if key not in old_keys and not isinstance(value, _Delete)
    ]
    if [prop.key for prop in after.properties] != expected:
        raise FrontmatterPatchError("verification_failed")
    for prop in before.properties:
        if prop.key in touched:
            continue
        kept = after.get(prop.key)
        if kept is None or kept.raw != prop.raw:
            raise FrontmatterPatchError("verification_failed", prop.key)
    for key, value in touched.items():
        if isinstance(value, _Delete):
            continue
        wanted = _canonical_request(value, declared.get(key))
        if _canonical_property(after.get(key)) != wanted:
            raise FrontmatterPatchError("verification_failed", key)


def _normalized_changes(changes: Mapping[str, PatchValue]) -> dict[str, PatchValue]:
    normalized: dict[str, PatchValue] = {}
    for key, value in changes.items():
        nfc_key = _nfc(key)
        if nfc_key in normalized:
            raise FrontmatterPatchError("invalid_key", key)
        normalized[nfc_key] = value
    return normalized


def patch_frontmatter(
    text: str, changes: Mapping[str, PatchValue], *, types: Mapping[str, str]
) -> str:
    """Change only the lines of the keys in ``changes`` (docs 02 2.3).

    ``DELETE`` removes a key. A key whose value already reads the same is left
    alone; when nothing changes the input is returned unchanged.
    """
    if not changes:
        return text
    declared = _declared_types(types)
    note = parse_note(text, types=declared)
    if note.fm_error is not None:
        raise FrontmatterPatchError(note.fm_error)
    source = note.parts.yaml_text or ""
    entries = {entry.key: entry for entry in note._entries}
    edits: list[tuple[int, int, str]] = []
    additions: list[tuple[str, PatchScalar | None | list[PatchScalar]]] = []
    touched: dict[str, PatchValue] = {}
    for key, value in _normalized_changes(changes).items():
        entry = entries.get(key)
        if isinstance(value, _Delete):
            if entry is not None:
                _check_target(entry, source)
                edits.append((entry.line_start, entry.line_end, ""))
                touched[key] = value
            continue
        if entry is None:
            _check_new_key(key)
        _check_value(key, value, declared.get(key))
        if entry is None:
            additions.append((key, value))
            touched[key] = value
            continue
        current = _canonical_property(note.get(key))
        if current == _canonical_request(value, declared.get(key)):
            continue
        _check_target(entry, source)
        edits.append(_replacement(source, entry, value))
        touched[key] = value
    if not touched:
        return text
    if note.fm_state == "none":
        patched = _new_block(note.parts, additions)
    else:
        patched = _apply_to_yaml(note.parts, edits, additions)
    _verify(note, patched, touched, declared)
    return patched


# --- 4 body normalisation and the stamp -----------------------------------------------


def normalize_body(body: str) -> str:
    """CR/CRLF -> LF, NFC, no trailing blanks, no leading or trailing blank lines,
    one final LF when not empty (docs 02 chapter 4)."""
    text = body.replace(CRLF, LF).replace("\r", LF)
    lines = _nfc(text).split(LF)
    text = LF.join(line.rstrip(LINE_END_BLANKS) for line in lines)
    text = text.strip(LF)
    return text + LF if text else ""


def body_sha256(body: str) -> str:
    """Lowercase hex SHA-256 of the normalised body: the ``body_sha256`` stamp."""
    return hashlib.sha256(normalize_body(body).encode("utf-8")).hexdigest()


def is_body_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256_HEX.fullmatch(value) is not None


# --- 10.2 required fields -----------------------------------------------------------


def fill_required(
    text: str, required: Sequence[str], *, list_keys: Collection[str] = ()
) -> tuple[str, tuple[str, ...]]:
    """Write ``"⟦?⟧"`` into every empty required key (a one-item list for list keys).

    Returns the text and every required key that is empty or holds the marker, so
    a second call returns the same text and the same keys (docs 02 10.2).
    """
    note = parse_note(text)
    if note.fm_error is not None:
        raise FrontmatterPatchError(note.fm_error)
    list_set = {_nfc(key) for key in list_keys}
    changes: dict[str, PatchValue] = {}
    filled: list[str] = []
    for key in dict.fromkeys(_nfc(key) for key in required):
        prop = note.get(key)
        if prop is not None and (
            prop.type == UNSUPPORTED_TYPE or not is_empty_value(prop.value)
        ):
            continue
        filled.append(key)
        if prop is not None and prop.issue == "uncertain":
            continue
        changes[key] = [UNCERTAIN] if key in list_set else UNCERTAIN
    if not changes:
        return text, tuple(filled)
    return patch_frontmatter(text, changes, types={}), tuple(filled)
