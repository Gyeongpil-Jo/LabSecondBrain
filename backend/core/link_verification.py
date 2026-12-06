"""Backend checks of Track B model output (docs 04 2.4). Pure functions.

The structured-output schema only fixes the JSON shape. Whether the quoted
evidence really is on the named slide, whether the target is one of the notes
retrieved for this batch, and the numeric limits are checked here. Passing
these checks means "the quote is on that slide and the target was retrieved",
never that the link is right: a person decides that on the approvals screen.
"""

from __future__ import annotations

import math
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from backend.core.claude_client import (
    NOTE_ALIASES,
    CandidateNote,
    LinkCandidate,
    RejectedCandidate,
    SlideInput,
    VerifiedCandidate,
)

MIN_EVIDENCE_CHARS = 8
MAX_CANDIDATES_PER_SLIDE = 3
REASON_MAX_CHARS = 300
CONFIDENCE_MIN = 0.0
CONFIDENCE_MAX = 1.0

ZERO_WIDTH_CHARS = frozenset("\u200b\u200c\u200d\u2060\ufeff\u00ad")
SINGLE_QUOTE_CHARS = frozenset("\u2018\u2019\u201a\u201b")
DOUBLE_QUOTE_CHARS = frozenset("\u201c\u201d\u201e\u201f")
DASH_CHARS = frozenset("\u2010\u2011\u2012\u2013\u2014\u2212")


class RejectionCode(StrEnum):
    """Why a proposed candidate was dropped, in the order the checks run."""

    UNKNOWN_SLIDE = "unknown_slide"
    TARGET_NOT_IN_SET = "target_not_in_set"
    EVIDENCE_EMPTY = "evidence_empty"
    EVIDENCE_TOO_SHORT = "evidence_too_short"
    EVIDENCE_NOT_FOUND = "evidence_not_found"
    CONFIDENCE_OUT_OF_RANGE = "confidence_out_of_range"
    DUPLICATE = "duplicate"
    OVER_SLIDE_LIMIT = "over_slide_limit"


# --- normalisation -----------------------------------------------------------


@dataclass(frozen=True)
class _Normalized:
    """Normalised text plus, for each of its characters, the source index."""

    text: str
    origins: tuple[int, ...]


def _fold_char(char: str) -> str:
    """Steps 1-3 of 04 2.4 for one NFC character (step 4 needs context)."""
    return "".join(
        _fold_punctuation(part)
        for part in unicodedata.normalize("NFKC", char)
        if part not in ZERO_WIDTH_CHARS
    )


def _fold_punctuation(char: str) -> str:
    if char in SINGLE_QUOTE_CHARS:
        return "'"
    if char in DOUBLE_QUOTE_CHARS:
        return '"'
    if char in DASH_CHARS:
        return "-"
    return char


def _normalize_with_origins(nfc_text: str) -> _Normalized:
    """Normalise ``nfc_text`` and remember where every output character came from.

    A run of whitespace becomes one space that points at the run's first
    character; leading and trailing whitespace is dropped.
    """
    chars: list[str] = []
    origins: list[int] = []
    pending_space: int | None = None
    for index, source_char in enumerate(nfc_text):
        for char in _fold_char(source_char):
            if char.isspace():
                if pending_space is None:
                    pending_space = index
                continue
            if pending_space is not None and chars:
                chars.append(" ")
                origins.append(pending_space)
            pending_space = None
            chars.append(char)
            origins.append(index)
    return _Normalized("".join(chars), tuple(origins))


def normalize_evidence(text: str) -> str:
    """NFC, per-character NFKC, drop zero-width characters, fold quotes and
    dashes, collapse whitespace (``\\x0b`` included) and strip. Case is kept."""
    return _normalize_with_origins(unicodedata.normalize("NFC", text)).text


def find_evidence_span(slide_text: str, evidence: str) -> tuple[int, int] | None:
    """``[start, end)`` of ``evidence`` in the NFC form of ``slide_text``.

    Offsets count code points (Python string indices), not UTF-16 units. The
    match is between the normalised forms, so soft line breaks, ligatures and
    curly quotes in the slide still match. ``None`` when it is not there.
    """
    needle = normalize_evidence(evidence)
    if not needle:
        return None
    haystack = _normalize_with_origins(unicodedata.normalize("NFC", slide_text))
    found = haystack.text.find(needle)
    if found < 0:
        return None
    last = found + len(needle) - 1
    return haystack.origins[found], haystack.origins[last] + 1


# --- verification ------------------------------------------------------------


def collapse_whitespace(text: str) -> str:
    return " ".join(text.split())


def _confidence_in_range(confidence: float) -> bool:
    return math.isfinite(confidence) and CONFIDENCE_MIN <= confidence <= CONFIDENCE_MAX


@dataclass(frozen=True)
class _Passed:
    """A candidate that passed checks 1-6, waiting for the ranking checks."""

    position: int
    candidate: LinkCandidate
    evidence: str

    @property
    def pair(self) -> tuple[int, str]:
        return self.candidate.slide_number, self.candidate.target_note

    @property
    def confidence(self) -> float:
        return self.candidate.confidence


class _BatchChecker:
    """Checks 1-6 of 04 2.4 against one batch's slides and aliased notes."""

    def __init__(
        self, slides: Sequence[SlideInput], notes: Sequence[CandidateNote]
    ) -> None:
        self._slide_texts = {
            slide.slide_number: normalize_evidence(slide.text) for slide in slides
        }
        self._notes = dict(zip(NOTE_ALIASES, notes, strict=False))

    def note(self, alias: str) -> CandidateNote:
        return self._notes[alias]

    def first_failure(self, candidate: LinkCandidate, evidence: str) -> str | None:
        slide_text = self._slide_texts.get(candidate.slide_number)
        if slide_text is None:
            return RejectionCode.UNKNOWN_SLIDE
        if candidate.target_note not in self._notes:
            return RejectionCode.TARGET_NOT_IN_SET
        if not evidence:
            return RejectionCode.EVIDENCE_EMPTY
        if len(evidence) < MIN_EVIDENCE_CHARS:
            return RejectionCode.EVIDENCE_TOO_SHORT
        if evidence not in slide_text:
            return RejectionCode.EVIDENCE_NOT_FOUND
        if not _confidence_in_range(candidate.confidence):
            return RejectionCode.CONFIDENCE_OUT_OF_RANGE
        return None


def _rank_key(item: _Passed) -> tuple[float, int]:
    """Higher confidence first; the model's earlier proposal wins a tie."""
    return -item.confidence, item.position


def _partition(
    items: Sequence[_Passed], winners: set[int]
) -> tuple[list[_Passed], list[_Passed]]:
    """Split ``items`` (kept in their order) by whether their position won."""
    return (
        [item for item in items if item.position in winners],
        [item for item in items if item.position not in winners],
    )


def _best_per_pair(items: Sequence[_Passed]) -> tuple[list[_Passed], list[_Passed]]:
    """Check 7: keep the highest-confidence candidate of each (slide, target)."""
    best: dict[tuple[int, str], int] = {}
    for item in sorted(items, key=_rank_key):
        best.setdefault(item.pair, item.position)
    return _partition(items, set(best.values()))


def _top_per_slide(items: Sequence[_Passed]) -> tuple[list[_Passed], list[_Passed]]:
    """Check 8: keep the ``MAX_CANDIDATES_PER_SLIDE`` most confident per slide."""
    kept_per_slide: Counter[int] = Counter()
    winners: set[int] = set()
    for item in sorted(items, key=_rank_key):
        slide_number = item.candidate.slide_number
        if kept_per_slide[slide_number] < MAX_CANDIDATES_PER_SLIDE:
            kept_per_slide[slide_number] += 1
            winners.add(item.position)
    return _partition(items, winners)


def _rejected(candidate: LinkCandidate, code: str) -> RejectedCandidate:
    return RejectedCandidate(
        slide_number=candidate.slide_number,
        target_note=candidate.target_note,
        code=str(code),
    )


def _verified(item: _Passed, note: CandidateNote) -> VerifiedCandidate:
    return VerifiedCandidate(
        slide_number=item.candidate.slide_number,
        evidence_sentence=item.evidence,
        target_note=note.name,
        target_path=note.path,
        reason=collapse_whitespace(item.candidate.reason)[:REASON_MAX_CHARS],
        confidence=item.candidate.confidence,
    )


def verify_candidates(
    candidates: list[LinkCandidate],
    slides: list[SlideInput],
    notes: list[CandidateNote],
) -> tuple[list[VerifiedCandidate], list[RejectedCandidate]]:
    """Run the eight checks of 04 2.4 on one batch's model output.

    ``notes`` are the batch's candidate notes in alias order (``N1`` first).
    Accepted candidates keep the model's order, carry the normalised evidence
    and the resolved note name and path. Rejected ones carry the alias as given
    and the first failed check's code; they are for logs only.
    """
    checker = _BatchChecker(slides, notes)
    rejected: list[RejectedCandidate] = []
    passed: list[_Passed] = []
    for position, candidate in enumerate(candidates):
        evidence = normalize_evidence(candidate.evidence_sentence)
        failure = checker.first_failure(candidate, evidence)
        if failure is None:
            passed.append(_Passed(position, candidate, evidence))
        else:
            rejected.append(_rejected(candidate, failure))
    unique, duplicates = _best_per_pair(passed)
    rejected.extend(
        _rejected(item.candidate, RejectionCode.DUPLICATE) for item in duplicates
    )
    kept, over_limit = _top_per_slide(unique)
    rejected.extend(
        _rejected(item.candidate, RejectionCode.OVER_SLIDE_LIMIT) for item in over_limit
    )
    accepted = [
        _verified(item, checker.note(item.candidate.target_note)) for item in kept
    ]
    return accepted, rejected
