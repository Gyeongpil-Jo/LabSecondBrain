"""Track B inputs and outputs around ``ClaudeService`` (docs 03 5.4, 04 2.1).

- ``build_corpus``: the ``{literature}`` and ``{concepts}`` notes of every
  installed profile; literature is one document per citekey (import note title
  and body, then the interpretation note's body), named by the 03 5.2 rule.
- ``plan_requests``: slides in number order, eight per batch; each batch gets the
  union of the slides' BM25 top four (score above zero), best twelve first.
  Slides whose normalised text is shorter than eight characters and batches
  without a candidate note are not sent.
- ``select_new_candidates``: the verified answers, most confident twenty first,
  minus what Track A already links, what a person rejected for the same slide
  text, and what already has a file (an invalidated pending one is revived).

Nothing here calls the model or writes; ``knowledge_linker`` does both.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Final

from backend.core.bm25 import MAX_DOC_CHARS, Bm25Index
from backend.core.claude_client import (
    MAX_CANDIDATE_NOTES,
    MAX_SLIDES_PER_BATCH,
    CandidateNote,
    LinkSuggestionRequest,
    SlideInput,
    VerifiedCandidate,
)
from backend.core.link_verification import MIN_EVIDENCE_CHARS, normalize_evidence
from backend.core.note_file import parse_note
from backend.core.ppt_format import CandidateRecord, candidate_name
from backend.core.profile_registry import ProfileRegistry
from backend.core.vault_indexer import TreeItem
from backend.workers.knowledge_store import (
    CONCEPTS_ROLE,
    LITERATURE_ROLE,
    Deck,
    StoredCandidate,
    VaultSnapshot,
    under_folder,
)
from backend.workers.knowledge_track_a import (
    CITEKEY_KEY,
    AutoLink,
    citekey_of,
    literature_target_name,
)

BM25_TOP_K: Final = 4
SUMMARY_MAX_CHARS: Final = 600
MAX_STORED_CANDIDATES: Final = 20
LLM_INFERRED: Final = "llm_inferred"
PENDING: Final = "pending"
REJECTED: Final = "rejected"
HEADING_PREFIX: Final = "# "
LINE_BREAK: Final = "\n"


@dataclass(frozen=True)
class CorpusDoc:
    """One retrievable note: what the model sees and what BM25 ranks."""

    note: CandidateNote
    text: str


@dataclass
class _LiteratureGroup:
    citekey: str
    import_item: TreeItem | None = None
    note_item: TreeItem | None = None
    parts: list[str] = field(default_factory=list)


def body_summary(body: str) -> str:
    """The body without its first heading line, first 600 characters (5.4 step 4)."""
    lines = body.strip().split(LINE_BREAK)
    if lines and lines[0].startswith(HEADING_PREFIX):
        lines = lines[1:]
    return LINE_BREAK.join(lines).strip()[:SUMMARY_MAX_CHARS]


def _title(item: TreeItem) -> str:
    return item.title or item.name


def _candidate_note(item: TreeItem, name: str, body: str) -> CandidateNote:
    return CandidateNote(
        name=name,
        path=item.path,
        type=item.type or "",
        title=_title(item),
        summary=body_summary(body),
    )


def _corpus_items(snapshot: VaultSnapshot, registry: ProfileRegistry) -> list[TreeItem]:
    folders = [
        *registry.role_paths(LITERATURE_ROLE),
        *registry.role_paths(CONCEPTS_ROLE),
    ]
    return [item for item in snapshot.items() if under_folder(item.path, folders)]


def build_corpus(snapshot: VaultSnapshot, registry: ProfileRegistry) -> list[CorpusDoc]:
    """Literature (one document per citekey) and concept notes (03 5.4 step 2)."""
    found = registry.literature()
    literature_types = (
        {found[1].import_entity, found[1].note_entity} if found is not None else set()
    )
    note_type = found[1].note_entity if found is not None else None
    groups: dict[str, _LiteratureGroup] = {}
    docs: list[CorpusDoc] = []
    for item in _corpus_items(snapshot, registry):
        file = snapshot.read(item.path)
        if file is None:
            continue
        parsed = parse_note(file.text)
        if item.type not in literature_types:
            text = f"{_title(item)}{LINE_BREAK}{parsed.body}"
            docs.append(CorpusDoc(_candidate_note(item, item.name, parsed.body), text))
            continue
        citekey = citekey_of(item.name, parsed.values().get(CITEKEY_KEY))
        group = groups.setdefault(citekey, _LiteratureGroup(citekey))
        if item.type == note_type:
            group.note_item = item
            group.parts.append(parsed.body)
        else:
            group.import_item = item
            group.parts.insert(0, f"{_title(item)}{LINE_BREAK}{parsed.body}")
    docs.extend(_literature_docs(snapshot, groups.values()))
    return docs


def _literature_docs(
    snapshot: VaultSnapshot, groups: Iterable[_LiteratureGroup]
) -> Iterator[CorpusDoc]:
    for group in groups:
        names = {group.note_item.name} if group.note_item is not None else set()
        name = literature_target_name(group.citekey, names)
        target = group.note_item if group.note_item is not None else group.import_item
        if target is None:
            continue
        file = snapshot.read(target.path)
        body = parse_note(file.text).body if file is not None else ""
        text = LINE_BREAK.join(group.parts)
        yield CorpusDoc(_candidate_note(target, name, body), text)


# --- requests -------------------------------------------------------------------------


def _sendable_slides(deck: Deck) -> list[SlideInput]:
    slides = []
    for slide in deck.note.slides:
        text = deck.slide_text(slide.number) or ""
        if len(normalize_evidence(text)) >= MIN_EVIDENCE_CHARS:
            slides.append(SlideInput(slide_number=slide.number, text=text))
    return slides


def _chunks(items: Sequence[SlideInput], size: int) -> Iterator[list[SlideInput]]:
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


def _batch_notes(
    index: Bm25Index, corpus: Sequence[CorpusDoc], slides: Sequence[SlideInput]
) -> list[CandidateNote]:
    best: dict[str, float] = {}
    for slide in slides:
        for hit in index.top(slide.text, BM25_TOP_K):
            best[hit.doc_id] = max(best.get(hit.doc_id, 0.0), hit.score)
    ranked = sorted(best, key=lambda doc_id: (-best[doc_id], int(doc_id)))
    return [corpus[int(doc_id)].note for doc_id in ranked[:MAX_CANDIDATE_NOTES]]


def plan_requests(
    deck: Deck, corpus: Sequence[CorpusDoc]
) -> list[LinkSuggestionRequest]:
    """One request per batch of eight slides that found a candidate note."""
    if not corpus:
        return []
    docs = {str(position): doc.text for position, doc in enumerate(corpus)}
    index = Bm25Index(docs, max_doc_chars=MAX_DOC_CHARS)
    requests = []
    for slides in _chunks(_sendable_slides(deck), MAX_SLIDES_PER_BATCH):
        notes = _batch_notes(index, corpus, slides)
        if notes:
            requests.append(
                LinkSuggestionRequest(
                    deck_title=deck.title, slides=slides, candidates=notes
                )
            )
    return requests


# --- selection ------------------------------------------------------------------------


@dataclass(frozen=True)
class Selection:
    """New pending candidates to create and invalidated ones to revive."""

    created: list[CandidateRecord]
    revived: list[StoredCandidate]


def strongest(accepted: Sequence[VerifiedCandidate]) -> list[VerifiedCandidate]:
    """The ``MAX_STORED_CANDIDATES`` most confident answers (04 2.4); stable."""
    ordered = sorted(accepted, key=lambda item: -item.confidence)
    return ordered[:MAX_STORED_CANDIDATES]


def candidate_record(deck: Deck, answer: VerifiedCandidate) -> CandidateRecord | None:
    """A pending ``llm_inferred`` record of an answer; ``None`` for a lost slide."""
    slide_hash = deck.slide_hash(answer.slide_number)
    if slide_hash is None:
        return None
    return CandidateRecord(
        decision=PENDING,
        link_method=LLM_INFERRED,
        slide_number=answer.slide_number,
        evidence_sentence=answer.evidence_sentence,
        target_note=answer.target_note,
        reason=answer.reason,
        confidence=answer.confidence,
        invalidated=False,
        slide_hash=slide_hash,
        source_path=deck.source_path,
        source_sha256=deck.source_sha256,
        content_hash=deck.content_hash,
    )


def _rejected_for_same_text(
    record: CandidateRecord, existing: Collection[StoredCandidate]
) -> bool:
    return any(
        stored.record.decision == REJECTED
        and stored.pair == (record.slide_number, record.target_note)
        and stored.record.slide_hash == record.slide_hash
        for stored in existing
    )


def select_new_candidates(
    deck: Deck,
    accepted: Sequence[VerifiedCandidate],
    auto_links: Collection[AutoLink],
    existing: Collection[StoredCandidate],
    name_taken: Collection[str],
) -> Selection:
    """03 5.4 step 6: drop what is linked, rejected or already a file."""
    auto_pairs = {link.pair for link in auto_links}
    by_name = {stored.name: stored for stored in existing}
    created: list[CandidateRecord] = []
    revived: list[StoredCandidate] = []
    names_created: set[str] = set()
    for answer in strongest(accepted):
        record = candidate_record(deck, answer)
        if record is None or (record.slide_number, record.target_note) in auto_pairs:
            continue
        if _rejected_for_same_text(record, existing):
            continue
        name = candidate_name(record, deck_name=deck.deck_name)
        stored = by_name.get(name)
        if stored is not None:
            if stored.record.decision == PENDING and stored.record.invalidated:
                revived.append(stored)
            continue
        if name in name_taken or name in names_created:
            continue
        names_created.add(name)
        created.append(record)
    return Selection(created, revived)
