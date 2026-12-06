"""LineageService: graphs, traces and summaries from the index (docs 05 3.9, 01 5)."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from backend.core.lineage_service import (
    MAX_GRAPH_NODES,
    PPT_IMPORT_TYPE,
    LineageFilter,
    LineageGraph,
    LineageService,
)
from backend.core.profile_loader import NoActiveProfileError, ProfileRegistry
from backend.core.vault_indexer import Indexer, IndexNotReadyError

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_VAULT = REPO_ROOT / "sample_vault"
PROFILES_DIR = REPO_ROOT / "profiles"
DEVICE_PROFILE = "device-lineage-eln"
EVIDENCE_PROFILE = "evidence-lab"

FLAKE_F12 = "12_Flakes/hBN-F12.md"
FLAKE_F15 = "12_Flakes/hBN-F15.md"
FLAKE_GR = "12_Flakes/Gr-F07.md"
PROTOCOL = "11_Protocols/PRT-stack-v2.md"
STACK_A = "13_Stacks/STK-A.md"
STACK_B = "13_Stacks/STK-B.md"
DEVICE_JJ = "14_Devices/G-JJ-003.md"
DEVICE_SQ = "14_Devices/G-SQ-001.md"
COOLDOWN_1 = "21_Cooldowns/CD-261024-01.md"
COOLDOWN_2 = "21_Cooldowns/CD-261101-01.md"
RUN_JJ_GATE = "22_Runs/2026-10-26 R01 G-JJ-003 gate sweep.md"
RUN_JJ_FRAUNHOFER = "22_Runs/2026-10-26 R02 G-JJ-003 Fraunhofer.md"
RUN_SQ_SHAPIRO = "22_Runs/2026-10-28 R01 G-SQ-001 Shapiro.md"
RUN_SQ_GATE = "22_Runs/2026-11-03 R01 G-SQ-001 gate sweep.md"
PPT_IMPORT = "30_Analysis/PPT_Imports/TBG/G-JJ-003/LabMeeting.import.md"

PPT_IMPORT_NOTE = """---
type: ppt_import
title: "Lab meeting"
project: "TBG"
target: "[[G-JJ-003]]"
source_path: "TBG/LabMeeting.pptx"
generated_by: "worker:ppt_watcher"
---
# Lab meeting
"""


def _registry(base: Path, active: str | None) -> ProfileRegistry:
    (base / "user").mkdir(parents=True, exist_ok=True)
    (base / "state").mkdir(parents=True, exist_ok=True)
    return ProfileRegistry(
        PROFILES_DIR, base / "user", base / "state", active_profile=active, knap=None
    )


@pytest.fixture(scope="module")
def device_registry(tmp_path_factory: pytest.TempPathFactory) -> ProfileRegistry:
    return _registry(tmp_path_factory.mktemp("device"), DEVICE_PROFILE)


@pytest.fixture(scope="module")
def evidence_registry(tmp_path_factory: pytest.TempPathFactory) -> ProfileRegistry:
    return _registry(tmp_path_factory.mktemp("evidence"), EVIDENCE_PROFILE)


@pytest.fixture
def vault(vault_dir: Path) -> Path:
    shutil.copytree(SAMPLE_VAULT, vault_dir, dirs_exist_ok=True)
    return vault_dir


def write(vault: Path, rel: str, text: str) -> None:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def indexer(
    vault: Path, state_dir: Path, device_registry: ProfileRegistry
) -> Iterator[Indexer]:
    index = Indexer(vault, state_dir, device_registry)
    index.open()
    index.build()
    yield index
    index.close()


@pytest.fixture
def service(indexer: Indexer, device_registry: ProfileRegistry) -> LineageService:
    return LineageService(indexer, device_registry)


def build_index(vault: Path, state: Path, registry: ProfileRegistry) -> Indexer:
    index = Indexer(vault, state, registry)
    index.open()
    index.build()
    return index


def paths(graph: LineageGraph) -> set[str]:
    return {node.path for node in graph.nodes}


def edge_set(graph: LineageGraph) -> set[tuple[str, str, str]]:
    return {(edge.source, edge.target, edge.field) for edge in graph.edges}


# --- the whole graph ------------------------------------------------------------


def test_graph_columns_follow_lineage_chain(service: LineageService) -> None:
    graph = service.graph(LineageFilter(include_ppt=False))
    assert graph.profile_id == DEVICE_PROFILE
    assert [column.type for column in graph.columns] == [
        "protocol",
        "flake",
        "stack",
        "device",
        "cooldown",
        "run",
    ]
    assert graph.columns[3].label == {"ko": "소자", "en": "Device"}


def test_graph_ppt_import_column_comes_after_the_last(service: LineageService) -> None:
    graph = service.graph()
    assert [column.type for column in graph.columns][-1] == PPT_IMPORT_TYPE
    assert graph.columns[-1].label == {"ko": "PPT 가져오기", "en": "PPT import"}
    without = service.graph(LineageFilter(include_ppt=False))
    assert len(graph.columns) == len(without.columns) + 1


def test_graph_edges_come_from_parent_link_fields(service: LineageService) -> None:
    edges = edge_set(service.graph())
    assert {
        (FLAKE_F12, STACK_A, "flakes"),
        (FLAKE_GR, STACK_A, "flakes"),
        (FLAKE_F15, STACK_B, "flakes"),
        (PROTOCOL, STACK_A, "protocol"),
        (PROTOCOL, STACK_B, "protocol"),
        (STACK_A, DEVICE_JJ, "stack"),
        (STACK_A, DEVICE_SQ, "stack"),
        (DEVICE_JJ, COOLDOWN_1, "devices"),
        (DEVICE_SQ, COOLDOWN_1, "devices"),
        (DEVICE_SQ, COOLDOWN_2, "devices"),
        (DEVICE_JJ, RUN_JJ_GATE, "device"),
        (COOLDOWN_1, RUN_JJ_GATE, "cooldown"),
        (DEVICE_SQ, RUN_SQ_GATE, "device"),
        (COOLDOWN_2, RUN_SQ_GATE, "cooldown"),
    } <= edges
    # protocol.stacks is an inverse_of field: display only, never an edge (01 5).
    assert not any(field == "stacks" for _, _, field in edges)


def test_graph_nodes_carry_column_status_and_status_color(
    service: LineageService,
) -> None:
    nodes = {node.path: node for node in service.graph().nodes}
    dead = nodes[DEVICE_JJ]
    assert (dead.type, dead.status, dead.color, dead.column) == (
        "device",
        "dead",
        "1",
        3,
    )
    assert nodes[DEVICE_SQ].color == "4"
    assert nodes[RUN_SQ_GATE].status == "raw"
    assert nodes[RUN_SQ_GATE].color is None  # run declares no status_colors
    assert nodes[FLAKE_F12].title == "hBN-F12"


def test_graph_nodes_are_in_column_then_name_order(service: LineageService) -> None:
    nodes = service.graph().nodes
    keys = [(node.column, node.name.casefold()) for node in nodes]
    assert keys == sorted(keys)


def test_graph_filters_keep_only_edges_with_both_ends(
    service: LineageService,
) -> None:
    graph = service.graph(LineageFilter(types=("device", "run")))
    assert {node.type for node in graph.nodes} == {"device", "run"}
    assert all(field == "device" for _, _, field in edge_set(graph))
    dead = service.graph(LineageFilter(statuses=("dead",)))
    assert paths(dead) == {DEVICE_JJ}
    assert dead.edges == ()


def test_graph_q_matches_part_of_the_name_ignoring_case(
    service: LineageService,
) -> None:
    graph = service.graph(LineageFilter(q="g-jj"))
    assert paths(graph) == {DEVICE_JJ, RUN_JJ_GATE, RUN_JJ_FRAUNHOFER}


def test_graph_root_follows_direction_and_depth(service: LineageService) -> None:
    down = service.graph(LineageFilter(root=STACK_A, direction="descendants", depth=1))
    assert paths(down) == {STACK_A, DEVICE_JJ, DEVICE_SQ}
    up = service.graph(LineageFilter(root=STACK_A, direction="ancestors"))
    assert paths(up) == {STACK_A, FLAKE_F12, FLAKE_GR, PROTOCOL}
    both = service.graph(LineageFilter(root=STACK_A, types=("stack", "device")))
    assert paths(both) == {STACK_A, DEVICE_JJ, DEVICE_SQ}


def test_graph_unknown_root_is_empty(service: LineageService) -> None:
    graph = service.graph(LineageFilter(root="nowhere.md"))
    assert graph.nodes == () and graph.edges == () and not graph.truncated


def test_graph_truncates_at_node_limit(
    indexer: Indexer, device_registry: ProfileRegistry
) -> None:
    small = LineageService(indexer, device_registry, max_nodes=3)
    graph = small.graph()
    assert graph.truncated
    assert len(graph.nodes) == 3
    kept = paths(graph)
    assert all(e.source in kept and e.target in kept for e in graph.edges)
    assert MAX_GRAPH_NODES == 2000


def test_graph_reports_missing_parent_links(
    vault: Path, state_dir: Path, device_registry: ProfileRegistry
) -> None:
    write(
        vault,
        "14_Devices/G-JJ-009.md",
        '---\ntype: device\nstack: "[[STK-Z]]"\nstatus: "fabricated"\n---\n',
    )
    index = build_index(vault, state_dir, device_registry)
    try:
        graph = LineageService(index, device_registry).graph()
    finally:
        index.close()
    missing = [item.to_json() for item in graph.missing]
    assert {
        "from_path": "14_Devices/G-JJ-009.md",
        "field": "stack",
        "target_name": "STK-Z",
    } in missing


def test_graph_adds_ppt_import_edges_unless_excluded(
    vault: Path, state_dir: Path, device_registry: ProfileRegistry
) -> None:
    write(vault, PPT_IMPORT, PPT_IMPORT_NOTE)
    index = build_index(vault, state_dir, device_registry)
    try:
        service = LineageService(index, device_registry)
        with_ppt = service.graph()
        without = service.graph(LineageFilter(include_ppt=False))
    finally:
        index.close()
    assert (DEVICE_JJ, PPT_IMPORT, "target") in edge_set(with_ppt)
    node = next(node for node in with_ppt.nodes if node.path == PPT_IMPORT)
    assert node.column == len(with_ppt.columns) - 1
    assert PPT_IMPORT not in paths(without)


def test_graph_without_active_profile_raises(indexer: Indexer, tmp_path: Path) -> None:
    registry = _registry(tmp_path / "none", "no-such-profile")
    with pytest.raises(NoActiveProfileError):
        LineageService(indexer, registry).graph()


def test_graph_while_index_builds_raises(
    vault: Path, state_dir: Path, device_registry: ProfileRegistry
) -> None:
    index = Indexer(vault, state_dir, device_registry)
    index.open()
    try:
        with pytest.raises(IndexNotReadyError):
            LineageService(index, device_registry).graph()
    finally:
        index.close()


def test_graph_json_has_the_documented_keys(service: LineageService) -> None:
    data = service.graph().to_json()
    assert set(data) == {
        "profile_id",
        "columns",
        "nodes",
        "edges",
        "missing",
        "truncated",
    }
    node = data["nodes"][0]
    assert set(node) == {"path", "name", "type", "title", "status", "color", "column"}


def test_other_profile_graph_uses_its_own_chain(
    vault: Path, state_dir: Path, evidence_registry: ProfileRegistry
) -> None:
    index = build_index(vault, state_dir, evidence_registry)
    try:
        trace = LineageService(index, evidence_registry).trace(
            "10_Samples/S-261006-01.md", "descendants"
        )
    finally:
        index.close()
    assert set(trace.descendants) == {
        "20_Measurements/Raman/Raman-261006-01.md",
        "20_Measurements/Raman/Raman-261007-01.md",
        "20_Measurements/PL/PL-261008-01.md",
        "30_Analysis/AN-261012-01.md",
    }


# --- trace ----------------------------------------------------------------------


def test_trace_lists_ancestors_and_descendants(service: LineageService) -> None:
    trace = service.trace(DEVICE_JJ)
    assert trace.root == DEVICE_JJ
    assert set(trace.ancestors) == {STACK_A, FLAKE_F12, FLAKE_GR, PROTOCOL}
    # the cooldown's run of the other device is reached through the cooldown.
    assert set(trace.descendants) == {
        COOLDOWN_1,
        RUN_JJ_GATE,
        RUN_JJ_FRAUNHOFER,
        RUN_SQ_SHAPIRO,
    }
    data = trace.to_json()
    assert {"root", "ancestors", "descendants", "nodes", "edges"} <= set(data)


def test_trace_depth_limits_the_hops(service: LineageService) -> None:
    trace = service.trace(DEVICE_JJ, "ancestors", 1)
    assert trace.ancestors == (STACK_A,)
    assert trace.descendants == ()


def test_trace_unknown_path_is_empty(service: LineageService) -> None:
    trace = service.trace("nowhere.md")
    assert trace.graph.nodes == ()
    assert trace.ancestors == () and trace.descendants == ()


def test_subgraph_follows_only_included_types(service: LineageService) -> None:
    graph = service.subgraph(
        FLAKE_F12, "descendants", 10, include_types=("flake", "stack", "device")
    )
    assert paths(graph) == {FLAKE_F12, STACK_A, DEVICE_JJ, DEVICE_SQ}


# --- cycles and integrity codes -------------------------------------------------

CYCLE_DEVICE = """---
type: device
stack: "[[2026-12-01 R01 G-ZZ-001 gate sweep]]"
status: "fabricated"
---
"""
CYCLE_RUN = """---
type: run
device: "[[G-ZZ-001]]"
kind: "IV-gate"
date: "2026-12-01"
status: "raw"
---
"""


def test_lineage_cycle_terminates_and_summary_reports_wrong_parent_type(
    vault: Path, state_dir: Path, device_registry: ProfileRegistry
) -> None:
    device = "14_Devices/G-ZZ-001.md"
    run = "22_Runs/2026-12-01 R01 G-ZZ-001 gate sweep.md"
    write(vault, device, CYCLE_DEVICE)
    write(vault, run, CYCLE_RUN)
    index = build_index(vault, state_dir, device_registry)
    try:
        service = LineageService(index, device_registry)
        edges = edge_set(service.graph())
        trace = service.trace(device, "both", 10)
        summary = service.summary(device)
    finally:
        index.close()
    assert (run, device, "stack") in edges and (device, run, "device") in edges
    assert trace.ancestors == (run,)
    assert trace.descendants == (run,)
    assert {"code": "wrong_parent_type", "field": "stack"} in summary["warnings"]


# --- summary --------------------------------------------------------------------


def test_summary_lists_parents_children_and_no_warnings_for_seed(
    service: LineageService,
) -> None:
    summary = service.summary(DEVICE_JJ)
    assert summary["type"] == "device"
    assert summary["profile_id"] == DEVICE_PROFILE
    assert summary["in_active_profile"] is True
    assert summary["parents"] == [
        {
            "field": "stack",
            "parent_type": "stack",
            "cardinality": "one",
            "required": False,
            "items": [
                {"name": "STK-A", "path": STACK_A, "type": "stack", "status": None}
            ],
        }
    ]
    children = {(item["type"], item["field"]): item for item in summary["children"]}
    assert children[("run", "device")]["total"] == 2
    assert children[("cooldown", "devices")]["items"][0]["path"] == COOLDOWN_1
    assert summary["warnings"] == []


def test_summary_inverse_field_matching_children_has_no_warning(
    service: LineageService,
) -> None:
    summary = service.summary(PROTOCOL)
    assert summary["warnings"] == []
    children = summary["children"]
    assert children[0]["type"] == "stack" and children[0]["total"] == 2


@pytest.mark.parametrize(
    ("rel", "text", "warning"),
    [
        (
            "22_Runs/2026-12-02 R01 G-JJ-003 gate sweep.md",
            '---\ntype: run\ndevice: "⟦?⟧"\nkind: "IV-gate"\ndate: "2026-12-02"\n---\n',
            {"code": "missing_parent", "field": "device"},
        ),
        (
            "22_Runs/2026-12-03 R01 G-JJ-003 gate sweep.md",
            '---\ntype: run\ndevice: "[[G-XX-404]]"\nkind: "IV-gate"\n---\n',
            {"code": "broken_parent", "field": "device"},
        ),
        (
            "22_Runs/2026-12-04 R01 G-JJ-003 gate sweep.md",
            '---\ntype: run\ndevice:\n  - "[[G-JJ-003]]"\n  - "[[G-SQ-001]]"\n---\n',
            {"code": "bad_cardinality", "field": "device"},
        ),
        (
            "11_Protocols/PRT-stack-v3.md",
            '---\ntype: protocol\nversion: "3"\nstacks:\n  - "[[STK-A]]"\n---\n',
            {"code": "inverse_mismatch", "field": "stacks"},
        ),
    ],
)
def test_summary_reports_integrity_codes(
    vault: Path,
    state_dir: Path,
    device_registry: ProfileRegistry,
    rel: str,
    text: str,
    warning: dict[str, object],
) -> None:
    write(vault, rel, text)
    index = build_index(vault, state_dir, device_registry)
    try:
        summary = LineageService(index, device_registry).summary(rel)
    finally:
        index.close()
    assert warning in summary["warnings"]


def test_summary_of_note_outside_profiles_is_empty(service: LineageService) -> None:
    summary = service.summary("nowhere.md")
    assert summary == {
        "type": None,
        "profile_id": None,
        "in_active_profile": False,
        "parents": [],
        "children": [],
        "warnings": [],
    }


def test_summary_of_other_profile_type_is_not_in_active_profile(
    service: LineageService,
) -> None:
    summary = service.summary("20_Measurements/Raman/Raman-261006-01.md")
    assert summary["profile_id"] == EVIDENCE_PROFILE
    assert summary["in_active_profile"] is False
    assert summary["parents"][0]["items"][0]["name"] == "S-261006-01"
