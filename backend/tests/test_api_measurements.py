"""``/api/measurements`` (docs 05 3.7, 03 3.2).

The app runs with the notifications, supervisor and analyzer installers on a
vault seeded from ``sample_vault/`` with ``computational-sim`` active. The seed
has one raw run (``SIM-261112-02``) and one processed run (``SIM-261112-01``);
tests that need another run (a second raw one, or a ``scf`` run without a plugin)
write it next to them with ``_add_run``. The analyzer's child is replaced by a
launcher that writes a fixed result, so the routes and the queued jobs are tested
without starting the plugin.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from backend.core import notifications
from backend.core.proc import ToolResult
from backend.main import create_app
from backend.plugin_runner import EXIT_OK, OUTPUT_DIRNAME, RESULT_FILE
from backend.settings import Settings
from backend.tests.conftest import INDEX_READY_TIMEOUT_S, ApiTestClient, open_api_client
from backend.workers import measurement_analyzer, supervisor
from backend.workers.jobs import JOBS
from backend.workers.measurement_analyzer import MeasurementAnalyzer

if TYPE_CHECKING:
    import httpx2 as httpx

RUNS_FOLDER: Final = "25_Sim_Runs"
RAW_RUN: Final = f"{RUNS_FOLDER}/SIM-261112-02.md"
RAW_DATA: Final = "apoe-fh/ff14sb_clust5_4.csv"
DONE_RUN: Final = f"{RUNS_FOLDER}/SIM-261112-01.md"
SECOND_RAW_RUN: Final = "SIM-261112-03"
SCF_RUN: Final = "SIM-261112-04"
"""A run whose ``kind`` no plugin of ``computational-sim`` handles."""
PRACTICE_DATA: Final = "apoe-fh/practice.csv"
SYSTEM_NOTE: Final = "17_Systems/SYS-001.md"
PLOT_RAW: Final = "_attachments/Analysis_Plots/SIM-261112-02.quicklook.png"
PNG_BYTES: Final = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JOB_WAIT_S: Final = 30.0
INSTALLERS: Final = (
    notifications.install,
    supervisor.install,
    measurement_analyzer.install,
)
RESULT: Final = {
    "fields": {
        "obs_mean": -2293947.0,
        "obs_std": 1647.75,
        "obs_drift": 6.5,
        "obs_sem": 26.0,
        "equil_time": 0.0,
        "temperature_mean": 298.0,
        "pressure_mean": 1.75,
        "density_mean": 1018.0,
        "energy_drift": 24800.0,
        "rmsd_mean": 0.5,
        "rg_mean": 2.75,
        "heat_capacity": 6311.0,
        "compressibility": 5.9e-05,
    },
    "plots": {"quicklook": "quicklook.png"},
    "quality": "ok",
    "quality_reasons": [],
}


def fake_launcher(job_dir: Path) -> ToolResult:
    (job_dir / OUTPUT_DIRNAME / "quicklook.png").write_bytes(PNG_BYTES)
    (job_dir / RESULT_FILE).write_text(json.dumps(RESULT), encoding="utf-8")
    return ToolResult(EXIT_OK, b"", b"", 0.5)


@pytest.fixture
def client(
    app_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ApiTestClient]:
    monkeypatch.setattr(
        measurement_analyzer,
        "launch_plugin",
        lambda job_dir, *, timeout_s: fake_launcher(job_dir),
    )
    # No background scan: only the routes queue analyses in these tests.
    monkeypatch.setattr(MeasurementAnalyzer, "on_tick", lambda self, tick: ())
    monkeypatch.setattr(MeasurementAnalyzer, "on_index_change", lambda self, c: None)
    app = create_app(app_settings, service_installers=INSTALLERS)
    with open_api_client(app) as api:
        assert api.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield api


def _code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


def _wait_job(client: ApiTestClient, job_id: str) -> dict[str, object]:
    handle = client.ctx.services.get(JOBS).wait(job_id, JOB_WAIT_S)
    assert handle is not None, f"job {job_id} did not finish"
    return handle.to_dict()


def _vault_text(client: ApiTestClient, path: str) -> str:
    writer = client.ctx.writer
    assert writer is not None
    return (writer.root / path).read_text(encoding="utf-8")


def _add_run(
    client: ApiTestClient, name: str, *, kind: str = "md", status: str = "raw"
) -> str:
    """Write a run like the seeded raw one under ``name`` and index it."""
    seed = _vault_text(client, RAW_RUN)
    text = (
        seed.replace("SIM-261112-02", name)
        .replace('kind: "md"', f'kind: "{kind}"')
        .replace('status: "raw"', f'status: "{status}"')
        .replace(f'data_path: "{RAW_DATA}"', f'data_path: "{PRACTICE_DATA}"')
    )
    assert text.count(name) >= 1 and f'kind: "{kind}"' in text
    path = f"{RUNS_FOLDER}/{name}.md"
    writer = client.ctx.writer
    assert writer is not None and client.ctx.indexer is not None
    (writer.root / path).write_text(text, encoding="utf-8")
    client.ctx.indexer.refresh_paths([path])
    return path


# --- pending -------------------------------------------------------------------------


def test_pending_lists_raw_notes_with_blocked_reason(client: ApiTestClient) -> None:
    response = client.get("/api/measurements/pending")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    first = body["items"][0]
    assert first == {
        "path": RAW_RUN,
        "name": "SIM-261112-02",
        "type": "sim_run",
        "selector": "md",
        "plugin": "trajectory_summary",
        "data_path": {
            "field": "data_path",
            "value": RAW_DATA,
            "display": first["data_path"]["display"],
            "error": None,
        },
        "blocked": None,
    }
    assert first["data_path"]["display"].endswith(RAW_DATA)


def test_pending_lists_every_raw_note_in_path_order(client: ApiTestClient) -> None:
    second = _add_run(client, SECOND_RAW_RUN)

    body = client.get("/api/measurements/pending").json()

    assert body["total"] == 2
    assert [item["path"] for item in body["items"]] == [RAW_RUN, second]


def test_pending_marks_a_held_note_rollback_hold(client: ApiTestClient) -> None:
    writer = client.ctx.writer
    assert writer is not None
    second = _add_run(client, SECOND_RAW_RUN)
    writer.git.holds.add([second], "b-rolled-back")

    items = client.get("/api/measurements/pending").json()["items"]

    assert [(i["path"], i["blocked"]) for i in items] == [
        (RAW_RUN, None),
        (second, "rollback_hold"),
    ]


# --- run -----------------------------------------------------------------------------


def test_run_queues_human_triggered_jobs_and_rejects_the_rest(
    client: ApiTestClient,
) -> None:
    scf_done = _add_run(client, SCF_RUN, kind="scf", status="processed")

    response = client.post(
        "/api/measurements/run",
        json={"paths": [RAW_RUN, DONE_RUN, scf_done, SYSTEM_NOTE]},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["rejected"] == [
        {"path": DONE_RUN, "code": "overwrite"},
        {"path": scf_done, "code": "no_plugin"},
        {"path": SYSTEM_NOTE, "code": "not_analyzable"},
    ]
    [job] = body["jobs"]
    assert (job["kind"], job["key"]) == ("analyze", RAW_RUN)
    done = _wait_job(client, job["id"])
    assert done["state"] == "succeeded", done
    assert done["result"]["outcome"] == "written"
    assert 'status: "processed"' in _vault_text(client, RAW_RUN)
    assert client.ctx.audit is not None
    records = [r for r in client.ctx.audit.tail(20) if r.path == RAW_RUN]
    assert {r.origin for r in records} == {"human_triggered"}


def test_run_rejects_more_than_100_paths(client: ApiTestClient) -> None:
    response = client.post("/api/measurements/run", json={"paths": [RAW_RUN] * 101})

    assert response.status_code == 422


# --- reanalyze -----------------------------------------------------------------------


def test_reanalyze_processed_note_needs_overwrite_waiver(client: ApiTestClient) -> None:
    refused = client.post("/api/measurements/reanalyze", json={"path": DONE_RUN})
    accepted = client.post(
        "/api/measurements/reanalyze",
        json={"path": DONE_RUN, "waive": ["overwrite"]},
    )

    assert refused.status_code == 409
    assert _code(refused) == "confirmation_required"
    assert refused.json()["error"]["details"]["conditions"] == ["overwrite"]
    assert accepted.status_code == 202
    done = _wait_job(client, accepted.json()["job"]["id"])
    assert done["result"]["outcome"] == "written"


@pytest.mark.parametrize(
    ("name", "code"),
    [(SCF_RUN, "no_plugin"), (SYSTEM_NOTE, "not_analyzable")],
)
def test_reanalyze_refuses_with_422(
    client: ApiTestClient, name: str, code: str
) -> None:
    path = (
        _add_run(client, name, kind="scf", status="processed")
        if name == SCF_RUN
        else name
    )

    response = client.post(
        "/api/measurements/reanalyze", json={"path": path, "waive": ["overwrite"]}
    )

    assert response.status_code == 422
    assert _code(response) == code


def test_reanalyze_bad_raw_path_is_422_with_its_code(client: ApiTestClient) -> None:
    writer = client.ctx.writer
    assert writer is not None
    note = writer.root / RAW_RUN
    text = note.read_text(encoding="utf-8")
    note.write_text(
        text.replace(f'"{RAW_DATA}"', '"../outside.csv"'),
        encoding="utf-8",
    )

    response = client.post("/api/measurements/reanalyze", json={"path": RAW_RUN})

    assert response.status_code == 422
    assert _code(response) == "raw_traversal"


def test_reanalyze_needs_path_cannot_be_waived(client: ApiTestClient) -> None:
    writer = client.ctx.writer
    assert writer is not None
    note = writer.root / RAW_RUN
    text = note.read_text(encoding="utf-8")
    note.write_text(
        text.replace(f'data_path: "{RAW_DATA}"', "data_path:"),
        encoding="utf-8",
    )

    response = client.post(
        "/api/measurements/reanalyze",
        json={"path": RAW_RUN, "waive": ["overwrite", "missing_conditions"]},
    )
    bad_waive = client.post(
        "/api/measurements/reanalyze",
        json={"path": RAW_RUN, "waive": ["needs_path"]},
    )

    assert response.status_code == 409
    assert response.json()["error"]["details"]["conditions"] == ["needs_path"]
    assert bad_waive.status_code == 422


# --- result --------------------------------------------------------------------------


def test_result_reads_fields_and_the_latest_run(client: ApiTestClient) -> None:
    before = client.get("/api/measurements/result", params={"path": RAW_RUN})
    job = client.post("/api/measurements/run", json={"paths": [RAW_RUN]})
    _wait_job(client, job.json()["jobs"][0]["id"])

    after = client.get("/api/measurements/result", params={"path": RAW_RUN})

    assert before.status_code == 200
    assert before.json()["last_run"] is None
    assert before.json()["state"] == "raw"
    body = after.json()
    assert body["state"] == "processed"
    assert body["quality"] == "ok"
    by_key = {field["key"]: field for field in body["fields"]}
    assert body["fields"][0] == {"key": "obs_mean", "value": -2293947.0, "unit": None}
    assert by_key["temperature_mean"] == {
        "key": "temperature_mean",
        "value": 298.0,
        "unit": "K",
    }
    assert body["plots"] == [{"name": "quicklook", "path": PLOT_RAW}]
    assert body["data_path"]["value"] == RAW_DATA
    last = body["last_run"]
    assert (last["outcome"], last["origin"], last["plugin_id"]) == (
        "written",
        "human_triggered",
        "trajectory_summary",
    )
    assert last["batch_id"]


def test_result_of_missing_note_is_404(client: ApiTestClient) -> None:
    response = client.get(
        "/api/measurements/result", params={"path": f"{RUNS_FOLDER}/none.md"}
    )

    assert response.status_code == 404
    assert _code(response) == "path_not_found"


# --- preconditions -------------------------------------------------------------------


def test_routes_need_the_analyzer_service(app_settings: Settings) -> None:
    app = create_app(app_settings)
    with open_api_client(app) as api:
        assert api.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        response = api.get("/api/measurements/pending")

    assert response.status_code == 503
    assert _code(response) == "workers_unavailable"
