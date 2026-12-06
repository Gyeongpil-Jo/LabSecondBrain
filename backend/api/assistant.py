"""The assistant (docs 05 3.11, 04 3.3).

``POST /api/assistant/ask`` answers ``200 text/event-stream``: frames
``event: <type>\\ndata: <JSON>\\n\\n`` ending with exactly one ``done``,
``error`` or ``disabled``. Only request validation fails before the stream
(422); every later failure is an ``error`` event. When the browser goes away,
the model stream is closed and nothing is stored. Conversations live in
``app.sqlite`` only; deleting one removes its rows.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field

from backend.api.deps import Ctx, PageDep, RequestModel
from backend.api.errors import ApiError, ErrorCode
from backend.core.assistant import (
    ASSISTANT,
    QUESTION_MAX_CHARS,
    AssistantEvent,
    AssistantService,
)

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

EVENT_STREAM: Final = "text/event-stream"
STREAM_HEADERS: Final = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
SERVICE_MISSING_MESSAGE: Final = "The assistant service is not installed."


class AskRequest(RequestModel):
    conversation_id: str | None = None
    question: str = Field(min_length=1, max_length=QUESTION_MAX_CHARS)


def get_service(ctx: Ctx) -> AssistantService:
    """The registered service; its absence is a wiring defect (500)."""
    service = ctx.services.find(ASSISTANT)
    if not isinstance(service, AssistantService):
        raise ApiError(ErrorCode.INTERNAL, SERVICE_MISSING_MESSAGE)
    return service


ServiceDep = Annotated[AssistantService, Depends(get_service)]


async def event_frames(
    events: AsyncIterator[AssistantEvent],
) -> AsyncGenerator[bytes, None]:
    """Encode the events; closing this stream closes the turn and the model call."""
    try:
        async for event in events:
            yield event.frame()
    finally:
        aclose = getattr(events, "aclose", None)
        if aclose is not None:
            await aclose()


@router.post("/ask")
async def ask(
    body: AskRequest, request: Request, service: ServiceDep
) -> StreamingResponse:
    events = service.ask(
        body.conversation_id, body.question, cancelled=request.is_disconnected
    )
    return StreamingResponse(
        event_frames(events), media_type=EVENT_STREAM, headers=STREAM_HEADERS
    )


@router.get("/conversations")
def list_conversations(service: ServiceDep, page: PageDep) -> dict[str, object]:
    """``{items: [{id, title, updated_at, turns}], total, limit, offset}``."""
    items, total = service.list_conversations(page.limit, page.offset)
    return {
        "items": [item.to_dict() for item in items],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, service: ServiceDep) -> dict[str, object]:
    conversation = service.conversation(conversation_id)
    if conversation is None:
        raise ApiError(
            ErrorCode.CONVERSATION_NOT_FOUND,
            details={"conversation_id": conversation_id},
        )
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str, service: ServiceDep) -> Response:
    if not service.delete_conversation(conversation_id):
        raise ApiError(
            ErrorCode.CONVERSATION_NOT_FOUND,
            details={"conversation_id": conversation_id},
        )
    return Response(status_code=204)


@router.get("/status")
def claude_status(ctx: Ctx) -> dict[str, object]:
    """``ClaudeStatus``: ``enabled``, ``model``, ``reason``, ``last_error`` only."""
    return ctx.claude.status().model_dump(mode="json")
