"""Background jobs (docs 05 3.1, 1.6).

These routes answer in every vault state (05 1.7). Job records live in memory
(``JobService``, the most recent 200 jobs a person waits for) and are gone after
a restart; without a registered ``JobService`` the list is empty.

- ``GET /api/jobs?state=&kind=``: paged list (1.4), most recent first.
- ``GET /api/jobs/{job_id}``: ``{job: Job}`` or 404 ``job_not_found``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from backend.api.deps import Ctx, PageDep, paged
from backend.api.errors import ApiError, ErrorCode
from backend.app_context import AppContext
from backend.workers.jobs import JOBS, JobHandle, JobKind, JobState

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _find_job(ctx: AppContext, job_id: str) -> JobHandle | None:
    service = ctx.services.find(JOBS)
    return service.get(job_id) if service is not None else None


@router.get("")
def list_jobs(
    ctx: Ctx,
    page: PageDep,
    state: Annotated[JobState | None, Query()] = None,
    kind: Annotated[JobKind | None, Query()] = None,
) -> dict[str, object]:
    service = ctx.services.find(JOBS)
    handles = service.list(state=state, kind=kind) if service is not None else []
    items = [handle.to_dict() for handle in handles]
    return paged(items, page).model_dump(mode="json")


@router.get("/{job_id}")
def get_job(job_id: str, ctx: Ctx) -> dict[str, object]:
    handle = _find_job(ctx, job_id)
    if handle is None:
        raise ApiError(ErrorCode.JOB_NOT_FOUND, details={"job_id": job_id})
    return {"job": handle.to_dict()}
