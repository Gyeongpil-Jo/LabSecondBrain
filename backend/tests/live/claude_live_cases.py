"""Fixed inputs and checks of the live Claude smoke tests (docs 04 chapter 4).

``test_claude_live.py`` sends these requests to the real API through the app's
own ``ClaudeService``; ``backend/tests/test_claude_live_helpers.py`` runs the
same functions offline against the fake transport. Each ``check_*`` function
returns a list of problems, empty when the reply is what the design expects.

The service is built the way the app builds it: the key comes from
``take_api_key_from_environ()`` and the model from ``resolve_model()``. Both
read a copy of the environment, so the caller's mapping is never changed and
the key lives only inside the SDK client.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

import httpx2

from backend.core.claude_client import (
    API_KEY_ENV,
    LINK_PAYLOAD_BLOCK,
    MODEL_ENV,
    CandidateNote,
    ClaudeCitationEvent,
    ClaudeError,
    ClaudeErrorCode,
    ClaudeFinalEvent,
    ClaudeService,
    ClaudeStreamEvent,
    ClaudeTextEvent,
    LinkSuggestionRequest,
    LinkSuggestionResult,
    SlideInput,
    VerifiedCandidate,
    resolve_model,
    take_api_key_from_environ,
)
from backend.core.claude_prompts import (
    Excerpt,
    excerpt_source,
    note_title,
    question_content,
    slide_source,
    slide_title,
)
from backend.core.link_verification import find_evidence_span

LIVE_CONTENT_MAX_CHARS: Final = 1_500
"""Upper bound of one live request's user-turn JSON, so it stays a few hundred
tokens together with the constant system prompt."""

INVALID_LIVE_KEY: Final = "sk-ant-lsb-live-invalid-key"
UNKNOWN_LIVE_MODEL: Final = "claude-lsb-live-no-such-model"

# --- Track B: one slide, two candidate notes ---------------------------------

LIVE_DECK_TITLE: Final = "LabMeeting-261006"
LIVE_SLIDE: Final = SlideInput(
    slide_number=2,
    text=(
        "TBG 시료 S-261006-01의 라만 측정\n"
        "비틀림 각도가 1.3° 아래로 내려가면 G 피크 선폭이 26에서 40 cm⁻¹ 이상으로 "
        "넓어진다."
    ),
)
LIVE_CANDIDATES: Final = (
    CandidateNote(
        name="Twist-angle Raman linewidth",
        path="50_Concepts/Twist-angle Raman linewidth.md",
        type="concept",
        title="Twist-angle Raman linewidth",
        summary="비틀림 이중층 그래핀에서 비틀림 각도에 따라 라만 G 피크 선폭이 "
        "달라지는 현상.",
    ),
    CandidateNote(
        name="@cao2018unconventional",
        path="40_Literature/@cao2018unconventional.md",
        type="literature",
        title="Unconventional superconductivity in magic-angle graphene "
        "superlattices",
        summary="매직 각도 이중층 그래핀의 초전도 상을 수송 측정으로 보고한 논문.",
    ),
)

# --- Q&A: two excerpts and one short question --------------------------------

LIVE_SAMPLE_PATH: Final = "10_Samples/S-261006-01.md"
LIVE_IMPORT_PATH: Final = (
    "30_Analysis/PPT_Imports/TBG/S-261006-01/LabMeeting-261006.import.md"
)
LIVE_GENERATOR: Final = "worker:ppt_watcher"
LIVE_EXCERPTS: Final = (
    Excerpt(
        source=excerpt_source(LIVE_SAMPLE_PATH),
        title=note_title("S-261006-01", "sample", None),
        blocks=[
            "시료 S-261006-01은 비틀림 각도 1.1°의 이중층 그래핀이다.",
            "라만 G 피크 선폭은 42 cm⁻¹로 측정되었다.",
        ],
    ),
    Excerpt(
        source=slide_source(LIVE_IMPORT_PATH, LIVE_SLIDE.slide_number),
        title=slide_title(LIVE_DECK_TITLE, LIVE_SLIDE.slide_number, LIVE_GENERATOR),
        blocks=[LIVE_SLIDE.text.splitlines()[-1]],
    ),
)
LIVE_QUESTION: Final = (
    "S-261006-01 시료의 라만 G 피크 선폭은 얼마이고 비틀림 각도와 어떤 관계가 "
    "있나요? 두 문장 이내로 답하세요."
)


# --- the service -------------------------------------------------------------


def service_from_environ(
    environ: Mapping[str, str],
    *,
    http_client: httpx2.Client | None = None,
    async_http_client: httpx2.AsyncClient | None = None,
) -> ClaudeService:
    """``ClaudeService`` as the app builds it, from a copy of ``environ``."""
    return ClaudeService(
        take_api_key_from_environ(dict(environ)),
        resolve_model(environ.get(MODEL_ENV)),
        http_client=http_client,
        async_http_client=async_http_client,
    )


def with_invalid_key(environ: Mapping[str, str]) -> dict[str, str]:
    """A copy of ``environ`` whose API key the API will reject."""
    return {**environ, API_KEY_ENV: INVALID_LIVE_KEY}


def with_unknown_model(environ: Mapping[str, str]) -> dict[str, str]:
    """A copy of ``environ`` naming a model the API does not have."""
    return {**environ, MODEL_ENV: UNKNOWN_LIVE_MODEL}


# --- Track B -----------------------------------------------------------------


def live_link_request() -> LinkSuggestionRequest:
    return LinkSuggestionRequest(
        deck_title=LIVE_DECK_TITLE,
        slides=[LIVE_SLIDE],
        candidates=list(LIVE_CANDIDATES),
    )


def _link_status_problem(result: LinkSuggestionResult) -> str:
    where = f"(detail={result.detail}, request_id={result.request_id})"
    if result.status == "error" and result.detail == ClaudeErrorCode.BAD_REQUEST:
        return (
            f"Track B request rejected with bad_request {where}: set "
            f"LINK_PAYLOAD_BLOCK (now {LINK_PAYLOAD_BLOCK!r}) to 'text' "
            "(docs 04 2.2)"
        )
    return f"Track B status {result.status} {where}"


def _accepted_problems(
    candidate: VerifiedCandidate, request: LinkSuggestionRequest
) -> list[str]:
    slide_texts = {slide.slide_number: slide.text for slide in request.slides}
    note_paths = {note.path for note in request.candidates}
    slide_text = slide_texts.get(candidate.slide_number, "")
    problems: list[str] = []
    if find_evidence_span(slide_text, candidate.evidence_sentence) is None:
        problems.append(
            f"accepted evidence is not on slide {candidate.slide_number}: "
            f"{candidate.evidence_sentence!r}"
        )
    if candidate.target_path not in note_paths:
        problems.append(
            f"accepted target is not a candidate note: {candidate.target_path!r}"
        )
    return problems


def link_case_problems(
    result: LinkSuggestionResult, request: LinkSuggestionRequest
) -> list[str]:
    """The reply must be ``ok`` and every proposed link must pass verification."""
    if result.status != "ok":
        return [_link_status_problem(result)]
    problems = [
        f"candidate rejected by link verification: slide {rejected.slide_number} "
        f"{rejected.target_note} {rejected.code}"
        for rejected in result.rejected
    ]
    if not result.accepted:
        problems.append("no candidate passed link verification")
    for candidate in result.accepted:
        problems.extend(_accepted_problems(candidate, request))
    return problems


def check_link_case(service: ClaudeService) -> list[str]:
    """One Track B request for the fixed slide and candidate notes."""
    request = live_link_request()
    return link_case_problems(service.suggest_links(request), request)


# --- Q&A -----------------------------------------------------------------------


def live_answer_messages() -> list[dict[str, Any]]:
    return [{"role": "user", "content": question_content(LIVE_EXCERPTS, LIVE_QUESTION)}]


async def collect_answer(
    service: ClaudeService, messages: list[dict[str, Any]]
) -> list[ClaudeStreamEvent]:
    return [event async for event in service.stream_answer(messages)]


def _final_problems(events: Sequence[ClaudeStreamEvent]) -> list[str]:
    finals = [event for event in events if isinstance(event, ClaudeFinalEvent)]
    if len(finals) != 1 or events[-1] is not finals[0]:
        return ["the stream did not end with exactly one final event"]
    if finals[0].stop_reason != "end_turn":
        return [f"the answer ended with stop_reason={finals[0].stop_reason}"]
    return []


def _citation_problem(
    citation: ClaudeCitationEvent, excerpts: Sequence[Excerpt]
) -> str | None:
    index = citation.search_result_index
    if not 0 <= index < len(excerpts):
        return (
            f"citation search_result_index {index} is outside the "
            f"{len(excerpts)} sent excerpts"
        )
    excerpt = excerpts[index]
    if citation.source != excerpt.source:
        return f"citation source {citation.source!r} is not the excerpt sent"
    start, end = citation.start_block_index, citation.end_block_index
    if not 0 <= start < end <= len(excerpt.blocks):
        return f"citation blocks [{start}, {end}) are outside the excerpt"
    return None


def answer_case_problems(
    events: Sequence[ClaudeStreamEvent], excerpts: Sequence[Excerpt]
) -> list[str]:
    """One final ``end_turn``, some text, and citations of the sent excerpts only."""
    problems = _final_problems(events)
    text = "".join(event.text for event in events if isinstance(event, ClaudeTextEvent))
    if not text.strip():
        problems.append("the answer has no text")
    citations = [event for event in events if isinstance(event, ClaudeCitationEvent)]
    if not citations:
        problems.append("the answer carries no citation")
    for citation in citations:
        problem = _citation_problem(citation, excerpts)
        if problem is not None:
            problems.append(problem)
    return problems


async def check_answer_case(service: ClaudeService) -> list[str]:
    """One short streamed answer over the two fixed excerpts."""
    try:
        events = await collect_answer(service, live_answer_messages())
    except ClaudeError as error:
        return [f"Q&A stream failed: code={error.code} request_id={error.request_id}"]
    return answer_case_problems(events, LIVE_EXCERPTS)


# --- error mapping (docs 04 1.4) -------------------------------------------------


def check_invalid_key_case(service: ClaudeService) -> list[str]:
    """A rejected key is Track B status ``error`` with code ``invalid_api_key``."""
    result = service.suggest_links(live_link_request())
    expected = ClaudeErrorCode.INVALID_API_KEY
    problems: list[str] = []
    if result.status != "error" or result.detail != expected:
        problems.append(
            f"expected error {expected}, got {result.status} (detail={result.detail})"
        )
    last_error = service.status().last_error
    if last_error != expected:
        problems.append(f"expected last_error {expected}, got {last_error}")
    return problems


async def check_unknown_model_case(service: ClaudeService) -> list[str]:
    """An unknown model fails the Q&A stream with ``unknown_model``, not retryable."""
    expected = ClaudeErrorCode.UNKNOWN_MODEL
    try:
        await collect_answer(service, live_answer_messages())
    except ClaudeError as error:
        if error.code == expected and not error.retryable:
            return []
        return [
            f"expected {expected}, got code={error.code} retryable={error.retryable}"
        ]
    return [f"expected {expected}, but the stream succeeded"]
