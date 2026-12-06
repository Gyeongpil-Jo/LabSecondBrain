"""Read-only views of the linker's files for the API (docs 05 3.2, 3.6).

- ``candidate_view`` / ``candidate_detail``: the ``Candidate`` and
  ``CandidateDetail`` shapes of the approvals routes. ``slide_text`` is the NFC
  text of the current import note, and ``evidence_span`` counts code points in
  it (``find_evidence_span``, 04 2.4).
- ``list_candidates``: the filtered, sorted approvals list and its ``counts``.
- ``related_slides``: the ``RelatedSlide`` items of one note: every slide of an
  import note whose ``target`` is the note, and the slides that knowledge notes
  link to it (automatic links and approved candidates).

Nothing here needs the linker service: the routes work without the workers.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from backend.core.link_verification import find_evidence_span
from backend.core.note_file import parse_note
from backend.core.paths import VaultPathConfig
from backend.core.ppt_format import (
    IMPORT_NOTE_TYPE,
    KNOWLEDGE_NOTE_TYPE,
    KnowledgeNoteFormatError,
    candidate_values,
    parse_knowledge_note,
)
from backend.core.vault_indexer import Indexer
from backend.workers.knowledge_store import (
    Deck,
    StoredCandidate,
    VaultSnapshot,
    nfc,
    parse_candidate,
    parse_deck,
    read_note_file,
)

PENDING: Final = "pending"
APPROVED: Final = "approved"
REJECTED: Final = "rejected"
ALL_DECISIONS: Final = "all"
TARGET_EXCERPT_CHARS: Final = 1200
IMPORT_TARGET_FIELD: Final = "target"
COUNT_KEYS: Final = ("pending", "invalidated", "approved", "rejected")


# --- candidates (05 3.6) --------------------------------------------------------------


@dataclass(frozen=True)
class CandidateFilter:
    """The query of ``GET /api/approvals``."""

    decision: str = PENDING
    invalidated: bool = False
    link_method: str | None = None
    source_path: str | None = None
    q: str | None = None


def _decks_by_source(snapshot: VaultSnapshot) -> dict[str, Deck]:
    return {nfc(deck.source_path): deck for deck in snapshot.decks}


def _target(snapshot: VaultSnapshot, target_note: str) -> dict[str, object]:
    path = snapshot.unique_note(target_note)
    item = snapshot.item(path) if path is not None else None
    return {
        "name": target_note,
        "path": path,
        "title": item.title if item is not None else None,
        "type": item.type if item is not None else None,
    }


def candidate_view(
    snapshot: VaultSnapshot, stored: StoredCandidate, deck: Deck | None
) -> dict[str, object]:
    """``Candidate``: the frontmatter values, the target and the deck's files."""
    slide = deck.slide(stored.record.slide_number) if deck is not None else None
    return {
        "path": stored.path,
        "sha256": stored.sha256,
        **candidate_values(stored.record),
        "target": _target(snapshot, stored.record.target_note),
        "slide_image_path": slide.image if slide is not None else None,
        "import_path": deck.path if deck is not None else None,
    }


def slide_text_of(deck: Deck | None, slide_number: int) -> str | None:
    """The NFC text of the slide now, the basis of ``evidence_span``."""
    text = deck.slide_text(slide_number) if deck is not None else None
    return nfc(text) if text is not None else None


def evidence_span(deck: Deck | None, stored: StoredCandidate) -> tuple[int, int] | None:
    text = slide_text_of(deck, stored.record.slide_number)
    if text is None:
        return None
    return find_evidence_span(text, stored.record.evidence_sentence)


def candidate_detail(
    snapshot: VaultSnapshot, stored: StoredCandidate
) -> dict[str, object]:
    """``CandidateDetail``: the candidate, its slide, span and target excerpt."""
    deck = snapshot.deck_by_source(stored.record.source_path)
    span = evidence_span(deck, stored)
    target_path = snapshot.unique_note(stored.record.target_note)
    target_file = snapshot.read(target_path) if target_path is not None else None
    excerpt = (
        parse_note(target_file.text).body[:TARGET_EXCERPT_CHARS]
        if target_file is not None
        else None
    )
    return {
        **candidate_view(snapshot, stored, deck),
        "slide_text": slide_text_of(deck, stored.record.slide_number),
        "evidence_span": list(span) if span is not None else None,
        "target_excerpt": excerpt,
        "target_sha256": target_file.sha256 if target_file is not None else None,
    }


def read_candidate_file(paths: VaultPathConfig, path: str) -> StoredCandidate | None:
    """The candidate at ``path``; ``None`` when it is missing or not a valid one."""
    file = read_note_file(paths, path)
    return parse_candidate(file) if file is not None else None


def _matches(stored: StoredCandidate, wanted: CandidateFilter) -> bool:
    record = stored.record
    if wanted.link_method is not None and record.link_method != wanted.link_method:
        return False
    if wanted.source_path is not None and nfc(record.source_path) != nfc(
        wanted.source_path
    ):
        return False
    if wanted.q:
        needle = nfc(wanted.q).casefold()
        haystacks = (record.evidence_sentence, record.target_note)
        if not any(needle in nfc(text).casefold() for text in haystacks):
            return False
    return True


def _count_key(stored: StoredCandidate) -> str:
    record = stored.record
    if record.decision == PENDING and record.invalidated:
        return "invalidated"
    return record.decision


def _listed(stored: StoredCandidate, wanted: CandidateFilter) -> bool:
    """The decision tab; an invalidated pending one only when asked for (5.5)."""
    record = stored.record
    if wanted.decision not in (ALL_DECISIONS, record.decision):
        return False
    hidden = record.decision == PENDING and record.invalidated
    return wanted.invalidated or not hidden


def _sort_key(stored: StoredCandidate) -> tuple[float, str]:
    confidence = stored.record.confidence
    return (-(confidence if confidence is not None else -1.0), stored.path)


def list_candidates(
    snapshot: VaultSnapshot, wanted: CandidateFilter
) -> tuple[list[dict[str, object]], dict[str, int]]:
    """The candidates of the tab, most confident first, and the four counts."""
    matching = [c for c in snapshot.candidates if _matches(c, wanted)]
    counts = dict.fromkeys(COUNT_KEYS, 0)
    for stored in matching:
        key = _count_key(stored)
        if key in counts:
            counts[key] += 1
    decks = _decks_by_source(snapshot)
    listed = sorted((c for c in matching if _listed(c, wanted)), key=_sort_key)
    items = [
        candidate_view(snapshot, c, decks.get(nfc(c.record.source_path)))
        for c in listed
    ]
    return items, counts


# --- related slides (05 3.2) ----------------------------------------------------------


@dataclass(frozen=True)
class RelatedSlide:
    import_path: str
    deck: str
    slide_number: int
    image_path: str | None
    link_method: str | None
    evidence_sentence: str | None
    candidate_path: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "import_path": self.import_path,
            "deck": self.deck,
            "slide_number": self.slide_number,
            "image_path": self.image_path,
            "link_method": self.link_method,
            "evidence_sentence": self.evidence_sentence,
            "candidate_path": self.candidate_path,
        }


def _unique(indexer: Indexer, name: str | None) -> str | None:
    if not name:
        return None
    found = indexer.find_by_name(name)
    return found[0] if len(found) == 1 else None


def _image(deck: Deck | None, number: int) -> str | None:
    slide = deck.slide(number) if deck is not None else None
    return slide.image if slide is not None else None


def _target_slides(deck: Deck) -> list[RelatedSlide]:
    return [
        RelatedSlide(
            deck.path, deck.deck_name, slide.number, slide.image, None, None, None
        )
        for slide in deck.note.slides
    ]


def _knowledge_slides(
    indexer: Indexer, paths: VaultPathConfig, knowledge_path: str, note_path: str
) -> list[RelatedSlide]:
    file = read_note_file(paths, knowledge_path)
    if file is None:
        return []
    try:
        note = parse_knowledge_note(file.text)
    except KnowledgeNoteFormatError:
        return []
    import_path = _unique(indexer, note.import_note)
    deck_file = read_note_file(paths, import_path) if import_path is not None else None
    deck = parse_deck(deck_file) if deck_file is not None else None
    wanted = nfc(note_path)
    slides = []
    for entry in note.entries:
        if indexer.resolve_link(entry.target_note).path != wanted:
            continue
        slides.append(
            RelatedSlide(
                import_path=import_path or "",
                deck=note.deck_name,
                slide_number=entry.slide_number,
                image_path=_image(deck, entry.slide_number),
                link_method=entry.link_method,
                evidence_sentence=entry.evidence_sentence,
                candidate_path=_unique(indexer, entry.candidate_note),
            )
        )
    return [slide for slide in slides if slide.import_path]


def _backlink_sources(indexer: Indexer, note_path: str) -> Iterable[tuple[str, str]]:
    """``(path, type)`` of import and knowledge notes linking here, once each."""
    seen: set[str] = set()
    for link in indexer.links_of(note_path).backlinks:
        if link.path in seen or link.type not in (
            IMPORT_NOTE_TYPE,
            KNOWLEDGE_NOTE_TYPE,
        ):
            continue
        if link.type == IMPORT_NOTE_TYPE and link.field != IMPORT_TARGET_FIELD:
            continue
        seen.add(link.path)
        yield link.path, link.type


def related_slides(
    indexer: Indexer, paths: VaultPathConfig, note_path: str
) -> list[RelatedSlide]:
    """05 3.2 ``RelatedSlide`` items of ``note_path``, by deck and slide."""
    found: list[RelatedSlide] = []
    for path, note_type in _backlink_sources(indexer, note_path):
        if note_type == KNOWLEDGE_NOTE_TYPE:
            found.extend(_knowledge_slides(indexer, paths, path, note_path))
            continue
        file = read_note_file(paths, path)
        deck = parse_deck(file) if file is not None else None
        if deck is not None:
            found.extend(_target_slides(deck))
    return sorted(found, key=_related_key)


def _related_key(slide: RelatedSlide) -> tuple[str, int, bool, str]:
    return (
        slide.import_path,
        slide.slide_number,
        slide.link_method is not None,
        slide.candidate_path or "",
    )


def related_slide_dicts(
    indexer: Indexer, paths: VaultPathConfig, note_path: str
) -> Sequence[dict[str, object]]:
    return [slide.to_dict() for slide in related_slides(indexer, paths, note_path)]
