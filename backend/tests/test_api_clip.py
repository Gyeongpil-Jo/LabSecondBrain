"""``/api/clip`` (docs 05 3.5): preview and save of a web clip.

The app runs on a vault seeded from ``sample_vault/``. Its clipper fetches from a
stub server on 127.0.0.1 (``SafeFetcher(allow_private=True)``), parses with the
real bridge and renders with the real knap CLI.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from backend.app_context import AppContext
from backend.core.safe_fetch import SafeFetcher
from backend.main import create_app
from backend.settings import Settings
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    FrozenClock,
    open_api_client,
)
from backend.tests.test_safe_fetch import Route, StubServer
from backend.tests.test_web_clipper import (
    ARTICLE_DOI,
    ARTICLE_KEY,
    ARTICLE_PATH,
    ARTICLE_TITLE,
    article_html,
)
from backend.workers.web_clipper import WEB_CLIPPER, build_clipper

if TYPE_CHECKING:
    import httpx2 as httpx

ISO_WITH_OFFSET = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?[+-]\d{2}:\d{2}$"
)
RESULT_KEYS = {
    "source_url",
    "requested_url",
    "title",
    "authors",
    "published",
    "year",
    "venue",
    "site",
    "doi",
    "arxiv_id",
    "pdf_url",
    "description",
    "language",
    "word_count",
    "markdown",
    "math_count",
    "warnings",
}
PREVIEW_KEYS = {
    "clip_id",
    "expires_at",
    "result",
    "suggested_target",
    "citekey",
    "citekey_conflict",
    "suggested_name",
    "name_conflict",
}
SHORT_TIMEOUT_S = 0.5

Installer = Callable[[AppContext], None]


@pytest.fixture
def stub() -> Iterator[StubServer]:
    server = StubServer().start()
    try:
        yield server
    finally:
        server.close()


def clipper_installer(
    *, timeout_s: float = 20.0, bridge_available: bool | None = None
) -> Installer:
    def install(ctx: AppContext) -> None:
        clipper = build_clipper(
            ctx,
            fetcher=SafeFetcher(allow_private=True, timeout_s=timeout_s),
            bridge_available=bridge_available,
        )
        ctx.services.register(WEB_CLIPPER, clipper)

    return install


def _client(settings: Settings, installers: list[Installer]) -> ApiTestClient:
    return open_api_client(create_app(settings, service_installers=installers))


@pytest.fixture
def client(app_settings: Settings) -> Iterator[ApiTestClient]:
    with _client(app_settings, [clipper_installer()]) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client


def _code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


def _article(stub: StubServer, path: str = "/article", **kwargs: object) -> str:
    html = article_html(**kwargs)  # type: ignore[arg-type]
    return stub.add(path, Route(body=html.encode("utf-8")))


def _preview(client: ApiTestClient, url: str) -> dict[str, object]:
    response = client.post("/api/clip/preview", json={"url": url})
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def _vault(client: ApiTestClient) -> Path:
    return client.ctx.vault_state.vault_path


# --- preview --------------------------------------------------------------------------


def test_clip_preview_returns_preview_shape(
    client: ApiTestClient, stub: StubServer
) -> None:
    url = _article(stub)

    body = _preview(client, url)

    assert set(body) == PREVIEW_KEYS
    result = body["result"]
    assert isinstance(result, dict) and set(result) == RESULT_KEYS
    assert ISO_WITH_OFFSET.match(str(body["expires_at"]))
    assert body["suggested_target"] == "literature"
    assert (body["citekey"], body["citekey_conflict"]) == (ARTICLE_KEY, False)
    assert (body["suggested_name"], body["name_conflict"]) == (ARTICLE_TITLE, False)
    assert result["source_url"] == url
    assert result["doi"] == ARTICLE_DOI
    assert result["authors"] == ["Minsu Kim", "Jae Lee"]
    assert result["arxiv_id"] is None
    assert isinstance(result["warnings"], list)


@pytest.mark.parametrize(
    "url",
    ["file:///etc/passwd", "http://user:pw@example.org/", "ftp://example.org/"],
)
def test_clip_preview_bad_url_returns_422_bad_input(
    client: ApiTestClient, url: str
) -> None:
    response = client.post("/api/clip/preview", json={"url": url})
    assert (response.status_code, _code(response)) == (422, "bad_input")


@pytest.mark.parametrize(
    "url",
    ["http://[::1", "http://[evil/", "http://exa..mple.org/"],
)
def test_preview_malformed_url_returns_bad_input(
    client: ApiTestClient, url: str
) -> None:
    response = client.post("/api/clip/preview", json={"url": url})
    assert (response.status_code, _code(response)) == (422, "bad_input")


def test_preview_url_with_lone_surrogate_returns_bad_input(
    client: ApiTestClient,
) -> None:
    response = client.post(
        "/api/clip/preview",
        content=b'{"url": "http://a.example/\\ud800"}',
        headers={"Content-Type": "application/json"},
    )
    assert (response.status_code, _code(response)) == (422, "bad_input")


def test_preview_malformed_redirect_location_returns_502_fetch_failed(
    client: ApiTestClient, stub: StubServer
) -> None:
    url = stub.add(
        "/moved", Route(status=302, headers=(("Location", "http://[evil/"),))
    )
    response = client.post("/api/clip/preview", json={"url": url})
    assert (response.status_code, _code(response)) == (502, "fetch_failed")


def test_preview_page_with_line_separator_returns_200(
    client: ApiTestClient, stub: StubServer
) -> None:
    html = article_html(paragraph="Line separated text and a next\u0085line")
    html = html.replace(
        "Critical current of graphene junctions.",
        "Critical current of graphene\u0085junctions.",
    )
    url = stub.add("/separators", Route(body=html.encode("utf-8")))

    result = _preview(client, url)["result"]

    assert isinstance(result, dict)
    assert result["title"] == ARTICLE_TITLE
    assert " " in str(result["markdown"])
    assert result["description"] == "Critical current of graphene junctions."


@pytest.mark.parametrize(
    "url",
    ["http://169.254.169.254/latest/", "http://10.0.0.1/", "http://localhost/"],
)
def test_clip_preview_private_address_returns_422_blocked_address(
    client: ApiTestClient, url: str
) -> None:
    response = client.post("/api/clip/preview", json={"url": url})
    assert (response.status_code, _code(response)) == (422, "blocked_address")


def test_clip_preview_pdf_returns_422_with_pdf_detail(
    client: ApiTestClient, stub: StubServer
) -> None:
    url = stub.add(
        "/paper.pdf",
        Route(headers=(("Content-Type", "application/pdf"),), body=b"%PDF-1.7"),
    )
    response = client.post("/api/clip/preview", json={"url": url})
    assert (response.status_code, _code(response)) == (422, "not_html")
    assert response.json()["error"]["details"] == {"detail": "pdf"}


def test_clip_preview_remote_error_returns_502_with_status(
    client: ApiTestClient, stub: StubServer
) -> None:
    response = client.post("/api/clip/preview", json={"url": stub.url("/missing")})
    assert (response.status_code, _code(response)) == (502, "http_error")
    assert response.json()["error"]["details"] == {"status": 404}


def test_clip_preview_slow_page_returns_504_timeout(
    app_settings: Settings, stub: StubServer
) -> None:
    url = stub.add("/late", Route(delay_s=2.0))
    installer = clipper_installer(timeout_s=SHORT_TIMEOUT_S)
    with _client(app_settings, [installer]) as client:
        response = client.post("/api/clip/preview", json={"url": url})
    assert (response.status_code, _code(response)) == (504, "timeout")


def test_clip_preview_without_bridge_returns_503_bridge_unavailable(
    app_settings: Settings, stub: StubServer
) -> None:
    installer = clipper_installer(bridge_available=False)
    with _client(app_settings, [installer]) as client:
        response = client.post("/api/clip/preview", json={"url": _article(stub)})
    assert (response.status_code, _code(response)) == (503, "bridge_unavailable")


def test_clip_preview_without_clipper_service_returns_503(
    app_settings: Settings, stub: StubServer
) -> None:
    with _client(app_settings, []) as client:
        response = client.post("/api/clip/preview", json={"url": _article(stub)})
    assert (response.status_code, _code(response)) == (503, "bridge_unavailable")


def test_clip_preview_origin_key_returns_422(client: ApiTestClient) -> None:
    body = {"url": "https://example.org/", "origin": "agent"}
    response = client.post("/api/clip/preview", json=body)
    assert (response.status_code, _code(response)) == (422, "validation_error")


# --- save -----------------------------------------------------------------------------


def test_clip_save_literature_returns_201_and_creates_import_note(
    client: ApiTestClient, stub: StubServer
) -> None:
    preview = _preview(client, _article(stub))

    response = client.post(
        "/api/clip/save", json={"clip_id": preview["clip_id"], "target": "literature"}
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"path", "name", "sha256", "filled_keys"}
    assert (body["path"], body["name"]) == (ARTICLE_PATH, f"@{ARTICLE_KEY}.import")
    note = _vault(client) / ARTICLE_PATH
    assert body["sha256"] == hashlib.sha256(note.read_bytes()).hexdigest()
    assert body["filled_keys"] == []


def test_clip_save_inbox_returns_201(client: ApiTestClient, stub: StubServer) -> None:
    preview = _preview(client, _article(stub, doi=None))
    response = client.post(
        "/api/clip/save",
        json={
            "clip_id": preview["clip_id"],
            "target": "inbox",
            "overrides": {"name": "My clip", "authors": ["A B"], "year": 2020},
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["path"] == "00_Inbox/My clip.md"


def test_clip_save_existing_inbox_name_returns_409_name_conflict(
    client: ApiTestClient, stub: StubServer
) -> None:
    preview = _preview(client, _article(stub, doi=None))
    body = {"clip_id": preview["clip_id"], "target": "inbox"}
    assert client.post("/api/clip/save", json=body).status_code == 201

    response = client.post("/api/clip/save", json=body)

    assert (response.status_code, _code(response)) == (409, "name_conflict")


def test_clip_save_edited_import_note_returns_409_generated_file_edited(
    client: ApiTestClient, stub: StubServer
) -> None:
    url = _article(stub)
    first = _preview(client, url)
    body = {"clip_id": first["clip_id"], "target": "literature"}
    assert client.post("/api/clip/save", json=body).status_code == 201
    note = _vault(client) / ARTICLE_PATH
    edited = note.read_text(encoding="utf-8") + "\nMy notes.\n"
    note.write_text(edited, encoding="utf-8")
    _article(stub, paragraph="Rewritten page " * 30)
    second = _preview(client, url)

    response = client.post(
        "/api/clip/save", json={"clip_id": second["clip_id"], "target": "literature"}
    )

    assert (response.status_code, _code(response)) == (409, "generated_file_edited")
    assert note.read_text(encoding="utf-8") == edited


def test_clip_save_bad_citekey_returns_422_name_pattern_mismatch(
    client: ApiTestClient, stub: StubServer
) -> None:
    preview = _preview(client, _article(stub))
    response = client.post(
        "/api/clip/save",
        json={
            "clip_id": preview["clip_id"],
            "target": "literature",
            "overrides": {"citekey": "Not A Key"},
        },
    )
    assert (response.status_code, _code(response)) == (422, "name_pattern_mismatch")
    assert response.json()["error"]["details"] == {"field": "citekey"}


def test_clip_save_unsafe_name_returns_422_invalid_name(
    client: ApiTestClient, stub: StubServer
) -> None:
    preview = _preview(client, _article(stub, doi=None))
    response = client.post(
        "/api/clip/save",
        json={
            "clip_id": preview["clip_id"],
            "target": "inbox",
            "overrides": {"name": "a/b"},
        },
    )
    assert (response.status_code, _code(response)) == (422, "invalid_name")


def test_clip_save_expired_clip_returns_404_clip_expired(
    client: ApiTestClient, stub: StubServer, frozen_clock: FrozenClock
) -> None:
    preview = _preview(client, _article(stub))
    frozen_clock.advance(timedelta(minutes=15))

    response = client.post(
        "/api/clip/save", json={"clip_id": preview["clip_id"], "target": "literature"}
    )

    assert (response.status_code, _code(response)) == (404, "clip_expired")


@pytest.mark.parametrize(
    "body",
    [
        {"clip_id": "x", "target": "elsewhere"},
        {"clip_id": "x", "target": "inbox", "overrides": {"colour": "red"}},
        {"clip_id": "x", "target": "inbox", "origin_detail": "api:clip.save"},
        {"target": "inbox"},
    ],
)
def test_clip_save_malformed_request_returns_422(
    client: ApiTestClient, body: dict[str, object]
) -> None:
    response = client.post("/api/clip/save", json=body)
    assert (response.status_code, _code(response)) == (422, "validation_error")
