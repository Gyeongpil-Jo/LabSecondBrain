"""``/api/templates`` (docs 05 3.4): forms, link options, preview, render, validate.

The app runs on a vault seeded from ``sample_vault/`` with ``computational-sim``
active. Quick actions, ``options_filter``, ``default_query`` and ``required_when``
are tested on a clone of it in the temporary user profile folder: the clone adds
a ``system`` link and an ``input`` default query to ``sim_run``, a
``retired_reason`` field to ``system`` and two quick actions, edited through the
registry's own file API (01 11), then becomes active the way the profile switch
does it.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from backend.core.batch_import import MAX_COLUMNS, BatchImportService
from backend.core.guardrails import WriteOrigin
from backend.core.note_file import UNCERTAIN
from backend.core.vault_indexer import IndexNotReadyError
from backend.core.vault_writer import VaultWriter
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    ApiTestClient,
    clone_builtin_profile,
)

if TYPE_CHECKING:
    import httpx2 as httpx

LIVE_SYSTEM: Final = "SYS-001"
RETIRED_SYSTEM: Final = "SYS-002"
LIVE_INPUT: Final = "INP-261110-01"
SYSTEM_PATH: Final = f"17_Systems/{LIVE_SYSTEM}.md"

PROFILE_FILE: Final = "profile.yaml"
SYSTEM_STATUS_LINE: Final = (
    "      - {key: status, type: enum, label: {ko: 상태, en: Status},"
    " default: prepared}\n"
)
RETIRED_REASON_LINE: Final = (
    "      - {key: retired_reason, type: text,"
    " label: {ko: 퇴역 사유, en: Retired reason},"
    ' required_when: "status == retired"}\n'
)
RUN_INPUT_LINE: Final = (
    "      - {key: input, type: link, label: {ko: 입력, en: Input},"
    " link_to: [sim_input]}\n"
)
RUN_SYSTEM_AND_INPUT_LINES: Final = (
    "      - {key: system, type: link, label: {ko: 계, en: System},"
    ' link_to: [system], options_filter: "status != retired"}\n'
    "      - {key: input, type: link, label: {ko: 입력, en: Input},"
    " link_to: [sim_input],\n"
    '         default_query: {entity: sim_input, where: "system == $system"}}\n'
)
QUICK_ACTIONS: Final = """quick_actions:
  - id: new_run
    title: {ko: 새 런, en: New run}
    action: create
    entity: sim_run
    fields: [system, kind, date]
  - id: set_system_status
    title: {ko: 계 상태 변경, en: Set system status}
    action: patch
    entity: system
    fields: [status, retired_reason]

"""
TEMPLATE_LINES: Final = {
    "templates/sim_run.knap.md": (
        "type: sim_run\n",
        "type: sim_run\nsystem: {{ system | wikilink | yaml }}\n",
    ),
    "templates/system.knap.md": (
        "status: {{ status | yaml }}\n",
        "status: {{ status | yaml }}\nretired_reason: {{ retired_reason | yaml }}\n",
    ),
}


def _code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


def _replace_once(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, old
    return text.replace(old, new)


def _clone_dir(client: ApiTestClient) -> Path:
    [report] = [r for r in client.ctx.registry.reports() if r.id == CLONE_PROFILE_ID]
    return Path(report.dir)


def _edit_clone_file(pack: Path, rel: str, edits: list[tuple[str, str]]) -> None:
    path = pack / rel
    text = path.read_text(encoding="utf-8")
    for old, new in edits:
        text = _replace_once(text, old, new)
    path.write_text(text, encoding="utf-8")


def _activate_clone(client: ApiTestClient) -> None:
    """Clone ``computational-sim``, add the form features, switch to the clone.

    The profile file and two templates change together (one file alone fails the
    trial render), so they are edited in the user folder as a person would edit
    them outside the app, and the registry reloads them.
    """
    registry = client.ctx.registry
    clone_builtin_profile(registry)
    pack = _clone_dir(client)
    _edit_clone_file(
        pack,
        PROFILE_FILE,
        [
            (SYSTEM_STATUS_LINE, SYSTEM_STATUS_LINE + RETIRED_REASON_LINE),
            (RUN_INPUT_LINE, RUN_SYSTEM_AND_INPUT_LINES),
            ("query_presets:\n", QUICK_ACTIONS + "query_presets:\n"),
        ],
    )
    for rel, edit in TEMPLATE_LINES.items():
        _edit_clone_file(pack, rel, [edit])
    reports = {report.id: report for report in registry.reload()}
    assert reports[CLONE_PROFILE_ID].valid, reports[CLONE_PROFILE_ID].errors
    registry.set_active(CLONE_PROFILE_ID)
    assert client.ctx.indexer is not None
    client.ctx.indexer.on_profiles_changed()


def _retire(client: ApiTestClient, name: str) -> None:
    """Mark a system retired the way an edit in the editor would."""
    rel = f"17_Systems/{name}.md"
    sha = hashlib.sha256((_vault(client) / rel).read_bytes()).hexdigest()
    writer = client.ctx.writer
    assert writer is not None
    with writer.batch(WriteOrigin.HUMAN_EDIT, "api:notes.patch", "retire") as batch:
        batch.patch_frontmatter(rel, {"status": "retired"}, if_match=sha)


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


def test_templates_list_names_entities_of_builtin_profile_without_quick_actions(
    api_client: ApiTestClient,
) -> None:
    body = api_client.get("/api/templates").json()

    assert body["profile_id"] == BUILTIN_PROFILE_ID
    entities = {item["type"]: item for item in body["entities"]}
    assert entities["sim_run"]["quick_capture"] is True
    assert entities["sim_run"]["name_input"] is False
    assert entities["codebase"]["name_input"] is True
    assert entities["literature_import"]["quick_capture"] is False
    assert entities["sim_run"]["label"] == {
        "ko": "시뮬레이션 런",
        "en": "Simulation run",
    }
    assert body["quick_actions"] == []


def test_templates_list_names_quick_actions_of_active_clone(
    api_client: ApiTestClient,
) -> None:
    _activate_clone(api_client)

    body = api_client.get("/api/templates").json()

    assert body["profile_id"] == CLONE_PROFILE_ID
    actions = {item["id"]: item for item in body["quick_actions"]}
    assert actions["set_system_status"]["action"] == "patch"
    assert actions["new_run"]["entity"] == "sim_run"


def test_form_schema_of_entity_lists_human_fields_with_widgets(
    api_client: ApiTestClient,
) -> None:
    _activate_clone(api_client)

    body = api_client.get(
        "/api/templates/form", params={"kind": "entity", "id": "sim_run"}
    ).json()

    assert body["action"] == "create"
    assert body["name_input"] is None
    assert body["target"] is None
    fields = {item["key"]: item for item in body["fields"]}
    assert list(fields) == [
        "system",
        "input",
        "date",
        "kind",
        "host",
        "job_id",
        "walltime_h",
        "data_path",
        "observable",
    ]
    assert fields["input"]["widget"] == "note"
    assert fields["input"]["required"] is True
    assert fields["input"]["dynamic_default"] is True
    assert fields["date"]["name_token"] is True
    assert fields["date"]["default"] == "2026-10-06"
    assert fields["kind"]["values"][0] == {
        "value": "md",
        "label": {"ko": "md", "en": "md"},
    }


def test_form_schema_of_patch_action_has_target_and_name_input_null(
    api_client: ApiTestClient,
) -> None:
    _activate_clone(api_client)

    body = api_client.get(
        "/api/templates/form", params={"kind": "action", "id": "set_system_status"}
    ).json()

    assert body["action"] == "patch"
    assert body["target"] == {"entity": "system", "filter": None}
    assert body["name_input"] is None
    fields = {item["key"]: item for item in body["fields"]}
    assert fields["status"]["values"][-1]["value"] == "retired"
    assert fields["retired_reason"]["required_when"] == "status == retired"


def test_form_of_name_input_entity_carries_example_and_pattern(
    api_client: ApiTestClient,
) -> None:
    body = api_client.get(
        "/api/templates/form", params={"kind": "entity", "id": "codebase"}
    ).json()

    assert body["name_input"] == {
        "example": "CODE-gromacs",
        "pattern": "^CODE-[A-Za-z0-9_-]+$",
    }


def test_unknown_form_returns_404_form_not_found(api_client: ApiTestClient) -> None:
    response = api_client.get(
        "/api/templates/form", params={"kind": "action", "id": "new_run"}
    )

    assert response.status_code == 404
    assert _code(response) == "form_not_found"


# --- link options -------------------------------------------------------------------


def test_link_options_filter_retired_systems_and_pick_input_of_system(
    api_client: ApiTestClient,
) -> None:
    _activate_clone(api_client)
    _retire(api_client, RETIRED_SYSTEM)

    systems = api_client.post(
        "/api/templates/link-options",
        json={"form": {"kind": "action", "id": "new_run"}, "field": "system"},
    ).json()
    run_input = api_client.post(
        "/api/templates/link-options",
        json={
            "form": {"kind": "entity", "id": "sim_run"},
            "field": "input",
            "values": {"system": LIVE_SYSTEM},
        },
    ).json()

    assert [item["name"] for item in systems["options"]] == [LIVE_SYSTEM]
    assert systems["options"][0]["status"] == "in_use"
    assert systems["default"] is None
    assert run_input["default"] == LIVE_INPUT
    assert run_input["preferred"] == []


# --- preview and render -------------------------------------------------------------


def test_template_preview_routes_write_nothing(api_client: ApiTestClient) -> None:
    _activate_clone(api_client)
    vault = _vault(api_client)
    before = _vault_state(vault)

    create = api_client.post("/api/templates/preview", json=_entity("sim_input"))
    patch = api_client.post(
        "/api/templates/preview",
        json={
            "form": {"kind": "action", "id": "set_system_status"},
            "values": {"status": "retired"},
            "target": LIVE_SYSTEM,
        },
    )

    assert create.status_code == 200, create.json()
    assert create.json()["name"] == "INP-261006-01"
    assert create.json()["filled_keys"] == ["system"]
    assert patch.status_code == 200, patch.json()
    assert patch.json()["filled_keys"] == ["retired_reason"]
    assert _vault_state(vault) == before


def test_render_creates_note_with_marker_and_returns_201(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post("/api/templates/render", json=_entity("sim_input"))

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["op"] == "create"
    assert body["path"] == "18_Sim_Inputs/INP-261006-01.md"
    assert body["filled_keys"] == ["system"]
    assert body["auto_filled"] == ["date"]
    data = (_vault(api_client) / body["path"]).read_bytes()
    assert body["sha256"] == hashlib.sha256(data).hexdigest()
    assert f'system: "{UNCERTAIN}"' in data.decode()


def test_render_new_run_fills_input_from_default_query(
    api_client: ApiTestClient,
) -> None:
    _activate_clone(api_client)

    response = api_client.post(
        "/api/templates/render",
        json={
            "form": {"kind": "action", "id": "new_run"},
            "values": {"system": LIVE_SYSTEM, "kind": "md"},
        },
    )

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["name"] == "SIM-261006-01"
    assert "input" in body["auto_filled"]
    text = (_vault(api_client) / body["path"]).read_text(encoding="utf-8")
    assert f'input: "[[{LIVE_INPUT}]]"' in text
    assert f'system: "[[{LIVE_SYSTEM}]]"' in text


def test_render_missing_name_token_returns_422_name_token_missing(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(
        "/api/templates/render",
        json=_entity("literature", topics=["RMSD"]),
    )

    assert response.status_code == 422
    assert _code(response) == "name_token_missing"
    assert response.json()["error"]["details"] == {"field": "citekey"}


def test_render_existing_name_returns_409_name_conflict(
    api_client: ApiTestClient,
) -> None:
    path = _vault(api_client) / "15_Codebases/CODE-gromacs.md"
    before = path.read_bytes()

    same_folder = api_client.post(
        "/api/templates/render", json={**_entity("codebase"), "name": "CODE-gromacs"}
    )
    other_folder = api_client.post(
        "/api/templates/render", json={**_entity("concept"), "name": LIVE_SYSTEM}
    )

    assert same_folder.status_code == 409
    assert _code(same_folder) == "name_conflict"
    assert path.read_bytes() == before
    assert other_folder.status_code == 409
    assert _code(other_folder) == "name_conflict"
    assert other_folder.json()["error"]["details"] == {"path": SYSTEM_PATH}


def test_render_plugin_or_system_key_returns_422_param_invalid(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(
        "/api/templates/render",
        json=_entity("sim_run", kind="md", rmsd_mean=0.5),
    )

    assert response.status_code == 422
    assert _code(response) == "param_invalid"
    assert response.json()["error"]["details"] == {"field": "rmsd_mean"}


def test_render_unknown_link_returns_422_unknown_link_target(
    api_client: ApiTestClient,
) -> None:
    response = api_client.post(
        "/api/templates/render",
        json=_entity("sim_run", kind="md", input="Nowhere"),
    )

    assert response.status_code == 422
    assert _code(response) == "unknown_link_target"


def test_render_request_with_origin_key_returns_422(api_client: ApiTestClient) -> None:
    response = api_client.post(
        "/api/templates/render", json={**_entity("system"), "origin": "agent"}
    )

    assert response.status_code == 422
    assert _code(response) == "validation_error"


# --- patch quick action -------------------------------------------------------------


def _status_action(**values: object) -> dict[str, object]:
    return {
        "form": {"kind": "action", "id": "set_system_status"},
        "values": values,
        "target": LIVE_SYSTEM,
    }


def test_patch_action_without_if_match_returns_428(api_client: ApiTestClient) -> None:
    _activate_clone(api_client)

    response = api_client.post(
        "/api/templates/render", json=_status_action(status="retired")
    )

    assert response.status_code == 428
    assert _code(response) == "precondition_required"


def test_system_status_action_fills_retired_reason_with_marker(
    api_client: ApiTestClient,
) -> None:
    _activate_clone(api_client)
    path = _vault(api_client) / SYSTEM_PATH
    sha = hashlib.sha256(path.read_bytes()).hexdigest()

    response = api_client.post(
        "/api/templates/render",
        json=_status_action(status="retired", retired_reason=""),
        headers={"If-Match": f'"{sha}"'},
    )

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["op"] == "patch"
    assert body["path"] == SYSTEM_PATH
    assert body["filled_keys"] == ["retired_reason"]
    text = path.read_text(encoding="utf-8")
    assert 'status: "retired"' in text
    assert f'retired_reason: "{UNCERTAIN}"' in text
    assert body["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_patch_action_with_stale_if_match_returns_conflict_with_current(
    api_client: ApiTestClient,
) -> None:
    _activate_clone(api_client)
    path = _vault(api_client) / SYSTEM_PATH

    response = api_client.post(
        "/api/templates/render",
        json=_status_action(status="prepared"),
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
BATCH_CSV = b"system,date,ensemble\nSYS-001,2026-10-06,NPT\nSYS-002,,NVT\n"
BATCH_PATHS = ["18_Sim_Inputs/INP-261006-01.md", "18_Sim_Inputs/INP-261006-02.md"]
SHORT_ROWS = 2000
OVERLAP_DELAY_S = 0.3
DEEP_BODY_LEVELS = 100_000


def _batch_preview(client: ApiTestClient, upload: bytes) -> httpx.Response:
    return client.post(
        PREVIEW_URL,
        files={"file": ("rows.csv", upload, "application/octet-stream")},
        data={"entity": "sim_input"},
    )


def _input_notes(client: ApiTestClient) -> list[str]:
    folder = _vault(client) / "18_Sim_Inputs"
    return sorted(
        f"18_Sim_Inputs/{path.name}" for path in folder.glob("INP-261006-*.md")
    )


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
    before = _input_notes(api_client)
    job_id = _batch_preview(api_client, BATCH_CSV).json()["job_id"]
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
    assert created == [BATCH_PATHS]
    refused = [_code(r) for r in responses if r.status_code == 404]
    assert refused == ["import_expired", "import_expired"]
    assert _input_notes(api_client) == sorted([*before, *BATCH_PATHS])


def test_batch_commit_failure_mid_batch_reports_created_rows_and_forgets_preview(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _input_notes(api_client)
    job_id = _batch_preview(api_client, BATCH_CSV).json()["job_id"]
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
    assert details["created"] == [BATCH_PATHS[0]]
    assert details["cause"] == "index_not_ready"
    assert details["batch_id"] in _git(_vault(api_client), "log", "-1", "--format=%s")
    assert retried.status_code == 404
    assert _code(retried) == "import_expired"
    assert _input_notes(api_client) == sorted([*before, BATCH_PATHS[0]])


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
