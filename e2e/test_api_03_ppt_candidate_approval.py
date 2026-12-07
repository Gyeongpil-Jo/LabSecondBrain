"""Scenario 3: PPT import, candidate review, approval, sync (docs 07 6.1, API column).

The deck was imported by the first tick (settle wait). Inference candidates need a
Claude call, so the seed vault carries one pending candidate (07 6.3) and this
scenario reviews and approves it.
"""

from __future__ import annotations

import re

import pytest

from e2e.conftest import (
    SAMPLE_DECK_NAME,
    SAMPLE_DECK_SOURCE,
    App,
    Commit,
    expect,
    if_match,
    split_frontmatter,
)

pytestmark = pytest.mark.e2e

PROFILE = "computational-sim"
DECK_TARGET_FOLDER = "apoE-FH/SYS-001"
SLIDE_COUNT = 6
TRACK_A_LINKS = {
    ("RMSD", "explicit_link"),
    ("@chernyaeva2023apoe", "direct_quote"),
}
SEED_CANDIDATE_TARGET = "Isothermal compressibility"
SEED_CANDIDATE_SLIDE = 5
SECTION_HEADING = re.compile(r"^## Slide (\d{2,}) → \[\[([^\]|#]+)\]\]$")
METHOD_LINE = re.compile(r"^- 연결 방식: (\S+)", re.MULTILINE)


def import_note_path(app: App) -> str:
    folder = app.folder(PROFILE, "ppt_imports")
    return f"{folder}/{DECK_TARGET_FOLDER}/{SAMPLE_DECK_NAME}.import.md"


def knowledge_note_path(app: App) -> str:
    folder = app.folder(PROFILE, "ppt_knowledge")
    return f"{folder}/{SAMPLE_DECK_NAME}.knowledge.md"


def knowledge_links(text: str) -> list[tuple[int, str, str]]:
    """``(slide, target, link_method)`` of every section of a knowledge note."""
    body = split_frontmatter(text)[1]
    links: list[tuple[int, str, str]] = []
    for section in re.split(r"(?m)^(?=## Slide )", body):
        heading = SECTION_HEADING.match(section.splitlines()[0]) if section else None
        if heading is None:
            continue
        method = METHOD_LINE.search(section)
        assert method is not None, section
        links.append((int(heading.group(1)), heading.group(2), method.group(1)))
    return links


def test_scenario3_import_note_is_rendered_with_six_pngs_including_hidden(
    settled: App,
) -> None:
    """Scenario 3: the import note has ``slides_rendered: true`` and ``slide-01.png``
    to ``slide-06.png``, hidden slide included (D-16)."""
    note = import_note_path(settled)
    data = settled.vault.frontmatter(note)
    assert data["slides_rendered"] is True
    assert data["slide_count"] == SLIDE_COUNT
    assert data["hidden_slides"], "the sample deck has a hidden slide"
    attachments = settled.folder(PROFILE, "attachments")
    folder = settled.vault.path(f"{attachments}/PPT_Imports/{data['content_hash']}")
    pngs = sorted(path.name for path in folder.iterdir())
    assert pngs == [f"slide-{n:02d}.png" for n in range(1, SLIDE_COUNT + 1)]
    settled.memo.put("deck_content_hash", data["content_hash"])


def test_scenario3_import_commit_holds_note_but_no_git_excluded_png(
    settled: App,
) -> None:
    """Scenario 3: the import batch's ``[agent]`` commit holds the import note and no
    PNG (Git excludes generated attachments, 02 7.3)."""
    prefix = f"[agent] import ppt {SAMPLE_DECK_NAME} "
    commits = [c for c in settled.vault.commits() if c.has_prefix(prefix)]
    assert len(commits) == 1, [c.subject for c in settled.vault.commits()]
    assert import_note_path(settled) in commits[0].files
    assert not [path for path in commits[0].files if path.endswith(".png")]


def test_scenario3_slide_attachment_route_answers_png(settled: App) -> None:
    """Scenario 3: ``GET /api/attachments/slides/{content_hash}/1`` is ``image/png``."""
    content_hash = settled.memo.get("deck_content_hash", str)
    response = settled.api.get(f"/api/attachments/slides/{content_hash}/1")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")


def test_scenario3_knowledge_note_has_two_track_a_links(settled: App) -> None:
    """Scenario 3: the knowledge note has 2 Track A links: ``explicit_link`` to
    ``RMSD`` and ``direct_quote`` to ``@chernyaeva2023apoe``."""
    text = settled.vault.read_text(knowledge_note_path(settled))
    links = knowledge_links(text)
    assert {(target, method) for _, target, method in links} == TRACK_A_LINKS
    assert split_frontmatter(text)[0]["link_count"] == len(TRACK_A_LINKS)


def test_scenario3_rescan_job_writes_nothing_and_commits_nothing(
    settled: App,
) -> None:
    """Scenario 3: after ``POST /api/ppt/rescan``'s job ends there is no vault write
    and no new commit."""
    head = settled.vault.head()
    before = settled.vault.hashes()
    accepted = expect(settled.api.post("/api/ppt/rescan"), 202)
    job = settled.wait_job(accepted["job"]["id"])
    assert job["state"] == "succeeded", job
    assert settled.vault.head() == head
    assert settled.vault.hashes() == before


def test_scenario3_seed_candidate_is_listed_pending_and_valid(settled: App) -> None:
    """Scenario 3: ``GET /api/approvals`` lists the seed candidate (07 6.3) as
    ``pending`` with ``invalidated: false``."""
    body = expect(settled.api.get("/api/approvals"), 200)
    seeds = [
        item
        for item in body["items"]
        if item["target_note"] == SEED_CANDIDATE_TARGET
        and item["slide_number"] == SEED_CANDIDATE_SLIDE
        and item["source_path"] == SAMPLE_DECK_SOURCE
    ]
    assert len(seeds) == 1, body
    seed = seeds[0]
    assert seed["decision"] == "pending"
    assert seed["invalidated"] is False
    assert seed["link_method"] == "llm_inferred"
    settled.memo.put("candidate_path", seed["path"])
    settled.memo.put("candidate_sha256", seed["sha256"])


def test_scenario3_approval_sync_adds_third_link_with_snapshot_and_agent_commits(
    settled: App,
) -> None:
    """Scenario 3: approving through ``POST /api/approvals/decide`` returns a sync job;
    after it the knowledge note has 3 links and there are an ``[agent-snapshot]``
    commit (scenario 1 and 2 files and the candidate's decision) and an ``[agent]``
    commit (the knowledge note)."""
    head = settled.vault.head()
    candidate = settled.memo.get("candidate_path", str)
    decided = expect(
        settled.api.post(
            "/api/approvals/decide",
            json_body={"path": candidate, "decision": "approved"},
            headers=if_match(settled.memo.get("candidate_sha256", str)),
        ),
        200,
    )
    assert decided["candidate"]["decision"] == "approved"
    assert decided["sync"] is not None, decided
    job = settled.wait_job(decided["sync"]["id"])
    assert job["state"] == "succeeded", job

    knowledge = knowledge_note_path(settled)
    links = knowledge_links(settled.vault.read_text(knowledge))
    assert len(links) == len(TRACK_A_LINKS) + 1, links
    assert (SEED_CANDIDATE_SLIDE, SEED_CANDIDATE_TARGET, "llm_inferred") in links

    commits = settled.vault.commits(since=head)
    snapshot_files = {
        path for c in commits if c.has_prefix("[agent-snapshot] ") for path in c.files
    }
    expected_snapshot = {
        settled.memo.get("note1_path", str),
        settled.memo.get("capture_path", str),
        settled.memo.get("unfilled_path", str),
        candidate,
    }
    assert expected_snapshot <= snapshot_files, describe(commits)
    agent = [c for c in commits if c.has_prefix("[agent] ") and knowledge in c.files]
    assert agent, describe(commits)
    candidate_data = settled.vault.frontmatter(candidate)
    assert candidate_data["decision"] == "approved"


def describe(commits: list[Commit]) -> list[tuple[str, tuple[str, ...]]]:
    return [(commit.subject, commit.files) for commit in commits]
