"""``POST /api/templates/batch/preview`` and ``POST /api/templates/batch`` (05 3.4).

The app runs on a vault seeded from ``sample_vault/`` with ``evidence-lab``
active; the service itself is covered by ``test_batch_import.py``.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from backend.tests.conftest import ApiTestClient

if TYPE_CHECKING:
    import httpx2 as httpx

PREVIEW_URL = "/api/templates/batch/preview"
COMMIT_URL = "/api/templates/batch"
DEVICE_ELN = "device-lineage-eln"
SAMPLE_CSV = b"date,material\n2026-10-06,graphene\n,hBN\n"
SAMPLE_PATHS = ["10_Samples/S-261006-03.md", "10_Samples/S-261006-04.md"]
BAD_SAMPLE_CSV = b"date,material\n2026-10-06,graphene\nyesterday,hBN\n"
BIBTEX = (
    b"@article{kim2026twist,\n"
    b"  author = {Kim, Minsu and Lee, Ji-Ho},\n"
    b"  title = {Twisted bilayer graphene},\n"
    b"  year = 2026,\n"
    b"}\n"
)


def _code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


def _activate(client: ApiTestClient, profile_id: str) -> None:
    ctx = client.ctx
    ctx.registry.set_active(profile_id)
    assert ctx.indexer is not None
    ctx.indexer.on_profiles_changed()


def _vault(client: ApiTestClient) -> Path:
    return client.ctx.vault_state.vault_path


def _git(vault: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=vault, capture_output=True, text=True, check=True
    ).stdout


def _vault_state(vault: Path) -> tuple[list[tuple[str, str]], str, str]:
    files = sorted(
        (str(path.relative_to(vault)), hashlib.sha256(path.read_bytes()).hexdigest())
        for path in vault.rglob("*")
        if path.is_file() and ".git" not in path.parts
    )
    return files, _git(vault, "rev-parse", "HEAD"), _git(vault, "status", "--porcelain")


def _preview(
    client: ApiTestClient,
    upload: bytes,
    filename: str = "rows.csv",
    **form: str,
) -> httpx.Response:
    return client.post(
        PREVIEW_URL,
        files={"file": (filename, upload, "application/octet-stream")},
        data=form,
    )


def test_batch_preview_csv_returns_preview_shape(api_client: ApiTestClient) -> None:
    response = _preview(api_client, SAMPLE_CSV, entity="sample")

    assert response.status_code == 200
    body = response.json()
    assert body["entity"] == "sample"
    assert (body["total"], body["ok"], body["errors"], body["conflicts"]) == (
        2,
        2,
        0,
        0,
    )
    assert body["ignored_columns"] == []
    assert body["job_id"]
    assert body["expires_at"]
    assert [row["path"] for row in body["rows"]] == SAMPLE_PATHS
    assert set(body["rows"][0]) == {
        "row",
        "status",
        "name",
        "path",
        "filled_keys",
        "warnings",
        "errors",
    }


def test_batch_preview_writes_nothing_to_vault(api_client: ApiTestClient) -> None:
    vault = _vault(api_client)
    before = _vault_state(vault)

    response = _preview(api_client, SAMPLE_CSV, entity="sample")

    assert response.status_code == 200
    assert _vault_state(vault) == before


def test_batch_preview_bib_extension_reads_bibtex(api_client: ApiTestClient) -> None:
    response = _preview(api_client, BIBTEX, filename="refs.bib")

    assert response.status_code == 200
    body = response.json()
    assert body["entity"] == "literature_import"
    assert body["rows"][0]["name"] == "@kim2026twist.import"


def test_batch_commit_creates_rows_in_one_batch(api_client: ApiTestClient) -> None:
    vault = _vault(api_client)
    job_id = _preview(api_client, SAMPLE_CSV, entity="sample").json()["job_id"]
    head = _git(vault, "rev-parse", "HEAD")

    response = api_client.post(COMMIT_URL, json={"job_id": job_id})

    assert response.status_code == 200
    body = response.json()
    assert body["created"] == SAMPLE_PATHS
    assert body["skipped"] == []
    assert body["batch_id"] in _git(vault, "log", "-1", "--format=%s")
    assert _git(vault, "rev-list", "--count", f"{head.strip()}..HEAD").strip() == "1"
    for path in SAMPLE_PATHS:
        assert (vault / path).is_file()


def test_batch_commit_unknown_job_is_import_expired(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(COMMIT_URL, json={"job_id": "20261006T090000-abcdef"})

    assert response.status_code == 404
    assert _code(response) == "import_expired"


def test_batch_commit_with_error_rows_needs_skip_invalid(
    api_client: ApiTestClient,
) -> None:
    job_id = _preview(api_client, BAD_SAMPLE_CSV, entity="sample").json()["job_id"]

    refused = api_client.post(COMMIT_URL, json={"job_id": job_id})
    accepted = api_client.post(
        COMMIT_URL, json={"job_id": job_id, "skip_invalid": True}
    )

    assert refused.status_code == 422
    assert _code(refused) == "batch_has_errors"
    assert accepted.status_code == 200
    assert accepted.json()["created"] == ["10_Samples/S-261006-03.md"]
    assert accepted.json()["skipped"] == [{"row": 2, "code": "bad_date"}]


def test_batch_commit_origin_in_body_is_validation_error(
    api_client: ApiTestClient,
) -> None:
    job_id = _preview(api_client, SAMPLE_CSV, entity="sample").json()["job_id"]

    response = api_client.post(COMMIT_URL, json={"job_id": job_id, "origin": "agent"})

    assert response.status_code == 422
    assert _code(response) == "validation_error"


def test_batch_preview_human_entity_is_not_importable(
    api_client: ApiTestClient,
) -> None:
    response = _preview(api_client, b"title\nA project\n", entity="project")

    assert response.status_code == 422
    assert _code(response) == "entity_not_importable"


def test_batch_preview_two_columns_for_one_field_is_duplicate_column(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    response = _preview(api_client, b"material,Material\nhBN,Gr\n", entity="flake")

    assert response.status_code == 422
    assert _code(response) == "duplicate_column"


def test_batch_preview_column_map_form_field_is_applied(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)
    column_map = json.dumps({"stuff": "material", "junk": None})

    response = _preview(
        api_client, b"stuff,junk\nhBN,x\n", entity="flake", column_map=column_map
    )

    assert response.status_code == 200
    assert response.json()["ignored_columns"] == ["junk"]
    assert response.json()["rows"][0]["name"] == "hBN-F16"


def test_batch_preview_bad_column_map_is_param_invalid(
    api_client: ApiTestClient,
) -> None:
    response = _preview(api_client, SAMPLE_CSV, entity="sample", column_map="[1]")

    assert response.status_code == 422
    assert _code(response) == "param_invalid"


def test_batch_preview_unknown_extension_without_format_is_param_invalid(
    api_client: ApiTestClient,
) -> None:
    response = _preview(api_client, SAMPLE_CSV, filename="rows.txt", entity="sample")

    assert response.status_code == 422
    assert _code(response) == "param_invalid"


def test_batch_preview_format_field_overrides_extension(
    api_client: ApiTestClient,
) -> None:
    response = _preview(
        api_client, SAMPLE_CSV, filename="rows.txt", entity="sample", format="csv"
    )

    assert response.status_code == 200
    assert response.json()["ok"] == 2
