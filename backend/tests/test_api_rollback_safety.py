"""API-level fixes from the Step 2 review: batch commits in adopted repositories,
rollback while writes are suspended, and repository configuration that runs
commands (docs 02 6.2, 7.2-7.5, 05 3.1 and 3.13)."""

from __future__ import annotations

import shutil
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from backend.core.guardrails import WriteOrigin
from backend.core.vault_writer import VaultWriter
from backend.main import create_app
from backend.settings import Settings, build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)
from backend.tests.test_vault_state import run_git

if TYPE_CHECKING:
    import httpx2 as httpx

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLE_VAULT: Final = REPO_ROOT / "sample_vault"
AG: Final = WriteOrigin.AGENT
KNOWLEDGE: Final = "30_Analysis/PPT_Knowledge/LabMeeting-261118.md"
KNOWLEDGE_TEXT: Final = (
    '---\ntype: ppt_knowledge\ntitle: "Lab meeting"\n---\n# Lab meeting\n\n'
    "Slide 01.\n"
)
WEEKLY_AUDIT: Final = "90_Dashboards/Weekly_Audit_2026-W49.md"
WEEKLY_AUDIT_TEXT: Final = (
    '---\ntype: audit_report\ntitle: "Audit"\n---\n# Audit\n\nAll fine.\n'
)
USER_GITIGNORE: Final = "Weekly_Audit_*.md\n.obsidian/\n"
READ_ONLY_MODE: Final = 0o444


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


def writer_of(client: ApiTestClient) -> VaultWriter:
    writer = client.ctx.writer
    assert writer is not None
    return writer


def settings_for(tmp_path: Path) -> Settings:
    vault, state, profiles = (tmp_path / n for n in ("vault", "state", "profiles"))
    for folder in (state, profiles):
        folder.mkdir(exist_ok=True)
    vault.mkdir(exist_ok=True)
    environ = app_environ(vault, state, profiles, SEED_SAMPLE_VAULT="false")
    return build_settings(environ)


def make_user_repository(vault: Path, *, gitignore: str | None = None) -> None:
    """A copy of the sample notes committed by the user on the host."""
    shutil.copytree(
        SAMPLE_VAULT,
        vault,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(".labsb"),
    )
    if gitignore is not None:
        (vault / ".gitignore").write_text(gitignore, encoding="utf-8")
    run_git(vault, "init", "-q", "-b", "main")
    run_git(vault, "add", "-A")
    run_git(vault, "commit", "-q", "-m", "user notes")


def log_subjects(vault: Path) -> list[str]:
    return run_git(vault, "log", "--format=%s").splitlines()


@pytest.fixture
def adopted_client(tmp_path: Path) -> Iterator[ApiTestClient]:
    """An adopted repository whose own ``.gitignore`` ignores weekly audits."""
    settings = settings_for(tmp_path)
    make_user_repository(settings.vault_path, gitignore=USER_GITIGNORE)
    with open_api_client(create_app(settings)) as client:
        response = client.post(
            "/api/vault/adoption", json={"profile_id": BUILTIN_PROFILE_ID}
        )
        assert response.status_code == 200, response.text
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client


# --- writer-rollback-2: the user's .gitignore -----------------------------------------


def test_batch_commit_leaves_out_user_gitignored_paths(
    adopted_client: ApiTestClient,
) -> None:
    vault = adopted_client.ctx.settings.vault_path
    with writer_of(adopted_client).batch(AG, "worker:auditor", "weekly audit") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
        batch.write_generated(WEEKLY_AUDIT, WEEKLY_AUDIT_TEXT)
        batch_id = batch.id

    assert log_subjects(vault)[0] == f"[agent] weekly audit (batch {batch_id})"
    files = run_git(vault, "show", "--name-only", "--format=", "HEAD").split()
    assert files == [KNOWLEDGE]
    committed = [
        record
        for record in adopted_client.ctx.audit.tail(5)  # type: ignore[union-attr]
        if record.result == "batch_committed"
    ][0]
    assert committed.details == {"paths": 1, "excluded": 0, "git_excluded": 1}
    assert run_git(vault, "diff", "--cached", "--name-only") == ""

    response = adopted_client.post("/api/git/rollback", json={"batch_id": batch_id})

    assert response.status_code == 200, response.text
    assert response.json()["reverted"] == [KNOWLEDGE]
    assert not (vault / KNOWLEDGE).exists()
    assert (vault / WEEKLY_AUDIT).exists()


# --- writer-rollback-5: rollback while writes are suspended ---------------------------


def test_rollback_while_audit_degraded_is_refused_without_commit(
    api_client: ApiTestClient,
) -> None:
    vault = api_client.ctx.settings.vault_path
    with writer_of(api_client).batch(AG, "worker:ppt_watcher", "sync") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
        batch_id = batch.id
    audit_file = vault / ".labsb" / "audit_log.jsonl"
    audit_file.chmod(READ_ONLY_MODE)
    try:
        current = api_client.get("/api/notes/file", params={"path": KNOWLEDGE})
        edited = current.json()["text"] + "\nA line the person added.\n"
        saved = api_client.put(
            "/api/notes/file",
            params={"path": KNOWLEDGE},
            json={"text": edited},
            headers={"if-match": f'"{current.json()["sha256"]}"'},
        )
        assert saved.status_code == 200, saved.text
        assert api_client.ctx.audit.status == "degraded"  # type: ignore[union-attr]
        before = log_subjects(vault)

        response = api_client.post("/api/git/rollback", json={"batch_id": batch_id})

        assert response.status_code == 503
        assert code(response) == "writes_suspended"
        assert log_subjects(vault) == before
        assert (vault / KNOWLEDGE).read_text(encoding="utf-8") == edited
    finally:
        audit_file.chmod(READ_ONLY_MODE | stat.S_IWUSR)


# --- api-security-3: repository configuration that runs commands ----------------------


def add_filter_driver(vault: Path, marker: Path) -> None:
    run_git(vault, "config", "--local", "filter.x.clean", f"touch '{marker}'; cat")
    attributes = vault / ".git" / "info" / "attributes"
    attributes.parent.mkdir(parents=True, exist_ok=True)
    attributes.write_text("* filter=x\n", encoding="utf-8")


def test_adoption_preview_with_local_filter_driver_refuses_and_runs_nothing(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path)
    vault = settings.vault_path
    make_user_repository(vault)
    marker = tmp_path / "filter-ran"
    add_filter_driver(vault, marker)
    (vault / "Existing.md").write_text("# touched on the host\n", encoding="utf-8")

    with open_api_client(create_app(settings)) as client:
        preview = client.get("/api/vault/adoption")
        adopt = client.post(
            "/api/vault/adoption", json={"profile_id": BUILTIN_PROFILE_ID}
        )
        status = client.get("/api/status").json()

    assert (preview.status_code, code(preview)) == (409, "adoption_unsafe_git_config")
    assert (adopt.status_code, code(adopt)) == (409, "adoption_unsafe_git_config")
    assert preview.json()["error"]["details"] == {"keys": ["filter.x.clean"]}
    assert adopt.json()["error"]["details"] == {"keys": ["filter.x.clean"]}
    assert status["vault"] == "adoption_required"
    assert status["git"] == "unsafe_config"
    assert not marker.exists()
    assert not (vault / ".labsb").exists()
