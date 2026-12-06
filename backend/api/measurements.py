"""Measurement analysis (docs 05 3.7, 03 3).

- ``GET /api/measurements/pending``: pending notes of the active profile's
  ``analysis.entity`` with the scan-side ``blocked`` reason (paged).
- ``POST /api/measurements/run``: the manual verdict without waivers for each
  path; one ``analyze`` job per passing note, the rest in ``rejected``.
- ``POST /api/measurements/reanalyze``: one note with the confirmed ``waive``;
  422 for an error of the verdict, 409 ``confirmation_required`` with
  ``details.conditions`` when conditions remain.
- ``GET /api/measurements/result?path=``: the note's state, quality and output
  fields, with the reasons, plots and ``last_run`` of ``analysis_runs``.

Every route needs an active profile (409 ``no_active_profile``). Jobs run as
``human_triggered``; the API never writes as ``agent``.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import Field

from backend.api.deps import (
    ActiveProfile,
    IndexerDep,
    PageDep,
    ReadyCtx,
    RequestModel,
    paged,
)
from backend.api.errors import ApiError, ErrorCode
from backend.app_context import AppContext
from backend.core.paths import to_nfc
from backend.workers.measurement_analyzer import (
    MEASUREMENT_ANALYZER,
    NOT_ANALYZABLE,
    Inspection,
    MeasurementAnalyzer,
    submit_analyze,
)
from backend.workers.supervisor import SUPERVISOR, SupervisorClosedError

router = APIRouter(prefix="/api/measurements", tags=["measurements"])

MAX_RUN_PATHS: Final = 100
Waivable = Literal["overwrite", "missing_conditions"]


class RunBody(RequestModel):
    paths: list[str] = Field(min_length=1, max_length=MAX_RUN_PATHS)


class ReanalyzeBody(RequestModel):
    path: str
    waive: list[Waivable] = Field(default_factory=list)


def get_analyzer(ctx: ReadyCtx) -> MeasurementAnalyzer:
    """The installed analyzer; 503 ``workers_unavailable`` without it."""
    analyzer = ctx.services.find(MEASUREMENT_ANALYZER)
    if analyzer is None:
        raise ApiError(ErrorCode.WORKERS_UNAVAILABLE)
    return analyzer


AnalyzerDep = Annotated[MeasurementAnalyzer, Depends(get_analyzer)]


def _submit(ctx: AppContext, path: str, waive: list[str]) -> dict[str, object]:
    if ctx.services.find(SUPERVISOR) is None:
        raise ApiError(ErrorCode.WORKERS_UNAVAILABLE)
    try:
        return submit_analyze(ctx, path, waive=waive).to_dict()
    except (ValueError, SupervisorClosedError) as error:
        raise ApiError(ErrorCode.WORKERS_UNAVAILABLE) from error


def _pending_item(analyzer: MeasurementAnalyzer, item: Inspection) -> dict[str, object]:
    data_path = item.data_path
    return {
        "path": item.path,
        "name": item.name,
        "type": item.note.note_type if item.note is not None else None,
        "selector": item.selector,
        "plugin": item.plugin.id if item.plugin is not None else None,
        "data_path": data_path.to_dict() if data_path is not None else None,
        "blocked": analyzer.blocked_reason(item),
    }


@router.get("/pending")
def pending(
    _profile: ActiveProfile,
    _indexer: IndexerDep,
    analyzer: AnalyzerDep,
    page: PageDep,
) -> dict[str, object]:
    items = [_pending_item(analyzer, item) for item in analyzer.pending()]
    return paged(items, page).model_dump(mode="json")


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
def run(
    body: RunBody, ctx: ReadyCtx, _profile: ActiveProfile, analyzer: AnalyzerDep
) -> dict[str, object]:
    jobs: list[dict[str, object]] = []
    rejected: list[dict[str, str]] = []
    for path in dict.fromkeys(to_nfc(p) for p in body.paths):
        reason = analyzer.precheck(path).reason
        if reason is None:
            jobs.append(_submit(ctx, path, []))
        else:
            rejected.append({"path": path, "code": reason})
    return {"jobs": jobs, "rejected": rejected}


@router.post("/reanalyze", status_code=status.HTTP_202_ACCEPTED)
def reanalyze(
    body: ReanalyzeBody,
    ctx: ReadyCtx,
    _profile: ActiveProfile,
    analyzer: AnalyzerDep,
) -> dict[str, object]:
    path = to_nfc(body.path)
    waive = sorted(set(body.waive))
    verdict = analyzer.precheck(path, waive=waive)
    if verdict.error is not None:
        raise ApiError(verdict.error, status=HTTPStatus.UNPROCESSABLE_ENTITY)
    if verdict.conditions:
        raise ApiError(
            ErrorCode.CONFIRMATION_REQUIRED,
            details={"conditions": list(verdict.conditions)},
        )
    return {"job": _submit(ctx, path, waive)}


def _field_value(item: Inspection, key: str) -> float | int | None:
    value = item.note.values.get(key) if item.note is not None else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


@router.get("/result")
def result(
    path: Annotated[str, Query(min_length=1)],
    _profile: ActiveProfile,
    analyzer: AnalyzerDep,
) -> dict[str, object]:
    item = analyzer.inspect(to_nfc(path))
    if item.note is None:
        raise ApiError(ErrorCode.PATH_NOT_FOUND, details={"path": path})
    if not item.is_target or item.entity is None:
        raise ApiError(NOT_ANALYZABLE, status=HTTPStatus.UNPROCESSABLE_ENTITY)
    analysis = item.analysis
    row = analyzer.latest_run(item.path)
    outputs = item.plugin.output_fields if item.plugin is not None else ()
    fields = [
        {
            "key": key,
            "value": _field_value(item, key),
            "unit": unit.unit if (unit := item.entity.field(key)) else None,
        }
        for key in outputs
    ]
    data_path = item.data_path
    return {
        "path": item.path,
        "name": item.name,
        "state": item.state,
        "quality": item.text_value(analysis.quality_field if analysis else None),
        "quality_reasons": list(row.quality_reasons) if row is not None else [],
        "fields": fields,
        "plots": [dict(p) for p in row.plots] if row is not None else [],
        "data_path": data_path.to_dict() if data_path is not None else None,
        "last_run": row.last_run() if row is not None else None,
    }
