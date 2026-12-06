"""Vault audit summary, run and reports (docs 05 3.14, 03 6).

- ``GET /api/audit/summary``: ``VaultAuditor.summary()`` computed on every
  request (the Overview KPI cards); it writes nothing.
- ``POST /api/audit/run``: queues a ``vault_audit`` job as ``human_triggered``
  with the person's priority and answers 202 ``{job}`` without waiting (05 1.6).
  The job writes as ``worker:vault_auditor``.
- ``GET /api/audit/reports``: the ``weekly_audit`` notes of the index, latest
  date first; their text is read through the notes routes (05 3.2).

Reading the index needs it ready (503 ``index_not_ready``); the summary and the
run need an active profile (409 ``no_active_profile``, 05 1.7).
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from backend.api.deps import ActiveProfile, IndexerDep, ReadyCtx
from backend.api.errors import ApiError, ErrorCode
from backend.app_context import AppContext
from backend.core.clock import today_local
from backend.workers.supervisor import SUPERVISOR, SupervisorClosedError
from backend.workers.vault_auditor import VAULT_AUDITOR, VaultAuditor, audit_job

router = APIRouter(prefix="/api/audit", tags=["audit"])

ACCEPTED: Final = 202
DEFAULT_REPORTS_LIMIT: Final = 20
MAX_REPORTS_LIMIT: Final = 500


def auditor_of(ctx: AppContext) -> VaultAuditor:
    """The installed auditor, or one built for this request (it keeps no state)."""
    return ctx.services.find(VAULT_AUDITOR) or VaultAuditor(ctx)


@router.get("/summary")
def summary(
    ctx: ReadyCtx, _indexer: IndexerDep, _profile: ActiveProfile
) -> dict[str, int]:
    """``AuditSummary``: the eight counts of 03 6.2."""
    return auditor_of(ctx).summary().to_dict()


@router.post("/run", status_code=ACCEPTED)
def run(ctx: ReadyCtx, _profile: ActiveProfile) -> JSONResponse:
    """Queue a person's audit whatever the date; 503 without the auditor worker."""
    supervisor = ctx.services.find(SUPERVISOR)
    if supervisor is None:
        raise ApiError(ErrorCode.WORKERS_UNAVAILABLE)
    try:
        handle = supervisor.submit(audit_job(today_local().isoformat()))
    except (ValueError, SupervisorClosedError):
        raise ApiError(ErrorCode.WORKERS_UNAVAILABLE) from None
    return JSONResponse({"job": handle.to_dict()}, status_code=ACCEPTED)


@router.get("/reports")
def reports(
    ctx: ReadyCtx,
    _indexer: IndexerDep,
    limit: Annotated[int, Query(ge=1, le=MAX_REPORTS_LIMIT)] = DEFAULT_REPORTS_LIMIT,
) -> dict[str, list[dict[str, object]]]:
    """``{items: [{path, name, date, profile, mtime, sha256}]}``, latest first."""
    listings = auditor_of(ctx).reports(limit)
    return {"items": [listing.to_dict() for listing in listings]}
