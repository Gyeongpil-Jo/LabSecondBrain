"""Security middleware and SPA fallback of docs 05 chapter 2, driven in process."""

from __future__ import annotations

import hashlib
import logging
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

import anyio
import pytest
from fastapi import FastAPI, Request, UploadFile, WebSocket
from fastapi.params import Form
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.types import Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from backend.api.errors import install_error_handlers
from backend.api.security import (
    ATTACHMENT_CSP,
    DOCS_URL,
    JSON_BODY_LIMIT,
    OPENAPI_URL,
    SecurityMiddleware,
    content_security_policy,
    install_frontend_routes,
)
from backend.settings import Settings
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    api_routes,
    open_api_client,
)

ALLOWED_HOSTS = ("localhost", "127.0.0.1", "[::1]")
GOOD_HOST = "localhost:8080"
GOOD_ORIGIN = "http://localhost:8080"
LSB_OK = {"origin": GOOD_ORIGIN, "x-lsb-request": "1"}
UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
REQUEST_ID = re.compile(r"[0-9a-f]{16}")
INDEX_HTML = b"<!doctype html><html><body><div id=root></div></body></html>"
MIB = 1024 * 1024
JSON_LOOKING_BODY = b'{"name": "x"}'
PATH_PARAMETER = re.compile(r"\{[^}]+\}")
PATH_PARAMETER_VALUE = "x"

EXPECTED_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https:; font-src 'self' data:; "
    "connect-src 'self' ws://localhost:8080; frame-src 'none'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def _sse() -> Iterator[bytes]:
    yield b"data: hi\n\n"


class _NamePayload(BaseModel):
    name: str


def _build_app(dist: Path, *, dev: bool = False) -> FastAPI:
    app = FastAPI(
        docs_url=DOCS_URL if dev else None,
        openapi_url=OPENAPI_URL if dev else None,
        redoc_url=None,
    )
    install_error_handlers(app)

    @app.api_route("/api/ping", methods=["GET", "HEAD"], include_in_schema=False)
    def ping() -> dict[str, bool]:
        return {"ok": True}

    @app.api_route("/api/items", methods=list(UNSAFE_METHODS), include_in_schema=False)
    def items() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/api/echo")
    async def echo(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/api/notes")
    async def create_note(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/api/json-body")
    def json_body(payload: _NamePayload) -> dict[str, str]:
        return {"name": payload.name}

    @app.post("/api/optional-json-body")
    def optional_json_body(payload: _NamePayload | None = None) -> dict[str, bool]:
        return {"empty": payload is None}

    @app.post("/api/upload")
    async def upload(file: UploadFile) -> dict[str, int]:
        return {"size": len(await file.read())}

    @app.get("/api/events")
    def events() -> StreamingResponse:
        return StreamingResponse(_sse(), media_type="text/event-stream")

    @app.get("/api/attachments/file")
    def attachment() -> Response:
        return Response(
            b"\x89PNG",
            media_type="image/png",
            headers={"Cache-Control": "private, no-cache"},
        )

    @app.get("/api/leaky-cors")
    def leaky_cors() -> JSONResponse:
        return JSONResponse(
            {}, headers={"Access-Control-Allow-Origin": "*", "Vary": "Origin"}
        )

    @app.get("/api/crash")
    def crash() -> None:
        raise RuntimeError("boom in /Users/someone/vault")

    @app.post("/mcp")
    @app.post("/mcp/")
    def mcp() -> dict[str, bool]:
        return {"ok": True}

    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_json({"type": "hello"})
        await websocket.close()

    install_frontend_routes(app, dist)
    app.add_middleware(SecurityMiddleware, allowed_hosts=ALLOWED_HOSTS, dev=dev)
    return app


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_bytes(INDEX_HTML)
    (root / "favicon.svg").write_text("<svg/>")
    (root / "assets" / "app-1a2b.js").write_text("console.log(1)")
    return root


@pytest.fixture
def client(dist: Path) -> TestClient:
    return TestClient(_build_app(dist), base_url=f"http://{GOOD_HOST}")


def _code(response: object) -> str:
    return response.json()["error"]["code"]  # type: ignore[attr-defined]


def _run_raw(scope: Scope) -> list[Message]:
    """Call the middleware without a test client (for headers it cannot omit)."""
    messages: list[Message] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        raise AssertionError("the request should have been rejected")

    async def receive() -> Message:
        if scope["type"] == "websocket":
            return {"type": "websocket.connect"}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        messages.append(message)

    middleware = SecurityMiddleware(inner, allowed_hosts=ALLOWED_HOSTS)
    anyio.run(middleware, scope, receive, send)
    return messages


def _http_scope(headers: list[tuple[bytes, bytes]], method: str = "GET") -> Scope:
    return {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "path": "/api/ping",
        "raw_path": b"/api/ping",
        "query_string": b"",
        "headers": headers,
        "scheme": "http",
    }


# --- 2.2 Host ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/"),
        ("GET", "/assets/app-1a2b.js"),
        ("GET", "/favicon.svg"),
        ("GET", "/api/ping"),
        ("GET", "/ws/events"),
        ("POST", "/mcp"),
        ("POST", "/mcp/"),
    ],
)
def test_unknown_host_returns_421(client: TestClient, method: str, path: str) -> None:
    response = client.request(
        method, path, headers={"host": "evil.example:8080", **LSB_OK}
    )

    assert response.status_code == 421
    assert _code(response) == "host_not_allowed"


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost:8080",
        "localhost:5173",
        "LOCALHOST:8080",
        "LocalHost",
        "127.0.0.1",
        "127.0.0.1:18080",
        "[::1]",
        "[::1]:8080",
        "[0:0:0:0:0:0:0:1]:8080",
        "localhost:1",
        "localhost:65535",
    ],
)
def test_allowed_host_is_accepted(client: TestClient, host: str) -> None:
    response = client.get("/api/ping", headers={"host": host})

    assert response.status_code == 200


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        "localhost.evil.example",
        "evil.example:8080",
        "localhost.",
        "localhost.:8080",
        "127.0.0.1.nip.io",
        "127.1",
        "2130706433",
        "0x7f000001",
        "[::ffff:127.0.0.1]",
        "[::2]",
        "::1",
        "[::1",
        "[::1]x",
        "localhost:",
        "localhost:abc",
        "localhost:99999",
        "localhost:0",
        "localhost:8080:8080",
        "user@localhost",
        "localhost/path",
        "local host",
        " localhost",
        "",
        "*",
    ],
)
def test_malformed_or_foreign_host_returns_421(client: TestClient, host: str) -> None:
    response = client.get("/api/ping", headers={"host": host})

    assert response.status_code == 421
    assert _code(response) == "host_not_allowed"


def test_missing_host_header_returns_421() -> None:
    messages = _run_raw(_http_scope([]))

    assert messages[0]["type"] == "http.response.start"
    assert messages[0]["status"] == 421


@pytest.mark.parametrize(
    "hosts", [(b"localhost", b"localhost"), (b"localhost", b"evil.example")]
)
def test_duplicate_host_headers_return_421(hosts: tuple[bytes, bytes]) -> None:
    messages = _run_raw(_http_scope([(b"host", value) for value in hosts]))

    assert messages[0]["status"] == 421


def test_non_ascii_host_returns_421() -> None:
    messages = _run_raw(_http_scope([(b"host", "localhöst".encode("latin-1"))]))

    assert messages[0]["status"] == 421


def test_forwarded_host_header_is_ignored(client: TestClient) -> None:
    rebinding = client.get(
        "/api/ping",
        headers={"host": "evil.example", "x-forwarded-host": "localhost"},
    )
    forwarded_evil = client.get(
        "/api/ping",
        headers={"host": GOOD_HOST, "x-forwarded-host": "evil.example"},
    )

    assert rebinding.status_code == 421
    assert forwarded_evil.status_code == 200


def test_ipv6_host_with_matching_origin_is_accepted(client: TestClient) -> None:
    response = client.post(
        "/api/items",
        headers={
            "host": "[::1]:8080",
            "origin": "http://[::1]:8080",
            "x-lsb-request": "1",
        },
    )

    assert response.status_code == 200


# --- 2.2 Origin and X-LSB-Request -------------------------------------------------


@pytest.mark.parametrize("method", UNSAFE_METHODS)
def test_unsafe_request_with_origin_and_header_passes(
    client: TestClient, method: str
) -> None:
    response = client.request(method, "/api/items", headers=LSB_OK)

    assert response.status_code == 200


@pytest.mark.parametrize("method", UNSAFE_METHODS)
def test_unsafe_request_without_lsb_header_returns_403(
    client: TestClient, method: str
) -> None:
    response = client.request(method, "/api/items", headers={"origin": GOOD_ORIGIN})

    assert response.status_code == 403
    assert _code(response) == "csrf_header_missing"


@pytest.mark.parametrize("value", ["0", "true", "yes", "", "11", "1 ,1"])
def test_lsb_header_other_than_one_returns_403(client: TestClient, value: str) -> None:
    response = client.post(
        "/api/items", headers={"origin": GOOD_ORIGIN, "x-lsb-request": value}
    )

    assert response.status_code == 403
    assert _code(response) == "csrf_header_missing"


def test_duplicate_lsb_header_returns_403(client: TestClient) -> None:
    response = client.post(
        "/api/items",
        headers=[
            ("origin", GOOD_ORIGIN),
            ("x-lsb-request", "1"),
            ("x-lsb-request", "1"),
        ],
    )

    assert response.status_code == 403
    assert _code(response) == "csrf_header_missing"


@pytest.mark.parametrize("method", UNSAFE_METHODS)
@pytest.mark.parametrize(
    "origin",
    [
        None,
        "null",
        "http://evil.example",
        "http://evil.example:8080",
        "http://localhost:9999",
        "http://localhost",
        "https://localhost:8080",
        "http://localhost:8080/",
        "http://127.0.0.1:8080",
        "HTTP://LOCALHOST:8080",
        "",
    ],
)
def test_unsafe_request_with_foreign_origin_returns_403(
    client: TestClient, method: str, origin: str | None
) -> None:
    headers = {"x-lsb-request": "1"}
    if origin is not None:
        headers["origin"] = origin

    response = client.request(method, "/api/items", headers=headers)

    assert response.status_code == 403
    assert _code(response) == "origin_not_allowed"


def test_duplicate_origin_header_returns_403(client: TestClient) -> None:
    response = client.post(
        "/api/items",
        headers=[
            ("origin", GOOD_ORIGIN),
            ("origin", GOOD_ORIGIN),
            ("x-lsb-request", "1"),
        ],
    )

    assert _code(response) == "origin_not_allowed"


def test_origin_is_checked_before_lsb_header(client: TestClient) -> None:
    response = client.post("/api/items", headers={"origin": "http://evil.example"})

    assert _code(response) == "origin_not_allowed"


def test_host_is_checked_before_origin(client: TestClient) -> None:
    response = client.post(
        "/api/items", headers={"host": "evil.example", "origin": "http://evil.example"}
    )

    assert response.status_code == 421


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_safe_request_needs_no_origin_or_header(
    client: TestClient, method: str
) -> None:
    response = client.request(
        method, "/api/ping", headers={"origin": "http://evil.example"}
    )

    assert response.status_code == 200


@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_mcp_post_without_lsb_header_passes_middleware(
    client: TestClient, path: str
) -> None:
    response = client.post(path, json={})

    assert response.status_code == 200


def test_unsafe_request_outside_api_is_not_header_checked(client: TestClient) -> None:
    response = client.post("/some/page")

    assert response.status_code == 405
    assert _code(response) == "method_not_allowed"


def test_every_unsafe_api_route_enforces_origin_and_header(
    api_client: ApiTestClient,
) -> None:
    """Runs over the assembled ``backend.main.create_app`` (docs 05 2.2)."""
    app = api_client.app
    assert isinstance(app, FastAPI)
    checked = 0
    for path, methods in api_routes(app):
        for method in sorted(methods & set(UNSAFE_METHODS)):
            without_origin = api_client.without_browser_headers(
                method, path, headers={"x-lsb-request": "1"}
            )
            without_header = api_client.without_browser_headers(
                method, path, headers={"origin": GOOD_ORIGIN}
            )
            assert _code(without_origin) == "origin_not_allowed", (method, path)
            assert _code(without_header) == "csrf_header_missing", (method, path)
            checked += 1
    assert checked >= 1  # POST /api/vault/adoption; Step 3 routes join here


@pytest.mark.parametrize(
    ("method", "path", "allow"),
    [
        ("DELETE", "/api/notes/file", "GET, PUT"),
        ("POST", "/api/notes/tree", "GET"),
        ("PUT", "/api/git/rollback", "POST"),
        ("DELETE", "/api/profiles/research_core/file", "GET, PUT"),
    ],
)
def test_included_router_path_with_wrong_method_returns_405(
    api_client: ApiTestClient, method: str, path: str, allow: str
) -> None:
    response = api_client.request(method, path)

    assert response.status_code == 405
    assert _code(response) == "method_not_allowed"
    assert response.headers["allow"] == allow


def test_unknown_path_in_assembled_app_returns_404(api_client: ApiTestClient) -> None:
    response = api_client.post("/api/notes/does-not-exist")

    assert response.status_code == 404
    assert _code(response) == "not_found"


# --- WebSocket handshake -------------------------------------------------------


def test_ws_handshake_with_same_origin_is_accepted(client: TestClient) -> None:
    headers = {"host": GOOD_HOST, "origin": GOOD_ORIGIN}

    with client.websocket_connect("/ws/events", headers=headers) as ws:
        assert ws.receive_json() == {"type": "hello"}


@pytest.mark.parametrize(
    "origin",
    [
        None,
        "null",
        "http://evil.example",
        "http://localhost:9999",
        "https://localhost:8080",
    ],
)
def test_ws_handshake_with_foreign_or_missing_origin_rejected(
    client: TestClient, origin: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    headers = {"host": GOOD_HOST}
    if origin is not None:
        headers["origin"] = origin

    with caplog.at_level(logging.WARNING, logger="backend.api.security"):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/events", headers=headers):
                pass

    assert "origin_not_allowed" in caplog.text


def test_ws_handshake_with_unknown_host_rejected(client: TestClient) -> None:
    headers = {"host": "evil.example:8080", "origin": "http://evil.example:8080"}

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/events", headers=headers):
            pass


def test_ws_handshake_rejection_closes_before_accept() -> None:
    scope: Scope = {
        "type": "websocket",
        "path": "/ws/events",
        "raw_path": b"/ws/events",
        "query_string": b"",
        "headers": [(b"host", b"localhost:8080")],
        "scheme": "ws",
    }

    messages = _run_raw(scope)

    assert [message["type"] for message in messages] == ["websocket.close"]


# --- 2.3 response headers --------------------------------------------------------


@pytest.mark.parametrize(
    "path", ["/api/ping", "/api/missing", "/", "/deep/link", "/assets/app-1a2b.js"]
)
def test_every_response_carries_security_headers(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.headers["content-security-policy"] == EXPECTED_CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert REQUEST_ID.fullmatch(response.headers["x-request-id"])


def test_csp_is_sent_once_on_one_line(client: TestClient) -> None:
    response = client.get("/api/ping")

    assert response.headers.get_list("content-security-policy") == [EXPECTED_CSP]
    assert "\n" not in EXPECTED_CSP
    assert content_security_policy(GOOD_HOST) == EXPECTED_CSP


def test_rejected_host_response_does_not_reflect_host_in_csp(
    client: TestClient,
) -> None:
    response = client.get("/api/ping", headers={"host": "evil.example"})

    csp = response.headers["content-security-policy"]
    assert "evil.example" not in csp
    assert "connect-src 'self';" in csp
    assert response.headers["x-content-type-options"] == "nosniff"


def test_error_request_id_matches_header(client: TestClient) -> None:
    response = client.post("/api/items", headers={"origin": GOOD_ORIGIN})

    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


def test_request_ids_are_unique(client: TestClient) -> None:
    ids = {client.get("/api/ping").headers["x-request-id"] for _ in range(5)}

    assert len(ids) == 5


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/api/ping", "no-store"),
        ("/api/missing", "no-store"),
        ("/api/events", "no-cache"),
        ("/", "no-cache"),
        ("/deep/link", "no-cache"),
        ("/assets/app-1a2b.js", "public, max-age=31536000, immutable"),
        ("/api/attachments/file", "private, no-cache"),
    ],
)
def test_cache_control_by_response_kind(
    client: TestClient, path: str, expected: str
) -> None:
    response = client.get(path)

    assert response.headers.get_list("cache-control") == [expected]


def test_attachment_response_gets_sandbox_csp(client: TestClient) -> None:
    response = client.get("/api/attachments/file")

    assert response.headers["content-security-policy"] == ATTACHMENT_CSP
    assert ATTACHMENT_CSP == "sandbox; default-src 'none'"


def test_no_response_carries_access_control_headers(client: TestClient) -> None:
    preflight = client.options(
        "/api/items",
        headers={
            "origin": "http://evil.example",
            "access-control-request-method": "POST",
            "access-control-request-headers": "x-lsb-request",
        },
    )
    leaky = client.get("/api/leaky-cors", headers={"origin": "http://evil.example"})

    assert preflight.status_code == 405
    for response in (preflight, leaky):
        assert not [
            key for key in response.headers if key.startswith("access-control-")
        ]


def test_options_on_unknown_api_path_returns_404(client: TestClient) -> None:
    response = client.options("/api/nothing")

    assert response.status_code == 404
    assert _code(response) == "not_found"


def test_docs_paths_get_no_csp_in_dev_mode(dist: Path) -> None:
    client = TestClient(_build_app(dist, dev=True), base_url=f"http://{GOOD_HOST}")

    docs = client.get(DOCS_URL)
    schema = client.get(OPENAPI_URL)

    assert docs.status_code == 200 and schema.status_code == 200
    assert "content-security-policy" not in docs.headers
    assert "content-security-policy" not in schema.headers
    assert client.get("/api/ping").headers["content-security-policy"] == EXPECTED_CSP


def test_docs_paths_are_not_exempt_in_production(client: TestClient) -> None:
    response = client.get(DOCS_URL)

    assert response.status_code == 404
    assert response.headers["content-security-policy"] == EXPECTED_CSP


# --- 2.1 body size --------------------------------------------------------------


def test_body_at_json_limit_is_accepted(client: TestClient) -> None:
    response = client.post("/api/echo", content=b"x" * JSON_BODY_LIMIT, headers=LSB_OK)

    assert response.json() == {"size": JSON_BODY_LIMIT}


def test_body_over_limit_by_content_length_returns_413(client: TestClient) -> None:
    response = client.post(
        "/api/echo", content=b"x" * (JSON_BODY_LIMIT + 1), headers=LSB_OK
    )

    assert response.status_code == 413
    assert _code(response) == "payload_too_large"


def test_streamed_body_over_limit_returns_413(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(3):
            yield b"x" * (JSON_BODY_LIMIT // 2)

    response = client.post("/api/echo", content=chunks(), headers=LSB_OK)

    assert response.status_code == 413
    assert _code(response) == "payload_too_large"


def test_note_creation_accepts_larger_body(client: TestClient) -> None:
    size = 2 * MIB

    response = client.post("/api/notes", content=b"x" * size, headers=LSB_OK)

    assert response.json() == {"size": size}


# --- 1.1 JSON content type ------------------------------------------------------


@pytest.mark.parametrize(
    "content_type",
    [
        "text/plain",
        "text/plain; charset=utf-8",
        "application/x-www-form-urlencoded",
        "multipart/form-data; boundary=x",
        "application/merge-patch+json",
        "application/jsonx",
        "",
    ],
)
def test_json_body_route_with_other_content_type_returns_415(
    client: TestClient, content_type: str
) -> None:
    response = client.post(
        "/api/json-body",
        content=JSON_LOOKING_BODY,
        headers={**LSB_OK, "content-type": content_type},
    )

    assert response.status_code == 415
    assert _code(response) == "unsupported_media_type"
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


@pytest.mark.parametrize(
    "content_type",
    ["application/json", "application/json; charset=utf-8", "Application/JSON"],
)
def test_json_body_route_with_json_content_type_is_accepted(
    client: TestClient, content_type: str
) -> None:
    response = client.post(
        "/api/json-body",
        content=JSON_LOOKING_BODY,
        headers={**LSB_OK, "content-type": content_type},
    )

    assert response.status_code == 200
    assert response.json() == {"name": "x"}


def test_json_body_route_without_content_type_returns_415(client: TestClient) -> None:
    response = client.post("/api/json-body", content=JSON_LOOKING_BODY, headers=LSB_OK)

    assert "content-type" not in response.request.headers
    assert response.status_code == 415
    assert _code(response) == "unsupported_media_type"


def test_streamed_json_body_with_text_plain_returns_415(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        yield JSON_LOOKING_BODY

    response = client.post(
        "/api/json-body",
        content=chunks(),
        headers={**LSB_OK, "content-type": "text/plain"},
    )

    assert response.status_code == 415
    assert _code(response) == "unsupported_media_type"


def test_json_body_route_without_body_is_not_media_checked(client: TestClient) -> None:
    response = client.post(
        "/api/optional-json-body", headers={**LSB_OK, "content-type": "text/plain"}
    )

    assert response.status_code == 200
    assert response.json() == {"empty": True}


def test_multipart_upload_route_is_not_media_checked(client: TestClient) -> None:
    response = client.post(
        "/api/upload", files={"file": ("rows.csv", b"a,b\n1,2\n")}, headers=LSB_OK
    )

    assert response.status_code == 200
    assert response.json() == {"size": 8}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/echo"),
        ("POST", "/mcp"),
        ("POST", "/mcp/"),
        ("GET", "/api/events"),
    ],
)
def test_routes_without_json_body_are_not_media_checked(
    client: TestClient, method: str, path: str
) -> None:
    response = client.request(
        method,
        path,
        content=JSON_LOOKING_BODY,
        headers={**LSB_OK, "content-type": "text/plain"},
    )

    assert response.status_code == 200


def test_oversized_text_body_returns_413_before_415(client: TestClient) -> None:
    response = client.post(
        "/api/json-body",
        content=b"x" * (JSON_BODY_LIMIT + 1),
        headers={**LSB_OK, "content-type": "text/plain"},
    )

    assert response.status_code == 413
    assert _code(response) == "payload_too_large"


def _json_body_routes(app: FastAPI) -> list[tuple[str, str]]:
    """``(method, path)`` of every route whose handler reads a JSON body."""
    found: list[tuple[str, str]] = []
    for context in iter_route_contexts(app.routes):
        body_field = getattr(context, "body_field", None)
        if body_field is None or isinstance(body_field.field_info, Form):
            continue
        for method in sorted(context.methods or ()):
            found.append((method, str(context.path)))
    return found


def _vault_fingerprint(vault: Path) -> tuple[str, dict[str, str]]:
    """Git ``HEAD`` and the sha256 of every file outside ``.git``."""
    head = subprocess.run(
        ["git", "-C", str(vault), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    files = {
        path.relative_to(vault)
        .as_posix(): hashlib.sha256(path.read_bytes())
        .hexdigest()
        for path in vault.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(vault).parts
    }
    return head, files


@pytest.fixture
def default_routes_client(app_settings: Settings) -> Iterator[ApiTestClient]:
    """The served app's routes (``/mcp`` included); no Step 3 services run."""
    from backend.main import DEFAULT_ROUTE_INSTALLERS, create_app

    app = create_app(app_settings, route_installers=DEFAULT_ROUTE_INSTALLERS)
    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client


def test_every_json_body_route_rejects_text_plain_with_415_and_keeps_vault(
    default_routes_client: ApiTestClient, app_settings: Settings
) -> None:
    app = default_routes_client.app
    assert isinstance(app, FastAPI)
    routes = _json_body_routes(app)
    before = _vault_fingerprint(app_settings.vault_path)

    for method, path in routes:
        url = PATH_PARAMETER.sub(PATH_PARAMETER_VALUE, path)
        response = default_routes_client.request(
            method,
            url,
            content=JSON_LOOKING_BODY,
            headers={"content-type": "text/plain"},
        )
        assert response.status_code == 415, (method, path, response.text)
        assert _code(response) == "unsupported_media_type", (method, path)

    assert _vault_fingerprint(app_settings.vault_path) == before
    assert {
        ("POST", "/api/notes"),
        ("PUT", "/api/notes/file"),
        ("PATCH", "/api/notes/properties"),
        ("PUT", "/api/canvas/file"),
        ("POST", "/api/vault/adoption"),
        ("PUT", "/api/profiles/{profile_id}/file"),
    } <= set(routes)
    assert ("POST", "/api/templates/batch/preview") not in routes


def test_assembled_multipart_upload_route_is_not_media_checked(
    default_routes_client: ApiTestClient,
) -> None:
    response = default_routes_client.post(
        "/api/templates/batch/preview",
        files={"file": ("rows.csv", b"a,b\n1,2\n")},
    )

    assert response.status_code != 415


# --- unexpected errors and logging ------------------------------------------------


def test_unexpected_exception_returns_internal_with_headers(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR):
        response = client.get("/api/crash")

    assert response.status_code == 500
    assert _code(response) == "internal"
    assert "/Users/someone" not in response.text
    assert response.headers["content-security-policy"] == EXPECTED_CSP
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    assert response.headers["x-request-id"] in caplog.text


def test_rejection_is_logged_with_method_path_host_and_origin(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="backend.api.security"):
        client.post("/api/items", headers={"origin": "http://evil.example"})

    record = caplog.records[-1]
    assert record.levelno == logging.WARNING
    message = record.getMessage()
    for part in ("POST", "/api/items", "localhost:8080", "http://evil.example"):
        assert part in message


@pytest.mark.parametrize("hosts", [(), ("*",), ("localhost", "*"), ("localhost:8080",)])
def test_middleware_refuses_unusable_allowed_hosts(hosts: tuple[str, ...]) -> None:
    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        return None

    with pytest.raises(ValueError, match="allowed_hosts"):
        SecurityMiddleware(inner, allowed_hosts=hosts)


# --- 2.4 SPA fallback --------------------------------------------------------------


def test_unknown_api_path_returns_json_404_not_index_html(client: TestClient) -> None:
    for method in ("GET", "POST"):
        response = client.request(method, "/api/does/not/exist", headers=LSB_OK)

        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")
        assert _code(response) == "not_found"


def test_known_api_path_with_wrong_method_returns_405(client: TestClient) -> None:
    response = client.get("/api/items")

    assert response.status_code == 405
    assert _code(response) == "method_not_allowed"


def test_unknown_ws_http_path_returns_json_404(client: TestClient) -> None:
    response = client.get("/ws/nothing")

    assert response.status_code == 404
    assert _code(response) == "not_found"


@pytest.mark.parametrize("path", ["/", "/lineage", "/workspace/10_Samples/S-1.md"])
def test_deep_link_returns_index_html(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 200
    assert response.content == INDEX_HTML
    assert response.headers["content-type"].startswith("text/html")


def test_head_on_deep_link_returns_headers_only(client: TestClient) -> None:
    response = client.head("/lineage")

    assert response.status_code == 200
    assert response.content == b""


def test_root_file_listed_at_install_is_served(client: TestClient, dist: Path) -> None:
    (dist / "late.svg").write_text("<svg/>")

    favicon = client.get("/favicon.svg")
    late = client.get("/late.svg")

    assert favicon.content == b"<svg/>"
    assert late.content == INDEX_HTML


def test_missing_asset_returns_404_not_index(client: TestClient) -> None:
    response = client.get("/assets/missing.js")

    assert response.status_code == 404
    assert _code(response) == "not_found"


def test_fallback_without_index_returns_503(tmp_path: Path) -> None:
    client = TestClient(_build_app(tmp_path / "absent"), base_url=f"http://{GOOD_HOST}")

    page = client.get("/lineage")
    asset = client.get("/assets/app.js")

    assert page.status_code == 503
    assert _code(page) == "frontend_not_built"
    assert asset.status_code == 404
