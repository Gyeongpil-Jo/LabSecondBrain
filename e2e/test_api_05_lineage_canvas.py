"""Scenario 5: lineage ``.canvas`` and cross queries (docs 07 6.1, API column).

The switch to ``device-lineage-eln`` is also the first of scenario 6's three
switches; its hash comparison is checked here.
"""

from __future__ import annotations

import copy
import json
import math

import jsonschema
import pytest

from e2e.conftest import (
    REPO_ROOT,
    App,
    Json,
    ProfileLists,
    ProfileSwitch,
    expect,
    if_match,
    notes_of_type,
    profile_lists,
    switch_profile,
)

pytestmark = pytest.mark.e2e

FROM_PROFILE = "evidence-lab"
PROFILE = "device-lineage-eln"
CANVAS_NAME = "Device lineage.canvas"
EXPORT_NAME = "E2E lineage export.canvas"
CANVAS_SCHEMA = REPO_ROOT / "backend/core/schemas/jsoncanvas-1.0.schema.json"
RUN_OUTPUTS = ("Ic", "Rn", "IcRn")
MOVE_BY = 40
# 07 6.3 (and backend/tests/test_sample_data.py): the device heading top_icrn_short.
TOP_ICRN_SHORT_DEVICE = "G-JJ-003"
UNTYPED_NOTE_PARAM = "Fraunhofer pattern"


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


def test_scenario5_switch_to_device_lineage_changes_only_the_seed_raw_run(
    settled: App,
) -> None:
    """Scenarios 5 and 6: after ``PUT /api/profiles/active`` and the settle wait no
    ``.md``/``.canvas`` file is gone or moved, and the only changed hash is the new
    profile's seed raw run (analysed automatically)."""
    settled.memo.put(f"lists:{FROM_PROFILE}", profile_lists(settled))
    switch = switch_profile(settled, PROFILE)
    settled.memo.put(f"switch:{PROFILE}", switch)
    assert switch.response["active"] == PROFILE
    assert len(switch.awaiting_analysis) == 1, switch.awaiting_analysis
    assert switch.removed == set()
    assert switch.added == set()
    assert switch.changed == set(switch.awaiting_analysis)


def test_scenario5_seed_iv_gate_run_gets_ic_rn_icrn(settled: App) -> None:
    """Scenario 5: meanwhile the first tick analysed the seed ``IV-gate`` run and filled
    ``Ic``, ``Rn``, ``IcRn`` (01 9.5)."""
    switch = settled.memo.get(f"switch:{PROFILE}", ProfileSwitch)
    data = settled.vault.frontmatter(switch.awaiting_analysis[0])
    assert data["kind"] == "IV-gate"
    assert data["status"] == "processed"
    for key in RUN_OUTPUTS:
        value = data[key]
        assert isinstance(value, int | float) and math.isfinite(value), (key, value)


def test_scenario5_switch_changes_template_and_preset_lists(settled: App) -> None:
    """Scenario 6 (first switch): the template and preset lists change."""
    before = settled.memo.get(f"lists:{FROM_PROFILE}", ProfileLists)
    after = profile_lists(settled)
    settled.memo.put(f"lists:{PROFILE}", after)
    assert after.profile_id == PROFILE
    assert after.entity_types != before.entity_types
    assert after.preset_ids != before.preset_ids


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


def test_scenario5_top_icrn_short_first_row_is_the_sample_contract_device(
    settled: App,
) -> None:
    """Scenario 5: ``top_icrn_short``'s first row is the device 07 6.3 names, with
    its ``L`` and best ``IcRn`` as the vault holds them."""
    result = expect(
        settled.api.post(
            "/api/tables/presets/top_icrn_short/run", json_body={"params": {}}
        ),
        200,
    )
    keys = [column["key"] for column in result["columns"]]
    assert result["rows"], result
    first = dict(zip(keys, result["rows"][0], strict=True))
    assert first["device"]["name"] == TOP_ICRN_SHORT_DEVICE
    device = settled.vault.frontmatter(first["device"]["path"])
    assert first["L_nm"] == device["L"]
    best = max(
        data["IcRn"]
        for data in notes_of_type(settled.vault, "run").values()
        if data.get("device") == f"[[{TOP_ICRN_SHORT_DEVICE}]]"
        and isinstance(data.get("IcRn"), int | float)
    )
    assert first["IcRn_max_uV"] == pytest.approx(best)
