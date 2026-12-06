"""Attachments (docs 05 3.3).

Serves vault files that are neither notes nor canvases, by path or by the name an
``![[…]]`` embed uses. The content type comes from the extension only; images
are shown inline and everything else (``.svg``, ``.html``, ``.pdf`` included) is
a download. ``SecurityMiddleware`` gives every response under this prefix the
``sandbox; default-src 'none'`` CSP. There is no upload route in v1 (02 1.1).
The slide route of the same table belongs to the PPT importer card (Step 3).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from typing import Annotated, Final

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, Response

from backend.api.deps import IndexerDep, ReadyCtx
from backend.api.errors import ApiError, ErrorCode
from backend.api.notes import (
    CANVAS_EXT,
    NOTE_EXT,
    link_target_name,
    resolve_for_read,
)
from backend.app_context import AppContext
from backend.core.paths import ResolvedPath, VaultPathError, extension_of
from backend.core.vault_indexer import Indexer

router = APIRouter(prefix="/api/attachments", tags=["attachments"])

NOT_SERVED_EXTS: Final = frozenset({NOTE_EXT, CANVAS_EXT})
IMAGE_TYPES: Final[Mapping[str, str]] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
DOWNLOAD_TYPE: Final = "application/octet-stream"
INLINE: Final = "inline"
DOWNLOAD: Final = "attachment"
CACHE_CONTROL: Final = "private, no-cache"
SEPARATOR: Final = "/"


def _not_found(path: str) -> ApiError:
    return ApiError(ErrorCode.ATTACHMENT_NOT_FOUND, details={"path": path})


def _resolve_attachment(ctx: AppContext, indexer: Indexer, path: str) -> ResolvedPath:
    """An existing vault file the index would hold that is not a note or canvas.

    The exclusion rules of 02 9.5 are applied to the path itself rather than
    looking up the index row, so a file Obsidian just saved is served before the
    next reconcile. Dot folders are refused by the resolver (``path_*``).
    """
    try:
        resolved = resolve_for_read(ctx, path)
    except VaultPathError as error:
        if error.code == "path_not_found":
            raise _not_found(path) from None
        raise
    if resolved.ext in NOT_SERVED_EXTS or indexer.is_excluded(resolved.rel):
        raise _not_found(resolved.rel)
    return resolved


def _entity_tag(info: os.stat_result) -> str:
    return f'"{info.st_size}-{info.st_mtime_ns}"'


def _matches(request: Request, etag: str) -> bool:
    candidates = request.headers.get("if-none-match", "")
    return etag in (item.strip() for item in candidates.split(","))


def _file_response(request: Request, resolved: ResolvedPath) -> Response:
    """The file's bytes with the 05 3.3 headers; ``Range`` and ``HEAD`` included."""
    try:
        info = os.lstat(resolved.abs_path)
    except FileNotFoundError:
        raise _not_found(resolved.rel) from None
    if not stat.S_ISREG(info.st_mode):
        raise _not_found(resolved.rel)
    etag = _entity_tag(info)
    headers = {"ETag": etag, "Cache-Control": CACHE_CONTROL}
    if _matches(request, etag):
        return Response(status_code=304, headers=headers)
    media_type = IMAGE_TYPES.get(resolved.ext)
    return FileResponse(
        resolved.abs_path,
        headers=headers,
        media_type=media_type or DOWNLOAD_TYPE,
        filename=resolved.rel.rsplit(SEPARATOR, 1)[-1],
        stat_result=info,
        content_disposition_type=INLINE if media_type is not None else DOWNLOAD,
    )


@router.get("/file")
@router.head("/file", include_in_schema=False)
def attachment_by_path(
    request: Request,
    path: Annotated[str, Query()],
    ctx: ReadyCtx,
    indexer: IndexerDep,
) -> Response:
    return _file_response(request, _resolve_attachment(ctx, indexer, path))


def _attachment_candidates(indexer: Indexer, name: str) -> list[str]:
    """Indexed non-note files the embed target names (02 9.3 through 9.6)."""
    found = indexer.resolve_link(name)
    return [
        path
        for path in found.candidates
        if extension_of(path.rsplit(SEPARATOR, 1)[-1]) not in NOT_SERVED_EXTS
    ]


@router.get("/by-name")
@router.head("/by-name", include_in_schema=False)
def attachment_by_name(
    request: Request,
    name: Annotated[str, Query()],
    ctx: ReadyCtx,
    indexer: IndexerDep,
) -> Response:
    """``![[IV curve.png]]``: a path when the target has ``/``, else a file name."""
    target = link_target_name(name)
    candidates = _attachment_candidates(indexer, target) if target else []
    if not candidates:
        raise _not_found(target)
    if len(candidates) > 1:
        raise ApiError(ErrorCode.NAME_AMBIGUOUS, details={"paths": candidates})
    return _file_response(request, _resolve_attachment(ctx, indexer, candidates[0]))
