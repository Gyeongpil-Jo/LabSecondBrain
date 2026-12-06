"""The vault indexer (docs 02 chapter 9, D-02, D-12).

``Indexer`` keeps ``<STATE_PATH>/index.sqlite`` in step with the vault: notes,
typed flat properties, links and a trigram full-text index. The index is a cache
(D-02): every row can be rebuilt from the vault files.

- The baseline is reconciliation: a full reconcile at start (state ``building``
  until it ends) and every 60 seconds. File-system events are only hints of
  paths to look at again; a hinted path is read once its ``(size, mtime_ns)``
  has been stable for 0.5 seconds (9.5).
- The app's own writes reach the index at once through ``apply_own_write()``.
- The three views ``notes``, ``props`` and ``links`` are the query contract;
  SQL presets run on a read-only connection that can only read those views
  (9.2, 01 chapter 6).

The module also holds the Obsidian-flavoured Markdown parsers the indexer uses
for links (wikilinks, embeds) and the ones the shared vectors check (07 5.3).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import threading
import unicodedata
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final, Literal, Protocol
from urllib.parse import quote

from watchdog.events import EventsLostEvent, FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver
from watchdog.observers.polling import PollingObserver

from backend.core import clock
from backend.core.index_schema import (
    INDEX_DDL,
    META_PROFILE_FINGERPRINT,
    META_SCHEMA_VERSION,
    META_VAULT_ID,
    PROP_TYPES,
    SCHEMA_VERSION,
    VIEW_NAMES,
    VIEW_SOURCES,
)
from backend.core.note_file import (
    GENERATED_BY_KEY,
    UNCERTAIN,
    UNSUPPORTED_TYPE,
    NoteEncodingError,
    NoteProperty,
    PropertyValue,
    decode_note,
    is_empty_value,
    parse_note,
)
from backend.core.profile_loader import EntityDef, ProfileSnapshot

logger = logging.getLogger(__name__)

WatchMode = Literal["auto", "poll"]
IndexState = Literal["building", "ready"]
ChangeKind = Literal["created", "modified", "removed"]
SearchMode = Literal["all", "any"]
NameKind = Literal["note", "file", "any"]

INDEX_FILE: Final = "index.sqlite"
INDEX_FILE_SUFFIXES: Final = ("", "-wal", "-shm", "-journal")
TEMPLATES_ROLE: Final = "templates"
MARKDOWN_EXT: Final = "md"
CANVAS_EXT: Final = "canvas"
HASHED_EXTS: Final = frozenset({MARKDOWN_EXT, CANVAS_EXT})
MARKDOWN_SUFFIX: Final = ".md"
SEPARATOR: Final = "/"
NFC: Final = "NFC"
MTIME_TIMESPEC: Final = "seconds"
NS_PER_SECOND: Final = 1_000_000_000
META_MTIME_FORMAT: Final = "mtime_format"
MTIME_FORMAT_VERSION: Final = "iso8601_offset"
"""``idx_files.mtime`` is local ISO 8601 with its UTC offset (05 1.1); an index
whose meta lacks this value holds offset-less times and is rebuilt."""

# 9.5: refresh, watching and exclusions. (검토 필요) values are the defaults.
DEBOUNCE_S: Final = 0.5
RECONCILE_INTERVAL_S: Final = 60.0
POLL_TIMEOUT_S: Final = 2.0
TICK_INTERVAL_S: Final = 0.25
ANALYZE_THRESHOLD: Final = 200
WRITE_CHUNK: Final = 200
EXCLUDED_NAME_PATTERNS: Final = (
    "~$*",
    "*.tmp",
    "*.sb-*",
    "*.crdownload",
    "*.part",
    "*~",
)

# 9.2 and 01 chapter 6: the SQL preset limits.
PRESET_MAX_ROWS: Final = 5000
PRESET_TIME_LIMIT_S: Final = 2.0
PRESET_MAX_SQL_CHARS: Final = 4000
PROGRESS_STEPS: Final = 1000

# 9.4: full-text search.
SEARCH_LIMIT: Final = 20
SEARCH_MAX_TERMS: Final = 12
SEARCH_MAX_TERM_CHARS: Final = 64
TRIGRAM_MIN_CHARS: Final = 3
BM25_WEIGHTS: Final = (10.0, 5.0, 2.0, 1.0)
BODY_COLUMN: Final = 3
SNIPPET_TOKENS: Final = 12
LIKE_SNIPPET_CHARS: Final = 80
HIGHLIGHT_START: Final = ""
HIGHLIGHT_END: Final = ""
ELLIPSIS: Final = "…"
FTS_COLUMNS: Final = ("name", "title", "props", "body")
LIKE_ESCAPE: Final = "\\"

# 9.6: read helper limits (05 3.2 owns the API limits).
TREE_LIMIT: Final = 20000
SUGGEST_LIMIT: Final = 20
LINKS_LIMIT: Final = 500
TREE_KINDS: Final = frozenset({"md", "canvas", "attachment"})
DEFAULT_TREE_KINDS: Final = ("md", "canvas")

SQLITE_RECURSIVE: Final = getattr(sqlite3, "SQLITE_RECURSIVE", 33)
RAW_PROPERTIES_CHUNK: Final = 500
"""Paths per ``IN (...)`` query of ``raw_properties_of`` (SQLite variable limit)."""
ITEM_SAVEPOINT: Final = "index_item"
"""One file's rows inside a chunk: a file that fails is rolled back alone."""
PRESET_MAX_VALUE_BYTES: Final = 1_000_000
"""SQLITE_LIMIT_LENGTH of a preset connection: no string or blob may be larger."""


# --- errors -----------------------------------------------------------------------


class IndexNotReadyError(Exception):
    """The index is still ``building`` (05: 503 ``index_not_ready``)."""

    code: Final = "index_not_ready"


class PresetQueryError(Exception):
    """A SQL preset broke the statement rules or failed to run (01 chapter 6)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class QueryTimeoutError(PresetQueryError):
    """A SQL preset ran past its time limit (05: 504 ``query_timeout``)."""

    def __init__(self, message: str = "query ran past its time limit") -> None:
        super().__init__("query_timeout", message)


# --- OFM parsing (07 5.3) --------------------------------------------------------

_FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.S | re.M)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_NOT_NEWLINE = re.compile(r"[^\n]")
_WIKILINK = re.compile(
    r"(!)?\[\[([^\[\]|#\n]*?)(?:#([^\[\]|\n]*?))?(?:\\?\|([^\[\]\n]*?))?\]\]"
)
_CALLOUT = re.compile(r"^>\s*\[!([^\]\n]+)\]([+-])?(?:[ \t]+(.*?))?[ \t]*$")
_TAG = re.compile(r"(?<![^\s])#([\w/-]+)")
_BLOCK_ID = re.compile(r"(?:^|\s)\^([A-Za-z0-9-]+)$")
_EMBED_SIZE = re.compile(r"(\d+)(?:x(\d+))?")
_HEADING_ONE = re.compile(r"^#[ \t]+([^\n]*)$", re.M)
HEADING_END_BLANKS: Final = " \t\r"
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_QUERY_TERM = re.compile(r'"([^"]*)"|(\S+)')
_PRESET_START = re.compile(r"(?:select|with)\b", re.I)

CALLOUT_ALIASES: Final = {
    "summary": "abstract",
    "tldr": "abstract",
    "hint": "tip",
    "important": "tip",
    "check": "success",
    "done": "success",
    "help": "question",
    "faq": "question",
    "caution": "warning",
    "attention": "warning",
    "fail": "failure",
    "missing": "failure",
    "error": "danger",
    "cite": "quote",
}
CALLOUT_TYPES: Final = frozenset(
    {
        "note",
        "abstract",
        "info",
        "todo",
        "tip",
        "success",
        "question",
        "warning",
        "failure",
        "danger",
        "bug",
        "example",
        "quote",
    }
)
DEFAULT_CALLOUT: Final = "note"


@dataclass(frozen=True)
class WikiLink:
    """One ``[[…]]`` or ``![[…]]``; ``offset`` is its start in the input text."""

    embed: bool
    target: str
    subpath: str | None
    display: str | None
    offset: int

    def as_dict(self) -> dict[str, object]:
        return {
            "embed": self.embed,
            "target": self.target,
            "subpath": self.subpath,
            "display": self.display,
        }


@dataclass(frozen=True)
class Callout:
    type: str
    canonical: str
    fold: str | None
    title: str | None

    def as_dict(self) -> dict[str, object]:
        return {
            "type": self.type,
            "canonical": self.canonical,
            "fold": self.fold,
            "title": self.title,
        }


def _blank(match: re.Match[str]) -> str:
    return _NOT_NEWLINE.sub(" ", match.group(0))


def strip_code(text: str) -> str:
    """Blank fenced blocks and inline code; line breaks and offsets stay put."""
    return _INLINE_CODE.sub(_blank, _FENCE.sub(_blank, text))


def extract_wikilinks(text: str) -> list[WikiLink]:
    """Wikilinks and embeds outside code; same-note links keep an empty target."""
    links: list[WikiLink] = []
    for match in _WIKILINK.finditer(strip_code(text)):
        target = match.group(2).strip()
        subpath = match.group(3)
        if not target and not subpath:
            continue
        links.append(
            WikiLink(
                embed=match.group(1) is not None,
                target=target,
                subpath=subpath,
                display=match.group(4),
                offset=match.start(),
            )
        )
    return links


def embed_size(display: str | None) -> tuple[int | None, int | None]:
    """``|300`` or ``|640x480`` of an image embed; anything else has no size."""
    match = _EMBED_SIZE.fullmatch(display or "")
    if match is None:
        return None, None
    height = match.group(2)
    return int(match.group(1)), int(height) if height else None


def pdf_params(subpath: str | None) -> dict[str, str]:
    """``page=3&height=400`` of a PDF embed."""
    parts = (subpath or "").split("&")
    return dict(part.split("=", 1) for part in parts if "=" in part)


def parse_callout(block: str) -> Callout | None:
    match = _CALLOUT.match(block.split("\n", 1)[0])
    if match is None:
        return None
    kind = match.group(1).strip().lower()
    canonical = CALLOUT_ALIASES.get(kind, kind)
    return Callout(
        type=kind,
        canonical=canonical if canonical in CALLOUT_TYPES else DEFAULT_CALLOUT,
        fold=match.group(2),
        title=match.group(3) or None,
    )


def extract_tags(text: str) -> list[str]:
    """``#tag`` outside code; a tag needs one character that is not a digit."""
    return [tag for tag in _TAG.findall(strip_code(text)) if not tag.isdigit()]


def block_id(line: str) -> str | None:
    match = _BLOCK_ID.search(line)
    return match.group(1) if match else None


# --- names and keys (9.1, 9.3) ---------------------------------------------------


def _nfc(text: str) -> str:
    return unicodedata.normalize(NFC, text)


def _fold(text: str) -> str:
    return _nfc(text).casefold()


def link_name(target: str) -> str:
    """A link's ``dst_name``: NFC with a trailing ``.md`` removed."""
    name = _nfc(target.strip())
    if name[-len(MARKDOWN_SUFFIX) :].lower() == MARKDOWN_SUFFIX:
        name = name[: -len(MARKDOWN_SUFFIX)]
    return name


def _extension(basename: str) -> str:
    stem, dot, suffix = basename.rpartition(".")
    return suffix.lower() if dot and stem else ""


def _display_name(basename: str, ext: str) -> str:
    return basename[: -len(MARKDOWN_SUFFIX)] if ext == MARKDOWN_EXT else basename


def _path_key(path: str, ext: str) -> str:
    return _fold(path[: -len(MARKDOWN_SUFFIX)] if ext == MARKDOWN_EXT else path)


def _clean_rel(rel: str) -> str:
    parts = [part for part in rel.replace("\\", SEPARATOR).split(SEPARATOR)]
    return SEPARATOR.join(part for part in parts if part not in ("", "."))


def _parent(path: str) -> str:
    return path.rpartition(SEPARATOR)[0]


def _local_mtime(mtime_ns: int) -> str:
    """Local ISO 8601 with the UTC offset, e.g. ``2026-10-06T09:00:00+09:00``."""
    seconds = mtime_ns // NS_PER_SECOND
    local = datetime.fromtimestamp(seconds, tz=clock.local_zone())
    return local.isoformat(timespec=MTIME_TIMESPEC)


def _now_seconds() -> float:
    return clock.now_local().timestamp()


# --- exclusions (9.5) ------------------------------------------------------------


@dataclass(frozen=True)
class _Exclusions:
    template_folders: tuple[str, ...]  # NFC + casefold, no trailing "/"

    def excludes_dir(self, path: str) -> bool:
        if any(part.startswith(".") for part in path.split(SEPARATOR) if part):
            return True
        folded = _fold(path)
        return any(
            folded == folder or folded.startswith(folder + SEPARATOR)
            for folder in self.template_folders
        )

    def excludes_file(self, path: str) -> bool:
        name = path.rpartition(SEPARATOR)[2]
        if any(fnmatchcase(name, pattern) for pattern in EXCLUDED_NAME_PATTERNS):
            return True
        return self.excludes_dir(path)


# --- results ---------------------------------------------------------------------


@dataclass(frozen=True)
class IndexChange:
    """One change of the index; ``origin`` is ``None`` for changes made outside."""

    path: str
    change: ChangeKind
    origin: str | None
    batch_id: str | None
    sha256: str | None = None


@dataclass(frozen=True)
class SearchHit:
    path: str
    name: str
    title: str | None
    type: str | None
    snippet: str
    score: float
    generated_by: str | None


@dataclass(frozen=True)
class SearchResult:
    hits: list[SearchHit]
    total: int


@dataclass(frozen=True)
class TreeItem:
    path: str
    name: str
    ext: str
    type: str | None
    title: str | None
    mtime: str
    size: int
    generated_by: str | None
    fm_state: str | None


@dataclass(frozen=True)
class TreeResult:
    folders: list[str]
    items: list[TreeItem]
    truncated: bool


@dataclass(frozen=True)
class NameHit:
    name: str
    path: str
    title: str | None
    type: str | None
    ext: str
    unique: bool


@dataclass(frozen=True)
class Outlink:
    name: str
    path: str | None
    field: str | None
    kind: str
    subpath: str | None
    display: str | None
    line: int | None
    ambiguous: bool
    target_type: str | None


@dataclass(frozen=True)
class Backlink:
    name: str
    path: str
    title: str | None
    type: str | None
    field: str | None
    kind: str
    line: int | None


@dataclass(frozen=True)
class NoteLinks:
    outlinks: list[Outlink]
    backlinks: list[Backlink]
    truncated: bool


@dataclass(frozen=True)
class LinkTarget:
    path: str | None
    ambiguous: bool
    candidates: list[str]


@dataclass(frozen=True)
class UnresolvedLink:
    src_path: str
    dst_name: str
    kind: str
    field: str | None
    line: int | None
    ambiguous: bool


@dataclass(frozen=True)
class PropertyRaw:
    """The source text and issue of one property row (02 9.2).

    ``idx`` is ``None`` for a scalar and the item position for a list item.
    ``raw`` is the text as written in the file (a scalar keeps its quotes; a list
    item is the item's value). ``issue`` is ``uncertain`` for ``⟦?⟧`` (on every
    item of a list that holds one) or a parse issue such as ``multiline``.
    """

    key: str
    idx: int | None
    raw: str
    issue: str | None


@dataclass(frozen=True)
class PresetSqlResult:
    columns: list[str]
    rows: list[tuple[object, ...]]
    truncated: bool


class IndexRegistry(Protocol):
    """The part of ``ProfileRegistry`` the indexer reads."""

    def entity_for_type(self, note_type: str) -> tuple[str, EntityDef] | None: ...

    def role_paths(self, role: str) -> list[str]: ...

    def installed(self) -> list[ProfileSnapshot]: ...

    def active_id(self) -> str | None: ...


# --- rows built from one file ------------------------------------------------------

FILE_COLUMNS: Final = (
    "path",
    "path_raw",
    "path_key",
    "name_key",
    "folder",
    "name",
    "ext",
    "size",
    "mtime_ns",
    "mtime",
    "sha256",
    "type",
    "title",
    "fm_state",
    "fm_error",
    "generated_by",
)


@dataclass(frozen=True)
class _PropRow:
    key: str
    idx: int | None
    type: str
    text: str | None
    num: float | None
    raw: str
    issue: str | None


@dataclass(frozen=True)
class _LinkRow:
    line: int | None
    dst_name: str
    subpath: str | None
    display: str | None
    field: str | None
    kind: str


@dataclass(frozen=True)
class _NoteContent:
    type: str | None
    title: str
    fm_state: str
    fm_error: str | None
    generated_by: str | None
    props: tuple[_PropRow, ...]
    links: tuple[_LinkRow, ...]
    fts_props: str
    body: str


@dataclass(frozen=True)
class _FileRecord:
    values: tuple[object, ...]  # in FILE_COLUMNS order
    content: _NoteContent | None
    sha256: str | None


@dataclass(frozen=True)
class _DiskEntry:
    disk_rel: str
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class _Work:
    path: str  # NFC
    disk_rel: str | None  # None: the file is gone


@dataclass
class _Hint:
    signature: tuple[int, int] | None
    since: datetime


def _unquoted(raw: str) -> str:
    quoted = len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'"
    return raw[1:-1] if quoted else raw


def _link_target_name(value: str) -> str | None:
    links = extract_wikilinks(value)
    if not links or not links[0].target:
        return None
    return link_name(links[0].target)


def _scalar_cells(prop_type: str, value: object, raw: str) -> tuple[object, ...]:
    """``(text, num)`` of one non-empty scalar per the 02 9.2 table."""
    if prop_type == "bool" and isinstance(value, bool):
        return ("true" if value else "false"), float(value)
    if prop_type == "number" and isinstance(value, int | float):
        return _unquoted(raw), float(value)
    if prop_type == "link" and isinstance(value, str):
        return _link_target_name(value), None
    return str(value), None


def _item_type(prop_type: str) -> str:
    return "link" if prop_type == "link_list" else "text"


def _list_rows(prop: NoteProperty, items: list[object]) -> list[_PropRow]:
    item_type = _item_type(prop.type)
    rows: list[_PropRow] = []
    for index, item in enumerate(items):
        empty = is_empty_value(item)
        raw = "" if item is None else str(item)
        issue = "uncertain" if item == UNCERTAIN else prop.issue
        text = None if empty else str(item)
        if not empty and item_type == "link" and isinstance(item, str):
            text = _link_target_name(item) or text
        rows.append(_PropRow(prop.key, index, item_type, text, None, raw, issue))
    return rows


def _prop_rows(prop: NoteProperty) -> list[_PropRow]:
    """Rows of one property in ``idx_props``; empty lists and unsupported: none."""
    if prop.type == UNSUPPORTED_TYPE:
        return []
    if isinstance(prop.value, list):
        return _list_rows(prop, list(prop.value))
    prop_type = prop.type
    if prop_type not in PROP_TYPES:
        prop_type = _item_type(prop_type)
    if is_empty_value(prop.value):
        return [_PropRow(prop.key, None, prop_type, None, None, prop.raw, prop.issue)]
    text, num = _scalar_cells(prop_type, prop.value, prop.raw)
    return [
        _PropRow(
            prop.key,
            None,
            prop_type,
            text if isinstance(text, str) else None,
            num if isinstance(num, float) else None,
            prop.raw,
            prop.issue,
        )
    ]


def _string_values(value: PropertyValue) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [item for item in items if isinstance(item, str)]


def _property_links(props: Sequence[NoteProperty]) -> list[_LinkRow]:
    rows: list[_LinkRow] = []
    for prop in props:
        if prop.type == UNSUPPORTED_TYPE:
            continue
        for text in _string_values(prop.value):
            for link in extract_wikilinks(text):
                name = link_name(link.target)
                if name:
                    rows.append(
                        _LinkRow(
                            None,
                            name,
                            _nfc_or_none(link.subpath),
                            _nfc_or_none(link.display),
                            prop.key,
                            "property",
                        )
                    )
    return rows


def _body_links(body: str) -> list[_LinkRow]:
    rows: list[_LinkRow] = []
    for link in extract_wikilinks(body):
        name = link_name(link.target)
        if not name:
            continue
        line = body.count("\n", 0, link.offset) + 1
        kind = "embed" if link.embed else "body"
        subpath, display = _nfc_or_none(link.subpath), _nfc_or_none(link.display)
        rows.append(_LinkRow(line, name, subpath, display, None, kind))
    return rows


def _nfc_or_none(text: str | None) -> str | None:
    return _nfc(text) if text is not None else None


def _first_heading(body: str) -> str | None:
    """The first ``# `` heading outside code with text (linear time)."""
    for match in _HEADING_ONE.finditer(strip_code(body)):
        text = match.group(1).rstrip(HEADING_END_BLANKS)
        if text:
            return _nfc(text)
    return None


def _fts_props(props: Sequence[NoteProperty]) -> str:
    lines: list[str] = []
    for prop in props:
        texts = [text for text in _string_values(prop.value) if text]
        numbers = [
            str(item)
            for item in (prop.value if isinstance(prop.value, list) else [prop.value])
            if isinstance(item, int | float) and not isinstance(item, bool)
        ]
        values = texts + numbers
        if values:
            lines.append(f"{prop.key}: {', '.join(values)}")
    return "\n".join(lines)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _like_pattern(term: str) -> str:
    escaped = (
        term.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", LIKE_ESCAPE + "%")
        .replace("_", LIKE_ESCAPE + "_")
    )
    return f"%{escaped}%"


def _fts_phrase(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def _query_terms(query: str) -> list[str]:
    terms: list[str] = []
    for match in _QUERY_TERM.finditer(_CONTROL_CHARS.sub(" ", _nfc(query))):
        quoted, plain = match.groups()
        term = (quoted if quoted is not None else plain).strip()
        if term:
            terms.append(term[:SEARCH_MAX_TERM_CHARS])
        if len(terms) == SEARCH_MAX_TERMS:
            break
    return terms


def _like_snippet(texts: Sequence[str], terms: Sequence[str]) -> str:
    """80 characters around the first match, the match wrapped in markers."""
    for text in texts:
        lowered = text.lower()
        found = [(lowered.find(term.lower()), term) for term in terms]
        found = [(position, term) for position, term in found if position >= 0]
        if not found:
            continue
        position, term = min(found)
        start = max(0, position - (LIKE_SNIPPET_CHARS - len(term)) // 2)
        end = min(len(text), start + LIKE_SNIPPET_CHARS)
        window = (
            text[start:position]
            + HIGHLIGHT_START
            + text[position : position + len(term)]
            + HIGHLIGHT_END
            + text[position + len(term) : end]
        )
        window = " ".join(window.split())
        prefix = ELLIPSIS if start > 0 else ""
        suffix = ELLIPSIS if end < len(text) else ""
        return prefix + window + suffix
    return ""


# --- the preset authorizer (9.2) ----------------------------------------------------


def _authorize_preset(
    action: int,
    arg1: str | None,
    arg2: str | None,
    db_name: str | None,
    source: str | None,
) -> int:
    """Allow SELECT, functions and reads through the three views; deny the rest.

    SQLite reports a view's own reads with the view's name as ``source``. Reads of
    an internal table are allowed only for the table and columns of that view, so
    a CTE named like a view cannot reach other columns either. A read without a
    database name is a read of a CTE's own rows, never of a stored table.
    """
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action != sqlite3.SQLITE_READ:
        return sqlite3.SQLITE_DENY
    if db_name is None or arg1 in VIEW_NAMES:
        return sqlite3.SQLITE_OK
    if source in VIEW_SOURCES:
        table, columns = VIEW_SOURCES[source]
        if arg1 == table and arg2 in columns:
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def check_preset_sql(sql: str) -> None:
    """The statement rules of 01 chapter 6; raises ``PresetQueryError``."""
    if len(sql) > PRESET_MAX_SQL_CHARS:
        raise PresetQueryError("bad_preset", "sql is longer than 4000 characters")
    if ";" in sql:
        raise PresetQueryError("bad_preset", "sql may not contain ';'")
    if _PRESET_START.match(sql.strip()) is None:
        raise PresetQueryError("bad_preset", "sql must start with SELECT or WITH")


# --- the watchdog bridge -------------------------------------------------------------


class _VaultEventHandler(FileSystemEventHandler):
    """Turns every event into path hints; the event kind is not trusted (9.5)."""

    def __init__(self, indexer: Indexer) -> None:
        super().__init__()
        self._indexer = indexer

    def dispatch(self, event: FileSystemEvent) -> None:
        if isinstance(event, EventsLostEvent):
            self._indexer.request_reconcile()
            return
        if event.is_directory and event.event_type == "modified":
            return  # a folder's own mtime; its files send their own events
        for path in (event.src_path, getattr(event, "dest_path", "")):
            if path:
                self._indexer.hint(os.fsdecode(path))


# --- the indexer ---------------------------------------------------------------------


class Indexer:
    """The SQLite index of one vault (docs 02 chapter 9)."""

    def __init__(
        self,
        vault_root: Path,
        state_dir: Path,
        registry: IndexRegistry,
        *,
        vault_id: str | None = None,
        watch_mode: WatchMode = "auto",
        poll_timeout_s: float = POLL_TIMEOUT_S,
        tick_interval_s: float = TICK_INTERVAL_S,
        reconcile_interval_s: float = RECONCILE_INTERVAL_S,
        debounce_s: float = DEBOUNCE_S,
    ) -> None:
        self._given_root = Path(vault_root)
        self._root = Path(os.path.realpath(vault_root))
        self._state_dir = Path(state_dir)
        self._registry = registry
        self._vault_id = vault_id or ""
        self._watch_mode = watch_mode
        self._poll_timeout_s = poll_timeout_s
        self._tick_interval_s = tick_interval_s
        self._reconcile_interval = timedelta(seconds=reconcile_interval_s)
        self._debounce = timedelta(seconds=debounce_s)
        self._write_lock = threading.RLock()
        self._hints_lock = threading.Lock()
        self._subscribers_lock = threading.Lock()
        self._writer: sqlite3.Connection | None = None
        self._status: IndexState = "building"
        self._fingerprint = ""
        self._hints: dict[str, _Hint] = {}
        self._subscribers: list[Callable[[IndexChange], None]] = []
        self._reconcile_requested = False
        self._last_reconcile: datetime | None = None
        self._build_failed = False
        self._observer: BaseObserver | None = None
        self._effective_mode: WatchMode | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._handler = _VaultEventHandler(self)

    # --- state ------------------------------------------------------------------

    @property
    def db_path(self) -> Path:
        return self._state_dir / INDEX_FILE

    @property
    def status(self) -> IndexState:
        return self._status

    @property
    def watch_mode(self) -> WatchMode | None:
        """The watcher in use (``auto`` fell back to ``poll`` if it failed)."""
        return self._effective_mode

    def profile_fingerprint(self) -> str:
        """SHA-256 of the active profile id and every declared field type (8.2)."""
        fields = {
            snapshot.id: {
                entity_type: {field.key: field.type for field in entity.fields}
                for entity_type, entity in snapshot.entities.items()
            }
            for snapshot in self._registry.installed()
        }
        payload = {"active": self._registry.active_id(), "fields": fields}
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return _sha256(text.encode())

    def _expected_meta(self) -> dict[str, str]:
        return {
            META_SCHEMA_VERSION: SCHEMA_VERSION,
            META_VAULT_ID: self._vault_id,
            META_PROFILE_FINGERPRINT: self._fingerprint,
            META_MTIME_FORMAT: MTIME_FORMAT_VERSION,
        }

    def _stored_meta(self) -> dict[str, str] | None:
        if not self.db_path.exists():
            return None
        try:
            connection = sqlite3.connect(self.db_path)
            try:
                return dict(connection.execute("SELECT key, value FROM idx_meta"))
            finally:
                connection.close()
        except sqlite3.DatabaseError:
            return None

    def _delete_files(self) -> None:
        for suffix in INDEX_FILE_SUFFIXES:
            Path(f"{self.db_path}{suffix}").unlink(missing_ok=True)

    def open(self) -> None:
        """Open the index; recreate it if its meta does not match (8.2)."""
        with self._write_lock:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            self._fingerprint = self.profile_fingerprint()
            if self._stored_meta() != self._expected_meta():
                self._delete_files()
            fresh = not self.db_path.exists()
            connection = sqlite3.connect(
                self.db_path, isolation_level=None, check_same_thread=False
            )
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA foreign_keys=ON")
            if fresh:
                self._create_schema(connection)
            self._writer = connection
            self._status = "building"

    def _create_schema(self, connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN")
        for statement in INDEX_DDL:
            connection.execute(statement)
        connection.executemany(
            "INSERT INTO idx_meta (key, value) VALUES (?, ?)",
            sorted(self._expected_meta().items()),
        )
        connection.execute("COMMIT")

    def close(self) -> None:
        self.stop_watching()
        with self._write_lock:
            if self._writer is not None:
                self._writer.close()
                self._writer = None

    def build(self) -> int:
        """The full reconcile at start; the index is ``ready`` afterwards.

        If it fails the status stays ``building`` and ``tick()`` tries the build
        again at the next reconcile time.
        """
        try:
            changed = self.reconcile()
        except BaseException:
            self._build_failed = True
            raise
        self._build_failed = False
        self._status = "ready"
        return changed

    def on_profiles_changed(self) -> bool:
        """Rebuild from scratch when the profile fingerprint changed (8.2)."""
        if self.profile_fingerprint() == self._fingerprint:
            return False
        with self._write_lock:
            self._status = "building"
            if self._writer is not None:
                self._writer.close()
                self._writer = None
            self._delete_files()
            self.open()
        self.build()
        return True

    def _require_writer(self) -> sqlite3.Connection:
        if self._writer is None:
            raise RuntimeError("the index is not open")
        return self._writer

    def _require_ready(self) -> None:
        if self._status != "ready":
            raise IndexNotReadyError("the index is building")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._require_writer()
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")

    def _read_uri(self) -> str:
        return f"file:{quote(str(self.db_path))}?mode=ro"

    @contextmanager
    def _reader(self) -> Iterator[sqlite3.Connection]:
        self._require_ready()
        connection = sqlite3.connect(self._read_uri(), uri=True)
        try:
            yield connection
        finally:
            connection.close()

    # --- subscribers --------------------------------------------------------------

    def subscribe(self, callback: Callable[[IndexChange], None]) -> Callable[[], None]:
        """Call ``callback`` for every change; the result unsubscribes."""
        with self._subscribers_lock:
            self._subscribers.append(callback)

        def unsubscribe() -> None:
            with self._subscribers_lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return unsubscribe

    def _notify(self, changes: Sequence[IndexChange]) -> None:
        with self._subscribers_lock:
            subscribers = list(self._subscribers)
        for change in changes:
            for callback in subscribers:
                try:
                    callback(change)
                except Exception:
                    logger.exception("index subscriber failed on %s", change.path)

    # --- disk access ---------------------------------------------------------------

    def _exclusions(self) -> _Exclusions:
        folders = self._registry.role_paths(TEMPLATES_ROLE)
        return _Exclusions(
            tuple(_fold(folder).strip(SEPARATOR) for folder in folders if folder)
        )

    def is_excluded(self, rel: str) -> bool:
        """Whether a file path is left out of index, watching and audits (9.5)."""
        return self._exclusions().excludes_file(_nfc(_clean_rel(rel)))

    def _abs(self, disk_rel: str) -> Path:
        return self._root / disk_rel if disk_rel else self._root

    def _disk_rel_for(self, rel: str) -> str | None:
        """The disk spelling of a vault path: exact name first, then by NFC."""
        current = self._root
        chosen: list[str] = []
        for part in _clean_rel(rel).split(SEPARATOR):
            if not part:
                continue
            try:
                names = os.listdir(current)
            except OSError:
                return None
            if part not in names:
                matches = [name for name in names if _nfc(name) == _nfc(part)]
                if len(matches) != 1:
                    return None
                part = matches[0]
            chosen.append(part)
            current = current / part
        return SEPARATOR.join(chosen)

    def _has_symlink(self, disk_rel: str) -> bool:
        current = self._root
        for part in disk_rel.split(SEPARATOR):
            if not part:
                continue
            current = current / part
            try:
                if stat.S_ISLNK(os.lstat(current).st_mode):
                    return True
            except OSError:
                return False
        return False

    def _walk(self, disk_dir: str, exclusions: _Exclusions) -> dict[str, _DiskEntry]:
        found: dict[str, _DiskEntry] = {}
        stack = [disk_dir]
        while stack:
            directory = stack.pop()
            try:
                with os.scandir(self._abs(directory)) as iterator:
                    entries = sorted(iterator, key=lambda entry: entry.name)
            except OSError:
                continue
            for entry in entries:
                disk_rel = f"{directory}/{entry.name}" if directory else entry.name
                path = _nfc(disk_rel)
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not exclusions.excludes_dir(path):
                        stack.append(disk_rel)
                    continue
                if not entry.is_file(follow_symlinks=False) or path in found:
                    continue
                if exclusions.excludes_file(path):
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue  # removed after the listing; its row goes too
                found[path] = _DiskEntry(disk_rel, info.st_size, info.st_mtime_ns)
        return found

    def _indexed_under(self, prefix: str) -> dict[str, tuple[int, int]]:
        connection = sqlite3.connect(self._read_uri(), uri=True)
        try:
            if not prefix:
                rows = connection.execute(
                    "SELECT path, size, mtime_ns FROM idx_files"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT path, size, mtime_ns FROM idx_files"
                    " WHERE path = ? OR substr(path, 1, ?) = ?",
                    (prefix, len(prefix) + 1, prefix + SEPARATOR),
                ).fetchall()
        finally:
            connection.close()
        return {path: (size, mtime_ns) for path, size, mtime_ns in rows}

    def _subtree_work(
        self, prefix: str, disk_dir: str | None, exclusions: _Exclusions
    ) -> list[_Work]:
        on_disk = self._walk(disk_dir, exclusions) if disk_dir is not None else {}
        indexed = self._indexed_under(prefix)
        work = [_Work(path, None) for path in indexed if path not in on_disk]
        for path, entry in on_disk.items():
            if indexed.get(path) != (entry.size, entry.mtime_ns):
                work.append(_Work(path, entry.disk_rel))
        return work

    def _indexable(self, disk_rel: str, exclusions: _Exclusions) -> bool:
        if exclusions.excludes_file(_nfc(disk_rel)) or self._has_symlink(disk_rel):
            return False
        try:
            return stat.S_ISREG(os.lstat(self._abs(disk_rel)).st_mode)
        except OSError:
            return False

    # --- reading one file ------------------------------------------------------------

    def _declared_types(self, note_type: str) -> dict[str, str]:
        found = self._registry.entity_for_type(note_type)
        if found is None:
            return {}
        return {field.key: field.type for field in found[1].fields}

    def _note_content(self, name: str, data: bytes) -> _NoteContent:
        try:
            text = decode_note(data)
        except NoteEncodingError:
            return _NoteContent(None, name, "error", "encoding", None, (), (), "", "")
        parsed = parse_note(text)
        note_type = parsed.note_type
        if note_type is not None:
            declared = self._declared_types(note_type)
            if declared:
                parsed = parsed.with_types(declared)
        props = parsed.properties
        title_prop = parsed.get("title")
        title = (
            title_prop.value
            if title_prop is not None
            and isinstance(title_prop.value, str)
            and not is_empty_value(title_prop.value)
            else _first_heading(parsed.body) or name
        )
        generated = parsed.get(GENERATED_BY_KEY)
        generated_by = (
            generated.value
            if generated is not None
            and isinstance(generated.value, str)
            and not is_empty_value(generated.value)
            else None
        )
        prop_rows = tuple(row for prop in props for row in _prop_rows(prop))
        links = tuple(_property_links(props) + _body_links(parsed.body))
        return _NoteContent(
            type=note_type,
            title=title,
            fm_state=parsed.fm_state,
            fm_error=parsed.fm_error,
            generated_by=generated_by,
            props=prop_rows,
            links=links,
            fts_props=_fts_props(props),
            body=_nfc(parsed.body),
        )

    def _record(
        self, path: str, disk_rel: str, info: os.stat_result, data: bytes | None
    ) -> _FileRecord:
        folder, _, basename = path.rpartition(SEPARATOR)
        ext = _extension(basename)
        name = _display_name(basename, ext)
        sha = _sha256(data) if data is not None else None
        content = (
            self._note_content(name, data)
            if ext == MARKDOWN_EXT and data is not None
            else None
        )
        values = (
            path,
            disk_rel,
            _path_key(path, ext),
            _fold(name),
            folder,
            name,
            ext,
            info.st_size,
            info.st_mtime_ns,
            _local_mtime(info.st_mtime_ns),
            sha,
            content.type if content else None,
            content.title if content else name,
            content.fm_state if content else None,
            content.fm_error if content else None,
            content.generated_by if content else None,
        )
        return _FileRecord(values, content, sha)

    # --- writing rows -----------------------------------------------------------------

    def _candidates(
        self, connection: sqlite3.Connection, key: str
    ) -> list[tuple[int, str]]:
        column = "path_key" if SEPARATOR in key else "name_key"
        notes = connection.execute(
            f"SELECT id, path FROM idx_files WHERE {column} = ? AND ext = ?"
            " ORDER BY path",
            (key, MARKDOWN_EXT),
        ).fetchall()
        if notes:
            return notes
        return connection.execute(
            f"SELECT id, path FROM idx_files WHERE {column} = ? AND ext != ?"
            " ORDER BY path",
            (key, MARKDOWN_EXT),
        ).fetchall()

    def _resolve_key(
        self, connection: sqlite3.Connection, key: str
    ) -> tuple[int | None, int]:
        found = self._candidates(connection, key)
        if len(found) == 1:
            return found[0][0], 0
        return None, int(len(found) > 1)

    def _reresolve(self, connection: sqlite3.Connection, keys: Iterable[str]) -> None:
        for key in sorted(set(keys)):
            file_id, ambiguous = self._resolve_key(connection, key)
            connection.execute(
                "UPDATE idx_links SET dst_file_id = ?, ambiguous = ? WHERE dst_key = ?",
                (file_id, ambiguous, key),
            )

    def _insert_children(
        self, connection: sqlite3.Connection, file_id: int, record: _FileRecord
    ) -> None:
        content = record.content
        if content is None:
            return
        connection.executemany(
            "INSERT INTO idx_props (file_id, key, idx, type, text, num, raw, issue)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (file_id, r.key, r.idx, r.type, r.text, r.num, r.raw, r.issue)
                for r in content.props
            ],
        )
        resolved: dict[str, tuple[int | None, int]] = {}
        rows = []
        for order, link in enumerate(content.links):
            key = _fold(link.dst_name)
            if key not in resolved:
                resolved[key] = self._resolve_key(connection, key)
            target, ambiguous = resolved[key]
            rows.append(
                (
                    file_id,
                    order,
                    link.line,
                    link.dst_name,
                    key,
                    link.subpath,
                    link.display,
                    link.field,
                    link.kind,
                    target,
                    ambiguous,
                )
            )
        connection.executemany(
            "INSERT INTO idx_links (src_id, ord, line, dst_name, dst_key, subpath,"
            " display, field, kind, dst_file_id, ambiguous)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        name, title = record.values[5], content.title
        connection.execute(
            "INSERT INTO idx_fts (rowid, name, title, props, body)"
            " VALUES (?, ?, ?, ?, ?)",
            (file_id, name, title, content.fts_props, content.body),
        )

    def _delete_children(self, connection: sqlite3.Connection, file_id: int) -> None:
        connection.execute("DELETE FROM idx_props WHERE file_id = ?", (file_id,))
        connection.execute("DELETE FROM idx_links WHERE src_id = ?", (file_id,))
        connection.execute("DELETE FROM idx_fts WHERE rowid = ?", (file_id,))

    def _remove_row(
        self, connection: sqlite3.Connection, path: str
    ) -> tuple[IndexChange | None, set[str]]:
        row = connection.execute(
            "SELECT id, name_key, path_key FROM idx_files WHERE path = ?", (path,)
        ).fetchone()
        if row is None:
            return None, set()
        file_id, name_key, path_key = row
        connection.execute("DELETE FROM idx_fts WHERE rowid = ?", (file_id,))
        connection.execute("DELETE FROM idx_files WHERE id = ?", (file_id,))
        return IndexChange(path, "removed", None, None), {name_key, path_key}

    def _upsert(
        self,
        connection: sqlite3.Connection,
        path: str,
        disk_rel: str,
        data: bytes | None = None,
    ) -> tuple[IndexChange | None, set[str]]:
        try:
            info = os.lstat(self._abs(disk_rel))
        except OSError:
            return self._remove_row(connection, path)
        if not stat.S_ISREG(info.st_mode):
            return self._remove_row(connection, path)
        row = connection.execute(
            "SELECT id, size, mtime_ns, sha256 FROM idx_files WHERE path = ?", (path,)
        ).fetchone()
        same_stat = row is not None and (row[1], row[2]) == (
            info.st_size,
            info.st_mtime_ns,
        )
        if same_stat and data is None:
            return None, set()
        ext = _extension(path.rpartition(SEPARATOR)[2])
        if ext in HASHED_EXTS and data is None:
            try:
                data = self._abs(disk_rel).read_bytes()
            except OSError:
                return self._remove_row(connection, path)
        if ext not in HASHED_EXTS:
            data = None
        record = self._record(path, disk_rel, info, data)
        if row is not None and data is not None and row[3] == record.sha256:
            connection.execute(
                "UPDATE idx_files SET size = ?, mtime_ns = ?, mtime = ?, path_raw = ?"
                " WHERE id = ?",
                (info.st_size, info.st_mtime_ns, record.values[9], disk_rel, row[0]),
            )
            return None, set()
        if row is None:
            placeholders = ", ".join("?" for _ in FILE_COLUMNS)
            cursor = connection.execute(
                f"INSERT INTO idx_files ({', '.join(FILE_COLUMNS)})"
                f" VALUES ({placeholders})",
                record.values,
            )
            file_id = int(cursor.lastrowid or 0)
            change: ChangeKind = "created"
            keys = {str(record.values[3]), str(record.values[2])}
        else:
            file_id = int(row[0])
            assignments = ", ".join(f"{column} = ?" for column in FILE_COLUMNS)
            connection.execute(
                f"UPDATE idx_files SET {assignments} WHERE id = ?",
                (*record.values, file_id),
            )
            self._delete_children(connection, file_id)
            change = "modified"
            keys = set()
        self._insert_children(connection, file_id, record)
        return IndexChange(path, change, None, None, record.sha256), keys

    def _apply_one(
        self, connection: sqlite3.Connection, item: _Work, exclusions: _Exclusions
    ) -> tuple[IndexChange | None, set[str]]:
        """Apply one item; a file whose content cannot be indexed keeps its old rows
        (or none) and does not roll back the other files of the chunk."""
        connection.execute(f"SAVEPOINT {ITEM_SAVEPOINT}")
        try:
            result = self._apply_item(connection, item, exclusions)
        except sqlite3.Error:
            raise
        except Exception:
            connection.execute(f"ROLLBACK TO {ITEM_SAVEPOINT}")
            connection.execute(f"RELEASE {ITEM_SAVEPOINT}")
            logger.exception(
                "indexing %s failed; its rows were left as they were", item.path
            )
            return None, set()
        connection.execute(f"RELEASE {ITEM_SAVEPOINT}")
        return result

    def _apply_item(
        self, connection: sqlite3.Connection, item: _Work, exclusions: _Exclusions
    ) -> tuple[IndexChange | None, set[str]]:
        if item.disk_rel is not None and self._indexable(item.disk_rel, exclusions):
            return self._upsert(connection, item.path, item.disk_rel)
        row = connection.execute(
            "SELECT path_raw FROM idx_files WHERE path = ?", (item.path,)
        ).fetchone()
        if row is not None and item.disk_rel is None:
            if self._indexable(row[0], exclusions):
                return None, set()  # it came back before we got the lock
        return self._remove_row(connection, item.path)

    def _apply_work(self, work: Sequence[_Work]) -> int:
        exclusions = self._exclusions()
        changes: list[IndexChange] = []
        for start in range(0, len(work), WRITE_CHUNK):
            chunk = work[start : start + WRITE_CHUNK]
            with self._write_lock, self._transaction() as connection:
                keys: set[str] = set()
                for item in chunk:
                    change, touched = self._apply_one(connection, item, exclusions)
                    if change is not None:
                        changes.append(change)
                    keys |= touched
                self._reresolve(connection, keys)
        if len(changes) > ANALYZE_THRESHOLD:
            with self._write_lock:
                self._require_writer().execute("ANALYZE")
        self._notify(changes)
        return len(changes)

    # --- refresh (9.5) --------------------------------------------------------------

    def reconcile(self) -> int:
        """Compare the whole vault with the index; return the number of changes."""
        self._reconcile_requested = False
        try:
            return self._apply_work(self._subtree_work("", "", self._exclusions()))
        finally:
            self._last_reconcile = clock.now_local()  # a failure waits one interval

    def request_reconcile(self) -> None:
        """Ask for a full reconcile at the next tick (rollback, rescan, lost events)."""
        self._reconcile_requested = True

    def refresh_paths(self, rels: Iterable[str]) -> int:
        """Look again at vault paths (files or folders, NFC or disk spelling)."""
        exclusions = self._exclusions()
        work: dict[str, _Work] = {}
        for rel in rels:
            for item in self._work_for(_clean_rel(rel), exclusions):
                if item.path not in work or item.disk_rel is not None:
                    work[item.path] = item
        return self._apply_work(list(work.values()))

    def _work_for(self, rel: str, exclusions: _Exclusions) -> list[_Work]:
        path = _nfc(rel)
        if not path:
            return self._subtree_work("", "", exclusions)
        disk_rel = self._disk_rel_for(rel)
        if disk_rel is None or self._has_symlink(disk_rel):
            return [_Work(path, None), *self._subtree_work(path, None, exclusions)]
        try:
            mode = os.lstat(self._abs(disk_rel)).st_mode
        except OSError:
            return [_Work(path, None), *self._subtree_work(path, None, exclusions)]
        if stat.S_ISDIR(mode):
            if exclusions.excludes_dir(path):
                return self._subtree_work(path, None, exclusions)
            return self._subtree_work(path, disk_rel, exclusions)
        return [_Work(path, disk_rel if stat.S_ISREG(mode) else None)]

    def remove_path(self, rel: str) -> bool:
        """Drop one file's rows whatever is on disk; ``False`` if it had none."""
        path = _nfc(_clean_rel(rel))
        with self._write_lock, self._transaction() as connection:
            change, keys = self._remove_row(connection, path)
            self._reresolve(connection, keys)
        if change is not None:
            self._notify([change])
        return change is not None

    def apply_own_write(
        self,
        rel: str,
        data: bytes | None,
        origin: str | None,
        batch_id: str | None,
        *,
        disk_rel: str | None = None,
    ) -> None:
        """Index a write ``VaultWriter`` just made (``data=None``: it removed it).

        Called inside the writer's path lock, so a later event for the same file
        finds equal stat and hash and does nothing (9.5). When the file no longer
        holds ``data`` (an outside save landed first), the disk content is indexed
        instead and the change is reported as made outside (no origin, no batch).
        """
        path = _nfc(_clean_rel(rel))
        exclusions = self._exclusions()
        if exclusions.excludes_file(path):
            return
        with self._write_lock, self._transaction() as connection:
            row = connection.execute(
                "SELECT path_raw FROM idx_files WHERE path = ?", (path,)
            ).fetchone()
            spelling = disk_rel or (row[0] if row is not None else _clean_rel(rel))
            if data is None and not self._indexable(spelling, exclusions):
                change, keys = self._remove_row(connection, path)
                own = True
            else:
                own = data is None or self._disk_holds(path, spelling, data)
                change, keys = self._upsert(
                    connection, path, spelling, data if own else None
                )
            self._reresolve(connection, keys)
        if change is None:
            return
        if own:
            change = IndexChange(path, change.change, origin, batch_id, change.sha256)
        self._notify([change])

    def _disk_holds(self, path: str, disk_rel: str, data: bytes) -> bool:
        """Whether the file still holds ``data`` (only hashed files are compared)."""
        if _extension(path.rpartition(SEPARATOR)[2]) not in HASHED_EXTS:
            return True
        target = self._abs(disk_rel)
        try:
            if os.lstat(target).st_size != len(data):
                return False
            return target.read_bytes() == data
        except OSError:
            return False

    # --- watching (9.5) ---------------------------------------------------------------

    def event_handler(self) -> FileSystemEventHandler:
        return self._handler

    def _rel_of(self, path: str) -> str | None:
        for root in (self._root, self._given_root):
            rel = os.path.relpath(path, root)
            if rel != os.pardir and not rel.startswith(os.pardir + os.sep):
                return "" if rel == os.curdir else rel.replace(os.sep, SEPARATOR)
        return None

    def _signature(self, rel: str) -> tuple[int, int] | None:
        try:
            info = os.lstat(self._abs(rel))
        except OSError:
            return None
        return info.st_size, info.st_mtime_ns

    def hint(self, path: str) -> None:
        """An absolute path some event named; it is read once its stat is stable."""
        rel = self._rel_of(path)
        if rel is None:
            return
        if not rel:
            self.request_reconcile()
            return
        if self._exclusions().excludes_dir(_nfc(rel)):
            return
        entry = _Hint(self._signature(rel), clock.now_local())
        with self._hints_lock:
            self._hints[rel] = entry

    def pending_hints(self) -> int:
        with self._hints_lock:
            return len(self._hints)

    def process_hints(self) -> int:
        """Refresh hinted paths whose stat stayed the same for the debounce time."""
        now = clock.now_local()
        due: list[str] = []
        with self._hints_lock:
            for rel, entry in list(self._hints.items()):
                signature = self._signature(rel)
                if signature != entry.signature:
                    entry.signature = signature
                    entry.since = now
                elif now - entry.since >= self._debounce:
                    due.append(rel)
                    del self._hints[rel]
        if due:
            self.refresh_paths(due)
        return len(due)

    def tick(self) -> None:
        """One watcher step: due hints, then a reconcile when it is time."""
        self.process_hints()
        last = self._last_reconcile
        interval_passed = (
            last is None or clock.now_local() - last >= self._reconcile_interval
        )
        if not (self._reconcile_requested or interval_passed):
            return
        if self._build_failed:
            self.build()
        else:
            self.reconcile()

    def _start_observer(self) -> tuple[BaseObserver, WatchMode]:
        if self._watch_mode == "auto":
            try:
                native = Observer()
                native.schedule(self._handler, str(self._root), recursive=True)
                native.start()
                return native, "auto"
            except Exception:
                logger.warning("native file watcher failed; polling", exc_info=True)
        polling = PollingObserver(timeout=self._poll_timeout_s)
        polling.schedule(self._handler, str(self._root), recursive=True)
        polling.start()
        return polling, "poll"

    def start_watching(self) -> WatchMode:
        """Start the observer and the tick thread; return the mode in use."""
        if self._thread is not None and self._effective_mode is not None:
            return self._effective_mode
        self._observer, self._effective_mode = self._start_observer()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="vault-indexer", daemon=True
        )
        self._thread.start()
        return self._effective_mode

    def _run(self) -> None:
        while not self._stop.wait(self._tick_interval_s):
            try:
                self.tick()
            except Exception:
                logger.exception("index tick failed")

    def stop_watching(self) -> None:
        self._stop.set()
        if self._observer is not None:
            self._observer.stop()
            self._observer.join()
            self._observer = None
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        self._effective_mode = None

    # --- search (9.4) ---------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        mode: SearchMode = "all",
        limit: int = SEARCH_LIMIT,
        offset: int = 0,
        types: Sequence[str] = (),
        folder: str | None = None,
    ) -> SearchResult:
        terms = _query_terms(query)
        if not terms:
            self._require_ready()
            return SearchResult([], 0)
        long_terms = [term for term in terms if len(term) >= TRIGRAM_MIN_CHARS]
        short_terms = [term for term in terms if len(term) < TRIGRAM_MIN_CHARS]
        params: dict[str, object] = {}
        conditions: list[str] = []
        if long_terms:
            joiner = " AND " if mode == "all" else " OR "
            params["fts"] = joiner.join(_fts_phrase(term) for term in long_terms)
            conditions.append("m.id IS NOT NULL")
        for number, term in enumerate(short_terms):
            name = f"like{number}"
            params[name] = _like_pattern(term)
            columns = " OR ".join(
                f"x.{column} LIKE :{name} ESCAPE '{LIKE_ESCAPE}'"
                for column in FTS_COLUMNS
            )
            conditions.append(f"({columns})")
        match = (" AND " if mode == "all" else " OR ").join(conditions)
        filters = [f"({match})", *self._search_filters(types, folder, params)]
        where = " AND ".join(filters)
        if long_terms:
            weights = ", ".join(str(weight) for weight in BM25_WEIGHTS)
            head = (
                "WITH m AS (SELECT rowid AS id,"
                f" bm25(idx_fts, {weights}) AS score,"
                f" snippet(idx_fts, {BODY_COLUMN}, char(57344), char(57345),"
                f" '{ELLIPSIS}', {SNIPPET_TOKENS}) AS snip"
                " FROM idx_fts WHERE idx_fts MATCH :fts) "
            )
            join = " LEFT JOIN m ON m.id = x.rowid"
            scored = "m.score, m.snip"
            order = "(m.score IS NULL), m.score, f.mtime_ns DESC, f.path"
        else:
            head, join, scored = "", "", "NULL, NULL"
            order = "f.mtime_ns DESC, f.path"
        base = f"FROM idx_fts x JOIN idx_files f ON f.id = x.rowid{join} WHERE {where}"
        select = (
            f"{head}SELECT f.path, f.name, f.title, f.type, {scored}, f.generated_by,"
            f" x.body, x.props, x.title, x.name {base}"
            f" ORDER BY {order} LIMIT :limit OFFSET :offset"
        )
        with self._reader() as connection:
            total = connection.execute(
                f"{head}SELECT COUNT(*) {base}", params
            ).fetchone()[0]
            rows = connection.execute(
                select, {**params, "limit": max(limit, 0), "offset": max(offset, 0)}
            ).fetchall()
        hits = [self._search_hit(row, short_terms or long_terms) for row in rows]
        return SearchResult(hits, int(total))

    @staticmethod
    def _search_filters(
        types: Sequence[str], folder: str | None, params: dict[str, object]
    ) -> list[str]:
        filters: list[str] = []
        if types:
            names = []
            for number, note_type in enumerate(types):
                params[f"type{number}"] = note_type
                names.append(f":type{number}")
            filters.append(f"f.type IN ({', '.join(names)})")
        cleaned = _nfc(_clean_rel(folder)) if folder else ""
        if cleaned:
            params["folder"] = cleaned
            params["folder_prefix"] = cleaned + SEPARATOR
            params["folder_len"] = len(cleaned) + 1
            filters.append(
                "(f.folder = :folder"
                " OR substr(f.folder, 1, :folder_len) = :folder_prefix)"
            )
        return filters

    @staticmethod
    def _search_hit(row: Sequence[object], terms: Sequence[str]) -> SearchHit:
        path, name, title, note_type, score, snip, generated_by = row[:7]
        texts = [str(text) for text in row[7:] if text]
        snippet = str(snip) if snip else _like_snippet(texts, terms)
        return SearchHit(
            path=str(path),
            name=str(name),
            title=str(title) if title is not None else None,
            type=str(note_type) if note_type is not None else None,
            snippet=snippet,
            score=-float(score) if isinstance(score, int | float) else 0.0,
            generated_by=str(generated_by) if generated_by is not None else None,
        )

    # --- read helpers (9.6) ---------------------------------------------------------

    def tree(
        self, *, kinds: Collection[str] = DEFAULT_TREE_KINDS, limit: int = TREE_LIMIT
    ) -> TreeResult:
        wanted = set(kinds) & TREE_KINDS
        clauses = []
        if "md" in wanted:
            clauses.append("ext = 'md'")
        if "canvas" in wanted:
            clauses.append("ext = 'canvas'")
        if "attachment" in wanted:
            clauses.append("ext NOT IN ('md', 'canvas')")
        if not clauses:
            self._require_ready()
            return TreeResult([], [], False)
        with self._reader() as connection:
            rows = connection.execute(
                "SELECT path, name, ext, type, title, mtime, size, generated_by,"
                f" fm_state FROM idx_files WHERE {' OR '.join(clauses)}"
                " ORDER BY path LIMIT ?",
                (limit + 1,),
            ).fetchall()
        items = [TreeItem(*row) for row in rows[:limit]]
        folders: set[str] = set()
        for item in items:
            folder = _parent(item.path)
            while folder and folder not in folders:
                folders.add(folder)
                folder = _parent(folder)
        return TreeResult(sorted(folders), items, len(rows) > limit)

    def suggest_names(
        self,
        q: str,
        *,
        types: Sequence[str] = (),
        kind: NameKind = "note",
        limit: int = SUGGEST_LIMIT,
    ) -> list[NameHit]:
        params: dict[str, object] = {"q": _fold(q.strip()), "limit": limit}
        filters = ["instr(f.name_key, :q) > 0"]
        if kind == "note":
            filters.append("f.ext = 'md'")
        elif kind == "file":
            filters.append("f.ext != 'md'")
        if types:
            names = []
            for number, note_type in enumerate(types):
                params[f"type{number}"] = note_type
                names.append(f":type{number}")
            filters.append(f"f.type IN ({', '.join(names)})")
        with self._reader() as connection:
            rows = connection.execute(
                "SELECT f.name, f.path, f.title, f.type, f.ext,"
                " (SELECT COUNT(*) FROM idx_files g WHERE g.name_key = f.name_key)"
                f" FROM idx_files f WHERE {' AND '.join(filters)}"
                " ORDER BY (instr(f.name_key, :q) != 1), f.mtime_ns DESC, f.path"
                " LIMIT :limit",
                params,
            ).fetchall()
        return [
            NameHit(name, path, title, note_type, ext, same == 1)
            for name, path, title, note_type, ext, same in rows
        ]

    def links_of(self, path: str, *, limit: int = LINKS_LIMIT) -> NoteLinks:
        with self._reader() as connection:
            row = connection.execute(
                "SELECT id FROM idx_files WHERE path = ?", (_nfc(_clean_rel(path)),)
            ).fetchone()
            if row is None:
                return NoteLinks([], [], False)
            outgoing = connection.execute(
                "SELECT l.dst_name, d.path, l.field, l.kind, l.subpath, l.display,"
                " l.line, l.ambiguous, d.type FROM idx_links l"
                " LEFT JOIN idx_files d ON d.id = l.dst_file_id"
                " WHERE l.src_id = ? ORDER BY l.ord LIMIT ?",
                (row[0], limit + 1),
            ).fetchall()
            incoming = connection.execute(
                "SELECT s.name, s.path, s.title, s.type, l.field, l.kind, l.line"
                " FROM idx_links l JOIN idx_files s ON s.id = l.src_id"
                " WHERE l.dst_file_id = ? ORDER BY s.path, l.ord LIMIT ?",
                (row[0], limit + 1),
            ).fetchall()
        outlinks = [
            Outlink(name, dst, field, kind, sub, display, line, bool(amb), dst_type)
            for name, dst, field, kind, sub, display, line, amb, dst_type in outgoing[
                :limit
            ]
        ]
        backlinks = [Backlink(*item) for item in incoming[:limit]]
        truncated = len(outgoing) > limit or len(incoming) > limit
        return NoteLinks(outlinks, backlinks, truncated)

    def resolve_link(self, target: str) -> LinkTarget:
        """Resolve any link target text by the 9.3 rules (``|`` and ``#`` dropped)."""
        text = target.strip()
        if not text.startswith(("[[", "![[")):
            text = f"[[{text}]]"
        links = extract_wikilinks(text)
        name = link_name(links[0].target) if links else ""
        if not name:
            self._require_ready()
            return LinkTarget(None, False, [])
        with self._reader() as connection:
            found = self._candidates(connection, _fold(name))
        paths = [path for _, path in found]
        if len(paths) == 1:
            return LinkTarget(paths[0], False, paths)
        return LinkTarget(None, len(paths) > 1, paths)

    def find_by_name(self, basename: str) -> list[str]:
        """Paths of the ``.md`` files whose ``name_key`` equals the basename's."""
        with self._reader() as connection:
            rows = connection.execute(
                "SELECT path FROM idx_files WHERE name_key = ? AND ext = ?"
                " ORDER BY path",
                (_fold(link_name(basename)), MARKDOWN_EXT),
            ).fetchall()
        return [path for (path,) in rows]

    def raw_properties(self, path: str) -> list[PropertyRaw]:
        """Raw text and issue of one note's properties, in file order."""
        rel = _nfc(_clean_rel(path))
        return self.raw_properties_of([rel]).get(rel, [])

    def raw_properties_of(self, paths: Iterable[str]) -> dict[str, list[PropertyRaw]]:
        """``raw_properties`` for many notes; paths not in the index are absent."""
        wanted = sorted({_nfc(_clean_rel(path)) for path in paths})
        found: dict[str, list[PropertyRaw]] = {}
        with self._reader() as connection:
            for start in range(0, len(wanted), RAW_PROPERTIES_CHUNK):
                chunk = wanted[start : start + RAW_PROPERTIES_CHUNK]
                self._read_raw_properties(connection, chunk, found)
        return found

    @staticmethod
    def _read_raw_properties(
        connection: sqlite3.Connection,
        paths: Sequence[str],
        found: dict[str, list[PropertyRaw]],
    ) -> None:
        marks = ", ".join("?" for _ in paths)
        for (path,) in connection.execute(
            f"SELECT path FROM idx_files WHERE path IN ({marks})", paths
        ):
            found[path] = []
        rows = connection.execute(
            "SELECT f.path, p.key, p.idx, p.raw, p.issue FROM idx_props p"
            f" JOIN idx_files f ON f.id = p.file_id WHERE f.path IN ({marks})"
            " ORDER BY f.path, p.rowid",
            paths,
        )
        for path, key, idx, raw, issue in rows:
            found[path].append(PropertyRaw(key, idx, raw, issue))

    def unresolved_links(self) -> list[UnresolvedLink]:
        """Broken (``ambiguous`` false) and ambiguous links, for the audit worker."""
        with self._reader() as connection:
            rows = connection.execute(
                "SELECT s.path, l.dst_name, l.kind, l.field, l.line, l.ambiguous"
                " FROM idx_links l JOIN idx_files s ON s.id = l.src_id"
                " WHERE l.dst_file_id IS NULL ORDER BY s.path, l.ord"
            ).fetchall()
        return [
            UnresolvedLink(src, name, kind, field, line, bool(ambiguous))
            for src, name, kind, field, line, ambiguous in rows
        ]

    # --- SQL presets (9.2, 01 chapter 6) ----------------------------------------------

    def open_preset_connection(
        self, *, time_limit_s: float = PRESET_TIME_LIMIT_S
    ) -> sqlite3.Connection:
        """A read-only connection that can read only the three views.

        The time limit counts from this call (``set_progress_handler``).
        """
        self._require_ready()
        connection = sqlite3.connect(self._read_uri(), uri=True)
        connection.execute("PRAGMA query_only = ON")
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, PRESET_MAX_VALUE_BYTES)
        connection.set_authorizer(_authorize_preset)
        deadline = _now_seconds() + time_limit_s
        connection.set_progress_handler(
            lambda: int(_now_seconds() > deadline), PROGRESS_STEPS
        )
        return connection

    def run_preset_sql(
        self,
        sql: str,
        params: Mapping[str, object],
        *,
        max_rows: int = PRESET_MAX_ROWS,
        time_limit_s: float = PRESET_TIME_LIMIT_S,
    ) -> PresetSqlResult:
        """Run one preset statement with ``:name`` parameters and both limits."""
        self._require_ready()
        check_preset_sql(sql)
        connection = self.open_preset_connection(time_limit_s=time_limit_s)
        try:
            cursor = connection.execute(sql, dict(params))
            columns = [column[0] for column in cursor.description or ()]
            rows = cursor.fetchmany(max_rows + 1)
        except sqlite3.ProgrammingError as error:
            raise PresetQueryError("param_invalid", str(error)) from None
        except sqlite3.DatabaseError as error:
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                raise QueryTimeoutError() from None
            raise PresetQueryError("bad_preset", str(error)) from None
        finally:
            connection.close()
        return PresetSqlResult(columns, list(rows[:max_rows]), len(rows) > max_rows)
