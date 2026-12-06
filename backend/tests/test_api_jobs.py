"""``/api/jobs`` (docs 05 3.1, 1.6) and ``job.updated`` over ``/ws/events``."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from backend.api.ws import EVENTS_PATH
from backend.main import create_app
from backend.settings import Settings
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    open_api_client,
)
from backend.tests.worker_fakes import FakeWorker, make_job, wait_for_job
from backend.workers import supervisor as supervisor_module
from backend.workers.jobs import JOBS, JobOutcome, JobService
from backend.workers.supervisor import SUPERVISOR, WorkerSupervisor

UNKNOWN_JOB_ID = "20261006T090000-000000"


@pytest.fixture
def jobs_client(app_settings: Settings) -> Iterator[ApiTestClient]:
    """The app with jobs and the supervisor installed and started."""
    app = create_app(app_settings, service_installers=[supervisor_module.install])
    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client


def _supervisor(client: ApiTestClient) -> WorkerSupervisor:
    return client.ctx.services.get(SUPERVISOR)


def _jobs(client: ApiTestClient) -> JobService:
    return client.ctx.services.get(JOBS)


def _with_auditor(client: ApiTestClient) -> WorkerSupervisor:
    supervisor = _supervisor(client)
    supervisor.register(
        FakeWorker(
            "vault_auditor",
            {"vault_audit", "analyze"},
            handler=lambda job, ctx: JobOutcome.succeeded({"key": job.key}),
        )
    )
    return supervisor


def test_get_job_returns_job_object(jobs_client: ApiTestClient) -> None:
    supervisor = _with_auditor(jobs_client)
    handle = supervisor.submit(make_job("vault_audit", "2026-10-06"))
    wait_for_job(_jobs(jobs_client), handle.id)

    response = jobs_client.get(f"/api/jobs/{handle.id}")

    assert response.status_code == 200
    job = response.json()["job"]
    assert job == {
        "id": handle.id,
        "kind": "vault_audit",
        "key": "2026-10-06",
        "state": "succeeded",
        "deduplicated": False,
        "created_at": "2026-10-06T09:00:00+09:00",
        "started_at": "2026-10-06T09:00:00+09:00",
        "finished_at": "2026-10-06T09:00:00+09:00",
        "batch_ids": [],
        "result": {"key": "2026-10-06"},
        "error": None,
    }


def test_get_unknown_job_returns_404_job_not_found(
    jobs_client: ApiTestClient,
) -> None:
    response = jobs_client.get(f"/api/jobs/{UNKNOWN_JOB_ID}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "job_not_found"


def test_list_jobs_is_paged_most_recent_first(jobs_client: ApiTestClient) -> None:
    supervisor = _with_auditor(jobs_client)
    handles = [supervisor.submit(make_job("vault_audit", str(n))) for n in range(3)]
    for handle in handles:
        wait_for_job(_jobs(jobs_client), handle.id)

    body = jobs_client.get("/api/jobs").json()
    second_page = jobs_client.get("/api/jobs", params={"limit": 1, "offset": 1})

    assert [item["id"] for item in body["items"]] == [h.id for h in reversed(handles)]
    assert body["total"] == 3
    assert body["limit"] == 50
    assert body["offset"] == 0
    assert [item["id"] for item in second_page.json()["items"]] == [handles[1].id]


def test_list_jobs_filters_by_state_and_kind(jobs_client: ApiTestClient) -> None:
    supervisor = _with_auditor(jobs_client)
    audit = supervisor.submit(make_job("vault_audit", "2026-10-06"))
    analyze = supervisor.submit(make_job("analyze", "a.md"))
    for handle in (audit, analyze):
        wait_for_job(_jobs(jobs_client), handle.id)

    by_kind = jobs_client.get("/api/jobs", params={"kind": "analyze"}).json()
    by_state = jobs_client.get("/api/jobs", params={"state": "queued"}).json()

    assert [item["id"] for item in by_kind["items"]] == [analyze.id]
    assert by_state["items"] == []
    assert by_state["total"] == 0


@pytest.mark.parametrize(
    "params", [{"state": "cancelled"}, {"kind": "reindex"}, {"limit": 0}]
)
def test_list_jobs_bad_query_returns_422_validation_error(
    jobs_client: ApiTestClient, params: dict[str, Any]
) -> None:
    response = jobs_client.get("/api/jobs", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_jobs_routes_answer_without_jobs_service(app_settings: Settings) -> None:
    with open_api_client(create_app(app_settings)) as client:
        listed = client.get("/api/jobs")
        missing = client.get(f"/api/jobs/{UNKNOWN_JOB_ID}")

    assert listed.status_code == 200
    assert listed.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "job_not_found"


def test_status_lists_registered_workers(jobs_client: ApiTestClient) -> None:
    _with_auditor(jobs_client)

    workers = jobs_client.get("/api/status").json()["workers"]

    assert workers == [
        {
            "name": "vault_auditor",
            "state": "idle",
            "last_run_at": None,
            "last_error": None,
        }
    ]


def test_job_state_changes_are_sent_as_job_updated(
    jobs_client: ApiTestClient,
) -> None:
    supervisor = _with_auditor(jobs_client)
    with jobs_client.websocket_connect(EVENTS_PATH) as ws:
        assert ws.receive_json()["type"] == "hello"
        handle = supervisor.submit(make_job("vault_audit", "2026-10-06"))
        states: list[str] = []
        while not states or states[-1] != "succeeded":
            message = ws.receive_json()
            if message["type"] == "job.updated":
                assert message["data"]["job"]["id"] == handle.id
                states.append(message["data"]["job"]["state"])

    assert states == ["queued", "running", "succeeded"]
