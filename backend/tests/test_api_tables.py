"""``/api/tables``: types, queries and presets over HTTP (docs 05 3.8)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from backend.core.note_file import UNCERTAIN
from backend.core.vault_indexer import Indexer, QueryTimeoutError
from backend.settings import build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)

NOTE_PARAMS: dict[str, dict[str, str]] = {"system_lineage": {"system": "SYS-001"}}
PRESET_IDS = ["pending_runs", "quality_overview", "walltime_by_host", "system_lineage"]
"""``query_presets`` of computational-sim, in profile order."""
TABLE_PRESET = "pending_runs"
RAW_RUN = {"name": "SIM-261112-02", "path": "25_Sim_Runs/SIM-261112-02.md"}
"""The one seeded run still waiting for analysis (no analyzer worker here)."""


@pytest.fixture
def inactive_client(
    vault_dir: Path, state_dir: Path, user_profiles_dir: Path
) -> Iterator[ApiTestClient]:
    from backend.main import create_app

    environ = app_environ(
        vault_dir, state_dir, user_profiles_dir, ACTIVE_PROFILE="no-such-profile"
    )
    with open_api_client(create_app(build_settings(environ))) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client


def test_types_route_lists_types_with_counts(api_client: ApiTestClient) -> None:
    response = api_client.get("/api/tables/types")
    assert response.status_code == 200
    items = {item["type"]: item for item in response.json()["items"]}
    assert items["sim_run"] == {
        "type": "sim_run",
        "label": {"ko": "시뮬레이션 런", "en": "Simulation run"},
        "profile_id": BUILTIN_PROFILE_ID,
        "count": 2,
    }


def test_query_route_filters_and_returns_table_result(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(
        "/api/tables/query",
        json={
            "type": "sim_run",
            "filters": [{"field": "rmsd_mean", "op": "lt", "value": 1}],
            "sort": [{"field": "name", "direction": "desc"}],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"columns", "rows", "total", "truncated"}
    assert body["total"] == 1 and body["truncated"] is False
    row = body["rows"][0]
    assert row["name"] == "SIM-261112-01"
    assert row["path"] == "25_Sim_Runs/SIM-261112-01.md"
    assert row["values"]["input"] == "[[INP-261110-01]]"
    column = next(c for c in body["columns"] if c["key"] == "rmsd_mean")
    assert column == {
        "key": "rmsd_mean",
        "type": "number",
        "label": {"ko": "평균 골격 RMSD", "en": "Mean backbone RMSD"},
        "unit": "nm",
        "declared": True,
    }


def test_query_route_rows_show_uncertain_marker_and_sort_it_last(
    api_client: ApiTestClient,
) -> None:
    created = api_client.post(
        "/api/notes",
        json={
            "path": "17_Systems/SYS-009.md",
            "text": '---\ntype: system\nn_atoms: "⟦?⟧"\nstatus: "prepared"\n---\n',
        },
    )
    assert created.status_code in (200, 201), created.json()

    response = api_client.post(
        "/api/tables/query",
        json={
            "type": "system",
            "columns": ["n_atoms"],
            "sort": [{"field": "n_atoms", "direction": "desc"}],
        },
    )

    assert response.status_code == 200
    rows = response.json()["rows"]
    assert [row["name"] for row in rows] == ["SYS-001", "SYS-002", "SYS-009"]
    assert rows[-1]["values"] == {"n_atoms": UNCERTAIN}


def test_query_route_misfitting_operator_is_422_param_invalid(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(
        "/api/tables/query",
        json={
            "type": "system",
            "filters": [{"field": "composition", "op": "gt", "value": 1}],
        },
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "param_invalid"
    assert error["details"]["field"] == "composition"


@pytest.mark.parametrize(
    "body",
    [
        {"type": "system", "limit": 0},
        {"type": "system", "limit": 5001},
        {"type": "system", "offset": -1},
        {"type": "system", "origin": "human_edit"},
        {"type": "system", "filters": [{"field": "n_atoms", "op": "in", "value": 1}]},
    ],
)
def test_query_route_rejects_malformed_bodies(
    api_client: ApiTestClient, body: dict[str, object]
) -> None:
    response = api_client.post("/api/tables/query", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_presets_route_lists_active_profile_presets(
    api_client: ApiTestClient,
) -> None:
    response = api_client.get("/api/tables/presets")
    assert response.status_code == 200
    body = response.json()
    assert body["profile_id"] == BUILTIN_PROFILE_ID
    assert [item["id"] for item in body["items"]] == PRESET_IDS


def test_every_active_preset_runs_through_the_api(
    api_client: ApiTestClient,
) -> None:
    presets = api_client.get("/api/tables/presets").json()["items"]
    for preset in presets:
        params = NOTE_PARAMS.get(preset["id"], {})
        response = api_client.post(
            f"/api/tables/presets/{preset['id']}/run", json={"params": params}
        )
        assert response.status_code == 200, (preset["id"], response.json())
        assert response.json()["kind"] == preset["kind"]
    pending = api_client.post(f"/api/tables/presets/{TABLE_PRESET}/run", json={})
    assert [row[0] for row in pending.json()["rows"]] == [RAW_RUN]


def test_run_unknown_preset_is_404(api_client: ApiTestClient) -> None:
    response = api_client.post("/api/tables/presets/nope/run", json={"params": {}})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "preset_not_found"


def test_run_preset_bad_param_is_422_naming_the_param(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(
        "/api/tables/presets/system_lineage/run",
        json={"params": {"system": "SIM-261112-01"}},
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "param_invalid"
    assert error["details"] == {"param": "system"}


def test_run_preset_timeout_is_504(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def too_slow(*_: object, **__: object) -> None:
        raise QueryTimeoutError()

    # computational-sim has no ``sql`` preset; a table preset reads through the
    # preset connection, which ``read_views`` turns into ``QueryTimeoutError``.
    monkeypatch.setattr(Indexer, "open_preset_connection", too_slow)
    response = api_client.post(f"/api/tables/presets/{TABLE_PRESET}/run", json={})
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


def test_preset_run_requires_browser_headers(api_client: ApiTestClient) -> None:
    response = api_client.without_browser_headers(
        "POST", f"/api/tables/presets/{TABLE_PRESET}/run", json={}
    )
    assert response.status_code == 403
