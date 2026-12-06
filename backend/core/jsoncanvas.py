"""JSON Canvas 1.0 documents: tolerant reading, validation before save and
serialisation in Obsidian's own layout (docs 05 chapter 5, D-22).

A document is the ``dict`` that ``json.loads`` returns; it is never converted to a
model, so key order, unknown keys and absent optional properties survive. Every
function here is pure: the router and ``VaultWriter`` do the file I/O.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from jsonschema import Draft202012Validator, ValidationError

if TYPE_CHECKING:  # the graph types; imported for annotations only, keeping I/O out
    from backend.core.lineage_service import LineageGraph, LineageNode

SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "jsoncanvas-1.0.schema.json"

CanvasParseReason = Literal[
    "not_utf8",
    "not_json",
    "duplicate_key",
    "non_finite_number",
    "not_object",
    "bad_array",
]
ViolationCode = Literal[
    "schema", "duplicate_id", "dangling_edge", "non_positive_size", "bad_file_path"
]
ViolationScope = Literal["document", "node", "edge"]

NODES_KEY = "nodes"
EDGES_KEY = "edges"
ELEMENT_ARRAY_SCOPES: dict[str, ViolationScope] = {NODES_KEY: "node", EDGES_KEY: "edge"}
EDGE_ENDPOINT_KEYS = ("fromNode", "toNode")
NODE_SIZE_KEYS = ("width", "height")
NODE_PATH_KEYS = {"file": "file", "group": "background"}

_UTF8_BOM = b"\xef\xbb\xbf"
_JSON_WHITESPACE = " \t\n\r"
_COMPACT_SEPARATORS = (",", ":")
_ELEMENT_INDENT = "\t\t"
_MEMBER_INDENT = "\t"
_PATH_SEPARATOR = "/"


class CanvasParseError(ValueError):
    """A ``.canvas`` file that cannot be read without losing or changing values."""

    def __init__(self, reason: CanvasParseReason, message: str) -> None:
        super().__init__(message)
        self.reason: CanvasParseReason = reason


@dataclass(frozen=True)
class CanvasViolation:
    """One rule violation. Identity is ``(code, scope, element_id, key, value)``;
    ``value`` is the JSON text of the offending value and ``message`` is prose."""

    code: ViolationCode
    scope: ViolationScope
    element_id: str | None
    key: str | None
    value: str | None
    message: str = field(compare=False)

    def as_dict(self) -> dict[str, str | None]:
        return asdict(self)


@dataclass(frozen=True)
class CanvasSavePlan:
    """Outcome of ``plan_save``. ``text`` is ``None`` when the serialised result
    equals the file on disk (nothing to write). A non-empty ``new_violations``
    means the save must be refused; ``carried`` are pre-existing violations that
    are passed through and reported as warnings."""

    text: str | None
    new_violations: list[CanvasViolation]
    carried: list[CanvasViolation]


# ---------- reading (05 5.1) ----------


def loads_canvas(data: bytes) -> dict[str, Any]:
    """Parse a ``.canvas`` file leniently but without silently changing values."""
    text = _decode_utf8(data)
    if not text.strip(_JSON_WHITESPACE):
        return {}
    return _as_canvas_document(_parse_json(text))


def _decode_utf8(data: bytes) -> str:
    try:
        return data.removeprefix(_UTF8_BOM).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CanvasParseError("not_utf8", f"canvas is not UTF-8: {exc}") from exc


def _parse_json(text: str) -> object:
    try:
        return json.loads(
            text,
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except json.JSONDecodeError as exc:
        raise CanvasParseError("not_json", f"canvas is not JSON: {exc}") from exc
    except RecursionError:
        raise CanvasParseError("not_json", "canvas nests values too deeply") from None


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CanvasParseError("duplicate_key", f"duplicate key {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str) -> float:
    raise CanvasParseError("non_finite_number", f"non-finite number {name}")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise CanvasParseError("non_finite_number", f"number {text} is not finite")
    return value


def _as_canvas_document(doc: object) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise CanvasParseError("not_object", "canvas top level is not a JSON object")
    for key in ELEMENT_ARRAY_SCOPES:
        if key not in doc:
            continue
        items = doc[key]
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise CanvasParseError("bad_array", f"{key!r} is not an array of objects")
    return doc


# ---------- serialisation (05 5.3) ----------


def dumps_canvas(doc: Mapping[str, Any]) -> str:
    """Serialise in the layout Obsidian writes: tab indent, one element per line,
    LF line ends, no trailing newline. Raises ``ValueError`` on NaN/Infinity."""
    if not doc:
        return "{}"
    members = [_dump_member(key, value) for key, value in doc.items()]
    return "{\n" + ",\n".join(members) + "\n}"


def _dump_member(key: str, value: object) -> str:
    name = _compact_json(key)
    if key in ELEMENT_ARRAY_SCOPES and isinstance(value, list):
        return f"{_MEMBER_INDENT}{name}:{_dump_element_array(value)}"
    return f"{_MEMBER_INDENT}{name}:{_compact_json(value)}"


def _dump_element_array(items: list[Any]) -> str:
    if not items:
        return "[]"
    rows = ",\n".join(_ELEMENT_INDENT + _compact_json(item) for item in items)
    return "[\n" + rows + "\n" + _MEMBER_INDENT + "]"


def _compact_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, separators=_COMPACT_SEPARATORS, allow_nan=False
    )


def json_equal(a: object, b: object) -> bool:
    """JSON value equality: object key order is ignored, arrays compare in order,
    numbers compare numerically (``100 == 100.0``) and booleans are not numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_json_number(a) and _is_json_number(b):
        return a == b
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(json_equal, a, b))
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    return a is None and b is None


def _is_json_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


# ---------- validation before save (05 5.2) ----------


def find_violations(doc: Mapping[str, Any]) -> list[CanvasViolation]:
    """Schema errors plus the rules the schema cannot express."""
    violations = [_schema_violation(doc, error) for error in _schema_errors(doc)]
    if isinstance(doc, Mapping):
        violations.extend(_duplicate_id_violations(doc))
        violations.extend(_dangling_edge_violations(doc))
        violations.extend(_non_positive_size_violations(doc))
        violations.extend(_bad_file_path_violations(doc))
    return violations


@cache
def _schema_validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _schema_errors(doc: object) -> Iterator[ValidationError]:
    return _schema_validator().iter_errors(doc)


def _schema_violation(doc: object, error: ValidationError) -> CanvasViolation:
    path = list(error.absolute_path)
    scope, element, location = _locate(doc, path)
    keyword = str(error.validator)
    value: str | None = _identity_json(error.instance)
    if keyword == "required":
        location = [*location, _missing_property(error)]
        value = None
    key = f"{_PATH_SEPARATOR.join(location)}:{keyword}"
    return CanvasViolation(
        "schema", scope, _element_id(element), key, value, error.message
    )


def _locate(
    doc: object, path: list[str | int]
) -> tuple[ViolationScope, Any, list[str]]:
    """Split an instance path into the element it falls in and the rest."""
    head = path[0] if path else None
    in_element_array = isinstance(head, str) and head in ELEMENT_ARRAY_SCOPES
    if len(path) >= 2 and in_element_array and isinstance(doc, Mapping):
        element = doc[head][path[1]]
        return ELEMENT_ARRAY_SCOPES[head], element, [str(p) for p in path[2:]]
    return "document", None, [str(p) for p in path]


def _missing_property(error: ValidationError) -> str:
    required = [str(name) for name in error.validator_value]
    instance = error.instance if isinstance(error.instance, Mapping) else {}
    missing = [name for name in required if name not in instance]
    for name in missing:
        if error.message == f"{name!r} is a required property":
            return name
    return missing[0] if missing else ""


def _element_id(element: object) -> str | None:
    if isinstance(element, Mapping) and isinstance(element.get("id"), str):
        return element["id"]
    return None


def _identity_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, separators=_COMPACT_SEPARATORS, sort_keys=True
    )


def _elements(doc: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    items = doc.get(key)
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, Mapping)]


def _duplicate_id_violations(doc: Mapping[str, Any]) -> Iterator[CanvasViolation]:
    seen: set[str] = set()
    for array_key, scope in ELEMENT_ARRAY_SCOPES.items():
        for element in _elements(doc, array_key):
            element_id = _element_id(element)
            if element_id is None:
                continue
            if element_id in seen:
                yield CanvasViolation(
                    "duplicate_id",
                    scope,
                    element_id,
                    "id",
                    _identity_json(element_id),
                    f"id {element_id!r} is used more than once",
                )
            seen.add(element_id)


def _dangling_edge_violations(doc: Mapping[str, Any]) -> Iterator[CanvasViolation]:
    node_ids = {_element_id(node) for node in _elements(doc, NODES_KEY)}
    for edge in _elements(doc, EDGES_KEY):
        for endpoint_key in EDGE_ENDPOINT_KEYS:
            target = edge.get(endpoint_key)
            if isinstance(target, str) and target not in node_ids:
                yield CanvasViolation(
                    "dangling_edge",
                    "edge",
                    _element_id(edge),
                    endpoint_key,
                    _identity_json(target),
                    f"{endpoint_key} {target!r} names no node",
                )


def _non_positive_size_violations(
    doc: Mapping[str, Any],
) -> Iterator[CanvasViolation]:
    for node in _elements(doc, NODES_KEY):
        for size_key in NODE_SIZE_KEYS:
            size = node.get(size_key)
            if _is_json_number(size) and size <= 0:
                yield CanvasViolation(
                    "non_positive_size",
                    "node",
                    _element_id(node),
                    size_key,
                    _identity_json(size),
                    f"{size_key} must be greater than 0",
                )


def _bad_file_path_violations(doc: Mapping[str, Any]) -> Iterator[CanvasViolation]:
    for node in _elements(doc, NODES_KEY):
        node_type = node.get("type")
        path_key = NODE_PATH_KEYS.get(node_type) if isinstance(node_type, str) else None
        path = node.get(path_key) if path_key else None
        if path_key and isinstance(path, str) and _is_bad_vault_path(path):
            yield CanvasViolation(
                "bad_file_path",
                "node",
                _element_id(node),
                path_key,
                _identity_json(path),
                f"{path_key} {path!r} is not a plain vault-relative path",
            )


def _is_bad_vault_path(path: str) -> bool:
    if path.startswith(_PATH_SEPARATOR) or "\\" in path:
        return True
    return any(part.startswith(".") for part in path.split(_PATH_SEPARATOR))


# ---------- reanchoring and save planning (05 5.3) ----------

AnchorValue = Callable[[str, Any, Any], Any]


def reanchor(incoming: dict[str, Any], on_disk: Mapping[str, Any]) -> dict[str, Any]:
    """Fit a document sent by the browser onto the one on disk so that untouched
    elements and values keep their disk form (key order, ``100.0``)."""
    return _merge_in_disk_order(incoming, on_disk, _anchor_document_member)


def _merge_in_disk_order(
    incoming: Mapping[str, Any], on_disk: Mapping[str, Any], anchor: AnchorValue
) -> dict[str, Any]:
    merged = {
        key: anchor(key, incoming[key], on_disk[key])
        for key in on_disk
        if key in incoming
    }
    for key, value in incoming.items():
        if key not in on_disk:
            merged[key] = copy.deepcopy(value)
    return merged


def _anchor_document_member(key: str, value: object, disk_value: object) -> object:
    is_element_array = key in ELEMENT_ARRAY_SCOPES
    if is_element_array and isinstance(value, list) and isinstance(disk_value, list):
        return _anchor_elements(value, disk_value)
    return _anchor_value(key, value, disk_value)


def _anchor_value(_key: str, value: object, disk_value: object) -> object:
    return copy.deepcopy(disk_value if json_equal(value, disk_value) else value)


def _anchor_elements(items: list[Any], disk_items: list[Any]) -> list[Any]:
    disk_by_id = _unique_elements_by_id(disk_items)
    return [_anchor_element(item, disk_by_id) for item in items]


def _unique_elements_by_id(items: list[Any]) -> dict[str, Mapping[str, Any]]:
    ids = [_element_id(item) for item in items]
    counts = Counter(element_id for element_id in ids if element_id is not None)
    return {
        element_id: item
        for element_id, item in zip(ids, items, strict=True)
        if element_id is not None and counts[element_id] == 1
    }


def _anchor_element(
    item: object, disk_by_id: Mapping[str, Mapping[str, Any]]
) -> object:
    element_id = _element_id(item)
    disk_item = disk_by_id.get(element_id) if element_id is not None else None
    if disk_item is None or not isinstance(item, Mapping):
        return copy.deepcopy(item)
    if json_equal(item, disk_item):
        return copy.deepcopy(disk_item)
    return _merge_in_disk_order(item, disk_item, _anchor_value)


def plan_save(
    incoming: dict[str, Any], on_disk: Mapping[str, Any] | None
) -> CanvasSavePlan:
    """Decide what a save writes. ``on_disk`` is ``None`` for a new file, where
    every violation is new; otherwise only violations absent on disk are new."""
    if on_disk is None:
        return CanvasSavePlan(dumps_canvas(incoming), find_violations(incoming), [])
    result = reanchor(incoming, on_disk)
    preexisting = set(find_violations(on_disk))
    violations = find_violations(result)
    text = dumps_canvas(result)
    return CanvasSavePlan(
        text=None if text == dumps_canvas(on_disk) else text,
        new_violations=[v for v in violations if v not in preexisting],
        carried=[v for v in violations if v in preexisting],
    )


# ---------- exporting a lineage graph as a new canvas (05 5.4) ----------

# 05 5.4 (검토 필요): server layout grid and the default node size.
LINEAGE_COLUMN_SPACING: Final = 440
LINEAGE_ROW_SPACING: Final = 180
LINEAGE_NODE_WIDTH: Final = 320
LINEAGE_NODE_HEIGHT: Final = 140
LINEAGE_EDGE_FROM_SIDE: Final = "right"
LINEAGE_EDGE_TO_SIDE: Final = "left"
CANVAS_ID_HEX_CHARS: Final = 16
ROUND_HALF: Final = 0.5


@dataclass(frozen=True)
class Box:
    """A node position sent by the browser; a missing size takes the default."""

    x: float
    y: float
    width: float | None = None
    height: float | None = None


class _IdAllocator:
    """Element ids from ``sha256(input)``; a clash re-hashes ``input + "\\nN"``."""

    def __init__(self) -> None:
        self._taken: set[str] = set()

    def allocate(self, text: str) -> str:
        candidate = _short_hash(text)
        suffix = 0
        while candidate in self._taken:
            suffix += 1
            candidate = _short_hash(f"{text}\n{suffix}")
        self._taken.add(candidate)
        return candidate


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:CANVAS_ID_HEX_CHARS]


def _round_half_up(value: float) -> int:
    return math.floor(value + ROUND_HALF)


def _lineage_name_key(node: LineageNode) -> tuple[int, str, str]:
    name = unicodedata.normalize("NFC", node.name).casefold()
    return node.column, name, node.path


def _server_layout(nodes: Sequence[LineageNode]) -> dict[str, Box]:
    """Columns from ``LineageNode.column``, rows by NFC casefold name (05 5.4)."""
    rows: Counter[int] = Counter()
    boxes: dict[str, Box] = {}
    for node in nodes:
        row = rows[node.column]
        rows[node.column] += 1
        boxes[node.path] = Box(
            x=node.column * LINEAGE_COLUMN_SPACING,
            y=row * LINEAGE_ROW_SPACING,
        )
    return boxes


def _lineage_boxes(
    nodes: Sequence[LineageNode], positions: Mapping[str, Box] | None
) -> Mapping[str, Box]:
    """The browser's positions when every node has one, else the server layout."""
    if positions and all(node.path in positions for node in nodes):
        return positions
    return _server_layout(nodes)


def _lineage_file_node(node_id: str, node: LineageNode, box: Box) -> dict[str, Any]:
    width = LINEAGE_NODE_WIDTH if box.width is None else box.width
    height = LINEAGE_NODE_HEIGHT if box.height is None else box.height
    item: dict[str, Any] = {
        "id": node_id,
        "type": "file",
        "file": node.path,
        "x": _round_half_up(box.x),
        "y": _round_half_up(box.y),
        "width": _round_half_up(width),
        "height": _round_half_up(height),
    }
    if node.color is not None:
        item["color"] = node.color
    return item


def build_lineage_canvas(
    graph: LineageGraph, positions: Mapping[str, Box] | None
) -> dict[str, Any]:
    """A new canvas document for a lineage graph (05 5.4).

    ``file`` nodes in column, row order; ``right`` → ``left`` edges from parent to
    child labelled with the link field; ids are the first 16 hex characters of
    ``sha256("node\\n" + path)`` and ``sha256("edge\\n" + parent + "\\n" + field +
    "\\n" + child)``. ``missing`` links do not become nodes. Validate the result
    with ``find_violations`` before writing it.
    """
    ordered = sorted(graph.nodes, key=_lineage_name_key)
    boxes = _lineage_boxes(ordered, positions)
    ids = _IdAllocator()
    node_ids: dict[str, str] = {}
    nodes: list[dict[str, Any]] = []
    for node in ordered:
        node_id = ids.allocate(f"node\n{node.path}")
        node_ids[node.path] = node_id
        nodes.append(_lineage_file_node(node_id, node, boxes[node.path]))
    edges: list[dict[str, Any]] = []
    for edge in graph.edges:
        if edge.source not in node_ids or edge.target not in node_ids:
            continue
        edge_id = ids.allocate(f"edge\n{edge.source}\n{edge.field}\n{edge.target}")
        edges.append(
            {
                "id": edge_id,
                "fromNode": node_ids[edge.source],
                "fromSide": LINEAGE_EDGE_FROM_SIDE,
                "toNode": node_ids[edge.target],
                "toSide": LINEAGE_EDGE_TO_SIDE,
                "label": edge.field,
            }
        )
    return {NODES_KEY: nodes, EDGES_KEY: edges}
