"""Git routes (docs 05 3.13, 02 7.3-7.5) over the seeded sample vault."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from backend.core.git_manager import GitCommandError, SnapshotFailedError
from backend.core.guardrails import WriteOrigin
from backend.core.vault_writer import VaultWriter
from backend.tests.conftest import ApiTestClient, api_routes

if TYPE_CHECKING:
    import httpx2 as httpx

HT: Final = WriteOrigin.HUMAN_TRIGGERED
PLUGIN: Final = "plugin:raman_spectrum"
MEASUREMENT: Final = "20_Measurements/Raman/Raman-261006-01.md"
PLOT: Final = "_attachments/Analysis_Plots/Raman-261006-01.spectrum.png"
PNG_BYTES: Final = b"\x89PNG\r\n\x1a\nfake-plot"
UNKNOWN_SHA: Final = "deadbeef"
UNKNOWN_BATCH: Final = "20261006T090000-abcdef"


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def writer_of(client: ApiTestClient) -> VaultWriter:
    writer = client.ctx.writer
    assert writer is not None
    return writer


def vault(client: ApiTestClient) -> Path:
    return client.ctx.settings.vault_path


def git(client: ApiTestClient, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(vault(client)), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def analysis_batch(client: ApiTestClient, *, plot: bool = False) -> str:
    """A human-triggered analysis batch made through the writer."""
    with writer_of(client).batch(HT, PLUGIN, "analyze Raman") as batch:
        batch.patch_frontmatter(MEASUREMENT, {"quality": "check"})
        if plot:
            batch.write_attachment(PLOT, PNG_BYTES)
        return batch.id


def plot_only_batch(client: ApiTestClient) -> str:
    with writer_of(client).batch(HT, PLUGIN, "plot Raman") as batch:
        batch.write_attachment(PLOT, PNG_BYTES)
        return batch.id


def snapshots(client: ApiTestClient, **params: str | int) -> list[dict[str, Any]]:
    response = client.get("/api/git/snapshots", params=params)
    assert response.status_code == 200
    items = response.json()["items"]
    assert isinstance(items, list)
    return items


# --- status (05 3.13, 02 7.4) ---------------------------------------------------------


def test_git_status_reports_branch_head_and_no_remotes(
    api_client: ApiTestClient,
) -> None:
    response = api_client.get("/api/git/status")

    assert response.status_code == 200
    assert response.json() == {
        "state": "ok",
        "branch": "main",
        "head": git(api_client, "rev-parse", "HEAD").strip(),
        "dirty_files": 0,
        "remotes": [],
        "upstream": None,
        "ahead": None,
    }


def test_git_status_lists_remote_names_only(api_client: ApiTestClient) -> None:
    git(api_client, "remote", "add", "origin", "https://token@example.invalid/x.git")

    body = api_client.get("/api/git/status").json()

    assert body["remotes"] == ["origin"]
    assert "token" not in str(body)


def test_git_status_with_operation_in_progress_reports_state(
    api_client: ApiTestClient,
) -> None:
    (vault(api_client) / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")

    response = api_client.get("/api/git/status")

    assert response.status_code == 200
    assert response.json()["state"] == "operation_in_progress"


def test_git_status_when_git_fails_reports_unsupported_layout(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> None:
        raise GitCommandError("git_failed", "status", 128, "fatal: broken")

    monkeypatch.setattr(api_client.ctx.git, "status", broken)

    response = api_client.get("/api/git/status")

    assert response.status_code == 200
    assert response.json() == {
        "state": "unsupported_layout",
        "branch": None,
        "head": None,
        "dirty_files": 0,
        "remotes": [],
        "upstream": None,
        "ahead": None,
    }


# --- snapshots, files, diff (05 3.13) ------------------------------------------------


def test_writer_batch_appears_in_snapshot_list_with_its_trailers(
    api_client: ApiTestClient,
) -> None:
    batch_id = analysis_batch(api_client)

    first = snapshots(api_client)[0]

    assert first == {
        "sha": git(api_client, "rev-parse", "HEAD").strip(),
        "committed_at": first["committed_at"],
        "subject": f"[agent] analyze Raman (batch {batch_id})",
        "kind": "agent",
        "batch_id": batch_id,
        "origin_detail": PLUGIN,
        "files_changed": 1,
        "reverts": None,
        "rolled_back": False,
    }
    body = git(api_client, "log", "-1", "--format=%b")
    assert f"Lsb-Origin: {HT.value}" in body
    assert "Lsb-Excluded: 0" in body


def test_snapshot_list_filters_by_kind_and_limits(api_client: ApiTestClient) -> None:
    analysis_batch(api_client)

    agents = snapshots(api_client, kind="agent")
    bootstrap = snapshots(api_client, kind="agent-snapshot")
    one = snapshots(api_client, limit=1)

    assert [item["kind"] for item in agents] == ["agent"]
    assert [item["subject"] for item in bootstrap] == ["[agent-snapshot] bootstrap"]
    assert len(one) == 1


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 201}, {"kind": "agents"}], ids=str
)
def test_snapshot_list_with_bad_query_returns_422(
    api_client: ApiTestClient, params: dict[str, object]
) -> None:
    response = api_client.get("/api/git/snapshots", params=params)

    assert response.status_code == 422
    assert code(response) == "validation_error"


def test_snapshot_files_and_diff_of_batch(api_client: ApiTestClient) -> None:
    analysis_batch(api_client)
    head = snapshots(api_client)[0]["sha"]

    files = api_client.get(f"/api/git/snapshots/{head}/files")
    diff = api_client.get(
        f"/api/git/snapshots/{head[:7]}/diff", params={"path": MEASUREMENT}
    )

    assert files.status_code == 200
    assert files.json() == {"items": [{"path": MEASUREMENT, "status": "M"}]}
    assert diff.status_code == 200
    body = diff.json()
    assert (body["path"], body["truncated"]) == (MEASUREMENT, False)
    assert '+quality: "check"' in body["patch"]
    assert '-quality: "ok"' in body["patch"]


def test_snapshot_diff_is_cut_at_one_mebibyte(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    analysis_batch(api_client)
    head = snapshots(api_client)[0]["sha"]
    huge = "+" + "가" * (1024 * 1024)
    monkeypatch.setattr(api_client.ctx.git, "patch", lambda _sha, _path: huge)

    body = api_client.get(
        f"/api/git/snapshots/{head}/diff", params={"path": MEASUREMENT}
    ).json()

    assert body["truncated"] is True
    assert len(body["patch"].encode()) <= 1024 * 1024
    assert huge.startswith(body["patch"])


def test_git_excluded_attachments_are_absent_from_snapshots(
    api_client: ApiTestClient,
) -> None:
    batch_id = analysis_batch(api_client, plot=True)
    head = snapshots(api_client)[0]

    files = api_client.get(f"/api/git/snapshots/{head['sha']}/files").json()
    diff = api_client.get(
        f"/api/git/snapshots/{head['sha']}/diff", params={"path": PLOT}
    )

    assert head["batch_id"] == batch_id
    assert files["items"] == [{"path": MEASUREMENT, "status": "M"}]
    assert diff.status_code == 404
    assert code(diff) == "path_not_found"
    assert (vault(api_client) / PLOT).read_bytes() == PNG_BYTES


def test_batch_with_only_excluded_paths_is_not_listed_or_rolled_back(
    api_client: ApiTestClient,
) -> None:
    before = snapshots(api_client)
    batch_id = plot_only_batch(api_client)

    preview = api_client.get("/api/git/rollback/preview", params={"batch_id": batch_id})
    rollback = api_client.post("/api/git/rollback", json={"batch_id": batch_id})

    assert snapshots(api_client) == before
    assert (preview.status_code, code(preview)) == (409, "rollback_not_applicable")
    assert (rollback.status_code, code(rollback)) == (409, "rollback_not_applicable")


@pytest.mark.parametrize("route", ["files", "diff"])
def test_unknown_snapshot_returns_404_snapshot_not_found(
    api_client: ApiTestClient, route: str
) -> None:
    response = api_client.get(
        f"/api/git/snapshots/{UNKNOWN_SHA}/{route}", params={"path": MEASUREMENT}
    )

    assert response.status_code == 404
    assert code(response) == "snapshot_not_found"


@pytest.mark.parametrize("bad_sha", ["HEAD", "abc", "ABCDEF1", "a" * 41])
def test_snapshot_sha_outside_pattern_returns_422(
    api_client: ApiTestClient, bad_sha: str
) -> None:
    response = api_client.get(f"/api/git/snapshots/{bad_sha}/files")

    assert response.status_code == 422
    assert code(response) == "validation_error"


# --- rollback (05 3.13, 02 7.4) -------------------------------------------------------


def test_rollback_preview_classifies_without_writing(
    api_client: ApiTestClient,
) -> None:
    batch_id = analysis_batch(api_client)
    changed = (vault(api_client) / MEASUREMENT).read_bytes()
    head = git(api_client, "rev-parse", "HEAD")

    response = api_client.get(
        "/api/git/rollback/preview", params={"batch_id": batch_id}
    )

    assert response.status_code == 200
    assert response.json() == {
        "batch_id": batch_id,
        "commit": None,
        "reverted": [MEASUREMENT],
        "skipped": [],
        "conflicts": [],
    }
    assert (vault(api_client) / MEASUREMENT).read_bytes() == changed
    assert git(api_client, "rev-parse", "HEAD") == head
    assert not writer_of(api_client).is_held(MEASUREMENT)


def test_rollback_reverts_batch_reports_hold_and_keeps_history(
    api_client: ApiTestClient,
) -> None:
    original = (vault(api_client) / MEASUREMENT).read_bytes()
    batch_id = analysis_batch(api_client, plot=True)
    agent_sha = git(api_client, "rev-parse", "HEAD").strip()

    response = api_client.post("/api/git/rollback", json={"batch_id": batch_id})

    assert response.status_code == 200
    body = response.json()
    head = git(api_client, "rev-parse", "HEAD").strip()
    assert body == {
        "batch_id": batch_id,
        "commit": head,
        "reverted": [MEASUREMENT],
        "skipped": [],
        "conflicts": [],
    }
    assert (vault(api_client) / MEASUREMENT).read_bytes() == original
    assert (vault(api_client) / PLOT).read_bytes() == PNG_BYTES
    assert writer_of(api_client).is_held(MEASUREMENT)
    assert git(api_client, "merge-base", "--is-ancestor", agent_sha, "HEAD") == ""

    listed = snapshots(api_client, limit=2)
    assert listed[0]["kind"] == "rollback"
    assert listed[0]["reverts"] == batch_id
    assert (listed[1]["sha"], listed[1]["rolled_back"]) == (agent_sha, True)
    assert api_client.get(f"/api/git/snapshots/{head}/files").json() == {
        "items": [{"path": MEASUREMENT, "status": "M"}]
    }
    audit = api_client.ctx.audit
    assert audit is not None
    summary = [r for r in audit.tail(100) if r.result == "rollback"][0]
    assert (summary.origin, summary.origin_detail) == (HT.value, "system:rollback")


def test_rollback_of_rolled_back_batch_returns_409(api_client: ApiTestClient) -> None:
    batch_id = analysis_batch(api_client)
    assert api_client.post("/api/git/rollback", json={"batch_id": batch_id}).is_success

    again = api_client.post("/api/git/rollback", json={"batch_id": batch_id})
    preview = api_client.get("/api/git/rollback/preview", params={"batch_id": batch_id})

    assert (again.status_code, code(again)) == (409, "rollback_not_applicable")
    assert (preview.status_code, code(preview)) == (409, "rollback_not_applicable")


def test_rollback_leaves_file_edited_after_batch_as_conflict(
    api_client: ApiTestClient,
) -> None:
    batch_id = analysis_batch(api_client)
    target = vault(api_client) / MEASUREMENT
    edited = target.read_text(encoding="utf-8").replace("check", "checked by me")
    target.write_text(edited, encoding="utf-8")

    preview = api_client.get("/api/git/rollback/preview", params={"batch_id": batch_id})
    result = api_client.post("/api/git/rollback", json={"batch_id": batch_id})

    expected_conflict = [{"path": MEASUREMENT, "reason": "modified_after_batch"}]
    assert preview.json()["conflicts"] == expected_conflict
    assert result.status_code == 200
    assert result.json()["reverted"] == []
    assert result.json()["conflicts"] == expected_conflict
    assert target.read_text(encoding="utf-8") == edited


def test_rollback_of_unknown_batch_returns_409(api_client: ApiTestClient) -> None:
    head = git(api_client, "rev-parse", "HEAD")

    preview = api_client.get(
        "/api/git/rollback/preview", params={"batch_id": UNKNOWN_BATCH}
    )
    rollback = api_client.post("/api/git/rollback", json={"batch_id": UNKNOWN_BATCH})

    assert (preview.status_code, code(preview)) == (409, "rollback_not_applicable")
    assert (rollback.status_code, code(rollback)) == (409, "rollback_not_applicable")
    assert git(api_client, "rev-parse", "HEAD") == head


def test_rollback_with_failing_snapshot_returns_503_snapshot_failed(
    api_client: ApiTestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch_id = analysis_batch(api_client)
    changed = (vault(api_client) / MEASUREMENT).read_bytes()

    def fail(action: str) -> None:
        raise SnapshotFailedError("git_failed")

    monkeypatch.setattr(api_client.ctx.git, "snapshot", fail)

    response = api_client.post("/api/git/rollback", json={"batch_id": batch_id})

    assert response.status_code == 503
    assert code(response) == "snapshot_failed"
    assert (vault(api_client) / MEASUREMENT).read_bytes() == changed


def test_rollback_while_git_operation_in_progress_returns_503_writes_suspended(
    api_client: ApiTestClient,
) -> None:
    batch_id = analysis_batch(api_client)
    changed = (vault(api_client) / MEASUREMENT).read_bytes()
    (vault(api_client) / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")

    response = api_client.post("/api/git/rollback", json={"batch_id": batch_id})

    assert response.status_code == 503
    assert code(response) == "writes_suspended"
    assert (vault(api_client) / MEASUREMENT).read_bytes() == changed


@pytest.mark.parametrize(
    "body",
    [{}, {"batch_id": ""}, {"batch_id": "x", "origin": "agent"}],
    ids=["missing", "empty", "origin"],
)
def test_rollback_with_bad_body_returns_422(
    api_client: ApiTestClient, body: dict[str, object]
) -> None:
    response = api_client.post("/api/git/rollback", json=body)

    assert response.status_code == 422
    assert code(response) == "validation_error"


def test_rollback_without_lsb_header_returns_403(api_client: ApiTestClient) -> None:
    batch_id = analysis_batch(api_client)

    response = api_client.without_browser_headers(
        "POST", "/api/git/rollback", json={"batch_id": batch_id}
    )

    assert response.status_code == 403


# --- the routes themselves ------------------------------------------------------------


def test_git_routes_are_read_only_apart_from_rollback_and_have_no_push(
    api_client: ApiTestClient,
) -> None:
    routes = [
        (path, methods)
        for path, methods in api_routes(api_client.app)  # type: ignore[arg-type]
        if path.startswith("/api/git")
    ]
    unsafe = {path for path, methods in routes if methods - {"GET", "HEAD"}}

    assert unsafe == {"/api/git/rollback"}
    assert not any("push" in path for path, _ in routes)
    assert api_client.post("/api/git/push").status_code == 404
