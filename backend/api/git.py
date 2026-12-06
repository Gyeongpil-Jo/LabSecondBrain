"""Git snapshots and rollback (docs 05 3.13, 02 7.4).

Everything here reads the vault repository, except ``POST /api/git/rollback``,
which goes through ``VaultWriter.rollback`` (a ``human_triggered``
``system:rollback`` batch that adds a ``[rollback]`` commit and never rewrites
history). There is no push route: the app never talks to a remote (D-10).
"""

from __future__ import annotations

import dataclasses
import unicodedata
from typing import Annotated, Any, Final

from fastapi import APIRouter, Path, Query
from pydantic import Field

from backend.api.deps import ReadyCtx, RequestModel, WriterDep
from backend.api.errors import ApiError, ErrorCode
from backend.app_context import AppContext
from backend.core.git_manager import (
    BatchCommitFailedError,
    GitError,
    GitStatusInfo,
    RollbackResult,
    SnapshotKind,
)
from backend.core.paths import VaultPathError

router = APIRouter(prefix="/api/git", tags=["git"])

DEFAULT_SNAPSHOT_LIMIT: Final = 50
MAX_SNAPSHOT_LIMIT: Final = 200
MAX_PATCH_BYTES: Final = 1024 * 1024
SHA_PATTERN: Final = r"^[0-9a-f]{7,40}$"
MAX_BATCH_ID_CHARS: Final = 64
UTF8: Final = "utf-8"

UNUSABLE_STATUS: Final = GitStatusInfo(
    state="unsupported_layout",
    branch=None,
    head=None,
    dirty_files=0,
    remotes=[],
    upstream=None,
    ahead=None,
)

SnapshotSha = Annotated[str, Path(pattern=SHA_PATTERN)]
BatchId = Annotated[str, Query(min_length=1, max_length=MAX_BATCH_ID_CHARS)]


class RollbackBody(RequestModel):
    batch_id: str = Field(min_length=1, max_length=MAX_BATCH_ID_CHARS)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _rollback_result(result: RollbackResult) -> dict[str, Any]:
    return dataclasses.asdict(result)


# --- status and snapshots -------------------------------------------------------------


@router.get("/status")
def git_status(ctx: ReadyCtx) -> dict[str, Any]:
    """``GitStatus``; a repository git cannot read is ``unsupported_layout``."""
    try:
        info = ctx.git.status()
    except GitError:
        info = UNUSABLE_STATUS
    return dataclasses.asdict(info)


@router.get("/snapshots")
def list_snapshots(
    ctx: ReadyCtx,
    limit: Annotated[int, Query(ge=1, le=MAX_SNAPSHOT_LIMIT)] = DEFAULT_SNAPSHOT_LIMIT,
    kind: SnapshotKind | None = None,
) -> dict[str, Any]:
    """Newest first, with the ``Lsb-*`` trailers parsed (02 7.4)."""
    items = ctx.git.list_snapshots(limit, kind=kind)
    return {"items": [dataclasses.asdict(item) for item in items]}


@router.get("/snapshots/{sha}/files")
def snapshot_files(sha: SnapshotSha, ctx: ReadyCtx) -> dict[str, Any]:
    changes = ctx.git.changed_files(sha)
    return {"items": [{"path": _nfc(c.path), "status": c.status} for c in changes]}


def _cut(patch: str) -> tuple[str, bool]:
    """The patch cut to ``MAX_PATCH_BYTES`` of UTF-8 on a character boundary."""
    data = patch.encode(UTF8)
    if len(data) <= MAX_PATCH_BYTES:
        return patch, False
    return data[:MAX_PATCH_BYTES].decode(UTF8, errors="ignore"), True


def _path_in_commit(ctx: AppContext, sha: str, path: str) -> str:
    """The spelling git stores for ``path`` in ``sha``; 404 when it is not there."""
    wanted = _nfc(path)
    for change in ctx.git.changed_files(sha):
        if _nfc(change.path) == wanted:
            return change.path
    raise VaultPathError("path_not_found", path)


@router.get("/snapshots/{sha}/diff")
def snapshot_diff(
    sha: SnapshotSha,
    path: Annotated[str, Query(min_length=1)],
    ctx: ReadyCtx,
) -> dict[str, Any]:
    """Unified diff of one file of a snapshot, cut at 1 MiB."""
    git_path = _path_in_commit(ctx, sha, path)
    patch, truncated = _cut(ctx.git.patch(sha, git_path))
    return {"path": _nfc(git_path), "patch": patch, "truncated": truncated}


# --- rollback -------------------------------------------------------------------------


@router.get("/rollback/preview")
def rollback_preview(batch_id: BatchId, ctx: ReadyCtx) -> dict[str, Any]:
    """What a rollback would do, writing nothing (``commit`` is ``null``)."""
    gate = ctx.writer if ctx.writer is not None else ctx.git
    return _rollback_result(gate.rollback_preview(batch_id))


@router.post("/rollback")
def rollback(body: RollbackBody, writer: WriterDep) -> dict[str, Any]:
    """Undo one ``[agent]`` batch with a ``[rollback]`` commit (02 7.4).

    Runs to the end inside the writer's batch mutex. Paths changed after the
    batch are left alone and reported in ``conflicts``; there is no force.
    """
    try:
        result = writer.rollback(body.batch_id)
    except BatchCommitFailedError as error:
        raise ApiError(
            ErrorCode.SNAPSHOT_FAILED,
            "The rollback commit could not be made.",
            details={"reason": error.code},
        ) from None
    return _rollback_result(result)
