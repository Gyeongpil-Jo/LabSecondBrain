"""Job records: what the supervisor runs and what ``/api/jobs`` shows.

Docs 03 1.1 and 05 1.6. A ``Job`` is a request (kind, key, write origin,
priority, payload); a ``JobHandle`` is its record: ``queued``, then ``running``,
then one of ``succeeded``, ``failed`` or ``suspended``.

``JobService`` keeps the records in memory only (05 1.6: the most recent 200,
gone after a restart; the vault files hold the processing state, D-02). Only jobs
a person waits for (``priority`` 0) are recorded, listed and announced with
``job.updated``; periodic jobs (``priority`` 1) get a handle while they are queued
or running and are dropped when they end (03 1.1). There is no cancel and no
progress figure: the design reports state changes only.
"""

from __future__ import annotations

import dataclasses
import logging
import secrets
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal, get_args

from backend.api.ws import JOB_UPDATED
from backend.app_context import AppContext, ServiceKey
from backend.core.clock import now_local
from backend.core.guardrails import WriteOrigin

logger = logging.getLogger(__name__)

JobKind = Literal[
    "analyze",
    "ppt_import",
    "ppt_rescan",
    "knowledge_sync",
    "track_b",
    "vault_audit",
    "analysis_scan",
]
JOB_KINDS: Final = frozenset(get_args(JobKind))
JobState = Literal["queued", "running", "succeeded", "failed", "suspended"]
FinalState = Literal["succeeded", "failed", "suspended"]
FINAL_STATES: Final = frozenset(get_args(FinalState))

PRIORITY_HUMAN: Final = 0
"""A person waits for the job: recorded, announced, run first."""
PRIORITY_PERIODIC: Final = 1
"""Ticks and other background work: neither recorded nor announced."""
PRIORITIES: Final = (PRIORITY_HUMAN, PRIORITY_PERIODIC)

HISTORY_LIMIT: Final = 200
JOB_ID_TIME_FORMAT: Final = "%Y%m%dT%H%M%S"
JOB_ID_RANDOM_BYTES: Final = 3  # 6 hex characters
TIMESTAMP_PRECISION: Final = "seconds"

RESULT_OUTCOME_KEY: Final = "outcome"
RESULT_ERROR_CODE_KEY: Final = "error_code"
FAILED_RESULT_OUTCOME: Final = "failed"
DEFAULT_FAILURE_CODE: Final = "job_failed"
DEFAULT_FAILURE_MESSAGE: Final = "The job failed."

Publish = Callable[[str, Mapping[str, object]], None]
"""``EventHub.publish``."""
JobListener = Callable[["JobHandle"], None]


def _timestamp() -> str:
    return now_local().isoformat(timespec=TIMESTAMP_PRECISION)


def _new_job_id() -> str:
    stamp = now_local().strftime(JOB_ID_TIME_FORMAT)
    return f"{stamp}-{secrets.token_hex(JOB_ID_RANDOM_BYTES)}"


# --- requests and outcomes ------------------------------------------------------------


@dataclass(frozen=True)
class Job:
    """A request to run ``kind`` on ``key`` (03 1.1's ``Job``)."""

    kind: JobKind
    key: str
    origin: WriteOrigin
    priority: int = PRIORITY_HUMAN
    payload: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in JOB_KINDS:
            raise ValueError(f"unknown job kind {self.kind!r}")
        if self.priority not in PRIORITIES:
            raise ValueError(f"priority must be one of {PRIORITIES}")
        if not isinstance(self.origin, WriteOrigin):
            raise ValueError("origin must be a WriteOrigin")

    @property
    def identity(self) -> tuple[str, str]:
        """``(kind, key)``: equal identities are one job in the queue."""
        return (self.kind, self.key)


@dataclass(frozen=True)
class JobError:
    """Why a job ``failed`` or was ``suspended``."""

    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


class JobFailedError(Exception):
    """Raised by a worker to end its job ``failed`` with ``code``."""

    def __init__(self, code: str, message: str = DEFAULT_FAILURE_MESSAGE) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class JobOutcome:
    """How a run ended; workers build it with the three constructors."""

    state: FinalState
    result: Mapping[str, object] | None = None
    batch_ids: tuple[str, ...] = ()
    error: JobError | None = None

    @classmethod
    def succeeded(
        cls, result: Mapping[str, object] | None, batch_ids: Sequence[str] = ()
    ) -> JobOutcome:
        return cls("succeeded", result, tuple(batch_ids))

    @classmethod
    def failed(
        cls,
        code: str,
        message: str = DEFAULT_FAILURE_MESSAGE,
        *,
        result: Mapping[str, object] | None = None,
        batch_ids: Sequence[str] = (),
    ) -> JobOutcome:
        return cls("failed", result, tuple(batch_ids), JobError(code, message))

    @classmethod
    def suspended(
        cls, code: str, message: str, *, batch_ids: Sequence[str] = ()
    ) -> JobOutcome:
        return cls("suspended", None, tuple(batch_ids), JobError(code, message))

    def settled(self) -> JobOutcome:
        """A result whose ``outcome`` is ``failed`` fails the job (03 1.1)."""
        result = self.result
        if self.state != "succeeded" or result is None:
            return self
        if result.get(RESULT_OUTCOME_KEY) != FAILED_RESULT_OUTCOME:
            return self
        code = result.get(RESULT_ERROR_CODE_KEY)
        error = JobError(
            code if isinstance(code, str) and code else DEFAULT_FAILURE_CODE,
            DEFAULT_FAILURE_MESSAGE,
        )
        return dataclasses.replace(self, state="failed", error=error)


@dataclass(frozen=True)
class JobHandle:
    """The record of one job; ``to_dict()`` is the 05 1.6 ``Job`` object."""

    id: str
    kind: str
    key: str
    state: JobState
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    batch_ids: tuple[str, ...] = ()
    result: Mapping[str, object] | None = None
    error: JobError | None = None
    deduplicated: bool = False

    @property
    def finished(self) -> bool:
        return self.state in FINAL_STATES

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "key": self.key,
            "state": self.state,
            "deduplicated": self.deduplicated,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "batch_ids": list(self.batch_ids),
            "result": dict(self.result) if self.result is not None else None,
            "error": self.error.to_dict() if self.error is not None else None,
        }


class UnknownJobError(KeyError):
    def __init__(self, job_id: str) -> None:
        super().__init__(job_id)
        self.job_id = job_id


# --- the service ----------------------------------------------------------------------


@dataclass
class _Record:
    handle: JobHandle
    recorded: bool


class JobService:
    """In-memory job records with ``job.updated`` events (05 1.6).

    Thread-safe. ``publish`` (``EventHub.publish``) and subscribers are called
    after each change of a recorded job, outside the service's lock; they must
    not block.
    """

    def __init__(
        self, publish: Publish | None = None, *, history_limit: int = HISTORY_LIMIT
    ) -> None:
        self._publish = publish
        self._history_limit = history_limit
        self._records: dict[str, _Record] = {}
        self._listeners: list[JobListener] = []
        self._cond = threading.Condition()

    # --- transitions --------------------------------------------------------------

    def create(self, job: Job) -> JobHandle:
        """A ``queued`` handle; recorded when ``job.priority`` is 0."""
        recorded = job.priority == PRIORITY_HUMAN
        with self._cond:
            job_id = self._unused_id()
            handle = JobHandle(
                id=job_id,
                kind=job.kind,
                key=job.key,
                state="queued",
                created_at=_timestamp(),
            )
            self._records[job_id] = _Record(handle, recorded)
            if recorded:
                self._trim_history()
        if recorded:
            self._announce(handle)
        return handle

    def start(self, job_id: str) -> JobHandle:
        """``queued`` to ``running``."""
        return self._update(job_id, state="running", started_at=_timestamp())

    def finish(self, job_id: str, outcome: JobOutcome) -> JobHandle:
        """``running`` (or ``queued``) to the outcome's final state."""
        settled = outcome.settled()
        return self._update(
            job_id,
            state=settled.state,
            finished_at=_timestamp(),
            batch_ids=settled.batch_ids,
            result=dict(settled.result) if settled.result is not None else None,
            error=settled.error,
        )

    def discard(self, job_id: str) -> None:
        """Forget a job that will not run (a dropped periodic job)."""
        with self._cond:
            self._records.pop(job_id, None)
            self._cond.notify_all()

    # --- reading ------------------------------------------------------------------

    def get(self, job_id: str) -> JobHandle | None:
        """A recorded job, or ``None`` (unknown, periodic or past the history)."""
        with self._cond:
            record = self._records.get(job_id)
        return record.handle if record is not None and record.recorded else None

    def list(
        self, *, state: JobState | None = None, kind: JobKind | None = None
    ) -> list[JobHandle]:
        """Recorded jobs, most recent first."""
        with self._cond:
            handles = [r.handle for r in self._records.values() if r.recorded]
        return [
            handle
            for handle in reversed(handles)
            if (state is None or handle.state == state)
            and (kind is None or handle.kind == kind)
        ]

    def wait(self, job_id: str, timeout_s: float) -> JobHandle | None:
        """The finished handle of a recorded job; ``None`` on timeout or unknown."""

        def settled() -> bool:
            record = self._records.get(job_id)
            return record is None or record.handle.finished

        with self._cond:
            self._cond.wait_for(settled, timeout_s)
            record = self._records.get(job_id)
        if record is None or not record.recorded or not record.handle.finished:
            return None
        return record.handle

    def subscribe(self, listener: JobListener) -> Callable[[], None]:
        """Call ``listener`` after each change of a recorded job.

        Returns the function that unsubscribes it.
        """
        with self._cond:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._cond:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    # --- internals ----------------------------------------------------------------

    def _unused_id(self) -> str:
        job_id = _new_job_id()
        while job_id in self._records:
            job_id = _new_job_id()
        return job_id

    def _trim_history(self) -> None:
        """Drop the oldest finished records past the limit; never unfinished ones."""
        recorded = [r for r in self._records.values() if r.recorded]
        excess = len(recorded) - self._history_limit
        for record in recorded:
            if excess <= 0:
                return
            if record.handle.finished:
                del self._records[record.handle.id]
                excess -= 1

    def _update(self, job_id: str, **changes: object) -> JobHandle:
        with self._cond:
            record = self._records.get(job_id)
            if record is None:
                raise UnknownJobError(job_id)
            handle = dataclasses.replace(record.handle, **changes)  # type: ignore[arg-type]
            if handle.finished and not record.recorded:
                del self._records[job_id]
            else:
                record.handle = handle
            if handle.finished and record.recorded:
                self._trim_history()
            self._cond.notify_all()
        if record.recorded:
            self._announce(handle)
        return handle

    def _announce(self, handle: JobHandle) -> None:
        if self._publish is not None:
            self._publish(JOB_UPDATED, {"job": handle.to_dict()})
        with self._cond:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(handle)
            except Exception:
                logger.exception("job listener failed for %s", handle.id)


JOBS: Final = ServiceKey("jobs", JobService)


def ensure_jobs(ctx: AppContext) -> JobService:
    """The registered ``JobService``; registers one first when there is none."""
    existing = ctx.services.find(JOBS)
    if existing is not None:
        return existing
    service = JobService(ctx.hub.publish)
    ctx.services.register(JOBS, service)
    return service


def install(ctx: AppContext) -> None:
    """Register ``JobService`` under ``JOBS`` (no lifecycle; idempotent)."""
    ensure_jobs(ctx)
