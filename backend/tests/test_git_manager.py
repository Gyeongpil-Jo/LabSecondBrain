"""Tests for the Git snapshot manager (docs 02 chapter 7) against real git.

Every repository lives under ``tmp_path``. Both the manager and the helpers here
run git with ``GIT_CONFIG_GLOBAL=/dev/null`` and ``GIT_CONFIG_NOSYSTEM=1`` so the
user's own git configuration is never read or written.
"""

from __future__ import annotations

import json
import os
import threading
import unicodedata
from collections.abc import Callable, Iterator
from datetime import timedelta
from functools import partial
from pathlib import Path

import pytest

from backend.core import proc
from backend.core.git_manager import (
    EXCLUDE_BEGIN_MARKER,
    EXCLUDE_END_MARKER,
    BatchCommitResult,
    GitAdoptionError,
    GitSnapshotManager,
    RollbackNotApplicableError,
    SnapshotFailedError,
    SnapshotNotFoundError,
)
from backend.tests.conftest import FROZEN_NOW

PPT_FOLDER = "_attachments/PPT_Imports/"
PLOT_FOLDER = "_attachments/Analysis_Plots/"
EXCLUDED_FOLDERS = (PPT_FOLDER, PLOT_FOLDER)
NOTE = "20_Measurements/Raman/Raman-261006-01.md"
PLOT = PLOT_FOLDER + "Raman-261006-01.quicklook.png"
SLIDE = PPT_FOLDER + "deck-abc/slide-01.png"
KOREAN_NOTE = "30_Analysis/PPT_Knowledge/[그룹미팅] 발표 자료.md"
DASH_NOTE = "-dash start.md"
GLOB_NOTE = "plain*star?.md"
GIT_TIMEOUT_S = 60.0
FAST_LOCK_WAIT_S = 0.01
STALE_LOCK_AGE = timedelta(seconds=120)
TIMER_WAIT_S = 10.0
SHORT_IDLE_S = 0.05
POLL_INTERVAL_S = 0.02


# --- helpers ----------------------------------------------------------------------


def run_git(vault: Path, *args: str, stdin: bytes | None = None) -> str:
    """Run git on ``vault`` with an isolated configuration and return stdout."""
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
        stdin=stdin,
        timeout_s=GIT_TIMEOUT_S,
        extra_env={
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CEILING_DIRECTORIES": str(root.parent),
            "GIT_LITERAL_PATHSPECS": "1",
        },
    )
    assert result.returncode == 0, result.stderr.decode()
    return result.stdout.decode("utf-8")


def write(vault: Path, rel: str, text: str) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_bytes(vault: Path, rel: str, data: bytes) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def head_sha(vault: Path) -> str:
    return run_git(vault, "rev-parse", "HEAD").strip()


def commit_count(vault: Path) -> int:
    return int(run_git(vault, "rev-list", "--count", "HEAD").strip())


def committed_paths(vault: Path, rev: str = "HEAD") -> set[str]:
    output = run_git(
        vault, "diff-tree", "--root", "-r", "--no-commit-id", "--name-only", "-z", rev
    )
    return {item for item in output.split("\0") if item}


def tracked_paths(vault: Path) -> set[str]:
    output = run_git(vault, "ls-files", "-z")
    return {item for item in output.split("\0") if item}


def porcelain(vault: Path) -> list[str]:
    output = run_git(vault, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    return [item for item in output.split("\0") if item]


def commit_message(vault: Path, rev: str = "HEAD") -> str:
    return run_git(vault, "log", "-1", "--format=%B", rev)


def wait_until(condition: Callable[[], bool]) -> bool:
    """Poll ``condition`` until it holds or ``TIMER_WAIT_S`` passes."""
    pause = threading.Event()
    for _ in range(int(TIMER_WAIT_S / POLL_INTERVAL_S)):
        if condition():
            return True
        pause.wait(POLL_INTERVAL_S)
    return condition()


def latest_kind_is(manager: GitSnapshotManager, kind: str) -> bool:
    return manager.list_snapshots(limit=1)[0].kind == kind


def read_exclude(vault: Path) -> bytes:
    path = vault / ".git/info/exclude"
    return path.read_bytes() if path.exists() else b""


def make_manager(
    vault: Path, state: Path, **kwargs: object
) -> Iterator[GitSnapshotManager]:
    manager = GitSnapshotManager(
        vault,
        state,
        excluded_folders=EXCLUDED_FOLDERS,
        lock_wait_interval_s=FAST_LOCK_WAIT_S,
        **kwargs,  # type: ignore[arg-type]
    )
    try:
        yield manager
    finally:
        manager.cancel_idle_timer()


@pytest.fixture
def manager(vault_dir: Path, state_dir: Path) -> Iterator[GitSnapshotManager]:
    yield from make_manager(vault_dir, state_dir)


@pytest.fixture
def repo(manager: GitSnapshotManager, vault_dir: Path) -> GitSnapshotManager:
    """A bootstrapped vault holding one measurement note."""
    write(vault_dir, NOTE, "---\ntype: measurement\nstatus: raw\n---\nbody\n")
    manager.init_repository()
    return manager


def commit_agent_batch(
    manager: GitSnapshotManager,
    paths: list[str],
    *,
    batch_id: str = "20261006T090000-aaaaaa",
    action: str = "analyze Raman",
    excluded_count: int = 0,
) -> BatchCommitResult:
    return manager.commit_batch(
        batch_id=batch_id,
        action=action,
        origin="agent",
        origin_detail="plugin:raman_spectrum",
        paths=paths,
        snapshot_sha=None,
        excluded_count=excluded_count,
    )


def make_user_repo(vault: Path) -> None:
    """A repository the user made on the host, with one committed note."""
    run_git(vault, "init", "-q", "-b", "trunk")
    write(vault, "a.md", "note\n")
    run_git(vault, "add", "-A", "--", ".")
    run_git(vault, "commit", "-q", "-m", "user commit")


# --- initialisation and the exclude block ------------------------------------------


def test_init_empty_vault_creates_bootstrap_commit_on_main(
    manager: GitSnapshotManager, vault_dir: Path
) -> None:
    assert manager.layout() == "absent"

    info = manager.init_repository()

    assert manager.layout() == "directory"
    assert info.subject == "[agent-snapshot] bootstrap"
    assert info.kind == "agent-snapshot"
    assert run_git(vault_dir, "symbolic-ref", "--short", "HEAD").strip() == "main"
    assert run_git(vault_dir, "config", "--local", "core.autocrlf").strip() == "false"
    assert run_git(vault_dir, "config", "--local", "core.quotepath").strip() == "false"


def test_init_seeded_vault_commits_notes_but_not_app_folders(
    manager: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, NOTE, "note\n")
    write(vault_dir, ".labsb/vault.yaml", "format_version: 1\n")
    write(vault_dir, ".trash/old.md", "old\n")
    write_bytes(vault_dir, PLOT, b"PNG")
    write_bytes(vault_dir, ".DS_Store", b"x")

    manager.init_repository()

    assert tracked_paths(vault_dir) == {NOTE}
    assert porcelain(vault_dir) == []


def test_init_writes_exclude_block_with_attachment_folders(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    exclude = (vault_dir / ".git/info/exclude").read_text(encoding="utf-8")
    block = exclude.split(EXCLUDE_BEGIN_MARKER, 1)[1].split(EXCLUDE_END_MARKER, 1)[0]

    assert block.split() == [
        ".labsb/",
        ".trash/",
        ".obsidian/workspace*.json",
        ".lsb-*.tmp",
        ".DS_Store",
        PPT_FOLDER,
        PLOT_FOLDER,
    ]


def test_write_exclude_block_twice_keeps_user_lines_and_one_block(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    exclude_path = vault_dir / ".git/info/exclude"
    exclude_path.write_text(
        "user-before\n" + exclude_path.read_text(encoding="utf-8") + "user-after\n",
        encoding="utf-8",
    )
    repo.set_excluded_folders([PPT_FOLDER])

    repo.write_exclude_block()
    repo.write_exclude_block()

    text = exclude_path.read_text(encoding="utf-8")
    assert text.count(EXCLUDE_BEGIN_MARKER) == 1
    assert text.count(EXCLUDE_END_MARKER) == 1
    assert "user-before\n" in text and "user-after\n" in text
    assert PPT_FOLDER in text and PLOT_FOLDER not in text


def test_excluded_folder_with_glob_characters_is_written_literally(
    manager: GitSnapshotManager, vault_dir: Path
) -> None:
    manager.set_excluded_folders(["_att [x]/Plots*/"])
    write_bytes(vault_dir, "_att [x]/Plots*/a.png", b"PNG")
    write_bytes(vault_dir, "_att x/Plotsy/b.png", b"PNG")

    manager.init_repository()

    assert tracked_paths(vault_dir) == {"_att x/Plotsy/b.png"}


def test_excluded_folder_outside_vault_is_rejected(
    manager: GitSnapshotManager,
) -> None:
    with pytest.raises(ValueError):
        manager.set_excluded_folders(["../outside/"])


def test_user_global_config_is_ignored_for_commits(
    vault_dir: Path,
    state_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    global_config = "[user]\n\tname = Leaked Global\n\temail = leak@example.invalid\n"
    (fake_home / ".gitconfig").write_text(global_config, encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(fake_home / ".gitconfig"))
    for manager in make_manager(vault_dir, state_dir):
        manager.init_repository()

    author = run_git(vault_dir, "log", "-1", "--format=%an <%ae>").strip()

    assert author == "Lab Second Brain <labsb@localhost>"
    assert (fake_home / ".gitconfig").read_text(encoding="utf-8") == global_config


def test_commit_dates_come_from_the_app_clock(repo: GitSnapshotManager) -> None:
    [info] = repo.list_snapshots(limit=1)

    assert info.committed_at == FROZEN_NOW.isoformat()


# --- adoption ---------------------------------------------------------------------


def test_adopt_repo_with_only_app_excluded_untracked_files_is_clean(
    manager: GitSnapshotManager, vault_dir: Path, state_dir: Path
) -> None:
    make_user_repo(vault_dir)
    write_bytes(vault_dir, ".DS_Store", b"x")
    write(vault_dir, ".obsidian/workspace.json", "{}")
    write(vault_dir, ".trash/old.md", "old\n")
    before_head = head_sha(vault_dir)

    check = manager.check_adoption()

    assert check.clean is True
    assert check.dirty_paths == []
    assert EXCLUDE_BEGIN_MARKER.encode() not in read_exclude(vault_dir)
    assert list((state_dir / "tmp").iterdir()) == []

    manager.adopt_repository()

    assert head_sha(vault_dir) == before_head
    assert run_git(vault_dir, "symbolic-ref", "--short", "HEAD").strip() == "trunk"
    assert porcelain(vault_dir) == []


def test_adopt_repo_with_modified_tracked_file_is_refused(
    manager: GitSnapshotManager, vault_dir: Path, state_dir: Path
) -> None:
    make_user_repo(vault_dir)
    write(vault_dir, "a.md", "changed on the host\n")
    write_bytes(vault_dir, ".DS_Store", b"x")
    exclude_before = read_exclude(vault_dir)

    check = manager.check_adoption()
    with pytest.raises(GitAdoptionError) as caught:
        manager.adopt_repository()

    assert check.clean is False
    assert check.dirty_paths == ["a.md"]
    assert caught.value.code == "adoption_dirty_worktree"
    assert caught.value.paths == ["a.md"]
    assert read_exclude(vault_dir) == exclude_before
    assert list((state_dir / "tmp").iterdir()) == []


def test_adopt_repo_with_untracked_user_note_is_refused(
    manager: GitSnapshotManager, vault_dir: Path
) -> None:
    make_user_repo(vault_dir)
    write(vault_dir, "새 노트.md", "new\n")

    check = manager.check_adoption()

    assert check.dirty_paths == ["새 노트.md"]


def test_adopt_subfolder_of_outer_repo_is_unsupported(
    tmp_path: Path, state_dir: Path
) -> None:
    outer = tmp_path / "outer"
    outer.mkdir()
    make_user_repo(outer)
    vault = outer / "vault"
    vault.mkdir()
    (vault / ".git").mkdir()
    for manager in make_manager(vault, state_dir):
        with pytest.raises(GitAdoptionError) as caught:
            manager.adopt_repository()
        assert caught.value.code == "unsupported_layout"


def test_git_file_layout_is_unsupported(
    manager: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, ".git", "gitdir: ../elsewhere/.git\n")

    assert manager.layout() == "file"
    assert manager.status().state == "unsupported_layout"
    with pytest.raises(GitAdoptionError) as caught:
        manager.adopt_repository()
    assert caught.value.code == "unsupported_layout"


# --- status -----------------------------------------------------------------------


def test_status_reports_branch_head_dirty_count_and_remote_names_only(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_git(
        vault_dir,
        "remote",
        "add",
        "origin",
        "https://token:secret@example.invalid/v.git",
    )
    write(vault_dir, NOTE, "changed\n")
    write(vault_dir, "new.md", "new\n")

    info = repo.status()

    assert info.state == "ok"
    assert info.branch == "main"
    assert info.head == head_sha(vault_dir)
    assert info.dirty_files == 2
    assert info.remotes == ["origin"]
    assert info.upstream is None
    assert info.ahead is None
    assert "secret" not in repr(info)


def test_status_with_upstream_reports_commits_ahead(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_git(vault_dir, "remote", "add", "origin", "/nonexistent/remote.git")
    run_git(vault_dir, "update-ref", "refs/remotes/origin/main", "HEAD")
    run_git(vault_dir, "config", "branch.main.remote", "origin")
    run_git(vault_dir, "config", "branch.main.merge", "refs/heads/main")
    write(vault_dir, "new.md", "new\n")
    repo.commit_human_edits()

    info = repo.status()

    assert info.upstream == "origin/main"
    assert info.ahead == 1


def test_status_detached_head_blocks_snapshot(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_git(vault_dir, "update-ref", "--no-deref", "HEAD", head_sha(vault_dir))
    write(vault_dir, NOTE, "changed\n")

    assert repo.status().state == "detached_head"
    assert repo.status().branch is None
    with pytest.raises(SnapshotFailedError) as caught:
        repo.snapshot("analyze")
    assert caught.value.reason == "detached_head"


@pytest.mark.parametrize(
    "marker", ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG"]
)
def test_status_with_operation_marker_reports_operation_in_progress(
    repo: GitSnapshotManager, vault_dir: Path, marker: str
) -> None:
    (vault_dir / ".git" / marker).write_text("x\n", encoding="utf-8")

    assert repo.status().state == "operation_in_progress"


def test_status_with_rebase_folder_reports_operation_in_progress(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    (vault_dir / ".git/rebase-merge").mkdir()

    assert repo.status().state == "operation_in_progress"


def test_fresh_index_lock_reports_locked_and_blocks_snapshot(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    lock = vault_dir / ".git/index.lock"
    lock.write_text("", encoding="utf-8")
    os.utime(lock, (FROZEN_NOW.timestamp(), FROZEN_NOW.timestamp()))
    write(vault_dir, NOTE, "changed\n")

    assert repo.status().state == "locked"
    with pytest.raises(SnapshotFailedError) as caught:
        repo.snapshot("analyze")
    assert caught.value.reason == "locked"
    assert lock.exists()


def test_stale_index_lock_is_removed_and_reported(
    vault_dir: Path, state_dir: Path
) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    for manager in make_manager(
        vault_dir,
        state_dir,
        audit_hook=lambda result, details: events.append((result, dict(details))),
    ):
        manager.init_repository()
        lock = vault_dir / ".git/index.lock"
        lock.write_text("", encoding="utf-8")
        stale = (FROZEN_NOW - STALE_LOCK_AGE).timestamp()
        os.utime(lock, (stale, stale))
        write(vault_dir, NOTE, "changed\n")

        info = manager.snapshot("analyze")

        assert info is not None
        assert not lock.exists()
        assert [result for result, _ in events] == ["stale_lock_removed"]


# --- snapshots and batch commits ----------------------------------------------------


def test_snapshot_clean_worktree_makes_no_commit(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    assert repo.snapshot("analyze") is None
    assert commit_count(vault_dir) == 1


def test_snapshot_dirty_worktree_commits_whole_tree(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, NOTE, "edited in Obsidian\n")
    write(vault_dir, "00_Inbox/idea.md", "idea\n")
    write_bytes(vault_dir, PLOT, b"PNG")

    info = repo.snapshot("analyze Raman")

    assert info is not None
    assert info.subject == "[agent-snapshot] analyze Raman"
    assert info.files_changed == 2
    assert committed_paths(vault_dir) == {NOTE, "00_Inbox/idea.md"}
    assert porcelain(vault_dir) == []


def test_batch_commit_contains_only_batch_paths_and_trailers(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, "human.md", "human edit stays out\n")
    write(vault_dir, NOTE, "---\ntype: measurement\nstatus: processed\n---\nbody\n")
    write(vault_dir, "40_Lit/@x.import.md", "import\n")

    result = commit_agent_batch(repo, [NOTE, "40_Lit/@x.import.md"], excluded_count=1)

    assert result.commit == head_sha(vault_dir)
    assert committed_paths(vault_dir) == {NOTE, "40_Lit/@x.import.md"}
    assert porcelain(vault_dir) == ["?? human.md"]
    message = commit_message(vault_dir)
    assert message.startswith(
        "[agent] analyze Raman (batch 20261006T090000-aaaaaa)\n\n"
    )
    assert message.strip().splitlines()[-5:] == [
        "Lsb-Batch: 20261006T090000-aaaaaa",
        "Lsb-Origin: agent",
        "Lsb-Origin-Detail: plugin:raman_spectrum",
        "Lsb-Snapshot: none",
        "Lsb-Excluded: 1",
    ]


def test_batch_commit_leaves_out_git_excluded_attachments(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, NOTE, "---\ntype: measurement\nstatus: processed\n---\nbody\n")
    write_bytes(vault_dir, PLOT, b"PNG")

    result = commit_agent_batch(repo, [NOTE, PLOT])

    assert result.commit is not None
    assert committed_paths(vault_dir) == {NOTE}
    assert result.paths == [NOTE]
    assert result.git_excluded == [PLOT]
    assert "Lsb-Excluded: 0" in commit_message(vault_dir)
    assert porcelain(vault_dir) == []


def test_batch_with_only_excluded_paths_makes_no_commit(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write_bytes(vault_dir, PLOT, b"PNG")
    write_bytes(vault_dir, SLIDE, b"PNG")
    before = head_sha(vault_dir)

    result = commit_agent_batch(repo, [PLOT, SLIDE])

    assert result.commit is None
    assert result.paths == []
    assert head_sha(vault_dir) == before
    assert [s.batch_id for s in repo.list_snapshots()] == [None]
    with pytest.raises(RollbackNotApplicableError):
        repo.rollback_preview("20261006T090000-aaaaaa")


def test_batch_commit_with_no_real_change_makes_no_commit(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    before = head_sha(vault_dir)

    result = commit_agent_batch(repo, [NOTE])

    assert result.commit is None
    assert head_sha(vault_dir) == before


def test_batch_commit_handles_korean_space_bracket_dash_and_glob_names(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    names = [KOREAN_NOTE, DASH_NOTE, GLOB_NOTE]
    for name in names:
        write(vault_dir, name, f"{name}\n")
    write(vault_dir, "plain-star-.md", "decoy for the glob name\n")

    commit_agent_batch(repo, names)

    assert committed_paths(vault_dir) == set(names)
    assert porcelain(vault_dir) == ["?? plain-star-.md"]
    changes = repo.changed_files(head_sha(vault_dir))
    assert sorted((c.path, c.status) for c in changes) == sorted(
        (name, "A") for name in names
    )
    assert f"+{KOREAN_NOTE}\n" in repo.patch(head_sha(vault_dir), KOREAN_NOTE)


def test_batch_commit_records_a_deleted_path(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    (vault_dir / NOTE).unlink()

    result = commit_agent_batch(repo, [NOTE])

    assert result.commit is not None
    assert repo.changed_files(result.commit)[0].status == "D"


# --- human commits ------------------------------------------------------------------


def test_human_edit_allowed_and_human_commit_created(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, NOTE, "---\ntype: measurement\nstatus: raw\n---\nhuman text\n")
    write(vault_dir, KOREAN_NOTE, "사람의 메모\n")
    repo.record_human_edit()

    info = repo.commit_human_edits()

    assert info is not None
    assert info.kind == "human"
    assert info.subject == "[human] edits (2 files)"
    assert committed_paths(vault_dir) == {NOTE, KOREAN_NOTE}
    assert porcelain(vault_dir) == []
    assert repo.human_edits_pending is False


def test_commit_human_edits_clean_worktree_returns_none(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    assert repo.commit_human_edits() is None
    assert commit_count(vault_dir) == 1


def test_human_idle_timer_runs_idle_action_after_idle_time(
    vault_dir: Path, state_dir: Path
) -> None:
    fired = threading.Event()
    for manager in make_manager(
        vault_dir,
        state_dir,
        human_idle_seconds=SHORT_IDLE_S,
        on_human_idle=fired.set,
    ):
        manager.record_human_edit()

        assert fired.wait(TIMER_WAIT_S)


def test_human_idle_timer_default_action_commits(
    vault_dir: Path, state_dir: Path
) -> None:
    for manager in make_manager(vault_dir, state_dir, human_idle_seconds=SHORT_IDLE_S):
        manager.init_repository()
        write(vault_dir, "note.md", "typed\n")

        manager.record_human_edit()

        assert wait_until(partial(latest_kind_is, manager, "human"))


def test_shutdown_commits_pending_human_edits(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, "note.md", "typed\n")
    repo.record_human_edit()

    info = repo.shutdown()

    assert info is not None and info.kind == "human"


# --- listing and diffs --------------------------------------------------------------


def test_list_snapshots_parses_kinds_batches_and_rollbacks(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, NOTE, "processed\n")
    commit_agent_batch(repo, [NOTE], batch_id="b-1")
    write(vault_dir, "note.md", "typed\n")
    repo.commit_human_edits()
    repo.rollback("b-1", rollback_batch_id="r-1")

    items = repo.list_snapshots()

    assert [item.kind for item in items] == [
        "rollback",
        "human",
        "agent",
        "agent-snapshot",
    ]
    rollback, human, agent, bootstrap = items
    assert rollback.reverts == "b-1"
    assert rollback.batch_id == "r-1"
    assert agent.batch_id == "b-1"
    assert agent.origin_detail == "plugin:raman_spectrum"
    assert agent.rolled_back is True
    assert agent.files_changed == 1
    assert human.batch_id is None
    assert bootstrap.files_changed == 1


def test_list_snapshots_filters_by_kind_and_limit(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    for index in range(3):
        write(vault_dir, NOTE, f"v{index}\n")
        commit_agent_batch(repo, [NOTE], batch_id=f"b-{index}")

    agents = repo.list_snapshots(limit=2, kind="agent")

    assert [item.batch_id for item in agents] == ["b-2", "b-1"]
    assert repo.list_snapshots(kind="human") == []


def test_list_snapshots_marks_user_commits_as_other(
    manager: GitSnapshotManager, vault_dir: Path
) -> None:
    make_user_repo(vault_dir)
    manager.adopt_repository()

    [item] = manager.list_snapshots()

    assert item.kind == "other"
    assert item.subject == "user commit"


def test_list_snapshots_on_unborn_branch_is_empty(
    manager: GitSnapshotManager, vault_dir: Path
) -> None:
    run_git(vault_dir, "init", "-q", "-b", "main")

    assert manager.list_snapshots() == []
    assert manager.status().head is None


@pytest.mark.parametrize("sha", ["zzzz", "abc", "0" * 40, "HEAD", "-n"])
def test_changed_files_unknown_or_malformed_sha_is_not_found(
    repo: GitSnapshotManager, sha: str
) -> None:
    with pytest.raises(SnapshotNotFoundError):
        repo.changed_files(sha)
    with pytest.raises(SnapshotNotFoundError):
        repo.patch(sha, NOTE)


def test_patch_shows_three_lines_of_context(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    lines = [f"line {n}" for n in range(1, 11)]
    write(vault_dir, DASH_NOTE, "\n".join(lines) + "\n")
    first = commit_agent_batch(repo, [DASH_NOTE], batch_id="b-1").commit
    lines[5] = "line six changed"
    write(vault_dir, DASH_NOTE, "\n".join(lines) + "\n")
    second = commit_agent_batch(repo, [DASH_NOTE], batch_id="b-2").commit
    assert first is not None and second is not None

    patch = repo.patch(second, DASH_NOTE)

    assert "-line 6\n+line six changed\n" in patch
    assert " line 3\n" in patch and " line 9\n" in patch
    assert "\n line 2\n" not in patch


# --- rollback -----------------------------------------------------------------------

ORIGINAL_NOTE = "---\ntype: measurement\nstatus: raw\n---\nbody\n"
PROCESSED_NOTE = "---\ntype: measurement\nstatus: processed\n---\nbody\n"


def run_rollback_batch(repo: GitSnapshotManager, vault: Path) -> None:
    """Batch b-1 modifies NOTE and creates two notes and a plot."""
    write(vault, NOTE, PROCESSED_NOTE)
    write(vault, KOREAN_NOTE, "knowledge\n")
    write(vault, DASH_NOTE, "dash\n")
    write_bytes(vault, PLOT, b"PNG")
    commit_agent_batch(repo, [NOTE, KOREAN_NOTE, DASH_NOTE, PLOT], batch_id="b-1")


def test_rollback_restores_modified_files_and_trashes_created_files(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_rollback_batch(repo, vault_dir)

    result = repo.rollback("b-1", rollback_batch_id="r-1")

    assert sorted(result.reverted) == sorted([NOTE, KOREAN_NOTE, DASH_NOTE])
    assert result.skipped == [] and result.conflicts == []
    assert result.commit == head_sha(vault_dir)
    assert (vault_dir / NOTE).read_text(encoding="utf-8") == ORIGINAL_NOTE
    assert not (vault_dir / KOREAN_NOTE).exists()
    assert (vault_dir / ".trash/[그룹미팅] 발표 자료.md").read_text() == "knowledge\n"
    assert (vault_dir / ".trash" / DASH_NOTE).exists()
    assert (vault_dir / PLOT).read_bytes() == b"PNG"
    assert porcelain(vault_dir) == []
    message = commit_message(vault_dir)
    assert message.startswith("[rollback] analyze Raman (batch b-1)\n\n")
    assert message.strip().splitlines()[-3:] == [
        "Lsb-Batch: r-1",
        "Lsb-Reverts: b-1",
        "Lsb-Conflicts: 0",
    ]


def test_rollback_preview_classifies_without_writing(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_rollback_batch(repo, vault_dir)
    before = head_sha(vault_dir)

    preview = repo.rollback_preview("b-1")

    assert preview.commit is None
    assert sorted(preview.reverted) == sorted([NOTE, KOREAN_NOTE, DASH_NOTE])
    assert head_sha(vault_dir) == before
    assert (vault_dir / NOTE).read_text(encoding="utf-8") == PROCESSED_NOTE
    assert repo.holds.list() == []


def test_rollback_leaves_human_modified_files_as_conflicts(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_rollback_batch(repo, vault_dir)
    write(vault_dir, NOTE, PROCESSED_NOTE + "human addition\n")
    write(vault_dir, KOREAN_NOTE, "knowledge edited by a human\n")

    result = repo.rollback("b-1", rollback_batch_id="r-1")

    assert result.reverted == [DASH_NOTE]
    assert sorted((c.path, c.reason) for c in result.conflicts) == sorted(
        [(NOTE, "modified_after_batch"), (KOREAN_NOTE, "modified_after_batch")]
    )
    assert (vault_dir / NOTE).read_text(encoding="utf-8").endswith("human addition\n")
    assert "Lsb-Conflicts: 2" in commit_message(vault_dir)
    snapshot_subject = run_git(vault_dir, "log", "-1", "--format=%s", "HEAD~1")
    assert snapshot_subject.strip() == "[agent-snapshot] rollback b-1"


def test_rollback_reports_gone_missing_and_already_reverted_files(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, NOTE, PROCESSED_NOTE)
    write(vault_dir, "other.md", "v1\n")
    write(vault_dir, KOREAN_NOTE, "knowledge\n")
    repo.commit_human_edits()
    write(vault_dir, NOTE, ORIGINAL_NOTE + "agent\n")
    write(vault_dir, "other.md", "v2\n")
    write(vault_dir, DASH_NOTE, "created\n")
    write(vault_dir, KOREAN_NOTE, "knowledge v2\n")
    commit_agent_batch(repo, [NOTE, "other.md", DASH_NOTE, KOREAN_NOTE], batch_id="b-1")
    write(vault_dir, NOTE, PROCESSED_NOTE)  # already back to the parent's content
    (vault_dir / "other.md").unlink()
    (vault_dir / DASH_NOTE).unlink()

    preview = repo.rollback_preview("b-1")

    assert preview.reverted == [KOREAN_NOTE]
    assert sorted((s.path, s.reason) for s in preview.skipped) == sorted(
        [(NOTE, "already_reverted"), (DASH_NOTE, "already_gone")]
    )
    assert [(c.path, c.reason) for c in preview.conflicts] == [("other.md", "missing")]


def test_rollback_twice_is_not_applicable(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_rollback_batch(repo, vault_dir)
    repo.rollback("b-1")

    with pytest.raises(RollbackNotApplicableError) as caught:
        repo.rollback("b-1")
    assert caught.value.code == "rollback_not_applicable"


def test_rollback_of_unknown_or_human_batch_is_not_applicable(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    with pytest.raises(RollbackNotApplicableError):
        repo.rollback_preview("no-such-batch")
    run_rollback_batch(repo, vault_dir)
    rollback = repo.rollback("b-1", rollback_batch_id="r-1")
    assert rollback.commit is not None
    with pytest.raises(RollbackNotApplicableError):
        repo.rollback_preview("r-1")


def test_rollback_adds_holds_and_release_clears_them(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_rollback_batch(repo, vault_dir)

    repo.rollback("b-1", rollback_batch_id="r-1")

    holds_file = vault_dir / ".labsb/rollback_holds.json"
    stored = json.loads(holds_file.read_text(encoding="utf-8"))
    assert sorted(item["path"] for item in stored) == sorted(
        [NOTE, KOREAN_NOTE, DASH_NOTE]
    )
    assert {item["batch_id"] for item in stored} == {"b-1"}
    assert {item["created_at"] for item in stored} == {FROZEN_NOW.isoformat()}
    assert repo.is_held(NOTE) is True
    assert repo.is_held("other.md") is False

    assert repo.release_hold(NOTE) is True
    assert repo.release_hold(NOTE) is False
    assert repo.is_held(NOTE) is False
    assert repo.is_held(KOREAN_NOTE) is True


def test_rollback_trash_name_collision_gets_timestamp_suffix(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, ".trash/" + DASH_NOTE, "older trash\n")
    run_rollback_batch(repo, vault_dir)

    repo.rollback("b-1")

    stamp = FROZEN_NOW.strftime("%Y%m%d-%H%M%S")
    assert (vault_dir / ".trash" / f"-dash start {stamp}.md").read_text() == "dash\n"
    assert (vault_dir / ".trash" / DASH_NOTE).read_text() == "older trash\n"


def test_rollback_restores_file_mode(repo: GitSnapshotManager, vault_dir: Path) -> None:
    write(vault_dir, NOTE, PROCESSED_NOTE)
    commit_agent_batch(repo, [NOTE], batch_id="b-1")
    os.chmod(vault_dir / NOTE, 0o600)

    repo.rollback("b-1")

    assert (vault_dir / NOTE).stat().st_mode & 0o777 == 0o600


def test_rollback_through_symlinked_folder_is_a_conflict(
    repo: GitSnapshotManager, vault_dir: Path, tmp_path: Path
) -> None:
    write(vault_dir, "sub/a.md", "v1\n")
    repo.commit_human_edits()
    write(vault_dir, "sub/a.md", "v2\n")
    commit_agent_batch(repo, ["sub/a.md"], batch_id="b-1")
    outside = tmp_path / "outside"
    write(outside, "a.md", "v2\n")
    (vault_dir / "sub/a.md").unlink()
    (vault_dir / "sub").rmdir()
    (vault_dir / "sub").symlink_to(outside, target_is_directory=True)

    result = repo.rollback("b-1")

    assert result.reverted == []
    assert [(c.path, c.reason) for c in result.conflicts] == [
        ("sub/a.md", "modified_after_batch")
    ]
    assert (outside / "a.md").read_text(encoding="utf-8") == "v2\n"


def test_excluded_folder_match_ignores_case_and_unicode_form(
    manager: GitSnapshotManager,
) -> None:
    nfd_folder = unicodedata.normalize("NFD", "_첨부/플롯/")
    manager.set_excluded_folders([PLOT_FOLDER, nfd_folder])

    assert manager.is_git_excluded("_ATTACHMENTS/analysis_plots/x.png") is True
    assert manager.is_git_excluded("_첨부/플롯/x.png") is True
    assert manager.is_git_excluded("_attachments/Other/x.png") is False
    assert manager.is_git_excluded(".trash/old.md") is True


# --- review fixes (Step 2 review: writer-rollback-2, paths-policy-1/3, api-security-3)


def add_filter_driver(vault: Path, marker: Path) -> None:
    """A repository-local clean filter that leaves ``marker`` behind if it runs."""
    run_git(vault, "config", "--local", "filter.x.clean", f"touch '{marker}'; cat")
    attributes = vault / ".git" / "info" / "attributes"
    attributes.parent.mkdir(parents=True, exist_ok=True)
    attributes.write_text("* filter=x\n", encoding="utf-8")


def test_snapshot_with_local_filter_driver_does_not_run_it(
    repo: GitSnapshotManager, vault_dir: Path, tmp_path: Path
) -> None:
    marker = tmp_path / "filter-ran"
    add_filter_driver(vault_dir, marker)
    write(vault_dir, NOTE, "edited in Obsidian\n")
    before = head_sha(vault_dir)

    with pytest.raises(SnapshotFailedError) as caught:
        repo.snapshot("analyze")

    assert caught.value.reason == "unsafe_config"
    assert not marker.exists()
    assert head_sha(vault_dir) == before


def test_status_with_local_filter_driver_is_unsafe_config_without_running_it(
    repo: GitSnapshotManager, vault_dir: Path, tmp_path: Path
) -> None:
    marker = tmp_path / "filter-ran"
    add_filter_driver(vault_dir, marker)
    write(vault_dir, NOTE, "edited in Obsidian\n")

    status = repo.status()

    assert status.state == "unsafe_config"
    assert repo.unsafe_config_keys() == ["filter.x.clean"]
    assert not marker.exists()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("diff.x.textconv", "cat"),
        ("diff.external", "cat"),
        ("include.path", "other.config"),
        ("includeIf.gitdir:/x/.path", "other.config"),
        ("core.attributesFile", "/tmp/attributes"),
        ("core.sshCommand", "ssh"),
    ],
)
def test_unsafe_config_keys_name_command_running_local_settings(
    repo: GitSnapshotManager, vault_dir: Path, key: str, value: str
) -> None:
    run_git(vault_dir, "config", "--local", key, value)

    keys = repo.unsafe_config_keys()

    assert len(keys) == 1 and keys[0].lower() == key.lower()
    assert repo.status().state == "unsafe_config"


def test_safe_local_config_keeps_state_ok(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    run_git(vault_dir, "config", "--local", "core.hooksPath", ".husky")
    run_git(vault_dir, "config", "--local", "core.fsmonitor", "true")

    assert repo.unsafe_config_keys() == []
    assert repo.status().state == "ok"


def test_adopt_repo_with_local_filter_driver_is_refused_with_keys(
    manager: GitSnapshotManager, vault_dir: Path, tmp_path: Path
) -> None:
    make_user_repo(vault_dir)
    marker = tmp_path / "filter-ran"
    add_filter_driver(vault_dir, marker)
    write(vault_dir, "a.md", "touched on the host\n")
    exclude_before = read_exclude(vault_dir)

    with pytest.raises(GitAdoptionError) as check:
        manager.check_adoption()
    with pytest.raises(GitAdoptionError) as adopt:
        manager.adopt_repository()

    assert check.value.code == adopt.value.code == "adoption_unsafe_git_config"
    assert check.value.keys == ["filter.x.clean"]
    assert not marker.exists()
    assert read_exclude(vault_dir) == exclude_before


def test_batch_commit_with_user_gitignored_path_commits_the_rest(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, ".gitignore", "Weekly_Audit_*.md\n")
    run_git(vault_dir, "add", "-A", "--", ".")
    run_git(vault_dir, "commit", "-q", "-m", "user ignore rules")
    audit_note = "90_Dashboards/Weekly_Audit_2026-W49.md"
    write(vault_dir, NOTE, "---\ntype: measurement\nstatus: processed\n---\nbody\n")
    write(vault_dir, audit_note, "audit\n")

    result = commit_agent_batch(repo, [NOTE, audit_note])

    assert result.commit == head_sha(vault_dir)
    assert committed_paths(vault_dir) == {NOTE}
    assert result.git_excluded == [audit_note]
    assert "Lsb-Excluded: 0" in commit_message(vault_dir)
    assert run_git(vault_dir, "diff", "--cached", "--name-only") == ""


def test_snapshot_paths_commits_only_given_paths_that_differ_from_head(
    repo: GitSnapshotManager, vault_dir: Path
) -> None:
    write(vault_dir, NOTE, "saved by a person\n")
    write(vault_dir, "00_Inbox/idea.md", "untouched by the snapshot\n")
    write(vault_dir, "same.md", "")
    before = commit_count(vault_dir)

    info = repo.snapshot_paths([NOTE, PLOT], "analyze Raman")

    assert info is not None and info.subject == "[agent-snapshot] analyze Raman"
    assert committed_paths(vault_dir) == {NOTE}
    assert commit_count(vault_dir) == before + 1
    assert repo.snapshot_paths([NOTE], "analyze Raman") is None
    assert commit_count(vault_dir) == before + 1


def test_hold_matches_other_case_and_unicode_form(
    repo: GitSnapshotManager,
) -> None:
    nfd = unicodedata.normalize("NFD", "30_Analysis/PPT_Knowledge/발표.md")
    repo.holds.add([NOTE, nfd], "b-1")

    assert repo.is_held(NOTE.lower()) is True
    assert repo.is_held("30_ANALYSIS/ppt_knowledge/발표.md") is True
    assert [hold.path for hold in repo.holds.list()][1] == unicodedata.normalize(
        "NFC", nfd
    )
    repo.holds.add([NOTE.upper()], "b-2")
    assert len(repo.holds.list()) == 2
    assert repo.release_hold(NOTE.lower()) is True
    assert repo.is_held(NOTE) is False
