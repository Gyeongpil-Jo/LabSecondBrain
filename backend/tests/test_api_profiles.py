"""``/api/profiles`` (docs 05 3.12, 01 chapters 11 and 12).

The app runs on a vault seeded from ``sample_vault/`` with ``computational-sim``
(the one built-in pack) active and an empty user profile folder. Clones of the
built-in pack carry its plugin, so switching to one needs the plugin trust flow;
tests that need a second installed profile clone it and confirm the trust
through the API (``_second_profile``).
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from backend.api.ws import EVENTS_PATH, PROFILES_CHANGED
from backend.core.vault_indexer import Indexer
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
)

if TYPE_CHECKING:
    import httpx2 as httpx

BUILTIN = BUILTIN_PROFILE_ID
SECOND_ID = CLONE_PROFILE_ID
"""A trusted clone of the built-in pack: the second installed profile."""
CLONE_ID = "my-lab"
PROFILE_YAML = "profile.yaml"
PLUGIN_FILE = "plugins/trajectory_summary.py"
MARKER = "test.marker"
OLD_NAME_LINE = "name: {ko: 계산 시뮬레이션, en: Computational simulation}"
NEW_NAME_LINE = "name: {ko: 우리 실험실, en: Our lab}"


def _code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


def _clone(client: ApiTestClient, new_id: str = CLONE_ID) -> httpx.Response:
    return client.post(f"/api/profiles/{BUILTIN}/clone", json={"new_id": new_id})


def _second_profile(client: ApiTestClient) -> str:
    """Clone the built-in pack and confirm its plugin trust through the API."""
    assert _clone(client, SECOND_ID).status_code == 201
    _wait_index_ready(client)
    files = client.get(f"/api/profiles/{SECOND_ID}/plugins").json()["files"]
    shown = [{"path": f["path"], "sha256": f["sha256"]} for f in files]
    trusted = client.post(f"/api/profiles/{SECOND_ID}/trust", json={"files": shown})
    assert trusted.status_code == 200, trusted.json()
    assert trusted.json()["trust"] == "confirmed"
    return SECOND_ID


def _file_url(profile_id: str) -> str:
    return f"/api/profiles/{profile_id}/file"


def _read_yaml(client: ApiTestClient, profile_id: str) -> httpx.Response:
    return client.get(_file_url(profile_id), params={"path": PROFILE_YAML})


def _wait_index_ready(client: ApiTestClient) -> None:
    assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


# --- list, detail, reload -----------------------------------------------------------


def test_profiles_list_names_builtins_and_active(api_client: ApiTestClient) -> None:
    body = api_client.get("/api/profiles").json()

    assert body["active"] == BUILTIN
    items = {item["id"]: item for item in body["items"]}
    assert set(items) == {BUILTIN}
    assert items[BUILTIN]["active"] is True
    assert items[BUILTIN]["editable"] is False
    assert items[BUILTIN]["trust"] == "not_required"


def test_profile_detail_carries_snapshot_and_unknown_is_404(
    api_client: ApiTestClient,
) -> None:
    second = _second_profile(api_client)
    detail = api_client.get(f"/api/profiles/{second}")
    missing = api_client.get("/api/profiles/no-such-profile")

    assert detail.status_code == 200
    body = detail.json()
    assert body["id"] == second
    assert body["active"] is False
    assert "sim_run" in body["profile"]["entities"]
    assert missing.status_code == 404
    assert _code(missing) == "profile_not_found"


def test_profiles_reload_returns_listing(api_client: ApiTestClient) -> None:
    response = api_client.post("/api/profiles/reload")

    assert response.status_code == 200
    assert response.json()["active"] == BUILTIN
    _wait_index_ready(api_client)


# --- clone --------------------------------------------------------------------------


def test_profile_clone_creates_user_pack_that_needs_trust(
    api_client: ApiTestClient,
) -> None:
    response = _clone(api_client)

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["id"] == CLONE_ID
    assert body["source"] == "user"
    assert body["cloned_from"] == BUILTIN
    assert body["editable"] is True
    assert body["trust"] == "required"
    listed = {item["id"] for item in api_client.get("/api/profiles").json()["items"]}
    assert CLONE_ID in listed
    _wait_index_ready(api_client)


def test_profile_clone_taken_or_bad_id_is_refused(api_client: ApiTestClient) -> None:
    taken = _clone(api_client, BUILTIN)
    bad = _clone(api_client, "Bad Id")

    assert taken.status_code == 409
    assert _code(taken) == "profile_id_taken"
    assert bad.status_code == 422
    assert _code(bad) == "bad_id"


# --- files ----------------------------------------------------------------------------


def test_profile_files_list_marks_plugins_not_editable(
    api_client: ApiTestClient,
) -> None:
    assert _clone(api_client).status_code == 201

    items = api_client.get(f"/api/profiles/{CLONE_ID}/files").json()["items"]

    by_path = {item["path"]: item for item in items}
    assert by_path[PROFILE_YAML]["editable"] is True
    assert by_path[PLUGIN_FILE]["editable"] is False
    _wait_index_ready(api_client)


def test_profile_file_read_returns_etag_and_plugin_source_is_403(
    api_client: ApiTestClient,
) -> None:
    response = _read_yaml(api_client, BUILTIN)
    plugin = api_client.get(_file_url(BUILTIN), params={"path": PLUGIN_FILE})

    assert response.status_code == 200
    body = response.json()
    assert body["editable"] is False
    assert OLD_NAME_LINE in body["text"]
    assert response.headers["etag"] == f'"{body["sha256"]}"'
    assert plugin.status_code == 403
    assert _code(plugin) == "file_not_editable"


def test_profile_file_save_on_builtin_is_read_only(api_client: ApiTestClient) -> None:
    current = _read_yaml(api_client, BUILTIN).json()

    response = api_client.put(
        _file_url(BUILTIN),
        params={"path": PROFILE_YAML},
        json={"text": current["text"]},
        headers={"If-Match": f'"{current["sha256"]}"'},
    )

    assert response.status_code == 403
    assert _code(response) == "profile_read_only"


def test_profile_file_save_with_if_match_updates_clone(
    api_client: ApiTestClient,
) -> None:
    assert _clone(api_client).status_code == 201
    current = _read_yaml(api_client, CLONE_ID).json()
    text = current["text"].replace(OLD_NAME_LINE, NEW_NAME_LINE)

    response = api_client.put(
        _file_url(CLONE_ID),
        params={"path": PROFILE_YAML},
        json={"text": text},
        headers={"If-Match": f'"{current["sha256"]}"'},
    )

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["report"]["valid"] is True
    assert body["sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert response.headers["etag"] == f'"{body["sha256"]}"'
    detail = api_client.get(f"/api/profiles/{CLONE_ID}").json()
    assert detail["name"] == {"ko": "우리 실험실", "en": "Our lab"}
    _wait_index_ready(api_client)


def test_profile_file_save_with_stale_if_match_returns_conflict_with_current(
    api_client: ApiTestClient,
) -> None:
    assert _clone(api_client).status_code == 201
    current = _read_yaml(api_client, CLONE_ID).json()

    stale = api_client.put(
        _file_url(CLONE_ID),
        params={"path": PROFILE_YAML},
        json={"text": current["text"]},
        headers={"If-Match": f'"{"0" * 64}"'},
    )
    missing = api_client.put(
        _file_url(CLONE_ID), params={"path": PROFILE_YAML}, json={"text": "x"}
    )

    assert stale.status_code == 409
    details = stale.json()["error"]["details"]
    assert _code(stale) == "write_conflict"
    assert details["actual_sha256"] == current["sha256"]
    assert details["current"] == {"sha256": current["sha256"], "text": current["text"]}
    assert missing.status_code == 409
    assert _code(missing) == "file_exists"
    _wait_index_ready(api_client)


def test_profile_file_save_invalid_text_is_profile_invalid_and_keeps_file(
    api_client: ApiTestClient,
) -> None:
    assert _clone(api_client).status_code == 201
    current = _read_yaml(api_client, CLONE_ID).json()

    response = api_client.put(
        _file_url(CLONE_ID),
        params={"path": PROFILE_YAML},
        json={"text": "schema_version: 1\nid: my-lab\n"},
        headers={"If-Match": f'"{current["sha256"]}"'},
    )

    assert response.status_code == 422
    assert _code(response) == "profile_invalid"
    report = response.json()["error"]["details"]["report"]
    assert report["valid"] is False
    assert report["errors"]
    assert _read_yaml(api_client, CLONE_ID).json()["sha256"] == current["sha256"]
    _wait_index_ready(api_client)


def test_profile_validate_checks_draft_without_saving(
    api_client: ApiTestClient,
) -> None:
    assert _clone(api_client).status_code == 201
    current = _read_yaml(api_client, CLONE_ID).json()

    good = api_client.post(f"/api/profiles/{CLONE_ID}/validate", json={})
    draft = api_client.post(
        f"/api/profiles/{CLONE_ID}/validate",
        json={"files": {PROFILE_YAML: "schema_version: 1\nid: my-lab\n"}},
    )

    assert good.status_code == 200
    assert good.json()["valid"] is True
    assert draft.status_code == 200
    assert draft.json()["valid"] is False
    assert _read_yaml(api_client, CLONE_ID).json()["sha256"] == current["sha256"]
    _wait_index_ready(api_client)


# --- plugin trust and the active switch --------------------------------------------


def test_profile_trust_flow_allows_switch_to_clone(api_client: ApiTestClient) -> None:
    assert _clone(api_client).status_code == 201
    _wait_index_ready(api_client)

    refused = api_client.put("/api/profiles/active", json={"profile_id": CLONE_ID})
    files = refused.json()["error"]["details"]["files"]
    changed = api_client.post(
        f"/api/profiles/{CLONE_ID}/trust",
        json={"files": [{"path": PLUGIN_FILE, "sha256": "0" * 64}]},
    )
    confirmed = api_client.post(
        f"/api/profiles/{CLONE_ID}/trust",
        json={"files": [{"path": f["path"], "sha256": f["sha256"]} for f in files]},
    )
    switched = api_client.put("/api/profiles/active", json={"profile_id": CLONE_ID})

    assert refused.status_code == 409
    assert _code(refused) == "plugin_trust_required"
    assert [f["path"] for f in files] == [PLUGIN_FILE]
    assert changed.status_code == 409
    assert _code(changed) == "plugin_files_changed"
    assert changed.json()["error"]["details"]["files"] == files
    assert confirmed.status_code == 200
    assert confirmed.json()["trust"] == "confirmed"
    plugins = api_client.get(f"/api/profiles/{CLONE_ID}/plugins").json()
    assert plugins["trust"] == "confirmed"
    assert switched.status_code == 200, switched.json()
    assert switched.json()["active"] == CLONE_ID
    _wait_index_ready(api_client)


def test_profile_switch_rebuilds_index_and_sends_profiles_changed(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str | None] = []
    original = Indexer.on_profiles_changed

    def spy(indexer: Indexer) -> bool:
        calls.append(api_client.ctx.registry.active_id())
        return original(indexer)

    second = _second_profile(api_client)
    monkeypatch.setattr(Indexer, "on_profiles_changed", spy)

    with api_client.websocket_connect(EVENTS_PATH) as ws:
        assert ws.receive_json()["type"] == "hello"
        response = api_client.put("/api/profiles/active", json={"profile_id": second})
        _wait_index_ready(api_client)
        api_client.ctx.hub.publish(MARKER, {})
        seen = []
        while (message := ws.receive_json())["type"] != MARKER:
            seen.append(message)

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["active"] == second
    assert body["status"]["index"] == "building"
    assert body["status"]["active_profile"] == second
    assert calls == [second]
    changed = [m for m in seen if m["type"] == PROFILES_CHANGED]
    assert [m["data"] for m in changed] == [{"active": second}]
    vault_yaml = api_client.ctx.vault_state.vault_path / ".labsb" / "vault.yaml"
    assert f"active_profile: {second}" in vault_yaml.read_text(encoding="utf-8")
    templates = api_client.get("/api/templates").json()
    assert templates["profile_id"] == second


def test_profile_switch_to_unknown_is_404_and_keeps_active(
    api_client: ApiTestClient,
) -> None:
    response = api_client.put("/api/profiles/active", json={"profile_id": "nope"})

    assert response.status_code == 404
    assert _code(response) == "profile_not_found"
    assert api_client.ctx.registry.active_id() == BUILTIN


def test_profile_switch_to_same_profile_does_not_rebuild(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[float] = []
    monkeypatch.setattr(
        Indexer, "on_profiles_changed", lambda _indexer: calls.append(time.time())
    )

    response = api_client.put("/api/profiles/active", json={"profile_id": BUILTIN})

    assert response.status_code == 200
    assert response.json()["status"]["index"] == "ready"
    assert calls == []


# --- AppContext.apply_profile_change (03 1.3) ----------------------------------------


def _listen(client: ApiTestClient) -> list[str | None]:
    calls: list[str | None] = []
    client.ctx.add_profile_listener(
        lambda: calls.append(client.ctx.registry.active_id())
    )
    return calls


def test_profile_switch_calls_profile_listeners(api_client: ApiTestClient) -> None:
    second = _second_profile(api_client)
    calls = _listen(api_client)

    response = api_client.put("/api/profiles/active", json={"profile_id": second})

    assert response.status_code == 200, response.json()
    assert calls == [second]
    _wait_index_ready(api_client)


def test_profile_switch_to_same_profile_does_not_call_profile_listeners(
    api_client: ApiTestClient,
) -> None:
    calls = _listen(api_client)

    response = api_client.put("/api/profiles/active", json={"profile_id": BUILTIN})

    assert response.status_code == 200
    assert calls == []


def test_profile_reload_and_clone_call_profile_listeners(
    api_client: ApiTestClient,
) -> None:
    calls = _listen(api_client)

    assert api_client.post("/api/profiles/reload").status_code == 200
    _wait_index_ready(api_client)
    assert _clone(api_client).status_code == 201

    assert calls == [BUILTIN, BUILTIN]
    _wait_index_ready(api_client)


def test_profile_file_save_with_new_attachments_folder_reaches_writer(
    api_client: ApiTestClient,
) -> None:
    assert _clone(api_client).status_code == 201
    _wait_index_ready(api_client)
    current = _read_yaml(api_client, CLONE_ID).json()
    text = current["text"].replace(
        "attachments: _attachments\n", "attachments: _media\n"
    )
    assert text != current["text"]

    response = api_client.put(
        _file_url(CLONE_ID),
        params={"path": PROFILE_YAML},
        json={"text": text},
        headers={"If-Match": f'"{current["sha256"]}"'},
    )

    assert response.status_code == 200, response.json()
    writer = api_client.ctx.writer
    assert writer is not None
    assert "_media" in writer.paths.attachment_dirs
    _wait_index_ready(api_client)


# --- pack confinement and server paths (review api-security-1, -5) -----------------


def _link_folder_out(pack: Path, folder: str, outside: Path) -> None:
    (pack / folder).rename(outside)
    (pack / folder).symlink_to(outside, target_is_directory=True)


def test_user_pack_with_symlinked_plugins_dir_cannot_skip_trust(
    api_client: ApiTestClient, user_profiles_dir: Path
) -> None:
    assert _clone(api_client).status_code == 201
    pack = user_profiles_dir / CLONE_ID
    _link_folder_out(pack, "plugins", pack / "lib")
    assert api_client.post("/api/profiles/reload").status_code == 200

    plugins = api_client.get(f"/api/profiles/{CLONE_ID}/plugins").json()
    switched = api_client.put("/api/profiles/active", json={"profile_id": CLONE_ID})

    assert plugins["trust"] == "required"
    assert switched.status_code in (409, 422)
    assert _code(switched) in ("plugin_trust_required", "profile_invalid")
    assert api_client.get("/api/profiles").json()["active"] == BUILTIN
    _wait_index_ready(api_client)


def test_save_file_through_symlinked_templates_dir_is_refused(
    api_client: ApiTestClient, user_profiles_dir: Path, tmp_path: Path
) -> None:
    assert _clone(api_client).status_code == 201
    outside = tmp_path / "linked_templates"
    _link_folder_out(user_profiles_dir / CLONE_ID, "templates", outside)
    path = "templates/x.knap.md"

    saved = api_client.put(
        _file_url(CLONE_ID), params={"path": path}, json={"text": "# x\n"}
    )
    read = api_client.get(_file_url(CLONE_ID), params={"path": path})
    existing = api_client.get(
        _file_url(CLONE_ID), params={"path": "templates/sample.knap.md"}
    )

    assert saved.status_code in (403, 404)
    assert _code(saved) in ("file_not_editable", "path_not_found")
    assert not (outside / "x.knap.md").exists()
    assert read.status_code == 404
    assert existing.status_code == 404
    _wait_index_ready(api_client)


def test_profile_file_conflict_carries_actual_mtime(
    api_client: ApiTestClient, user_profiles_dir: Path
) -> None:
    assert _clone(api_client).status_code == 201
    current = _read_yaml(api_client, CLONE_ID).json()

    stale = api_client.put(
        _file_url(CLONE_ID),
        params={"path": PROFILE_YAML},
        json={"text": current["text"]},
        headers={"If-Match": f'"{"0" * 64}"'},
    )

    mtime = stale.json()["error"]["details"]["actual_mtime"]
    assert isinstance(mtime, str)
    on_disk = (user_profiles_dir / CLONE_ID / PROFILE_YAML).stat().st_mtime
    assert datetime.fromisoformat(mtime).timestamp() == int(on_disk)
    _wait_index_ready(api_client)


def test_profile_payloads_carry_no_server_path(
    api_client: ApiTestClient, user_profiles_dir: Path
) -> None:
    assert _clone(api_client).status_code == 201
    current = _read_yaml(api_client, CLONE_ID).json()
    server_root = str(user_profiles_dir.parent)

    invalid = api_client.put(
        _file_url(CLONE_ID),
        params={"path": PROFILE_YAML},
        json={"text": "schema_version: 1\nid: my-lab\n"},
        headers={"If-Match": f'"{current["sha256"]}"'},
    )
    validated = api_client.post(f"/api/profiles/{CLONE_ID}/validate", json={})
    listing = api_client.get("/api/profiles")
    detail = api_client.get(f"/api/profiles/{CLONE_ID}")

    assert invalid.json()["error"]["details"]["report"]["dir"] == CLONE_ID
    assert validated.json()["dir"] == CLONE_ID
    for response in (invalid, validated, listing, detail):
        assert server_root not in response.text
    _wait_index_ready(api_client)
