"""The ``/mcp`` endpoint inside the app (docs 04 5.3, 05 2.2 and 2.4).

Two installers for ``create_app()``:

- ``mount_mcp(app)`` is a route installer. It adds ``Route("/mcp")`` and
  ``Route("/mcp/")`` before the SPA fallback (``app.mount`` would turn
  ``POST /mcp`` into 405). Both forward to the MCP service of the running app;
  ``/mcp/`` is answered with 307 to ``/mcp`` by the SDK's own router.
- ``install(ctx)`` is a service installer. It builds the server with a
  ``LocalVaultReader`` and registers ``McpHttpService`` as a lifecycle service,
  so the lifespan starts its session manager once the index is ready and stops
  it in reverse order. A mounted sub-app's lifespan never runs, and the session
  manager raises ``Task group is not initialized`` until ``run()`` is entered.

Until the service runs, ``/mcp`` answers 503 ``vault_not_ready`` or
``index_not_ready``. ``SecurityMiddleware`` checks the Host header first; the
SDK then checks Host and Origin against the same ``ALLOWED_HOSTS`` (any port)
and the JSON content type. ``/mcp`` needs no ``X-LSB-Request`` header (D-01).

This module is the app-side glue, not part of the read-only MCP surface. It
imports ``backend.api.errors`` for the app's error envelope, and that module
loads ``backend.core.vault_writer`` and ``backend.core.git_manager``. The
import-graph check of docs 04 1.1 (D-05) therefore covers ``server``,
``readers`` and ``schemas``, which load neither; the stdio entry point never
imports this module.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Final

from fastapi import FastAPI
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.api.errors import ApiError, ErrorCode, error_response, request_id_of
from backend.mcp_server.readers import MCP_PATH, LocalVaultReader
from backend.mcp_server.server import build_mcp_server
from backend.services import ServiceKey

if TYPE_CHECKING:
    from backend.app_context import AppContext

ORIGIN_SCHEME: Final = "http://"
ANY_PORT: Final = ":*"


def transport_security(allowed_hosts: Iterable[str]) -> TransportSecuritySettings:
    """The SDK's Host and Origin lists for ``ALLOWED_HOSTS`` with any port.

    The SDK compares exactly, so every host is listed with and without a port.
    """
    hosts: list[str] = []
    origins: list[str] = []
    for host in allowed_hosts:
        hosts += [host, f"{host}{ANY_PORT}"]
        origins += [f"{ORIGIN_SCHEME}{host}", f"{ORIGIN_SCHEME}{host}{ANY_PORT}"]
    return TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)


@contextlib.contextmanager
def root_logging_kept() -> Iterator[None]:
    """Undo ``MCPServer``'s ``logging.basicConfig()`` on the app's root logger.

    The app configures its own logging (and masks key-shaped text on the
    handlers it knows); the stdio entry point is the only place that wants the
    SDK's root handler.
    """
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    try:
        yield
    finally:
        for handler in [item for item in root.handlers if item not in handlers]:
            root.removeHandler(handler)
        root.setLevel(level)


class McpHttpService:
    """The app's MCP server and the session manager that serves it (04 5.3).

    ``start()`` enters ``session_manager.run()`` in a task of its own, so
    ``stop()`` can leave it from any task. ``run()`` works once per server, so
    every application lifespan builds a new service.
    """

    def __init__(self, server: MCPServer, allowed_hosts: Iterable[str]) -> None:
        self._server = server
        self.asgi: ASGIApp = server.streamable_http_app(
            streamable_http_path=MCP_PATH,
            transport_security=transport_security(allowed_hosts),
        )
        self._running = threading.Event()
        self._stopping: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._running.is_set()

    def wait_running(self, timeout_s: float) -> bool:
        """Block until the session manager runs; ``False`` after ``timeout_s``."""
        return self._running.wait(timeout_s)

    async def start(self) -> None:
        if self._task is not None:
            return
        entered = asyncio.Event()
        self._stopping = asyncio.Event()
        self._task = asyncio.create_task(self._serve(entered, self._stopping))
        entering = asyncio.create_task(entered.wait())
        await asyncio.wait({self._task, entering}, return_when=asyncio.FIRST_COMPLETED)
        entering.cancel()
        if self._task.done():
            task, self._task = self._task, None
            task.result()

    async def stop(self) -> None:
        task, stopping = self._task, self._stopping
        if task is None or stopping is None:
            return
        self._running.clear()
        stopping.set()
        await task
        self._task = None

    async def _serve(self, entered: asyncio.Event, stopping: asyncio.Event) -> None:
        async with self._server.session_manager.run():
            self._running.set()
            entered.set()
            try:
                await stopping.wait()
            finally:
                self._running.clear()


MCP_HTTP: Final = ServiceKey("mcp_http", McpHttpService)


def install(ctx: AppContext) -> None:
    """Service installer: the MCP server over the app's own index (04 5.3)."""
    reader = LocalVaultReader(
        lambda: ctx.indexer, ctx.registry, ctx.settings.vault_path
    )
    with root_logging_kept():
        server = build_mcp_server(reader)
    service = McpHttpService(server, ctx.settings.allowed_hosts)
    ctx.services.register(MCP_HTTP, service, lifecycle=True)


class McpEndpoint:
    """ASGI app of both ``/mcp`` routes: forwards to the running service."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        ctx: AppContext | None = getattr(scope["app"].state, "ctx", None)
        service = ctx.services.find(MCP_HTTP) if ctx is not None else None
        if service is not None and service.running:
            await service.asgi(scope, receive, send)
            return
        ready = ctx is not None and ctx.vault_ready()
        code = ErrorCode.INDEX_NOT_READY if ready else ErrorCode.VAULT_NOT_READY
        request_id = request_id_of(Request(scope))
        await error_response(ApiError(code), request_id)(scope, receive, send)


def mount_mcp(app: FastAPI) -> None:
    """Route installer: ``/mcp`` and ``/mcp/`` ahead of the SPA fallback."""
    endpoint = McpEndpoint()
    for path in (MCP_PATH, f"{MCP_PATH}/"):
        app.router.routes.append(
            Route(path, endpoint=endpoint, include_in_schema=False)
        )
