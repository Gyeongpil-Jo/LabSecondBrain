"""Web clipping (docs 05 3.5): preview a page, then save what was previewed.

Both routes wait for the result (not 202). The work is ``WebClipper`` of
``backend/workers/web_clipper.py`` (03 chapter 7), registered in
``ctx.services`` under ``WEB_CLIPPER``. ``ClipError`` codes keep their names; their
status comes from the docs 05 1.2 table (``bad_input`` 422, ``fetch_failed`` 502,
``timeout`` 504, ``bridge_unavailable`` 503 and so on).

``main.py`` registers ``router`` behind ``require_vault_ready``.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import Field

from backend.api.deps import (
    Ctx,
    IndexerDep,
    RequestModel,
    WriterDep,
    write_source,
)
from backend.api.errors import ApiError, ErrorCode
from backend.app_context import AppContext
from backend.core.guardrails import WriteOrigin
from backend.core.note_creation import NoteCreationError
from backend.core.safe_fetch import ClipError
from backend.workers.web_clipper import (
    ORIGIN_DETAIL,
    WEB_CLIPPER,
    ClipExpiredError,
    ClipOverrides,
    ClipPreview,
    ClipSaveRequest,
    ClipSaveResult,
    WebClipper,
)

router = APIRouter(prefix="/api/clip", tags=["clip"])

SAVE_SOURCE: Final = write_source(WriteOrigin.HUMAN_TRIGGERED, ORIGIN_DETAIL)
"""``POST /api/clip/save`` writes as ``human_triggered`` ``worker:web_clipper``."""
MIN_YEAR: Final = 1
MAX_YEAR: Final = 9999


# --- request bodies ---------------------------------------------------------------


class PreviewBody(RequestModel):
    url: str


class OverridesBody(RequestModel):
    title: str | None = None
    authors: list[str] | None = None
    year: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    venue: str | None = None
    doi: str | None = None
    citekey: str | None = None
    name: str | None = None

    def overrides(self) -> ClipOverrides:
        return ClipOverrides(**self.model_dump())


class SaveBody(RequestModel):
    clip_id: str
    target: Literal["literature", "inbox"]
    overrides: OverridesBody | None = None

    def request(self) -> ClipSaveRequest:
        overrides = self.overrides or OverridesBody()
        return ClipSaveRequest(self.target, overrides.overrides())


# --- JSON shapes ------------------------------------------------------------------


def preview_payload(preview: ClipPreview) -> dict[str, object]:
    """``ClipPreview`` of 03 7.5; ``expires_at`` is ISO 8601 with its offset."""
    return {
        "clip_id": preview.clip_id,
        "expires_at": preview.expires_at.isoformat(),
        "result": dataclasses.asdict(preview.result),
        "suggested_target": preview.suggested_target,
        "citekey": preview.citekey,
        "citekey_conflict": preview.citekey_conflict,
        "suggested_name": preview.suggested_name,
        "name_conflict": preview.name_conflict,
    }


def save_payload(result: ClipSaveResult) -> dict[str, object]:
    return dataclasses.asdict(result)


# --- errors -----------------------------------------------------------------------


def _clip_error(error: ClipError) -> ApiError:
    """``details.detail`` for ``not_html``, ``details.status`` for ``http_error``."""
    details: dict[str, object] | None = None
    if error.detail is not None:
        details = {"detail": error.detail}
    elif error.status is not None:
        details = {"status": error.status}
    return ApiError(error.code, error.message, details=details)


@contextmanager
def _translated() -> Iterator[None]:
    """Clip and form errors with their details; the rest goes to ``errors.py``."""
    try:
        yield
    except ClipError as error:
        raise _clip_error(error) from error
    except ClipExpiredError as error:
        raise ApiError(ErrorCode.CLIP_EXPIRED) from error
    except NoteCreationError as error:
        raise ApiError(error.code, details=error.details) from error


def get_clipper(ctx: AppContext) -> WebClipper:
    """The registered clipper; without one, clipping is unavailable (503)."""
    clipper = ctx.services.find(WEB_CLIPPER)
    if clipper is None:
        raise ApiError(
            ErrorCode.BRIDGE_UNAVAILABLE, "The web clipper is not installed."
        )
    return clipper


# --- routes -----------------------------------------------------------------------


@router.post("/preview")
def preview(body: PreviewBody, ctx: Ctx) -> dict[str, object]:
    """Fetch and parse the page; nothing is written (03 7.5 step 1)."""
    clipper = get_clipper(ctx)
    with _translated():
        return preview_payload(clipper.preview(body.url))


@router.post("/save", dependencies=[Depends(SAVE_SOURCE)])
def save(
    body: SaveBody,
    ctx: Ctx,
    _indexer: IndexerDep,
    _writer: WriterDep,
) -> JSONResponse:
    """Write the previewed clip to ``{literature}`` or ``{inbox}`` (201)."""
    clipper = get_clipper(ctx)
    with _translated():
        result = clipper.save(body.clip_id, body.request())
    return JSONResponse(save_payload(result), status_code=201)
