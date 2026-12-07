"""Scenario 5: lineage ``.canvas`` and cross queries (docs 07 6.1, API column).

Runs on ``computational-sim``, the profile active since the start: the seed canvas
``Simulation lineage.canvas`` and the profile's presets, whose results are checked
against the vault (the seed chain and scenario 4's new run).
"""

from __future__ import annotations

import copy
import json
from collections import Counter

import jsonschema
import pytest

from e2e.conftest import (
    REPO_ROOT,
    SAMPLE_DECK_NAME,
    App,
    Json,
    expect,
    if_match,
    notes_of_type,
)

pytestmark = pytest.mark.e2e

PROFILE = "computational-sim"
CANVAS_NAME = "Simulation lineage.canvas"
EXPORT_NAME = "E2E lineage export.canvas"
CANVAS_SCHEMA = REPO_ROOT / "backend/core/schemas/jsoncanvas-1.0.schema.json"
MOVE_BY = 40
UNTYPED_NOTE_PARAM = "RMSD"
LINEAGE_PRESET = "system_lineage"
LINEAGE_ROOT = "17_Systems/SYS-001.md"
# 07 6.3: SYS-001's chain in the seed (the analysis compares both runs).
LINEAGE_SEED_NOTES = {
    LINEAGE_ROOT,
    "18_Sim_Inputs/INP-261110-01.md",
    "25_Sim_Runs/SIM-261112-01.md",
    "35_Sim_Analysis/SAN-261115-01.md",
}
DECK_IMPORT_NOTE = f"apoE-FH/SYS-001/{SAMPLE_DECK_NAME}.import.md"
LINEAGE_OTHER_SYSTEM = {
    "17_Systems/SYS-002.md",
    "18_Sim_Inputs/INP-261110-02.md",
    "25_Sim_Runs/SIM-261112-02.md",
}
QUALITY_PRESET = "quality_overview"
RUNS_AFTER_SCENARIO4 = 3  # SIM-261112-01, SIM-261112-02 and scenario 4's run


def canvas_path(app: App, name: str) -> str:
    return f"{app.folder(PROFILE, 'dashboards')}/{name}"


def validate_canvas(document: object) -> None:
    schema = json.loads(CANVAS_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(document)


def allowed_writes(app: App, path: str) -> int:
    return sum(
        1
        for record in app.vault.audit_records()
        if record["path"] == path and record["result"] == "allowed"
    )


def run_preset(app: App, preset_id: str, params: dict[str, object]) -> Json:
    return expect(
        app.api.post(
            f"/api/tables/presets/{preset_id}/run", json_body={"params": params}
        ),
        200,
    )


def test_scenario5_canvas_put_of_unchanged_document_writes_nothing(
    settled: App,
) -> None:
    """Scenario 5: ``PUT`` of the document ``GET /api/canvas/file`` returned writes
    nothing to the vault."""
    path = canvas_path(settled, CANVAS_NAME)
    head = settled.vault.head()
    before = settled.vault.read_bytes(path)
    writes = allowed_writes(settled, path)
    canvas = expect(settled.api.get("/api/canvas/file", params={"path": path}), 200)
    saved = expect(
        settled.api.put(
            "/api/canvas/file",
            params={"path": path},
            json_body={"document": canvas["document"]},
            headers=if_match(canvas["sha256"]),
        ),
        200,
    )
    assert saved["changed"] is False
    assert settled.vault.read_bytes(path) == before
    assert allowed_writes(settled, path) == writes
    commits = settled.vault.commits(since=head)
    assert not [commit for commit in commits if path in commit.files]


def move_first_node(app: App, path: str) -> tuple[bytes, bytes, Json]:
    """``PUT`` the canvas with its first node moved; old bytes, new bytes, node."""
    canvas = expect(app.api.get("/api/canvas/file", params={"path": path}), 200)
    old_bytes = app.vault.read_bytes(path)
    document = copy.deepcopy(canvas["document"])
    node = document["nodes"][0]
    node["x"] = node["x"] + MOVE_BY
    saved = expect(
        app.api.put(
            "/api/canvas/file",
            params={"path": path},
            json_body={"document": document},
            headers=if_match(canvas["sha256"]),
        ),
        200,
    )
    assert saved["changed"] is True
    assert saved["warnings"] == []
    return old_bytes, app.vault.read_bytes(path), node


def assert_only_node_line_changed(
    old_bytes: bytes, new_bytes: bytes, node: Json
) -> None:
    """Exactly one line differs, it is the moved node's line, and only its x moved."""
    old_lines = old_bytes.decode("utf-8").split("\n")
    new_lines = new_bytes.decode("utf-8").split("\n")
    assert len(old_lines) == len(new_lines)
    diff = [(a, b) for a, b in zip(old_lines, new_lines, strict=True) if a != b]
    assert len(diff) == 1, diff
    assert json.loads(diff[0][1].strip().rstrip(",")) == node
    expected = json.loads(old_bytes)
    expected["nodes"][0]["x"] = node["x"]
    assert json.loads(new_bytes) == expected
    validate_canvas(json.loads(new_bytes))


def test_scenario5_canvas_move_of_one_node_changes_only_that_value(
    settled: App,
) -> None:
    """Scenario 5: changing one node's ``x`` changes only that node's line in the file,
    and the result passes the schema check.

    The seed canvas is stored in the Obsidian layout the app writes (05 5.3,
    ``backend/tests/test_seed_canvas_layout.py``), so already the first save of one
    moved node changes exactly one line. A second move on the file the app wrote
    must do the same.
    """
    path = canvas_path(settled, CANVAS_NAME)
    for _ in range(2):
        old_bytes, new_bytes, node = move_first_node(settled, path)
        assert_only_node_line_changed(old_bytes, new_bytes, node)
    reread = expect(settled.api.get("/api/canvas/file", params={"path": path}), 200)
    assert reread["warnings"] == []


def test_scenario5_export_lineage_result_passes_validation(settled: App) -> None:
    """Scenario 5: the canvas ``POST /api/canvas/export-lineage`` writes passes the
    schema check."""
    path = canvas_path(settled, EXPORT_NAME)
    exported = expect(
        settled.api.post(
            "/api/canvas/export-lineage", json_body={"path": path, "filter": {}}
        ),
        201,
    )
    assert exported["path"] == path
    assert exported["warnings"] == []
    assert exported["nodes"] > 0
    validate_canvas(json.loads(settled.vault.read_bytes(path)))
    reread = expect(settled.api.get("/api/canvas/file", params={"path": path}), 200)
    assert reread["warnings"] == []


def note_param_value(app: App, param: Json) -> str:
    """A note for a ``note`` parameter: the first note of its first type."""
    types = param.get("note_types") or []
    if not types:
        return UNTYPED_NOTE_PARAM
    rows = expect(
        app.api.post("/api/tables/query", json_body={"type": types[0], "limit": 1}),
        200,
    )["rows"]
    assert rows, f"no note of type {types[0]!r}"
    return str(rows[0]["name"])


def preset_params(app: App, preset: Json) -> dict[str, object]:
    params: dict[str, object] = {}
    for param in preset["params"]:
        if param["default"] is not None:
            params[param["name"]] = param["default"]
        elif param["type"] == "note":
            params[param["name"]] = note_param_value(app, param)
        else:
            raise AssertionError(f"no value for parameter {param!r}")
    return params


def test_scenario5_every_preset_runs_without_error(settled: App) -> None:
    """Scenario 5: every preset of ``GET /api/tables/presets`` runs without error."""
    presets = expect(settled.api.get("/api/tables/presets"), 200)
    assert presets["profile_id"] == PROFILE
    failures: dict[str, str] = {}
    for preset in presets["items"]:
        response = settled.api.post(
            f"/api/tables/presets/{preset['id']}/run",
            json_body={"params": preset_params(settled, preset)},
        )
        if response.status_code != 200:
            failures[preset["id"]] = f"{response.status_code} {response.text[:300]}"
    assert failures == {}


def test_scenario5_system_lineage_holds_seed_chain_and_new_run_only(
    settled: App,
) -> None:
    """Scenario 5: ``system_lineage`` of ``SYS-001`` holds the seed chain of 07 6.3,
    scenario 4's new run (its input is ``INP-261110-01``) and the sample deck's
    import note (its PPT target is ``SYS-001``), and none of ``SYS-002``'s notes."""
    result = run_preset(settled, LINEAGE_PRESET, {"system": "SYS-001"})
    assert result["root"] == LINEAGE_ROOT
    nodes = {node["path"] for node in result["graph"]["nodes"]}
    expected = LINEAGE_SEED_NOTES | {
        settled.memo.get("measurement_path", str),
        f"{settled.folder(PROFILE, 'ppt_imports')}/{DECK_IMPORT_NOTE}",
    }
    assert nodes == expected
    assert not nodes & LINEAGE_OTHER_SYSTEM


def test_scenario5_quality_overview_counts_match_the_vault(settled: App) -> None:
    """Scenario 5: ``quality_overview`` counts the runs per ``quality`` as the vault's
    ``sim_run`` notes hold them (the two seed runs and scenario 4's run, all ``ok``)."""
    result = run_preset(settled, QUALITY_PRESET, {})
    keys = [column["key"] for column in result["columns"]]
    rows = [dict(zip(keys, row, strict=True)) for row in result["rows"]]
    counted = {row["quality"]: row["runs"] for row in rows}
    runs = notes_of_type(settled.vault, "sim_run").values()
    assert counted == dict(Counter(data.get("quality") for data in runs))
    assert counted == {"ok": RUNS_AFTER_SCENARIO4}
