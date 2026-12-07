"""The one place that talks to the Claude API (docs 04 chapter 1, D-19).

``ClaudeService`` owns the SDK clients, assembles the Track B and Q&A requests
and maps SDK failures to the error codes of docs 04 1.4. This is the only
module that imports ``anthropic``. It never writes to the vault.

Secrets (docs 04 chapter 6): the key is passed explicitly to the SDK and kept
nowhere else on this object; without a key no SDK client is built, so the SDK
never searches the environment or a login profile for other credentials.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator, MutableMapping, Sequence
from enum import StrEnum
from functools import cache
from typing import Any, Literal

import anthropic
import httpx2
from anthropic.lib.streaming import MessageStreamEvent
from anthropic.types import (
    CitationsDelta,
    CitationsSearchResultLocation,
    RawContentBlockDeltaEvent,
    RawContentBlockStartEvent,
    TextDelta,
)
from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-sonnet-5-5"
API_BASE_URL = "https://api.anthropic.com"
API_KEY_ENV = "ANTHROPIC_API_KEY"
AUTH_TOKEN_ENV = "ANTHROPIC_AUTH_TOKEN"
MODEL_ENV = "CLAUDE_MODEL"
SDK_DEFAULT_MAX_RETRIES = 2

LINK_MAX_TOKENS = 16_000  # non-streaming calls are capped by the SDK at 21,333
ANSWER_MAX_TOKENS = 64_000
LINK_EFFORT = "low"
ANSWER_EFFORT = "low"
LINK_TIMEOUT_S = 120.0  # per attempt; Q&A keeps the SDK default

MAX_SLIDES_PER_BATCH = 8
MAX_CANDIDATE_NOTES = 12
SLIDE_TEXT_SEND_LIMIT = 6_000
NOTE_ALIASES = tuple(f"N{number}" for number in range(1, MAX_CANDIDATE_NOTES + 1))

# The live smoke test of 2026-12-08 showed that a document block can be combined
# with output_config.format (docs 04 2.2, 4). Switch to "text" if that changes.
LINK_PAYLOAD_BLOCK: Literal["document", "text"] = "document"
LINK_DOCUMENT_TITLE = "Slide text and candidate notes (untrusted data, JSON)"
LINK_INSTRUCTION = "Propose link candidates for the slides in the document above."

EPHEMERAL_CACHE = {"type": "ephemeral"}
TRUNCATED_STOP_REASONS = frozenset({"max_tokens", "model_context_window_exceeded"})
SPEND_LIMIT_ERROR_CODE = "enforced_spend_limit_reached"

API_KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_-]+")
API_KEY_MASK = "sk-ant-***"


# --- error codes -------------------------------------------------------------


class ClaudeErrorCode(StrEnum):
    """Failure codes of docs 04 1.4; the browser owns the user-facing wording."""

    INVALID_API_KEY = "invalid_api_key"
    BILLING = "billing"
    PERMISSION_DENIED = "permission_denied"
    UNKNOWN_MODEL = "unknown_model"
    BAD_REQUEST = "bad_request"
    REQUEST_TOO_LARGE = "request_too_large"
    SPEND_LIMIT = "spend_limit"
    RATE_LIMITED = "rate_limited"
    OVERLOADED = "overloaded"
    TIMEOUT = "timeout"
    UPSTREAM_ERROR = "upstream_error"
    NETWORK = "network"
    REFUSED = "refused"
    CONVERSATION_TOO_LONG = "conversation_too_long"
    CONVERSATION_STALE = "conversation_stale"
    CONVERSATION_BUSY = "conversation_busy"
    DISABLED = "disabled"
    INTERNAL = "internal"

    @property
    def retryable(self) -> bool:
        return self in _RETRYABLE_CODES


_RETRYABLE_CODES = frozenset(
    {
        ClaudeErrorCode.RATE_LIMITED,
        ClaudeErrorCode.OVERLOADED,
        ClaudeErrorCode.TIMEOUT,
        ClaudeErrorCode.UPSTREAM_ERROR,
        ClaudeErrorCode.NETWORK,
    }
)

# Most specific SDK class first: OverloadedError and GatewayTimeoutError are
# InternalServerError, APITimeoutError is an APIConnectionError, and
# EnforcedSpendLimitReachedError is a RateLimitError.
_ERROR_CLASSES: tuple[tuple[type[Exception], ClaudeErrorCode], ...] = (
    (anthropic.APITimeoutError, ClaudeErrorCode.TIMEOUT),
    (anthropic.APIConnectionError, ClaudeErrorCode.NETWORK),
    (anthropic.EnforcedSpendLimitReachedError, ClaudeErrorCode.SPEND_LIMIT),
    (anthropic.AuthenticationError, ClaudeErrorCode.INVALID_API_KEY),
    (anthropic.PaymentRequiredError, ClaudeErrorCode.BILLING),
    (anthropic.PermissionDeniedError, ClaudeErrorCode.PERMISSION_DENIED),
    (anthropic.NotFoundError, ClaudeErrorCode.UNKNOWN_MODEL),
    (anthropic.ContentTooLargeError, ClaudeErrorCode.REQUEST_TOO_LARGE),
    (anthropic.BadRequestError, ClaudeErrorCode.BAD_REQUEST),
    (anthropic.RateLimitError, ClaudeErrorCode.RATE_LIMITED),
    (anthropic.OverloadedError, ClaudeErrorCode.OVERLOADED),
    (anthropic.GatewayTimeoutError, ClaudeErrorCode.TIMEOUT),
    (anthropic.InternalServerError, ClaudeErrorCode.UPSTREAM_ERROR),
)

# Errors inside a stream arrive as APIStatusError with status 200; only the
# body's error type tells them apart.
_ERROR_TYPES: dict[str, ClaudeErrorCode] = {
    "authentication_error": ClaudeErrorCode.INVALID_API_KEY,
    "billing_error": ClaudeErrorCode.BILLING,
    "permission_error": ClaudeErrorCode.PERMISSION_DENIED,
    "not_found_error": ClaudeErrorCode.UNKNOWN_MODEL,
    "invalid_request_error": ClaudeErrorCode.BAD_REQUEST,
    "request_too_large": ClaudeErrorCode.REQUEST_TOO_LARGE,
    "rate_limit_error": ClaudeErrorCode.RATE_LIMITED,
    "overloaded_error": ClaudeErrorCode.OVERLOADED,
    "timeout_error": ClaudeErrorCode.TIMEOUT,
    "api_error": ClaudeErrorCode.UPSTREAM_ERROR,
}


class ClaudeError(Exception):
    """A Claude call failed. The message is the code only, never SDK text."""

    def __init__(
        self, code: ClaudeErrorCode | str, *, retryable: bool, request_id: str | None
    ) -> None:
        super().__init__(str(code))
        self.code = str(code)
        self.retryable = retryable
        self.request_id = request_id

    def __repr__(self) -> str:
        return (
            f"ClaudeError(code={self.code!r}, retryable={self.retryable!r}, "
            f"request_id={self.request_id!r})"
        )


def _code_for_status_error(error: anthropic.APIStatusError) -> ClaudeErrorCode:
    if error.error_code == SPEND_LIMIT_ERROR_CODE:
        return ClaudeErrorCode.SPEND_LIMIT
    return _ERROR_TYPES.get(error.type or "", ClaudeErrorCode.INTERNAL)


def _code_for_exception(error: BaseException) -> ClaudeErrorCode:
    for error_class, code in _ERROR_CLASSES:
        if isinstance(error, error_class):
            return code
    if isinstance(error, anthropic.APIStatusError):
        return _code_for_status_error(error)
    return ClaudeErrorCode.INTERNAL


def to_claude_error(error: BaseException) -> ClaudeError:
    """Map an exception raised by an SDK call to the docs 04 1.4 code."""
    code = _code_for_exception(error)
    request_id = getattr(error, "request_id", None)
    return ClaudeError(
        code,
        retryable=code.retryable,
        request_id=request_id if isinstance(request_id, str) else None,
    )


# --- secrets -----------------------------------------------------------------


def mask_secrets(text: str) -> str:
    """Replace anything shaped like an Anthropic key with ``sk-ant-***``."""
    return API_KEY_PATTERN.sub(API_KEY_MASK, text)


class ApiKeyMaskingFilter(logging.Filter):
    """Masks key-shaped strings in a record's message and traceback text.

    Attach it to handlers: a filter on a handler sees every record it emits,
    including records propagated from child loggers.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_secrets(record.getMessage())
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = mask_secrets(record.exc_text)
        if record.stack_info:
            record.stack_info = mask_secrets(record.stack_info)
        return True


def normalize_api_key(api_key: str | None) -> str | None:
    """Strip whitespace and newlines; an empty result means "no key"."""
    stripped = (api_key or "").strip()
    return stripped or None


def take_api_key_from_environ(environ: MutableMapping[str, str]) -> str | None:
    """Read the key once and remove both credential variables (docs 04 6).

    Child processes are started from an allow-listed environment anyway; this
    keeps the key out of ``os.environ`` for everything else in the process.
    """
    api_key = environ.pop(API_KEY_ENV, None)
    environ.pop(AUTH_TOKEN_ENV, None)
    return normalize_api_key(api_key)


def resolve_model(model: str | None) -> str:
    """``CLAUDE_MODEL`` with surrounding whitespace removed; blank means default."""
    stripped = (model or "").strip()
    return stripped or DEFAULT_MODEL


# --- status and Track B types ------------------------------------------------


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class ClaudeStatus(_Frozen):
    enabled: bool
    model: str
    reason: Literal["ok", "no_api_key"]
    last_error: str | None


class SlideInput(_Frozen):
    slide_number: int = Field(ge=1)
    text: str


class CandidateNote(_Frozen):
    name: str
    path: str
    type: str
    title: str
    summary: str


class LinkSuggestionRequest(_Frozen):
    deck_title: str
    slides: list[SlideInput] = Field(min_length=1, max_length=MAX_SLIDES_PER_BATCH)
    candidates: list[CandidateNote] = Field(
        min_length=1, max_length=MAX_CANDIDATE_NOTES
    )


NoteAlias = Literal[
    "N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8", "N9", "N10", "N11", "N12"
]


class LinkCandidate(BaseModel):
    """One model-proposed link. Every field is required and has no default."""

    slide_number: int = Field(description="Number of the slide the evidence is from.")
    evidence_sentence: str = Field(
        description="One sentence or bullet copied verbatim from that slide's text."
    )
    target_note: NoteAlias = Field(description="Id of one provided candidate note.")
    reason: str = Field(description="One short sentence in the slide's language.")
    confidence: float = Field(description="Confidence from 0.0 to 1.0.")


class LinkCandidates(BaseModel):
    candidates: list[LinkCandidate]


class VerifiedCandidate(_Frozen):
    slide_number: int
    evidence_sentence: str
    target_note: str
    target_path: str
    reason: str
    confidence: float


class RejectedCandidate(_Frozen):
    slide_number: int
    target_note: str
    code: str


LinkStatus = Literal["ok", "refused", "truncated", "invalid", "error", "disabled"]


class LinkSuggestionResult(_Frozen):
    status: LinkStatus
    accepted: list[VerifiedCandidate] = Field(default_factory=list)
    rejected: list[RejectedCandidate] = Field(default_factory=list)
    detail: str | None = None
    request_id: str | None = None


# --- stream events -----------------------------------------------------------


class ClaudeUsage(_Frozen):
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int


class ClaudeTextEvent(_Frozen):
    """Text to append to text segment ``seg`` (the answer's n-th text block)."""

    type: Literal["text"] = "text"
    seg: int
    text: str


class ClaudeCitationEvent(_Frozen):
    """A ``search_result_location`` citation attached to segment ``seg``."""

    type: Literal["citation"] = "citation"
    seg: int
    source: str
    title: str | None
    cited_text: str
    search_result_index: int
    start_block_index: int
    end_block_index: int


class ClaudeFinalEvent(_Frozen):
    """The stream ended without an error. ``content`` is replayed verbatim later."""

    type: Literal["final"] = "final"
    stop_reason: str | None
    usage: ClaudeUsage
    content: list[dict[str, Any]]
    request_id: str | None


ClaudeStreamEvent = ClaudeTextEvent | ClaudeCitationEvent | ClaudeFinalEvent


# --- collaborators owned by other modules ------------------------------------


def _link_system_prompt() -> str:
    # Imported on use: claude_prompts and link_verification import the types above.
    from backend.core.claude_prompts import LINK_SYSTEM_PROMPT

    return LINK_SYSTEM_PROMPT


def _qa_system_prompt() -> str:
    from backend.core.claude_prompts import QA_SYSTEM_PROMPT

    return QA_SYSTEM_PROMPT


def _verify_candidates(
    candidates: list[LinkCandidate],
    slides: list[SlideInput],
    notes: list[CandidateNote],
) -> tuple[list[VerifiedCandidate], list[RejectedCandidate]]:
    from backend.core.link_verification import verify_candidates

    return verify_candidates(candidates, slides, notes)


# --- request assembly --------------------------------------------------------


def _system_blocks(prompt: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": prompt, "cache_control": EPHEMERAL_CACHE}]


@cache
def link_output_schema() -> dict[str, Any]:
    """The JSON schema of ``LinkCandidates`` in the structured-output subset."""
    return anthropic.transform_schema(LinkCandidates)


def link_payload(request: LinkSuggestionRequest) -> dict[str, Any]:
    """Slides and aliased candidate notes; names and paths stay on the server."""
    return {
        "deck_title": request.deck_title,
        "slides": [
            {
                "slide_number": slide.slide_number,
                "text": slide.text[:SLIDE_TEXT_SEND_LIMIT],
            }
            for slide in request.slides
        ],
        "candidate_notes": [
            {
                "id": alias,
                "type": note.type,
                "title": note.title,
                "summary": note.summary,
            }
            for alias, note in zip(NOTE_ALIASES, request.candidates, strict=False)
        ],
    }


def _payload_block(data: str) -> dict[str, Any]:
    if LINK_PAYLOAD_BLOCK == "text":
        return {"type": "text", "text": data}
    return {
        "type": "document",
        "title": LINK_DOCUMENT_TITLE,
        "source": {"type": "text", "media_type": "text/plain", "data": data},
    }


def build_link_request(model: str, request: LinkSuggestionRequest) -> dict[str, Any]:
    """Keyword arguments for ``messages.create()`` (docs 04 1.3, 2.2)."""
    data = json.dumps(link_payload(request), ensure_ascii=False)
    return {
        "model": model,
        "max_tokens": LINK_MAX_TOKENS,
        "system": _system_blocks(_link_system_prompt()),
        "output_config": {
            "effort": LINK_EFFORT,
            "format": {"type": "json_schema", "schema": link_output_schema()},
        },
        "messages": [
            {
                "role": "user",
                "content": [
                    _payload_block(data),
                    {"type": "text", "text": LINK_INSTRUCTION},
                ],
            }
        ],
    }


def build_answer_request(model: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Keyword arguments for ``messages.stream()``; no output format (citations)."""
    return {
        "model": model,
        "max_tokens": ANSWER_MAX_TOKENS,
        "system": _system_blocks(_qa_system_prompt()),
        "output_config": {"effort": ANSWER_EFFORT},
        "cache_control": EPHEMERAL_CACHE,
        "messages": messages,
    }


# --- response reading --------------------------------------------------------


def _usage_of(usage: anthropic.types.Usage) -> ClaudeUsage:
    return ClaudeUsage(
        input_tokens=usage.input_tokens or 0,
        output_tokens=usage.output_tokens or 0,
        cache_read_input_tokens=usage.cache_read_input_tokens or 0,
        cache_creation_input_tokens=usage.cache_creation_input_tokens or 0,
    )


def _log_call(
    kind: str,
    model: str,
    stop_reason: str | None,
    usage: ClaudeUsage,
    request_id: str | None,
) -> None:
    log.info(
        "claude %s: request_id=%s model=%s stop_reason=%s input_tokens=%d "
        "output_tokens=%d cache_read_input_tokens=%d cache_creation_input_tokens=%d",
        kind,
        request_id,
        model,
        stop_reason,
        usage.input_tokens,
        usage.output_tokens,
        usage.cache_read_input_tokens,
        usage.cache_creation_input_tokens,
    )


def _uppercase_aliases(document: object) -> object:
    """Enum case is not guaranteed by structured outputs (docs 04 2.2)."""
    if not isinstance(document, dict):
        return document
    candidates = document.get("candidates")
    if not isinstance(candidates, list):
        return document
    for item in candidates:
        if isinstance(item, dict) and isinstance(item.get("target_note"), str):
            item["target_note"] = item["target_note"].upper()
    return document


def parse_link_candidates(text: str) -> LinkCandidates:
    """Parse the reply text; raises ``ValueError`` when it is not the schema."""
    return LinkCandidates.model_validate(_uppercase_aliases(json.loads(text)))


def _reply_text(message: anthropic.types.Message) -> str | None:
    texts = [block.text for block in message.content if block.type == "text"]
    return "".join(texts) if texts else None


def read_link_response(
    message: anthropic.types.Message, request: LinkSuggestionRequest
) -> LinkSuggestionResult:
    """Turn one Track B reply into a result (docs 04 2.3); stop_reason first."""
    request_id = message._request_id
    stop_reason = message.stop_reason
    if stop_reason == "refusal":
        category = message.stop_details.category if message.stop_details else None
        return LinkSuggestionResult(
            status="refused", detail=category, request_id=request_id
        )
    if stop_reason in TRUNCATED_STOP_REASONS:
        return LinkSuggestionResult(
            status="truncated", detail=stop_reason, request_id=request_id
        )
    text = _reply_text(message)
    if stop_reason != "end_turn" or text is None:
        detail = stop_reason if stop_reason != "end_turn" else "no_text_block"
        return LinkSuggestionResult(
            status="invalid", detail=detail, request_id=request_id
        )
    try:
        parsed = parse_link_candidates(text)
    except ValueError as error:  # JSON and pydantic errors are ValueErrors
        return LinkSuggestionResult(
            status="invalid", detail=type(error).__name__, request_id=request_id
        )
    accepted, rejected = _verify_candidates(
        parsed.candidates, list(request.slides), list(request.candidates)
    )
    return LinkSuggestionResult(
        status="ok", accepted=accepted, rejected=rejected, request_id=request_id
    )


def split_request(
    request: LinkSuggestionRequest,
) -> tuple[LinkSuggestionRequest, LinkSuggestionRequest]:
    """Halve the slides of a batch; both halves keep every candidate note."""
    middle = (len(request.slides) + 1) // 2
    first = request.model_copy(update={"slides": request.slides[:middle]})
    second = request.model_copy(update={"slides": request.slides[middle:]})
    return first, second


def merge_split_results(
    results: Sequence[LinkSuggestionResult],
) -> LinkSuggestionResult:
    """Both halves ``ok`` give ``ok``; otherwise the failed half's status wins."""
    failed = next((result for result in results if result.status != "ok"), None)
    decisive = failed or results[-1]
    return LinkSuggestionResult(
        status=decisive.status,
        accepted=[item for result in results for item in result.accepted],
        rejected=[item for result in results for item in result.rejected],
        detail=decisive.detail,
        request_id=decisive.request_id,
    )


class _SegmentCounter:
    """Numbers the text blocks of one answer in order (thinking blocks skipped)."""

    def __init__(self) -> None:
        self._segments: dict[int, int] = {}

    def start_block(self, index: int, block_type: str) -> None:
        if block_type == "text":
            self._segments[index] = len(self._segments)

    def segment(self, index: int) -> int | None:
        return self._segments.get(index)


def _stream_event(
    event: MessageStreamEvent, counter: _SegmentCounter
) -> ClaudeStreamEvent | None:
    """Convert one SDK stream event; events that carry nothing to show give None."""
    if isinstance(event, RawContentBlockStartEvent):
        counter.start_block(event.index, event.content_block.type)
        return None
    if not isinstance(event, RawContentBlockDeltaEvent):
        return None
    seg = counter.segment(event.index)
    delta = event.delta
    if seg is None:
        return None
    if isinstance(delta, TextDelta):
        return ClaudeTextEvent(seg=seg, text=delta.text)
    if isinstance(delta, CitationsDelta) and isinstance(
        delta.citation, CitationsSearchResultLocation
    ):
        citation = delta.citation
        return ClaudeCitationEvent(
            seg=seg,
            source=citation.source,
            title=citation.title,
            cited_text=citation.cited_text,
            search_result_index=citation.search_result_index,
            start_block_index=citation.start_block_index,
            end_block_index=citation.end_block_index,
        )
    return None


# --- service -----------------------------------------------------------------


class ClaudeService:
    """Claude calls for Track B and Q&A; disabled (no client) without a key."""

    def __init__(
        self,
        api_key: str | None,
        model: str,
        *,
        max_retries: int = SDK_DEFAULT_MAX_RETRIES,
        http_client: httpx2.Client | None = None,
        async_http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        key = normalize_api_key(api_key)
        self._model = resolve_model(model)
        self._last_error: str | None = None
        self._client: anthropic.Anthropic | None = None
        self._async_client: anthropic.AsyncAnthropic | None = None
        if key is None:
            return
        self._client = anthropic.Anthropic(
            api_key=key,
            base_url=API_BASE_URL,
            max_retries=max_retries,
            timeout=LINK_TIMEOUT_S,
            http_client=http_client,
        )
        self._async_client = anthropic.AsyncAnthropic(
            api_key=key,
            base_url=API_BASE_URL,
            max_retries=max_retries,
            http_client=async_http_client,
        )

    def __repr__(self) -> str:
        return f"ClaudeService(enabled={self.enabled!r}, model={self._model!r})"

    @property
    def enabled(self) -> bool:
        return self._client is not None

    @property
    def model(self) -> str:
        return self._model

    def status(self) -> ClaudeStatus:
        return ClaudeStatus(
            enabled=self.enabled,
            model=self._model,
            reason="ok" if self.enabled else "no_api_key",
            last_error=self._last_error,
        )

    def _record_failure(self, error: BaseException) -> ClaudeError:
        mapped = to_claude_error(error)
        self._last_error = mapped.code
        log.warning(
            "claude call failed: code=%s request_id=%s error=%s",
            mapped.code,
            mapped.request_id,
            type(error).__name__,
        )
        return mapped

    def _record_success(self) -> None:
        self._last_error = None

    # --- Track B -------------------------------------------------------------

    def suggest_links(self, request: LinkSuggestionRequest) -> LinkSuggestionResult:
        """Propose verified link candidates for one batch (docs 04 2.3).

        Synchronous; workers call it from their own thread. A truncated batch of
        two or more slides is split in half once; the halves are not split again.
        """
        if self._client is None:
            return LinkSuggestionResult(status="disabled")
        result = self._suggest_batch(self._client, request)
        if result.status != "truncated" or len(request.slides) < 2:
            return result
        halves = split_request(request)
        return merge_split_results(
            [self._suggest_batch(self._client, half) for half in halves]
        )

    def _suggest_batch(
        self, client: anthropic.Anthropic, request: LinkSuggestionRequest
    ) -> LinkSuggestionResult:
        kwargs = build_link_request(self._model, request)
        try:
            message = client.messages.create(**kwargs)
        except Exception as error:  # every failure becomes status "error"
            mapped = self._record_failure(error)
            return LinkSuggestionResult(
                status="error", detail=mapped.code, request_id=mapped.request_id
            )
        self._record_success()
        _log_call(
            "track_b",
            message.model,
            message.stop_reason,
            _usage_of(message.usage),
            message._request_id,
        )
        return read_link_response(message, request)

    # --- Q&A -----------------------------------------------------------------

    async def stream_answer(
        self, messages: list[dict[str, Any]]
    ) -> AsyncIterator[ClaudeStreamEvent]:
        """Stream one answer: ``text`` and ``citation`` events, then ``final``.

        Raises ``ClaudeError`` on failure, also after some text was yielded
        (the SDK does not retry inside a stream). ``disabled`` without a key.
        """
        if self._async_client is None:
            raise ClaudeError(
                ClaudeErrorCode.DISABLED, retryable=False, request_id=None
            )
        kwargs = build_answer_request(self._model, messages)
        counter = _SegmentCounter()
        try:
            async with self._async_client.messages.stream(**kwargs) as stream:
                async for event in stream:
                    converted = _stream_event(event, counter)
                    if converted is not None:
                        yield converted
                final = await stream.get_final_message()
                request_id = stream.request_id
        except Exception as error:
            raise self._record_failure(error) from None
        self._record_success()
        usage = _usage_of(final.usage)
        _log_call("answer", final.model, final.stop_reason, usage, request_id)
        yield ClaudeFinalEvent(
            stop_reason=final.stop_reason,
            usage=usage,
            content=[
                block.model_dump(mode="json", exclude_none=True)
                for block in final.content
            ],
            request_id=request_id,
        )
