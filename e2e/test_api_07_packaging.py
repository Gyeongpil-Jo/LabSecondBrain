"""Packaging checks P1 to P8 outside the scenarios (docs 07 6.2)."""

from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import threading
import time
from typing import IO, Final

import pytest

from e2e.conftest import (
    APP_PORT,
    BASE_URL,
    CONTAINER,
    SAMPLE_DECK_SOURCE,
    App,
    Json,
    compose,
    container_logs,
    docker,
    docker_env,
    error_code,
    expect,
)

pytestmark = pytest.mark.e2e

KEY_PREFIX: Final = "sk-ant-"
MCP_TOOL_COUNT: Final = 5
MCP_PROTOCOL_VERSION: Final = "2025-06-18"
MCP_TIMEOUT_S: Final = 60.0
MCP_ACCEPT: Final = {"Accept": "application/json, text/event-stream"}
CLIENT_INFO: Final = {"name": "lsb-e2e", "version": "1"}
FOREIGN_HOST: Final = "evil.example"
FOREIGN_ORIGIN: Final = "http://evil.example"
WS_KEY: Final = "dGhlIHNhbXBsZSBub25jZQ=="
SOCKET_TIMEOUT_S: Final = 15.0
READ_ONLY_TARGETS: Final = ("/data/raw", "/data/ppt_watch")


# --- MCP clients ----------------------------------------------------------------------


def initialize_message(request_id: int) -> Json:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        },
    }


INITIALIZED: Final = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def tools_list_message(request_id: int) -> Json:
    return {"jsonrpc": "2.0", "id": request_id, "method": "tools/list"}


class StdioMcp:
    """``docker exec -i <container> python -m backend.mcp_server.server``."""

    def __init__(self) -> None:
        self._process = subprocess.Popen(
            [
                "docker",
                "exec",
                "-i",
                CONTAINER,
                "python",
                "-m",
                "backend.mcp_server.server",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=docker_env(),
        )
        self._lines: queue.Queue[bytes] = queue.Queue()
        self.stderr: list[bytes] = []
        assert self._process.stdout is not None and self._process.stderr is not None
        threading.Thread(
            target=self._pump, args=(self._process.stdout,), daemon=True
        ).start()
        threading.Thread(
            target=self._drain, args=(self._process.stderr,), daemon=True
        ).start()

    def _pump(self, stream: IO[bytes]) -> None:
        for line in stream:
            self._lines.put(line)
        self._lines.put(b"")

    def _drain(self, stream: IO[bytes]) -> None:
        self.stderr.extend(stream)

    def send(self, message: Json) -> None:
        assert self._process.stdin is not None
        self._process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        self._process.stdin.flush()

    def receive(self, request_id: int) -> Json:
        deadline = time.monotonic() + MCP_TIMEOUT_S
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"no MCP answer to {request_id}: {self.stderr}")
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                continue
            if line == b"":
                raise AssertionError(f"MCP server closed stdout: {self.stderr}")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == request_id:
                return message

    def close(self) -> int:
        if self._process.stdin is not None:
            self._process.stdin.close()
        try:
            return self._process.wait(timeout=MCP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            self._process.kill()
            return self._process.wait(timeout=MCP_TIMEOUT_S)


def sse_or_json(text: str, content_type: str) -> Json:
    """The JSON-RPC message of a streamable HTTP answer (JSON or one SSE event)."""
    if content_type.startswith("application/json"):
        body = json.loads(text)
        assert isinstance(body, dict), body
        return body
    data = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
    messages = [json.loads(item) for item in data if item]
    answers = [m for m in messages if isinstance(m, dict) and "id" in m]
    assert len(answers) == 1, text
    return answers[0]


def http_mcp_tools(app: App) -> list[str]:
    response = app.api.post(
        "/mcp", json_body=initialize_message(1), headers=MCP_ACCEPT, browser=False
    )
    answer = sse_or_json(response.text, response.headers.get("content-type", ""))
    assert response.status_code == 200, response.text
    assert "result" in answer, answer
    session: dict[str, str] = dict(MCP_ACCEPT)
    session_id = response.headers.get("mcp-session-id")
    if session_id:
        session["mcp-session-id"] = session_id
    session["mcp-protocol-version"] = answer["result"]["protocolVersion"]
    notified = app.api.post(
        "/mcp", json_body=INITIALIZED, headers=session, browser=False
    )
    assert notified.status_code in (200, 202), notified.text
    listed = app.api.post(
        "/mcp", json_body=tools_list_message(2), headers=session, browser=False
    )
    assert listed.status_code == 200, listed.text
    tools = sse_or_json(listed.text, listed.headers.get("content-type", ""))
    return sorted(tool["name"] for tool in tools["result"]["tools"])


# --- raw WebSocket handshake ----------------------------------------------------------


def read_exactly(sock: socket.socket, buffer: bytes, size: int) -> bytes:
    while len(buffer) < size:
        chunk = sock.recv(4096)
        if not chunk:
            raise AssertionError("connection closed during a WebSocket frame")
        buffer += chunk
    return buffer


def ws_handshake(host: str, origin: str | None) -> tuple[int, str, Json | None]:
    """Status, response head and first text frame (101 only) of ``/ws/events``."""
    lines = [
        "GET /ws/events HTTP/1.1",
        f"Host: {host}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {WS_KEY}",
        "Sec-WebSocket-Version: 13",
    ]
    if origin is not None:
        lines.append(f"Origin: {origin}")
    with socket.create_connection(("127.0.0.1", APP_PORT), SOCKET_TIMEOUT_S) as sock:
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        head, _, rest = data.partition(b"\r\n\r\n")
        status = int(head.split(b" ", 2)[1])
        if status != 101:
            return status, head.decode("latin-1"), None
        rest = read_exactly(sock, rest, 2)
        length, offset = rest[1] & 0x7F, 2
        if length == 126:
            rest = read_exactly(sock, rest, 4)
            length, offset = int.from_bytes(rest[2:4], "big"), 4
        elif length == 127:
            rest = read_exactly(sock, rest, 10)
            length, offset = int.from_bytes(rest[2:10], "big"), 10
        rest = read_exactly(sock, rest, offset + length)
        frame = json.loads(rest[offset : offset + length])
        return status, head.decode("latin-1"), frame


# --- P1 -------------------------------------------------------------------------------


def test_p1_capabilities_report_all_tools_and_production_mode(settled: App) -> None:
    """P1: ``tools.knap``, ``tools.clip_bridge``, ``tools.ppt_render`` are true and
    ``dev`` is false."""
    body = expect(settled.api.get("/api/capabilities"), 200)
    tools = body["tools"]
    assert (tools["knap"], tools["clip_bridge"], tools["ppt_render"]) == (
        True,
        True,
        True,
    ), tools
    assert body["dev"] is False


# --- P2 -------------------------------------------------------------------------------


def test_p2_suggest_without_key_is_claude_disabled_and_no_key_leaks(
    settled: App,
) -> None:
    """P2: ``POST /api/approvals/suggest`` is 409 ``claude_disabled``; neither the
    answer nor the container log holds ``sk-ant-``."""
    response = settled.api.post(
        "/api/approvals/suggest", json_body={"source_path": SAMPLE_DECK_SOURCE}
    )
    assert response.status_code == 409, response.text
    assert error_code(response) == "claude_disabled"
    assert KEY_PREFIX not in response.text
    assert KEY_PREFIX not in container_logs()


# --- P3 -------------------------------------------------------------------------------


def test_p3_stdio_and_http_mcp_list_the_same_five_tools(settled: App) -> None:
    """P3: the stdio server in the container answers ``initialize`` and ``tools/list``
    with five tools; ``/mcp`` lists the same (04 5)."""
    client = StdioMcp()
    try:
        client.send(initialize_message(1))
        initialized = client.receive(1)
        assert "result" in initialized, initialized
        client.send(INITIALIZED)
        client.send(tools_list_message(2))
        listed = client.receive(2)
    finally:
        client.close()
    stdio_tools = sorted(tool["name"] for tool in listed["result"]["tools"])
    assert len(stdio_tools) == MCP_TOOL_COUNT, stdio_tools
    assert http_mcp_tools(settled) == stdio_tools


# --- P4 -------------------------------------------------------------------------------


def note_body(name: str) -> Json:
    return {"path": f"00_Inbox/{name}.md", "text": "# refused\n"}


@pytest.mark.parametrize(
    ("name", "headers", "code"),
    [
        ("P4 no origin", {"X-LSB-Request": "1"}, "origin_not_allowed"),
        ("P4 no header", {"Origin": BASE_URL}, "csrf_header_missing"),
        (
            "P4 foreign origin",
            {"Origin": FOREIGN_ORIGIN, "X-LSB-Request": "1"},
            "origin_not_allowed",
        ),
    ],
)
def test_p4_unsafe_request_without_origin_or_header_is_refused(
    settled: App, name: str, headers: dict[str, str], code: str
) -> None:
    """P4: an unsafe request without ``Origin`` or without ``X-LSB-Request`` is
    refused (403) and writes nothing."""
    response = settled.api.post(
        "/api/notes", json_body=note_body(name), headers=headers, browser=False
    )
    assert response.status_code == 403, response.text
    assert error_code(response) == code
    assert not settled.vault.exists(f"00_Inbox/{name}.md")


@pytest.mark.parametrize("path", ["/api/health", "/"])
def test_p4_foreign_host_header_is_421(settled: App, path: str) -> None:
    """P4: a request with ``Host: evil.example`` is 421."""
    response = settled.api.get(path, headers={"Host": FOREIGN_HOST})
    assert response.status_code == 421, response.text
    assert error_code(response) == "host_not_allowed"


def test_p4_mcp_passes_without_lsb_header_but_checks_host_and_origin(
    settled: App,
) -> None:
    """P4: ``/mcp`` needs no ``X-LSB-Request`` but is still checked for ``Host`` and
    ``Origin`` (D-01)."""
    passed = settled.api.post(
        "/mcp", json_body=initialize_message(1), headers=MCP_ACCEPT, browser=False
    )
    assert passed.status_code == 200, passed.text
    foreign_host = settled.api.post(
        "/mcp",
        json_body=initialize_message(1),
        headers={**MCP_ACCEPT, "Host": FOREIGN_HOST},
        browser=False,
    )
    assert foreign_host.status_code == 421, foreign_host.text
    foreign_origin = settled.api.post(
        "/mcp",
        json_body=initialize_message(1),
        headers={**MCP_ACCEPT, "Origin": FOREIGN_ORIGIN},
        browser=False,
    )
    assert foreign_origin.status_code == 403, foreign_origin.text


def test_p4_websocket_handshake_needs_no_lsb_header_but_checks_host_and_origin(
    settled: App,
) -> None:
    """P4: the WebSocket handshake passes without ``X-LSB-Request`` (and says hello);
    a foreign ``Origin``, a missing ``Origin`` or a foreign ``Host`` is refused with
    403 (05 2.1)."""
    host = f"127.0.0.1:{APP_PORT}"
    status, head, frame = ws_handshake(host, BASE_URL)
    assert status == 101, head
    assert frame is not None and frame["type"] == "hello", frame
    assert "access-control-" not in head.lower()
    for refused_host, origin in (
        (host, FOREIGN_ORIGIN),
        (host, None),
        (FOREIGN_HOST, f"http://{FOREIGN_HOST}"),
    ):
        status, head, _ = ws_handshake(refused_host, origin)
        assert status == 403, (refused_host, origin, head)
        assert "access-control-" not in head.lower()


def test_p4_index_page_carries_csp_header(settled: App) -> None:
    """P4: ``GET /`` carries the CSP header (05 2.3)."""
    response = settled.api.get("/")
    assert response.status_code == 200
    csp = response.headers.get("content-security-policy", "")
    assert csp.startswith("default-src 'self'"), csp
    assert f"connect-src 'self' ws://127.0.0.1:{APP_PORT}" in csp
    assert "frame-ancestors 'none'" in csp


def test_p4_no_response_carries_access_control_headers(settled: App) -> None:
    """P4: no response so far (and a cross-origin preflight) has an
    ``Access-Control-*`` header."""
    preflight = settled.api.request(
        "OPTIONS",
        "/api/notes",
        headers={
            "Origin": FOREIGN_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-lsb-request, content-type",
        },
        browser=False,
    )
    assert preflight.status_code in (404, 405), preflight.text
    assert settled.api.responses_seen > 0
    assert settled.api.access_control_headers == []


# --- P5 to P8 -------------------------------------------------------------------------


def test_p5_published_port_is_bound_to_loopback(settled: App) -> None:
    """P5: ``docker compose port app 8080`` starts with ``127.0.0.1:``."""
    published = compose("port", "app", "8080").stdout.strip()
    assert published.startswith("127.0.0.1:"), published


def test_p6_image_has_no_env_file_and_history_has_no_key(settled: App) -> None:
    """P6: no file whose name starts with ``.env`` is in the image, and
    ``docker history --no-trunc`` holds no ``sk-ant-``."""
    image = docker("inspect", "--format", "{{.Config.Image}}", CONTAINER).stdout.strip()
    found = docker(
        "run", "--rm", "--network", "none", "--entrypoint", "sh", image,
        "-c", "find / -xdev -name '.env*' -print 2>/dev/null; true",
    ).stdout  # fmt: skip
    assert found.strip() == "", found
    history = docker("history", "--no-trunc", image).stdout
    assert history.strip()
    assert KEY_PREFIX not in history


def test_p7_container_processes_are_not_root_and_new_vault_files_belong_to_puid(
    settled: App,
) -> None:
    """P7: no container process runs as uid 0, and files the app created in the vault
    belong to ``PUID``."""
    result = docker(
        "exec", CONTAINER, "sh", "-c",
        "grep -h '^Uid:' /proc/[0-9]*/status 2>/dev/null; true",
    )  # fmt: skip
    uid_lines = [line.split()[1:] for line in result.stdout.splitlines() if line]
    assert uid_lines, result.stdout
    assert all("0" not in uids for uids in uid_lines), uid_lines
    for key in ("note1_path", "capture_path", "measurement_path"):
        stat = settled.vault.path(settled.memo.get(key, str)).stat()
        assert stat.st_uid == os.getuid(), (key, stat.st_uid)


@pytest.mark.parametrize("folder", READ_ONLY_TARGETS)
def test_p8_creating_a_file_in_read_only_mount_fails(settled: App, folder: str) -> None:
    """P8: making a file in ``/data/raw`` or ``/data/ppt_watch`` fails."""
    result = docker("exec", CONTAINER, "touch", f"{folder}/.e2e-p8", check=False)
    assert result.returncode != 0
    assert "Read-only file system" in result.stderr, result.stderr
