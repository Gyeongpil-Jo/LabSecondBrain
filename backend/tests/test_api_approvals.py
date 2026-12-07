"""The approval queue routes (docs 05 3.6) with the real linker and supervisor."""

from __future__ import annotations

import dataclasses
import os
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from backend.app_context import AppContext
from backend.core import notifications
from backend.core.guardrails import WriteOrigin
from backend.core.note_file import parse_note
from backend.core.ppt_format import read_candidate
from backend.core.profile_registry import ProfileRegistry
from backend.main import create_app
from backend.settings import Settings
from backend.tests.claude_fakes import FakeClaudeTransport
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    open_api_client,
)
from backend.tests.test_knowledge_linker import (
    CONTENT_B,
    IMPORT_PATH,
    KNOWLEDGE_PATH,
    SOURCE,
    SOURCE_SHA_B,
    add_candidate,
    answer,
    candidate,
    candidate_files,
    disk,
    enable_claude,
    entries,
    sha_of,
    write_deck,
)
from backend.tests.worker_fakes import wait_for_job
from backend.workers import knowledge_linker
from backend.workers import supervisor as supervisor_module
from backend.workers.jobs import JOBS, Job, JobFailedError
from backend.workers.knowledge_linker import (
    AutoLinkNotFoundError,
    DeckNotFoundError,
    RoleFolderMissingError,
)
from backend.workers.supervisor import SUPERVISOR

if TYPE_CHECKING:
    import httpx2 as httpx

LIST: Final = "/api/approvals"
DETAIL: Final = "/api/approvals/detail"
DECIDE: Final = "/api/approvals/decide"
SUGGEST: Final = "/api/approvals/suggest"
UNLINK: Final = "/api/approvals/unlink"
STALE_SHA: Final = "0" * 64
# The seed vault carries its own pending candidate (docs 07 6.3); scope lists to
# the deck these tests write.
OWN_DECK: Final = {"source_path": SOURCE}
CANDIDATE_KEYS: Final = {
    "path",
    "sha256",
    "decision",
    "link_method",
    "slide_number",
    "evidence_sentence",
    "target_note",
    "reason",
    "confidence",
    "invalidated",
    "slide_hash",
    "source_path",
    "source_sha256",
    "content_hash",
    "target",
    "slide_image_path",
    "import_path",
}
DETAIL_KEYS: Final = CANDIDATE_KEYS | {
    "slide_text",
    "evidence_span",
    "target_excerpt",
    "target_sha256",
}
KAPPA_TITLE: Final = "Isothermal compressibility"
KAPPA_CONCEPT: Final = f"50_Concepts/{KAPPA_TITLE}.md"
KAPPA_SLIDE: Final = (
    "Isothermal compressibility of the solvated complex exceeds that of real water."
)
RG_TITLE: Final = "Radius of gyration"
RG_SLIDE: Final = "Radius of gyration shrinks slowly in both force-field runs."
LINKED_SLIDE: Final = f"Compare with [[{KAPPA_TITLE}]] results."


# --- fixtures and helpers -----------------------------------------------------------


@pytest.fixture
def client(app_settings: Settings) -> Iterator[ApiTestClient]:
    """The app with notifications, the supervisor and the knowledge linker."""
    installers = [
        notifications.install,
        supervisor_module.install,
        knowledge_linker.install,
    ]
    app = create_app(app_settings, service_installers=installers)
    with open_api_client(app) as api:
        assert api.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        idle(api)
        yield api


def ctx_of(client: ApiTestClient) -> AppContext:
    return client.ctx


def idle(client: ApiTestClient) -> None:
    supervisor = client.ctx.services.get(SUPERVISOR)
    assert supervisor.wait_idle(INDEX_READY_TIMEOUT_S)


def finish(client: ApiTestClient, job: dict[str, Any] | None) -> dict[str, Any]:
    """Wait for a job a route queued; return its final handle as a dict."""
    assert job is not None
    jobs = client.ctx.services.get(JOBS)
    return wait_for_job(jobs, str(job["id"]), INDEX_READY_TIMEOUT_S).to_dict()


def sync_all(client: ApiTestClient) -> None:
    supervisor = client.ctx.services.get(SUPERVISOR)
    supervisor.submit(Job("knowledge_sync", "", WriteOrigin.AGENT))
    idle(client)


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def etag(sha: str) -> dict[str, str]:
    return {"If-Match": f'"{sha}"'}


def decide(client: ApiTestClient, path: str, decision: str) -> httpx.Response:
    sha = sha_of(client.ctx, path)
    body = {"path": path, "decision": decision}
    return client.post(DECIDE, json=body, headers=etag(sha))


# --- list ---------------------------------------------------------------------------


def test_list_defaults_to_pending_and_counts_invalidated_apart(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE, RG_SLIDE])
    pending = add_candidate(ctx, candidate(2, RG_SLIDE, RG_TITLE, text=RG_SLIDE))
    stale = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text="old"))
    approved = add_candidate(
        ctx,
        candidate(1, "solvated complex", RG_TITLE, text=KAPPA_SLIDE),
        decision="approved",
    )
    sync_all(client)

    response = client.get(LIST, params=OWN_DECK)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "total", "limit", "offset", "counts"}
    assert [item["path"] for item in body["items"]] == [pending]
    assert set(body["items"][0]) == CANDIDATE_KEYS
    assert body["counts"] == {
        "pending": 1,
        "invalidated": 1,
        "approved": 1,
        "rejected": 0,
    }
    with_stale = client.get(LIST, params={**OWN_DECK, "invalidated": "true"}).json()[
        "items"
    ]
    assert {item["path"] for item in with_stale} == {pending, stale}
    every = client.get(
        LIST, params={**OWN_DECK, "decision": "all", "invalidated": "true"}
    ).json()
    assert {item["path"] for item in every["items"]} == {pending, stale, approved}


def test_list_filters_by_q_and_method_and_sorts_by_confidence(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE, RG_SLIDE])
    low = add_candidate(ctx, candidate(2, RG_SLIDE, RG_TITLE, text=RG_SLIDE))
    high_record = candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE)
    high = add_candidate(ctx, dataclasses.replace(high_record, confidence=0.95))

    ordered = client.get(LIST, params=OWN_DECK).json()["items"]
    found = client.get(
        LIST, params={**OWN_DECK, "q": "isothermal COMPRESSIBILITY"}
    ).json()["items"]
    none = client.get(LIST, params={**OWN_DECK, "link_method": "explicit_link"}).json()[
        "items"
    ]
    other_deck = client.get(LIST, params={"source_path": "x.pptx"}).json()

    assert [item["path"] for item in ordered] == [high, low]
    assert [item["path"] for item in found] == [high]
    assert none == []
    assert other_deck["total"] == 0
    assert ordered[0]["target"] == {
        "name": KAPPA_TITLE,
        "path": KAPPA_CONCEPT,
        "title": KAPPA_TITLE,
        "type": "concept",
    }
    assert ordered[0]["import_path"] == IMPORT_PATH


def test_list_with_bad_query_returns_422(client: ApiTestClient) -> None:
    response = client.get(LIST, params={"decision": "maybe"})

    assert response.status_code == 422
    assert code(response) == "validation_error"


# --- detail -------------------------------------------------------------------------


def test_detail_returns_nfc_slide_text_and_code_point_span(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    slide = unicodedata.normalize("NFD", "🙂 복합체 상자의 압축률이 실험값보다 크다.")
    write_deck(ctx, [slide])
    evidence = "압축률이 실험값보다 크다."
    path = add_candidate(ctx, candidate(1, evidence, KAPPA_TITLE, text=slide))

    response = client.get(DETAIL, params={"path": path})

    assert response.status_code == 200
    detail = response.json()
    assert set(detail) == DETAIL_KEYS
    text = unicodedata.normalize("NFC", slide)
    assert detail["slide_text"] == text
    start = text.index(evidence)
    assert detail["evidence_span"] == [start, start + len(evidence)]
    concept_body = parse_note(disk(ctx, KAPPA_CONCEPT)).body
    assert detail["target_excerpt"] == concept_body[:1200]
    assert detail["target_sha256"] == sha_of(ctx, KAPPA_CONCEPT)


def test_detail_of_note_that_is_not_a_candidate_returns_422(
    client: ApiTestClient,
) -> None:
    response = client.get(DETAIL, params={"path": KAPPA_CONCEPT})

    assert response.status_code == 422
    assert code(response) == "validation_error"


# --- decide -------------------------------------------------------------------------


def test_decide_approve_reject_approve_regenerates_knowledge_note(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    path = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))
    name = path.rsplit("/", 1)[-1].removesuffix(".md")
    linked = [(1, KAPPA_TITLE, "llm_inferred", name, False)]

    approved = decide(client, path, "approved")
    assert approved.status_code == 200
    assert approved.json()["candidate"]["decision"] == "approved"
    assert finish(client, approved.json()["sync"])["state"] == "succeeded"
    assert entries(ctx) == linked

    rejected = decide(client, path, "rejected")
    assert rejected.status_code == 200
    finish(client, rejected.json()["sync"])
    assert entries(ctx) == []

    again = decide(client, path, "approved")
    finish(client, again.json()["sync"])
    assert entries(ctx) == linked
    assert read_candidate(disk(ctx, path)).decision == "approved"


def test_decide_patches_only_the_decision_line(client: ApiTestClient) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    path = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))
    before = disk(ctx, path).splitlines()

    response = decide(client, path, "rejected")

    after = disk(ctx, path).splitlines()
    assert response.status_code == 200
    changed = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
    assert len(changed) == 1
    assert changed[0][0].startswith("decision:")
    assert changed[0][1].startswith("decision:")


def test_decide_without_if_match_returns_428(client: ApiTestClient) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    path = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))

    response = client.post(DECIDE, json={"path": path, "decision": "approved"})

    assert response.status_code == 428


def test_decide_with_stale_if_match_returns_409_write_conflict(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    path = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))

    response = client.post(
        DECIDE, json={"path": path, "decision": "approved"}, headers=etag(STALE_SHA)
    )

    assert response.status_code == 409
    assert code(response) == "write_conflict"
    assert read_candidate(disk(ctx, path)).decision == "pending"


def test_decide_approve_without_evidence_returns_409_but_reject_is_accepted(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    path = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))
    write_deck(
        ctx,
        ["Entirely new words for this slide."],
        content_hash=CONTENT_B,
        source_sha=SOURCE_SHA_B,
    )

    refused = decide(client, path, "approved")
    rejected = decide(client, path, "rejected")

    assert refused.status_code == 409
    assert code(refused) == "evidence_not_found"
    assert rejected.status_code == 200
    assert read_candidate(disk(ctx, path)).decision == "rejected"


# --- re-import ----------------------------------------------------------------------


def test_reimport_changing_slide_invalidates_its_pending_candidates(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE, RG_SLIDE])
    first = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))
    second = add_candidate(ctx, candidate(2, RG_SLIDE, RG_TITLE, text=RG_SLIDE))
    sync_all(client)

    write_deck(
        ctx,
        ["A new first slide.", RG_SLIDE],
        content_hash=CONTENT_B,
        source_sha=SOURCE_SHA_B,
    )
    sync_all(client)

    body = client.get(LIST, params=OWN_DECK).json()
    assert [item["path"] for item in body["items"]] == [second]
    assert body["counts"]["invalidated"] == 1
    assert read_candidate(disk(ctx, first)).invalidated is True


# --- suggest ------------------------------------------------------------------------


def test_suggest_without_claude_returns_409_and_queues_nothing(
    client: ApiTestClient,
) -> None:
    write_deck(ctx_of(client), [KAPPA_SLIDE])

    response = client.post(SUGGEST, json={"source_path": SOURCE})

    assert response.status_code == 409
    assert code(response) == "claude_disabled"


def test_suggest_unknown_deck_returns_404(client: ApiTestClient) -> None:
    response = client.post(SUGGEST, json={"source_path": "none.pptx"})

    assert response.status_code == 404
    assert code(response) == "deck_not_found"


def test_suggest_without_supervisor_returns_503_workers_unavailable(
    app_settings: Settings,
) -> None:
    app = create_app(app_settings, service_installers=[knowledge_linker.install])
    with open_api_client(app) as api:
        assert api.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        write_deck(api.ctx, [KAPPA_SLIDE])
        enable_claude(api.ctx, FakeClaudeTransport([]))

        response = api.post(SUGGEST, json={"source_path": SOURCE})

    assert response.status_code == 503
    assert code(response) == "workers_unavailable"


def test_suggest_queues_track_b_that_writes_pending_candidate(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    enable_claude(
        ctx, FakeClaudeTransport([answer((1, KAPPA_SLIDE, KAPPA_TITLE, 0.8))])
    )

    response = client.post(SUGGEST, json={"source_path": SOURCE})

    assert response.status_code == 202
    done = finish(client, response.json()["job"])
    assert done["state"] == "succeeded"
    assert done["result"] == {"track_b": "done", "created": 1}
    [path] = candidate_files(ctx)
    assert read_candidate(disk(ctx, path)).decision == "pending"
    assert ctx.audit is not None
    [record] = [r for r in ctx.audit.tail() if r.path == path and r.op == "create"]
    assert (record.origin, record.origin_detail) == ("human_triggered", "llm:track_b")


# --- unlink -------------------------------------------------------------------------


def test_unlink_writes_rejected_candidate_and_sync_drops_link(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [LINKED_SLIDE])
    sync_all(client)
    assert len(entries(ctx)) == 1
    body = {"import_path": IMPORT_PATH, "slide_number": 1, "target_note": KAPPA_CONCEPT}

    response = client.post(UNLINK, json=body)

    assert response.status_code == 201
    created = response.json()["candidate"]
    assert set(created) == CANDIDATE_KEYS
    assert (created["decision"], created["link_method"]) == (
        "rejected",
        "explicit_link",
    )
    assert (created["reason"], created["confidence"]) == ("", None)
    finish(client, response.json()["sync"])
    assert entries(ctx) == []
    assert (ctx.settings.vault_path / KNOWLEDGE_PATH).is_file()
    again = client.post(UNLINK, json=body)
    assert again.status_code == 409
    assert code(again) == "auto_link_not_found"

    reapproved = decide(client, created["path"], "approved")
    finish(client, reapproved.json()["sync"])
    name = created["path"].rsplit("/", 1)[-1].removesuffix(".md")
    assert entries(ctx) == [(1, KAPPA_TITLE, "explicit_link", name, False)]


def test_unlink_of_unknown_deck_returns_404(client: ApiTestClient) -> None:
    body = {
        "import_path": "30_Analysis/PPT_Imports/none.import.md",
        "slide_number": 1,
        "target_note": KAPPA_TITLE,
    }

    response = client.post(UNLINK, json=body)

    assert response.status_code == 404
    assert code(response) == "deck_not_found"


def test_unlink_when_candidate_name_exists_returns_409_note_exists(
    client: ApiTestClient,
) -> None:
    ctx = ctx_of(client)
    slide = LINKED_SLIDE
    write_deck(ctx, [slide])
    existing = add_candidate(ctx, candidate(1, slide, KAPPA_TITLE, text=slide))
    body = {"import_path": IMPORT_PATH, "slide_number": 1, "target_note": KAPPA_TITLE}

    response = client.post(UNLINK, json=body)

    assert response.status_code == 409
    assert code(response) == "note_exists"
    assert response.json()["error"]["details"]["path"] == existing


# --- worker-level errors never answer 500 -------------------------------------------

UNLINK_BODY: Final = {
    "import_path": IMPORT_PATH,
    "slide_number": 1,
    "target_note": KAPPA_TITLE,
}
REVIEW_ROLE: Final = "ppt_review"


@pytest.fixture
def unreadable(client: ApiTestClient) -> Iterator[list[Path]]:
    """Files a test made unreadable; their mode is restored afterwards."""
    if os.geteuid() == 0:
        pytest.skip("root reads files whatever their mode")
    files: list[Path] = []
    yield files
    for file in files:
        file.chmod(0o644)


def make_unreadable(ctx: AppContext, rel: str, files: list[Path]) -> None:
    file = ctx.settings.vault_path / rel
    file.chmod(0)
    files.append(file)


def test_unlink_without_review_folder_role_returns_422_param_invalid(
    client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [LINKED_SLIDE])
    folder_of = knowledge_linker.role_folder

    def without_review(registry: ProfileRegistry, role: str) -> str | None:
        return None if role == REVIEW_ROLE else folder_of(registry, role)

    monkeypatch.setattr(knowledge_linker, "role_folder", without_review)

    response = client.post(UNLINK, json=UNLINK_BODY)

    assert response.status_code == 422
    assert code(response) == "param_invalid"
    assert response.json()["error"]["details"] == {"role": REVIEW_ROLE}
    assert candidate_files(ctx) == []


@pytest.mark.parametrize(
    ("failure", "status", "api_code"),
    [
        (RoleFolderMissingError(REVIEW_ROLE), 422, "param_invalid"),
        (JobFailedError("index_not_ready", "not ready"), 503, "index_not_ready"),
        (DeckNotFoundError(IMPORT_PATH), 404, "deck_not_found"),
        (AutoLinkNotFoundError(1, KAPPA_TITLE), 409, "auto_link_not_found"),
    ],
)
def test_unlink_linker_job_failure_returns_its_envelope(
    client: ApiTestClient,
    monkeypatch: pytest.MonkeyPatch,
    failure: JobFailedError,
    status: int,
    api_code: str,
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(knowledge_linker.KnowledgeLinker, "unlink", fail)

    response = client.post(UNLINK, json=UNLINK_BODY)

    assert response.status_code == status
    assert code(response) == api_code


def test_unlink_with_folder_as_import_path_returns_404_deck_not_found(
    client: ApiTestClient,
) -> None:
    write_deck(ctx_of(client), [LINKED_SLIDE])
    folder = IMPORT_PATH.rsplit("/", 1)[0]

    response = client.post(UNLINK, json={**UNLINK_BODY, "import_path": folder})

    assert response.status_code == 404
    assert code(response) == "deck_not_found"


def test_unlink_with_unreadable_import_note_returns_404_deck_not_found(
    client: ApiTestClient, unreadable: list[Path]
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [LINKED_SLIDE])
    make_unreadable(ctx, IMPORT_PATH, unreadable)

    response = client.post(UNLINK, json=UNLINK_BODY)

    assert response.status_code == 404
    assert code(response) == "deck_not_found"


def test_detail_and_decide_of_unreadable_candidate_return_422(
    client: ApiTestClient, unreadable: list[Path]
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    path = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))
    sha = sha_of(ctx, path)
    make_unreadable(ctx, path, unreadable)

    detail = client.get(DETAIL, params={"path": path})
    decided = client.post(
        DECIDE, json={"path": path, "decision": "approved"}, headers=etag(sha)
    )

    assert (detail.status_code, code(detail)) == (422, "validation_error")
    assert (decided.status_code, code(decided)) == (422, "validation_error")


def test_list_with_unreadable_candidate_leaves_it_out(
    client: ApiTestClient, unreadable: list[Path]
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE, RG_SLIDE])
    kept = add_candidate(ctx, candidate(2, RG_SLIDE, RG_TITLE, text=RG_SLIDE))
    hidden = add_candidate(
        ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE)
    )
    make_unreadable(ctx, hidden, unreadable)

    response = client.get(LIST, params=OWN_DECK)

    assert response.status_code == 200
    assert [item["path"] for item in response.json()["items"]] == [kept]


def test_detail_of_unreadable_target_note_returns_200_without_excerpt(
    client: ApiTestClient, unreadable: list[Path]
) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    path = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))
    make_unreadable(ctx, KAPPA_CONCEPT, unreadable)

    response = client.get(DETAIL, params={"path": path})

    assert response.status_code == 200
    assert response.json()["target_excerpt"] is None


def test_detail_of_folder_returns_400_path_is_directory(client: ApiTestClient) -> None:
    ctx = ctx_of(client)
    write_deck(ctx, [KAPPA_SLIDE])
    path = add_candidate(ctx, candidate(1, KAPPA_SLIDE, KAPPA_TITLE, text=KAPPA_SLIDE))
    folder = path.rsplit("/", 1)[0]

    response = client.get(DETAIL, params={"path": folder})

    assert response.status_code == 400
    assert code(response) == "path_is_directory"
