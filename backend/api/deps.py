"""Shared FastAPI dependencies (docs 05 chapter 1).

- ``get_ctx``: the application's ``AppContext``.
- ``write_source``: the write origin a route fixes in code (1.5); request bodies
  derive from ``RequestModel``, which refuses ``origin``-like keys.
- ``if_match`` / ``parse_if_match``: the content-hash precondition (1.3).
- ``require_vault_ready``, ``require_index_ready``, ``require_active_profile`` and
  ``require_writes_allowed``: the state preconditions of 1.7. ``get_writer``,
  ``get_indexer`` and ``get_audit`` check them and return the typed service.
- ``page_params`` and ``paged``: the paged list shape of 1.4.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Final, Generic, TypeVar

from fastapi import Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict

from backend.api.errors import ApiError, ErrorCode
from backend.app_context import AppContext
from backend.core.audit_log import AuditLog
from backend.core.guardrails import WriteOrigin, validate_origin_detail
from backend.core.profile_model import ProfileSnapshot
from backend.core.vault_indexer import Indexer
from backend.core.vault_writer import VaultWriter

DEFAULT_PAGE_LIMIT: Final = 50
MAX_PAGE_LIMIT: Final = 500
IF_MATCH_PATTERN: Final = re.compile(r'"(?P<sha>[0-9a-f]{64})"')

T = TypeVar("T")


# --- context --------------------------------------------------------------------------


def get_ctx(request: Request) -> AppContext:
    """The ``AppContext`` the lifespan stored on ``app.state``."""
    ctx: AppContext = request.app.state.ctx
    return ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]


# --- write origin (1.5) ---------------------------------------------------------------


class RequestModel(BaseModel):
    """Base for JSON bodies: unknown keys, including ``origin``, are a 422."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class WriteSource:
    """Who writes: fixed by the route, never read from the request (D-04)."""

    origin: WriteOrigin
    origin_detail: str


def write_source(origin: WriteOrigin, origin_detail: str) -> Callable[[], WriteSource]:
    """A dependency that always yields ``(origin, origin_detail)``.

    Use as ``Depends(write_source(WriteOrigin.HUMAN_EDIT, "api:notes.save"))``.
    The values are checked when the route module is imported. API routes never
    write as ``agent`` (1.5).
    """
    if origin is WriteOrigin.AGENT:
        raise ValueError("API routes never write as agent")
    validate_origin_detail(origin_detail)
    source = WriteSource(origin, origin_detail)

    def dependency() -> WriteSource:
        return source

    return dependency


# --- If-Match (1.3) -------------------------------------------------------------------


def parse_if_match(value: str | None) -> str:
    """The sha256 of ``If-Match: "<64 hex>"``.

    A missing header is 428 ``precondition_required``; ``*``, weak validators,
    several values or anything else is 400 ``invalid_if_match``.
    """
    if value is None:
        raise ApiError(ErrorCode.PRECONDITION_REQUIRED)
    match = IF_MATCH_PATTERN.fullmatch(value.strip())
    if match is None:
        raise ApiError(ErrorCode.INVALID_IF_MATCH)
    return match.group("sha")


def if_match(
    value: Annotated[str | None, Header(alias="If-Match")] = None,
) -> str:
    """Dependency for ``IM`` routes: the expected sha256 of the file on disk."""
    return parse_if_match(value)


def optional_if_match(
    value: Annotated[str | None, Header(alias="If-Match")] = None,
) -> str | None:
    """For routes where a new file is sent without ``If-Match`` (3.12 ``PUT``)."""
    return None if value is None else parse_if_match(value)


# --- state preconditions (1.7) --------------------------------------------------------


def require_vault_ready(ctx: Ctx) -> AppContext:
    """503 ``vault_not_ready`` while the vault is unavailable or needs adoption."""
    if not ctx.vault_ready():
        raise ApiError(
            ErrorCode.VAULT_NOT_READY,
            details={"vault": ctx.vault_state.condition},
        )
    return ctx


ReadyCtx = Annotated[AppContext, Depends(require_vault_ready)]


def require_vault_ready_for_changes(request: Request, ctx: Ctx) -> None:
    """``require_vault_ready`` for everything but GET/HEAD (3.12's GETs are open)."""
    if request.method not in ("GET", "HEAD"):
        require_vault_ready(ctx)


def get_indexer(ctx: ReadyCtx) -> Indexer:
    indexer = ctx.indexer
    if indexer is None:
        raise ApiError(ErrorCode.VAULT_NOT_READY, details={"vault": "unavailable"})
    return indexer


def require_index_ready(indexer: Annotated[Indexer, Depends(get_indexer)]) -> Indexer:
    """503 ``index_not_ready`` (with ``Retry-After``) while the index builds."""
    if indexer.status != "ready":
        raise ApiError(ErrorCode.INDEX_NOT_READY)
    return indexer


def get_audit(ctx: ReadyCtx) -> AuditLog:
    audit = ctx.audit
    if audit is None:
        raise ApiError(ErrorCode.VAULT_NOT_READY, details={"vault": "unavailable"})
    return audit


def require_active_profile(ctx: Ctx) -> ProfileSnapshot:
    """409 ``no_active_profile`` when no installed profile is active."""
    profile_id = ctx.registry.active_id()
    if profile_id is None:
        raise ApiError(ErrorCode.NO_ACTIVE_PROFILE)
    return ctx.registry.get(profile_id)


def require_writes_allowed(ctx: ReadyCtx) -> VaultWriter:
    """503 ``writes_suspended`` unless the vault is ``initialized`` with a writer.

    Git, audit and policy states are judged by ``VaultWriter`` per origin (02 6.2).
    """
    writer = ctx.writer
    if writer is None or not ctx.vault_state.writes_allowed():
        raise ApiError(
            ErrorCode.WRITES_SUSPENDED,
            details={"reason": f"vault_{ctx.vault_state.condition}"},
        )
    return writer


get_writer = require_writes_allowed

IndexerDep = Annotated[Indexer, Depends(require_index_ready)]
AuditDep = Annotated[AuditLog, Depends(get_audit)]
ActiveProfile = Annotated[ProfileSnapshot, Depends(require_active_profile)]
WriterDep = Annotated[VaultWriter, Depends(require_writes_allowed)]


# --- paging (1.4) ---------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def page_params(
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = DEFAULT_PAGE_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page:
    """``limit`` (default 50, max 500) and ``offset`` of a paged list."""
    return Page(limit=limit, offset=offset)


PageDep = Annotated[Page, Depends(page_params)]


class Paged(BaseModel, Generic[T]):
    """``{items, total, limit, offset}``; ``total`` counts before the cut."""

    items: list[T]
    total: int
    limit: int
    offset: int


def paged(items: Sequence[T], page: Page) -> Paged[T]:
    """Cut ``items`` (all of them) to ``page``."""
    window = list(items[page.offset : page.offset + page.limit])
    return Paged[T](
        items=window, total=len(items), limit=page.limit, offset=page.offset
    )
