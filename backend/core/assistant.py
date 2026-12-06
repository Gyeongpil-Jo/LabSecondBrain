"""Grounded question answering over the vault (docs 04 chapter 3, 05 3.11).

``AssistantRetriever`` picks the excerpts of one turn from the index and the
note files (04 3.1) and ``AssistantService`` streams the answer: it sends the
stored history and the new user turn to ``ClaudeService.stream_answer()``,
turns the stream into the five browser events of 04 3.3, builds the badges of
04 3.4 from the index and stores a finished turn in ``app.sqlite`` (04 3.5).

The assistant only reads the vault. It has no ``VaultWriter``; its one write
target is the ``assistant_*`` tables of ``app.sqlite`` on the state volume.
Note files are read like the MCP reader reads them (``resolve_vault_path`` and
``O_NOFOLLOW``, 02 1.1), and the module's import graph holds neither the writer
nor Git (04 1.1, D-05): ``ServiceKey`` comes from ``backend.services``.
Vault text reaches the model only inside ``search_result`` blocks; the system
prompt is the constant ``QA_SYSTEM_PROMPT`` and the user ``text`` block holds
the question alone (04 3.6). A citation counts only when its ``source`` is one
the backend sent in this conversation; every badge field is read from the
index, never from the model's text.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import unicodedata
import uuid
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import aclosing, closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

import anyio

from backend.core.claude_client import (
    ClaudeCitationEvent,
    ClaudeError,
    ClaudeErrorCode,
    ClaudeFinalEvent,
    ClaudeService,
    ClaudeTextEvent,
)
from backend.core.claude_prompts import (
    PROMPT_VERSION,
    Excerpt,
    cap_block,
    excerpt_source,
    fit_excerpts,
    note_title,
    question_content,
    slide_source,
    slide_title,
    split_blocks,
    split_source,
)
from backend.core.clock import now_local
from backend.core.lineage_service import LineageService, in_params, read_views
from backend.core.note_file import NoteEncodingError, decode_note, split_note
from backend.core.paths import VaultPathConfig, VaultPathError, resolve_vault_path
from backend.core.ppt_format import (
    IMPORT_NOTE_TYPE,
    ImportNote,
    ImportNoteFormatError,
    SlideSection,
    parse_import_note,
)
from backend.core.profile_registry import ProfileRegistry
from backend.core.vault_indexer import (
    Indexer,
    IndexNotReadyError,
    extract_wikilinks,
)
from backend.services import ServiceKey

if TYPE_CHECKING:
    from backend.app_context import AppContext

log = logging.getLogger(__name__)

# --- limits of 04 3.1 and 3.5 (검토 필요 values) ----------------------------------

QUESTION_MAX_CHARS: Final = 4_000
EXPLICIT_NOTE_LIMIT: Final = 4
SEARCH_NOTE_LIMIT: Final = 8
SEARCH_TERM_LIMIT: Final = 12
SEARCH_TERM_MIN_CHARS: Final = 2
PROPERTY_KEY_LIMIT: Final = 40
LINEAGE_EDGE_LIMIT: Final = 20
BODY_BLOCK_LIMIT: Final = 12
BODY_CONTEXT_LINES: Final = 1
SLIDE_LIMIT: Final = 4
SLIDE_BLOCK_LIMIT: Final = 12
ID_TOKEN_MAX_CHARS: Final = 255  # id_pattern only runs on basenames this long (01)
LINEAGE_DEPTH: Final = 1

CONVERSATION_CHAR_LIMIT: Final = 400_000
CONVERSATION_TURN_LIMIT: Final = 30
TITLE_CHARS: Final = 80
DEFAULT_LIST_LIMIT: Final = 50

MARKDOWN_SUFFIX: Final = ".md"
RAW_PATH_FIELDS: Final = ("raw_path", "data_path")
GENERATED_BY_KEY: Final = "generated_by"
PROPERTY_VALUE_SEPARATOR: Final = ", "
SLIDE_FRAGMENT: Final = re.compile(r"slide-(\d+)")
_TERM_SEPARATORS: Final = re.compile(r"[\W_]+")
_TOKEN_EDGE_PUNCTUATION: Final = ".,;:!?()[]{}<>\"'`“”‘’「」『』"

# --- events (04 3.3) ---------------------------------------------------------------

EVENT_TEXT: Final = "text"
EVENT_CITATION: Final = "citation"
EVENT_DONE: Final = "done"
EVENT_ERROR: Final = "error"
EVENT_DISABLED: Final = "disabled"
EventType = Literal["text", "citation", "done", "error", "disabled"]

DisabledReason = Literal["no_api_key"]
DISABLED_REASON: Final[DisabledReason] = "no_api_key"
DoneStopReason = Literal["end_turn", "max_tokens"]
STOP_END_TURN: Final = "end_turn"
STOP_REFUSAL: Final = "refusal"
STOP_MAX_TOKENS: Final = "max_tokens"
TRUNCATED_STOP_REASONS: Final = frozenset(
    {STOP_MAX_TOKENS, "model_context_window_exceeded"}
)

# Local codes beside the 1.4 table (reported as design gaps).
CONVERSATION_NOT_FOUND: Final = "conversation_not_found"
INDEX_NOT_READY: Final = "index_not_ready"

Cancelled = Callable[[], Awaitable[bool]]
Badge = dict[str, object]


@dataclass(frozen=True)
class AssistantEvent:
    """One browser event: ``event: <type>`` and its ``data`` object."""

    type: EventType
    data: Mapping[str, object]

    def frame(self) -> bytes:
        """``event: <type>\\ndata: <one-line JSON>\\n\\n`` in UTF-8."""
        payload = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
        return f"event: {self.type}\ndata: {payload}\n\n".encode()


def disabled_event() -> AssistantEvent:
    return AssistantEvent(EVENT_DISABLED, {"reason": DISABLED_REASON})


def error_event(
    code: str,
    *,
    retryable: bool = False,
    discard_partial: bool = False,
    request_id: str | None = None,
) -> AssistantEvent:
    return AssistantEvent(
        EVENT_ERROR,
        {
            "code": code,
            "retryable": retryable,
            "discard_partial": discard_partial,
            "request_id": request_id,
        },
    )


# --- reading notes from the index ----------------------------------------------------


@dataclass(frozen=True)
class NoteInfo:
    """What the index knows about one note; badges and titles come from here."""

    path: str
    name: str
    type: str | None
    title: str | None
    generated_by: str | None
    properties: tuple[tuple[str, tuple[str, ...]], ...]

    @property
    def display_title(self) -> str:
        return self.title or self.name

    @property
    def excerpt_title(self) -> str:
        return note_title(self.display_title, self.type, self.generated_by)

    def raw_value(self) -> tuple[str, str] | None:
        """``(field, value)`` of the first ``raw_path`` or ``data_path`` property."""
        values = dict(self.properties)
        for name in RAW_PATH_FIELDS:
            found = values.get(name)
            if found:
                return name, found[0]
        return None


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _group_properties(
    rows: Iterable[tuple[str, str | None]],
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    grouped: dict[str, list[str]] = {}
    for key, text in rows:
        values = grouped.setdefault(key, [])
        if text is not None and text != "":
            values.append(text)
    return tuple((key, tuple(values)) for key, values in grouped.items() if values)


def read_note_text(paths: VaultPathConfig, path: str) -> str | None:
    """A note file's text, read the way the MCP reader reads it (04 3.1, 02 1.1).

    ``resolve_vault_path`` refuses dot folders (``.git``, ``.labsb``,
    ``.obsidian``, ``.trash``) and a symlink anywhere on the way;
    ``O_NOFOLLOW`` also refuses a final symlink swapped in after that check.
    ``None`` when the note cannot be read safely or is not UTF-8.
    """
    try:
        resolved = resolve_vault_path(path, purpose="read", config=paths)
        descriptor = os.open(resolved.abs_path, os.O_RDONLY | os.O_NOFOLLOW)
    except (VaultPathError, OSError):
        return None
    with open(descriptor, "rb") as handle:
        data = handle.read()
    try:
        return decode_note(data)
    except NoteEncodingError:
        return None


class NoteLookup:
    """Reads notes through the index views and the note files (never writes)."""

    def __init__(self, indexer: Indexer, notes_root: Path) -> None:
        self._indexer = indexer
        self._paths = VaultPathConfig(root=notes_root)

    @property
    def indexer(self) -> Indexer:
        return self._indexer

    def infos(self, paths: Iterable[str]) -> dict[str, NoteInfo]:
        """``NoteInfo`` of every path the index has as a note; others are absent."""
        wanted = sorted({_nfc(path) for path in paths})
        if not wanted:
            return {}
        placeholders, params = in_params("p", wanted)
        with read_views(self._indexer) as connection:
            notes = connection.execute(
                "SELECT note_id, path, name, type, title FROM notes"
                f" WHERE path IN ({placeholders})",
                params,
            ).fetchall()
            ids = [row[0] for row in notes]
            id_marks, id_params = in_params("n", ids)
            props = connection.execute(
                f"SELECT note_id, key, text FROM props WHERE note_id IN ({id_marks})",
                id_params,
            ).fetchall()
        by_note: dict[int, list[tuple[str, str | None]]] = {}
        for note_id, key, text in props:
            by_note.setdefault(int(note_id), []).append((str(key), text))
        found: dict[str, NoteInfo] = {}
        for note_id, path, name, note_type, title in notes:
            properties = _group_properties(by_note.get(int(note_id), []))
            generated = dict(properties).get(GENERATED_BY_KEY)
            found[path] = NoteInfo(
                path=path,
                name=name,
                type=note_type,
                title=title,
                generated_by=generated[0] if generated else None,
                properties=properties,
            )
        return found

    def read_text(self, path: str) -> str | None:
        """The note's text, or ``None`` when it cannot be read (``read_note_text``)."""
        return read_note_text(self._paths, path)

    def import_note(self, path: str) -> ImportNote | None:
        """The parsed PPT import note, or ``None`` when it is not a valid one."""
        text = self.read_text(path)
        if text is None:
            return None
        try:
            return parse_import_note(text)
        except ImportNoteFormatError:
            return None


# --- retrieval (04 3.1) ---------------------------------------------------------------


def question_terms(question: str) -> list[str]:
    """NFKC lower-case tokens of 2+ characters split at blanks and punctuation."""
    terms: list[str] = []
    for token in _TERM_SEPARATORS.split(_fold(question)):
        if len(token) >= SEARCH_TERM_MIN_CHARS and token not in terms:
            terms.append(token)
        if len(terms) == SEARCH_TERM_LIMIT:
            break
    return terms


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def _matched_terms(text: str, terms: Sequence[str]) -> int:
    folded = _fold(text)
    return sum(1 for term in terms if term in folded)


def _id_tokens(question: str) -> list[str]:
    tokens = (token.strip(_TOKEN_EDGE_PUNCTUATION) for token in question.split())
    return [token for token in tokens if 0 < len(token) <= ID_TOKEN_MAX_CHARS]


def body_blocks(body: str, terms: Sequence[str]) -> list[str]:
    """Matching lines with one line around them; a short body is sent whole."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if len(lines) > BODY_BLOCK_LIMIT:
        hits = [
            index for index, line in enumerate(lines) if _matched_terms(line, terms)
        ]
        if hits:
            keep = sorted(
                {
                    near
                    for index in hits
                    for near in range(
                        index - BODY_CONTEXT_LINES, index + BODY_CONTEXT_LINES + 1
                    )
                    if 0 <= near < len(lines)
                }
            )
            lines = [lines[index] for index in keep]
    return split_blocks("\n".join(lines))[:BODY_BLOCK_LIMIT]


def _slide_text(slide: SlideSection) -> str:
    """Slide text and speaker notes joined by a line break (``SlideInput.text``)."""
    return f"{slide.text}\n{slide.notes}" if slide.notes else slide.text


def chosen_slides(note: ImportNote, terms: Sequence[str]) -> list[SlideSection]:
    """Up to four slides with the most matching terms, in slide order.

    When no slide matches (the deck was found by its title or named in the
    question), the first slides are taken.
    """
    scored = [
        (_matched_terms(_slide_text(slide), terms), slide) for slide in note.slides
    ]
    matching = [item for item in scored if item[0] > 0]
    if not matching:
        return list(note.slides[:SLIDE_LIMIT])
    best = sorted(matching, key=lambda item: (-item[0], item[1].number))[:SLIDE_LIMIT]
    return sorted((slide for _, slide in best), key=lambda slide: slide.number)


def property_lines(info: NoteInfo) -> list[str]:
    """``key: value`` lines of the first 40 keys; list items joined by commas.

    Each key stays one block of block size: a longer line is cut (``cap_block``).
    """
    return [
        cap_block(f"{key}: {PROPERTY_VALUE_SEPARATOR.join(values)}")
        for key, values in info.properties[:PROPERTY_KEY_LIMIT]
    ]


def lineage_line(relation: str, node_type: str, name: str, via: str) -> str:
    """``parent (sample): S-1, via sample``, one block of block size at most."""
    return cap_block(f"{relation} ({node_type}): {name}, via {via}")


class AssistantRetriever:
    """Picks the excerpts of one turn (04 3.1); reads the index and note files."""

    def __init__(self, lookup: NoteLookup, registry: ProfileRegistry) -> None:
        self._lookup = lookup
        self._registry = registry

    @property
    def lookup(self) -> NoteLookup:
        return self._lookup

    def retrieve(self, question: str) -> list[Excerpt]:
        """Excerpts in send order, cut to the 40,000-character turn budget."""
        terms = question_terms(question)
        explicit = self._explicit_paths(question)
        found = self._search_paths(terms, exclude=explicit)
        paths = explicit + found
        infos = self._lookup.infos(paths)
        lineage = self._lineage_service()
        excerpts: list[Excerpt] = []
        for path in paths:
            info = infos.get(path)
            if info is not None:
                excerpts.extend(self._note_excerpts(info, terms, lineage))
        return fit_excerpts(excerpts)

    # --- which notes ---------------------------------------------------------------

    def _explicit_paths(self, question: str) -> list[str]:
        """``[[name]]`` links first, then tokens that match an ``id_pattern``."""
        indexer = self._lookup.indexer
        paths: list[str] = []
        for link in extract_wikilinks(question):
            self._add_unique(paths, indexer.resolve_link(link.target).path)
        patterns = [pattern for _, pattern in self._registry.id_patterns()]
        for token in _id_tokens(question):
            if any(pattern.fullmatch(token) for pattern in patterns):
                matches = indexer.find_by_name(token)
                self._add_unique(paths, matches[0] if len(matches) == 1 else None)
        return paths[:EXPLICIT_NOTE_LIMIT]

    @staticmethod
    def _add_unique(paths: list[str], path: str | None) -> None:
        if path and path.endswith(MARKDOWN_SUFFIX) and path not in paths:
            paths.append(path)

    def _search_paths(
        self, terms: Sequence[str], *, exclude: Sequence[str]
    ) -> list[str]:
        if not terms:
            return []
        result = self._lookup.indexer.search(
            " ".join(terms),
            mode="any",
            limit=SEARCH_NOTE_LIMIT + len(exclude),
        )
        paths = [
            hit.path
            for hit in result.hits
            if hit.path.endswith(MARKDOWN_SUFFIX) and hit.path not in exclude
        ]
        return paths[:SEARCH_NOTE_LIMIT]

    def _lineage_service(self) -> LineageService | None:
        if self._registry.active_id() is None:
            return None
        return LineageService(self._lookup.indexer, self._registry)

    # --- what of each note -----------------------------------------------------------

    def _note_excerpts(
        self,
        info: NoteInfo,
        terms: Sequence[str],
        lineage: LineageService | None,
    ) -> list[Excerpt]:
        excerpts: list[Excerpt] = []
        props = property_lines(info)
        if props:
            excerpts.append(
                Excerpt(
                    source=excerpt_source(info.path, "props"),
                    title=info.excerpt_title,
                    blocks=props,
                )
            )
        neighbours = self._lineage_lines(info.path, lineage)
        if neighbours:
            excerpts.append(
                Excerpt(
                    source=excerpt_source(info.path, "lineage"),
                    title=info.excerpt_title,
                    blocks=neighbours,
                )
            )
        excerpts.extend(self._content_excerpts(info, terms))
        return excerpts

    @staticmethod
    def _lineage_lines(path: str, lineage: LineageService | None) -> list[str]:
        """``parent (sample): S-1, via sample`` lines of the depth-1 neighbours."""
        if lineage is None:
            return []
        graph = lineage.trace(path, "both", LINEAGE_DEPTH).graph
        nodes = {node.path: node for node in graph.nodes}
        lines: list[str] = []
        for edge in graph.edges:
            if edge.target == path and edge.source in nodes:
                relation, other = "parent", nodes[edge.source]
            elif edge.source == path and edge.target in nodes:
                relation, other = "child", nodes[edge.target]
            else:
                continue
            lines.append(lineage_line(relation, other.type, other.name, edge.field))
        return lines[:LINEAGE_EDGE_LIMIT]

    def _content_excerpts(self, info: NoteInfo, terms: Sequence[str]) -> list[Excerpt]:
        text = self._lookup.read_text(info.path)
        if text is None:
            return []
        if info.type == IMPORT_NOTE_TYPE:
            deck = self._slide_excerpts(info, text, terms)
            if deck is not None:
                return deck
        blocks = body_blocks(split_note(text).body, terms)
        if not blocks:
            return []
        return [
            Excerpt(
                source=excerpt_source(info.path),
                title=info.excerpt_title,
                blocks=blocks,
            )
        ]

    @staticmethod
    def _slide_excerpts(
        info: NoteInfo, text: str, terms: Sequence[str]
    ) -> list[Excerpt] | None:
        """Slide excerpts of an import note; ``None`` when it does not parse."""
        try:
            note = parse_import_note(text)
        except ImportNoteFormatError:
            return None
        excerpts: list[Excerpt] = []
        for slide in chosen_slides(note, terms):
            blocks = split_blocks(_slide_text(slide))[:SLIDE_BLOCK_LIMIT]
            if blocks:
                excerpts.append(
                    Excerpt(
                        source=slide_source(info.path, slide.number),
                        title=slide_title(
                            note.deck_name, slide.number, info.generated_by
                        ),
                        blocks=blocks,
                    )
                )
        return excerpts


# --- badges (04 3.4) ------------------------------------------------------------------


def note_badge(info: NoteInfo) -> Badge:
    return {
        "kind": "note",
        "path": info.path,
        "name": info.name,
        "title": info.display_title,
        "note_type": info.type,
    }


def slide_badge(info: NoteInfo, slide_number: int, note: ImportNote | None) -> Badge:
    slide = None
    if note is not None:
        slide = next((s for s in note.slides if s.number == slide_number), None)
    return {
        "kind": "slide",
        "path": info.path,
        "deck": note.deck_name if note is not None else info.name,
        "slide_number": slide_number,
        "image_path": slide.image if slide is not None else None,
    }


def raw_path_badge(info: NoteInfo) -> Badge | None:
    raw = info.raw_value()
    if raw is None:
        return None
    name, value = raw
    return {"kind": "raw_path", "path": info.path, "field": name, "value": value}


class BadgeMaker:
    """Badges for citation sources that this conversation really sent."""

    def __init__(self, lookup: NoteLookup, sent_sources: Iterable[str]) -> None:
        self._lookup = lookup
        self._sent = frozenset(sent_sources)
        self._cache: dict[str, list[Badge] | None] = {}

    def badges(self, source: str) -> list[Badge] | None:
        """The badges of ``source``; ``None`` when the citation must be dropped."""
        if source not in self._cache:
            self._cache[source] = self._build(source)
        return self._cache[source]

    def _build(self, source: str) -> list[Badge] | None:
        if source not in self._sent:
            return None
        parts = split_source(source)
        if parts is None:
            return None
        path, fragment = parts
        info = self._lookup.infos([path]).get(path)
        if info is None:
            return None
        slide = SLIDE_FRAGMENT.fullmatch(fragment or "")
        if slide is not None:
            number = int(slide.group(1))
            first = slide_badge(info, number, self._lookup.import_note(path))
        else:
            first = note_badge(info)
        raw = raw_path_badge(info)
        return [first] if raw is None else [first, raw]


def sent_sources(contents: Iterable[Sequence[Mapping[str, Any]]]) -> set[str]:
    """Every ``search_result`` source in the given user turn contents."""
    return {
        str(block["source"])
        for content in contents
        for block in content
        if block.get("type") == "search_result" and "source" in block
    }


def mark_missing(display: Mapping[str, Any], present: Iterable[str]) -> dict[str, Any]:
    """A copy of ``display_json`` whose badges of vanished notes carry ``missing``."""
    known = set(present)
    segments = []
    for segment in display.get("segments", []):
        citations = []
        for citation in segment.get("citations", []):
            badges = [
                {**badge, "missing": True} if badge.get("path") not in known else badge
                for badge in citation.get("badges", [])
            ]
            citations.append({**citation, "badges": badges})
        segments.append({**segment, "citations": citations})
    return {**display, "segments": segments}


def badge_paths(display: Mapping[str, Any]) -> set[str]:
    return {
        str(badge["path"])
        for segment in display.get("segments", [])
        for citation in segment.get("citations", [])
        for badge in citation.get("badges", [])
        if "path" in badge
    }


# --- conversation storage (04 3.5) ----------------------------------------------------


class ConversationStoreUnavailableError(RuntimeError):
    """``app.sqlite`` does not exist yet (the vault is not ready)."""


class ConversationNotFoundError(LookupError):
    def __init__(self, conversation_id: str) -> None:
        super().__init__(conversation_id)
        self.conversation_id = conversation_id


@dataclass(frozen=True)
class StoredTurn:
    seq: int
    question: str
    user_content_json: str
    assistant_content_json: str
    display_json: str
    stop_reason: str
    usage_json: str
    created_at: str

    @property
    def sent_chars(self) -> int:
        return len(self.user_content_json) + len(self.assistant_content_json)

    def messages(self) -> list[dict[str, Any]]:
        """The stored user and assistant turns, unchanged, for the next request."""
        return [
            {"role": "user", "content": json.loads(self.user_content_json)},
            {"role": "assistant", "content": json.loads(self.assistant_content_json)},
        ]


@dataclass(frozen=True)
class StoredConversation:
    id: str
    title: str
    model: str
    prompt_version: str
    created_at: str
    updated_at: str
    turns: tuple[StoredTurn, ...] = ()

    def stale(self, model: str) -> bool:
        return self.model != model or self.prompt_version != PROMPT_VERSION


@dataclass(frozen=True)
class ConversationSummary:
    id: str
    title: str
    updated_at: str
    turns: int

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "updated_at": self.updated_at,
            "turns": self.turns,
        }


@dataclass(frozen=True)
class NewTurn:
    """A finished turn as it is stored (only on ``done``)."""

    question: str
    user_content: list[dict[str, Any]]
    assistant_content: list[dict[str, Any]]
    display: dict[str, Any]
    stop_reason: str
    usage: dict[str, int]


def _dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _timestamp() -> str:
    return now_local().isoformat()


_TURN_COLUMNS: Final = (
    "seq, question, user_content_json, assistant_content_json, display_json,"
    " stop_reason, usage_json, created_at"
)


def _connect(db_path: Path) -> sqlite3.Connection:
    """``app.sqlite`` with foreign keys on, so deleting a conversation drops its
    turns. Opened here rather than through ``vault_state``, whose import graph
    holds Git (04 1.1)."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


class ConversationStore:
    """The ``assistant_conversations`` and ``assistant_turns`` tables."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """One connection per operation (foreign keys on), committed on success."""
        if not self._db_path.is_file():
            raise ConversationStoreUnavailableError(str(self._db_path))
        with closing(_connect(self._db_path)) as conn:
            with conn:
                yield conn

    def summaries(
        self, limit: int, offset: int
    ) -> tuple[list[ConversationSummary], int]:
        """Newest first, with the turn count; the total counts every conversation."""
        with self._transaction() as conn:
            total = conn.execute("SELECT COUNT(*) FROM assistant_conversations")
            count = int(total.fetchone()[0])
            rows = conn.execute(
                "SELECT c.id, c.title, c.updated_at,"
                " (SELECT COUNT(*) FROM assistant_turns t"
                "  WHERE t.conversation_id = c.id)"
                " FROM assistant_conversations c"
                " ORDER BY c.updated_at DESC, c.id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [ConversationSummary(*row) for row in rows], count

    def get(self, conversation_id: str) -> StoredConversation | None:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT id, title, model, prompt_version, created_at, updated_at"
                " FROM assistant_conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
            if row is None:
                return None
            turns = conn.execute(
                f"SELECT {_TURN_COLUMNS} FROM assistant_turns"
                " WHERE conversation_id = ? ORDER BY seq",
                (conversation_id,),
            ).fetchall()
        return StoredConversation(*row, turns=tuple(StoredTurn(*t) for t in turns))

    def delete(self, conversation_id: str) -> bool:
        with self._transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM assistant_conversations WHERE id = ?", (conversation_id,)
            )
        return cursor.rowcount > 0

    def save_turn(
        self,
        conversation_id: str | None,
        turn: NewTurn,
        *,
        model: str,
    ) -> tuple[str, int]:
        """Store the question and answer in one transaction: ``(id, seq)``.

        Without an id the conversation row is created with this first turn.
        """
        now = _timestamp()
        with self._transaction() as conn:
            if conversation_id is None:
                conversation_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT INTO assistant_conversations"
                    " (id, title, model, prompt_version, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        conversation_id,
                        turn.question[:TITLE_CHARS],
                        model,
                        PROMPT_VERSION,
                        now,
                        now,
                    ),
                )
            else:
                updated = conn.execute(
                    "UPDATE assistant_conversations SET updated_at = ? WHERE id = ?",
                    (now, conversation_id),
                )
                if updated.rowcount == 0:
                    raise ConversationNotFoundError(conversation_id)
            last = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM assistant_turns"
                " WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()[0]
            seq = int(last) + 1
            conn.execute(
                f"INSERT INTO assistant_turns (conversation_id, {_TURN_COLUMNS})"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    seq,
                    turn.question,
                    _dumps(turn.user_content),
                    _dumps(turn.assistant_content),
                    _dumps(turn.display),
                    turn.stop_reason,
                    _dumps(turn.usage),
                    now,
                ),
            )
        return conversation_id, seq


# --- the service ----------------------------------------------------------------------


class _Busy(Exception):
    pass


@dataclass
class _Answer:
    """The display of one answer as it streams (``display_json``)."""

    segments: list[dict[str, Any]] = field(default_factory=list)

    def _segment(self, seg: int) -> dict[str, Any]:
        while len(self.segments) <= seg:
            self.segments.append({"text": "", "citations": []})
        return self.segments[seg]

    def add_text(self, seg: int, text: str) -> None:
        self._segment(seg)["text"] += text

    def add_citation(self, seg: int, cited_text: str, badges: list[Badge]) -> None:
        self._segment(seg)["citations"].append(
            {"cited_text": cited_text, "badges": badges}
        )

    def display(self) -> dict[str, Any]:
        return {"segments": self.segments}


@dataclass(frozen=True)
class _Prepared:
    """Everything a turn needs before the model is called."""

    conversation_id: str | None
    model: str
    question: str
    user_content: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    badges: BadgeMaker


RetrieverSource = Callable[[], AssistantRetriever | None]


class AssistantService:
    """Q&A turns, conversation storage and badges (04 3.3–3.5)."""

    def __init__(
        self,
        *,
        claude: Callable[[], ClaudeService],
        store: ConversationStore,
        retriever: RetrieverSource,
    ) -> None:
        self._claude = claude
        self._store = store
        self._retriever = retriever
        self._active: set[str] = set()
        self._lock = threading.Lock()

    # --- local data -------------------------------------------------------------------

    def list_conversations(
        self, limit: int = DEFAULT_LIST_LIMIT, offset: int = 0
    ) -> tuple[list[ConversationSummary], int]:
        return self._store.summaries(limit, offset)

    def conversation(self, conversation_id: str) -> dict[str, object] | None:
        """The 05 3.11 conversation, badges of notes gone from the index marked."""
        stored = self._store.get(conversation_id)
        if stored is None:
            return None
        displays = [json.loads(turn.display_json) for turn in stored.turns]
        present = self._present_paths(set().union(*map(badge_paths, displays)))
        return {
            "id": stored.id,
            "title": stored.title,
            "model": stored.model,
            "prompt_version": stored.prompt_version,
            "created_at": stored.created_at,
            "updated_at": stored.updated_at,
            "stale": stored.stale(self._claude().model),
            "turns": [
                {
                    "seq": turn.seq,
                    "question": turn.question,
                    "display": (
                        mark_missing(display, present)
                        if present is not None
                        else display
                    ),
                    "stop_reason": turn.stop_reason,
                    "created_at": turn.created_at,
                }
                for turn, display in zip(stored.turns, displays, strict=True)
            ],
        }

    def _present_paths(self, paths: set[str]) -> set[str] | None:
        """Paths still in the index; ``None`` while the index cannot be read."""
        retriever = self._retriever()
        if retriever is None:
            return None
        try:
            return set(retriever.lookup.infos(paths))
        except IndexNotReadyError:
            return None

    def delete_conversation(self, conversation_id: str) -> bool:
        return self._store.delete(conversation_id)

    # --- one turn ---------------------------------------------------------------------

    async def ask(
        self,
        conversation_id: str | None,
        question: str,
        *,
        cancelled: Cancelled | None = None,
    ) -> AsyncGenerator[AssistantEvent, None]:
        """Stream one turn; the last event is ``done``, ``error`` or ``disabled``.

        ``cancelled`` is polled between model events (the browser went away):
        when it answers ``True`` the model stream is closed and nothing is saved.
        """
        if not 1 <= len(question) <= QUESTION_MAX_CHARS:
            raise ValueError("the question must have 1 to 4,000 characters")
        claude = self._claude()
        if not claude.enabled:
            yield disabled_event()
            return
        try:
            self._claim(conversation_id)
        except _Busy:
            yield error_event(ClaudeErrorCode.CONVERSATION_BUSY)
            return
        turn = self._turn(claude, conversation_id, question, cancelled)
        try:
            async with aclosing(turn):
                async for event in turn:
                    yield event
        finally:
            self._release(conversation_id)

    def _claim(self, conversation_id: str | None) -> None:
        if conversation_id is None:
            return
        with self._lock:
            if conversation_id in self._active:
                raise _Busy()
            self._active.add(conversation_id)

    def _release(self, conversation_id: str | None) -> None:
        if conversation_id is None:
            return
        with self._lock:
            self._active.discard(conversation_id)

    async def _turn(
        self,
        claude: ClaudeService,
        conversation_id: str | None,
        question: str,
        cancelled: Cancelled | None,
    ) -> AsyncGenerator[AssistantEvent, None]:
        try:
            prepared = await anyio.to_thread.run_sync(
                self._prepare, claude.model, conversation_id, question
            )
        except _PrepareRefused as refusal:
            yield error_event(refusal.code, retryable=refusal.retryable)
            return
        except Exception:
            log.exception("assistant turn could not be prepared")
            yield error_event(ClaudeErrorCode.INTERNAL)
            return
        events = self._stream(claude, prepared, cancelled)
        async with aclosing(events):
            async for event in events:
                yield event

    def _prepare(
        self, model: str, conversation_id: str | None, question: str
    ) -> _Prepared:
        """History, retrieval and the local checks of 3.1 and 3.5 (in a thread)."""
        stored: StoredConversation | None = None
        if conversation_id is not None:
            stored = self._store.get(conversation_id)
            if stored is None:
                raise _PrepareRefused(CONVERSATION_NOT_FOUND)
            if stored.stale(model):
                raise _PrepareRefused(ClaudeErrorCode.CONVERSATION_STALE)
        turns = stored.turns if stored is not None else ()
        if len(turns) >= CONVERSATION_TURN_LIMIT:
            raise _PrepareRefused(ClaudeErrorCode.CONVERSATION_TOO_LONG)
        retriever = self._retriever()
        if retriever is None:
            raise _PrepareRefused(INDEX_NOT_READY, retryable=True)
        try:
            excerpts = retriever.retrieve(question)
        except IndexNotReadyError:
            raise _PrepareRefused(INDEX_NOT_READY, retryable=True) from None
        user_content = question_content(excerpts, question)
        history_chars = sum(turn.sent_chars for turn in turns)
        if history_chars + len(_dumps(user_content)) > CONVERSATION_CHAR_LIMIT:
            raise _PrepareRefused(ClaudeErrorCode.CONVERSATION_TOO_LONG)
        messages = [message for turn in turns for message in turn.messages()]
        messages.append({"role": "user", "content": user_content})
        earlier = [json.loads(turn.user_content_json) for turn in turns]
        sources = sent_sources([*earlier, user_content])
        return _Prepared(
            conversation_id=conversation_id,
            model=model,
            question=question,
            user_content=user_content,
            messages=messages,
            badges=BadgeMaker(retriever.lookup, sources),
        )

    async def _stream(
        self,
        claude: ClaudeService,
        prepared: _Prepared,
        cancelled: Cancelled | None,
    ) -> AsyncGenerator[AssistantEvent, None]:
        answer = _Answer()
        stream = claude.stream_answer(prepared.messages)
        try:
            async for item in stream:
                if cancelled is not None and await cancelled():
                    return
                if isinstance(item, ClaudeTextEvent):
                    answer.add_text(item.seg, item.text)
                    yield AssistantEvent(
                        EVENT_TEXT, {"seg": item.seg, "text": item.text}
                    )
                elif isinstance(item, ClaudeCitationEvent):
                    event = await self._citation(prepared.badges, answer, item)
                    if event is not None:
                        yield event
                elif isinstance(item, ClaudeFinalEvent):
                    yield await self._finish(prepared, answer, item, cancelled)
                    return
        except ClaudeError as error:
            yield self._claude_error(error)
            return
        except Exception:
            log.exception("assistant turn failed")
            yield error_event(ClaudeErrorCode.INTERNAL)
            return
        finally:
            await _close(stream)
        yield error_event(ClaudeErrorCode.INTERNAL)

    @staticmethod
    async def _citation(
        badges: BadgeMaker, answer: _Answer, citation: ClaudeCitationEvent
    ) -> AssistantEvent | None:
        made = await anyio.to_thread.run_sync(badges.badges, citation.source)
        if made is None:
            log.warning(
                "assistant citation dropped: its source was not sent in this "
                "conversation (segment %d)",
                citation.seg,
            )
            return None
        answer.add_citation(citation.seg, citation.cited_text, made)
        return AssistantEvent(
            EVENT_CITATION,
            {"seg": citation.seg, "cited_text": citation.cited_text, "badges": made},
        )

    async def _finish(
        self,
        prepared: _Prepared,
        answer: _Answer,
        final: ClaudeFinalEvent,
        cancelled: Cancelled | None,
    ) -> AssistantEvent:
        stop = final.stop_reason
        if stop == STOP_REFUSAL:
            return error_event(
                ClaudeErrorCode.REFUSED,
                discard_partial=True,
                request_id=final.request_id,
            )
        if stop != STOP_END_TURN and stop not in TRUNCATED_STOP_REASONS:
            log.warning("assistant answer ended with stop_reason=%s", stop)
            return error_event(ClaudeErrorCode.INTERNAL, request_id=final.request_id)
        if cancelled is not None and await cancelled():
            return error_event(ClaudeErrorCode.INTERNAL, request_id=final.request_id)
        done_reason: DoneStopReason = (
            STOP_END_TURN if stop == STOP_END_TURN else STOP_MAX_TOKENS
        )
        usage = final.usage.model_dump()
        turn = NewTurn(
            question=prepared.question,
            user_content=prepared.user_content,
            assistant_content=final.content,
            display=answer.display(),
            stop_reason=done_reason,
            usage=usage,
        )
        try:
            conversation_id, seq = await anyio.to_thread.run_sync(
                self._save, prepared, turn
            )
        except ConversationNotFoundError:
            return error_event(CONVERSATION_NOT_FOUND, request_id=final.request_id)
        return AssistantEvent(
            EVENT_DONE,
            {
                "conversation_id": conversation_id,
                "turn": seq,
                "stop_reason": done_reason,
                "usage": usage,
            },
        )

    def _save(self, prepared: _Prepared, turn: NewTurn) -> tuple[str, int]:
        return self._store.save_turn(
            prepared.conversation_id, turn, model=prepared.model
        )

    @staticmethod
    def _claude_error(error: ClaudeError) -> AssistantEvent:
        if error.code == ClaudeErrorCode.DISABLED:
            return disabled_event()
        return error_event(
            error.code, retryable=error.retryable, request_id=error.request_id
        )


class _PrepareRefused(Exception):
    """A local check of 3.1 or 3.5 refused the turn before the model call."""

    def __init__(self, code: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = str(code)
        self.retryable = retryable


async def _close(stream: AsyncIterator[Any]) -> None:
    """Close the model stream so the HTTP response to the API is released."""
    aclose = getattr(stream, "aclose", None)
    if aclose is not None:
        await aclose()


# --- installation ---------------------------------------------------------------------


def _retriever_of(ctx: AppContext) -> AssistantRetriever | None:
    indexer = ctx.indexer
    if indexer is None or indexer.status != "ready":
        return None
    lookup = NoteLookup(indexer, ctx.vault_state.vault_path)
    return AssistantRetriever(lookup, ctx.registry)


def build_service(ctx: AppContext) -> AssistantService:
    """The service over this app's ``app.sqlite``, index and ``ClaudeService``."""
    return AssistantService(
        claude=lambda: ctx.claude,
        store=ConversationStore(ctx.vault_state.app_db_path),
        retriever=lambda: _retriever_of(ctx),
    )


ASSISTANT: Final = ServiceKey("assistant", AssistantService)


def install(ctx: AppContext) -> None:
    """Service installer: register the assistant (works before the vault is ready)."""
    ctx.services.register(ASSISTANT, build_service(ctx))
