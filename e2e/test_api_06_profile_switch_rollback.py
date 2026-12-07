"""Scenario 6: profile switches and a Git rollback (docs 07 6.1, API column).

The second profile is a user clone of ``computational-sim`` (01 11): cloned into the
user profile folder, changed through the profile file route (one entity leaves Quick
Capture, one preset is added), its plugin trusted, then made active and left again.
Scenario 4's batch is rolled back after the switch back.
"""

from __future__ import annotations

import pytest

from e2e.conftest import (
    BUILTIN_PROFILE,
    CLONE_PRESET_ID,
    CLONE_UNCAPTURED_ENTITY,
    App,
    ProfileLists,
    customize_clone,
    error_code,
    expect,
    notes_of_type,
    profile_lists,
    switch_profile,
    trust_plugins,
    wait_until,
)

pytestmark = pytest.mark.e2e

CLONE = "sim-e2e-clone"
CLONE_NAME = {
    "ko": "계산 시뮬레이션 E2E 복제",
    "en": "Computational simulation E2E clone",
}
COMMON_ENTITIES = {"literature_import", "literature", "concept", "project"}
HOLD_TIMEOUT_S = 90.0
HOLD_INTERVAL_S = 1.0


def test_scenario6_clone_is_a_valid_user_profile_that_needs_plugin_trust(
    settled: App,
) -> None:
    """Scenario 6: ``POST /api/profiles/computational-sim/clone`` makes a valid user
    profile that names its source; its plugin is not trusted yet (01 11)."""
    settled.memo.put(f"lists:{BUILTIN_PROFILE}", profile_lists(settled))
    info = expect(
        settled.api.post(
            f"/api/profiles/{BUILTIN_PROFILE}/clone",
            json_body={"new_id": CLONE, "name": CLONE_NAME},
        ),
        201,
    )
    assert info["id"] == CLONE
    assert info["source"] == "user"
    assert info["cloned_from"] == BUILTIN_PROFILE
    assert info["valid"] is True, info
    assert info["trust"] == "required", info


def test_scenario6_clone_profile_file_saves_through_both_validation_stages(
    settled: App,
) -> None:
    """Scenario 6: the changed ``profile.yaml`` is saved through ``PUT
    /api/profiles/{id}/file`` with ``If-Match`` and reported valid."""
    saved = customize_clone(settled, CLONE)
    assert saved["report"]["valid"] is True, saved
    profile = expect(settled.api.get(f"/api/profiles/{CLONE}"), 200)["profile"]
    assert CLONE_PRESET_ID in {item["id"] for item in profile["query_presets"]}


def test_scenario6_switch_to_untrusted_clone_is_refused_and_changes_nothing(
    settled: App,
) -> None:
    """Scenario 6: before the trust is confirmed the switch is 409
    ``plugin_trust_required`` with the plugin files, and the profile stays."""
    response = settled.api.put("/api/profiles/active", json_body={"profile_id": CLONE})
    assert response.status_code == 409, response.text
    assert error_code(response) == "plugin_trust_required"
    files = response.json()["error"]["details"]["files"]
    assert [item["path"] for item in files] == ["plugins/trajectory_summary.py"]
    status = expect(settled.api.get("/api/status"), 200)
    assert status["active_profile"] == BUILTIN_PROFILE


def test_scenario6_switch_to_trusted_clone_changes_no_file_but_the_lists(
    settled: App,
) -> None:
    """Scenario 6 (first switch): after the trust no ``.md``/``.canvas`` file is gone,
    moved or changed (no run waits for analysis); the Quick-Capture list loses the
    entity the clone took out and the preset list gains the clone's preset."""
    trusted = trust_plugins(settled, CLONE)
    assert trusted["trust"] == "confirmed", trusted
    switch = switch_profile(settled, CLONE)
    assert switch.response["active"] == CLONE
    assert switch.awaiting_analysis == ()
    assert switch.removed == set()
    assert switch.added == set()
    assert switch.changed == set()
    lists = profile_lists(settled)
    settled.memo.put(f"lists:{CLONE}", lists)
    builtin = settled.memo.get(f"lists:{BUILTIN_PROFILE}", ProfileLists)
    assert lists.profile_id == CLONE
    assert lists.entity_types == builtin.entity_types
    assert lists.quick_capture == builtin.quick_capture - {CLONE_UNCAPTURED_ENTITY}
    assert lists.preset_ids == builtin.preset_ids | {CLONE_PRESET_ID}


def test_scenario6_clone_preset_counts_runs_by_kind(settled: App) -> None:
    """Scenario 6: the preset only the clone has runs on the active clone and counts
    every ``sim_run`` note under its ``kind``."""
    result = expect(
        settled.api.post(
            f"/api/tables/presets/{CLONE_PRESET_ID}/run", json_body={"params": {}}
        ),
        200,
    )
    keys = [column["key"] for column in result["columns"]]
    counted = {
        row[keys.index("kind")]: row[keys.index("runs")] for row in result["rows"]
    }
    total = len(notes_of_type(settled.vault, "sim_run"))
    assert counted == {"md": total}, result


def test_scenario6_switch_back_to_computational_sim_changes_no_file(
    settled: App,
) -> None:
    """Scenario 6 (second switch): back on ``computational-sim`` no file is gone,
    moved or changed; templates and presets are the built-in profile's again."""
    switch = switch_profile(settled, BUILTIN_PROFILE)
    assert switch.response["active"] == BUILTIN_PROFILE
    assert switch.removed == set()
    assert switch.added == set()
    assert switch.changed == set()
    lists = profile_lists(settled)
    assert lists != settled.memo.get(f"lists:{CLONE}", ProfileLists)
    assert lists == settled.memo.get(f"lists:{BUILTIN_PROFILE}", ProfileLists)


@pytest.mark.parametrize("profile_id", [BUILTIN_PROFILE, CLONE])
def test_scenario6_every_profile_lists_literature_concept_project_templates(
    settled: App, profile_id: str
) -> None:
    """Scenario 6: both profiles' ``GET /api/templates`` have the literature, concept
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
