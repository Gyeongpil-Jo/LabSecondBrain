"""Attachment routes (docs 05 3.3)."""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.parse import quote

import pytest

from backend.tests.conftest import ApiTestClient

if TYPE_CHECKING:
    import httpx2 as httpx

PNG: Final = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
SVG: Final = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
SANDBOX_CSP: Final = "sandbox; default-src 'none'"
PRIVATE_NO_CACHE: Final = "private, no-cache"
RANGE_END: Final = 9
SECRET: Final = b"TOP-SECRET-BYTES"


# --- helpers ------------------------------------------------------------------------


def _vault(client: ApiTestClient) -> Path:
    return client.ctx.settings.vault_path


def _put_file(client: ApiTestClient, rel: str, data: bytes) -> Path:
    """Write a file behind the app's back (as Obsidian would) and index it."""
    target = _vault(client) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    indexer = client.ctx.indexer
    assert indexer is not None
    indexer.refresh_paths([rel])
    return target


def _code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def _file(client: ApiTestClient, path: str, **headers: str) -> httpx.Response:
    return client.get("/api/attachments/file", params={"path": path}, headers=headers)


def _etag_of(target: Path) -> str:
    info = os.stat(target)
    return f'"{info.st_size}-{info.st_mtime_ns}"'


# --- by path --------------------------------------------------------------------------


def test_attachment_png_is_inline_image_with_cache_headers(
    api_client: ApiTestClient,
) -> None:
    target = _put_file(api_client, "_attachments/plot.png", PNG)

    response = _file(api_client, "_attachments/plot.png")

    assert response.status_code == 200
    assert response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["content-security-policy"] == SANDBOX_CSP
    assert response.headers["cache-control"] == PRIVATE_NO_CACHE
    assert response.headers["etag"] == _etag_of(target)
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    ("name", "media_type"),
    [
        ("photo.jpg", "image/jpeg"),
        ("photo.JPEG", "image/jpeg"),
        ("anim.gif", "image/gif"),
        ("pic.webp", "image/webp"),
    ],
)
def test_attachment_image_types_come_from_the_extension(
    api_client: ApiTestClient, name: str, media_type: str
) -> None:
    _put_file(api_client, f"_attachments/{name}", PNG)

    response = _file(api_client, f"_attachments/{name}")

    assert response.status_code == 200
    assert response.headers["content-type"] == media_type
    assert response.headers["content-disposition"].startswith("inline")


def test_attachment_svg_is_download_with_sandbox_csp(
    api_client: ApiTestClient,
) -> None:
    _put_file(api_client, "_attachments/diagram.svg", SVG)

    response = _file(api_client, "_attachments/diagram.svg")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["content-security-policy"] == SANDBOX_CSP


@pytest.mark.parametrize("name", ["page.html", "paper.pdf", "data.csv", "noext"])
def test_attachment_other_types_are_octet_stream_downloads(
    api_client: ApiTestClient, name: str
) -> None:
    _put_file(api_client, f"_attachments/{name}", b"<html>x</html>")

    response = _file(api_client, f"_attachments/{name}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment")


def test_attachment_next_to_notes_is_served(api_client: ApiTestClient) -> None:
    _put_file(api_client, "20_Measurements/Raman/spectrum.png", PNG)

    response = _file(api_client, "20_Measurements/Raman/spectrum.png")

    assert response.status_code == 200
    assert response.content == PNG


def test_attachment_path_into_dot_folder_rejected(api_client: ApiTestClient) -> None:
    _put_file(api_client, ".obsidian/icon.png", PNG)
    _put_file(api_client, ".trash/old.png", PNG)

    for path in (".obsidian/icon.png", ".trash/old.png", "_attachments/.hidden.png"):
        response = _file(api_client, path)
        assert response.status_code == 400
        assert _code(response) == "path_dot_component"


@pytest.mark.parametrize(
    "path",
    [
        "10_Samples/S-261006-01.md",
        "90_Dashboards/Device lineage.canvas",
        "99_Templates/logo.png",
        "_attachments/partial.png.crdownload",
    ],
)
def test_attachment_outside_served_files_returns_404(
    api_client: ApiTestClient, path: str
) -> None:
    if not (_vault(api_client) / path).exists():
        _put_file(api_client, path, PNG)

    response = _file(api_client, path)

    assert response.status_code == 404
    assert _code(response) == "attachment_not_found"


def test_attachment_missing_returns_404(api_client: ApiTestClient) -> None:
    response = _file(api_client, "_attachments/missing.png")

    assert response.status_code == 404
    assert _code(response) == "attachment_not_found"
    assert response.json()["error"]["details"] == {"path": "_attachments/missing.png"}


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("../secret.png", "path_traversal"),
        ("_attachments/../../secret.png", "path_traversal"),
        ("/etc/hosts", "path_absolute"),
        ("_attachments\\plot.png", "path_backslash"),
        ("_attachments", "path_is_directory"),
    ],
)
def test_attachment_bad_path_returns_400(
    api_client: ApiTestClient, path: str, code: str
) -> None:
    response = _file(api_client, path)

    assert response.status_code == 400
    assert _code(response) == code


def test_attachment_through_symlink_returns_400(
    api_client: ApiTestClient, tmp_path: Path
) -> None:
    secret = tmp_path / "secret.png"
    secret.write_bytes(SECRET)
    os.symlink(secret, _vault(api_client) / "_attachments" / "link.png")
    os.symlink(tmp_path, _vault(api_client) / "_attachments" / "linked")

    for path in ("_attachments/link.png", "_attachments/linked/secret.png"):
        response = _file(api_client, path)
        assert response.status_code == 400
        assert _code(response) == "path_symlink"
        assert SECRET not in response.content


def test_attachment_korean_nfd_name_is_served_from_nfc_path(
    api_client: ApiTestClient,
) -> None:
    nfc = "_attachments/그림 1.png"
    target = _vault(api_client) / unicodedata.normalize("NFD", nfc)
    target.write_bytes(PNG)
    api_client.ctx.indexer.refresh_paths([nfc])  # type: ignore[union-attr]

    for path in (nfc, unicodedata.normalize("NFD", nfc)):
        response = _file(api_client, path)
        assert response.status_code == 200
        assert response.content == PNG
        disposition = response.headers["content-disposition"]
        assert disposition == f"inline; filename*=utf-8''{quote('그림 1.png')}"


def test_attachment_head_returns_headers_without_body(
    api_client: ApiTestClient,
) -> None:
    target = _put_file(api_client, "_attachments/plot.png", PNG)

    response = api_client.head(
        "/api/attachments/file", params={"path": "_attachments/plot.png"}
    )

    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-length"] == str(len(PNG))
    assert response.headers["etag"] == _etag_of(target)
    assert response.headers["content-type"] == "image/png"


def test_attachment_range_returns_206_partial_content(
    api_client: ApiTestClient,
) -> None:
    _put_file(api_client, "_attachments/plot.png", PNG)

    response = _file(api_client, "_attachments/plot.png", range=f"bytes=0-{RANGE_END}")

    assert response.status_code == 206
    assert response.content == PNG[: RANGE_END + 1]
    assert response.headers["content-range"] == f"bytes 0-{RANGE_END}/{len(PNG)}"
    assert response.headers["accept-ranges"] == "bytes"


def test_attachment_with_matching_if_none_match_returns_304(
    api_client: ApiTestClient,
) -> None:
    target = _put_file(api_client, "_attachments/plot.png", PNG)
    etag = _etag_of(target)

    response = _file(api_client, "_attachments/plot.png", **{"if-none-match": etag})

    assert response.status_code == 304
    assert response.content == b""
    assert response.headers["etag"] == etag
    assert response.headers["cache-control"] == PRIVATE_NO_CACHE


def test_attachment_with_stale_if_none_match_returns_200(
    api_client: ApiTestClient,
) -> None:
    _put_file(api_client, "_attachments/plot.png", PNG)

    response = _file(api_client, "_attachments/plot.png", **{"if-none-match": '"1-2"'})

    assert response.status_code == 200
    assert response.content == PNG


# --- by name --------------------------------------------------------------------------


def _by_name(client: ApiTestClient, name: str) -> httpx.Response:
    return client.get("/api/attachments/by-name", params={"name": name})


def test_attachment_by_name_serves_the_indexed_file(api_client: ApiTestClient) -> None:
    _put_file(api_client, "_attachments/IV curve.png", PNG)

    plain = _by_name(api_client, "IV curve.png")
    sized = _by_name(api_client, "IV curve.png|300")
    with_path = _by_name(api_client, "_attachments/IV curve.png")
    nfd = _by_name(api_client, unicodedata.normalize("NFD", "IV curve.png"))

    for response in (plain, sized, with_path, nfd):
        assert response.status_code == 200
        assert response.content == PNG
        assert response.headers["content-type"] == "image/png"
        assert response.headers["content-security-policy"] == SANDBOX_CSP
        assert response.headers["cache-control"] == PRIVATE_NO_CACHE


def test_attachment_by_korean_name_serves_the_file(api_client: ApiTestClient) -> None:
    _put_file(api_client, "_attachments/라만 스펙트럼.png", PNG)

    response = _by_name(api_client, "라만 스펙트럼.png")

    assert response.status_code == 200
    assert response.content == PNG


def test_attachment_by_ambiguous_name_returns_409_with_paths(
    api_client: ApiTestClient,
) -> None:
    _put_file(api_client, "_attachments/a/plot.png", PNG)
    _put_file(api_client, "_attachments/b/plot.png", PNG)

    response = _by_name(api_client, "plot.png")

    assert response.status_code == 409
    assert _code(response) == "name_ambiguous"
    assert response.json()["error"]["details"] == {
        "paths": ["_attachments/a/plot.png", "_attachments/b/plot.png"]
    }


@pytest.mark.parametrize(
    "name", ["missing.png", "S-261006-01", "Device lineage.canvas"]
)
def test_attachment_by_name_without_attachment_returns_404(
    api_client: ApiTestClient, name: str
) -> None:
    response = _by_name(api_client, name)

    assert response.status_code == 404
    assert _code(response) == "attachment_not_found"


def test_attachment_by_name_in_template_folder_returns_404(
    api_client: ApiTestClient,
) -> None:
    _put_file(api_client, "99_Templates/logo.png", PNG)

    response = _by_name(api_client, "logo.png")

    assert response.status_code == 404
    assert _code(response) == "attachment_not_found"


def test_attachment_by_name_while_index_builds_returns_503(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_client.ctx.indexer, "_status", "building")

    response = _by_name(api_client, "plot.png")

    assert response.status_code == 503
    assert _code(response) == "index_not_ready"
