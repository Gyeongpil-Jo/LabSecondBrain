"""``/api/tables``: types, queries and presets over HTTP (docs 05 3.8)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from backend.core.note_file import UNCERTAIN
from backend.core.vault_indexer import Indexer, QueryTimeoutError
from backend.settings import build_settings
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)

NOTE_PARAMS: dict[str, dict[str, str]] = {
    "sample_lineage": {"sample": "S-261006-01"},
    "concept_backlinks": {"concept": "Raman 2D band"},
    "flake_usage": {"flake": "hBN-F12"},
    "term_backlink_runs": {"term": "Fraunhofer pattern"},
    "system_lineage": {"system": "SYS-001"},
}


def _client(
    vault_dir: Path, state_dir: Path, user_profiles_dir: Path, profile: str
) -> Iterator[ApiTestClient]:
    from backend.main import create_app

    environ = app_environ(
        vault_dir, state_dir, user_profiles_dir, ACTIVE_PROFILE=profile
    )
    with open_api_client(create_app(build_settings(environ))) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client


@pytest.fixture
def device_client(
    vault_dir: Path, state_dir: Path, user_profiles_dir: Path
) -> Iterator[ApiTestClient]:
    yield from _client(vault_dir, state_dir, user_profiles_dir, "device-lineage-eln")


@pytest.fixture
def inactive_client(
    vault_dir: Path, state_dir: Path, user_profiles_dir: Path
) -> Iterator[ApiTestClient]:
    yield from _client(vault_dir, state_dir, user_profiles_dir, "no-such-profile")


def test_types_route_lists_types_with_counts(device_client: ApiTestClient) -> None:
    response = device_client.get("/api/tables/types")
    assert response.status_code == 200
    items = {item["type"]: item for item in response.json()["items"]}
    assert items["device"] == {
        "type": "device",
        "label": {"ko": "소자", "en": "Device"},
        "profile_id": "device-lineage-eln",
        "count": 2,
    }


def test_query_route_filters_and_returns_table_result(
    device_client: ApiTestClient,
) -> None:
    response = device_client.post(
        "/api/tables/query",
        json={
            "type": "device",
            "filters": [{"field": "L", "op": "lt", "value": 500}],
            "sort": [{"field": "name", "direction": "desc"}],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"columns", "rows", "total", "truncated"}
    assert body["total"] == 1 and body["truncated"] is False
    row = body["rows"][0]
    assert row["name"] == "G-JJ-003" and row["path"] == "14_Devices/G-JJ-003.md"
    assert row["values"]["stack"] == "[[STK-A]]"
    column = next(c for c in body["columns"] if c["key"] == "L")
    assert column == {
        "key": "L",
        "type": "number",
        "label": {"ko": "길이 L", "en": "Length L"},
        "unit": "nm",
        "declared": True,
    }


def test_query_route_rows_show_uncertain_marker_and_sort_it_last(
    device_client: ApiTestClient,
) -> None:
    created = device_client.post(
        "/api/notes",
        json={
            "path": "14_Devices/G-UN-001.md",
            "text": '---\ntype: device\nL: "⟦?⟧"\nstatus: "bonded"\n---\n',
        },
    )
    assert created.status_code in (200, 201), created.json()

    response = device_client.post(
        "/api/tables/query",
        json={
            "type": "device",
            "columns": ["L"],
            "sort": [{"field": "L", "direction": "desc"}],
        },
    )

    assert response.status_code == 200
    rows = response.json()["rows"]
    assert [row["name"] for row in rows][-1] == "G-UN-001"
    assert rows[-1]["values"] == {"L": UNCERTAIN}


def test_query_route_misfitting_operator_is_422_param_invalid(
    device_client: ApiTestClient,
) -> None:
    response = device_client.post(
        "/api/tables/query",
        json={
            "type": "device",
            "filters": [{"field": "contact", "op": "gt", "value": 1}],
        },
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "param_invalid"
    assert error["details"]["field"] == "contact"


@pytest.mark.parametrize(
    "body",
    [
        {"type": "device", "limit": 0},
        {"type": "device", "limit": 5001},
        {"type": "device", "offset": -1},
        {"type": "device", "origin": "human_edit"},
        {"type": "device", "filters": [{"field": "L", "op": "in", "value": 1}]},
    ],
)
def test_query_route_rejects_malformed_bodies(
    device_client: ApiTestClient, body: dict[str, object]
) -> None:
    response = device_client.post("/api/tables/query", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_presets_route_lists_active_profile_presets(
    device_client: ApiTestClient,
) -> None:
    response = device_client.get("/api/tables/presets")
    assert response.status_code == 200
    body = response.json()
    assert body["profile_id"] == "device-lineage-eln"
    assert [item["id"] for item in body["items"]] == [
        "top_icrn_short",
        "death_causes",
        "yield_by_hbn_thickness",
        "yield_by_protocol",
        "flake_usage",
        "term_backlink_runs",
    ]


def test_every_active_preset_runs_through_the_api(
    device_client: ApiTestClient,
) -> None:
    presets = device_client.get("/api/tables/presets").json()["items"]
    for preset in presets:
        params = NOTE_PARAMS.get(preset["id"], {})
        response = device_client.post(
            f"/api/tables/presets/{preset['id']}/run", json={"params": params}
        )
        assert response.status_code == 200, (preset["id"], response.json())
        assert response.json()["kind"] == preset["kind"]
    top = device_client.post("/api/tables/presets/top_icrn_short/run", json={})
    assert top.json()["rows"][0][0] == {
        "name": "G-JJ-003",
        "path": "14_Devices/G-JJ-003.md",
    }


def test_evidence_presets_run_through_the_api(api_client: ApiTestClient) -> None:
    presets = api_client.get("/api/tables/presets").json()
    assert presets["profile_id"] == "evidence-lab"
    for preset in presets["items"]:
        params = NOTE_PARAMS.get(preset["id"], {})
        response = api_client.post(
            f"/api/tables/presets/{preset['id']}/run", json={"params": params}
        )
        assert response.status_code == 200, (preset["id"], response.json())


def test_run_unknown_preset_is_404(device_client: ApiTestClient) -> None:
    response = device_client.post("/api/tables/presets/nope/run", json={"params": {}})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "preset_not_found"


def test_run_preset_bad_param_is_422_naming_the_param(
    device_client: ApiTestClient,
) -> None:
    response = device_client.post(
        "/api/tables/presets/flake_usage/run",
        json={"params": {"flake": "G-JJ-003"}},
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "param_invalid"
    assert error["details"] == {"param": "flake"}


def test_run_preset_timeout_is_504(
    device_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def too_slow(*_: object, **__: object) -> None:
        raise QueryTimeoutError()

    monkeypatch.setattr(Indexer, "run_preset_sql", too_slow)
    response = device_client.post("/api/tables/presets/top_icrn_short/run", json={})
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "query_timeout"


def test_presets_without_active_profile_are_409(
    inactive_client: ApiTestClient,
) -> None:
    listing = inactive_client.get("/api/tables/presets")
    assert listing.status_code == 409
    assert listing.json()["error"]["code"] == "no_active_profile"
    run = inactive_client.post("/api/tables/presets/any/run", json={})
    assert run.status_code == 409
    assert inactive_client.get("/api/tables/types").status_code == 200


def test_preset_run_requires_browser_headers(device_client: ApiTestClient) -> None:
    response = device_client.without_browser_headers(
        "POST", "/api/tables/presets/top_icrn_short/run", json={}
    )
    assert response.status_code == 403
