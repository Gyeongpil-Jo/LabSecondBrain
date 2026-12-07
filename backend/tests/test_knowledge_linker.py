"""The knowledge linker: Track A, Track B, sync and unlink (docs 03 5, 04 2).

The worker runs against the seeded sample vault with the real index, writer, Git
and knap CLI. Claude is the offline transport of ``claude_fakes`` (04 4).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import httpx2
import pytest

from backend.app_context import AppContext
from backend.core import git_manager, notifications
from backend.core.clock import now_local
from backend.core.guardrails import WriteOrigin
from backend.core.link_verification import normalize_evidence
from backend.core.note_file import parse_note
from backend.core.notifications import NotificationService
from backend.core.ppt_format import (
    CandidateRecord,
    ImportFrontmatter,
    ImportNote,
    KnowledgeNote,
    SlideSection,
    build_import_note,
    candidate_name,
    parse_import_note,
    parse_knowledge_note,
    read_candidate,
    serialise_candidate,
)
from backend.core.proc import ToolResult
from backend.tests.claude_fakes import (
    FakeClaudeTransport,
    json_response,
    link_reply,
    make_service,
    message_body,
    message_response,
    refusal_details,
)
from backend.tests.test_git_manager import commit_count
from backend.workers import knowledge_linker as knowledge_linker_module
from backend.workers import supervisor
from backend.workers.jobs import Job, JobHandle
from backend.workers.knowledge_linker import (
    KNOWLEDGE_LINKER,
    AutoLinkNotFoundError,
    DeckNotFoundError,
    KnowledgeLinker,
    install,
)
from backend.workers.knowledge_store import Deck
from backend.workers.knowledge_track_a import LiteratureEntry, title_key, track_a_links
from backend.workers.supervisor import JobContext, Tick

SOURCE: Final = "apoE-FH/2026-11/group meeting.pptx"
DECK: Final = "group meeting"
IMPORT_PATH: Final = f"30_Analysis/PPT_Imports/apoE-FH/_Unassigned/{DECK}.import.md"
KNOWLEDGE_PATH: Final = f"30_Analysis/PPT_Knowledge/{DECK}.knowledge.md"
REVIEW_FOLDER: Final = f"00_Inbox/PPT_연결검토/{DECK}"
SOURCE_SHA_A: Final = "1" * 64
SOURCE_SHA_B: Final = "2" * 64
CONTENT_A: Final = "a" * 64
CONTENT_B: Final = "b" * 64
PPT_WATCHER: Final = "worker:ppt_watcher"
TRACK_B_DETAIL: Final = "llm:track_b"

VOLUME_SLIDE: Final = (
    "Box volume fluctuations of the NPT run give the isothermal compressibility."
)
RG_SLIDE: Final = (
    "Radius of gyration of the complex shrinks slowly over the 250 ns run."
)
CONCEPT: Final = "Isothermal compressibility"
CONCEPT_PATH: Final = f"50_Concepts/{CONCEPT}.md"
RG_CONCEPT: Final = "Radius of gyration"
CP_CONCEPT: Final = "Heat capacity from fluctuations"
LONG_TITLE: Final = "Convergence of the radius of gyration in long protein complex runs"
LONG_TITLE_IMPORT: Final = "@doe2024convergence.import"
LONG_SLIDE_LINES: Final = 5_000
LONG_SLIDE_BUDGET_S: Final = 1.0


# --- helpers ------------------------------------------------------------------------


def slide_hash(text: str, notes: str = "") -> str:
    """03 4.5: SHA-256 of ``normalize_evidence(text + "\\n" + notes)``, 16 chars."""
    normalised = normalize_evidence(f"{text}\n{notes}")
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:16]


def import_note(
    texts: Sequence[str], *, content_hash: str, source_sha: str
) -> ImportNote:
    slides = tuple(
        SlideSection(number=number, text=text)
        for number, text in enumerate(texts, start=1)
    )
    frontmatter = ImportFrontmatter(
        title=DECK,
        project="apoE-FH",
        target="",
        source_path=SOURCE,
        source_sha256=source_sha,
        content_hash=content_hash,
        slide_hashes=tuple(slide_hash(text) for text in texts),
        slides_rendered=False,
    )
    return ImportNote(frontmatter=frontmatter, deck_name=DECK, slides=slides)


def write_deck(
    ctx: AppContext,
    texts: Sequence[str],
    *,
    content_hash: str = CONTENT_A,
    source_sha: str = SOURCE_SHA_A,
) -> str:
    """Write (or re-import) the import note as the PPT watcher would."""
    text = build_import_note(
        import_note(texts, content_hash=content_hash, source_sha=source_sha)
    )
    assert ctx.writer is not None
    with ctx.writer.batch(WriteOrigin.AGENT, PPT_WATCHER, "import ppt") as batch:
        batch.write_generated(IMPORT_PATH, text)
    return IMPORT_PATH


def vault(ctx: AppContext) -> Path:
    return ctx.settings.vault_path


def put_file(ctx: AppContext, rel: str, text: str) -> None:
    """Write a file behind the app's back (as Obsidian would) and index it."""
    target = vault(ctx) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    assert ctx.indexer is not None
    ctx.indexer.refresh_paths([rel])


def disk(ctx: AppContext, rel: str) -> str:
    return (vault(ctx) / rel).read_text(encoding="utf-8")


def sha_of(ctx: AppContext, rel: str) -> str:
    return hashlib.sha256((vault(ctx) / rel).read_bytes()).hexdigest()


def knowledge(ctx: AppContext) -> KnowledgeNote:
    return parse_knowledge_note(disk(ctx, KNOWLEDGE_PATH))


def candidate(
    slide_number: int,
    evidence: str,
    target: str,
    *,
    text: str = VOLUME_SLIDE,
) -> CandidateRecord:
    """A pending ``llm_inferred`` record for the slide whose text is ``text``."""
    return CandidateRecord(
        decision="pending",
        link_method="llm_inferred",
        slide_number=slide_number,
        evidence_sentence=evidence,
        target_note=target,
        reason="The slide states the paper's result.",
        confidence=0.8,
        invalidated=False,
        slide_hash=slide_hash(text),
        source_path=SOURCE,
        source_sha256=SOURCE_SHA_A,
        content_hash=CONTENT_A,
    )


def add_candidate(
    ctx: AppContext, record: CandidateRecord, *, decision: str = "pending"
) -> str:
    """A pending candidate as Track B writes it, then the person's decision."""
    name = candidate_name(record, deck_name=DECK)
    path = f"{REVIEW_FOLDER}/{name}.md"
    assert ctx.writer is not None
    with ctx.writer.batch(WriteOrigin.AGENT, TRACK_B_DETAIL, "suggest") as batch:
        batch.create(path, serialise_candidate(record, deck_name=DECK))
    if decision != "pending":
        set_decision(ctx, path, decision)
    return path


def set_decision(ctx: AppContext, path: str, decision: str) -> None:
    """What a person does in the editor or on the approvals screen."""
    assert ctx.writer is not None
    with ctx.writer.batch(
        WriteOrigin.HUMAN_EDIT, "api:approvals.decide", "decide"
    ) as batch:
        batch.patch_frontmatter(
            path, {"decision": decision}, if_match=sha_of(ctx, path)
        )


def candidate_files(ctx: AppContext) -> list[str]:
    folder = vault(ctx) / REVIEW_FOLDER
    if not folder.is_dir():
        return []
    return sorted(f"{REVIEW_FOLDER}/{path.name}" for path in folder.glob("*.md"))


def entries(ctx: AppContext) -> list[tuple[int, str, str, str | None, bool]]:
    return [
        (e.slide_number, e.target_note, e.link_method, e.candidate_note, e.stale)
        for e in knowledge(ctx).entries
    ]


def put_long_title_import(ctx: AppContext) -> None:
    """A literature import note with ``LONG_TITLE`` and no human literature note."""
    citekey = LONG_TITLE_IMPORT.removeprefix("@").removesuffix(".import")
    put_file(
        ctx,
        f"40_Literature/{LONG_TITLE_IMPORT}.md",
        f'---\ntype: literature_import\ncitekey: "{citekey}"\n'
        f'title: "{LONG_TITLE}"\nstatus: "imported"\n---\n# {LONG_TITLE}\n',
    )


def enable_claude(ctx: AppContext, transport: FakeClaudeTransport) -> None:
    ctx.claude = make_service(transport)


def payload_of(body: dict[str, Any]) -> dict[str, Any]:
    """The slides and candidate notes a Track B request sends (04 2.2)."""
    block = body["messages"][0]["content"][0]
    data = block["source"]["data"] if block["type"] == "document" else block["text"]
    return dict(json.loads(data))


def sent_payload(request: httpx2.Request) -> dict[str, Any]:
    return payload_of(json.loads(request.content))


def note_alias(request: httpx2.Request, title: str) -> str:
    """The batch alias the service gave the candidate note titled ``title``."""
    notes = sent_payload(request)["candidate_notes"]
    for note in notes:
        if note["title"] == title:
            return str(note["id"])
    raise AssertionError(f"{title!r} was not sent: {notes}")


def proposal(
    slide: int, evidence: str, alias: str, confidence: float
) -> dict[str, Any]:
    return {
        "slide_number": slide,
        "evidence_sentence": evidence,
        "target_note": alias,
        "reason": "The slide mentions it.",
        "confidence": confidence,
    }


def answer(
    *items: tuple[int, str, str, float],
) -> Callable[[httpx2.Request], httpx2.Response]:
    """A reply proposing ``(slide, evidence, note title, confidence)`` items."""

    def reply(request: httpx2.Request) -> httpx2.Response:
        proposals = [
            proposal(slide, evidence, note_alias(request, title), confidence)
            for slide, evidence, title, confidence in items
        ]
        return raw_answer(proposals)

    return reply


def raw_answer(proposals: list[dict[str, Any]]) -> httpx2.Response:
    return json_response(message_body(link_reply(proposals)))


@pytest.fixture
def linker(app_ctx: AppContext) -> KnowledgeLinker:
    return KnowledgeLinker(app_ctx)


@pytest.fixture
def notices(app_ctx: AppContext) -> NotificationService:
    return notifications.register(app_ctx)


# --- Track A ------------------------------------------------------------------------


def test_track_a_explicit_link_unique_target_linked(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    slide = f"Compare our runs with [[{CONCEPT}|등온 압축률]] estimates."
    write_deck(app_ctx, [slide])

    result = linker.sync().result

    assert result["written"] == [KNOWLEDGE_PATH]
    assert entries(app_ctx) == [(1, CONCEPT, "explicit_link", None, False)]
    note = knowledge(app_ctx)
    assert note.links == (CONCEPT,)
    assert note.entries[0].evidence_sentence == slide
    links = linker.links_for(SOURCE)
    assert [(link.slide_number, link.target_note) for link in links] == [(1, CONCEPT)]
    assert links[0].candidate_path is None
    assert links[0].source_sha256 == SOURCE_SHA_A


def test_track_a_ambiguous_or_missing_target_not_linked(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    put_file(app_ctx, "17_Systems/Twin.md", "# Twin\n")
    put_file(app_ctx, "35_Sim_Analysis/Twin.md", "# Twin\n")
    write_deck(app_ctx, ["See [[Twin]] and [[No such note]] for details."])

    linker.sync()

    assert knowledge(app_ctx).entries == ()
    assert linker.links_for(SOURCE) == []
    assert candidate_files(app_ctx) == []


def test_track_a_doi_match_is_case_insensitive(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, ["Model from doi 10.15252/EMBR.202256467, figure EV2."])

    linker.sync()

    assert entries(app_ctx) == [(1, "@chernyaeva2023apoe", "direct_quote", None, False)]


def test_track_a_long_title_matched_and_names_import_without_human_note(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    put_long_title_import(app_ctx)
    write_deck(
        app_ctx,
        [
            "Following\nconvergence of the RADIUS of gyration in long protein complex "
            "runs we check our two force fields."
        ],
    )

    linker.sync()

    note = knowledge(app_ctx)
    assert [(e.target_note, e.link_method) for e in note.entries] == [
        (LONG_TITLE_IMPORT, "direct_quote")
    ]
    assert note.entries[0].evidence_sentence.startswith("convergence of the RADIUS")


def test_track_a_short_title_not_matched(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    put_file(
        app_ctx,
        "40_Literature/@kim2023box.import.md",
        '---\ntype: literature_import\ncitekey: "kim2023box"\n'
        'title: "Box volume"\nstatus: "imported"\n---\n# Box volume\n',
    )
    write_deck(app_ctx, ["Box volume everywhere in this run."])

    linker.sync()

    assert knowledge(app_ctx).entries == ()


def test_track_a_title_broken_over_two_lines_starts_at_first_line(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    put_long_title_import(app_ctx)
    first = "Ref: Convergence of the radius of gyration in"
    write_deck(
        app_ctx,
        [f"Intro line\n{first}\nlong protein complex runs\nOutro"],
    )

    linker.sync()

    [entry] = knowledge(app_ctx).entries
    assert (entry.target_note, entry.evidence_sentence) == (LONG_TITLE_IMPORT, first)


def test_track_a_title_in_five_thousand_line_slide_links_quickly() -> None:
    title = "Comparison of simple potential functions for simulating liquid water"
    reference = f"Ref: Jorgensen et al., {title}"
    rows = "\n".join(f"row {i} | a | b" for i in range(LONG_SLIDE_LINES))
    note = parse_import_note(
        build_import_note(
            import_note(
                [f"{rows}\n{reference}"],
                content_hash=CONTENT_A,
                source_sha=SOURCE_SHA_A,
            )
        )
    )
    deck = Deck(IMPORT_PATH, "0" * 64, note)
    literature = [
        LiteratureEntry("jorgensen1983", "@jorgensen1983.import", "", title_key(title))
    ]

    started = time.perf_counter()
    links = track_a_links(deck, literature, lambda name: None)
    elapsed = time.perf_counter() - started

    assert [(link.target_note, link.link_method) for link in links] == [
        ("@jorgensen1983.import", "direct_quote")
    ]
    assert links[0].evidence_sentence == reference
    assert elapsed < LONG_SLIDE_BUDGET_S


# --- unlink -------------------------------------------------------------------------


def test_unlink_record_removes_auto_link_without_deleting_files(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [f"Compare with [[{CONCEPT}]] results."])
    linker.sync()

    created = linker.unlink(
        IMPORT_PATH, 1, CONCEPT, origin_detail="api:approvals.unlink"
    )
    linker.sync(SOURCE)

    assert created.record.decision == "rejected"
    assert created.record.link_method == "explicit_link"
    assert created.record.reason == ""
    assert created.record.confidence is None
    assert created.stamped is False
    assert "generated_by" not in disk(app_ctx, created.path)
    assert knowledge(app_ctx).entries == ()
    assert linker.links_for(SOURCE) == []
    assert (vault(app_ctx) / IMPORT_PATH).is_file()
    assert (vault(app_ctx) / KNOWLEDGE_PATH).is_file()
    assert candidate_files(app_ctx) == [created.path]


def test_unlink_of_missing_auto_link_or_deck_raises(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [f"Compare with [[{CONCEPT}]] results."])
    linker.unlink(IMPORT_PATH, 1, CONCEPT, origin_detail="api:approvals.unlink")

    with pytest.raises(AutoLinkNotFoundError):
        linker.unlink(IMPORT_PATH, 1, CONCEPT, origin_detail="api:approvals.unlink")
    with pytest.raises(DeckNotFoundError):
        linker.unlink(
            "30_Analysis/PPT_Imports/none.import.md",
            1,
            CONCEPT,
            origin_detail="api:approvals.unlink",
        )


def test_unlink_then_reapprove_yields_single_link(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [f"Compare with [[{CONCEPT}]] results."])
    created = linker.unlink(
        IMPORT_PATH,
        1,
        CONCEPT_PATH,
        origin_detail="api:approvals.unlink",
    )

    set_decision(app_ctx, created.path, "approved")
    linker.sync(SOURCE)

    assert entries(app_ctx) == [(1, CONCEPT, "explicit_link", created.name, False)]
    assert [link.candidate_path for link in linker.links_for(SOURCE)] == [created.path]


# --- Track B ------------------------------------------------------------------------


def test_track_b_without_key_marks_disabled_and_calls_nothing(
    app_ctx: AppContext, linker: KnowledgeLinker, notices: NotificationService
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert report.result == {"track_b": "disabled", "created": 0}
    assert knowledge(app_ctx).track_b_status == "disabled"
    assert candidate_files(app_ctx) == []
    assert notices.open_count() == 0


def test_track_b_candidate_created_pending_by_llm_origin(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    transport = FakeClaudeTransport([answer((1, VOLUME_SLIDE, CONCEPT, 0.8))])
    enable_claude(app_ctx, transport)
    write_deck(app_ctx, [VOLUME_SLIDE])

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    assert report.result == {"track_b": "done", "created": 1}
    assert transport.request_count == 1
    [path] = candidate_files(app_ctx)
    record = read_candidate(disk(app_ctx, path))
    assert record.decision == "pending"
    assert record.link_method == "llm_inferred"
    assert record.target_note == CONCEPT
    assert record.slide_hash == slide_hash(VOLUME_SLIDE)
    assert parse_note(disk(app_ctx, path)).values()["generated_by"] == TRACK_B_DETAIL
    assert app_ctx.audit is not None
    [created] = [r for r in app_ctx.audit.tail(result="allowed") if r.path == path]
    assert (created.origin, created.origin_detail, created.op) == (
        "agent",
        TRACK_B_DETAIL,
        "create",
    )
    note = knowledge(app_ctx)
    assert (note.track_b_status, note.track_b_content_hash) == ("done", CONTENT_A)
    assert note.entries == ()


def test_track_b_request_carries_retrieved_notes_not_names(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    transport = FakeClaudeTransport([raw_answer([])])
    enable_claude(app_ctx, transport)
    write_deck(app_ctx, ["등온 압축률은 상자 부피의 요동으로 구한다.", "short"])

    linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    payload = payload_of(transport.sent_json())
    assert [slide["slide_number"] for slide in payload["slides"]] == [1]
    assert CONCEPT in {note["title"] for note in payload["candidate_notes"]}
    assert all(
        set(note) == {"id", "type", "title", "summary"}
        for note in payload["candidate_notes"]
    )


def test_track_b_rejected_candidate_not_recreated(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    rejected = add_candidate(
        app_ctx,
        candidate(1, "Box volume fluctuations of the NPT run", CONCEPT),
        decision="rejected",
    )
    transport = FakeClaudeTransport(
        [answer((1, "give the isothermal compressibility.", CONCEPT, 0.9))]
    )
    enable_claude(app_ctx, transport)

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert report.result == {"track_b": "done", "created": 0}
    assert candidate_files(app_ctx) == [rejected]
    assert read_candidate(disk(app_ctx, rejected)).decision == "rejected"


def test_track_b_refused_batch_raises_notification_and_marks_incomplete(
    app_ctx: AppContext, linker: KnowledgeLinker, notices: NotificationService
) -> None:
    transport = FakeClaudeTransport(
        [message_response(None, "refusal", stop_details=refusal_details())]
    )
    enable_claude(app_ctx, transport)
    write_deck(app_ctx, [VOLUME_SLIDE])

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    assert report.result == {"track_b": "incomplete", "created": 0}
    assert knowledge(app_ctx).track_b_status == "incomplete"
    [notice] = notices.list()
    assert (notice.type, notice.path) == ("track_b_incomplete", IMPORT_PATH)
    assert candidate_files(app_ctx) == []


def test_track_b_success_after_incomplete_resolves_notification(
    app_ctx: AppContext, linker: KnowledgeLinker, notices: NotificationService
) -> None:
    transport = FakeClaudeTransport(
        [
            message_response(None, "refusal", stop_details=refusal_details()),
            raw_answer([]),
        ]
    )
    enable_claude(app_ctx, transport)
    write_deck(app_ctx, [VOLUME_SLIDE])
    linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert report.result["track_b"] == "done"
    assert notices.open_count() == 0


def test_candidate_file_contains_no_wikilink(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    transport = FakeClaudeTransport([answer((1, VOLUME_SLIDE, CONCEPT, 0.7))])
    enable_claude(app_ctx, transport)
    write_deck(app_ctx, [VOLUME_SLIDE])

    linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    [path] = candidate_files(app_ctx)
    body = parse_note(disk(app_ctx, path)).body
    assert "[[" not in body
    assert f"- 대상: `{CONCEPT}`" in body
    assert app_ctx.indexer is not None
    assert app_ctx.indexer.links_of(path).outlinks == []
    backlinks = app_ctx.indexer.links_of(CONCEPT_PATH).backlinks
    assert path not in {link.path for link in backlinks}


VERIFICATION_BREAKERS: Final = {
    "unknown_slide": {"slide_number": 9, "evidence_sentence": VOLUME_SLIDE},
    "target_not_in_set": {"target_note": "N12"},
    "evidence_empty": {"evidence_sentence": "  "},
    "evidence_too_short": {"evidence_sentence": "Box"},
    "evidence_not_found": {"evidence_sentence": "The complex falls apart at 10 ns."},
    "confidence_out_of_range": {"confidence": 1.5},
}


@pytest.mark.parametrize("rule", sorted(VERIFICATION_BREAKERS))
def test_track_b_answer_breaking_a_verification_rule_writes_nothing(
    app_ctx: AppContext, linker: KnowledgeLinker, rule: str
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])

    def reply(request: httpx2.Request) -> httpx2.Response:
        proposal: dict[str, Any] = {
            "slide_number": 1,
            "evidence_sentence": VOLUME_SLIDE,
            "target_note": note_alias(request, CONCEPT),
            "reason": "x",
            "confidence": 0.9,
        }
        proposal.update(VERIFICATION_BREAKERS[rule])
        return raw_answer([proposal])

    enable_claude(app_ctx, FakeClaudeTransport([reply]))
    head = commit_count(vault(app_ctx))

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    assert report.result == {"track_b": "done", "created": 0}
    assert candidate_files(app_ctx) == []
    assert app_ctx.audit is not None
    assert not [r for r in app_ctx.audit.tail() if r.origin_detail == TRACK_B_DETAIL]
    assert commit_count(vault(app_ctx)) <= head + 2  # knowledge note only


def test_track_b_duplicate_and_over_limit_answers_keep_only_the_best(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    slide = (
        "Isothermal compressibility and the radius of gyration and the RMSD and "
        "the heat capacity from fluctuations of the apoE2 FH complex runs."
    )
    write_deck(app_ctx, [slide])

    def reply(request: httpx2.Request) -> httpx2.Response:
        notes = sent_payload(request)["candidate_notes"]
        assert len(notes) >= 4
        proposals = [
            {
                "slide_number": 1,
                "evidence_sentence": slide,
                "target_note": note["id"],
                "reason": "x",
                "confidence": 0.9 - index / 10,
            }
            for index, note in enumerate(notes[:4])
        ]
        duplicate = dict(proposals[0], confidence=0.1)
        return raw_answer([*proposals, duplicate])

    enable_claude(app_ctx, FakeClaudeTransport([reply]))

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    assert report.result == {"track_b": "done", "created": 3}
    confidences = sorted(
        read_candidate(disk(app_ctx, path)).confidence or 0.0
        for path in candidate_files(app_ctx)
    )
    assert confidences == pytest.approx([0.7, 0.8, 0.9])


def test_track_b_cannot_change_a_decision_or_another_note(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    approved = add_candidate(
        app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT), decision="approved"
    )
    before = disk(app_ctx, approved)
    concept_before = disk(app_ctx, CONCEPT_PATH)

    def reply(request: httpx2.Request) -> httpx2.Response:
        notes = sent_payload(request)["candidate_notes"]
        other = next(note["id"] for note in notes if note["title"] != CONCEPT)
        proposals = [
            proposal(1, VOLUME_SLIDE, note_alias(request, CONCEPT), 0.95),
            proposal(1, "fluctuations of the NPT run give", other, 0.5),
        ]
        return raw_answer(proposals)

    enable_claude(app_ctx, FakeClaudeTransport([reply]))

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    assert report.result["created"] == 1
    assert disk(app_ctx, approved) == before
    assert disk(app_ctx, CONCEPT_PATH) == concept_before
    assert app_ctx.audit is not None
    model_writes = [
        r for r in app_ctx.audit.tail() if r.origin_detail == TRACK_B_DETAIL
    ]
    assert model_writes
    assert all(r.op in ("create", None) for r in model_writes)
    assert all(r.path is None or r.path.startswith(REVIEW_FOLDER) for r in model_writes)
    assert read_candidate(disk(app_ctx, approved)).decision == "approved"


def test_track_b_revives_invalidated_pending_candidate_with_same_name(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE, "Second slide text that stays."])
    path = add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT))
    changed = "Different words on slide one, still about water models."
    write_deck(
        app_ctx,
        [changed, "Second slide text that stays."],
        content_hash=CONTENT_B,
        source_sha=SOURCE_SHA_B,
    )
    linker.sync()
    assert read_candidate(disk(app_ctx, path)).invalidated is True
    write_deck(app_ctx, [VOLUME_SLIDE, "Second slide text that stays."])
    enable_claude(
        app_ctx,
        FakeClaudeTransport([answer((1, VOLUME_SLIDE, CONCEPT, 0.8))]),
    )

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    record = read_candidate(disk(app_ctx, path))
    assert report.result["created"] == 0
    assert record.invalidated is False
    assert record.slide_hash == slide_hash(VOLUME_SLIDE)
    assert candidate_files(app_ctx) == [path]


# --- sync ---------------------------------------------------------------------------


def test_sync_approved_candidate_appears_in_knowledge_note(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    path = add_candidate(
        app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT), decision="approved"
    )

    linker.sync()

    name = path.rsplit("/", 1)[-1].removesuffix(".md")
    assert entries(app_ctx) == [(1, CONCEPT, "llm_inferred", name, False)]
    assert knowledge(app_ctx).links == (CONCEPT,)
    assert "- 연결 방식: llm_inferred `" in disk(app_ctx, KNOWLEDGE_PATH)


def test_sync_pending_and_rejected_candidates_are_not_applied(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT))
    add_candidate(
        app_ctx,
        candidate(1, "NPT run give the", RG_CONCEPT),
        decision="rejected",
    )

    linker.sync()

    assert knowledge(app_ctx).entries == ()


def test_sync_approved_then_rejected_removes_link_next_cycle(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    path = add_candidate(
        app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT), decision="approved"
    )
    linker.sync()
    assert len(knowledge(app_ctx).entries) == 1

    set_decision(app_ctx, path, "rejected")
    linker.sync()

    assert knowledge(app_ctx).entries == ()
    assert (vault(app_ctx) / path).is_file()


def test_sync_changed_slide_invalidates_only_its_pending_candidates(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE, RG_SLIDE])
    first = add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT))
    second = add_candidate(app_ctx, candidate(2, RG_SLIDE, RG_CONCEPT, text=RG_SLIDE))
    approved = add_candidate(
        app_ctx,
        candidate(1, "NPT run give the", CP_CONCEPT),
        decision="approved",
    )
    linker.sync()

    write_deck(
        app_ctx,
        ["A rewritten first slide about thermostats.", RG_SLIDE],
        content_hash=CONTENT_B,
        source_sha=SOURCE_SHA_B,
    )
    result = linker.sync().result

    assert result["invalidated"] == 1
    assert read_candidate(disk(app_ctx, first)).invalidated is True
    assert read_candidate(disk(app_ctx, second)).invalidated is False
    approved_record = read_candidate(disk(app_ctx, approved))
    assert (approved_record.decision, approved_record.invalidated) == (
        "approved",
        False,
    )
    assert entries(app_ctx) == [
        (
            1,
            CP_CONCEPT,
            "llm_inferred",
            approved.rsplit("/", 1)[-1].removesuffix(".md"),
            True,
        )
    ]
    assert "- 상태: 근거 슬라이드가 바뀜" in disk(app_ctx, KNOWLEDGE_PATH)
    assert knowledge(app_ctx).content_hash == CONTENT_B


def test_sync_restored_slide_clears_invalidated(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    path = add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT))
    write_deck(app_ctx, ["Other words."], content_hash=CONTENT_B)
    linker.sync()
    write_deck(app_ctx, [VOLUME_SLIDE])

    linker.sync()

    assert read_candidate(disk(app_ctx, path)).invalidated is False


def test_sync_unchanged_inputs_writes_nothing_and_commits_nothing(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [f"Compare with [[{CONCEPT}]] results."])
    linker.sync()
    linker.sync()
    head = commit_count(vault(app_ctx))
    before = disk(app_ctx, KNOWLEDGE_PATH)

    report = linker.sync()

    assert report.result["written"] == []
    assert report.batch_ids == ()
    assert disk(app_ctx, KNOWLEDGE_PATH) == before
    assert commit_count(vault(app_ctx)) == head


def test_sync_edited_knowledge_note_not_overwritten(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    linker.sync()
    edited = disk(app_ctx, KNOWLEDGE_PATH) + "\nMy own remark.\n"
    assert app_ctx.writer is not None
    with app_ctx.writer.batch(WriteOrigin.HUMAN_EDIT, "api:notes.save", "s") as batch:
        batch.overwrite(
            KNOWLEDGE_PATH, edited, if_match=sha_of(app_ctx, KNOWLEDGE_PATH)
        )
    add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT), decision="approved")

    report = linker.sync()

    assert disk(app_ctx, KNOWLEDGE_PATH) == edited
    assert report.result["written"] == []
    assert app_ctx.vault_state.pending.get_for_path(KNOWLEDGE_PATH) is not None


def test_forged_duplicate_decision_key_is_not_applied(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    record = candidate(1, VOLUME_SLIDE, CONCEPT)
    text = serialise_candidate(record, deck_name=DECK).replace(
        "decision: pending\n", "decision: pending\ndecision: approved\n", 1
    )
    put_file(app_ctx, f"{REVIEW_FOLDER}/forged.md", text)

    linker.sync()

    assert knowledge(app_ctx).entries == ()


def test_sync_knowledge_note_exists_for_deck_without_links(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, ["Nothing to link here."])

    linker.sync()

    note = knowledge(app_ctx)
    assert (note.title, note.source_path, note.track_b_status) == (
        DECK,
        SOURCE,
        "not_run",
    )
    assert note.import_note == f"{DECK}.import"
    generated_by = parse_note(disk(app_ctx, KNOWLEDGE_PATH)).values()["generated_by"]
    assert generated_by == "worker:knowledge_linker"


def test_sync_keeps_track_b_status_of_existing_knowledge_note(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)
    add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT), decision="approved")

    linker.sync()

    note = knowledge(app_ctx)
    assert note.track_b_status == "disabled"
    assert len(note.entries) == 1


@pytest.mark.parametrize(
    "copy_path",
    [
        KNOWLEDGE_PATH.replace(".knowledge.md", ".knowledge 1.md"),
        f"00_Inbox/{DECK}.knowledge.md",
    ],
    ids=["obsidian_copy_in_folder", "copy_outside_folder"],
)
def test_sync_with_copied_knowledge_note_writes_original(
    app_ctx: AppContext, linker: KnowledgeLinker, copy_path: str
) -> None:
    write_deck(app_ctx, [f"Compare with [[{CONCEPT}]] results."])
    linker.sync()
    copied = disk(app_ctx, KNOWLEDGE_PATH)
    put_file(app_ctx, copy_path, copied)
    write_deck(
        app_ctx,
        [f"Compare with [[{CONCEPT}]] results.", RG_SLIDE],
        content_hash=CONTENT_B,
        source_sha=SOURCE_SHA_B,
    )

    report = linker.sync()

    assert report.result["written"] == [KNOWLEDGE_PATH]
    assert knowledge(app_ctx).content_hash == CONTENT_B
    assert disk(app_ctx, copy_path) == copied


def test_sync_after_unrelated_note_created_opens_no_batch(
    app_ctx: AppContext, linker: KnowledgeLinker, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_deck(app_ctx, [f"Compare with [[{CONCEPT}]] results.", RG_SLIDE])
    add_candidate(app_ctx, candidate(1, "Compare with", CP_CONCEPT))
    linker.sync()
    linker.sync()
    git_calls: list[Sequence[str]] = []
    run_tool = git_manager.run_tool

    def counting_run_tool(
        argv: Sequence[str],
        *,
        stdin: bytes | None = None,
        timeout_s: float,
        extra_env: Mapping[str, str] | None = None,
    ) -> ToolResult:
        git_calls.append(argv)
        return run_tool(argv, stdin=stdin, timeout_s=timeout_s, extra_env=extra_env)

    monkeypatch.setattr(git_manager, "run_tool", counting_run_tool)
    put_file(app_ctx, "00_Inbox/shopping list.md", "milk\n")

    report = linker.sync()

    assert report.result["written"] == []
    assert report.batch_ids == ()
    assert git_calls == []


def test_sync_with_unreadable_candidate_skips_it_and_does_not_fail(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads files whatever their mode")
    write_deck(app_ctx, [VOLUME_SLIDE])
    path = add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT))
    linker.sync()
    locked = vault(app_ctx) / path
    locked.chmod(0)
    try:
        report = linker.sync(SOURCE)
        links = linker.links_for(SOURCE)
    finally:
        locked.chmod(0o644)

    assert report.result == {"decks": 1, "written": [], "invalidated": 0}
    assert links == []


# --- index subscription (03 1.1) ----------------------------------------------------

EDITOR_DETAIL: Final = "api:notes.save"
IMMEDIATE_SYNC: Final = Job("knowledge_sync", "", WriteOrigin.AGENT)


@pytest.fixture
def sync_requests(monkeypatch: pytest.MonkeyPatch) -> list[Job]:
    """The jobs the linker's index subscription queues, recorded instead."""
    requests: list[Job] = []

    def record(ctx: AppContext, job: Job) -> None:
        requests.append(job)

    monkeypatch.setattr(knowledge_linker_module, "submit_job", record)
    return requests


def editor_patch(ctx: AppContext, path: str, changes: Mapping[str, str]) -> None:
    """A frontmatter change a person saves in the editor (``human_edit``)."""
    assert ctx.writer is not None
    with ctx.writer.batch(WriteOrigin.HUMAN_EDIT, EDITOR_DETAIL, "save") as batch:
        batch.patch_frontmatter(path, changes, if_match=sha_of(ctx, path))


def test_editor_decision_on_candidate_queues_immediate_sync(
    app_ctx: AppContext, linker: KnowledgeLinker, sync_requests: list[Job]
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    path = add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT))
    assert sync_requests == []

    editor_patch(app_ctx, path, {"decision": "approved"})

    assert sync_requests == [IMMEDIATE_SYNC]


def test_editor_save_of_import_note_queues_immediate_sync(
    app_ctx: AppContext, linker: KnowledgeLinker, sync_requests: list[Job]
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])

    editor_patch(app_ctx, IMPORT_PATH, {"target": f"[[{CONCEPT}]]"})

    assert sync_requests == [IMMEDIATE_SYNC]


def test_outside_edit_of_candidate_queues_immediate_sync(
    app_ctx: AppContext, linker: KnowledgeLinker, sync_requests: list[Job]
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])
    path = add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT))

    put_file(app_ctx, path, disk(app_ctx, path).replace("pending", "rejected", 1))

    assert sync_requests == [IMMEDIATE_SYNC]


def test_linker_own_writes_after_editor_decision_queue_no_further_sync(
    app_ctx: AppContext, linker: KnowledgeLinker, sync_requests: list[Job]
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE, RG_SLIDE])
    approved = add_candidate(app_ctx, candidate(1, VOLUME_SLIDE, CONCEPT))
    stale = add_candidate(app_ctx, candidate(2, RG_SLIDE, RG_CONCEPT, text="old text"))
    editor_patch(app_ctx, approved, {"decision": "approved"})
    assert sync_requests == [IMMEDIATE_SYNC]

    first = linker.sync()
    second = linker.sync()

    assert first.result["written"] == [KNOWLEDGE_PATH]
    assert first.result["invalidated"] == 1
    assert read_candidate(disk(app_ctx, stale)).invalidated is True
    assert second.batch_ids == ()
    assert sync_requests == [IMMEDIATE_SYNC]


# --- worker contract ----------------------------------------------------------------


def test_worker_runs_sync_and_track_b_jobs(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [VOLUME_SLIDE])

    sync = linker.run(
        Job("knowledge_sync", SOURCE, WriteOrigin.HUMAN_TRIGGERED), _context()
    )
    track_b = linker.run(
        Job("track_b", SOURCE, WriteOrigin.HUMAN_TRIGGERED), _context()
    )

    assert sync.state == "succeeded"
    assert sync.result is not None and sync.result["written"] == [KNOWLEDGE_PATH]
    assert track_b.result == {"track_b": "disabled", "created": 0}
    assert linker.on_tick(_tick())[0].kind == "knowledge_sync"


def test_track_b_job_for_unknown_deck_fails_with_deck_not_found(
    linker: KnowledgeLinker,
) -> None:
    outcome = linker.run(Job("track_b", "none.pptx", WriteOrigin.AGENT), _context())

    assert outcome.state == "failed"
    assert outcome.error is not None and outcome.error.code == "deck_not_found"


def test_install_registers_the_linker_with_the_supervisor(app_ctx: AppContext) -> None:
    supervisor.install(app_ctx)
    install(app_ctx)

    sup = app_ctx.services.get(supervisor.SUPERVISOR)
    assert app_ctx.services.get(KNOWLEDGE_LINKER).name == "knowledge_linker"
    assert {status.name for status in sup.status()} == {"knowledge_linker"}


def _context() -> JobContext:
    def refuse(job: Job) -> JobHandle:
        raise AssertionError(f"unexpected follow-up job {job}")

    return JobContext("job", refuse, threading.Event())


def _tick() -> Tick:
    return Tick(0, now_local())
