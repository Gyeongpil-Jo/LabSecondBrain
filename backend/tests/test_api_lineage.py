"""``/api/lineage``: the lineage graph and a note's trace over HTTP (docs 05 3.9)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from backend.settings import build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)

CODEBASE = "15_Codebases/CODE-gromacs.md"
PROTOCOL = "16_Sim_Protocols/SPR-npt298-v1.md"
SYSTEM_1 = "17_Systems/SYS-001.md"
SYSTEM_2 = "17_Systems/SYS-002.md"
INPUT_1 = "18_Sim_Inputs/INP-261110-01.md"
RUN_1 = "25_Sim_Runs/SIM-261112-01.md"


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
def sim_client(
    vault_dir: Path, state_dir: Path, user_profiles_dir: Path
) -> Iterator[ApiTestClient]:
    yield from _client(vault_dir, state_dir, user_profiles_dir, BUILTIN_PROFILE_ID)


def test_graph_route_returns_lineage_graph(sim_client: ApiTestClient) -> None:
    response = sim_client.get("/api/lineage/graph")
    assert response.status_code == 200
    body = response.json()
    assert body["profile_id"] == BUILTIN_PROFILE_ID
    assert [c["type"] for c in body["columns"]][:6] == [
        "codebase",
        "sim_protocol",
        "system",
        "sim_input",
        "sim_run",
        "sim_analysis",
    ]
    assert {"source": SYSTEM_1, "target": INPUT_1, "field": "system"} in body["edges"]
    assert body["truncated"] is False and body["missing"] == []


def test_graph_route_reads_comma_lists_and_filters(
    sim_client: ApiTestClient,
) -> None:
    response = sim_client.get(
        "/api/lineage/graph",
        params={
            "types": "system,sim_run",
            "statuses": "in_use",
            "include_ppt": "false",
        },
    )
    body = response.json()
    assert sorted(node["path"] for node in body["nodes"]) == [SYSTEM_1, SYSTEM_2]
    assert body["columns"][-1]["type"] == "sim_analysis"


def test_graph_route_root_and_direction(sim_client: ApiTestClient) -> None:
    response = sim_client.get(
        "/api/lineage/graph",
        params={"root": CODEBASE, "direction": "descendants", "depth": 1},
    )
    paths = {node["path"] for node in response.json()["nodes"]}
    assert paths == {CODEBASE, SYSTEM_1, SYSTEM_2}


def test_trace_route_lists_ancestors_and_descendants(
    sim_client: ApiTestClient,
) -> None:
    response = sim_client.get("/api/lineage/trace", params={"path": SYSTEM_1})
    assert response.status_code == 200
    body = response.json()
    assert body["root"] == SYSTEM_1
    assert {CODEBASE, PROTOCOL} <= set(body["ancestors"])
    assert RUN_1 in body["descendants"]
    assert SYSTEM_2 not in body["ancestors"] + body["descendants"]
    assert {"nodes", "edges", "columns", "missing", "truncated"} <= set(body)


@pytest.mark.parametrize(
    ("url", "params"),
    [
        ("/api/lineage/graph", {"depth": 0}),
        ("/api/lineage/graph", {"depth": 11}),
        ("/api/lineage/graph", {"direction": "sideways"}),
        ("/api/lineage/trace", {}),
        ("/api/lineage/trace", {"path": SYSTEM_1, "depth": 11}),
    ],
)
def test_lineage_routes_reject_bad_query(
    sim_client: ApiTestClient, url: str, params: dict[str, object]
) -> None:
    response = sim_client.get(url, params=params)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_lineage_without_active_profile_is_409(
    vault_dir: Path, state_dir: Path, user_profiles_dir: Path
) -> None:
    for client in _client(vault_dir, state_dir, user_profiles_dir, "no-such-profile"):
        for url in ("/api/lineage/graph", f"/api/lineage/trace?path={SYSTEM_1}"):
            response = client.get(url)
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "no_active_profile"
