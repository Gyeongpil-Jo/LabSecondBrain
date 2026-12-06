"""``/api/notifications`` (docs 05 3.14, 03 chapter 8)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final

import httpx2
import pytest
from starlette.testclient import WebSocketTestSession

from backend.api.ws import EVENTS_PATH
from backend.app_context import NOTIFICATIONS, AppContext
from backend.core.guardrails import WriteOrigin
from backend.core.notifications import (
    Notification,
    NotificationAction,
    NotificationService,
    register,
)
from backend.main import create_app
from backend.settings import Settings
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    open_api_client,
)
from backend.tests.test_notifications import FakeSubmitter

BASE: Final = "/api/notifications"
NOTE: Final = "20_Measurements/Raman/Raman-261007-01.md"
KNOWLEDGE: Final = "30_Analysis/PPT_Knowledge/LabMeeting-261006.md"
KNOWLEDGE_TEXT: Final = (
    '---\ntype: ppt_knowledge\ntitle: "Lab meeting"\n---\n# Lab meeting\n\n'
    "Slide 01 links [[S-261006-01]].\n"
)
LINKER: Final = "worker:knowledge_linker"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _install_service(ctx: AppContext) -> None:
    register(ctx)


@pytest.fixture
def client(app_settings: Settings) -> Iterator[ApiTestClient]:
    app = create_app(app_settings, service_installers=[_install_service])
    with open_api_client(app) as opened:
        assert opened.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield opened


@pytest.fixture
def service(client: ApiTestClient) -> NotificationService:
    found = client.ctx.services.get(NOTIFICATIONS)
    assert isinstance(found, NotificationService)
    return found


@pytest.fixture
def submitter(service: NotificationService) -> FakeSubmitter:
    fake = FakeSubmitter()
    service.set_job_submitter(fake)
    return fake


def _needs_path(service: NotificationService) -> Notification:
    notification = service.notify(
        "analysis_needs_path", {"field": "raw_path"}, "note-sha", path=NOTE
    )
    assert notification is not None
    return notification


def _error(response: httpx2.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    error: dict[str, Any] = response.json()["error"]
    assert error["code"] == code
    return error


@dataclass(frozen=True)
class Blocked:
    notification: Notification
    pending_id: str
    edited: str


@pytest.fixture
def blocked(client: ApiTestClient, service: NotificationService) -> Blocked:
    """A human-edited generated note whose regeneration is waiting (02 4)."""
    ctx = client.ctx
    writer = ctx.writer
    assert writer is not None
    with writer.batch(WriteOrigin.AGENT, LINKER, "sync") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
    target = ctx.vault_state.vault_path / KNOWLEDGE
    edited = target.read_text(encoding="utf-8") + "\nMy own note.\n"
    target.write_text(edited, encoding="utf-8")
    with pytest.raises(Exception, match="generated_file_edited"):
        with writer.batch(WriteOrigin.AGENT, LINKER, "sync") as batch:
            batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT + "\nSlide 02.\n")
    [entry] = ctx.vault_state.pending.list()
    notification = service.notify(
        "generated_blocked",
        {"pending_id": entry.id, "reason": entry.reason},
        entry.new_sha256,
        path=KNOWLEDGE,
    )
    assert notification is not None
    return Blocked(notification, entry.id, edited)


def _disk(client: ApiTestClient, rel: str) -> bytes:
    return (client.ctx.vault_state.vault_path / rel).read_bytes()


# --- GET /api/notifications -----------------------------------------------------------


def test_list_returns_open_notifications_in_notification_shape(
    client: ApiTestClient, service: NotificationService
) -> None:
    notification = _needs_path(service)
    response = client.get(BASE)
    assert response.status_code == 200
    assert response.json() == {"items": [notification.to_dict()]}
    assert response.json()["items"][0]["actions"] == ["confirm", "dismiss"]


def test_list_filters_by_state_and_limits(
    client: ApiTestClient, service: NotificationService
) -> None:
    dismissed = _needs_path(service)
    service.dismiss(dismissed.id)
    audit = service.notify("audit_ready", {"path": "r.md"}, "2026-10-06")
    assert audit is not None
    assert [n["id"] for n in client.get(BASE).json()["items"]] == [audit.id]
    dismissed_ids = [
        n["id"] for n in client.get(BASE, params={"state": "dismissed"}).json()["items"]
    ]
    assert dismissed_ids == [dismissed.id]
    everything = client.get(BASE, params={"state": "all", "limit": 1}).json()
    assert len(everything["items"]) == 1
    after = client.get(
        BASE, params={"state": "all", "before": everything["items"][0]["id"]}
    )
    assert len(after.json()["items"]) == 1


def test_list_unknown_state_returns_422(client: ApiTestClient) -> None:
    _error(client.get(BASE, params={"state": "closed"}), 422, "validation_error")


def test_status_counts_open_notifications(
    client: ApiTestClient, service: NotificationService
) -> None:
    _needs_path(service)
    assert client.get("/api/status").json()["open_notifications"] == 1


# --- POST /api/notifications/{id}/confirm ---------------------------------------------


def test_confirm_queues_stored_action_and_returns_result(
    client: ApiTestClient, service: NotificationService, submitter: FakeSubmitter
) -> None:
    notification = _needs_path(service)
    response = client.post(f"{BASE}/{notification.id}/confirm")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "notification": service.get(notification.id).to_dict(),
        "result": {"executed": True, "job_id": "job-1", "reason": None},
    }
    assert submitter.calls[0]["origin"] == WriteOrigin.HUMAN_TRIGGERED


def test_confirm_ignores_client_supplied_action(
    client: ApiTestClient, service: NotificationService, submitter: FakeSubmitter
) -> None:
    notification = _needs_path(service)
    forged = {"kind": "ppt_import", "key": "../../etc", "args": {"waive": ["x"]}}
    response = client.post(f"{BASE}/{notification.id}/confirm", json=forged)
    assert response.status_code == 200, response.text
    assert submitter.calls == [
        {
            "kind": "analyze",
            "key": NOTE,
            "payload": {},
            "origin": WriteOrigin.HUMAN_TRIGGERED,
            "priority": 0,
        }
    ]


def test_confirm_unwaivable_condition_answers_200_and_stays_open(
    client: ApiTestClient, service: NotificationService, submitter: FakeSubmitter
) -> None:
    service.set_action_check("analyze", lambda action: "needs_path")
    notification = _needs_path(service)
    response = client.post(f"{BASE}/{notification.id}/confirm")
    assert response.status_code == 200
    body = response.json()
    assert body["result"] == {"executed": False, "job_id": None, "reason": "needs_path"}
    assert body["notification"]["state"] == "open"
    assert submitter.calls == []


def test_confirm_unknown_returns_404_notification_not_found(
    client: ApiTestClient,
) -> None:
    error = _error(
        client.post(f"{BASE}/{'0' * 32}/confirm"), 404, "notification_not_found"
    )
    assert error["details"] == {"id": "0" * 32}


def test_confirm_closed_returns_409_notification_closed(
    client: ApiTestClient, service: NotificationService
) -> None:
    notification = _needs_path(service)
    service.dismiss(notification.id)
    error = _error(
        client.post(f"{BASE}/{notification.id}/confirm"), 409, "notification_closed"
    )
    assert error["details"] == {"id": notification.id, "state": "dismissed"}


def test_confirm_without_action_returns_422_no_action(
    client: ApiTestClient, service: NotificationService
) -> None:
    notification = service.notify("audit_ready", {"path": "r.md"}, "2026-10-06")
    assert notification is not None
    _error(client.post(f"{BASE}/{notification.id}/confirm"), 422, "no_action")


def test_confirm_without_browser_headers_returns_403(
    client: ApiTestClient, service: NotificationService
) -> None:
    notification = _needs_path(service)
    response = client.without_browser_headers(
        "POST", f"{BASE}/{notification.id}/confirm"
    )
    assert response.status_code == 403


# --- generated_blocked: "take the new one" and "keep mine" ----------------------------


def test_confirm_generated_blocked_without_if_match_returns_428(
    client: ApiTestClient, blocked: Blocked
) -> None:
    response = client.post(f"{BASE}/{blocked.notification.id}/confirm")
    _error(response, 428, "precondition_required")
    assert _disk(client, KNOWLEDGE).decode() == blocked.edited


def test_confirm_generated_blocked_with_malformed_if_match_returns_400(
    client: ApiTestClient, blocked: Blocked
) -> None:
    response = client.post(
        f"{BASE}/{blocked.notification.id}/confirm", headers={"If-Match": "*"}
    )
    _error(response, 400, "invalid_if_match")


def test_confirm_generated_blocked_adopts_pending_content(
    client: ApiTestClient, blocked: Blocked
) -> None:
    proposed = client.ctx.vault_state.pending.get(blocked.pending_id).text
    current = sha(_disk(client, KNOWLEDGE))
    response = client.post(
        f"{BASE}/{blocked.notification.id}/confirm",
        headers={"If-Match": f'"{current}"'},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result"] == {"executed": True, "job_id": None, "reason": None}
    assert body["notification"]["state"] == "resolved"
    assert _disk(client, KNOWLEDGE).decode() == proposed
    assert client.ctx.vault_state.pending.list() == []


def test_confirm_generated_blocked_stale_if_match_returns_409_with_current(
    client: ApiTestClient, blocked: Blocked
) -> None:
    response = client.post(
        f"{BASE}/{blocked.notification.id}/confirm",
        headers={"If-Match": f'"{"0" * 64}"'},
    )
    error = _error(response, 409, "write_conflict")
    assert error["details"]["path"] == KNOWLEDGE
    assert error["details"]["current"]["text"] == blocked.edited
    assert _disk(client, KNOWLEDGE).decode() == blocked.edited


def test_confirm_generated_blocked_whose_pending_is_gone_returns_404(
    client: ApiTestClient, blocked: Blocked
) -> None:
    client.ctx.vault_state.pending.remove(blocked.pending_id)
    current = sha(_disk(client, KNOWLEDGE))
    response = client.post(
        f"{BASE}/{blocked.notification.id}/confirm",
        headers={"If-Match": f'"{current}"'},
    )
    error = _error(response, 404, "pending_not_found")
    assert error["details"] == {"pending_id": blocked.pending_id}


def test_dismiss_generated_blocked_keeps_mine(
    client: ApiTestClient, blocked: Blocked
) -> None:
    response = client.post(f"{BASE}/{blocked.notification.id}/dismiss")
    assert response.status_code == 200
    assert response.json()["notification"]["state"] == "dismissed"
    [entry] = client.ctx.vault_state.pending.list()
    assert entry.dismissed
    assert _disk(client, KNOWLEDGE).decode() == blocked.edited


# --- POST /api/notifications/{id}/dismiss ---------------------------------------------


def test_dismiss_returns_dismissed_notification(
    client: ApiTestClient, service: NotificationService
) -> None:
    notification = _needs_path(service)
    response = client.post(f"{BASE}/{notification.id}/dismiss")
    assert response.status_code == 200
    assert response.json() == {"notification": service.get(notification.id).to_dict()}
    assert response.json()["notification"]["state"] == "dismissed"


def test_dismiss_unknown_returns_404_notification_not_found(
    client: ApiTestClient,
) -> None:
    _error(client.post(f"{BASE}/{'f' * 32}/dismiss"), 404, "notification_not_found")


# --- WebSocket delivery (05 chapter 4) ------------------------------------------------


@pytest.fixture
def ws_events(client: ApiTestClient) -> Iterator[WebSocketTestSession]:
    with client.websocket_connect(EVENTS_PATH) as ws:
        assert ws.receive_json()["type"] == "hello"
        yield ws


def _next_notification_message(ws: WebSocketTestSession) -> dict[str, Any]:
    while True:
        message: dict[str, Any] = ws.receive_json()
        if message["type"].startswith("notification."):
            return message


def test_notification_events_reach_the_websocket(
    client: ApiTestClient,
    service: NotificationService,
    ws_events: WebSocketTestSession,
) -> None:
    notification = service.notify(
        "ppt_failed",
        {"code": "corrupt"},
        "sig",
        action=NotificationAction("ppt_import", "deck.pptx"),
    )
    assert notification is not None
    created = _next_notification_message(ws_events)
    assert created["type"] == "notification.created"
    assert created["data"] == notification.to_dict()
    service.notify("ppt_failed", {"code": "corrupt"}, "sig")
    updated = _next_notification_message(ws_events)
    assert updated["type"] == "notification.updated"
    assert updated["data"]["count"] == 2
    assert client.post(f"{BASE}/{notification.id}/dismiss").status_code == 200
    closed = _next_notification_message(ws_events)
    assert closed == {
        "type": "notification.closed",
        "ts": closed["ts"],
        "data": {"id": notification.id, "state": "dismissed"},
    }
