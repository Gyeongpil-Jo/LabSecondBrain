"""Live smoke tests against the real Claude API (docs 04 chapter 4, 07 5.2).

Run by hand only, from a shell that has the key: ``LSB_LIVE_CLAUDE=1`` and
``ANTHROPIC_API_KEY`` (``CLAUDE_MODEL`` optional). Without both switches
``conftest.py`` skips every test here, so CI never runs them. Each request is a
few hundred tokens; the two error cases are rejected before any token is used.

Every call goes through the app's own ``ClaudeService``, built from a copy of
the environment by the app's key and model helpers. The tests never print,
log or write the key, and never read a ``.env`` file. The requests and checks
live in ``claude_live_cases.py`` and run offline in
``backend/tests/test_claude_live_helpers.py``.

What a pass confirms:
- the Track B request (``document`` block plus ``output_config.format``) is
  accepted and its structured answer passes link verification; a
  ``bad_request`` failure names the ``LINK_PAYLOAD_BLOCK`` switch (docs 04 2.2);
- a streamed Q&A answer over two Korean excerpts cites only those excerpts;
- a rejected key maps to ``invalid_api_key`` and an unknown model to
  ``unknown_model`` (docs 04 1.4).
"""

from __future__ import annotations

import os

import pytest

from backend.core.claude_client import ClaudeService
from backend.tests.live.claude_live_cases import (
    check_answer_case,
    check_invalid_key_case,
    check_link_case,
    check_unknown_model_case,
    service_from_environ,
    with_invalid_key,
    with_unknown_model,
)

pytestmark = pytest.mark.live

NO_API_KEY_REASON = (
    "live test: ANTHROPIC_API_KEY is empty (the app does not use "
    "ANTHROPIC_AUTH_TOKEN)"
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def enabled_or_skip(service: ClaudeService) -> ClaudeService:
    if not service.enabled:
        pytest.skip(NO_API_KEY_REASON)
    return service


@pytest.fixture
def live_service() -> ClaudeService:
    return enabled_or_skip(service_from_environ(os.environ))


def test_track_b_request_is_accepted_and_answer_passes_link_verification(
    live_service: ClaudeService,
) -> None:
    assert check_link_case(live_service) == []


@pytest.mark.anyio
async def test_streamed_answer_cites_only_the_sent_excerpts(
    live_service: ClaudeService,
) -> None:
    assert await check_answer_case(live_service) == []


@pytest.mark.usefixtures("live_service")
def test_rejected_key_maps_to_invalid_api_key() -> None:
    service = service_from_environ(with_invalid_key(os.environ))

    assert check_invalid_key_case(service) == []


@pytest.mark.anyio
@pytest.mark.usefixtures("live_service")
async def test_unknown_model_maps_to_unknown_model() -> None:
    service = enabled_or_skip(service_from_environ(with_unknown_model(os.environ)))

    assert await check_unknown_model_case(service) == []
