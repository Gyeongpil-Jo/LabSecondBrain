"""Guardrail rules and the audit log, read-only (docs 05 3.14).

No route changes or deletes ``rules.yaml`` or the audit log.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, Query

from backend.api.deps import AuditDep, Ctx

router = APIRouter(prefix="/api/guardrails", tags=["guardrails"])

DEFAULT_AUDIT_LIMIT: Final = 200
MAX_AUDIT_LIMIT: Final = 1000

AuditResultFilter = Literal[
    "allowed",
    "denied",
    "blocked",
    "batch_committed",
    "batch_commit_failed",
    "snapshot_failed",
    "rollback",
    "stale_lock_removed",
]
OriginFilter = Literal["human_edit", "human_triggered", "agent"]


@router.get("/rules")
def rules(ctx: Ctx) -> dict[str, object]:
    """``EffectivePolicy.describe()``; ``{}`` while the policy failed to load."""
    policy = ctx.policy
    return {
        "policy": policy.status,
        "load_error": policy.load_error,
        "rules": policy.describe(),
    }


@router.get("/audit-log")
def audit_log(
    audit: AuditDep,
    limit: Annotated[int, Query(ge=1, le=MAX_AUDIT_LIMIT)] = DEFAULT_AUDIT_LIMIT,
    before_seq: Annotated[int | None, Query(ge=1)] = None,
    result: AuditResultFilter | None = None,
    origin: OriginFilter | None = None,
) -> dict[str, object]:
    """Newest first; ``next_before_seq`` pages further back (``None`` at the end)."""
    records = audit.tail(limit, before_seq=before_seq, result=result, origin=origin)
    next_before = records[-1].seq if len(records) == limit else None
    return {
        "items": [record.to_json() for record in records],
        "next_before_seq": next_before,
    }
