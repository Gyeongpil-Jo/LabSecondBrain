"""Canvas routes (docs 05 3.10 and chapter 5) over the seeded sample vault.

The export tests run against the real ``LineageService`` over the sample vault;
the refusal tests hand the route a fixed graph through ``get_lineage_source``.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest
from fastapi import FastAPI

from backend.api.canvas import LineageFilterBody, _references, get_lineage_source
from backend.core.jsoncanvas import dumps_canvas, find_violations, loads_canvas
from backend.core.lineage_service import (
    GraphEdge,
    LineageFilter,
    LineageGraph,
    LineageNode,
)
from backend.tests.conftest import BUILTIN_PROFILE_ID, ApiTestClient

if TYPE_CHECKING:
    import httpx2 as httpx

CANVAS: Final = "90_Dashboards/Simulation lineage.canvas"
NEW_CANVAS: Final = "90_Dashboards/New board.canvas"
NOTE: Final = "16_Sim_Protocols/SPR-npt298-v1.md"
SYS_001_NODE: Final = "707356f4dfc15d95"
"""Id of the ``17_Systems/SYS-001.md`` node in the sample lineage canvas."""
SYS_001_X: Final = 880
SYS_002_NODE: Final = "ca2f46d8b3f55506"
RUN_NODE: Final = "97c53094e0654fc3"
FROZEN_EXPORT: Final = "90_Dashboards/Lineage_20261006-090000.canvas"
SECRET_NAME: Final = "outside-secret-7f3a.md"

SERVER_COLUMN_STEP: Final = 440
SERVER_ROW_STEP: Final = 180
SERVER_SIZE: Final = (320, 140)
NODE_ID_CHARS: Final = 16
LINEAR_TIME_LIMIT_S: Final = 1.0


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def etag(data: bytes) -> str:
    return f'"{sha(data)}"'


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def details(response: httpx.Response) -> dict[str, Any]:
    value = response.json()["error"]["details"]
    assert isinstance(value, dict)
    return value


def vault(client: ApiTestClient) -> Path:
    return client.ctx.settings.vault_path


def write_raw(client: ApiTestClient, rel: str, data: bytes) -> None:
    """A change made outside the app (Obsidian, an editor on the host)."""
    target = vault(client) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def read_raw(client: ApiTestClient, rel: str) -> bytes:
    return (vault(client) / rel).read_bytes()


def get_canvas(client: ApiTestClient, rel: str) -> httpx.Response:
    return client.get("/api/canvas/file", params={"path": rel})


def put_canvas(
    client: ApiTestClient,
    rel: str,
    document: object,
    *,
    if_match: str | None,
) -> httpx.Response:
    headers = {"If-Match": if_match} if if_match is not None else {}
    return client.put(
        "/api/canvas/file",
        params={"path": rel},
        json={"document": document},
        headers=headers,
    )


def file_node(node_id: str, file: str, x: int = 0) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": "file",
        "file": file,
        "x": x,
        "y": 0,
        "width": 200,
        "height": 100,
    }


def node_by_id(document: Mapping[str, Any], node_id: str) -> dict[str, Any]:
    return next(node for node in document["nodes"] if node["id"] == node_id)


def records_for(client: ApiTestClient, rel: str) -> list[Any]:
    audit = client.ctx.audit
    assert audit is not None
    return [record for record in audit.tail(1000) if record.path == rel]


# --- "never opened": every open() of the outside file is recorded --------------------

_OPENED_NAMES: list[str] = []
_HOOK_INSTALLED: list[bool] = []


def _record_open(event: str, args: tuple[Any, ...]) -> None:
    if event != "open" or not args:
        return
    target = args[0]
    if isinstance(target, str | bytes | os.PathLike):
        name = os.fsdecode(os.fspath(target))
        if name.endswith(SECRET_NAME):
            _OPENED_NAMES.append(name)


@pytest.fixture
def opened_secrets() -> Iterator[list[str]]:
    """Names of files called ``SECRET_NAME`` that were opened during the test."""
    if not _HOOK_INSTALLED:
        sys.addaudithook(_record_open)
        _HOOK_INSTALLED.append(True)
    _OPENED_NAMES.clear()
    yield _OPENED_NAMES
    _OPENED_NAMES.clear()


# --- list (05 3.10) -------------------------------------------------------------------


def test_canvas_list_returns_every_canvas_with_sha256(
    api_client: ApiTestClient,
) -> None:
    response = api_client.get("/api/canvas")

    assert response.status_code == 200
    items = {item["path"]: item for item in response.json()["items"]}
    item = items[CANVAS]
    data = read_raw(api_client, CANVAS)
    assert item["sha256"] == sha(data)
    assert item["size"] == len(data)
    assert item["name"] == "Simulation lineage.canvas"
    assert set(item) == {"path", "name", "mtime", "size", "sha256"}
    assert all(path.endswith(".canvas") for path in items)


# --- read (05 3.10, 5.1) --------------------------------------------------------------


def test_read_canvas_returns_document_etag_and_resolved_files(
    api_client: ApiTestClient,
) -> None:
    data = read_raw(api_client, CANVAS)

    response = get_canvas(api_client, CANVAS)

    assert response.status_code == 200
    assert response.headers["etag"] == etag(data)
    body = response.json()
    assert set(body) == {"path", "sha256", "mtime", "document", "warnings", "files"}
    assert body["path"] == CANVAS
    assert body["sha256"] == sha(data)
    assert body["document"] == loads_canvas(data)
    assert list(body["document"]) == list(loads_canvas(data))
    assert body["warnings"] == []
    note = body["files"][NOTE]
    assert note["path"] == NOTE
    assert note["kind"] == "note"
    assert note["type"] == "sim_protocol"


def test_read_file_node_outside_vault_is_missing_and_not_opened(
    api_client: ApiTestClient, tmp_path: Path, opened_secrets: list[str]
) -> None:
    secret = tmp_path / SECRET_NAME
    secret.write_text("# not for the canvas\n", encoding="utf-8")
    os.symlink(secret, vault(api_client) / "90_Dashboards" / SECRET_NAME)
    references = [
        f"../{SECRET_NAME}",
        str(secret),
        f"90_Dashboards/{SECRET_NAME}",
        f".obsidian/{SECRET_NAME}",
        "00_Inbox/never-written.md",
    ]
    nodes = [file_node(f"n{i}", ref, x=i * 300) for i, ref in enumerate(references)]
    nodes.append(
        {
            "id": "g",
            "type": "group",
            "x": 0,
            "y": 300,
            "width": 400,
            "height": 200,
            "background": f"../../{SECRET_NAME}",
        }
    )
    document = {"nodes": nodes, "edges": []}
    write_raw(api_client, "90_Dashboards/Outside.canvas", json.dumps(document).encode())
    opened_secrets.clear()

    response = get_canvas(api_client, "90_Dashboards/Outside.canvas")

    assert response.status_code == 200
    files = response.json()["files"]
    assert set(files) == {*references, f"../../{SECRET_NAME}"}
    for entry in files.values():
        assert entry == {"path": None, "kind": "missing", "title": None, "type": None}
    assert opened_secrets == []


def test_read_canvas_with_duplicate_key_returns_422_canvas_unreadable(
    api_client: ApiTestClient,
) -> None:
    write_raw(api_client, "90_Dashboards/Broken.canvas", b'{"nodes":[],"nodes":[]}')

    response = get_canvas(api_client, "90_Dashboards/Broken.canvas")

    assert response.status_code == 422
    assert code(response) == "canvas_unreadable"
    assert details(response) == {"reason": "duplicate_key"}


def test_read_canvas_that_is_not_json_returns_422_canvas_unreadable(
    api_client: ApiTestClient,
) -> None:
    write_raw(api_client, "90_Dashboards/Broken.canvas", b"{nodes: oops")

    response = get_canvas(api_client, "90_Dashboards/Broken.canvas")

    assert response.status_code == 422
    assert details(response) == {"reason": "not_json"}


def test_read_canvas_deeply_nested_value_is_canvas_unreadable(
    api_client: ApiTestClient,
) -> None:
    depth = 100_000
    data = b'{"nodes":[{"id":"a","x":' + b"[" * depth + b"]" * depth + b"}]}"
    write_raw(api_client, "90_Dashboards/Deep.canvas", data)

    response = get_canvas(api_client, "90_Dashboards/Deep.canvas")

    assert response.status_code == 422
    assert code(response) == "canvas_unreadable"
    assert details(response) == {"reason": "not_json"}


def test_references_many_file_nodes_is_linear() -> None:
    count = 100_000
    files = [f"25_Sim_Runs/SIM-{number:06d}.md" for number in range(count)]
    nodes = [file_node(f"n{number}", file) for number, file in enumerate(files)]
    nodes.append(file_node("again", files[0]))

    started = time.perf_counter()
    found = _references({"nodes": nodes, "edges": []})
    elapsed = time.perf_counter() - started

    assert found == files
    assert elapsed < LINEAR_TIME_LIMIT_S


def test_read_empty_canvas_file_is_an_empty_document(
    api_client: ApiTestClient,
) -> None:
    write_raw(api_client, "90_Dashboards/Empty.canvas", b"  \n")

    response = get_canvas(api_client, "90_Dashboards/Empty.canvas")

    assert response.status_code == 200
    assert response.json()["document"] == {}


def test_read_missing_canvas_returns_404_path_not_found(
    api_client: ApiTestClient,
) -> None:
    response = get_canvas(api_client, "90_Dashboards/Nothing here.canvas")

    assert response.status_code == 404
    assert code(response) == "path_not_found"


def test_read_note_path_as_canvas_returns_422(api_client: ApiTestClient) -> None:
    response = get_canvas(api_client, NOTE)

    assert response.status_code == 422
    assert code(response) == "validation_error"


def test_read_canvas_path_with_traversal_returns_400(
    api_client: ApiTestClient,
) -> None:
    response = get_canvas(api_client, "../outside.canvas")

    assert response.status_code == 400
    assert code(response) == "path_traversal"


# --- save (05 5.3) --------------------------------------------------------------------


def test_save_moved_node_writes_through_writer_and_returns_new_etag(
    api_client: ApiTestClient,
) -> None:
    before = read_raw(api_client, CANVAS)
    document = loads_canvas(before)
    node_by_id(document, RUN_NODE)["x"] = 420

    response = put_canvas(api_client, CANVAS, document, if_match=etag(before))

    assert response.status_code == 200
    after = read_raw(api_client, CANVAS)
    body = response.json()
    assert set(body) == {"path", "sha256", "mtime", "changed", "warnings"}
    assert body["changed"] is True
    assert body["sha256"] == sha(after)
    assert response.headers["etag"] == etag(after)
    assert after.decode() == dumps_canvas(document)
    origins = {record.origin_detail for record in records_for(api_client, CANVAS)}
    assert "api:canvas.save" in origins


def test_save_noop_after_browser_roundtrip_writes_nothing(
    api_client: ApiTestClient,
) -> None:
    before = read_raw(api_client, CANVAS)
    document = loads_canvas(before)
    reordered = {
        "edges": document["edges"],
        "nodes": [dict(reversed(list(node.items()))) for node in document["nodes"]],
    }
    assert node_by_id(reordered, SYS_001_NODE)["x"] == SYS_001_X
    node_by_id(reordered, SYS_001_NODE)["x"] = float(SYS_001_X)

    response = put_canvas(api_client, CANVAS, reordered, if_match=etag(before))

    assert response.status_code == 200
    assert response.json()["changed"] is False
    assert response.json()["sha256"] == sha(before)
    assert read_raw(api_client, CANVAS) == before


def test_save_stale_if_match_returns_409_with_current_document(
    api_client: ApiTestClient,
) -> None:
    before = read_raw(api_client, CANVAS)
    document = loads_canvas(before)
    elsewhere = loads_canvas(before)
    node_by_id(elsewhere, SYS_002_NODE)["y"] = 140
    changed_on_disk = dumps_canvas(elsewhere).encode()
    write_raw(api_client, CANVAS, changed_on_disk)
    node_by_id(document, RUN_NODE)["x"] = 420

    response = put_canvas(api_client, CANVAS, document, if_match=etag(before))

    assert response.status_code == 409
    assert code(response) == "write_conflict"
    assert details(response) == {
        "path": CANVAS,
        "expected_sha256": sha(before),
        "actual_sha256": sha(changed_on_disk),
        "actual_mtime": details(response)["actual_mtime"],
        "current": {"sha256": sha(changed_on_disk), "document": elsewhere},
    }
    assert isinstance(details(response)["actual_mtime"], str)
    assert read_raw(api_client, CANVAS) == changed_on_disk


def test_save_of_vanished_canvas_returns_409_with_null_current(
    api_client: ApiTestClient,
) -> None:
    before = read_raw(api_client, CANVAS)
    (vault(api_client) / CANVAS).unlink()

    response = put_canvas(
        api_client, CANVAS, loads_canvas(before), if_match=etag(before)
    )

    assert response.status_code == 409
    assert code(response) == "write_conflict"
    assert details(response)["actual_sha256"] is None
    assert details(response)["current"] is None


def test_save_new_violation_rejected_and_preexisting_violation_carried(
    api_client: ApiTestClient,
) -> None:
    unknown = {"id": "u", "type": "plugin-widget", "x": 0, "y": 0}
    on_disk = {"nodes": [unknown, file_node("a", NOTE)], "edges": []}
    rel = "90_Dashboards/Plugin board.canvas"
    write_raw(api_client, rel, dumps_canvas(on_disk).encode())
    current = read_raw(api_client, rel)

    bad = loads_canvas(current)
    node_by_id(bad, "a")["width"] = 0
    refused = put_canvas(api_client, rel, bad, if_match=etag(current))

    assert refused.status_code == 422
    assert code(refused) == "canvas_invalid"
    violations = details(refused)["violations"]
    assert [(v["code"], v["element_id"]) for v in violations] == [
        ("non_positive_size", "a")
    ]
    assert read_raw(api_client, rel) == current

    moved = loads_canvas(current)
    node_by_id(moved, "a")["x"] = 300
    node_by_id(moved, "u")["x"] = 50
    accepted = put_canvas(api_client, rel, moved, if_match=etag(current))

    assert accepted.status_code == 200
    assert accepted.json()["changed"] is True
    warnings = accepted.json()["warnings"]
    assert warnings and {w["element_id"] for w in warnings} == {"u"}
    assert set(warnings[0]) == {
        "code",
        "scope",
        "element_id",
        "key",
        "value",
        "message",
    }


def test_save_without_if_match_returns_428(api_client: ApiTestClient) -> None:
    document = loads_canvas(read_raw(api_client, CANVAS))

    response = put_canvas(api_client, CANVAS, document, if_match=None)

    assert response.status_code == 428
    assert code(response) == "precondition_required"


def test_save_with_weak_if_match_returns_400(api_client: ApiTestClient) -> None:
    data = read_raw(api_client, CANVAS)

    response = put_canvas(
        api_client, CANVAS, loads_canvas(data), if_match="W/" + etag(data)
    )

    assert response.status_code == 400
    assert code(response) == "invalid_if_match"


def test_save_over_unreadable_canvas_returns_422_canvas_unreadable(
    api_client: ApiTestClient,
) -> None:
    rel = "90_Dashboards/Broken.canvas"
    write_raw(api_client, rel, b'{"nodes": [NaN]}')
    data = read_raw(api_client, rel)

    response = put_canvas(api_client, rel, {"nodes": []}, if_match=etag(data))

    assert response.status_code == 422
    assert code(response) == "canvas_unreadable"
    assert read_raw(api_client, rel) == data


def test_save_with_non_finite_number_returns_422_canvas_invalid(
    api_client: ApiTestClient,
) -> None:
    data = read_raw(api_client, CANVAS)
    document = loads_canvas(data)
    document["zoom"] = float("nan")
    body = json.dumps({"document": document})  # Python writes NaN; httpx refuses

    response = api_client.put(
        "/api/canvas/file",
        params={"path": CANVAS},
        content=body.encode(),
        headers={"If-Match": etag(data), "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert code(response) == "canvas_invalid"
    assert read_raw(api_client, CANVAS) == data


def test_save_body_with_origin_key_returns_422(api_client: ApiTestClient) -> None:
    data = read_raw(api_client, CANVAS)

    response = api_client.put(
        "/api/canvas/file",
        params={"path": CANVAS},
        json={"document": loads_canvas(data), "origin": "agent"},
        headers={"If-Match": etag(data)},
    )

    assert response.status_code == 422
    assert code(response) == "validation_error"


# --- create (05 3.10, 5.2) ------------------------------------------------------------


def test_create_canvas_returns_201_and_writes_serialised_document(
    api_client: ApiTestClient,
) -> None:
    document = {"nodes": [file_node("a", NOTE)], "edges": []}

    response = api_client.post(
        "/api/canvas", json={"path": NEW_CANVAS, "document": document}
    )

    assert response.status_code == 201
    data = read_raw(api_client, NEW_CANVAS)
    assert data.decode() == dumps_canvas(document)
    body = response.json()
    assert body["path"] == NEW_CANVAS
    assert body["sha256"] == sha(data)
    assert body["changed"] is True
    assert body["warnings"] == []
    assert response.headers["etag"] == etag(data)
    origins = {r.origin_detail for r in records_for(api_client, NEW_CANVAS)}
    assert origins == {"api:canvas.create"}


def test_create_canvas_without_document_writes_empty_document(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post("/api/canvas", json={"path": NEW_CANVAS})

    assert response.status_code == 201
    assert read_raw(api_client, NEW_CANVAS) == b"{}"


def test_create_existing_canvas_returns_409_note_exists(
    api_client: ApiTestClient,
) -> None:
    before = read_raw(api_client, CANVAS)

    response = api_client.post("/api/canvas", json={"path": CANVAS, "document": {}})

    assert response.status_code == 409
    assert code(response) == "note_exists"
    assert details(response) == {"path": CANVAS}
    assert read_raw(api_client, CANVAS) == before


def test_create_canvas_with_violation_returns_422_with_violations(
    api_client: ApiTestClient,
) -> None:
    edge = {"id": "e", "fromNode": "a", "toNode": "missing"}
    document = {"nodes": [file_node("a", NOTE)], "edges": [edge]}

    response = api_client.post(
        "/api/canvas", json={"path": NEW_CANVAS, "document": document}
    )

    assert response.status_code == 422
    assert code(response) == "canvas_invalid"
    assert [v["code"] for v in details(response)["violations"]] == ["dangling_edge"]
    assert not (vault(api_client) / NEW_CANVAS).exists()


def test_create_note_path_as_canvas_returns_422(api_client: ApiTestClient) -> None:
    response = api_client.post("/api/canvas", json={"path": "00_Inbox/x.md"})

    assert response.status_code == 422
    assert code(response) == "validation_error"
    assert not (vault(api_client) / "00_Inbox/x.md").exists()


def test_create_canvas_in_projects_folder_is_allowed_for_human_edit(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post("/api/canvas", json={"path": "70_Projects/Map.canvas"})

    assert response.status_code == 201


# --- export of a lineage (05 5.4) -----------------------------------------------------


def run(index: int, *, color: str | None = None) -> LineageNode:
    return LineageNode(
        path=f"25_Sim_Runs/R{index}.md",
        name=f"R{index}",
        type="sim_run",
        title=f"R{index}",
        status=None,
        color=color,
        column=0,
    )


def fake_graph(
    nodes: list[LineageNode],
    edges: tuple[GraphEdge, ...] = (),
    *,
    truncated: bool = False,
) -> LineageGraph:
    return LineageGraph(
        profile_id=BUILTIN_PROFILE_ID,
        columns=(),
        nodes=tuple(nodes),
        edges=edges,
        missing=(),
        truncated=truncated,
    )


Override = tuple[Callable[[LineageGraph], None], list[LineageFilter]]


@pytest.fixture
def lineage_override(
    api_client: ApiTestClient,
) -> Iterator[Override]:
    """Replace the lineage source with a fixed graph; filters asked are recorded."""
    app = api_client.app
    assert isinstance(app, FastAPI)
    asked: list[LineageFilter] = []

    def install(graph: LineageGraph) -> None:
        def answer(query: LineageFilterBody) -> LineageGraph:
            asked.append(query.to_filter())
            return graph

        def source() -> Callable[[LineageFilterBody], LineageGraph]:
            return answer

        app.dependency_overrides[get_lineage_source] = source

    yield install, asked
    app.dependency_overrides.clear()


def export(client: ApiTestClient, **body: object) -> httpx.Response:
    payload: dict[str, object] = {"filter": {}}
    payload.update(body)
    return client.post("/api/canvas/export-lineage", json=payload)


def test_export_lineage_truncated_graph_returns_422_lineage_too_large(
    api_client: ApiTestClient, lineage_override: Override
) -> None:
    lineage_override[0](fake_graph([run(1), run(2)], truncated=True))

    response = export(api_client)

    assert response.status_code == 422
    assert code(response) == "lineage_too_large"
    assert not (vault(api_client) / FROZEN_EXPORT).exists()


def test_export_lineage_without_nodes_returns_422_lineage_empty(
    api_client: ApiTestClient, lineage_override: Override
) -> None:
    lineage_override[0](fake_graph([]))

    response = export(api_client)

    assert response.status_code == 422
    assert code(response) == "lineage_empty"


def test_export_lineage_existing_path_returns_409(
    api_client: ApiTestClient, lineage_override: Override
) -> None:
    lineage_override[0](fake_graph([run(1), run(2)]))
    before = read_raw(api_client, CANVAS)

    response = export(api_client, path=CANVAS)

    assert response.status_code == 409
    assert code(response) == "note_exists"
    assert read_raw(api_client, CANVAS) == before


def test_export_lineage_to_note_path_returns_422(
    api_client: ApiTestClient, lineage_override: Override
) -> None:
    lineage_override[0](fake_graph([run(1), run(2)]))

    response = export(api_client, path="90_Dashboards/Lineage.md")

    assert response.status_code == 422
    assert code(response) == "validation_error"


def test_export_lineage_filter_rejects_unknown_keys_and_bad_depth(
    api_client: ApiTestClient, lineage_override: Override
) -> None:
    lineage_override[0](fake_graph([run(1), run(2)]))

    unknown = export(api_client, filter={"color": "1"})
    too_deep = export(api_client, filter={"depth": 11})

    assert (unknown.status_code, too_deep.status_code) == (422, 422)


def test_export_lineage_passes_the_filter_to_the_lineage_service(
    api_client: ApiTestClient, lineage_override: Override
) -> None:
    install, asked = lineage_override
    install(fake_graph([run(1)]))
    query = {"types": ["system", "sim_run"], "q": "S", "depth": 3, "include_ppt": False}

    response = export(api_client, filter=query)

    assert response.status_code == 201, response.text
    assert asked == [
        LineageFilter(types=("system", "sim_run"), q="S", depth=3, include_ppt=False)
    ]


def test_export_lineage_writes_file_nodes_colours_and_labelled_edges(
    api_client: ApiTestClient, lineage_override: Override
) -> None:
    parent, child = run(1, color="4"), run(2)
    edge = GraphEdge(source=parent.path, target=child.path, field="parent")
    lineage_override[0](fake_graph([parent, child], (edge,)))

    response = export(api_client, path="90_Dashboards/Two.canvas")

    assert response.status_code == 201, response.text
    data = read_raw(api_client, "90_Dashboards/Two.canvas")
    body = response.json()
    assert (body["nodes"], body["edges"], body["changed"]) == (2, 1, True)
    assert body["sha256"] == sha(data)
    assert response.headers["etag"] == etag(data)
    document = loads_canvas(data)
    first, second = document["nodes"]
    assert list(first) == ["id", "type", "file", "x", "y", "width", "height", "color"]
    assert (first["file"], first["color"]) == (parent.path, "4")
    assert "color" not in second
    [written] = document["edges"]
    assert (written["fromNode"], written["toNode"]) == (first["id"], second["id"])
    assert written["label"] == "parent"
    origins = {
        r.origin_detail for r in records_for(api_client, "90_Dashboards/Two.canvas")
    }
    assert origins == {"api:canvas.export_lineage"}


def expected_node_id(path: str) -> str:
    return hashlib.sha256(f"node\n{path}".encode()).hexdigest()[:NODE_ID_CHARS]


def test_export_lineage_is_schema_valid_with_deterministic_ids(
    api_client: ApiTestClient,
) -> None:
    first = export(api_client)
    second = export(api_client, path="90_Dashboards/Again.canvas")

    assert first.status_code == 201, first.text
    assert second.status_code == 201
    assert first.json()["path"] == FROZEN_EXPORT
    one = loads_canvas(read_raw(api_client, FROZEN_EXPORT))
    two = loads_canvas(read_raw(api_client, "90_Dashboards/Again.canvas"))
    assert find_violations(one) == []
    assert one == two
    assert first.json()["nodes"] == len(one["nodes"]) > 0
    assert first.json()["edges"] == len(one["edges"])
    for node in one["nodes"]:
        assert node["type"] == "file"
        assert node["id"] == expected_node_id(node["file"])
    for edge in one["edges"]:
        assert (edge["fromSide"], edge["toSide"]) == ("right", "left")
        assert "toEnd" not in edge


def test_export_lineage_uses_given_positions_or_falls_back_entirely(
    api_client: ApiTestClient,
) -> None:
    server = export(api_client, path="90_Dashboards/Server.canvas")
    assert server.status_code == 201, server.text
    laid_out = loads_canvas(read_raw(api_client, "90_Dashboards/Server.canvas"))
    paths = [node["file"] for node in laid_out["nodes"]]
    for node in laid_out["nodes"]:
        assert (node["width"], node["height"]) == SERVER_SIZE
        assert node["x"] % SERVER_COLUMN_STEP == 0
        assert node["y"] % SERVER_ROW_STEP == 0
    given = {path: {"x": 10.4 + i, "y": -3.6} for i, path in enumerate(paths)}

    placed = export(api_client, path="90_Dashboards/Given.canvas", positions=given)
    partial = dict(list(given.items())[1:])
    fallback = export(
        api_client, path="90_Dashboards/Partial.canvas", positions=partial
    )

    assert (placed.status_code, fallback.status_code) == (201, 201)
    used = loads_canvas(read_raw(api_client, "90_Dashboards/Given.canvas"))
    for node in used["nodes"]:
        box = given[node["file"]]
        assert (node["x"], node["y"]) == (round(box["x"]), round(box["y"]))
    assert loads_canvas(read_raw(api_client, "90_Dashboards/Partial.canvas")) == (
        laid_out
    )
