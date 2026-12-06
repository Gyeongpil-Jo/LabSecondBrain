"""Offline stand-ins for the Anthropic API (docs 04 chapter 4).

``FakeClaudeTransport`` answers SDK requests from a queue through an
``httpx2.MockTransport``, so ``ClaudeService`` runs its real SDK code path
without a socket. The builders below produce canned Messages API bodies and
server-sent event streams; Track B and Q&A tests in later cards reuse them.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

import anthropic
import httpx2

from backend.core.claude_client import DEFAULT_MODEL, ClaudeService

TEST_API_KEY = "sk-ant-test"
TEST_REQUEST_ID = "req_test"
SSE_CONTENT_TYPE = "text/event-stream"
# The SDK honours retry-after-ms, so retried test requests wait one millisecond.
FAST_RETRY_HEADERS = {"retry-after-ms": "1"}
DEFAULT_USAGE = {
    "input_tokens": 120,
    "output_tokens": 30,
    "cache_read_input_tokens": 0,
    "cache_creation_input_tokens": 0,
}

ResponseFactory = Callable[[httpx2.Request], httpx2.Response]
QueuedReply = httpx2.Response | ResponseFactory | Exception


# --- message bodies -----------------------------------------------------------------


def thinking_block() -> dict[str, Any]:
    """The empty thinking block that adaptive thinking puts first by default."""
    return {"type": "thinking", "thinking": "", "signature": "sig_test"}


def message_body(
    text: str | None,
    stop_reason: str = "end_turn",
    *,
    stop_details: dict[str, Any] | None = None,
    usage: dict[str, int] | None = None,
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """A non-streaming Messages API response: a thinking block, then ``text``."""
    content: list[dict[str, Any]] = [thinking_block()]
    if text is not None:
        content.append({"type": "text", "text": text})
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "stop_details": stop_details,
        "usage": dict(usage or DEFAULT_USAGE),
    }


def refusal_details(category: str | None = "general_harms") -> dict[str, Any]:
    return {"type": "refusal", "category": category, "explanation": None}


def link_reply(candidates: Sequence[dict[str, Any]]) -> str:
    """The JSON text a Track B reply carries in its text block."""
    return json.dumps({"candidates": list(candidates)}, ensure_ascii=False)


def error_body(
    error_type: str, message: str = "error", *, error_code: str | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"type": error_type, "message": message}
    if error_code is not None:
        error["details"] = {"error_code": error_code}
    return {"type": "error", "error": error}


# --- server-sent events -------------------------------------------------------------


def claude_sse(events: list[dict[str, Any]]) -> bytes:
    """Encode events as ``event: <type>\\ndata: <json>\\n\\n`` frames."""
    frames = (
        f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
        for event in events
    )
    return "".join(frames).encode("utf-8")


def search_result_citation(
    source: str,
    title: str,
    cited_text: str,
    *,
    search_result_index: int = 0,
    start_block_index: int = 0,
    end_block_index: int = 1,
) -> dict[str, Any]:
    return {
        "type": "search_result_location",
        "source": source,
        "title": title,
        "cited_text": cited_text,
        "search_result_index": search_result_index,
        "start_block_index": start_block_index,
        "end_block_index": end_block_index,
    }


def message_start_event(model: str = DEFAULT_MODEL) -> dict[str, Any]:
    message = message_body(None, model=model)
    message["content"] = []
    message["stop_reason"] = None
    message["usage"] = {**DEFAULT_USAGE, "output_tokens": 1}
    return {"type": "message_start", "message": message}


def thinking_block_events(index: int) -> list[dict[str, Any]]:
    return [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "thinking", "thinking": "", "signature": ""},
        },
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "signature_delta", "signature": "sig_test"},
        },
        {"type": "content_block_stop", "index": index},
    ]


def text_block_events(
    index: int,
    text: str,
    citations: Sequence[dict[str, Any]] = (),
    *,
    close: bool = True,
) -> list[dict[str, Any]]:
    """One text block: its citations first (as the API sends them), then text."""
    events: list[dict[str, Any]] = [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "text", "text": "", "citations": None},
        }
    ]
    events.extend(
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "citations_delta", "citation": citation},
        }
        for citation in citations
    )
    events.append(
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "text_delta", "text": text},
        }
    )
    if close:
        events.append({"type": "content_block_stop", "index": index})
    return events


def message_end_events(
    stop_reason: str = "end_turn", output_tokens: int = 30
) -> list[dict[str, Any]]:
    return [
        {
            "type": "message_delta",
            "delta": {"type": "message_delta", "stop_reason": stop_reason},
            "usage": {"output_tokens": output_tokens},
        },
        {"type": "message_stop"},
    ]


def stream_error_event(error_type: str, message: str = "error") -> dict[str, Any]:
    """A mid-stream error frame; the SDK raises it as a status-200 error."""
    return {"type": "error", "error": {"type": error_type, "message": message}}


def answer_stream(
    segments: Sequence[tuple[str, Sequence[dict[str, Any]]]],
    stop_reason: str = "end_turn",
) -> list[dict[str, Any]]:
    """A complete Q&A stream: a thinking block, then one text block per segment."""
    events = [message_start_event(), *thinking_block_events(0)]
    for offset, (text, citations) in enumerate(segments, start=1):
        events.extend(text_block_events(offset, text, citations))
    events.extend(message_end_events(stop_reason))
    return events


# --- HTTP responses -------------------------------------------------------------------


def json_response(
    body: dict[str, Any],
    status: int = 200,
    *,
    request_id: str = TEST_REQUEST_ID,
    headers: dict[str, str] | None = None,
) -> httpx2.Response:
    all_headers = {"request-id": request_id, **FAST_RETRY_HEADERS, **(headers or {})}
    return httpx2.Response(status, json=body, headers=all_headers)


def message_response(
    text: str | None,
    stop_reason: str = "end_turn",
    *,
    stop_details: dict[str, Any] | None = None,
    request_id: str = TEST_REQUEST_ID,
) -> httpx2.Response:
    body = message_body(text, stop_reason, stop_details=stop_details)
    return json_response(body, request_id=request_id)


def error_response(
    status: int,
    error_type: str,
    message: str = "error",
    *,
    error_code: str | None = None,
    request_id: str = TEST_REQUEST_ID,
) -> httpx2.Response:
    body = error_body(error_type, message, error_code=error_code)
    return json_response(body, status, request_id=request_id)


def sse_response(
    events: list[dict[str, Any]], *, request_id: str = TEST_REQUEST_ID
) -> httpx2.Response:
    headers = {"content-type": SSE_CONTENT_TYPE, "request-id": request_id}
    return httpx2.Response(200, content=claude_sse(events), headers=headers)


# --- transport ------------------------------------------------------------------------


class FakeClaudeTransport:
    """Answers each request with the next queued reply and records the request.

    A queued ``Exception`` is raised inside the transport (for example
    ``httpx2.ConnectError``), as a real connection failure would be. A request
    after the queue is empty fails the test.
    """

    def __init__(self, replies: Sequence[QueuedReply] = ()) -> None:
        self._replies: list[QueuedReply] = list(replies)
        self.requests: list[httpx2.Request] = []

    def queue(self, *replies: QueuedReply) -> None:
        self._replies.extend(replies)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        request.read()
        self.requests.append(request)
        if not self._replies:
            raise AssertionError(f"unexpected Claude request: {request.url}")
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx2.Response):
            return reply
        return reply(request)

    async def ahandle(self, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        return self.handle(request)

    def sync_client(self) -> httpx2.Client:
        return anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self.handle))

    def async_client(self) -> httpx2.AsyncClient:
        return anthropic.DefaultAsyncHttpxClient(
            transport=httpx2.MockTransport(self.ahandle)
        )

    def sent_json(self, index: int = -1) -> dict[str, Any]:
        """The JSON body of a recorded request (the last one by default)."""
        return json.loads(self.requests[index].content)

    @property
    def request_count(self) -> int:
        return len(self.requests)


def make_service(
    transport: FakeClaudeTransport,
    *,
    model: str = DEFAULT_MODEL,
    max_retries: int = 0,
    api_key: str = TEST_API_KEY,
) -> ClaudeService:
    """An enabled service whose sync and async clients both use ``transport``."""
    return ClaudeService(
        api_key,
        model,
        max_retries=max_retries,
        http_client=transport.sync_client(),
        async_http_client=transport.async_client(),
    )
