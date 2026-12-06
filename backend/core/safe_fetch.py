"""Guarded fetching of one web page for the clipper (docs 03 7.2, D-15).

Python fetches the page; the Node bridge only parses it. Every hop runs the same
steps:

1. the URL is checked (length, characters, ``http``/``https``, a host, no user
   information);
2. ``localhost``, ``*.localhost``, ``*.local`` and ``*.internal`` are refused
   before any lookup;
3. the host is resolved once and every address must lie outside
   ``BLOCKED_NETWORKS`` (IPv4-mapped IPv6 is checked as IPv4);
4. a socket is opened to the first checked address itself, so no second lookup
   can rebind the name; TLS SNI, the certificate check and ``Host`` use the
   original host name;
5. redirects are not followed automatically: ``Location`` is resolved against the
   current URL and the steps start again, five times at most;
6. only 2xx HTML is read, within one total time limit and a decompressed size
   limit that are enforced while the body streams in.

The standard library does the HTTP (``socket``, ``ssl``, ``http.client``): the
connection must go to the validated address, which client libraries that resolve
host names themselves do not allow. Proxy variables are never read.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, TypeAlias
from urllib.parse import quote, urljoin, urlsplit

IPAddress: TypeAlias = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork: TypeAlias = ipaddress.IPv4Network | ipaddress.IPv6Network
Resolver: TypeAlias = Callable[[str, int], Sequence[str]]

MAX_URL_CHARS: Final = 2048
MAX_BODY_BYTES: Final = 5 * 1024 * 1024
TOTAL_TIMEOUT_S: Final = 20.0
MAX_REDIRECTS: Final = 5
READ_CHUNK_BYTES: Final = 64 * 1024
ALLOWED_SCHEMES: Final = frozenset({"http", "https"})
DEFAULT_PORTS: Final = {"http": 80, "https": 443}
REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
SUCCESS_STATUS_CLASS: Final = 2
HTML_MEDIA_TYPES: Final = frozenset({"text/html", "application/xhtml+xml"})
PDF_MEDIA_TYPE: Final = "application/pdf"
PDF_DETAIL: Final = "pdf"
GZIP_ENCODINGS: Final = frozenset({"gzip", "x-gzip"})
IDENTITY_ENCODINGS: Final = frozenset({"", "identity"})
GZIP_WBITS: Final = 16 + zlib.MAX_WBITS
BLOCKED_HOST_NAMES: Final = frozenset({"localhost"})
BLOCKED_HOST_SUFFIXES: Final = (".localhost", ".local", ".internal")
CHARSET_PATTERN: Final = re.compile(r"[A-Za-z0-9._:-]{1,40}")
PATH_SAFE_CHARS: Final = "/%:@!$&'()*+,;=-._~"
QUERY_SAFE_CHARS: Final = PATH_SAFE_CHARS + "?"

REQUEST_HEADERS: Final[tuple[tuple[str, str], ...]] = (
    ("User-Agent", "Mozilla/5.0 (compatible; LabSecondBrain/1.0)"),
    ("Accept", "text/html,application/xhtml+xml"),
    ("Accept-Language", "ko,en;q=0.8"),
    ("Accept-Encoding", "gzip"),
)
"""The only headers sent: no cookies, authentication or ``Referer`` (7.2)."""

BLOCKED_NETWORKS: Final[tuple[IPNetwork, ...]] = tuple(
    ipaddress.ip_network(text)
    for text in (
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
)
"""Refused ranges (7.2). ``is_global`` is not used: it calls multicast and NAT64
addresses public."""

LOOPBACK_NETWORKS: Final[tuple[IPNetwork, ...]] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)
"""What ``allow_private=True`` (tests only) exempts: the loopback stub server."""


# --- errors and results ---------------------------------------------------------------


class ClipError(Exception):
    """A clip that cannot be made; ``code`` is a docs 03 7.3 code (05 3.5 status).

    ``status`` is the remote HTTP status of ``http_error``; ``detail`` is
    ``"pdf"`` for a PDF answered with ``not_html``.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int | None = None,
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class FetchedPage:
    """The HTML of the last hop; ``redirects`` lists the URLs that redirected."""

    final_url: str
    content_type: str
    body: bytes
    redirects: tuple[str, ...]


@dataclass(frozen=True)
class _Target:
    """One checked URL: where to connect and what to send."""

    url: str
    scheme: str
    host: str
    port: int
    request_path: str

    @property
    def host_header(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        if self.port == DEFAULT_PORTS[self.scheme]:
            return host
        return f"{host}:{self.port}"


# --- addresses ------------------------------------------------------------------------


def _unmapped(address: IPAddress) -> IPAddress:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _in_any(address: IPAddress, networks: Sequence[IPNetwork]) -> bool:
    return any(
        address.version == network.version and address in network
        for network in networks
    )


def is_blocked_address(address: IPAddress) -> bool:
    """True when ``address`` (IPv4-mapped IPv6 as IPv4) is in ``BLOCKED_NETWORKS``."""
    return _in_any(_unmapped(address), BLOCKED_NETWORKS)


def _is_loopback(address: IPAddress) -> bool:
    return _in_any(_unmapped(address), LOOPBACK_NETWORKS)


def _parse_address(text: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return None


def _literal_address(host: str) -> IPAddress | None:
    """An IP literal host, legacy IPv4 forms (``2130706433``, ``0x7f.1``) included."""
    address = _parse_address(host)
    if address is not None or ":" in host:
        return address
    try:
        return ipaddress.IPv4Address(socket.inet_aton(host))
    except (OSError, ValueError):
        return None


def system_resolver(host: str, port: int) -> Sequence[str]:
    """``getaddrinfo()`` addresses in their order, without duplicates."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


# --- URL checks -----------------------------------------------------------------------


def _bad_input(message: str) -> ClipError:
    return ClipError("bad_input", message)


def _has_forbidden_char(url: str) -> bool:
    return any(char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F for char in url)


def _ascii_host(hostname: str) -> str:
    """The host in IDNA form; ``UnicodeError`` for an empty or over-long label.

    ASCII names are encoded too, so the label checks that ``getaddrinfo()`` would
    otherwise fail with run here, before any lookup.
    """
    host = hostname.rstrip(".").lower()
    if not host:
        raise _bad_input("the URL has no host")
    return host.encode("idna").decode("ascii")


def _request_path(path: str, query: str) -> str:
    quoted = quote(path or "/", safe=PATH_SAFE_CHARS)
    if not query:
        return quoted
    return f"{quoted}?{quote(query, safe=QUERY_SAFE_CHARS)}"


def _check_url_text(url: str) -> None:
    if not url or len(url) > MAX_URL_CHARS:
        raise _bad_input(f"the URL must have 1 to {MAX_URL_CHARS} characters")
    if _has_forbidden_char(url):
        raise _bad_input("the URL contains whitespace or control characters")


def _parse_target(url: str) -> _Target:
    """Split and check one URL whose text passed ``_check_url_text``.

    A URL that cannot be parsed raises ``ValueError`` (``UnicodeError`` included):
    a bracketed host that is no IP address, a bad port, a netloc that changes under
    NFKC, an empty or over-long host label, a lone surrogate. A parsed URL that is
    not allowed raises ``ClipError`` ``bad_input``.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise _bad_input("only http and https URLs can be clipped")
    if "@" in parts.netloc:
        raise _bad_input("the URL must not carry user information")
    port = parts.port or DEFAULT_PORTS[scheme]
    host = _ascii_host(parts.hostname or "")
    return _Target(url, scheme, host, port, _request_path(parts.path, parts.query))


def check_url(url: str) -> _Target:
    """Step one of 7.2: a ``bad_input`` ``ClipError`` unless the URL is acceptable."""
    _check_url_text(url)
    try:
        return _parse_target(url)
    except ValueError as error:
        raise _bad_input("the URL is not valid") from error


def _redirect_target(current: str, location: str) -> _Target:
    """The checked URL a ``Location`` points to, resolved against ``current``.

    A ``Location`` that cannot be parsed is the page's fault, not the person's:
    ``fetch_failed``. A parsed one runs step one again (``bad_input`` for a
    scheme other than ``http``/``https``).
    """
    try:
        url = urljoin(current, location)
        _check_url_text(url)
        return _parse_target(url)
    except ValueError as error:
        raise ClipError("fetch_failed", "the page redirects to an invalid URL") from (
            error
        )


def _check_host_name(host: str) -> None:
    if host in BLOCKED_HOST_NAMES or host.endswith(BLOCKED_HOST_SUFFIXES):
        raise ClipError("blocked_address", "the host name is not allowed")


# --- body collection ------------------------------------------------------------------


class _BodyCollector:
    """Raw and decompressed bytes, both capped at ``max_bytes`` while reading."""

    def __init__(self, max_bytes: int, encoding: str) -> None:
        self._max_bytes = max_bytes
        self._raw_size = 0
        self._parts: list[bytes] = []
        self._size = 0
        gzip_body = encoding in GZIP_ENCODINGS
        self._decompressor = zlib.decompressobj(GZIP_WBITS) if gzip_body else None

    def _append(self, data: bytes) -> None:
        self._size += len(data)
        if self._size > self._max_bytes:
            raise ClipError("too_large", "the page is larger than the size limit")
        self._parts.append(data)

    def _room(self) -> int:
        return self._max_bytes - self._size + 1

    def feed(self, chunk: bytes) -> None:
        self._raw_size += len(chunk)
        if self._raw_size > self._max_bytes:
            raise ClipError("too_large", "the page is larger than the size limit")
        decompressor = self._decompressor
        if decompressor is None:
            self._append(chunk)
            return
        try:
            self._append(decompressor.decompress(chunk, self._room()))
            while decompressor.unconsumed_tail:
                tail = decompressor.unconsumed_tail
                self._append(decompressor.decompress(tail, self._room()))
        except zlib.error as error:
            raise ClipError("fetch_failed", "the compressed body is broken") from error

    def finish(self) -> bytes:
        if self._decompressor is not None:
            try:
                self._append(self._decompressor.flush())
            except zlib.error as error:
                raise ClipError("fetch_failed", "the compressed body is broken") from (
                    error
                )
        return b"".join(self._parts)


# --- the fetcher ----------------------------------------------------------------------


def _media_type(raw: str | None) -> str:
    return (raw or "").split(";", 1)[0].strip().lower()


def _content_type(media_type: str, charset: str | None) -> str:
    """A clean ``Content-Type`` for the bridge argument: media type and charset."""
    if charset and CHARSET_PATTERN.fullmatch(charset):
        return f"{media_type}; charset={charset.lower()}"
    return media_type


def _timeout_error() -> ClipError:
    return ClipError("timeout", "the page did not arrive in time")


class _Deadline:
    """The one time limit of a fetch, over every hop and the whole body."""

    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + seconds

    def remaining(self) -> float:
        left = self._end - time.monotonic()
        if left <= 0:
            raise _timeout_error()
        return left


class _Watchdog:
    """Shuts the watched socket down when the time is up, whatever call waits on it.

    A per-call socket timeout cannot bound a server that sends each header line or
    body byte just in time; shutting the socket down ends every blocked call.
    """

    def __init__(self, seconds: float) -> None:
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._fired = threading.Event()
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()

    @property
    def fired(self) -> bool:
        return self._fired.is_set()

    def watch(self, sock: socket.socket) -> None:
        with self._lock:
            self._sock = sock
            if self._fired.is_set():
                _shutdown(sock)

    def cancel(self) -> None:
        self._timer.cancel()

    def _fire(self) -> None:
        with self._lock:
            self._fired.set()
            if self._sock is not None:
                _shutdown(self._sock)


def _shutdown(sock: socket.socket) -> None:
    """Shut the descriptor down; the base method leaves an SSL object untouched."""
    try:
        socket.socket.shutdown(sock, socket.SHUT_RDWR)
    except OSError:
        pass


class SafeFetcher:
    """``fetch_html`` with the limits of 7.2; ``allow_private`` is for tests only.

    ``allow_private=True`` exempts the loopback ranges so a test can reach its stub
    server on 127.0.0.1; every other blocked range is still refused.
    """

    def __init__(
        self,
        *,
        resolver: Resolver = system_resolver,
        timeout_s: float = TOTAL_TIMEOUT_S,
        max_bytes: int = MAX_BODY_BYTES,
        max_redirects: int = MAX_REDIRECTS,
        allow_private: bool = False,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._resolver = resolver
        self._timeout_s = timeout_s
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects
        self._allow_private = allow_private
        self._ssl_context = ssl_context

    def fetch_html(self, url: str) -> FetchedPage:
        """Fetch one HTML page, following at most ``max_redirects`` redirects."""
        deadline = _Deadline(self._timeout_s)
        redirects: list[str] = []
        target = check_url(url)
        while True:
            address = self._checked_address(target)
            location = self._exchange(target, address, deadline)
            if isinstance(location, FetchedPage):
                return FetchedPage(
                    location.final_url,
                    location.content_type,
                    location.body,
                    tuple(redirects),
                )
            if len(redirects) >= self._max_redirects:
                raise ClipError("fetch_failed", "the page redirects too many times")
            redirects.append(target.url)
            target = _redirect_target(target.url, location)

    # --- steps 2-3: names and addresses ------------------------------------------

    def _checked_address(self, target: _Target) -> IPAddress:
        literal = _literal_address(target.host)
        if literal is not None:
            self._check_address(literal)
            return literal
        if ":" in target.host:
            raise _bad_input("the host is not a valid address")
        _check_host_name(target.host)
        addresses = self._resolve(target)
        for address in addresses:
            self._check_address(address)
        return addresses[0]

    def _resolve(self, target: _Target) -> list[IPAddress]:
        try:
            answers = self._resolver(target.host, target.port)
        except (OSError, UnicodeError) as error:
            raise ClipError("fetch_failed", "the host name cannot be resolved") from (
                error
            )
        addresses = [_parse_address(text) for text in answers]
        found = [address for address in addresses if address is not None]
        if not found or len(found) != len(addresses):
            raise ClipError("fetch_failed", "the host name has no usable address")
        return found

    def _check_address(self, address: IPAddress) -> None:
        if self._allow_private and _is_loopback(address):
            return
        if is_blocked_address(address):
            raise ClipError("blocked_address", "the address is not public")

    # --- step 4: connect to the checked address ----------------------------------

    def _connect(
        self,
        target: _Target,
        address: IPAddress,
        deadline: _Deadline,
        watchdog: _Watchdog,
    ) -> socket.socket:
        family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            watchdog.watch(sock)
            sock.settimeout(deadline.remaining())
            sock.connect((str(address), target.port))
            if target.scheme == "https":
                context = self._ssl_context or ssl.create_default_context()
                sock = context.wrap_socket(sock, server_hostname=target.host)
                watchdog.watch(sock)
        except BaseException:
            sock.close()
            raise
        return sock

    # --- steps 5-6: one request and its answer -----------------------------------

    def _exchange(
        self, target: _Target, address: IPAddress, deadline: _Deadline
    ) -> FetchedPage | str:
        """The page of a 2xx answer, or the ``Location`` of a redirect."""
        watchdog = _Watchdog(deadline.remaining())
        sock: socket.socket | None = None
        response: http.client.HTTPResponse | None = None
        try:
            sock = self._connect(target, address, deadline, watchdog)
            response = self._request(sock, target, deadline)
            answer = self._answer(response, sock, target, deadline)
        except ClipError:
            if watchdog.fired:
                raise _timeout_error() from None
            raise
        except (OSError, ValueError, http.client.HTTPException) as error:
            if watchdog.fired or isinstance(error, TimeoutError):
                raise _timeout_error() from error
            raise ClipError("fetch_failed", "the page could not be fetched") from error
        finally:
            watchdog.cancel()
            if response is not None:
                response.close()
            if sock is not None:
                sock.close()
        if watchdog.fired:  # the shutdown can end a body read early, without error
            raise _timeout_error()
        return answer

    @staticmethod
    def _request(
        sock: socket.socket, target: _Target, deadline: _Deadline
    ) -> http.client.HTTPResponse:
        """Send the GET and parse the status line and headers.

        ``HTTPConnection`` is not used because it closes the socket of a
        ``will_close`` response, while the body is still read here.
        """
        lines = [
            f"GET {target.request_path} HTTP/1.1",
            f"Host: {target.host_header}",
            *(f"{name}: {value}" for name, value in REQUEST_HEADERS),
        ]
        sock.settimeout(deadline.remaining())
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
        response = http.client.HTTPResponse(sock, method="GET")
        sock.settimeout(deadline.remaining())
        response.begin()
        return response

    def _answer(
        self,
        response: http.client.HTTPResponse,
        sock: socket.socket,
        target: _Target,
        deadline: _Deadline,
    ) -> FetchedPage | str:
        status = response.status
        location = response.getheader("Location")
        if status in REDIRECT_STATUSES and location:
            return location
        if status // 100 != SUCCESS_STATUS_CLASS:
            raise ClipError(
                "http_error", f"the page answered HTTP {status}", status=status
            )
        media_type = _media_type(response.getheader("Content-Type"))
        if media_type == PDF_MEDIA_TYPE:
            raise ClipError("not_html", "the address serves a PDF", detail=PDF_DETAIL)
        if media_type not in HTML_MEDIA_TYPES:
            raise ClipError("not_html", "the address does not serve HTML")
        body = self._read_body(response, sock, deadline)
        charset = response.headers.get_content_charset()
        return FetchedPage(target.url, _content_type(media_type, charset), body, ())

    def _read_body(
        self,
        response: http.client.HTTPResponse,
        sock: socket.socket,
        deadline: _Deadline,
    ) -> bytes:
        encoding = (response.getheader("Content-Encoding") or "").strip().lower()
        if encoding not in IDENTITY_ENCODINGS | GZIP_ENCODINGS:
            raise ClipError("fetch_failed", "the page uses an unsupported encoding")
        declared = response.length
        if declared is not None and declared > self._max_bytes:
            raise ClipError("too_large", "the page is larger than the size limit")
        collector = _BodyCollector(self._max_bytes, encoding)
        while True:
            sock.settimeout(deadline.remaining())
            chunk = response.read1(READ_CHUNK_BYTES)
            if not chunk:
                return collector.finish()
            collector.feed(chunk)


def fetch_html(url: str) -> FetchedPage:
    """Fetch one page with the default limits of 7.2."""
    return SafeFetcher().fetch_html(url)
