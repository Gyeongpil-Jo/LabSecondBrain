"""PPT routes: ``POST /api/ppt/rescan`` (docs 05 3.14) and the slide image route
``GET /api/attachments/slides/{content_hash}/{n}`` (05 3.3)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from backend.core.guardrails import WriteOrigin
from backend.main import create_app
from backend.settings import build_settings
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)
from backend.tests.worker_fakes import FakeWorker, wait_for_job
from backend.workers import ppt_watcher as watcher_module
from backend.workers import supervisor as supervisor_module
from backend.workers.jobs import JOBS, PRIORITY_HUMAN, Job
from backend.workers.supervisor import SUPERVISOR

if TYPE_CHECKING:
    import httpx2 as httpx

RESCAN: Final = "/api/ppt/rescan"
CONTENT_HASH: Final = "ab" * 32
PNG: Final = b"\x89PNG\r\n\x1a\n" + bytes(range(32))
SANDBOX_CSP: Final = "sandbox; default-src 'none'"
IMMUTABLE: Final = "private, max-age=31536000, immutable"
SLIDE_FOLDER: Final = f"_attachments/PPT_Imports/{CONTENT_HASH}"


# --- fixtures -----------------------------------------------------------------------


def _client(tmp_path: Path, installers: list[object]) -> ApiTestClient:
    folders = [tmp_path / name for name in ("vault", "state", "user_profiles")]
    ppt_root = tmp_path / "ppt_watch"
    for folder in (*folders, ppt_root):
        folder.mkdir()
    settings = build_settings(app_environ(*folders, PPT_WATCH_PATH=str(ppt_root)))
    return open_api_client(create_app(settings, service_installers=installers))


@pytest.fixture
def ppt_client(tmp_path: Path) -> Iterator[ApiTestClient]:
    """The app with the supervisor and the PPT watcher; the PPT folder is empty."""
    installers = [supervisor_module.install, watcher_module.install]
    with _client(tmp_path, installers) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client


@pytest.fixture
def fake_ppt_client(tmp_path: Path) -> Iterator[tuple[ApiTestClient, FakeWorker]]:
    """The supervisor with a fake worker for the PPT job kinds."""
    with _client(tmp_path, [supervisor_module.install]) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        worker = FakeWorker("ppt_watcher", {"ppt_rescan", "ppt_import"})
        client.ctx.services.get(SUPERVISOR).register(worker)
        yield client, worker


def _code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


# --- rescan -------------------------------------------------------------------------


def test_ppt_rescan_returns_202_with_queued_job(ppt_client: ApiTestClient) -> None:
    response = ppt_client.post(RESCAN)

    assert response.status_code == 202
    job = response.json()["job"]
    assert (job["kind"], job["key"]) == ("ppt_rescan", "")
    assert set(job) == {
        "id",
        "kind",
        "key",
        "state",
        "deduplicated",
        "created_at",
        "started_at",
        "finished_at",
        "batch_ids",
        "result",
        "error",
    }
    finished = wait_for_job(ppt_client.ctx.services.get(JOBS), job["id"], 30.0)
    assert finished.state == "succeeded"
    assert finished.result == {"scanned": 0, "queued": 0}


def test_ppt_rescan_queues_human_triggered_priority_zero_job(
    fake_ppt_client: tuple[ApiTestClient, FakeWorker],
) -> None:
    client, worker = fake_ppt_client

    response = client.post(RESCAN)

    assert response.status_code == 202
    wait_for_job(client.ctx.services.get(JOBS), response.json()["job"]["id"])
    [job] = worker.runs
    assert job == Job("ppt_rescan", "", WriteOrigin.HUMAN_TRIGGERED, PRIORITY_HUMAN)


def test_ppt_rescan_without_browser_headers_returns_403(
    fake_ppt_client: tuple[ApiTestClient, FakeWorker],
) -> None:
    client, worker = fake_ppt_client

    response = client.without_browser_headers("POST", RESCAN)

    assert response.status_code == 403
    assert worker.runs == []


def test_ppt_rescan_without_ppt_worker_returns_503(tmp_path: Path) -> None:
    with _client(tmp_path, [supervisor_module.install]) as client:
        response = client.post(RESCAN)

    assert response.status_code == 503
    assert _code(response) == "workers_unavailable"


def test_ppt_rescan_get_is_not_allowed(ppt_client: ApiTestClient) -> None:
    assert ppt_client.get(RESCAN).status_code == 405


# --- the slide image route ----------------------------------------------------------


def _put_slide(client: ApiTestClient, name: str, data: bytes = PNG) -> Path:
    rel = f"{SLIDE_FOLDER}/{name}"
    target = client.ctx.settings.vault_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    indexer = client.ctx.indexer
    assert indexer is not None
    indexer.refresh_paths([rel])
    return target


def _slide(client: ApiTestClient, content_hash: str, n: object) -> httpx.Response:
    return client.get(f"/api/attachments/slides/{content_hash}/{n}")


def test_slide_route_serves_two_digit_png_with_immutable_cache(
    api_client: ApiTestClient,
) -> None:
    _put_slide(api_client, "slide-07.png")

    response = _slide(api_client, CONTENT_HASH, 7)

    assert response.status_code == 200
    assert response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["cache-control"] == IMMUTABLE
    assert response.headers["content-security-policy"] == SANDBOX_CSP
    assert response.headers["etag"]


def test_slide_route_hundredth_slide_is_unpadded(api_client: ApiTestClient) -> None:
    _put_slide(api_client, "slide-100.png", PNG + b"100")

    response = _slide(api_client, CONTENT_HASH, 100)

    assert response.status_code == 200
    assert response.content == PNG + b"100"


def test_slide_route_missing_image_returns_404_slide_not_rendered(
    api_client: ApiTestClient,
) -> None:
    _put_slide(api_client, "slide-07.png")

    for n in (8, 70):
        response = _slide(api_client, CONTENT_HASH, n)
        assert response.status_code == 404
        assert _code(response) == "slide_not_rendered"


@pytest.mark.parametrize(
    ("content_hash", "n"),
    [("AB" * 32, 7), ("ab" * 31, 7), ("..", 7), (CONTENT_HASH, 0), (CONTENT_HASH, "x")],
)
def test_slide_route_rejects_malformed_address(
    api_client: ApiTestClient, content_hash: str, n: object
) -> None:
    response = _slide(api_client, content_hash, n)

    assert response.status_code in (404, 422)
    assert response.headers["content-type"].startswith("application/json")


def test_slide_route_answers_304_to_matching_etag(api_client: ApiTestClient) -> None:
    _put_slide(api_client, "slide-01.png")
    etag = _slide(api_client, CONTENT_HASH, 1).headers["etag"]

    response = api_client.get(
        f"/api/attachments/slides/{CONTENT_HASH}/1", headers={"If-None-Match": etag}
    )

    assert response.status_code == 304
    assert response.headers["cache-control"] == IMMUTABLE
