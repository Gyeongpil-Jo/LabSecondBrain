"""Track A: exact links computed from slide text, without a model (docs 03 5.2).

Three methods, tried in this order for each slide:

- ``explicit_link``: a ``[[name]]`` in the slide text or speaker notes that
  resolves (02 9.3) to exactly one note. Evidence: the line with the link.
- ``direct_quote`` by DOI: a DOI in the text equal (case-insensitive) to the
  ``doi`` of exactly one literature import note. Evidence: the line of the DOI.
- ``direct_quote`` by title: the normalised, case-folded title of exactly one
  literature import note (20 characters or more) occurs in the normalised,
  case-folded slide text. Evidence: the line where the title starts.

A missing or ambiguous target links nothing and makes no candidate. Automatic
links are never stored; the sync computes them again from the import note each
time (03 5.2). One slide links a target at most once.
"""

from __future__ import annotations

import bisect
import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Final

from backend.core.link_verification import normalize_evidence
from backend.core.note_file import is_empty_value, parse_note
from backend.core.profile_registry import ProfileRegistry
from backend.core.vault_indexer import extract_wikilinks, link_name
from backend.workers.knowledge_store import (
    SLIDE_PARTS_SEPARATOR,
    Deck,
    VaultSnapshot,
    note_name,
)

EXPLICIT_LINK: Final = "explicit_link"
DIRECT_QUOTE: Final = "direct_quote"

DOI_PATTERN: Final = re.compile(r"10\.\d{4,9}/[^\s\"<>]+")
DOI_TRAILING_CHARS: Final = ".,;)"
DOI_URL_PREFIXES: Final = ("https://doi.org/",)
MIN_TITLE_CHARS: Final = 20
CITEKEY_KEY: Final = "citekey"
TITLE_KEY: Final = "title"
DOI_KEY: Final = "doi"
CITEKEY_PREFIX: Final = "@"
IMPORT_NAME_SUFFIX: Final = ".import"
FOLDED_SEPARATOR: Final = " "
"""What a line break between two non-blank lines normalises to."""

NoteNameResolver = Callable[[str], str | None]
"""Maps a link target to the name of the one note it reaches, or ``None``."""


@dataclass(frozen=True)
class AutoLink:
    """One automatic link of one slide."""

    slide_number: int
    target_note: str
    evidence_sentence: str
    link_method: str

    @property
    def pair(self) -> tuple[int, str]:
        return self.slide_number, self.target_note


@dataclass(frozen=True)
class LiteratureEntry:
    """A literature import note as Track A matches it."""

    citekey: str
    target_name: str
    doi: str
    title_key: str


def normalize_doi(text: str) -> str:
    """Lower case, ``https://doi.org/`` removed, trailing ``.,;)`` dropped."""
    value = text.strip().lower()
    for prefix in DOI_URL_PREFIXES:
        value = value.removeprefix(prefix)
    return value.rstrip(DOI_TRAILING_CHARS)


def title_key(title: str) -> str:
    return normalize_evidence(title).casefold()


def _text(value: object) -> str:
    return value if isinstance(value, str) and not is_empty_value(value) else ""


def literature_target_name(citekey: str, note_names: set[str]) -> str:
    """``@<citekey>`` when that interpretation note exists, else the import (5.2)."""
    human = f"{CITEKEY_PREFIX}{citekey}"
    return human if human in note_names else f"{human}{IMPORT_NAME_SUFFIX}"


def citekey_of(name: str, value: object) -> str:
    """The ``citekey`` property, or the one in an ``@<citekey>[.import]`` name."""
    citekey = _text(value)
    if citekey:
        return citekey
    return name.removesuffix(IMPORT_NAME_SUFFIX).removeprefix(CITEKEY_PREFIX)


def literature_entries(
    snapshot: VaultSnapshot, registry: ProfileRegistry
) -> list[LiteratureEntry]:
    """The import notes of ``ProfileRegistry.literature()`` (03 5.2)."""
    found = registry.literature()
    if found is None:
        return []
    literature = found[1]
    note_names = {item.name for item in snapshot.items_of_type(literature.note_entity)}
    entries: list[LiteratureEntry] = []
    for item in snapshot.items_of_type(literature.import_entity):
        file = snapshot.read(item.path)
        if file is None:
            continue
        values = parse_note(file.text).values()
        citekey = citekey_of(note_name(item.path), values.get(CITEKEY_KEY))
        entries.append(
            LiteratureEntry(
                citekey=citekey,
                target_name=literature_target_name(citekey, note_names),
                doi=normalize_doi(_text(values.get(DOI_KEY))),
                title_key=title_key(_text(values.get(TITLE_KEY))),
            )
        )
    return entries


# --- matching -------------------------------------------------------------------------


def _slide_lines(deck: Deck, number: int) -> list[str]:
    text = deck.slide_text(number) or ""
    return [line.strip() for line in text.split(SLIDE_PARTS_SEPARATOR)]


def _explicit_links(
    lines: Sequence[str], resolve: NoteNameResolver
) -> Iterator[tuple[str, str]]:
    for line in lines:
        for link in extract_wikilinks(line):
            if link.embed:
                continue
            target = resolve(link_name(link.target))
            if target is not None:
                yield target, line


def _doi_links(
    lines: Sequence[str], literature: Sequence[LiteratureEntry]
) -> Iterator[tuple[str, str]]:
    for line in lines:
        for match in DOI_PATTERN.finditer(line):
            doi = normalize_doi(match.group())
            found = [entry for entry in literature if entry.doi and entry.doi == doi]
            if len(found) == 1:
                yield found[0].target_name, line


@dataclass(frozen=True)
class _FoldedSlide:
    """A slide's normalised, case-folded text and where each line starts in it.

    ``text`` equals ``normalize_evidence(<lines joined by "\\n">).casefold()``,
    built from each line normalised once. ``lines[i]`` starts at ``starts[i]``;
    a line that normalises to nothing is left out.
    """

    text: str
    starts: tuple[int, ...]
    lines: tuple[str, ...]


def _fold_slide(lines: Sequence[str]) -> _FoldedSlide:
    parts: list[str] = []
    starts: list[int] = []
    kept: list[str] = []
    position = 0
    for line in lines:
        part = normalize_evidence(line).casefold()
        if not part:
            continue
        if parts:
            position += len(FOLDED_SEPARATOR)
        parts.append(part)
        starts.append(position)
        kept.append(line)
        position += len(part)
    return _FoldedSlide(FOLDED_SEPARATOR.join(parts), tuple(starts), tuple(kept))


def _title_start_line(slide: _FoldedSlide, key: str) -> str | None:
    """The last line from which the remaining text still holds ``key``.

    That line is the one where the last occurrence of ``key`` starts, so one
    ``rfind`` and a binary search over the line starts find it.
    """
    found = slide.text.rfind(key)
    if found < 0:
        return None
    index = bisect.bisect_right(slide.starts, found) - 1
    return slide.lines[index] if index >= 0 else None


def _title_links(
    lines: Sequence[str], literature: Sequence[LiteratureEntry]
) -> Iterator[tuple[str, str]]:
    slide = _fold_slide(lines)
    title_counts = Counter(entry.title_key for entry in literature)
    for entry in literature:
        key = entry.title_key
        if len(key) < MIN_TITLE_CHARS or title_counts[key] != 1:
            continue
        line = _title_start_line(slide, key)
        if line is not None:
            yield entry.target_name, line


def slide_auto_links(
    deck: Deck,
    number: int,
    literature: Sequence[LiteratureEntry],
    resolve: NoteNameResolver,
) -> list[AutoLink]:
    """The automatic links of one slide; the first method that finds a target wins."""
    lines = [line for line in _slide_lines(deck, number) if line]
    found: dict[str, AutoLink] = {}
    sources = (
        (EXPLICIT_LINK, _explicit_links(lines, resolve)),
        (DIRECT_QUOTE, _doi_links(lines, literature)),
        (DIRECT_QUOTE, _title_links(lines, literature)),
    )
    for method, matches in sources:
        for target, line in matches:
            found.setdefault(target, AutoLink(number, target, line, method))
    return list(found.values())


def track_a_links(
    deck: Deck, literature: Sequence[LiteratureEntry], resolve: NoteNameResolver
) -> list[AutoLink]:
    """Every automatic link of a deck, in slide order."""
    return [
        link
        for slide in deck.note.slides
        for link in slide_auto_links(deck, slide.number, literature, resolve)
    ]
