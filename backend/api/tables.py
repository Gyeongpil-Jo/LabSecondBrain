"""Tables and cross-query presets (docs 05 3.8).

No route writes: every one reads the index views through ``TableService``.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends
from pydantic import Field, JsonValue

from backend.api.deps import ActiveProfile, Ctx, IndexerDep, RequestModel
from backend.api.errors import ApiError, ErrorCode
from backend.core.lineage_service import LineageService
from backend.core.table_service import (
    DEFAULT_QUERY_LIMIT,
    MAX_QUERY_LIMIT,
    FilterOp,
    SortDirection,
    TableFilter,
    TableQuery,
    TableService,
    TableServiceError,
    TableSort,
)
from backend.core.vault_indexer import QueryTimeoutError

router = APIRouter(prefix="/api/tables", tags=["tables"])

QUERY_TIMEOUT_MESSAGE: Final = "The query ran past its time limit."


class TableFilterBody(RequestModel):
    field: str
    op: FilterOp
    value: JsonValue = None


class TableSortBody(RequestModel):
    field: str
    direction: SortDirection = "asc"


class TableQueryBody(RequestModel):
    """``TableQuery`` of 05 3.8."""

    type: str | None
    filters: list[TableFilterBody] = Field(default_factory=list)
    columns: list[str] | None = None
    sort: list[TableSortBody] = Field(default_factory=list)
    limit: int = Field(default=DEFAULT_QUERY_LIMIT, ge=1, le=MAX_QUERY_LIMIT)
    offset: int = Field(default=0, ge=0)

    def to_query(self) -> TableQuery:
        return TableQuery(
            type=self.type,
            filters=tuple(TableFilter(f.field, f.op, f.value) for f in self.filters),
            columns=tuple(self.columns) if self.columns is not None else None,
            sort=tuple(TableSort(s.field, s.direction) for s in self.sort),
            limit=self.limit,
            offset=self.offset,
        )


class PresetRunBody(RequestModel):
    params: dict[str, JsonValue] = Field(default_factory=dict)


def get_table_service(ctx: Ctx, indexer: IndexerDep) -> TableService:
    return TableService(indexer, ctx.registry, LineageService(indexer, ctx.registry))


TableServiceDep = Annotated[TableService, Depends(get_table_service)]


def _api_error(error: TableServiceError) -> ApiError:
    return ApiError(error.code, error.message, details=error.details)


@router.get("/types")
def table_types(service: TableServiceDep) -> dict[str, object]:
    """Every ``type`` in the index with its label, profile and count."""
    return {"items": [item.to_json() for item in service.types()]}


@router.post("/query")
def table_query(body: TableQueryBody, service: TableServiceDep) -> dict[str, object]:
    """``TableResult``; 422 ``param_invalid`` for an operator misfitting a field."""
    try:
        return service.query(body.to_query()).to_json()
    except TableServiceError as error:
        raise _api_error(error) from None
    except QueryTimeoutError:
        raise ApiError(ErrorCode.QUERY_TIMEOUT, QUERY_TIMEOUT_MESSAGE) from None


@router.get("/presets")
def table_presets(_: ActiveProfile, service: TableServiceDep) -> dict[str, object]:
    """``{profile_id, items: PresetInfo[]}`` of the active profile."""
    return service.presets()


@router.post("/presets/{preset_id}/run")
def run_table_preset(
    preset_id: str,
    body: PresetRunBody,
    _: ActiveProfile,
    service: TableServiceDep,
) -> dict[str, object]:
    """``PresetResult``; 404 ``preset_not_found``, 422 ``param_invalid``
    (``details.param``), 504 ``query_timeout``."""
    try:
        return service.run_preset(preset_id, body.params)
    except TableServiceError as error:
        raise _api_error(error) from None
    except QueryTimeoutError:
        raise ApiError(ErrorCode.QUERY_TIMEOUT, QUERY_TIMEOUT_MESSAGE) from None
