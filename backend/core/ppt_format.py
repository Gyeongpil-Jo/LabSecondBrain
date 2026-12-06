"""Text formats of the PPT pipeline (docs 03 4.5, 5.3, 5.6). Pure functions only.

Three machine-owned note kinds live here: the PPT import note, the link candidate
file and the PPT knowledge note. For each there is a model, a builder that writes
the exact text, a parser that reads it back (``parse(build(x)) == x``) and the
variables for its core template in ``backend/core_templates``. The template and
the builder produce the same bytes; ``test_core_templates.py`` holds them
together. Nothing here opens a file: callers render, check and write through
``KnapRunner``, ``check_rendered`` and ``VaultWriter`` (D-03, D-14).

The stamp keys ``generated_by`` and ``body_sha256`` are never written here:
``VaultWriter`` appends them (02 chapter 4) and the parsers ignore them.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final

from backend.core.note_file import (
    UNCERTAIN,
    NoteProperty,
    ParsedNote,
    is_empty_value,
    parse_note,
)
from backend.core.paths import safe_filename
from backend.plugin_api import JsonValue

__all__ = [
    "CANDIDATE_KEYS",
    "CANDIDATE_TYPE",
    "DECISIONS",
    "IMPORT_NOTE_KEYS",
    "IMPORT_NOTE_TYPE",
    "KNOWLEDGE_NOTE_KEYS",
    "KNOWLEDGE_NOTE_TYPE",
    "LINK_METHODS",
    "SLIDE_HEADING",
    "TRACK_B_STATUSES",
    "CandidateFormatError",
    "CandidateRecord",
    "ImportFrontmatter",
    "ImportNote",
    "ImportNoteFormatError",
    "KnowledgeEntry",
    "KnowledgeNote",
    "KnowledgeNoteFormatError",
    "PptFormatError",
    "SlideSection",
    "build_import_note",
    "build_knowledge_note",
    "candidate_name",
    "candidate_values",
    "candidate_variables",
    "code_span",
    "fence_for",
    "import_note_values",
    "import_note_variables",
    "knowledge_note_values",
    "knowledge_note_variables",
    "parse_import_note",
    "parse_knowledge_note",
    "read_candidate",
    "serialise_candidate",
    "slide_image_path",
    "slide_label",
    "validate_candidate",
]

# --- names ----------------------------------------------------------------------------

IMPORT_NOTE_TYPE: Final = "ppt_import"
CANDIDATE_TYPE: Final = "ppt_link_candidate"
KNOWLEDGE_NOTE_TYPE: Final = "ppt_knowledge"
TYPE_KEY: Final = "type"

DECISIONS: Final = ("pending", "approved", "rejected")
LINK_METHODS: Final = ("explicit_link", "direct_quote", "llm_inferred")
TRACK_B_STATUSES: Final = ("not_run", "disabled", "done", "incomplete")

IMPORT_NOTE_KEYS: Final = (
    "title",
    "project",
    "target",
    "source_path",
    "source_sha256",
    "content_hash",
    "slide_count",
    "hidden_slides",
    "slides_rendered",
    "render_error",
    "source_missing",
    "slide_hashes",
)
CANDIDATE_KEYS: Final = (
    "decision",
    "link_method",
    "slide_number",
    "evidence_sentence",
    "target_note",
    "reason",
    "confidence",
    "invalidated",
    "slide_hash",
    "source_path",
    "source_sha256",
    "content_hash",
)
KNOWLEDGE_NOTE_KEYS: Final = (
    "title",
    "import_note",
    "source_path",
    "source_sha256",
    "content_hash",
    "links",
    "link_count",
    "track_b_status",
    "track_b_content_hash",
)

# The declared reading types of 02 2.2 for each format.
_IMPORT_TYPES: Final = {
    "title": "text",
    "project": "text",
    "target": "link",
    "source_path": "path",
    "source_sha256": "text",
    "content_hash": "text",
    "slide_count": "number",
    "hidden_slides": "list",
    "slides_rendered": "bool",
    "render_error": "text",
    "source_missing": "bool",
    "slide_hashes": "list",
}
_CANDIDATE_TYPES: Final = {
    "decision": "enum",
    "link_method": "enum",
    "slide_number": "number",
    "evidence_sentence": "text",
    "target_note": "text",
    "reason": "text",
    "confidence": "number",
    "invalidated": "bool",
    "slide_hash": "text",
    "source_path": "path",
    "source_sha256": "text",
    "content_hash": "text",
}
_KNOWLEDGE_TYPES: Final = {
    "title": "text",
    "import_note": "link",
    "source_path": "path",
    "source_sha256": "text",
    "content_hash": "text",
    "links": "link_list",
    "link_count": "number",
    "track_b_status": "enum",
    "track_b_content_hash": "text",
}

# --- lexical constants ----------------------------------------------------------------

SLIDE_HEADING: Final = re.compile(r"^## Slide (\d{2,})$")
SLIDE_LABEL_WIDTH: Final = 2
FIRST_SLIDE: Final = 1
SLIDE_IMAGES_FOLDER: Final = "PPT_Imports"
SLIDE_IMAGE_PREFIX: Final = "slide-"
SLIDE_IMAGE_SUFFIX: Final = ".png"
IMPORT_SUFFIX: Final = ".import"

HIDDEN_SLIDE_CALLOUT: Final = "> [!note] 숨김 슬라이드"
TEXT_HEADING: Final = "### 텍스트"
NOTES_HEADING: Final = "### 발표자 노트"
FENCE_INFO: Final = "text"
MIN_FENCE_LENGTH: Final = 3
BACKTICK: Final = "`"
CODE_SPAN_PAD: Final = " "

CANDIDATE_HEADING: Final = "# 연결 후보: {deck} · Slide {label}"
CANDIDATE_TARGET_LINE: Final = "- 대상: {span}"
CANDIDATE_EVIDENCE_LINE: Final = "- 근거 문장: {span}"
CANDIDATE_REASON_LINE: Final = "- 이유(모델 출력): {span}"
CANDIDATE_PART_MAX_BYTES: Final = 60
CANDIDATE_ID_LENGTH: Final = 8
CANDIDATE_SLIDE_PREFIX: Final = "s"

KNOWLEDGE_HEADING_SUFFIX: Final = ": 지식 연결"
KNOWLEDGE_SLIDE_LINE: Final = "- 근거 슬라이드: "
KNOWLEDGE_EVIDENCE_LINE: Final = "- 근거 문장: "
KNOWLEDGE_METHOD_LINE: Final = "- 연결 방식: "
KNOWLEDGE_SOURCE_LINE: Final = "- 원본 SHA256: "
KNOWLEDGE_STALE_LINE: Final = "- 상태: 근거 슬라이드가 바뀜"

SLIDE_HASH_LENGTH: Final = 16
SHA256_LENGTH: Final = 64
_SLIDE_HASH: Final = re.compile(rf"[0-9a-f]{{{SLIDE_HASH_LENGTH}}}")
_SHA256: Final = re.compile(rf"[0-9a-f]{{{SHA256_LENGTH}}}")
_LINK_FORBIDDEN: Final = frozenset("[]|#^")
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_WHITESPACE_RUN: Final = re.compile(r"\s+")
_BACKTICK_RUN: Final = re.compile(r"`+")
_EMBED_LINE: Final = re.compile(r"^!\[\[([^\[\]|#^\n]+)\]\]$")
_FENCE_OPEN: Final = re.compile(rf"^(`{{{MIN_FENCE_LENGTH},}}){FENCE_INFO}$")
_KNOWLEDGE_SECTION: Final = re.compile(r"^## Slide (\d{2,}) → \[\[([^\[\]|#^\n]+)\]\]$")
_KNOWLEDGE_METHOD: Final = re.compile(r"^(\w+)(?: (`.+`))?$")

# knap's ``yaml`` filter escapes these on top of JSON (checked against knap 0.6.0).
_KNAP_EXTRA_ESCAPES: Final = re.compile(r"[\x7f-\x9f\u2028\u2029]")
_LINE_BREAKS: Final = re.compile(r"\r\n|\r|\x0b")
JS_MIN_POSITIONAL: Final = 1e-6
JS_EXPONENT_LIMIT: Final = 1e21
LF: Final = "\n"
CRLF: Final = "\r\n"


# --- errors ---------------------------------------------------------------------------


class PptFormatError(ValueError):
    """A model or a file does not follow its 03 format; ``reason`` says why."""

    code: str = "ppt_format_invalid"

    def __init__(self, reason: str, key: str | None = None) -> None:
        super().__init__(reason if key is None else f"{reason}: {key}")
        self.reason = reason
        self.key = key


class ImportNoteFormatError(PptFormatError):
    """The import note is broken (03 4.5): the deck is left out of the sync."""

    code = "import_note_invalid"


class CandidateFormatError(PptFormatError):
    """A candidate that is not applied and is reported by the audit (03 5.5)."""

    code = "candidate_invalid"


class KnowledgeNoteFormatError(PptFormatError):
    code = "knowledge_note_invalid"


# --- small shared helpers -------------------------------------------------------------


def slide_label(number: int) -> str:
    """``07`` for 7, ``100`` for 100: at least two digits (D-16, 03 4.3)."""
    if isinstance(number, bool) or number < FIRST_SLIDE:
        raise ValueError(f"slide numbers start at {FIRST_SLIDE}: {number!r}")
    return f"{number:0{SLIDE_LABEL_WIDTH}d}"


def slide_image_path(attachments_folder: str, content_hash: str, number: int) -> str:
    """``{attachments}/PPT_Imports/<content_hash>/slide-NN.png`` (03 4.1)."""
    name = f"{SLIDE_IMAGE_PREFIX}{slide_label(number)}{SLIDE_IMAGE_SUFFIX}"
    return "/".join((attachments_folder, SLIDE_IMAGES_FOLDER, content_hash, name))


def _longest_backtick_run(text: str) -> int:
    return max((len(run) for run in _BACKTICK_RUN.findall(text)), default=0)


def fence_for(text: str) -> str:
    """Backticks one longer than the longest run in ``text``, at least three."""
    return BACKTICK * max(MIN_FENCE_LENGTH, _longest_backtick_run(text) + 1)


def one_line(text: str) -> str:
    """Whitespace runs (line breaks included) collapsed to one space, trimmed."""
    return _WHITESPACE_RUN.sub(" ", text).strip()


def code_span(text: str) -> str:
    """A one-line Markdown code span of ``text`` (03 5.3): nothing in it links."""
    content = one_line(text)
    if not content:
        raise ValueError("a code span needs visible text")
    ticks = BACKTICK * (_longest_backtick_run(content) + 1)
    pad = (
        CODE_SPAN_PAD
        if content.startswith(BACKTICK) or content.endswith(BACKTICK)
        else ""
    )
    return f"{ticks}{pad}{content}{pad}{ticks}"


def _read_code_span(text: str) -> str | None:
    """The content of a span written by ``code_span``; ``None`` if it is not one."""
    ticks = len(text) - len(text.lstrip(BACKTICK))
    if ticks == 0 or len(text) < 2 * ticks + 1 or not text.endswith(BACKTICK * ticks):
        return None
    inner = text[ticks:-ticks]
    if inner.startswith(BACKTICK) or inner.endswith(BACKTICK):
        return None
    if (
        len(inner) > 1
        and inner.startswith(CODE_SPAN_PAD)
        and inner.endswith(CODE_SPAN_PAD)
    ):
        inner = inner[1:-1]
    if _longest_backtick_run(inner) >= ticks or not inner.strip():
        return None
    return inner


def _wikilink(name: str) -> str:
    return f"[[{name}]]"


def _is_link_name(text: str) -> bool:
    """A note name that can sit inside ``[[...]]`` unchanged."""
    return (
        bool(text)
        and text == text.strip()
        and _CONTROL.search(text) is None
        and not _LINK_FORBIDDEN.intersection(text)
    )


def _is_sha256(text: str) -> bool:
    return _SHA256.fullmatch(text) is not None


def _normalise_breaks(text: str) -> str:
    return _LINE_BREAKS.sub(LF, text)


# --- YAML values as knap's ``yaml`` and ``yaml_property`` filters write them ------


def _yaml_string(text: str) -> str:
    escaped = json.dumps(text, ensure_ascii=False)
    return _KNAP_EXTRA_ESCAPES.sub(lambda m: f"\\u{ord(m.group()):04x}", escaped)


def _js_number(value: int | float) -> str:
    """``Number.prototype.toString`` of a finite number, as knap writes it."""
    if isinstance(value, int):
        return str(value)
    if value.is_integer() and abs(value) < JS_EXPONENT_LIMIT:
        return str(int(value))
    text = repr(value)
    if "e" not in text:
        return text
    if JS_MIN_POSITIONAL <= abs(value) < JS_EXPONENT_LIMIT:
        return format(Decimal(text), "f")
    mantissa, exponent = text.split("e")
    return f"{mantissa}e{int(exponent):+d}"


def _yaml_scalar(value: JsonValue) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return _js_number(value)
    if isinstance(value, str):
        return _yaml_string(value)
    raise TypeError(f"not a scalar: {value!r}")


def _yaml_property(key: str, value: JsonValue) -> str:
    if isinstance(value, list):
        if not value:
            return f"{key}: []"
        items = "".join(f"\n  - {_yaml_scalar(item)}" for item in value)
        return f"{key}:{items}"
    return f"{key}: {_yaml_scalar(value)}"


def _frontmatter(
    note_type: str,
    values: Mapping[str, JsonValue],
    *,
    plain: Mapping[str, str] | None = None,
) -> list[str]:
    """Fence, ``type`` and one property per value; ``plain`` keys go unquoted."""
    unquoted = plain or {}
    lines = ["---", f"{TYPE_KEY}: {note_type}"]
    for key, value in values.items():
        if key in unquoted:
            lines.append(f"{key}: {unquoted[key]}")
        else:
            lines.append(_yaml_property(key, value))
    lines.append("---")
    return lines


# --- reading frontmatter values -------------------------------------------------------

_BAD_ISSUES: Final = frozenset(
    {"type_mismatch", "unquoted_wikilink", "nested", "multiline"}
)


class _Fields:
    """Typed access to a parsed frontmatter; every problem raises ``error``."""

    def __init__(self, note: ParsedNote, error: type[PptFormatError]) -> None:
        self._note = note
        self._error = error

    def _prop(self, key: str) -> NoteProperty:
        prop = self._note.get(key)
        if prop is None:
            raise self._error("missing_key", key)
        if prop.issue in _BAD_ISSUES:
            raise self._error("bad_value", key)
        return prop

    def text(self, key: str, *, allow_uncertain: bool = False) -> str:
        prop = self._prop(key)
        value = prop.value
        if value is None:
            return ""
        if not isinstance(value, str) or (value == UNCERTAIN and not allow_uncertain):
            raise self._error("bad_value", key)
        return value

    def link_name(self, key: str, *, allow_uncertain: bool = False) -> str:
        """``[[name]]`` -> ``name``; an empty value or the marker stays as it is."""
        value = self.text(key, allow_uncertain=allow_uncertain)
        if is_empty_value(value):
            return value
        name = value.removeprefix("[[").removesuffix("]]")
        if _wikilink(name) != value or not _is_link_name(name):
            raise self._error("bad_value", key)
        return name

    def integer(self, key: str) -> int:
        value = self._prop(key).value
        if isinstance(value, bool) or not isinstance(value, int):
            raise self._error("bad_value", key)
        return value

    def boolean(self, key: str) -> bool:
        value = self._prop(key).value
        if not isinstance(value, bool):
            raise self._error("bad_value", key)
        return value

    def number_or_none(self, key: str) -> float | None:
        value = self._prop(key).value
        if value is None or value == "":
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise self._error("bad_value", key)
        return float(value)

    def strings(self, key: str) -> tuple[str, ...]:
        value = self._prop(key).value
        if not isinstance(value, list):
            raise self._error("bad_value", key)
        if any(not isinstance(item, str) or item == "" for item in value):
            raise self._error("bad_value", key)
        return tuple(str(item) for item in value)

    def integers(self, key: str) -> tuple[int, ...]:
        items = self.strings(key)
        if any(not item.isdigit() for item in items):
            raise self._error("bad_value", key)
        return tuple(int(item) for item in items)


def _read_frontmatter(
    text: str,
    note_type: str,
    types: Mapping[str, str],
    error: type[PptFormatError],
) -> tuple[_Fields, str]:
    note = parse_note(text, types=types)
    if note.fm_state != "ok":
        raise error("frontmatter_invalid", note.fm_error)
    if note.note_type != note_type:
        raise error("wrong_type", TYPE_KEY)
    return _Fields(note, error), note.body


class _Lines:
    """A cursor over body lines (LF) that skips blank lines on request."""

    def __init__(self, body: str, error: type[PptFormatError]) -> None:
        self._lines = body.replace(CRLF, LF).split(LF)
        self._index = 0
        self._error = error

    def skip_blank(self) -> None:
        while self._index < len(self._lines) and not self._lines[self._index].strip():
            self._index += 1

    def done(self) -> bool:
        self.skip_blank()
        return self._index >= len(self._lines)

    def peek(self) -> str | None:
        self.skip_blank()
        return None if self._index >= len(self._lines) else self._lines[self._index]

    def take(self) -> str:
        line = self.peek()
        if line is None:
            raise self._error("unexpected_end")
        self._index += 1
        return line

    def take_raw(self) -> str | None:
        """The next line as is, blank or not; ``None`` at the end."""
        if self._index >= len(self._lines):
            return None
        line = self._lines[self._index]
        self._index += 1
        return line


# --- import note (03 4.5) -------------------------------------------------------------


@dataclass(frozen=True)
class SlideSection:
    """One ``## Slide NN`` section. ``image`` is the vault path of the PNG."""

    number: int
    text: str
    notes: str = ""
    hidden: bool = False
    image: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "text", _normalise_breaks(self.text))
        object.__setattr__(self, "notes", _normalise_breaks(self.notes))


@dataclass(frozen=True)
class ImportFrontmatter:
    """The machine keys of an import note; ``slide_count`` and ``hidden_slides``
    come from the slides. ``target`` is a note name without brackets, ``""``
    when unassigned, or ``⟦?⟧``."""

    title: str
    project: str
    target: str
    source_path: str
    source_sha256: str
    content_hash: str
    slide_hashes: tuple[str, ...]
    slides_rendered: bool
    render_error: str = ""
    source_missing: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "slide_hashes", tuple(self.slide_hashes))


@dataclass(frozen=True)
class ImportNote:
    frontmatter: ImportFrontmatter
    deck_name: str
    slides: tuple[SlideSection, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "slides", tuple(self.slides))

    @property
    def slide_count(self) -> int:
        return len(self.slides)

    @property
    def hidden_slides(self) -> tuple[int, ...]:
        return tuple(slide.number for slide in self.slides if slide.hidden)


def _validate_import_note(note: ImportNote) -> None:
    error = ImportNoteFormatError
    fm = note.frontmatter
    if not _is_link_name(note.deck_name):
        raise error("bad_deck_name")
    for number, slide in enumerate(note.slides, start=FIRST_SLIDE):
        if slide.number != number:
            raise error("slide_out_of_order")
        if slide.image is not None and _EMBED_LINE.match(f"![[{slide.image}]]") is None:
            raise error("bad_image")
    if fm.target not in ("", UNCERTAIN) and not _is_link_name(fm.target):
        raise error("bad_value", "target")
    for key in ("source_sha256", "content_hash"):
        if not _is_sha256(getattr(fm, key)):
            raise error("bad_value", key)
    if any(_SLIDE_HASH.fullmatch(item) is None for item in fm.slide_hashes):
        raise error("bad_value", "slide_hashes")
    if len(fm.slide_hashes) != len(note.slides):
        raise error("slide_hashes_mismatch")


def _target_value(target: str) -> str:
    """The frontmatter text of ``target``: a link, or the empty value as is."""
    return target if is_empty_value(target) else _wikilink(target)


def import_note_values(note: ImportNote) -> dict[str, JsonValue]:
    """The frontmatter of the import note in file order (``check_rendered``'s
    ``expected``)."""
    fm = note.frontmatter
    return {
        "title": fm.title,
        "project": fm.project,
        "target": _target_value(fm.target),
        "source_path": fm.source_path,
        "source_sha256": fm.source_sha256,
        "content_hash": fm.content_hash,
        "slide_count": note.slide_count,
        "hidden_slides": list(note.hidden_slides),
        "slides_rendered": fm.slides_rendered,
        "render_error": fm.render_error,
        "source_missing": fm.source_missing,
        "slide_hashes": list(fm.slide_hashes),
    }


def _slide_variables(slide: SlideSection) -> dict[str, JsonValue]:
    return {
        "label": slide_label(slide.number),
        "hidden": slide.hidden,
        "image": slide.image or "",
        "text": slide.text,
        "text_fence": fence_for(slide.text),
        "notes": slide.notes,
        "notes_fence": fence_for(slide.notes),
    }


def import_note_variables(note: ImportNote) -> dict[str, JsonValue]:
    """Variables of ``core_templates/ppt_import.knap.md``."""
    _validate_import_note(note)
    slides: list[JsonValue] = [_slide_variables(slide) for slide in note.slides]
    return {**import_note_values(note), "deck_name": note.deck_name, "slides": slides}


def _fenced(fence: str, text: str) -> list[str]:
    """A code block; the content is always followed by one line break."""
    return [f"{fence}{FENCE_INFO}", text, fence]


def _slide_lines(slide: SlideSection) -> list[str]:
    lines = ["", f"## Slide {slide_label(slide.number)}", ""]
    if slide.hidden:
        lines += [HIDDEN_SLIDE_CALLOUT, ""]
    if slide.image:
        lines += [f"![[{slide.image}]]", ""]
    lines += [TEXT_HEADING, "", *_fenced(fence_for(slide.text), slide.text)]
    if slide.notes:
        lines += ["", NOTES_HEADING, "", *_fenced(fence_for(slide.notes), slide.notes)]
    return lines


def build_import_note(note: ImportNote) -> str:
    """The import note without stamp keys, as the core template renders it."""
    _validate_import_note(note)
    lines = _frontmatter(IMPORT_NOTE_TYPE, import_note_values(note))
    lines.append(f"# {note.deck_name}")
    for slide in note.slides:
        lines += _slide_lines(slide)
    return LF.join(lines) + LF


def _read_fence(lines: _Lines) -> str:
    match = _FENCE_OPEN.match(lines.take())
    if match is None:
        raise ImportNoteFormatError("unexpected_line")
    closing = re.compile(rf"^`{{{len(match[1])},}}[ \t]*$")
    content: list[str] = []
    while (line := lines.take_raw()) is not None:
        if closing.match(line):
            return LF.join(content)
        content.append(line)
    raise ImportNoteFormatError("unterminated_fence")


def _read_slide(lines: _Lines, number: int) -> SlideSection:
    match = SLIDE_HEADING.match(lines.take())
    if match is None:
        raise ImportNoteFormatError("unexpected_line")
    if int(match[1]) != number:
        raise ImportNoteFormatError("slide_out_of_order")
    if match[1] != slide_label(number):
        raise ImportNoteFormatError("bad_slide_label")
    hidden = lines.peek() == HIDDEN_SLIDE_CALLOUT
    if hidden:
        lines.take()
    embed = _EMBED_LINE.match(lines.peek() or "")
    if embed is not None:
        lines.take()
    if lines.take() != TEXT_HEADING:
        raise ImportNoteFormatError("unexpected_line")
    text = _read_fence(lines)
    notes = ""
    if lines.peek() == NOTES_HEADING:
        lines.take()
        notes = _read_fence(lines)
    image = embed[1] if embed is not None else None
    return SlideSection(number, text, notes, hidden, image)


def _read_import_body(body: str) -> tuple[str, tuple[SlideSection, ...]]:
    lines = _Lines(body, ImportNoteFormatError)
    heading = lines.peek()
    if heading is None or not heading.startswith("# "):
        raise ImportNoteFormatError("missing_heading")
    lines.take()
    slides: list[SlideSection] = []
    while not lines.done():
        slides.append(_read_slide(lines, len(slides) + FIRST_SLIDE))
    return heading.removeprefix("# "), tuple(slides)


def _read_import_frontmatter(fields: _Fields) -> ImportFrontmatter:
    return ImportFrontmatter(
        title=fields.text("title"),
        project=fields.text("project", allow_uncertain=True),
        target=fields.link_name("target", allow_uncertain=True),
        source_path=fields.text("source_path"),
        source_sha256=fields.text("source_sha256"),
        content_hash=fields.text("content_hash"),
        slide_hashes=fields.strings("slide_hashes"),
        slides_rendered=fields.boolean("slides_rendered"),
        render_error=fields.text("render_error"),
        source_missing=fields.boolean("source_missing"),
    )


def parse_import_note(text: str) -> ImportNote:
    """Read an import note (03 4.5); a broken one raises ``ImportNoteFormatError``.

    Sections start at ``^## Slide (\\d{2,})$`` lines outside code fences, so
    slide text that looks like a heading stays text. Extra frontmatter keys
    (``tags``, the stamp) are ignored.
    """
    fields, body = _read_frontmatter(
        text, IMPORT_NOTE_TYPE, _IMPORT_TYPES, ImportNoteFormatError
    )
    frontmatter = _read_import_frontmatter(fields)
    slide_count = fields.integer("slide_count")
    hidden_slides = fields.integers("hidden_slides")
    deck_name, slides = _read_import_body(body)
    note = ImportNote(frontmatter, deck_name, slides)
    if slide_count != note.slide_count:
        raise ImportNoteFormatError("slide_count_mismatch")
    if hidden_slides != note.hidden_slides:
        raise ImportNoteFormatError("hidden_slides_mismatch")
    _validate_import_note(note)
    return note


# --- candidate file (03 5.3) ----------------------------------------------------------


@dataclass(frozen=True)
class CandidateRecord:
    """The keys of one candidate file; ``confidence`` is ``None`` when empty."""

    decision: str
    link_method: str
    slide_number: int
    evidence_sentence: str
    target_note: str
    reason: str
    confidence: float | None
    invalidated: bool
    slide_hash: str
    source_path: str
    source_sha256: str
    content_hash: str


def _candidate_problem(record: CandidateRecord) -> str | None:
    """The first key that breaks 03 5.3, or ``None``."""
    checks: tuple[tuple[str, bool], ...] = (
        ("decision", record.decision in DECISIONS),
        ("link_method", record.link_method in LINK_METHODS),
        (
            "slide_number",
            not isinstance(record.slide_number, bool)
            and isinstance(record.slide_number, int)
            and record.slide_number >= FIRST_SLIDE,
        ),
        ("evidence_sentence", bool(one_line(record.evidence_sentence))),
        ("target_note", _is_link_name(record.target_note)),
        ("reason", isinstance(record.reason, str)),
        ("confidence", _is_confidence(record.confidence)),
        ("invalidated", isinstance(record.invalidated, bool)),
        ("slide_hash", _SLIDE_HASH.fullmatch(record.slide_hash) is not None),
        ("source_path", bool(record.source_path)),
        ("source_sha256", _is_sha256(record.source_sha256)),
        ("content_hash", _is_sha256(record.content_hash)),
    )
    return next((key for key, ok in checks if not ok), None)


def _is_confidence(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return math.isfinite(value) and 0 <= value <= 1


def validate_candidate(record: CandidateRecord) -> None:
    """Raise ``CandidateFormatError`` (``key`` names the field) if invalid."""
    key = _candidate_problem(record)
    if key is not None:
        raise CandidateFormatError("bad_value", key)


def candidate_values(record: CandidateRecord) -> dict[str, JsonValue]:
    """The frontmatter of the candidate in file order (``check_rendered``)."""
    return {
        "decision": record.decision,
        "link_method": record.link_method,
        "slide_number": record.slide_number,
        "evidence_sentence": record.evidence_sentence,
        "target_note": record.target_note,
        "reason": record.reason,
        "confidence": record.confidence,
        "invalidated": record.invalidated,
        "slide_hash": record.slide_hash,
        "source_path": record.source_path,
        "source_sha256": record.source_sha256,
        "content_hash": record.content_hash,
    }


def candidate_variables(
    record: CandidateRecord, *, deck_name: str
) -> dict[str, JsonValue]:
    """Variables of ``core_templates/ppt_link_candidate.knap.md``."""
    validate_candidate(record)
    if not _is_link_name(deck_name):
        raise CandidateFormatError("bad_deck_name")
    return {
        **candidate_values(record),
        "deck_name": deck_name,
        "slide_label": slide_label(record.slide_number),
        "target_span": code_span(record.target_note),
        "evidence_span": code_span(record.evidence_sentence),
        "reason_span": code_span(record.reason) if one_line(record.reason) else "",
    }


def serialise_candidate(record: CandidateRecord, *, deck_name: str) -> str:
    """The candidate file without stamp keys, as the core template renders it.

    The target is a plain name and every string from a slide or a model is a
    code span, so a pending candidate never shows up as a link (03 5.3).
    """
    variables = candidate_variables(record, deck_name=deck_name)
    lines = _frontmatter(
        CANDIDATE_TYPE,
        candidate_values(record),
        plain={"decision": record.decision},  # unquoted by design (03 5.3)
    )
    lines += [
        CANDIDATE_HEADING.format(deck=deck_name, label=variables["slide_label"]),
        "",
        CANDIDATE_TARGET_LINE.format(span=variables["target_span"]),
        CANDIDATE_EVIDENCE_LINE.format(span=variables["evidence_span"]),
    ]
    if variables["reason_span"]:
        lines.append(CANDIDATE_REASON_LINE.format(span=variables["reason_span"]))
    return LF.join(lines) + LF


def read_candidate(text: str) -> CandidateRecord:
    """Read a candidate file; anything off raises ``CandidateFormatError``.

    Only the frontmatter counts. A duplicated ``decision`` key is a frontmatter
    error (02 2.1), so a forged second key is never applied.
    """
    fields, _ = _read_frontmatter(
        text, CANDIDATE_TYPE, _CANDIDATE_TYPES, CandidateFormatError
    )
    record = CandidateRecord(
        decision=fields.text("decision"),
        link_method=fields.text("link_method"),
        slide_number=fields.integer("slide_number"),
        evidence_sentence=fields.text("evidence_sentence"),
        target_note=fields.text("target_note"),
        reason=fields.text("reason"),
        confidence=fields.number_or_none("confidence"),
        invalidated=fields.boolean("invalidated"),
        slide_hash=fields.text("slide_hash"),
        source_path=fields.text("source_path"),
        source_sha256=fields.text("source_sha256"),
        content_hash=fields.text("content_hash"),
    )
    validate_candidate(record)
    return record


def _utf8_prefix(text: str, max_bytes: int) -> str:
    return text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore").rstrip()


def candidate_name(record: CandidateRecord, *, deck_name: str) -> str:
    """``<deck> s<NN> <target> <cid>``: the file name without ``.md`` (03 5.3).

    The name comes from the content, so recreating the same candidate fails the
    exclusive create and a rejected candidate is never revived.
    """
    cid_source = LF.join(
        (
            record.source_path,
            str(record.slide_number),
            record.target_note,
            record.evidence_sentence,
        )
    )
    cid = hashlib.sha256(cid_source.encode("utf-8")).hexdigest()[:CANDIDATE_ID_LENGTH]
    deck = _utf8_prefix(deck_name, CANDIDATE_PART_MAX_BYTES)
    target = _utf8_prefix(safe_filename(record.target_note), CANDIDATE_PART_MAX_BYTES)
    slide = f"{CANDIDATE_SLIDE_PREFIX}{slide_label(record.slide_number)}"
    return f"{deck} {slide} {target} {cid}"


# --- knowledge note (03 5.6) ----------------------------------------------------------


@dataclass(frozen=True)
class KnowledgeEntry:
    """One applied link. ``candidate_note`` names the approved candidate file
    (without ``.md``) it came from; ``source_sha256`` is that candidate's value,
    or the import note's for an automatic link."""

    slide_number: int
    target_note: str
    evidence_sentence: str
    link_method: str
    source_sha256: str
    candidate_note: str | None = None
    stale: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_sentence", one_line(self.evidence_sentence))

    def sort_key(self) -> tuple[int, str, str, str, str, str, bool]:
        return (
            self.slide_number,
            self.target_note,
            self.link_method,
            self.evidence_sentence,
            self.candidate_note or "",
            self.source_sha256,
            self.stale,
        )


@dataclass(frozen=True)
class KnowledgeNote:
    """The knowledge note of one deck; entries are kept in the 03 5.6 order."""

    title: str
    deck_name: str
    source_path: str
    source_sha256: str
    content_hash: str
    track_b_status: str
    track_b_content_hash: str
    entries: tuple[KnowledgeEntry, ...] = field(default=())

    def __post_init__(self) -> None:
        ordered = tuple(sorted(self.entries, key=KnowledgeEntry.sort_key))
        object.__setattr__(self, "entries", ordered)

    @property
    def import_note(self) -> str:
        return f"{self.deck_name}{IMPORT_SUFFIX}"

    @property
    def links(self) -> tuple[str, ...]:
        return tuple(sorted({entry.target_note for entry in self.entries}))

    @property
    def link_count(self) -> int:
        return len(self.entries)


def _validate_knowledge_note(note: KnowledgeNote) -> None:
    error = KnowledgeNoteFormatError
    if not _is_link_name(note.deck_name):
        raise error("bad_deck_name")
    if note.track_b_status not in TRACK_B_STATUSES:
        raise error("bad_value", "track_b_status")
    for key in ("source_sha256", "content_hash"):
        if not _is_sha256(getattr(note, key)):
            raise error("bad_value", key)
    if note.track_b_content_hash and not _is_sha256(note.track_b_content_hash):
        raise error("bad_value", "track_b_content_hash")
    for entry in note.entries:
        _validate_knowledge_entry(entry)


def _is_one_line_name(name: str | None) -> bool:
    """``None``, or text that a code span shows unchanged."""
    return name is None or (bool(name) and one_line(name) == name)


def _validate_knowledge_entry(entry: KnowledgeEntry) -> None:
    valid = (
        not isinstance(entry.slide_number, bool)
        and isinstance(entry.slide_number, int)
        and entry.slide_number >= FIRST_SLIDE
        and _is_link_name(entry.target_note)
        and bool(entry.evidence_sentence)
        and entry.link_method in LINK_METHODS
        and _is_sha256(entry.source_sha256)
        and _is_one_line_name(entry.candidate_note)
    )
    if not valid:
        raise KnowledgeNoteFormatError("bad_entry")


def knowledge_note_values(note: KnowledgeNote) -> dict[str, JsonValue]:
    """The frontmatter of the knowledge note in file order (``check_rendered``)."""
    links: list[JsonValue] = [_wikilink(name) for name in note.links]
    return {
        "title": note.title,
        "import_note": _wikilink(note.import_note),
        "source_path": note.source_path,
        "source_sha256": note.source_sha256,
        "content_hash": note.content_hash,
        "links": links,
        "link_count": note.link_count,
        "track_b_status": note.track_b_status,
        "track_b_content_hash": note.track_b_content_hash,
    }


def _candidate_suffix(entry: KnowledgeEntry) -> str:
    """`` `<candidate note>` `` after the link method, or nothing (03 5.6)."""
    if not entry.candidate_note:
        return ""
    return f"{CODE_SPAN_PAD}{code_span(entry.candidate_note)}"


def _entry_variables(entry: KnowledgeEntry) -> dict[str, JsonValue]:
    return {
        "label": slide_label(entry.slide_number),
        "target_note": entry.target_note,
        "evidence_span": code_span(entry.evidence_sentence),
        "link_method": entry.link_method,
        "candidate_suffix": _candidate_suffix(entry),
        "source_sha256": entry.source_sha256,
        "stale": entry.stale,
    }


def knowledge_note_variables(note: KnowledgeNote) -> dict[str, JsonValue]:
    """Variables of ``core_templates/ppt_knowledge.knap.md``. The template applies
    ``wikilink`` itself, so ``import_note`` and ``links`` are plain names here."""
    _validate_knowledge_note(note)
    entries: list[JsonValue] = [_entry_variables(entry) for entry in note.entries]
    links: list[JsonValue] = list(note.links)
    return {
        **knowledge_note_values(note),
        "import_note": note.import_note,
        "links": links,
        "deck_name": note.deck_name,
        "entries": entries,
    }


def _entry_lines(entry: KnowledgeEntry, import_note: str) -> list[str]:
    label = slide_label(entry.slide_number)
    method = f"{entry.link_method}{_candidate_suffix(entry)}"
    lines = [
        "",
        f"## Slide {label} → {_wikilink(entry.target_note)}",
        "",
        f"{KNOWLEDGE_SLIDE_LINE}[[{import_note}#Slide {label}|Slide {label}]]",
        f"{KNOWLEDGE_EVIDENCE_LINE}{code_span(entry.evidence_sentence)}",
        f"{KNOWLEDGE_METHOD_LINE}{method}",
        f"{KNOWLEDGE_SOURCE_LINE}{BACKTICK}{entry.source_sha256}{BACKTICK}",
    ]
    if entry.stale:
        lines.append(KNOWLEDGE_STALE_LINE)
    return lines


def build_knowledge_note(note: KnowledgeNote) -> str:
    """The knowledge note without stamp keys, as the core template renders it."""
    _validate_knowledge_note(note)
    lines = _frontmatter(KNOWLEDGE_NOTE_TYPE, knowledge_note_values(note))
    lines.append(f"# {note.deck_name}{KNOWLEDGE_HEADING_SUFFIX}")
    for entry in note.entries:
        lines += _entry_lines(entry, note.import_note)
    return LF.join(lines) + LF


def _take_prefixed(lines: _Lines, prefix: str) -> str:
    line = lines.take()
    if not line.startswith(prefix):
        raise KnowledgeNoteFormatError("bad_entry")
    return line.removeprefix(prefix)


def _span_or_error(text: str) -> str:
    content = _read_code_span(text)
    if content is None:
        raise KnowledgeNoteFormatError("bad_entry")
    return content


def _read_entry(lines: _Lines, import_note: str) -> KnowledgeEntry:
    heading = _KNOWLEDGE_SECTION.match(lines.take())
    if heading is None:
        raise KnowledgeNoteFormatError("unexpected_line")
    number = int(heading[1])
    if heading[1] != slide_label(number):
        raise KnowledgeNoteFormatError("unexpected_line")
    label = heading[1]
    slide_link = _take_prefixed(lines, KNOWLEDGE_SLIDE_LINE)
    if slide_link != f"[[{import_note}#Slide {label}|Slide {label}]]":
        raise KnowledgeNoteFormatError("bad_entry")
    evidence = _span_or_error(_take_prefixed(lines, KNOWLEDGE_EVIDENCE_LINE))
    method = _KNOWLEDGE_METHOD.match(_take_prefixed(lines, KNOWLEDGE_METHOD_LINE))
    if method is None:
        raise KnowledgeNoteFormatError("bad_entry")
    candidate = _span_or_error(method[2]) if method[2] else None
    source = _span_or_error(_take_prefixed(lines, KNOWLEDGE_SOURCE_LINE))
    stale = lines.peek() == KNOWLEDGE_STALE_LINE
    if stale:
        lines.take()
    entry = KnowledgeEntry(
        slide_number=number,
        target_note=heading[2],
        evidence_sentence=evidence,
        link_method=method[1],
        source_sha256=source,
        candidate_note=candidate,
        stale=stale,
    )
    _validate_knowledge_entry(entry)
    return entry


def _read_knowledge_body(body: str) -> tuple[str, list[KnowledgeEntry]]:
    lines = _Lines(body, KnowledgeNoteFormatError)
    heading = lines.peek() or ""
    if not heading.startswith("# ") or not heading.endswith(KNOWLEDGE_HEADING_SUFFIX):
        raise KnowledgeNoteFormatError("missing_heading")
    lines.take()
    deck_name = heading.removeprefix("# ").removesuffix(KNOWLEDGE_HEADING_SUFFIX)
    import_note = f"{deck_name}{IMPORT_SUFFIX}"
    entries: list[KnowledgeEntry] = []
    while not lines.done():
        entries.append(_read_entry(lines, import_note))
    return deck_name, entries


def parse_knowledge_note(text: str) -> KnowledgeNote:
    """Read a knowledge note (03 5.6); a broken one raises
    ``KnowledgeNoteFormatError``. ``links`` and ``link_count`` must agree with
    the sections."""
    error = KnowledgeNoteFormatError
    fields, body = _read_frontmatter(text, KNOWLEDGE_NOTE_TYPE, _KNOWLEDGE_TYPES, error)
    import_note = fields.link_name("import_note")
    links = tuple(_link_names(fields.strings("links")))
    link_count = fields.integer("link_count")
    deck_name, entries = _read_knowledge_body(body)
    note = KnowledgeNote(
        title=fields.text("title"),
        deck_name=deck_name,
        source_path=fields.text("source_path"),
        source_sha256=fields.text("source_sha256"),
        content_hash=fields.text("content_hash"),
        track_b_status=fields.text("track_b_status"),
        track_b_content_hash=fields.text("track_b_content_hash"),
        entries=tuple(entries),
    )
    if import_note != note.import_note:
        raise error("import_note_mismatch")
    if links != note.links:
        raise error("links_mismatch")
    if link_count != note.link_count:
        raise error("link_count_mismatch")
    if entries != list(note.entries):
        raise error("entries_out_of_order")
    _validate_knowledge_note(note)
    return note


def _link_names(values: Sequence[str]) -> Iterator[str]:
    for value in values:
        name = value.removeprefix("[[").removesuffix("]]")
        if _wikilink(name) != value or not _is_link_name(name):
            raise KnowledgeNoteFormatError("bad_value", "links")
        yield name
