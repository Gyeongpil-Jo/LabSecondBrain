"""Scenario 1: note writing, Mermaid, wikilinks (docs 07 6.1, API column).

The ``[human]`` commit comes after 10 minutes of idle time (02 7.3), so it is not
awaited; this edit goes into scenario 3's ``[agent-snapshot]`` commit (checked there).
"""

from __future__ import annotations

import pytest

from e2e.conftest import App, expect, if_match, wait_until

pytestmark = pytest.mark.e2e

NOTE_PATH = "00_Inbox/E2E-1 Mermaid 노트.md"
INITIAL_TEXT = "# E2E-1 Mermaid 노트\n"
LINK_TARGETS = {
    "S-261006-01": "10_Samples/S-261006-01.md",
    "Raman 2D band": "50_Concepts/Raman 2D band.md",
}
SAVED_TEXT = (
    "# E2E-1 Mermaid 노트\n"
    "\n"
    "```mermaid\n"
    "flowchart LR\n"
    "  S[S-261006-01] --> R[Raman 2D band]\n"
    "```\n"
    "\n"
    "시료 [[S-261006-01]]에서 [[Raman 2D band]]의 위치를 본다.\n"
)
LINKS_TIMEOUT_S = 30.0
LINKS_INTERVAL_S = 0.5


def test_scenario1_create_then_save_with_if_match_host_bytes_equal_sent_text(
    settled: App,
) -> None:
    """Scenario 1: ``POST /api/notes``, then ``PUT /api/notes/file`` with ``If-Match``
    saves a Mermaid block and two wikilinks; the host file holds the sent bytes."""
    created = expect(
        settled.api.post(
            "/api/notes", json_body={"path": NOTE_PATH, "text": INITIAL_TEXT}
        ),
        201,
    )
    assert created["path"] == NOTE_PATH
    saved = expect(
        settled.api.put(
            "/api/notes/file",
            params={"path": NOTE_PATH},
            json_body={"text": SAVED_TEXT},
            headers=if_match(created["sha256"]),
        ),
        200,
    )
    assert saved["changed"] is True
    assert settled.vault.read_bytes(NOTE_PATH) == SAVED_TEXT.encode("utf-8")
    settled.memo.put("note1_path", NOTE_PATH)
    settled.memo.put("note1_bytes", SAVED_TEXT.encode("utf-8"))
    settled.memo.put("note1_sha256", saved["sha256"])


def test_scenario1_links_route_resolves_both_wikilinks(settled: App) -> None:
    """Scenario 1: ``GET /api/notes/links`` lists both links, each resolved."""

    def resolved() -> dict[str, str | None] | None:
        body = expect(
            settled.api.get("/api/notes/links", params={"path": NOTE_PATH}), 200
        )
        found = {item["name"]: item["path"] for item in body["outlinks"]}
        return found if set(LINK_TARGETS) <= set(found) else None

    found = wait_until(
        resolved,
        timeout_s=LINKS_TIMEOUT_S,
        interval_s=LINKS_INTERVAL_S,
        what="both outlinks in the index",
    )
    assert {name: found[name] for name in LINK_TARGETS} == LINK_TARGETS


def test_scenario1_audit_log_has_allowed_human_edit_record(settled: App) -> None:
    """Scenario 1: the audit log has an ``allowed`` ``human_edit`` record."""
    sha = settled.memo.get("note1_sha256", str)
    records = [
        record
        for record in settled.vault.audit_records()
        if record["path"] == NOTE_PATH
        and record["result"] == "allowed"
        and record["origin"] == "human_edit"
    ]
    assert any(record["after_sha256"] == sha for record in records), records
