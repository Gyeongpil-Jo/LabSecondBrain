"""Verification of Track B model output (docs 04 2.4)."""

from __future__ import annotations

import math

import pytest

from backend.core.claude_client import (
    CandidateNote,
    LinkCandidate,
    RejectedCandidate,
    SlideInput,
    VerifiedCandidate,
)
from backend.core.link_verification import (
    MAX_CANDIDATES_PER_SLIDE,
    MIN_EVIDENCE_CHARS,
    REASON_MAX_CHARS,
    RejectionCode,
    find_evidence_span,
    normalize_evidence,
    verify_candidates,
)

SLIDE_ONE = "Twisted bilayer graphene\x0bTc rises to 1.7 K at the magic angle."
SLIDE_TWO = "임계온도가 매직 앵글에서 1.7 K까지 올라간다.\n발표자 노트: 비교 필요"


def slides() -> list[SlideInput]:
    return [
        SlideInput(slide_number=1, text=SLIDE_ONE),
        SlideInput(slide_number=2, text=SLIDE_TWO),
    ]


def notes(count: int = 2) -> list[CandidateNote]:
    return [
        CandidateNote(
            name=f"@paper{number}",
            path=f"40_Literature/@paper{number}.md",
            type="literature",
            title=f"Paper {number}",
            summary=f"Summary {number}.",
        )
        for number in range(1, count + 1)
    ]


def candidate(
    evidence: str = "Tc rises to 1.7 K at the magic angle.",
    *,
    slide_number: int = 1,
    target: str = "N1",
    confidence: float = 0.8,
    reason: str = "Same critical temperature.",
) -> LinkCandidate:
    return LinkCandidate.model_validate(
        {
            "slide_number": slide_number,
            "evidence_sentence": evidence,
            "target_note": target,
            "reason": reason,
            "confidence": confidence,
        }
    )


def codes(rejected: list[RejectedCandidate]) -> list[str]:
    return [item.code for item in rejected]


# --- normalize_evidence ------------------------------------------------------


def test_normalize_evidence_folds_width_quotes_dashes_and_spaces() -> None:
    raw = "\u201cＴｃ\u201d\u00a0rises\u2014to\t1.7\u2009K\u2019s \n\x0b peak\u2212"
    assert normalize_evidence(raw) == '"Tc" rises-to 1.7 K\'s peak-'


def test_normalize_evidence_removes_zero_width_characters() -> None:
    raw = "mag\u200bic\u200c an\u200dg\u2060le\ufeff soft\u00adhyphen"
    assert normalize_evidence(raw) == "magic angle softhyphen"


def test_normalize_evidence_composes_nfc_and_expands_ligatures() -> None:
    decomposed_hangul = "\u1112\u1161\u11ab"  # 한 as conjoining jamo
    assert normalize_evidence(f"{decomposed_hangul} \ufb01eld") == "한 field"


def test_normalize_evidence_keeps_case() -> None:
    assert normalize_evidence("  Raman 2D Peak  ") == "Raman 2D Peak"


# --- find_evidence_span ------------------------------------------------------


def test_find_evidence_span_matches_across_soft_line_breaks() -> None:
    slide_text = "Linewidth grows\x0bfrom 26 to\n\nabove 40 cm⁻¹"
    span = find_evidence_span(slide_text, "Linewidth grows from 26 to above 40")
    assert span == (0, slide_text.index("40") + 2)


def test_find_evidence_span_counts_code_points_outside_bmp() -> None:
    slide_text = "𝛼 phase 😀 then the 𠀋 sample shows a sharp peak"
    evidence = "the 𠀋 sample shows"
    span = find_evidence_span(slide_text, evidence)
    start = slide_text.index(evidence)
    assert start == 15, "code points: the astral characters count once each"
    assert span == (start, start + len(evidence))
    assert slide_text[span[0] : span[1]] == evidence


def test_find_evidence_span_maps_back_to_nfc_slide_text() -> None:
    slide_text = "Peak\u00a0at \ufb01eld \u201chigh\u201d"
    span = find_evidence_span(slide_text, 'field "high"')
    assert span is not None
    assert slide_text[span[0] : span[1]] == "\ufb01eld \u201chigh\u201d"


def test_find_evidence_span_is_relative_to_nfc_form_of_slide_text() -> None:
    slide_text = "\u1112\u1161\u11ab 그래핀 측정"  # first syllable decomposed
    span = find_evidence_span(slide_text, "그래핀 측정")
    assert span == (2, 8)


def test_find_evidence_span_skips_zero_width_characters() -> None:
    slide_text = "Tc ri\u200bses to 1.7 K"
    span = find_evidence_span(slide_text, "rises to 1.7 K")
    assert span == (3, len(slide_text))


def test_find_evidence_span_missing_or_empty_evidence_returns_none() -> None:
    assert find_evidence_span(SLIDE_ONE, "not on this slide at all") is None
    assert find_evidence_span(SLIDE_ONE, " \u200b ") is None


# --- verify_candidates -------------------------------------------------------


def test_verify_candidates_accepts_quote_and_resolves_alias() -> None:
    accepted, rejected = verify_candidates(
        [candidate("Tc  rises to 1.7\u00a0K at the magic angle.", target="N2")],
        slides(),
        notes(),
    )
    assert rejected == []
    assert accepted == [
        VerifiedCandidate(
            slide_number=1,
            evidence_sentence="Tc rises to 1.7 K at the magic angle.",
            target_note="@paper2",
            target_path="40_Literature/@paper2.md",
            reason="Same critical temperature.",
            confidence=0.8,
        )
    ]


def test_verify_candidates_rejects_empty_short_and_missing_evidence() -> None:
    other_slide_sentence = "임계온도가 매직 앵글에서 1.7 K까지 올라간다."
    seven_chars = "Twisted"
    assert len(seven_chars) == MIN_EVIDENCE_CHARS - 1
    accepted, rejected = verify_candidates(
        [
            candidate(""),
            candidate(" "),
            candidate(seven_chars),
            candidate(other_slide_sentence, slide_number=1),
        ],
        slides(),
        notes(),
    )
    assert accepted == []
    assert codes(rejected) == [
        RejectionCode.EVIDENCE_EMPTY,
        RejectionCode.EVIDENCE_EMPTY,
        RejectionCode.EVIDENCE_TOO_SHORT,
        RejectionCode.EVIDENCE_NOT_FOUND,
    ]


def test_verify_candidates_minimum_length_counts_normalized_text() -> None:
    _, rejected = verify_candidates([candidate("Twisted  ")], slides(), notes())
    assert rejected == [
        RejectedCandidate(slide_number=1, target_note="N1", code="evidence_too_short")
    ]
    exactly_minimum = "wisted b"
    assert len(exactly_minimum) == MIN_EVIDENCE_CHARS
    accepted, rejected = verify_candidates(
        [candidate(exactly_minimum)], slides(), notes()
    )
    assert rejected == []
    assert accepted[0].evidence_sentence == exactly_minimum


def test_verify_candidates_rejects_target_outside_retrieved_set() -> None:
    accepted, rejected = verify_candidates(
        [candidate(target="N3"), candidate(target="N12")], slides(), notes(2)
    )
    assert accepted == []
    assert rejected == [
        RejectedCandidate(slide_number=1, target_note="N3", code="target_not_in_set"),
        RejectedCandidate(slide_number=1, target_note="N12", code="target_not_in_set"),
    ]


def test_verify_candidates_rejects_slide_outside_batch() -> None:
    accepted, rejected = verify_candidates(
        [candidate(slide_number=3)], slides(), notes()
    )
    assert accepted == []
    assert codes(rejected) == [RejectionCode.UNKNOWN_SLIDE]


@pytest.mark.parametrize("confidence", [-0.01, 1.01, math.inf, math.nan])
def test_verify_candidates_rejects_confidence_out_of_range(confidence: float) -> None:
    accepted, rejected = verify_candidates(
        [candidate(confidence=confidence)], slides(), notes()
    )
    assert accepted == []
    assert codes(rejected) == [RejectionCode.CONFIDENCE_OUT_OF_RANGE]


@pytest.mark.parametrize("confidence", [0.0, 1.0])
def test_verify_candidates_accepts_confidence_bounds(confidence: float) -> None:
    accepted, rejected = verify_candidates(
        [candidate(confidence=confidence)], slides(), notes()
    )
    assert rejected == []
    assert accepted[0].confidence == confidence


def test_verify_candidates_checks_run_in_documented_order() -> None:
    # Unknown slide wins over every later check, the target over the evidence.
    accepted, rejected = verify_candidates(
        [
            candidate("", slide_number=9, target="N7", confidence=5.0),
            candidate("", target="N7", confidence=5.0),
            candidate("short", confidence=5.0),
            candidate("not on the slide at all", confidence=5.0),
        ],
        slides(),
        notes(),
    )
    assert accepted == []
    assert codes(rejected) == [
        RejectionCode.UNKNOWN_SLIDE,
        RejectionCode.TARGET_NOT_IN_SET,
        RejectionCode.EVIDENCE_TOO_SHORT,
        RejectionCode.EVIDENCE_NOT_FOUND,
    ]


def test_verify_candidates_keeps_highest_confidence_duplicate() -> None:
    accepted, rejected = verify_candidates(
        [
            candidate(confidence=0.4),
            candidate("Twisted bilayer graphene", confidence=0.9),
            candidate(confidence=0.9),
        ],
        slides(),
        notes(),
    )
    assert [(item.evidence_sentence, item.confidence) for item in accepted] == [
        ("Twisted bilayer graphene", 0.9)
    ]
    assert codes(rejected) == [RejectionCode.DUPLICATE, RejectionCode.DUPLICATE]


def test_verify_candidates_keeps_top_three_per_slide() -> None:
    many_notes = notes(5)
    proposals = [
        candidate(target=f"N{number}", confidence=number / 10) for number in range(1, 6)
    ]
    proposals.append(
        candidate(
            "임계온도가 매직 앵글에서", slide_number=2, target="N1", confidence=0.05
        )
    )
    accepted, rejected = verify_candidates(proposals, slides(), many_notes)
    assert MAX_CANDIDATES_PER_SLIDE == 3
    assert sorted((item.slide_number, item.target_note) for item in accepted) == [
        (1, "@paper3"),
        (1, "@paper4"),
        (1, "@paper5"),
        (2, "@paper1"),
    ]
    assert rejected == [
        RejectedCandidate(slide_number=1, target_note="N1", code="over_slide_limit"),
        RejectedCandidate(slide_number=1, target_note="N2", code="over_slide_limit"),
    ]


def test_verify_candidates_preserves_model_order_of_accepted() -> None:
    accepted, _ = verify_candidates(
        [
            candidate(target="N1", confidence=0.2),
            candidate(target="N2", confidence=0.9),
        ],
        slides(),
        notes(),
    )
    assert [item.target_note for item in accepted] == ["@paper1", "@paper2"]


def test_verify_candidates_collapses_and_truncates_reason() -> None:
    long_reason = "  slide\n\tmatches  " + "x" * 400
    accepted, _ = verify_candidates([candidate(reason=long_reason)], slides(), notes())
    reason = accepted[0].reason
    assert reason.startswith("slide matches x")
    assert len(reason) == REASON_MAX_CHARS


def test_verify_candidates_uses_full_slide_text_beyond_send_limit() -> None:
    tail = "Late sentence beyond the send limit."
    long_slide = SlideInput(slide_number=1, text="a " * 4_000 + tail)
    accepted, rejected = verify_candidates([candidate(tail)], [long_slide], notes())
    assert rejected == []
    assert accepted[0].evidence_sentence == tail


def test_verify_candidates_stored_evidence_is_substring_of_normalized_slide() -> None:
    slide = SlideInput(
        slide_number=1, text="\u201cQuoted\u201d\u00a0result\x0bwith \ufb01t \u2014 2 K"
    )
    accepted, _ = verify_candidates(
        [candidate('"Quoted" result with fit - 2 K')], [slide], notes()
    )
    assert accepted[0].evidence_sentence in normalize_evidence(slide.text)
