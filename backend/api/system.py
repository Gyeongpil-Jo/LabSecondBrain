"""Health, status, capabilities and vault adoption (docs 05 3.1).

These routes answer in every vault state (05 1.7). The jobs routes of the same
table live in ``backend/api/jobs.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from backend.api.deps import Ctx, RequestModel
from backend.api.errors import ApiError
from backend.app_context import APP_VERSION, AppContext
from backend.core.profile_model import ProfileLoadReport, ProfileSnapshot
from backend.core.profile_registry import ProfileRegistry, ProfileRegistryError
from backend.core.vault_state import VaultAdoptionError

router = APIRouter(prefix="/api", tags=["system"])

BATCH_MAX_ROWS: Final = 2000
"""Rows of one batch import (docs 03 2.3)."""
BATCH_MAX_BYTES: Final = 5 * 1024 * 1024
"""Bytes of one batch import file (docs 03 2.3)."""
QUESTION_MAX_CHARS: Final = 4000
"""Characters of one assistant question (docs 04)."""
USER_SOURCE: Final = "user"
TRUST_NOT_REQUIRED: Final = "not_required"


class AdoptionRequest(RequestModel):
    profile_id: str


# --- profile summaries (05 3.12 ProfileInfo) ------------------------------------------


def _localized(value: object) -> object:
    dump = getattr(value, "model_dump", None)
    return dump(mode="json") if callable(dump) else value


def _trust(registry: ProfileRegistry, profile_id: str) -> str:
    try:
        return str(registry.trust_status(profile_id).trust)
    except ProfileRegistryError:
        return TRUST_NOT_REQUIRED


def profile_info(
    registry: ProfileRegistry,
    report: ProfileLoadReport,
    snapshot: ProfileSnapshot | None,
) -> dict[str, object]:
    """``ProfileInfo`` of docs 05 3.12 for one discovered profile."""
    return {
        "id": report.id,
        "name": _localized(snapshot.name) if snapshot is not None else report.id,
        "description": (
            _localized(snapshot.description)
            if snapshot is not None and snapshot.description is not None
            else None
        ),
        "source": report.source,
        "valid": report.valid,
        "errors": [error.model_dump(mode="json") for error in report.errors],
        "cloned_from": snapshot.cloned_from if snapshot is not None else None,
        "active": registry.active_id() == report.id,
        "editable": report.source == USER_SOURCE,
        "trust": _trust(registry, report.id),
    }


def profile_infos(registry: ProfileRegistry) -> list[dict[str, object]]:
    snapshots = {snapshot.id: snapshot for snapshot in registry.installed()}
    return [
        profile_info(registry, report, snapshots.get(report.id))
        for report in registry.reports()
    ]


# --- capabilities ---------------------------------------------------------------------


def _root(path: Path, host_display: str) -> dict[str, object]:
    return {"mounted": path.is_dir(), "host_display": host_display}


def capabilities(ctx: AppContext) -> dict[str, object]:
    """``Capabilities`` of docs 05 3.1; ``tools`` is the start-up probe."""
    settings = ctx.settings
    limits = ctx.policy.limits if ctx.policy.status == "ok" else None
    return {
        "version": APP_VERSION,
        "dev": settings.dev,
        "tools": ctx.tools.to_dict(),
        "roots": {
            "raw": _root(settings.raw_data_path, settings.host_paths.raw),
            "ppt_watch": _root(settings.ppt_watch_path, settings.host_paths.ppt_watch),
        },
        "limits": {
            "max_note_bytes": limits.max_note_bytes if limits else None,
            "max_attachment_bytes": limits.max_attachment_bytes if limits else None,
            "batch_max_rows": BATCH_MAX_ROWS,
            "batch_max_bytes": BATCH_MAX_BYTES,
            "question_max_chars": QUESTION_MAX_CHARS,
        },
    }


# --- routes ---------------------------------------------------------------------------


@router.get("/health")
async def health() -> dict[str, str]:
    """Always 200 while the process runs (container health check)."""
    return {"status": "ok"}


@router.get("/status")
def status(ctx: Ctx) -> dict[str, object]:
    return ctx.status_payload()


@router.get("/capabilities")
def get_capabilities(ctx: Ctx) -> dict[str, object]:
    return capabilities(ctx)


def _adoption_error(error: VaultAdoptionError) -> ApiError:
    """409 with ``details.paths`` (dirty worktree) or ``details.keys`` (unsafe
    repository configuration)."""
    details: dict[str, object] = {}
    if error.paths:
        details["paths"] = list(error.paths)
    if error.keys:
        details["keys"] = list(error.keys)
    return ApiError(error.code, details=details or None)


@router.get("/vault/adoption")
def adoption_preview(ctx: Ctx) -> dict[str, object]:
    """What adopting the folder would do; 409 unless adoption is required."""
    try:
        preview = ctx.vault_state.adoption_preview()
    except VaultAdoptionError as error:
        raise _adoption_error(error) from error
    return {"preview": preview.to_dict(), "profiles": profile_infos(ctx.registry)}


@router.post("/vault/adoption")
async def adopt(body: AdoptionRequest, ctx: Ctx) -> dict[str, object]:
    """Adopt the folder: the profile must exist before anything is written."""
    try:
        await run_in_threadpool(ctx.adopt, body.profile_id)
    except VaultAdoptionError as error:
        raise _adoption_error(error) from error
    ctx.hub.publish_profiles_changed(ctx.registry.active_id())
    payload = await run_in_threadpool(ctx.status_payload)
    if ctx.hub.status_differs(payload):
        ctx.hub.publish_status(payload)
    return payload
