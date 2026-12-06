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
from zoneinfo import ZoneInfo

import pytest

from backend.core import clock, proc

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
