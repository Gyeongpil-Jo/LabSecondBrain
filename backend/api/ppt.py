"""PPT rescan (docs 05 3.14).

``POST /api/ppt/rescan`` queues a ``ppt_rescan`` job (03 4.1) as
``human_triggered`` with the person's priority and answers 202 ``{job}`` without
waiting (05 1.6). The job runs as ``worker:ppt_watcher``: it forgets ``failed``
marks, hands every deck in the PPT folder to the stabilisation gate and retries
decks imported without slide images.
"""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from backend.api.deps import ReadyCtx
from backend.api.errors import ApiError, ErrorCode
from backend.core.guardrails import WriteOrigin
from backend.workers.jobs import PRIORITY_HUMAN, Job
from backend.workers.supervisor import SUPERVISOR, SupervisorClosedError

router = APIRouter(prefix="/api/ppt", tags=["ppt"])

RESCAN_KIND: Final = "ppt_rescan"
RESCAN_KEY: Final = ""
ACCEPTED: Final = 202


@router.post("/rescan", status_code=ACCEPTED)
def rescan(ctx: ReadyCtx) -> JSONResponse:
    """Queue a person's rescan of the PPT folder; 503 without a PPT worker."""
    supervisor = ctx.services.find(SUPERVISOR)
    if supervisor is None:
        raise ApiError(ErrorCode.WORKERS_UNAVAILABLE)
    job = Job(RESCAN_KIND, RESCAN_KEY, WriteOrigin.HUMAN_TRIGGERED, PRIORITY_HUMAN)
    try:
        handle = supervisor.submit(job)
    except (ValueError, SupervisorClosedError):
        raise ApiError(ErrorCode.WORKERS_UNAVAILABLE) from None
    return JSONResponse({"job": handle.to_dict()}, status_code=ACCEPTED)
