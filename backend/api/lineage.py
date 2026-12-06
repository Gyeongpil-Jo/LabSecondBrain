"""Lineage (docs 05 3.9): the graph of the lineage view and one note's trace.

Both routes compute from the index on every request (D-22) and need an active
profile (05 1.7). ``types`` and ``statuses`` are comma-separated lists.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from backend.api.deps import ActiveProfile, Ctx, IndexerDep
from backend.api.errors import ApiError, ErrorCode
from backend.core.lineage_service import (
    DEFAULT_DEPTH,
    MAX_DEPTH,
    Direction,
    LineageFilter,
    LineageService,
)
from backend.core.vault_indexer import QueryTimeoutError

router = APIRouter(prefix="/api/lineage", tags=["lineage"])

LIST_SEPARATOR: Final = ","
MIN_DEPTH: Final = 1
QUERY_TIMEOUT_MESSAGE: Final = "The lineage query ran past its time limit."

DepthQuery = Annotated[int, Query(ge=MIN_DEPTH, le=MAX_DEPTH)]


def get_lineage_service(
    ctx: Ctx, indexer: IndexerDep, _: ActiveProfile
) -> LineageService:
    return LineageService(indexer, ctx.registry)


LineageServiceDep = Annotated[LineageService, Depends(get_lineage_service)]


def split_list(value: str | None) -> tuple[str, ...]:
    """``"a,b, c"`` → ``("a", "b", "c")``; empty items are dropped."""
    if value is None:
        return ()
    return tuple(item.strip() for item in value.split(LIST_SEPARATOR) if item.strip())


@router.get("/graph")
def lineage_graph(
    service: LineageServiceDep,
    types: str | None = None,
    statuses: str | None = None,
    q: str | None = None,
    root: str | None = None,
    direction: Direction = "both",
    depth: DepthQuery = DEFAULT_DEPTH,
    include_ppt: bool = True,
) -> dict[str, object]:
    """``LineageGraph`` for a ``LineageFilter``; nodes are cut at 2,000."""
    lineage_filter = LineageFilter(
        types=split_list(types),
        statuses=split_list(statuses),
        q=q,
        root=root,
        direction=direction,
        depth=depth,
        include_ppt=include_ppt,
    )
    try:
        return service.graph(lineage_filter).to_json()
    except QueryTimeoutError:
        raise ApiError(ErrorCode.QUERY_TIMEOUT, QUERY_TIMEOUT_MESSAGE) from None


@router.get("/trace")
def lineage_trace(
    service: LineageServiceDep,
    path: str,
    direction: Direction = "both",
    depth: DepthQuery = DEFAULT_DEPTH,
) -> dict[str, object]:
    """``LineageGraph & {root, ancestors, descendants}`` around one note."""
    try:
        return service.trace(path, direction, depth).to_json()
    except QueryTimeoutError:
        raise ApiError(ErrorCode.QUERY_TIMEOUT, QUERY_TIMEOUT_MESSAGE) from None
