"""``/api/measurements`` (docs 05 3.7, 03 3.2).

The app runs with the notifications, supervisor and analyzer installers on a
vault seeded from ``sample_vault/`` with ``evidence-lab`` active. The analyzer's
child is replaced by a launcher that writes a fixed result, so the routes and the
queued jobs are tested without starting the plugin.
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

RAMAN_01: Final = "20_Measurements/Raman/Raman-261007-01.md"
RAMAN_02: Final = "20_Measurements/Raman/Raman-261007-02.md"
RAMAN_DONE: Final = "20_Measurements/Raman/Raman-261006-01.md"
PL_DONE: Final = "20_Measurements/PL/PL-261008-01.md"
SAMPLE_NOTE: Final = "10_Samples/S-261006-01.md"
PLOT_01: Final = "_attachments/Analysis_Plots/Raman-261007-01.quicklook.png"
PNG_BYTES: Final = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JOB_WAIT_S: Final = 30.0
INSTALLERS: Final = (
    notifications.install,
    supervisor.install,
    measurement_analyzer.install,
)
RESULT: Final = {
    "fields": {"peak_position": 2680.5, "peak_width": 31.25, "intensity_ratio": 1.75},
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


# --- pending -------------------------------------------------------------------------


def test_pending_lists_raw_notes_with_blocked_reason(client: ApiTestClient) -> None:
    response = client.get("/api/measurements/pending")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    first = body["items"][0]
    assert first == {
        "path": RAMAN_01,
        "name": "Raman-261007-01",
        "type": "measurement",
        "selector": "Raman",
        "plugin": "raman_spectrum",
        "data_path": {
            "field": "raw_path",
            "value": "raman/Raman-261007-01.csv",
            "display": first["data_path"]["display"],
            "error": None,
        },
        "blocked": None,
    }
    assert first["data_path"]["display"].endswith("raman/Raman-261007-01.csv")
    assert [item["path"] for item in body["items"]] == [RAMAN_01, RAMAN_02]


def test_pending_marks_a_held_note_rollback_hold(client: ApiTestClient) -> None:
    writer = client.ctx.writer
    assert writer is not None
    writer.git.holds.add([RAMAN_02], "b-rolled-back")

    items = client.get("/api/measurements/pending").json()["items"]

    assert [(i["path"], i["blocked"]) for i in items] == [
        (RAMAN_01, None),
        (RAMAN_02, "rollback_hold"),
    ]


# --- run -----------------------------------------------------------------------------


def test_run_queues_human_triggered_jobs_and_rejects_the_rest(
    client: ApiTestClient,
) -> None:
    response = client.post(
        "/api/measurements/run",
        json={"paths": [RAMAN_01, RAMAN_DONE, PL_DONE, SAMPLE_NOTE]},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["rejected"] == [
        {"path": RAMAN_DONE, "code": "overwrite"},
        {"path": PL_DONE, "code": "no_plugin"},
        {"path": SAMPLE_NOTE, "code": "not_analyzable"},
    ]
    [job] = body["jobs"]
    assert (job["kind"], job["key"]) == ("analyze", RAMAN_01)
    done = _wait_job(client, job["id"])
    assert done["state"] == "succeeded", done
    assert done["result"]["outcome"] == "written"
    assert 'status: "processed"' in _vault_text(client, RAMAN_01)
    assert client.ctx.audit is not None
    records = [r for r in client.ctx.audit.tail(20) if r.path == RAMAN_01]
    assert {r.origin for r in records} == {"human_triggered"}


def test_run_rejects_more_than_100_paths(client: ApiTestClient) -> None:
    response = client.post("/api/measurements/run", json={"paths": [RAMAN_01] * 101})

    assert response.status_code == 422


# --- reanalyze -----------------------------------------------------------------------


def test_reanalyze_processed_note_needs_overwrite_waiver(client: ApiTestClient) -> None:
    refused = client.post("/api/measurements/reanalyze", json={"path": RAMAN_DONE})
    accepted = client.post(
        "/api/measurements/reanalyze",
        json={"path": RAMAN_DONE, "waive": ["overwrite"]},
    )

    assert refused.status_code == 409
    assert _code(refused) == "confirmation_required"
    assert refused.json()["error"]["details"]["conditions"] == ["overwrite"]
    assert accepted.status_code == 202
    done = _wait_job(client, accepted.json()["job"]["id"])
    assert done["result"]["outcome"] == "written"


@pytest.mark.parametrize(
    ("path", "code"),
    [(PL_DONE, "no_plugin"), (SAMPLE_NOTE, "not_analyzable")],
)
def test_reanalyze_refuses_with_422(
    client: ApiTestClient, path: str, code: str
) -> None:
    response = client.post(
        "/api/measurements/reanalyze", json={"path": path, "waive": ["overwrite"]}
    )

    assert response.status_code == 422
    assert _code(response) == code


def test_reanalyze_bad_raw_path_is_422_with_its_code(client: ApiTestClient) -> None:
    writer = client.ctx.writer
    assert writer is not None
    note = writer.root / RAMAN_01
    text = note.read_text(encoding="utf-8")
    note.write_text(
        text.replace('"raman/Raman-261007-01.csv"', '"../outside.csv"'),
        encoding="utf-8",
    )

    response = client.post("/api/measurements/reanalyze", json={"path": RAMAN_01})

    assert response.status_code == 422
    assert _code(response) == "raw_traversal"


def test_reanalyze_needs_path_cannot_be_waived(client: ApiTestClient) -> None:
    writer = client.ctx.writer
    assert writer is not None
    note = writer.root / RAMAN_01
    text = note.read_text(encoding="utf-8")
    note.write_text(
        text.replace('raw_path: "raman/Raman-261007-01.csv"', "raw_path:"),
        encoding="utf-8",
    )

    response = client.post(
        "/api/measurements/reanalyze",
        json={"path": RAMAN_01, "waive": ["overwrite", "missing_conditions"]},
    )
    bad_waive = client.post(
        "/api/measurements/reanalyze",
        json={"path": RAMAN_01, "waive": ["needs_path"]},
    )

    assert response.status_code == 409
    assert response.json()["error"]["details"]["conditions"] == ["needs_path"]
    assert bad_waive.status_code == 422


# --- result --------------------------------------------------------------------------


def test_result_reads_fields_and_the_latest_run(client: ApiTestClient) -> None:
    before = client.get("/api/measurements/result", params={"path": RAMAN_01})
    job = client.post("/api/measurements/run", json={"paths": [RAMAN_01]})
    _wait_job(client, job.json()["jobs"][0]["id"])

    after = client.get("/api/measurements/result", params={"path": RAMAN_01})

    assert before.status_code == 200
    assert before.json()["last_run"] is None
    assert before.json()["state"] == "raw"
    body = after.json()
    assert body["state"] == "processed"
    assert body["quality"] == "ok"
    assert body["fields"][0] == {
        "key": "peak_position",
        "value": 2680.5,
        "unit": "cm^-1",
    }
    assert body["plots"] == [{"name": "quicklook", "path": PLOT_01}]
    assert body["data_path"]["value"] == "raman/Raman-261007-01.csv"
    last = body["last_run"]
    assert (last["outcome"], last["origin"], last["plugin_id"]) == (
        "written",
        "human_triggered",
        "raman_spectrum",
    )
    assert last["batch_id"]


def test_result_of_missing_note_is_404(client: ApiTestClient) -> None:
    response = client.get(
        "/api/measurements/result", params={"path": "20_Measurements/none.md"}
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
