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
from backend.tests.conftest import BUILTIN_PROFILE_ID

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_VAULT = REPO_ROOT / "sample_vault"
PROFILES_DIR = REPO_ROOT / "profiles"
SIM_PROFILE = BUILTIN_PROFILE_ID
VARIANT_PROFILE = "sim-variant"
"""A clone of ``computational-sim`` with system status colours, an inverse field
``sim_protocol.systems`` and no ``sim_analysis`` entity (``variant_registry``)."""

CODEBASE = "15_Codebases/CODE-gromacs.md"
PROTOCOL = "16_Sim_Protocols/SPR-npt298-v1.md"
SYSTEM_1 = "17_Systems/SYS-001.md"
SYSTEM_2 = "17_Systems/SYS-002.md"
INPUT_1 = "18_Sim_Inputs/INP-261110-01.md"
INPUT_2 = "18_Sim_Inputs/INP-261110-02.md"
RUN_1 = "25_Sim_Runs/SIM-261112-01.md"
RUN_2 = "25_Sim_Runs/SIM-261112-02.md"
ANALYSIS = "35_Sim_Analysis/SAN-261115-01.md"
PPT_IMPORT = "30_Analysis/PPT_Imports/apoE-FH/SYS-001/LabMeeting-261118.import.md"

PPT_IMPORT_NOTE = """---
type: ppt_import
title: "LabMeeting-261118"
project: "apoE-FH"
target: "[[SYS-001]]"
source_path: "apoE-FH/LabMeeting-261118.pptx"
generated_by: "worker:ppt_watcher"
---
# LabMeeting-261118
"""

# Edits that turn the clone into the variant (plain text, like a user editing it).
SYSTEM_STATUS_LINE = "    status_enum: [prepared, in_use, retired]\n"
SYSTEM_STATUS_COLORS = '    status_colors: {prepared: "5", in_use: "4", retired: "1"}\n'
PROTOCOL_CHANGES_LINE = (
    "      - {key: changes, type: list, label: {ko: 바뀐 점, en: Changes}}\n"
)
PROTOCOL_INVERSE_FIELD = (
    "      - {key: systems, type: link_list, label: {ko: 계, en: Systems},\n"
    "         link_to: [system], inverse_of: system.protocol}\n"
)
ANALYSIS_ENTITY_START = "  sim_analysis:\n"
COMMON_ENTITIES_START = "  # --- common entities"
CHAIN_WITH_ANALYSIS = "sim_run, sim_analysis]"
CHAIN_WITHOUT_ANALYSIS = "sim_run]"


def _registry(base: Path, active: str | None) -> ProfileRegistry:
    (base / "user").mkdir(parents=True, exist_ok=True)
    (base / "state").mkdir(parents=True, exist_ok=True)
    return ProfileRegistry(
        PROFILES_DIR, base / "user", base / "state", active_profile=active, knap=None
    )


def _replace_once(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, old
    return text.replace(old, new)


def _variant_text(text: str) -> str:
    text = _replace_once(
        text, SYSTEM_STATUS_LINE, SYSTEM_STATUS_LINE + SYSTEM_STATUS_COLORS
    )
    text = _replace_once(
        text, PROTOCOL_CHANGES_LINE, PROTOCOL_CHANGES_LINE + PROTOCOL_INVERSE_FIELD
    )
    start = text.index(ANALYSIS_ENTITY_START)
    text = text[:start] + text[text.index(COMMON_ENTITIES_START) :]
    return _replace_once(text, CHAIN_WITH_ANALYSIS, CHAIN_WITHOUT_ANALYSIS)


@pytest.fixture(scope="module")
def sim_registry(tmp_path_factory: pytest.TempPathFactory) -> ProfileRegistry:
    return _registry(tmp_path_factory.mktemp("sim"), SIM_PROFILE)


@pytest.fixture(scope="module")
def variant_registry(tmp_path_factory: pytest.TempPathFactory) -> ProfileRegistry:
    """``computational-sim`` installed plus the active user clone ``sim-variant``.

    The clone is made with the registry's own ``clone``; its ``profile.yaml`` is
    then edited like a user would, and a fresh registry opens it as active.
    """
    base = tmp_path_factory.mktemp("variant")
    _registry(base, SIM_PROFILE).clone(SIM_PROFILE, VARIANT_PROFILE)
    profile_file = base / "user" / VARIANT_PROFILE / "profile.yaml"
    profile_file.write_text(
        _variant_text(profile_file.read_text(encoding="utf-8")), encoding="utf-8"
    )
    registry = _registry(base, VARIANT_PROFILE)
    assert registry.active_id() == VARIANT_PROFILE, registry.reports()
    return registry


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
    vault: Path, state_dir: Path, sim_registry: ProfileRegistry
) -> Iterator[Indexer]:
    index = Indexer(vault, state_dir, sim_registry)
    index.open()
    index.build()
    yield index
    index.close()


@pytest.fixture
def service(indexer: Indexer, sim_registry: ProfileRegistry) -> LineageService:
    return LineageService(indexer, sim_registry)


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
    assert graph.profile_id == SIM_PROFILE
    assert [column.type for column in graph.columns] == [
        "codebase",
        "sim_protocol",
        "system",
        "sim_input",
        "sim_run",
        "sim_analysis",
    ]
    assert graph.columns[2].label == {"ko": "계", "en": "System"}


def test_graph_ppt_import_column_comes_after_the_last(service: LineageService) -> None:
    graph = service.graph()
    assert [column.type for column in graph.columns][-1] == PPT_IMPORT_TYPE
    assert graph.columns[-1].label == {"ko": "PPT 가져오기", "en": "PPT import"}
    without = service.graph(LineageFilter(include_ppt=False))
    assert len(graph.columns) == len(without.columns) + 1


def test_graph_edges_come_from_parent_link_fields(service: LineageService) -> None:
    edges = edge_set(service.graph())
    assert edges == {
        (CODEBASE, SYSTEM_1, "codebase"),
        (CODEBASE, SYSTEM_2, "codebase"),
        (PROTOCOL, SYSTEM_1, "protocol"),
        (PROTOCOL, SYSTEM_2, "protocol"),
        (SYSTEM_1, INPUT_1, "system"),
        (SYSTEM_2, INPUT_2, "system"),
        (INPUT_1, RUN_1, "input"),
        (INPUT_2, RUN_2, "input"),
        (RUN_1, ANALYSIS, "runs"),
        (RUN_2, ANALYSIS, "runs"),
    }


def test_graph_inverse_field_is_never_an_edge(
    vault: Path, state_dir: Path, variant_registry: ProfileRegistry
) -> None:
    write(vault, PROTOCOL, PROTOCOL_WITH_SYSTEMS)
    index = build_index(vault, state_dir, variant_registry)
    try:
        edges = edge_set(LineageService(index, variant_registry).graph())
    finally:
        index.close()
    # sim_protocol.systems is an inverse_of field: display only (01 5).
    assert (PROTOCOL, SYSTEM_1, "protocol") in edges
    assert not any(field == "systems" for _, _, field in edges)


def test_graph_nodes_carry_column_status_and_status_color(
    service: LineageService,
) -> None:
    nodes = {node.path: node for node in service.graph().nodes}
    system = nodes[SYSTEM_1]
    assert (system.type, system.status, system.color, system.column) == (
        "system",
        "in_use",
        None,  # the built-in system declares no status_colors
        2,
    )
    assert nodes[RUN_2].status == "raw"
    assert nodes[RUN_2].color is None
    assert nodes[CODEBASE].title == "CODE-gromacs"


def test_graph_nodes_take_the_status_color_of_their_entity(
    vault: Path, state_dir: Path, variant_registry: ProfileRegistry
) -> None:
    write(vault, "17_Systems/SYS-003.md", RETIRED_SYSTEM)
    index = build_index(vault, state_dir, variant_registry)
    try:
        nodes = {
            n.path: n for n in LineageService(index, variant_registry).graph().nodes
        }
    finally:
        index.close()
    assert (nodes[SYSTEM_1].status, nodes[SYSTEM_1].color) == ("in_use", "4")
    assert (nodes["17_Systems/SYS-003.md"].color, nodes[RUN_2].color) == ("1", None)


def test_graph_nodes_are_in_column_then_name_order(service: LineageService) -> None:
    nodes = service.graph().nodes
    keys = [(node.column, node.name.casefold()) for node in nodes]
    assert keys == sorted(keys)


def test_graph_filters_keep_only_edges_with_both_ends(
    service: LineageService,
) -> None:
    graph = service.graph(LineageFilter(types=("system", "sim_input")))
    assert {node.type for node in graph.nodes} == {"system", "sim_input"}
    assert edge_set(graph) == {
        (SYSTEM_1, INPUT_1, "system"),
        (SYSTEM_2, INPUT_2, "system"),
    }
    raw = service.graph(LineageFilter(statuses=("raw",)))
    assert paths(raw) == {RUN_2}
    assert raw.edges == ()


def test_graph_q_matches_part_of_the_name_ignoring_case(
    service: LineageService,
) -> None:
    graph = service.graph(LineageFilter(q="sim-261112"))
    assert paths(graph) == {RUN_1, RUN_2}


def test_graph_root_follows_direction_and_depth(service: LineageService) -> None:
    down = service.graph(LineageFilter(root=SYSTEM_1, direction="descendants", depth=1))
    assert paths(down) == {SYSTEM_1, INPUT_1}
    up = service.graph(LineageFilter(root=SYSTEM_1, direction="ancestors"))
    assert paths(up) == {SYSTEM_1, CODEBASE, PROTOCOL}
    both = service.graph(LineageFilter(root=CODEBASE, types=("codebase", "system")))
    assert paths(both) == {CODEBASE, SYSTEM_1, SYSTEM_2}


def test_graph_unknown_root_is_empty(service: LineageService) -> None:
    graph = service.graph(LineageFilter(root="nowhere.md"))
    assert graph.nodes == () and graph.edges == () and not graph.truncated


def test_graph_truncates_at_node_limit(
    indexer: Indexer, sim_registry: ProfileRegistry
) -> None:
    small = LineageService(indexer, sim_registry, max_nodes=3)
    graph = small.graph()
    assert graph.truncated
    assert len(graph.nodes) == 3
    kept = paths(graph)
    assert all(e.source in kept and e.target in kept for e in graph.edges)
    assert MAX_GRAPH_NODES == 2000


def test_graph_reports_missing_parent_links(
    vault: Path, state_dir: Path, sim_registry: ProfileRegistry
) -> None:
    write(
        vault,
        "17_Systems/SYS-009.md",
        '---\ntype: system\ncodebase: "[[CODE-lammps]]"\nstatus: "prepared"\n---\n',
    )
    index = build_index(vault, state_dir, sim_registry)
    try:
        graph = LineageService(index, sim_registry).graph()
    finally:
        index.close()
    missing = [item.to_json() for item in graph.missing]
    assert {
        "from_path": "17_Systems/SYS-009.md",
        "field": "codebase",
        "target_name": "CODE-lammps",
    } in missing


def test_graph_adds_ppt_import_edges_unless_excluded(
    vault: Path, state_dir: Path, sim_registry: ProfileRegistry
) -> None:
    write(vault, PPT_IMPORT, PPT_IMPORT_NOTE)
    index = build_index(vault, state_dir, sim_registry)
    try:
        service = LineageService(index, sim_registry)
        with_ppt = service.graph()
        without = service.graph(LineageFilter(include_ppt=False))
    finally:
        index.close()
    assert (SYSTEM_1, PPT_IMPORT, "target") in edge_set(with_ppt)
    node = next(node for node in with_ppt.nodes if node.path == PPT_IMPORT)
    assert node.column == len(with_ppt.columns) - 1
    assert PPT_IMPORT not in paths(without)


def test_graph_without_active_profile_raises(indexer: Indexer, tmp_path: Path) -> None:
    registry = _registry(tmp_path / "none", "no-such-profile")
    with pytest.raises(NoActiveProfileError):
        LineageService(indexer, registry).graph()


def test_graph_while_index_builds_raises(
    vault: Path, state_dir: Path, sim_registry: ProfileRegistry
) -> None:
    index = Indexer(vault, state_dir, sim_registry)
    index.open()
    try:
        with pytest.raises(IndexNotReadyError):
            LineageService(index, sim_registry).graph()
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
    vault: Path,
    state_dir: Path,
    service: LineageService,
    variant_registry: ProfileRegistry,
) -> None:
    index = build_index(vault, state_dir.parent / "variant_state", variant_registry)
    try:
        variant = LineageService(index, variant_registry)
        graph = variant.graph(LineageFilter(include_ppt=False))
        trace = variant.trace(SYSTEM_1, "descendants")
    finally:
        index.close()
    assert graph.profile_id == VARIANT_PROFILE
    assert "sim_analysis" not in [column.type for column in graph.columns]
    assert set(trace.descendants) == {INPUT_1, RUN_1}
    assert set(service.trace(SYSTEM_1, "descendants").descendants) == {
        INPUT_1,
        RUN_1,
        ANALYSIS,
    }


# --- trace ----------------------------------------------------------------------


def test_trace_lists_ancestors_and_descendants(service: LineageService) -> None:
    trace = service.trace(SYSTEM_1)
    assert trace.root == SYSTEM_1
    assert set(trace.ancestors) == {CODEBASE, PROTOCOL}
    # the analysis is reached through the run; its other run is not a descendant.
    assert set(trace.descendants) == {INPUT_1, RUN_1, ANALYSIS}
    data = trace.to_json()
    assert {"root", "ancestors", "descendants", "nodes", "edges"} <= set(data)


def test_trace_depth_limits_the_hops(service: LineageService) -> None:
    trace = service.trace(RUN_1, "ancestors", 1)
    assert trace.ancestors == (INPUT_1,)
    assert trace.descendants == ()


def test_trace_unknown_path_is_empty(service: LineageService) -> None:
    trace = service.trace("nowhere.md")
    assert trace.graph.nodes == ()
    assert trace.ancestors == () and trace.descendants == ()


def test_subgraph_follows_only_included_types(service: LineageService) -> None:
    graph = service.subgraph(
        CODEBASE, "descendants", 10, include_types=("codebase", "system", "sim_input")
    )
    assert paths(graph) == {CODEBASE, SYSTEM_1, SYSTEM_2, INPUT_1, INPUT_2}


# --- cycles and integrity codes -------------------------------------------------

CYCLE_SYSTEM = """---
type: system
codebase: "[[INP-261201-01]]"
status: "prepared"
---
"""
CYCLE_INPUT = """---
type: sim_input
system: "[[SYS-099]]"
date: "2026-12-01"
---
"""
PROTOCOL_WITH_SYSTEMS = """---
type: sim_protocol
version: "1"
systems:
  - "[[SYS-001]]"
  - "[[SYS-002]]"
---
"""
RETIRED_SYSTEM = """---
type: system
codebase: "[[CODE-gromacs]]"
status: "retired"
---
"""


def test_lineage_cycle_terminates_and_summary_reports_wrong_parent_type(
    vault: Path, state_dir: Path, sim_registry: ProfileRegistry
) -> None:
    system = "17_Systems/SYS-099.md"
    sim_input = "18_Sim_Inputs/INP-261201-01.md"
    write(vault, system, CYCLE_SYSTEM)
    write(vault, sim_input, CYCLE_INPUT)
    index = build_index(vault, state_dir, sim_registry)
    try:
        service = LineageService(index, sim_registry)
        edges = edge_set(service.graph())
        trace = service.trace(system, "both", 10)
        summary = service.summary(system)
    finally:
        index.close()
    assert (sim_input, system, "codebase") in edges
    assert (system, sim_input, "system") in edges
    assert trace.ancestors == (sim_input,)
    assert trace.descendants == (sim_input,)
    assert {"code": "wrong_parent_type", "field": "codebase"} in summary["warnings"]


# --- summary --------------------------------------------------------------------


def test_summary_lists_parents_children_and_no_warnings_for_seed(
    service: LineageService,
) -> None:
    summary = service.summary(SYSTEM_1)
    assert summary["type"] == "system"
    assert summary["profile_id"] == SIM_PROFILE
    assert summary["in_active_profile"] is True
    assert summary["parents"] == [
        {
            "field": "codebase",
            "parent_type": "codebase",
            "cardinality": "one",
            "required": False,
            "items": [
                {
                    "name": "CODE-gromacs",
                    "path": CODEBASE,
                    "type": "codebase",
                    "status": None,
                }
            ],
        },
        {
            "field": "protocol",
            "parent_type": "sim_protocol",
            "cardinality": "one",
            "required": False,
            "items": [
                {
                    "name": "SPR-npt298-v1",
                    "path": PROTOCOL,
                    "type": "sim_protocol",
                    "status": None,
                }
            ],
        },
    ]
    children = {(item["type"], item["field"]): item for item in summary["children"]}
    assert children[("sim_input", "system")]["total"] == 1
    assert children[("sim_input", "system")]["items"][0]["path"] == INPUT_1
    assert summary["warnings"] == []
    codebase = service.summary(CODEBASE)
    assert [(c["type"], c["total"]) for c in codebase["children"]] == [("system", 2)]
    assert codebase["warnings"] == []


def test_summary_inverse_field_matching_children_has_no_warning(
    vault: Path, state_dir: Path, variant_registry: ProfileRegistry
) -> None:
    write(vault, PROTOCOL, PROTOCOL_WITH_SYSTEMS)
    index = build_index(vault, state_dir, variant_registry)
    try:
        summary = LineageService(index, variant_registry).summary(PROTOCOL)
    finally:
        index.close()
    assert summary["warnings"] == []
    children = summary["children"]
    assert children[0]["type"] == "system" and children[0]["total"] == 2


@pytest.mark.parametrize(
    ("rel", "text", "warning"),
    [
        (
            "18_Sim_Inputs/INP-261202-01.md",
            '---\ntype: sim_input\nsystem: "⟦?⟧"\ndate: "2026-12-02"\n---\n',
            {"code": "missing_parent", "field": "system"},
        ),
        (
            "18_Sim_Inputs/INP-261203-01.md",
            '---\ntype: sim_input\nsystem: "[[SYS-404]]"\ndate: "2026-12-03"\n---\n',
            {"code": "broken_parent", "field": "system"},
        ),
        (
            "18_Sim_Inputs/INP-261204-01.md",
            '---\ntype: sim_input\nsystem:\n  - "[[SYS-001]]"\n'
            '  - "[[SYS-002]]"\n---\n',
            {"code": "bad_cardinality", "field": "system"},
        ),
    ],
)
def test_summary_reports_integrity_codes(
    vault: Path,
    state_dir: Path,
    sim_registry: ProfileRegistry,
    rel: str,
    text: str,
    warning: dict[str, object],
) -> None:
    write(vault, rel, text)
    index = build_index(vault, state_dir, sim_registry)
    try:
        summary = LineageService(index, sim_registry).summary(rel)
    finally:
        index.close()
    assert warning in summary["warnings"]


def test_summary_inverse_field_naming_other_children_reports_inverse_mismatch(
    vault: Path, state_dir: Path, variant_registry: ProfileRegistry
) -> None:
    rel = "16_Sim_Protocols/SPR-npt310-v1.md"
    text = '---\ntype: sim_protocol\nversion: "1"\nsystems:\n  - "[[SYS-001]]"\n---\n'
    write(vault, rel, text)
    index = build_index(vault, state_dir, variant_registry)
    try:
        summary = LineageService(index, variant_registry).summary(rel)
    finally:
        index.close()
    assert {"code": "inverse_mismatch", "field": "systems"} in summary["warnings"]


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
    vault: Path, state_dir: Path, variant_registry: ProfileRegistry
) -> None:
    index = build_index(vault, state_dir, variant_registry)
    try:
        summary = LineageService(index, variant_registry).summary(ANALYSIS)
    finally:
        index.close()
    assert summary["profile_id"] == SIM_PROFILE
    assert summary["in_active_profile"] is False
    assert summary["parents"][0]["items"][0]["name"] == "SIM-261112-01"
