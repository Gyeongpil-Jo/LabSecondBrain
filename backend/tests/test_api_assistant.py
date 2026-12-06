"""The assistant routes (05 3.11) and the event stream framing (04 3.3)."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import httpx2
import pytest

from backend.api.assistant import event_frames
from backend.app_context import AppContext
from backend.core import assistant as assistant_module
from backend.core.assistant import ASSISTANT, AssistantService
from backend.core.claude_client import DEFAULT_MODEL, ClaudeService
from backend.core.vault_state import StateLayout
from backend.main import create_app
from backend.settings import Settings
from backend.tests.claude_fakes import (
    FakeClaudeTransport,
    answer_stream,
    claude_sse,
    make_service,
    message_start_event,
    search_result_citation,
    sse_response,
    text_block_events,
    thinking_block_events,
)
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    open_api_client,
)
from backend.tests.test_assistant import HangingBody, hanging_response

RAMAN_PATH: Final = "20_Measurements/Raman/Raman-261006-01.md"
RAMAN_SOURCE: Final = f"vault://{RAMAN_PATH}"
CITED: Final = "# Raman-261006-01"
ANSWER: Final = "선폭은 39.3 cm⁻¹입니다."
QUESTION: Final = "[[Raman-261006-01]] 2D 피크 폭은?"
SENTINEL_KEY: Final = "sk-ant-test-SENTINEL"
ASK: Final = "/api/assistant/ask"
CONVERSATIONS: Final = "/api/assistant/conversations"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def transport() -> FakeClaudeTransport:
    return FakeClaudeTransport()


@pytest.fixture
def client(
    app_settings: Settings, transport: FakeClaudeTransport
) -> Iterator[ApiTestClient]:
    """The app with the assistant installed and a fake Claude transport."""
    app = create_app(app_settings, service_installers=[assistant_module.install])
    with open_api_client(app) as api:
        assert api.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        api.ctx.claude = make_service(transport)
        yield api


def frame(event: str, data: object) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n".encode()


def cited_answer(title: str = "model title") -> list[dict[str, object]]:
    citation = search_result_citation(RAMAN_SOURCE, title, CITED)
    return answer_stream([(ANSWER, [citation])])


def parse_frames(body: bytes) -> list[tuple[str, dict[str, object]]]:
    events = []
    for chunk in body.decode("utf-8").split("\n\n"):
        if chunk:
            head, data = chunk.split("\n")
            events.append((head.removeprefix("event: "), json.loads(data[6:])))
    return events


def ask(
    client: ApiTestClient, question: str, conversation_id: str | None = None
) -> httpx2.Response:
    body = {"conversation_id": conversation_id, "question": question}
    return client.post(ASK, json=body)


def vault_snapshot(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


# --- POST /api/assistant/ask ----------------------------------------------------------


def test_ask_streams_frames_byte_for_byte_with_stream_headers(
    client: ApiTestClient, transport: FakeClaudeTransport
) -> None:
    transport.queue(sse_response(cited_answer()))

    response = ask(client, QUESTION)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    conversation_id = parse_frames(response.content)[-1][1]["conversation_id"]
    badges = parse_frames(response.content)[0][1]["badges"]
    assert response.content == b"".join(
        [
            frame("citation", {"seg": 0, "cited_text": CITED, "badges": badges}),
            frame("text", {"seg": 0, "text": ANSWER}),
            frame(
                "done",
                {
                    "conversation_id": conversation_id,
                    "turn": 1,
                    "stop_reason": "end_turn",
                    "usage": {
                        "input_tokens": 120,
                        "output_tokens": 30,
                        "cache_read_input_tokens": 0,
                        "cache_creation_input_tokens": 0,
                    },
                },
            ),
        ]
    )
    assert [badge["kind"] for badge in badges] == ["note", "raw_path"]  # type: ignore[index]


def test_ask_without_key_streams_single_disabled_frame(
    client: ApiTestClient, transport: FakeClaudeTransport
) -> None:
    client.ctx.claude = ClaudeService(None, DEFAULT_MODEL)

    response = ask(client, "질문")

    assert response.status_code == 200
    assert response.content == b'event: disabled\ndata: {"reason":"no_api_key"}\n\n'
    assert transport.request_count == 0
    assert client.get(CONVERSATIONS).json()["total"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"conversation_id": None, "question": ""},
        {"conversation_id": None, "question": "x" * 4_001},
        {"conversation_id": None},
        {"conversation_id": None, "question": "q", "origin": "agent"},
    ],
)
def test_ask_invalid_body_returns_422_json_before_stream(
    client: ApiTestClient, transport: FakeClaudeTransport, body: dict[str, object]
) -> None:
    response = client.post(ASK, json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert transport.request_count == 0


def test_ask_unknown_conversation_streams_error_event(client: ApiTestClient) -> None:
    response = ask(client, "질문", "f" * 32)

    assert response.status_code == 200
    assert parse_frames(response.content) == [
        (
            "error",
            {
                "code": "conversation_not_found",
                "retryable": False,
                "discard_partial": False,
                "request_id": None,
            },
        )
    ]


def test_ask_route_leaves_vault_files_unchanged(
    client: ApiTestClient, transport: FakeClaudeTransport
) -> None:
    root = client.ctx.vault_state.vault_path
    before = vault_snapshot(root)
    transport.queue(sse_response(cited_answer()))

    response = ask(client, QUESTION)
    conversation_id = parse_frames(response.content)[-1][1]["conversation_id"]
    client.get(f"{CONVERSATIONS}/{conversation_id}")
    client.delete(f"{CONVERSATIONS}/{conversation_id}")

    assert vault_snapshot(root) == before


@pytest.mark.anyio
async def test_event_frames_closed_by_disconnect_stops_model_call(
    app_ctx: AppContext, transport: FakeClaudeTransport
) -> None:
    app_ctx.claude = make_service(transport)
    assistant_module.install(app_ctx)
    service = app_ctx.services.get(ASSISTANT)
    head = [message_start_event(), *thinking_block_events(0)]
    head += text_block_events(1, "Part", close=False)
    body = HangingBody(claude_sse(head))
    transport.queue(lambda request: hanging_response(body))
    frames = event_frames(service.ask(None, QUESTION))

    first = await anext(frames)
    await frames.aclose()

    assert first == frame("text", {"seg": 0, "text": "Part"})
    assert body.closed is True
    assert service.list_conversations() == ([], 0)


# --- conversations and status ---------------------------------------------------------


def test_conversation_routes_list_get_and_delete(
    client: ApiTestClient, transport: FakeClaudeTransport
) -> None:
    transport.queue(sse_response(cited_answer()))
    done = parse_frames(ask(client, QUESTION).content)[-1][1]
    conversation_id = done["conversation_id"]

    listed = client.get(CONVERSATIONS, params={"limit": 10})
    detail = client.get(f"{CONVERSATIONS}/{conversation_id}")

    assert listed.json() == {
        "items": [
            {
                "id": conversation_id,
                "title": QUESTION,
                "updated_at": "2026-10-06T09:00:00+09:00",
                "turns": 1,
            }
        ],
        "total": 1,
        "limit": 10,
        "offset": 0,
    }
    body = detail.json()
    assert set(body) == {
        "id",
        "title",
        "model",
        "prompt_version",
        "created_at",
        "updated_at",
        "stale",
        "turns",
    }
    assert body["stale"] is False
    turn = body["turns"][0]
    assert set(turn) == {"seq", "question", "display", "stop_reason", "created_at"}
    assert turn["question"] == QUESTION
    assert turn["display"]["segments"][0]["text"] == ANSWER
    badge = turn["display"]["segments"][0]["citations"][0]["badges"][0]
    assert badge["path"] == RAMAN_PATH and "missing" not in badge

    assert client.delete(f"{CONVERSATIONS}/{conversation_id}").status_code == 204
    missing = client.get(f"{CONVERSATIONS}/{conversation_id}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "conversation_not_found"
    again = client.delete(f"{CONVERSATIONS}/{conversation_id}")
    assert again.status_code == 404


def test_status_route_returns_only_claude_status_fields(client: ApiTestClient) -> None:
    client.ctx.claude = ClaudeService(None, DEFAULT_MODEL)

    response = client.get("/api/assistant/status")

    assert response.json() == {
        "enabled": False,
        "model": DEFAULT_MODEL,
        "reason": "no_api_key",
        "last_error": None,
    }


def test_routes_without_installed_service_answer_internal(
    app_settings: Settings,
) -> None:
    with open_api_client(create_app(app_settings)) as api:
        response = api.get(CONVERSATIONS)

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal"


def test_assistant_responses_logs_and_storage_never_contain_api_key(
    client: ApiTestClient,
    transport: FakeClaudeTransport,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client.ctx.claude = make_service(transport, api_key=SENTINEL_KEY)
    transport.queue(sse_response(cited_answer()))
    transport.queue(sse_response([message_start_event()]))

    with caplog.at_level(logging.DEBUG):
        first = ask(client, QUESTION)
        conversation_id = parse_frames(first.content)[-1][1]["conversation_id"]
        responses = [
            first,
            ask(client, "다음", str(conversation_id)),
            client.get(CONVERSATIONS),
            client.get(f"{CONVERSATIONS}/{conversation_id}"),
            client.get("/api/assistant/status"),
        ]

    assert transport.request_count == 2
    for response in responses:
        assert b"SENTINEL" not in response.content
        assert all("SENTINEL" not in value for value in response.headers.values())
    assert all("SENTINEL" not in record.getMessage() for record in caplog.records)
    db = StateLayout(client.ctx.settings.state_path).app_db
    assert b"SENTINEL" not in db.read_bytes()


def test_installed_service_is_registered_under_assistant_key(
    client: ApiTestClient,
) -> None:
    assert isinstance(client.ctx.services.get(ASSISTANT), AssistantService)
