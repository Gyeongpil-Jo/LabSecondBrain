"""Notes, search and pending routes (docs 05 3.2)."""

from __future__ import annotations

import hashlib
import os
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from backend.core.vault_indexer import Indexer
from backend.core.vault_writer import WriteBatch, WriteResult
from backend.tests.conftest import ApiTestClient

if TYPE_CHECKING:
    import httpx2 as httpx

SAMPLE: Final = "10_Samples/S-261006-01.md"
RAMAN: Final = "20_Measurements/Raman/Raman-261006-01.md"
PROJECT: Final = "70_Projects/트위스트 이중층 그래핀.md"
CANVAS: Final = "90_Dashboards/Device lineage.canvas"
STALE_SHA: Final = "0" * 64
LARGE_NOTE_BYTES: Final = 6 * 1024 * 1024

TREE_FILE_KEYS: Final = {
    "path",
    "name",
    "ext",
    "type",
    "title",
    "mtime",
    "size",
    "generated_by",
    "fm_state",
}
NOTE_DOC_KEYS: Final = {
    "path",
    "name",
    "sha256",
    "mtime",
    "size",
    "text",
    "body_offset",
    "fm_state",
    "fm_error",
    "type",
    "properties",
    "entity",
    "path_class",
    "generated",
    "read_only",
}
SAVE_RESULT_KEYS: Final = {
    "path",
    "name",
    "sha256",
    "mtime",
    "changed",
    "fm_state",
    "fm_error",
}
PROPERTY_KEYS: Final = {"key", "type", "value", "raw", "declared", "issue"}
FIELD_DEF_KEYS: Final = {
    "key",
    "type",
    "label",
    "values",
    "link_to",
    "options_filter",
    "default",
    "default_query",
    "unit",
    "owner",
    "in_form",
    "required_when",
    "inverse_of",
}
CONFLICT_KEYS: Final = {
    "path",
    "expected_sha256",
    "actual_sha256",
    "actual_mtime",
    "current",
}
SEARCH_HIT_KEYS: Final = {
    "path",
    "name",
    "title",
    "type",
    "snippet",
    "score",
    "generated_by",
}
NAME_HIT_KEYS: Final = {"name", "path", "title", "type", "ext", "unique"}
OUTLINK_KEYS: Final = {
    "name",
    "path",
    "field",
    "kind",
    "subpath",
    "display",
    "line",
    "ambiguous",
    "target_type",
}
BACKLINK_KEYS: Final = {"name", "path", "title", "type", "field", "kind", "line"}
LINEAGE_KEYS: Final = {
    "type",
    "profile_id",
    "in_active_profile",
    "parents",
    "children",
    "warnings",
}
PENDING_KEYS: Final = {
    "id",
    "path",
    "reason",
    "created_at",
    "origin_detail",
    "action",
    "dismissed",
    "current",
    "proposed",
}


# --- helpers ------------------------------------------------------------------------


@pytest.fixture
def client(api_client: ApiTestClient) -> Iterator[ApiTestClient]:
    yield api_client


def _vault(client: ApiTestClient) -> Path:
    return client.ctx.settings.vault_path


def _indexer(client: ApiTestClient) -> Indexer:
    indexer = client.ctx.indexer
    assert indexer is not None
    return indexer


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _disk(client: ApiTestClient, rel: str) -> bytes:
    return (_vault(client) / rel).read_bytes()


def _put_file(client: ApiTestClient, rel: str, data: bytes) -> None:
    """Write a file behind the app's back (as Obsidian would) and index it."""
    target = _vault(client) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    _indexer(client).refresh_paths([rel])


def _code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def _details(response: httpx.Response) -> dict[str, object]:
    details = response.json()["error"]["details"]
    assert isinstance(details, dict)
    return details


def _etag(sha: str) -> dict[str, str]:
    return {"If-Match": f'"{sha}"'}


def _read(client: ApiTestClient, rel: str) -> dict[str, object]:
    response = client.get("/api/notes/file", params={"path": rel})
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict)
    return body


# --- tree ---------------------------------------------------------------------------


def test_tree_default_lists_notes_and_canvases_as_tree_files(
    client: ApiTestClient,
) -> None:
    response = client.get("/api/notes/tree")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"folders", "items", "truncated"}
    assert body["truncated"] is False
    paths = {item["path"] for item in body["items"]}
    assert {SAMPLE, CANVAS, PROJECT} <= paths
    assert all(set(item) == TREE_FILE_KEYS for item in body["items"])
    assert all(item["ext"] in ("md", "canvas") for item in body["items"])
    assert "10_Samples" in body["folders"]
    assert "20_Measurements/Raman" in body["folders"]
    sample = next(item for item in body["items"] if item["path"] == SAMPLE)
    assert sample["type"] == "sample"
    assert sample["fm_state"] == "ok"
    assert sample["title"] == "S-261006-01"


def test_tree_with_attachment_kind_includes_attachments(client: ApiTestClient) -> None:
    _put_file(client, "_attachments/plot.png", b"\x89PNG")

    response = client.get("/api/notes/tree", params={"kinds": "md,attachment"})

    assert response.status_code == 200
    items = {item["path"]: item for item in response.json()["items"]}
    assert "_attachments/plot.png" in items
    assert items["_attachments/plot.png"]["title"] == "plot.png"
    assert CANVAS not in items


def test_tree_with_unknown_kind_returns_422(client: ApiTestClient) -> None:
    response = client.get("/api/notes/tree", params={"kinds": "md,folder"})

    assert response.status_code == 422
    assert _code(response) == "validation_error"


def test_tree_while_index_builds_returns_503_with_retry_after(
    client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_indexer(client), "_status", "building")

    response = client.get("/api/notes/tree")

    assert response.status_code == 503
    assert _code(response) == "index_not_ready"
    assert response.headers["retry-after"] == "2"


# --- read ---------------------------------------------------------------------------


def test_read_note_returns_note_doc_with_etag(client: ApiTestClient) -> None:
    response = client.get("/api/notes/file", params={"path": SAMPLE})

    assert response.status_code == 200
    doc = response.json()
    data = _disk(client, SAMPLE)
    assert set(doc) == NOTE_DOC_KEYS
    assert doc["path"] == SAMPLE
    assert doc["name"] == "S-261006-01"
    assert doc["sha256"] == _sha(data)
    assert response.headers["etag"] == f'"{_sha(data)}"'
    assert doc["size"] == len(data)
    assert doc["text"] == data.decode("utf-8")
    assert doc["text"][doc["body_offset"] :].startswith("# S-261006-01")
    assert doc["fm_state"] == "ok"
    assert doc["fm_error"] is None
    assert doc["type"] == "sample"
    assert doc["read_only"] is None
    assert doc["generated"] is None
    assert doc["path_class"] == "entity_note"
    assert doc["mtime"].endswith("+09:00")
    keys = [prop["key"] for prop in doc["properties"]]
    assert keys == ["type", "date", "material", "substrate", "measurements", "projects"]
    assert all(set(prop) == PROPERTY_KEYS for prop in doc["properties"])
    measurements = doc["properties"][4]
    assert measurements["type"] == "link_list"
    assert measurements["value"][0] == "[[Raman-261006-01]]"


def test_read_note_entity_carries_localized_field_defs(client: ApiTestClient) -> None:
    doc = _read(client, RAMAN)

    entity = doc["entity"]
    assert isinstance(entity, dict)
    assert entity["profile_id"] == "evidence-lab"
    assert entity["type"] == "measurement"
    assert set(entity["label"]) == {"ko", "en"}
    fields = {item["key"]: item for item in entity["fields"]}
    assert all(set(item) == FIELD_DEF_KEYS for item in fields.values())
    assert all(set(item["label"]) == {"ko", "en"} for item in fields.values())
    assert fields["status"]["values"] == ["raw", "processed"]
    assert fields["sample"]["type"] == "link"


def test_read_note_body_offset_counts_utf16_units(client: ApiTestClient) -> None:
    text = '---\ntitle: "🧪 test"\n---\n# Body\n'
    _put_file(client, "00_Inbox/emoji.md", text.encode("utf-8"))

    doc = _read(client, "00_Inbox/emoji.md")

    python_offset = text.index("# Body")
    assert doc["body_offset"] == python_offset + 1  # the emoji is two UTF-16 units


def test_read_korean_note_returns_nfc_path(client: ApiTestClient) -> None:
    nfd = unicodedata.normalize("NFD", PROJECT)

    response = client.get("/api/notes/file", params={"path": nfd})

    assert response.status_code == 200
    assert response.json()["path"] == PROJECT
    assert response.json()["name"] == "트위스트 이중층 그래핀"


def test_read_note_stored_with_nfd_name_resolves_from_nfc_request(
    client: ApiTestClient,
) -> None:
    nfc_name = "00_Inbox/박막 메모.md"
    disk_name = unicodedata.normalize("NFD", nfc_name)
    target = _vault(client) / disk_name
    target.write_bytes(b"# memo\n")
    stored = os.listdir(target.parent)
    if unicodedata.normalize("NFD", "박막 메모.md") not in stored:
        pytest.skip("the file system normalised the name on write")

    response = client.get("/api/notes/file", params={"path": nfc_name})

    assert response.status_code == 200
    assert response.json()["path"] == nfc_name
    assert response.json()["text"] == "# memo\n"


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        ("../outside.md", 400, "path_traversal"),
        ("10_Samples/../10_Samples/S-261006-01.md", 400, "path_traversal"),
        ("/etc/hosts", 400, "path_absolute"),
        ("~/notes.md", 400, "path_absolute"),
        ("10_Samples\\S-261006-01.md", 400, "path_backslash"),
        (".obsidian/app.json", 400, "path_dot_component"),
        (".labsb/audit_log.jsonl", 400, "path_dot_component"),
        ("", 400, "path_empty"),
        ("10_Samples/missing.md", 404, "path_not_found"),
        ("10_Samples", 400, "path_is_directory"),
    ],
)
def test_read_note_with_bad_path_returns_path_error(
    client: ApiTestClient, path: str, status: int, code: str
) -> None:
    response = client.get("/api/notes/file", params={"path": path})

    assert response.status_code == status
    assert _code(response) == code
    assert _details(response) == {"path": path}


def test_read_note_through_symlink_returns_400_path_symlink(
    client: ApiTestClient, tmp_path: Path
) -> None:
    outside = tmp_path / "secret.md"
    outside.write_text("secret\n", encoding="utf-8")
    os.symlink(outside, _vault(client) / "00_Inbox" / "link.md")
    os.symlink(tmp_path, _vault(client) / "linked_dir")

    file_link = client.get("/api/notes/file", params={"path": "00_Inbox/link.md"})
    dir_link = client.get("/api/notes/file", params={"path": "linked_dir/secret.md"})

    assert file_link.status_code == 400
    assert _code(file_link) == "path_symlink"
    assert dir_link.status_code == 400
    assert _code(dir_link) == "path_symlink"
    assert "secret" not in file_link.text


def test_read_canvas_through_note_route_returns_422(client: ApiTestClient) -> None:
    response = client.get("/api/notes/file", params={"path": CANVAS})

    assert response.status_code == 422
    assert _code(response) == "validation_error"


def test_read_note_not_utf8_returns_text_null_and_read_only_encoding(
    client: ApiTestClient,
) -> None:
    _put_file(client, "00_Inbox/latin1.md", "café\n".encode("latin-1"))

    doc = _read(client, "00_Inbox/latin1.md")

    assert doc["text"] is None
    assert doc["body_offset"] is None
    assert doc["read_only"] == "encoding"
    assert doc["fm_state"] == "error"
    assert doc["fm_error"] == "encoding"
    assert doc["properties"] == []


def test_read_note_over_size_limit_returns_text_null_and_too_large(
    client: ApiTestClient,
) -> None:
    _put_file(client, "00_Inbox/huge.md", b"a" * LARGE_NOTE_BYTES)

    doc = _read(client, "00_Inbox/huge.md")

    assert doc["text"] is None
    assert doc["read_only"] == "too_large"
    assert doc["size"] == LARGE_NOTE_BYTES


def test_read_generated_note_reports_edit_state_and_pending_id(
    client: ApiTestClient,
) -> None:
    from backend.core.note_file import body_sha256

    body = "# Deck\n\nslide text\n"
    rel = "30_Analysis/PPT_Imports/deck.import.md"
    stamped = (
        f'---\ntype: ppt_import\ngenerated_by: "worker:ppt_watcher"\n'
        f'body_sha256: "{body_sha256(body)}"\n---\n{body}'
    )
    _put_file(client, rel, stamped.encode("utf-8"))

    unedited = _read(client, rel)
    _put_file(client, rel, (stamped + "my note\n").encode("utf-8"))
    pending = client.ctx.vault_state.pending.put(
        rel,
        stamped,
        reason="body_edited",
        origin="agent",
        origin_detail="worker:ppt_watcher",
        batch_id=None,
        action="import deck",
        current_sha256=None,
    )
    edited = _read(client, rel)

    assert unedited["generated"] == {
        "generated_by": "worker:ppt_watcher",
        "edited": False,
        "pending_id": None,
    }
    assert unedited["path_class"] == "ppt_import"
    assert edited["generated"] == {
        "generated_by": "worker:ppt_watcher",
        "edited": True,
        "pending_id": pending.entry.id,
    }


# --- save ---------------------------------------------------------------------------


def test_save_note_with_if_match_returns_save_result_and_etag(
    client: ApiTestClient,
) -> None:
    doc = _read(client, SAMPLE)
    text = str(doc["text"]) + "\n추가한 줄\n"

    response = client.put(
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": text},
        headers=_etag(str(doc["sha256"])),
    )

    assert response.status_code == 200, response.text
    result = response.json()
    data = _disk(client, SAMPLE)
    assert set(result) == SAVE_RESULT_KEYS
    assert data == text.encode("utf-8")
    assert result["sha256"] == _sha(data)
    assert response.headers["etag"] == f'"{_sha(data)}"'
    assert result["changed"] is True
    assert result["path"] == SAMPLE
    assert result["name"] == "S-261006-01"
    assert result["fm_state"] == "ok"
    assert result["fm_error"] is None


def test_save_same_text_returns_changed_false(client: ApiTestClient) -> None:
    doc = _read(client, SAMPLE)

    response = client.put(
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": doc["text"]},
        headers=_etag(str(doc["sha256"])),
    )

    assert response.status_code == 200
    assert response.json()["changed"] is False
    assert response.json()["sha256"] == doc["sha256"]


def test_save_note_without_if_match_returns_428(client: ApiTestClient) -> None:
    response = client.put(
        "/api/notes/file", params={"path": SAMPLE}, json={"text": "x\n"}
    )

    assert response.status_code == 428
    assert _code(response) == "precondition_required"


@pytest.mark.parametrize("value", ["*", f'W/"{"a" * 64}"', "a" * 64, f'"{"A" * 64}"'])
def test_save_note_with_malformed_if_match_returns_400(
    client: ApiTestClient, value: str
) -> None:
    response = client.put(
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": "x\n"},
        headers={"If-Match": value},
    )

    assert response.status_code == 400
    assert _code(response) == "invalid_if_match"


def test_save_note_with_stale_if_match_returns_409_with_current(
    client: ApiTestClient,
) -> None:
    before = _disk(client, SAMPLE)

    response = client.put(
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": "overwritten\n"},
        headers=_etag(STALE_SHA),
    )

    assert response.status_code == 409
    assert _code(response) == "write_conflict"
    details = _details(response)
    assert set(details) == CONFLICT_KEYS
    assert details["path"] == SAMPLE
    assert details["expected_sha256"] == STALE_SHA
    assert details["actual_sha256"] == _sha(before)
    assert isinstance(details["actual_mtime"], str)
    assert details["current"] == {"sha256": _sha(before), "text": before.decode()}
    assert _disk(client, SAMPLE) == before


def test_save_note_restores_bom_and_crlf_of_the_file(client: ApiTestClient) -> None:
    rel = "00_Inbox/windows.md"
    _put_file(client, rel, "\ufeff---\r\ntitle: a\r\n---\r\nbody\r\n".encode())
    doc = _read(client, rel)

    response = client.put(
        "/api/notes/file",
        params={"path": rel},
        json={"text": "---\ntitle: b\n---\nbody\n"},
        headers=_etag(str(doc["sha256"])),
    )

    data = _disk(client, rel)
    assert response.status_code == 200
    assert data == "\ufeff---\r\ntitle: b\r\n---\r\nbody\r\n".encode()
    assert response.json()["sha256"] == _sha(data)


def test_save_note_with_broken_frontmatter_saves_and_reports_error(
    client: ApiTestClient,
) -> None:
    doc = _read(client, SAMPLE)

    response = client.put(
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": "---\ntype: [sample\n---\nbody\n"},
        headers=_etag(str(doc["sha256"])),
    )

    assert response.status_code == 200
    assert response.json()["fm_state"] == "error"
    assert response.json()["fm_error"] == "yaml_syntax"
    assert _disk(client, SAMPLE) == b"---\ntype: [sample\n---\nbody\n"


def test_save_note_not_utf8_on_disk_returns_422_encoding(
    client: ApiTestClient,
) -> None:
    rel = "00_Inbox/latin1.md"
    data = "café\n".encode("latin-1")
    _put_file(client, rel, data)

    response = client.put(
        "/api/notes/file",
        params={"path": rel},
        json={"text": "cafe\n"},
        headers=_etag(_sha(data)),
    )

    assert response.status_code == 422
    assert _code(response) == "encoding"
    assert _disk(client, rel) == data


def test_save_note_over_size_limit_returns_413_guardrail_envelope(
    client: ApiTestClient,
) -> None:
    doc = _read(client, SAMPLE)

    response = client.put(
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": "a" * LARGE_NOTE_BYTES},
        headers=_etag(str(doc["sha256"])),
    )

    assert response.status_code == 413
    assert _code(response) == "size_limit"
    guardrail = _details(response)["guardrail"]
    assert isinstance(guardrail, dict)
    assert guardrail["path"] == SAMPLE
    assert guardrail["origin"] == "human_edit"


def test_save_request_with_origin_field_returns_422(client: ApiTestClient) -> None:
    doc = _read(client, SAMPLE)

    response = client.put(
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": "x\n", "origin": "agent"},
        headers=_etag(str(doc["sha256"])),
    )

    assert response.status_code == 422
    assert _code(response) == "validation_error"


def test_save_writes_human_edit_audit_record(client: ApiTestClient) -> None:
    doc = _read(client, SAMPLE)

    client.put(
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": "changed\n"},
        headers=_etag(str(doc["sha256"])),
    )

    audit = client.ctx.audit
    assert audit is not None
    record = audit.tail(1, result="allowed")[0]
    assert record.origin == "human_edit"
    assert record.origin_detail == "api:notes.save"
    assert record.path == SAMPLE


def test_save_without_browser_headers_returns_403(client: ApiTestClient) -> None:
    response = client.without_browser_headers(
        "PUT",
        "/api/notes/file",
        params={"path": SAMPLE},
        json={"text": "x\n"},
        headers=_etag(STALE_SHA),
    )

    assert response.status_code == 403


# --- properties ---------------------------------------------------------------------


def _patch(
    client: ApiTestClient, rel: str, body: dict[str, object], sha: str | None = None
) -> httpx.Response:
    if sha is None:
        sha = str(_read(client, rel)["sha256"])
    return client.patch(
        "/api/notes/properties", params={"path": rel}, json=body, headers=_etag(sha)
    )


def test_patch_property_changes_one_line_and_keeps_every_other_byte(
    client: ApiTestClient,
) -> None:
    before = _disk(client, SAMPLE).decode("utf-8")

    response = _patch(
        client, SAMPLE, {"set": [{"key": "substrate", "value": "Si"}], "remove": []}
    )

    assert response.status_code == 200, response.text
    after = _disk(client, SAMPLE).decode("utf-8")
    expected = before.replace('substrate: "hBN/SiO2/Si"', 'substrate: "Si"')
    assert after == expected
    result = response.json()
    assert set(result) == SAVE_RESULT_KEYS | {"properties"}
    assert result["sha256"] == _sha(after.encode("utf-8"))
    assert result["changed"] is True
    substrate = next(p for p in result["properties"] if p["key"] == "substrate")
    assert substrate["value"] == "Si"
    assert response.headers["etag"] == f'"{result["sha256"]}"'


def test_patch_properties_removes_and_adds_keys(client: ApiTestClient) -> None:
    before = _disk(client, SAMPLE).decode("utf-8")

    response = _patch(
        client,
        SAMPLE,
        {
            "set": [
                {"key": "thickness_nm", "value": 20},
                {"key": "checked_on", "value": "2026-10-07", "type": "date"},
            ],
            "remove": ["substrate"],
        },
    )

    assert response.status_code == 200, response.text
    after = _disk(client, SAMPLE).decode("utf-8")
    expected = before.replace('substrate: "hBN/SiO2/Si"\n', "").replace(
        '  - "[[트위스트 이중층 그래핀]]"\n---',
        '  - "[[트위스트 이중층 그래핀]]"\nthickness_nm: 20\n'
        'checked_on: "2026-10-07"\n---',
    )
    assert after == expected
    props = {p["key"]: p for p in response.json()["properties"]}
    assert props["thickness_nm"]["type"] == "number"
    assert props["checked_on"]["type"] == "date"
    assert "substrate" not in props


def test_patch_declared_number_with_text_returns_422_invalid_value(
    client: ApiTestClient,
) -> None:
    before = _disk(client, RAMAN)

    response = _patch(
        client, RAMAN, {"set": [{"key": "peak_width", "value": "wide"}], "remove": []}
    )

    assert response.status_code == 422
    assert _code(response) == "invalid_value"
    assert _disk(client, RAMAN) == before


def test_patch_with_request_type_not_matching_value_returns_422(
    client: ApiTestClient,
) -> None:
    response = _patch(
        client,
        SAMPLE,
        {"set": [{"key": "layers", "value": 2, "type": "text"}], "remove": []},
    )

    assert response.status_code == 422
    assert _code(response) == "invalid_value"


def test_patch_note_with_frontmatter_error_returns_422(client: ApiTestClient) -> None:
    rel = "00_Inbox/broken.md"
    _put_file(client, rel, b"---\na: 1\na: 2\n---\nbody\n")

    response = _patch(client, rel, {"set": [{"key": "b", "value": "x"}], "remove": []})

    assert response.status_code == 422
    assert _code(response) == "duplicate_key"


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("sample: [[S-261006-01]]", "target_nested"),
        ("sample:\n  nested: 1", "target_nested"),
        ("sample: |\n  two\n  lines", "target_multiline"),
    ],
)
def test_patch_unsupported_key_returns_422(
    client: ApiTestClient, line: str, code: str
) -> None:
    rel = "00_Inbox/odd.md"
    data = f"---\ntitle: odd\n{line}\n---\nbody\n".encode()
    _put_file(client, rel, data)

    response = _patch(
        client, rel, {"set": [{"key": "sample", "value": "x"}], "remove": []}
    )

    assert response.status_code == 422
    assert _code(response) == code
    assert _disk(client, rel) == data


def test_patch_with_stale_if_match_returns_409_with_current(
    client: ApiTestClient,
) -> None:
    response = _patch(
        client,
        SAMPLE,
        {"set": [{"key": "substrate", "value": "Si"}], "remove": []},
        sha=STALE_SHA,
    )

    assert response.status_code == 409
    assert _code(response) == "write_conflict"
    current = _details(response)["current"]
    assert isinstance(current, dict)
    assert current["text"] == _disk(client, SAMPLE).decode("utf-8")


def test_patch_without_if_match_returns_428(client: ApiTestClient) -> None:
    response = client.patch(
        "/api/notes/properties",
        params={"path": SAMPLE},
        json={"set": [], "remove": ["substrate"]},
    )

    assert response.status_code == 428


# --- create -------------------------------------------------------------------------


def test_create_note_returns_201_with_filled_keys(client: ApiTestClient) -> None:
    rel = "10_Samples/S-261010-01.md"

    response = client.post(
        "/api/notes", json={"path": rel, "text": "---\ntype: sample\n---\n# new\n"}
    )

    assert response.status_code == 201, response.text
    result = response.json()
    data = _disk(client, rel)
    assert set(result) == SAVE_RESULT_KEYS | {"filled_keys"}
    assert result["filled_keys"] == ["date"]
    assert 'date: "⟦?⟧"' in data.decode("utf-8")
    assert result["sha256"] == _sha(data)
    assert response.headers["etag"] == f'"{_sha(data)}"'
    assert result["changed"] is True
    assert result["path"] == rel


def test_create_note_without_text_creates_empty_note(client: ApiTestClient) -> None:
    response = client.post("/api/notes", json={"path": "00_Inbox/blank.md"})

    assert response.status_code == 201
    assert _disk(client, "00_Inbox/blank.md") == b""
    assert response.json()["filled_keys"] == []
    assert response.json()["fm_state"] == "none"


def test_create_korean_note_with_nfd_request_writes_nfc_name(
    client: ApiTestClient,
) -> None:
    nfd = unicodedata.normalize("NFD", "00_Inbox/새 메모.md")

    response = client.post("/api/notes", json={"path": nfd, "text": "# 메모\n"})

    assert response.status_code == 201
    assert response.json()["path"] == "00_Inbox/새 메모.md"
    assert response.json()["name"] == "새 메모"
    names = os.listdir(_vault(client) / "00_Inbox")
    assert any(unicodedata.normalize("NFC", name) == "새 메모.md" for name in names)


def test_create_existing_note_returns_409_note_exists(client: ApiTestClient) -> None:
    before = _disk(client, SAMPLE)

    response = client.post("/api/notes", json={"path": SAMPLE, "text": "x\n"})

    assert response.status_code == 409
    assert _code(response) == "note_exists"
    assert _details(response) == {"path": SAMPLE}
    assert _disk(client, SAMPLE) == before


def test_create_duplicate_basename_returns_409_name_conflict(
    client: ApiTestClient,
) -> None:
    response = client.post(
        "/api/notes", json={"path": "00_Inbox/S-261006-01.md", "text": "x\n"}
    )

    assert response.status_code == 409
    assert _code(response) == "name_conflict"
    assert _details(response) == {"path": SAMPLE}
    assert not (_vault(client) / "00_Inbox" / "S-261006-01.md").exists()


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("00_Inbox/../escape.md", "path_traversal"),
        ("00_Inbox/a#b.md", "path_unsafe_name"),
        (".trash/x.md", "path_dot_component"),
        ("00_Inbox/x.txt", "ext_not_writable"),
    ],
)
def test_create_note_with_bad_path_returns_400(
    client: ApiTestClient, path: str, code: str
) -> None:
    response = client.post("/api/notes", json={"path": path, "text": "x\n"})

    assert response.status_code == 400
    assert _code(response) == code


def test_create_canvas_through_note_route_returns_422(client: ApiTestClient) -> None:
    response = client.post("/api/notes", json={"path": "00_Inbox/x.canvas"})

    assert response.status_code == 422
    assert not (_vault(client) / "00_Inbox" / "x.canvas").exists()


def test_create_note_while_index_builds_returns_503(
    client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_indexer(client), "_status", "building")

    response = client.post("/api/notes", json={"path": "00_Inbox/n.md"})

    assert response.status_code == 503
    assert _code(response) == "index_not_ready"


# --- trash --------------------------------------------------------------------------


def test_trash_note_moves_it_to_trash(client: ApiTestClient) -> None:
    data = _disk(client, SAMPLE)

    response = client.post(
        "/api/notes/trash", json={"path": SAMPLE}, headers=_etag(_sha(data))
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"path": SAMPLE, "trashed_to": ".trash/S-261006-01.md"}
    assert not (_vault(client) / SAMPLE).exists()
    assert (_vault(client) / ".trash" / "S-261006-01.md").read_bytes() == data


def test_trash_same_name_twice_reports_the_second_name(client: ApiTestClient) -> None:
    first = client.post("/api/notes", json={"path": "00_Inbox/dup.md", "text": "1\n"})
    client.post(
        "/api/notes/trash",
        json={"path": "00_Inbox/dup.md"},
        headers=_etag(first.json()["sha256"]),
    )
    second = client.post("/api/notes", json={"path": "00_Inbox/dup.md", "text": "2\n"})

    response = client.post(
        "/api/notes/trash",
        json={"path": "00_Inbox/dup.md"},
        headers=_etag(second.json()["sha256"]),
    )

    trashed_to = response.json()["trashed_to"]
    assert response.status_code == 200
    assert trashed_to.startswith(".trash/dup ")
    assert trashed_to.endswith(".md")
    assert (_vault(client) / trashed_to).read_bytes() == b"2\n"


def test_trash_reports_writer_destination_when_trash_gains_other_files(
    client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = _disk(client, SAMPLE)
    original = WriteBatch.trash

    def trash_with_a_concurrent_arrival(
        batch: WriteBatch, path: str, *, if_match: str
    ) -> WriteResult:
        result = original(batch, path, if_match=if_match)
        (_vault(client) / ".trash" / "A concurrent copy.md").write_bytes(data)
        return result

    monkeypatch.setattr(WriteBatch, "trash", trash_with_a_concurrent_arrival)

    response = client.post(
        "/api/notes/trash", json={"path": SAMPLE}, headers=_etag(_sha(data))
    )

    assert response.status_code == 200, response.text
    assert response.json()["trashed_to"] == ".trash/S-261006-01.md"


def test_trash_canvas_is_allowed(client: ApiTestClient) -> None:
    data = _disk(client, CANVAS)

    response = client.post(
        "/api/notes/trash", json={"path": CANVAS}, headers=_etag(_sha(data))
    )

    assert response.status_code == 200
    assert response.json()["trashed_to"] == ".trash/Device lineage.canvas"


def test_trash_attachment_returns_422(client: ApiTestClient) -> None:
    _put_file(client, "_attachments/plot.png", b"\x89PNG")

    response = client.post(
        "/api/notes/trash",
        json={"path": "_attachments/plot.png"},
        headers=_etag(_sha(b"\x89PNG")),
    )

    assert response.status_code == 422
    assert (_vault(client) / "_attachments" / "plot.png").exists()


def test_trash_with_stale_if_match_returns_409_with_current(
    client: ApiTestClient,
) -> None:
    response = client.post(
        "/api/notes/trash", json={"path": SAMPLE}, headers=_etag(STALE_SHA)
    )

    assert response.status_code == 409
    assert _code(response) == "write_conflict"
    assert set(_details(response)) == CONFLICT_KEYS
    assert (_vault(client) / SAMPLE).exists()


def test_trash_without_if_match_returns_428(client: ApiTestClient) -> None:
    response = client.post("/api/notes/trash", json={"path": SAMPLE})

    assert response.status_code == 428
    assert (_vault(client) / SAMPLE).exists()


# --- search and names ---------------------------------------------------------------


def test_search_returns_paged_search_hits(client: ApiTestClient) -> None:
    response = client.get("/api/search", params={"q": "그래핀"})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert body["total"] >= len(body["items"]) > 0
    assert all(set(hit) == SEARCH_HIT_KEYS for hit in body["items"])
    assert all(isinstance(hit["title"], str) for hit in body["items"])
    assert SAMPLE in {hit["path"] for hit in body["items"]}


def test_search_filters_by_type_and_folder(client: ApiTestClient) -> None:
    response = client.get(
        "/api/search",
        params={"q": "Raman", "types": "measurement", "folder": "20_Measurements"},
    )

    items = response.json()["items"]
    assert response.status_code == 200
    assert items
    assert all(hit["type"] == "measurement" for hit in items)


@pytest.mark.parametrize(
    "params",
    [
        {"q": ""},
        {"q": "x" * 201},
        {"q": "a", "limit": 101},
        {"q": "a", "mode": "x"},
        {"q": "a", "offset": 1_000_001},
    ],
)
def test_search_with_bad_query_returns_422(
    client: ApiTestClient, params: dict[str, object]
) -> None:
    response = client.get("/api/search", params=params)

    assert response.status_code == 422
    assert _code(response) == "validation_error"


@pytest.mark.parametrize("query", ["abc", "ab"])
def test_search_huge_offset_is_422(client: ApiTestClient, query: str) -> None:
    response = client.get("/api/search", params={"q": query, "offset": 10**19})

    assert response.status_code == 422
    assert _code(response) == "validation_error"


def test_search_offset_at_upper_bound_returns_empty_page(
    client: ApiTestClient,
) -> None:
    response = client.get("/api/search", params={"q": "Raman", "offset": 1_000_000})

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["offset"] == 1_000_000


def test_names_returns_name_hits(client: ApiTestClient) -> None:
    response = client.get("/api/notes/names", params={"q": "S-2610"})

    assert response.status_code == 200
    items = response.json()["items"]
    assert set(response.json()) == {"items"}
    assert all(set(hit) == NAME_HIT_KEYS for hit in items)
    sample = next(hit for hit in items if hit["path"] == SAMPLE)
    assert sample["name"] == "S-261006-01"
    assert sample["unique"] is True
    assert sample["ext"] == "md"


def test_names_kind_file_returns_only_files(client: ApiTestClient) -> None:
    _put_file(client, "_attachments/S-2610 plot.png", b"\x89PNG")

    response = client.get("/api/notes/names", params={"q": "S-2610", "kind": "file"})

    items = response.json()["items"]
    assert [hit["path"] for hit in items] == ["_attachments/S-2610 plot.png"]


def test_names_limit_above_50_returns_422(client: ApiTestClient) -> None:
    response = client.get("/api/notes/names", params={"q": "S", "limit": 51})

    assert response.status_code == 422


# --- links and resolve --------------------------------------------------------------


def test_links_returns_outlinks_and_backlinks(client: ApiTestClient) -> None:
    response = client.get("/api/notes/links", params={"path": SAMPLE})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"outlinks", "backlinks", "truncated"}
    assert all(set(item) == OUTLINK_KEYS for item in body["outlinks"])
    assert all(set(item) == BACKLINK_KEYS for item in body["backlinks"])
    outlink = next(o for o in body["outlinks"] if o["name"] == "Raman-261006-01")
    assert outlink["path"] == RAMAN
    assert outlink["kind"] == "property"
    assert outlink["field"] == "measurements"
    assert outlink["target_type"] == "measurement"
    backlink = next(b for b in body["backlinks"] if b["path"] == RAMAN)
    assert backlink["field"] == "sample"
    assert backlink["kind"] == "property"


def test_links_of_bad_path_returns_400(client: ApiTestClient) -> None:
    response = client.get("/api/notes/links", params={"path": "../x.md"})

    assert response.status_code == 400
    assert _code(response) == "path_traversal"


def test_notes_resolve_returns_path_null_or_ambiguous(client: ApiTestClient) -> None:
    _put_file(client, "00_Inbox/Twin.md", b"one\n")
    _put_file(client, "80_Ideas/Twin.md", b"two\n")

    def resolve(target: str, **extra: str) -> dict[str, object]:
        response = client.get("/api/notes/resolve", params={"target": target, **extra})
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"path", "ambiguous"}
        return body

    assert resolve("S-261006-01") == {"path": SAMPLE, "ambiguous": False}
    assert resolve("S-261006-01|alias") == {"path": SAMPLE, "ambiguous": False}
    assert resolve("S-261006-01#제작 조건") == {"path": SAMPLE, "ambiguous": False}
    assert resolve("10_Samples/S-261006-01") == {"path": SAMPLE, "ambiguous": False}
    assert resolve(unicodedata.normalize("NFD", "트위스트 이중층 그래핀")) == {
        "path": PROJECT,
        "ambiguous": False,
    }
    assert resolve("missing note") == {"path": None, "ambiguous": False}
    assert resolve("Twin") == {"path": None, "ambiguous": True}
    assert resolve("#제작 조건", **{"from": SAMPLE}) == {
        "path": SAMPLE,
        "ambiguous": False,
    }
    assert resolve("#제작 조건") == {"path": None, "ambiguous": False}


# --- related slides, lineage, pending -----------------------------------------------


RELATED_SLIDE_KEYS: Final = {
    "import_path",
    "deck",
    "slide_number",
    "image_path",
    "link_method",
    "evidence_sentence",
    "candidate_path",
}
DECK_IMPORT: Final = "30_Analysis/PPT_Imports/TBG/S-261006-01/meeting.import.md"
DECK_IMAGE: Final = "_attachments/PPT_Imports/" + "c" * 64 + "/slide-01.png"
RAMAN_CONCEPT: Final = "50_Concepts/Raman 2D band.md"


def _slide_hash(text: str) -> str:
    from backend.core.link_verification import normalize_evidence

    return _sha(normalize_evidence(f"{text}\n").encode("utf-8"))[:16]


def _write_deck(client: ApiTestClient, texts: list[str], *, target: str) -> None:
    """An import note as the PPT watcher writes it (03 4.5)."""
    from backend.core.guardrails import WriteOrigin
    from backend.core.ppt_format import (
        ImportFrontmatter,
        ImportNote,
        SlideSection,
        build_import_note,
    )

    slides = tuple(
        SlideSection(number, text, image=DECK_IMAGE if number == 1 else None)
        for number, text in enumerate(texts, start=1)
    )
    frontmatter = ImportFrontmatter(
        title="meeting",
        project="TBG",
        target=target,
        source_path="TBG/S-261006-01/meeting.pptx",
        source_sha256="1" * 64,
        content_hash="c" * 64,
        slide_hashes=tuple(_slide_hash(text) for text in texts),
        slides_rendered=True,
    )
    note = ImportNote(frontmatter=frontmatter, deck_name="meeting", slides=slides)
    writer = client.ctx.writer
    assert writer is not None
    with writer.batch(WriteOrigin.AGENT, "worker:ppt_watcher", "import") as batch:
        batch.write_generated(DECK_IMPORT, build_import_note(note))


def test_related_slides_without_decks_returns_empty_items(
    client: ApiTestClient,
) -> None:
    response = client.get("/api/notes/related-slides", params={"path": SAMPLE})

    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_related_slides_lists_every_slide_of_deck_targeting_note(
    client: ApiTestClient,
) -> None:
    _write_deck(client, ["Overview of the device.", "Raman map."], target="S-261006-01")

    response = client.get("/api/notes/related-slides", params={"path": SAMPLE})

    assert response.status_code == 200
    items = response.json()["items"]
    assert all(set(item) == RELATED_SLIDE_KEYS for item in items)
    assert [(i["slide_number"], i["image_path"]) for i in items] == [
        (1, DECK_IMAGE),
        (2, None),
    ]
    assert {i["import_path"] for i in items} == {DECK_IMPORT}
    assert {i["deck"] for i in items} == {"meeting"}
    assert all(
        i["link_method"] is None
        and i["evidence_sentence"] is None
        and i["candidate_path"] is None
        for i in items
    )


def test_related_slides_lists_auto_link_from_knowledge_note(
    client: ApiTestClient,
) -> None:
    from backend.workers.knowledge_linker import KnowledgeLinker

    _write_deck(client, ["Our [[Raman 2D band]] fits."], target="")
    KnowledgeLinker(client.ctx, follow_index=False).sync()

    response = client.get("/api/notes/related-slides", params={"path": RAMAN_CONCEPT})

    assert response.status_code == 200
    assert response.json()["items"] == [
        {
            "import_path": DECK_IMPORT,
            "deck": "meeting",
            "slide_number": 1,
            "image_path": DECK_IMAGE,
            "link_method": "explicit_link",
            "evidence_sentence": "Our [[Raman 2D band]] fits.",
            "candidate_path": None,
        }
    ]


def test_related_slides_of_missing_note_returns_404(client: ApiTestClient) -> None:
    response = client.get("/api/notes/related-slides", params={"path": "no/such.md"})

    assert response.status_code == 404
    assert _code(response) == "path_not_found"


def test_lineage_summary_lists_parent_of_measurement(client: ApiTestClient) -> None:
    response = client.get("/api/notes/lineage-summary", params={"path": RAMAN})

    assert response.status_code == 200
    summary = response.json()
    assert set(summary) == LINEAGE_KEYS
    assert summary["type"] == "measurement"
    assert summary["profile_id"] == "evidence-lab"
    assert summary["in_active_profile"] is True
    assert summary["parents"] == [
        {
            "field": "sample",
            "parent_type": "sample",
            "cardinality": "one",
            "required": True,
            "items": [
                {
                    "name": "S-261006-01",
                    "path": SAMPLE,
                    "type": "sample",
                    "status": None,
                }
            ],
        }
    ]
    assert summary["warnings"] == []


def test_lineage_summary_lists_children_of_sample(client: ApiTestClient) -> None:
    response = client.get("/api/notes/lineage-summary", params={"path": SAMPLE})

    summary = response.json()
    assert response.status_code == 200
    assert summary["parents"] == []
    child = next(
        c
        for c in summary["children"]
        if c["type"] == "measurement" and c["field"] == "sample"
    )
    assert set(child) == {"type", "field", "total", "items"}
    assert child["total"] == len(child["items"]) >= 1
    raman = next(item for item in child["items"] if item["path"] == RAMAN)
    assert raman == {"name": "Raman-261006-01", "path": RAMAN, "status": "processed"}


def test_lineage_summary_warns_about_missing_and_broken_parents(
    client: ApiTestClient,
) -> None:
    _put_file(
        client,
        "20_Measurements/Raman/Raman-261099-01.md",
        b'---\ntype: measurement\nsample: "[[S-missing]]"\n---\n',
    )
    _put_file(
        client,
        "20_Measurements/Raman/Raman-261099-02.md",
        b'---\ntype: measurement\nsample: "\xe2\x9f\xa6?\xe2\x9f\xa7"\n---\n',
    )
    _put_file(
        client,
        "20_Measurements/Raman/Raman-261099-03.md",
        b'---\ntype: measurement\nsample: "[[Raman-261006-01]]"\n---\n',
    )

    def warnings(rel: str) -> list[dict[str, object]]:
        response = client.get("/api/notes/lineage-summary", params={"path": rel})
        assert response.status_code == 200
        result = response.json()["warnings"]
        assert isinstance(result, list)
        return result

    assert warnings("20_Measurements/Raman/Raman-261099-01.md") == [
        {"code": "broken_parent", "field": "sample"}
    ]
    assert warnings("20_Measurements/Raman/Raman-261099-02.md") == [
        {"code": "missing_parent", "field": "sample"}
    ]
    assert warnings("20_Measurements/Raman/Raman-261099-03.md") == [
        {"code": "wrong_parent_type", "field": "sample"}
    ]


def test_lineage_summary_of_untyped_note_returns_empty_shape(
    client: ApiTestClient,
) -> None:
    _put_file(client, "00_Inbox/plain.md", b"# plain\n")

    response = client.get(
        "/api/notes/lineage-summary", params={"path": "00_Inbox/plain.md"}
    )

    assert response.status_code == 200
    assert response.json() == {
        "type": None,
        "profile_id": None,
        "in_active_profile": False,
        "parents": [],
        "children": [],
        "warnings": [],
    }


def test_pending_returns_pending_detail(client: ApiTestClient) -> None:
    proposed = "---\ntype: sample\n---\nnew body\n"
    put = client.ctx.vault_state.pending.put(
        SAMPLE,
        proposed,
        reason="body_edited",
        origin="agent",
        origin_detail="worker:ppt_watcher",
        batch_id="20261006T090000-abcdef",
        action="import deck",
        current_sha256=None,
    )

    response = client.get(f"/api/pending/{put.entry.id}")

    assert response.status_code == 200
    detail = response.json()
    data = _disk(client, SAMPLE)
    assert set(detail) == PENDING_KEYS
    assert detail["id"] == put.entry.id
    assert detail["path"] == SAMPLE
    assert detail["reason"] == "body_edited"
    assert detail["origin_detail"] == "worker:ppt_watcher"
    assert detail["action"] == "import deck"
    assert detail["dismissed"] is False
    assert detail["current"] == {"sha256": _sha(data), "text": data.decode()}
    assert detail["proposed"] == {
        "sha256": _sha(proposed.encode("utf-8")),
        "text": proposed,
    }


@pytest.mark.parametrize("pending_id", ["0123456789abcdef", "not-an-id"])
def test_pending_unknown_id_returns_404(client: ApiTestClient, pending_id: str) -> None:
    response = client.get(f"/api/pending/{pending_id}")

    assert response.status_code == 404
    assert _code(response) == "pending_not_found"
