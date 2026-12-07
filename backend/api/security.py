"""Security middleware and SPA fallback of docs 05 chapter 2 (D-01, D-24).

``SecurityMiddleware`` is a plain ASGI middleware that stands in front of static
files, ``/api``, ``/ws`` and ``/mcp``. Per request it assigns an id, then checks
in order: (1) the Host allow-list, (2) Origin on unsafe ``/api`` requests and on
WebSocket handshakes, (3) ``X-LSB-Request: 1`` on unsafe ``/api`` requests,
(4) the body size, (5) that a body sent to a route reading JSON is declared
``application/json`` (docs 05 1.1, 415). It adds the docs 05 2.3 headers to
every response and never adds CORS headers. ``/mcp`` is outside ``/api`` and so
needs no custom header; its Origin is checked by the MCP SDK (docs 04 5.3).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Final

from fastapi import FastAPI, Request
from fastapi.params import Form
from fastapi.routing import RouteContext, iter_route_contexts
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import FileResponse, Response
from starlette.routing import BaseRoute, Match, compile_path
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.api.errors import (
    REQUEST_ID_HEADER,
    REQUEST_ID_STATE_KEY,
    ApiError,
    ErrorCode,
    api_error_from_exception,
    error_response,
    internal_error,
    log_internal_error,
    new_request_id,
)
from backend.settings import MAX_PORT, MIN_PORT, normalize_host_name

logger = logging.getLogger(__name__)

API_PREFIX: Final = "/api"
WS_PREFIX: Final = "/ws"
ASSETS_PREFIX: Final = "/assets"
ATTACHMENTS_PREFIX: Final = "/api/attachments/"
DOCS_URL: Final = "/api/docs"
OPENAPI_URL: Final = "/api/openapi.json"
DEV_UNPROTECTED_PATHS: Final = frozenset({DOCS_URL, OPENAPI_URL})

UNSAFE_METHODS: Final = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SPA_METHODS: Final = ("GET", "HEAD")
ALL_METHODS: Final = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
LSB_HEADER: Final = b"x-lsb-request"
LSB_HEADER_VALUE: Final = "1"
HOST_HEADER: Final = b"host"
ORIGIN_HEADER: Final = b"origin"
CONTENT_LENGTH_HEADER: Final = b"content-length"
CONTENT_TYPE_HEADER: Final = b"content-type"
TRANSFER_ENCODING_HEADER: Final = b"transfer-encoding"
JSON_MEDIA_TYPE: Final = "application/json"
MEDIA_TYPE_PARAMETER_SEPARATOR: Final = ";"
ORIGIN_SCHEME: Final = "http://"
HEADER_ENCODING: Final = "latin-1"
WS_POLICY_VIOLATION: Final = 1008

MIB: Final = 1024 * 1024
JSON_BODY_LIMIT: Final = 1 * MIB
DOCUMENT_BODY_LIMIT: Final = 12 * MIB
UPLOAD_BODY_LIMIT: Final = 6 * MIB
DOCUMENT_WRITE_ROUTES: Final = frozenset(
    {
        ("PUT", "/api/notes/file"),
        ("POST", "/api/notes"),
        ("PUT", "/api/canvas/file"),
        ("POST", "/api/canvas"),
    }
)
UPLOAD_ROUTES: Final = frozenset({("POST", "/api/templates/batch/preview")})

ATTACHMENT_CSP: Final = "sandbox; default-src 'none'"
CACHE_NO_STORE: Final = "no-store"
CACHE_NO_CACHE: Final = "no-cache"
CACHE_IMMUTABLE: Final = "public, max-age=31536000, immutable"
STATIC_SECURITY_HEADERS: Final = (
    ("x-content-type-options", "nosniff"),
    ("referrer-policy", "no-referrer"),
    ("cross-origin-resource-policy", "same-origin"),
)
CORS_HEADER_PREFIX: Final = "access-control-"
INDEX_FILE: Final = "index.html"

REJECTION_MESSAGES: Final = {
    ErrorCode.HOST_NOT_ALLOWED: "The Host header is not in ALLOWED_HOSTS.",
    ErrorCode.ORIGIN_NOT_ALLOWED: "The Origin header must match this server.",
    ErrorCode.CSRF_HEADER_MISSING: "Unsafe requests must send X-LSB-Request: 1.",
    ErrorCode.PAYLOAD_TOO_LARGE: "The request body is too large.",
    ErrorCode.UNSUPPORTED_MEDIA_TYPE: "JSON request bodies must be application/json.",
}

_HOST_HEADER_VALUE = re.compile(r"(?P<name>\[[^\]]*\]|[^:\[\]]+)(?::(?P<port>[0-9]+))?")
_ROOT_FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

BodyLimit = Callable[[str, str], int]
Endpoint = Callable[[Request], Awaitable[Response]]


def content_security_policy(host: str | None) -> str:
    """The docs 05 2.3 policy; ``host`` is the Host header that passed the check.

    A rejected request has no trusted host, so its policy names no WebSocket host.
    """
    connect = "'self'" if host is None else f"'self' ws://{host}"
    return (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob: https:; font-src 'self' data:; "
        f"connect-src {connect}; frame-src 'none'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )


def host_name_from_header(value: str) -> str | None:
    """The normalised host name of a Host header value, ``None`` if malformed."""
    match = _HOST_HEADER_VALUE.fullmatch(value)
    if match is None:
        return None
    port = match.group("port")
    if port is not None and not MIN_PORT <= int(port) <= MAX_PORT:
        return None
    return normalize_host_name(match.group("name"))


def is_api_path(path: str) -> bool:
    return path == API_PREFIX or path.startswith(f"{API_PREFIX}/")


def default_body_limit(method: str, path: str) -> int:
    """Docs 05 1.1: JSON 1 MiB, note and canvas save/create 12 MiB, upload 6 MiB."""
    if (method, path) in DOCUMENT_WRITE_ROUTES:
        return DOCUMENT_BODY_LIMIT
    if (method, path) in UPLOAD_ROUTES:
        return UPLOAD_BODY_LIMIT
    return JSON_BODY_LIMIT


def _header_values(scope: Scope, name: bytes) -> list[str]:
    return [
        value.decode(HEADER_ENCODING)
        for key, value in scope.get("headers", [])
        if key.lower() == name
    ]


def _single_header(scope: Scope, name: bytes) -> str | None:
    values = _header_values(scope, name)
    return values[0] if len(values) == 1 else None


def _declared_length(scope: Scope) -> int | None:
    value = _single_header(scope, CONTENT_LENGTH_HEADER)
    if value is None or not value.isascii() or not value.isdigit():
        return None
    return int(value)


def _has_body(scope: Scope) -> bool:
    """A positive ``Content-Length`` or a streamed (``Transfer-Encoding``) body."""
    if _header_values(scope, TRANSFER_ENCODING_HEADER):
        return True
    return (_declared_length(scope) or 0) > 0


def _declares_json(scope: Scope) -> bool:
    """One ``Content-Type`` header naming ``application/json``; parameters allowed."""
    value = _single_header(scope, CONTENT_TYPE_HEADER)
    if value is None:
        return False
    media_type = value.split(MEDIA_TYPE_PARAMETER_SEPARATOR, 1)[0]
    return media_type.strip().lower() == JSON_MEDIA_TYPE


def _reads_json_body(context: RouteContext) -> bool:
    """FastAPI parses a body for the route and it is not a form or upload."""
    body_field = getattr(context, "body_field", None)
    return body_field is not None and not isinstance(body_field.field_info, Form)


def _matched_route_reads_json_body(scope: Scope) -> bool:
    """Whether the route the app will pick for ``scope`` reads a JSON body.

    The middleware runs before routing, so the app's routes (included routers
    opened up) are matched here in routing order; the first full match wins.
    """
    routes = getattr(getattr(scope.get("app"), "router", None), "routes", None)
    if routes is None:
        return False
    for context in iter_route_contexts(routes):
        match, _ = context.matches(scope)
        if match is Match.FULL:
            return _reads_json_body(context)
    return False


def _sends_non_json_body_to_json_route(scope: Scope) -> bool:
    """Docs 05 1.1: a body for a JSON route must be declared ``application/json``.

    Requests without a body, multipart uploads, raw-body routes, the event
    stream and ``/mcp`` (whose SDK checks its own content type) pass.
    """
    if not _has_body(scope) or _declares_json(scope):
        return False
    return _matched_route_reads_json_body(scope)


def _default_cache_control(path: str, status: int, media_type: str) -> str | None:
    if media_type == "text/event-stream":
        return CACHE_NO_CACHE
    if path.startswith(f"{ASSETS_PREFIX}/") and status == HTTPStatus.OK:
        return CACHE_IMMUTABLE
    if media_type == "text/html":
        return CACHE_NO_CACHE
    if is_api_path(path) or media_type == "application/json":
        return CACHE_NO_STORE
    return None


@dataclass
class _SecureSend:
    """Adds the docs 05 2.3 headers to the response start message."""

    send: Send
    path: str
    host: str | None
    dev: bool
    request_id: str
    started: bool = field(default=False, init=False)

    async def __call__(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            self.started = True
            headers = MutableHeaders(raw=list(message.get("headers", [])))
            self._apply(headers, int(message["status"]))
            message = {**message, "headers": headers.raw}
        await self.send(message)

    def _apply(self, headers: MutableHeaders, status: int) -> None:
        for key in {key for key in headers if key.startswith(CORS_HEADER_PREFIX)}:
            del headers[key]
        headers[REQUEST_ID_HEADER] = self.request_id
        for name, value in STATIC_SECURITY_HEADERS:
            headers[name] = value
        if not (self.dev and self.path in DEV_UNPROTECTED_PATHS):
            headers["content-security-policy"] = self._csp()
        if "cache-control" not in headers:
            media_type = headers.get("content-type", "").split(";")[0].strip().lower()
            cache = _default_cache_control(self.path, status, media_type)
            if cache is not None:
                headers["cache-control"] = cache

    def _csp(self) -> str:
        if self.path.startswith(ATTACHMENTS_PREFIX):
            return ATTACHMENT_CSP
        return content_security_policy(self.host)


@dataclass
class _CountedReceive:
    """Counts body bytes for requests without ``Content-Length`` (docs 05 2.1)."""

    receive: Receive
    limit: int
    received: int = field(default=0, init=False)

    async def __call__(self) -> Message:
        message = await self.receive()
        if message["type"] == "http.request":
            self.received += len(message.get("body", b""))
            if self.received > self.limit:
                raise StarletteHTTPException(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        return message


class SecurityMiddleware:
    """Host, Origin and custom-header checks plus response headers (docs 05 2)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_hosts: Iterable[str],
        dev: bool = False,
        body_limit: BodyLimit = default_body_limit,
    ) -> None:
        self.app = app
        self.allowed_hosts = _checked_allowed_hosts(allowed_hosts)
        self.dev = dev
        self.body_limit = body_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await self._http(scope, receive, send)
        elif scope["type"] == "websocket":
            await self._websocket(scope, receive, send)
        else:
            await self.app(scope, receive, send)

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        request_id = _assign_request_id(scope)
        method = str(scope["method"]).upper()
        path = str(scope["path"])
        host = self._checked_host(scope)
        rejection = self._http_rejection(scope, method, path, host)
        secure_send = _SecureSend(send, path, host, self.dev, request_id)
        limit = self.body_limit(method, path)
        if rejection is None:
            rejection = _body_rejection(scope, limit)
        if rejection is not None:
            _log_rejection(scope, method, rejection)
            error = ApiError(rejection, REJECTION_MESSAGES[rejection])
            await error_response(error, request_id)(scope, receive, secure_send)
            return
        try:
            await self.app(scope, _CountedReceive(receive, limit), secure_send)
        except Exception as exc:
            if secure_send.started:
                raise
            error = api_error_from_exception(exc)
            if error is None:
                log_internal_error(exc, request_id)
                error = internal_error()
            await error_response(error, request_id)(scope, receive, secure_send)

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        _assign_request_id(scope)
        host = self._checked_host(scope)
        rejection: ErrorCode | None = None
        if host is None:
            rejection = ErrorCode.HOST_NOT_ALLOWED
        elif not _origin_matches(scope, host):
            rejection = ErrorCode.ORIGIN_NOT_ALLOWED
        if rejection is None:
            await self.app(scope, receive, send)
            return
        _log_rejection(scope, "WEBSOCKET", rejection)
        await receive()  # websocket.connect; closing now refuses the handshake (403)
        await send({"type": "websocket.close", "code": WS_POLICY_VIOLATION})

    def _checked_host(self, scope: Scope) -> str | None:
        """The Host header value when it names an allowed host, else ``None``."""
        value = _single_header(scope, HOST_HEADER)
        if value is None:
            return None
        if host_name_from_header(value) not in self.allowed_hosts:
            return None
        return value

    def _http_rejection(
        self, scope: Scope, method: str, path: str, host: str | None
    ) -> ErrorCode | None:
        if host is None:
            return ErrorCode.HOST_NOT_ALLOWED
        if method not in UNSAFE_METHODS or not is_api_path(path):
            return None
        if not _origin_matches(scope, host):
            return ErrorCode.ORIGIN_NOT_ALLOWED
        if _single_header(scope, LSB_HEADER) != LSB_HEADER_VALUE:
            return ErrorCode.CSRF_HEADER_MISSING
        return None


def _body_rejection(scope: Scope, limit: int) -> ErrorCode | None:
    """Check 4 (declared size) then the JSON content type of docs 05 1.1."""
    if (_declared_length(scope) or 0) > limit:
        return ErrorCode.PAYLOAD_TOO_LARGE
    if _sends_non_json_body_to_json_route(scope):
        return ErrorCode.UNSUPPORTED_MEDIA_TYPE
    return None


def _checked_allowed_hosts(allowed_hosts: Iterable[str]) -> frozenset[str]:
    entries = tuple(allowed_hosts)
    hosts = frozenset(normalize_host_name(entry) for entry in entries)
    if not entries or None in hosts:
        raise ValueError(
            "allowed_hosts must list host names without ports or '*' "
            f"(got {entries!r})"
        )
    return frozenset(host for host in hosts if host is not None)


def _assign_request_id(scope: Scope) -> str:
    request_id = new_request_id()
    scope.setdefault("state", {})[REQUEST_ID_STATE_KEY] = request_id
    return request_id


def _origin_matches(scope: Scope, host: str) -> bool:
    return _single_header(scope, ORIGIN_HEADER) == f"{ORIGIN_SCHEME}{host}"


def _log_rejection(scope: Scope, method: str, code: ErrorCode) -> None:
    logger.warning(
        "Rejected %s %s: %s (host=%r, origin=%r)",
        method,
        scope.get("path"),
        code.value,
        ", ".join(_header_values(scope, HOST_HEADER)) or None,
        ", ".join(_header_values(scope, ORIGIN_HEADER)) or None,
    )


# --- 2.4 SPA fallback ---------------------------------------------------------------


async def _not_found(request: Request) -> Response:
    raise ApiError(ErrorCode.NOT_FOUND)


def _methods_of_partial_matches(
    routes: Iterable[BaseRoute], path: str, method: str
) -> set[str]:
    """Methods of the routes that match ``path`` but not ``method`` (Starlette PARTIAL).

    FastAPI keeps an included router as one ``app.routes`` entry without
    ``methods``; ``iter_route_contexts`` opens it up to its concrete routes.
    """
    allowed: set[str] = set()
    for context in iter_route_contexts(routes):
        methods = context.methods
        if not methods or method in methods or not context.path:
            continue
        if compile_path(context.path)[0].match(path):
            allowed |= set(methods)
    return allowed


async def _api_not_found(request: Request) -> Response:
    """Unknown ``/api`` paths are JSON 404s; known paths with another method, 405."""
    allowed = _methods_of_partial_matches(
        request.app.router.routes, request.url.path, request.method
    )
    if allowed:
        raise ApiError(
            ErrorCode.METHOD_NOT_ALLOWED, headers={"Allow": ", ".join(sorted(allowed))}
        )
    raise ApiError(ErrorCode.NOT_FOUND)


def _file_endpoint(path: Path) -> Endpoint:
    async def serve_file(request: Request) -> Response:
        return FileResponse(path)

    return serve_file


def _index_endpoint(index: Path) -> Endpoint:
    async def serve_index(request: Request) -> Response:
        if request.method not in SPA_METHODS:
            raise ApiError(
                ErrorCode.METHOD_NOT_ALLOWED, headers={"Allow": ", ".join(SPA_METHODS)}
            )
        if not index.is_file():
            raise ApiError(ErrorCode.FRONTEND_NOT_BUILT)
        return FileResponse(index)

    return serve_index


def _root_file_names(dist_dir: Path) -> list[str]:
    if not dist_dir.is_dir():
        return []
    return sorted(
        entry.name
        for entry in dist_dir.iterdir()
        if entry.name != INDEX_FILE
        and _ROOT_FILE_NAME.fullmatch(entry.name)
        and entry.is_file()
        and not entry.is_symlink()
    )


def install_frontend_routes(app: FastAPI, dist_dir: Path) -> None:
    """Register docs 05 2.4 steps 4-7. Call after every other route (incl. ``/mcp``).

    4. ``/api/{rest}`` and ``/ws/{rest}``: JSON 404 for any method.
    5. ``/assets``: the built assets; a missing file is 404.
    6. Files in the ``dist`` root, as listed now.
    7. ``GET /{path}``: ``index.html``; other methods 405, no build 503.
    """
    methods = list(ALL_METHODS)
    app.add_route(
        f"{API_PREFIX}/{{rest:path}}",
        _api_not_found,
        methods=methods,
        include_in_schema=False,
    )
    app.add_route(
        f"{WS_PREFIX}/{{rest:path}}",
        _not_found,
        methods=methods,
        include_in_schema=False,
    )
    assets = dist_dir / "assets"
    if assets.is_dir():
        app.mount(ASSETS_PREFIX, StaticFiles(directory=assets), name="assets")
    else:
        app.add_route(
            f"{ASSETS_PREFIX}/{{rest:path}}",
            _not_found,
            methods=methods,
            include_in_schema=False,
        )
    for name in _root_file_names(dist_dir):
        app.add_route(
            f"/{name}",
            _file_endpoint(dist_dir / name),
            methods=list(SPA_METHODS),
            include_in_schema=False,
        )
    app.add_route(
        "/{path:path}",
        _index_endpoint(dist_dir / INDEX_FILE),
        methods=methods,
        include_in_schema=False,
    )
