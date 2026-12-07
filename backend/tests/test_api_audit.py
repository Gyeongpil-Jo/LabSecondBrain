"""Audit routes: summary, run and reports (docs 05 3.14, 03 6)."""

from __future__ import annotations

import hashlib
from typing import Final

from backend.app_context import AppContext
from backend.core import notifications
from backend.main import create_app
from backend.settings import Settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    open_api_client,
)
from backend.workers import supervisor, vault_auditor
from backend.workers.supervisor import SUPERVISOR

TODAY: Final = "2026-10-06"
REPORT_PATH: Final = f"90_Dashboards/Weekly_Audit_{TODAY}.md"
JOB_WAIT_S: Final = 30.0
SEED_RAW_RUNS: Final = 1
"""Seeded runs still waiting for analysis: SIM-261112-02 (no analyzer installed)."""
SUMMARY_KEYS: Final = {
    "pending_analysis",
    "quality_check",
    "pending_candidates",
    "lineage_warnings",
    "broken_links",
    "data_path_issues",
    "orphans",
    "profile_issues",
}


def put_report(ctx: AppContext, report_date: str, profile: str) -> str:
    rel = f"90_Dashboards/Weekly_Audit_{report_date}.md"
    text = (
        f'---\ntype: weekly_audit\ndate: "{report_date}"\nprofile: "{profile}"\n'
        f"---\n# 주간 점검 {report_date}\n"
    )
    target = ctx.settings.vault_path / rel
    target.write_text(text, encoding="utf-8")
    assert ctx.indexer is not None
    ctx.indexer.refresh_paths([rel])
    return rel


def test_summary_returns_eight_counts_and_writes_nothing(
    api_client: ApiTestClient,
) -> None:
    response = api_client.get("/api/audit/summary")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == SUMMARY_KEYS
    assert body["pending_analysis"] == SEED_RAW_RUNS
    assert body["orphans"] == 0
    assert not (api_client.ctx.settings.vault_path / REPORT_PATH).exists()


def test_summary_follows_vault_changes(api_client: ApiTestClient) -> None:
    ctx = api_client.ctx
    rel = "50_Concepts/Lonely.md"
    (ctx.settings.vault_path / rel).write_text(
        "---\ntype: concept\n---\n# Lonely\n", encoding="utf-8"
    )
    assert ctx.indexer is not None
    ctx.indexer.refresh_paths([rel])
    assert api_client.get("/api/audit/summary").json()["orphans"] == 1


def test_run_without_auditor_worker_answers_service_unavailable(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post("/api/audit/run")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "workers_unavailable"


def test_run_queues_human_triggered_job_that_writes_report(
    app_settings: Settings,
) -> None:
    installers = [notifications.install, supervisor.install, vault_auditor.install]
    app = create_app(app_settings, service_installers=installers)
    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        response = client.post("/api/audit/run")
        assert response.status_code == 202
        job = response.json()["job"]
        assert job["kind"] == "vault_audit"
        assert job["key"] == TODAY
        jobs = client.ctx.services.get(SUPERVISOR).jobs
        finished = jobs.wait(job["id"], JOB_WAIT_S)
        assert finished is not None
        assert finished.state == "succeeded"
        assert finished.result is not None
        assert finished.result["path"] == REPORT_PATH
        assert set(finished.result["summary"]) == SUMMARY_KEYS
        assert (client.ctx.settings.vault_path / REPORT_PATH).is_file()
        assert client.ctx.audit is not None
        records = client.ctx.audit.tail(50, result="allowed")
        writers = {
            (record.origin, record.origin_detail)
            for record in records
            if record.path == REPORT_PATH
        }
        assert writers <= {
            ("agent", "worker:vault_auditor"),
            ("human_triggered", "worker:vault_auditor"),
        }
        assert writers


def test_reports_lists_audit_notes_latest_first_with_limit(
    api_client: ApiTestClient,
) -> None:
    ctx = api_client.ctx
    put_report(ctx, "2026-09-22", BUILTIN_PROFILE_ID)
    newest = put_report(ctx, "2026-10-06", CLONE_PROFILE_ID)
    put_report(ctx, "2026-09-29", BUILTIN_PROFILE_ID)
    response = api_client.get("/api/audit/reports", params={"limit": 2})
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["date"] for item in items] == ["2026-10-06", "2026-09-29"]
    first = items[0]
    assert set(first) == {"path", "name", "date", "profile", "mtime", "sha256"}
    assert first["path"] == newest
    assert first["name"] == "Weekly_Audit_2026-10-06"
    assert first["profile"] == CLONE_PROFILE_ID
    data = (ctx.settings.vault_path / newest).read_bytes()
    assert first["sha256"] == hashlib.sha256(data).hexdigest()
    assert isinstance(first["mtime"], str)


def test_reports_default_lists_every_report_up_to_twenty(
    api_client: ApiTestClient,
) -> None:
    put_report(api_client.ctx, "2026-09-29", BUILTIN_PROFILE_ID)
    response = api_client.get("/api/audit/reports")
    assert [item["date"] for item in response.json()["items"]] == ["2026-09-29"]


def test_reports_limit_below_one_is_validation_error(
    api_client: ApiTestClient,
) -> None:
    response = api_client.get("/api/audit/reports", params={"limit": 0})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
