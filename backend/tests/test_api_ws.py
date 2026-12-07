"""``/ws/events`` and the event hub (docs 05 chapter 4)."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from backend.api.ws import EVENTS_PATH, QUEUE_SIZE, EventHub, encode_message
from backend.app_context import APP_VERSION, NOTIFICATIONS
from backend.core.guardrails import WriteOrigin
from backend.main import create_app
from backend.settings import build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    FROZEN_NOW,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)

MARKER = "test.marker"
SETTLE_S = 0.6
"""Longer than the 200 ms ``vault.changed`` window."""
EXTERNAL_TIMEOUT_S = 30.0
WAIT_STEP_S = 0.05
FAST_STATUS_INTERVAL_S = 0.05


@dataclass
class _Notifications:
    count: int

    def open_count(self) -> int:
        return self.count


def _receive_until_marker(ws: WebSocketTestSession) -> list[dict[str, Any]]:
    """Messages before the marker the test published last."""
    seen: list[dict[str, Any]] = []
    while True:
        message = ws.receive_json()
        if message["type"] == MARKER:
            return seen
        seen.append(message)


def _publish_marker_after_window(client: ApiTestClient) -> None:
    time.sleep(SETTLE_S)
    client.ctx.hub.publish(MARKER, {})


def _changes(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        change
        for message in messages
        if message["type"] == "vault.changed"
        for change in message["data"]["changes"]
    ]


@pytest.fixture
def events(api_client: ApiTestClient) -> Iterator[WebSocketTestSession]:
    with api_client.websocket_connect(EVENTS_PATH) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        yield ws


def test_ws_hello_carries_status(api_client: ApiTestClient) -> None:
    with api_client.websocket_connect(EVENTS_PATH) as ws:
        message = ws.receive_json()

    assert message["type"] == "hello"
    assert message["ts"] == FROZEN_NOW.isoformat()
    assert message["data"]["server_version"] == APP_VERSION
    status = message["data"]["status"]
    assert status["vault"] == "initialized"
    assert status["index"] == "ready"
    assert status["active_profile"] == BUILTIN_PROFILE_ID
    assert status["claude"]["enabled"] is False


def test_ws_own_write_emits_vault_changed_with_origin_and_sha256(
    api_client: ApiTestClient, events: WebSocketTestSession
) -> None:
    writer = api_client.ctx.writer
    assert writer is not None
    text = "# From the app\n"
    with writer.batch(WriteOrigin.HUMAN_EDIT, "api:test.write", "ws test") as batch:
        result = batch.create("00_Inbox/WS own write.md", text)
    _publish_marker_after_window(api_client)

    changes = _changes(_receive_until_marker(events))

    mine = [c for c in changes if c["path"] == "00_Inbox/WS own write.md"]
    assert len(mine) == 1
    change = mine[0]
    assert change["path"] == "00_Inbox/WS own write.md"
    assert change["change"] == "created"
    assert change["origin"] == "human_edit"
    assert change["batch_id"]
    assert change["sha256"] == result.after_sha256
    assert change["sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_ws_external_edit_emits_origin_null(
    api_client: ApiTestClient, events: WebSocketTestSession
) -> None:
    indexer = api_client.ctx.indexer
    assert indexer is not None
    vault = api_client.ctx.vault_state.vault_path
    (vault / "00_Inbox" / "From Obsidian.md").write_text("# outside\n", "utf-8")
    deadline = time.monotonic() + EXTERNAL_TIMEOUT_S
    indexer.request_reconcile()
    while not indexer.find_by_name("From Obsidian"):
        assert time.monotonic() < deadline, "the watcher did not see the edit"
        time.sleep(WAIT_STEP_S)
    _publish_marker_after_window(api_client)

    changes = _changes(_receive_until_marker(events))

    created = [c for c in changes if c["path"] == "00_Inbox/From Obsidian.md"]
    assert created
    assert created[0]["origin"] is None
    assert created[0]["batch_id"] is None
    assert created[0]["change"] == "created"


def test_ws_slow_consumer_is_closed_with_1013(
    api_client: ApiTestClient, events: WebSocketTestSession
) -> None:
    hub = api_client.ctx.hub

    async def flood() -> None:  # runs on the app's loop without yielding
        for index in range(QUEUE_SIZE + 1):
            hub.publish("test.flood", {"i": index})

    api_client.portal.call(flood)  # type: ignore[union-attr]

    with pytest.raises(WebSocketDisconnect) as caught:
        for _ in range(QUEUE_SIZE):  # frames already sent before the flood
            events.receive_text()
    assert caught.value.code == 1013


def test_ws_status_changed_when_status_differs(tmp_path: Path) -> None:
    folders = [tmp_path / name for name in ("vault", "state", "profiles")]
    for folder in folders:
        folder.mkdir()
    settings = build_settings(app_environ(*folders))
    app = create_app(settings, status_interval_s=FAST_STATUS_INTERVAL_S)
    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        with client.websocket_connect(EVENTS_PATH) as ws:
            assert ws.receive_json()["type"] == "hello"
            ws.send_text("ignored by the server")
            client.ctx.services.register(NOTIFICATIONS, _Notifications(2))

            message = ws.receive_json()
            while message["type"] != "status.changed":  # skip vault.changed
                message = ws.receive_json()

    assert message["data"]["status"]["open_notifications"] == 2


def test_ws_profiles_changed_carries_active(
    api_client: ApiTestClient, events: WebSocketTestSession
) -> None:
    api_client.ctx.hub.publish_profiles_changed(CLONE_PROFILE_ID)

    message = events.receive_json()
    while message["type"] == "vault.changed":  # the watcher's first scan
        message = events.receive_json()

    assert message["type"] == "profiles.changed"
    assert message["data"] == {"active": CLONE_PROFILE_ID}


def test_ws_handshake_without_origin_is_refused(api_client: ApiTestClient) -> None:
    from starlette.testclient import WebSocketDenialResponse

    with pytest.raises((WebSocketDenialResponse, WebSocketDisconnect)):
        with api_client.websocket_connect(
            EVENTS_PATH, headers={"origin": "http://evil.example"}
        ):
            pass


# --- the hub without a server -------------------------------------------------------


def test_hub_publish_before_bind_is_dropped() -> None:
    hub = EventHub()

    hub.publish("job.updated", {"job": {}})  # no loop bound: nothing to deliver

    assert hub.connection_count == 0


def test_encode_message_has_type_ts_data() -> None:
    import json

    message = json.loads(encode_message("job.updated", {"job": {"id": "x"}}))

    assert message == {
        "type": "job.updated",
        "ts": FROZEN_NOW.isoformat(),
        "data": {"job": {"id": "x"}},
    }


def test_hub_coalesces_and_overflows_vault_changes() -> None:
    import asyncio

    from backend.core.vault_indexer import IndexChange

    async def scenario() -> list[dict[str, Any]]:
        import json

        hub = EventHub(vault_window_s=0.01, max_changes=2)
        hub.bind(asyncio.get_running_loop())
        connection = hub.connect()
        for name in ("a.md", "b.md"):
            hub.publish_vault_change(IndexChange(name, "modified", None, None))
        await asyncio.sleep(0.05)
        for name in ("c.md", "d.md", "e.md"):
            hub.publish_vault_change(IndexChange(name, "modified", None, None))
        await asyncio.sleep(0.05)
        hub.unbind()
        return [json.loads(str(connection.queue.get_nowait())) for _ in range(2)]

    first, second = asyncio.run(scenario())

    assert [c["path"] for c in first["data"]["changes"]] == ["a.md", "b.md"]
    assert first["data"]["overflow"] is False
    assert second["data"] == {"changes": [], "overflow": True}
