"""Okapi BM25 over a small in-memory corpus (docs 03 5.4 step 3). Pure.

The knowledge linker ranks literature and concept notes against each slide's
text with ``Bm25Index(docs).top(query, k)``. Tokens are taken after NFKC and
casefold: runs of two or more ASCII letters and digits, and character bigrams
of Hangul and Han runs. Bigrams let a query word with a particle attached
("그래핀은") or a compound written without spaces still meet the note's word.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass

BM25_K1 = 1.5
BM25_B = 0.75
MAX_DOC_CHARS = 20_000  # per document, docs 03 5.4 step 2
ASCII_MIN_TOKEN_CHARS = 2
BIGRAM = 2

_ASCII_RUN = "[a-z0-9]+"
_CJK_RUN = (
    "["
    "\u1100-\u11ff"  # Hangul Jamo
    "\u3130-\u318f"  # Hangul Compatibility Jamo
    "\ua960-\ua97f"  # Hangul Jamo Extended-A
    "\uac00-\ud7a3"  # Hangul Syllables
    "\ud7b0-\ud7ff"  # Hangul Jamo Extended-B
    "\u3400-\u4dbf"  # CJK Unified Ideographs Extension A
    "\u4e00-\u9fff"  # CJK Unified Ideographs
    "\uf900-\ufaff"  # CJK Compatibility Ideographs
    "\U00020000-\U0003134f"  # CJK Unified Ideographs Extensions B-G
    "]+"
)
_TOKEN_RUN = re.compile(f"(?P<ascii>{_ASCII_RUN})|(?P<cjk>{_CJK_RUN})")


def _bigrams(run: str) -> list[str]:
    return [run[start : start + BIGRAM] for start in range(len(run) - BIGRAM + 1)]


def tokenize(text: str) -> list[str]:
    """Tokens of ``text`` in order; repeated tokens are kept."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    tokens: list[str] = []
    for match in _TOKEN_RUN.finditer(folded):
        run = match.group()
        if match.lastgroup == "cjk":
            tokens.extend(_bigrams(run))
        elif len(run) >= ASCII_MIN_TOKEN_CHARS:
            tokens.append(run)
    return tokens


@dataclass(frozen=True)
class Bm25Hit:
    doc_id: str
    score: float


@dataclass(frozen=True)
class _Document:
    doc_id: str
    term_counts: Counter[str]
    length: int


def _document(doc_id: str, text: str) -> _Document:
    tokens = tokenize(text)
    return _Document(doc_id, Counter(tokens), len(tokens))


class Bm25Index:
    """Okapi BM25 (``k1=1.5``, ``b=0.75``) over ``docs`` (id to text).

    Only the first ``max_doc_chars`` characters of each text are indexed.
    The IDF is ``ln(1 + (N - df + 0.5) / (df + 0.5))``, so it never goes
    negative and a document sharing any query term scores above zero.
    """

    def __init__(
        self, docs: Mapping[str, str], *, max_doc_chars: int = MAX_DOC_CHARS
    ) -> None:
        self._documents = [
            _document(doc_id, text[:max_doc_chars]) for doc_id, text in docs.items()
        ]
        self._document_frequency: Counter[str] = Counter()
        for document in self._documents:
            self._document_frequency.update(document.term_counts.keys())
        total_length = sum(document.length for document in self._documents)
        self._average_length = (
            total_length / len(self._documents) if self._documents else 0.0
        )

    def __len__(self) -> int:
        return len(self._documents)

    def _idf(self, term: str) -> float:
        frequency = self._document_frequency[term]
        total = len(self._documents)
        return math.log(1 + (total - frequency + 0.5) / (frequency + 0.5))

    def _score(self, document: _Document, terms: set[str]) -> float:
        if not self._average_length:
            return 0.0
        length_norm = BM25_K1 * (
            1 - BM25_B + BM25_B * document.length / self._average_length
        )
        score = 0.0
        for term in terms:
            count = document.term_counts[term]
            if count:
                score += self._idf(term) * count * (BM25_K1 + 1) / (count + length_norm)
        return score

    def top(self, query: str, k: int) -> list[Bm25Hit]:
        """The ``k`` best documents with a score above zero, best first.

        Equal scores keep the order the documents were given in. Each distinct
        query token counts once.
        """
        terms = set(tokenize(query))
        if k <= 0 or not terms:
            return []
        scored = [
            Bm25Hit(document.doc_id, self._score(document, terms))
            for document in self._documents
        ]
        ranked = sorted(
            (hit for hit in scored if hit.score > 0),
            key=lambda hit: -hit.score,
        )
        return ranked[:k]
