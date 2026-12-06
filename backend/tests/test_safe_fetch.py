"""The fetch guard of the web clipper (docs 03 7.2).

Every test fetches only from ``StubServer``, an HTTP server on 127.0.0.1 (the
conftest socket guard allows loopback only). ``SafeFetcher(allow_private=True)``
exempts loopback, so the stub can be reached while every other blocked range is
still refused; host names are resolved by injected resolvers, never by DNS.
"""

from __future__ import annotations

import gzip
import ipaddress
import socket
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.core.safe_fetch import (
    BLOCKED_NETWORKS,
    MAX_BODY_BYTES,
    REQUEST_HEADERS,
    ClipError,
    FetchedPage,
    SafeFetcher,
    check_url,
    is_blocked_address,
)

HTML_TYPE = "text/html; charset=utf-8"
PAGE_HTML = (
    b"<!doctype html><html><head><title>Stub</title></head><body>hi</body></html>"
)
STREAM_CHUNK = b"<p>" + b"x" * 4093 + b"</p>"
SMALL_LIMIT = 64 * 1024
SHORT_TIMEOUT_S = 0.5
DRIP_INTERVAL_S = 0.05
SLOW_HEADERS_S = 2.0
SERVER_POLL_S = 0.02
STUB_HOST = "stub.test"
PUBLIC_ADDRESS = "93.184.216.34"

DESIGN_BLOCKED_RANGES = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.0.2.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    "224.0.0.0/4",
    "240.0.0.0/4",
    "::/128",
    "::1/128",
    "64:ff9b::/96",
    "2001:db8::/32",
    "fc00::/7",
    "fe80::/10",
    "ff00::/8",
)


# --- the loopback stub server ---------------------------------------------------------


@dataclass(frozen=True)
class Route:
    """One canned response; ``stream`` yields the body in pieces instead of ``body``.

    ``raw`` replaces the whole response (status line and headers included).
    """

    status: int = 200
    headers: tuple[tuple[str, str], ...] = (("Content-Type", HTML_TYPE),)
    body: bytes = PAGE_HTML
    stream: Callable[[], Iterator[bytes]] | None = None
    raw: Callable[[], Iterator[bytes]] | None = None
    delay_s: float = 0.0
    chunk_delay_s: float = 0.0


@dataclass(frozen=True)
class RecordedRequest:
    path: str
    headers: tuple[tuple[str, str], ...]

    def header(self, name: str) -> str | None:
        wanted = name.lower()
        return next((v for k, v in self.headers if k.lower() == wanted), None)


@dataclass
class _ServerState:
    routes: dict[str, Route] = field(default_factory=dict)
    requests: list[RecordedRequest] = field(default_factory=list)
    stopping: threading.Event = field(default_factory=threading.Event)


class _StubHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    state: _ServerState


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server: _StubHTTPServer

    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        state = self.server.state
        state.requests.append(RecordedRequest(self.path, tuple(self.headers.items())))
        route = state.routes.get(self.path.split("?", 1)[0])
        if route is None:
            route = Route(status=404, body=b"<html>missing</html>")
        try:
            self._answer(route, state.stopping)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _answer(self, route: Route, stopping: threading.Event) -> None:
        if route.delay_s:
            stopping.wait(route.delay_s)
        if route.raw is not None:
            self._write_chunks(route.raw(), route.chunk_delay_s, stopping)
            return
        self.send_response(route.status)
        for name, value in route.headers:
            self.send_header(name, value)
        if route.stream is None:
            self.send_header("Content-Length", str(len(route.body)))
        self.end_headers()
        if route.stream is None:
            self.wfile.write(route.body)
            return
        self._write_chunks(route.stream(), route.chunk_delay_s, stopping)

    def _write_chunks(
        self, chunks: Iterator[bytes], delay_s: float, stopping: threading.Event
    ) -> None:
        for chunk in chunks:
            if stopping.is_set():
                return
            self.wfile.write(chunk)
            self.wfile.flush()
            if delay_s:
                time.sleep(delay_s)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


class StubServer:
    """A threaded HTTP server on 127.0.0.1 with canned routes."""

    def __init__(self) -> None:
        self._state = _ServerState()
        self._server = _StubHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.state = self._state
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": SERVER_POLL_S},
            daemon=True,
        )

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def requests(self) -> list[RecordedRequest]:
        return list(self._state.requests)

    def url(self, path: str, *, host: str = "127.0.0.1") -> str:
        return f"http://{host}:{self.port}{path}"

    def add(self, path: str, route: Route | None = None) -> str:
        self._state.routes[path] = route or Route()
        return self.url(path)

    def start(self) -> StubServer:
        self._thread.start()
        return self

    def close(self) -> None:
        self._state.stopping.set()
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def stub() -> Iterator[StubServer]:
    server = StubServer().start()
    try:
        yield server
    finally:
        server.close()


# --- helpers ------------------------------------------------------------------------


def _no_lookup(host: str, port: int) -> Sequence[str]:
    raise AssertionError(f"no lookup expected for {host!r}")


def _resolver(table: dict[str, Sequence[str]]) -> Callable[[str, int], Sequence[str]]:
    def resolve(host: str, port: int) -> Sequence[str]:
        return table[host]

    return resolve


def _fetch_error(fetcher: SafeFetcher, url: str) -> ClipError:
    with pytest.raises(ClipError) as caught:
        fetcher.fetch_html(url)
    return caught.value


def _loopback_fetcher(**kwargs: object) -> SafeFetcher:
    return SafeFetcher(allow_private=True, **kwargs)  # type: ignore[arg-type]


def _endless(chunk: bytes) -> Callable[[], Iterator[bytes]]:
    def generate() -> Iterator[bytes]:
        while True:
            yield chunk

    return generate


# --- blocked ranges -----------------------------------------------------------------


def test_blocked_networks_match_design_list() -> None:
    assert tuple(str(network) for network in BLOCKED_NETWORKS) == (
        DESIGN_BLOCKED_RANGES
    )


@pytest.mark.parametrize(
    "address",
    [
        "0.1.2.3",
        "10.1.2.3",
        "100.64.0.1",
        "100.127.255.254",
        "127.0.0.1",
        "127.255.255.254",
        "169.254.169.254",
        "172.16.5.4",
        "172.31.255.255",
        "192.0.0.8",
        "192.0.2.1",
        "192.168.1.1",
        "198.18.0.1",
        "198.19.255.254",
        "198.51.100.7",
        "203.0.113.9",
        "224.0.0.1",
        "239.255.255.250",
        "240.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "64:ff9b::a00:1",
        "2001:db8::1",
        "fc00::1",
        "fd12:3456::1",
        "fe80::1",
        "febf::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:192.168.0.1",
        "::ffff:100.64.0.1",
    ],
)
def test_is_blocked_address_listed_range_returns_true(address: str) -> None:
    assert is_blocked_address(ipaddress.ip_address(address))


@pytest.mark.parametrize(
    "address",
    [
        "8.8.8.8",
        "1.1.1.1",
        PUBLIC_ADDRESS,
        "172.32.0.1",
        "100.128.0.1",
        "2606:4700:4700::1111",
        "2001:4860:4860::8888",
        "::ffff:8.8.8.8",
    ],
)
def test_is_blocked_address_public_address_returns_false(address: str) -> None:
    assert not is_blocked_address(ipaddress.ip_address(address))


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://2130706433/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0x7f.1/",
        "http://10.0.0.1:8080/",
        "https://[fe80::1]/",
        "http://[::ffff:a9fe:a9fe]/",
    ],
)
def test_fetch_loopback_and_private_literals_blocked(url: str) -> None:
    error = _fetch_error(SafeFetcher(resolver=_no_lookup), url)
    assert error.code == "blocked_address"


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.1/",
        "http://169.254.169.254/",
        "http://[fe80::1]/",
        "http://[::ffff:192.168.0.1]/",
        "http://192.168.1.1/",
    ],
)
def test_fetch_private_literal_with_allow_private_still_blocked(url: str) -> None:
    error = _fetch_error(_loopback_fetcher(resolver=_no_lookup), url)
    assert error.code == "blocked_address"


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "LOCALHOST.",
        "app.localhost",
        "printer.local",
        "host.docker.internal",
        "metadata.google.internal",
    ],
)
def test_fetch_blocked_host_name_rejected_before_lookup(host: str) -> None:
    error = _fetch_error(SafeFetcher(resolver=_no_lookup), f"http://{host}/page")
    assert error.code == "blocked_address"


@pytest.mark.parametrize(
    "addresses",
    [
        [PUBLIC_ADDRESS, "10.0.0.7"],
        ["fe80::1%en0"],
        ["::ffff:192.168.0.1"],
        ["2001:db8::5", "2606:4700:4700::1111"],
    ],
)
def test_fetch_host_resolving_to_any_blocked_address_rejected(
    addresses: list[str],
) -> None:
    fetcher = SafeFetcher(resolver=_resolver({"mixed.test": addresses}))
    assert _fetch_error(fetcher, "http://mixed.test/").code == "blocked_address"


def test_fetch_unresolvable_host_returns_fetch_failed() -> None:
    def failing(host: str, port: int) -> Sequence[str]:
        raise socket.gaierror(socket.EAI_NONAME, "not known")

    error = _fetch_error(SafeFetcher(resolver=failing), "http://nowhere.test/")
    assert error.code == "fetch_failed"


# --- URL checks -----------------------------------------------------------------------


def test_fetch_file_scheme_rejected() -> None:
    error = _fetch_error(SafeFetcher(resolver=_no_lookup), "file:///etc/passwd")
    assert error.code == "bad_input"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://example.org/file",
        "javascript:alert(1)",
        "data:text/html,hello",
        "gopher://example.org/",
        "http://user:pw@example.org/",
        "http://user@example.org/",
        "http:///no-host",
        "http://example.org/a b",
        "http://exa\tmple.org/",
        "http://example.org/\x00",
        "http://example.org:99999/",
        "http://example.org/" + "a" * 2048,
    ],
)
def test_fetch_malformed_url_returns_bad_input(url: str) -> None:
    error = _fetch_error(SafeFetcher(resolver=_no_lookup), url)
    assert error.code == "bad_input"


@pytest.mark.parametrize(
    "url",
    [
        "http://[::1",
        "http://[evil/",
        "http://[::1]:80x/",
        "http://[not-an-address]/",
        "http://exa＃mple.org/",
        "http://example.org/\ud800",
        "http://example.org/?q=\udfff",
        "http://exa..mple.org/",
        "http://" + "a" * 64 + ".example.org/",
        "http://bücher..example/",
    ],
)
def test_check_url_malformed_ipv6_is_bad_input(url: str) -> None:
    with pytest.raises(ClipError) as caught:
        check_url(url)
    assert caught.value.code == "bad_input"


@pytest.mark.parametrize(
    "url", ["http://[::1", "http://[evil/", "http://exa..mple.org/"]
)
def test_fetch_malformed_url_never_raises_value_error(url: str) -> None:
    error = _fetch_error(SafeFetcher(resolver=_no_lookup), url)
    assert error.code == "bad_input"


def test_fetch_resolver_unicode_error_returns_fetch_failed() -> None:
    def failing(host: str, port: int) -> Sequence[str]:
        raise UnicodeError("encoding with 'idna' codec failed")

    error = _fetch_error(SafeFetcher(resolver=failing), "http://odd.test/")
    assert error.code == "fetch_failed"


# --- connecting -----------------------------------------------------------------------


def test_fetch_connects_to_validated_address_only(
    stub: StubServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first lookup is checked and used; a second answer would be public."""
    stub.add("/page")
    lookups: list[str] = []

    def rebinding(host: str, port: int) -> Sequence[str]:
        lookups.append(host)
        return ["127.0.0.1"] if len(lookups) == 1 else [PUBLIC_ADDRESS]

    def system_lookup(*args: object, **kwargs: object) -> object:
        raise AssertionError("the fetcher must not resolve the host again")

    monkeypatch.setattr(socket, "getaddrinfo", system_lookup)
    fetcher = _loopback_fetcher(resolver=rebinding)

    page = fetcher.fetch_html(stub.url("/page", host=STUB_HOST))

    assert page.body == PAGE_HTML
    assert lookups == [STUB_HOST]
    assert stub.requests[-1].header("Host") == f"{STUB_HOST}:{stub.port}"


def test_fetch_sends_only_documented_headers(
    stub: StubServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://10.9.9.9:3128")
    monkeypatch.setenv("http_proxy", "http://10.9.9.9:3128")
    url = stub.add("/page")

    _loopback_fetcher().fetch_html(url)

    sent = {name.lower(): value for name, value in stub.requests[-1].headers}
    expected = {name.lower(): value for name, value in REQUEST_HEADERS}
    assert sent == {**expected, "host": f"127.0.0.1:{stub.port}"}
    assert expected == {
        "user-agent": "Mozilla/5.0 (compatible; LabSecondBrain/1.0)",
        "accept": "text/html,application/xhtml+xml",
        "accept-language": "ko,en;q=0.8",
        "accept-encoding": "gzip",
    }


def test_fetch_html_page_returns_body_and_content_type(stub: StubServer) -> None:
    body = "<html><head><title>한글</title></head><body>본문</body></html>".encode(
        "euc-kr"
    )
    url = stub.add(
        "/korean",
        Route(headers=(("Content-Type", "text/html; charset=EUC-KR"),), body=body),
    )

    page = _loopback_fetcher().fetch_html(url)

    assert page == FetchedPage(
        final_url=url,
        content_type="text/html; charset=euc-kr",
        body=body,
        redirects=(),
    )


def test_fetch_xhtml_content_type_accepted(stub: StubServer) -> None:
    url = stub.add("/x", Route(headers=(("Content-Type", "application/xhtml+xml"),)))
    assert _loopback_fetcher().fetch_html(url).content_type == "application/xhtml+xml"


def test_fetch_refused_connection_returns_fetch_failed() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    error = _fetch_error(_loopback_fetcher(), f"http://127.0.0.1:{port}/")
    assert error.code == "fetch_failed"


def test_fetch_tls_against_plain_server_returns_fetch_failed(stub: StubServer) -> None:
    stub.add("/page")
    url = f"https://127.0.0.1:{stub.port}/page"
    assert _fetch_error(_loopback_fetcher(), url).code == "fetch_failed"


# --- redirects ------------------------------------------------------------------------


def test_fetch_follows_relative_redirect_and_reports_hops(stub: StubServer) -> None:
    start = stub.add("/start", Route(status=302, headers=(("Location", "/final"),)))
    final = stub.add("/final")

    page = _loopback_fetcher().fetch_html(start)

    assert page.final_url == final
    assert page.redirects == (start,)
    assert [r.path for r in stub.requests] == ["/start", "/final"]


@pytest.mark.parametrize(
    "location",
    [
        "http://10.0.0.5/x",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:192.168.0.1]/",
        "http://[fe80::1]/",
        "http://localhost/admin",
        "http://internal.test/",
    ],
)
def test_fetch_redirect_to_private_address_blocked(
    stub: StubServer, location: str
) -> None:
    start = stub.add("/start", Route(status=301, headers=(("Location", location),)))
    fetcher = _loopback_fetcher(resolver=_resolver({"internal.test": ["192.168.1.20"]}))

    assert _fetch_error(fetcher, start).code == "blocked_address"
    assert [r.path for r in stub.requests] == ["/start"]


def test_fetch_redirect_to_file_scheme_rejected(stub: StubServer) -> None:
    start = stub.add(
        "/start", Route(status=302, headers=(("Location", "file:///etc/passwd"),))
    )
    assert _fetch_error(_loopback_fetcher(), start).code == "bad_input"


def test_fetch_too_many_redirects_returns_fetch_failed(stub: StubServer) -> None:
    loop = stub.add("/loop", Route(status=307, headers=(("Location", "/loop"),)))
    assert _fetch_error(_loopback_fetcher(), loop).code == "fetch_failed"
    assert len(stub.requests) == 6  # the first request and five redirects


@pytest.mark.parametrize(
    "location",
    [
        "http://[evil/",
        "//[evil/",
        "http://[::1",
        "http://example.org:99999/",
        "http://exa..mple.org/",
        "http://" + "a" * 64 + ".example.org/",
    ],
)
def test_fetch_malformed_redirect_location_is_fetch_failed(
    stub: StubServer, location: str
) -> None:
    start = stub.add("/start", Route(status=302, headers=(("Location", location),)))

    error = _fetch_error(_loopback_fetcher(resolver=_no_lookup), start)

    assert error.code == "fetch_failed"
    assert [r.path for r in stub.requests] == ["/start"]


# --- response checks ------------------------------------------------------------------


def test_fetch_pdf_returns_not_html(stub: StubServer) -> None:
    url = stub.add(
        "/paper.pdf",
        Route(headers=(("Content-Type", "application/pdf"),), body=b"%PDF-1.7"),
    )
    error = _fetch_error(_loopback_fetcher(), url)
    assert (error.code, error.detail) == ("not_html", "pdf")


@pytest.mark.parametrize(
    "headers",
    [
        (("Content-Type", "application/json"),),
        (("Content-Type", "text/plain; charset=utf-8"),),
        (("Content-Type", "image/png"),),
        (),
    ],
)
def test_fetch_wrong_content_type_returns_not_html(
    stub: StubServer, headers: tuple[tuple[str, str], ...]
) -> None:
    url = stub.add("/data", Route(headers=headers))
    error = _fetch_error(_loopback_fetcher(), url)
    assert (error.code, error.detail) == ("not_html", None)


@pytest.mark.parametrize("status", [404, 500, 403])
def test_fetch_error_status_returns_http_error(stub: StubServer, status: int) -> None:
    url = stub.add("/fail", Route(status=status))
    error = _fetch_error(_loopback_fetcher(), url)
    assert (error.code, error.status) == ("http_error", status)


# --- limits ---------------------------------------------------------------------------


def test_fetch_oversize_body_stopped_while_streaming(stub: StubServer) -> None:
    """An endless body ends in ``too_large``, long before the time limit."""
    url = stub.add("/endless", Route(stream=_endless(STREAM_CHUNK)))
    fetcher = _loopback_fetcher(max_bytes=SMALL_LIMIT, timeout_s=10.0)

    started = time.monotonic()
    error = _fetch_error(fetcher, url)

    assert error.code == "too_large"
    assert time.monotonic() - started < 5.0


def test_fetch_default_limit_is_five_mib(stub: StubServer) -> None:
    url = stub.add("/endless", Route(stream=_endless(STREAM_CHUNK)))
    assert MAX_BODY_BYTES == 5 * 1024 * 1024
    assert _fetch_error(_loopback_fetcher(), url).code == "too_large"


def test_fetch_declared_oversize_length_returns_too_large(stub: StubServer) -> None:
    url = stub.add("/big", Route(body=b"<p>" + b"y" * (SMALL_LIMIT * 2)))
    error = _fetch_error(_loopback_fetcher(max_bytes=SMALL_LIMIT), url)
    assert error.code == "too_large"


def test_fetch_gzip_body_is_decompressed(stub: StubServer) -> None:
    headers = (("Content-Type", HTML_TYPE), ("Content-Encoding", "gzip"))
    url = stub.add("/gz", Route(headers=headers, body=gzip.compress(PAGE_HTML)))
    assert _loopback_fetcher().fetch_html(url).body == PAGE_HTML


def test_fetch_gzip_bomb_stopped_at_decompressed_limit(stub: StubServer) -> None:
    bomb = gzip.compress(b"<p>" + b"z" * (SMALL_LIMIT * 64))
    assert len(bomb) < SMALL_LIMIT
    headers = (("Content-Type", HTML_TYPE), ("Content-Encoding", "gzip"))
    url = stub.add("/bomb", Route(headers=headers, body=bomb))
    error = _fetch_error(_loopback_fetcher(max_bytes=SMALL_LIMIT), url)
    assert error.code == "too_large"


def test_fetch_unknown_content_encoding_returns_fetch_failed(stub: StubServer) -> None:
    headers = (("Content-Type", HTML_TYPE), ("Content-Encoding", "br"))
    url = stub.add("/br", Route(headers=headers))
    assert _fetch_error(_loopback_fetcher(), url).code == "fetch_failed"


def test_fetch_slow_body_returns_timeout(stub: StubServer) -> None:
    """A body that keeps dripping is cut at the total time limit."""
    url = stub.add(
        "/drip", Route(stream=_endless(b"<p>.</p>"), chunk_delay_s=DRIP_INTERVAL_S)
    )
    fetcher = _loopback_fetcher(timeout_s=SHORT_TIMEOUT_S)

    started = time.monotonic()
    error = _fetch_error(fetcher, url)

    assert error.code == "timeout"
    assert time.monotonic() - started < SHORT_TIMEOUT_S + 1.0


def test_fetch_slow_headers_returns_timeout(stub: StubServer) -> None:
    url = stub.add("/late", Route(delay_s=SLOW_HEADERS_S))
    error = _fetch_error(_loopback_fetcher(timeout_s=SHORT_TIMEOUT_S), url)
    assert error.code == "timeout"


def _dripping_headers() -> Iterator[bytes]:
    yield b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
    number = 0
    while True:
        number += 1
        yield f"X-Slow-{number}: 1\r\n".encode("ascii")


def test_fetch_dripping_headers_cut_at_total_time_limit(stub: StubServer) -> None:
    """Each header line arrives quickly, but all of them together take too long."""
    url = stub.add("/drip-headers", Route(raw=_dripping_headers, chunk_delay_s=0.02))
    fetcher = _loopback_fetcher(timeout_s=SHORT_TIMEOUT_S)

    started = time.monotonic()
    error = _fetch_error(fetcher, url)

    assert error.code == "timeout"
    assert time.monotonic() - started < SHORT_TIMEOUT_S + 1.0
