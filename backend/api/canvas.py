"""JSON Canvas files (docs 05 3.10 and chapter 5).

Reads parse the file with ``jsoncanvas`` and never open a path written inside a
canvas: ``file`` nodes and group backgrounds are resolved with
``resolve_vault_path`` and anything outside the vault is reported ``missing``.
Every write goes through ``VaultWriter.write_canvas`` as ``human_edit`` (05 1.5).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field

from backend.api.deps import (
    ActiveProfile,
    IndexerDep,
    ReadyCtx,
    RequestModel,
    WriterDep,
    WriteSource,
    if_match,
    write_source,
)
from backend.api.errors import ApiError, ErrorCode
from backend.app_context import AppContext
from backend.core import jsoncanvas
from backend.core.clock import now_local
from backend.core.guardrails import WriteOrigin
from backend.core.jsoncanvas import (
    Box,
    CanvasParseError,
    CanvasSavePlan,
    CanvasViolation,
    build_lineage_canvas,
    loads_canvas,
    plan_save,
)
from backend.core.lineage_service import LineageFilter, LineageGraph, LineageService
from backend.core.paths import (
    PathPurpose,
    ResolvedPath,
    VaultPathConfig,
    VaultPathError,
    resolve_vault_path,
    to_nfc,
)
from backend.core.vault_indexer import Indexer
from backend.core.vault_writer import NoteExistsError, VaultWriter, WriteConflictError

router = APIRouter(prefix="/api/canvas", tags=["canvas"])

CANVAS_EXT: Final = ".canvas"
NOTE_EXT: Final = ".md"
IMAGE_EXTS: Final = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif"}
)
ATTACHMENTS_ROLE: Final = "attachments"
DASHBOARDS_ROLE: Final = "dashboards"
EXPORT_NAME_PREFIX: Final = "Lineage_"
EXPORT_TIME_FORMAT: Final = "%Y%m%d-%H%M%S"
MAX_LINEAGE_DEPTH: Final = 10
INDEX_KINDS: Final = ("md", "canvas", "attachment")
FILE_NODE_TYPE: Final = "file"
GROUP_NODE_TYPE: Final = "group"
NODE_REFERENCE_KEYS: Final = {FILE_NODE_TYPE: "file", GROUP_NODE_TYPE: "background"}

SAVE_SOURCE: Final = write_source(WriteOrigin.HUMAN_EDIT, "api:canvas.save")
CREATE_SOURCE: Final = write_source(WriteOrigin.HUMAN_EDIT, "api:canvas.create")
EXPORT_SOURCE: Final = write_source(WriteOrigin.HUMAN_EDIT, "api:canvas.export_lineage")

FileKind = Literal["note", "image", "canvas", "other", "missing"]
Document = dict[str, Any]


# --- request models -------------------------------------------------------------------


class CanvasBody(RequestModel):
    """``PUT /api/canvas/file``: the parsed document, never a model (05 5.1)."""

    document: Document


class CanvasCreateBody(RequestModel):
    path: str = Field(min_length=1)
    document: Document | None = None


class BoxBody(RequestModel):
    """``Box`` of 05 3.10: a node position the browser laid out."""

    x: float
    y: float
    width: float | None = None
    height: float | None = None


class LineageFilterBody(RequestModel):
    """``LineageFilter`` of 05 3.9."""

    types: list[str] | None = None
    statuses: list[str] | None = None
    q: str | None = None
    root: str | None = None
    direction: Literal["ancestors", "descendants", "both"] = "both"
    depth: int = Field(default=MAX_LINEAGE_DEPTH, ge=1, le=MAX_LINEAGE_DEPTH)
    include_ppt: bool = True

    def to_filter(self) -> LineageFilter:
        return LineageFilter(
            types=tuple(self.types or ()),
            statuses=tuple(self.statuses or ()),
            q=self.q,
            root=self.root,
            direction=self.direction,
            depth=self.depth,
            include_ppt=self.include_ppt,
        )


class ExportLineageBody(RequestModel):
    path: str | None = Field(default=None, min_length=1)
    filter: LineageFilterBody
    positions: dict[str, BoxBody] | None = None


# --- the lineage source (05 3.9, 5.4) -------------------------------------------------

LineageGraphSource = Callable[[LineageFilterBody], LineageGraph]


def get_lineage_source(ctx: ReadyCtx, indexer: IndexerDep) -> LineageGraphSource:
    """The graph of a filter, the same ``LineageService`` result as 05 3.9.

    A dependency so tests can hand the route a fixed graph.
    """
    service = LineageService(indexer, ctx.registry)

    def compute(query: LineageFilterBody) -> LineageGraph:
        return service.graph(query.to_filter())

    return compute


LineageSourceDep = Annotated[LineageGraphSource, Depends(get_lineage_source)]


# --- paths and files ------------------------------------------------------------------


def _path_config(ctx: AppContext) -> VaultPathConfig:
    writer = ctx.writer
    if writer is not None:
        return writer.paths
    attachments = tuple(ctx.registry.role_paths(ATTACHMENTS_ROLE))
    return VaultPathConfig(root=ctx.vault_state.vault_path, attachment_dirs=attachments)


def _resolve(ctx: AppContext, path: str, purpose: PathPurpose) -> ResolvedPath:
    return resolve_vault_path(to_nfc(path), purpose=purpose, config=_path_config(ctx))


def _require_canvas_path(resolved: ResolvedPath, location: tuple[str, str]) -> None:
    if resolved.ext == CANVAS_EXT:
        return
    raise ApiError(
        ErrorCode.VALIDATION_ERROR,
        "Only .canvas files are handled here.",
        details={
            "errors": [
                {
                    "loc": list(location),
                    "msg": "the path must end with .canvas",
                    "type": "value_error",
                }
            ]
        },
    )


@dataclass(frozen=True)
class _DiskCanvas:
    data: bytes
    mtime: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def _mtime_text(seconds: float) -> str:
    zone = now_local().tzinfo
    return datetime.fromtimestamp(seconds, tz=zone).isoformat(timespec="seconds")


def _read_disk(resolved: ResolvedPath) -> _DiskCanvas | None:
    """The canvas bytes, or ``None`` when the file is gone."""
    try:
        data = resolved.abs_path.read_bytes()
        mtime = resolved.abs_path.stat().st_mtime
    except FileNotFoundError:
        return None
    return _DiskCanvas(data=data, mtime=_mtime_text(mtime))


def _mtime_of(resolved: ResolvedPath) -> str | None:
    try:
        return _mtime_text(os.stat(resolved.abs_path).st_mtime)
    except FileNotFoundError:
        return None


def _load(data: bytes) -> Document:
    try:
        return loads_canvas(data)
    except CanvasParseError as error:
        raise ApiError(
            ErrorCode.CANVAS_UNREADABLE,
            "The canvas cannot be read without changing values.",
            details={"reason": error.reason},
        ) from None


def _document_or_none(data: bytes) -> Document | None:
    try:
        return loads_canvas(data)
    except CanvasParseError:
        return None


def _references(document: Mapping[str, Any]) -> list[str]:
    """``file`` values of file nodes and ``background`` values of groups."""
    nodes = document.get(jsoncanvas.NODES_KEY)
    if not isinstance(nodes, list):
        return []
    found: dict[str, None] = {}  # insertion-ordered set: linear de-duplication
    for node in nodes:
        if not isinstance(node, Mapping):
            continue
        node_type = node.get("type")
        key = NODE_REFERENCE_KEYS.get(node_type) if isinstance(node_type, str) else None
        value = node.get(key) if key is not None else None
        if isinstance(value, str):
            found.setdefault(value)
    return list(found)


def _kind_of(ext: str) -> FileKind:
    if ext == NOTE_EXT:
        return "note"
    if ext == CANVAS_EXT:
        return "canvas"
    if ext in IMAGE_EXTS:
        return "image"
    return "other"


def _missing_file() -> dict[str, str | None]:
    return {"path": None, "kind": "missing", "title": None, "type": None}


def _indexed_files(indexer: Indexer | None) -> dict[str, tuple[str | None, str | None]]:
    """``{path: (title, type)}`` from the index; empty while it builds."""
    if indexer is None or indexer.status != "ready":
        return {}
    items = indexer.tree(kinds=INDEX_KINDS).items
    return {item.path: (item.title, item.type) for item in items}


def _describe_files(
    ctx: AppContext, references: Iterable[str]
) -> dict[str, dict[str, str | None]]:
    """Resolve canvas references without opening them (05 5.1)."""
    wanted = list(references)
    if not wanted:
        return {}
    indexed = _indexed_files(ctx.indexer)
    files: dict[str, dict[str, str | None]] = {}
    for reference in wanted:
        try:
            resolved = _resolve(ctx, reference, "read")
        except VaultPathError:
            files[reference] = _missing_file()
            continue
        title, note_type = indexed.get(resolved.rel, (None, None))
        files[reference] = {
            "path": resolved.rel,
            "kind": _kind_of(resolved.ext),
            "title": title,
            "type": note_type,
        }
    return files


# --- responses and refusals -----------------------------------------------------------


def _violations(items: Iterable[CanvasViolation]) -> list[dict[str, str | None]]:
    return [item.as_dict() for item in items]


def _set_etag(response: Response, sha256: str) -> None:
    response.headers["ETag"] = f'"{sha256}"'


def _save_result(
    rel: str,
    sha256: str,
    mtime: str | None,
    *,
    changed: bool,
    warnings: Iterable[CanvasViolation],
) -> dict[str, Any]:
    return {
        "path": rel,
        "sha256": sha256,
        "mtime": mtime,
        "changed": changed,
        "warnings": _violations(warnings),
    }


def _conflict(
    resolved: ResolvedPath | None, rel: str, expected: str | None
) -> ApiError:
    """409 ``write_conflict`` with the file as it is now (05 1.3)."""
    disk = _read_disk(resolved) if resolved is not None else None
    current = (
        None
        if disk is None
        else {"sha256": disk.sha256, "document": _document_or_none(disk.data)}
    )
    return ApiError(
        ErrorCode.WRITE_CONFLICT,
        "The canvas changed since it was read.",
        details={
            "path": rel,
            "expected_sha256": expected,
            "actual_sha256": disk.sha256 if disk is not None else None,
            "actual_mtime": disk.mtime if disk is not None else None,
            "current": current,
        },
    )


def _plan(document: Document, on_disk: Document | None) -> CanvasSavePlan:
    """``plan_save`` with the 05 5.2 refusal for new violations."""
    try:
        plan = plan_save(document, on_disk)
    except ValueError:  # NaN or Infinity: JSON cannot carry them
        raise ApiError(
            ErrorCode.CANVAS_INVALID,
            "The canvas holds a number JSON cannot represent.",
            details={"violations": [], "reason": "non_finite_number"},
        ) from None
    if plan.new_violations:
        raise ApiError(
            ErrorCode.CANVAS_INVALID,
            "The canvas breaks JSON Canvas rules.",
            details={"violations": _violations(plan.new_violations)},
        )
    return plan


def _create(
    writer: VaultWriter, source: WriteSource, rel: str, text: str, action: str
) -> str:
    """Exclusive creation through the writer; returns the new sha256."""
    with writer.batch(source.origin, source.origin_detail, action) as batch:
        result = batch.write_canvas(rel, text)
    assert result.after_sha256 is not None  # a created file always has content
    return result.after_sha256


# --- routes ---------------------------------------------------------------------------


@router.get("")
def list_canvases(indexer: IndexerDep, ctx: ReadyCtx) -> dict[str, Any]:
    """Every indexed ``.canvas`` with the hash of its bytes."""
    items: list[dict[str, Any]] = []
    for item in indexer.tree(kinds=("canvas",)).items:
        try:
            resolved = _resolve(ctx, item.path, "read")
        except VaultPathError:
            continue
        disk = _read_disk(resolved)
        if disk is None:
            continue
        items.append(
            {
                "path": item.path,
                "name": item.name,
                "mtime": disk.mtime,
                "size": len(disk.data),
                "sha256": disk.sha256,
            }
        )
    return {"items": items}


@router.get("/file")
def read_canvas(
    path: Annotated[str, Query(min_length=1)], ctx: ReadyCtx, response: Response
) -> dict[str, Any]:
    """``CanvasDoc``: the document as parsed, its warnings and its file nodes."""
    resolved = _resolve(ctx, path, "read")
    _require_canvas_path(resolved, ("query", "path"))
    disk = _read_disk(resolved)
    if disk is None:
        raise VaultPathError("path_not_found", path)
    document = _load(disk.data)
    _set_etag(response, disk.sha256)
    return {
        "path": resolved.rel,
        "sha256": disk.sha256,
        "mtime": disk.mtime,
        "document": document,
        "warnings": _violations(jsoncanvas.find_violations(document)),
        "files": _describe_files(ctx, _references(document)),
    }


@router.put("/file")
def save_canvas(
    path: Annotated[str, Query(min_length=1)],
    body: CanvasBody,
    expected: Annotated[str, Depends(if_match)],
    ctx: ReadyCtx,
    writer: WriterDep,
    source: Annotated[WriteSource, Depends(SAVE_SOURCE)],
    response: Response,
) -> dict[str, Any]:
    """Save in the 05 5.3 order: If-Match, reanchor, validate, write if changed."""
    try:
        resolved = _resolve(ctx, path, "write")
    except VaultPathError as error:
        if error.code == "path_not_found":
            raise _conflict(None, to_nfc(path), expected) from None
        raise
    _require_canvas_path(resolved, ("query", "path"))
    disk = _read_disk(resolved)
    if disk is None or disk.sha256 != expected:
        raise _conflict(resolved, resolved.rel, expected)
    plan = _plan(body.document, _load(disk.data))
    if plan.text is None:
        _set_etag(response, disk.sha256)
        return _save_result(
            resolved.rel, disk.sha256, disk.mtime, changed=False, warnings=plan.carried
        )
    action = f"save canvas {resolved.rel}"
    try:
        with writer.batch(source.origin, source.origin_detail, action) as batch:
            result = batch.write_canvas(resolved.rel, plan.text, if_match=expected)
    except WriteConflictError:
        raise _conflict(resolved, resolved.rel, expected) from None
    sha256 = result.after_sha256 or disk.sha256
    _set_etag(response, sha256)
    return _save_result(
        resolved.rel,
        sha256,
        _mtime_of(resolved),
        changed=result.changed,
        warnings=plan.carried,
    )


@router.post("", status_code=HTTPStatus.CREATED)
def create_canvas(
    body: CanvasCreateBody,
    ctx: ReadyCtx,
    writer: WriterDep,
    source: Annotated[WriteSource, Depends(CREATE_SOURCE)],
    response: Response,
) -> dict[str, Any]:
    """A new canvas; every violation is refused (05 5.2, new file)."""
    resolved = _resolve(ctx, body.path, "create")
    _require_canvas_path(resolved, ("body", "path"))
    plan = _plan(body.document if body.document is not None else {}, None)
    assert plan.text is not None  # a new file is always written
    sha256 = _create(writer, source, resolved.rel, plan.text, "create canvas")
    _set_etag(response, sha256)
    return _save_result(
        resolved.rel, sha256, _mtime_of(resolved), changed=True, warnings=()
    )


def _default_export_path(profile_folders: Mapping[str, str]) -> str:
    """``{dashboards}/Lineage_<YYYYMMDD-HHMMSS>.canvas`` (05 5.4 step 8)."""
    name = f"{EXPORT_NAME_PREFIX}{now_local().strftime(EXPORT_TIME_FORMAT)}"
    folder = profile_folders.get(DASHBOARDS_ROLE, "").strip("/")
    filename = f"{name}{CANVAS_EXT}"
    return f"{folder}/{filename}" if folder else filename


def _boxes(positions: Mapping[str, BoxBody] | None) -> dict[str, Box] | None:
    if positions is None:
        return None
    return {
        to_nfc(path): Box(x=box.x, y=box.y, width=box.width, height=box.height)
        for path, box in positions.items()
    }


@router.post("/export-lineage", status_code=HTTPStatus.CREATED)
def export_lineage(
    body: ExportLineageBody,
    ctx: ReadyCtx,
    profile: ActiveProfile,
    lineage: LineageSourceDep,
    writer: WriterDep,
    source: Annotated[WriteSource, Depends(EXPORT_SOURCE)],
    response: Response,
) -> dict[str, Any]:
    """Write the current lineage view to a new canvas (05 5.4)."""
    path = body.path or _default_export_path(profile.folders)
    resolved = _resolve(ctx, path, "create")
    _require_canvas_path(resolved, ("body", "path"))
    if resolved.exists:
        raise NoteExistsError(resolved.rel)
    graph = lineage(body.filter)
    if graph.truncated:
        raise ApiError(ErrorCode.LINEAGE_TOO_LARGE, "The lineage view was cut.")
    if not graph.nodes:
        raise ApiError(ErrorCode.LINEAGE_EMPTY, "The lineage view has no notes.")
    document = build_lineage_canvas(graph, _boxes(body.positions))
    plan = _plan(document, None)
    assert plan.text is not None  # a new file is always written
    sha256 = _create(writer, source, resolved.rel, plan.text, "export lineage")
    _set_etag(response, sha256)
    result = _save_result(
        resolved.rel, sha256, _mtime_of(resolved), changed=True, warnings=()
    )
    result["nodes"] = len(document.get(jsoncanvas.NODES_KEY, []))
    result["edges"] = len(document.get(jsoncanvas.EDGES_KEY, []))
    return result
