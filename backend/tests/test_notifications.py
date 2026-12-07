"""``NotificationService`` (docs 03 chapter 8)."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Final

import pytest

from backend.app_context import NOTIFICATIONS, AppContext
from backend.core.guardrails import WriteOrigin
from backend.core.notifications import (
    ACTION_ADOPT_PENDING,
    ACTION_ANALYZE,
    CLOSED_RETENTION_DAYS,
    NOTIFICATION_KINDS,
    REASON_WORKERS_UNAVAILABLE,
    UPDATE_EVENT_INTERVAL,
    NoActionError,
    Notification,
    NotificationAction,
    NotificationClosedError,
    NotificationEvent,
    NotificationNotFoundError,
    NotificationService,
    create_service,
    dedupe_key,
    install,
)
from backend.core.vault_state import prepare_app_database
from backend.core.vault_writer import IfMatchRequiredError, WriteConflictError
from backend.plugin_api import JsonValue
from backend.tests.conftest import FrozenClock
from backend.tests.test_vault_writer import WriterStack, build_stack

NOTE: Final = "20_Measurements/Raman/Raman-261007-01.md"
OTHER_NOTE: Final = "20_Measurements/Raman/Raman-261007-02.md"
KNOWLEDGE: Final = "30_Analysis/PPT_Knowledge/LabMeeting-261006.md"
KNOWLEDGE_TEXT: Final = (
    '---\ntype: ppt_knowledge\ntitle: "Lab meeting"\n---\n# Lab meeting\n\n'
    "Slide 01 links [[S-261006-01]].\n"
)
LINKER: Final = "worker:knowledge_linker"
VAULT_ID: Final = "vault-under-test"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- fakes and fixtures ---------------------------------------------------------------


@dataclass(frozen=True)
class FakeJob:
    id: str


@dataclass
class FakeSubmitter:
    """Records ``submit`` calls the way ``WorkerSupervisor.submit`` would get them."""

    calls: list[dict[str, object]] = field(default_factory=list)

    def __call__(
        self,
        kind: str,
        key: str,
        payload: Mapping[str, JsonValue],
        *,
        origin: WriteOrigin,
        priority: int,
    ) -> FakeJob:
        self.calls.append(
            {
                "kind": kind,
                "key": key,
                "payload": dict(payload),
                "origin": origin,
                "priority": priority,
            }
        )
        return FakeJob(id=f"job-{len(self.calls)}")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return prepare_app_database(tmp_path / "app.sqlite", VAULT_ID)


@pytest.fixture
def service(db_path: Path) -> NotificationService:
    return NotificationService(db_path)


@pytest.fixture
def events(service: NotificationService) -> list[NotificationEvent]:
    seen: list[NotificationEvent] = []
    service.subscribe(seen.append)
    return seen


@pytest.fixture
def submitter(service: NotificationService) -> FakeSubmitter:
    fake = FakeSubmitter()
    service.set_job_submitter(fake)
    return fake


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[WriterStack]:
    built = build_stack(tmp_path / "stack")
    try:
        yield built
    finally:
        built.close()


@dataclass(frozen=True)
class Blocked:
    """A blocked regeneration of ``KNOWLEDGE`` and its notification."""

    service: NotificationService
    notification: Notification
    pending_id: str
    edited: str


def _agent_generate(stack: WriterStack, text: str) -> None:
    with stack.writer.batch(WriteOrigin.AGENT, LINKER, "sync") as batch:
        batch.write_generated(KNOWLEDGE, text)


@pytest.fixture
def blocked(stack: WriterStack) -> Blocked:
    _agent_generate(stack, KNOWLEDGE_TEXT)
    edited = stack.read(KNOWLEDGE).decode() + "\nMy own note.\n"
    stack.write_raw(KNOWLEDGE, edited)
    with pytest.raises(Exception, match="generated_file_edited"):
        _agent_generate(stack, KNOWLEDGE_TEXT + "\nSlide 02.\n")
    [entry] = stack.vault_state.pending.list()
    service = NotificationService(
        stack.vault_state.app_db_path,
        writer_source=lambda: stack.writer,
        pending=stack.vault_state.pending,
    )
    notification = service.notify(
        "generated_blocked",
        {"pending_id": entry.id, "reason": entry.reason},
        entry.new_sha256,
        path=KNOWLEDGE,
    )
    assert notification is not None
    return Blocked(service, notification, entry.id, edited)


def _needs_path(service: NotificationService, path: str = NOTE) -> Notification:
    notification = service.notify(
        "analysis_needs_path", {"field": "raw_path"}, "note-sha-1", path=path
    )
    assert notification is not None
    return notification


# --- de-duplication (8.1) -------------------------------------------------------------


def test_same_fingerprint_open_notification_not_duplicated(
    service: NotificationService,
) -> None:
    first = _needs_path(service)
    second = _needs_path(service)
    assert second.id == first.id
    assert second.count == 2
    assert service.open_count() == 1
    assert [item.id for item in service.list()] == [first.id]


def test_dismissed_notification_stays_silent_until_fingerprint_changes(
    service: NotificationService,
) -> None:
    first = _needs_path(service)
    service.dismiss(first.id)
    assert _needs_path_again(service, "note-sha-1") is None
    assert service.open_count() == 0
    changed = _needs_path_again(service, "note-sha-2")
    assert changed is not None and changed.id != first.id
    assert changed.state == "open" and changed.count == 1


def _needs_path_again(
    service: NotificationService, fingerprint: str
) -> Notification | None:
    return service.notify(
        "analysis_needs_path", {"field": "raw_path"}, fingerprint, path=NOTE
    )


def test_resolved_notification_comes_back_as_new_row_when_cause_returns(
    service: NotificationService,
) -> None:
    first = _needs_path(service)
    assert service.resolve("analysis_needs_path", NOTE) == 1
    again = _needs_path(service)
    assert again.id != first.id and again.state == "open" and again.count == 1
    assert len(service.list(state="all")) == 2


def test_open_row_takes_new_params_and_count(service: NotificationService) -> None:
    service.notify("ppt_failed", {"code": "corrupt"}, "sig-1", path="deck.pptx")
    updated = service.notify(
        "ppt_failed", {"code": "encrypted"}, "sig-1", path="deck.pptx"
    )
    assert updated is not None
    assert updated.params == {"code": "encrypted"} and updated.count == 2


def test_dedupe_key_joins_type_path_and_fingerprint_with_newlines() -> None:
    expected = sha(b"generated_blocked\na/b.md\nabc")
    assert dedupe_key("generated_blocked", "a/b.md", "abc") == expected
    assert dedupe_key("writes_suspended", None, "git") == sha(
        b"writes_suspended\n\ngit"
    )


def test_state_wipe_reraises_open_conditions_on_next_tick(
    service: NotificationService, db_path: Path, events: list[NotificationEvent]
) -> None:
    _needs_path(service)
    db_path.unlink()
    prepare_app_database(db_path, VAULT_ID)
    assert service.open_count() == 0
    again = _needs_path(service)
    assert again.count == 1 and service.open_count() == 1
    assert [event.type for event in events] == [
        "notification.created",
        "notification.created",
    ]


# --- kinds (8.2) ----------------------------------------------------------------------

KIND_TABLE: Final = [
    ("analysis_needs_path", "warning", ["confirm", "dismiss"]),
    ("analysis_missing_conditions", "warning", ["confirm", "dismiss"]),
    ("analysis_overwrite", "warning", ["confirm", "dismiss"]),
    ("analysis_path_invalid", "warning", ["dismiss"]),
    ("analysis_failed", "error", ["confirm", "dismiss"]),
    ("plugin_untrusted", "warning", ["dismiss"]),
    ("ppt_failed", "error", ["confirm", "dismiss"]),
    ("ppt_render_failed", "warning", ["confirm", "dismiss"]),
    ("ppt_watch_unavailable", "warning", ["dismiss"]),
    ("track_b_incomplete", "warning", ["confirm", "dismiss"]),
    ("generated_blocked", "warning", ["confirm", "dismiss"]),
    ("writes_suspended", "error", ["dismiss"]),
    ("snapshot_failed", "error", ["dismiss"]),
    ("batch_commit_failed", "error", ["dismiss"]),
    ("profile_invalid", "warning", ["dismiss"]),
    ("audit_ready", "info", ["dismiss"]),
]


def test_kind_table_covers_every_type_of_the_design() -> None:
    assert sorted(NOTIFICATION_KINDS) == sorted(row[0] for row in KIND_TABLE)


@pytest.mark.parametrize(("kind", "severity", "actions"), KIND_TABLE)
def test_each_kind_gets_its_severity_and_actions(
    service: NotificationService, kind: str, severity: str, actions: list[str]
) -> None:
    params: dict[str, JsonValue] = {"pending_id": "0123456789abcdef"}
    notification = service.notify(kind, params, "fp", path=NOTE)
    assert notification is not None
    assert notification.severity == severity
    assert notification.actions == actions


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("analysis_needs_path", NotificationAction(ACTION_ANALYZE, NOTE, {})),
        (
            "analysis_missing_conditions",
            NotificationAction(ACTION_ANALYZE, NOTE, {"waive": ["missing_conditions"]}),
        ),
        (
            "analysis_overwrite",
            NotificationAction(ACTION_ANALYZE, NOTE, {"waive": ["overwrite"]}),
        ),
        ("analysis_failed", NotificationAction(ACTION_ANALYZE, NOTE, {})),
        ("ppt_failed", NotificationAction("ppt_import", NOTE, {})),
        ("ppt_render_failed", NotificationAction("ppt_import", NOTE, {})),
        ("track_b_incomplete", NotificationAction("track_b", NOTE, {})),
        (
            "generated_blocked",
            NotificationAction(
                ACTION_ADOPT_PENDING, NOTE, {"pending_id": "0123456789abcdef"}
            ),
        ),
    ],
)
def test_default_action_follows_the_kind_table(
    service: NotificationService, kind: str, expected: NotificationAction
) -> None:
    params: dict[str, JsonValue] = {"pending_id": "0123456789abcdef"}
    notification = service.notify(kind, params, "fp", path=NOTE)
    assert notification is not None and notification.action == expected


def test_raiser_may_name_the_job_key_of_its_action(
    service: NotificationService, submitter: FakeSubmitter
) -> None:
    action = NotificationAction("ppt_import", "/data/ppt_watch/deck.pptx", {})
    notification = service.notify(
        "ppt_failed", {"code": "corrupt"}, "sig", path=None, action=action
    )
    assert notification is not None
    service.confirm(notification.id)
    assert submitter.calls[0]["key"] == "/data/ppt_watch/deck.pptx"


def test_unknown_type_is_refused(service: NotificationService) -> None:
    with pytest.raises(ValueError, match="unknown notification type"):
        service.notify("made_up", {}, "fp")


def test_action_other_than_the_kind_table_is_refused(
    service: NotificationService,
) -> None:
    with pytest.raises(ValueError, match="action"):
        service.notify(
            "analysis_needs_path",
            {},
            "fp",
            path=NOTE,
            action=NotificationAction("ppt_import", NOTE, {}),
        )
    with pytest.raises(ValueError, match="action"):
        service.notify(
            "audit_ready", {}, "fp", action=NotificationAction(ACTION_ANALYZE)
        )


def test_generated_blocked_without_pending_id_is_refused(
    service: NotificationService,
) -> None:
    with pytest.raises(ValueError, match="pending_id"):
        service.notify("generated_blocked", {"reason": "body_edited"}, "fp", path=NOTE)


# --- confirm (8.2) --------------------------------------------------------------------


def test_confirm_runs_stored_action_as_human_triggered(
    service: NotificationService,
    submitter: FakeSubmitter,
    events: list[NotificationEvent],
) -> None:
    notification = service.notify(
        "analysis_missing_conditions", {"keys": ["laser_nm"]}, "fp", path=NOTE
    )
    assert notification is not None
    result = service.confirm(notification.id)
    assert result.executed and result.job_id == "job-1" and result.reason is None
    assert submitter.calls == [
        {
            "kind": "analyze",
            "key": NOTE,
            "payload": {"waive": ["missing_conditions"]},
            "origin": WriteOrigin.HUMAN_TRIGGERED,
            "priority": 0,
        }
    ]
    assert service.get(notification.id).state == "open"
    service.job_finished("job-1", "succeeded")
    assert service.get(notification.id).state == "resolved"
    assert events[-1] == NotificationEvent(
        "notification.closed", {"id": notification.id, "state": "resolved"}
    )


def test_failed_job_leaves_notification_open(
    service: NotificationService, submitter: FakeSubmitter
) -> None:
    notification = _needs_path(service)
    result = service.confirm(notification.id)
    service.job_finished(str(result.job_id), "failed")
    assert service.get(notification.id).state == "open"


def test_confirm_unwaivable_condition_keeps_notification_open(
    service: NotificationService, submitter: FakeSubmitter
) -> None:
    checked: list[NotificationAction] = []

    def still_needs_path(action: NotificationAction) -> str | None:
        checked.append(action)
        return "needs_path"

    service.set_action_check(ACTION_ANALYZE, still_needs_path)
    notification = _needs_path(service)
    result = service.confirm(notification.id)
    assert not result.executed and result.job_id is None
    assert result.reason == "needs_path"
    assert submitter.calls == []
    assert checked == [NotificationAction(ACTION_ANALYZE, NOTE, {})]
    assert service.get(notification.id).state == "open"


def test_confirm_passes_when_action_check_finds_nothing(
    service: NotificationService, submitter: FakeSubmitter
) -> None:
    service.set_action_check(ACTION_ANALYZE, lambda action: None)
    result = service.confirm(_needs_path(service).id)
    assert result.executed and len(submitter.calls) == 1


def test_confirm_without_job_submitter_reports_workers_unavailable(
    service: NotificationService,
) -> None:
    notification = _needs_path(service)
    result = service.confirm(notification.id)
    assert not result.executed and result.reason == REASON_WORKERS_UNAVAILABLE
    assert service.get(notification.id).state == "open"


def test_confirm_notification_without_action_raises_no_action(
    service: NotificationService,
) -> None:
    notification = service.notify(
        "analysis_path_invalid", {"code": "raw_absolute"}, "fp", path=NOTE
    )
    assert notification is not None
    with pytest.raises(NoActionError):
        service.confirm(notification.id)


def test_confirm_closed_notification_raises_notification_closed(
    service: NotificationService, submitter: FakeSubmitter
) -> None:
    notification = _needs_path(service)
    service.dismiss(notification.id)
    with pytest.raises(NotificationClosedError):
        service.confirm(notification.id)
    assert submitter.calls == []


def test_confirm_unknown_id_raises_not_found(service: NotificationService) -> None:
    with pytest.raises(NotificationNotFoundError):
        service.confirm("0" * 32)


# --- generated_blocked (02 chapter 4, 03 8.2) -----------------------------------------


def test_adopt_pending_requires_if_match(blocked: Blocked, stack: WriterStack) -> None:
    with pytest.raises(IfMatchRequiredError):
        blocked.service.confirm(blocked.notification.id)
    assert stack.read(KNOWLEDGE).decode() == blocked.edited
    assert blocked.service.get(blocked.notification.id).state == "open"


def test_adopt_pending_writes_new_content_and_resolves(
    blocked: Blocked, stack: WriterStack
) -> None:
    proposed = stack.vault_state.pending.get(blocked.pending_id).text
    result = blocked.service.confirm(
        blocked.notification.id, if_match=sha(stack.read(KNOWLEDGE))
    )
    assert result.executed and result.job_id is None and result.reason is None
    assert stack.read(KNOWLEDGE).decode() == proposed
    assert stack.vault_state.pending.list() == []
    assert blocked.service.get(blocked.notification.id).state == "resolved"
    adopted = [r for r in stack.records() if r.origin_detail == "api:pending.adopt"]
    assert [r.origin for r in adopted] == ["human_edit"]


def test_adopt_pending_with_stale_if_match_raises_write_conflict(
    blocked: Blocked, stack: WriterStack
) -> None:
    with pytest.raises(WriteConflictError):
        blocked.service.confirm(blocked.notification.id, if_match="0" * 64)
    assert stack.read(KNOWLEDGE).decode() == blocked.edited
    assert blocked.service.get(blocked.notification.id).state == "open"


def test_dismiss_generated_blocked_keeps_mine_in_pending_store(
    blocked: Blocked, stack: WriterStack
) -> None:
    dismissed = blocked.service.dismiss(blocked.notification.id)
    assert dismissed.state == "dismissed"
    [entry] = stack.vault_state.pending.list()
    assert entry.id == blocked.pending_id and entry.dismissed
    assert stack.read(KNOWLEDGE).decode() == blocked.edited


# --- dismiss and resolve --------------------------------------------------------------


def test_dismiss_changes_only_the_state(service: NotificationService) -> None:
    notification = _needs_path(service)
    dismissed = service.dismiss(notification.id)
    assert dismissed.state == "dismissed" and dismissed.params == notification.params
    assert service.open_count() == 0


def test_dismiss_of_closed_notification_changes_nothing(
    service: NotificationService, events: list[NotificationEvent]
) -> None:
    notification = _needs_path(service)
    service.resolve("analysis_needs_path", NOTE)
    assert service.dismiss(notification.id).state == "resolved"
    assert [event.type for event in events].count("notification.closed") == 1


def test_dismiss_unknown_id_raises_not_found(service: NotificationService) -> None:
    with pytest.raises(NotificationNotFoundError):
        service.dismiss("0" * 32)


def test_resolve_closes_notification_when_cause_gone(
    service: NotificationService,
) -> None:
    suspended = service.notify("writes_suspended", {"reason": "git_locked"}, "git")
    snapshot = service.notify("snapshot_failed", {"reason": "git_locked"}, "git")
    other_note = _needs_path(service, OTHER_NOTE)
    assert suspended is not None and snapshot is not None
    assert service.resolve("writes_suspended", None) == 1
    assert service.get(suspended.id).state == "resolved"
    assert service.get(snapshot.id).state == "open"
    assert service.resolve("analysis_needs_path", NOTE) == 0
    assert service.get(other_note.id).state == "open"


def test_resolve_param_closes_only_rows_naming_that_value(
    service: NotificationService,
) -> None:
    first = service.notify(
        "ppt_failed", {"code": "unreadable", "source_path": "TBG/a.pptx"}, "a"
    )
    second = service.notify(
        "ppt_failed", {"code": "too_large", "source_path": "TBG/b.pptx"}, "b"
    )
    assert first is not None and second is not None
    assert service.resolve_param("ppt_failed", "source_path", "TBG/a.pptx") == 1
    assert service.get(first.id).state == "resolved"
    assert service.get(second.id).state == "open"
    assert service.resolve_param("ppt_failed", "source_path", "TBG/a.pptx") == 0


def test_resolve_param_without_app_database_closes_nothing(tmp_path: Path) -> None:
    missing = NotificationService(tmp_path / "absent" / "app.sqlite")
    assert missing.resolve_param("ppt_failed", "source_path", "TBG/a.pptx") == 0


# --- events (8.3) ---------------------------------------------------------------------


def test_subscriber_receives_created_and_closed_events(
    service: NotificationService, events: list[NotificationEvent]
) -> None:
    notification = _needs_path(service)
    service.dismiss(notification.id)
    assert events == [
        NotificationEvent("notification.created", notification.to_dict()),
        NotificationEvent(
            "notification.closed", {"id": notification.id, "state": "dismissed"}
        ),
    ]


def test_unsubscribed_callback_gets_no_more_events(
    service: NotificationService,
) -> None:
    seen: list[NotificationEvent] = []
    unsubscribe = service.subscribe(seen.append)
    unsubscribe()
    _needs_path(service)
    assert seen == []


def test_failing_subscriber_does_not_break_notify(
    service: NotificationService, events: list[NotificationEvent]
) -> None:
    def broken(event: NotificationEvent) -> None:
        raise RuntimeError("subscriber failed")

    service.subscribe(broken)
    assert _needs_path(service).state == "open"
    assert len(events) == 1


def test_updated_event_sent_at_most_once_per_minute_per_row(
    service: NotificationService,
    events: list[NotificationEvent],
    frozen_clock: FrozenClock,
) -> None:
    _needs_path(service)
    _needs_path(service)
    _needs_path(service)
    frozen_clock.advance(UPDATE_EVENT_INTERVAL)
    latest = _needs_path(service)
    updates = [event for event in events if event.type == "notification.updated"]
    assert len(updates) == 2
    assert updates[-1].data == latest.to_dict() and latest.count == 4


def test_notification_shape_hides_the_stored_action(
    service: NotificationService,
) -> None:
    payload = _needs_path(service).to_dict()
    assert set(payload) == {
        "id",
        "type",
        "severity",
        "state",
        "path",
        "params",
        "actions",
        "count",
        "created_at",
        "updated_at",
    }
    assert payload["created_at"] == "2026-10-06T09:00:00+09:00"
    assert "analyze" not in str(payload)


# --- listing --------------------------------------------------------------------------


def test_list_filters_by_state_newest_first(
    service: NotificationService, frozen_clock: FrozenClock
) -> None:
    first = _needs_path(service, NOTE)
    frozen_clock.advance(timedelta(seconds=1))
    second = _needs_path(service, OTHER_NOTE)
    service.dismiss(first.id)
    assert [n.id for n in service.list()] == [second.id]
    assert [n.id for n in service.list(state="dismissed")] == [first.id]
    assert [n.id for n in service.list(state="all")] == [second.id, first.id]
    assert service.list(state="resolved") == []


def test_list_pages_with_limit_and_before(service: NotificationService) -> None:
    created = [_needs_path(service, f"notes/n-{index}.md") for index in range(5)]
    newest_first = [n.id for n in reversed(created)]
    page_one = service.list(limit=2)
    assert [n.id for n in page_one] == newest_first[:2]
    page_two = service.list(limit=2, before=page_one[-1].id)
    assert [n.id for n in page_two] == newest_first[2:4]
    assert service.list(before="f" * 32) == []


def test_list_refuses_unknown_state(service: NotificationService) -> None:
    with pytest.raises(ValueError, match="state"):
        service.list(state="closed")


def test_open_count_is_zero_without_app_database(tmp_path: Path) -> None:
    missing = NotificationService(tmp_path / "absent" / "app.sqlite")
    assert missing.open_count() == 0
    assert not (tmp_path / "absent").exists()


def test_resolve_without_app_database_closes_nothing(tmp_path: Path) -> None:
    missing = NotificationService(tmp_path / "absent" / "app.sqlite")
    assert missing.resolve("ppt_watch_unavailable", None) == 0
    assert not (tmp_path / "absent").exists()


def test_closed_rows_older_than_retention_purged_at_start(
    service: NotificationService, frozen_clock: FrozenClock
) -> None:
    old = _needs_path(service, NOTE)
    service.dismiss(old.id)
    still_open = _needs_path(service, OTHER_NOTE)
    frozen_clock.advance(timedelta(days=CLOSED_RETENTION_DAYS + 1))
    recent = service.notify("audit_ready", {"path": "r.md"}, "2026-10-12")
    assert recent is not None
    service.dismiss(recent.id)
    asyncio.run(service.start())
    asyncio.run(service.stop())
    assert {n.id for n in service.list(state="all")} == {still_open.id, recent.id}


# --- wiring ---------------------------------------------------------------------------


def test_create_service_forwards_events_to_the_hub(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    published: list[tuple[str, Mapping[str, object]]] = []
    monkeypatch.setattr(
        app_ctx.hub, "publish", lambda kind, data: published.append((kind, data))
    )
    service = create_service(app_ctx)
    notification = _needs_path(service)
    assert published == [("notification.created", notification.to_dict())]


def test_install_registers_service_without_a_writer(app_ctx: AppContext) -> None:
    writer = app_ctx.writer
    app_ctx.writer = None
    try:
        install(app_ctx)
    finally:
        app_ctx.writer = writer
    registered = app_ctx.services.get(NOTIFICATIONS)
    assert isinstance(registered, NotificationService)
    assert app_ctx.status_payload()["open_notifications"] == 0


def test_writes_suspended_row_is_resolved_once_git_is_usable_again(
    stack: WriterStack, service: NotificationService
) -> None:
    stack.writer.set_notifier(service)
    merge_head = stack.vault / ".git" / "MERGE_HEAD"
    merge_head.write_text("0" * 40 + "\n")
    with pytest.raises(Exception, match="writes_suspended"):
        _agent_generate(stack, KNOWLEDGE_TEXT)
    [raised] = service.list()
    assert (raised.type, raised.params) == (
        "writes_suspended",
        {"reason": "git_operation_in_progress"},
    )

    merge_head.unlink()
    _agent_generate(stack, KNOWLEDGE_TEXT)

    assert service.list() == []
    assert service.get(raised.id).state == "resolved"


def test_install_wires_writer_notifier(app_ctx: AppContext) -> None:
    """Needs ``VaultWriter.set_notifier`` (card T3.0)."""
    install(app_ctx)
    service = app_ctx.services.get(NOTIFICATIONS)
    assert isinstance(service, NotificationService)
    writer = app_ctx.writer
    assert writer is not None
    with writer.batch(WriteOrigin.AGENT, LINKER, "sync") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
    target = app_ctx.vault_state.vault_path / KNOWLEDGE
    target.write_text(target.read_text(encoding="utf-8") + "\nmine\n", "utf-8")
    with pytest.raises(Exception, match="generated_file_edited"):
        with writer.batch(WriteOrigin.AGENT, LINKER, "sync") as batch:
            batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT + "\nSlide 02.\n")
    [notification] = service.list()
    assert notification.type == "generated_blocked" and notification.path == KNOWLEDGE
    assert app_ctx.status_payload()["open_notifications"] == 1
