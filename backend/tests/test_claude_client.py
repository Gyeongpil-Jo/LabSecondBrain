"""ClaudeService without a network (docs 04 chapters 1, 2.3, 4 and 6)."""

from __future__ import annotations

import io
import json
import logging
import traceback
from collections.abc import Iterator
from typing import Any

import anthropic
import httpx2
import jsonschema
import pytest

from backend.core import claude_client
from backend.core.claude_client import (
    ANSWER_MAX_TOKENS,
    DEFAULT_MODEL,
    LINK_MAX_TOKENS,
    SLIDE_TEXT_SEND_LIMIT,
    ApiKeyMaskingFilter,
    CandidateNote,
    ClaudeCitationEvent,
    ClaudeError,
    ClaudeErrorCode,
    ClaudeFinalEvent,
    ClaudeService,
    ClaudeStatus,
    ClaudeStreamEvent,
    ClaudeTextEvent,
    LinkCandidate,
    LinkSuggestionRequest,
    RejectedCandidate,
    SlideInput,
    VerifiedCandidate,
    mask_secrets,
    resolve_model,
    take_api_key_from_environ,
    to_claude_error,
)
from backend.tests.claude_fakes import (
    TEST_API_KEY,
    TEST_REQUEST_ID,
    FakeClaudeTransport,
    answer_stream,
    error_response,
    link_reply,
    make_service,
    message_response,
    message_start_event,
    refusal_details,
    search_result_citation,
    sse_response,
    stream_error_event,
    text_block_events,
    thinking_block_events,
)

FORBIDDEN_REQUEST_KEYS = {"temperature", "top_p", "top_k", "thinking", "tools"}
FORBIDDEN_REQUEST_KEYS |= {"tool_choice", "fallbacks"}
UNSUPPORTED_SCHEMA_KEYWORDS = {"minimum", "maximum", "minLength", "maxLength"}
UNSUPPORTED_SCHEMA_KEYWORDS |= {"oneOf", "not"}
SECRET_KEY = "sk-ant-test-secret_Value-123"
SOURCE = "vault://30_Analysis/PPT_Imports/TBG/S-261006-01/LabMeeting-261006.import.md"
SLIDE_SOURCE = f"{SOURCE}#slide-2"
SLIDE_TITLE = "LabMeeting-261006, Slide 02 [generated: worker:ppt_watcher]"
CITED = "Linewidth grows from 26 to above 40 cm⁻¹ below 1.3°"
QUESTION_MESSAGES: list[dict[str, Any]] = [
    {
        "role": "user",
        "content": [
            {
                "type": "search_result",
                "source": SLIDE_SOURCE,
                "title": SLIDE_TITLE,
                "content": [{"type": "text", "text": CITED}],
                "citations": {"enabled": True},
            },
            {"type": "text", "text": "선폭은 어떻게 변하나요?"},
        ],
    }
]


def slides(count: int) -> list[SlideInput]:
    return [
        SlideInput(slide_number=number, text=f"Slide {number}: Raman 2D linewidth.")
        for number in range(1, count + 1)
    ]


def notes(count: int = 2) -> list[CandidateNote]:
    return [
        CandidateNote(
            name=f"@paper{number}",
            path=f"40_Literature/@paper{number}.md",
            type="literature",
            title=f"Paper {number}",
            summary=f"Summary of paper {number}.",
        )
        for number in range(1, count + 1)
    ]


def link_request(slide_count: int = 2, note_count: int = 2) -> LinkSuggestionRequest:
    return LinkSuggestionRequest(
        deck_title="LabMeeting-261006",
        slides=slides(slide_count),
        candidates=notes(note_count),
    )


def candidate(slide_number: int = 1, target: str = "N1") -> dict[str, Any]:
    return {
        "slide_number": slide_number,
        "evidence_sentence": f"Slide {slide_number}: Raman 2D linewidth.",
        "target_note": target,
        "reason": "Same measurement.",
        "confidence": 0.8,
    }


class RecordingVerifier:
    """Stands in for link_verification.verify_candidates (card T3.6)."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[LinkCandidate], list[SlideInput]]] = []

    def __call__(
        self,
        candidates: list[LinkCandidate],
        slide_inputs: list[SlideInput],
        candidate_notes: list[CandidateNote],
    ) -> tuple[list[VerifiedCandidate], list[RejectedCandidate]]:
        self.calls.append((list(candidates), list(slide_inputs)))
        accepted = [
            VerifiedCandidate(
                slide_number=item.slide_number,
                evidence_sentence=item.evidence_sentence,
                target_note=candidate_notes[int(item.target_note[1:]) - 1].name,
                target_path=candidate_notes[int(item.target_note[1:]) - 1].path,
                reason=item.reason,
                confidence=item.confidence,
            )
            for item in candidates
        ]
        return accepted, []


@pytest.fixture
def verifier(monkeypatch: pytest.MonkeyPatch) -> RecordingVerifier:
    recorder = RecordingVerifier()
    monkeypatch.setattr(claude_client, "_verify_candidates", recorder)
    monkeypatch.setattr(claude_client, "_link_system_prompt", lambda: "LINK PROMPT")
    monkeypatch.setattr(claude_client, "_qa_system_prompt", lambda: "QA PROMPT")
    return recorder


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def walk(node: object) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


async def collect(
    service: ClaudeService, messages: list[dict[str, Any]] | None = None
) -> list[ClaudeStreamEvent]:
    return [
        event async for event in service.stream_answer(messages or QUESTION_MESSAGES)
    ]


# --- configuration and the disabled state ------------------------------------


@pytest.mark.parametrize("api_key", [None, "", "   ", " \n\t"])
def test_service_without_key_is_disabled_and_builds_no_client(
    api_key: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "sk-ant-oauth-token")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an SDK client was built without a key")

    monkeypatch.setattr(anthropic, "Anthropic", refuse)
    monkeypatch.setattr(anthropic, "AsyncAnthropic", refuse)

    service = ClaudeService(api_key, DEFAULT_MODEL)

    assert service.status() == ClaudeStatus(
        enabled=False, model=DEFAULT_MODEL, reason="no_api_key", last_error=None
    )


def test_status_without_key_serialises_to_documented_shape() -> None:
    status = ClaudeService(None, DEFAULT_MODEL).status()

    assert status.model_dump(mode="json") == {
        "enabled": False,
        "model": "claude-sonnet-5-5",
        "reason": "no_api_key",
        "last_error": None,
    }


@pytest.mark.parametrize("model", ["", "   "])
def test_service_with_empty_model_uses_default_model(model: str) -> None:
    assert ClaudeService(TEST_API_KEY, model).status().model == DEFAULT_MODEL


def test_resolve_model_keeps_explicit_model_and_defaults_blank_values() -> None:
    assert resolve_model(" claude-opus-5-5 ") == "claude-opus-5-5"
    assert resolve_model(None) == DEFAULT_MODEL
    assert resolve_model("") == DEFAULT_MODEL


def test_service_with_key_is_enabled_and_reports_ok() -> None:
    status = ClaudeService(TEST_API_KEY, DEFAULT_MODEL).status()

    assert status == ClaudeStatus(
        enabled=True, model=DEFAULT_MODEL, reason="ok", last_error=None
    )


def test_service_strips_key_and_sends_to_fixed_base_url(
    verifier: RecordingVerifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9/elsewhere")
    transport = FakeClaudeTransport([message_response(link_reply([]))])
    service = make_service(transport, api_key=f"  {TEST_API_KEY}\n")

    service.suggest_links(link_request())

    sent = transport.requests[0]
    assert str(sent.url) == "https://api.anthropic.com/v1/messages"
    credentials = [
        value
        for name, value in sent.headers.items()
        if name.lower() in {"x-api-key", "authorization"}
    ]
    assert credentials
    assert set(credentials) <= {TEST_API_KEY, f"Bearer {TEST_API_KEY}"}


def test_take_api_key_from_environ_reads_once_and_removes_both_variables() -> None:
    environ = {
        "ANTHROPIC_API_KEY": f" {SECRET_KEY}\n",
        "ANTHROPIC_AUTH_TOKEN": "sk-ant-oauth-token",
        "PATH": "/usr/bin",
    }

    assert take_api_key_from_environ(environ) == SECRET_KEY
    assert environ == {"PATH": "/usr/bin"}
    assert take_api_key_from_environ(environ) is None


def test_take_api_key_from_environ_blank_key_returns_none() -> None:
    environ = {"ANTHROPIC_API_KEY": "  \n"}

    assert take_api_key_from_environ(environ) is None
    assert environ == {}


# --- Track B request ---------------------------------------------------------


def test_suggest_links_without_key_returns_disabled_and_sends_nothing() -> None:
    result = ClaudeService(None, DEFAULT_MODEL).suggest_links(link_request())

    assert result.status == "disabled"
    assert result.accepted == [] and result.rejected == []


def test_suggest_links_sends_schema_and_only_supported_parameters(
    verifier: RecordingVerifier,
) -> None:
    reply = [candidate(1, "N1"), candidate(2, "N2")]
    transport = FakeClaudeTransport([message_response(link_reply(reply))])

    make_service(transport).suggest_links(link_request())

    sent = transport.sent_json()
    headers = transport.requests[0].headers
    assert FORBIDDEN_REQUEST_KEYS.isdisjoint(sent)
    assert "anthropic-beta" not in headers
    assert "cache_control" not in sent
    assert sent["model"] == DEFAULT_MODEL
    assert sent["max_tokens"] == LINK_MAX_TOKENS
    assert sent["system"] == [
        {"type": "text", "text": "LINK PROMPT", "cache_control": {"type": "ephemeral"}}
    ]
    assert sent["output_config"]["effort"] == "low"
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert [message["role"] for message in sent["messages"]] == ["user"]
    jsonschema.validate(
        json.loads(link_reply(reply)), sent["output_config"]["format"]["schema"]
    )


def test_suggest_links_schema_stays_inside_structured_output_subset(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport([message_response(link_reply([]))])

    make_service(transport).suggest_links(link_request())

    schema = transport.sent_json()["output_config"]["format"]["schema"]
    jsonschema.Draft202012Validator.check_schema(schema)
    for node in walk(schema):
        assert UNSUPPORTED_SCHEMA_KEYWORDS.isdisjoint(node), node
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
    aliases = [f"N{number}" for number in range(1, 13)]
    assert aliases in [node.get("enum") for node in walk(schema)]


def test_suggest_links_puts_slides_and_aliased_notes_in_document_block(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport([message_response(link_reply([]))])

    make_service(transport).suggest_links(link_request(slide_count=2, note_count=3))

    content = transport.sent_json()["messages"][0]["content"]
    document, instruction = content
    assert document["type"] == "document"
    assert document["source"]["type"] == "text"
    assert document["source"]["media_type"] == "text/plain"
    assert instruction == {
        "type": "text",
        "text": "Propose link candidates for the slides in the document above.",
    }
    payload = json.loads(document["source"]["data"])
    assert payload["deck_title"] == "LabMeeting-261006"
    assert [slide["slide_number"] for slide in payload["slides"]] == [1, 2]
    assert payload["candidate_notes"] == [
        {
            "id": f"N{number}",
            "type": "literature",
            "title": f"Paper {number}",
            "summary": f"Summary of paper {number}.",
        }
        for number in range(1, 4)
    ]


def test_suggest_links_sends_only_first_6000_chars_of_slide_text(
    verifier: RecordingVerifier,
) -> None:
    long_text = "가" * (SLIDE_TEXT_SEND_LIMIT + 50)
    request = LinkSuggestionRequest(
        deck_title="Deck",
        slides=[SlideInput(slide_number=1, text=long_text)],
        candidates=notes(1),
    )
    reply = [{**candidate(1), "evidence_sentence": "가" * 10}]
    transport = FakeClaudeTransport([message_response(link_reply(reply))])

    make_service(transport).suggest_links(request)

    payload = json.loads(
        transport.sent_json()["messages"][0]["content"][0]["source"]["data"]
    )
    assert payload["slides"][0]["text"] == "가" * SLIDE_TEXT_SEND_LIMIT
    assert verifier.calls[0][1][0].text == long_text


@pytest.mark.parametrize(
    ("slide_count", "note_count"), [(0, 2), (9, 2), (2, 0), (2, 13)]
)
def test_suggest_links_batch_outside_limits_raises_value_error(
    slide_count: int, note_count: int
) -> None:
    service = ClaudeService(TEST_API_KEY, DEFAULT_MODEL)

    with pytest.raises(ValueError):
        service.suggest_links(link_request(slide_count, note_count))


# --- Track B responses -------------------------------------------------------


def test_suggest_links_valid_reply_is_verified_and_returned_as_ok(
    verifier: RecordingVerifier,
) -> None:
    reply = [candidate(1, "n2"), candidate(2, "N1")]
    transport = FakeClaudeTransport([message_response(link_reply(reply))])

    result = make_service(transport).suggest_links(link_request())

    assert result.status == "ok"
    assert result.request_id == TEST_REQUEST_ID
    sent_candidates, sent_slides = verifier.calls[0]
    assert [item.target_note for item in sent_candidates] == ["N2", "N1"]
    assert sent_slides == slides(2)
    assert [item.target_note for item in result.accepted] == ["@paper2", "@paper1"]


def test_suggest_links_refusal_returns_refused_status(
    verifier: RecordingVerifier,
) -> None:
    body = message_response(
        "I can't help with that.", "refusal", stop_details=refusal_details("bio")
    )
    transport = FakeClaudeTransport([body])

    result = make_service(transport).suggest_links(link_request(slide_count=4))

    assert (result.status, result.detail) == ("refused", "bio")
    assert result.accepted == []
    assert transport.request_count == 1
    assert verifier.calls == []


def test_suggest_links_truncated_batch_is_split_once(
    verifier: RecordingVerifier,
) -> None:
    cut = '{"candidates": [{"slide_number": 1, "evid'
    transport = FakeClaudeTransport(
        [
            message_response(cut, "max_tokens"),
            message_response(link_reply([candidate(1), candidate(2)])),
            message_response(cut, "max_tokens"),
        ]
    )

    result = make_service(transport).suggest_links(link_request(slide_count=4))

    sent_slides = [
        [slide["slide_number"] for slide in payload_of(transport, index)["slides"]]
        for index in range(transport.request_count)
    ]
    assert sent_slides == [[1, 2, 3, 4], [1, 2], [3, 4]]
    assert (result.status, result.detail) == ("truncated", "max_tokens")
    assert [item.slide_number for item in result.accepted] == [1, 2]


def test_suggest_links_truncated_halves_both_ok_return_ok(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport(
        [
            message_response("{", "model_context_window_exceeded"),
            message_response(link_reply([candidate(1)])),
            message_response(link_reply([candidate(3)])),
        ]
    )

    result = make_service(transport).suggest_links(link_request(slide_count=3))

    assert result.status == "ok"
    assert [item.slide_number for item in result.accepted] == [1, 3]
    assert transport.request_count == 3


def test_suggest_links_truncated_single_slide_is_not_split(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport([message_response("{", "max_tokens")])

    result = make_service(transport).suggest_links(link_request(slide_count=1))

    assert result.status == "truncated"
    assert transport.request_count == 1


@pytest.mark.parametrize(
    ("text", "stop_reason"),
    [
        ("not json", "end_turn"),
        ('{"candidates": [{"slide_number": 1}]}', "end_turn"),
        (link_reply([candidate(1, "N13")]), "end_turn"),
        (None, "end_turn"),
        (link_reply([]), "stop_sequence"),
        (link_reply([]), "tool_use"),
        (link_reply([]), "pause_turn"),
    ],
)
def test_suggest_links_unusable_reply_returns_invalid_status(
    text: str | None, stop_reason: str, verifier: RecordingVerifier
) -> None:
    transport = FakeClaudeTransport([message_response(text, stop_reason)])

    result = make_service(transport).suggest_links(link_request())

    assert result.status == "invalid"
    assert result.accepted == []
    assert verifier.calls == []
    assert transport.request_count == 1


def test_suggest_links_api_error_returns_error_status_and_sets_last_error(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport(
        [
            error_response(401, "authentication_error", "invalid x-api-key"),
            message_response(link_reply([])),
        ]
    )
    service = make_service(transport)

    failed = service.suggest_links(link_request())
    after_failure = service.status().last_error
    service.suggest_links(link_request())

    assert (failed.status, failed.detail) == ("error", "invalid_api_key")
    assert failed.request_id == TEST_REQUEST_ID
    assert after_failure == "invalid_api_key"
    assert service.status().last_error is None


def payload_of(transport: FakeClaudeTransport, index: int) -> dict[str, Any]:
    document = transport.sent_json(index)["messages"][0]["content"][0]
    return json.loads(document["source"]["data"])


# --- error mapping and retries -----------------------------------------------

ERROR_CASES = [
    (401, "authentication_error", None, "invalid_api_key", False),
    (402, "billing_error", None, "billing", False),
    (403, "permission_error", None, "permission_denied", False),
    (404, "not_found_error", None, "unknown_model", False),
    (400, "invalid_request_error", None, "bad_request", False),
    (413, "request_too_large", None, "request_too_large", False),
    (429, "rate_limit_error", "enforced_spend_limit_reached", "spend_limit", False),
    (429, "rate_limit_error", None, "rate_limited", True),
    (529, "overloaded_error", None, "overloaded", True),
    (504, "timeout_error", None, "timeout", True),
    (500, "api_error", None, "upstream_error", True),
]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "error_type", "error_code", "code", "retryable"), ERROR_CASES
)
async def test_stream_answer_status_error_maps_to_documented_code(
    status: int,
    error_type: str,
    error_code: str | None,
    code: str,
    retryable: bool,
    verifier: RecordingVerifier,
) -> None:
    reply = error_response(status, error_type, error_code=error_code)
    service = make_service(FakeClaudeTransport([reply]))

    with pytest.raises(ClaudeError) as caught:
        await collect(service)

    assert (caught.value.code, caught.value.retryable) == (code, retryable)
    assert caught.value.request_id == TEST_REQUEST_ID
    assert service.status().last_error == code


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error_type", "code", "retryable"),
    [
        ("overloaded_error", "overloaded", True),
        ("rate_limit_error", "rate_limited", True),
        ("api_error", "upstream_error", True),
        ("timeout_error", "timeout", True),
        ("authentication_error", "invalid_api_key", False),
        ("invalid_request_error", "bad_request", False),
        ("something_new", "internal", False),
    ],
)
async def test_stream_answer_midstream_error_is_mapped_by_type(
    error_type: str, code: str, retryable: bool, verifier: RecordingVerifier
) -> None:
    events = [message_start_event(), *text_block_events(0, "partial", close=False)]
    events.append(stream_error_event(error_type))
    service = make_service(FakeClaudeTransport([sse_response(events)]))

    with pytest.raises(ClaudeError) as caught:
        await collect(service)

    assert (caught.value.code, caught.value.retryable) == (code, retryable)


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (httpx2.ConnectError("no route"), "network"),
        (httpx2.ReadTimeout("slow"), "timeout"),
    ],
)
def test_transport_failure_maps_to_network_or_timeout(
    failure: Exception, code: str, verifier: RecordingVerifier
) -> None:
    transport = FakeClaudeTransport([failure])
    service = make_service(transport)

    result = service.suggest_links(link_request())

    assert (result.status, result.detail) == ("error", code)
    assert service.status().last_error == code


def test_unknown_exception_maps_to_internal_without_retry() -> None:
    error = to_claude_error(KeyError("boom"))

    assert (error.code, error.retryable, error.request_id) == ("internal", False, None)


def test_every_error_code_has_a_retry_rule() -> None:
    retryable = {code for code in ClaudeErrorCode if code.retryable}

    assert {code.value for code in retryable} == {
        "rate_limited",
        "overloaded",
        "timeout",
        "upstream_error",
        "network",
    }


def test_retryable_status_is_retried_by_sdk_up_to_max_retries(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport(
        [
            error_response(529, "overloaded_error"),
            error_response(500, "api_error"),
            message_response(link_reply([candidate(1)])),
        ]
    )
    service = make_service(transport, max_retries=2)

    result = service.suggest_links(link_request())

    assert result.status == "ok"
    assert transport.request_count == 3


def test_retryable_status_gives_up_after_max_retries(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport([error_response(429, "rate_limit_error")] * 3)
    service = make_service(transport, max_retries=2)

    result = service.suggest_links(link_request())

    assert (result.status, result.detail) == ("error", "rate_limited")
    assert transport.request_count == 3


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (400, "invalid_request_error"),
        (401, "authentication_error"),
        (402, "billing_error"),
        (403, "permission_error"),
        (404, "not_found_error"),
    ],
)
def test_non_retryable_status_is_not_retried(
    status: int, error_type: str, verifier: RecordingVerifier
) -> None:
    transport = FakeClaudeTransport([error_response(status, error_type)] * 3)

    make_service(transport, max_retries=2).suggest_links(link_request())

    assert transport.request_count == 1


def test_default_service_uses_two_sdk_retries(verifier: RecordingVerifier) -> None:
    transport = FakeClaudeTransport([error_response(529, "overloaded_error")] * 3)
    service = ClaudeService(
        TEST_API_KEY, DEFAULT_MODEL, http_client=transport.sync_client()
    )

    service.suggest_links(link_request())

    assert transport.request_count == 3


@pytest.mark.anyio
async def test_stream_answer_midstream_overload_is_not_retried(
    verifier: RecordingVerifier,
) -> None:
    events = [message_start_event(), *text_block_events(0, "Part", close=False)]
    events.append(stream_error_event("overloaded_error"))
    transport = FakeClaudeTransport([sse_response(events), sse_response(events)])
    service = make_service(transport, max_retries=2)
    received: list[ClaudeStreamEvent] = []

    with pytest.raises(ClaudeError) as caught:
        async for event in service.stream_answer(QUESTION_MESSAGES):
            received.append(event)

    assert caught.value.code == "overloaded"
    assert received == [ClaudeTextEvent(seg=0, text="Part")]
    assert transport.request_count == 1


# --- streaming ---------------------------------------------------------------


@pytest.mark.anyio
async def test_stream_answer_emits_text_citation_and_final_events(
    verifier: RecordingVerifier,
) -> None:
    citation = search_result_citation(SLIDE_SOURCE, SLIDE_TITLE, CITED)
    events = answer_stream([("선폭은 증가합니다.", [citation]), (" 끝.", [])])
    transport = FakeClaudeTransport([sse_response(events, request_id="req_stream")])
    service = make_service(transport)

    received = await collect(service)

    assert received[:3] == [
        ClaudeCitationEvent(
            seg=0,
            source=SLIDE_SOURCE,
            title=SLIDE_TITLE,
            cited_text=CITED,
            search_result_index=0,
            start_block_index=0,
            end_block_index=1,
        ),
        ClaudeTextEvent(seg=0, text="선폭은 증가합니다."),
        ClaudeTextEvent(seg=1, text=" 끝."),
    ]
    final = received[3]
    assert isinstance(final, ClaudeFinalEvent)
    assert len(received) == 4
    assert final.stop_reason == "end_turn"
    assert final.request_id == "req_stream"
    assert final.usage.output_tokens == 30
    assert final.usage.cache_read_input_tokens == 0
    assert [block["type"] for block in final.content] == ["thinking", "text", "text"]
    assert final.content[1]["citations"][0]["cited_text"] == CITED
    json.dumps([event.model_dump(mode="json") for event in received])


@pytest.mark.anyio
async def test_stream_answer_sends_documented_request(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport([sse_response(answer_stream([("ok", [])]))])

    await collect(make_service(transport))

    sent = transport.sent_json()
    assert sent["stream"] is True
    assert sent["model"] == DEFAULT_MODEL
    assert sent["max_tokens"] == ANSWER_MAX_TOKENS
    assert sent["output_config"] == {"effort": "low"}
    assert sent["cache_control"] == {"type": "ephemeral"}
    assert sent["system"] == [
        {"type": "text", "text": "QA PROMPT", "cache_control": {"type": "ephemeral"}}
    ]
    assert sent["messages"] == QUESTION_MESSAGES
    assert FORBIDDEN_REQUEST_KEYS.isdisjoint(sent)
    assert "anthropic-beta" not in transport.requests[0].headers


@pytest.mark.anyio
async def test_stream_answer_refusal_yields_final_with_refusal_stop_reason(
    verifier: RecordingVerifier,
) -> None:
    events = answer_stream([("Partial", [])], stop_reason="refusal")
    service = make_service(FakeClaudeTransport([sse_response(events)]))

    received = await collect(service)

    final = received[-1]
    assert isinstance(final, ClaudeFinalEvent)
    assert final.stop_reason == "refusal"


@pytest.mark.anyio
async def test_stream_answer_thinking_block_does_not_advance_segment(
    verifier: RecordingVerifier,
) -> None:
    events = [message_start_event(), *text_block_events(0, "A")]
    events += [*thinking_block_events(1), *text_block_events(2, "B")]
    events += answer_stream([])[-2:]
    service = make_service(FakeClaudeTransport([sse_response(events)]))

    received = await collect(service)

    texts = [event for event in received if isinstance(event, ClaudeTextEvent)]
    assert texts == [ClaudeTextEvent(seg=0, text="A"), ClaudeTextEvent(seg=1, text="B")]


@pytest.mark.anyio
async def test_stream_answer_without_key_raises_disabled_error() -> None:
    service = ClaudeService(None, DEFAULT_MODEL)

    with pytest.raises(ClaudeError) as caught:
        await collect(service)

    assert (caught.value.code, caught.value.retryable) == ("disabled", False)


@pytest.mark.anyio
async def test_stream_answer_success_clears_last_error(
    verifier: RecordingVerifier,
) -> None:
    transport = FakeClaudeTransport(
        [error_response(500, "api_error"), sse_response(answer_stream([("ok", [])]))]
    )
    service = make_service(transport)

    with pytest.raises(ClaudeError):
        await collect(service)
    await collect(service)

    assert service.status().last_error is None


# --- logging and secrets -----------------------------------------------------


def test_service_logs_call_metadata_at_info_without_bodies(
    verifier: RecordingVerifier, caplog: pytest.LogCaptureFixture
) -> None:
    transport = FakeClaudeTransport([message_response(link_reply([candidate(1)]))])
    caplog.set_level(logging.INFO, logger=claude_client.__name__)

    make_service(transport).suggest_links(link_request())

    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == claude_client.__name__
    ]
    assert any(TEST_REQUEST_ID in text and "end_turn" in text for text in messages)
    assert any("input_tokens=120" in text for text in messages)
    assert not any("Raman 2D linewidth" in text for text in messages)


def test_log_filter_masks_api_key_pattern() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(ApiKeyMaskingFilter())
    logger = logging.getLogger("lsb.test.mask")
    logger.addHandler(handler)
    logger.propagate = False
    try:
        logger.warning("key=%s and %s", SECRET_KEY, "sk-ant-api03-AbC_d-9")
        try:
            raise RuntimeError(f"rejected {SECRET_KEY}")
        except RuntimeError:
            logger.exception("failure")
    finally:
        logger.removeHandler(handler)

    output = stream.getvalue()
    assert "sk-ant-" in output
    assert "secret_Value" not in output and "AbC_d" not in output
    assert output.count("sk-ant-***") == 3
    assert mask_secrets(f"x {SECRET_KEY} y") == "x sk-ant-*** y"


@pytest.mark.anyio
async def test_api_key_never_appears_in_logs_repr_or_errors(
    verifier: RecordingVerifier, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    transport = FakeClaudeTransport(
        [
            message_response(link_reply([candidate(1)])),
            error_response(401, "authentication_error", "invalid x-api-key"),
            error_response(529, "overloaded_error"),
        ]
    )
    service = make_service(transport, api_key=SECRET_KEY)

    ok = service.suggest_links(link_request())
    failed = service.suggest_links(link_request())
    with pytest.raises(ClaudeError) as caught:
        await collect(service)

    error = caught.value
    exposed = [
        caplog.text,
        repr(service),
        str(service),
        repr(service.status()),
        service.status().model_dump_json(),
        ok.model_dump_json(),
        failed.model_dump_json(),
        str(error),
        repr(error),
        "".join(traceback.format_exception(error)),
    ]
    assert all(SECRET_KEY not in text for text in exposed)
    assert all("secret_Value" not in text for text in exposed)
