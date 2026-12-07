"""Tests for vault state and first run (docs 02 chapter 8, chapter 4 PendingStore).

Repositories are real git repositories under ``tmp_path``. Helpers here run git
with ``GIT_CONFIG_GLOBAL=/dev/null`` and ``GIT_CONFIG_NOSYSTEM=1`` so the user's
own git configuration is never read or written.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import unicodedata
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

from backend.core import proc
from backend.core.git_manager import GitSnapshotManager
from backend.core.profile_loader import ProfileRegistry
from backend.core.vault_state import (
    APP_DB_MIGRATIONS,
    APP_DB_VERSION,
    VAULT_FORMAT_VERSION,
    AppDatabaseError,
    InstanceLock,
    InstanceLockedError,
    PendingNotFoundError,
    PendingStore,
    StateLayout,
    VaultAdoptionError,
    VaultState,
    VaultStateError,
    copy_seed_vault,
    prepare_app_database,
    read_vault_config,
)
from backend.tests.conftest import FROZEN_NOW

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_VAULT = REPO_ROOT / "sample_vault"
BUILTIN_PROFILES = REPO_ROOT / "profiles"
GIT_TIMEOUT_S = 60.0
NOTE = "10_Samples/S-001.md"
NOTE_TEXT = '---\ntype: sample\nsample_id: "S-001"\n---\n# S-001\n'
BROKEN_NOTE = "00_Inbox/broken.md"
BROKEN_NOTE_TEXT = "---\na: 1\na: 2\n---\nbody\n"
CANVAS = "90_Dashboards/map.canvas"
CANVAS_TEXT = '{"nodes": [], "edges": []}\n'
PLOT_FOLDER = "_attachments/Analysis_Plots/"
DEFAULT_PROFILE = "evidence-lab"
OTHER_PROFILE = "computational-sim"
NFD_NAME = unicodedata.normalize("NFD", "시료 메모.md")
NFC_NAME = unicodedata.normalize("NFC", "시료 메모.md")
EXCLUDE_MARKER = "# >>> labsb"
PENDING_PATH = "30_Analysis/PPT_Knowledge/LabMeeting.md"
UNWRITABLE_MODE = 0o555
WRITABLE_MODE = 0o755


# --- helpers ----------------------------------------------------------------------


def run_git(vault: Path, *args: str) -> str:
    """Run git on ``vault`` as a host user with an isolated configuration."""
    root = vault.resolve()
    result = proc.run_tool(
        [
            "git",
            "-C",
            str(root),
            "-c",
            f"safe.directory={root}",
            "-c",
            "user.name=Host User",
            "-c",
            "user.email=host@localhost",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        timeout_s=GIT_TIMEOUT_S,
        extra_env={
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CEILING_DIRECTORIES": str(root.parent),
        },
    )
    assert result.returncode == 0, result.stderr.decode()
    return result.stdout.decode()


def write_file(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def make_state(
    vault: Path,
    state: Path,
    *,
    seed: bool = True,
    sample: Path | None = SAMPLE_VAULT,
    foreign_profiles: tuple[str, ...] = (),
    initial_profile: str | None = DEFAULT_PROFILE,
) -> VaultState:
    git = GitSnapshotManager(vault, state)
    return VaultState(
        vault,
        state,
        git=git,
        sample_vault_path=sample,
        seed_foreign_profiles=foreign_profiles,
        seed_sample_vault=seed,
        initial_profile=initial_profile,
        generated_attachment_folders=[PLOT_FOLDER],
    )


def relative_files(root: Path) -> set[str]:
    found: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in (".git", ".labsb")]
        for name in filenames:
            rel = (Path(dirpath) / name).relative_to(root).as_posix()
            found.add(unicodedata.normalize("NFC", rel))
    return found


def make_plain_folder(vault: Path) -> None:
    write_file(vault, NOTE, NOTE_TEXT)
    write_file(vault, BROKEN_NOTE, BROKEN_NOTE_TEXT)
    write_file(vault, CANVAS, CANVAS_TEXT)
    write_file(vault, ".obsidian/app.json", "{}\n")


def make_clean_repo(vault: Path) -> str:
    make_plain_folder(vault)
    run_git(vault, "init", "-q", "-b", "trunk")
    run_git(vault, "add", "-A")
    run_git(vault, "commit", "-q", "-m", "user commit")
    return run_git(vault, "rev-parse", "HEAD").strip()


@pytest.fixture
def started_states() -> Iterator[list[VaultState]]:
    """Collects started states so their instance locks are released."""
    states: list[VaultState] = []
    yield states
    for item in states:
        item.close()


def start(states: list[VaultState], state: VaultState) -> VaultState:
    states.append(state)
    state.start()
    return state


# --- empty folder -----------------------------------------------------------------


def test_empty_folder_with_seeding_copies_sample_and_initializes(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = start(started_states, make_state(vault_dir, state_dir))

    status = state.status()
    assert status.vault == "initialized"
    assert status.git == "ok"
    assert relative_files(vault_dir) == relative_files(SAMPLE_VAULT)
    config = read_vault_config(vault_dir)
    assert config.bootstrap == "seeded"
    assert config.format_version == VAULT_FORMAT_VERSION
    assert config.active_profile == DEFAULT_PROFILE
    assert config.created_at == FROZEN_NOW.isoformat(timespec="seconds")
    assert config.track_generated_attachments is False
    log = run_git(vault_dir, "log", "--format=%s")
    assert log.strip() == "[agent-snapshot] bootstrap"
    tracked = run_git(vault_dir, "ls-files", "-z").split("\0")
    assert not any(path.startswith(".labsb/") for path in tracked)
    assert state.git_status().dirty_files == 0


def test_empty_folder_without_seeding_initializes_empty_vault(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    (vault_dir / ".DS_Store").write_bytes(b"\0")
    state = start(started_states, make_state(vault_dir, state_dir, seed=False))

    assert state.status().vault == "initialized"
    assert read_vault_config(vault_dir).bootstrap == "empty"
    assert relative_files(vault_dir) == {".DS_Store"}
    assert (vault_dir / ".git").is_dir()
    exclude = (vault_dir / ".git" / "info" / "exclude").read_text()
    assert EXCLUDE_MARKER in exclude
    assert PLOT_FOLDER in exclude


def test_seed_copy_writes_nfc_names_and_skips_ds_store(tmp_path: Path) -> None:
    source = tmp_path / "seed"
    write_file(source, f"00_Inbox/{NFD_NAME}", "memo\n")
    write_file(source, ".DS_Store", "x")
    target = tmp_path / "vault"
    target.mkdir()

    copied = copy_seed_vault(source, target)

    assert copied == 1
    assert os.listdir(target / "00_Inbox") == [NFC_NAME]


def test_seeding_with_missing_sample_reports_unavailable_and_writes_nothing(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    missing = vault_dir.parent / "no-sample"
    state = start(started_states, make_state(vault_dir, state_dir, sample=missing))

    status = state.status()
    assert status.vault == "unavailable"
    assert status.reason == "seed_source_missing"
    assert list(vault_dir.iterdir()) == []


def test_seeding_under_foreign_profile_reports_seed_profile_mismatch_and_writes_nothing(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = make_state(vault_dir, state_dir, foreign_profiles=(DEFAULT_PROFILE,))
    start(started_states, state)

    status = state.status()
    assert (status.vault, status.reason) == ("unavailable", "seed_profile_mismatch")
    assert list(vault_dir.iterdir()) == []


def test_seeding_under_profile_not_foreign_seeds_the_vault(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = make_state(vault_dir, state_dir, foreign_profiles=(OTHER_PROFILE,))
    start(started_states, state)

    assert state.status().vault == "initialized"
    assert read_vault_config(vault_dir).bootstrap == "seeded"


def test_seeding_disabled_ignores_seed_profile_mismatch(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = make_state(
        vault_dir, state_dir, seed=False, foreign_profiles=(DEFAULT_PROFILE,)
    )
    start(started_states, state)

    assert state.status().vault == "initialized"
    assert read_vault_config(vault_dir).bootstrap == "empty"


def test_initialized_vault_ignores_seed_profile_mismatch(
    vault_dir: Path, state_dir: Path
) -> None:
    first = make_state(vault_dir, state_dir)
    first.start()
    first.close()

    second = make_state(vault_dir, state_dir, foreign_profiles=(DEFAULT_PROFILE,))
    second.start()
    try:
        assert second.status().vault == "initialized"
    finally:
        second.close()


@pytest.mark.parametrize(
    ("foreign_profiles", "initial_profile", "expected"),
    [
        ((), DEFAULT_PROFILE, False),
        ((OTHER_PROFILE,), DEFAULT_PROFILE, False),
        ((OTHER_PROFILE,), None, False),
        ((OTHER_PROFILE, DEFAULT_PROFILE), DEFAULT_PROFILE, True),
    ],
)
def test_seed_profile_mismatch_is_initial_profile_among_foreign_profiles(
    vault_dir: Path,
    state_dir: Path,
    foreign_profiles: tuple[str, ...],
    initial_profile: str | None,
    expected: bool,
) -> None:
    state = make_state(
        vault_dir,
        state_dir,
        foreign_profiles=foreign_profiles,
        initial_profile=initial_profile,
    )

    assert state.seed_profile_mismatch() is expected


def test_restart_keeps_vault_yaml_and_ignores_new_active_profile_default(
    vault_dir: Path, state_dir: Path
) -> None:
    first = make_state(vault_dir, state_dir, seed=False)
    first.start()
    vault_id = read_vault_config(vault_dir).vault_id
    first.close()

    second = make_state(vault_dir, state_dir, initial_profile=OTHER_PROFILE)
    second.start()
    try:
        assert second.status().vault == "initialized"
        assert second.active_profile() == DEFAULT_PROFILE
        assert read_vault_config(vault_dir).vault_id == vault_id
        assert relative_files(vault_dir) == set()
    finally:
        second.close()


def test_initialized_vault_without_git_gets_repository_on_start(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    yaml_text = (
        f"format_version: {VAULT_FORMAT_VERSION}\n"
        'vault_id: "3f6c1d0a-9b7e-4c55-8a21-5e0f6d2b7c14"\n'
        'created_at: "2026-12-06T10:12:00+09:00"\n'
        "bootstrap: empty\n"
        "active_profile: evidence-lab\n"
    )
    write_file(vault_dir, ".labsb/vault.yaml", yaml_text)
    write_file(vault_dir, NOTE, NOTE_TEXT)

    state = start(started_states, make_state(vault_dir, state_dir))

    assert state.status().vault == "initialized"
    assert state.status().git == "ok"
    assert run_git(vault_dir, "ls-files").split() == [NOTE]
    assert (vault_dir / ".labsb" / "vault.yaml").read_text() == yaml_text


# --- adoption ---------------------------------------------------------------------


def test_folder_with_notes_and_no_labsb_requires_adoption_and_writes_nothing(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    make_plain_folder(vault_dir)
    before = relative_files(vault_dir)

    state = start(started_states, make_state(vault_dir, state_dir))

    assert state.status().vault == "adoption_required"
    assert state.active_profile() is None
    assert relative_files(vault_dir) == before
    assert not (vault_dir / ".labsb").exists()
    assert not (vault_dir / ".git").exists()


def test_adoption_preview_of_plain_folder_lists_counts_and_first_commit(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    make_plain_folder(vault_dir)
    write_file(vault_dir, f"00_Inbox/{NFD_NAME}", "memo\n")
    write_file(vault_dir, ".obsidian/workspace.json", "{}\n")
    write_file(vault_dir, ".DS_Store", "x")
    (vault_dir / "link.md").symlink_to(vault_dir / NOTE)
    state = start(started_states, make_state(vault_dir, state_dir))

    preview = state.adoption_preview()

    assert preview.md_count == 3
    assert preview.canvas_count == 1
    assert preview.git_layout == "absent"
    assert preview.git_branch is None
    assert preview.dirty_count is None
    assert preview.dirty_paths == []
    assert preview.adoptable is True
    assert preview.has_obsidian is True
    assert preview.nfd_names == 1
    assert preview.symlinks == 1
    assert preview.frontmatter_errors == 1
    committed = {
        NOTE,
        BROKEN_NOTE,
        CANVAS,
        ".obsidian/app.json",
        unicodedata.normalize("NFC", f"00_Inbox/{NFD_NAME}"),
    }
    assert preview.initial_commit_files == len(committed)
    expected_bytes = sum(
        len(text.encode())
        for text in (NOTE_TEXT, BROKEN_NOTE_TEXT, CANVAS_TEXT, "{}\n", "memo\n")
    )
    assert preview.initial_commit_bytes == expected_bytes
    assert preview.largest_files[0].path == NOTE
    assert relative_files(vault_dir) >= {NOTE, CANVAS}
    assert not (vault_dir / ".labsb").exists()
    payload = preview.to_dict()
    assert payload["largest_files"][0] == {
        "path": NOTE,
        "bytes": len(NOTE_TEXT.encode()),
    }


def test_adopt_plain_folder_writes_vault_yaml_and_bootstrap_commit(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    make_plain_folder(vault_dir)
    state = start(started_states, make_state(vault_dir, state_dir))

    status = state.adopt(OTHER_PROFILE)

    assert status.vault == "initialized"
    assert status.git == "ok"
    config = read_vault_config(vault_dir)
    assert config.bootstrap == "adopted"
    assert config.active_profile == OTHER_PROFILE
    assert state.active_profile() == OTHER_PROFILE
    tracked = set(run_git(vault_dir, "ls-files", "-z").strip("\0").split("\0"))
    assert {NOTE, BROKEN_NOTE, CANVAS} <= tracked
    assert run_git(vault_dir, "log", "--format=%s").strip() == (
        "[agent-snapshot] bootstrap"
    )
    assert state.app_db_path.is_file()


def test_adopt_existing_clean_repository_keeps_branch_and_head(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    head = make_clean_repo(vault_dir)
    write_file(vault_dir, ".DS_Store", "x")
    write_file(vault_dir, ".trash/old.md", "old\n")
    state = start(started_states, make_state(vault_dir, state_dir))
    preview = state.adoption_preview()
    assert preview.git_layout == "directory"
    assert preview.git_branch == "trunk"
    assert preview.dirty_count == 0
    assert preview.adoptable is True
    assert preview.initial_commit_files is None

    status = state.adopt(DEFAULT_PROFILE)

    assert status.vault == "initialized"
    assert status.git == "ok"
    assert run_git(vault_dir, "rev-parse", "HEAD").strip() == head
    assert run_git(vault_dir, "symbolic-ref", "--short", "HEAD").strip() == "trunk"
    exclude = (vault_dir / ".git" / "info" / "exclude").read_text()
    assert EXCLUDE_MARKER in exclude
    assert state.git_status().dirty_files == 0


def test_adopt_dirty_repository_is_refused_and_writes_nothing(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    make_clean_repo(vault_dir)
    write_file(vault_dir, NOTE, NOTE_TEXT + "edited\n")
    exclude_file = vault_dir / ".git" / "info" / "exclude"
    exclude_before = exclude_file.read_bytes()
    state = start(started_states, make_state(vault_dir, state_dir))

    preview = state.adoption_preview()
    assert preview.adoptable is False
    assert preview.dirty_paths == [NOTE]
    assert preview.dirty_count == 1

    with pytest.raises(VaultAdoptionError) as caught:
        state.adopt(DEFAULT_PROFILE)

    assert caught.value.code == "adoption_dirty_worktree"
    assert caught.value.paths == [NOTE]
    assert not (vault_dir / ".labsb").exists()
    assert exclude_file.read_bytes() == exclude_before
    assert state.status().vault == "adoption_required"


def test_adopt_on_initialized_vault_is_not_adoptable(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = start(started_states, make_state(vault_dir, state_dir, seed=False))

    with pytest.raises(VaultAdoptionError) as caught_preview:
        state.adoption_preview()
    with pytest.raises(VaultAdoptionError) as caught_adopt:
        state.adopt(DEFAULT_PROFILE)

    assert caught_preview.value.code == "vault_not_adoptable"
    assert caught_adopt.value.code == "vault_not_adoptable"


def test_adopt_with_empty_profile_id_is_rejected(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    make_plain_folder(vault_dir)
    state = start(started_states, make_state(vault_dir, state_dir))

    with pytest.raises(ValueError):
        state.adopt("  ")

    assert not (vault_dir / ".labsb").exists()


# --- format version and availability ----------------------------------------------


def test_newer_format_version_opens_read_only_and_suspends_writes(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    newer = VAULT_FORMAT_VERSION + 1
    yaml_text = (
        f"format_version: {newer}\n"
        'vault_id: "3f6c1d0a-9b7e-4c55-8a21-5e0f6d2b7c14"\n'
        'created_at: "2026-12-06T10:12:00+09:00"\n'
        "bootstrap: seeded\n"
        "active_profile: evidence-lab\n"
        "future_key: kept\n"
    )
    write_file(vault_dir, ".labsb/vault.yaml", yaml_text)
    write_file(vault_dir, NOTE, NOTE_TEXT)

    state = start(started_states, make_state(vault_dir, state_dir))

    status = state.status()
    assert status.vault == "read_only"
    assert status.reason == "format_version_newer"
    assert state.writes_allowed() is False
    assert state.active_profile() == DEFAULT_PROFILE
    with pytest.raises(VaultStateError) as caught:
        state.set_active_profile(OTHER_PROFILE)
    assert caught.value.code == "writes_suspended"
    assert (vault_dir / ".labsb" / "vault.yaml").read_text() == yaml_text
    assert not (vault_dir / ".git").exists()


def test_missing_vault_path_is_unavailable_and_not_created(
    tmp_path: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    vault = tmp_path / "missing"

    state = start(started_states, make_state(vault, state_dir))

    status = state.status()
    assert status.vault == "unavailable"
    assert status.reason == "missing"
    assert status.git == "unsupported_layout"
    assert not vault.exists()


def test_vault_path_that_is_a_file_is_unavailable(
    tmp_path: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    vault = tmp_path / "vault.txt"
    vault.write_text("x")

    state = start(started_states, make_state(vault, state_dir))

    assert state.status().vault == "unavailable"
    assert state.status().reason == "not_directory"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_unwritable_vault_path_is_unavailable(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    vault_dir.chmod(UNWRITABLE_MODE)
    try:
        state = start(started_states, make_state(vault_dir, state_dir))
        assert state.status().vault == "unavailable"
        assert state.status().reason == "not_writable"
        assert list(vault_dir.iterdir()) == []
    finally:
        vault_dir.chmod(WRITABLE_MODE)


def test_unreadable_vault_yaml_is_unavailable_and_kept(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    write_file(vault_dir, ".labsb/vault.yaml", "format_version: [unclosed\n")

    state = start(started_states, make_state(vault_dir, state_dir))

    assert state.status().vault == "unavailable"
    assert state.status().reason == "vault_yaml_invalid"
    assert (vault_dir / ".labsb" / "vault.yaml").read_text() == (
        "format_version: [unclosed\n"
    )


# --- state volume -----------------------------------------------------------------


def test_second_instance_on_same_state_folder_is_refused(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    start(started_states, make_state(vault_dir, state_dir, seed=False))
    second = make_state(vault_dir, state_dir, seed=False)

    with pytest.raises(InstanceLockedError):
        second.start()


def test_instance_lock_released_can_be_taken_again(state_dir: Path) -> None:
    lock_path = state_dir / "instance.lock"
    first = InstanceLock(lock_path)
    first.acquire()
    with pytest.raises(InstanceLockedError):
        InstanceLock(lock_path).acquire()
    first.release()

    with InstanceLock(lock_path):
        pass


def test_start_prepares_state_layout_and_empties_tmp(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    leftover = state_dir / "tmp" / "old-batch" / "row.md"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("x")

    start(started_states, make_state(vault_dir, state_dir, seed=False))

    layout = StateLayout(state_dir)
    for folder in (layout.home, layout.cache, layout.libreoffice, layout.tmp):
        assert folder.is_dir()
    assert (layout.home / ".cache").is_dir()
    assert (layout.home / ".matplotlib").is_dir()
    assert list(layout.tmp.iterdir()) == []
    assert layout.app_db.is_file()
    assert layout.instance_lock.is_file()


def test_app_db_migration_from_older_user_version_creates_tables(
    state_dir: Path,
) -> None:
    path = state_dir / "app.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE legacy (x INTEGER)")
    conn.close()

    prepare_app_database(path, "vault-1")

    with sqlite3.connect(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        stored = conn.execute(
            "SELECT value FROM app_meta WHERE key = 'vault_id'"
        ).fetchone()[0]
    conn.close()
    assert version == APP_DB_VERSION == len(APP_DB_MIGRATIONS)
    assert {
        "legacy",
        "app_meta",
        "notifications",
        "assistant_conversations",
        "assistant_turns",
        "analysis_runs",
    } <= tables
    assert stored == "vault-1"


def test_app_db_migrations_apply_only_newer_steps_in_order(state_dir: Path) -> None:
    path = state_dir / "app.sqlite"
    prepare_app_database(path, "vault-1")
    extra = "CREATE TABLE extra_step (x INTEGER) STRICT;"

    prepare_app_database(path, "vault-1", migrations=(*APP_DB_MIGRATIONS, extra))
    prepare_app_database(path, "vault-1", migrations=(*APP_DB_MIGRATIONS, extra))

    with sqlite3.connect(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        count = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE name = 'extra_step'"
        ).fetchone()[0]
    conn.close()
    assert version == len(APP_DB_MIGRATIONS) + 1
    assert count == 1


def test_app_db_of_other_vault_is_moved_aside_and_recreated(state_dir: Path) -> None:
    path = state_dir / "app.sqlite"
    old_id = "3f6c1d0a-9b7e-4c55-8a21-5e0f6d2b7c14"
    prepare_app_database(path, old_id)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO app_meta (key, value) VALUES ('marker', 'old')"
        ).fetchall()
    conn.close()

    prepare_app_database(path, "new-vault")

    backup = state_dir / f"app.sqlite.{old_id[:8]}.bak"
    assert backup.is_file()
    with sqlite3.connect(path) as conn:
        rows = dict(conn.execute("SELECT key, value FROM app_meta").fetchall())
    conn.close()
    assert rows == {"vault_id": "new-vault"}


def test_app_db_newer_than_app_is_refused(state_dir: Path) -> None:
    path = state_dir / "app.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute(f"PRAGMA user_version = {APP_DB_VERSION + 1}")
    conn.close()

    with pytest.raises(AppDatabaseError) as caught:
        prepare_app_database(path, "vault-1")

    assert caught.value.code == "app_db_newer"


# --- active profile ---------------------------------------------------------------


def test_active_profile_persisted_through_registry_callback(
    vault_dir: Path, state_dir: Path, tmp_path: Path
) -> None:
    state = make_state(vault_dir, state_dir, seed=False)
    state.start()
    user_root = tmp_path / "user_profiles"
    user_root.mkdir()
    registry = ProfileRegistry(
        BUILTIN_PROFILES,
        user_root,
        state_dir,
        active_profile=state.active_profile(),
        persist_active=state.set_active_profile,
    )
    assert registry.active_id() == DEFAULT_PROFILE

    registry.set_active(OTHER_PROFILE)
    state.close()

    assert read_vault_config(vault_dir).active_profile == OTHER_PROFILE
    restarted = make_state(vault_dir, state_dir, initial_profile=DEFAULT_PROFILE)
    restarted.start()
    try:
        assert restarted.active_profile() == OTHER_PROFILE
    finally:
        restarted.close()


def test_set_active_profile_keeps_other_keys_and_leaves_no_temp_file(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = start(started_states, make_state(vault_dir, state_dir, seed=False))
    before = read_vault_config(vault_dir)

    state.set_active_profile(OTHER_PROFILE)

    after = read_vault_config(vault_dir)
    assert after.active_profile == OTHER_PROFILE
    assert (after.vault_id, after.created_at, after.bootstrap) == (
        before.vault_id,
        before.created_at,
        before.bootstrap,
    )
    leftovers = [p.name for p in (vault_dir / ".labsb").iterdir()]
    assert leftovers == ["vault.yaml"]
    loaded = yaml.safe_load((vault_dir / ".labsb" / "vault.yaml").read_text())
    assert loaded["git"] == {"track_generated_attachments": False}


def test_no_initial_profile_writes_null_active_profile(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = start(
        started_states,
        make_state(vault_dir, state_dir, seed=False, initial_profile="  "),
    )

    assert state.active_profile() is None
    assert read_vault_config(vault_dir).active_profile is None


# --- PendingStore -----------------------------------------------------------------


def put_pending(store: PendingStore, text: str) -> tuple[str, bool]:
    result = store.put(
        PENDING_PATH,
        text,
        reason="body_edited",
        origin="agent",
        origin_detail="worker:knowledge_sync",
        batch_id="20261006T090000-abc123",
        action="sync knowledge notes",
        current_sha256="a" * 64,
    )
    return result.entry.id, result.first_seen


def test_pending_store_put_list_get_round_trip(vault_dir: Path) -> None:
    store = PendingStore(vault_dir)

    pending_id, first_seen = put_pending(store, "new body\n")

    assert first_seen is True
    assert pending_id == PendingStore.id_for(PENDING_PATH)
    assert len(pending_id) == 16
    [entry] = store.list()
    assert entry.path == PENDING_PATH
    assert entry.reason == "body_edited"
    assert entry.dismissed is False
    assert entry.created_at == FROZEN_NOW.isoformat(timespec="seconds")
    item = store.get(pending_id)
    assert item.text == "new body\n"
    assert item.entry == entry
    assert store.get_for_path(PENDING_PATH) == entry
    meta = json.loads(
        (vault_dir / ".labsb" / "pending" / f"{pending_id}.json").read_text()
    )
    assert set(meta) == {
        "id",
        "path",
        "reason",
        "created_at",
        "origin",
        "origin_detail",
        "batch_id",
        "action",
        "current_sha256",
        "new_sha256",
        "dismissed",
    }


def test_pending_same_content_after_dismiss_stays_dismissed_and_silent(
    vault_dir: Path,
) -> None:
    store = PendingStore(vault_dir)
    pending_id, _ = put_pending(store, "new body\n")
    store.dismiss(pending_id)

    again_id, first_seen = put_pending(store, "new body\n")

    assert again_id == pending_id
    assert first_seen is False
    assert store.get(pending_id).entry.dismissed is True


def test_pending_newer_content_replaces_entry_and_clears_dismissal(
    vault_dir: Path,
) -> None:
    store = PendingStore(vault_dir)
    pending_id, _ = put_pending(store, "first\n")
    store.dismiss(pending_id)

    _, first_seen = put_pending(store, "second\n")

    item = store.get(pending_id)
    assert first_seen is True
    assert item.text == "second\n"
    assert item.entry.dismissed is False
    assert len(store.list()) == 1


def test_pending_remove_deletes_entry(vault_dir: Path) -> None:
    store = PendingStore(vault_dir)
    pending_id, _ = put_pending(store, "body\n")

    store.remove(pending_id)

    assert store.list() == []
    assert store.get_for_path(PENDING_PATH) is None
    with pytest.raises(PendingNotFoundError):
        store.get(pending_id)


@pytest.mark.parametrize("bad_id", ["../vault", "ABCDEF0123456789", "0" * 15, ""])
def test_pending_malformed_id_is_not_found(vault_dir: Path, bad_id: str) -> None:
    store = PendingStore(vault_dir)

    with pytest.raises(PendingNotFoundError) as caught:
        store.get(bad_id)

    assert caught.value.code == "pending_not_found"


def test_pending_dismiss_unknown_id_is_not_found(vault_dir: Path) -> None:
    with pytest.raises(PendingNotFoundError):
        PendingStore(vault_dir).dismiss("0" * 16)


def test_pending_path_is_stored_as_nfc(vault_dir: Path) -> None:
    store = PendingStore(vault_dir)
    nfd_path = unicodedata.normalize("NFD", "30_Analysis/PPT_Knowledge/발표.md")

    result = store.put(
        nfd_path,
        "x\n",
        reason="stamp_missing",
        origin="agent",
        origin_detail="worker:knowledge_sync",
        batch_id=None,
        action="sync",
        current_sha256=None,
    )

    assert result.entry.path == unicodedata.normalize("NFC", nfd_path)
    assert result.entry.id == PendingStore.id_for(
        unicodedata.normalize("NFC", nfd_path)
    )
    mode = stat.S_IMODE(
        os.stat(vault_dir / ".labsb" / "pending" / f"{result.entry.id}.md").st_mode
    )
    assert mode == 0o644


# --- review fixes: repository configuration that runs commands (api-security-3) -----


def add_filter_driver(vault: Path, marker: Path) -> None:
    run_git(vault, "config", "--local", "filter.x.clean", f"touch '{marker}'; cat")
    write_file(vault, ".git/info/attributes", "* filter=x\n")


def test_adopt_repository_with_local_filter_driver_is_refused_and_runs_nothing(
    vault_dir: Path, state_dir: Path, tmp_path: Path, started_states: list[VaultState]
) -> None:
    make_clean_repo(vault_dir)
    marker = tmp_path / "filter-ran"
    add_filter_driver(vault_dir, marker)
    write_file(vault_dir, NOTE, NOTE_TEXT + "touched\n")
    state = start(started_states, make_state(vault_dir, state_dir))

    with pytest.raises(VaultAdoptionError) as preview:
        state.adoption_preview()
    with pytest.raises(VaultAdoptionError) as adopt:
        state.adopt(DEFAULT_PROFILE)

    assert preview.value.code == adopt.value.code == "adoption_unsafe_git_config"
    assert adopt.value.keys == ["filter.x.clean"]
    assert not marker.exists()
    assert not (vault_dir / ".labsb").exists()
    assert state.status().vault == "adoption_required"


def test_initialized_vault_with_local_filter_driver_starts_with_unsafe_git_state(
    vault_dir: Path, state_dir: Path, tmp_path: Path
) -> None:
    first = make_state(vault_dir, state_dir)
    first.start()
    first.close()
    marker = tmp_path / "filter-ran"
    add_filter_driver(vault_dir, marker)
    write_file(vault_dir, NOTE, NOTE_TEXT)

    second = make_state(vault_dir, state_dir)
    try:
        status = second.start()
        assert status.vault == "initialized"
        assert status.git == "unsafe_config"
        assert second.git_status().state == "unsafe_config"
    finally:
        second.close()
    assert not marker.exists()


# --- review fixes: Git exclusion follows the profiles (02 7.2) ------------------------


class FixedRoles:
    """Stands in for ``ProfileRegistry.role_paths``."""

    def __init__(self, attachments: list[str]) -> None:
        self.attachments = attachments

    def role_paths(self, role: str) -> list[str]:
        return list(self.attachments) if role == "attachments" else []


def test_refresh_git_excludes_rewrites_block_from_current_attachment_roles(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = start(started_states, make_state(vault_dir, state_dir))
    git = state._git

    folders = state.refresh_git_excludes(FixedRoles(["_attachments", "_media"]))

    assert folders == [
        "_attachments/PPT_Imports/",
        "_attachments/Analysis_Plots/",
        "_media/PPT_Imports/",
        "_media/Analysis_Plots/",
    ]
    exclude = (vault_dir / ".git" / "info" / "exclude").read_text()
    assert "_media/Analysis_Plots/\n" in exclude
    assert git.is_git_excluded("_media/PPT_Imports/deck/slide-01.png") is True
    assert exclude.count(EXCLUDE_MARKER) == 1


def test_refresh_git_excludes_with_tracked_attachments_excludes_no_folder(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    state = start(started_states, make_state(vault_dir, state_dir))
    yaml_path = vault_dir / ".labsb" / "vault.yaml"
    mapping = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    mapping["git"] = {"track_generated_attachments": True}
    yaml_path.write_text(yaml.safe_dump(mapping), encoding="utf-8")
    state.close()
    started_states.remove(state)
    state = start(started_states, make_state(vault_dir, state_dir))

    folders = state.refresh_git_excludes(FixedRoles(["_media"]))

    assert folders == []
    assert state._git.is_git_excluded("_media/PPT_Imports/x.png") is False


def test_refresh_git_excludes_before_adoption_writes_nothing(
    vault_dir: Path, state_dir: Path, started_states: list[VaultState]
) -> None:
    make_clean_repo(vault_dir)
    exclude_file = vault_dir / ".git" / "info" / "exclude"
    before = exclude_file.read_bytes()
    state = start(started_states, make_state(vault_dir, state_dir))

    state.refresh_git_excludes(FixedRoles(["_media"]))

    assert exclude_file.read_bytes() == before
    assert state._git.is_git_excluded("_media/Analysis_Plots/x.png") is True
