"""``JobService``: job records, states and ``job.updated`` (docs 03 1.1, 05 1.6)."""

from __future__ import annotations

import re
import threading
from datetime import timedelta

import pytest

from backend.app_context import AppContext
from backend.core.guardrails import WriteOrigin
from backend.tests.conftest import FrozenClock
from backend.tests.worker_fakes import EventRecorder, make_job
from backend.workers.jobs import (
    HISTORY_LIMIT,
    JOBS,
    PRIORITY_PERIODIC,
    Job,
    JobError,
    JobHandle,
    JobOutcome,
    JobService,
    UnknownJobError,
    ensure_jobs,
    install,
)

JOB_ID = re.compile(r"^20261006T090000-[0-9a-f]{6}$")
JOB_KEYS = [
    "id",
    "kind",
    "key",
    "state",
    "deduplicated",
    "created_at",
    "started_at",
    "finished_at",
    "batch_ids",
    "result",
    "error",
]


@pytest.fixture
def recorder() -> EventRecorder:
    return EventRecorder()


@pytest.fixture
def service(recorder: EventRecorder) -> JobService:
    return JobService(recorder)


def test_create_human_job_returns_queued_handle_with_clock_based_id(
    service: JobService,
) -> None:
    handle = service.create(make_job("analyze", "20_Measurements/a.md"))

    assert JOB_ID.match(handle.id)
    assert handle.to_dict() == {
        "id": handle.id,
        "kind": "analyze",
        "key": "20_Measurements/a.md",
        "state": "queued",
        "deduplicated": False,
        "created_at": "2026-10-06T09:00:00+09:00",
        "started_at": None,
        "finished_at": None,
        "batch_ids": [],
        "result": None,
        "error": None,
    }
    assert list(handle.to_dict()) == JOB_KEYS


def test_job_ids_are_unique_within_one_second(service: JobService) -> None:
    ids = {service.create(make_job(key=str(n))).id for n in range(50)}

    assert len(ids) == 50


def test_job_lifecycle_publishes_job_updated_on_each_state_change(
    service: JobService, recorder: EventRecorder, frozen_clock: FrozenClock
) -> None:
    handle = service.create(make_job("vault_audit", "2026-10-06"))
    frozen_clock.advance(timedelta(seconds=1))
    service.start(handle.id)
    frozen_clock.advance(timedelta(seconds=2))
    service.finish(
        handle.id,
        JobOutcome.succeeded({"path": "x.md", "written": True}, batch_ids=["b1"]),
    )

    jobs = recorder.jobs()
    assert [job["state"] for job in jobs] == ["queued", "running", "succeeded"]
    last = jobs[-1]
    assert last["started_at"] == "2026-10-06T09:00:01+09:00"
    assert last["finished_at"] == "2026-10-06T09:00:03+09:00"
    assert last["batch_ids"] == ["b1"]
    assert last["result"] == {"path": "x.md", "written": True}
    assert last["error"] is None


def test_periodic_job_is_not_recorded_or_published(
    service: JobService, recorder: EventRecorder
) -> None:
    handle = service.create(make_job(priority=PRIORITY_PERIODIC))
    service.start(handle.id)
    finished = service.finish(handle.id, JobOutcome.succeeded(None))

    assert finished.state == "succeeded"
    assert service.get(handle.id) is None
    assert service.list() == []
    assert recorder.events == []


def test_failed_outcome_in_result_marks_job_failed_with_its_error_code(
    service: JobService,
) -> None:
    handle = service.create(make_job("ppt_import", "deck.pptx"))
    service.start(handle.id)
    result = {"outcome": "failed", "path": None, "error_code": "incomplete_or_corrupt"}

    finished = service.finish(handle.id, JobOutcome.succeeded(result))

    assert finished.state == "failed"
    assert finished.result == result
    assert finished.error is not None
    assert finished.error.code == "incomplete_or_corrupt"


def test_failed_and_suspended_outcomes_carry_error_object(service: JobService) -> None:
    failed = service.create(make_job(key="a"))
    suspended = service.create(make_job(key="b"))

    service.finish(failed.id, JobOutcome.failed("internal", "Internal error."))
    service.finish(
        suspended.id, JobOutcome.suspended("writes_suspended", "Writes are suspended.")
    )

    failed_dict = service.get(failed.id)
    suspended_dict = service.get(suspended.id)
    assert failed_dict is not None and suspended_dict is not None
    assert failed_dict.to_dict()["error"] == {
        "code": "internal",
        "message": "Internal error.",
    }
    assert failed_dict.result is None
    assert suspended_dict.state == "suspended"
    assert suspended_dict.error == JobError("writes_suspended", "Writes are suspended.")


def test_list_is_most_recent_first_and_filters_by_state_and_kind(
    service: JobService,
) -> None:
    first = service.create(make_job("analyze", "a.md"))
    second = service.create(make_job("vault_audit", "2026-10-06"))
    third = service.create(make_job("analyze", "b.md"))
    service.finish(first.id, JobOutcome.succeeded(None))

    assert [h.id for h in service.list()] == [third.id, second.id, first.id]
    assert [h.id for h in service.list(kind="analyze")] == [third.id, first.id]
    assert [h.id for h in service.list(state="queued")] == [third.id, second.id]
    assert [h.id for h in service.list(state="succeeded", kind="analyze")] == [first.id]


def test_history_keeps_only_most_recent_finished_jobs(service: JobService) -> None:
    created = [service.create(make_job(key=str(n))) for n in range(HISTORY_LIMIT + 5)]
    for handle in created:
        service.finish(handle.id, JobOutcome.succeeded(None))

    kept = service.list()
    assert len(kept) == HISTORY_LIMIT
    assert kept[0].id == created[-1].id
    assert service.get(created[0].id) is None


def test_history_never_drops_unfinished_jobs(service: JobService) -> None:
    waiting = service.create(make_job(key="waiting"))
    for n in range(HISTORY_LIMIT + 5):
        handle = service.create(make_job(key=str(n)))
        service.finish(handle.id, JobOutcome.succeeded(None))

    assert service.get(waiting.id) is not None
    assert len(service.list()) == HISTORY_LIMIT


def test_unknown_job_id_returns_none_and_transitions_raise(
    service: JobService,
) -> None:
    assert service.get("20261006T090000-000000") is None
    with pytest.raises(UnknownJobError):
        service.start("20261006T090000-000000")
    with pytest.raises(UnknownJobError):
        service.finish("20261006T090000-000000", JobOutcome.succeeded(None))


def test_new_service_starts_with_empty_history() -> None:
    """Job records live in memory only and are gone after a restart (05 1.6)."""
    assert JobService().list() == []


def test_discard_drops_an_unfinished_job(service: JobService) -> None:
    handle = service.create(make_job())

    service.discard(handle.id)

    assert service.get(handle.id) is None


def test_wait_returns_finished_handle(service: JobService) -> None:
    handle = service.create(make_job())

    def finish_later() -> None:
        service.start(handle.id)
        service.finish(handle.id, JobOutcome.succeeded({"ok": 1}))

    threading.Timer(0.05, finish_later).start()
    finished = service.wait(handle.id, 5.0)

    assert finished is not None
    assert finished.state == "succeeded"


def test_wait_times_out_with_none(service: JobService) -> None:
    handle = service.create(make_job())

    assert service.wait(handle.id, 0.05) is None


def test_subscriber_receives_state_changes_until_unsubscribed(
    service: JobService,
) -> None:
    seen: list[JobHandle] = []
    unsubscribe = service.subscribe(seen.append)
    handle = service.create(make_job())
    service.start(handle.id)
    unsubscribe()
    service.finish(handle.id, JobOutcome.succeeded(None))

    assert [h.state for h in seen] == ["queued", "running"]


def test_failing_subscriber_does_not_break_the_transition(service: JobService) -> None:
    def broken(handle: JobHandle) -> None:
        raise RuntimeError("subscriber bug")

    service.subscribe(broken)
    handle = service.create(make_job())

    assert service.finish(handle.id, JobOutcome.succeeded(None)).state == "succeeded"


def test_job_with_unknown_kind_or_priority_is_rejected() -> None:
    with pytest.raises(ValueError):
        Job(kind="reindex", key="", origin=WriteOrigin.AGENT)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Job(kind="analyze", key="", origin=WriteOrigin.AGENT, priority=2)


def test_install_registers_jobs_service_once(app_ctx: AppContext) -> None:
    install(app_ctx)
    service = app_ctx.services.get(JOBS)
    install(app_ctx)

    assert ensure_jobs(app_ctx) is service
    assert isinstance(service, JobService)
    assert service not in app_ctx.services.lifecycles()
