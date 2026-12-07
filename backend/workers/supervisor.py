"""``WorkerSupervisor``: runs every worker inside the app process (docs 03 1).

Workers are not processes. The supervisor owns:

- **the job queue and its thread**: one job at a time, ``priority`` 0 (a person
  waits) before 1 (periodic). A job whose ``(kind, key)`` is already queued is not
  queued again; the caller gets the queued job's handle with ``deduplicated``.
  A person's job replaces a queued periodic job of the same identity.
- **ticks**: an asyncio task asks the workers, in ``TICK_ORDER``, which periodic
  jobs to queue. The first tick after start (and after a profile change) is tick
  0; every ``TICKS_PER_AUDIT_CHECK``-th tick also checks the weekly audit.
- **run conditions**: workers run only while ``can_run()`` holds (vault
  ``initialized``, index ``ready``, an active profile); otherwise every worker is
  ``paused`` and queued jobs wait.
- **suspension** (03 1.2): a job refused with ``writes_suspended`` or a failed
  snapshot ends ``suspended``; periodic jobs are then not queued until
  ``writes_healthy()`` holds again at a tick, which also calls
  ``on_writes_recovered`` (the installed app closes ``writes_suspended``).
- **profile changes** (03 1.3): ticks restart at 0 and every worker with an
  ``on_profile_changed(profile_id)`` method is told.
- **shutdown** (03 1.3): no new jobs, ticks stop, the queue is dropped, the
  running job gets ``grace_s``; after that the child process groups its
  thread started are ended and the job is abandoned.

The worker contract is ``Worker``: a ``name``, the job ``kinds`` it runs,
``enabled()``, ``on_tick(tick)`` returning jobs to queue, and ``run(job,
context)`` returning a ``JobOutcome``. ``run`` happens on the job thread; it may
raise ``JobFailedError``, ``GuardrailViolationError`` or ``SnapshotFailedError``
and the supervisor turns them into the job's end state.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal, Protocol, runtime_checkable

from backend.app_context import WORKERS, AppContext, ServiceKey
from backend.core.clock import now_local
from backend.core.git_manager import SnapshotFailedError
from backend.core.guardrails import GuardrailViolationError
from backend.core.proc import end_tool_process_groups
from backend.workers.jobs import (
    JOB_KINDS,
    PRIORITIES,
    PRIORITY_HUMAN,
    PRIORITY_PERIODIC,
    Job,
    JobFailedError,
    JobHandle,
    JobOutcome,
    JobService,
    ensure_jobs,
)

logger = logging.getLogger(__name__)

TICK_INTERVAL_S: Final = 60.0
RECHECK_INTERVAL_S: Final = 1.0
"""How often a paused supervisor looks at its run conditions again."""
STOP_GRACE_S: Final = 20.0
TICKS_PER_AUDIT_CHECK: Final = 60

WORKER_KNOWLEDGE_LINKER: Final = "knowledge_linker"
WORKER_MEASUREMENT_ANALYZER: Final = "measurement_analyzer"
WORKER_PPT_WATCHER: Final = "ppt_watcher"
WORKER_VAULT_AUDITOR: Final = "vault_auditor"
TICK_ORDER: Final = (
    WORKER_KNOWLEDGE_LINKER,
    WORKER_MEASUREMENT_ANALYZER,
    WORKER_PPT_WATCHER,
    WORKER_VAULT_AUDITOR,
)
"""03 1.1: knowledge sync, analysis scan, PPT folder, weekly audit; others after."""

WRITES_SUSPENDED_CODE: Final = "writes_suspended"
SNAPSHOT_FAILED_CODE: Final = "snapshot_failed"
INTERNAL_CODE: Final = "internal"
WORKER_DISABLED_CODE: Final = "worker_disabled"
INTERNAL_MESSAGE: Final = "Internal error."
SUSPENDED_MESSAGE: Final = "Writes are suspended."
SNAPSHOT_FAILED_MESSAGE: Final = "The safety snapshot before writing failed."
WORKER_DISABLED_MESSAGE: Final = "The worker for this job is disabled."
GUARDRAIL_MESSAGE: Final = "A guardrail refused the write."

READY_VAULT: Final = "initialized"
READY_INDEX: Final = "ready"
HEALTHY: Final = "ok"
PROFILE_HOOK: Final = "on_profile_changed"
"""The optional worker method the supervisor calls after a profile change."""
JOB_THREAD_NAME: Final = "worker-jobs"
TICK_TASK_NAME: Final = "worker-ticks"

WorkerState = Literal["idle", "running", "paused", "disabled"]
Condition = Callable[[], bool]


# --- the worker contract --------------------------------------------------------------


@dataclass(frozen=True)
class Tick:
    """One periodic tick; ``number`` restarts at 0 after start and profile change."""

    number: int
    at: datetime

    @property
    def first(self) -> bool:
        """The start-up tick: every worker does all of its periodic work."""
        return self.number == 0

    @property
    def checks_audit(self) -> bool:
        """The first and every ``TICKS_PER_AUDIT_CHECK``-th tick (03 6.4)."""
        return self.number % TICKS_PER_AUDIT_CHECK == 0


@dataclass(frozen=True)
class JobContext:
    """What a running job gets besides its ``Job``.

    ``submit`` queues follow-up jobs (``ppt_rescan`` queues ``ppt_import``).
    ``should_stop()`` turns true at shutdown: a job may end early between
    independent steps, but finishes a batch it has opened (03 1.3).
    """

    job_id: str
    submit: Callable[[Job], JobHandle]
    stopping: threading.Event

    def should_stop(self) -> bool:
        return self.stopping.is_set()


@runtime_checkable
class Worker(Protocol):
    """A worker the supervisor runs (03 1.1)."""

    @property
    def name(self) -> str: ...

    @property
    def kinds(self) -> Collection[str]: ...

    def enabled(self) -> bool: ...

    def on_tick(self, tick: Tick) -> Sequence[Job]: ...

    def run(self, job: Job, context: JobContext) -> JobOutcome: ...


class BaseWorker:
    """Defaults for a ``Worker``: always enabled, nothing to do on a tick."""

    name: str = ""
    kinds: Collection[str] = ()

    def enabled(self) -> bool:
        return True

    def on_tick(self, tick: Tick) -> Sequence[Job]:
        return ()

    def run(self, job: Job, context: JobContext) -> JobOutcome:
        raise NotImplementedError


@dataclass(frozen=True)
class WorkerStatus:
    """One row of ``Status.workers`` (05 3.1); ``last_error`` is an error code."""

    name: str
    state: WorkerState
    last_run_at: str | None
    last_error: str | None


class SupervisorClosedError(RuntimeError):
    """``submit`` after shutdown began."""

    def __init__(self) -> None:
        super().__init__("the worker supervisor is stopping")


# --- internals ------------------------------------------------------------------------


@dataclass(eq=False)
class _Entry:
    job: Job
    handle: JobHandle
    worker: Worker


@dataclass
class _WorkerRecord:
    worker: Worker
    last_run_at: str | None = None
    last_error: str | None = None


def _always() -> bool:
    return True


def _nothing() -> None:
    return None


def _outcome_of_error(error: Exception) -> JobOutcome:
    """The end state of a run that raised ``error`` (03 1.2)."""
    if isinstance(error, SnapshotFailedError):
        return JobOutcome.suspended(SNAPSHOT_FAILED_CODE, SNAPSHOT_FAILED_MESSAGE)
    if isinstance(error, GuardrailViolationError):
        if error.code == WRITES_SUSPENDED_CODE:
            return JobOutcome.suspended(WRITES_SUSPENDED_CODE, SUSPENDED_MESSAGE)
        return JobOutcome.failed(error.code, GUARDRAIL_MESSAGE)
    if isinstance(error, JobFailedError):
        return JobOutcome.failed(error.code, error.message)
    return JobOutcome.failed(INTERNAL_CODE, INTERNAL_MESSAGE)


# --- the supervisor -------------------------------------------------------------------


class WorkerSupervisor:
    """Queue, job thread, ticks and status of all workers (03 1.1).

    ``start()``/``stop()`` are the lifespan hooks. Tests can drive the parts
    without an event loop: ``start_runner()``, ``run_tick()``, ``wait_idle()``,
    ``stop_runner()``.
    """

    def __init__(
        self,
        jobs: JobService,
        *,
        can_run: Condition = _always,
        writes_healthy: Condition = _always,
        on_writes_recovered: Callable[[], None] = _nothing,
        tick_interval_s: float = TICK_INTERVAL_S,
        recheck_interval_s: float = RECHECK_INTERVAL_S,
    ) -> None:
        self.jobs = jobs
        self._can_run = can_run
        self._writes_healthy = writes_healthy
        self._on_writes_recovered = on_writes_recovered
        self._tick_interval_s = tick_interval_s
        self._recheck_interval_s = recheck_interval_s
        self._cond = threading.Condition()
        self._workers: dict[str, _WorkerRecord] = {}
        self._by_kind: dict[str, Worker] = {}
        self._queues: dict[int, deque[_Entry]] = {p: deque() for p in PRIORITIES}
        self._queued: dict[tuple[str, str], _Entry] = {}
        self._running: _Entry | None = None
        self._tick_count = 0
        self._restart_ticks = False
        self._tick_requested = False
        self._writes_blocked = False
        self._closing = False
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._tick_task: asyncio.Task[None] | None = None

    # --- workers --------------------------------------------------------------------

    def register(self, worker: Worker) -> None:
        """Add a worker; its name and kinds must not be taken."""
        if not isinstance(worker, Worker) or not worker.name:
            raise ValueError("a worker needs a name, kinds, enabled, on_tick and run")
        kinds = set(worker.kinds)
        unknown = kinds - JOB_KINDS
        if unknown:
            raise ValueError(f"unknown job kinds {sorted(unknown)}")
        with self._cond:
            if worker.name in self._workers:
                raise ValueError(f"a worker named {worker.name!r} is registered")
            taken = kinds & self._by_kind.keys()
            if taken:
                raise ValueError(f"job kinds {sorted(taken)} already have a worker")
            self._workers[worker.name] = _WorkerRecord(worker)
            for kind in kinds:
                self._by_kind[kind] = worker

    # --- jobs -----------------------------------------------------------------------

    def submit(self, job: Job) -> JobHandle:
        """Queue ``job`` and return its handle without waiting (05 1.6).

        Raises ``ValueError`` when no worker runs ``job.kind`` and
        ``SupervisorClosedError`` after shutdown began.
        """
        with self._cond:
            if self._closing:
                raise SupervisorClosedError()
            worker = self._by_kind.get(job.kind)
            if worker is None:
                raise ValueError(f"no worker runs {job.kind!r} jobs")
            if job.priority == PRIORITY_PERIODIC and self._writes_blocked:
                return self._refuse_while_suspended(job)
            existing = self._queued.get(job.identity)
            if existing is not None:
                if job.priority >= existing.job.priority:
                    return dataclasses.replace(existing.handle, deduplicated=True)
                self._unqueue(existing)
            entry = _Entry(job, self.jobs.create(job), worker)
            self._queues[job.priority].append(entry)
            self._queued[job.identity] = entry
            self._cond.notify_all()
            return entry.handle

    def queued_count(self) -> int:
        with self._cond:
            return len(self._queued)

    def wait_idle(self, timeout_s: float) -> bool:
        """Wait until nothing is queued or running; ``False`` on timeout."""
        with self._cond:
            return self._cond.wait_for(
                lambda: self._running is None and not self._queued, timeout_s
            )

    def _refuse_while_suspended(self, job: Job) -> JobHandle:
        handle = self.jobs.create(job)
        outcome = JobOutcome.suspended(WRITES_SUSPENDED_CODE, SUSPENDED_MESSAGE)
        return self.jobs.finish(handle.id, outcome)

    def _unqueue(self, entry: _Entry) -> None:
        self._queues[entry.job.priority].remove(entry)
        del self._queued[entry.job.identity]
        self.jobs.discard(entry.handle.id)

    def _drop_queued(self, priorities: Collection[int]) -> None:
        for priority in priorities:
            for entry in list(self._queues[priority]):
                self._unqueue(entry)
        self._cond.notify_all()

    # --- the job thread -------------------------------------------------------------

    def start_runner(self) -> None:
        """Start the job thread (once)."""
        with self._cond:
            if self._thread is not None or self._closing:
                return
            self._thread = threading.Thread(
                target=self._run_jobs, name=JOB_THREAD_NAME, daemon=True
            )
            self._thread.start()

    def stop_runner(self, grace_s: float = STOP_GRACE_S) -> bool:
        """Refuse new jobs, drop the queue, wait ``grace_s`` for the running job.

        Returns ``False`` when the job was still running: the tool process
        groups its thread started are ended (03 1.3, 1.4) and the job is
        abandoned.
        """
        with self._cond:
            self._closing = True
            self._drop_queued(PRIORITIES)
            thread = self._thread
        self._stopping.set()
        if thread is None:
            return True
        thread.join(grace_s)
        if thread.is_alive():
            running = self._running
            ended = end_tool_process_groups(thread_id=thread.ident)
            logger.warning(
                "job %s did not finish within %.0f s and is abandoned"
                " (%d tool process groups ended)",
                running.handle.id if running is not None else "?",
                grace_s,
                ended,
            )
            return False
        return True

    def _next_entry(self) -> _Entry | None:
        """Pop the next job when the supervisor may run; ``None`` otherwise."""
        runnable = self.runnable()
        with self._cond:
            if self._closing:
                return None
            if runnable:
                for priority in PRIORITIES:
                    queue = self._queues[priority]
                    if queue:
                        entry = queue.popleft()
                        del self._queued[entry.job.identity]
                        self._running = entry
                        return entry
            self._cond.wait(self._recheck_interval_s)
            return None

    def _run_jobs(self) -> None:
        while not self._closing:
            entry = self._next_entry()
            if entry is None:
                continue
            try:
                self._execute(entry)
            finally:
                with self._cond:
                    self._running = None
                    self._cond.notify_all()

    def _execute(self, entry: _Entry) -> None:
        job_id = entry.handle.id
        self.jobs.start(job_id)
        outcome = self._run_worker(entry)
        finished = self.jobs.finish(job_id, outcome)
        with self._cond:
            record = self._workers[entry.worker.name]
            record.last_run_at = finished.finished_at
            record.last_error = finished.error.code if finished.error else None
            if finished.state == "suspended":
                self._writes_blocked = True
                self._drop_queued((PRIORITY_PERIODIC,))

    def _run_worker(self, entry: _Entry) -> JobOutcome:
        worker = entry.worker
        if not worker.enabled():
            return JobOutcome.failed(WORKER_DISABLED_CODE, WORKER_DISABLED_MESSAGE)
        context = JobContext(entry.handle.id, self.submit, self._stopping)
        try:
            return worker.run(entry.job, context)
        except Exception as error:
            if not isinstance(
                error,
                SnapshotFailedError | GuardrailViolationError | JobFailedError,
            ):
                logger.exception("job %s (%s) failed", entry.handle.id, entry.job.kind)
            return _outcome_of_error(error)

    # --- conditions and status ------------------------------------------------------

    def runnable(self) -> bool:
        """Vault initialized, index ready and a profile active (03 1.1)."""
        try:
            return bool(self._can_run())
        except Exception:
            logger.exception("worker run condition check failed")
            return False

    def writes_healthy(self) -> bool:
        """The vault takes agent writes again (03 1.2)."""
        try:
            return bool(self._writes_healthy())
        except Exception:
            logger.exception("vault write health check failed")
            return False

    def status(self) -> list[WorkerStatus]:
        """``{name, state, last_run_at, last_error}`` per worker (03 1.1)."""
        runnable = self.runnable()
        with self._cond:
            records = list(self._workers.values())
            running = self._running.worker.name if self._running else None
        return [self._status_of(record, runnable, running) for record in records]

    @staticmethod
    def _status_of(
        record: _WorkerRecord, runnable: bool, running: str | None
    ) -> WorkerStatus:
        worker = record.worker
        state: WorkerState
        if not worker.enabled():
            state = "disabled"
        elif worker.name == running:
            state = "running"
        elif not runnable:
            state = "paused"
        else:
            state = "idle"
        return WorkerStatus(worker.name, state, record.last_run_at, record.last_error)

    # --- ticks ----------------------------------------------------------------------

    def run_tick(self) -> Tick | None:
        """Ask every enabled worker for its periodic jobs and queue them.

        Returns ``None`` (and does nothing) while paused or stopping. While
        writes are suspended the tick only checks whether they recovered.
        """
        if self._closing or not self.runnable():
            return None
        tick = self._next_tick()
        if not self._writes_recovered():
            return tick
        for record in self._tick_order():
            if self._closing:
                break
            self._tick_worker(record, tick)
        return tick

    def _next_tick(self) -> Tick:
        with self._cond:
            if self._restart_ticks:
                self._tick_count = 0
                self._restart_ticks = False
            number = self._tick_count
            self._tick_count += 1
        return Tick(number, now_local())

    def _writes_recovered(self) -> bool:
        with self._cond:
            blocked = self._writes_blocked
        if not blocked:
            return True
        if not self.writes_healthy():
            return False
        with self._cond:
            self._writes_blocked = False
        self._announce_recovery()
        return True

    def _announce_recovery(self) -> None:
        """Let the suspension's notification close (02 7.5); never stops a tick."""
        try:
            self._on_writes_recovered()
        except Exception:
            logger.exception("handling the recovery of vault writes failed")

    def _tick_order(self) -> list[_WorkerRecord]:
        with self._cond:
            records = list(self._workers.values())

        def position(index_and_record: tuple[int, _WorkerRecord]) -> int:
            index, record = index_and_record
            name = record.worker.name
            if name in TICK_ORDER:
                return TICK_ORDER.index(name)
            return len(TICK_ORDER) + index

        return [record for _, record in sorted(enumerate(records), key=position)]

    def _tick_worker(self, record: _WorkerRecord, tick: Tick) -> None:
        worker = record.worker
        if not worker.enabled():
            return
        try:
            jobs = list(worker.on_tick(tick))
        except Exception:
            logger.exception("tick %d of worker %s failed", tick.number, worker.name)
            with self._cond:
                record.last_error = INTERNAL_CODE
            return
        for job in jobs:
            try:
                self.submit(job)
            except SupervisorClosedError:
                return
            except ValueError:
                logger.exception("worker %s returned an unusable job", worker.name)

    def request_tick(self) -> None:
        """Tick as soon as the supervisor may run, without waiting the interval."""
        with self._cond:
            self._tick_requested = True
        self._wake_tick_loop()

    def on_profile_changed(self, profile_id: str | None = None) -> None:
        """03 1.3: drop queued periodic jobs, tell the workers, rerun tick 0.

        Every registered worker that has ``on_profile_changed(profile_id)``
        gets it (the analyzer forgets its failures there). The running job
        finishes with the profile snapshot it started with.
        """
        logger.info("active profile changed to %s; ticks restart", profile_id)
        with self._cond:
            self._drop_queued((PRIORITY_PERIODIC,))
            self._restart_ticks = True
            self._tick_requested = True
            workers = [record.worker for record in self._workers.values()]
        for worker in workers:
            self._tell_profile_changed(worker, profile_id)
        self._wake_tick_loop()

    @staticmethod
    def _tell_profile_changed(worker: Worker, profile_id: str | None) -> None:
        """A worker's own hook; one that raises is logged and does not stop others."""
        hook = getattr(worker, PROFILE_HOOK, None)
        if not callable(hook):
            return
        try:
            hook(profile_id)
        except Exception:
            logger.exception("worker %s did not follow the profile change", worker.name)

    def _wake_tick_loop(self) -> None:
        loop, wake = self._loop, self._wake
        if loop is None or wake is None:
            return
        with contextlib.suppress(RuntimeError):  # the loop has closed
            loop.call_soon_threadsafe(wake.set)

    def _tick_due(self, next_due: float) -> bool:
        if not self.runnable():
            return False
        with self._cond:
            requested = self._tick_requested
            self._tick_requested = False
        return requested or time.monotonic() >= next_due

    async def _tick_loop(self) -> None:
        wake = self._wake
        assert wake is not None
        next_due = time.monotonic()
        while True:
            if self._tick_due(next_due):
                await asyncio.to_thread(self.run_tick)
                next_due = time.monotonic() + self._tick_interval_s
            remaining = next_due - time.monotonic()
            timeout = (
                min(remaining, self._recheck_interval_s)
                if remaining > 0
                else self._recheck_interval_s
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout)
            wake.clear()

    # --- lifespan -------------------------------------------------------------------

    async def start(self) -> None:
        """Start the job thread and the tick task (the first tick runs at once)."""
        self.start_runner()
        if self._tick_task is not None:
            return
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._tick_task = asyncio.create_task(self._tick_loop(), name=TICK_TASK_NAME)

    async def stop(self, grace_s: float = STOP_GRACE_S) -> None:
        """Stop ticks, refuse jobs, wait up to ``grace_s`` for the running job."""
        with self._cond:
            self._closing = True
        task, self._tick_task = self._tick_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._loop = None
        self._wake = None
        await asyncio.to_thread(self.stop_runner, grace_s)


SUPERVISOR: Final = ServiceKey(WORKERS.name, WorkerSupervisor)
"""Typed lookup of the supervisor registered under ``WORKERS``."""


# --- installation ---------------------------------------------------------------------


def workers_can_run(ctx: AppContext) -> bool:
    """Vault ``initialized``, index ``ready`` and an active profile (03 1.1).

    ``index_ready`` is cleared before a profile change's rebuild thread starts,
    so it closes the gap in which ``Indexer.status`` still says ``ready``.
    """
    indexer = ctx.indexer
    return (
        ctx.vault_state.condition == READY_VAULT
        and indexer is not None
        and ctx.index_ready.is_set()
        and indexer.status == READY_INDEX
        and ctx.registry.active_id() is not None
    )


def vault_writes_healthy(ctx: AppContext) -> bool:
    """``VaultStatus`` is normal again: vault, Git, audit and policy (03 1.2)."""
    status = ctx.status()
    return (
        status.vault == READY_VAULT
        and status.git == HEALTHY
        and status.audit == HEALTHY
        and status.policy == HEALTHY
    )


def resolve_recovered_suspension(ctx: AppContext) -> None:
    """Close ``writes_suspended`` once the writer takes agent writes (02 7.5)."""
    writer = ctx.writer
    if writer is not None:
        writer.resolve_suspension_if_recovered()


def install(ctx: AppContext) -> None:
    """Register ``JobService`` (``JOBS``) and the supervisor (``WORKERS``).

    The supervisor follows ``ctx.apply_profile_change()`` (03 1.3) and closes
    ``writes_suspended`` at the tick that sees writes healthy again (03 1.2).
    """
    jobs = ensure_jobs(ctx)
    supervisor = WorkerSupervisor(
        jobs,
        can_run=lambda: workers_can_run(ctx),
        writes_healthy=lambda: vault_writes_healthy(ctx),
        on_writes_recovered=lambda: resolve_recovered_suspension(ctx),
    )
    ctx.services.register(WORKERS, supervisor, lifecycle=True)

    def follow_profile_change() -> None:
        supervisor.on_profile_changed(ctx.registry.active_id())

    ctx.add_profile_listener(follow_profile_change)


__all__ = [
    "PRIORITY_HUMAN",
    "PRIORITY_PERIODIC",
    "SUPERVISOR",
    "BaseWorker",
    "JobContext",
    "SupervisorClosedError",
    "Tick",
    "Worker",
    "WorkerStatus",
    "WorkerSupervisor",
    "install",
]
