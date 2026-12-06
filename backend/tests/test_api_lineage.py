"""``/api/lineage``: the lineage graph and a note's trace over HTTP (docs 05 3.9)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from backend.settings import build_settings
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)

DEVICE_JJ = "14_Devices/G-JJ-003.md"
STACK_A = "13_Stacks/STK-A.md"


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


def test_graph_route_returns_lineage_graph(device_client: ApiTestClient) -> None:
    response = device_client.get("/api/lineage/graph")
    assert response.status_code == 200
    body = response.json()
    assert body["profile_id"] == "device-lineage-eln"
    assert [c["type"] for c in body["columns"]][:6] == [
        "protocol",
        "flake",
        "stack",
        "device",
        "cooldown",
        "run",
    ]
    assert {"source": STACK_A, "target": DEVICE_JJ, "field": "stack"} in body["edges"]
    assert body["truncated"] is False and body["missing"] == []


def test_graph_route_reads_comma_lists_and_filters(
    device_client: ApiTestClient,
) -> None:
    response = device_client.get(
        "/api/lineage/graph",
        params={"types": "stack,device", "statuses": "dead", "include_ppt": "false"},
    )
    body = response.json()
    assert [node["path"] for node in body["nodes"]] == [DEVICE_JJ]
    assert body["columns"][-1]["type"] == "run"


def test_graph_route_root_and_direction(device_client: ApiTestClient) -> None:
    response = device_client.get(
        "/api/lineage/graph",
        params={"root": STACK_A, "direction": "descendants", "depth": 1},
    )
    paths = {node["path"] for node in response.json()["nodes"]}
    assert paths == {STACK_A, DEVICE_JJ, "14_Devices/G-SQ-001.md"}


def test_trace_route_lists_ancestors_and_descendants(
    device_client: ApiTestClient,
) -> None:
    response = device_client.get("/api/lineage/trace", params={"path": DEVICE_JJ})
    assert response.status_code == 200
    body = response.json()
    assert body["root"] == DEVICE_JJ
    assert STACK_A in body["ancestors"]
    assert "22_Runs/2026-10-26 R01 G-JJ-003 gate sweep.md" in body["descendants"]
    assert {"nodes", "edges", "columns", "missing", "truncated"} <= set(body)


@pytest.mark.parametrize(
    ("url", "params"),
    [
        ("/api/lineage/graph", {"depth": 0}),
        ("/api/lineage/graph", {"depth": 11}),
        ("/api/lineage/graph", {"direction": "sideways"}),
        ("/api/lineage/trace", {}),
        ("/api/lineage/trace", {"path": DEVICE_JJ, "depth": 11}),
    ],
)
def test_lineage_routes_reject_bad_query(
    device_client: ApiTestClient, url: str, params: dict[str, object]
) -> None:
    response = device_client.get(url, params=params)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_lineage_without_active_profile_is_409(
    vault_dir: Path, state_dir: Path, user_profiles_dir: Path
) -> None:
    for client in _client(vault_dir, state_dir, user_profiles_dir, "no-such-profile"):
        for url in ("/api/lineage/graph", f"/api/lineage/trace?path={DEVICE_JJ}"):
            response = client.get(url)
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "no_active_profile"
