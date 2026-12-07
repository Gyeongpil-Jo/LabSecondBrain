"""Rollback holds and the knowledge linker (docs 02 7.4, 03 1.2, 03 5.4-5.5).

Agent work skips a path under a rollback hold and does not fail; one held
knowledge note or candidate never stops the other decks or candidates. A
person's Track B run writes as ``human_triggered`` and so releases the hold.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Final

import pytest

from backend.app_context import AppContext
from backend.core.guardrails import WriteOrigin
from backend.core.ppt_format import (
    build_import_note,
    candidate_name,
    serialise_candidate,
)
from backend.core.vault_writer import VaultWriter
from backend.tests.claude_fakes import FakeClaudeTransport
from backend.tests.test_knowledge_linker import (
    CONTENT_B,
    DECK,
    IMPORT_PATH,
    KNOWLEDGE_PATH,
    PPT_WATCHER,
    REVIEW_FOLDER,
    SOURCE,
    SOURCE_SHA_B,
    TRACK_B_DETAIL,
    answer,
    candidate,
    candidate_files,
    enable_claude,
    import_note,
    knowledge,
    vault,
    write_deck,
)
from backend.workers.knowledge_linker import KnowledgeLinker

SECOND_PROJECT: Final = "apoE-FH"
SECOND_DECK: Final = "zz second"
SECOND_SOURCE: Final = f"{SECOND_PROJECT}/{SECOND_DECK}.pptx"
SECOND_IMPORT: Final = (
    f"30_Analysis/PPT_Imports/{SECOND_PROJECT}/_Unassigned/{SECOND_DECK}.import.md"
)
SECOND_KNOWLEDGE: Final = f"30_Analysis/PPT_Knowledge/{SECOND_DECK}.knowledge.md"
TARGET: Final = "RMSD"
"""A seeded concept note of the sample vault (50_Concepts/RMSD.md)."""
RMSD_SLIDE: Final = "Backbone RMSD of the FH domain keeps rising until the run ends."
RG_SLIDE: Final = "Radius of gyration stays flat for both force fields."
LINKED_SLIDE: Final = "Compare our drift with [[RMSD|골격 RMSD]] estimates."


@pytest.fixture
def linker(app_ctx: AppContext) -> KnowledgeLinker:
    return KnowledgeLinker(app_ctx)


def writer_of(ctx: AppContext) -> VaultWriter:
    assert ctx.writer is not None
    return ctx.writer


def write_second_deck(ctx: AppContext) -> None:
    """A second deck whose knowledge note sorts after the first one."""
    note = import_note([RMSD_SLIDE], content_hash="c" * 64, source_sha="3" * 64)
    frontmatter = replace(
        note.frontmatter,
        source_path=SECOND_SOURCE,
        title=SECOND_DECK,
        project=SECOND_PROJECT,
    )
    note = replace(note, frontmatter=frontmatter, deck_name=SECOND_DECK)
    with writer_of(ctx).batch(WriteOrigin.AGENT, PPT_WATCHER, "import ppt") as batch:
        batch.write_generated(SECOND_IMPORT, build_import_note(note))


def hold_knowledge_note(ctx: AppContext, linker: KnowledgeLinker) -> None:
    """Sync once, then roll the sync batch back as ``POST /api/git/rollback`` does."""
    write_deck(ctx, [LINKED_SLIDE])
    report = linker.sync()
    [batch_id] = report.batch_ids
    reverted = writer_of(ctx).rollback(batch_id).reverted
    assert KNOWLEDGE_PATH in reverted
    assert writer_of(ctx).is_held(KNOWLEDGE_PATH)
    assert not (vault(ctx) / KNOWLEDGE_PATH).exists()


def test_sync_held_knowledge_note_skips_deck_and_syncs_others(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    hold_knowledge_note(app_ctx, linker)
    write_second_deck(app_ctx)

    first = linker.sync()
    again = linker.sync()

    assert first.result["written"] == [SECOND_KNOWLEDGE]
    assert again.result["written"] == []
    assert (vault(app_ctx) / SECOND_KNOWLEDGE).is_file()
    assert not (vault(app_ctx) / KNOWLEDGE_PATH).exists()
    assert writer_of(app_ctx).is_held(KNOWLEDGE_PATH)


def test_sync_of_named_held_deck_writes_nothing_and_raises_nothing(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    hold_knowledge_note(app_ctx, linker)

    report = linker.sync(SOURCE)

    assert report.result["written"] == []
    assert report.batch_ids == ()
    assert writer_of(app_ctx).is_held(KNOWLEDGE_PATH)


def test_track_b_with_held_knowledge_note_does_not_fail(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    hold_knowledge_note(app_ctx, linker)

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert report.result == {"track_b": "disabled", "created": 0}
    assert knowledge(app_ctx).track_b_status == "disabled"
    assert not writer_of(app_ctx).is_held(KNOWLEDGE_PATH)


def test_agent_track_b_with_held_knowledge_note_keeps_hold(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    hold_knowledge_note(app_ctx, linker)

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    assert report.result == {"track_b": "disabled", "created": 0}
    assert report.batch_ids == ()
    assert not (vault(app_ctx) / KNOWLEDGE_PATH).exists()
    assert writer_of(app_ctx).is_held(KNOWLEDGE_PATH)


def test_track_b_agent_run_skips_rolled_back_candidate_and_writes_others(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    both = answer((1, RMSD_SLIDE, TARGET, 0.8), (2, RG_SLIDE, TARGET, 0.7))
    transport = FakeClaudeTransport([answer((1, RMSD_SLIDE, TARGET, 0.8)), both])
    enable_claude(app_ctx, transport)
    write_deck(app_ctx, [RMSD_SLIDE])
    first = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)
    [held] = candidate_files(app_ctx)
    writer_of(app_ctx).rollback(first.batch_ids[0])
    assert writer_of(app_ctx).is_held(held)
    write_deck(
        app_ctx,
        [RMSD_SLIDE, RG_SLIDE],
        content_hash=CONTENT_B,
        source_sha=SOURCE_SHA_B,
    )

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)

    assert report.result == {"track_b": "done", "created": 1}
    [created] = candidate_files(app_ctx)
    assert created != held
    assert " s02 " in created
    assert writer_of(app_ctx).is_held(held)
    note = knowledge(app_ctx)
    assert (note.track_b_status, note.track_b_content_hash) == ("done", CONTENT_B)


def test_track_b_human_run_recreates_rolled_back_candidate_and_releases_hold(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    reply = answer((1, RMSD_SLIDE, TARGET, 0.8))
    enable_claude(app_ctx, FakeClaudeTransport([reply, reply]))
    write_deck(app_ctx, [RMSD_SLIDE])
    first = linker.run_track_b(SOURCE, origin=WriteOrigin.AGENT)
    [held] = candidate_files(app_ctx)
    writer_of(app_ctx).rollback(first.batch_ids[0])

    report = linker.run_track_b(SOURCE, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert report.result == {"track_b": "done", "created": 1}
    assert candidate_files(app_ctx) == [held]
    assert not writer_of(app_ctx).is_held(held)


def test_unlink_at_rolled_back_candidate_path_creates_it_and_keeps_hold(
    app_ctx: AppContext, linker: KnowledgeLinker
) -> None:
    write_deck(app_ctx, [LINKED_SLIDE])
    record = candidate(1, LINKED_SLIDE, TARGET, text=LINKED_SLIDE)
    path = f"{REVIEW_FOLDER}/{candidate_name(record, deck_name=DECK)}.md"
    writer = writer_of(app_ctx)
    with writer.batch(WriteOrigin.AGENT, TRACK_B_DETAIL, "suggest") as batch:
        batch.create(path, serialise_candidate(record, deck_name=DECK))
    writer.rollback(batch.id)
    assert writer.is_held(path)
    assert candidate_files(app_ctx) == []

    created = linker.unlink(
        IMPORT_PATH, 1, TARGET, origin_detail="api:approvals.unlink"
    )

    assert created.path == path
    assert created.record.decision == "rejected"
    assert candidate_files(app_ctx) == [path]
    # A person's write is not refused by a hold; only human_triggered frees it.
    assert writer.is_held(path)
