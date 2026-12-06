"""Attachments (docs 05 3.3).

Serves vault files that are neither notes nor canvases, by path or by the name an
``![[…]]`` embed uses. The content type comes from the extension only; images
are shown inline and everything else (``.svg``, ``.html``, ``.pdf`` included) is
a download. ``SecurityMiddleware`` gives every response under this prefix the
``sandbox; default-src 'none'`` CSP. There is no upload route in v1 (02 1.1).

``GET /api/attachments/slides/{content_hash}/{n}`` serves a PPT slide image from
``<attachments>/PPT_Imports/<content_hash>/slide-NN.png`` (03 4.3, D-16) under
the ``{attachments}`` folder of every installed profile. The folder is named by
content, so the response is ``immutable``.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Mapping
from typing import Annotated, Final

from fastapi import APIRouter, Path, Query, Request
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
from backend.core.ppt_format import slide_image_path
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
SLIDE_CACHE_CONTROL: Final = "private, max-age=31536000, immutable"
SEPARATOR: Final = "/"
ATTACHMENTS_ROLE: Final = "attachments"
CONTENT_HASH_PATTERN: Final = "^[0-9a-f]{64}$"
FIRST_SLIDE: Final = 1

NotFound = Callable[[str], ApiError]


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


def _file_response(
    request: Request,
    resolved: ResolvedPath,
    *,
    cache_control: str = CACHE_CONTROL,
    not_found: NotFound = _not_found,
) -> Response:
    """The file's bytes with the 05 3.3 headers; ``Range`` and ``HEAD`` included."""
    try:
        info = os.lstat(resolved.abs_path)
    except FileNotFoundError:
        raise not_found(resolved.rel) from None
    if not stat.S_ISREG(info.st_mode):
        raise not_found(resolved.rel)
    etag = _entity_tag(info)
    headers = {"ETag": etag, "Cache-Control": cache_control}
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


# --- PPT slide images (05 3.3, 03 4.3) ----------------------------------------------


def _slide_not_rendered(path: str) -> ApiError:
    return ApiError(ErrorCode.SLIDE_NOT_RENDERED)


def _slide_candidates(ctx: AppContext, content_hash: str, n: int) -> list[str]:
    """The slide's path under each installed profile's ``{attachments}`` folder."""
    folders = ctx.registry.role_paths(ATTACHMENTS_ROLE)
    return [
        slide_image_path(folder.strip(SEPARATOR), content_hash, n)
        for folder in folders
        if folder.strip(SEPARATOR)
    ]


def _resolve_slide(ctx: AppContext, content_hash: str, n: int) -> ResolvedPath:
    for path in _slide_candidates(ctx, content_hash, n):
        try:
            resolved = resolve_for_read(ctx, path)
        except VaultPathError:
            continue
        if os.path.isfile(resolved.abs_path):
            return resolved
    raise _slide_not_rendered(content_hash)


@router.get("/slides/{content_hash}/{n}")
@router.head("/slides/{content_hash}/{n}", include_in_schema=False)
def slide_image(
    request: Request,
    content_hash: Annotated[str, Path(pattern=CONTENT_HASH_PATTERN)],
    n: Annotated[int, Path(ge=FIRST_SLIDE)],
    ctx: ReadyCtx,
) -> Response:
    """Slide ``n`` (unpadded in the address) of the deck version ``content_hash``."""
    return _file_response(
        request,
        _resolve_slide(ctx, content_hash, n),
        cache_control=SLIDE_CACHE_CONTROL,
        not_found=_slide_not_rendered,
    )
