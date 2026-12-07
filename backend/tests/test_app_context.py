"""AppContext: service wiring, the first-run states and the service registry."""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from backend import app_context, services
from backend.app_context import (
    NOTIFICATIONS,
    WORKERS,
    AppContext,
    ServiceAlreadyRegisteredError,
    ServiceKey,
    ServiceNotRegisteredError,
    ServiceRegistry,
    ToolCapabilities,
    build_context,
    probe_tools,
)
from backend.core import notifications
from backend.core.guardrails import WriteOrigin
from backend.core.knap_runner import KNAP_BIN, KnapRunner
from backend.core.proc import KILL_GRACE_S
from backend.core.profile_registry import ProfileNotFoundError
from backend.core.vault_indexer import Indexer
from backend.core.vault_state import InstanceLockedError, VaultAdoptionError
from backend.settings import Settings, build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    app_environ,
    clone_builtin_profile,
)
from backend.workers.supervisor import STOP_GRACE_S


@dataclass
class _Clipper:
    name: str


@dataclass
class _Workers:
    items: Sequence[object]

    def status(self) -> Sequence[object]:
        return self.items


@dataclass
class _Notifications:
    count: int

    def open_count(self) -> int:
        return self.count


@dataclass(frozen=True)
class _WorkerStatus:
    name: str
    state: str


CLIPPER = ServiceKey("web_clipper", _Clipper)


def _settings(
    tmp_path: Path, *, vault_exists: bool = True, **overrides: str
) -> Settings:
    """Settings over ``tmp_path``; an existing empty vault folder gets seeded."""
    vault = tmp_path / "vault"
    state = tmp_path / "state"
    profiles = tmp_path / "user_profiles"
    folders = (state, profiles, vault) if vault_exists else (state, profiles)
    for folder in folders:
        folder.mkdir(exist_ok=True)
    return build_settings(app_environ(vault, state, profiles, **overrides))


def _git(vault: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(vault), *args], capture_output=True, text=True, check=True
    )
    return result.stdout


# --- service registry -----------------------------------------------------------------


def test_service_registry_get_returns_registered_service() -> None:
    registry = ServiceRegistry()
    clipper = _Clipper("clip")

    registry.register(CLIPPER, clipper)

    assert registry.get(CLIPPER) is clipper
    assert registry.find(CLIPPER) is clipper
    assert CLIPPER in registry


def test_service_registry_missing_key_raises_clear_error() -> None:
    registry = ServiceRegistry()

    with pytest.raises(ServiceNotRegisteredError, match="web_clipper"):
        registry.get(CLIPPER)
    assert registry.find(CLIPPER) is None


def test_service_registry_second_registration_is_refused() -> None:
    registry = ServiceRegistry()
    registry.register(CLIPPER, _Clipper("one"))

    with pytest.raises(ServiceAlreadyRegisteredError, match="web_clipper"):
        registry.register(CLIPPER, _Clipper("two"))


def test_service_registry_wrong_type_is_refused() -> None:
    registry = ServiceRegistry()

    with pytest.raises(TypeError, match="web_clipper"):
        registry.register(CLIPPER, "not a clipper")  # type: ignore[arg-type]


def test_service_registry_checks_protocol_keys_by_shape() -> None:
    registry = ServiceRegistry()

    registry.register(NOTIFICATIONS, _Notifications(2))

    with pytest.raises(TypeError, match="workers"):
        registry.register(WORKERS, _Notifications(1))  # type: ignore[arg-type]


def test_service_registry_lifecycle_order_is_registration_order() -> None:
    registry = ServiceRegistry()
    first, second = _Lifecycle("first"), _Lifecycle("second")

    registry.register(ServiceKey("first", _Lifecycle), first, lifecycle=True)
    registry.register(ServiceKey("second", _Lifecycle), second, lifecycle=True)
    registry.register(CLIPPER, _Clipper("plain"))

    assert registry.lifecycles() == [first, second]


@pytest.mark.parametrize(
    "name",
    [
        "ServiceKey",
        "ServiceRegistry",
        "ServiceNotRegisteredError",
        "ServiceAlreadyRegisteredError",
        "ManagedService",
    ],
)
def test_service_registry_names_are_reexported_from_services_module(
    name: str,
) -> None:
    assert getattr(app_context, name) is getattr(services, name)


@dataclass
class _Lifecycle:
    name: str

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


# --- first run (docs 02 8.3) ----------------------------------------------------------


def test_empty_vault_is_seeded_and_ready_for_writes(app_ctx: AppContext) -> None:
    vault = app_ctx.vault_state.vault_path

    assert app_ctx.vault_state.condition == "initialized"
    assert (vault / ".labsb" / "vault.yaml").is_file()
    assert (vault / ".git").is_dir()
    assert app_ctx.registry.active_id() == BUILTIN_PROFILE_ID
    assert app_ctx.audit is not None
    assert app_ctx.indexer is not None
    assert app_ctx.indexer.status == "ready"
    assert app_ctx.status().index == "ready"


def test_missing_vault_is_unavailable_without_vault_services(tmp_path: Path) -> None:
    settings = _settings(tmp_path, vault_exists=False)

    ctx = build_context(settings)
    try:
        status = ctx.status()
        assert status.vault == "unavailable"
        assert status.reason == "missing"
        assert ctx.audit is None and ctx.indexer is None and ctx.writer is None
        assert not ctx.vault_ready()
        ctx.start_index()  # nothing to build; must not fail
    finally:
        ctx.close()
    assert not settings.vault_path.exists()


def test_foreign_folder_requires_adoption_and_writes_nothing(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    note = settings.vault_path / "Existing.md"
    note.write_text("# mine\n", encoding="utf-8")

    ctx = build_context(settings)
    try:
        assert ctx.status().vault == "adoption_required"
        assert ctx.indexer is None
        assert ctx.registry.active_id() is None
    finally:
        ctx.close()
    assert sorted(p.name for p in settings.vault_path.iterdir()) == ["Existing.md"]


def test_adopt_initializes_vault_activates_profile_and_builds_index(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    (settings.vault_path / "Existing.md").write_text("# mine\n", encoding="utf-8")
    ctx = build_context(settings)
    try:
        clone_builtin_profile(ctx.registry)
        status = ctx.adopt(CLONE_PROFILE_ID)
        assert status.vault == "initialized"
        assert ctx.registry.active_id() == CLONE_PROFILE_ID
        assert ctx.vault_state.active_profile() == CLONE_PROFILE_ID
        assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        assert ctx.indexer is not None
        assert ctx.indexer.find_by_name("Existing") == ["Existing.md"]
    finally:
        ctx.close()


def test_adopt_unknown_profile_is_refused_before_writing(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    (settings.vault_path / "Existing.md").write_text("# mine\n", encoding="utf-8")
    ctx = build_context(settings)
    try:
        with pytest.raises(ProfileNotFoundError):
            ctx.adopt("no-such-profile")
        assert ctx.status().vault == "adoption_required"
    finally:
        ctx.close()
    assert not (settings.vault_path / ".labsb").exists()


def test_adopt_initialized_vault_is_not_adoptable(app_ctx: AppContext) -> None:
    with pytest.raises(VaultAdoptionError) as caught:
        app_ctx.adopt(BUILTIN_PROFILE_ID)

    assert caught.value.code == "vault_not_adoptable"


def test_restart_keeps_stored_active_profile(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    first = build_context(settings)
    first.close()
    restarted = build_context(_settings(tmp_path, ACTIVE_PROFILE=CLONE_PROFILE_ID))
    try:
        assert restarted.registry.active_id() == BUILTIN_PROFILE_ID
    finally:
        restarted.close()


REMOVED_PROFILE_ID: Final = "evidence-lab"
"""A built-in profile of earlier versions that is no longer shipped."""
OLD_VAULT_YAML: Final = (
    "format_version: 1\n"
    'vault_id: "3f6c1d0a-9b7e-4c55-8a21-5e0f6d2b7c14"\n'
    'created_at: "2026-10-01T10:00:00+09:00"\n'
    "bootstrap: seeded\n"
    f"active_profile: {REMOVED_PROFILE_ID}\n"
)


def _old_vault_settings(tmp_path: Path) -> Settings:
    """A vault made by an earlier version whose active profile no longer exists."""
    settings = _settings(tmp_path)
    labsb = settings.vault_path / ".labsb"
    labsb.mkdir()
    (labsb / "vault.yaml").write_text(OLD_VAULT_YAML, encoding="utf-8")
    note = settings.vault_path / "10_Samples" / "S-261006-01.md"
    note.parent.mkdir()
    note.write_text("---\ntype: sample\n---\n# S-261006-01\n", encoding="utf-8")
    return settings


def test_old_vault_with_removed_profile_opens_without_active_profile(
    tmp_path: Path,
) -> None:
    """01 12: the stored id is kept, nothing is active until a profile is chosen."""
    from backend.main import create_app
    from backend.tests.conftest import open_api_client

    settings = _old_vault_settings(tmp_path)

    with open_api_client(create_app(settings)) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        status = client.get("/api/status").json()
        assert (status["vault"], status["active_profile"]) == ("initialized", None)
        assert client.ctx.vault_state.active_profile() == REMOVED_PROFILE_ID
        presets = client.get("/api/tables/presets")
        assert presets.json()["error"]["code"] == "no_active_profile"

        switched = client.put(
            "/api/profiles/active", json={"profile_id": BUILTIN_PROFILE_ID}
        )

        assert switched.status_code == 200, switched.text
        assert client.ctx.registry.active_id() == BUILTIN_PROFILE_ID
        assert client.ctx.vault_state.active_profile() == BUILTIN_PROFILE_ID
    note = settings.vault_path / "10_Samples" / "S-261006-01.md"
    assert note.read_text(encoding="utf-8").startswith("---\ntype: sample\n")


def test_second_context_on_same_state_is_refused(app_ctx: AppContext) -> None:
    with pytest.raises(InstanceLockedError):
        build_context(app_ctx.settings)


def test_close_releases_instance_lock(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    build_context(settings).close()

    again = build_context(settings)
    again.close()


def test_close_commits_human_edits(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    ctx = build_context(settings)
    vault = ctx.vault_state.vault_path
    (vault / "Edited in Obsidian.md").write_text("# edit\n", encoding="utf-8")

    ctx.close()

    subjects = _git(vault, "log", "--format=%s").splitlines()
    assert subjects[0].startswith("[human] edits")
    assert _git(vault, "status", "--porcelain") == ""


# --- the final [human] commit when a job was abandoned (02 7.3, 03 1.3) --------------

SHORT_WAIT_S: Final = 0.2
JOIN_TIMEOUT_S: Final = 5.0
COMPOSE_STOP_GRACE_S: Final = 30.0
"""``stop_grace_period`` of docker-compose.yml (07 4.2, D-25)."""
EDITED_NOTE: Final = "Edited in Obsidian.md"


@dataclass
class _AbandonedJob:
    """An agent batch that keeps the writer's batch mutex until released."""

    holding: threading.Event
    release: threading.Event
    thread: threading.Thread

    def end(self) -> None:
        self.release.set()
        self.thread.join(JOIN_TIMEOUT_S)


def _abandoned_job(ctx: AppContext) -> _AbandonedJob:
    writer = ctx.writer
    assert writer is not None
    holding, release = threading.Event(), threading.Event()

    def run() -> None:
        with writer.batch(WriteOrigin.AGENT, "worker:ppt_watcher", "abandoned job"):
            holding.set()
            release.wait(JOIN_TIMEOUT_S)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert holding.wait(JOIN_TIMEOUT_S)
    return _AbandonedJob(holding, release, thread)


def _close_while_job_holds_mutex(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> float:
    """Edit a file, close with the mutex held; returns how long close() took."""
    ctx = build_context(settings)
    (ctx.vault_state.vault_path / EDITED_NOTE).write_text("# edit\n", encoding="utf-8")
    job = _abandoned_job(ctx)
    try:
        started = time.monotonic()
        with caplog.at_level(logging.WARNING):
            ctx.close()
        return time.monotonic() - started
    finally:
        job.end()


def test_close_with_batch_mutex_held_gives_up_after_bounded_wait_and_keeps_edits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(app_context, "FINAL_HUMAN_COMMIT_WAIT_S", SHORT_WAIT_S)
    settings = _settings(tmp_path)

    took = _close_while_job_holds_mutex(settings, caplog)

    assert SHORT_WAIT_S <= took < JOIN_TIMEOUT_S
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "[human]" in warnings[0].getMessage()
    vault = settings.vault_path
    assert not _git(vault, "log", "-1", "--format=%s").startswith("[human]")
    status = _git(vault, "status", "--porcelain", "--untracked-files=all")
    assert EDITED_NOTE in status


def test_next_start_commits_edits_left_by_abandoned_final_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(app_context, "FINAL_HUMAN_COMMIT_WAIT_S", SHORT_WAIT_S)
    settings = _settings(tmp_path)
    _close_while_job_holds_mutex(settings, caplog)

    restarted = build_context(settings)
    try:
        assert restarted.status().vault == "initialized"
        assert restarted.status().git == "ok"
        restarted.arm_human_commit_timer()
        assert restarted.git.human_edits_pending
        # The idle timer's action (02 7.3: tests call it instead of waiting).
        restarted.commit_human_edits()
    finally:
        restarted.close()

    vault = settings.vault_path
    subject = _git(vault, "log", "-1", "--format=%s")
    assert subject.startswith("[human] edits")
    assert EDITED_NOTE in _git(vault, "show", "--name-only", "--format=", "HEAD")
    assert _git(vault, "status", "--porcelain") == ""


def test_final_human_commit_wait_fits_into_compose_stop_grace() -> None:
    worst_case = STOP_GRACE_S + KILL_GRACE_S + app_context.FINAL_HUMAN_COMMIT_WAIT_S

    assert 0 < app_context.FINAL_HUMAN_COMMIT_WAIT_S
    assert worst_case < COMPOSE_STOP_GRACE_S


# --- the start-up index build (docs 02 9.5) -------------------------------------------


def _failing_subtree_work(
    monkeypatch: pytest.MonkeyPatch, failures: int | None
) -> list[str]:
    """Make the indexer's vault walk fail ``failures`` times (``None``: always)."""
    calls: list[str] = []
    real = Indexer._subtree_work

    def flaky(self: Indexer, *args: object) -> object:
        calls.append("walk")
        if failures is None or len(calls) <= failures:
            raise OSError("vault folder briefly unavailable")
        return real(self, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(Indexer, "_subtree_work", flaky)
    return calls


def test_start_index_build_failure_is_retried_and_index_gets_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = build_context(_settings(tmp_path))
    try:
        calls = _failing_subtree_work(monkeypatch, failures=1)
        ctx.start_index()

        assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        assert len(calls) == 2
        assert ctx.indexer is not None
        assert ctx.indexer.watch_mode == "poll"
    finally:
        ctx.close()


def test_start_index_build_that_keeps_failing_still_starts_watcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = build_context(_settings(tmp_path))
    try:
        _failing_subtree_work(monkeypatch, failures=None)
        ctx.start_index()

        assert not ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        assert ctx.index_ready.is_set()
        assert ctx.status().index == "building"
        assert ctx.indexer is not None
        assert ctx.indexer.watch_mode == "poll"
    finally:
        ctx.close()


# --- status (docs 05 3.1) -------------------------------------------------------------


def test_status_payload_has_vault_fields_and_app_extras(app_ctx: AppContext) -> None:
    payload = app_ctx.status_payload()

    assert payload["vault"] == "initialized"
    assert payload["git"] == "ok"
    assert payload["index"] == "ready"
    assert payload["audit"] == "ok"
    assert payload["policy"] == "ok"
    assert payload["watch_mode"] == "poll"
    assert payload["active_profile"] == BUILTIN_PROFILE_ID
    assert payload["claude"] == {
        "enabled": False,
        "model": "claude-sonnet-5-5",
        "reason": "no_api_key",
        "last_error": None,
    }
    assert payload["workers"] == []
    assert payload["open_notifications"] == 0


def test_status_payload_reads_registered_workers_and_notifications(
    app_ctx: AppContext,
) -> None:
    app_ctx.services.register(WORKERS, _Workers([_WorkerStatus("analyzer", "idle")]))
    app_ctx.services.register(NOTIFICATIONS, _Notifications(3))

    payload = app_ctx.status_payload()

    assert payload["workers"] == [{"name": "analyzer", "state": "idle"}]
    assert payload["open_notifications"] == 3


def test_claude_is_enabled_with_a_key(tmp_path: Path) -> None:
    ctx = build_context(_settings(tmp_path), api_key="sk-ant-test-key")
    try:
        assert ctx.claude.status().enabled is True
    finally:
        ctx.close()


# --- tools (docs 03 1.4) --------------------------------------------------------------


def test_probe_tools_finds_the_pinned_knap() -> None:
    tools = probe_tools(KnapRunner([str(KNAP_BIN)]))

    assert tools.knap is True
    assert "knap" not in tools.reasons
    for name in ("clip_bridge", "ppt_render"):
        assert getattr(tools, name) is (name not in tools.reasons)


def test_probe_tools_reports_missing_knap_with_a_reason(tmp_path: Path) -> None:
    tools = probe_tools(KnapRunner([str(tmp_path / "no-knap")]))

    assert tools.knap is False
    assert tools.reasons["knap"] == "not_installed"
    assert str(tmp_path) not in " ".join(tools.reasons.values())


def test_capabilities_log_line_with_every_tool_has_no_reasons() -> None:
    tools = ToolCapabilities(knap=True, clip_bridge=True, ppt_render=True)

    assert tools.log_line() == "capabilities knap=true clip_bridge=true ppt_render=true"


def test_capabilities_log_line_names_the_reason_of_each_false_item() -> None:
    tools = ToolCapabilities(
        knap=False,
        clip_bridge=True,
        ppt_render=False,
        reasons={"ppt_render": "timeout", "knap": "not_installed"},
    )

    assert tools.log_line() == (
        "capabilities knap=false clip_bridge=true ppt_render=false"
        " (knap: not_installed, ppt_render: timeout)"
    )


def test_build_context_uses_the_given_tool_probe(tmp_path: Path) -> None:
    fixed = ToolCapabilities(knap=False, clip_bridge=True, ppt_render=False)

    ctx = build_context(_settings(tmp_path), tool_probe=lambda runner: fixed)
    try:
        assert ctx.tools is fixed
    finally:
        ctx.close()


# --- profile changes (docs 03 1.3, 05 3.12) -------------------------------------------


CLONE_ID = "my-lab"
CLONE_ATTACHMENTS = "_media"


def _record_profiles_changed(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> list[str | None]:
    published: list[str | None] = []
    monkeypatch.setattr(ctx.hub, "publish_profiles_changed", published.append)
    return published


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


def test_apply_profile_change_calls_every_listener_in_order(
    app_ctx: AppContext,
) -> None:
    calls: list[str] = []
    app_ctx.add_profile_listener(lambda: calls.append("first"))
    app_ctx.add_profile_listener(lambda: calls.append("second"))

    app_ctx.apply_profile_change()

    assert calls == ["first", "second"]
    assert app_ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def test_apply_profile_change_failing_listener_is_logged_and_others_run(
    app_ctx: AppContext, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []

    def broken() -> None:
        raise RuntimeError("listener broke")

    app_ctx.add_profile_listener(broken)
    app_ctx.add_profile_listener(lambda: calls.append("after"))

    with caplog.at_level(logging.ERROR, logger="backend.app_context"):
        app_ctx.apply_profile_change()

    assert calls == ["after"]
    assert any("listener broke" in (r.exc_text or "") for r in caplog.records)
    assert app_ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def test_apply_profile_change_rebuilds_policy_and_hands_it_to_writer(
    app_ctx: AppContext,
) -> None:
    previous = app_ctx.policy

    app_ctx.apply_profile_change()

    assert app_ctx.policy is not previous
    assert app_ctx.writer is not None
    assert app_ctx.writer.policy is app_ctx.policy
    assert app_ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def test_apply_profile_change_refreshes_writer_attachment_folders(
    app_ctx: AppContext,
) -> None:
    _clone_with_attachments(app_ctx, CLONE_ATTACHMENTS)
    assert app_ctx.writer is not None
    assert CLONE_ATTACHMENTS not in app_ctx.writer.paths.attachment_dirs

    app_ctx.apply_profile_change()

    assert CLONE_ATTACHMENTS in app_ctx.writer.paths.attachment_dirs
    assert app_ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def test_apply_profile_change_rebuilds_index_and_publishes_profiles_changed(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    published = _record_profiles_changed(app_ctx, monkeypatch)
    rebuilt: list[str | None] = []
    assert app_ctx.indexer is not None
    original = app_ctx.indexer.on_profiles_changed

    def spy() -> bool:
        rebuilt.append(app_ctx.registry.active_id())
        return original()

    monkeypatch.setattr(app_ctx.indexer, "on_profiles_changed", spy)

    app_ctx.apply_profile_change()

    assert app_ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
    assert rebuilt == [BUILTIN_PROFILE_ID]
    assert published == [BUILTIN_PROFILE_ID]


def test_apply_profile_change_listeners_run_after_profiles_changed_event(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    published = _record_profiles_changed(app_ctx, monkeypatch)
    seen_by_listener: list[int] = []
    app_ctx.add_profile_listener(lambda: seen_by_listener.append(len(published)))

    app_ctx.apply_profile_change()

    assert seen_by_listener == [1]
    assert app_ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def test_apply_profile_change_without_vault_services_updates_policy_and_listeners(
    tmp_path: Path,
) -> None:
    ctx = build_context(_settings(tmp_path, vault_exists=False))
    calls: list[str] = []
    try:
        previous = ctx.policy
        ctx.add_profile_listener(lambda: calls.append("called"))

        ctx.apply_profile_change()

        assert ctx.policy is not previous
        assert ctx.writer is None
        assert calls == ["called"]
    finally:
        ctx.close()


# --- profile_invalid notifications (docs 01 1.2, 03 8.2) ------------------------------


BROKEN_ID = "broken-lab"
OTHER_BROKEN_ID = "other-broken-lab"
BROKEN_YAML = "id: [not closed\n"


def _notification_service(ctx: AppContext) -> notifications.NotificationService:
    return notifications.register(ctx)


def _write_profile(ctx: AppContext, profile_id: str, text: str) -> Path:
    profile_yaml = ctx.settings.user_profiles_path / profile_id / "profile.yaml"
    profile_yaml.parent.mkdir(parents=True, exist_ok=True)
    profile_yaml.write_text(text, encoding="utf-8")
    ctx.registry.reload()
    return profile_yaml


def _profile_problems(
    service: notifications.NotificationService,
) -> list[notifications.Notification]:
    return [item for item in service.list() if item.type == "profile_invalid"]


def test_report_profile_problems_raises_one_notification_per_invalid_profile(
    app_ctx: AppContext,
) -> None:
    service = _notification_service(app_ctx)
    _write_profile(app_ctx, BROKEN_ID, BROKEN_YAML)
    _write_profile(app_ctx, OTHER_BROKEN_ID, BROKEN_YAML)

    app_ctx.report_profile_problems()

    raised = _profile_problems(service)
    assert {str(item.params["profile_id"]) for item in raised} == {
        BROKEN_ID,
        OTHER_BROKEN_ID,
    }
    assert len(raised) == 2
    for item in raised:
        assert (item.severity, item.path) == ("warning", None)
        assert item.actions == ["dismiss"]
        assert item.params["source"] == "user"
        assert item.params["codes"] == ["yaml_error"]


def test_report_profile_problems_again_keeps_one_open_row_per_profile(
    app_ctx: AppContext,
) -> None:
    service = _notification_service(app_ctx)
    _write_profile(app_ctx, BROKEN_ID, BROKEN_YAML)

    app_ctx.report_profile_problems()
    app_ctx.report_profile_problems()

    [raised] = _profile_problems(service)
    assert raised.count == 1


def test_fixed_profile_resolves_its_profile_invalid(app_ctx: AppContext) -> None:
    service = _notification_service(app_ctx)
    app_ctx.registry.clone(BUILTIN_PROFILE_ID, CLONE_ID)
    profile_yaml = app_ctx.settings.user_profiles_path / CLONE_ID / "profile.yaml"
    valid_text = profile_yaml.read_text(encoding="utf-8")
    _write_profile(app_ctx, CLONE_ID, BROKEN_YAML)
    app_ctx.report_profile_problems()
    [raised] = _profile_problems(service)

    _write_profile(app_ctx, CLONE_ID, valid_text)
    app_ctx.report_profile_problems()

    assert _profile_problems(service) == []
    assert service.get(raised.id).state == "resolved"


def test_removed_profile_resolves_its_profile_invalid(app_ctx: AppContext) -> None:
    service = _notification_service(app_ctx)
    profile_yaml = _write_profile(app_ctx, BROKEN_ID, BROKEN_YAML)
    app_ctx.report_profile_problems()

    profile_yaml.unlink()
    app_ctx.registry.reload()
    app_ctx.report_profile_problems()

    assert _profile_problems(service) == []


def test_changed_errors_replace_the_open_profile_invalid(app_ctx: AppContext) -> None:
    service = _notification_service(app_ctx)
    _write_profile(app_ctx, BROKEN_ID, BROKEN_YAML)
    app_ctx.report_profile_problems()
    [first] = _profile_problems(service)

    _write_profile(app_ctx, BROKEN_ID, "schema_version: 1\nid: broken-lab\n")
    app_ctx.report_profile_problems()

    [second] = _profile_problems(service)
    assert second.id != first.id
    assert second.params["codes"] != ["yaml_error"]
    assert service.get(first.id).state == "resolved"


def test_dismissed_profile_invalid_stays_silent_until_errors_change(
    app_ctx: AppContext,
) -> None:
    service = _notification_service(app_ctx)
    _write_profile(app_ctx, BROKEN_ID, BROKEN_YAML)
    app_ctx.report_profile_problems()
    [raised] = _profile_problems(service)
    service.dismiss(raised.id)

    app_ctx.report_profile_problems()

    assert _profile_problems(service) == []


def test_apply_profile_change_reports_profile_problems(app_ctx: AppContext) -> None:
    service = _notification_service(app_ctx)
    _write_profile(app_ctx, BROKEN_ID, BROKEN_YAML)

    app_ctx.apply_profile_change()

    assert [item.params["profile_id"] for item in _profile_problems(service)] == [
        BROKEN_ID
    ]
    assert app_ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def test_report_profile_problems_without_a_notification_service_does_nothing(
    app_ctx: AppContext,
) -> None:
    _write_profile(app_ctx, BROKEN_ID, BROKEN_YAML)

    app_ctx.report_profile_problems()

    assert NOTIFICATIONS not in app_ctx.services


def test_report_profile_problems_before_the_vault_exists_does_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ctx = build_context(_settings(tmp_path, vault_exists=False))
    try:
        _notification_service(ctx)
        _write_profile(ctx, BROKEN_ID, BROKEN_YAML)

        with caplog.at_level(logging.WARNING):
            ctx.report_profile_problems()

        assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    finally:
        ctx.close()
