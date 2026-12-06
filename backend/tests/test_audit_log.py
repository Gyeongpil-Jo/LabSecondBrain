"""Tests for the append-only audit log (docs 02 chapter 5, D-05, D-11)."""

from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path
from typing import Final

import pytest

from backend.core.audit_log import (
    AUDIT_FILE,
    AuditEntry,
    AuditLog,
    AuditRecord,
    entry_for_path_error,
    entry_for_violation,
)
from backend.core.guardrails import (
    GuardrailViolationError,
    PathClass,
    WriteOp,
    WriteOrigin,
)
from backend.core.paths import VaultPathError
from backend.tests.conftest import FrozenClock

RECORD_KEYS: Final = [
    "seq",
    "ts",
    "result",
    "origin",
    "origin_detail",
    "batch_id",
    "action",
    "op",
    "path",
    "path_class",
    "rule",
    "code",
    "keys",
    "before_sha256",
    "after_sha256",
    "commit",
    "details",
]
SHA_A: Final = "a" * 64
SHA_B: Final = "b" * 64
BATCH: Final = "20261006T090000-abc123"


@pytest.fixture
def labsb(vault_dir: Path) -> Path:
    path = vault_dir / ".labsb"
    path.mkdir()
    return path


def allowed(path: str = "10_Samples/S-1.md", **fields: str) -> AuditEntry:
    return AuditEntry(
        result="allowed",
        origin="agent",
        origin_detail="worker:measurement_analyzer",
        batch_id=BATCH,
        action="analyze measurements",
        op="patch_frontmatter",
        path=path,
        path_class="entity_note",
        rule=fields.get("rule", "patch.declared_keys"),
        keys=("quality", "status"),
        before_sha256=SHA_A,
        after_sha256=SHA_B,
    )


def lines_of(path: Path) -> list[dict[str, object]]:
    raw = path.read_bytes()
    assert raw.endswith(b"\n")
    return [json.loads(line) for line in raw.decode("utf-8").splitlines()]


# --- record shape (02 5) -----------------------------------------------------------


def test_append_writes_one_json_line_with_every_field(labsb: Path) -> None:
    log = AuditLog(labsb)
    record = log.append(allowed())
    [line] = lines_of(labsb / AUDIT_FILE)
    assert list(line) == RECORD_KEYS
    assert line["seq"] == 1 == record.seq
    assert line["ts"] == "2026-10-06T09:00:00.000+09:00"
    assert line["keys"] == ["quality", "status"]
    assert line["commit"] is None
    assert line["details"] is None
    assert line["result"] == "allowed"
    assert record.to_json() == line


def test_append_keeps_korean_path_as_utf8(labsb: Path) -> None:
    log = AuditLog(labsb)
    log.append(allowed(path="00_Inbox/PPT_연결검토/후보.md"))
    raw = (labsb / AUDIT_FILE).read_bytes()
    assert "PPT_연결검토/후보.md".encode() in raw
    assert b"\r" not in raw


def test_append_accepts_enum_values(labsb: Path) -> None:
    log = AuditLog(labsb)
    record = log.append(
        AuditEntry(
            result="allowed",
            origin=WriteOrigin.HUMAN_EDIT,
            origin_detail="api:notes.save",
            op=WriteOp.OVERWRITE,
            path="x.md",
            path_class=PathClass.OTHER_NOTE,
        )
    )
    assert record.to_json()["origin"] == "human_edit"
    assert lines_of(labsb / AUDIT_FILE)[0]["op"] == "overwrite"
    assert lines_of(labsb / AUDIT_FILE)[0]["path_class"] == "other_note"


def test_timestamp_has_milliseconds_and_offset(
    labsb: Path, frozen_clock: FrozenClock
) -> None:
    frozen_clock.advance(timedelta(milliseconds=1234))
    record = AuditLog(labsb).append(allowed())
    assert record.ts == "2026-10-06T09:00:01.234+09:00"


def test_unknown_result_is_rejected() -> None:
    with pytest.raises(ValueError):
        AuditEntry(result="maybe")  # type: ignore[arg-type]


def test_batch_committed_without_commit_records_null(labsb: Path) -> None:
    log = AuditLog(labsb)
    log.append(
        AuditEntry(
            result="batch_committed",
            origin="agent",
            origin_detail="plugin:raman_spectrum",
            batch_id=BATCH,
            action="analyze",
            commit=None,
            details={"paths": 0, "excluded": 0},
        )
    )
    [line] = lines_of(labsb / AUDIT_FILE)
    assert line["result"] == "batch_committed"
    assert "commit" in line and line["commit"] is None
    assert line["details"] == {"paths": 0, "excluded": 0}


def test_batch_committed_with_commit_records_sha(labsb: Path) -> None:
    log = AuditLog(labsb)
    log.append(AuditEntry(result="batch_committed", batch_id=BATCH, commit="c0ffee"))
    assert lines_of(labsb / AUDIT_FILE)[0]["commit"] == "c0ffee"


@pytest.mark.parametrize(
    "result",
    [
        "allowed",
        "denied",
        "blocked",
        "batch_committed",
        "batch_commit_failed",
        "snapshot_failed",
        "rollback",
        "stale_lock_removed",
    ],
)
def test_every_result_kind_is_recorded(labsb: Path, result: str) -> None:
    AuditLog(labsb).append(AuditEntry(result=result))  # type: ignore[arg-type]
    assert lines_of(labsb / AUDIT_FILE)[0]["result"] == result


def test_entry_for_violation_copies_error_fields(labsb: Path) -> None:
    error = GuardrailViolationError(
        "patch_key_not_allowed",
        path="20_Measurements/Raman/M-1.md",
        op=WriteOp.PATCH_FRONTMATTER,
        origin=WriteOrigin.AGENT,
        origin_detail="plugin:raman_spectrum",
        path_class=PathClass.ENTITY_NOTE,
        rule="patch.declared_keys",
        details={"keys": ["sample"]},
    )
    entry = entry_for_violation(error, batch_id=BATCH, action="analyze")
    record = AuditLog(labsb).append(entry)
    line = record.to_json()
    assert line["result"] == "denied"
    assert line["code"] == "patch_key_not_allowed"
    assert line["keys"] == ["sample"]
    assert line["details"] is None
    assert line["rule"] == "patch.declared_keys"
    assert line["path_class"] == "entity_note"
    assert line["op"] == "patch_frontmatter"


def test_entry_for_violation_keeps_pending_id_in_details() -> None:
    error = GuardrailViolationError(
        "generated_file_edited",
        path="30_Analysis/PPT_Knowledge/K.md",
        op=WriteOp.OVERWRITE,
        origin=WriteOrigin.AGENT,
        origin_detail="worker:knowledge_linker",
        path_class=PathClass.PPT_KNOWLEDGE,
        rule="overwrite.generated",
        details={"reason": "body_edited", "pending_id": "0123456789abcdef"},
    )
    entry = entry_for_violation(error, batch_id=BATCH, action="sync", result="blocked")
    assert entry.result == "blocked"
    assert entry.details == {"reason": "body_edited", "pending_id": "0123456789abcdef"}


def test_entry_for_path_error_records_denied_code() -> None:
    entry = entry_for_path_error(
        VaultPathError("path_traversal", "../x.md"),
        origin=WriteOrigin.HUMAN_EDIT,
        origin_detail="api:notes.save",
        op=WriteOp.CREATE,
        batch_id=BATCH,
        action="save note",
    )
    assert (entry.result, entry.code, entry.path) == (
        "denied",
        "path_traversal",
        "../x.md",
    )
    assert entry.origin == "human_edit"


# --- sequence numbers --------------------------------------------------------------


def test_seq_increases_from_one(labsb: Path) -> None:
    log = AuditLog(labsb)
    seqs = [log.append(allowed()).seq for _ in range(3)]
    assert seqs == [1, 2, 3]


def test_seq_continues_from_last_line_after_restart(labsb: Path) -> None:
    first = AuditLog(labsb)
    for _ in range(4):
        first.append(allowed())
    assert AuditLog(labsb).append(allowed()).seq == 5


def test_seq_continues_after_torn_last_line(labsb: Path) -> None:
    log = AuditLog(labsb)
    log.append(allowed())
    log.append(allowed())
    with (labsb / AUDIT_FILE).open("ab") as handle:
        handle.write(b'{"seq": 3, "ts": "2026')
    restarted = AuditLog(labsb)
    assert restarted.append(allowed()).seq == 3
    raw = (labsb / AUDIT_FILE).read_bytes().decode("utf-8").splitlines()
    assert json.loads(raw[-1])["seq"] == 3
    assert [r.seq for r in restarted.tail()] == [3, 2, 1]


def test_seq_continues_from_rotated_file_when_current_is_empty(
    labsb: Path, frozen_clock: FrozenClock
) -> None:
    log = AuditLog(labsb, max_bytes=1)
    log.append(allowed())
    log.append(allowed())
    (labsb / AUDIT_FILE).rename(labsb / "audit_log.20261006-090001.jsonl")
    assert AuditLog(labsb, max_bytes=1).append(allowed()).seq == 3


# --- fsync policy ---------------------------------------------------------------


@pytest.fixture
def fsync_calls(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    real_fsync = os.fsync

    def counting(fd: int) -> None:
        calls.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", counting)
    return calls


@pytest.mark.parametrize(
    "result",
    ["denied", "blocked", "batch_committed", "batch_commit_failed", "rollback"],
)
def test_refusal_and_batch_end_records_are_fsynced(
    labsb: Path, fsync_calls: list[int], result: str
) -> None:
    AuditLog(labsb).append(AuditEntry(result=result))  # type: ignore[arg-type]
    assert len(fsync_calls) == 1


def test_allowed_record_is_not_fsynced(labsb: Path, fsync_calls: list[int]) -> None:
    AuditLog(labsb).append(allowed())
    assert fsync_calls == []


def test_each_record_is_one_write_call(
    labsb: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = AuditLog(labsb)
    writes: list[bytes] = []
    real_write = os.write

    def recording(fd: int, data: bytes) -> int:
        writes.append(bytes(data))
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", recording)
    log.append(allowed())
    log.append(allowed())
    assert len(writes) == 2
    assert all(chunk.endswith(b"\n") and chunk.count(b"\n") == 1 for chunk in writes)


# --- rotation ----------------------------------------------------------------------


def test_rotation_renames_full_file_and_starts_new_one(
    labsb: Path, frozen_clock: FrozenClock
) -> None:
    one_line = len(AuditLog.encode(AuditLog(labsb).append(allowed())))
    (labsb / AUDIT_FILE).unlink()
    log = AuditLog(labsb, max_bytes=one_line * 2)
    log.append(allowed())
    log.append(allowed())
    log.append(allowed())
    rotated = labsb / "audit_log.20261006-090000.jsonl"
    assert [line["seq"] for line in lines_of(rotated)] == [1, 2]
    assert [line["seq"] for line in lines_of(labsb / AUDIT_FILE)] == [3]


def test_rotated_files_are_kept(labsb: Path, frozen_clock: FrozenClock) -> None:
    log = AuditLog(labsb, max_bytes=1)
    for _ in range(4):
        log.append(allowed())
        frozen_clock.advance(timedelta(seconds=1))
    names = sorted(p.name for p in labsb.iterdir())
    assert names == [
        "audit_log.20261006-090001.jsonl",
        "audit_log.20261006-090002.jsonl",
        "audit_log.20261006-090003.jsonl",
        AUDIT_FILE,
    ]


def test_rotation_within_one_second_keeps_every_file(labsb: Path) -> None:
    log = AuditLog(labsb, max_bytes=1)
    for _ in range(4):
        log.append(allowed())
    rotated = [p for p in labsb.iterdir() if p.name != AUDIT_FILE]
    assert len(rotated) == 3
    seqs = sorted(line["seq"] for p in labsb.iterdir() for line in lines_of(p))
    assert seqs == [1, 2, 3, 4]
    assert [r.seq for r in AuditLog(labsb, max_bytes=1).tail()] == [4, 3, 2, 1]


# --- failure handling (02 5: audit degraded) ----------------------------------------


def test_write_failure_degrades_without_raising(
    labsb: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = AuditLog(labsb)
    log.append(allowed())
    real_write = os.write

    def failing(fd: int, data: bytes) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "write", failing)
    record = log.append(allowed())
    assert record.seq == 2
    assert log.status == "degraded"
    assert log.retry() is False
    monkeypatch.setattr(os, "write", real_write)
    assert log.retry() is True
    assert log.status == "ok"
    assert [line["seq"] for line in lines_of(labsb / AUDIT_FILE)] == [1, 2]


def test_degraded_log_flushes_backlog_in_order_on_next_append(
    labsb: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = AuditLog(labsb)
    real_open = os.open

    def failing(path: str, flags: int, mode: int = 0o777) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "open", failing)
    log.append(allowed())
    log.append(allowed())
    assert log.status == "degraded"
    assert [r.seq for r in log.tail()] == [2, 1]
    monkeypatch.setattr(os, "open", real_open)
    log.append(allowed())
    assert log.status == "ok"
    assert [line["seq"] for line in lines_of(labsb / AUDIT_FILE)] == [1, 2, 3]


def test_record_with_lone_surrogate_is_escaped_and_later_records_are_written(
    labsb: Path,
) -> None:
    log = AuditLog(labsb)
    log.append(allowed())
    log.append(allowed(path="00_Inbox/import \udcb0\udcfa.md"))
    for _ in range(3):
        log.append(allowed())
    assert log.status == "ok"
    lines = lines_of(labsb / AUDIT_FILE)
    assert [line["seq"] for line in lines] == [1, 2, 3, 4, 5]
    assert lines[1]["path"] == "00_Inbox/import \udcb0\udcfa.md"
    assert b"\\udcb0" in (labsb / AUDIT_FILE).read_bytes()


def test_record_that_cannot_be_encoded_does_not_block_later_records(
    labsb: Path,
) -> None:
    log = AuditLog(labsb)
    unencodable = AuditEntry(result="allowed", details={"reason": object()})  # type: ignore[dict-item]
    log.append(unencodable)
    log.append(allowed())
    assert log.status == "ok"
    seqs = [line["seq"] for line in lines_of(labsb / AUDIT_FILE)]
    assert seqs[-1] == 2


def test_missing_state_folder_is_created(vault_dir: Path) -> None:
    log = AuditLog(vault_dir / ".labsb")
    log.append(allowed())
    assert log.status == "ok"
    assert (vault_dir / ".labsb" / AUDIT_FILE).is_file()


def test_unwritable_location_degrades(tmp_path: Path) -> None:
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    log = AuditLog(blocker / ".labsb")
    log.append(allowed())
    assert log.status == "degraded"


def test_symlinked_log_file_is_not_followed(labsb: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.jsonl"
    outside.write_text("", encoding="utf-8")
    (labsb / AUDIT_FILE).symlink_to(outside)
    log = AuditLog(labsb)
    log.append(allowed())
    assert log.status == "degraded"
    assert outside.read_text(encoding="utf-8") == ""


# --- tail() (02 5, 05 3.14) ---------------------------------------------------------


def fill(log: AuditLog) -> None:
    log.append(allowed())
    log.append(AuditEntry(result="denied", origin="agent", code="human_area"))
    log.append(AuditEntry(result="allowed", origin="human_edit", path="a.md"))
    log.append(AuditEntry(result="batch_committed", origin="agent", commit=None))
    log.append(AuditEntry(result="denied", origin="human_triggered", code="size_limit"))


def test_tail_returns_newest_first(labsb: Path) -> None:
    log = AuditLog(labsb)
    fill(log)
    records = log.tail()
    assert [r.seq for r in records] == [5, 4, 3, 2, 1]
    assert all(isinstance(r, AuditRecord) for r in records)


def test_tail_limits_and_pages_with_before_seq(labsb: Path) -> None:
    log = AuditLog(labsb)
    fill(log)
    assert [r.seq for r in log.tail(2)] == [5, 4]
    assert [r.seq for r in log.tail(2, before_seq=4)] == [3, 2]
    assert [r.seq for r in log.tail(10, before_seq=2)] == [1]


def test_tail_filters_by_result_and_origin(labsb: Path) -> None:
    log = AuditLog(labsb)
    fill(log)
    assert [r.seq for r in log.tail(result="denied")] == [5, 2]
    assert [r.seq for r in log.tail(origin="agent")] == [4, 2, 1]
    assert [r.seq for r in log.tail(result="denied", origin="agent")] == [2]


def test_tail_reads_across_rotated_files(labsb: Path) -> None:
    log = AuditLog(labsb, max_bytes=1)
    fill(log)
    assert [r.seq for r in log.tail(3, before_seq=5)] == [4, 3, 2]


def test_tail_round_trips_records(labsb: Path) -> None:
    log = AuditLog(labsb)
    written = log.append(allowed())
    [read] = AuditLog(labsb).tail()
    assert read == written


def test_tail_skips_unparsable_lines(labsb: Path) -> None:
    log = AuditLog(labsb)
    log.append(allowed())
    with (labsb / AUDIT_FILE).open("ab") as handle:
        handle.write(b"not json\n[1, 2]\n")
    log.append(allowed())
    assert [r.seq for r in AuditLog(labsb).tail()] == [2, 1]


def test_tail_with_zero_limit_raises(labsb: Path) -> None:
    with pytest.raises(ValueError):
        AuditLog(labsb).tail(0)


def test_tail_of_empty_log_is_empty(labsb: Path) -> None:
    assert AuditLog(labsb).tail() == []
