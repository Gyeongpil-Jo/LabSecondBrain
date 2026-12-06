"""Notifications (docs 05 3.14, 03 chapter 8).

The list, "confirm" and "dismiss". ``confirm`` takes no body: the action it runs
was stored by the server when the notification was raised, so anything the
client sends is ignored. Only ``generated_blocked`` needs ``If-Match`` (the hash
of the file on disk), because its confirmation writes the pending content as
``human_edit`` ``api:pending.adopt``; other confirmations queue a
``human_triggered`` job.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query

from backend.api.deps import ReadyCtx, optional_if_match
from backend.api.errors import ApiError, ErrorCode
from backend.api.notes import conflict_error
from backend.app_context import NOTIFICATIONS, AppContext
from backend.core.notifications import (
    DEFAULT_LIST_LIMIT,
    MAX_LIST_LIMIT,
    NotificationError,
    NotificationService,
)
from backend.core.vault_state import PendingNotFoundError
from backend.core.vault_writer import WriteConflictError

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

StateQuery = Literal["open", "resolved", "dismissed", "all"]
DEFAULT_STATE: Final = "open"
SERVICE_MISSING_MESSAGE: Final = "The notification service is not installed."


def get_service(ctx: ReadyCtx) -> NotificationService:
    """The registered service; its absence is a wiring defect (500)."""
    service = ctx.services.find(NOTIFICATIONS)
    if not isinstance(service, NotificationService):
        raise ApiError(ErrorCode.INTERNAL, SERVICE_MISSING_MESSAGE)
    return service


ServiceDep = Annotated[NotificationService, Depends(get_service)]
IfMatchDep = Annotated[str | None, Depends(optional_if_match)]


@contextmanager
def _service_errors(ctx: AppContext) -> Iterator[None]:
    """Turn the service's refusals into the error rows of 05 3.14."""
    try:
        yield
    except NotificationError as error:
        raise ApiError(error.code, details=error.details) from None
    except PendingNotFoundError as error:
        raise ApiError(
            ErrorCode.PENDING_NOT_FOUND, details={"pending_id": error.pending_id}
        ) from None
    except WriteConflictError as error:
        raise conflict_error(ctx, error) from None


@router.get("")
def list_notifications(
    service: ServiceDep,
    state: StateQuery = DEFAULT_STATE,
    limit: Annotated[int, Query(ge=1, le=MAX_LIST_LIMIT)] = DEFAULT_LIST_LIMIT,
    before: str | None = None,
) -> dict[str, object]:
    """``{items: Notification[]}``, newest first; ``before`` is the last id seen."""
    items = service.list(state=state, limit=limit, before=before)
    return {"items": [item.to_dict() for item in items]}


@router.post("/{notification_id}/confirm")
def confirm_notification(
    notification_id: str, ctx: ReadyCtx, service: ServiceDep, if_match: IfMatchDep
) -> dict[str, object]:
    """Run the stored action: ``{notification, result: ConfirmResult}``."""
    with _service_errors(ctx):
        result = service.confirm(notification_id, if_match=if_match)
        notification = service.get(notification_id)
    return {"notification": notification.to_dict(), "result": result.to_dict()}


@router.post("/{notification_id}/dismiss")
def dismiss_notification(
    notification_id: str, ctx: ReadyCtx, service: ServiceDep
) -> dict[str, object]:
    """Close as ``dismissed``; ``generated_blocked`` also keeps the person's file."""
    with _service_errors(ctx):
        notification = service.dismiss(notification_id)
    return {"notification": notification.to_dict()}
