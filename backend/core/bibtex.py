"""A small BibTeX reader for the literature batch import (docs 03 2.3 step 2).

No dependency: it reads entries delimited by ``{}`` or ``()``, field values in
braces (nested), in double quotes (braces inside protect quotes), bare words and
numbers, and ``#`` concatenation. ``@string``, ``@comment`` and ``@preamble``
are skipped; ``@string`` macros are not expanded (a bare word stays as written).
Text outside entries is a comment, as in BibTeX.

LaTeX is not interpreted. ``strip_braces`` removes the grouping braces and keeps
the braces that hold a command's argument, so ``{\\emph{Graphene}}`` reads as
``\\emph{Graphene}`` and ``{Twisted}`` as ``Twisted``.

``reference_from_entry`` turns an entry into the bibliographic values the
``literature_import`` note needs (docs 01 8.4): title, authors as "Given Family",
year, venue, DOI and URL.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

__all__ = [
    "BibEntry",
    "BibtexError",
    "Reference",
    "clean_text",
    "find_doi",
    "parse_bibtex",
    "reference_from_entry",
    "strip_braces",
]

SKIPPED_TYPES: Final = frozenset({"string", "comment", "preamble"})
CLOSING: Final[Mapping[str, str]] = {"{": "}", "(": ")"}
CONCAT: Final = "#"
QUOTE: Final = '"'
FIELD_SEPARATOR: Final = ","
ASSIGN: Final = "="
OTHERS: Final = "others"
VENUE_FIELDS: Final = ("journal", "journaltitle", "booktitle")
YEAR_FIELDS: Final = ("year", "date")

_TYPE_NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
_KEY: Final = re.compile(r"[^\s,{}()=\"#]+")
_FIELD_NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9_:.+-]*")
_BARE_VALUE: Final = re.compile(r"[^\s,{}()#\"]+")
_COMMAND_END: Final = re.compile(r"\\(?:[A-Za-z]+|[^A-Za-z\s])$")
_COMMAND_LOOKBACK: Final = 40
_COMMA: Final = re.compile(",")
_AND: Final = re.compile(r"\s+and\s+", re.IGNORECASE)
_WHITESPACE: Final = re.compile(r"\s+")
_YEAR: Final = re.compile(r"[0-9]{4}")
_DOI: Final = re.compile(r"10\.[0-9]{4,9}/\S+")


class BibtexError(ValueError):
    """The upload is not readable BibTeX; ``line`` is where the entry starts."""

    def __init__(self, message: str, line: int) -> None:
        super().__init__(f"line {line}: {message}")
        self.line = line


@dataclass(frozen=True)
class BibEntry:
    """One entry. ``raw_fields`` keep the inner braces; ``fields`` drop them."""

    entry_type: str
    key: str
    raw_fields: Mapping[str, str] = field(default_factory=dict)

    @property
    def fields(self) -> dict[str, str]:
        return {name: clean_text(value) for name, value in self.raw_fields.items()}


@dataclass(frozen=True)
class Reference:
    """The bibliographic values of one reference (BibTeX entry or CSL item)."""

    key: str | None
    title: str
    authors: tuple[str, ...]
    first_family: str | None
    year: int | None
    venue: str | None
    doi: str | None
    url: str | None


# --- text helpers --------------------------------------------------------------------


def strip_braces(text: str) -> str:
    """Drop grouping braces; keep escaped braces and a command's argument braces."""
    out: list[str] = []
    kept: list[bool] = []
    position = 0
    while position < len(text):
        char = text[position]
        if char == "\\" and text[position + 1 : position + 2] in ("{", "}"):
            out.append(text[position : position + 2])
            position += 2
            continue
        if char == "{":
            tail = "".join(out[-_COMMAND_LOOKBACK:])
            keep = _COMMAND_END.search(tail) is not None
            kept.append(keep)
            if keep:
                out.append(char)
        elif char == "}":
            if kept and kept.pop():
                out.append(char)
        else:
            out.append(char)
        position += 1
    return "".join(out)


def clean_text(raw: str) -> str:
    """``strip_braces`` and whitespace runs collapsed to one space."""
    return _WHITESPACE.sub(" ", strip_braces(raw)).strip()


def _space_run_end(text: str, position: int) -> int:
    """Index after the whitespace run that starts at ``position``."""
    found = _WHITESPACE.match(text, position)
    return found.end() if found is not None else position + 1


def _top_level_split(text: str, separator: re.Pattern[str]) -> list[str]:
    """Split ``text`` where ``separator`` matches outside braces.

    Inside a whitespace run the separator is tried at the run's start only, so
    a pattern that begins with ``\\s+`` costs one scan of the run, not one per
    character (the separators here either begin with ``\\s+`` or match no space).
    """
    parts: list[str] = []
    depth = 0
    start = 0
    position = 0
    while position < len(text):
        char = text[position]
        if char == "{":
            depth += 1
        elif char == "}":
            depth = max(depth - 1, 0)
        elif depth == 0:
            match = separator.match(text, position)
            if match is not None and match.end() > position:
                parts.append(text[start:position])
                start = position = match.end()
                continue
            if char.isspace():
                position = _space_run_end(text, position)
                continue
        position += 1
    parts.append(text[start:])
    return parts


# --- the scanner ---------------------------------------------------------------------


class _Scanner:
    """Cursor over the upload text; errors name the line of the current entry."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.position = 0
        self.entry_line = 1
        self._counted_to = 0
        self._newlines = 0

    def fail(self, message: str) -> BibtexError:
        return BibtexError(message, self.entry_line)

    def line_at(self, position: int) -> int:
        """Line of ``position``; counts only the newlines since the last call."""
        if position < self._counted_to:
            self._counted_to = self._newlines = 0
        self._newlines += self.text.count("\n", self._counted_to, position)
        self._counted_to = position
        return self._newlines + 1

    def skip_space(self) -> None:
        while self.position < len(self.text) and self.text[self.position].isspace():
            self.position += 1

    def peek(self) -> str:
        self.skip_space()
        return self.text[self.position : self.position + 1]

    def expect(self, char: str) -> None:
        if self.peek() != char:
            raise self.fail(f"expected {char!r}")
        self.position += 1

    def match(self, pattern: re.Pattern[str]) -> str | None:
        self.skip_space()
        found = pattern.match(self.text, self.position)
        if found is None:
            return None
        self.position = found.end()
        return found.group(0)

    def braced(self) -> str:
        """The text inside a balanced ``{...}``; the cursor is on ``{``."""
        start = self.position + 1
        end = self._balanced_end(self.position, "{", "}")
        self.position = end + 1
        return self.text[start:end]

    def _balanced_end(self, start: int, opener: str, closer: str) -> int:
        """Index of the ``closer`` matching ``opener`` at ``start``; ``\\x`` skipped."""
        depth = 0
        index = start
        while index < len(self.text):
            char = self.text[index]
            if char == "\\":
                index += 2
                continue
            if char == opener:
                depth += 1
            elif char == closer:
                depth -= 1
                if depth == 0:
                    return index
            index += 1
        raise self.fail("unbalanced braces")

    def quoted(self) -> str:
        """The text inside ``"..."``; a quote inside braces does not end it."""
        start = self.position + 1
        depth = 0
        for index in range(start, len(self.text)):
            char = self.text[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            elif char == QUOTE and depth == 0:
                self.position = index + 1
                return self.text[start:index]
        raise self.fail("unterminated quoted value")

    def skip_body(self, opener: str) -> None:
        """Skip a whole ``{...}`` or ``(...)`` body (``@comment`` and friends)."""
        self.skip_space()
        end = self._balanced_end(self.position, opener, CLOSING[opener])
        self.position = end + 1


def _value(scanner: _Scanner) -> str:
    """One field value: parts joined by ``#``."""
    parts: list[str] = []
    while True:
        char = scanner.peek()
        if char == "{":
            parts.append(scanner.braced())
        elif char == QUOTE:
            parts.append(scanner.quoted())
        else:
            bare = scanner.match(_BARE_VALUE)
            if bare is None:
                raise scanner.fail("expected a field value")
            parts.append(bare)
        if scanner.peek() != CONCAT:
            return "".join(parts)
        scanner.position += 1


def _entry_fields(scanner: _Scanner, closer: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    while True:
        char = scanner.peek()
        if char == closer:
            scanner.position += 1
            return fields
        if char == FIELD_SEPARATOR:
            scanner.position += 1
            continue
        if char == "":
            raise scanner.fail("unterminated entry")
        name = scanner.match(_FIELD_NAME)
        if name is None:
            raise scanner.fail("expected a field name")
        scanner.expect(ASSIGN)
        fields.setdefault(name.lower(), _value(scanner))


def _entry(scanner: _Scanner, entry_type: str, opener: str) -> BibEntry:
    key = scanner.match(_KEY)
    if key is None or scanner.peek() not in (FIELD_SEPARATOR, CLOSING[opener]):
        raise scanner.fail("entry has no citation key")
    return BibEntry(entry_type, key, _entry_fields(scanner, CLOSING[opener]))


def parse_bibtex(text: str) -> list[BibEntry]:
    """Every regular entry of ``text`` in order; ``BibtexError`` when malformed."""
    scanner = _Scanner(text)
    entries: list[BibEntry] = []
    while True:
        at = text.find("@", scanner.position)
        if at < 0:
            return entries
        scanner.position = at + 1
        scanner.entry_line = scanner.line_at(at)
        type_name = scanner.match(_TYPE_NAME)
        opener = scanner.peek()
        if type_name is None or opener not in CLOSING:
            continue
        if type_name.lower() in SKIPPED_TYPES:
            scanner.skip_body(opener)
            continue
        scanner.position += 1
        entries.append(_entry(scanner, type_name.lower(), opener))


# --- references ----------------------------------------------------------------------


@dataclass(frozen=True)
class _Name:
    given: str
    family: str
    suffix: str

    def display(self) -> str:
        return " ".join(part for part in (self.given, self.family, self.suffix) if part)


def _name(raw: str) -> _Name:
    """``Family, Given``, ``Family, Jr, Given`` or ``Given Family``."""
    parts = [clean_text(part) for part in _top_level_split(raw, _COMMA)]
    if len(parts) >= 3:
        return _Name(given=parts[2], family=parts[0], suffix=parts[1])
    if len(parts) == 2:
        return _Name(given=parts[1], family=parts[0], suffix="")
    words = [clean_text(word) for word in _top_level_split(raw.strip(), _WHITESPACE)]
    words = [word for word in words if word]
    if not words:
        return _Name("", "", "")
    return _Name(given=" ".join(words[:-1]), family=words[-1], suffix="")


def _names(raw: str | None) -> list[_Name]:
    if not raw:
        return []
    names = [
        _name(part)
        for part in _top_level_split(raw.strip(), _AND)
        if clean_text(part).lower() != OTHERS
    ]
    return [name for name in names if name.family or name.given]


def _year(fields: Mapping[str, str]) -> int | None:
    for name in YEAR_FIELDS:
        found = _YEAR.search(fields.get(name, ""))
        if found is not None:
            return int(found.group(0))
    return None


def _first(fields: Mapping[str, str], names: tuple[str, ...]) -> str | None:
    for name in names:
        value = fields.get(name, "")
        if value:
            return value
    return None


def find_doi(text: str | None) -> str | None:
    """The ``10.<registrant>/<suffix>`` part of a DOI or DOI URL."""
    found = _DOI.search(text or "")
    return found.group(0) if found is not None else None


def reference_from_entry(entry: BibEntry) -> Reference:
    """Title, authors ("Given Family"), year, venue, DOI and URL of an entry."""
    fields = entry.fields
    names = _names(entry.raw_fields.get("author"))
    return Reference(
        key=entry.key,
        title=fields.get("title", ""),
        authors=tuple(name.display() for name in names),
        first_family=names[0].family if names else None,
        year=_year(fields),
        venue=_first(fields, VENUE_FIELDS),
        doi=find_doi(fields.get("doi")),
        url=fields.get("url") or None,
    )
