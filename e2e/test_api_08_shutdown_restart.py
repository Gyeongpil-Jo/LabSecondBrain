"""P9: shutdown commit, state volume loss and restart (docs 07 6.2). Runs last but one.

``docker compose down`` right after a save must leave the edit in a ``[human] edits``
commit (02 7.3). Removing the ``lsb_state`` volume and starting again rebuilds the
index from the vault alone and changes no vault file (02 8.2); the note rolled back in
scenario 6 stays on hold (the hold lives in the vault's ``.labsb/``).
"""

from __future__ import annotations

import re

import pytest

from e2e.conftest import (
    COMPOSE_UP_TIMEOUT_S,
    SETTLE_INTERVAL_S,
    SETTLE_TIMEOUT_S,
    App,
    compose,
    compose_logs,
    expect,
    if_match,
    wait_until,
)

pytestmark = pytest.mark.e2e

HUMAN_COMMIT = re.compile(r"^\[human\] edits \(\d+ files?\)$")
ADDED_LINE = "\nP9: 종료 직전에 저장한 줄.\n"
DOWN_TIMEOUT_S = 120.0
TICK_WORKERS = frozenset({"measurement_analyzer", "ppt_watcher", "knowledge_linker"})


def tree_paths(app: App) -> list[str]:
    body = expect(app.api.get("/api/notes/tree"), 200)
    assert body["truncated"] is False
    return sorted(item["path"] for item in body["items"])


def test_p9_down_right_after_a_save_commits_it_as_human_edits(settled: App) -> None:
    """P9: a note saved with ``PUT`` just before ``docker compose down`` is in the last
    commit, ``[human] edits (<n> files)``."""
    path = settled.memo.get("note1_path", str)
    current = expect(settled.api.get("/api/notes/file", params={"path": path}), 200)
    settled.memo.put("p9_tree", tree_paths(settled))
    expect(
        settled.api.put(
            "/api/notes/file",
            params={"path": path},
            json_body={"text": current["text"] + ADDED_LINE},
            headers=if_match(current["sha256"]),
        ),
        200,
    )
    settled.logs_to_save.append(("lsb-e2e-before-restart.log", compose_logs()))
    compose("down", timeout=DOWN_TIMEOUT_S)
    head = settled.vault.commit(settled.vault.head())
    assert HUMAN_COMMIT.match(head.subject), head.subject
    assert path in head.files
    assert settled.vault.status_porcelain() == ""
    settled.memo.put("p9_head", head.sha)
    settled.memo.put("p9_hashes", settled.vault.hashes())


def tick_workers_ran(app: App) -> list[str] | None:
    """The workers that run on every 60 s tick, once each has a ``last_run_at``.

    The vault auditor is left out: it runs on its weekly schedule (03 6.4), and
    today's report already exists, so its first tick does not run it.
    """
    workers = app.api.get("/api/status").json()["workers"]
    ticking = [worker for worker in workers if worker["name"] in TICK_WORKERS]
    if len(ticking) == len(TICK_WORKERS) and all(w["last_run_at"] for w in ticking):
        return [worker["name"] for worker in ticking]
    return None


def test_p9_restart_without_state_volume_rebuilds_index_and_keeps_vault(
    settled: App,
) -> None:
    """P9: with the ``lsb_state`` volume removed, a new start settles, the index is
    built again and the vault's HEAD and every file hash are unchanged."""
    compose("down", "-v", timeout=DOWN_TIMEOUT_S)
    compose("up", "-d", "--wait", timeout=COMPOSE_UP_TIMEOUT_S)
    settled.settle()
    wait_until(
        lambda: tick_workers_ran(settled),
        timeout_s=SETTLE_TIMEOUT_S,
        interval_s=SETTLE_INTERVAL_S,
        what="the first tick of the tick workers after the restart",
    )
    assert tree_paths(settled) == settled.memo.get("p9_tree", list)
    assert settled.vault.head() == settled.memo.get("p9_head", str)
    assert settled.vault.hashes() == settled.memo.get("p9_hashes", dict)


def test_p9_rolled_back_note_stays_on_hold_and_is_not_reanalyzed(
    settled: App,
) -> None:
    """P9: scenario 6's rolled-back note is still ``blocked: "rollback_hold"`` and was
    not analysed again."""
    path = settled.memo.get("measurement_path", str)
    body = expect(
        settled.api.get("/api/measurements/pending", params={"limit": 500}), 200
    )
    items = [item for item in body["items"] if item["path"] == path]
    assert len(items) == 1, body
    assert items[0]["blocked"] == "rollback_hold"
    assert settled.vault.read_bytes(path) == settled.memo.get(
        "measurement_before", bytes
    )
