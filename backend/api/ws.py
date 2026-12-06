"""``/ws/events``: the server-to-browser event channel (docs 05 chapter 4).

``EventHub`` takes events from any thread and fans them out to every open
connection. Each connection has a bounded queue; a connection whose queue fills
up is closed with code 1013 and the browser reconnects. Messages are
``{"type", "ts", "data"}`` JSON text frames and never carry note content.

- ``hello`` is sent once per connection with the current ``Status``.
- ``vault.changed`` gathers ``IndexChange`` items for 200 ms into one message;
  past 500 changes it sends ``changes: []`` with ``overflow: true``.
- ``status.changed`` is sent when ``Status`` differs, checked once per second
  while at least one browser is connected.
- ``profiles.changed`` is published by the profile routes; ``job.*`` and
  ``notification.*`` events by the Step 3 services through ``publish``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

import anyio
from fastapi import APIRouter, WebSocket
from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketDisconnect

from backend.core.clock import now_local
from backend.core.vault_indexer import IndexChange

if TYPE_CHECKING:
    from backend.app_context import AppContext

logger = logging.getLogger(__name__)

EVENTS_PATH: Final = "/ws/events"
QUEUE_SIZE: Final = 256
VAULT_CHANGE_WINDOW_S: Final = 0.2
MAX_CHANGES_PER_MESSAGE: Final = 500
STATUS_CHECK_INTERVAL_S: Final = 1.0
CLOSE_TRY_AGAIN_LATER: Final = 1013

HELLO: Final = "hello"
VAULT_CHANGED: Final = "vault.changed"
STATUS_CHANGED: Final = "status.changed"
PROFILES_CHANGED: Final = "profiles.changed"
JOB_UPDATED: Final = "job.updated"
NOTIFICATION_CREATED: Final = "notification.created"
NOTIFICATION_UPDATED: Final = "notification.updated"
NOTIFICATION_CLOSED: Final = "notification.closed"

StatusSource = Callable[[], Mapping[str, object]]


class _Overflow:
    """Queue item that tells the sender to close with 1013."""


OVERFLOW: Final = _Overflow()


def encode_message(event_type: str, data: Mapping[str, object]) -> str:
    """One frame: ``{"type", "ts", "data"}`` with ``ts`` from ``now_local()``."""
    message = {"type": event_type, "ts": now_local().isoformat(), "data": dict(data)}
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


def change_item(change: IndexChange) -> dict[str, object]:
    return {
        "path": change.path,
        "change": change.change,
        "origin": change.origin,
        "batch_id": change.batch_id,
        "sha256": change.sha256,
    }


@dataclass(eq=False)
class Connection:
    """One open ``/ws/events`` connection's outgoing queue."""

    queue: asyncio.Queue[str | _Overflow]
    closing: bool = False

    def offer(self, text: str) -> None:
        """Queue ``text``; a full queue is replaced by the overflow marker."""
        if self.closing:
            return
        try:
            self.queue.put_nowait(text)
        except asyncio.QueueFull:
            self.closing = True
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(OVERFLOW)


@dataclass
class EventHub:
    """Fan-out of events to the open WebSocket connections (docs 05 4).

    ``publish`` may be called from any thread; delivery happens on the event loop
    given to ``bind``. Before ``bind`` (and after ``unbind``) events are dropped:
    there is nobody to receive them, and every connection starts with ``hello``.
    """

    queue_size: int = QUEUE_SIZE
    vault_window_s: float = VAULT_CHANGE_WINDOW_S
    max_changes: int = MAX_CHANGES_PER_MESSAGE
    _loop: asyncio.AbstractEventLoop | None = field(default=None, repr=False)
    _connections: set[Connection] = field(default_factory=set, repr=False)
    _changes: list[dict[str, object]] = field(default_factory=list, repr=False)
    _flush_handle: asyncio.TimerHandle | None = field(default=None, repr=False)
    _last_status: Mapping[str, object] | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # --- loop binding -------------------------------------------------------------

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def unbind(self) -> None:
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        self._loop = None

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    def _call_on_loop(self, callback: Callable[[], None]) -> None:
        loop = self._loop
        if loop is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            callback()
            return
        with contextlib.suppress(RuntimeError):  # the loop has closed
            loop.call_soon_threadsafe(callback)

    # --- connections --------------------------------------------------------------

    def connect(self) -> Connection:
        """Register a connection; call on the event loop."""
        connection = Connection(asyncio.Queue(maxsize=self.queue_size))
        self._connections.add(connection)
        return connection

    def disconnect(self, connection: Connection) -> None:
        self._connections.discard(connection)

    def _deliver(self, text: str) -> None:
        for connection in list(self._connections):
            connection.offer(text)

    # --- publishing ---------------------------------------------------------------

    def publish(self, event_type: str, data: Mapping[str, object]) -> None:
        """Send one event to every connection; safe from any thread."""
        text = encode_message(event_type, data)
        self._call_on_loop(lambda: self._deliver(text))

    def publish_vault_change(self, change: IndexChange) -> None:
        """``Indexer.subscribe`` callback: gather changes for one message."""
        item = change_item(change)
        self._call_on_loop(lambda: self._add_change(item))

    def publish_profiles_changed(self, active: str | None) -> None:
        self.publish(PROFILES_CHANGED, {"active": active})

    def publish_status(self, status: Mapping[str, object]) -> None:
        self.publish(STATUS_CHANGED, {"status": dict(status)})

    def _add_change(self, item: dict[str, object]) -> None:
        self._changes.append(item)
        if self._flush_handle is None and self._loop is not None:
            self._flush_handle = self._loop.call_later(
                self.vault_window_s, self._flush_changes
            )

    def _flush_changes(self) -> None:
        self._flush_handle = None
        changes, self._changes = self._changes, []
        if not changes:
            return
        overflow = len(changes) > self.max_changes
        data = {"changes": [] if overflow else changes, "overflow": overflow}
        self._deliver(encode_message(VAULT_CHANGED, data))

    # --- status -------------------------------------------------------------------

    def remember_status(self, status: Mapping[str, object]) -> None:
        """The status a connection just got in ``hello``."""
        with self._lock:
            self._last_status = dict(status)

    def status_differs(self, status: Mapping[str, object]) -> bool:
        """Record ``status``; ``True`` when it differs from the last one sent."""
        current = dict(status)
        with self._lock:
            changed = current != self._last_status
            self._last_status = current
        return changed

    async def watch_status(
        self, source: StatusSource, interval_s: float = STATUS_CHECK_INTERVAL_S
    ) -> None:
        """Publish ``status.changed`` when ``source()`` differs; at most per interval.

        ``source`` runs in a worker thread (it calls ``git status``) and only while
        a browser is connected. Cancel the task to stop.
        """
        while True:
            await asyncio.sleep(interval_s)
            if not self._connections:
                continue
            try:
                status = await run_in_threadpool(source)
            except Exception:
                logger.exception("status check failed")
                continue
            if self.status_differs(status):
                self.publish_status(status)


# --- the endpoint ---------------------------------------------------------------------

router = APIRouter(tags=["events"])


async def _ignore_client_frames(websocket: WebSocket) -> None:
    """Read and drop what the browser sends until it disconnects."""
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return


async def _send_events(websocket: WebSocket, connection: Connection) -> None:
    while True:
        item = await connection.queue.get()
        if isinstance(item, _Overflow):
            await websocket.close(code=CLOSE_TRY_AGAIN_LATER)
            return
        await websocket.send_text(item)


async def _serve(websocket: WebSocket, connection: Connection) -> None:
    """Send queued events while draining client frames; stop when either ends."""
    async with anyio.create_task_group() as group:

        async def drain_client() -> None:
            await _ignore_client_frames(websocket)
            group.cancel_scope.cancel()

        group.start_soon(drain_client)
        await _send_events(websocket, connection)
        group.cancel_scope.cancel()


@router.websocket(EVENTS_PATH)
async def events(websocket: WebSocket) -> None:
    """Accept, send ``hello``, then forward hub events until either side closes."""
    ctx: AppContext = websocket.app.state.ctx
    hub = ctx.hub
    await websocket.accept()
    connection = hub.connect()
    try:
        status = await run_in_threadpool(ctx.status_payload)
        hub.remember_status(status)
        from backend.app_context import APP_VERSION

        hello = {"status": status, "server_version": APP_VERSION}
        await websocket.send_text(encode_message(HELLO, hello))
        await _serve(websocket, connection)
    except (WebSocketDisconnect, RuntimeError):
        pass  # the browser went away while we were sending
    finally:
        hub.disconnect(connection)
