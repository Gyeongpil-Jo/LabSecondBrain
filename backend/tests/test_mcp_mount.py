"""The ``/mcp`` endpoint inside the app (docs 04 5.3, 05 2.2 and 2.4).

Raw HTTP checks go through the in-process ``TestClient``; MCP sessions go
through ``httpx2.ASGITransport`` with the app's lifespan entered. No port is
opened.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

import anyio
import httpx2
import pytest
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel

from backend.app_context import AppContext
from backend.main import create_app
from backend.mcp_server.mount import (
    MCP_HTTP,
    McpHttpService,
    install,
    mount_mcp,
    transport_security,
)
from backend.mcp_server.readers import (
    LocalVaultReader,
    RemoteVaultReader,
    VaultReadError,
    VaultReadPort,
)
from backend.mcp_server.schemas import TableFilterInput, TableSortInput
from backend.mcp_server.server import TOOL_NAMES
from backend.settings import Settings
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    TEST_HOST,
    TEST_ORIGIN,
    UNSAFE_REQUEST_HEADERS,
    ApiTestClient,
    open_api_client,
)

INDEX_HTML: Final = "<!doctype html><title>Lab Second Brain</title>"
JSON_RPC_HEADERS: Final = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}
INITIALIZE: Final = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
HTTP_TIMEOUT: Final = httpx2.Timeout(30.0, read=300.0)
DEVICE_PATH: Final = "14_Devices/G-JJ-003.md"
SAMPLE_PATH: Final = "10_Samples/S-261006-01.md"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def frontend_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    return dist


def _mcp_app(settings: Settings, frontend_dist: Path, *, with_service: bool) -> FastAPI:
    return create_app(
        settings,
        frontend_dist=frontend_dist,
        route_installers=[mount_mcp],
        service_installers=[install] if with_service else [],
    )


def _service(ctx: AppContext) -> McpHttpService:
    return ctx.services.get(MCP_HTTP)


@pytest.fixture
def mcp_client(app_settings: Settings, frontend_dist: Path) -> Iterator[ApiTestClient]:
    """The app with ``/mcp`` mounted and its MCP service running."""
    app = _mcp_app(app_settings, frontend_dist, with_service=True)
    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        assert _service(client.ctx).wait_running(INDEX_READY_TIMEOUT_S)
        yield client


def _post_initialize(
    client: ApiTestClient, *, headers: dict[str, str] | None = None, path: str = "/mcp"
) -> httpx2.Response:
    """An MCP client's POST: no ``Origin`` or ``X-LSB-Request`` unless given."""
    request = client.build_request("POST", path, json=INITIALIZE)
    for name in UNSAFE_REQUEST_HEADERS:
        del request.headers[name]
    request.headers.update({**JSON_RPC_HEADERS, **(headers or {})})
    return client.send(request, follow_redirects=False)


# --- through the security middleware --------------------------------------------------


def test_mcp_post_works_without_lsb_request_header(mcp_client: ApiTestClient) -> None:
    response = _post_initialize(mcp_client)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert '"serverInfo"' in response.text
    assert "lab-second-brain" in response.text
    assert response.headers["x-content-type-options"] == "nosniff"


def test_mcp_post_with_same_origin_is_accepted(mcp_client: ApiTestClient) -> None:
    response = _post_initialize(mcp_client, headers={"origin": TEST_ORIGIN})

    assert response.status_code == 200


def test_mcp_route_rejects_unknown_host_with_421(mcp_client: ApiTestClient) -> None:
    response = _post_initialize(mcp_client, headers={"host": "evil.example:8080"})

    assert response.status_code == 421
    assert response.json()["error"]["code"] == "host_not_allowed"


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://evil:8080"])
def test_mcp_route_rejects_cross_site_origin_with_403(
    mcp_client: ApiTestClient, origin: str
) -> None:
    response = _post_initialize(mcp_client, headers={"origin": origin})

    assert response.status_code == 403


def test_mcp_post_with_non_json_content_type_returns_400(
    mcp_client: ApiTestClient,
) -> None:
    response = _post_initialize(mcp_client, headers={"content-type": "text/plain"})

    assert response.status_code == 400


def test_mcp_trailing_slash_redirects_to_mcp(mcp_client: ApiTestClient) -> None:
    response = _post_initialize(mcp_client, path="/mcp/")

    assert response.status_code == 307
    assert response.headers["location"].endswith(f"{TEST_HOST}/mcp")


def test_spa_fallback_still_served_after_mcp_routes(
    mcp_client: ApiTestClient,
) -> None:
    deep_link = mcp_client.get("/notes/14_Devices/G-JJ-003.md")
    unknown_api = mcp_client.get("/api/does-not-exist")

    assert deep_link.status_code == 200
    assert deep_link.text == INDEX_HTML
    assert unknown_api.status_code == 404
    assert _post_initialize(mcp_client).status_code == 200


def test_mcp_without_running_service_answers_503(
    app_settings: Settings, frontend_dist: Path
) -> None:
    app = _mcp_app(app_settings, frontend_dist, with_service=False)
    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        response = _post_initialize(client)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "index_not_ready"


def test_transport_security_lists_each_host_with_and_without_port() -> None:
    settings = transport_security(["localhost", "[::1]"])

    assert settings.allowed_hosts == ["localhost", "localhost:*", "[::1]", "[::1]:*"]
    assert settings.allowed_origins == [
        "http://localhost",
        "http://localhost:*",
        "http://[::1]",
        "http://[::1]:*",
    ]


def test_install_keeps_root_logging_handlers(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    level = root.level

    install(app_ctx)

    assert root.handlers == []
    assert root.level == level
    assert isinstance(app_ctx.services.get(MCP_HTTP), McpHttpService)


@pytest.mark.anyio
async def test_mcp_service_stops_and_starts_once(app_ctx: AppContext) -> None:
    install(app_ctx)
    service = _service(app_ctx)

    await service.start()
    await service.start()
    running = service.running
    await service.stop()
    await service.stop()

    assert running is True
    assert service.running is False


# --- MCP sessions over streamable HTTP ------------------------------------------------


@asynccontextmanager
async def _running_app(
    settings: Settings, frontend_dist: Path
) -> AsyncIterator[FastAPI]:
    app = _mcp_app(settings, frontend_dist, with_service=True)
    async with app.router.lifespan_context(app):
        service = _service(app.state.ctx)
        assert await anyio.to_thread.run_sync(
            service.wait_running, INDEX_READY_TIMEOUT_S
        )
        yield app
    assert service.running is False


def _asgi_client(app: FastAPI) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), timeout=HTTP_TIMEOUT
    )


@pytest.mark.anyio
async def test_mounted_endpoint_lists_and_calls_tools_over_streamable_http(
    app_settings: Settings, frontend_dist: Path
) -> None:
    async with (
        _running_app(app_settings, frontend_dist) as app,
        _asgi_client(app) as http,
        Client(
            streamable_http_client(f"{TEST_ORIGIN}/mcp", http_client=http)
        ) as client,
    ):
        tools = (await client.list_tools()).tools
        result = await client.call_tool("read_note", {"path": DEVICE_PATH})
        refused = await client.call_tool("read_note", {"path": ".git/config"})

    assert sorted(tool.name for tool in tools) == sorted(TOOL_NAMES)
    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["name"] == "G-JJ-003"
    assert refused.is_error is True


async def _every_tool(reader: VaultReadPort) -> list[BaseModel]:
    filters = [TableFilterInput(field="technique", op="eq", value="Raman")]
    sort = [TableSortInput(field="meas_id", direction="desc")]
    return [
        await reader.search_notes("Raman sample", None, 5),
        await reader.read_note(DEVICE_PATH, 10, 1_000),
        await reader.query_table("measurement", filters, ["meas_id"], sort, 10, 0),
        await reader.get_lineage(SAMPLE_PATH, "descendants", 2),
        await reader.list_pending_candidates(20, 0, True),
    ]


@pytest.mark.anyio
async def test_remote_reader_matches_local_reader_output(
    app_settings: Settings, frontend_dist: Path
) -> None:
    async with _running_app(app_settings, frontend_dist) as app:
        ctx: AppContext = app.state.ctx
        local = LocalVaultReader(
            lambda: ctx.indexer, ctx.registry, ctx.settings.vault_path
        )
        remote = RemoteVaultReader(
            TEST_ORIGIN, http_client_factory=lambda: _asgi_client(app)
        )
        expected = await _every_tool(local)
        received = await _every_tool(remote)

    assert received == expected


@pytest.mark.anyio
async def test_remote_reader_passes_on_the_app_error_message(
    app_settings: Settings, frontend_dist: Path
) -> None:
    async with _running_app(app_settings, frontend_dist) as app:
        remote = RemoteVaultReader(
            TEST_ORIGIN, http_client_factory=lambda: _asgi_client(app)
        )
        with pytest.raises(VaultReadError) as caught:
            await remote.read_note("../outside.md", 0, 1_000)

    assert str(caught.value) == (
        "No note at '../outside.md'. Use search_notes to find the path."
    )
