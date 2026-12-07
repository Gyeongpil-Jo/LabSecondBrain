"""The approval queue (docs 05 3.6, 03 5).

- ``GET /api/approvals`` lists candidate files of the index, ``GET .../detail``
  adds the slide text (NFC), the code-point ``evidence_span`` and the target.
- ``POST .../decide`` is the only API path that changes ``decision``: a
  ``human_edit`` patch of that one key, then a sync job for the deck.
- ``POST .../suggest`` queues Track B as ``human_triggered``.
- ``POST .../unlink`` records "no link" for an automatic link (D-17).

A route that queues a job answers ``sync``/``job`` ``null`` when no worker
supervisor runs (the app built without workers); nothing else changes.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from backend.api.deps import (
    IndexerDep,
    PageDep,
    ReadyCtx,
    RequestModel,
    WriterDep,
    WriteSource,
    if_match,
    paged,
    write_source,
)
from backend.api.errors import STATUS_BY_CODE, ApiError, ErrorCode
from backend.api.notes import (
    BODY_LOC,
    QUERY_LOC,
    current_on_conflict,
    resolve_for_read,
    vault_path_config,
)
from backend.app_context import AppContext
from backend.core.guardrails import WriteOrigin
from backend.core.vault_indexer import Indexer
from backend.workers.jobs import JobFailedError, JobHandle
from backend.workers.knowledge_linker import (
    KNOWLEDGE_LINKER,
    AutoLinkNotFoundError,
    DeckNotFoundError,
    KnowledgeLinker,
    RoleFolderMissingError,
    submit_job,
    sync_job,
    track_b_job,
)
from backend.workers.knowledge_store import StoredCandidate, VaultSnapshot
from backend.workers.knowledge_views import (
    CandidateFilter,
    candidate_detail,
    candidate_view,
    evidence_span,
    list_candidates,
    read_candidate_file,
)

router = APIRouter(prefix="/api/approvals", tags=["approvals"])

DECIDE_DETAIL: Final = "api:approvals.decide"
SUGGEST_DETAIL: Final = "llm:track_b"
UNLINK_DETAIL: Final = "api:approvals.unlink"
DECIDE_ACTION: Final = "decide {path}"
NOT_A_CANDIDATE: Final = "The file is not a valid link candidate."
ROLE_FOLDER_MISSING: Final = "No installed profile names a folder for this role."

DecideSource = Annotated[
    WriteSource, Depends(write_source(WriteOrigin.HUMAN_EDIT, DECIDE_DETAIL))
]
UnlinkSource = Annotated[
    WriteSource, Depends(write_source(WriteOrigin.HUMAN_EDIT, UNLINK_DETAIL))
]
SuggestSource = Annotated[
    WriteSource, Depends(write_source(WriteOrigin.HUMAN_TRIGGERED, SUGGEST_DETAIL))
]
IfMatch = Annotated[str, Depends(if_match)]

DecisionTab = Literal["pending", "approved", "rejected", "all"]
LinkMethod = Literal["explicit_link", "direct_quote", "llm_inferred"]


class DecideBody(RequestModel):
    path: str
    decision: Literal["approved", "rejected"]


class SuggestBody(RequestModel):
    source_path: str


class UnlinkBody(RequestModel):
    import_path: str
    slide_number: int = Field(ge=1)
    target_note: str


# --- helpers --------------------------------------------------------------------------


def _snapshot(ctx: AppContext, indexer: Indexer) -> VaultSnapshot:
    return VaultSnapshot(indexer, vault_path_config(ctx))


def _candidate_at(ctx: AppContext, path: str, loc: tuple[str, ...]) -> StoredCandidate:
    """The valid candidate at ``path``: 404 when missing, 422 when not one."""
    resolved = resolve_for_read(ctx, path)
    if not resolved.exists:
        raise ApiError(ErrorCode.PATH_NOT_FOUND, details={"path": resolved.rel})
    stored = read_candidate_file(vault_path_config(ctx), resolved.rel)
    if stored is None:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            NOT_A_CANDIDATE,
            details={
                "errors": [
                    {"loc": list(loc), "msg": NOT_A_CANDIDATE, "type": "value_error"}
                ]
            },
        )
    return stored


def _view(
    ctx: AppContext, indexer: Indexer, stored: StoredCandidate
) -> dict[str, object]:
    snapshot = _snapshot(ctx, indexer)
    deck = snapshot.deck_by_source(stored.record.source_path)
    return candidate_view(snapshot, stored, deck)


def _job_dict(handle: object | None) -> dict[str, object] | None:
    return handle.to_dict() if isinstance(handle, JobHandle) else None


def _queue_sync(ctx: AppContext, source_path: str) -> dict[str, object] | None:
    return _job_dict(submit_job(ctx, sync_job(source_path)))


def _unlink_error(error: JobFailedError, body: UnlinkBody) -> ApiError | None:
    """The envelope of a linker failure in ``unlink`` (05 3.6, 1.2), else ``None``.

    The linker's job codes become 404 ``deck_not_found``, 409
    ``auto_link_not_found``, 422 ``param_invalid`` (no folder for the
    candidate's role, as 05 3.5 answers a missing folder role) or, for a code of
    the 05 1.2 table such as ``index_not_ready``, that code.
    """
    if isinstance(error, DeckNotFoundError):
        return ApiError(
            ErrorCode.DECK_NOT_FOUND, details={"import_path": body.import_path}
        )
    if isinstance(error, AutoLinkNotFoundError):
        return ApiError(
            ErrorCode.AUTO_LINK_NOT_FOUND,
            details={
                "import_path": body.import_path,
                "slide_number": body.slide_number,
                "target_note": body.target_note,
            },
        )
    if isinstance(error, RoleFolderMissingError):
        return ApiError(
            ErrorCode.PARAM_INVALID, ROLE_FOLDER_MISSING, details={"role": error.role}
        )
    if error.code in STATUS_BY_CODE:
        return ApiError(error.code)
    return None


def _linker(ctx: AppContext) -> KnowledgeLinker:
    linker = ctx.services.find(KNOWLEDGE_LINKER)
    if isinstance(linker, KnowledgeLinker):
        return linker
    return KnowledgeLinker(ctx, follow_index=False)


# --- routes ---------------------------------------------------------------------------


@router.get("")
def list_approvals(
    ctx: ReadyCtx,
    indexer: IndexerDep,
    page: PageDep,
    decision: DecisionTab = "pending",
    invalidated: bool = False,
    link_method: LinkMethod | None = None,
    source_path: str | None = None,
    q: Annotated[str | None, Query()] = None,
) -> dict[str, object]:
    wanted = CandidateFilter(decision, invalidated, link_method, source_path, q)
    items, counts = list_candidates(_snapshot(ctx, indexer), wanted)
    return paged(items, page).model_dump() | {"counts": counts}


@router.get("/detail")
def approval_detail(
    path: Annotated[str, Query()], ctx: ReadyCtx, indexer: IndexerDep
) -> dict[str, object]:
    stored = _candidate_at(ctx, path, QUERY_LOC)
    return candidate_detail(_snapshot(ctx, indexer), stored)


@router.post("/decide")
def decide(
    body: DecideBody,
    ctx: ReadyCtx,
    indexer: IndexerDep,
    writer: WriterDep,
    expected: IfMatch,
    source: DecideSource,
) -> dict[str, object]:
    """Patch only ``decision``; approving needs the evidence in the slide now."""
    stored = _candidate_at(ctx, body.path, BODY_LOC)
    if body.decision == "approved":
        deck = _snapshot(ctx, indexer).deck_by_source(stored.record.source_path)
        if evidence_span(deck, stored) is None:
            raise ApiError(ErrorCode.EVIDENCE_NOT_FOUND, details={"path": stored.path})
    with current_on_conflict(ctx):
        with writer.batch(
            source.origin, source.origin_detail, DECIDE_ACTION.format(path=stored.path)
        ) as batch:
            batch.patch_frontmatter(
                stored.path, {"decision": body.decision}, if_match=expected
            )
    saved = _candidate_at(ctx, stored.path, BODY_LOC)
    return {
        "candidate": _view(ctx, indexer, saved),
        "sync": _queue_sync(ctx, saved.record.source_path),
    }


@router.post("/suggest", status_code=202)
def suggest(
    body: SuggestBody, ctx: ReadyCtx, indexer: IndexerDep, source: SuggestSource
) -> dict[str, object]:
    """Queue Track B for one deck (``human_triggered`` / ``llm:track_b``)."""
    if _snapshot(ctx, indexer).deck_by_source(body.source_path) is None:
        raise ApiError(
            ErrorCode.DECK_NOT_FOUND, details={"source_path": body.source_path}
        )
    if not ctx.claude.status().enabled:
        raise ApiError(ErrorCode.CLAUDE_DISABLED)
    handle = submit_job(ctx, track_b_job(body.source_path, origin=source.origin))
    if handle is None:
        raise ApiError(ErrorCode.WORKERS_UNAVAILABLE)
    return {"job": _job_dict(handle)}


@router.post("/unlink", status_code=201)
def unlink(
    body: UnlinkBody,
    ctx: ReadyCtx,
    indexer: IndexerDep,
    writer: WriterDep,
    source: UnlinkSource,
) -> dict[str, object]:
    """Write a ``rejected`` candidate for one automatic link, then sync."""
    try:
        stored = _linker(ctx).unlink(
            body.import_path,
            body.slide_number,
            body.target_note,
            origin_detail=source.origin_detail,
        )
    except JobFailedError as error:
        api_error = _unlink_error(error, body)
        if api_error is None:
            raise
        raise api_error from None
    return {
        "candidate": _view(ctx, indexer, stored),
        "sync": _queue_sync(ctx, stored.record.source_path),
    }
