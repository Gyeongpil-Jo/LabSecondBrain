"""The single gate for every write into the vault (docs 02 chapters 4 and 6, D-03).

API routes, workers, canvas saves and rollback all write through ``VaultWriter``.
Every write runs inside a ``WriteBatch`` and follows one order (02 6.3):

1. ``resolve_vault_path()`` validates the path;
2. ``EffectivePolicy.authorize()`` decides (origin, op, class);
3. the path locks are taken (NFC + casefold keys, sorted, plus the name key of a
   new ``.md``);
4. the current bytes are read, ``before_sha256`` computed and ``if_match`` checked;
5. content-dependent checks run: exclusive creation, vault-wide name uniqueness,
   the unedited check of machine-owned files, ``EffectivePolicy.check_content()``;
6. the new bytes are built (patcher, human-owned keys, stamp, required fields);
   bytes equal to the disk end the write with ``changed=False``;
7. the first effective write of a non-human batch takes an ``[agent-snapshot]``;
8. a ``.lsb-<16 hex>.tmp`` sibling is written, fsynced and swapped in with
   ``os.replace()`` (``os.link()`` for exclusive creation);
9. the index learns the write and the audit log gets an ``allowed`` record.

A non-human batch commits the paths it wrote as ``[agent]`` when it ends
(02 7.3). Rollback (02 7.4) is ``VaultWriter.rollback()``: it wraps
``GitSnapshotManager.rollback()`` with the ``restore`` policy check, the path
locks, the index refresh and the audit records.
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import functools
import hashlib
import json
import logging
import os
import re
import secrets
import stat
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final, Literal, Protocol, runtime_checkable

import yaml

from backend.core.audit_log import (
    AuditEntry,
    AuditLog,
    entry_for_path_error,
    entry_for_violation,
)
from backend.core.clock import now_local
from backend.core.git_manager import (
    BatchCommitFailedError,
    GitError,
    GitSnapshotManager,
    RollbackResult,
    SnapshotFailedError,
    SnapshotInfo,
    clean_action,
    move_to_trash,
    new_batch_id,
)
from backend.core.guardrails import (
    Condition,
    ContentFacts,
    EffectivePolicy,
    GuardrailViolationError,
    PolicyDecision,
    WriteIntent,
    WriteOp,
    WriteOrigin,
    fold,
    validate_origin_detail,
    writes_suspended_error,
)
from backend.core.note_file import (
    BODY_SHA256_KEY,
    DELETE,
    GENERATED_BY_KEY,
    LIST_FIELD_TYPES,
    UNSUPPORTED_TYPE,
    FrontmatterPatchError,
    NoteEncodingError,
    NoteProperty,
    ParsedNote,
    PatchValue,
    body_sha256,
    decode_note,
    fill_required,
    is_body_sha256,
    is_empty_value,
    join_note,
    parse_note,
    patch_frontmatter,
    split_note,
)
from backend.core.paths import (
    PathPurpose,
    ResolvedPath,
    VaultPathConfig,
    VaultPathError,
    resolve_vault_path,
)
from backend.core.profile_registry import ProfileRegistry
from backend.core.vault_indexer import Indexer, IndexNotReadyError
from backend.core.vault_state import PendingReason, PendingStore, VaultState
from backend.plugin_api import JsonValue

logger = logging.getLogger(__name__)

UTF8: Final = "utf-8"
MD_EXT: Final = ".md"
TEMP_FILE_PREFIX: Final = ".lsb-"
TEMP_FILE_SUFFIX: Final = ".tmp"
TEMP_TOKEN_BYTES: Final = 8
NEW_FILE_MODE: Final = 0o644
NEW_DIR_MODE: Final = 0o755
TRASH_DIRNAME: Final = ".trash"
PPT_IMPORTS_FOLDER: Final = "PPT_Imports"
ATTACHMENTS_ROLE: Final = "attachments"
ROLLBACK_DETAIL: Final = "system:rollback"
ROLLBACK_ACTION_PREFIX: Final = "rollback "
SEQUENCE_GROUP: Final = "seq"
SEQUENCE_ATTEMPTS: Final = 5
ALL_NOTES_LIMIT: Final = 1_000_000_000
PATH_LOCK_PREFIX: Final = "path:"
NAME_LOCK_PREFIX: Final = "name:"
FOLDER_LOCK_PREFIX: Final = "dir:"
BOM_BYTES: Final = b"\xef\xbb\xbf"
BOM_TEXT: Final = "﻿"
CRLF_BYTES: Final = b"\r\n"
LF_BYTES: Final = b"\n"
_LONE_LF: Final = re.compile(r"(?<!\r)\n")
YAML_LINE_ENDS: Final = ("\n", "\r")
YAML_LOADER: Final = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
NO_LINK_ERRNOS: Final = frozenset(
    {errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV, errno.EMLINK}
)
"""``os.link()`` failures that mean the mount has no hard links (02 6.3)."""

NOTIFY_GENERATED_BLOCKED: Final = "generated_blocked"
NOTIFY_WRITES_SUSPENDED: Final = "writes_suspended"
NOTIFY_SNAPSHOT_FAILED: Final = "snapshot_failed"
NOTIFY_BATCH_COMMIT_FAILED: Final = "batch_commit_failed"

Envelope = Literal["keep", "as_is"]


# --- results and errors --------------------------------------------------------------


@dataclass(frozen=True)
class WriteResult:
    """One write (02 6.1). ``filled_keys``: required keys filled with ``⟦?⟧``.

    ``trashed_to`` is the NFC vault path ``trash()`` moved the file to
    (``.trash/<name>``); ``None`` for every other operation.
    """

    path: str
    op: WriteOp
    changed: bool
    before_sha256: str | None
    after_sha256: str | None
    filled_keys: tuple[str, ...] = ()
    trashed_to: str | None = None


@dataclass(frozen=True)
class SequenceScope:
    """A ``{seq}`` numbering scope (02 10.3).

    ``pattern`` is matched with ``re.fullmatch`` against NFC note names (the
    basename without ``.md``) and has one named group ``seq``.
    """

    pattern: str
    start: int = 1

    def compiled(self) -> re.Pattern[str]:
        regex = re.compile(self.pattern)
        if SEQUENCE_GROUP not in regex.groupindex:
            raise ValueError(f"sequence pattern {self.pattern!r} has no (?P<seq>…)")
        return regex


class VaultWriteError(Exception):
    """Base of the writer's own refusals; ``code`` is the API error code (05)."""

    code: str = "vault_write_error"


class NoteExistsError(VaultWriteError):
    """Exclusive creation found a file at the target (409 ``note_exists``)."""

    code = "note_exists"

    def __init__(self, path: str) -> None:
        super().__init__(f"{self.code}: {path!r}")
        self.path = path


class NameConflictError(VaultWriteError):
    """A new note's name is already used by another ``.md`` in the vault (01 4)."""

    code = "name_conflict"

    def __init__(self, name: str, existing_path: str) -> None:
        super().__init__(f"{self.code}: {name!r} is {existing_path!r}")
        self.name = name
        self.existing_path = existing_path


class WriteConflictError(VaultWriteError):
    """The file changed since it was read (02 6.4; 409 ``write_conflict``)."""

    code = "write_conflict"

    def __init__(
        self,
        path: str,
        expected_sha256: str | None,
        actual_sha256: str | None,
        actual_mtime: str | None,
    ) -> None:
        super().__init__(f"{self.code}: {path!r}")
        self.path = path
        self.expected_sha256 = expected_sha256
        self.actual_sha256 = actual_sha256
        self.actual_mtime = actual_mtime


class IfMatchRequiredError(VaultWriteError):
    """A ``human_edit`` change of an existing file came without ``if_match``."""

    code = "precondition_required"

    def __init__(self, path: str, op: WriteOp) -> None:
        super().__init__(f"{self.code}: {op.value} {path!r}")
        self.path = path
        self.op = op


class SequenceExhaustedError(VaultWriteError):
    """Five sequence numbers in a row were taken (02 10.3)."""

    code = "sequence_exhausted"

    def __init__(self, pattern: str) -> None:
        super().__init__(f"{self.code}: {pattern!r}")
        self.pattern = pattern


class CanvasInvalidError(VaultWriteError):
    """``write_canvas`` text is not a JSON object (422 ``canvas_invalid``)."""

    code = "canvas_invalid"

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{self.code}: {path!r}: {reason}")
        self.path = path
        self.reason = reason


class BatchClosedError(RuntimeError):
    """A write was attempted on a batch that has already ended."""


# --- collaborators -----------------------------------------------------------------


@runtime_checkable
class Notifier(Protocol):
    """``NotificationService.notify`` and ``resolve`` (03 8.1).

    The writer raises its notifications with ``notify`` and closes them with
    ``resolve`` once their cause is gone (02 7.5).
    """

    def notify(
        self,
        type: str,
        params: Mapping[str, JsonValue],
        fingerprint: str,
        *,
        path: str | None = None,
    ) -> object: ...

    def resolve(self, type: str, path: str | None) -> int: ...


# --- small helpers -----------------------------------------------------------------


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _path_key(rel: str) -> str:
    return PATH_LOCK_PREFIX + fold(rel)


def _note_name(rel: str) -> str:
    """The basename without ``.md``: the name a wikilink resolves (01 4)."""
    basename = rel.rpartition("/")[2]
    if basename.lower().endswith(MD_EXT):
        return basename[: -len(MD_EXT)]
    return basename


def _is_note(rel: str) -> bool:
    return rel.lower().endswith(MD_EXT)


def _local_mtime(seconds: float) -> str:
    """A file time as local ISO-8601; the zone comes from the app clock."""
    zone = now_local().tzinfo
    return datetime.fromtimestamp(seconds, tz=zone).isoformat(timespec="seconds")


def _keep_envelope(text: str, current: bytes) -> str:
    """Re-apply the BOM and an all-CRLF line ending of the file on disk (6.1)."""
    if current.startswith(BOM_BYTES) and not text.startswith(BOM_TEXT):
        text = BOM_TEXT + text
    line_breaks = current.count(LF_BYTES)
    if line_breaks and current.count(CRLF_BYTES) == line_breaks:
        text = _LONE_LF.sub("\r\n", text)
    return text


def _fsync_directory(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # file systems without directory fsync
    finally:
        os.close(fd)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


# --- the current file --------------------------------------------------------------


@dataclass(frozen=True)
class _Current:
    """The target as read inside the path lock (02 6.3 step 4)."""

    data: bytes | None
    mode: int | None
    mtime: float | None

    @property
    def exists(self) -> bool:
        return self.data is not None

    @functools.cached_property
    def sha256(self) -> str | None:
        return sha256_hex(self.data) if self.data is not None else None

    @property
    def mtime_text(self) -> str | None:
        return _local_mtime(self.mtime) if self.mtime is not None else None


def _read_current(abs_path: Path) -> _Current:
    try:
        fd = os.open(abs_path, os.O_RDONLY | os.O_NOFOLLOW)
    except (FileNotFoundError, NotADirectoryError):
        return _Current(None, None, None)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise IsADirectoryError(str(abs_path))
        return _Current(handle.read(), stat.S_IMODE(info.st_mode), info.st_mtime)


def _file_sha256(abs_path: Path) -> str | None:
    return _read_current(abs_path).sha256


# --- planned writes -----------------------------------------------------------------


@dataclass(frozen=True)
class _Plan:
    """The bytes about to be written and the facts the policy judges (step 5–6).

    ``deferred`` is a patcher error held back until the policy has spoken, so a
    refused write reports the guardrail code rather than a patch error.
    ``pending_text`` is what goes to ``.labsb/pending/`` when the unedited check
    blocks the write.
    """

    data: bytes
    facts: ContentFacts
    exclusive: bool = False
    filled_keys: tuple[str, ...] = ()
    deferred: FrontmatterPatchError | None = None
    pending_text: str | None = None


@dataclass(frozen=True)
class _Target:
    resolved: ResolvedPath
    decision: PolicyDecision
    current: _Current


@dataclass
class _Written:
    disk_rel: str
    sha256: str | None


# --- path locks (02 6.4) --------------------------------------------------------------


@dataclass
class _LockEntry:
    lock: threading.RLock = field(default_factory=threading.RLock)
    users: int = 0


class PathLocks:
    """Per-path locks keyed by NFC+casefold path; several are taken in sort order."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._entries: dict[str, _LockEntry] = {}

    @contextmanager
    def hold(self, keys: Iterable[str]) -> Iterator[None]:
        taken: list[str] = []
        try:
            for key in sorted(set(keys)):
                self._checkout(key).acquire()
                taken.append(key)
            yield
        finally:
            for key in reversed(taken):
                self._checkin(key)

    def _checkout(self, key: str) -> threading.RLock:
        with self._guard:
            entry = self._entries.setdefault(key, _LockEntry())
            entry.users += 1
            return entry.lock

    def _checkin(self, key: str) -> None:
        with self._guard:
            entry = self._entries[key]
            entry.lock.release()
            entry.users -= 1
            if entry.users == 0:
                del self._entries[key]

    def held_keys(self) -> list[str]:
        with self._guard:
            return sorted(self._entries)


# --- the writer -----------------------------------------------------------------------


class VaultWriter:
    """Thread-safe, synchronous gate for vault writes (02 6.1)."""

    def __init__(
        self,
        *,
        paths: VaultPathConfig,
        policy: EffectivePolicy,
        profiles: ProfileRegistry,
        index: Indexer,
        git: GitSnapshotManager,
        audit: AuditLog,
        pending: PendingStore,
        vault_state: VaultState | None = None,
        notifier: Notifier | None = None,
    ) -> None:
        self.paths = paths
        self._policy = policy
        self.profiles = profiles
        self.index = index
        self.git = git
        self.audit = audit
        self.pending = pending
        self._vault_state = vault_state
        self._notifier = notifier
        self._batch_mutex = threading.RLock()
        self._sequence_lock = threading.Lock()
        self.locks = PathLocks()

    # --- configuration ----------------------------------------------------------

    @property
    def policy(self) -> EffectivePolicy:
        return self._policy

    def set_policy(self, policy: EffectivePolicy) -> None:
        """Swap in the policy rebuilt after ``ProfileRegistry.reload()`` (3.4)."""
        self._policy = policy

    def set_notifier(self, notifier: Notifier | None) -> None:
        """Send later notifications to ``notifier``; ``None`` drops them (03 8.1)."""
        self._notifier = notifier

    def refresh_attachment_dirs(self) -> None:
        """Take the ``{attachments}`` role folders the registry has now (02 3.4).

        Called after the installed or active profiles changed, so a folder added
        by a new profile is writable without a restart.
        """
        folders = tuple(self.profiles.role_paths(ATTACHMENTS_ROLE))
        self.paths = dataclasses.replace(self.paths, attachment_dirs=folders)

    @property
    def root(self) -> Path:
        return self.paths.root

    # --- batches ------------------------------------------------------------------

    @contextmanager
    def batch(
        self, origin: WriteOrigin, origin_detail: str, action: str
    ) -> Iterator[WriteBatch]:
        """Open a batch; a non-human batch holds the batch mutex (02 6.2)."""
        validate_origin_detail(origin_detail)
        human = origin is WriteOrigin.HUMAN_EDIT
        mutex = contextlib.nullcontext() if human else self._batch_mutex
        with mutex:
            reason = self._suspension_reason(origin)
            if reason is not None:
                self.notify(NOTIFY_WRITES_SUSPENDED, {"reason": reason}, reason)
            elif not human:  # a human batch does not look at Git, audit or policy
                self.resolve(NOTIFY_WRITES_SUSPENDED)
            batch = WriteBatch(
                self, origin, origin_detail, clean_action(action), reason
            )
            try:
                yield batch
            finally:
                batch.close()
                self._finish(batch)

    def _suspension_reason(self, origin: WriteOrigin) -> str | None:
        """Why writes of this batch are refused with ``writes_suspended`` (3.5)."""
        state = self._vault_state
        if state is not None and not state.writes_allowed():
            return f"vault_{state.condition}"
        if origin is WriteOrigin.HUMAN_EDIT:
            return None
        if self._policy.status != "ok":
            return "policy_error"
        if self.audit.status != "ok" and not self.audit.retry():
            return "audit_degraded"
        try:
            git_state = self.git.status().state
        except GitError as error:
            return f"git_{error.code}"
        return None if git_state == "ok" else f"git_{git_state}"

    def resolve_suspension_if_recovered(self) -> bool:
        """Close ``writes_suspended`` when an agent batch would be allowed now.

        For callers that notice recovery without opening a batch (the
        supervisor's tick, 03 1.2). ``True`` when writes are no longer suspended.
        """
        recovered = self._suspension_reason(WriteOrigin.AGENT) is None
        if recovered:
            self.resolve(NOTIFY_WRITES_SUSPENDED)
        return recovered

    def _finish(self, batch: WriteBatch) -> None:
        """End of batch: the human idle timer or the ``[agent]`` commit (7.3)."""
        if batch.origin is WriteOrigin.HUMAN_EDIT:
            if batch.changed:
                self.git.record_human_edit()
            return
        written = batch.written()
        if not written:
            return
        with self.locks.hold(_path_key(rel) for rel in written):
            kept, excluded = self._still_batch_content(written)
            self._commit_batch(batch, kept, excluded)

    def _still_batch_content(
        self, written: Mapping[str, _Written]
    ) -> tuple[list[str], int]:
        """Disk paths whose bytes are still the batch's; count the rest (7.3)."""
        kept: list[str] = []
        excluded = 0
        for item in written.values():
            if _file_sha256(self.root / item.disk_rel) == item.sha256:
                kept.append(item.disk_rel)
            else:
                excluded += 1
        return kept, excluded

    def _commit_batch(self, batch: WriteBatch, kept: list[str], excluded: int) -> None:
        try:
            result = self.git.commit_batch(
                batch_id=batch.id,
                action=batch.action,
                origin=batch.origin.value,
                origin_detail=batch.origin_detail,
                paths=kept,
                snapshot_sha=batch.snapshot_sha,
                excluded_count=excluded,
            )
        except BatchCommitFailedError as error:
            logger.warning("batch %s commit failed: %s", batch.id, error.reason)
            self.record(
                batch.entry(
                    "batch_commit_failed",
                    details={"reason": error.reason, "paths": len(kept)},
                )
            )
            self.notify(
                NOTIFY_BATCH_COMMIT_FAILED, {"reason": error.reason}, error.reason
            )
            return
        if result.commit is not None:
            self.resolve(NOTIFY_BATCH_COMMIT_FAILED)
        self.record(
            batch.entry(
                "batch_committed",
                commit=result.commit,
                details={
                    "paths": len(result.paths),
                    "excluded": excluded,
                    "git_excluded": len(result.git_excluded),
                },
            )
        )

    # --- holds, human commits, sequences ----------------------------------------------

    def is_held(self, path: str) -> bool:
        """Has a rollback put a hold on ``path`` (02 7.4)?"""
        return self.git.is_held(_nfc(path))

    def commit_human_edits(self, *, wait_s: float | None = None) -> SnapshotInfo | None:
        """The ``[human]`` commit, inside the batch mutex (7.3; idle timer, exit).

        ``wait_s`` bounds the wait for the mutex (the final commit at exit: a job
        abandoned after the supervisor's grace period may still hold it, 03 1.3).
        When the wait runs out, one warning is logged, nothing is committed and
        the edits stay in the working tree for the next start; ``None`` waits
        without limit.
        """
        mutex = self._batch_mutex
        acquired = mutex.acquire() if wait_s is None else mutex.acquire(timeout=wait_s)
        if not acquired:
            logger.warning(
                "[human] commit skipped: a batch still held the writer after "
                "%.1f s; the edits stay in the working tree for a later commit",
                wait_s,
            )
            return None
        try:
            return self.git.commit_human_edits()
        finally:
            self._batch_mutex.release()

    def peek_sequence(self, scope: SequenceScope) -> int:
        """The number ``create_with_sequence`` would try first; writes nothing."""
        return self.next_sequence(scope.compiled(), scope.start)

    def next_sequence(self, pattern: re.Pattern[str], start: int) -> int:
        """Highest ``seq`` among indexed note names and ``.trash/`` notes, plus one."""
        if self.index.status != "ready":
            raise IndexNotReadyError("the index is building")
        names = [
            item.name
            for item in self.index.tree(kinds=("md",), limit=ALL_NOTES_LIMIT).items
        ]
        names.extend(self._trash_note_names())
        numbers = [
            int(match.group(SEQUENCE_GROUP))
            for match in (pattern.fullmatch(_nfc(name)) for name in names)
            if match is not None
        ]
        return max(numbers) + 1 if numbers else start

    def _trash_note_names(self) -> list[str]:
        try:
            entries = os.listdir(self.root / TRASH_DIRNAME)
        except (FileNotFoundError, NotADirectoryError):
            return []
        return [_note_name(name) for name in entries if _is_note(name)]

    @contextmanager
    def sequence_lock(self) -> Iterator[None]:
        with self._sequence_lock:
            yield

    # --- rollback (02 7.4) ----------------------------------------------------------

    def rollback_preview(self, batch_id: str) -> RollbackResult:
        """What ``rollback`` would do, writing nothing."""
        return self.git.rollback_preview(batch_id)

    def rollback(self, batch_id: str) -> RollbackResult:
        """Undo one ``[agent]`` batch through a ``system:rollback`` batch."""
        with self.batch(
            WriteOrigin.HUMAN_TRIGGERED,
            ROLLBACK_DETAIL,
            ROLLBACK_ACTION_PREFIX + batch_id,
        ) as batch:
            result = batch.restore_batch(batch_id)
        self.index.request_reconcile()
        return result

    # --- audit and notifications -----------------------------------------------------

    def record(self, entry: AuditEntry) -> None:
        self.audit.append(entry)

    def notify(
        self,
        kind: str,
        params: Mapping[str, JsonValue],
        fingerprint: str,
        *,
        path: str | None = None,
    ) -> None:
        if self._notifier is None:
            return
        try:
            self._notifier.notify(kind, params, fingerprint, path=path)
        except Exception:  # a notification never fails a write
            logger.exception("notification %s failed", kind)

    def resolve(self, kind: str, path: str | None = None) -> None:
        """Close the open ``kind`` notifications: their cause is gone (02 7.5)."""
        if self._notifier is None:
            return
        try:
            self._notifier.resolve(kind, path)
        except Exception:  # closing a notification never fails a write
            logger.exception("resolving notification %s failed", kind)


# --- one batch ------------------------------------------------------------------------


class WriteBatch:
    """The writes of one action by one origin (02 6.1, 6.2)."""

    def __init__(
        self,
        writer: VaultWriter,
        origin: WriteOrigin,
        origin_detail: str,
        action: str,
        suspended: str | None,
    ) -> None:
        self.id = new_batch_id()
        self.origin = origin
        self.origin_detail = origin_detail
        self.action = action
        self._writer = writer
        self._suspended = suspended
        self._written: dict[str, _Written] = {}
        self._state_lock = threading.Lock()
        self._open = True
        self._changed = False
        self._snapshot_taken = False
        self.snapshot_sha: str | None = None

    # --- state ----------------------------------------------------------------------

    @property
    def is_human(self) -> bool:
        return self.origin is WriteOrigin.HUMAN_EDIT

    @property
    def changed(self) -> bool:
        return self._changed

    def written(self) -> dict[str, _Written]:
        with self._state_lock:
            return dict(self._written)

    def close(self) -> None:
        self._open = False

    def _require_open(self) -> None:
        if not self._open:
            raise BatchClosedError(f"batch {self.id} has ended")

    def entry(
        self,
        result: Literal[
            "allowed",
            "batch_committed",
            "batch_commit_failed",
            "snapshot_failed",
            "rollback",
        ],
        **values: object,
    ) -> AuditEntry:
        """An audit record of this batch with its origin and action filled in."""
        return AuditEntry(
            result=result,
            origin=self.origin.value,
            origin_detail=self.origin_detail,
            batch_id=self.id,
            action=self.action,
            **values,  # type: ignore[arg-type]
        )

    # --- public operations (02 6.1) -----------------------------------------------

    def create(self, path: str, text: str) -> WriteResult:
        """Exclusive creation; a ``.md`` name must be unique in the vault."""
        return self._content_write(WriteOp.CREATE, path, text, purpose="create")

    def create_with_sequence(
        self, scope: SequenceScope, render: Callable[[int], tuple[str, str]]
    ) -> WriteResult:
        """Allocate the next ``seq`` and create the note ``render(seq)`` returns."""
        self._require_open()
        pattern = scope.compiled()
        writer = self._writer
        with writer.sequence_lock():
            seq = writer.next_sequence(pattern, scope.start)
            for _ in range(SEQUENCE_ATTEMPTS):
                path, text = render(seq)
                if pattern.fullmatch(_nfc(_note_name(path))) is None:
                    raise ValueError(f"rendered path {path!r} does not match the scope")
                try:
                    return self.create(path, text)
                except (NoteExistsError, NameConflictError):
                    seq += 1
        raise SequenceExhaustedError(scope.pattern)

    def overwrite(
        self,
        path: str,
        text: str,
        *,
        if_match: str | None = None,
        envelope: Envelope = "as_is",
    ) -> WriteResult:
        return self._content_write(
            WriteOp.OVERWRITE,
            path,
            text,
            purpose="write",
            if_match=if_match,
            envelope=envelope,
        )

    def write_generated(self, path: str, text: str) -> WriteResult:
        """``create`` when the file is missing, ``overwrite`` when it exists."""
        self._require_open()
        resolved = self._resolve(path, "create", WriteOp.CREATE)
        op = WriteOp.OVERWRITE if resolved.exists else WriteOp.CREATE
        return self._content_write(op, path, text, purpose="create", fill=True)

    def patch_frontmatter(
        self,
        path: str,
        changes: Mapping[str, PatchValue],
        *,
        if_match: str | None = None,
    ) -> WriteResult:
        return self._write(
            WriteOp.PATCH_FRONTMATTER,
            path,
            purpose="write",
            if_match=if_match,
            build=lambda target: self._plan_patch(target, changes),
        )

    def trash(self, path: str, *, if_match: str) -> WriteResult:
        """Move a note or canvas to ``.trash/`` (D-30); there is no unlink."""
        self._require_open()
        resolved = self._resolve(path, "write", WriteOp.TRASH)
        decision = self._authorize(WriteOp.TRASH, resolved.rel)
        with self._writer.locks.hold([_path_key(resolved.rel)]):
            current = _read_current(resolved.abs_path)
            self._check_if_match(decision, resolved.rel, if_match, current)
            if not current.exists:
                raise WriteConflictError(resolved.rel, if_match, None, None)
            destination = self._move_to_trash(resolved)
            self._after_write(resolved, decision, current, None)
        return WriteResult(
            resolved.rel,
            WriteOp.TRASH,
            True,
            current.sha256,
            None,
            trashed_to=f"{TRASH_DIRNAME}/{_nfc(destination.name)}",
        )

    def write_attachment(self, path: str, data: bytes) -> WriteResult:
        """A generated PNG: exclusive under ``PPT_Imports``, replaced elsewhere."""
        return self._write(
            WriteOp.WRITE_ATTACHMENT,
            path,
            purpose="create",
            build=lambda target: self._plan_attachment(target, data),
        )

    def write_canvas(
        self, path: str, text: str, *, if_match: str | None = None
    ) -> WriteResult:
        """Exclusive creation without ``if_match``, an overwrite with it."""
        self._require_open()
        self._require_json_object(path, text)
        creating = if_match is None
        return self._write(
            WriteOp.WRITE_CANVAS,
            path,
            purpose="create" if creating else "write",
            if_match=if_match,
            build=lambda target: self._plan_canvas(target, text, creating),
            exclusive_create=creating,
        )

    def adopt_pending(self, pending_id: str, *, if_match: str) -> WriteResult:
        """ "Take the new one": write the pending content and drop the entry (4)."""
        self._require_open()
        if not self.is_human:
            raise ValueError("adopt_pending is a human_edit operation")
        item = self._writer.pending.get(pending_id)
        result = self.overwrite(item.entry.path, item.text, if_match=if_match)
        self._writer.pending.remove(pending_id)
        return result

    # --- rollback ---------------------------------------------------------------------

    def restore_batch(self, batch_id: str) -> RollbackResult:
        """Rollback steps 3–7 inside this ``system:rollback`` batch (02 7.4)."""
        self._require_open()
        writer = self._writer
        preview = writer.git.rollback_preview(batch_id)
        scope = frozenset(
            _nfc(path)
            for path in (
                *preview.reverted,
                *(issue.path for issue in preview.skipped),
                *(issue.path for issue in preview.conflicts),
            )
        )
        # Every path of the batch is authorized before git is touched, so a
        # suspended batch is refused even when nothing would be reverted (6.2).
        decisions = {
            path: self._authorize(WriteOp.RESTORE, path, rollback_paths=scope)
            for path in sorted(scope)
        }
        with writer.locks.hold(_path_key(path) for path in scope):
            result = self._run_rollback(batch_id, preview.reverted, decisions)
            for path in result.reverted:
                self._record_restore(path, decisions.get(_nfc(path)))
            writer.record(
                self.entry(
                    "rollback",
                    commit=result.commit,
                    details={
                        "reverts": batch_id,
                        "paths": len(result.reverted),
                        "skipped": len(result.skipped),
                        "conflicts": len(result.conflicts),
                    },
                )
            )
        if result.reverted:
            self._changed = True
        return result

    def _run_rollback(
        self,
        batch_id: str,
        planned: Sequence[str],
        authorized: Mapping[str, PolicyDecision],
    ) -> RollbackResult:
        writer = self._writer
        try:
            result = writer.git.rollback(
                batch_id, rollback_batch_id=self.id, restorable=frozenset(authorized)
            )
        except SnapshotFailedError as error:
            self._report_snapshot_failure(error)
            raise
        except BatchCommitFailedError as error:
            for path in planned:
                self._index_disk_state(_nfc(path), path)
            writer.record(
                self.entry("batch_commit_failed", details={"reason": error.reason})
            )
            writer.notify(
                NOTIFY_BATCH_COMMIT_FAILED, {"reason": error.reason}, error.reason
            )
            raise
        writer.resolve(NOTIFY_SNAPSHOT_FAILED)  # the rollback took its snapshot
        if result.commit is not None:
            writer.resolve(NOTIFY_BATCH_COMMIT_FAILED)
        return result

    def _record_restore(self, path: str, decision: PolicyDecision | None) -> None:
        rel = _nfc(path)
        after = self._index_disk_state(rel, path)
        self._writer.record(
            self.entry(
                "allowed",
                op=WriteOp.RESTORE,
                path=rel,
                path_class=decision.path_class if decision else None,
                rule=decision.rule if decision else None,
                after_sha256=after,
            )
        )

    def _index_disk_state(self, rel: str, disk_rel: str) -> str | None:
        current = _read_current(self._writer.root / disk_rel)
        self._apply_to_index(rel, current.data, disk_rel)
        return current.sha256

    # --- the order of one write (02 6.3) ----------------------------------------------

    def _content_write(
        self,
        op: WriteOp,
        path: str,
        text: str,
        *,
        purpose: PathPurpose,
        if_match: str | None = None,
        envelope: Envelope = "as_is",
        fill: bool = False,
    ) -> WriteResult:
        return self._write(
            op,
            path,
            purpose=purpose,
            if_match=if_match,
            build=lambda target: self._plan_text(
                target, text, envelope=envelope, fill=fill or op is WriteOp.CREATE
            ),
            exclusive_create=op is WriteOp.CREATE,
        )

    def _write(
        self,
        op: WriteOp,
        path: str,
        *,
        purpose: PathPurpose,
        build: Callable[[_Target], _Plan],
        if_match: str | None = None,
        exclusive_create: bool = False,
    ) -> WriteResult:
        self._require_open()
        resolved = self._resolve(path, purpose, op)  # step 1
        decision = self._authorize(op, resolved.rel)  # step 2
        name_lock = exclusive_create and _is_note(resolved.rel)
        new_folders = self._new_folder_keys(resolved)
        keys = [_path_key(resolved.rel), *new_folders]
        if name_lock:
            keys.append(NAME_LOCK_PREFIX + fold(_note_name(resolved.rel)))
        with self._writer.locks.hold(keys):  # step 3
            if new_folders:
                # A folder made by another write since step 1 (perhaps in another
                # case) is judged again now that no app write can create it.
                resolved = self._resolve(path, purpose, op)
            current = _read_current(resolved.abs_path)  # step 4
            if exclusive_create:
                self._check_new_target(resolved, current, check_name=name_lock)
            self._check_if_match(decision, resolved.rel, if_match, current)
            if op is WriteOp.OVERWRITE and not current.exists:
                raise WriteConflictError(resolved.rel, if_match, None, None)
            target = _Target(resolved, decision, current)
            plan = build(target)  # steps 5-6
            self._judge(target, plan)
            if plan.deferred is not None:
                raise plan.deferred
            if current.data == plan.data:
                return WriteResult(
                    resolved.rel,
                    op,
                    False,
                    current.sha256,
                    current.sha256,
                    plan.filled_keys,
                )
            if not self._ensure_snapshot():  # step 7
                self._keep_foreign_change_out(resolved, current)
            try:
                store_atomically(
                    resolved.abs_path, plan.data, current.mode, plan.exclusive
                )
            except FileExistsError:
                raise NoteExistsError(resolved.rel) from None
            after = sha256_hex(plan.data)
            self._after_write(resolved, decision, current, plan.data, plan.facts)
        return WriteResult(
            resolved.rel, op, True, current.sha256, after, plan.filled_keys
        )

    def _new_folder_keys(self, resolved: ResolvedPath) -> list[str]:
        """Lock keys of the folders this write would create (NFC + casefold).

        Two writes that create folders differing only in case share a key, so
        the second one sees the first one's folder when it resolves again.
        """
        if resolved.exists:
            return []
        root = self._writer.root
        rel_parts = resolved.rel.split("/")[:-1]
        disk_parts = resolved.disk_rel.split("/")[:-1]
        keys: list[str] = []
        for depth in range(1, len(rel_parts) + 1):
            if not os.path.lexists(root.joinpath(*disk_parts[:depth])):
                keys.append(FOLDER_LOCK_PREFIX + fold("/".join(rel_parts[:depth])))
        return keys

    def _resolve(self, path: str, purpose: PathPurpose, op: WriteOp) -> ResolvedPath:
        try:
            return resolve_vault_path(path, purpose=purpose, config=self._writer.paths)
        except VaultPathError as error:
            self._writer.record(
                entry_for_path_error(
                    error,
                    origin=self.origin,
                    origin_detail=self.origin_detail,
                    op=op,
                    batch_id=self.id,
                    action=self.action,
                )
            )
            raise

    def _authorize(
        self,
        op: WriteOp,
        rel: str,
        *,
        rollback_paths: frozenset[str] = frozenset(),
    ) -> PolicyDecision:
        intent = WriteIntent(
            origin=self.origin,
            origin_detail=self.origin_detail,
            op=op,
            path=rel,
            held=self._writer.is_held(rel),
            rollback_paths=rollback_paths,
        )
        try:
            if self._suspended is not None:
                raise writes_suspended_error(intent, self._suspended)
            return self._writer.policy.authorize(intent)
        except GuardrailViolationError as error:
            self._deny(error)
            raise

    def _deny(self, error: GuardrailViolationError) -> None:
        self._writer.record(
            entry_for_violation(error, batch_id=self.id, action=self.action)
        )

    def _check_if_match(
        self,
        decision: PolicyDecision,
        rel: str,
        if_match: str | None,
        current: _Current,
    ) -> None:
        if if_match is None:
            if decision.require_if_match and current.exists:
                raise IfMatchRequiredError(rel, decision.intent.op)
            return
        if current.sha256 != if_match:
            raise WriteConflictError(rel, if_match, current.sha256, current.mtime_text)

    def _check_new_target(
        self, resolved: ResolvedPath, current: _Current, *, check_name: bool
    ) -> None:
        """Exclusive creation and the vault-wide basename rule (6.3 step 5)."""
        if current.exists:
            raise NoteExistsError(resolved.rel)
        if not check_name:
            return
        name = _note_name(resolved.rel)
        existing = [
            p for p in self._writer.index.find_by_name(name) if p != resolved.rel
        ]
        if existing:
            raise NameConflictError(name, existing[0])

    def _judge(self, target: _Target, plan: _Plan) -> None:
        """``check_content``; a blocked generated overwrite goes to pending (4)."""
        decision = target.decision
        try:
            self._writer.policy.check_content(decision, plan.facts)
        except GuardrailViolationError as error:
            if error.code != "generated_file_edited":
                self._deny(error)
                raise
            raise self._block(target, plan, error) from None

    def _block(
        self, target: _Target, plan: _Plan, error: GuardrailViolationError
    ) -> GuardrailViolationError:
        writer = self._writer
        reason: PendingReason = (
            "body_edited"
            if plan.facts.edit_reason == "body_edited"
            else "stamp_missing"
        )
        text = plan.pending_text if plan.pending_text is not None else ""
        put = writer.pending.put(
            target.resolved.rel,
            text,
            reason=reason,
            origin=self.origin.value,
            origin_detail=self.origin_detail,
            batch_id=self.id,
            action=self.action,
            current_sha256=target.current.sha256,
        )
        blocked = error.with_details(pending_id=put.entry.id)
        if put.first_seen:
            writer.record(
                entry_for_violation(
                    blocked, batch_id=self.id, action=self.action, result="blocked"
                )
            )
            writer.notify(
                NOTIFY_GENERATED_BLOCKED,
                {"pending_id": put.entry.id, "reason": reason},
                put.entry.new_sha256,
                path=target.resolved.rel,
            )
        return blocked

    def _ensure_snapshot(self) -> bool:
        """``[agent-snapshot]`` before the first effective non-human write (6.2).

        ``True`` when this call took the snapshot: the whole tree is committed.
        """
        if self.is_human or self._snapshot_taken:
            return False
        try:
            info = self._writer.git.snapshot(self.action)
        except SnapshotFailedError as error:
            self._report_snapshot_failure(error)
            raise
        self._writer.resolve(NOTIFY_SNAPSHOT_FAILED)
        self._snapshot_taken = True
        self.snapshot_sha = info.sha if info is not None else None
        return True

    def _keep_foreign_change_out(
        self, resolved: ResolvedPath, current: _Current
    ) -> None:
        """Keep a change made since the snapshot out of the ``[agent]`` commit (7.3).

        Human saves do not wait for a non-human batch (6.2). When one lands on a
        path this batch has not written yet, that path alone is committed as
        ``[agent-snapshot]`` first, so the ``[agent]`` commit holds only the
        batch's own change and its rollback restores the person's bytes. A path
        changed after this batch wrote it is refused (``write_conflict``):
        rewriting it would mix the person's edit into the batch's change.
        """
        if self.is_human:
            return
        with self._state_lock:
            written = self._written.get(resolved.rel)
        if written is not None:
            if current.sha256 != written.sha256:
                raise WriteConflictError(
                    resolved.rel, written.sha256, current.sha256, current.mtime_text
                )
            return
        try:
            self._writer.git.snapshot_paths([resolved.disk_rel], self.action)
        except SnapshotFailedError as error:
            self._report_snapshot_failure(error)
            raise

    def _report_snapshot_failure(self, error: SnapshotFailedError) -> None:
        writer = self._writer
        writer.record(self.entry("snapshot_failed", details={"reason": error.reason}))
        writer.notify(NOTIFY_SNAPSHOT_FAILED, {"reason": error.reason}, error.reason)

    def _after_write(
        self,
        resolved: ResolvedPath,
        decision: PolicyDecision,
        current: _Current,
        data: bytes | None,
        facts: ContentFacts | None = None,
    ) -> None:
        """Step 9: index, audit, hold release and the batch's own bookkeeping."""
        writer = self._writer
        disk_rel = resolved.disk_rel if data is not None else None
        self._apply_to_index(resolved.rel, data, disk_rel)
        after = sha256_hex(data) if data is not None else None
        keys = facts.patch_keys if facts is not None and facts.patch_keys else None
        writer.record(
            self.entry(
                "allowed",
                op=decision.intent.op,
                path=resolved.rel,
                path_class=decision.path_class,
                rule=decision.rule,
                keys=keys,
                before_sha256=current.sha256,
                after_sha256=after,
            )
        )
        if self.origin is WriteOrigin.HUMAN_TRIGGERED and decision.intent.held:
            writer.git.release_hold(resolved.rel)
        with self._state_lock:
            self._changed = True
            if not self.is_human:
                self._written[resolved.rel] = _Written(resolved.disk_rel, after)

    def _apply_to_index(
        self, rel: str, data: bytes | None, disk_rel: str | None
    ) -> None:
        index = self._writer.index
        try:
            index.apply_own_write(
                rel, data, self.origin.value, self.id, disk_rel=disk_rel
            )
        except Exception:  # the file is written; the next reconcile repairs the row
            logger.exception("index update after writing %r failed", rel)
            index.request_reconcile()

    # --- building the new bytes (02 6.3 steps 5–6, chapter 4, 10.2) -------------------

    def _plan_text(
        self, target: _Target, text: str, *, envelope: Envelope, fill: bool
    ) -> _Plan:
        current = target.current
        decision = target.decision
        if envelope == "keep" and current.data is not None:
            text = _keep_envelope(text, current.data)
        unedited, edit_reason = self._unedited_check(target)
        prepared = text
        filled: tuple[str, ...] = ()
        deferred: FrontmatterPatchError | None = None
        if _is_note(target.resolved.rel):
            try:
                prepared, filled = self._prepare_note(target, text, fill=fill)
            except FrontmatterPatchError as error:
                prepared, deferred = text, error
        data = prepared.encode(UTF8)
        facts = ContentFacts(
            size=len(data),
            text=prepared,
            unedited=unedited,
            edit_reason=edit_reason,
        )
        return _Plan(
            data=data,
            facts=facts,
            exclusive=decision.intent.op is WriteOp.CREATE,
            filled_keys=filled,
            deferred=deferred,
            pending_text=prepared,
        )

    def _prepare_note(
        self, target: _Target, text: str, *, fill: bool
    ) -> tuple[str, tuple[str, ...]]:
        decision = target.decision
        filled: tuple[str, ...] = ()
        if fill:
            text, filled = self._fill_required(text)
        if decision.generated and not decision.is_human:
            if decision.intent.op is WriteOp.OVERWRITE:
                text = self._carry_human_keys(target, text)
            if decision.stamp:
                text = self._stamp(text)
        return text, filled

    def _fill_required(self, text: str) -> tuple[str, tuple[str, ...]]:
        """``⟦?⟧`` for empty required keys of a profile entity (02 10.2)."""
        note = parse_note(text)
        note_type = note.note_type
        if note.fm_state != "ok" or note_type is None:
            return text, ()
        profiles = self._writer.profiles
        if profiles.entity_for_type(note_type) is None:
            return text, ()
        types = self._declared_types(note_type)
        values: dict[str, JsonValue] = dict(note.with_types(types).values())
        required = profiles.required_keys(note_type, values)
        list_keys = [key for key, kind in types.items() if kind in LIST_FIELD_TYPES]
        return fill_required(text, required, list_keys=list_keys)

    def _carry_human_keys(self, target: _Target, text: str) -> str:
        """Copy the human-owned keys of the file on disk into the new text (4).

        A human-owned key missing on disk is removed from the new text too: the
        person's removal wins. A value the line patcher cannot write (a
        multi-line string, for one) is copied as the entry's lines on disk.
        """
        decision = target.decision
        existing = _parse_existing(target.current)
        if existing is None or existing.fm_state != "ok" or decision.path_class is None:
            return text
        owned = self._writer.policy.human_owned_keys(decision.path_class)
        note_type = parse_note(text).note_type
        types = self._declared_types(note_type) if note_type is not None else {}
        for key in sorted(owned):
            prop = existing.get(key)
            if prop is None:
                text = patch_frontmatter(text, {key: DELETE}, types={})
            elif prop.type != UNSUPPORTED_TYPE:
                text = _carry_value(text, existing, prop, types)
        return text

    def _stamp(self, text: str) -> str:
        """``generated_by`` and ``body_sha256`` of the new text (02 chapter 4)."""
        body = parse_note(text).body
        stamp: dict[str, PatchValue] = {
            GENERATED_BY_KEY: self.origin_detail,
            BODY_SHA256_KEY: body_sha256(body),
        }
        return patch_frontmatter(text, stamp, types={})

    def _unedited_check(self, target: _Target) -> tuple[bool | None, str | None]:
        """The pre-overwrite check of chapter 4, run only when the rule needs it."""
        if Condition.GENERATED_UNEDITED not in target.decision.conditions:
            return None, None
        existing = _parse_existing(target.current)
        if existing is None or existing.fm_state != "ok":
            return False, "stamp_missing"
        generated_by = existing.get(GENERATED_BY_KEY)
        stamped = existing.get(BODY_SHA256_KEY)
        if (
            generated_by is None
            or not isinstance(generated_by.value, str)
            or is_empty_value(generated_by.value)
            or stamped is None
            or not is_body_sha256(stamped.value)
        ):
            return False, "stamp_missing"
        if body_sha256(existing.body) != stamped.value:
            return False, "body_edited"
        return True, None

    def _plan_patch(self, target: _Target, changes: Mapping[str, PatchValue]) -> _Plan:
        current = target.current
        if current.data is None:
            raise WriteConflictError(target.resolved.rel, None, None, None)
        text = decode_note(current.data)
        note = parse_note(text)
        note_type = note.note_type
        types = self._declared_types(note_type) if note_type is not None else {}
        deferred: FrontmatterPatchError | None = None
        try:
            patched = patch_frontmatter(text, changes, types=types)
        except FrontmatterPatchError as error:
            patched, deferred = text, error
        generated_by = note.get(GENERATED_BY_KEY)
        data = patched.encode(UTF8)
        facts = ContentFacts(
            size=len(data),
            patch_keys=tuple(_nfc(key) for key in changes),
            note_type=note_type,
            has_generated_by=generated_by is not None
            and not is_empty_value(generated_by.value),
        )
        return _Plan(data=data, facts=facts, deferred=deferred)

    def _plan_attachment(self, target: _Target, data: bytes) -> _Plan:
        exclusive = self._is_exclusive_attachment(target.resolved.rel)
        current = target.current
        if exclusive and current.exists and current.data != data:
            raise NoteExistsError(target.resolved.rel)
        return _Plan(
            data=data,
            facts=ContentFacts(size=len(data)),
            exclusive=exclusive and not current.exists,
        )

    def _is_exclusive_attachment(self, rel: str) -> bool:
        folded = fold(rel)
        return any(
            folded.startswith(fold(f"{folder.strip('/')}/{PPT_IMPORTS_FOLDER}/"))
            for folder in self._writer.paths.attachment_dirs
        )

    def _plan_canvas(self, target: _Target, text: str, creating: bool) -> _Plan:
        data = text.encode(UTF8)
        return _Plan(data=data, facts=ContentFacts(size=len(data)), exclusive=creating)

    @staticmethod
    def _require_json_object(path: str, text: str) -> None:
        try:
            document = json.loads(text)
        except ValueError as error:
            raise CanvasInvalidError(path, f"not JSON: {error.msg}") from None
        if not isinstance(document, dict):
            raise CanvasInvalidError(path, "the top level is not a JSON object")

    def _declared_types(self, note_type: str) -> dict[str, str]:
        found = self._writer.profiles.entity_for_type(note_type)
        if found is None:
            return {}
        return {item.key: item.type for item in found[1].fields}

    # --- trash ------------------------------------------------------------------------

    def _move_to_trash(self, resolved: ResolvedPath) -> Path:
        """``.trash/<basename>``, or ``<stem> <YYYYMMDD-HHMMSS><ext>`` if taken.

        The name is chosen and the file moved under the lock the rollback uses
        too, so a concurrent trash of the same basename never replaces it.
        """
        source = resolved.abs_path
        destination = move_to_trash(self._writer.root, source)
        _fsync_directory(source.parent)
        return destination


def _carry_value(
    text: str, existing: ParsedNote, prop: NoteProperty, types: Mapping[str, str]
) -> str:
    """Write ``prop`` into ``text`` with the patcher, or copy its lines from disk."""
    declared = {prop.key: types[prop.key]} if prop.key in types else {}
    try:
        return patch_frontmatter(
            text, {prop.key: prop.value}, types=declared  # type: ignore[dict-item]
        )
    except FrontmatterPatchError:
        return _copy_entry_lines(text, existing, prop)


def _copy_entry_lines(text: str, existing: ParsedNote, prop: NoteProperty) -> str:
    """Replace ``prop.key`` in ``text`` with its frontmatter lines from ``existing``.

    The result must read back the same value from the same raw text, otherwise
    ``FrontmatterPatchError("verification_failed")``.
    """
    lines = _entry_lines(existing.parts.yaml_text or "", prop.key)
    parts = split_note(patch_frontmatter(text, {prop.key: DELETE}, types={}))
    if lines is None or parts.yaml_text is None:
        raise FrontmatterPatchError("verification_failed", prop.key)
    yaml_text = parts.yaml_text
    if yaml_text and not yaml_text.endswith(YAML_LINE_ENDS):
        yaml_text += "\n"
    if not lines.endswith(YAML_LINE_ENDS):
        lines += "\n"
    result = join_note(dataclasses.replace(parts, yaml_text=yaml_text + lines))
    carried = parse_note(result).get(prop.key)
    if carried is None or (carried.raw, carried.value) != (prop.raw, prop.value):
        raise FrontmatterPatchError("verification_failed", prop.key)
    return result


def _entry_lines(yaml_text: str, key: str) -> str | None:
    """The lines of top-level ``key``: from its key line to the next key's line.

    Keys of the (already validated) block mapping start at column 0, so the
    start of a key node is the start of its line.
    """
    root = yaml.compose(yaml_text, Loader=YAML_LOADER)
    if not isinstance(root, yaml.MappingNode):
        return None
    starts = [key_node.start_mark.index for key_node, _ in root.value]
    for index, (key_node, _) in enumerate(root.value):
        if _nfc(str(key_node.value)) != key or key_node.start_mark.column != 0:
            continue
        end = starts[index + 1] if index + 1 < len(starts) else len(yaml_text)
        return yaml_text[starts[index] : end]
    return None


def _parse_existing(current: _Current) -> ParsedNote | None:
    if current.data is None:
        return None
    try:
        return parse_note(decode_note(current.data))
    except NoteEncodingError:
        return None


# --- step 8: atomic replace -----------------------------------------------------------


def _temp_path(folder: Path) -> Path:
    token = secrets.token_hex(TEMP_TOKEN_BYTES)
    return folder / f"{TEMP_FILE_PREFIX}{token}{TEMP_FILE_SUFFIX}"


def _write_exclusive_directly(target: Path, data: bytes, mode: int) -> None:
    """Exclusive creation on a mount without hard links (02 6.3)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(target, flags, mode)
    try:
        os.fchmod(fd, mode)
        _write_all(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def store_atomically(
    target: Path, data: bytes, mode: int | None, exclusive: bool
) -> None:
    """Temp file in the same folder, fsync, then replace or link (02 6.3 step 8).

    The temp file is ``.lsb-<16 hex>.tmp`` opened with ``O_CREAT|O_EXCL|
    O_NOFOLLOW``. A crash before the swap leaves the old file untouched. The mode
    is the existing file's, ``0644`` for a new one. Missing folders are created.
    ``exclusive`` uses ``os.link()``: an existing target raises ``FileExistsError``.
    """
    folder = target.parent
    os.makedirs(folder, mode=NEW_DIR_MODE, exist_ok=True)
    file_mode = mode if mode is not None else NEW_FILE_MODE
    temp = _temp_path(folder)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, file_mode)
    try:
        try:
            os.fchmod(fd, file_mode)
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        if exclusive:
            _link_exclusive(temp, target, data, file_mode)
        else:
            os.replace(temp, target)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp)
    _fsync_directory(folder)


def _link_exclusive(temp: Path, target: Path, data: bytes, mode: int) -> None:
    try:
        os.link(temp, target, follow_symlinks=False)
    except FileExistsError:
        raise
    except OSError as error:
        if error.errno not in NO_LINK_ERRNOS:
            raise
        _write_exclusive_directly(target, data, mode)


__all__ = [
    "BatchClosedError",
    "CanvasInvalidError",
    "IfMatchRequiredError",
    "IndexNotReadyError",
    "NameConflictError",
    "NoteExistsError",
    "Notifier",
    "PathLocks",
    "SequenceExhaustedError",
    "SequenceScope",
    "SnapshotFailedError",
    "VaultWriteError",
    "VaultWriter",
    "WriteBatch",
    "WriteConflictError",
    "WriteResult",
    "store_atomically",
]
