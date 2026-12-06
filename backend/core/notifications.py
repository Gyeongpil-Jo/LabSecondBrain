"""Notifications: storage, de-duplication, actions and events (docs 03 chapter 8).

Rows live in the ``notifications`` table of ``app.sqlite`` on the state volume,
never in the vault or Git (D-11). ``notify`` de-duplicates by ``dedupe_key``
(SHA-256 of type, path and fingerprint joined by newlines): an open row only
counts up, a dismissed row stays silent, a resolved row makes room for a new one.

The stored action is fixed by the server from the kind table of 8.2 and never
leaves the server: responses carry ``actions`` (``confirm``/``dismiss``) only.
``confirm`` queues the stored job as ``human_triggered`` with priority 0 through
the job submitter, except ``generated_blocked``, whose "take the new one" runs
``WriteBatch.adopt_pending`` right away as ``human_edit`` ``api:pending.adopt``.

Collaborators of later cards plug in through setters: ``set_job_submitter``
(the supervisor's ``submit``), ``set_action_check`` (a worker's pre-check that
names an unwaivable condition) and ``job_finished`` (a queued job ended).
"""

from __future__ import annotations

import builtins
import hashlib
import json
import logging
import sqlite3
import threading
import unicodedata
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, Protocol, get_args

from starlette.concurrency import run_in_threadpool

from backend.app_context import NOTIFICATIONS
from backend.core.clock import now_local
from backend.core.guardrails import WriteOp, WriteOrigin
from backend.core.vault_state import PendingNotFoundError, PendingStore, StateLayout
from backend.core.vault_writer import IfMatchRequiredError, VaultWriter
from backend.plugin_api import JsonValue

if TYPE_CHECKING:
    from backend.app_context import AppContext

logger = logging.getLogger(__name__)

Severity = Literal["info", "warning", "error"]
NotificationState = Literal["open", "resolved", "dismissed"]
StateFilter = Literal["open", "resolved", "dismissed", "all"]

STATE_OPEN: Final = "open"
STATE_RESOLVED: Final = "resolved"
STATE_DISMISSED: Final = "dismissed"
STATE_ALL: Final = "all"

EVENT_CREATED: Final = "notification.created"
EVENT_UPDATED: Final = "notification.updated"
EVENT_CLOSED: Final = "notification.closed"

ACTION_CONFIRM: Final = "confirm"
ACTION_DISMISS: Final = "dismiss"

ACTION_ANALYZE: Final = "analyze"
ACTION_PPT_IMPORT: Final = "ppt_import"
ACTION_TRACK_B: Final = "track_b"
ACTION_ADOPT_PENDING: Final = "adopt_pending"

WAIVE_ARG: Final = "waive"
PENDING_ID_PARAM: Final = "pending_id"

CONFIRM_ORIGIN: Final = WriteOrigin.HUMAN_TRIGGERED
CONFIRM_PRIORITY: Final = 0
ADOPT_ORIGIN: Final = WriteOrigin.HUMAN_EDIT
ADOPT_ORIGIN_DETAIL: Final = "api:pending.adopt"
JOB_SUCCEEDED: Final = "succeeded"

REASON_WORKERS_UNAVAILABLE: Final = "workers_unavailable"
"""``ConfirmResult.reason`` when no job submitter is wired yet."""

DEFAULT_LIST_LIMIT: Final = 100
MAX_LIST_LIMIT: Final = 500
UPDATE_EVENT_INTERVAL: Final = timedelta(seconds=60)
CLOSED_RETENTION_DAYS: Final = 30
DEDUPE_SEPARATOR: Final = "\n"
UTF8: Final = "utf-8"

_COLUMNS: Final = (
    "id, type, severity, state, path, params_json, action_json, count, "
    "created_at, updated_at, closed_at"
)


# --- the kind table (8.2) -------------------------------------------------------------


@dataclass(frozen=True)
class NotificationKind:
    """Severity and stored action of one ``type``; ``waive`` goes into ``args``."""

    severity: Severity
    action_kind: str | None = None
    waive: tuple[str, ...] = ()


NOTIFICATION_KINDS: Final[Mapping[str, NotificationKind]] = {
    "analysis_needs_path": NotificationKind("warning", ACTION_ANALYZE),
    "analysis_missing_conditions": NotificationKind(
        "warning", ACTION_ANALYZE, ("missing_conditions",)
    ),
    "analysis_overwrite": NotificationKind("warning", ACTION_ANALYZE, ("overwrite",)),
    "analysis_path_invalid": NotificationKind("warning"),
    "analysis_failed": NotificationKind("error", ACTION_ANALYZE),
    "plugin_untrusted": NotificationKind("warning"),
    "ppt_failed": NotificationKind("error", ACTION_PPT_IMPORT),
    "ppt_render_failed": NotificationKind("warning", ACTION_PPT_IMPORT),
    "ppt_watch_unavailable": NotificationKind("warning"),
    "track_b_incomplete": NotificationKind("warning", ACTION_TRACK_B),
    "generated_blocked": NotificationKind("warning", ACTION_ADOPT_PENDING),
    "writes_suspended": NotificationKind("error"),
    "snapshot_failed": NotificationKind("error"),
    "batch_commit_failed": NotificationKind("error"),
    "profile_invalid": NotificationKind("warning"),
    "audit_ready": NotificationKind("info"),
}
GENERATED_BLOCKED: Final = "generated_blocked"


# --- records ------------------------------------------------------------------------


@dataclass(frozen=True)
class NotificationAction:
    """The job ``confirm`` runs: ``(kind, key)`` of docs 03 1.1 and its payload."""

    kind: str
    key: str = ""
    args: Mapping[str, JsonValue] = field(default_factory=dict)

    def to_json(self) -> str:
        payload = {"kind": self.kind, "key": self.key, "args": dict(self.args)}
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> NotificationAction:
        data = json.loads(text)
        return cls(kind=data["kind"], key=data.get("key", ""), args=data["args"])


@dataclass(frozen=True)
class Notification:
    """One row; ``to_dict`` is the response shape of docs 03 8.3."""

    id: str
    type: str
    severity: str
    state: str
    path: str | None
    params: Mapping[str, JsonValue]
    action: NotificationAction | None
    count: int
    created_at: str
    updated_at: str
    closed_at: str | None

    @property
    def actions(self) -> list[str]:
        if self.action is None:
            return [ACTION_DISMISS]
        return [ACTION_CONFIRM, ACTION_DISMISS]

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "type": self.type,
            "severity": self.severity,
            "state": self.state,
            "path": self.path,
            "params": dict(self.params),
            "actions": self.actions,
            "count": self.count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class ConfirmResult:
    """``executed``: the action ran or was queued; ``reason``: why it was not."""

    executed: bool
    job_id: str | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {"executed": self.executed, "job_id": self.job_id, "reason": self.reason}


@dataclass(frozen=True)
class NotificationEvent:
    """``type`` and ``data`` exactly as ``/ws/events`` sends them (05 chapter 4)."""

    type: str
    data: Mapping[str, object]


# --- collaborators ------------------------------------------------------------------


class SubmittedJob(Protocol):
    """The part of ``JobHandle`` (03 1.1) this service reads."""

    @property
    def id(self) -> str: ...


class JobSubmitter(Protocol):
    """Queues one job: ``WorkerSupervisor.submit(Job(kind, key, origin, ...))``.

    ``None`` when no worker can take the job (none runs the kind, or stopping).
    """

    def __call__(
        self,
        kind: str,
        key: str,
        payload: Mapping[str, JsonValue],
        *,
        origin: WriteOrigin,
        priority: int,
    ) -> SubmittedJob | None: ...


ActionCheck = Callable[[NotificationAction], str | None]
"""A worker's pre-check: the unwaivable condition that remains, or ``None``."""
EventCallback = Callable[[NotificationEvent], None]
WriterSource = Callable[[], VaultWriter | None]


# --- errors -------------------------------------------------------------------------


class NotificationError(Exception):
    """A refusal of this service; ``code`` and ``details`` go to the API as is."""

    code: str = "notification_error"

    def __init__(self, notification_id: str, **details: object) -> None:
        super().__init__(f"{self.code}: {notification_id}")
        self.notification_id = notification_id
        self.details: dict[str, object] = {"id": notification_id, **details}


class NotificationNotFoundError(NotificationError):
    code = "notification_not_found"


class NotificationClosedError(NotificationError):
    code = "notification_closed"


class NoActionError(NotificationError):
    code = "no_action"


class WritesUnavailableError(NotificationError):
    """Adopting a pending file while the vault has no writer (05 1.7)."""

    code = "writes_suspended"


class NotificationStoreUnavailableError(RuntimeError):
    """``app.sqlite`` does not exist yet (the vault is not ready)."""


# --- helpers ------------------------------------------------------------------------


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _timestamp() -> str:
    return now_local().isoformat()


def dedupe_key(type: str, path: str | None, fingerprint: str) -> str:
    """SHA-256 of ``type``, ``path`` and ``fingerprint`` joined by newlines."""
    joined = DEDUPE_SEPARATOR.join((type, path or "", fingerprint))
    return hashlib.sha256(joined.encode(UTF8)).hexdigest()


def kind_of(type: str) -> NotificationKind:
    kind = NOTIFICATION_KINDS.get(type)
    if kind is None:
        raise ValueError(f"unknown notification type {type!r}")
    return kind


def _default_args(
    type: str, kind: NotificationKind, params: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    if type == GENERATED_BLOCKED:
        pending_id = params.get(PENDING_ID_PARAM)
        if not isinstance(pending_id, str) or not pending_id:
            raise ValueError("generated_blocked needs params.pending_id")
        return {PENDING_ID_PARAM: pending_id}
    if kind.waive:
        return {WAIVE_ARG: list(kind.waive)}
    return {}


def stored_action(
    type: str,
    params: Mapping[str, JsonValue],
    path: str | None,
    action: NotificationAction | None,
) -> NotificationAction | None:
    """The action the kind table gives ``type``; a raiser may set key and args."""
    kind = kind_of(type)
    if kind.action_kind is None:
        if action is not None:
            raise ValueError(f"{type} has no action to confirm")
        return None
    if action is not None and action.kind != kind.action_kind:
        raise ValueError(f"{type} takes the action {kind.action_kind!r}")
    args = _default_args(type, kind, params)
    if action is None:
        return NotificationAction(kind.action_kind, path or "", args)
    return NotificationAction(action.kind, action.key, {**args, **action.args})


def _row_to_notification(row: sqlite3.Row) -> Notification:
    action_json = row["action_json"]
    return Notification(
        id=row["id"],
        type=row["type"],
        severity=row["severity"],
        state=row["state"],
        path=row["path"],
        params=json.loads(row["params_json"]),
        action=(
            NotificationAction.from_json(action_json)
            if action_json is not None
            else None
        ),
        count=row["count"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        closed_at=row["closed_at"],
    )


def _closed_event(notification: Notification) -> NotificationEvent:
    return NotificationEvent(
        EVENT_CLOSED, {"id": notification.id, "state": notification.state}
    )


# --- the service --------------------------------------------------------------------


class NotificationService:
    """``NotificationService`` of docs 03 8.1; thread-safe and synchronous."""

    def __init__(
        self,
        db_path: Path,
        *,
        writer_source: WriterSource | None = None,
        pending: PendingStore | None = None,
    ) -> None:
        self._db_path = db_path
        self._writer_source = writer_source
        self._pending = pending
        self._lock = threading.RLock()
        self._subscribers: list[EventCallback] = []
        self._submitter: JobSubmitter | None = None
        self._checks: dict[str, ActionCheck] = {}
        self._jobs: dict[str, str] = {}
        self._last_update_event: dict[str, datetime] = {}

    # --- lifecycle (registered with lifecycle=True) ---------------------------------

    async def start(self) -> None:
        """Delete closed rows past the retention at start-up (8.1)."""
        await run_in_threadpool(self._purge_at_start)

    async def stop(self) -> None:
        """Nothing to release: every operation opens its own connection."""

    def _purge_at_start(self) -> None:
        try:
            removed = self.purge_closed()
        except NotificationStoreUnavailableError:
            return
        if removed:
            logger.info("removed %d closed notifications", removed)

    # --- wiring ---------------------------------------------------------------------

    def set_job_submitter(self, submitter: JobSubmitter | None) -> None:
        self._submitter = submitter

    def set_action_check(self, action_kind: str, check: ActionCheck | None) -> None:
        with self._lock:
            if check is None:
                self._checks.pop(action_kind, None)
            else:
                self._checks[action_kind] = check

    def subscribe(self, callback: EventCallback) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe() -> None:
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return unsubscribe

    # --- raising --------------------------------------------------------------------

    def notify(
        self,
        type: str,
        params: Mapping[str, JsonValue],
        fingerprint: str,
        *,
        path: str | None = None,
        action: NotificationAction | None = None,
    ) -> Notification | None:
        """Raise or count up a notification; ``None`` when a dismissal holds it."""
        kind = kind_of(type)
        clean_path = _nfc(path) if path is not None else None
        chosen = stored_action(type, params, clean_path, action)
        key = dedupe_key(type, clean_path, fingerprint)
        params_json = json.dumps(dict(params), ensure_ascii=False, sort_keys=True)
        action_json = chosen.to_json() if chosen is not None else None
        with self._lock, self._transaction() as conn:
            existing = self._latest_with_key(conn, key)
            if existing is not None and existing.state == STATE_OPEN:
                notification = self._count_up(conn, existing, params_json, action_json)
                event = self._update_event(notification)
            elif existing is not None and existing.state == STATE_DISMISSED:
                return None
            else:
                notification = self._insert(
                    conn, type, kind.severity, clean_path, params_json, action_json, key
                )
                event = NotificationEvent(EVENT_CREATED, notification.to_dict())
        self._emit(event)
        return notification

    def _latest_with_key(
        self, conn: sqlite3.Connection, key: str
    ) -> Notification | None:
        """The open row of ``key``, else a dismissed one, else ``None``."""
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM notifications WHERE dedupe_key = ? "
            "AND state IN ('open', 'dismissed') "
            "ORDER BY state = 'open' DESC, rowid DESC LIMIT 1",
            (key,),
        ).fetchone()
        return _row_to_notification(row) if row is not None else None

    def _count_up(
        self,
        conn: sqlite3.Connection,
        existing: Notification,
        params_json: str,
        action_json: str | None,
    ) -> Notification:
        conn.execute(
            "UPDATE notifications SET count = count + 1, params_json = ?, "
            "action_json = ?, updated_at = ? WHERE id = ?",
            (params_json, action_json, _timestamp(), existing.id),
        )
        return self._require(conn, existing.id)

    def _insert(
        self,
        conn: sqlite3.Connection,
        type: str,
        severity: str,
        path: str | None,
        params_json: str,
        action_json: str | None,
        key: str,
    ) -> Notification:
        notification_id = uuid.uuid4().hex
        now = _timestamp()
        conn.execute(
            "INSERT INTO notifications (id, type, severity, state, path, params_json, "
            "action_json, dedupe_key, count, created_at, updated_at, closed_at) "
            "VALUES (?, ?, ?, 'open', ?, ?, ?, ?, 1, ?, ?, NULL)",
            (
                notification_id,
                type,
                severity,
                path,
                params_json,
                action_json,
                key,
                now,
                now,
            ),
        )
        return self._require(conn, notification_id)

    def _update_event(self, notification: Notification) -> NotificationEvent | None:
        """``notification.updated`` at most once per ``UPDATE_EVENT_INTERVAL``."""
        now = now_local()
        last = self._last_update_event.get(notification.id)
        if last is not None and now - last < UPDATE_EVENT_INTERVAL:
            return None
        self._last_update_event[notification.id] = now
        return NotificationEvent(EVENT_UPDATED, notification.to_dict())

    # --- reading --------------------------------------------------------------------

    def get(self, notification_id: str) -> Notification:
        with self._lock, self._transaction() as conn:
            return self._require(conn, notification_id)

    def list(
        self,
        *,
        state: str = STATE_OPEN,
        limit: int = DEFAULT_LIST_LIMIT,
        before: str | None = None,
    ) -> builtins.list[Notification]:
        """Newest first; ``before`` is the id of the last row of the previous page."""
        if state not in get_args(StateFilter):
            raise ValueError(f"unknown notification state {state!r}")
        clauses: builtins.list[str] = []
        values: builtins.list[object] = []
        if state != STATE_ALL:
            clauses.append("state = ?")
            values.append(state)
        with self._lock, self._transaction() as conn:
            if before is not None:
                cursor = conn.execute(
                    "SELECT created_at, rowid FROM notifications WHERE id = ?",
                    (before,),
                ).fetchone()
                if cursor is None:
                    return []
                clauses.append("(created_at < ? OR (created_at = ? AND rowid < ?))")
                values.extend((cursor[0], cursor[0], cursor[1]))
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM notifications {where} "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (*values, max(1, min(limit, MAX_LIST_LIMIT))),
            ).fetchall()
        return [_row_to_notification(row) for row in rows]

    def open_count(self) -> int:
        """``Status.open_notifications`` (05 3.1); 0 before ``app.sqlite`` exists."""
        try:
            with self._lock, self._transaction() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM notifications WHERE state = 'open'"
                ).fetchone()
        except NotificationStoreUnavailableError:
            return 0
        return int(row[0])

    # --- actions (8.2) --------------------------------------------------------------

    def confirm(
        self, notification_id: str, *, if_match: str | None = None
    ) -> ConfirmResult:
        """Run the stored action; ``if_match`` is for ``generated_blocked`` only."""
        notification = self._require_open(notification_id)
        action = notification.action
        if action is None:
            raise NoActionError(notification_id)
        if action.kind == ACTION_ADOPT_PENDING:
            return self._adopt_pending(notification, action, if_match)
        return self._queue(notification, action)

    def _require_open(self, notification_id: str) -> Notification:
        notification = self.get(notification_id)
        if notification.state != STATE_OPEN:
            raise NotificationClosedError(notification_id, state=notification.state)
        return notification

    def _queue(
        self, notification: Notification, action: NotificationAction
    ) -> ConfirmResult:
        with self._lock:
            check = self._checks.get(action.kind)
        reason = check(action) if check is not None else None
        if reason is not None:
            return ConfirmResult(executed=False, reason=reason)
        submitter = self._submitter
        if submitter is None:
            return ConfirmResult(executed=False, reason=REASON_WORKERS_UNAVAILABLE)
        with self._lock:  # a fast job's job_finished() waits until it is mapped
            job = submitter(
                action.kind,
                action.key,
                dict(action.args),
                origin=CONFIRM_ORIGIN,
                priority=CONFIRM_PRIORITY,
            )
            if job is None:
                return ConfirmResult(executed=False, reason=REASON_WORKERS_UNAVAILABLE)
            self._jobs[job.id] = notification.id
        return ConfirmResult(executed=True, job_id=job.id)

    def _adopt_pending(
        self,
        notification: Notification,
        action: NotificationAction,
        if_match: str | None,
    ) -> ConfirmResult:
        """ "Take the new one" in place, as the person's own edit (02 chapter 4)."""
        path = notification.path or ""
        if if_match is None:
            raise IfMatchRequiredError(path, WriteOp.OVERWRITE)
        writer = self._writer_source() if self._writer_source is not None else None
        if writer is None:
            raise WritesUnavailableError(notification.id)
        pending_id = str(action.args[PENDING_ID_PARAM])
        with writer.batch(ADOPT_ORIGIN, ADOPT_ORIGIN_DETAIL, f"adopt {path}") as batch:
            batch.adopt_pending(pending_id, if_match=if_match)
        self._close(notification.id, STATE_RESOLVED)
        return ConfirmResult(executed=True)

    def job_finished(self, job_id: str, state: str) -> None:
        """A job queued by ``confirm`` ended; success resolves its notification."""
        with self._lock:
            notification_id = self._jobs.pop(job_id, None)
        if notification_id is not None and state == JOB_SUCCEEDED:
            self._close(notification_id, STATE_RESOLVED)

    def dismiss(self, notification_id: str) -> Notification:
        """Close as ``dismissed``; ``generated_blocked`` also keeps the person's."""
        notification = self.get(notification_id)
        if notification.state != STATE_OPEN:
            return notification
        if notification.type == GENERATED_BLOCKED:
            self._keep_mine(notification)
        return self._close(notification_id, STATE_DISMISSED) or notification

    def _keep_mine(self, notification: Notification) -> None:
        action = notification.action
        if self._pending is None or action is None:
            return
        try:
            self._pending.dismiss(str(action.args[PENDING_ID_PARAM]))
        except PendingNotFoundError:
            logger.info("pending entry of %s is already gone", notification.id)

    def resolve(self, type: str, path: str | None) -> int:
        """Close the open rows of ``(type, path)``: their cause is gone.

        0 before ``app.sqlite`` exists: no row can be open then.
        """
        clean_path = _nfc(path) if path is not None else None
        try:
            with self._lock, self._transaction() as conn:
                rows = conn.execute(
                    "SELECT id FROM notifications WHERE state = 'open' AND type = ? "
                    "AND path IS ?",
                    (type, clean_path),
                ).fetchall()
        except NotificationStoreUnavailableError:
            return 0
        closed = [self._close(row[0], STATE_RESOLVED) for row in rows]
        return sum(1 for item in closed if item is not None)

    def resolve_param(self, type: str, key: str, value: str) -> int:
        """Close the open rows of ``type`` whose ``params[key]`` is ``value``.

        For pathless kinds (``ppt_failed``) whose cause is named in a param; 0 before
        ``app.sqlite`` exists.
        """
        try:
            with self._lock, self._transaction() as conn:
                rows = conn.execute(
                    "SELECT id, params_json FROM notifications "
                    "WHERE state = 'open' AND type = ?",
                    (type,),
                ).fetchall()
        except NotificationStoreUnavailableError:
            return 0
        matching = [row[0] for row in rows if json.loads(row[1]).get(key) == value]
        closed = [self._close(item, STATE_RESOLVED) for item in matching]
        return sum(1 for item in closed if item is not None)

    def _close(self, notification_id: str, state: str) -> Notification | None:
        """Close an open row; ``None`` when it was not open any more."""
        now = _timestamp()
        with self._lock, self._transaction() as conn:
            changed = conn.execute(
                "UPDATE notifications SET state = ?, updated_at = ?, closed_at = ? "
                "WHERE id = ? AND state = 'open'",
                (state, now, now, notification_id),
            ).rowcount
            if not changed:
                return None
            notification = self._require(conn, notification_id)
            self._last_update_event.pop(notification_id, None)
        self._emit(_closed_event(notification))
        return notification

    # --- retention (8.1) ------------------------------------------------------------

    def purge_closed(self, retention_days: int = CLOSED_RETENTION_DAYS) -> int:
        """Delete rows closed more than ``retention_days`` ago."""
        cutoff = now_local() - timedelta(days=retention_days)
        with self._lock, self._transaction() as conn:
            rows = conn.execute(
                "SELECT id, closed_at FROM notifications "
                "WHERE state != 'open' AND closed_at IS NOT NULL"
            ).fetchall()
            expired = [
                (row[0],) for row in rows if datetime.fromisoformat(row[1]) < cutoff
            ]
            conn.executemany("DELETE FROM notifications WHERE id = ?", expired)
        return len(expired)

    # --- storage --------------------------------------------------------------------

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """One connection per operation, committed on success."""
        if not self._db_path.is_file():
            raise NotificationStoreUnavailableError(str(self._db_path))
        with closing(sqlite3.connect(self._db_path)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def _require(self, conn: sqlite3.Connection, notification_id: str) -> Notification:
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM notifications WHERE id = ?", (notification_id,)
        ).fetchone()
        if row is None:
            raise NotificationNotFoundError(notification_id)
        return _row_to_notification(row)

    # --- events ---------------------------------------------------------------------

    def _emit(self, event: NotificationEvent | None) -> None:
        if event is None:
            return
        with self._lock:
            subscribers = builtins.list(self._subscribers)
        for callback in subscribers:
            try:
                callback(event)
            except Exception:  # a subscriber never breaks the raiser
                logger.exception("notification subscriber failed on %s", event.type)


# --- installation -------------------------------------------------------------------


def create_service(ctx: AppContext) -> NotificationService:
    """The service over this app's ``app.sqlite``, publishing to ``/ws/events``."""
    service = NotificationService(
        StateLayout(ctx.settings.state_path).app_db,
        writer_source=lambda: ctx.writer,
        pending=ctx.vault_state.pending,
    )
    service.subscribe(lambda event: ctx.hub.publish(event.type, event.data))
    return service


def register(ctx: AppContext) -> NotificationService:
    """Create the service and register it under ``NOTIFICATIONS``."""
    service = create_service(ctx)
    ctx.services.register(NOTIFICATIONS, service, lifecycle=True)
    return service


def install(ctx: AppContext) -> None:
    """Service installer: register, then let the writer raise through it (02 4)."""
    service = register(ctx)
    if ctx.writer is not None:
        ctx.writer.set_notifier(service)
