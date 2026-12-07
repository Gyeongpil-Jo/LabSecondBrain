"""The PPT watcher: decks in the read-only PPT folder become import notes (03 4).

Two job kinds run on the supervisor's job thread:

- ``ppt_rescan`` (key ``""``): the folder reconcile. Every tick queues one as a
  periodic ``agent`` job; the "rescan PPT folder" button queues one as
  ``human_triggered``, which also forgets ``failed`` marks and retries decks
  whose slides were not rendered. Decks that are new or changed since the
  ``SeenCache`` go through the ``StabilityGate``; stable ones become
  ``ppt_import`` jobs. A reconcile that listed the whole folder also keeps
  ``source_missing`` of the import notes in step with the folder.
- ``ppt_import`` (key ``source_path``): the 03 4.2 steps for one deck: copy and
  hash, find its import note, check limits, ``content_hash``, extract the text,
  render (03 4.3), place it (03 4.4), render the note with the core template and
  write PNGs and note in one batch. A new note queues ``knowledge_sync`` and,
  for new content, ``track_b``.

The lifecycle (``start``/``stop``) runs a watchdog observer that pokes the gate
and a thread that moves stable files from the gate into ``ppt_import`` jobs.
Every write goes through ``VaultWriter`` with ``origin_detail``
``worker:ppt_watcher`` and the action ``import ppt <deck name>`` (03 4.1).
"""

from __future__ import annotations

import logging
import os
import threading
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypeVar

import yaml
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver
from watchdog.observers.polling import PollingObserver

from backend.app_context import NOTIFICATIONS, AppContext, ServiceKey
from backend.core.guardrails import (
    GuardrailViolationError,
    PathClass,
    PolicyLoadError,
    WriteOrigin,
)
from backend.core.knap_runner import (
    KnapError,
    KnapRunner,
    check_rendered,
    core_template_path,
)
from backend.core.note_file import UNCERTAIN, fill_required
from backend.core.notifications import NotificationAction, NotificationService
from backend.core.paths import (
    ExternalPathError,
    ExternalRoot,
    ExternalRoots,
    resolve_external_path,
)
from backend.core.ppt_format import (
    IMPORT_NOTE_KEYS,
    IMPORT_NOTE_TYPE,
    ImportFrontmatter,
    ImportNote,
    SlideSection,
    import_note_values,
    import_note_variables,
    slide_image_path,
)
from backend.core.profile_model import ProfileSnapshot
from backend.core.profile_registry import ProfileRegistry
from backend.core.vault_indexer import Indexer
from backend.core.vault_state import StateLayout
from backend.core.vault_writer import (
    ALL_NOTES_LIMIT,
    NameConflictError,
    VaultWriter,
    WriteBatch,
)
from backend.settings import Settings
from backend.workers.jobs import (
    PRIORITY_HUMAN,
    PRIORITY_PERIODIC,
    Job,
    JobFailedError,
    JobHandle,
    JobOutcome,
)
from backend.workers.ppt_assign import (
    IMPORT_NAME_SUFFIX,
    IMPORT_NOTE_SUFFIX,
    build_candidates,
    choose_target,
    deck_name,
    deck_stem,
    import_note_path,
    project_of,
)
from backend.workers.ppt_deck import (
    CODE_UNREADABLE,
    DeckError,
    SlideContent,
    check_file_size,
    check_limits,
    content_hash,
    copy_with_hash,
    extract_slides,
    remove_tree,
)
from backend.workers.ppt_gate import (
    OUTCOME_FAILED,
    OUTCOME_IMPORTED,
    OUTCOME_UNCHANGED,
    SEPARATOR,
    DeckFile,
    GateEvent,
    Listing,
    SeenCache,
    SeenEntry,
    StabilityGate,
    deck_file,
    is_deck_name,
    list_decks,
    watch_root_problem,
)
from backend.workers.ppt_render import (
    INPUT_DECK,
    RenderResult,
    SlideRenderer,
    find_pdftoppm,
    find_soffice,
)
from backend.workers.supervisor import (
    SUPERVISOR,
    WORKER_PPT_WATCHER,
    BaseWorker,
    JobContext,
    SupervisorClosedError,
    Tick,
)

logger = logging.getLogger(__name__)

ORIGIN_DETAIL: Final = "worker:ppt_watcher"
IMPORT_ACTION: Final = "import ppt {deck}"
MISSING_ACTION: Final = "update ppt source_missing"
KIND_IMPORT: Final = "ppt_import"
KIND_RESCAN: Final = "ppt_rescan"
KIND_KNOWLEDGE_SYNC: Final = "knowledge_sync"
KIND_TRACK_B: Final = "track_b"
IMPORTS_ROLE: Final = "ppt_imports"
ATTACHMENTS_ROLE: Final = "attachments"
REQUIRED_KEYS: Final = ("project", "target")
SOURCE_MISSING_KEY: Final = "source_missing"
GENERATED_EDITED_CODE: Final = "generated_file_edited"
WRITES_SUSPENDED_CODE: Final = "writes_suspended"

NOTIFY_FAILED: Final = "ppt_failed"
SOURCE_PATH_PARAM: Final = "source_path"
NOTIFY_RENDER_FAILED: Final = "ppt_render_failed"
NOTIFY_WATCH_UNAVAILABLE: Final = "ppt_watch_unavailable"
CODE_INCOMPLETE: Final = "incomplete_or_corrupt"
CODE_SOURCE_CHANGED: Final = "source_changed"
CODE_VAULT_NOT_READY: Final = "vault_not_ready"
CODE_NO_ACTIVE_PROFILE: Final = "no_active_profile"
CODE_NO_FOLDER: Final = "role_folder_missing"
CODE_WATCH_UNAVAILABLE: Final = "ppt_watch_unavailable"

SEEN_CACHE_NAME: Final = "ppt_seen.json"
TMP_PPT_DIRNAME: Final = "ppt"
LIBREOFFICE_PROFILE_DIRNAME: Final = "profile"
GATE_INTERVAL_S: Final = 0.5
POLLING_TIMEOUT_S: Final = 5
OBSERVER_JOIN_S: Final = 5.0
WATCH_MODE_POLL: Final = "poll"
LINK_OPEN: Final = "[["
LINK_CLOSE: Final = "]]"
NOTE_EXT: Final = ".md"

_Read = TypeVar("_Read")

Submit = Callable[[Job], JobHandle]
WriterSource = Callable[[], VaultWriter | None]
IndexerSource = Callable[[], Indexer | None]
NotifierSource = Callable[[], NotificationService | None]


# --- what the vault already holds -------------------------------------------------


@dataclass(frozen=True)
class ImportedDeck:
    """An existing import note, read from the index (03 4.2 step 2)."""

    path: str
    source_path: str
    source_sha256: str
    content_hash: str
    slides_rendered: bool
    source_missing: bool
    project: str
    target: str

    @property
    def deck_name(self) -> str:
        return self.path.rsplit(SEPARATOR, 1)[-1].removesuffix(IMPORT_NOTE_SUFFIX)


def _scalar(raw: str) -> object:
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError:
        return None


def _text(values: Mapping[str, object], key: str) -> str:
    value = values.get(key)
    return value if isinstance(value, str) else ""


def _link_name(value: str) -> str:
    """``[[name]]`` -> ``name``; the marker stays; anything else is unassigned."""
    if value == UNCERTAIN:
        return value
    if value.startswith(LINK_OPEN) and value.endswith(LINK_CLOSE):
        return value[len(LINK_OPEN) : -len(LINK_CLOSE)]
    return ""


def _imported_deck(path: str, values: Mapping[str, object]) -> ImportedDeck | None:
    source_path = _text(values, "source_path")
    if not source_path:
        return None
    return ImportedDeck(
        path=path,
        source_path=unicodedata.normalize("NFC", source_path),
        source_sha256=_text(values, "source_sha256"),
        content_hash=_text(values, "content_hash"),
        slides_rendered=values.get("slides_rendered") is True,
        source_missing=values.get(SOURCE_MISSING_KEY) is True,
        project=_text(values, "project"),
        target=_link_name(_text(values, "target")),
    )


def imported_decks(indexer: Indexer) -> list[ImportedDeck]:
    """Every ``type: ppt_import`` note, wherever a person moved it."""
    paths = [
        item.path
        for item in indexer.tree(kinds=("md",), limit=ALL_NOTES_LIMIT).items
        if item.type == IMPORT_NOTE_TYPE
    ]
    found: list[ImportedDeck] = []
    for path, rows in indexer.raw_properties_of(paths).items():
        values = {row.key: _scalar(row.raw) for row in rows if row.idx is None}
        deck = _imported_deck(path, values)
        if deck is not None:
            found.append(deck)
    return sorted(found, key=lambda deck: deck.path)


def machine_placed(writer: VaultWriter, path: str) -> bool:
    """``path`` lies where the watcher may write an import note (its class)."""
    try:
        return writer.policy.classify(path) is PathClass.PPT_IMPORT
    except PolicyLoadError:
        return False


def _note_name(path: str) -> str:
    return path.rsplit(SEPARATOR, 1)[-1].removesuffix(NOTE_EXT)


def _read_step(step: Callable[[Path], _Read], copy: Path, source_path: str) -> _Read:
    """One step that reads the copied deck; any failure is a ``DeckError``.

    A broken archive can raise far more than python-pptx and ``zipfile``
    document, and every such failure must become a remembered ``ppt_failed``
    (03 4.6), never an exception that is retried on every tick.
    """
    try:
        return step(copy)
    except DeckError:
        raise
    except Exception:
        logger.exception("PPT deck %s could not be read", source_path)
        raise DeckError(CODE_UNREADABLE) from None


def _limited_content_hash(copy: Path) -> str:
    """03 4.2 steps 3 and 4: the limits, then the content version."""
    check_limits(copy)
    return content_hash(copy)


# --- job results ------------------------------------------------------------------


def import_result(
    outcome: str,
    *,
    path: str | None = None,
    slides_rendered: bool | None = None,
    error_code: str | None = None,
) -> dict[str, object]:
    """The ``ppt_import`` result of 03 1.1."""
    return {
        "outcome": outcome,
        "path": path,
        "slides_rendered": slides_rendered,
        "error_code": error_code,
    }


@dataclass(frozen=True)
class _Prepared:
    """A deck read from its copy, ready to become a note."""

    deck: DeckFile
    source_sha256: str
    content_hash: str
    slides: tuple[SlideContent, ...]
    render: RenderResult


# --- the worker -------------------------------------------------------------------


class PptWatcher(BaseWorker):
    """``ppt_import`` and ``ppt_rescan`` jobs over the PPT watch folder (03 4)."""

    name = WORKER_PPT_WATCHER
    kinds = (KIND_IMPORT, KIND_RESCAN)

    def __init__(
        self,
        *,
        watch_root: Path,
        roots: ExternalRoots,
        state_path: Path,
        registry: ProfileRegistry,
        knap: KnapRunner,
        renderer: SlideRenderer,
        writer_source: WriterSource,
        indexer_source: IndexerSource,
        notifier_source: NotifierSource = lambda: None,
        watch_mode: str = WATCH_MODE_POLL,
        gate: StabilityGate | None = None,
    ) -> None:
        self._root = watch_root
        self._roots = roots
        layout = StateLayout(state_path)
        self._tmp_root = layout.tmp / TMP_PPT_DIRNAME
        self.cache = SeenCache(layout.cache / SEEN_CACHE_NAME)
        self.gate = gate if gate is not None else StabilityGate(watch_root)
        self._registry = registry
        self._knap = knap
        self.renderer = renderer
        self._writer_source = writer_source
        self._indexer_source = indexer_source
        self._notifier_source = notifier_source
        self._watch_mode = watch_mode
        self._submit: Submit | None = None
        self._lock = threading.Lock()
        self._root_problem: str | None = None
        self._root_checked = False
        self._stop = threading.Event()
        self._gate_thread: threading.Thread | None = None
        self._observer: BaseObserver | None = None

    def set_submitter(self, submit: Submit | None) -> None:
        """Where the gate thread queues ``ppt_import`` jobs (the supervisor)."""
        self._submit = submit

    # --- the worker contract ------------------------------------------------------

    def enabled(self) -> bool:
        """Off while the watch folder is missing or unreadable (03 4.6)."""
        problem = watch_root_problem(self._root)
        self._follow_root(problem)
        return problem is None

    def on_tick(self, tick: Tick) -> Sequence[Job]:
        """The folder reconcile of every tick (03 1.1 step 3)."""
        return (Job(KIND_RESCAN, "", WriteOrigin.AGENT, priority=PRIORITY_PERIODIC),)

    def run(self, job: Job, context: JobContext) -> JobOutcome:
        if job.kind == KIND_RESCAN:
            return JobOutcome.succeeded(
                self.rescan(origin=job.origin, submit=context.submit)
            )
        if job.kind == KIND_IMPORT:
            return self._run_import(job, context)
        raise JobFailedError("internal", f"unexpected job kind {job.kind!r}")

    def _run_import(self, job: Job, context: JobContext) -> JobOutcome:
        batch_ids: list[str] = []
        result = self.import_file(
            job.key,
            origin=job.origin,
            job_id=context.job_id,
            batch_ids=batch_ids,
            follow_up=lambda kind: self._follow_up(context.submit, kind, job),
        )
        return JobOutcome.succeeded(result, batch_ids)

    @staticmethod
    def _follow_up(submit: Submit, kind: str, job: Job) -> None:
        follow = Job(kind, job.key, job.origin, priority=job.priority)
        try:
            submit(follow)
        except ValueError:
            logger.info("no worker runs %s jobs; %s not queued", kind, job.key)
        except SupervisorClosedError:
            logger.info("supervisor stopping; %s for %s not queued", kind, job.key)

    # --- the watch root -----------------------------------------------------------

    def _follow_root(self, problem: str | None) -> None:
        """Raise or resolve ``ppt_watch_unavailable`` when the root changes state."""
        with self._lock:
            if self._root_checked and problem == self._root_problem:
                return
            self._root_checked = True
            self._root_problem = problem
        if problem is not None:
            self._notify(NOTIFY_WATCH_UNAVAILABLE, {"reason": problem}, problem)
        else:
            self._resolve(NOTIFY_WATCH_UNAVAILABLE, None)

    # --- poking and the gate --------------------------------------------------------

    def poke(self, path: str) -> None:
        """A hint that ``path`` (absolute or ``source_path``) may have changed."""
        source_path = self._source_path_of(path)
        if source_path is not None:
            self.gate.poke(source_path)

    def _source_path_of(self, path: str) -> str | None:
        candidate = Path(path)
        if candidate.is_absolute():
            root = os.path.realpath(self._root)
            try:
                rel = os.path.relpath(os.path.realpath(candidate), root)
            except ValueError:
                return None
            if rel.startswith(os.pardir):
                return None
            path = rel.replace(os.sep, SEPARATOR)
        source_path = unicodedata.normalize("NFC", path)
        name = source_path.rsplit(SEPARATOR, 1)[-1]
        return source_path if is_deck_name(name) else None

    def drain_gate(self, submit: Submit | None = None) -> int:
        """Queue an import for every stable file; fail the ones that gave up."""
        queued = 0
        for event in self.gate.check():
            if event.stable:
                queued += self._queue_import(event, submit or self._submit)
            else:
                self._give_up(event)
        return queued

    def _queue_import(self, event: GateEvent, submit: Submit | None) -> int:
        if submit is None:
            return 0
        human = event.origin is WriteOrigin.HUMAN_TRIGGERED
        priority = PRIORITY_HUMAN if human else PRIORITY_PERIODIC
        try:
            submit(Job(KIND_IMPORT, event.source_path, event.origin, priority=priority))
        except (ValueError, SupervisorClosedError):
            return 0
        return 1

    def _give_up(self, event: GateEvent) -> None:
        deck = deck_file(self._root, event.source_path)
        if deck is None:
            return
        self._fail(deck, "", CODE_INCOMPLETE)

    # --- rescan (03 4.1, 4.6) -----------------------------------------------------

    def rescan(
        self, *, origin: WriteOrigin, submit: Submit | None = None
    ) -> dict[str, object]:
        """Reconcile the folder: ``{scanned, queued}`` (03 1.1).

        ``queued`` counts the decks handed on for import (through the gate).
        A person's rescan forgets ``failed`` marks and pokes every deck.
        """
        if watch_root_problem(self._root) is not None:
            raise JobFailedError(CODE_WATCH_UNAVAILABLE, "The PPT folder is missing.")
        try:
            listing = list_decks(self._root)
        except OSError:
            raise JobFailedError(
                CODE_WATCH_UNAVAILABLE, "The PPT folder cannot be read."
            ) from None
        forced = origin is WriteOrigin.HUMAN_TRIGGERED
        if forced:
            self.cache.clear_failed()
        handed = 0
        for deck in listing.decks:
            if not forced and self.cache.unchanged(deck) is not None:
                continue
            self.gate.poke(deck.source_path, origin)
            handed += 1
        self.drain_gate(submit)
        if listing.complete:
            self._sync_missing(listing, origin)
        return {"scanned": len(listing.decks), "queued": handed}

    def _sync_missing(self, listing: Listing, origin: WriteOrigin) -> None:
        """``source_missing`` follows a fully read folder listing (03 4.6)."""
        writer, indexer = self._writer_source(), self._indexer_source()
        if writer is None or indexer is None:
            return
        present = {deck.source_path for deck in listing.decks}
        changes = [
            (deck.path, deck.source_path not in present)
            for deck in imported_decks(indexer)
            if deck.source_missing != (deck.source_path not in present)
            and machine_placed(writer, deck.path)
        ]
        if origin is not WriteOrigin.HUMAN_TRIGGERED:
            changes = [item for item in changes if not writer.is_held(item[0])]
        if not changes:
            return
        with writer.batch(origin, ORIGIN_DETAIL, MISSING_ACTION) as batch:
            for path, missing in changes:
                self._patch_missing(batch, path, missing)

    @staticmethod
    def _patch_missing(batch: WriteBatch, path: str, missing: bool) -> None:
        try:
            batch.patch_frontmatter(path, {SOURCE_MISSING_KEY: missing})
        except GuardrailViolationError as error:
            if error.code == WRITES_SUSPENDED_CODE:
                raise
            logger.info("source_missing of %s not patched: %s", path, error.code)

    # --- import (03 4.2) ----------------------------------------------------------

    def import_file(
        self,
        source_path: str,
        *,
        origin: WriteOrigin,
        job_id: str,
        batch_ids: list[str] | None = None,
        follow_up: Callable[[str], None] | None = None,
    ) -> dict[str, object]:
        """Import one deck; returns the ``ppt_import`` result (03 1.1)."""
        try:
            resolved = resolve_external_path(
                "ppt_watch", source_path, roots=self._roots
            )
        except ExternalPathError as error:
            return import_result(OUTCOME_FAILED, error_code=error.code)
        deck = deck_file(self._root, resolved.rel)
        if deck is None:
            return import_result(OUTCOME_FAILED, error_code="raw_not_found")
        forced = origin is WriteOrigin.HUMAN_TRIGGERED
        if forced:
            self.cache.clear_failed(deck.source_path)
        else:
            seen = self.cache.unchanged(deck)
            if seen is not None:
                return self._cached_result(seen)
        job_dir = self._tmp_root / job_id
        try:
            return _ImportRun(self, deck, origin, job_dir, batch_ids, follow_up).run()
        finally:
            remove_tree(job_dir)

    @staticmethod
    def _cached_result(seen: SeenEntry) -> dict[str, object]:
        if seen.failed:
            return import_result(OUTCOME_FAILED, error_code=seen.error_code or None)
        return import_result(OUTCOME_UNCHANGED)

    def _fail(self, deck: DeckFile, source_sha256: str, code: str) -> dict[str, object]:
        """``ppt_failed``: no note, a ``failed`` mark for these bytes (03 4.6)."""
        signature = deck.signature
        self.cache.put(
            deck.source_path,
            SeenEntry(
                signature.size,
                signature.mtime_ns,
                source_sha256,
                "",
                OUTCOME_FAILED,
                code,
            ),
        )
        fingerprint = source_sha256 or f"{signature.size}:{signature.mtime_ns}"
        self._notify(
            NOTIFY_FAILED,
            {"code": code, SOURCE_PATH_PARAM: deck.source_path},
            f"{deck.source_path}\n{fingerprint}",
            action=NotificationAction(KIND_IMPORT, deck.source_path),
        )
        return import_result(OUTCOME_FAILED, error_code=code)

    def _remember(
        self, deck: DeckFile, source_sha256: str, content: str, outcome: str
    ) -> None:
        signature = deck.signature
        self.cache.put(
            deck.source_path,
            SeenEntry(
                signature.size, signature.mtime_ns, source_sha256, content, outcome
            ),
        )

    def _remember_good(
        self, deck: DeckFile, source_sha256: str, content: str, outcome: str
    ) -> None:
        """The deck ends in a good state, so its ``ppt_failed`` is gone (03 4.6)."""
        self._remember(deck, source_sha256, content, outcome)
        self._resolve_failed(deck.source_path)

    # --- notifications --------------------------------------------------------------

    def _notify(
        self,
        type: str,
        params: Mapping[str, str],
        fingerprint: str,
        *,
        path: str | None = None,
        action: NotificationAction | None = None,
    ) -> None:
        notifier = self._notifier_source()
        if notifier is None:
            return
        try:
            notifier.notify(type, dict(params), fingerprint, path=path, action=action)
        except Exception:  # a notification never breaks an import
            logger.exception("notification %s could not be raised", type)

    def _resolve(self, type: str, path: str | None) -> None:
        notifier = self._notifier_source()
        if notifier is None:
            return
        try:
            notifier.resolve(type, path)
        except Exception:
            logger.exception("notification %s could not be resolved", type)

    def _resolve_failed(self, source_path: str) -> None:
        """Close this deck's ``ppt_failed`` rows (pathless, keyed by source_path)."""
        notifier = self._notifier_source()
        if notifier is None:
            return
        try:
            notifier.resolve_param(NOTIFY_FAILED, SOURCE_PATH_PARAM, source_path)
        except Exception:
            logger.exception("notification %s could not be resolved", NOTIFY_FAILED)

    # --- lifecycle: observer and gate thread ---------------------------------------

    async def start(self) -> None:
        self._stop.clear()
        self._start_observer()
        if self._gate_thread is None:
            self._gate_thread = threading.Thread(
                target=self._gate_loop, name="ppt-gate", daemon=True
            )
            self._gate_thread.start()

    async def stop(self) -> None:
        self._stop.set()
        thread, self._gate_thread = self._gate_thread, None
        if thread is not None:
            thread.join(OBSERVER_JOIN_S)
        observer, self._observer = self._observer, None
        if observer is not None:
            observer.stop()
            observer.join(OBSERVER_JOIN_S)

    def _gate_loop(self) -> None:
        while not self._stop.wait(GATE_INTERVAL_S):
            try:
                self.drain_gate()
            except Exception:
                logger.exception("PPT gate check failed")

    def _start_observer(self) -> None:
        if self._observer is not None or watch_root_problem(self._root) is not None:
            return
        handler = _PokeHandler(self)
        native = self._watch_mode != WATCH_MODE_POLL
        observer = self._started_observer(handler, native=native)
        if observer is None and native:
            observer = self._started_observer(handler, native=False)
        self._observer = observer

    def _started_observer(
        self, handler: FileSystemEventHandler, *, native: bool
    ) -> BaseObserver | None:
        observer: BaseObserver = (
            Observer() if native else PollingObserver(timeout=POLLING_TIMEOUT_S)
        )
        try:
            observer.schedule(handler, str(self._root), recursive=True)
            observer.start()
        except Exception:
            logger.warning("PPT folder observer (native=%s) did not start", native)
            return None
        return observer


class _PokeHandler(FileSystemEventHandler):
    """Every observer event is only a hint: its paths go to ``poke()``."""

    def __init__(self, watcher: PptWatcher) -> None:
        self._watcher = watcher

    def on_any_event(self, event: FileSystemEvent) -> None:
        for path in (event.src_path, getattr(event, "dest_path", "")):
            if path:
                self._watcher.poke(os.fsdecode(path))


# --- one import -----------------------------------------------------------------------


class _ImportRun:
    """The steps of 03 4.2 for one deck, on the job thread."""

    def __init__(
        self,
        watcher: PptWatcher,
        deck: DeckFile,
        origin: WriteOrigin,
        job_dir: Path,
        batch_ids: list[str] | None,
        follow_up: Callable[[str], None] | None,
    ) -> None:
        self.w = watcher
        self.deck = deck
        self.origin = origin
        self.forced = origin is WriteOrigin.HUMAN_TRIGGERED
        self.job_dir = job_dir
        self.batch_ids = batch_ids if batch_ids is not None else []
        self.follow_up = follow_up
        self.profile = self._active_profile()
        writer, indexer = watcher._writer_source(), watcher._indexer_source()
        if writer is None or indexer is None:
            raise JobFailedError(CODE_VAULT_NOT_READY, "The vault is not ready.")
        self.writer: VaultWriter = writer
        self.indexer: Indexer = indexer

    def _active_profile(self) -> ProfileSnapshot:
        try:
            return self.w._registry.active()
        except Exception:
            raise JobFailedError(
                CODE_NO_ACTIVE_PROFILE, "No profile is active."
            ) from None

    def _folder(self, role: str) -> str:
        folder = self.profile.folders.get(role)
        if not folder:
            raise JobFailedError(CODE_NO_FOLDER, f"The profile has no {role} folder.")
        return folder.strip(SEPARATOR)

    # --- steps 1 and 2 --------------------------------------------------------------

    def run(self) -> dict[str, object]:
        """Step 1: refuse an oversize deck before copying it, then copy it."""
        try:
            check_file_size(self.deck.signature.size)
        except DeckError as error:
            return self.w._fail(self.deck, "", error.code)
        copy = self.job_dir / INPUT_DECK
        try:
            source_sha256 = copy_with_hash(self.deck.path, copy)
        except OSError:
            logger.warning(
                "PPT deck %s could not be copied", self.deck.source_path, exc_info=True
            )
            return self.w._fail(self.deck, "", CODE_UNREADABLE)
        return self._import_copy(copy, source_sha256)

    def _import_copy(self, copy: Path, source_sha256: str) -> dict[str, object]:
        """Steps 1 (the copy race) to 10 on the copied deck."""
        source_path = self.deck.source_path
        after = deck_file(self.w._root, source_path)
        if after is None or after.signature != self.deck.signature:
            self.w.gate.poke(source_path, self.origin)
            return import_result(OUTCOME_UNCHANGED, error_code=CODE_SOURCE_CHANGED)
        existing = self._existing()
        if existing is not None:
            early = self._same_bytes(existing, source_sha256)
            if early is not None:
                return early
        try:
            content = _read_step(_limited_content_hash, copy, source_path)
        except DeckError as error:
            return self.w._fail(self.deck, source_sha256, error.code)
        if existing is not None and existing.content_hash == content:
            if not self._should_rerender(existing):
                self.w._remember_good(
                    self.deck, source_sha256, content, OUTCOME_UNCHANGED
                )
                return import_result(
                    OUTCOME_UNCHANGED,
                    path=existing.path,
                    slides_rendered=existing.slides_rendered,
                )
        try:
            slides = _read_step(extract_slides, copy, source_path)
        except DeckError as error:
            return self.w._fail(self.deck, source_sha256, error.code)
        render = self.w.renderer.render(self.job_dir, len(slides))
        prepared = _Prepared(self.deck, source_sha256, content, slides, render)
        return self._write(prepared, existing)

    def _existing(self) -> ImportedDeck | None:
        """The deck's note; a note the watcher may write wins over a copy."""
        source_path = self.deck.source_path
        matches = [
            deck
            for deck in imported_decks(self.indexer)
            if deck.source_path == source_path
        ]
        return min(matches, key=self._placement_rank, default=None)

    def _placement_rank(self, deck: ImportedDeck) -> tuple[bool, str]:
        return (not machine_placed(self.writer, deck.path), deck.path)

    def _should_rerender(self, existing: ImportedDeck) -> bool:
        return not existing.slides_rendered and self.w.renderer.available

    def _same_bytes(
        self, existing: ImportedDeck, source_sha256: str
    ) -> dict[str, object] | None:
        """Step 2: the same bytes end here, unless a person's rescan retries a
        deck without images; an ``agent`` job skips a held note (02 7.4)."""
        unchanged = import_result(
            OUTCOME_UNCHANGED,
            path=existing.path,
            slides_rendered=existing.slides_rendered,
        )
        retry_render = self.forced and self._should_rerender(existing)
        if existing.source_sha256 == source_sha256 and not retry_render:
            self.w._remember_good(
                self.deck, source_sha256, existing.content_hash, OUTCOME_UNCHANGED
            )
            return unchanged
        if not self.forced and self.writer.is_held(existing.path):
            return unchanged
        return None

    # --- steps 7 to 10 --------------------------------------------------------------

    def _placement(
        self, prepared: _Prepared, existing: ImportedDeck | None
    ) -> tuple[str, str, str, str]:
        """``(path, deck name, project, target)`` of the note (03 4.4)."""
        if existing is not None:
            return (
                existing.path,
                existing.deck_name,
                existing.project,
                existing.target,
            )
        source_path = prepared.deck.source_path
        name = deck_name(
            source_path,
            clashes=lambda deck: bool(
                self.indexer.find_by_name(f"{deck}{IMPORT_NAME_SUFFIX}")
            ),
        )
        project = project_of(source_path)
        target = self._target(prepared)
        path = import_note_path(self._folder(IMPORTS_ROLE), project, target, name)
        return path, name, project, target

    def _target(self, prepared: _Prepared) -> str:
        indexer = self.indexer
        entities = [
            (item.entity, item.via) for item in self.profile.ppt_target_entities
        ]
        wanted = {entity for entity, _ in entities}
        names: dict[str, list[tuple[str, str]]] = {}
        for item in indexer.tree(kinds=("md",), limit=ALL_NOTES_LIMIT).items:
            if item.type in wanted:
                names.setdefault(item.type, []).append((item.name, item.path))

        def resolve_via(path: str, field: str) -> str | None:
            for link in indexer.links_of(path).outlinks:
                if link.field == field and link.kind == "property" and link.path:
                    return _note_name(link.path)
            return None

        candidates = build_candidates(names, entities, resolve_via)
        file_name = deck_stem(prepared.deck.source_path)
        texts = [part for s in prepared.slides for part in (s.text, s.notes)]
        return choose_target(file_name, texts, candidates)

    def _note(
        self, prepared: _Prepared, deck: str, project: str, target: str
    ) -> ImportNote:
        attachments = self._folder(ATTACHMENTS_ROLE)
        rendered = prepared.render.rendered
        sections = tuple(
            SlideSection(
                number=slide.number,
                text=slide.text,
                notes=slide.notes,
                hidden=slide.hidden,
                image=(
                    slide_image_path(attachments, prepared.content_hash, slide.number)
                    if rendered
                    else None
                ),
            )
            for slide in prepared.slides
        )
        frontmatter = ImportFrontmatter(
            title=unicodedata.normalize("NFC", deck_stem(prepared.deck.source_path)),
            project=project,
            target=target,
            source_path=prepared.deck.source_path,
            source_sha256=prepared.source_sha256,
            content_hash=prepared.content_hash,
            slide_hashes=tuple(slide.slide_hash for slide in prepared.slides),
            slides_rendered=rendered,
            render_error=prepared.render.error,
        )
        return ImportNote(frontmatter, deck, sections)

    def _rendered_text(self, note: ImportNote) -> str:
        """The core template's output, checked and with ``⟦?⟧`` filled (03 2.1)."""
        try:
            output = self.w._knap.render(
                core_template_path(IMPORT_NOTE_TYPE), import_note_variables(note)
            ).output
            check_rendered(
                output,
                note_type=IMPORT_NOTE_TYPE,
                expected=import_note_values(note),
                allowed_keys=IMPORT_NOTE_KEYS,
            )
        except KnapError as error:
            raise JobFailedError(
                error.code, "The import note did not render."
            ) from None
        text, _ = fill_required(output, REQUIRED_KEYS)
        return text

    def _write(
        self, prepared: _Prepared, existing: ImportedDeck | None
    ) -> dict[str, object]:
        path, deck, project, target = self._placement(prepared, existing)
        note = self._note(prepared, deck, project, target)
        text = self._rendered_text(note)
        written, refusal = self._write_batch(note, path, text, prepared)
        render = prepared.render
        if refusal == GENERATED_EDITED_CODE:
            self.w._remember(
                self.deck, prepared.source_sha256, prepared.content_hash, OUTCOME_FAILED
            )
            return import_result(
                OUTCOME_FAILED,
                path=path,
                slides_rendered=render.rendered,
                error_code=GENERATED_EDITED_CODE,
            )
        if refusal is not None:
            return self.w._fail(self.deck, prepared.source_sha256, refusal)
        self._after_write(prepared, existing, path, written)
        return import_result(
            OUTCOME_IMPORTED if written else OUTCOME_UNCHANGED,
            path=path,
            slides_rendered=render.rendered,
            error_code=render.error or None,
        )

    def _write_batch(
        self, note: ImportNote, path: str, text: str, prepared: _Prepared
    ) -> tuple[bool, str | None]:
        """PNGs first, then the note, in one batch (03 4.2 step 9).

        Returns ``(note changed, refusal code)``. A blocked overwrite
        (``generated_file_edited``) keeps the person's note; the writer stores
        the new text as pending and raises ``generated_blocked`` (02 chapter 4).
        Any other refusal but ``writes_suspended`` becomes the deck's failure.
        """
        writer = self.writer
        action = IMPORT_ACTION.format(deck=note.deck_name)
        with writer.batch(self.origin, ORIGIN_DETAIL, action) as batch:
            try:
                self._write_images(batch, note, prepared.render.images)
                result = batch.write_generated(path, text)
            except GuardrailViolationError as error:
                if error.code == WRITES_SUSPENDED_CODE:
                    raise
                logger.info("import note %s refused: %s", path, error.code)
                changed, refusal = False, error.code
            except NameConflictError:
                raise JobFailedError(
                    "name_conflict", "The note name is taken."
                ) from None
            else:
                changed, refusal = result.changed, None
        if batch.changed:
            self.batch_ids.append(batch.id)
        return changed, refusal

    def _write_images(
        self, batch: WriteBatch, note: ImportNote, images: Sequence[bytes]
    ) -> None:
        """Existing PNGs are kept: each content hash keeps its images (4.2)."""
        for slide, data in zip(note.slides, images, strict=False):
            if slide.image is None:
                continue
            if (self.writer.root / slide.image).exists():
                continue
            batch.write_attachment(slide.image, data)

    def _after_write(
        self,
        prepared: _Prepared,
        existing: ImportedDeck | None,
        path: str,
        written: bool,
    ) -> None:
        outcome = OUTCOME_IMPORTED if written else OUTCOME_UNCHANGED
        self.w._remember_good(
            self.deck, prepared.source_sha256, prepared.content_hash, outcome
        )
        render = prepared.render
        if render.failed:
            self.w._notify(
                NOTIFY_RENDER_FAILED,
                {"code": render.error, SOURCE_PATH_PARAM: prepared.deck.source_path},
                prepared.content_hash,
                path=path,
                action=NotificationAction(KIND_IMPORT, prepared.deck.source_path),
            )
        elif render.rendered:
            self.w._resolve(NOTIFY_RENDER_FAILED, path)
        if not written or self.follow_up is None:
            return
        self.follow_up(KIND_KNOWLEDGE_SYNC)
        if existing is None or existing.content_hash != prepared.content_hash:
            self.follow_up(KIND_TRACK_B)


# --- installation (wave-3 preface) ----------------------------------------------------

PPT_WATCHER: Final = ServiceKey("ppt_watcher", PptWatcher)


def external_roots(settings: Settings) -> ExternalRoots:
    return ExternalRoots(
        raw=ExternalRoot(settings.raw_data_path, settings.host_paths.raw),
        ppt_watch=ExternalRoot(settings.ppt_watch_path, settings.host_paths.ppt_watch),
    )


def build_renderer(ctx: AppContext) -> SlideRenderer:
    """Rendering as ``Capabilities.ppt_render`` found it at start-up (03 1.4)."""
    profile_dir = (
        StateLayout(ctx.settings.state_path).libreoffice / LIBREOFFICE_PROFILE_DIRNAME
    )
    return SlideRenderer(
        available=ctx.tools.ppt_render,
        profile_dir=profile_dir,
        soffice=find_soffice(),
        pdftoppm=find_pdftoppm(),
    )


def build_watcher(
    ctx: AppContext,
    *,
    renderer: SlideRenderer | None = None,
    gate: StabilityGate | None = None,
) -> PptWatcher:
    """A watcher over ``ctx``; writer, index and notifications are looked up late."""

    def notifier() -> NotificationService | None:
        service = ctx.services.find(NOTIFICATIONS)
        return service if isinstance(service, NotificationService) else None

    settings = ctx.settings
    return PptWatcher(
        watch_root=settings.ppt_watch_path,
        roots=external_roots(settings),
        state_path=settings.state_path,
        registry=ctx.registry,
        knap=ctx.knap,
        renderer=renderer if renderer is not None else build_renderer(ctx),
        writer_source=lambda: ctx.writer,
        indexer_source=lambda: ctx.indexer,
        notifier_source=notifier,
        watch_mode=settings.watch_mode,
        gate=gate,
    )


def install(ctx: AppContext) -> None:
    """Register the watcher with the supervisor and as a lifecycle service.

    Runs after ``supervisor.install`` (wave-3 preface install order). Without a
    supervisor the watcher is still registered and queues nothing.
    """
    watcher = build_watcher(ctx)
    supervisor = ctx.services.find(SUPERVISOR)
    if supervisor is not None:
        watcher.set_submitter(supervisor.submit)
        supervisor.register(watcher)
    ctx.services.register(PPT_WATCHER, watcher, lifecycle=True)


__all__ = [
    "ORIGIN_DETAIL",
    "PPT_WATCHER",
    "ImportedDeck",
    "PptWatcher",
    "build_renderer",
    "build_watcher",
    "external_roots",
    "import_result",
    "imported_decks",
    "install",
    "machine_placed",
]
