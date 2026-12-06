"""Exporting a lineage graph as a new canvas (docs 05 5.4): ``build_lineage_canvas``."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from backend.core.jsoncanvas import (
    LINEAGE_COLUMN_SPACING,
    LINEAGE_NODE_HEIGHT,
    LINEAGE_NODE_WIDTH,
    LINEAGE_ROW_SPACING,
    SCHEMA_PATH,
    Box,
    build_lineage_canvas,
    dumps_canvas,
    find_violations,
    loads_canvas,
)
from backend.core.lineage_service import (
    GraphEdge,
    LineageColumn,
    LineageGraph,
    LineageNode,
    LineageService,
    MissingParent,
)
from backend.core.profile_loader import ProfileRegistry
from backend.core.vault_indexer import Indexer

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_VAULT = REPO_ROOT / "sample_vault"
PROFILES_DIR = REPO_ROOT / "profiles"

ID_HEX_CHARS = 16


def _id(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:ID_HEX_CHARS]


def node(path: str, column: int, color: str | None = None) -> LineageNode:
    name = path.rsplit("/", 1)[-1].removesuffix(".md")
    return LineageNode(path, name, "t", name, None, color, column)


def graph_of(
    nodes: list[LineageNode],
    edges: list[GraphEdge],
    missing: tuple[MissingParent, ...] = (),
) -> LineageGraph:
    columns = (LineageColumn("t", {"ko": "t", "en": "t"}),)
    return LineageGraph("p", columns, tuple(nodes), tuple(edges), missing, False)


SMALL = graph_of(
    [
        node("b/Beta.md", 1, "4"),
        node("a/alpha.md", 0),
        node("b/Alpha.md", 1),
        node("a/Zeta.md", 0, "1"),
    ],
    [
        GraphEdge("a/alpha.md", "b/Beta.md", "parent"),
        GraphEdge("a/Zeta.md", "b/Alpha.md", "parent"),
    ],
)


def schema_errors(document: dict[str, object]) -> list[str]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return [e.message for e in Draft202012Validator(schema).iter_errors(document)]


@pytest.fixture(scope="module")
def seed_graph(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LineageGraph]:
    base = tmp_path_factory.mktemp("lineage-canvas")
    shutil.copytree(SAMPLE_VAULT, base / "vault")
    for folder in ("user", "state", "index"):
        (base / folder).mkdir()
    registry = ProfileRegistry(
        PROFILES_DIR,
        base / "user",
        base / "state",
        active_profile="device-lineage-eln",
        knap=None,
    )
    index = Indexer(base / "vault", base / "index", registry)
    index.open()
    index.build()
    yield LineageService(index, registry).graph()
    index.close()


def test_export_lineage_is_schema_valid_with_deterministic_ids(
    seed_graph: LineageGraph,
) -> None:
    document = build_lineage_canvas(seed_graph, None)
    assert schema_errors(document) == []
    assert find_violations(document) == []
    assert len(document["nodes"]) == len(seed_graph.nodes)
    assert len(document["edges"]) == len(seed_graph.edges)
    again = build_lineage_canvas(seed_graph, None)
    assert dumps_canvas(again) == dumps_canvas(document)
    first = document["nodes"][0]
    assert first["id"] == _id("node\n" + first["file"])
    edge = seed_graph.edges[0]
    assert document["edges"][0]["id"] == _id(
        f"edge\n{edge.source}\n{edge.field}\n{edge.target}"
    )
    assert loads_canvas(dumps_canvas(document).encode()) == document


def test_export_lineage_uses_given_positions_or_falls_back_entirely() -> None:
    every = {
        "a/alpha.md": Box(10.4, 20.5, 300, 100),
        "a/Zeta.md": Box(-5.5, 0),
        "b/Alpha.md": Box(1000, 1000.49),
        "b/Beta.md": Box(7, 8, 330.6, 150.2),
    }
    given = {n["file"]: n for n in build_lineage_canvas(SMALL, every)["nodes"]}
    assert (given["a/alpha.md"]["x"], given["a/alpha.md"]["y"]) == (10, 21)
    assert (given["a/alpha.md"]["width"], given["a/alpha.md"]["height"]) == (300, 100)
    assert (given["a/Zeta.md"]["x"], given["a/Zeta.md"]["y"]) == (-5, 0)
    assert given["a/Zeta.md"]["width"] == LINEAGE_NODE_WIDTH
    assert given["a/Zeta.md"]["height"] == LINEAGE_NODE_HEIGHT
    assert (given["b/Beta.md"]["width"], given["b/Beta.md"]["height"]) == (331, 150)
    partial = dict(every)
    del partial["b/Beta.md"]
    fallback = build_lineage_canvas(SMALL, partial)
    assert fallback == build_lineage_canvas(SMALL, None)
    assert all(isinstance(n["x"], int) for n in fallback["nodes"])


def test_export_lineage_server_layout_orders_columns_then_names() -> None:
    nodes = build_lineage_canvas(SMALL, None)["nodes"]
    assert [n["file"] for n in nodes] == [
        "a/alpha.md",
        "a/Zeta.md",
        "b/Alpha.md",
        "b/Beta.md",
    ]
    assert [(n["x"], n["y"]) for n in nodes] == [
        (0, 0),
        (0, LINEAGE_ROW_SPACING),
        (LINEAGE_COLUMN_SPACING, 0),
        (LINEAGE_COLUMN_SPACING, LINEAGE_ROW_SPACING),
    ]
    assert all(
        (n["width"], n["height"]) == (LINEAGE_NODE_WIDTH, LINEAGE_NODE_HEIGHT)
        for n in nodes
    )


def test_export_lineage_nodes_are_file_nodes_with_color_only_when_set() -> None:
    nodes = {n["file"]: n for n in build_lineage_canvas(SMALL, None)["nodes"]}
    assert list(nodes["b/Beta.md"]) == [
        "id",
        "type",
        "file",
        "x",
        "y",
        "width",
        "height",
        "color",
    ]
    assert nodes["b/Beta.md"]["type"] == "file"
    assert nodes["b/Beta.md"]["color"] == "4"
    assert "color" not in nodes["a/alpha.md"]


def test_export_lineage_edges_run_parent_right_to_child_left_with_field_label() -> None:
    document = build_lineage_canvas(SMALL, None)
    ids = {n["file"]: n["id"] for n in document["nodes"]}
    edge = document["edges"][0]
    assert edge == {
        "id": _id("edge\na/alpha.md\nparent\nb/Beta.md"),
        "fromNode": ids["a/alpha.md"],
        "fromSide": "right",
        "toNode": ids["b/Beta.md"],
        "toSide": "left",
        "label": "parent",
    }
    assert "toEnd" not in edge and "color" not in edge


def test_export_lineage_skips_missing_links_and_unknown_endpoints() -> None:
    graph = graph_of(
        [node("a.md", 0)],
        [GraphEdge("a.md", "gone.md", "parent")],
        (MissingParent("a.md", "parent", "Nowhere"),),
    )
    document = build_lineage_canvas(graph, None)
    assert [n["file"] for n in document["nodes"]] == ["a.md"]
    assert document["edges"] == []


def test_export_lineage_clashing_id_is_rehashed_with_counter_suffix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core import jsoncanvas

    real = jsoncanvas._short_hash

    def clashing(text: str) -> str:
        """Both plain node inputs hash alike; suffixed inputs hash normally."""
        return (
            "0" * ID_HEX_CHARS if text in ("node\na.md", "node\nb.md") else real(text)
        )

    monkeypatch.setattr(jsoncanvas, "_short_hash", clashing)
    graph = graph_of([node("a.md", 0), node("b.md", 0)], [])
    ids = [n["id"] for n in build_lineage_canvas(graph, None)["nodes"]]
    assert ids[0] == "0" * ID_HEX_CHARS
    assert ids[1] == real("node\nb.md\n1")


def test_export_lineage_empty_graph_is_empty_arrays() -> None:
    document = build_lineage_canvas(graph_of([], []), None)
    assert document == {"nodes": [], "edges": []}
    assert find_violations(document) == []
