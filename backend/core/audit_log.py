"""Append-only audit log of vault writes (docs 02 chapter 5, D-05, D-11).

The log lives at ``<vault>/.labsb/audit_log.jsonl``: one JSON object per line,
UTF-8, LF. Records carry names, paths, hashes and counts; never note content,
property values or secrets.

- Each record is written with one ``write()`` in append mode under a lock.
  Refusals and batch-ending records are ``fsync``ed.
- Past ``max_bytes`` the file is renamed ``audit_log.<YYYYMMDD-HHMMSS>.jsonl``
  and a new one starts. Rotated files are never deleted.
- A failed write never raises: the record stays in memory, ``status`` becomes
  ``"degraded"`` (``VaultWriter`` then refuses non-human batches with
  ``writes_suspended``) and the next append or ``retry()`` writes the backlog in
  order.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import re
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, fields
from enum import Enum
from pathlib import Path
from typing import Final, Literal, TypeAlias, get_args

from backend.core.clock import now_local
from backend.core.guardrails import GuardrailViolationError, WriteOp, WriteOrigin
from backend.core.paths import VaultPathError

AUDIT_FILE: Final = "audit_log.jsonl"
ROTATED_PREFIX: Final = "audit_log."
ROTATED_SUFFIX: Final = ".jsonl"
ROTATED_PATTERN: Final = re.compile(r"^audit_log\.(\d{8}-\d{6})(?:-(\d+))?\.jsonl$")
ROTATION_STAMP_FORMAT: Final = "%Y%m%d-%H%M%S"
DEFAULT_MAX_BYTES: Final = 10_000_000
DEFAULT_TAIL_LIMIT: Final = 200
READ_CHUNK_BYTES: Final = 64 * 1024
FILE_MODE: Final = 0o644
LINE_END: Final = b"\n"
JSON_SEPARATORS: Final = (",", ":")
WRITE_FLAGS: Final = (
    os.O_RDWR
    | os.O_APPEND
    | os.O_CREAT
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
READ_FLAGS: Final = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)

AuditResult: TypeAlias = Literal[
    "allowed",
    "denied",
    "blocked",
    "batch_committed",
    "batch_commit_failed",
    "snapshot_failed",
    "rollback",
    "stale_lock_removed",
]
AuditStatus: TypeAlias = Literal["ok", "degraded"]
AUDIT_RESULTS: Final = frozenset(get_args(AuditResult))
FSYNC_RESULTS: Final = frozenset(
    {
        "denied",
        "blocked",
        "batch_committed",
        "batch_commit_failed",
        "snapshot_failed",
        "rollback",
    }
)
"""Refusals and the records that end a batch reach the disk before we go on."""

DetailValue: TypeAlias = str | int | float | bool | None | list[str]

logger = logging.getLogger(__name__)


def _type_name(value: object) -> str:
    """What the log writes for a value JSON cannot encode (never its content)."""
    return f"<{type(value).__name__}>"


def _plain(value: str | Enum | None) -> str | None:
    if isinstance(value, Enum):
        return str(value.value)
    return value


@dataclass(frozen=True)
class AuditEntry:
    """What a caller records. ``AuditLog.append`` adds ``seq`` and ``ts``.

    ``keys`` are the patched key names (never values). ``commit`` is the commit
    sha of ``batch_committed`` and ``rollback``, or ``None`` when nothing was left
    to commit (02 7.3). ``details`` holds counts (``paths``, ``excluded``,
    ``conflicts``), ``pending_id`` and refusal reasons.
    """

    result: AuditResult
    origin: str | None = None
    origin_detail: str | None = None
    batch_id: str | None = None
    action: str | None = None
    op: str | None = None
    path: str | None = None
    path_class: str | None = None
    rule: str | None = None
    code: str | None = None
    keys: tuple[str, ...] | None = None
    before_sha256: str | None = None
    after_sha256: str | None = None
    commit: str | None = None
    details: Mapping[str, DetailValue] | None = None

    def __post_init__(self) -> None:
        if self.result not in AUDIT_RESULTS:
            raise ValueError(f"unknown audit result {self.result!r}")
        for name in ("origin", "op", "path_class"):
            object.__setattr__(self, name, _plain(getattr(self, name)))
        if self.keys is not None:
            object.__setattr__(self, "keys", tuple(self.keys))
        if self.details is not None:
            object.__setattr__(self, "details", dict(self.details))


ENTRY_FIELDS: Final = tuple(item.name for item in fields(AuditEntry))
RECORD_FIELDS: Final = ("seq", "ts", *ENTRY_FIELDS)


@dataclass(frozen=True, kw_only=True)
class AuditRecord(AuditEntry):
    """One line of the log (02 5)."""

    seq: int
    ts: str

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {name: getattr(self, name) for name in RECORD_FIELDS}
        data["keys"] = list(self.keys) if self.keys is not None else None
        return data

    @classmethod
    def from_entry(cls, entry: AuditEntry, *, seq: int, ts: str) -> AuditRecord:
        values = {name: getattr(entry, name) for name in ENTRY_FIELDS}
        return cls(seq=seq, ts=ts, **values)

    @classmethod
    def from_json(cls, data: object) -> AuditRecord | None:
        """Parse one decoded line; anything that is not a record gives ``None``."""
        if not isinstance(data, dict):
            return None
        seq, ts, result = data.get("seq"), data.get("ts"), data.get("result")
        if (
            type(seq) is not int
            or not isinstance(ts, str)
            or result not in AUDIT_RESULTS
        ):
            return None
        values = {name: data.get(name) for name in ENTRY_FIELDS}
        keys = values.get("keys")
        values["keys"] = tuple(keys) if isinstance(keys, list) else None
        try:
            return cls(seq=seq, ts=ts, **values)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None


def entry_for_violation(
    error: GuardrailViolationError,
    *,
    batch_id: str | None,
    action: str | None,
    result: Literal["denied", "blocked"] = "denied",
) -> AuditEntry:
    """The ``denied`` (or ``blocked``) record of a guardrail refusal."""
    details = dict(error.details)
    keys = details.pop("keys", None)
    return AuditEntry(
        result=result,
        origin=error.origin,
        origin_detail=error.origin_detail,
        batch_id=batch_id,
        action=action,
        op=error.op,
        path=error.path,
        path_class=error.path_class,
        rule=error.rule,
        code=error.code,
        keys=tuple(keys) if isinstance(keys, list) else None,
        details=details or None,
    )


def entry_for_path_error(
    error: VaultPathError,
    *,
    origin: WriteOrigin,
    origin_detail: str,
    op: WriteOp,
    batch_id: str | None,
    action: str | None,
) -> AuditEntry:
    """The ``denied`` record of a rejected path in a write request (02 1.1)."""
    return AuditEntry(
        result="denied",
        origin=origin,
        origin_detail=origin_detail,
        batch_id=batch_id,
        action=action,
        op=op,
        path=error.rel,
        code=error.code,
    )


# --- files ---------------------------------------------------------------------------


def _reverse_lines(path: Path) -> Iterator[bytes]:
    """Non-empty lines from the end of ``path``; nothing if it cannot be read."""
    try:
        fd = os.open(path, READ_FLAGS)
    except OSError:
        return
    with os.fdopen(fd, "rb") as handle:
        position = handle.seek(0, os.SEEK_END)
        rest = b""
        while position > 0:
            step = min(READ_CHUNK_BYTES, position)
            position -= step
            handle.seek(position)
            lines = (handle.read(step) + rest).split(LINE_END)
            rest = lines[0]
            yield from (line for line in reversed(lines[1:]) if line)
        if rest:
            yield rest


def _parse_line(line: bytes) -> AuditRecord | None:
    try:
        return AuditRecord.from_json(json.loads(line.decode("utf-8")))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _rotation_key(path: Path) -> tuple[str, int]:
    match = ROTATED_PATTERN.fullmatch(path.name)
    assert match is not None
    return match.group(1), int(match.group(2) or 0)


class AuditLog:
    """The writer and reader of ``audit_log.jsonl`` in the vault's ``.labsb/``."""

    def __init__(self, state_dir: Path, *, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self._dir = state_dir
        self._path = state_dir / AUDIT_FILE
        self._max_bytes = max_bytes
        self._lock = threading.Lock()
        self._backlog: list[AuditRecord] = []
        self._next_seq = self._last_seq() + 1

    @property
    def path(self) -> Path:
        return self._path

    @property
    def status(self) -> AuditStatus:
        return "degraded" if self._backlog else "ok"

    @staticmethod
    def encode(record: AuditRecord) -> bytes:
        """One JSON line; text that is not valid UTF-8 is written as ``\\u`` escapes.

        A lone surrogate (a file name decoded with ``surrogateescape``) cannot be
        encoded as UTF-8, so the record falls back to ASCII-only JSON escapes. A
        value JSON does not know is written as its type name.
        """
        data = record.to_json()
        text = json.dumps(
            data, ensure_ascii=False, separators=JSON_SEPARATORS, default=_type_name
        )
        try:
            return text.encode("utf-8") + LINE_END
        except UnicodeEncodeError:
            escaped = json.dumps(
                data, ensure_ascii=True, separators=JSON_SEPARATORS, default=_type_name
            )
            return escaped.encode("ascii") + LINE_END

    # --- writing ----------------------------------------------------------------

    def append(self, entry: AuditEntry) -> AuditRecord:
        """Number, stamp and write one record. A write failure degrades the log."""
        with self._lock:
            record = AuditRecord.from_entry(
                entry, seq=self._next_seq, ts=now_local().isoformat("T", "milliseconds")
            )
            self._next_seq += 1
            self._backlog.append(record)
            self._flush()
            return record

    def retry(self) -> bool:
        """Write the backlog again; ``True`` when the log is healthy."""
        with self._lock:
            self._flush()
            return not self._backlog

    def _flush(self) -> None:
        while self._backlog:
            record = self._backlog[0]
            try:
                self._write(record)
            except OSError as exc:
                logger.warning(
                    "audit log write failed (seq %d): %s", record.seq, exc.strerror
                )
                return
            except (TypeError, ValueError):
                # Retrying would fail the same way and wedge every later record.
                logger.exception("audit record seq %d cannot be encoded", record.seq)
            self._backlog.pop(0)

    def _write(self, record: AuditRecord) -> None:
        line = self.encode(record)
        self._dir.mkdir(exist_ok=True)
        if self._needs_rotation(len(line)):
            self._rotate()
        fd = os.open(self._path, WRITE_FLAGS, FILE_MODE)
        try:
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != LINE_END:
                line = LINE_END + line  # keep a torn last line on its own line
            self._write_all(fd, line)
            if record.result in FSYNC_RESULTS:
                os.fsync(fd)
        finally:
            os.close(fd)

    def _needs_rotation(self, incoming: int) -> bool:
        try:
            size = os.lstat(self._path).st_size
        except FileNotFoundError:
            return False
        return size > 0 and size + incoming > self._max_bytes

    @staticmethod
    def _write_all(fd: int, data: bytes) -> None:
        written = os.write(fd, data)
        while written < len(data):
            written += os.write(fd, data[written:])

    def _rotate(self) -> None:
        stamp = now_local().strftime(ROTATION_STAMP_FORMAT)
        target = self._dir / f"{ROTATED_PREFIX}{stamp}{ROTATED_SUFFIX}"
        counter = 0
        while target.exists() or target.is_symlink():
            counter += 1
            target = self._dir / f"{ROTATED_PREFIX}{stamp}-{counter}{ROTATED_SUFFIX}"
        os.rename(self._path, target)

    # --- reading ----------------------------------------------------------------

    def _files_newest_first(self) -> list[Path]:
        try:
            rotated = [
                child
                for child in self._dir.iterdir()
                if ROTATED_PATTERN.fullmatch(child.name)
            ]
        except OSError:
            rotated = []
        return [self._path, *sorted(rotated, key=_rotation_key, reverse=True)]

    def _records_newest_first(self) -> Iterator[AuditRecord]:
        for path in self._files_newest_first():
            for line in _reverse_lines(path):
                record = _parse_line(line)
                if record is not None:
                    yield record

    def _last_seq(self) -> int:
        newest = next(self._records_newest_first(), None)
        return newest.seq if newest is not None else 0

    def tail(
        self,
        limit: int = DEFAULT_TAIL_LIMIT,
        *,
        before_seq: int | None = None,
        result: str | None = None,
        origin: str | None = None,
    ) -> list[AuditRecord]:
        """The newest records first, filtered; ``before_seq`` pages backwards."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        with self._lock:
            pending = list(reversed(self._backlog))
        found: list[AuditRecord] = []
        for record in itertools.chain(pending, self._records_newest_first()):
            if before_seq is not None and record.seq >= before_seq:
                continue
            if result is not None and record.result != result:
                continue
            if origin is not None and record.origin != origin:
                continue
            found.append(record)
            if len(found) == limit:
                break
        return found
