"""Fakes and helpers for tests of the supervisor, the jobs and the workers.

The worker cards reuse these:

- ``FakeWorker``: a worker whose ticks and runs are scripted and recorded;
  ``gate`` holds its runs until the test opens it.
- ``make_job``: a ``Job`` with test defaults.
- ``EventRecorder``: a ``publish`` callable that keeps every hub event.
- ``running_supervisor``: a supervisor whose job thread runs for a ``with`` block
  (no tick loop: call ``run_tick`` to tick).
- ``run_tick``, ``wait_for_job``, ``wait_idle``: one tick, one finished job,
  an empty queue, each failing the test instead of hanging.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

from backend.core.guardrails import WriteOrigin
from backend.workers.jobs import (
    PRIORITY_HUMAN,
    Job,
    JobHandle,
    JobKind,
    JobOutcome,
    JobService,
)
from backend.workers.supervisor import JobContext, Tick, WorkerSupervisor

WAIT_TIMEOUT_S = 5.0
"""How long a helper waits before it fails the test."""
FAST_RECHECK_S = 0.01

JobHandler = Callable[[Job, JobContext], JobOutcome]
TickPlan = Callable[[Tick], Sequence[Job]]


def make_job(
    kind: JobKind = "knowledge_sync",
    key: str = "",
    *,
    origin: WriteOrigin = WriteOrigin.HUMAN_TRIGGERED,
    priority: int = PRIORITY_HUMAN,
    payload: Mapping[str, object] | None = None,
) -> Job:
    return Job(
        kind=kind,
        key=key,
        origin=origin,
        priority=priority,
        payload=dict(payload or {}),
    )


def succeed_with_key(job: Job, context: JobContext) -> JobOutcome:
    """The default handler: succeed with ``{"key": job.key}``."""
    return JobOutcome.succeeded({"key": job.key})


@dataclass(eq=False)
class FakeWorker:
    """A worker for tests. ``runs`` and ``ticks`` record what the supervisor did.

    ``gate`` (when set) makes every run wait for it; ``running`` is set while a
    run waits there. ``tick_jobs`` returns the jobs of one tick.
    """

    name: str
    kinds: Collection[str]
    handler: JobHandler = succeed_with_key
    tick_jobs: TickPlan | None = None
    is_enabled: bool = True
    gate: threading.Event | None = None
    running: threading.Event = field(default_factory=threading.Event)
    runs: list[Job] = field(default_factory=list)
    ticks: list[Tick] = field(default_factory=list)
    contexts: list[JobContext] = field(default_factory=list)

    def enabled(self) -> bool:
        return self.is_enabled

    def on_tick(self, tick: Tick) -> Sequence[Job]:
        self.ticks.append(tick)
        return self.tick_jobs(tick) if self.tick_jobs is not None else ()

    def run(self, job: Job, context: JobContext) -> JobOutcome:
        self.runs.append(job)
        self.contexts.append(context)
        if self.gate is not None:
            self.running.set()
            if not self.gate.wait(WAIT_TIMEOUT_S):
                raise TimeoutError("the test never opened the gate")
        return self.handler(job, context)


@dataclass
class EventRecorder:
    """A ``publish(type, data)`` stand-in for ``EventHub.publish``."""

    events: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __call__(self, event_type: str, data: Mapping[str, object]) -> None:
        with self._lock:
            self.events.append((event_type, dict(data)))

    def jobs(self) -> list[dict[str, object]]:
        """The ``job`` objects of the recorded ``job.updated`` events."""
        with self._lock:
            return [
                data["job"]  # type: ignore[misc]
                for event_type, data in self.events
                if event_type == "job.updated"
            ]


def always() -> bool:
    return True


def make_supervisor(
    jobs: JobService | None = None,
    *,
    can_run: Callable[[], bool] = always,
    writes_healthy: Callable[[], bool] = always,
    tick_interval_s: float = 60.0,
    recheck_interval_s: float = FAST_RECHECK_S,
) -> WorkerSupervisor:
    return WorkerSupervisor(
        jobs if jobs is not None else JobService(),
        can_run=can_run,
        writes_healthy=writes_healthy,
        tick_interval_s=tick_interval_s,
        recheck_interval_s=recheck_interval_s,
    )


@contextmanager
def running_supervisor(supervisor: WorkerSupervisor) -> Iterator[WorkerSupervisor]:
    """Run the job thread for the block; stop it (with a short grace) after."""
    supervisor.start_runner()
    try:
        yield supervisor
    finally:
        supervisor.stop_runner(WAIT_TIMEOUT_S)


def run_tick(supervisor: WorkerSupervisor) -> Tick:
    """One tick now; fails when the supervisor is paused or closed."""
    tick = supervisor.run_tick()
    assert tick is not None, "the supervisor did not tick (paused or closed)"
    return tick


def wait_for_job(
    jobs: JobService, job_id: str, timeout_s: float = WAIT_TIMEOUT_S
) -> JobHandle:
    """The finished handle of a recorded (priority 0) job."""
    handle = jobs.wait(job_id, timeout_s)
    assert handle is not None, f"job {job_id} did not finish in {timeout_s} s"
    return handle


def wait_idle(supervisor: WorkerSupervisor, timeout_s: float = WAIT_TIMEOUT_S) -> None:
    """Wait until the queue is empty and no job runs."""
    assert supervisor.wait_idle(timeout_s), f"jobs still pending after {timeout_s} s"
