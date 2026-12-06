"""Tests for the autouse socket block in conftest.py (docs 04 chapter 4)."""

import os
import socket
import threading
from collections.abc import Iterator

import pytest

from backend.tests.conftest import is_network_block_exempt, is_permitted_address

DOCUMENTATION_ADDRESS = ("192.0.2.1", 9)  # TEST-NET-1, never routed
SERVER_ACCEPT_TIMEOUT_S = 5.0


@pytest.fixture
def loopback_server() -> Iterator[tuple[str, int]]:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(SERVER_ACCEPT_TIMEOUT_S)

    def accept_once() -> None:
        try:
            connection, _ = server.accept()
            connection.close()
        except OSError:
            pass

    thread = threading.Thread(target=accept_once, daemon=True)
    thread.start()
    yield server.getsockname()
    server.close()
    thread.join(SERVER_ACCEPT_TIMEOUT_S)


def test_connect_to_public_address_raises_runtime_error() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(RuntimeError, match="network"):
            sock.connect(DOCUMENTATION_ADDRESS)


def test_connect_ex_to_public_address_raises_runtime_error() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(RuntimeError, match="network"):
            sock.connect_ex(DOCUMENTATION_ADDRESS)


def test_connect_to_hostname_raises_without_dns_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_lookup(*args: object, **kwargs: object) -> None:
        raise AssertionError("DNS lookup attempted")

    monkeypatch.setattr(socket, "getaddrinfo", fail_lookup)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(RuntimeError):
            sock.connect(("api.anthropic.com", 443))


def test_create_connection_to_public_host_raises_runtime_error() -> None:
    with pytest.raises(RuntimeError):
        socket.create_connection(DOCUMENTATION_ADDRESS, timeout=1)


def test_connect_to_loopback_is_allowed(loopback_server: tuple[str, int]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.connect(loopback_server)


def test_connect_ex_to_loopback_is_allowed(loopback_server: tuple[str, int]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        assert sock.connect_ex(loopback_server) == 0


def test_connect_to_unix_socket_is_not_blocked() -> None:
    missing_socket = f"/tmp/lsb-missing-{os.getpid()}.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        with pytest.raises(FileNotFoundError):
            sock.connect(missing_socket)


@pytest.mark.parametrize(
    ("family", "address", "expected"),
    [
        (socket.AF_INET, ("127.0.0.1", 80), True),
        (socket.AF_INET, ("127.8.9.10", 80), True),
        (socket.AF_INET, ("localhost", 80), True),
        (socket.AF_INET6, ("::1", 80, 0, 0), True),
        (socket.AF_INET6, ("::1%lo0", 80, 0, 0), True),
        (socket.AF_INET6, ("::ffff:127.0.0.1", 80, 0, 0), True),
        (socket.AF_UNIX, "/tmp/x.sock", True),
        (socket.AF_INET, ("10.0.0.1", 80), False),
        (socket.AF_INET, ("192.168.0.10", 80), False),
        (socket.AF_INET, ("0.0.0.0", 80), False),
        (socket.AF_INET, ("example.com", 80), False),
        (socket.AF_INET6, ("2001:db8::1", 80, 0, 0), False),
        (socket.AF_INET6, ("::ffff:8.8.8.8", 80, 0, 0), False),
    ],
)
def test_is_permitted_address_allows_only_loopback_and_unix(
    family: int, address: object, expected: bool
) -> None:
    assert is_permitted_address(family, address) is expected


def test_network_block_applies_to_unmarked_tests(
    request: pytest.FixtureRequest,
) -> None:
    assert is_network_block_exempt(request.node) is False


def test_live_marker_exempts_test_from_network_block(
    request: pytest.FixtureRequest,
) -> None:
    request.node.add_marker(pytest.mark.live)

    assert is_network_block_exempt(request.node) is True


def test_api_key_variables_are_cleared_for_tests() -> None:
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert "ANTHROPIC_AUTH_TOKEN" not in os.environ
