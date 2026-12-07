"""``WorkerSupervisor``: queue, ticks, status, suspension and shutdown (docs 03 1)."""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from backend.app_context import WORKERS, AppContext, ManagedService
from backend.core.git_manager import SnapshotFailedError
from backend.core.guardrails import (
    WriteIntent,
    WriteOp,
    WriteOrigin,
    violation,
    writes_suspended_error,
)
from backend.core.proc import run_tool, running_tool_groups
from backend.tests.conftest import BUILTIN_PROFILE_ID, CLONE_PROFILE_ID
from backend.tests.test_vault_writer import RecordingNotifier
from backend.tests.worker_fakes import (
    WAIT_TIMEOUT_S,
    EventRecorder,
    FakeWorker,
    make_job,
    make_supervisor,
    run_tick,
    running_supervisor,
    wait_for_job,
    wait_idle,
)
from backend.workers import supervisor as supervisor_module
from backend.workers.jobs import (
    JOBS,
    PRIORITY_PERIODIC,
    Job,
    JobFailedError,
    JobOutcome,
    JobService,
)
from backend.workers.supervisor import (
    SUPERVISOR,
    TICKS_PER_AUDIT_CHECK,
    WORKER_KNOWLEDGE_LINKER,
    WORKER_MEASUREMENT_ANALYZER,
    WORKER_PPT_WATCHER,
    WORKER_VAULT_AUDITOR,
    JobContext,
    SupervisorClosedError,
    Tick,
    WorkerSupervisor,
    install,
    workers_can_run,
)

INTENT = WriteIntent(
    origin=WriteOrigin.AGENT,
    origin_detail="worker:knowledge_linker",
    op=WriteOp.OVERWRITE,
    path="50_PPT_Knowledge/deck.md",
)
SHORT_GRACE_S = 0.1


def _periodic(kind: str = "knowledge_sync", key: str = "") -> Job:
    return make_job(kind, key, origin=WriteOrigin.AGENT, priority=PRIORITY_PERIODIC)  # type: ignore[arg-type]


def _raising(error: Exception) -> Callable[[Job, JobContext], JobOutcome]:
    def handler(job: Job, context: JobContext) -> JobOutcome:
        raise error

    return handler


def _wait_until(
    predicate: Callable[[], bool], timeout_s: float = WAIT_TIMEOUT_S
) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


def _process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def jobs() -> JobService:
    return JobService()


# --- running jobs -----------------------------------------------------------------


def test_submit_runs_job_on_its_worker_and_records_result(jobs: JobService) -> None:
    worker = FakeWorker("knowledge_linker", {"knowledge_sync"})
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        handle = supervisor.submit(make_job("knowledge_sync", "deck.pptx"))
        finished = wait_for_job(jobs, handle.id)

    assert handle.state == "queued"
    assert finished.state == "succeeded"
    assert finished.result == {"key": "deck.pptx"}
    assert [job.key for job in worker.runs] == ["deck.pptx"]
    assert worker.contexts[0].job_id == handle.id


def test_job_batch_ids_reach_the_record(jobs: JobService) -> None:
    worker = FakeWorker(
        "vault_auditor",
        {"vault_audit"},
        handler=lambda job, ctx: JobOutcome.succeeded({"written": True}, ["b-1"]),
    )
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        handle = supervisor.submit(make_job("vault_audit", "2026-10-06"))
        finished = wait_for_job(jobs, handle.id)

    assert finished.batch_ids == ("b-1",)


def test_priority_zero_job_runs_before_queued_periodic_jobs(jobs: JobService) -> None:
    gate = threading.Event()
    blocker = FakeWorker("ppt_watcher", {"ppt_rescan"}, gate=gate)
    worker = FakeWorker("knowledge_linker", {"knowledge_sync", "track_b"})
    supervisor = make_supervisor(jobs)
    supervisor.register(blocker)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        supervisor.submit(make_job("ppt_rescan"))
        assert blocker.running.wait(WAIT_TIMEOUT_S)
        supervisor.submit(_periodic("knowledge_sync", "a"))
        supervisor.submit(_periodic("knowledge_sync", "b"))
        supervisor.submit(make_job("track_b", "c"))
        gate.set()
        wait_idle(supervisor)

    assert [(job.kind, job.key) for job in worker.runs] == [
        ("track_b", "c"),
        ("knowledge_sync", "a"),
        ("knowledge_sync", "b"),
    ]


def test_same_kind_and_key_in_queue_returns_existing_handle_deduplicated(
    jobs: JobService,
) -> None:
    supervisor = make_supervisor(jobs, can_run=lambda: False)
    supervisor.register(FakeWorker("vault_auditor", {"vault_audit"}))

    first = supervisor.submit(make_job("vault_audit", "2026-10-06"))
    second = supervisor.submit(make_job("vault_audit", "2026-10-06"))
    other = supervisor.submit(make_job("vault_audit", "2026-10-07"))

    assert first.deduplicated is False
    assert second.deduplicated is True
    assert second.id == first.id
    assert other.id != first.id
    assert len(jobs.list()) == 2


def test_human_job_replaces_queued_periodic_duplicate(jobs: JobService) -> None:
    supervisor = make_supervisor(jobs, can_run=lambda: False)
    supervisor.register(FakeWorker("measurement_analyzer", {"analyze"}))

    periodic = supervisor.submit(_periodic("analyze", "a.md"))
    human = supervisor.submit(make_job("analyze", "a.md"))

    assert human.deduplicated is False
    assert human.id != periodic.id
    assert jobs.get(human.id) is not None
    assert supervisor.queued_count() == 1


def test_periodic_duplicate_of_queued_human_job_is_deduplicated(
    jobs: JobService,
) -> None:
    supervisor = make_supervisor(jobs, can_run=lambda: False)
    supervisor.register(FakeWorker("measurement_analyzer", {"analyze"}))

    human = supervisor.submit(make_job("analyze", "a.md"))
    periodic = supervisor.submit(_periodic("analyze", "a.md"))

    assert periodic.deduplicated is True
    assert periodic.id == human.id


def test_job_context_submit_queues_follow_up_jobs(jobs: JobService) -> None:
    def rescan(job: Job, context: JobContext) -> JobOutcome:
        if job.kind == "ppt_import":
            return JobOutcome.succeeded({"outcome": "unchanged"})
        context.submit(make_job("ppt_import", "deck.pptx", priority=PRIORITY_PERIODIC))
        return JobOutcome.succeeded({"scanned": 1, "queued": 1})

    watcher = FakeWorker("ppt_watcher", {"ppt_rescan", "ppt_import"}, handler=rescan)
    supervisor = make_supervisor(jobs)
    supervisor.register(watcher)

    with running_supervisor(supervisor):
        supervisor.submit(make_job("ppt_rescan"))
        wait_idle(supervisor)

    assert [job.kind for job in watcher.runs] == ["ppt_rescan", "ppt_import"]


def test_submit_for_kind_without_worker_raises(jobs: JobService) -> None:
    supervisor = make_supervisor(jobs)

    with pytest.raises(ValueError):
        supervisor.submit(make_job("analyze", "a.md"))


def test_register_rejects_duplicate_name_or_kind(jobs: JobService) -> None:
    supervisor = make_supervisor(jobs)
    supervisor.register(FakeWorker("vault_auditor", {"vault_audit"}))

    with pytest.raises(ValueError):
        supervisor.register(FakeWorker("vault_auditor", {"analyze"}))
    with pytest.raises(ValueError):
        supervisor.register(FakeWorker("other", {"vault_audit"}))
    with pytest.raises(ValueError):
        supervisor.register(FakeWorker("strange", {"reindex"}))


# --- failures and suspension --------------------------------------------------------


def test_worker_exception_fails_job_with_internal_code(jobs: JobService) -> None:
    worker = FakeWorker(
        "vault_auditor", {"vault_audit"}, handler=_raising(RuntimeError("bug"))
    )
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        finished = wait_for_job(jobs, supervisor.submit(make_job("vault_audit")).id)

    assert finished.state == "failed"
    assert finished.error is not None
    assert finished.error.code == "internal"
    assert "bug" not in finished.error.message


def test_job_failed_error_and_guardrail_refusal_fail_with_their_codes(
    jobs: JobService,
) -> None:
    errors: list[Exception] = [
        JobFailedError("deck_not_found", "No such deck."),
        violation("protected_human_area", INTENT),
    ]
    worker = FakeWorker(
        "knowledge_linker",
        {"knowledge_sync"},
        handler=lambda job, ctx: _raising(errors.pop(0))(job, ctx),
    )
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        first = wait_for_job(jobs, supervisor.submit(make_job(key="1")).id)
        second = wait_for_job(jobs, supervisor.submit(make_job(key="2")).id)

    assert first.error is not None and first.error.code == "deck_not_found"
    assert second.error is not None and second.error.code == "protected_human_area"


def test_writes_suspended_ends_job_suspended_and_blocks_periodic_jobs(
    jobs: JobService,
) -> None:
    healthy = False
    worker = FakeWorker(
        "knowledge_linker",
        {"knowledge_sync"},
        handler=_raising(writes_suspended_error(INTENT, "git_locked")),
        tick_jobs=lambda tick: [_periodic()],
    )
    supervisor = make_supervisor(jobs, writes_healthy=lambda: healthy)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        finished = wait_for_job(jobs, supervisor.submit(make_job()).id)
        refused = supervisor.submit(_periodic(key="later"))
        run_tick(supervisor)
        queued_while_blocked = supervisor.queued_count()
        healthy = True
        run_tick(supervisor)
        wait_idle(supervisor)

    assert finished.state == "suspended"
    assert finished.error is not None
    assert finished.error.code == "writes_suspended"
    assert refused.state == "suspended"
    assert queued_while_blocked == 0
    assert len(worker.runs) == 2  # the human job, then the tick after recovery


def test_tick_after_writes_recover_calls_recovery_hook_once(
    jobs: JobService,
) -> None:
    healthy = False
    recoveries: list[str] = []
    worker = FakeWorker(
        "knowledge_linker",
        {"knowledge_sync"},
        handler=_raising(writes_suspended_error(INTENT, "git_locked")),
    )
    supervisor = WorkerSupervisor(
        jobs,
        writes_healthy=lambda: healthy,
        on_writes_recovered=lambda: recoveries.append("recovered"),
    )
    supervisor.register(worker)

    with running_supervisor(supervisor):
        wait_for_job(jobs, supervisor.submit(make_job()).id)
        run_tick(supervisor)
        assert recoveries == []
        healthy = True
        run_tick(supervisor)
        run_tick(supervisor)

    assert recoveries == ["recovered"]


def test_failing_recovery_hook_is_logged_and_ticks_go_on(
    jobs: JobService, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> None:
        raise RuntimeError("hook broke")

    worker = FakeWorker(
        "knowledge_linker",
        {"knowledge_sync"},
        handler=_raising(writes_suspended_error(INTENT, "git_locked")),
    )
    supervisor = WorkerSupervisor(jobs, on_writes_recovered=broken)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        wait_for_job(jobs, supervisor.submit(make_job()).id)
        run_tick(supervisor)

    assert len(worker.ticks) == 1
    assert any("hook broke" in (r.exc_text or "") for r in caplog.records)


def test_snapshot_failure_ends_job_suspended(jobs: JobService) -> None:
    worker = FakeWorker(
        "ppt_watcher",
        {"ppt_import"},
        handler=_raising(SnapshotFailedError("git_failed")),
    )
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        finished = wait_for_job(jobs, supervisor.submit(make_job("ppt_import")).id)

    assert finished.state == "suspended"
    assert finished.error is not None
    assert finished.error.code == "snapshot_failed"


def test_disabled_worker_job_fails_with_worker_disabled(jobs: JobService) -> None:
    worker = FakeWorker("knowledge_linker", {"track_b"}, is_enabled=False)
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        finished = wait_for_job(jobs, supervisor.submit(make_job("track_b")).id)

    assert finished.state == "failed"
    assert finished.error is not None
    assert finished.error.code == "worker_disabled"
    assert worker.runs == []


# --- ticks --------------------------------------------------------------------------


def test_first_tick_asks_workers_in_tick_order(jobs: JobService) -> None:
    order: list[str] = []
    supervisor = make_supervisor(jobs)
    names = [
        "extra",
        WORKER_VAULT_AUDITOR,
        WORKER_PPT_WATCHER,
        WORKER_MEASUREMENT_ANALYZER,
        WORKER_KNOWLEDGE_LINKER,
    ]
    for name in names:
        supervisor.register(
            FakeWorker(
                name, (), tick_jobs=lambda tick, name=name: order.append(name) or []
            )
        )

    tick = run_tick(supervisor)

    assert tick.first is True
    assert order == [
        WORKER_KNOWLEDGE_LINKER,
        WORKER_MEASUREMENT_ANALYZER,
        WORKER_PPT_WATCHER,
        WORKER_VAULT_AUDITOR,
        "extra",
    ]


def test_tick_numbers_mark_first_and_audit_check_ticks(jobs: JobService) -> None:
    worker = FakeWorker("vault_auditor", ())
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)

    for _ in range(TICKS_PER_AUDIT_CHECK + 1):
        run_tick(supervisor)

    numbers = [tick.number for tick in worker.ticks]
    assert numbers == list(range(TICKS_PER_AUDIT_CHECK + 1))
    checks = [tick.number for tick in worker.ticks if tick.checks_audit]
    assert checks == [0, TICKS_PER_AUDIT_CHECK]
    assert [tick.number for tick in worker.ticks if tick.first] == [0]
    assert worker.ticks[0].at.isoformat() == "2026-10-06T09:00:00+09:00"


def test_tick_queues_the_jobs_workers_return(jobs: JobService) -> None:
    worker = FakeWorker(
        "knowledge_linker", {"knowledge_sync"}, tick_jobs=lambda tick: [_periodic()]
    )
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        run_tick(supervisor)
        wait_idle(supervisor)

    assert [job.priority for job in worker.runs] == [PRIORITY_PERIODIC]
    assert jobs.list() == []  # periodic jobs leave no record


def test_failing_tick_of_one_worker_does_not_stop_the_others(
    jobs: JobService,
) -> None:
    def broken(tick: Tick) -> list[Job]:
        raise RuntimeError("tick bug")

    later = FakeWorker("vault_auditor", ())
    supervisor = make_supervisor(jobs)
    supervisor.register(FakeWorker("knowledge_linker", (), tick_jobs=broken))
    supervisor.register(later)

    run_tick(supervisor)

    assert len(later.ticks) == 1
    status = {item.name: item for item in supervisor.status()}
    assert status["knowledge_linker"].last_error == "internal"


def test_paused_supervisor_neither_ticks_nor_runs_jobs(jobs: JobService) -> None:
    runnable = False
    worker = FakeWorker("vault_auditor", {"vault_audit"})
    supervisor = make_supervisor(jobs, can_run=lambda: runnable)
    supervisor.register(worker)

    with running_supervisor(supervisor):
        assert supervisor.run_tick() is None
        handle = supervisor.submit(make_job("vault_audit"))
        assert jobs.wait(handle.id, 0.1) is None
        assert [s.state for s in supervisor.status()] == ["paused"]
        runnable = True
        finished = wait_for_job(jobs, handle.id)

    assert finished.state == "succeeded"
    assert worker.ticks == []


def test_profile_change_drops_periodic_jobs_and_restarts_first_tick(
    jobs: JobService,
) -> None:
    runnable = True
    worker = FakeWorker("knowledge_linker", {"knowledge_sync"})
    supervisor = make_supervisor(jobs, can_run=lambda: runnable)
    supervisor.register(worker)
    run_tick(supervisor)
    run_tick(supervisor)
    runnable = False  # nothing runs: the queued jobs stay queued
    supervisor.submit(_periodic(key="a"))
    human = supervisor.submit(make_job(key="b"))

    supervisor.on_profile_changed(CLONE_PROFILE_ID)

    assert supervisor.queued_count() == 1
    assert jobs.get(human.id) is not None
    runnable = True
    assert run_tick(supervisor).first is True


@dataclass
class _ProfileAwareWorker(FakeWorker):
    """A worker that records the profile changes the supervisor forwards."""

    profile_changes: list[str | None] = field(default_factory=list)
    broken: bool = False

    def on_profile_changed(self, profile_id: str | None = None) -> None:
        if self.broken:
            raise RuntimeError("profile hook broke")
        self.profile_changes.append(profile_id)


def test_profile_change_is_forwarded_to_every_worker_that_listens(
    jobs: JobService,
) -> None:
    first = _ProfileAwareWorker("knowledge_linker", {"knowledge_sync"})
    second = _ProfileAwareWorker("measurement_analyzer", {"analyze"})
    silent = FakeWorker("vault_auditor", {"vault_audit"})
    supervisor = make_supervisor(jobs)
    for worker in (first, second, silent):
        supervisor.register(worker)

    supervisor.on_profile_changed(CLONE_PROFILE_ID)

    assert first.profile_changes == [CLONE_PROFILE_ID]
    assert second.profile_changes == [CLONE_PROFILE_ID]


def test_failing_worker_profile_hook_is_logged_and_others_still_hear(
    jobs: JobService, caplog: pytest.LogCaptureFixture
) -> None:
    broken = _ProfileAwareWorker("knowledge_linker", {"knowledge_sync"}, broken=True)
    listening = _ProfileAwareWorker("measurement_analyzer", {"analyze"})
    supervisor = make_supervisor(jobs)
    supervisor.register(broken)
    supervisor.register(listening)

    supervisor.on_profile_changed(None)

    assert listening.profile_changes == [None]
    assert any("profile hook broke" in (r.exc_text or "") for r in caplog.records)


# --- status -------------------------------------------------------------------------


def test_status_reports_running_idle_disabled_and_last_error(
    jobs: JobService,
) -> None:
    gate = threading.Event()
    busy = FakeWorker("ppt_watcher", {"ppt_import"}, gate=gate)
    failing = FakeWorker(
        "vault_auditor", {"vault_audit"}, handler=_raising(RuntimeError("x"))
    )
    off = FakeWorker("knowledge_linker", {"track_b"}, is_enabled=False)
    supervisor = make_supervisor(jobs)
    for worker in (busy, failing, off):
        supervisor.register(worker)

    with running_supervisor(supervisor):
        wait_for_job(jobs, supervisor.submit(make_job("vault_audit")).id)
        supervisor.submit(make_job("ppt_import"))
        assert busy.running.wait(WAIT_TIMEOUT_S)
        during = {item.name: item for item in supervisor.status()}
        gate.set()
        wait_idle(supervisor)
    after = {item.name: item for item in supervisor.status()}

    assert during["ppt_watcher"].state == "running"
    assert during["vault_auditor"].state == "idle"
    assert during["vault_auditor"].last_error == "internal"
    assert during["vault_auditor"].last_run_at == "2026-10-06T09:00:00+09:00"
    assert during["knowledge_linker"].state == "disabled"
    assert after["ppt_watcher"].last_run_at == "2026-10-06T09:00:00+09:00"
    assert after["ppt_watcher"].last_error is None


# --- lifecycle ----------------------------------------------------------------------


def test_stop_waits_for_running_job_within_grace(jobs: JobService) -> None:
    gate = threading.Event()
    worker = FakeWorker("vault_auditor", {"vault_audit"}, gate=gate)
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)
    supervisor.start_runner()
    handle = supervisor.submit(make_job("vault_audit"))
    assert worker.running.wait(WAIT_TIMEOUT_S)

    threading.Timer(0.05, gate.set).start()
    stopped = supervisor.stop_runner(WAIT_TIMEOUT_S)

    assert stopped is True
    finished = jobs.get(handle.id)
    assert finished is not None and finished.state == "succeeded"
    assert worker.contexts[0].should_stop() is True


def test_stop_abandons_job_after_grace(jobs: JobService) -> None:
    gate = threading.Event()
    worker = FakeWorker("vault_auditor", {"vault_audit"}, gate=gate)
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)
    supervisor.start_runner()
    supervisor.submit(make_job("vault_audit"))
    assert worker.running.wait(WAIT_TIMEOUT_S)

    stopped = supervisor.stop_runner(SHORT_GRACE_S)
    gate.set()

    assert stopped is False


def test_stop_after_grace_ends_child_process_groups_of_abandoned_job(
    jobs: JobService, tmp_path: Path
) -> None:
    pid_file = tmp_path / "tool.pid"
    code = (
        "import os, pathlib, sys, time\n"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )

    def run_long_tool(job: Job, context: JobContext) -> JobOutcome:
        run_tool([sys.executable, "-c", code, str(pid_file)], timeout_s=60)
        return JobOutcome.succeeded(None)

    worker = FakeWorker("vault_auditor", {"vault_audit"}, handler=run_long_tool)
    supervisor = make_supervisor(jobs)
    supervisor.register(worker)
    supervisor.start_runner()
    supervisor.submit(make_job("vault_audit"))
    _wait_until(lambda: pid_file.exists() and pid_file.read_text().strip() != "")
    pid = int(pid_file.read_text())

    stopped = supervisor.stop_runner(SHORT_GRACE_S)

    assert stopped is False
    _wait_until(lambda: not _process_exists(pid))
    assert running_tool_groups() == frozenset()


def test_stop_within_grace_leaves_other_tool_groups_alone(
    jobs: JobService, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int | None] = []

    def record(*, thread_id: int | None = None, grace_s: float = 0.0) -> int:
        calls.append(thread_id)
        return 0

    monkeypatch.setattr(supervisor_module, "end_tool_process_groups", record)
    supervisor = make_supervisor(jobs)
    supervisor.register(FakeWorker("vault_auditor", {"vault_audit"}))
    supervisor.start_runner()
    supervisor.submit(make_job("vault_audit"))
    assert supervisor.wait_idle(WAIT_TIMEOUT_S)

    assert supervisor.stop_runner(WAIT_TIMEOUT_S) is True
    assert calls == []


def test_stopped_supervisor_refuses_new_jobs_and_drops_the_queue(
    jobs: JobService,
) -> None:
    supervisor = make_supervisor(jobs, can_run=lambda: False)
    supervisor.register(FakeWorker("vault_auditor", {"vault_audit"}))
    supervisor.start_runner()
    supervisor.submit(_periodic("vault_audit"))

    assert supervisor.stop_runner(WAIT_TIMEOUT_S) is True
    assert supervisor.queued_count() == 0
    with pytest.raises(SupervisorClosedError):
        supervisor.submit(make_job("vault_audit"))
    assert supervisor.run_tick() is None


def test_async_start_ticks_at_once_and_on_each_interval(jobs: JobService) -> None:
    worker = FakeWorker("knowledge_linker", ())
    supervisor = make_supervisor(jobs, tick_interval_s=0.05)
    supervisor.register(worker)

    async def scenario() -> None:
        await supervisor.start()
        await asyncio.sleep(0.3)
        await supervisor.stop(WAIT_TIMEOUT_S)

    asyncio.run(scenario())

    assert len(worker.ticks) >= 3
    assert worker.ticks[0].first


def test_request_tick_runs_a_tick_before_the_interval(jobs: JobService) -> None:
    worker = FakeWorker("knowledge_linker", ())
    supervisor = make_supervisor(jobs, tick_interval_s=60.0)
    supervisor.register(worker)

    async def scenario() -> None:
        await supervisor.start()
        await asyncio.to_thread(_wait_until, lambda: len(worker.ticks) == 1)
        supervisor.request_tick()
        await asyncio.to_thread(_wait_until, lambda: len(worker.ticks) == 2)
        await supervisor.stop(WAIT_TIMEOUT_S)

    asyncio.run(scenario())

    assert [tick.number for tick in worker.ticks] == [0, 1]


def test_profile_change_reruns_first_tick_once_runnable_again(
    jobs: JobService,
) -> None:
    runnable = True
    worker = FakeWorker("knowledge_linker", ())
    supervisor = make_supervisor(jobs, can_run=lambda: runnable, tick_interval_s=60.0)
    supervisor.register(worker)

    async def scenario() -> None:
        nonlocal runnable
        await supervisor.start()
        await asyncio.to_thread(_wait_until, lambda: len(worker.ticks) == 1)
        runnable = False  # the index rebuilds after the switch
        supervisor.on_profile_changed("computational-sim")
        await asyncio.sleep(0.1)
        assert len(worker.ticks) == 1
        runnable = True
        await asyncio.to_thread(_wait_until, lambda: len(worker.ticks) == 2)
        await supervisor.stop(WAIT_TIMEOUT_S)

    asyncio.run(scenario())

    assert [tick.first for tick in worker.ticks] == [True, True]


# --- installation -------------------------------------------------------------------


def test_install_registers_supervisor_under_workers_with_lifecycle(
    app_ctx: AppContext,
) -> None:
    install(app_ctx)

    supervisor = app_ctx.services.get(SUPERVISOR)
    assert isinstance(supervisor, WorkerSupervisor)
    assert app_ctx.services.get(WORKERS) is supervisor
    assert isinstance(supervisor, ManagedService)
    assert supervisor in app_ctx.services.lifecycles()
    assert supervisor.jobs is app_ctx.services.get(JOBS)
    assert app_ctx.status_payload()["workers"] == []


def test_installed_supervisor_runs_with_seeded_vault_conditions(
    app_ctx: AppContext,
) -> None:
    install(app_ctx)
    supervisor = app_ctx.services.get(SUPERVISOR)
    supervisor.register(FakeWorker("vault_auditor", ()))

    payload = app_ctx.status_payload()

    assert payload["workers"] == [
        {
            "name": "vault_auditor",
            "state": "idle",
            "last_run_at": None,
            "last_error": None,
        }
    ]
    assert supervisor.writes_healthy() is True


def test_apply_profile_change_restarts_ticks_after_index_rebuild(
    app_ctx: AppContext,
) -> None:
    install(app_ctx)
    supervisor = app_ctx.services.get(SUPERVISOR)
    worker = FakeWorker("knowledge_linker", {"knowledge_sync"})
    supervisor.register(worker)
    run_tick(supervisor)
    run_tick(supervisor)
    supervisor.submit(_periodic())

    app_ctx.apply_profile_change()
    assert app_ctx.wait_index_ready(WAIT_TIMEOUT_S * 6)

    assert supervisor.queued_count() == 0
    assert run_tick(supervisor).first is True


def test_apply_profile_change_reaches_worker_with_the_active_profile(
    app_ctx: AppContext,
) -> None:
    install(app_ctx)
    worker = _ProfileAwareWorker("measurement_analyzer", {"analyze"})
    app_ctx.services.get(SUPERVISOR).register(worker)

    app_ctx.apply_profile_change()
    assert app_ctx.wait_index_ready(WAIT_TIMEOUT_S * 6)

    assert worker.profile_changes == [BUILTIN_PROFILE_ID]


def test_installed_supervisor_resolves_writes_suspended_once_writes_recover(
    app_ctx: AppContext,
) -> None:
    install(app_ctx)
    notifier = RecordingNotifier()
    assert app_ctx.writer is not None
    app_ctx.writer.set_notifier(notifier)
    supervisor = app_ctx.services.get(SUPERVISOR)
    supervisor.register(
        FakeWorker(
            "knowledge_linker",
            {"knowledge_sync"},
            handler=_raising(writes_suspended_error(INTENT, "git_locked")),
        )
    )

    with running_supervisor(supervisor):
        wait_for_job(supervisor.jobs, supervisor.submit(make_job()).id)
        run_tick(supervisor)

    assert notifier.resolved == [("writes_suspended", None)]


def test_workers_cannot_run_while_index_rebuild_is_pending(
    app_ctx: AppContext,
) -> None:
    assert workers_can_run(app_ctx) is True

    app_ctx.index_ready.clear()
    try:
        assert workers_can_run(app_ctx) is False
    finally:
        app_ctx.index_ready.set()


def test_job_updated_events_go_through_the_hub(app_ctx: AppContext) -> None:
    recorder = EventRecorder()
    app_ctx.hub.publish = recorder  # type: ignore[method-assign]
    install(app_ctx)
    supervisor = app_ctx.services.get(SUPERVISOR)
    supervisor.register(FakeWorker("vault_auditor", {"vault_audit"}))

    with running_supervisor(supervisor):
        handle = supervisor.submit(make_job("vault_audit"))
        wait_for_job(supervisor.jobs, handle.id)

    states = [job["state"] for job in recorder.jobs() if job["id"] == handle.id]
    assert states == ["queued", "running", "succeeded"]
