"""Tests for the JSON Canvas backend module (docs 05 chapter 5, 07 5.3)."""

from __future__ import annotations

import copy
import difflib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from backend.core.jsoncanvas import (
    CanvasParseError,
    CanvasViolation,
    dumps_canvas,
    find_violations,
    json_equal,
    loads_canvas,
    plan_save,
    reanchor,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CANVAS_DATA = Path(__file__).resolve().parent / "data" / "canvas"
OFFICIAL_SAMPLE_BYTES = (CANVAS_DATA / "official-sample.canvas").read_bytes()
CANVAS_CASES: dict[str, dict[str, Any]] = json.loads(
    (CANVAS_DATA / "canvas_cases.json").read_text(encoding="utf-8")
)
SEED_CANVAS_PATH = (
    REPO_ROOT / "sample_vault" / "90_Dashboards" / "Device lineage.canvas"
)

EXPECTED_VALID_CASES = 22
EXPECTED_INVALID_CASES = 34
MOVED_NODE_ID = "0ba565e7f30e0652"


def _text_node(**overrides: object) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": "a",
        "type": "text",
        "text": "hi",
        "x": 0,
        "y": 0,
        "width": 250,
        "height": 60,
    }
    node.update(overrides)
    return node


def _changed_lines(before: str, after: str) -> list[str]:
    return [
        line
        for line in difflib.unified_diff(
            before.split("\n"), after.split("\n"), lineterm="", n=0
        )
        if line[:1] in "+-" and line[:3] not in ("+++", "---")
    ]


def _as_browser_would_send(doc: Mapping[str, Any]) -> dict[str, Any]:
    """Mimic JSON.parse/JSON.stringify: integral floats lose their fraction and
    integer-shaped object keys move to the front in ascending numeric order."""
    return {key: _browser_value(value) for key, value in _browser_items(doc)}


def _browser_items(obj: Mapping[str, Any]) -> list[tuple[str, Any]]:
    index_keys = sorted((k for k in obj if k.isdigit()), key=int)
    other_keys = [k for k in obj if not k.isdigit()]
    return [(k, obj[k]) for k in index_keys + other_keys]


def _browser_value(value: object) -> object:
    if isinstance(value, Mapping):
        return _as_browser_would_send(value)
    if isinstance(value, list):
        return [_browser_value(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _violation_keys(violations: list[CanvasViolation]) -> set[tuple[str, str]]:
    return {(v.code, v.key or "") for v in violations}


# ---------- shared fixtures (07 5.3) ----------


def test_canvas_cases_have_documented_counts() -> None:
    assert len(CANVAS_CASES["valid"]) == EXPECTED_VALID_CASES
    assert len(CANVAS_CASES["invalid"]) == EXPECTED_INVALID_CASES


@pytest.mark.parametrize("name", sorted(CANVAS_CASES["valid"]))
def test_valid_case_has_no_violations(name: str) -> None:
    assert find_violations(CANVAS_CASES["valid"][name]) == []


@pytest.mark.parametrize("name", sorted(CANVAS_CASES["valid"]))
def test_valid_case_round_trips_through_dumps_and_loads(name: str) -> None:
    doc = CANVAS_CASES["valid"][name]
    text = dumps_canvas(doc)
    reloaded = loads_canvas(text.encode("utf-8"))
    assert reloaded == doc
    assert list(reloaded) == list(doc)


@pytest.mark.parametrize("name", sorted(CANVAS_CASES["invalid"]))
def test_invalid_case_has_schema_violation(name: str) -> None:
    violations = find_violations(CANVAS_CASES["invalid"][name])
    assert any(v.code == "schema" for v in violations)


def test_official_sample_has_no_violations() -> None:
    assert find_violations(loads_canvas(OFFICIAL_SAMPLE_BYTES)) == []


# ---------- reading (5.1) ----------


def test_dumps_official_sample_byte_identical() -> None:
    doc = loads_canvas(OFFICIAL_SAMPLE_BYTES)
    assert dumps_canvas(doc).encode("utf-8") == OFFICIAL_SAMPLE_BYTES


def test_dumps_empty_document_and_empty_arrays() -> None:
    assert dumps_canvas({}) == "{}"
    assert dumps_canvas(loads_canvas(b"{}")) == "{}"
    assert dumps_canvas({"nodes": []}) == '{\n\t"nodes":[]\n}'
    assert (
        dumps_canvas({"nodes": [], "edges": []}) == '{\n\t"nodes":[],\n\t"edges":[]\n}'
    )


def test_dumps_writes_other_top_level_keys_compact_on_one_line() -> None:
    doc = {"nodes": [], "metadata": {"version": "1.0", "tags": ["a", "한"]}}
    assert dumps_canvas(doc) == (
        '{\n\t"nodes":[],\n\t"metadata":{"version":"1.0","tags":["a","한"]}\n}'
    )


def test_dumps_non_finite_number_raises_value_error() -> None:
    with pytest.raises(ValueError):
        dumps_canvas({"nodes": [_text_node(x=float("nan"))]})


def test_loads_rejects_duplicate_keys_and_nan() -> None:
    cases = {
        b'{"nodes":[],"nodes":[]}': "duplicate_key",
        b'{"nodes":[{"id":"a","id":"b"}]}': "duplicate_key",
        b'{"nodes":[{"id":"a","x":NaN}]}': "non_finite_number",
        b'{"nodes":[{"id":"a","x":Infinity}]}': "non_finite_number",
        b'{"nodes":[{"id":"a","x":-Infinity}]}': "non_finite_number",
        b'{"nodes":[{"id":"a","x":1e400}]}': "non_finite_number",
    }
    for data, reason in cases.items():
        with pytest.raises(CanvasParseError) as excinfo:
            loads_canvas(data)
        assert excinfo.value.reason == reason, data


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"\xff\xfe{}", "not_utf8"),
        (b"{nodes:[]}", "not_json"),
        (b'{"nodes":[]} trailing', "not_json"),
        (b"[]", "not_object"),
        (b'"text"', "not_object"),
        (b'{"nodes":{}}', "bad_array"),
        (b'{"edges":"x"}', "bad_array"),
        (b'{"nodes":[1]}', "bad_array"),
        (b'{"edges":[null]}', "bad_array"),
    ],
)
def test_loads_unreadable_input_raises_with_reason(data: bytes, reason: str) -> None:
    with pytest.raises(CanvasParseError) as excinfo:
        loads_canvas(data)
    assert excinfo.value.reason == reason
    assert isinstance(excinfo.value, ValueError)


def test_loads_deeply_nested_value_raises_not_json() -> None:
    depth = 100_000
    data = b'{"nodes":[{"id":"a","x":' + b"[" * depth + b"]" * depth + b"}]}"
    with pytest.raises(CanvasParseError) as excinfo:
        loads_canvas(data)
    assert excinfo.value.reason == "not_json"


@pytest.mark.parametrize("data", [b"", b"   ", b"\n\t \r\n", b"\xef\xbb\xbf"])
def test_loads_empty_or_whitespace_file_reads_as_empty_document(data: bytes) -> None:
    assert loads_canvas(data) == {}


def test_loads_strips_bom_and_dumps_does_not_write_it() -> None:
    doc = loads_canvas(b"\xef\xbb\xbf" + OFFICIAL_SAMPLE_BYTES)
    assert dumps_canvas(doc).encode("utf-8") == OFFICIAL_SAMPLE_BYTES


def test_loads_keeps_key_order_number_text_and_unknown_keys() -> None:
    data = (
        b'{"zz":1,"nodes":[{"type":"note","id":"a","x":100.0,"weird":{"2":1,"1":2}}]}'
    )
    doc = loads_canvas(data)
    assert list(doc) == ["zz", "nodes"]
    node = doc["nodes"][0]
    assert list(node) == ["type", "id", "x", "weird"]
    assert isinstance(node["x"], float)
    assert list(node["weird"]) == ["2", "1"]


def test_loads_does_not_fill_in_missing_arrays() -> None:
    assert loads_canvas(b'{"edges":[]}') == {"edges": []}


# ---------- json_equal (5.3) ----------


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (100, 100.0, True),
        ({"a": 1, "b": 2}, {"b": 2, "a": 1}, True),
        ([1, 2], [2, 1], False),
        ([1, 2], [1, 2, 3], False),
        (True, 1, False),
        (False, 0, False),
        (1, True, False),
        (True, True, True),
        (None, None, True),
        (None, 0, False),
        ("1", 1, False),
        ({"a": 1}, {"a": 1, "b": None}, False),
        ({"a": [1, {"b": 2.0}]}, {"a": [1.0, {"b": 2}]}, True),
    ],
)
def test_json_equal_compares_json_values(
    left: object, right: object, expected: bool
) -> None:
    assert json_equal(left, right) is expected


# ---------- validation before save (5.2) ----------


def test_find_violations_schema_key_names_location_and_keyword() -> None:
    doc = {
        "nodes": [
            {"id": "a", "type": "text", "text": "t", "x": 0, "y": 0, "height": 1},
            _text_node(id="b", color="red"),
            _text_node(id="c", type="note"),
        ]
    }
    violations = find_violations(doc)
    by_element = {(v.element_id, v.key): v for v in violations}
    missing_width = by_element[("a", "width:required")]
    assert missing_width.code == "schema"
    assert missing_width.scope == "node"
    assert missing_width.value is None
    assert by_element[("b", "color:pattern")].value == '"red"'
    assert by_element[("c", "type:enum")].value == '"note"'


def test_find_violations_document_scope_for_bad_top_level_arrays() -> None:
    violations = find_violations({"nodes": {}})
    assert [(v.code, v.scope, v.element_id, v.key) for v in violations] == [
        ("schema", "document", None, "nodes:type")
    ]


def test_find_violations_top_level_array_is_document_violation() -> None:
    violations = find_violations([])  # type: ignore[arg-type]
    assert [(v.code, v.scope) for v in violations] == [("schema", "document")]


def test_find_violations_duplicate_id_across_nodes_and_edges() -> None:
    doc = {
        "nodes": [_text_node(id="a")],
        "edges": [{"id": "a", "fromNode": "a", "toNode": "a"}],
    }
    violations = find_violations(doc)
    assert [(v.code, v.scope, v.element_id) for v in violations] == [
        ("duplicate_id", "edge", "a")
    ]


def test_find_violations_dangling_edge_names_missing_endpoint() -> None:
    doc = {
        "nodes": [_text_node(id="a")],
        "edges": [{"id": "e", "fromNode": "a", "toNode": "zzz"}],
    }
    violations = find_violations(doc)
    assert [(v.code, v.scope, v.element_id, v.key, v.value) for v in violations] == [
        ("dangling_edge", "edge", "e", "toNode", '"zzz"')
    ]


def test_find_violations_non_positive_size() -> None:
    doc = {"nodes": [_text_node(width=0, height=-5)]}
    assert _violation_keys(find_violations(doc)) == {
        ("non_positive_size", "width"),
        ("non_positive_size", "height"),
    }


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "a\\b.md",
        "../outside.md",
        "notes/../../x.md",
        ".obsidian/workspace.json",
        "notes/.hidden.md",
    ],
)
def test_find_violations_bad_file_path_on_file_and_background(path: str) -> None:
    doc = {
        "nodes": [
            {"id": "f", "type": "file", "file": path, "x": 0, "y": 0}
            | {"width": 1, "height": 1},
            {"id": "g", "type": "group", "background": path, "x": 0, "y": 0}
            | {"width": 1, "height": 1},
        ]
    }
    violations = [v for v in find_violations(doc) if v.code == "bad_file_path"]
    assert {(v.element_id, v.key, v.value) for v in violations} == {
        ("f", "file", json.dumps(path)),
        ("g", "background", json.dumps(path)),
    }


def test_find_violations_accepts_ordinary_vault_paths() -> None:
    doc = {
        "nodes": [
            {"id": "f", "type": "file", "file": "22_Runs/2026 R01 a.b.md", "x": 0}
            | {"y": 0, "width": 1, "height": 1},
            {"id": "g", "type": "group", "background": "_attachments/bg.png"}
            | {"x": 0, "y": 0, "width": 1, "height": 1},
        ]
    }
    assert find_violations(doc) == []


def test_find_violations_unhashable_node_type_reports_schema_without_crashing() -> None:
    doc = {"nodes": [_text_node(type=["text"])], "edges": [{"id": "e"}]}
    keys = _violation_keys(find_violations(doc))
    assert ("schema", "type:enum") in keys
    assert ("schema", "fromNode:required") in keys


def test_violation_as_dict_has_api_fields() -> None:
    violation = CanvasViolation("schema", "node", "a", "x:type", "1.5", "msg")
    assert violation.as_dict() == {
        "code": "schema",
        "scope": "node",
        "element_id": "a",
        "key": "x:type",
        "value": "1.5",
        "message": "msg",
    }


def test_violation_identity_ignores_message() -> None:
    left = CanvasViolation("schema", "node", "a", "x:type", '"1"', "one text")
    right = CanvasViolation("schema", "node", "a", "x:type", '"1"', "other text")
    assert left == right
    assert hash(left) == hash(right)


# ---------- reanchor and save planning (5.3) ----------


def test_save_noop_after_browser_roundtrip_writes_nothing() -> None:
    disk_text = (
        "{\n"
        '\t"nodes":[\n'
        '\t\t{"id":"a","type":"text","text":"t","x":100.0,"y":0,"width":250,'
        '"height":60,"extra":{"b":1,"10":2,"2":3}}\n'
        "\t],\n"
        '\t"edges":[],\n'
        '\t"metadata":{"scale":1.0,"1":"x"}\n'
        "}"
    )
    on_disk = loads_canvas(disk_text.encode())
    incoming = _as_browser_would_send(copy.deepcopy(on_disk))
    assert incoming["nodes"][0]["x"] == 100
    assert list(incoming["nodes"][0]["extra"]) == ["2", "10", "b"]

    plan = plan_save(incoming, on_disk)

    assert plan.text is None
    assert plan.new_violations == []
    assert dumps_canvas(reanchor(incoming, on_disk)) == disk_text


def test_save_noop_on_official_sample_after_browser_roundtrip() -> None:
    on_disk = loads_canvas(OFFICIAL_SAMPLE_BYTES)
    incoming = _as_browser_would_send(json.loads(json.dumps(on_disk)))
    assert plan_save(incoming, on_disk).text is None


def test_save_moved_node_changes_exactly_one_line() -> None:
    on_disk = loads_canvas(OFFICIAL_SAMPLE_BYTES)
    incoming = _as_browser_would_send(copy.deepcopy(on_disk))
    moved = next(n for n in incoming["nodes"] if n["id"] == MOVED_NODE_ID)
    # The browser rebuilds the object, so its key order is not the disk order.
    rebuilt = {"x": 420, "y": -380} | {
        k: v for k, v in moved.items() if k not in ("x", "y")
    }
    incoming["nodes"] = [rebuilt if n is moved else n for n in incoming["nodes"]]

    plan = plan_save(incoming, on_disk)

    assert plan.text is not None
    diff = _changed_lines(OFFICIAL_SAMPLE_BYTES.decode(), plan.text)
    assert len(diff) == 2
    assert diff[0].startswith(f'-\t\t{{"id":"{MOVED_NODE_ID}"')
    assert diff[1] == (
        f'+\t\t{{"id":"{MOVED_NODE_ID}","type":"file","file":"spec/1.0.md",'
        '"x":420,"y":-380,"width":400,"height":400}'
    )


def test_save_preserves_unknown_node_type_and_unknown_keys_at_three_levels() -> None:
    disk_text = (
        "{\n"
        '\t"nodes":[\n'
        '\t\t{"id":"a","styleAttributes":{},"type":"text","text":"t","x":0,"y":0,'
        '"width":250,"height":60,"zz":[1,{"k":null}]},\n'
        '\t\t{"id":"p","type":"plugin-chart","x":10,"y":10,"width":100,"height":100,'
        '"payload":{"series":[1,2]}}\n'
        "\t],\n"
        '\t"edges":[\n'
        '\t\t{"id":"e","fromNode":"a","toNode":"p","styleAttributes":{"path":"dotted"}}\n'
        "\t],\n"
        '\t"metadata":{"version":"1.0-1.0","frontmatter":{}}\n'
        "}"
    )
    on_disk = loads_canvas(disk_text.encode())
    incoming = _as_browser_would_send(copy.deepcopy(on_disk))
    incoming["nodes"][0]["text"] = "changed"

    plan = plan_save(incoming, on_disk)

    assert plan.new_violations == []
    assert plan.text is not None
    assert plan.text == disk_text.replace('"text":"t"', '"text":"changed"')
    assert [v.key for v in plan.carried] == ["type:enum"]


def test_save_does_not_materialise_defaults() -> None:
    disk_text = (
        "{\n"
        '\t"nodes":[\n'
        '\t\t{"id":"g","type":"group","x":0,"y":0,"width":10,"height":10},\n'
        '\t\t{"id":"a","type":"text","text":"t","x":0,"y":0,"width":1,"height":1}\n'
        "\t],\n"
        '\t"edges":[\n'
        '\t\t{"id":"e","fromNode":"g","toNode":"a"}\n'
        "\t]\n"
        "}"
    )
    on_disk = loads_canvas(disk_text.encode())
    incoming = copy.deepcopy(on_disk)
    incoming["nodes"][1]["x"] = 5

    plan = plan_save(incoming, on_disk)

    assert plan.text is not None
    for default_key in ("toEnd", "fromEnd", "fromSide", "toSide", "backgroundStyle"):
        assert default_key not in plan.text
    assert plan.text == disk_text.replace('"t","x":0', '"t","x":5')


def test_save_new_violation_rejected_and_preexisting_violation_carried() -> None:
    on_disk = {
        "nodes": [
            {"id": "u", "type": "note", "x": 0, "y": 0, "width": 10, "height": 10},
            _text_node(id="a"),
        ],
        "edges": [{"id": "e", "fromNode": "a", "toNode": "gone"}],
    }
    moved_unknown = copy.deepcopy(on_disk)
    moved_unknown["nodes"][0]["x"] = 300
    moved_unknown["nodes"].reverse()

    accepted = plan_save(moved_unknown, on_disk)

    assert accepted.new_violations == []
    assert _violation_keys(accepted.carried) == {
        ("schema", "type:enum"),
        ("dangling_edge", "toNode"),
    }
    assert accepted.text is not None

    with_new_problem = copy.deepcopy(moved_unknown)
    with_new_problem["nodes"].append(_text_node(id="b", color="red", x=1.5))

    rejected = plan_save(with_new_problem, on_disk)

    assert _violation_keys(rejected.new_violations) == {
        ("schema", "color:pattern"),
        ("schema", "x:type"),
    }
    assert {v.element_id for v in rejected.new_violations} == {"b"}
    assert len(rejected.carried) == len(accepted.carried)


def test_save_changed_invalid_value_is_a_new_violation() -> None:
    on_disk = {"nodes": [_text_node(color="red")]}
    incoming = {"nodes": [_text_node(color="blue")]}
    plan = plan_save(incoming, on_disk)
    assert [(v.key, v.value) for v in plan.new_violations] == [
        ("color:pattern", '"blue"')
    ]


def test_save_new_file_rejects_any_violation() -> None:
    plan = plan_save({"nodes": [_text_node(type="note")]}, None)
    assert [v.key for v in plan.new_violations] == ["type:enum"]
    assert plan.carried == []


def test_save_new_file_valid_document_produces_text() -> None:
    doc = {"nodes": [_text_node()], "edges": []}
    plan = plan_save(doc, None)
    assert plan.new_violations == []
    assert plan.text == dumps_canvas(doc)


def test_reanchor_follows_disk_top_level_order_and_appends_new_keys() -> None:
    on_disk = {"edges": [], "meta": 1, "nodes": []}
    incoming = {"nodes": [], "extra": True, "edges": []}
    result = reanchor(incoming, on_disk)
    assert list(result) == ["edges", "nodes", "extra"]


def test_reanchor_merges_changed_element_in_disk_key_order() -> None:
    on_disk = {"nodes": [_text_node(id="a", x=1.0, old="gone")]}
    edited = {"text": "edited", "type": "text", "id": "a", "new": 1}
    edited |= {"height": 60, "width": 250, "y": 0, "x": 1}
    incoming = {"nodes": [edited]}

    node = reanchor(incoming, on_disk)["nodes"][0]

    assert list(node) == ["id", "type", "text", "x", "y", "width", "height", "new"]
    assert node["text"] == "edited"
    assert isinstance(node["x"], float)


def test_reanchor_keeps_incoming_array_order_and_drops_removed_elements() -> None:
    on_disk = {"nodes": [_text_node(id="a"), _text_node(id="b"), _text_node(id="c")]}
    incoming = {"nodes": [_text_node(id="c"), _text_node(id="a")]}
    result = reanchor(incoming, on_disk)
    assert [n["id"] for n in result["nodes"]] == ["c", "a"]


def test_reanchor_does_not_mutate_inputs() -> None:
    on_disk = {"nodes": [_text_node(id="a")]}
    incoming = {"nodes": [_text_node(id="a", x=7)]}
    snapshot = (copy.deepcopy(on_disk), copy.deepcopy(incoming))
    result = reanchor(incoming, on_disk)
    result["nodes"][0]["y"] = 99
    assert (on_disk, incoming) == snapshot


# ---------- the seed canvas (sample_vault) ----------


def test_seed_canvas_reads_without_violations() -> None:
    doc = loads_canvas(SEED_CANVAS_PATH.read_bytes())
    assert find_violations(doc) == []
    assert len(doc["nodes"]) > 0 and len(doc["edges"]) > 0


def test_seed_canvas_unchanged_save_writes_nothing_despite_indented_layout() -> None:
    on_disk = loads_canvas(SEED_CANVAS_PATH.read_bytes())
    incoming = _as_browser_would_send(json.loads(json.dumps(on_disk)))
    assert plan_save(incoming, on_disk).text is None


def test_seed_canvas_moved_node_is_rewritten_in_obsidian_layout() -> None:
    on_disk = loads_canvas(SEED_CANVAS_PATH.read_bytes())
    incoming = copy.deepcopy(on_disk)
    incoming["nodes"][0]["x"] = -40

    plan = plan_save(incoming, on_disk)

    assert plan.text is not None
    assert plan.new_violations == []
    assert plan.text.startswith('{\n\t"nodes":[\n\t\t{"id":')
    assert not plan.text.endswith("\n")
    assert json_equal(loads_canvas(plan.text.encode()), incoming)
