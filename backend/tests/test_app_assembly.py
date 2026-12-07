"""The assembled application of Step 3 (docs 03 1.1, 1.3, 8.2, 04 5.3, 02 7.2).

- ``backend.main`` lists every service and route installer in the wave-3 order,
  and the module-level app (what uvicorn serves) uses those lists.
- The default app registers every service, answers ``/api/health`` and
  ``/api/status`` (with the four workers), and shuts down cleanly with the final
  ``[human]`` commit.
- Confirming a notification queues its stored action through the supervisor and
  resolves the notification when the job succeeds; without a worker for the kind
  it answers ``executed: false`` with ``workers_unavailable`` (03 8.2).
- ``apply_profile_change()`` recomputes the Git exclusion of generated attachment
  folders, and ``close()`` waits for a running profile-change rebuild.
"""

from __future__ import annotations

import contextlib
import copy
import logging
import logging.config
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

import pytest
import uvicorn.config

from backend import main
from backend.app_context import (
    NOTIFICATIONS,
    WORKERS,
    AppContext,
    ToolCapabilities,
    build_context,
)
from backend.core import assistant, notifications
from backend.core.assistant import ASSISTANT
from backend.core.notifications import NotificationAction, NotificationService
from backend.mcp_server import mount
from backend.mcp_server.mount import MCP_HTTP, McpHttpService, mount_mcp
from backend.settings import Settings, build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)
from backend.tests.worker_fakes import WAIT_TIMEOUT_S, FakeWorker
from backend.workers import (
    knowledge_linker,
    measurement_analyzer,
    ppt_watcher,
    supervisor,
    vault_auditor,
    web_clipper,
)
from backend.workers.jobs import JOBS, Job
from backend.workers.knowledge_linker import KNOWLEDGE_LINKER
from backend.workers.measurement_analyzer import MEASUREMENT_ANALYZER
from backend.workers.ppt_watcher import PPT_WATCHER
from backend.workers.supervisor import (
    SUPERVISOR,
    WORKER_VAULT_AUDITOR,
    SupervisorClosedError,
    WorkerSupervisor,
)
from backend.workers.vault_auditor import VAULT_AUDITOR
from backend.workers.web_clipper import WEB_CLIPPER

EXPECTED_SERVICE_INSTALLERS: Final = (
    notifications.install,
    supervisor.install,
    measurement_analyzer.install,
    ppt_watcher.install,
    knowledge_linker.install,
    vault_auditor.install,
    web_clipper.install,
    assistant.install,
    mount.install,
)
"""wave-3B 1.1: notifications, supervisor, workers, assistant, MCP."""
EXPECTED_ROUTE_INSTALLERS: Final = (mount_mcp,)
SERVICE_KEYS: Final = (
    NOTIFICATIONS,
    WORKERS,
    SUPERVISOR,
    JOBS,
    MEASUREMENT_ANALYZER,
    PPT_WATCHER,
    KNOWLEDGE_LINKER,
    VAULT_AUDITOR,
    WEB_CLIPPER,
    ASSISTANT,
    MCP_HTTP,
)
WORKER_NAMES: Final = {
    "measurement_analyzer",
    "ppt_watcher",
    "knowledge_linker",
    "vault_auditor",
}
MCP_PATHS: Final = {"/mcp", "/mcp/"}
HUMAN_EDIT: Final = "Edited while running.md"
HUMAN_COMMIT_PREFIX: Final = "[human] edits"
POLL_INTERVAL_S: Final = 0.05

CONFIRMED_TYPE: Final = "analysis_missing_conditions"
CONFIRMED_NOTE: Final = "25_Sim_Runs/SIM-261112-02.md"
CONFIRMED_WAIVE: Final = ["missing_conditions"]
PPT_FAILED: Final = "ppt_failed"
DECK_SOURCE: Final = "apoE-FH/LabMeeting-261118.pptx"
FAKE_ANALYZER: Final = "fake_analyzer"

CLONE_ID: Final = "my-lab"
CLONE_ATTACHMENTS: Final = "_media"
BROKEN_PROFILE: Final = "broken-lab"


# --- helpers --------------------------------------------------------------------------


def _quiet_settings(tmp_path: Path) -> Settings:
    """An empty, unseeded vault and an empty PPT folder: the first tick is short."""
    folders = [tmp_path / name for name in ("vault", "state", "user_profiles", "ppt")]
    for folder in folders:
        folder.mkdir()
    vault, state, user_profiles, ppt = folders
    environ = app_environ(
        vault,
        state,
        user_profiles,
        SEED_SAMPLE_VAULT="false",
        PPT_WATCH_PATH=str(ppt),
    )
    return build_settings(environ)


def _git(vault: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(vault), *args], capture_output=True, text=True, check=True
    )
    return result.stdout


def _wait_until(condition: Callable[[], bool], timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(POLL_INTERVAL_S)
    return condition()


def _route_paths(app: object) -> set[str]:
    return {str(getattr(route, "path", "")) for route in getattr(app, "routes", [])}


def _first_audit_done(workers: WorkerSupervisor) -> bool:
    """The first tick's weekly audit (the only job of a quiet vault) has ended."""
    return any(
        item.name == WORKER_VAULT_AUDITOR and item.last_run_at is not None
        for item in workers.status()
    )


def _notification_service(client: ApiTestClient) -> NotificationService:
    service = client.ctx.services.get(NOTIFICATIONS)
    assert isinstance(service, NotificationService)
    return service


def _register_fake_analyzer(worker: FakeWorker) -> Callable[[AppContext], None]:
    def install(ctx: AppContext) -> None:
        ctx.services.get(SUPERVISOR).register(worker)

    return install


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[AppContext]:
    """A seeded context with the index ready; closed after the test."""
    folders = [tmp_path / name for name in ("vault", "state", "user_profiles")]
    for folder in folders:
        folder.mkdir()
    context = build_context(build_settings(app_environ(*folders)))
    try:
        context.start_index()
        assert context.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield context
    finally:
        context.close()


# --- the default installer lists ------------------------------------------------------


def test_default_installers_follow_the_wave_3_order() -> None:
    assert main.DEFAULT_SERVICE_INSTALLERS == EXPECTED_SERVICE_INSTALLERS
    assert main.DEFAULT_ROUTE_INSTALLERS == EXPECTED_ROUTE_INSTALLERS


def test_module_level_app_uses_the_default_installers() -> None:
    state = main.app.state
    assert tuple(state.service_installers) == EXPECTED_SERVICE_INSTALLERS
    assert tuple(state.route_installers) == EXPECTED_ROUTE_INSTALLERS
    assert MCP_PATHS <= _route_paths(main.app)


def test_create_app_keeps_the_installers_a_caller_passes(
    app_settings: Settings,
) -> None:
    app = main.create_app(app_settings, service_installers=[notifications.install])

    assert tuple(app.state.service_installers) == (notifications.install,)
    assert tuple(app.state.route_installers) == ()
    assert not MCP_PATHS & _route_paths(app)


# --- the default app ------------------------------------------------------------------


def test_default_app_registers_every_service_and_answers_health_and_status(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    settings = _quiet_settings(tmp_path)
    app = main.create_app(
        settings,
        route_installers=main.DEFAULT_ROUTE_INSTALLERS,
        service_installers=main.DEFAULT_SERVICE_INSTALLERS,
    )

    with open_api_client(app) as client:
        ctx = client.ctx
        assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        assert [key.name for key in SERVICE_KEYS if key not in ctx.services] == []
        mcp_service = ctx.services.get(MCP_HTTP)
        assert isinstance(mcp_service, McpHttpService)
        assert mcp_service.wait_running(INDEX_READY_TIMEOUT_S)
        assert client.get("/api/health").status_code == 200
        status = client.get("/api/status")
        assert status.status_code == 200
        assert {item["name"] for item in status.json()["workers"]} == WORKER_NAMES
        running = ctx.services.get(SUPERVISOR)
        assert _wait_until(lambda: _first_audit_done(running), INDEX_READY_TIMEOUT_S)
        assert running.wait_idle(INDEX_READY_TIMEOUT_S)
        (settings.vault_path / HUMAN_EDIT).write_text("# by hand\n", encoding="utf-8")

    with pytest.raises(SupervisorClosedError):
        running.submit(Job("vault_audit", "", notifications.CONFIRM_ORIGIN))
    assert not mcp_service.running
    subjects = _git(settings.vault_path, "log", "--format=%s").splitlines()
    assert subjects[0].startswith(HUMAN_COMMIT_PREFIX)
    assert HUMAN_EDIT in _git(settings.vault_path, "show", "--name-only", "HEAD")
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []
    build_context(settings).close()  # the instance lock was released


# --- start-up reports (03 1.4, 07 4.4, 01 1.2) ----------------------------------------


def test_start_up_logs_one_capabilities_line_with_reasons(
    app_settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    tools = ToolCapabilities(
        knap=True,
        clip_bridge=False,
        ppt_render=False,
        reasons={"clip_bridge": "not_installed", "ppt_render": "timeout"},
    )
    app = main.create_app(app_settings, tool_probe=lambda knap: tools)

    with caplog.at_level(logging.INFO):
        with open_api_client(app) as client:
            assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)

    lines = [
        r.getMessage() for r in caplog.records if r.getMessage().startswith("capab")
    ]
    assert lines == [
        "capabilities knap=true clip_bridge=false ppt_render=false"
        " (clip_bridge: not_installed, ppt_render: timeout)"
    ]


def test_start_up_raises_profile_invalid_for_a_broken_user_profile(
    app_settings: Settings,
) -> None:
    broken = app_settings.user_profiles_path / BROKEN_PROFILE / "profile.yaml"
    broken.parent.mkdir(parents=True)
    broken.write_text("id: [not closed\n", encoding="utf-8")
    app = main.create_app(app_settings, service_installers=[notifications.install])

    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        raised = _notification_service(client).list()

    assert [(item.type, item.params) for item in raised] == [
        (
            "profile_invalid",
            {"profile_id": BROKEN_PROFILE, "source": "user", "codes": ["yaml_error"]},
        )
    ]


# --- confirm -> job (03 8.2) ----------------------------------------------------------


def test_confirm_queues_stored_action_through_supervisor_and_resolves_on_success(
    app_settings: Settings,
) -> None:
    worker = FakeWorker(FAKE_ANALYZER, {"analyze"})
    app = main.create_app(
        app_settings,
        service_installers=[
            notifications.install,
            supervisor.install,
            _register_fake_analyzer(worker),
        ],
    )

    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        service = _notification_service(client)
        notification = service.notify(
            CONFIRMED_TYPE, {"field": "input"}, "note-sha", path=CONFIRMED_NOTE
        )
        assert notification is not None

        response = client.post(f"/api/notifications/{notification.id}/confirm")

        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert result["executed"] is True
        jobs = client.ctx.services.get(JOBS)
        assert jobs.wait(str(result["job_id"]), WAIT_TIMEOUT_S) is not None
        assert _wait_until(
            lambda: service.get(notification.id).state == "resolved", WAIT_TIMEOUT_S
        )

    [job] = worker.runs
    assert (job.kind, job.key) == ("analyze", CONFIRMED_NOTE)
    assert job.origin == notifications.CONFIRM_ORIGIN
    assert job.priority == notifications.CONFIRM_PRIORITY
    assert dict(job.payload) == {"waive": CONFIRMED_WAIVE}


def test_confirm_without_a_worker_for_the_kind_answers_workers_unavailable(
    app_settings: Settings,
) -> None:
    app = main.create_app(
        app_settings, service_installers=[notifications.install, supervisor.install]
    )

    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        service = _notification_service(client)
        notification = service.notify(
            PPT_FAILED,
            {"code": "unreadable"},
            "deck-sha",
            action=NotificationAction("ppt_import", DECK_SOURCE),
        )
        assert notification is not None

        response = client.post(f"/api/notifications/{notification.id}/confirm")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["result"]["executed"] is False
        assert body["result"]["reason"] == "workers_unavailable"
        assert body["notification"]["state"] == "open"


def test_confirm_after_supervisor_stopped_answers_workers_unavailable(
    app_settings: Settings,
) -> None:
    worker = FakeWorker(FAKE_ANALYZER, {"analyze"})
    app = main.create_app(
        app_settings,
        service_installers=[
            notifications.install,
            supervisor.install,
            _register_fake_analyzer(worker),
        ],
    )

    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        service = _notification_service(client)
        running = client.ctx.services.get(SUPERVISOR)
        notification = service.notify(
            CONFIRMED_TYPE, {"field": "input"}, "note-sha", path=CONFIRMED_NOTE
        )
        assert notification is not None
        assert running.stop_runner(WAIT_TIMEOUT_S)

        result = service.confirm(notification.id)

    assert (result.executed, result.reason) == (False, "workers_unavailable")
    assert worker.runs == []


# --- profile changes and shutdown (02 7.2, 03 1.3) ------------------------------------


def _clone_with_attachments(ctx: AppContext, folder: str) -> None:
    """A user clone of the built-in profile whose ``attachments`` role is ``folder``."""
    ctx.registry.clone(BUILTIN_PROFILE_ID, CLONE_ID)
    profile_yaml = ctx.settings.user_profiles_path / CLONE_ID / "profile.yaml"
    text = profile_yaml.read_text(encoding="utf-8")
    profile_yaml.write_text(
        text.replace("attachments: _attachments\n", f"attachments: {folder}\n"),
        encoding="utf-8",
    )
    ctx.registry.reload()


def test_apply_profile_change_git_excludes_new_generated_attachment_folders(
    ctx: AppContext,
) -> None:
    exclude = ctx.vault_state.vault_path / ".git" / "info" / "exclude"
    wanted = (
        f"{CLONE_ATTACHMENTS}/PPT_Imports/",
        f"{CLONE_ATTACHMENTS}/Analysis_Plots/",
    )
    assert not any(folder in exclude.read_text(encoding="utf-8") for folder in wanted)
    _clone_with_attachments(ctx, CLONE_ATTACHMENTS)

    ctx.apply_profile_change()

    lines = exclude.read_text(encoding="utf-8").splitlines()
    assert all(folder in lines for folder in wanted)
    assert "_attachments/PPT_Imports/" in lines
    assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def test_close_waits_for_a_running_profile_change_rebuild(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    indexer = ctx.indexer
    assert indexer is not None
    events: list[str] = []
    release = threading.Event()
    rebuilding = threading.Event()
    real_rebuild, real_close = indexer.on_profiles_changed, indexer.close

    def slow_rebuild() -> bool:
        rebuilding.set()
        release.wait(WAIT_TIMEOUT_S)
        result = real_rebuild()
        events.append("rebuilt")
        return result

    def recording_close() -> None:
        events.append("index closed")
        real_close()

    monkeypatch.setattr(indexer, "on_profiles_changed", slow_rebuild)
    monkeypatch.setattr(indexer, "close", recording_close)
    ctx.apply_profile_change()
    assert rebuilding.wait(WAIT_TIMEOUT_S)

    closer = threading.Thread(target=ctx.close)
    closer.start()
    closer.join(POLL_INTERVAL_S * 4)
    still_waiting = closer.is_alive()
    release.set()
    closer.join(WAIT_TIMEOUT_S)

    assert still_waiting
    assert not closer.is_alive()
    assert events == ["rebuilt", "index closed"]


# --- logging under uvicorn (04 ch. 6) -------------------------------------------------

UVICORN_LOGGERS: Final = ("", "backend", "uvicorn", "uvicorn.error", "uvicorn.access")
ACCESS_FORMAT: Final = '%s - "%s %s HTTP/%s" %d'
LEAKED_KEY: Final = "sk-ant-api03-LEAKED"


@contextlib.contextmanager
def _uvicorn_logging() -> Iterator[None]:
    """uvicorn's own ``LOGGING_CONFIG``; the previous logger state comes back."""
    loggers = [logging.getLogger(name) for name in UVICORN_LOGGERS]
    saved = [
        (lg, lg.handlers[:], lg.filters[:], lg.level, lg.propagate) for lg in loggers
    ]
    try:
        logging.getLogger().handlers.clear()
        logging.config.dictConfig(copy.deepcopy(uvicorn.config.LOGGING_CONFIG))
        yield
    finally:
        for lg, handlers, filters, level, propagate in saved:
            lg.handlers[:] = handlers
            lg.filters[:] = filters
            lg.setLevel(level)
            lg.propagate = propagate


def test_access_log_under_uvicorn_config_is_written_with_key_masked(
    capfd: pytest.CaptureFixture[str],
) -> None:
    with _uvicorn_logging():
        main.install_key_masking()
        logging.getLogger("uvicorn.access").info(
            ACCESS_FORMAT,
            "127.0.0.1:50000",
            "GET",
            f"/api/health?key={LEAKED_KEY}",
            "1.1",
            200,
        )
    captured = capfd.readouterr()
    text = captured.out + captured.err

    assert "Logging error" not in text
    assert LEAKED_KEY not in text
    assert '"GET /api/health?key=sk-ant-*** HTTP/1.1" 200' in text
