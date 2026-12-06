"""Okapi BM25 ranking for Track B candidate retrieval (docs 03 5.4)."""

from __future__ import annotations

import math

import pytest

from backend.core.bm25 import (
    BM25_B,
    BM25_K1,
    MAX_DOC_CHARS,
    Bm25Hit,
    Bm25Index,
    tokenize,
)

# --- tokenize ----------------------------------------------------------------


def test_tokenize_english_keeps_ascii_alnum_runs_of_two_or_more() -> None:
    assert tokenize("A 2D Raman peak, at 1.7 K; Tc-rise") == [
        "2d",
        "raman",
        "peak",
        "at",
        "tc",
        "rise",
    ]


def test_tokenize_applies_nfkc_and_casefold() -> None:
    assert tokenize("ＧＲＡＰＨＥＮＥ ２Ｄ ﬁeld") == ["graphene", "2d", "field"]


def test_tokenize_korean_runs_become_character_bigrams() -> None:
    assert tokenize("그래핀은 측정") == ["그래", "래핀", "핀은", "측정"]


def test_tokenize_single_hangul_character_gives_no_token() -> None:
    assert tokenize("열 x") == []


def test_tokenize_han_runs_include_characters_outside_bmp() -> None:
    assert tokenize("超伝導𠀋") == ["超伝", "伝導", "導𠀋"]


def test_tokenize_mixed_script_splits_at_script_boundary() -> None:
    assert tokenize("TBG시료의 Raman측정") == [
        "tbg",
        "시료",
        "료의",
        "raman",
        "측정",
    ]


# --- Bm25Index ---------------------------------------------------------------


def test_bm25_finds_korean_term_with_particle() -> None:
    index = Bm25Index(
        {
            "@graphene": "그래핀 이중층의 전자 구조",
            "@magnet": "자성 박막 측정",
        }
    )
    hits = index.top("그래핀은 뒤틀린 이중층에서 초전도를 보인다", 4)
    assert [hit.doc_id for hit in hits] == ["@graphene"]
    assert hits[0].score > 0


def test_bm25_top_returns_only_positive_scores() -> None:
    index = Bm25Index({"a": "raman spectrum", "b": "transport data"})
    assert index.top("magnetometry", 4) == []


def test_bm25_top_orders_by_score_and_limits_to_k() -> None:
    index = Bm25Index(
        {
            "one": "raman",
            "two": "raman raman peak",
            "three": "raman raman raman peak width",
            "none": "transport",
        }
    )
    hits = index.top("raman peak", 2)
    assert len(hits) == 2
    assert hits[0].score >= hits[1].score
    assert {hit.doc_id for hit in hits} <= {"one", "two", "three"}


def test_bm25_ties_keep_insertion_order() -> None:
    index = Bm25Index({"z": "raman peak", "a": "raman peak", "m": "raman peak"})
    assert [hit.doc_id for hit in index.top("raman", 3)] == ["z", "a", "m"]


def test_bm25_rarer_term_scores_higher() -> None:
    index = Bm25Index(
        {
            "common": "graphene sample",
            "rare": "hbn sample",
            "x": "graphene film",
            "y": "graphene flake",
        }
    )
    hits = {hit.doc_id: hit.score for hit in index.top("graphene hbn", 4)}
    assert hits["rare"] > hits["common"]


def test_bm25_score_matches_okapi_formula() -> None:
    docs = {"d1": "raman raman peak", "d2": "peak width", "d3": "transport"}
    index = Bm25Index(docs)
    lengths = {"d1": 3, "d2": 2, "d3": 1}
    average = sum(lengths.values()) / len(lengths)
    total = len(docs)

    def idf(df: int) -> float:
        return math.log(1 + (total - df + 0.5) / (df + 0.5))

    def term(tf: int, length: int, df: int) -> float:
        norm = BM25_K1 * (1 - BM25_B + BM25_B * length / average)
        return idf(df) * tf * (BM25_K1 + 1) / (tf + norm)

    expected = term(2, 3, 1) + term(1, 3, 2)
    hits = index.top("raman peak", 3)
    assert hits[0] == Bm25Hit(doc_id="d1", score=pytest.approx(expected))
    assert (BM25_K1, BM25_B) == (1.5, 0.75)


def test_bm25_repeated_query_term_counts_once() -> None:
    index = Bm25Index({"d1": "raman peak", "d2": "transport"})
    once = index.top("raman", 1)[0].score
    assert index.top("raman raman raman", 1)[0].score == pytest.approx(once)


def test_bm25_shorter_document_scores_higher_for_same_term_count() -> None:
    index = Bm25Index(
        {
            "long": "raman " + " ".join(f"filler{n}" for n in range(30)),
            "short": "raman peak",
        }
    )
    assert [hit.doc_id for hit in index.top("raman", 2)] == ["short", "long"]


def test_bm25_document_text_beyond_size_budget_is_ignored() -> None:
    padding = "x" * MAX_DOC_CHARS
    index = Bm25Index({"late": padding + " superconductivity", "early": "magnet"})
    assert index.top("superconductivity", 4) == []


def test_bm25_custom_size_budget_applies_per_document() -> None:
    index = Bm25Index({"d": "raman spectrum"}, max_doc_chars=6)
    assert [hit.doc_id for hit in index.top("raman", 1)] == ["d"]
    assert index.top("spectrum", 1) == []


@pytest.mark.parametrize("k", [0, -1])
def test_bm25_non_positive_k_returns_nothing(k: int) -> None:
    index = Bm25Index({"d": "raman"})
    assert index.top("raman", k) == []


def test_bm25_empty_corpus_or_query_returns_nothing() -> None:
    assert Bm25Index({}).top("raman", 4) == []
    assert Bm25Index({"d": ""}).top("raman", 4) == []
    assert Bm25Index({"d": "raman"}).top(" , ", 4) == []


def test_bm25_len_counts_documents() -> None:
    assert len(Bm25Index({"a": "x", "b": "raman"})) == 2
