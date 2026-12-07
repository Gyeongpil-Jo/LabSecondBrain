"""Scenario 4: analysis of a ``status: raw`` simulation run (docs 07 6.1, API column).

The seed's raw run ``SIM-261112-02`` is analysed automatically during the settle
wait, so the manual run is checked on a new note; the automatic result is checked
last.
"""

from __future__ import annotations

import math

import pytest

from e2e.conftest import (
    COMPOSE_VALUES,
    REPO_ROOT,
    App,
    Commit,
    expect,
    sha256_file,
    split_frontmatter,
)

pytestmark = pytest.mark.e2e

PROFILE = "computational-sim"
RAW_ROOT = REPO_ROOT / COMPOSE_VALUES.get("RAW_DATA_PATH", "./sample_raw_data")
RAW_PATH = "apoe-fh/practice.csv"
RUN_FORM = {"kind": "entity", "id": "sim_run"}
NEW_NOTE_VALUES = {
    "input": "INP-261110-01",
    "kind": "md",
    "data_path": RAW_PATH,
    "observable": "potential_kJmol",
}
# 01 10: every output of trajectory_summary; the sample CSVs have every column.
OUTPUT_FIELDS = (
    "obs_mean",
    "obs_std",
    "obs_drift",
    "obs_sem",
    "equil_time",
    "temperature_mean",
    "pressure_mean",
    "density_mean",
    "energy_drift",
    "rmsd_mean",
    "rg_mean",
    "heat_capacity",
    "compressibility",
)
PATCHED_KEYS = {*OUTPUT_FIELDS, "status", "quality"}
PLUGIN_DETAIL = "plugin:trajectory_summary"
SEED_RAW_NOTES = ("25_Sim_Runs/SIM-261112-02.md",)


def is_finite_number(value: object) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def changed_keys(before: dict[str, object], after: dict[str, object]) -> set[str]:
    return {
        key for key in before.keys() | after.keys() if before.get(key) != after.get(key)
    }


def assert_processed_fields(data: dict[str, object]) -> None:
    assert data["status"] == "processed", data
    assert data["quality"] == "ok", data  # 07 6.3: the sample CSVs pass every check
    for key in OUTPUT_FIELDS:
        assert is_finite_number(data[key]), (key, data[key])


def analyze_commit(app: App, name: str) -> Commit:
    prefix = f"[agent] analyze {name} (batch "
    found = [c for c in app.vault.commits() if c.has_prefix(prefix)]
    assert len(found) == 1, [c.subject for c in app.vault.commits()]
    return found[0]


def test_scenario4_render_then_run_processes_the_new_sim_run(settled: App) -> None:
    """Scenario 4: an MD run note made by ``POST /api/templates/render`` with
    ``data_path: apoe-fh/practice.csv`` and run at once by ``POST
    /api/measurements/run`` ends ``processed`` with every output a finite number
    (01 10)."""
    settled.memo.put("raw_csv_sha256", sha256_file(RAW_ROOT / RAW_PATH))
    created = expect(
        settled.api.post(
            "/api/templates/render",
            json_body={"form": RUN_FORM, "values": NEW_NOTE_VALUES},
        ),
        201,
    )
    assert created["filled_keys"] == [], created
    path = created["path"]
    settled.memo.put("measurement_path", path)
    settled.memo.put("measurement_name", created["name"])
    settled.memo.put("measurement_before", settled.vault.read_bytes(path))

    run = expect(
        settled.api.post("/api/measurements/run", json_body={"paths": [path]}), 202
    )
    assert run["rejected"] == [], run
    assert len(run["jobs"]) == 1, run
    job = settled.wait_job(run["jobs"][0]["id"])
    assert job["state"] == "succeeded", job
    assert job["result"]["outcome"] == "written", job
    assert len(job["batch_ids"]) == 1, job
    settled.memo.put("measurement_batch", job["batch_ids"][0])
    assert_processed_fields(settled.vault.frontmatter(path))


def test_scenario4_only_output_status_quality_keys_change_and_body_is_kept(
    settled: App,
) -> None:
    """Scenario 4: the changed frontmatter keys are the outputs, ``status`` and
    ``quality`` (no provenance in the note, D-18); the body bytes are unchanged."""
    path = settled.memo.get("measurement_path", str)
    before_data, before_body = split_frontmatter(
        settled.memo.get("measurement_before", bytes).decode("utf-8")
    )
    after_data, after_body = split_frontmatter(settled.vault.read_text(path))
    assert changed_keys(before_data, after_data) == PATCHED_KEYS
    assert after_body.encode("utf-8") == before_body.encode("utf-8")


def test_scenario4_plot_is_written_under_analysis_plots(settled: App) -> None:
    """Scenario 4: the plot is ``{attachments}/Analysis_Plots/<note>.<plot>.png``."""
    path = settled.memo.get("measurement_path", str)
    name = settled.memo.get("measurement_name", str)
    result = expect(
        settled.api.get("/api/measurements/result", params={"path": path}), 200
    )
    assert result["plots"], result
    attachments = settled.folder(PROFILE, "attachments")
    for plot in result["plots"]:
        expected = f"{attachments}/Analysis_Plots/{name}.{plot['name']}.png"
        assert plot["path"] == expected
        assert settled.vault.exists(expected)
    settled.memo.put("measurement_plot", result["plots"][0]["path"])


def test_scenario4_snapshot_and_agent_commits_carry_human_triggered_trailers(
    settled: App,
) -> None:
    """Scenario 4: ``[agent-snapshot] analyze <note>`` and ``[agent] analyze <note>
    (batch <id>)`` exist; the second holds only the note (no plot PNG) and its
    trailers are ``Lsb-Origin: human_triggered``, ``Lsb-Origin-Detail:
    plugin:trajectory_summary``."""
    path = settled.memo.get("measurement_path", str)
    name = settled.memo.get("measurement_name", str)
    batch = settled.memo.get("measurement_batch", str)
    subjects = [commit.subject for commit in settled.vault.commits()]
    assert f"[agent-snapshot] analyze {name}" in subjects
    commit = analyze_commit(settled, name)
    assert commit.subject == f"[agent] analyze {name} (batch {batch})"
    assert commit.files == (path,)
    assert commit.trailers["Lsb-Origin"] == "human_triggered"
    assert commit.trailers["Lsb-Origin-Detail"] == PLUGIN_DETAIL


def test_scenario4_result_route_reports_last_run_written(settled: App) -> None:
    """Scenario 4: ``GET /api/measurements/result``: ``last_run.outcome: written``."""
    path = settled.memo.get("measurement_path", str)
    result = expect(
        settled.api.get("/api/measurements/result", params={"path": path}), 200
    )
    assert result["last_run"]["outcome"] == "written", result
    assert result["last_run"]["batch_id"] == settled.memo.get("measurement_batch", str)


def test_scenario4_raw_csv_is_unchanged_by_the_run(settled: App) -> None:
    """Scenario 4: the raw CSV's SHA-256 is the same as before the run."""
    expected = settled.memo.get("raw_csv_sha256", str)
    assert sha256_file(RAW_ROOT / RAW_PATH) == expected


@pytest.mark.parametrize("path", SEED_RAW_NOTES)
def test_scenario4_seed_raw_run_was_analyzed_by_agent(settled: App, path: str) -> None:
    """Scenario 4: the seed's raw run analysed during the settle wait meets the same
    field conditions, and its commit's ``Lsb-Origin`` is ``agent``."""
    data = settled.vault.frontmatter(path)
    assert_processed_fields(data)
    bootstrap = [
        c for c in settled.vault.commits() if c.subject == "[agent-snapshot] bootstrap"
    ]
    assert len(bootstrap) == 1
    seeded = settled.vault.git("show", f"{bootstrap[0].sha}:{path}")
    seed_data, seed_body = split_frontmatter(seeded)
    assert changed_keys(seed_data, data) == PATCHED_KEYS
    assert split_frontmatter(settled.vault.read_text(path))[1] == seed_body
    commit = analyze_commit(settled, path.rsplit("/", 1)[-1].removesuffix(".md"))
    assert commit.files == (path,)
    assert commit.trailers["Lsb-Origin"] == "agent"
    assert commit.trailers["Lsb-Origin-Detail"] == PLUGIN_DETAIL
