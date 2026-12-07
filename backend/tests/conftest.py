"""Shared pytest fixtures for the backend (docs 07 5.2, docs 04 chapter 4).

Autouse rules for every test:
- outbound connections other than loopback and AF_UNIX raise ``RuntimeError``
  (tests marked ``live`` are exempt);
- the clock is frozen with ``set_clock()`` (see ``frozen_clock``);
- ``TZ`` is Asia/Seoul and the Claude key variables are unset;
- child processes started with ``run_tool`` get a temporary HOME.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from backend.core import clock, proc

if TYPE_CHECKING:
    import httpx2 as httpx

    from backend.app_context import AppContext
    from backend.core.profile_registry import ProfileRegistry
    from backend.settings import Settings

LIVE_MARKER = "live"
LIVE_ENV = "LSB_LIVE_CLAUDE"
SECRET_ENV_NAMES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
TEST_TIMEZONE = "Asia/Seoul"
FROZEN_NOW = datetime(2026, 10, 6, 9, 0, 0, tzinfo=ZoneInfo(TEST_TIMEZONE))
LOCALHOST_NAMES = frozenset({"localhost"})

_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex


# --- network block --------------------------------------------------------------


def _host_of(address: object) -> str | None:
    if isinstance(address, tuple) and address and isinstance(address[0], str):
        return address[0]
    return None


def is_permitted_address(family: int, address: object) -> bool:
    """Loopback (IPv4, IPv6, IPv4-mapped) and AF_UNIX are the only permitted peers."""
    if family == getattr(socket, "AF_UNIX", object()):
        return True
    host = _host_of(address)
    if host is None:
        return False
    if host.lower() in LOCALHOST_NAMES:
        return True
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False  # a host name: refuse without a DNS lookup
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def is_network_block_exempt(node: pytest.Item) -> bool:
    return node.get_closest_marker(LIVE_MARKER) is not None


def _guarded(
    original: Callable[[socket.socket, object], object],
) -> Callable[[socket.socket, object], object]:
    def guarded(sock: socket.socket, address: object) -> object:
        if not is_permitted_address(sock.family, address):
            raise RuntimeError(
                f"network access is blocked in tests: {sock.family!r} {address!r}"
            )
        return original(sock, address)

    return guarded


@pytest.fixture(autouse=True)
def _block_network(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    if is_network_block_exempt(request.node):
        return
    monkeypatch.setattr(socket.socket, "connect", _guarded(_original_connect))
    monkeypatch.setattr(socket.socket, "connect_ex", _guarded(_original_connect_ex))


def pytest_runtest_setup(item: pytest.Item) -> None:
    if not is_network_block_exempt(item):
        return
    has_key = any(os.environ.get(name) for name in SECRET_ENV_NAMES)
    if os.environ.get(LIVE_ENV) != "1" or not has_key:
        pytest.skip(f"live test: needs {LIVE_ENV}=1 and an API key")


# --- environment ------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _test_environment(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TZ", TEST_TIMEZONE)
    if is_network_block_exempt(request.node):
        return
    for name in SECRET_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="session")
def _session_tool_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("tool_state")


@pytest.fixture(autouse=True)
def _tool_home(_session_tool_state: Path) -> None:
    proc.configure_tool_home(_session_tool_state)


# --- clock ------------------------------------------------------------------------


@dataclass
class FrozenClock:
    """A settable time source installed with ``set_clock()``."""

    now: datetime

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now = self.now + delta

    def set(self, value: datetime) -> None:
        self.now = value


@pytest.fixture(autouse=True)
def frozen_clock() -> Iterator[FrozenClock]:
    """Every test sees 2026-10-06 09:00 Asia/Seoul unless it moves the clock."""
    source = FrozenClock(FROZEN_NOW)
    clock.set_clock(source)
    yield source
    clock.set_clock(None)


# --- temporary folders ----------------------------------------------------------


@pytest.fixture
def vault_dir(tmp_path: Path) -> Path:
    """An empty vault folder (``VAULT_PATH``)."""
    path = tmp_path / "vault"
    path.mkdir()
    return path


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    """An empty state folder (``STATE_PATH``)."""
    path = tmp_path / "state"
    path.mkdir()
    return path


# --- the assembled application (docs 05) ----------------------------------------------

TEST_HOST = "localhost:8080"
TEST_ORIGIN = f"http://{TEST_HOST}"
BROWSER_HEADERS = {"host": TEST_HOST, "origin": TEST_ORIGIN, "x-lsb-request": "1"}
"""What the browser sends on a same-origin unsafe request (docs 05 2.2)."""
UNSAFE_REQUEST_HEADERS = ("origin", "x-lsb-request")
INDEX_READY_TIMEOUT_S = 60.0
BUILTIN_PROFILE_ID = "computational-sim"
"""The one built-in profile (docs 01 chapter 10)."""
CLONE_PROFILE_ID = "sim-clone"
"""Id of the user clone tests create when they need a second profile."""


def app_environ(
    vault: Path, state: Path, user_profiles: Path, **overrides: str
) -> dict[str, str]:
    """Environment for ``build_settings``: sample raw-data and PPT folders mounted.

    Every value is pinned (``computational-sim``, ``sample_raw_data/``,
    ``sample_ppt_watch/``, seeding from ``sample_vault/``), so the tests do not
    depend on the defaults of ``backend.settings``.
    """
    from backend.settings import REPO_ROOT

    environ = {
        "VAULT_PATH": str(vault),
        "STATE_PATH": str(state),
        "USER_PROFILES_PATH": str(user_profiles),
        "RAW_DATA_PATH": str(REPO_ROOT / "sample_raw_data"),
        "PPT_WATCH_PATH": str(REPO_ROOT / "sample_ppt_watch"),
        "WATCH_MODE": "poll",
        "SEED_SAMPLE_VAULT": "true",
        "ACTIVE_PROFILE": BUILTIN_PROFILE_ID,
        "TZ": TEST_TIMEZONE,
    }
    environ.update(overrides)
    return environ


def clone_builtin_profile(
    registry: ProfileRegistry,
    new_id: str = CLONE_PROFILE_ID,
    *,
    source_id: str = BUILTIN_PROFILE_ID,
) -> str:
    """Clone a built-in profile into the user root and confirm its plugin trust.

    The clone is a second installed profile that ``set_active`` accepts (01 11);
    returns ``new_id``.
    """
    registry.clone(source_id, new_id)
    registry.confirm_trust(new_id, registry.trust_status(new_id).files)
    return new_id


@pytest.fixture
def user_profiles_dir(tmp_path: Path) -> Path:
    """An empty user profile folder (``USER_PROFILES_PATH``)."""
    path = tmp_path / "user_profiles"
    path.mkdir()
    return path


@pytest.fixture
def app_settings(vault_dir: Path, state_dir: Path, user_profiles_dir: Path) -> Settings:
    """Settings for a temporary vault and state folder.

    The vault folder is empty, so start-up seeds it from ``sample_vault/`` (docs 02
    8.3) under ``computational-sim``. ``sample_raw_data/`` and ``sample_ppt_watch/``
    are mounted as the raw-data and PPT roots; the watcher polls.
    """
    from backend.settings import build_settings

    return build_settings(app_environ(vault_dir, state_dir, user_profiles_dir))


@pytest.fixture
def app_ctx(app_settings: Settings) -> Iterator[AppContext]:
    """A built ``AppContext`` with the index ready; closed after the test.

    Do not combine with ``api_client`` (both take the state folder's instance lock);
    use ``api_client.ctx`` there.
    """
    from backend.app_context import build_context

    ctx = build_context(app_settings)
    try:
        ctx.start_index()
        assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S), "index did not get ready"
        yield ctx
    finally:
        ctx.close()


class ApiTestClient(TestClient):
    """An in-process client that sends the headers a same-origin browser sends.

    ``ctx`` is the application's ``AppContext``. ``without_browser_headers`` sends a
    request without ``Origin`` and ``X-LSB-Request`` (the Host stays allowed).
    """

    @property
    def ctx(self) -> AppContext:
        app = self.app
        assert isinstance(app, FastAPI)
        return app.state.ctx

    def without_browser_headers(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        **kwargs: object,
    ) -> httpx.Response:
        """Send without ``Origin`` and ``X-LSB-Request``; ``headers`` are added."""
        request = self.build_request(method, url, **kwargs)  # type: ignore[arg-type]
        for name in UNSAFE_REQUEST_HEADERS:
            if name in request.headers:
                del request.headers[name]
        request.headers.update(headers or {})
        return self.send(request)


def api_routes(app: FastAPI) -> list[tuple[str, frozenset[str]]]:
    """``(path, methods)`` of every concrete ``/api/`` route, included routers too.

    FastAPI keeps included routers as one entry in ``app.routes``;
    ``iter_route_contexts`` expands them. Paths with parameters are left out.
    """
    found: list[tuple[str, frozenset[str]]] = []
    for context in iter_route_contexts(app.routes):
        path = context.path or ""
        if path.startswith("/api/") and "{" not in path:
            found.append((path, frozenset(context.methods or ())))
    return found


def open_api_client(app: FastAPI) -> ApiTestClient:
    return ApiTestClient(app, base_url=TEST_ORIGIN, headers=dict(BROWSER_HEADERS))


@pytest.fixture
def api_client(app_settings: Settings) -> Iterator[ApiTestClient]:
    """``create_app(app_settings)`` with its lifespan running and the index ready."""
    from backend.main import create_app

    with open_api_client(create_app(app_settings)) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client
