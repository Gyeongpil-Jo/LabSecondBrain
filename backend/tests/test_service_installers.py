"""The wave-3 service installers together: lifespan start and stop, late writers."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from backend.app_context import NOTIFICATIONS, build_context
from backend.core import notifications
from backend.core.guardrails import WriteOrigin
from backend.core.notifications import NotificationService
from backend.main import create_app
from backend.plugin_api import JsonValue
from backend.settings import Settings, build_settings
from backend.tests.conftest import INDEX_READY_TIMEOUT_S, app_environ, open_api_client
from backend.workers import supervisor, web_clipper
from backend.workers.jobs import JOBS, Job, JobService
from backend.workers.supervisor import (
    SUPERVISOR,
    SupervisorClosedError,
    WorkerSupervisor,
)
from backend.workers.web_clipper import WEB_CLIPPER, WebClipper

WAVE_3_INSTALLERS = (notifications.install, supervisor.install, web_clipper.install)


@dataclass
class _RecordingNotifier:
    calls: list[str] = field(default_factory=list)

    def open_count(self) -> int:
        return len(self.calls)

    def notify(
        self,
        type: str,
        params: Mapping[str, JsonValue],
        fingerprint: str,
        *,
        path: str | None = None,
    ) -> object:
        self.calls.append(type)
        return None


def test_app_with_wave3_installers_starts_and_stops_cleanly(
    app_settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    app = create_app(app_settings, service_installers=WAVE_3_INSTALLERS)

    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        services = client.ctx.services
        assert isinstance(services.get(NOTIFICATIONS), NotificationService)
        assert isinstance(services.get(SUPERVISOR), WorkerSupervisor)
        assert isinstance(services.get(JOBS), JobService)
        assert isinstance(services.get(WEB_CLIPPER), WebClipper)
        status = client.get("/api/status")
        assert status.status_code == 200
        assert status.json()["workers"] == []
        assert status.json()["open_notifications"] == 0
        assert client.get("/api/jobs").json()["items"] == []
        assert client.get("/api/notifications").status_code == 200
        running = services.get(SUPERVISOR)

    with pytest.raises(SupervisorClosedError):
        running.submit(Job("knowledge_sync", "", WriteOrigin.HUMAN_TRIGGERED))
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []


def test_adopted_vault_writer_raises_through_installed_notifier(
    tmp_path: Path,
) -> None:
    folders = [tmp_path / name for name in ("vault", "state", "user_profiles")]
    for folder in folders:
        folder.mkdir()
    (folders[0] / "Existing.md").write_text("# mine\n", encoding="utf-8")
    ctx = build_context(build_settings(app_environ(*folders)))
    notifier = _RecordingNotifier()
    try:
        ctx.services.register(NOTIFICATIONS, notifier)
        assert ctx.writer is None

        ctx.adopt("device-lineage-eln")

        assert ctx.writer is not None
        assert ctx.writer._notifier is notifier
    finally:
        ctx.close()
