"""Tests for ``VaultWriter`` (docs 02 chapters 4 and 6, 10.2, 10.3, D-03, D-09)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import stat
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import pytest

from backend.core import vault_writer
from backend.core.audit_log import AuditLog, AuditRecord
from backend.core.git_manager import (
    BatchCommitFailedError,
    GitSnapshotManager,
    GitStateError,
    SnapshotFailedError,
)
from backend.core.guardrails import (
    DEFAULT_RULES_PATH,
    EffectivePolicy,
    GuardrailViolationError,
    WriteOp,
    WriteOrigin,
)
from backend.core.note_file import DELETE, body_sha256, parse_note
from backend.core.paths import VaultPathConfig, VaultPathError
from backend.core.profile_loader import ProfileRegistry
from backend.core.vault_indexer import Indexer, IndexNotReadyError
from backend.core.vault_state import VaultState
from backend.core.vault_writer import (
    BatchClosedError,
    CanvasInvalidError,
    IfMatchRequiredError,
    NameConflictError,
    NoteExistsError,
    SequenceExhaustedError,
    SequenceScope,
    VaultWriter,
    WriteConflictError,
)
from backend.plugin_api import JsonValue
from backend.tests.conftest import BUILTIN_PROFILE_ID
from backend.tests.test_vault_state import run_git

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLE_VAULT: Final = REPO_ROOT / "sample_vault"
PROFILES_DIR: Final = REPO_ROOT / "profiles"
ACTIVE_PROFILE: Final = BUILTIN_PROFILE_ID
ATTACHMENTS: Final = "_attachments"
NEW_ATTACHMENTS: Final = "_media"
CLONE_ID: Final = "my-lab"
GENERATED_ATTACHMENT_FOLDERS: Final = (
    f"{ATTACHMENTS}/PPT_Imports/",
    f"{ATTACHMENTS}/Analysis_Plots/",
)

HE: Final = WriteOrigin.HUMAN_EDIT
HT: Final = WriteOrigin.HUMAN_TRIGGERED
AG: Final = WriteOrigin.AGENT
NOTES_SAVE: Final = "api:notes.save"
WORKER: Final = "worker:ppt_watcher"

INBOX_NOTE: Final = "00_Inbox/idea.md"
INBOX_TEXT: Final = '---\ntitle: "Idea"\n---\n# Idea\n\nFirst draft.\n'
SYSTEMS_FOLDER: Final = "17_Systems"
SYSTEM_NOTE: Final = f"{SYSTEMS_FOLDER}/SYS-001.md"
RUN_NOTE: Final = "25_Sim_Runs/SIM-261112-01.md"
"""The processed seed run: its plugin-owned fields can be patched by the plugin."""
PLUGIN_DETAIL: Final = "plugin:trajectory_summary"
KNOWLEDGE: Final = "30_Analysis/PPT_Knowledge/LabMeeting-261118.md"
KNOWLEDGE_TEXT: Final = (
    '---\ntype: ppt_knowledge\ntitle: "Lab meeting"\n---\n# Lab meeting\n\n'
    "Slide 01 links [[SYS-001]].\n"
)
KNOWLEDGE_TEXT_V2: Final = KNOWLEDGE_TEXT.replace("Slide 01", "Slide 02")
PLOT: Final = f"{ATTACHMENTS}/Analysis_Plots/SIM-261112-01.quicklook.png"
SLIDE: Final = f"{ATTACHMENTS}/PPT_Imports/LabMeeting/abc123/slide-01.png"
CANVAS: Final = "90_Dashboards/board.canvas"
CANVAS_TEXT: Final = '{"nodes": [], "edges": []}\n'
PNG_BYTES: Final = b"\x89PNG\r\n\x1a\nfake-plot"
TEMP_GLOB: Final = ".lsb-*.tmp"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- the stack ---------------------------------------------------------------------


@dataclass
class RecordingNotifier:
    """Stands in for ``NotificationService.notify``/``resolve`` (03 8.1)."""

    calls: list[tuple[str, Mapping[str, JsonValue], str, str | None]] = field(
        default_factory=list
    )
    resolved: list[tuple[str, str | None]] = field(default_factory=list)

    def notify(
        self,
        type: str,
        params: Mapping[str, JsonValue],
        fingerprint: str,
        *,
        path: str | None = None,
    ) -> None:
        self.calls.append((type, dict(params), fingerprint, path))

    def resolve(self, type: str, path: str | None) -> int:
        self.resolved.append((type, path))
        return 0

    def kinds(self) -> list[str]:
        return [call[0] for call in self.calls]

    def resolved_kinds(self) -> list[str]:
        return [item[0] for item in self.resolved]


@dataclass
class WriterStack:
    """A seeded vault with every collaborator ``VaultWriter`` needs."""

    vault: Path
    state: Path
    registry: ProfileRegistry
    git: GitSnapshotManager
    vault_state: VaultState
    index: Indexer
    audit: AuditLog
    notifier: RecordingNotifier
    writer: VaultWriter

    def read(self, rel: str) -> bytes:
        return (self.vault / rel).read_bytes()

    def write_raw(self, rel: str, text: str) -> None:
        """A change made outside the app (Obsidian, an editor on the host)."""
        target = self.vault / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def records(self) -> list[AuditRecord]:
        return list(reversed(self.audit.tail(10_000)))

    def log(self, *args: str) -> list[str]:
        return run_git(self.vault, "log", "--format=%s", *args).splitlines()

    def close(self) -> None:
        self.git.cancel_idle_timer()
        self.index.close()
        self.vault_state.close()


def build_stack(base: Path) -> WriterStack:
    """Seed ``sample_vault/`` into a fresh vault and wire the writer (02 8.3)."""
    vault = base / "vault"
    state = base / "state"
    user_profiles = base / "user_profiles"
    for folder in (vault, state, user_profiles):
        folder.mkdir(parents=True)
    registry = ProfileRegistry(
        PROFILES_DIR, user_profiles, state, active_profile=ACTIVE_PROFILE
    )
    git = GitSnapshotManager(
        vault, state, excluded_folders=GENERATED_ATTACHMENT_FOLDERS
    )
    vault_state = VaultState(
        vault,
        state,
        git=git,
        sample_vault_path=SAMPLE_VAULT,
        initial_profile=ACTIVE_PROFILE,
        generated_attachment_folders=GENERATED_ATTACHMENT_FOLDERS,
    )
    vault_state.start()
    config = vault_state.config()
    assert config is not None
    index = Indexer(vault, state, registry, vault_id=config.vault_id)
    index.open()
    index.build()
    audit = AuditLog(vault_state.vault_path / ".labsb")
    notifier = RecordingNotifier()
    writer = VaultWriter(
        paths=VaultPathConfig(
            root=vault, attachment_dirs=tuple(registry.role_paths("attachments"))
        ),
        policy=EffectivePolicy.load(DEFAULT_RULES_PATH, registry),
        profiles=registry,
        index=index,
        git=git,
        audit=audit,
        pending=vault_state.pending,
        vault_state=vault_state,
        notifier=notifier,
    )
    return WriterStack(
        vault=vault_state.vault_path,
        state=state,
        registry=registry,
        git=git,
        vault_state=vault_state,
        index=index,
        audit=audit,
        notifier=notifier,
        writer=writer,
    )


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[WriterStack]:
    built = build_stack(tmp_path)
    yield built
    built.close()


def human_create(stack: WriterStack, rel: str, text: str) -> None:
    with stack.writer.batch(HE, "api:notes.create", "create note") as batch:
        batch.create(rel, text)


def agent_generate(stack: WriterStack, rel: str, text: str) -> vault_writer.WriteResult:
    with stack.writer.batch(AG, WORKER, "sync knowledge") as batch:
        return batch.write_generated(rel, text)


# --- 6.3 step 1: path ---------------------------------------------------------------


def test_refused_path_writes_nothing_and_records_one_denied(
    stack: WriterStack,
) -> None:
    before = len(stack.records())
    with stack.writer.batch(HE, "api:notes.create", "create") as batch:
        with pytest.raises(VaultPathError) as caught:
            batch.create("../escape.md", "x\n")
    assert caught.value.code == "path_traversal"
    assert not (stack.vault.parent / "escape.md").exists()
    new = stack.records()[before:]
    assert [(r.result, r.code, r.op) for r in new] == [
        ("denied", "path_traversal", "create")
    ]


# --- 6.3 step 2: policy -------------------------------------------------------------


def test_refused_write_leaves_no_bytes_and_one_audit_record(
    stack: WriterStack,
) -> None:
    before = len(stack.records())
    with stack.writer.batch(AG, WORKER, "agent inbox note") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.create(INBOX_NOTE, INBOX_TEXT)
    assert caught.value.code == "default_deny"
    assert not (stack.vault / INBOX_NOTE).exists()
    assert list(stack.vault.rglob(TEMP_GLOB)) == []
    new = stack.records()[before:]
    assert len(new) == 1
    record = new[0]
    assert (record.result, record.code, record.path, record.origin) == (
        "denied",
        "default_deny",
        INBOX_NOTE,
        "agent",
    )
    assert record.batch_id is not None and record.action == "agent inbox note"


def test_invalid_origin_detail_is_a_programming_error(stack: WriterStack) -> None:
    with pytest.raises(ValueError):
        with stack.writer.batch(AG, "Worker:Bad Name", "x"):
            pass


# --- 6.3 steps 3–9 in order: a successful create --------------------------------------


def test_create_writes_indexes_and_audits_allowed(stack: WriterStack) -> None:
    with stack.writer.batch(HE, "api:notes.create", "create note") as batch:
        result = batch.create(INBOX_NOTE, INBOX_TEXT)
    data = INBOX_TEXT.encode()
    assert stack.read(INBOX_NOTE) == data
    assert (result.path, result.op, result.changed) == (
        INBOX_NOTE,
        WriteOp.CREATE,
        True,
    )
    assert (result.before_sha256, result.after_sha256) == (None, sha(data))
    assert stack.index.find_by_name("idea") == [INBOX_NOTE]
    record = stack.records()[-1]
    assert (record.result, record.op, record.path, record.rule) == (
        "allowed",
        "create",
        INBOX_NOTE,
        "human_edit",
    )
    assert (record.before_sha256, record.after_sha256) == (None, sha(data))
    assert list(stack.vault.rglob(TEMP_GLOB)) == []


def test_new_file_gets_mode_0644_and_missing_folders(stack: WriterStack) -> None:
    rel = "00_Inbox/deep/er/note.md"
    human_create(stack, rel, INBOX_TEXT)
    assert stat.S_IMODE(os.stat(stack.vault / rel).st_mode) == 0o644


def test_create_existing_target_raises_note_exists_and_keeps_file(
    stack: WriterStack,
) -> None:
    original = stack.read(SYSTEM_NOTE)
    with stack.writer.batch(HE, "api:notes.create", "create") as batch:
        with pytest.raises(NoteExistsError) as caught:
            batch.create(SYSTEM_NOTE, "---\ntype: system\n---\n")
    assert caught.value.path == SYSTEM_NOTE
    assert stack.read(SYSTEM_NOTE) == original


def test_create_name_used_elsewhere_raises_name_conflict(stack: WriterStack) -> None:
    rel = "00_Inbox/SYS-001.md"
    with stack.writer.batch(HE, "api:notes.create", "create") as batch:
        with pytest.raises(NameConflictError) as caught:
            batch.create(rel, INBOX_TEXT)
    assert caught.value.name == "SYS-001"
    assert caught.value.existing_path == SYSTEM_NOTE
    assert not (stack.vault / rel).exists()


def test_name_conflict_sees_a_note_created_moments_before(
    stack: WriterStack,
) -> None:
    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    with stack.writer.batch(HE, "api:notes.create", "create") as batch:
        with pytest.raises(NameConflictError):
            batch.create("50_Concepts/IDEA.md", INBOX_TEXT)


def test_create_note_while_index_building_raises_index_not_ready(
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stack.index, "_status", "building")
    with stack.writer.batch(HE, "api:notes.create", "create") as batch:
        with pytest.raises(IndexNotReadyError):
            batch.create(INBOX_NOTE, INBOX_TEXT)
    assert not (stack.vault / INBOX_NOTE).exists()


def test_create_fills_empty_required_keys_and_reports_them(
    stack: WriterStack,
) -> None:
    text = (
        '---\ntype: sim_input\nsystem: "[[SYS-001]]"\ndate:\nensemble: "NPT"\n---\n'
        "# INP-261006-09\n"
    )
    with stack.writer.batch(HE, "api:notes.create", "quick capture") as batch:
        result = batch.create("18_Sim_Inputs/INP-261006-09.md", text)
    assert result.filled_keys == ("date",)
    written = stack.read("18_Sim_Inputs/INP-261006-09.md").decode()
    assert 'date: "⟦?⟧"' in written
    assert 'ensemble: "NPT"' in written


def test_concurrent_creates_of_one_path_let_exactly_one_win(
    stack: WriterStack,
) -> None:
    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    def attempt(text: str) -> None:
        barrier.wait()
        try:
            with stack.writer.batch(HE, "api:notes.create", "race") as batch:
                batch.create(INBOX_NOTE, text)
            outcomes.append("created")
        except (NoteExistsError, NameConflictError):
            outcomes.append("refused")

    threads = [
        threading.Thread(target=attempt, args=(f"---\nn: {n}\n---\n",)) for n in (1, 2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == ["created", "refused"]


# --- 6.4 If-Match --------------------------------------------------------------------


def test_overwrite_stale_if_match_raises_conflict_with_current_sha(
    stack: WriterStack,
) -> None:
    original = stack.read(SYSTEM_NOTE)
    before = len(stack.records())
    with stack.writer.batch(HE, NOTES_SAVE, "save") as batch:
        with pytest.raises(WriteConflictError) as caught:
            batch.overwrite(SYSTEM_NOTE, "changed\n", if_match="0" * 64)
    error = caught.value
    assert (error.path, error.expected_sha256, error.actual_sha256) == (
        SYSTEM_NOTE,
        "0" * 64,
        sha(original),
    )
    assert error.actual_mtime is not None
    assert stack.read(SYSTEM_NOTE) == original
    assert len(stack.records()) == before  # a conflict is not audited (02 5)


def test_human_overwrite_without_if_match_is_refused(stack: WriterStack) -> None:
    with stack.writer.batch(HE, NOTES_SAVE, "save") as batch:
        with pytest.raises(IfMatchRequiredError):
            batch.overwrite(SYSTEM_NOTE, "changed\n")


def test_overwrite_with_current_if_match_replaces_and_restarts_idle_timer(
    stack: WriterStack,
) -> None:
    current = sha(stack.read(SYSTEM_NOTE))
    with stack.writer.batch(HE, NOTES_SAVE, "save") as batch:
        result = batch.overwrite(
            SYSTEM_NOTE, "---\ntype: system\n---\nnew\n", if_match=current
        )
    assert result.changed and result.before_sha256 == current
    assert stack.git.human_edits_pending


def test_overwrite_with_same_bytes_is_a_silent_no_op(stack: WriterStack) -> None:
    data = stack.read(SYSTEM_NOTE)
    before = len(stack.records())
    with stack.writer.batch(HE, NOTES_SAVE, "save") as batch:
        result = batch.overwrite(SYSTEM_NOTE, data.decode(), if_match=sha(data))
    assert not result.changed
    assert result.after_sha256 == result.before_sha256 == sha(data)
    assert len(stack.records()) == before
    assert not stack.git.human_edits_pending


def test_overwrite_envelope_keep_restores_bom_and_crlf(stack: WriterStack) -> None:
    rel = "00_Inbox/windows.md"
    (stack.vault / rel).write_bytes(b"\xef\xbb\xbf---\r\na: 1\r\n---\r\nold\r\n")
    current = sha(stack.read(rel))
    with stack.writer.batch(HE, NOTES_SAVE, "save") as batch:
        batch.overwrite(rel, "---\na: 2\n---\nnew\n", if_match=current, envelope="keep")
    assert stack.read(rel) == b"\xef\xbb\xbf---\r\na: 2\r\n---\r\nnew\r\n"


# --- 6.3 step 8: atomic replace -------------------------------------------------------


def test_crash_between_temp_file_and_replace_leaves_old_file(
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = stack.read(SYSTEM_NOTE)
    before = len(stack.records())

    def crash(source: object, target: object) -> None:
        raise OSError("simulated crash before the swap")

    monkeypatch.setattr(vault_writer.os, "replace", crash)
    with stack.writer.batch(HE, NOTES_SAVE, "save") as batch:
        with pytest.raises(OSError, match="simulated crash"):
            batch.overwrite(SYSTEM_NOTE, "new body\n", if_match=sha(original))
    assert stack.read(SYSTEM_NOTE) == original
    assert list((stack.vault / SYSTEMS_FOLDER).glob(TEMP_GLOB)) == []
    assert len(stack.records()) == before


def test_overwrite_keeps_the_existing_file_mode(stack: WriterStack) -> None:
    os.chmod(stack.vault / SYSTEM_NOTE, 0o600)
    current = sha(stack.read(SYSTEM_NOTE))
    with stack.writer.batch(HE, NOTES_SAVE, "save") as batch:
        batch.overwrite(SYSTEM_NOTE, "---\ntype: system\n---\n", if_match=current)
    assert stat.S_IMODE(os.stat(stack.vault / SYSTEM_NOTE).st_mode) == 0o600


def test_store_atomically_without_hard_links_creates_exclusively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_links(*args: object, **kwargs: object) -> None:
        raise OSError(vault_writer.errno.EPERM, "no hard links here")

    monkeypatch.setattr(vault_writer.os, "link", no_links)
    target = tmp_path / "note.md"
    vault_writer.store_atomically(target, b"one\n", None, exclusive=True)
    assert target.read_bytes() == b"one\n"
    with pytest.raises(FileExistsError):
        vault_writer.store_atomically(target, b"two\n", None, exclusive=True)
    assert target.read_bytes() == b"one\n"
    assert list(tmp_path.glob(TEMP_GLOB)) == []


# --- patch_frontmatter ----------------------------------------------------------------


def test_agent_patch_of_declared_keys_changes_only_their_lines(
    stack: WriterStack,
) -> None:
    original = stack.read(RUN_NOTE).decode()
    with stack.writer.batch(AG, PLUGIN_DETAIL, "analyze") as batch:
        result = batch.patch_frontmatter(
            RUN_NOTE, {"quality": "check", "obs_std": 41.5}
        )
    patched = stack.read(RUN_NOTE).decode()
    changed = [
        (old, new)
        for old, new in zip(original.splitlines(), patched.splitlines(), strict=True)
        if old != new
    ]
    assert changed == [
        ("obs_std: 1647.8084640790103", "obs_std: 41.5"),
        ('quality: "ok"', 'quality: "check"'),
    ]
    allowed = [r for r in stack.records() if r.result == "allowed"][-1]
    assert allowed.op == "patch_frontmatter"
    assert allowed.keys == ("quality", "obs_std")
    assert result.changed


def test_agent_patch_of_undeclared_key_is_denied_and_writes_nothing(
    stack: WriterStack,
) -> None:
    original = stack.read(RUN_NOTE)
    with stack.writer.batch(AG, PLUGIN_DETAIL, "analyze") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.patch_frontmatter(RUN_NOTE, {"input": "[[INP-261110-02]]"})
    assert caught.value.code == "patch_key_not_allowed"
    assert caught.value.details["keys"] == ["input"]
    assert stack.read(RUN_NOTE) == original
    assert stack.records()[-1].keys == ("input",)


# --- trash (D-30) --------------------------------------------------------------------


def test_trash_moves_to_trash_and_drops_index_row(stack: WriterStack) -> None:
    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    current = sha(stack.read(INBOX_NOTE))
    with stack.writer.batch(HE, "api:notes.trash", "trash") as batch:
        result = batch.trash(INBOX_NOTE, if_match=current)
    assert not (stack.vault / INBOX_NOTE).exists()
    assert (stack.vault / ".trash" / "idea.md").read_text() == INBOX_TEXT
    assert stack.index.find_by_name("idea") == []
    assert (result.before_sha256, result.after_sha256) == (current, None)
    record = stack.records()[-1]
    assert (record.op, record.after_sha256) == ("trash", None)


def test_trash_name_collision_gets_timestamp_suffix(stack: WriterStack) -> None:
    (stack.vault / ".trash").mkdir()
    (stack.vault / ".trash" / "idea.md").write_text("older\n")
    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    with stack.writer.batch(HE, "api:notes.trash", "trash") as batch:
        batch.trash(INBOX_NOTE, if_match=sha(stack.read(INBOX_NOTE)))
    assert (
        stack.vault / ".trash" / "idea 20261006-090000.md"
    ).read_text() == INBOX_TEXT


def test_trash_result_names_the_trash_destination(stack: WriterStack) -> None:
    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    with stack.writer.batch(HE, "api:notes.trash", "trash") as batch:
        result = batch.trash(INBOX_NOTE, if_match=sha(stack.read(INBOX_NOTE)))
    assert result.trashed_to == ".trash/idea.md"


def test_trash_collision_result_names_the_timestamped_destination(
    stack: WriterStack,
) -> None:
    (stack.vault / ".trash").mkdir()
    (stack.vault / ".trash" / "idea.md").write_text("older\n")
    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    with stack.writer.batch(HE, "api:notes.trash", "trash") as batch:
        result = batch.trash(INBOX_NOTE, if_match=sha(stack.read(INBOX_NOTE)))
    assert result.trashed_to == ".trash/idea 20261006-090000.md"


def test_trash_of_nfd_named_note_reports_nfc_destination(
    stack: WriterStack,
) -> None:
    nfc_name = "00_Inbox/발표.md"
    nfd_rel = unicodedata.normalize("NFD", nfc_name)
    stack.write_raw(nfd_rel, INBOX_TEXT)
    data = (stack.vault / nfd_rel).read_bytes()
    with stack.writer.batch(HE, "api:notes.trash", "trash") as batch:
        result = batch.trash(nfc_name, if_match=sha(data))
    assert result.trashed_to == ".trash/발표.md"


def test_write_result_of_a_non_trash_write_has_no_trash_destination(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(HE, "api:notes.create", "create note") as batch:
        result = batch.create(INBOX_NOTE, INBOX_TEXT)
    assert result.trashed_to is None


# --- machine-owned files (02 chapter 4) --------------------------------------------


def test_write_generated_creates_with_stamp_then_regenerates(
    stack: WriterStack,
) -> None:
    created = agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    assert created.op is WriteOp.CREATE and created.changed
    note = parse_note(stack.read(KNOWLEDGE).decode())
    assert note.get("generated_by").value == WORKER  # type: ignore[union-attr]
    assert note.get("body_sha256").value == body_sha256(note.body)  # type: ignore[union-attr]
    again = agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    assert again.op is WriteOp.OVERWRITE and not again.changed
    regenerated = agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT_V2)
    assert regenerated.changed
    assert "Slide 02" in stack.read(KNOWLEDGE).decode()


def test_write_generated_human_edited_body_goes_to_pending_once(
    stack: WriterStack,
) -> None:
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    edited = stack.read(KNOWLEDGE).decode() + "\nMy own note.\n"
    stack.write_raw(KNOWLEDGE, edited)
    for _ in range(2):
        with pytest.raises(GuardrailViolationError) as caught:
            agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT_V2)
        assert caught.value.code == "generated_file_edited"
        assert caught.value.details["reason"] == "body_edited"
    assert stack.read(KNOWLEDGE).decode() == edited
    pending_id = caught.value.details["pending_id"]
    item = stack.vault_state.pending.get(pending_id)
    assert item.entry.path == KNOWLEDGE and item.entry.reason == "body_edited"
    assert "Slide 02" in item.text and "body_sha256" in item.text
    blocked = [r for r in stack.records() if r.result == "blocked"]
    assert len(blocked) == 1 and blocked[0].details == {
        "reason": "body_edited",
        "pending_id": pending_id,
    }
    assert stack.notifier.kinds().count("generated_blocked") == 1


def test_write_generated_without_stamp_is_blocked_as_stamp_missing(
    stack: WriterStack,
) -> None:
    stack.write_raw(KNOWLEDGE, KNOWLEDGE_TEXT)
    with pytest.raises(GuardrailViolationError) as caught:
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT_V2)
    assert caught.value.details["reason"] == "stamp_missing"
    assert stack.read(KNOWLEDGE).decode() == KNOWLEDGE_TEXT


def test_adopt_pending_writes_pending_content_and_removes_entry(
    stack: WriterStack,
) -> None:
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    stack.write_raw(KNOWLEDGE, stack.read(KNOWLEDGE).decode() + "\nmine\n")
    with pytest.raises(GuardrailViolationError) as caught:
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT_V2)
    pending_id = caught.value.details["pending_id"]
    text = stack.vault_state.pending.get(pending_id).text
    with stack.writer.batch(HE, "api:pending.adopt", "adopt") as batch:
        batch.adopt_pending(pending_id, if_match=sha(stack.read(KNOWLEDGE)))
    assert stack.read(KNOWLEDGE).decode() == text
    assert stack.vault_state.pending.list() == []
    assert agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT).changed


def test_regeneration_carries_human_owned_tags(stack: WriterStack) -> None:
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    current = sha(stack.read(KNOWLEDGE))
    with stack.writer.batch(HE, "api:notes.properties", "tag") as batch:
        batch.patch_frontmatter(KNOWLEDGE, {"tags": ["keep"]}, if_match=current)
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT_V2)
    note = parse_note(stack.read(KNOWLEDGE).decode())
    assert note.get("tags").value == ["keep"]  # type: ignore[union-attr]
    assert "Slide 02" in note.body


def test_agent_candidate_with_decision_approved_is_forged(stack: WriterStack) -> None:
    rel = "00_Inbox/PPT_연결검토/LabMeeting.s01.md"
    text = "---\ntype: ppt_link_candidate\ndecision: approved\n---\nEvidence.\n"
    with stack.writer.batch(AG, "llm:track_b", "suggest") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.create(rel, text)
    assert caught.value.code == "candidate_decision_forged"
    assert not (stack.vault / rel).exists()


# --- attachments and canvases ---------------------------------------------------------


def test_write_attachment_replaces_plot_and_creates_slide_exclusively(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(AG, PLUGIN_DETAIL, "plot") as batch:
        batch.write_attachment(PLOT, PNG_BYTES)
        assert batch.write_attachment(PLOT, PNG_BYTES + b"v2").changed
        assert not batch.write_attachment(PLOT, PNG_BYTES + b"v2").changed
        batch.write_attachment(SLIDE, PNG_BYTES)
        assert not batch.write_attachment(SLIDE, PNG_BYTES).changed
        with pytest.raises(NoteExistsError):
            batch.write_attachment(SLIDE, PNG_BYTES + b"other")
    assert stack.read(PLOT) == PNG_BYTES + b"v2"
    assert stack.read(SLIDE) == PNG_BYTES


def _clone_with_attachments(stack: WriterStack, folder: str) -> None:
    """A user clone of the active pack whose ``attachments`` role is ``folder``."""
    stack.registry.clone(ACTIVE_PROFILE, CLONE_ID)
    profile_yaml = stack.state.parent / "user_profiles" / CLONE_ID / "profile.yaml"
    text = profile_yaml.read_text(encoding="utf-8")
    assert f"attachments: {ATTACHMENTS}\n" in text
    profile_yaml.write_text(
        text.replace(f"attachments: {ATTACHMENTS}\n", f"attachments: {folder}\n"),
        encoding="utf-8",
    )
    stack.registry.reload()
    assert folder in stack.registry.role_paths("attachments")
    stack.writer.set_policy(EffectivePolicy.load(DEFAULT_RULES_PATH, stack.registry))


def test_refresh_attachment_dirs_follows_new_profile_role_paths(
    stack: WriterStack,
) -> None:
    _clone_with_attachments(stack, NEW_ATTACHMENTS)
    slide = f"{NEW_ATTACHMENTS}/PPT_Imports/LabMeeting/abc123/slide-01.png"
    with stack.writer.batch(AG, "worker:ppt_watcher", "slides") as batch:
        with pytest.raises(VaultPathError):
            batch.write_attachment(slide, PNG_BYTES)

    stack.writer.refresh_attachment_dirs()

    assert NEW_ATTACHMENTS in stack.writer.paths.attachment_dirs
    with stack.writer.batch(AG, "worker:ppt_watcher", "slides") as batch:
        assert batch.write_attachment(slide, PNG_BYTES).changed
        with pytest.raises(NoteExistsError):
            batch.write_attachment(slide, PNG_BYTES + b"other")
    assert stack.read(slide) == PNG_BYTES


def test_refresh_attachment_dirs_keeps_root_and_extension_rules(
    stack: WriterStack,
) -> None:
    before = stack.writer.paths
    _clone_with_attachments(stack, NEW_ATTACHMENTS)

    stack.writer.refresh_attachment_dirs()

    after = stack.writer.paths
    assert after.root == before.root
    assert after.writable_anywhere == before.writable_anywhere
    assert after.writable_in_attachments == before.writable_in_attachments
    assert set(after.attachment_dirs) == {ATTACHMENTS, NEW_ATTACHMENTS}


# --- notifier ------------------------------------------------------------------------


def _suspend_agent_writes(stack: WriterStack) -> None:
    (stack.vault / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
    with pytest.raises(GuardrailViolationError):
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)


def test_set_notifier_sends_later_notifications_to_the_new_notifier(
    stack: WriterStack,
) -> None:
    replacement = RecordingNotifier()

    stack.writer.set_notifier(replacement)
    _suspend_agent_writes(stack)

    assert replacement.kinds() == ["writes_suspended"]
    assert stack.notifier.kinds() == []


def test_set_notifier_none_silences_notifications(stack: WriterStack) -> None:
    stack.writer.set_notifier(None)

    _suspend_agent_writes(stack)

    assert stack.notifier.kinds() == []


def test_write_canvas_creates_then_overwrites_with_if_match(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(HE, "api:canvas.create", "canvas") as batch:
        batch.write_canvas(CANVAS, CANVAS_TEXT)
        with pytest.raises(NoteExistsError):
            batch.write_canvas(CANVAS, CANVAS_TEXT)
        updated = '{"nodes": [], "edges": [], "x": 1}\n'
        batch.write_canvas(CANVAS, updated, if_match=sha(CANVAS_TEXT.encode()))
    assert stack.read(CANVAS).decode() == updated


def test_write_canvas_rejects_text_that_is_not_a_json_object(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(HE, "api:canvas.create", "canvas") as batch:
        with pytest.raises(CanvasInvalidError):
            batch.write_canvas(CANVAS, "[1, 2]")
    assert not (stack.vault / CANVAS).exists()


# --- batches (02 6.2, 7.3) ------------------------------------------------------------


def test_agent_batch_end_commits_only_its_paths_with_trailers(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(AG, WORKER, "sync knowledge") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
        batch_id = batch.id
    assert stack.log("-1") == [f"[agent] sync knowledge (batch {batch_id})"]
    files = run_git(stack.vault, "show", "--name-only", "--format=", "HEAD").split()
    assert files == [KNOWLEDGE]
    body = run_git(stack.vault, "log", "-1", "--format=%b")
    assert f"Lsb-Batch: {batch_id}" in body and "Lsb-Origin: agent" in body
    record = stack.records()[-1]
    assert record.result == "batch_committed" and record.commit is not None


def test_first_agent_write_snapshots_a_dirty_worktree(stack: WriterStack) -> None:
    stack.write_raw(INBOX_NOTE, INBOX_TEXT)  # an Obsidian edit, not yet committed
    with stack.writer.batch(AG, WORKER, "sync knowledge") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
    assert stack.log("-2") == [
        f"[agent] sync knowledge (batch {batch.id})",
        "[agent-snapshot] sync knowledge",
    ]
    snapshot_files = run_git(stack.vault, "show", "--name-only", "--format=", "HEAD~1")
    assert snapshot_files.split() == [INBOX_NOTE]


def test_batch_commit_leaves_out_git_excluded_attachments(stack: WriterStack) -> None:
    with stack.writer.batch(AG, WORKER, "sync knowledge") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
        batch.write_attachment(PLOT, PNG_BYTES)
    files = run_git(stack.vault, "show", "--name-only", "--format=", "HEAD").split()
    assert files == [KNOWLEDGE]


def test_batch_with_only_excluded_paths_makes_no_commit(stack: WriterStack) -> None:
    head = run_git(stack.vault, "rev-parse", "HEAD")
    with stack.writer.batch(AG, PLUGIN_DETAIL, "plot") as batch:
        batch.write_attachment(PLOT, PNG_BYTES)
    assert run_git(stack.vault, "rev-parse", "HEAD") == head
    record = stack.records()[-1]
    assert (record.result, record.commit) == ("batch_committed", None)


def test_path_saved_by_human_after_batch_write_is_left_out_of_commit(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(AG, WORKER, "sync knowledge") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
        batch.write_generated(KNOWLEDGE.replace("261118", "261119"), KNOWLEDGE_TEXT)
        stack.write_raw(KNOWLEDGE, "human saved in between\n")
    files = run_git(stack.vault, "show", "--name-only", "--format=", "HEAD").split()
    assert files == [KNOWLEDGE.replace("261118", "261119")]
    assert "Lsb-Excluded: 1" in run_git(stack.vault, "log", "-1", "--format=%b")
    assert stack.records()[-1].details["excluded"] == 1  # type: ignore[index]


def test_batch_ending_in_exception_commits_written_paths_and_reraises(
    stack: WriterStack,
) -> None:
    with pytest.raises(RuntimeError, match="worker failed"):
        with stack.writer.batch(AG, WORKER, "sync knowledge") as batch:
            batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
            raise RuntimeError("worker failed")
    assert stack.log("-1") == [f"[agent] sync knowledge (batch {batch.id})"]
    with pytest.raises(BatchClosedError):
        batch.create(INBOX_NOTE, INBOX_TEXT)


def test_snapshot_failure_writes_nothing_and_is_reported(
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(action: str) -> None:
        raise SnapshotFailedError("git_failed")

    monkeypatch.setattr(stack.git, "snapshot", fail)
    with pytest.raises(SnapshotFailedError):
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    assert not (stack.vault / KNOWLEDGE).exists()
    record = stack.records()[-1]
    assert (record.result, record.details) == (
        "snapshot_failed",
        {"reason": "git_failed"},
    )
    assert "snapshot_failed" in stack.notifier.kinds()


def test_git_operation_in_progress_suspends_agent_but_not_human_writes(
    stack: WriterStack,
) -> None:
    (stack.vault / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
    with pytest.raises(GuardrailViolationError) as caught:
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    assert caught.value.code == "writes_suspended"
    assert caught.value.details == {"reason": "git_operation_in_progress"}
    assert "writes_suspended" in stack.notifier.kinds()
    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    assert (stack.vault / INBOX_NOTE).exists()


def test_read_only_vault_suspends_human_writes_too(
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stack.vault_state, "_condition", "read_only")
    with pytest.raises(GuardrailViolationError) as caught:
        human_create(stack, INBOX_NOTE, INBOX_TEXT)
    assert caught.value.details == {"reason": "vault_read_only"}


def test_degraded_audit_log_suspends_agent_writes(
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AuditLog, "status", property(lambda self: "degraded"))
    monkeypatch.setattr(stack.audit, "retry", lambda: False)
    with pytest.raises(GuardrailViolationError) as caught:
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    assert caught.value.details == {"reason": "audit_degraded"}


# --- notifications closed when their cause is gone (02 7.5) --------------------------


def _merge_head(stack: WriterStack) -> Path:
    return stack.vault / ".git" / "MERGE_HEAD"


def test_agent_batch_after_git_recovers_resolves_writes_suspended(
    stack: WriterStack,
) -> None:
    _suspend_agent_writes(stack)
    assert stack.notifier.resolved_kinds() == []

    _merge_head(stack).unlink()
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)

    assert ("writes_suspended", None) in stack.notifier.resolved


def test_suspended_or_human_batch_leaves_writes_suspended_open(
    stack: WriterStack,
) -> None:
    _suspend_agent_writes(stack)

    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    with pytest.raises(GuardrailViolationError):
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)

    assert "writes_suspended" not in stack.notifier.resolved_kinds()


def test_resolve_suspension_if_recovered_resolves_only_once_writes_work(
    stack: WriterStack,
) -> None:
    _suspend_agent_writes(stack)

    assert stack.writer.resolve_suspension_if_recovered() is False
    assert stack.notifier.resolved == []

    _merge_head(stack).unlink()

    assert stack.writer.resolve_suspension_if_recovered() is True
    assert stack.notifier.resolved == [("writes_suspended", None)]


def test_snapshot_after_a_failed_one_resolves_snapshot_failed(
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = stack.git.snapshot

    def fail(action: str) -> None:
        raise SnapshotFailedError("git_failed")

    monkeypatch.setattr(stack.git, "snapshot", fail)
    with pytest.raises(SnapshotFailedError):
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    assert "snapshot_failed" not in stack.notifier.resolved_kinds()

    monkeypatch.setattr(stack.git, "snapshot", original)
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)

    assert ("snapshot_failed", None) in stack.notifier.resolved


def test_batch_commit_after_a_failed_one_resolves_batch_commit_failed(
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = stack.git.commit_batch

    def fail(**values: object) -> None:
        raise BatchCommitFailedError("git_failed")

    monkeypatch.setattr(stack.git, "commit_batch", fail)
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    assert "batch_commit_failed" in stack.notifier.kinds()
    assert "batch_commit_failed" not in stack.notifier.resolved_kinds()

    monkeypatch.setattr(stack.git, "commit_batch", original)
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT_V2)

    assert ("batch_commit_failed", None) in stack.notifier.resolved


def test_batch_without_a_commit_leaves_batch_commit_failed_open(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(AG, PLUGIN_DETAIL, "plot") as batch:
        batch.write_attachment(PLOT, PNG_BYTES)

    assert "batch_commit_failed" not in stack.notifier.resolved_kinds()


def test_rollback_resolves_snapshot_and_batch_commit_failed(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(AG, WORKER, "sync knowledge") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
    stack.notifier.resolved.clear()

    stack.writer.rollback(batch.id)

    assert {"snapshot_failed", "batch_commit_failed"} <= set(
        stack.notifier.resolved_kinds()
    )


def test_commit_human_edits_takes_the_batch_mutex_and_commits(
    stack: WriterStack,
) -> None:
    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    info = stack.writer.commit_human_edits()
    assert info is not None and info.kind == "human"
    assert stack.log("-1") == ["[human] edits (1 files)"]


SHORT_WAIT_S: Final = 0.2
JOIN_TIMEOUT_S: Final = 5.0


def test_commit_human_edits_with_wait_limit_gives_up_while_batch_mutex_is_held(
    stack: WriterStack, caplog: pytest.LogCaptureFixture
) -> None:
    """A job abandoned at shutdown may hold the mutex (03 1.3, 02 7.3)."""
    stack.write_raw(INBOX_NOTE, INBOX_TEXT)
    holding, release = threading.Event(), threading.Event()

    def abandoned_job() -> None:
        with stack.writer.batch(AG, WORKER, "abandoned job"):
            holding.set()
            release.wait(JOIN_TIMEOUT_S)

    job = threading.Thread(target=abandoned_job, daemon=True)
    job.start()
    assert holding.wait(JOIN_TIMEOUT_S)
    try:
        started = time.monotonic()
        with caplog.at_level(logging.WARNING, logger="backend.core.vault_writer"):
            info = stack.writer.commit_human_edits(wait_s=SHORT_WAIT_S)
        waited = time.monotonic() - started
    finally:
        release.set()
        job.join(JOIN_TIMEOUT_S)

    assert info is None
    assert SHORT_WAIT_S <= waited < JOIN_TIMEOUT_S
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    status = run_git(stack.vault, "status", "--porcelain", "--untracked-files=all")
    assert INBOX_NOTE in status
    assert not stack.log("-1")[0].startswith("[human]")
    released = stack.writer.commit_human_edits(wait_s=SHORT_WAIT_S)
    assert released is not None and released.kind == "human"


# --- sequences (02 10.3) --------------------------------------------------------------


RUNS_FOLDER: Final = "25_Sim_Runs"
RUN_SCOPE: Final = SequenceScope(r"SIM-261112-(?P<seq>[0-9]+)")
"""The seed has SIM-261112-01 and -02, so the next number is 3."""


def render_run(seq: int) -> tuple[str, str]:
    name = f"SIM-261112-{seq:02d}"
    return (
        f"{RUNS_FOLDER}/{name}.md",
        f'---\ntype: sim_run\ninput: "[[INP-261110-01]]"\ndate: "2026-11-12"\n'
        f'kind: "md"\nstatus: "raw"\n---\n# {name}\n',
    )


def test_peek_sequence_counts_index_and_trash(stack: WriterStack) -> None:
    assert stack.writer.peek_sequence(RUN_SCOPE) == 3
    (stack.vault / ".trash").mkdir()
    (stack.vault / ".trash" / "SIM-261112-07.md").write_text("old\n")
    assert stack.writer.peek_sequence(RUN_SCOPE) == 8
    assert stack.writer.peek_sequence(SequenceScope(r"X-(?P<seq>\d+)", start=5)) == 5


def test_create_with_sequence_takes_the_peeked_number(stack: WriterStack) -> None:
    expected = stack.writer.peek_sequence(RUN_SCOPE)
    with stack.writer.batch(HE, "api:templates.render", "capture") as batch:
        result = batch.create_with_sequence(RUN_SCOPE, render_run)
        second = batch.create_with_sequence(RUN_SCOPE, render_run)
    assert result.path == f"{RUNS_FOLDER}/SIM-261112-{expected:02d}.md"
    assert second.path == f"{RUNS_FOLDER}/SIM-261112-{expected + 1:02d}.md"


def test_create_with_sequence_skips_a_name_taken_outside_the_index(
    stack: WriterStack,
) -> None:
    stack.write_raw(f"{RUNS_FOLDER}/SIM-261112-03.md", "not indexed yet\n")
    with stack.writer.batch(HE, "api:templates.render", "capture") as batch:
        result = batch.create_with_sequence(RUN_SCOPE, render_run)
    assert result.path == f"{RUNS_FOLDER}/SIM-261112-04.md"


def test_create_with_sequence_render_outside_scope_is_a_value_error(
    stack: WriterStack,
) -> None:
    with stack.writer.batch(HE, "api:templates.render", "capture") as batch:
        with pytest.raises(ValueError, match="does not match"):
            batch.create_with_sequence(
                RUN_SCOPE, lambda seq: (f"{RUNS_FOLDER}/other.md", "x\n")
            )


def test_create_with_sequence_gives_up_after_five_taken_numbers(
    stack: WriterStack,
) -> None:
    for seq in range(3, 8):  # on disk but not yet indexed
        stack.write_raw(f"{RUNS_FOLDER}/SIM-261112-{seq:02d}.md", "taken\n")
    with stack.writer.batch(HE, "api:templates.render", "capture") as batch:
        with pytest.raises(SequenceExhaustedError):
            batch.create_with_sequence(RUN_SCOPE, render_run)


def test_sequence_scope_without_seq_group_is_rejected() -> None:
    with pytest.raises(ValueError):
        SequenceScope(r"S-\d+").compiled()


# --- vault-wide checks over the seeded notes ----------------------------------------


def test_every_seeded_note_survives_a_same_bytes_overwrite(stack: WriterStack) -> None:
    notes = sorted(p for p in stack.vault.rglob("*.md") if ".git" not in p.parts)
    assert notes
    with stack.writer.batch(HE, NOTES_SAVE, "resave") as batch:
        for path in notes:
            rel = path.relative_to(stack.vault).as_posix()
            if rel.startswith("99_Templates/"):
                continue
            data = path.read_bytes()
            result = batch.overwrite(
                rel, data.decode(), if_match=sha(data), envelope="keep"
            )
            assert not result.changed, rel


def test_build_stack_seeds_vault_with_bootstrap_commit(tmp_path: Path) -> None:
    """The stack seeds through ``VaultState`` (02 8.3), not a test-side copy."""
    built = build_stack(tmp_path)
    try:
        assert (built.vault / ".labsb" / "vault.yaml").exists()
        assert built.log() == ["[agent-snapshot] bootstrap"]
    finally:
        built.close()


def test_audit_records_never_hold_note_content(stack: WriterStack) -> None:
    human_create(stack, INBOX_NOTE, INBOX_TEXT)
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    raw = (stack.vault / ".labsb" / "audit_log.jsonl").read_text()
    assert "First draft" not in raw and "Lab meeting" not in raw
    assert all(json.loads(line) for line in raw.splitlines())


# --- review fixes (Step 2 review) ---------------------------------------------------

BARRIER_TIMEOUT_S: Final = 2.0


def _case_insensitive(folder: Path) -> bool:
    probe = folder / "Case-Probe"
    probe.mkdir()
    try:
        return (folder / "case-probe").exists()
    finally:
        probe.rmdir()


def _run_both(*targets: Callable[[], None]) -> list[BaseException | None]:
    """Run ``targets`` in parallel threads and return what each raised."""
    outcomes: list[BaseException | None] = [None] * len(targets)

    def run(index: int) -> None:
        try:
            targets[index]()
        except BaseException as error:  # reported to the test, not swallowed
            outcomes[index] = error

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(targets))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return outcomes


def _wait_at(barrier: threading.Barrier) -> None:
    """Meet the other thread if it gets here; go on alone when it cannot."""
    try:
        barrier.wait(BARRIER_TIMEOUT_S)
    except threading.BrokenBarrierError:
        pass


def test_concurrent_create_under_case_variant_new_folders_refuses_second_with_path_case_conflict(  # noqa: E501
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not _case_insensitive(stack.vault):
        pytest.skip("the temporary file system is case-sensitive")
    barrier = threading.Barrier(2)
    real_store = vault_writer.store_atomically

    def store_at_barrier(
        target: Path, data: bytes, mode: int | None, exclusive: bool
    ) -> None:
        _wait_at(barrier)
        real_store(target, data, mode, exclusive)

    monkeypatch.setattr(vault_writer, "store_atomically", store_at_barrier)
    first, second = "00_Inbox/NewDir/a.md", "00_Inbox/newdir/b.md"

    outcomes = _run_both(
        lambda: human_create(stack, first, INBOX_TEXT),
        lambda: human_create(stack, second, INBOX_TEXT.replace("Idea", "Other")),
    )

    errors = [error for error in outcomes if error is not None]
    assert len(errors) == 1
    assert isinstance(errors[0], VaultPathError)
    assert errors[0].code == "path_case_conflict"
    created = [
        rel
        for rel, error in zip((first, second), outcomes, strict=True)
        if error is None
    ]
    refused = second if created == [first] else first
    allowed = {r.path for r in stack.records() if r.result == "allowed"}
    assert created[0] in allowed and refused not in allowed
    assert stack.index.find_by_name(_name_of(refused)) == []
    assert len(list((stack.vault / "00_Inbox").glob("*/*.md"))) == 1


def _name_of(rel: str) -> str:
    return rel.rpartition("/")[2].removesuffix(".md")


def test_concurrent_trash_of_same_basename_keeps_both_files_in_trash(
    stack: WriterStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = "90_Dashboards/board.canvas", "00_Inbox/board.canvas"
    first_text = '{"nodes": [], "edges": [], "from": "dashboards"}\n'
    second_text = '{"nodes": [], "edges": [], "from": "inbox"}\n'
    with stack.writer.batch(HE, "api:canvas.create", "canvas") as batch:
        batch.write_canvas(first, first_text)
        batch.write_canvas(second, second_text)
    barrier = threading.Barrier(2)
    real_rename = os.rename

    def rename_at_barrier(source: object, destination: object) -> None:
        if "/.trash/" in str(destination):
            _wait_at(barrier)
        real_rename(source, destination)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "rename", rename_at_barrier)
    results: dict[str, vault_writer.WriteResult] = {}

    def trash(rel: str, text: str) -> None:
        with stack.writer.batch(HE, "api:notes.trash", "trash") as batch:
            results[rel] = batch.trash(rel, if_match=sha(text.encode()))

    outcomes = _run_both(
        lambda: trash(first, first_text), lambda: trash(second, second_text)
    )

    assert outcomes == [None, None]
    trashed = sorted((stack.vault / ".trash").iterdir())
    assert sorted(p.read_text(encoding="utf-8") for p in trashed) == sorted(
        [first_text, second_text]
    )
    assert results[first].trashed_to != results[second].trashed_to


def test_regeneration_after_human_removed_tags_keeps_them_removed(
    stack: WriterStack,
) -> None:
    generated = KNOWLEDGE_TEXT.replace("title:", "tags: [auto-guess]\ntitle:")
    agent_generate(stack, KNOWLEDGE, generated)
    current = sha(stack.read(KNOWLEDGE))
    with stack.writer.batch(HE, "api:notes.properties", "untag") as batch:
        batch.patch_frontmatter(KNOWLEDGE, {"tags": DELETE}, if_match=current)

    result = agent_generate(stack, KNOWLEDGE, generated.replace("Slide 01", "Slide 02"))

    assert result.changed
    note = parse_note(stack.read(KNOWLEDGE).decode())
    assert note.get("tags") is None
    assert "Slide 02" in note.body


@pytest.mark.parametrize(
    "alias_lines",
    ['aliases: "a\\nb"\n', "aliases: >\n  first line\n  second line\n"],
    ids=["quoted", "folded"],
)
def test_regeneration_with_multiline_human_alias_keeps_alias_or_goes_pending(
    stack: WriterStack, alias_lines: str
) -> None:
    agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)
    current = stack.read(KNOWLEDGE)
    edited = current.decode().replace("---\n# Lab", f"{alias_lines}---\n# Lab", 1)
    with stack.writer.batch(HE, NOTES_SAVE, "alias") as batch:
        batch.overwrite(KNOWLEDGE, edited, if_match=sha(current))
    alias = parse_note(edited).get("aliases")
    assert alias is not None

    result = agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT_V2)

    assert result.changed
    text = stack.read(KNOWLEDGE).decode()
    note = parse_note(text)
    assert note.get("aliases") == alias
    assert alias_lines in text
    assert "Slide 02" in note.body
    assert note.get("body_sha256").value == body_sha256(note.body)  # type: ignore[union-attr]
    assert stack.vault_state.pending.list() == []


def test_local_filter_driver_suspends_agent_writes_without_running_it(
    stack: WriterStack, tmp_path: Path
) -> None:
    marker = tmp_path / "filter-ran"
    run_git(stack.vault, "config", "--local", "filter.x.clean", f"touch '{marker}'")
    (stack.vault / ".git" / "info" / "attributes").write_text("* filter=x\n")
    stack.write_raw(INBOX_NOTE, INBOX_TEXT)

    with pytest.raises(GuardrailViolationError) as caught:
        agent_generate(stack, KNOWLEDGE, KNOWLEDGE_TEXT)

    assert caught.value.code == "writes_suspended"
    assert caught.value.details == {"reason": "git_unsafe_config"}
    human_create(stack, "00_Inbox/second.md", INBOX_TEXT.replace("Idea", "Second"))
    assert (stack.vault / "00_Inbox/second.md").exists()
    with pytest.raises(GitStateError) as deferred:
        stack.writer.commit_human_edits()
    assert deferred.value.code == "unsafe_config"
    assert not marker.exists()
