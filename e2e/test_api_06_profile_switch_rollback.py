"""Scenario 6: profile switches and a Git rollback (docs 07 6.1, API column).

Scenario 5 made the first switch (to ``device-lineage-eln``); this file goes through
``computational-sim`` back to ``evidence-lab`` and rolls back scenario 4's batch.
"""

from __future__ import annotations

import pytest

from e2e.conftest import (
    App,
    ProfileLists,
    expect,
    profile_lists,
    switch_profile,
    wait_until,
)

pytestmark = pytest.mark.e2e

EVIDENCE = "evidence-lab"
DEVICE = "device-lineage-eln"
SIM = "computational-sim"
COMMON_ENTITIES = {"literature_import", "literature", "concept", "project"}
HOLD_TIMEOUT_S = 90.0
HOLD_INTERVAL_S = 1.0


def test_scenario6_switch_to_computational_sim_changes_only_the_seed_raw_run(
    settled: App,
) -> None:
    """Scenario 6 (second switch): no file gone or moved; the only changed hash is the
    seed raw run of ``computational-sim``; templates and presets change."""
    switch = switch_profile(settled, SIM)
    assert switch.response["active"] == SIM
    assert len(switch.awaiting_analysis) == 1, switch.awaiting_analysis
    assert switch.removed == set()
    assert switch.added == set()
    assert switch.changed == set(switch.awaiting_analysis)
    data = settled.vault.frontmatter(switch.awaiting_analysis[0])
    assert data["status"] == "processed", data
    lists = profile_lists(settled)
    settled.memo.put(f"lists:{SIM}", lists)
    previous = settled.memo.get(f"lists:{DEVICE}", ProfileLists)
    assert lists.entity_types != previous.entity_types
    assert lists.preset_ids != previous.preset_ids


def test_scenario6_switch_back_to_evidence_lab_changes_no_file(settled: App) -> None:
    """Scenario 6 (third switch): back on ``evidence-lab`` no file is gone, moved or
    changed; templates and presets are evidence-lab's again."""
    switch = switch_profile(settled, EVIDENCE)
    assert switch.response["active"] == EVIDENCE
    assert switch.removed == set()
    assert switch.added == set()
    assert switch.changed == set()
    lists = profile_lists(settled)
    previous = settled.memo.get(f"lists:{SIM}", ProfileLists)
    assert lists.entity_types != previous.entity_types
    assert lists.preset_ids != previous.preset_ids
    assert lists == settled.memo.get(f"lists:{EVIDENCE}", ProfileLists)


@pytest.mark.parametrize("profile_id", [EVIDENCE, DEVICE, SIM])
def test_scenario6_every_profile_lists_literature_concept_project_templates(
    settled: App, profile_id: str
) -> None:
    """Scenario 6: every profile's ``GET /api/templates`` has the literature, concept
    and project templates (D-06)."""
    lists = settled.memo.get(f"lists:{profile_id}", ProfileLists)
    assert lists.profile_id == profile_id
    assert lists.entity_types >= COMMON_ENTITIES


def test_scenario6_rollback_preview_lists_the_analyzed_measurement(
    settled: App,
) -> None:
    """Scenario 6: ``GET /api/git/rollback/preview`` of scenario 4's ``batch_id``."""
    batch = settled.memo.get("measurement_batch", str)
    preview = expect(
        settled.api.get("/api/git/rollback/preview", params={"batch_id": batch}), 200
    )
    assert preview["batch_id"] == batch
    assert preview["commit"] is None
    assert preview["reverted"] == [settled.memo.get("measurement_path", str)]
    assert preview["conflicts"] == []


def test_scenario6_rollback_restores_pre_analysis_bytes_with_rollback_commit(
    settled: App,
) -> None:
    """Scenario 6: ``POST /api/git/rollback`` puts the measurement note back to its
    bytes before the analysis and makes a ``[rollback]`` commit."""
    batch = settled.memo.get("measurement_batch", str)
    path = settled.memo.get("measurement_path", str)
    head = settled.vault.head()
    result = expect(
        settled.api.post("/api/git/rollback", json_body={"batch_id": batch}), 200
    )
    assert result["commit"] is not None
    assert result["reverted"] == [path]
    assert settled.vault.read_bytes(path) == settled.memo.get(
        "measurement_before", bytes
    )
    rollbacks = [
        commit
        for commit in settled.vault.commits(since=head)
        if commit.has_prefix("[rollback] ")
    ]
    assert len(rollbacks) == 1, [c.subject for c in settled.vault.commits(head)]
    assert rollbacks[0].sha == result["commit"]
    assert rollbacks[0].trailers["Lsb-Reverts"] == batch
    assert rollbacks[0].files == (path,)


def test_scenario6_plot_stays_and_note_is_pending_on_rollback_hold(
    settled: App,
) -> None:
    """Scenario 6: the plot PNG stays (Git-excluded attachment, 02 7.4) and
    ``GET /api/measurements/pending`` lists the note with ``blocked:
    "rollback_hold"``."""
    assert settled.vault.exists(settled.memo.get("measurement_plot", str))
    path = settled.memo.get("measurement_path", str)

    def pending_item() -> dict[str, object] | None:
        body = expect(
            settled.api.get("/api/measurements/pending", params={"limit": 500}), 200
        )
        items = [item for item in body["items"] if item["path"] == path]
        return items[0] if items else None

    item = wait_until(
        pending_item,
        timeout_s=HOLD_TIMEOUT_S,
        interval_s=HOLD_INTERVAL_S,
        what="the rolled-back note in the pending list",
    )
    assert item["blocked"] == "rollback_hold", item


def test_scenario6_scenario1_note_is_untouched(settled: App) -> None:
    """Scenario 6: scenario 1's note keeps the bytes it was saved with."""
    path = settled.memo.get("note1_path", str)
    assert settled.vault.read_bytes(path) == settled.memo.get("note1_bytes", bytes)
