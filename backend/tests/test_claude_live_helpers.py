"""The live Claude checks, run offline against the fake transport (docs 04 4).

``backend/tests/live/test_claude_live.py`` sends its requests to the real API
only by hand. The request building and the checks it uses live in
``backend/tests/live/claude_live_cases.py``; these tests run every one of them
through the same ``ClaudeService`` code path with canned replies, so a live run
never executes code that has not run before.
"""

from __future__ import annotations

import importlib
import json
from typing import Any

import httpx2
import pytest

from backend.core.claude_client import (
    API_KEY_ENV,
    AUTH_TOKEN_ENV,
    DEFAULT_MODEL,
    LINK_PAYLOAD_BLOCK,
    MODEL_ENV,
    ClaudeFinalEvent,
    ClaudeService,
    ClaudeTextEvent,
    ClaudeUsage,
    LinkSuggestionResult,
    VerifiedCandidate,
    build_answer_request,
    build_link_request,
)
from backend.tests.claude_fakes import (
    TEST_API_KEY,
    TEST_REQUEST_ID,
    FakeClaudeTransport,
    answer_stream,
    error_response,
    link_reply,
    message_response,
    message_start_event,
    search_result_citation,
    sse_response,
    stream_error_event,
    text_block_events,
)
from backend.tests.live.claude_live_cases import (
    INVALID_LIVE_KEY,
    LIVE_CANDIDATES,
    LIVE_CONTENT_MAX_CHARS,
    LIVE_EXCERPTS,
    LIVE_QUESTION,
    LIVE_SLIDE,
    UNKNOWN_LIVE_MODEL,
    answer_case_problems,
    check_answer_case,
    check_invalid_key_case,
    check_link_case,
    check_unknown_model_case,
    link_case_problems,
    live_answer_messages,
    live_link_request,
    service_from_environ,
    with_invalid_key,
    with_unknown_model,
)

LIVE_TEST_MODULE = "backend.tests.live.test_claude_live"
SUPPORTED_EVIDENCE = LIVE_SLIDE.text.splitlines()[-1]
PARAPHRASED_EVIDENCE = "각도가 작아지면 선폭이 커진다는 결과"
LIVE_ENVIRON = {API_KEY_ENV: TEST_API_KEY}
BEARER_PREFIX = "Bearer "


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def fake_service(
    transport: FakeClaudeTransport, environ: dict[str, str] | None = None
) -> ClaudeService:
    """The live tests' service, built from ``environ`` with the fake transport."""
    return service_from_environ(
        LIVE_ENVIRON if environ is None else environ,
        http_client=transport.sync_client(),
        async_http_client=transport.async_client(),
    )


def link_candidate(evidence: str, target: str = "n1") -> dict[str, Any]:
    return {
        "slide_number": LIVE_SLIDE.slide_number,
        "evidence_sentence": evidence,
        "target_note": target,
        "reason": "슬라이드가 비틀림 각도에 따른 선폭 변화를 보고한다.",
        "confidence": 0.8,
    }


def first_excerpt_citation(**overrides: str | int) -> dict[str, Any]:
    excerpt = LIVE_EXCERPTS[0]
    citation = search_result_citation(
        excerpt.source,
        excerpt.title,
        excerpt.blocks[1],
        search_result_index=0,
        start_block_index=1,
        end_block_index=2,
    )
    return {**citation, **overrides}


def answer_reply(
    citations: list[dict[str, Any]], stop_reason: str = "end_turn"
) -> FakeClaudeTransport:
    events = answer_stream([("선폭은 42 cm⁻¹입니다.", citations)], stop_reason)
    return FakeClaudeTransport([sse_response(events)])


def sent_key(request: httpx2.Request) -> str:
    """The key a request carried, whichever of the two auth headers holds it."""
    api_key = request.headers.get("x-api-key")
    if api_key is not None:
        return api_key
    return request.headers["authorization"].removeprefix(BEARER_PREFIX)


def user_content_chars(request: dict[str, Any]) -> int:
    return len(json.dumps(request["messages"], ensure_ascii=False))


# --- the live module and the fixed inputs ------------------------------------


def test_live_module_imports_with_every_test_marked_live() -> None:
    module = importlib.import_module(LIVE_TEST_MODULE)

    assert module.pytestmark.name == "live"
    assert [name for name in vars(module) if name.startswith("test_")]


def test_live_requests_stay_under_the_content_limit() -> None:
    link_request = build_link_request(DEFAULT_MODEL, live_link_request())
    answer_request = build_answer_request(DEFAULT_MODEL, live_answer_messages())

    assert user_content_chars(link_request) <= LIVE_CONTENT_MAX_CHARS
    assert user_content_chars(answer_request) <= LIVE_CONTENT_MAX_CHARS


def test_live_link_request_has_one_slide_and_two_candidate_notes() -> None:
    request = live_link_request()

    assert request.slides == [LIVE_SLIDE]
    assert request.candidates == list(LIVE_CANDIDATES)
    assert len(request.candidates) == 2


def test_live_answer_messages_send_both_excerpts_then_the_question() -> None:
    (turn,) = live_answer_messages()

    blocks = turn["content"]
    assert turn["role"] == "user"
    assert [block["source"] for block in blocks[:2]] == [
        excerpt.source for excerpt in LIVE_EXCERPTS
    ]
    assert all(block["citations"] == {"enabled": True} for block in blocks[:2])
    assert blocks[2] == {"type": "text", "text": LIVE_QUESTION}


# --- the service built from the environment ----------------------------------


def test_service_from_environ_reads_key_and_model_without_changing_environ() -> None:
    environ = {API_KEY_ENV: f"  {TEST_API_KEY}\n", MODEL_ENV: " claude-live-x "}
    before = dict(environ)

    service = service_from_environ(environ)

    assert service.enabled is True
    assert service.model == "claude-live-x"
    assert environ == before


def test_service_from_environ_with_only_auth_token_is_disabled() -> None:
    service = service_from_environ({AUTH_TOKEN_ENV: "token", MODEL_ENV: ""})

    assert service.enabled is False
    assert service.model == DEFAULT_MODEL


def test_environ_overrides_replace_only_their_variable() -> None:
    environ = {API_KEY_ENV: TEST_API_KEY, MODEL_ENV: DEFAULT_MODEL, "TZ": "UTC"}

    assert with_invalid_key(environ) == {**environ, API_KEY_ENV: INVALID_LIVE_KEY}
    assert with_unknown_model(environ) == {**environ, MODEL_ENV: UNKNOWN_LIVE_MODEL}
    assert environ[API_KEY_ENV] == TEST_API_KEY


# --- Track B -----------------------------------------------------------------


def test_link_case_with_verbatim_evidence_has_no_problems() -> None:
    reply = message_response(link_reply([link_candidate(SUPPORTED_EVIDENCE)]))
    transport = FakeClaudeTransport([reply])

    problems = check_link_case(fake_service(transport))

    assert problems == []
    sent = transport.sent_json()
    assert sent["messages"][0]["content"][0]["type"] == LINK_PAYLOAD_BLOCK
    assert sent_key(transport.requests[0]) == TEST_API_KEY


def test_link_case_with_paraphrased_evidence_reports_rejection() -> None:
    reply = message_response(link_reply([link_candidate(PARAPHRASED_EVIDENCE)]))

    problems = check_link_case(fake_service(FakeClaudeTransport([reply])))

    assert any("evidence_not_found" in problem for problem in problems)
    assert any("no candidate passed" in problem for problem in problems)


def test_link_case_with_empty_reply_reports_no_accepted_candidate() -> None:
    reply = message_response(link_reply([]))

    problems = check_link_case(fake_service(FakeClaudeTransport([reply])))

    assert problems == ["no candidate passed link verification"]


def test_link_case_with_bad_request_points_at_payload_block_switch() -> None:
    reply = error_response(400, "invalid_request_error")

    problems = check_link_case(fake_service(FakeClaudeTransport([reply])))

    assert len(problems) == 1
    assert "bad_request" in problems[0]
    assert "LINK_PAYLOAD_BLOCK" in problems[0]


def test_link_case_with_other_failure_reports_status_and_detail() -> None:
    reply = message_response("not json")

    problems = check_link_case(fake_service(FakeClaudeTransport([reply])))

    assert problems == [
        "Track B status invalid "
        f"(detail=JSONDecodeError, request_id={TEST_REQUEST_ID})"
    ]


def test_link_case_problems_flag_evidence_off_slide_and_unknown_path() -> None:
    stray = VerifiedCandidate(
        slide_number=LIVE_SLIDE.slide_number + 1,
        evidence_sentence=PARAPHRASED_EVIDENCE,
        target_note="Elsewhere",
        target_path="50_Concepts/Elsewhere.md",
        reason="r",
        confidence=0.5,
    )
    result = LinkSuggestionResult(status="ok", accepted=[stray])

    problems = link_case_problems(result, live_link_request())

    assert len(problems) == 2
    assert "not on slide" in problems[0]
    assert "not a candidate note" in problems[1]


# --- Q&A -----------------------------------------------------------------------


@pytest.mark.anyio
async def test_answer_case_citing_a_sent_excerpt_has_no_problems() -> None:
    transport = answer_reply([first_excerpt_citation()])

    problems = await check_answer_case(fake_service(transport))

    assert problems == []
    sent_blocks = transport.sent_json()["messages"][0]["content"]
    assert [block["type"] for block in sent_blocks] == [
        "search_result",
        "search_result",
        "text",
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"source": "vault://elsewhere.md"}, "not the excerpt sent"),
        ({"search_result_index": 2}, "outside the 2 sent excerpts"),
        ({"start_block_index": 1, "end_block_index": 3}, "outside the excerpt"),
        ({"start_block_index": 1, "end_block_index": 1}, "outside the excerpt"),
    ],
    ids=["unknown-source", "index-out-of-range", "end-too-far", "empty-range"],
)
async def test_answer_case_with_stray_citation_reports_problem(
    overrides: dict[str, Any], expected: str
) -> None:
    transport = answer_reply([first_excerpt_citation(**overrides)])

    problems = await check_answer_case(fake_service(transport))

    assert len(problems) == 1
    assert expected in problems[0]


@pytest.mark.anyio
async def test_answer_case_without_citation_reports_problem() -> None:
    problems = await check_answer_case(fake_service(answer_reply([])))

    assert problems == ["the answer carries no citation"]


@pytest.mark.anyio
async def test_answer_case_with_refusal_reports_stop_reason() -> None:
    transport = answer_reply([first_excerpt_citation()], stop_reason="refusal")

    problems = await check_answer_case(fake_service(transport))

    assert problems == ["the answer ended with stop_reason=refusal"]


@pytest.mark.anyio
async def test_answer_case_with_midstream_error_reports_code() -> None:
    events = [message_start_event(), *text_block_events(0, "부분", close=False)]
    events.append(stream_error_event("overloaded_error"))
    transport = FakeClaudeTransport([sse_response(events)])

    problems = await check_answer_case(fake_service(transport))

    assert problems == [
        f"Q&A stream failed: code=overloaded request_id={TEST_REQUEST_ID}"
    ]


def test_answer_case_problems_without_final_event_report_it() -> None:
    events = [ClaudeTextEvent(seg=0, text="답")]

    problems = answer_case_problems(events, LIVE_EXCERPTS)

    assert "the stream did not end with exactly one final event" in problems


def test_answer_case_problems_with_blank_text_report_it() -> None:
    usage = ClaudeUsage(
        input_tokens=1,
        output_tokens=1,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
    )
    final = ClaudeFinalEvent(
        stop_reason="end_turn", usage=usage, content=[], request_id=None
    )

    problems = answer_case_problems([final], LIVE_EXCERPTS)

    assert problems == ["the answer has no text", "the answer carries no citation"]


# --- error mapping -------------------------------------------------------------


def test_invalid_key_case_with_authentication_error_has_no_problems() -> None:
    transport = FakeClaudeTransport(
        [error_response(401, "authentication_error", "invalid x-api-key")]
    )
    service = fake_service(transport, with_invalid_key(LIVE_ENVIRON))

    problems = check_invalid_key_case(service)

    assert problems == []
    assert sent_key(transport.requests[0]) == INVALID_LIVE_KEY


def test_invalid_key_case_when_call_succeeds_reports_problem() -> None:
    reply = message_response(link_reply([]))
    service = fake_service(FakeClaudeTransport([reply]), with_invalid_key({}))

    problems = check_invalid_key_case(service)

    assert problems == [
        "expected error invalid_api_key, got ok (detail=None)",
        "expected last_error invalid_api_key, got None",
    ]


@pytest.mark.anyio
async def test_unknown_model_case_with_not_found_has_no_problems() -> None:
    transport = FakeClaudeTransport([error_response(404, "not_found_error")])
    service = fake_service(transport, with_unknown_model(LIVE_ENVIRON))

    problems = await check_unknown_model_case(service)

    assert problems == []
    assert transport.sent_json()["model"] == UNKNOWN_LIVE_MODEL


@pytest.mark.anyio
async def test_unknown_model_case_with_other_error_reports_code() -> None:
    transport = FakeClaudeTransport([error_response(401, "authentication_error")])

    problems = await check_unknown_model_case(fake_service(transport))

    assert problems == [
        "expected unknown_model, got code=invalid_api_key retryable=False"
    ]


@pytest.mark.anyio
async def test_unknown_model_case_when_stream_succeeds_reports_problem() -> None:
    transport = answer_reply([first_excerpt_citation()])

    problems = await check_unknown_model_case(fake_service(transport))

    assert problems == ["expected unknown_model, but the stream succeeded"]
