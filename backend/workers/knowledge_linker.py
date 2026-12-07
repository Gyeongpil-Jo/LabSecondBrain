"""The knowledge linker: slide-to-note links and their review (docs 03 5, D-17).

- **Track A** (``knowledge_track_a``) finds exact links in the slide text. They
  are never stored as files; every sync computes them again. A person removes
  one with ``unlink``: a ``rejected`` candidate written as ``human_edit``.
- **Track B** sends slides and BM25-retrieved notes to ``ClaudeService``. Every
  answer passed ``link_verification`` inside the service; the linker then writes
  only new ``pending`` candidate files, in an ``llm:track_b`` batch that the
  policy limits to creating candidates (02 3.2). A model answer cannot change a
  decision or any other note.
- **Sync** marks pending candidates of changed slides ``invalidated``, builds the
  applied set (automatic links plus approved candidates) and writes the deck's
  knowledge note with ``write_generated`` as ``agent`` /
  ``worker:knowledge_linker``. Only a person changes ``decision`` (approvals
  routes or the editor); the sync reads it and never writes it.

``KnowledgeLinker`` is the worker of the ``knowledge_sync`` and ``track_b`` job
kinds. ``install(ctx)`` registers it with the supervisor and the services.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from backend.app_context import NOTIFICATIONS, AppContext, ServiceKey
from backend.core.claude_client import LinkSuggestionResult, VerifiedCandidate
from backend.core.guardrails import (
    GuardrailViolationError,
    PathClass,
    PolicyLoadError,
    WriteOrigin,
)
from backend.core.knap_runner import KnapError, check_rendered, core_template_path
from backend.core.note_file import PatchValue
from backend.core.notifications import NotificationAction, NotificationService
from backend.core.ppt_format import (
    CANDIDATE_KEYS,
    CANDIDATE_TYPE,
    KNOWLEDGE_NOTE_KEYS,
    KNOWLEDGE_NOTE_TYPE,
    CandidateRecord,
    KnowledgeEntry,
    KnowledgeNote,
    candidate_name,
    candidate_values,
    candidate_variables,
    knowledge_note_values,
    knowledge_note_variables,
)
from backend.core.vault_indexer import IndexChange, Indexer
from backend.core.vault_writer import (
    NameConflictError,
    NoteExistsError,
    VaultWriter,
    WriteBatch,
    WriteResult,
)
from backend.workers.jobs import (
    PRIORITY_HUMAN,
    PRIORITY_PERIODIC,
    Job,
    JobFailedError,
    JobOutcome,
)
from backend.workers.knowledge_store import (
    CONCEPTS_ROLE,
    KNOWLEDGE_NOTE_SUFFIX,
    LITERATURE_ROLE,
    NOTE_EXT,
    PPT_IMPORTS_ROLE,
    PPT_KNOWLEDGE_ROLE,
    PPT_REVIEW_ROLE,
    SEPARATOR,
    TRACK_B_CONTENT_HASH_KEY,
    TRACK_B_NOT_RUN,
    TRACK_B_STATUS_KEY,
    Deck,
    KnowledgeFile,
    PathTest,
    StoredCandidate,
    VaultSnapshot,
    nfc,
    role_folder,
    sha256_hex,
    under_folder,
)
from backend.workers.knowledge_track_a import (
    AutoLink,
    LiteratureEntry,
    literature_entries,
    slide_auto_links,
    track_a_links,
)
from backend.workers.knowledge_track_b import (
    build_corpus,
    plan_requests,
    select_new_candidates,
)
from backend.workers.supervisor import (
    SUPERVISOR,
    WORKER_KNOWLEDGE_LINKER,
    BaseWorker,
    JobContext,
    SupervisorClosedError,
    Tick,
    WorkerSupervisor,
)

logger = logging.getLogger(__name__)

KIND_SYNC: Final = "knowledge_sync"
KIND_TRACK_B: Final = "track_b"
ALL_DECKS: Final = ""
ORIGIN_DETAIL: Final = "worker:knowledge_linker"
TRACK_B_DETAIL: Final = "llm:track_b"
SYNC_ACTION: Final = "sync knowledge {deck}"
TRACK_B_ACTION: Final = "suggest links {deck}"
TRACK_B_STATE_ACTION: Final = "track b {deck}"
UNLINK_ACTION: Final = "unlink slide {slide} of {deck}"

PENDING: Final = "pending"
APPROVED: Final = "approved"
REJECTED: Final = "rejected"
INVALIDATED_KEY: Final = "invalidated"
SLIDE_HASH_KEY: Final = "slide_hash"
SOURCE_SHA256_KEY: Final = "source_sha256"
CONTENT_HASH_KEY: Final = "content_hash"

TRACK_B_DISABLED: Final = "disabled"
TRACK_B_DONE: Final = "done"
TRACK_B_INCOMPLETE: Final = "incomplete"
TRACK_B_OK_STATUS: Final = "ok"
TRACK_B_INCOMPLETE_NOTICE: Final = "track_b_incomplete"
GENERATED_EDITED_CODE: Final = "generated_file_edited"
WRITES_SUSPENDED_CODE: Final = "writes_suspended"
INDEX_NOT_READY_CODE: Final = "index_not_ready"
DECK_NOT_FOUND_CODE: Final = "deck_not_found"
AUTO_LINK_NOT_FOUND_CODE: Final = "auto_link_not_found"
NO_FOLDER_CODE: Final = "role_folder_missing"
CHANGE_MODIFIED: Final = "modified"
# Index-change origins that queue an immediate sync (03 1.1): outside and editor.
SYNC_ON_ORIGINS: Final[frozenset[str | None]] = frozenset(
    {None, WriteOrigin.HUMAN_EDIT.value}
)
RENDER_FAILED_MESSAGE: Final = "A knowledge linker note did not render."


# --- errors and results ---------------------------------------------------------------


class DeckNotFoundError(JobFailedError):
    """No readable PPT import note for the source path or import path."""

    def __init__(self, deck: str) -> None:
        super().__init__(DECK_NOT_FOUND_CODE, "No PPT import note for this deck.")
        self.deck = deck


class RoleFolderMissingError(JobFailedError):
    """No installed profile names a folder for ``role`` (03 5.1)."""

    def __init__(self, role: str) -> None:
        super().__init__(NO_FOLDER_CODE, f"No {role} folder.")
        self.role = role


class AutoLinkNotFoundError(JobFailedError):
    """``unlink`` of a link that is not an applied automatic link."""

    def __init__(self, slide_number: int, target_note: str) -> None:
        super().__init__(AUTO_LINK_NOT_FOUND_CODE, "No automatic link to remove.")
        self.slide_number = slide_number
        self.target_note = target_note


@dataclass(frozen=True)
class KnowledgeLink:
    """One applied link of a deck (03 5.1)."""

    source_path: str
    slide_number: int
    evidence_sentence: str
    target_note: str
    link_method: str
    source_sha256: str
    candidate_path: str | None
    stale: bool


@dataclass(frozen=True)
class LinkerReport:
    """A job's ``result`` and the ids of the batches that changed files."""

    result: Mapping[str, object]
    batch_ids: tuple[str, ...] = ()


@dataclass
class _DeckWrite:
    """What one deck's sync did; ``held``: its knowledge note was skipped (7.4)."""

    written: str | None = None
    invalidated: int = 0
    batch_ids: list[str] = field(default_factory=list)
    held: bool = False


@dataclass(frozen=True)
class _NoteWrite:
    """A knowledge note text the writer stored (or found) as these bytes."""

    path: str
    text_sha256: str
    file_sha256: str


@dataclass(frozen=True)
class _Applied:
    entry: KnowledgeEntry
    candidate_path: str | None


@dataclass(frozen=True)
class _TrackBState:
    status: str
    content_hash: str


# --- rendering ------------------------------------------------------------------------


def render_candidate(ctx: AppContext, record: CandidateRecord, deck_name: str) -> str:
    """The candidate file through the core template, re-read before it is written."""
    output = ctx.knap.render(
        core_template_path(CANDIDATE_TYPE),
        candidate_variables(record, deck_name=deck_name),
    ).output
    check_rendered(
        output,
        note_type=CANDIDATE_TYPE,
        expected=candidate_values(record),
        allowed_keys=CANDIDATE_KEYS,
    )
    return output


def render_knowledge_note(ctx: AppContext, note: KnowledgeNote) -> str:
    output = ctx.knap.render(
        core_template_path(KNOWLEDGE_NOTE_TYPE), knowledge_note_variables(note)
    ).output
    check_rendered(
        output,
        note_type=KNOWLEDGE_NOTE_TYPE,
        expected=knowledge_note_values(note),
        allowed_keys=KNOWLEDGE_NOTE_KEYS,
    )
    return output


# --- applied set (03 5.5 step 3-4) ----------------------------------------------------


def _target_key(snapshot: VaultSnapshot, target: str) -> str:
    """The unique note name a target reaches, else the target as written."""
    return snapshot.unique_note_name(target) or nfc(target)


def _decided_pairs(
    snapshot: VaultSnapshot, candidates: Sequence[StoredCandidate], decision: str
) -> set[tuple[int, str]]:
    return {
        (c.record.slide_number, _target_key(snapshot, c.record.target_note))
        for c in candidates
        if c.record.decision == decision
    }


def applied_links(
    snapshot: VaultSnapshot,
    deck: Deck,
    candidates: Sequence[StoredCandidate],
    auto: Sequence[AutoLink],
) -> list[_Applied]:
    """Automatic links not unlinked, then approved candidates over them."""
    rejected = _decided_pairs(snapshot, candidates, REJECTED)
    applied: dict[tuple[int, str], _Applied] = {}
    for link in auto:
        if link.pair not in rejected:
            entry = KnowledgeEntry(
                slide_number=link.slide_number,
                target_note=link.target_note,
                evidence_sentence=link.evidence_sentence,
                link_method=link.link_method,
                source_sha256=deck.source_sha256,
            )
            applied[link.pair] = _Applied(entry, None)
    approved_seen: set[tuple[int, str]] = set()
    for stored in sorted(candidates, key=lambda c: c.path):
        record = stored.record
        name = snapshot.unique_note_name(record.target_note)
        if record.decision != APPROVED or name is None:
            continue
        pair = (record.slide_number, name)
        if pair in approved_seen:
            continue
        approved_seen.add(pair)
        entry = KnowledgeEntry(
            slide_number=record.slide_number,
            target_note=name,
            evidence_sentence=record.evidence_sentence,
            link_method=record.link_method,
            source_sha256=record.source_sha256,
            candidate_note=stored.name,
            stale=deck.slide_hash(record.slide_number) != record.slide_hash,
        )
        applied[pair] = _Applied(entry, stored.path)
    return list(applied.values())


def stale_flag(deck: Deck, stored: StoredCandidate) -> bool:
    """Should a pending candidate be ``invalidated`` (03 5.5 step 2)?"""
    return deck.slide_hash(stored.record.slide_number) != stored.record.slide_hash


# --- the worker -----------------------------------------------------------------------


class KnowledgeLinker(BaseWorker):
    """Runs ``knowledge_sync`` and ``track_b`` jobs; the API calls ``unlink``."""

    name = WORKER_KNOWLEDGE_LINKER
    kinds = (KIND_SYNC, KIND_TRACK_B)

    def __init__(self, ctx: AppContext, *, follow_index: bool = True) -> None:
        """``follow_index=False`` for a one-off linker that must not subscribe."""
        self._ctx = ctx
        self._follow_index = follow_index
        self._lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._fingerprints: dict[str, tuple[object, ...]] = {}
        self._note_writes: dict[str, _NoteWrite] = {}
        self._generation = 0
        self._indexer: Indexer | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._ensure_subscribed()

    # --- lifecycle ------------------------------------------------------------------

    async def start(self) -> None:
        self._ensure_subscribed()

    async def stop(self) -> None:
        with self._state_lock:
            unsubscribe, self._unsubscribe = self._unsubscribe, None
            self._indexer = None
        if unsubscribe is not None:
            unsubscribe()

    # --- Worker ---------------------------------------------------------------------

    def on_tick(self, tick: Tick) -> Sequence[Job]:
        self._ensure_subscribed()
        return (
            Job(KIND_SYNC, ALL_DECKS, WriteOrigin.AGENT, priority=PRIORITY_PERIODIC),
        )

    def run(self, job: Job, context: JobContext) -> JobOutcome:
        try:
            if job.kind == KIND_TRACK_B:
                report = self.run_track_b(job.key, origin=job.origin)
            else:
                report = self.sync(job.key or None)
        except KnapError as error:
            return JobOutcome.failed(error.code, RENDER_FAILED_MESSAGE)
        except JobFailedError as error:
            return JobOutcome.failed(error.code, error.message)
        return JobOutcome.succeeded(report.result, report.batch_ids)

    # --- public contract (03 5.1) ---------------------------------------------------

    def sync(self, source_path: str | None = None) -> LinkerReport:
        """Invalidate, apply and write knowledge notes; one deck or all of them.

        All decks skip a deck whose inputs did not change since a run that wrote
        nothing. A named deck is always recomputed.
        """
        with self._lock:
            snapshot = self._snapshot()
            decks = self._decks_to_sync(snapshot, source_path)
            literature = literature_entries(snapshot, self._ctx.registry)
            written: list[str] = []
            invalidated = 0
            batch_ids: list[str] = []
            for deck in decks:
                key = nfc(deck.source_path)
                fingerprint = self._fingerprint(snapshot, deck)
                if source_path is None and self._fingerprints.get(key) == fingerprint:
                    continue
                outcome = self._sync_one(snapshot, deck, literature)
                if outcome is None:
                    continue
                if outcome.written is not None:
                    written.append(outcome.written)
                invalidated += outcome.invalidated
                batch_ids.extend(outcome.batch_ids)
                if not outcome.batch_ids and not outcome.held:
                    self._fingerprints[key] = fingerprint
        result = {"decks": len(decks), "written": written, "invalidated": invalidated}
        return LinkerReport(result, tuple(batch_ids))

    def run_track_b(self, source_path: str, *, origin: WriteOrigin) -> LinkerReport:
        """Ask Claude for candidates of one deck and write the new ones (03 5.4)."""
        snapshot = self._snapshot()
        deck = snapshot.deck_by_source(source_path)
        if deck is None:
            raise DeckNotFoundError(source_path)
        if not self._ctx.claude.status().enabled:
            with self._lock:
                batch_ids = self._record_track_b(deck, TRACK_B_DISABLED, origin)
            disabled = {"track_b": TRACK_B_DISABLED, "created": 0}
            return LinkerReport(disabled, tuple(batch_ids))
        corpus = build_corpus(snapshot, self._ctx.registry)
        results = [
            self._ctx.claude.suggest_links(request)
            for request in plan_requests(deck, corpus)
        ]
        accepted = [answer for result in results for answer in result.accepted]
        status = _track_b_status(results)
        with self._lock:
            created, batch_ids = self._store_answers(source_path, accepted, origin)
            batch_ids += self._record_track_b(deck, status, origin)
        self._notify_track_b(deck, status)
        result = {"track_b": status, "created": created}
        return LinkerReport(result, tuple(batch_ids))

    def links_for(self, source_path: str) -> list[KnowledgeLink]:
        """The links the knowledge note of this deck holds after the next sync."""
        snapshot = self._snapshot()
        deck = snapshot.deck_by_source(source_path)
        if deck is None:
            return []
        literature = literature_entries(snapshot, self._ctx.registry)
        applied = self._applied(snapshot, deck, literature)
        return [_knowledge_link(deck, item) for item in applied]

    def unlink(
        self,
        import_path: str,
        slide_number: int,
        target_note: str,
        *,
        origin_detail: str,
    ) -> StoredCandidate:
        """Record "no link" for an automatic link as a rejected candidate (5.2).

        Written as ``human_edit`` without a stamp, with ``reason: ""`` and
        ``confidence: null``. Raises ``DeckNotFoundError``,
        ``AutoLinkNotFoundError``, ``RoleFolderMissingError``, a
        ``JobFailedError`` ``index_not_ready``, ``KnapError`` or the writer's
        errors (``NoteExistsError``, ``GuardrailViolationError``, ...).
        """
        with self._lock:
            snapshot = self._snapshot()
            deck = snapshot.deck_at(import_path)
            if deck is None:
                raise DeckNotFoundError(import_path)
            link = self._applied_auto_link(snapshot, deck, slide_number, target_note)
            record = _unlink_record(deck, link)
            path = self._candidate_path(deck, record)
            text = render_candidate(self._ctx, record, deck.deck_name)
            action = UNLINK_ACTION.format(slide=slide_number, deck=deck.deck_name)
            writer = self._writer()
            with writer.batch(WriteOrigin.HUMAN_EDIT, origin_detail, action) as batch:
                result = batch.create(path, text)
            sha = result.after_sha256 or sha256_hex(text.encode("utf-8"))
            return StoredCandidate(result.path, sha, record, stamped=False)

    # --- sync internals -------------------------------------------------------------

    def _decks_to_sync(
        self, snapshot: VaultSnapshot, source_path: str | None
    ) -> list[Deck]:
        if source_path is None:
            return list(snapshot.decks)
        deck = snapshot.deck_by_source(source_path)
        if deck is None:
            raise DeckNotFoundError(source_path)
        return [deck]

    def _fingerprint(self, snapshot: VaultSnapshot, deck: Deck) -> tuple[object, ...]:
        candidates = sorted(
            (c.path, c.sha256) for c in snapshot.candidates_of(deck.source_path)
        )
        knowledge = snapshot.knowledge_file(deck.source_path)
        with self._state_lock:
            generation = self._generation
        return (
            deck.sha256,
            tuple(candidates),
            generation,
            knowledge.sha256 if knowledge is not None else None,
        )

    def _applied(
        self,
        snapshot: VaultSnapshot,
        deck: Deck,
        literature: Sequence[LiteratureEntry],
    ) -> list[_Applied]:
        auto = track_a_links(deck, literature, snapshot.unique_note_name)
        candidates = snapshot.candidates_of(deck.source_path)
        return applied_links(snapshot, deck, candidates, auto)

    def _sync_one(
        self,
        snapshot: VaultSnapshot,
        deck: Deck,
        literature: Sequence[LiteratureEntry],
    ) -> _DeckWrite | None:
        """Sync one deck of a run; a refusal skips the deck, not the run."""
        try:
            return self._sync_deck(snapshot, deck, literature)
        except GuardrailViolationError as error:
            _skip_refusal(error, deck.path)
            return None

    def _sync_deck(
        self,
        snapshot: VaultSnapshot,
        deck: Deck,
        literature: Sequence[LiteratureEntry],
        track_b: _TrackBState | None = None,
        origin: WriteOrigin = WriteOrigin.AGENT,
    ) -> _DeckWrite:
        """Invalidate and write one deck; open no batch when nothing would change.

        Agent work leaves a knowledge note under a rollback hold alone (02 7.4).
        """
        knowledge = snapshot.knowledge_file(deck.source_path)
        path = self._knowledge_path(deck, knowledge)
        writer = self._writer()
        held = origin is WriteOrigin.AGENT and writer.is_held(path)
        text: str | None = None
        if not held:
            state = track_b or _kept_track_b(knowledge)
            text = self._knowledge_text(snapshot, deck, literature, state)
        flags = self._invalidations(deck, snapshot)
        outcome = _DeckWrite(held=held)
        if not flags and (text is None or self._unchanged(deck, text, knowledge)):
            return outcome
        action = SYNC_ACTION.format(deck=deck.deck_name)
        with writer.batch(origin, ORIGIN_DETAIL, action) as batch:
            outcome.invalidated = _patch_invalidated(batch, flags)
            if text is not None and self._write_note(batch, deck, path, text):
                outcome.written = path
        if batch.changed:
            outcome.batch_ids.append(batch.id)
        return outcome

    def _knowledge_text(
        self,
        snapshot: VaultSnapshot,
        deck: Deck,
        literature: Sequence[LiteratureEntry],
        state: _TrackBState,
    ) -> str:
        entries = [item.entry for item in self._applied(snapshot, deck, literature)]
        return render_knowledge_note(self._ctx, _knowledge_note(deck, entries, state))

    def _invalidations(
        self, deck: Deck, snapshot: VaultSnapshot
    ) -> list[tuple[str, bool]]:
        """``(path, invalidated)`` of stamped pending candidates to patch (5.5 step 2).

        A candidate under a rollback hold is left alone.
        """
        writer = self._writer()
        changes: list[tuple[str, bool]] = []
        for stored in snapshot.candidates_of(deck.source_path):
            record = stored.record
            if record.decision != PENDING or not stored.stamped:
                continue
            wanted = stale_flag(deck, stored)
            if wanted != record.invalidated and not writer.is_held(stored.path):
                changes.append((stored.path, wanted))
        return changes

    def _unchanged(
        self, deck: Deck, text: str, knowledge: KnowledgeFile | None
    ) -> bool:
        """Did this text already give the bytes the knowledge note has now?"""
        if knowledge is None:
            return False
        last = self._note_writes.get(nfc(deck.source_path))
        now = _NoteWrite(nfc(knowledge.path), _text_sha256(text), knowledge.sha256)
        return last == now

    def _write_note(self, batch: WriteBatch, deck: Deck, path: str, text: str) -> bool:
        """Write the knowledge note, remember the bytes it gave; ``True`` if changed."""
        result = _write_generated(batch, path, text)
        if result is None:
            return False
        if result.after_sha256 is not None:
            self._note_writes[nfc(deck.source_path)] = _NoteWrite(
                nfc(result.path), _text_sha256(text), result.after_sha256
            )
        return result.changed

    def _knowledge_path(self, deck: Deck, knowledge: KnowledgeFile | None) -> str:
        if knowledge is not None:
            return knowledge.path
        folder = role_folder(self._ctx.registry, PPT_KNOWLEDGE_ROLE)
        if folder is None:
            raise RoleFolderMissingError(PPT_KNOWLEDGE_ROLE)
        return f"{folder}{SEPARATOR}{deck.deck_name}{KNOWLEDGE_NOTE_SUFFIX}"

    # --- Track B internals ----------------------------------------------------------

    def _store_answers(
        self,
        source_path: str,
        accepted: Sequence[VerifiedCandidate],
        origin: WriteOrigin,
    ) -> tuple[int, list[str]]:
        """Create the new pending candidates (llm batch), revive invalidated ones."""
        snapshot = self._snapshot()
        deck = snapshot.deck_by_source(source_path)
        if deck is None:
            raise DeckNotFoundError(source_path)
        literature = literature_entries(snapshot, self._ctx.registry)
        auto = track_a_links(deck, literature, snapshot.unique_note_name)
        names = {item.name for item in snapshot.items()}
        selection = select_new_candidates(
            deck, accepted, auto, snapshot.candidates_of(source_path), names
        )
        batch_ids: list[str] = []
        created = self._create_candidates(deck, selection.created, origin, batch_ids)
        self._revive(deck, selection.revived, origin, batch_ids)
        return created, batch_ids

    def _create_candidates(
        self,
        deck: Deck,
        records: Sequence[CandidateRecord],
        origin: WriteOrigin,
        batch_ids: list[str],
    ) -> int:
        """Create the new candidates; agent work skips a path under a hold (7.4)."""
        writer = self._writer()
        planned = [(self._candidate_path(deck, record), record) for record in records]
        if origin is WriteOrigin.AGENT:
            planned = [item for item in planned if not writer.is_held(item[0])]
        if not planned:
            return 0
        texts = [
            (path, render_candidate(self._ctx, record, deck.deck_name))
            for path, record in planned
        ]
        created = 0
        action = TRACK_B_ACTION.format(deck=deck.deck_name)
        with writer.batch(origin, TRACK_B_DETAIL, action) as batch:
            for path, text in texts:
                try:
                    batch.create(path, text)
                except (NoteExistsError, NameConflictError):
                    continue
                except GuardrailViolationError as error:
                    _skip_refusal(error, path)
                    continue
                created += 1
        if batch.changed:
            batch_ids.append(batch.id)
        return created

    def _revive(
        self,
        deck: Deck,
        revived: Sequence[StoredCandidate],
        origin: WriteOrigin,
        batch_ids: list[str],
    ) -> None:
        """03 5.4 step 8: bring an invalidated pending candidate up to date."""
        writer = self._writer()
        agent = origin is WriteOrigin.AGENT
        wanted = [
            stored
            for stored in revived
            if stored.stamped and not (agent and writer.is_held(stored.path))
        ]
        if not wanted:
            return
        action = TRACK_B_STATE_ACTION.format(deck=deck.deck_name)
        with writer.batch(origin, ORIGIN_DETAIL, action) as batch:
            for stored in wanted:
                slide_hash = deck.slide_hash(stored.record.slide_number)
                changes: dict[str, PatchValue] = {
                    INVALIDATED_KEY: False,
                    SLIDE_HASH_KEY: slide_hash or stored.record.slide_hash,
                    SOURCE_SHA256_KEY: deck.source_sha256,
                    CONTENT_HASH_KEY: deck.content_hash,
                }
                _patch_frontmatter(batch, stored.path, changes)
        if batch.changed:
            batch_ids.append(batch.id)

    def _record_track_b(
        self, deck: Deck, status: str, origin: WriteOrigin
    ) -> list[str]:
        """Patch the knowledge note's Track B keys, or write the note with them.

        Written with the run's origin: a person's run releases a hold on the
        note (02 7.4), an agent run leaves a held note alone.
        """
        snapshot = self._snapshot()
        current = snapshot.deck_by_source(deck.source_path) or deck
        knowledge = snapshot.knowledge_file(current.source_path)
        content_hash = (
            current.content_hash
            if status != TRACK_B_DISABLED
            else (knowledge.track_b_content_hash if knowledge is not None else "")
        )
        state = _TrackBState(status, content_hash)
        if knowledge is None:
            literature = literature_entries(snapshot, self._ctx.registry)
            outcome = self._sync_deck(snapshot, current, literature, state, origin)
            return outcome.batch_ids
        writer = self._writer()
        if origin is WriteOrigin.AGENT and writer.is_held(knowledge.path):
            return []
        action = TRACK_B_STATE_ACTION.format(deck=current.deck_name)
        with writer.batch(origin, ORIGIN_DETAIL, action) as batch:
            _patch_frontmatter(
                batch,
                knowledge.path,
                {TRACK_B_STATUS_KEY: status, TRACK_B_CONTENT_HASH_KEY: content_hash},
            )
        return [batch.id] if batch.changed else []

    def _notify_track_b(self, deck: Deck, status: str) -> None:
        service = self._ctx.services.find(NOTIFICATIONS)
        if not isinstance(service, NotificationService):
            return
        if status == TRACK_B_DONE:
            service.resolve(TRACK_B_INCOMPLETE_NOTICE, deck.path)
            return
        if status != TRACK_B_INCOMPLETE:
            return
        service.notify(
            TRACK_B_INCOMPLETE_NOTICE,
            {"source_path": deck.source_path, "deck": deck.deck_name},
            deck.content_hash,
            path=deck.path,
            action=NotificationAction(KIND_TRACK_B, deck.source_path),
        )

    # --- unlink internals -----------------------------------------------------------

    def _applied_auto_link(
        self, snapshot: VaultSnapshot, deck: Deck, slide_number: int, target: str
    ) -> AutoLink:
        """The automatic link shown without a candidate; raise when there is none."""
        name = snapshot.unique_note_name(target)
        if name is None:
            raise AutoLinkNotFoundError(slide_number, target)
        literature = literature_entries(snapshot, self._ctx.registry)
        auto = slide_auto_links(
            deck, slide_number, literature, snapshot.unique_note_name
        )
        link = next((item for item in auto if item.target_note == name), None)
        candidates = snapshot.candidates_of(deck.source_path)
        decided = _decided_pairs(snapshot, candidates, REJECTED)
        decided |= _decided_pairs(snapshot, candidates, APPROVED)
        if link is None or link.pair in decided:
            raise AutoLinkNotFoundError(slide_number, target)
        return link

    # --- shared ---------------------------------------------------------------------

    def _candidate_path(self, deck: Deck, record: CandidateRecord) -> str:
        folder = role_folder(self._ctx.registry, PPT_REVIEW_ROLE)
        if folder is None:
            raise RoleFolderMissingError(PPT_REVIEW_ROLE)
        name = candidate_name(record, deck_name=deck.deck_name)
        return f"{folder}{SEPARATOR}{deck.deck_name}{SEPARATOR}{name}{NOTE_EXT}"

    def _snapshot(self) -> VaultSnapshot:
        self._ensure_subscribed()
        indexer = self._ctx.indexer
        if indexer is None or indexer.status != "ready":
            raise JobFailedError(INDEX_NOT_READY_CODE, "The index is not ready.")
        writer = self._writer()
        return VaultSnapshot(
            indexer, writer.paths, knowledge_place=_knowledge_place(writer)
        )

    def _writer(self) -> VaultWriter:
        writer = self._ctx.writer
        if writer is None:
            raise JobFailedError(INDEX_NOT_READY_CODE, "The vault is not ready.")
        return writer

    # --- index subscription (03 5.5 step 1) -----------------------------------------

    def _ensure_subscribed(self) -> None:
        if not self._follow_index:
            return
        indexer = self._ctx.indexer
        with self._state_lock:
            if indexer is self._indexer:
                return
            previous, self._unsubscribe = self._unsubscribe, None
            self._indexer = indexer
            self._generation += 1
            if indexer is not None:
                self._unsubscribe = indexer.subscribe(self._on_index_change)
        if previous is not None:
            previous()

    def _on_index_change(self, change: IndexChange) -> None:
        """Count note-set changes; a person's edit of a PPT note asks for a sync.

        Outside edits (``origin`` ``None``) and editor saves (``human_edit``)
        queue it (03 1.1); the linker's own ``agent`` writes never do, so a
        sync cannot wake itself.
        """
        path = change.path
        if not path.lower().endswith(NOTE_EXT):
            return
        registry = self._ctx.registry
        machine = [
            *registry.role_paths(PPT_REVIEW_ROLE),
            *registry.role_paths(PPT_IMPORTS_ROLE),
            *registry.role_paths(PPT_KNOWLEDGE_ROLE),
        ]
        if under_folder(path, machine):
            if change.origin in SYNC_ON_ORIGINS:
                self._request_sync()
            return
        sources = [
            *registry.role_paths(LITERATURE_ROLE),
            *registry.role_paths(CONCEPTS_ROLE),
        ]
        if change.change != CHANGE_MODIFIED or under_folder(path, sources):
            with self._state_lock:
                self._generation += 1

    def _request_sync(self) -> None:
        submit_job(self._ctx, Job(KIND_SYNC, ALL_DECKS, WriteOrigin.AGENT))


# --- helpers --------------------------------------------------------------------------


def _skip_refusal(error: GuardrailViolationError, path: str) -> None:
    """Re-raise ``writes_suspended`` (the job ends suspended); log any other refusal.

    One refused path must not stop the work on the others (02 7.4, 03 1.2).
    """
    if error.code == WRITES_SUSPENDED_CODE:
        raise error
    logger.warning("knowledge linker skipped %s: %s", path, error.code)


def _write_generated(batch: WriteBatch, path: str, text: str) -> WriteResult | None:
    """Write the knowledge note; a person's edit keeps it (02 chapter 4)."""
    try:
        return batch.write_generated(path, text)
    except GuardrailViolationError as error:
        if error.code != GENERATED_EDITED_CODE:
            _skip_refusal(error, path)
            return None
        logger.info("knowledge note %s was edited; new text is pending", path)
    except NameConflictError:
        logger.warning("knowledge note name of %s is taken", path)
    return None


def _patch_frontmatter(
    batch: WriteBatch, path: str, changes: Mapping[str, PatchValue]
) -> None:
    try:
        batch.patch_frontmatter(path, changes)
    except GuardrailViolationError as error:
        _skip_refusal(error, path)


def _patch_invalidated(batch: WriteBatch, changes: Sequence[tuple[str, bool]]) -> int:
    """Write the ``invalidated`` flags; count the candidates newly invalidated."""
    for path, invalidated in changes:
        _patch_frontmatter(batch, path, {INVALIDATED_KEY: invalidated})
    return sum(int(invalidated) for _, invalidated in changes)


def _knowledge_place(writer: VaultWriter) -> PathTest:
    """Is a path in the policy's ``ppt_knowledge`` class, where the linker writes?"""

    def test(path: str) -> bool:
        try:
            return writer.policy.classify(path) is PathClass.PPT_KNOWLEDGE
        except PolicyLoadError:
            return False

    return test


def _text_sha256(text: str) -> str:
    return sha256_hex(text.encode("utf-8"))


def _kept_track_b(knowledge: KnowledgeFile | None) -> _TrackBState:
    if knowledge is None:
        return _TrackBState(TRACK_B_NOT_RUN, "")
    return _TrackBState(knowledge.track_b_status, knowledge.track_b_content_hash)


def _knowledge_note(
    deck: Deck, entries: Sequence[KnowledgeEntry], state: _TrackBState
) -> KnowledgeNote:
    return KnowledgeNote(
        title=deck.title,
        deck_name=deck.deck_name,
        source_path=deck.source_path,
        source_sha256=deck.source_sha256,
        content_hash=deck.content_hash,
        track_b_status=state.status,
        track_b_content_hash=state.content_hash,
        entries=tuple(entries),
    )


def _knowledge_link(deck: Deck, item: _Applied) -> KnowledgeLink:
    entry = item.entry
    return KnowledgeLink(
        source_path=deck.source_path,
        slide_number=entry.slide_number,
        evidence_sentence=entry.evidence_sentence,
        target_note=entry.target_note,
        link_method=entry.link_method,
        source_sha256=entry.source_sha256,
        candidate_path=item.candidate_path,
        stale=entry.stale,
    )


def _unlink_record(deck: Deck, link: AutoLink) -> CandidateRecord:
    slide_hash = deck.slide_hash(link.slide_number)
    if slide_hash is None:
        raise AutoLinkNotFoundError(link.slide_number, link.target_note)
    return CandidateRecord(
        decision=REJECTED,
        link_method=link.link_method,
        slide_number=link.slide_number,
        evidence_sentence=link.evidence_sentence,
        target_note=link.target_note,
        reason="",
        confidence=None,
        invalidated=False,
        slide_hash=slide_hash,
        source_path=deck.source_path,
        source_sha256=deck.source_sha256,
        content_hash=deck.content_hash,
    )


def _track_b_status(results: Sequence[LinkSuggestionResult]) -> str:
    """``done`` when every batch answered ``ok``, else ``incomplete`` (5.4 step 8)."""
    if all(result.status == TRACK_B_OK_STATUS for result in results):
        return TRACK_B_DONE
    return TRACK_B_INCOMPLETE


def submit_job(ctx: AppContext, job: Job) -> object | None:
    """Queue ``job`` with the supervisor; ``None`` when no supervisor takes it."""
    supervisor = ctx.services.find(SUPERVISOR)
    if not isinstance(supervisor, WorkerSupervisor):
        return None
    try:
        return supervisor.submit(job)
    except (ValueError, SupervisorClosedError):
        return None


def sync_job(source_path: str) -> Job:
    """The sync a person's decision asks for: one deck, before periodic work."""
    return Job(KIND_SYNC, source_path, WriteOrigin.AGENT, priority=PRIORITY_HUMAN)


def track_b_job(source_path: str, *, origin: WriteOrigin) -> Job:
    """``POST /api/approvals/suggest``: Track B for one deck, by a person (05 3.6)."""
    return Job(KIND_TRACK_B, source_path, origin, priority=PRIORITY_HUMAN)


# --- installation (wave-3 preface) ----------------------------------------------------

KNOWLEDGE_LINKER: Final = ServiceKey("knowledge_linker", KnowledgeLinker)


def install(ctx: AppContext) -> None:
    """Register the linker with the supervisor (when there is one) and as a service."""
    linker = KnowledgeLinker(ctx)
    supervisor = ctx.services.find(SUPERVISOR)
    if isinstance(supervisor, WorkerSupervisor):
        supervisor.register(linker)
    ctx.services.register(KNOWLEDGE_LINKER, linker, lifecycle=True)


__all__ = [
    "KNOWLEDGE_LINKER",
    "ORIGIN_DETAIL",
    "TRACK_B_DETAIL",
    "AutoLinkNotFoundError",
    "DeckNotFoundError",
    "KnowledgeLink",
    "KnowledgeLinker",
    "LinkerReport",
    "RoleFolderMissingError",
    "install",
    "render_candidate",
    "submit_job",
    "sync_job",
    "track_b_job",
]
