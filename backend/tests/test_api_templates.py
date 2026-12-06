"""``/api/templates`` (docs 05 3.4): forms, link options, preview, render, validate.

The app runs on a vault seeded from ``sample_vault/`` with ``evidence-lab``
active; tests that need ``device-lineage-eln`` switch through the registry and
rebuild the index the way the profile switch does.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from backend.core.batch_import import MAX_COLUMNS, BatchImportService
from backend.core.note_file import UNCERTAIN
from backend.core.vault_indexer import IndexNotReadyError
from backend.core.vault_writer import VaultWriter
from backend.tests.conftest import ApiTestClient

if TYPE_CHECKING:
    import httpx2 as httpx

DEVICE_ELN = "device-lineage-eln"
LIVE_DEVICE = "G-SQ-001"
DEAD_DEVICE = "G-JJ-003"
ACTIVE_COOLDOWN = "CD-261101-01"
DEVICE_PATH = f"14_Devices/{LIVE_DEVICE}.md"


def _code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


def _activate(client: ApiTestClient, profile_id: str) -> None:
    ctx = client.ctx
    ctx.registry.set_active(profile_id)
    assert ctx.indexer is not None
    ctx.indexer.on_profiles_changed()


def _vault(client: ApiTestClient) -> Path:
    return client.ctx.vault_state.vault_path


def _vault_state(vault: Path) -> tuple[list[tuple[str, str]], str, str]:
    files = sorted(
        (str(path.relative_to(vault)), hashlib.sha256(path.read_bytes()).hexdigest())
        for path in vault.rglob("*")
        if path.is_file() and ".git" not in path.parts and ".labsb" not in path.parts
    )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=vault, capture_output=True, text=True
    ).stdout
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=vault, capture_output=True, text=True
    ).stdout
    return files, head, status


def _entity(type_name: str, **values: object) -> dict[str, object]:
    return {"form": {"kind": "entity", "id": type_name}, "values": values}


# --- listing and forms ---------------------------------------------------------------


def test_templates_list_names_entities_and_quick_actions_of_active_profile(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    body = api_client.get("/api/templates").json()

    assert body["profile_id"] == DEVICE_ELN
    entities = {item["type"]: item for item in body["entities"]}
    assert entities["run"]["quick_capture"] is True
    assert entities["run"]["name_input"] is False
    assert entities["device"]["name_input"] is True
    assert entities["literature_import"]["quick_capture"] is False
    assert entities["run"]["label"] == {"ko": "런", "en": "Run"}
    actions = {item["id"]: item for item in body["quick_actions"]}
    assert actions["set_device_status"]["action"] == "patch"
    assert actions["new_run"]["entity"] == "run"


def test_form_schema_of_entity_lists_human_fields_with_widgets(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    body = api_client.get(
        "/api/templates/form", params={"kind": "entity", "id": "run"}
    ).json()

    assert body["action"] == "create"
    assert body["name_input"] is None
    assert body["target"] is None
    fields = {item["key"]: item for item in body["fields"]}
    assert list(fields) == ["device", "cooldown", "kind", "date", "data_path"]
    assert fields["device"]["widget"] == "note"
    assert fields["device"]["name_token"] is True
    assert fields["device"]["required"] is True
    assert fields["cooldown"]["dynamic_default"] is True
    assert fields["date"]["default"] == "2026-10-06"
    assert fields["kind"]["values"][0] == {
        "value": "IV-gate",
        "label": {"ko": "IV-gate", "en": "IV-gate"},
    }


def test_form_schema_of_patch_action_has_target_and_name_input_null(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    body = api_client.get(
        "/api/templates/form", params={"kind": "action", "id": "set_device_status"}
    ).json()

    assert body["action"] == "patch"
    assert body["target"] == {"entity": "device", "filter": None}
    assert body["name_input"] is None
    fields = {item["key"]: item for item in body["fields"]}
    assert fields["status"]["values"][-1]["value"] == "dead"
    assert fields["death_cause"]["required_when"] == "status == dead"


def test_form_of_name_input_entity_carries_example_and_pattern(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    body = api_client.get(
        "/api/templates/form", params={"kind": "entity", "id": "device"}
    ).json()

    assert body["name_input"] == {
        "example": "G-JJ-003",
        "pattern": "^[A-Z]{1,3}-[A-Z]{2}-[0-9]{3}$",
    }


def test_unknown_form_returns_404_form_not_found(api_client: ApiTestClient) -> None:
    response = api_client.get(
        "/api/templates/form", params={"kind": "action", "id": "new_run"}
    )

    assert response.status_code == 404
    assert _code(response) == "form_not_found"


# --- link options -------------------------------------------------------------------


def test_link_options_filter_dead_devices_and_pick_active_cooldown(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    devices = api_client.post(
        "/api/templates/link-options",
        json={"form": {"kind": "action", "id": "new_run"}, "field": "device"},
    ).json()
    cooldown = api_client.post(
        "/api/templates/link-options",
        json={
            "form": {"kind": "entity", "id": "run"},
            "field": "cooldown",
            "values": {"device": LIVE_DEVICE},
        },
    ).json()

    assert [item["name"] for item in devices["options"]] == [LIVE_DEVICE]
    assert devices["options"][0]["status"] == "measured"
    assert devices["default"] is None
    assert cooldown["default"] == ACTIVE_COOLDOWN
    assert cooldown["preferred"] == []


# --- preview and render -------------------------------------------------------------


def test_template_preview_routes_write_nothing(api_client: ApiTestClient) -> None:
    _activate(api_client, DEVICE_ELN)
    vault = _vault(api_client)
    before = _vault_state(vault)

    create = api_client.post("/api/templates/preview", json=_entity("cooldown"))
    patch = api_client.post(
        "/api/templates/preview",
        json={
            "form": {"kind": "action", "id": "set_device_status"},
            "values": {"status": "dead"},
            "target": LIVE_DEVICE,
        },
    )

    assert create.status_code == 200, create.json()
    assert create.json()["name"] == "CD-261006-01"
    assert set(create.json()["filled_keys"]) == {"fridge", "devices"}
    assert patch.status_code == 200, patch.json()
    assert patch.json()["filled_keys"] == ["death_cause"]
    assert _vault_state(vault) == before


def test_render_creates_note_with_marker_and_returns_201(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    response = api_client.post("/api/templates/render", json=_entity("cooldown"))

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["op"] == "create"
    assert body["path"] == "21_Cooldowns/CD-261006-01.md"
    assert set(body["filled_keys"]) == {"fridge", "devices"}
    assert body["auto_filled"] == ["date_start"]
    data = (_vault(api_client) / body["path"]).read_bytes()
    assert body["sha256"] == hashlib.sha256(data).hexdigest()
    assert f'fridge: "{UNCERTAIN}"' in data.decode()


def test_render_new_run_fills_cooldown_from_default_query(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    response = api_client.post(
        "/api/templates/render",
        json={
            "form": {"kind": "action", "id": "new_run"},
            "values": {"device": LIVE_DEVICE, "kind": "IV-gate"},
        },
    )

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["name"] == f"2026-10-06 R01 {LIVE_DEVICE} gate sweep"
    assert "cooldown" in body["auto_filled"]
    text = (_vault(api_client) / body["path"]).read_text(encoding="utf-8")
    assert f'cooldown: "[[{ACTIVE_COOLDOWN}]]"' in text


def test_render_missing_name_token_returns_422_name_token_missing(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)

    response = api_client.post(
        "/api/templates/render",
        json={"form": {"kind": "action", "id": "new_run"}, "values": {"kind": "PCARS"}},
    )

    assert response.status_code == 422
    assert _code(response) == "name_token_missing"
    assert response.json()["error"]["details"] == {"field": "device"}


def test_render_existing_name_returns_409_name_conflict(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)
    path = _vault(api_client) / f"14_Devices/{DEAD_DEVICE}.md"
    before = path.read_bytes()

    same_folder = api_client.post(
        "/api/templates/render", json={**_entity("device"), "name": DEAD_DEVICE}
    )
    other_folder = api_client.post(
        "/api/templates/render", json={**_entity("concept"), "name": "STK-A"}
    )

    assert same_folder.status_code == 409
    assert _code(same_folder) == "name_conflict"
    assert path.read_bytes() == before
    assert other_folder.status_code == 409
    assert _code(other_folder) == "name_conflict"
    assert other_folder.json()["error"]["details"] == {"path": "13_Stacks/STK-A.md"}


def test_render_plugin_or_system_key_returns_422_param_invalid(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(
        "/api/templates/render",
        json=_entity("measurement", technique="PL", peak_width=3.5),
    )

    assert response.status_code == 422
    assert _code(response) == "param_invalid"
    assert response.json()["error"]["details"] == {"field": "peak_width"}


def test_render_unknown_link_returns_422_unknown_link_target(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(
        "/api/templates/render",
        json=_entity("measurement", technique="PL", sample="Nowhere"),
    )

    assert response.status_code == 422
    assert _code(response) == "unknown_link_target"


def test_render_request_with_origin_key_returns_422(api_client: ApiTestClient) -> None:
    response = api_client.post(
        "/api/templates/render", json={**_entity("sample"), "origin": "agent"}
    )

    assert response.status_code == 422
    assert _code(response) == "validation_error"


# --- patch quick action -------------------------------------------------------------


def _status_action(**values: object) -> dict[str, object]:
    return {
        "form": {"kind": "action", "id": "set_device_status"},
        "values": values,
        "target": LIVE_DEVICE,
    }


def test_patch_action_without_if_match_returns_428(api_client: ApiTestClient) -> None:
    _activate(api_client, DEVICE_ELN)

    response = api_client.post(
        "/api/templates/render", json=_status_action(status="dead")
    )

    assert response.status_code == 428
    assert _code(response) == "precondition_required"


def test_device_status_action_fills_death_cause_with_marker(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)
    path = _vault(api_client) / DEVICE_PATH
    sha = hashlib.sha256(path.read_bytes()).hexdigest()

    response = api_client.post(
        "/api/templates/render",
        json=_status_action(status="dead", death_cause=""),
        headers={"If-Match": f'"{sha}"'},
    )

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["op"] == "patch"
    assert body["path"] == DEVICE_PATH
    assert body["filled_keys"] == ["death_cause"]
    text = path.read_text(encoding="utf-8")
    assert 'status: "dead"' in text
    assert f'death_cause: "{UNCERTAIN}"' in text
    assert body["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_patch_action_with_stale_if_match_returns_conflict_with_current(
    api_client: ApiTestClient,
) -> None:
    _activate(api_client, DEVICE_ELN)
    path = _vault(api_client) / DEVICE_PATH

    response = api_client.post(
        "/api/templates/render",
        json=_status_action(status="bonded"),
        headers={"If-Match": f'"{"0" * 64}"'},
    )

    assert response.status_code == 409
    details = response.json()["error"]["details"]
    assert details["expected_sha256"] == "0" * 64
    assert details["current"]["text"] == path.read_text(encoding="utf-8")


# --- validate -----------------------------------------------------------------------


def test_validate_reports_diagnostics_without_http_error(
    api_client: ApiTestClient,
) -> None:
    good = api_client.post(
        "/api/templates/validate", json={"text": "---\ntype: x\n---\n{{ a | yaml }}\n"}
    )
    bad = api_client.post(
        "/api/templates/validate", json={"text": "---\ntype: x\n---\n{{ a | nope }}\n"}
    )

    assert good.status_code == 200
    assert good.json() == {"valid": True, "diagnostics": []}
    assert bad.status_code == 200
    assert bad.json()["valid"] is False
    diagnostic = bad.json()["diagnostics"][0]
    assert diagnostic["severity"] == "error"
    assert diagnostic["line"] == 4


# --- batch import: limits and one commit per preview (api-jobs-data-1, -2) ----------

PREVIEW_URL = "/api/templates/batch/preview"
COMMIT_URL = "/api/templates/batch"
SAMPLE_CSV = b"date,material\n2026-10-06,graphene\n,hBN\n"
SAMPLE_PATHS = ["10_Samples/S-261006-03.md", "10_Samples/S-261006-04.md"]
SHORT_ROWS = 2000
OVERLAP_DELAY_S = 0.3
DEEP_BODY_LEVELS = 100_000


def _batch_preview(client: ApiTestClient, upload: bytes) -> httpx.Response:
    return client.post(
        PREVIEW_URL,
        files={"file": ("rows.csv", upload, "application/octet-stream")},
        data={"entity": "sample"},
    )


def _sample_notes(client: ApiTestClient) -> list[str]:
    folder = _vault(client) / "10_Samples"
    return sorted(f"10_Samples/{path.name}" for path in folder.glob("S-261006-*.md"))


def test_batch_preview_csv_with_too_many_columns_raises_size_limit(
    api_client: ApiTestClient,
) -> None:
    upload = ("," * MAX_COLUMNS + "\n" + "x\n" * SHORT_ROWS).encode()

    response = _batch_preview(api_client, upload)

    assert response.status_code == 413
    assert _code(response) == "size_limit"
    assert response.json()["error"]["details"]["limit_columns"] == MAX_COLUMNS


def test_batch_commit_same_job_twice_creates_rows_once(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _sample_notes(api_client)
    job_id = _batch_preview(api_client, SAMPLE_CSV).json()["job_id"]
    create_row = BatchImportService._create_row

    def slow_create_row(self: BatchImportService, *args: object) -> str | None:
        time.sleep(OVERLAP_DELAY_S)
        return create_row(self, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(BatchImportService, "_create_row", slow_create_row)
    responses: list[httpx.Response] = []

    def commit() -> None:
        responses.append(api_client.post(COMMIT_URL, json={"job_id": job_id}))

    threads = [threading.Thread(target=commit) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    responses.append(api_client.post(COMMIT_URL, json={"job_id": job_id}))

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 404, 404]
    created = [r.json()["created"] for r in responses if r.status_code == 200]
    assert created == [SAMPLE_PATHS]
    refused = [_code(r) for r in responses if r.status_code == 404]
    assert refused == ["import_expired", "import_expired"]
    assert _sample_notes(api_client) == sorted([*before, *SAMPLE_PATHS])


def test_batch_commit_failure_mid_batch_reports_created_rows_and_forgets_preview(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _sample_notes(api_client)
    job_id = _batch_preview(api_client, SAMPLE_CSV).json()["job_id"]
    next_sequence = VaultWriter.next_sequence
    calls: list[int] = []

    def flaky(self: VaultWriter, *args: object, **kwargs: object) -> int:
        calls.append(1)
        if len(calls) == 2:
            raise IndexNotReadyError("the index is being rebuilt")
        return next_sequence(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(VaultWriter, "next_sequence", flaky)

    failed = api_client.post(COMMIT_URL, json={"job_id": job_id})
    retried = api_client.post(COMMIT_URL, json={"job_id": job_id})

    assert failed.status_code == 409
    assert _code(failed) == "batch_partially_committed"
    details = failed.json()["error"]["details"]
    assert details["created"] == [SAMPLE_PATHS[0]]
    assert details["cause"] == "index_not_ready"
    assert details["batch_id"] in _git(_vault(api_client), "log", "-1", "--format=%s")
    assert retried.status_code == 404
    assert _code(retried) == "import_expired"
    assert _sample_notes(api_client) == sorted([*before, SAMPLE_PATHS[0]])


def test_batch_commit_deeply_nested_body_is_validation_error(
    api_client: ApiTestClient,
) -> None:
    body = {"job_id": "x", "skip_invalid": False}
    text = json.dumps(body)[:-1] + ', "deep": '
    text += "[" * DEEP_BODY_LEVELS + "]" * DEEP_BODY_LEVELS + "}"

    response = api_client.post(
        COMMIT_URL,
        content=text.encode(),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert _code(response) == "validation_error"


def _git(vault: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=vault, capture_output=True, text=True, check=True
    ).stdout
