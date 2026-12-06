"""Every git call the app makes on the vault repository (docs 02 chapter 7, D-10).

Each call is one short ``git`` child process started through ``run_tool`` from an
argument array, with a fixed ``-c`` prefix and an environment rebuilt from an
allow-list, so the user's and the system's git configuration are never read.
Paths go to git on standard input (``--pathspec-from-file=- --pathspec-file-nul``)
with ``GIT_LITERAL_PATHSPECS=1``; output is parsed only in ``-z`` form.

The manager knows nothing about notes or profiles. Callers pass vault-relative
paths and the list of folders that Git must not track; a re-entrant lock (the
"Git queue" of docs 02 6.4) serialises every git call the app makes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import stat
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from backend.core.clock import now_local
from backend.core.proc import ToolError, ToolResult, ToolTimeoutError, run_tool

logger = logging.getLogger(__name__)

GitState = Literal[
    "ok",
    "locked",
    "detached_head",
    "operation_in_progress",
    "unsupported_layout",
    "unsafe_config",
]
RepositoryLayout = Literal["absent", "directory", "file"]
SnapshotKind = Literal["agent-snapshot", "agent", "human", "rollback", "other"]
ChangeStatus = Literal["A", "M", "D"]
RollbackReason = Literal[
    "already_gone",
    "already_reverted",
    "modified_after_batch",
    "missing",
    "unsupported_change",
]
AdoptionErrorCode = Literal[
    "adoption_dirty_worktree", "adoption_unsafe_git_config", "unsupported_layout"
]
AuditHook = Callable[[str, Mapping[str, object]], None]

GIT_EXECUTABLE = "git"
APP_USER_NAME = "Lab Second Brain"
APP_USER_EMAIL = "labsb@localhost"
DEFAULT_BRANCH = "main"
GIT_TIMEOUT_S = 60.0
GIT_WRITE_TIMEOUT_S = 300.0
DEFAULT_HUMAN_IDLE_S = 600.0
LOCK_WAIT_ATTEMPTS = 5
LOCK_WAIT_INTERVAL_S = 2.0
STALE_LOCK_AGE_S = 60.0
DEFAULT_SNAPSHOT_LIMIT = 50
LOG_PAGE_SIZE = 200
MAX_ACTION_CHARS = 72
NEW_FILE_MODE = 0o644
TRASH_DIR_MODE = 0o755
TEMP_TOKEN_BYTES = 8
BATCH_TOKEN_BYTES = 3
BATCH_ID_TIME_FORMAT = "%Y%m%dT%H%M%S"
TRASH_TIME_FORMAT = "%Y%m%d-%H%M%S"
UTF8 = "utf-8"

STATE_HOME_DIRNAME = "home"
STATE_TMP_DIRNAME = "tmp"
GIT_DIRNAME = ".git"
LABSB_DIRNAME = ".labsb"
TRASH_DIRNAME = ".trash"
HOLDS_FILENAME = "rollback_holds.json"
INDEX_LOCK_NAME = "index.lock"
TEMP_FILE_PREFIX = ".lsb-"
TEMP_FILE_SUFFIX = ".tmp"
ADOPTION_EXCLUDE_PREFIX = "labsb-exclude-"

EXCLUDE_BEGIN_MARKER = "# >>> labsb"
EXCLUDE_END_MARKER = "# <<< labsb"
FIXED_EXCLUDE_ENTRIES = (
    ".labsb/",
    ".trash/",
    ".obsidian/workspace*.json",
    ".lsb-*.tmp",
    ".DS_Store",
)
FIXED_EXCLUDED_FOLDERS = (".labsb/", ".trash/")
OPERATION_MARKERS = (
    "MERGE_HEAD",
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
)

PREFIX_AGENT_SNAPSHOT = "[agent-snapshot] "
PREFIX_AGENT = "[agent] "
PREFIX_HUMAN = "[human] "
PREFIX_ROLLBACK = "[rollback] "
BOOTSTRAP_SUBJECT = PREFIX_AGENT_SNAPSHOT + "bootstrap"
KIND_PREFIXES: tuple[tuple[str, SnapshotKind], ...] = (
    (PREFIX_AGENT_SNAPSHOT, "agent-snapshot"),
    (PREFIX_AGENT, "agent"),
    (PREFIX_HUMAN, "human"),
    (PREFIX_ROLLBACK, "rollback"),
)

TRAILER_BATCH = "Lsb-Batch"
TRAILER_ORIGIN = "Lsb-Origin"
TRAILER_ORIGIN_DETAIL = "Lsb-Origin-Detail"
TRAILER_SNAPSHOT = "Lsb-Snapshot"
TRAILER_EXCLUDED = "Lsb-Excluded"
TRAILER_REVERTS = "Lsb-Reverts"
TRAILER_CONFLICTS = "Lsb-Conflicts"
NO_SNAPSHOT = "none"

FIELD_SEPARATOR = "\x1f"
RECORD_SEPARATOR = "\x1e"
LOG_FIELD_COUNT = 6
LOG_FORMAT = (
    "%H%x1f%cI%x1f%s"
    f"%x1f%(trailers:key={TRAILER_BATCH},valueonly)"
    f"%x1f%(trailers:key={TRAILER_ORIGIN_DETAIL},valueonly)"
    f"%x1f%(trailers:key={TRAILER_REVERTS},valueonly)%x1e"
)
RAW_ENTRY_PREFIX = b":"
NOT_A_BLOB = ""  # stands for a path that is not a regular file; matches no blob
RAW_STATUS_FIELD = 4
RAW_OLD_BLOB_FIELD = 2
RAW_NEW_BLOB_FIELD = 3

_SHA_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
_BLOB_CHECK_LINE = re.compile(r"([0-9a-f]{40}|[0-9a-f]{64}) blob [0-9]+")
DEFAULT_OBJECT_FORMAT = "sha1"
_BATCH_SUFFIX = re.compile(r" \(batch [^()]*\)$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_GITIGNORE_SPECIAL = re.compile(r"([\\*?\[\]])")
_UNSAFE_CONFIG_KEY = re.compile(
    r"filter\..+"
    r"|diff\..+\.(?:textconv|command)"
    r"|diff\.external"
    r"|include\..+"
    r"|includeif\..+"
    r"|core\.(?:attributesfile|sshcommand|pager|editor|askpass)"
)
"""Repository-local keys that make git run a command or read a file the repository
names (filter drivers, textconv and external diff, includes). Hooks and fsmonitor
are not listed: the fixed prefix overrides them on every call."""
REPOSITORY_CONFIG_SCOPES = frozenset({"local", "worktree"})
CONFIG_FILES = ("config", "config.worktree")
IGNORED_ENTRY_PREFIX = b"!! "


# --- results ----------------------------------------------------------------------


@dataclass(frozen=True)
class GitStatusInfo:
    """Read-only summary of the vault repository (docs 02 7.4, docs 05 3.13)."""

    state: GitState
    branch: str | None
    head: str | None
    dirty_files: int
    remotes: list[str]
    upstream: str | None
    ahead: int | None


@dataclass(frozen=True)
class SnapshotInfo:
    """One commit as the snapshot list shows it."""

    sha: str
    committed_at: str
    subject: str
    kind: SnapshotKind
    batch_id: str | None
    origin_detail: str | None
    files_changed: int
    reverts: str | None
    rolled_back: bool


@dataclass(frozen=True)
class FileChange:
    path: str
    status: ChangeStatus


@dataclass(frozen=True)
class RollbackIssue:
    """A path a rollback skipped or left alone, with the reason from docs 02 7.4."""

    path: str
    reason: RollbackReason


@dataclass(frozen=True)
class RollbackResult:
    batch_id: str
    commit: str | None
    reverted: list[str]
    skipped: list[RollbackIssue]
    conflicts: list[RollbackIssue]


@dataclass(frozen=True)
class BatchCommitResult:
    """``commit`` is ``None`` when no Git-tracked change was left to commit.

    ``git_excluded`` lists the paths dropped because they sit under a folder of
    the exclude block; they are not counted in ``Lsb-Excluded``.
    """

    commit: str | None
    paths: list[str]
    git_excluded: list[str]


@dataclass(frozen=True)
class AdoptionCheck:
    clean: bool
    dirty_paths: list[str]


@dataclass(frozen=True)
class RollbackHold:
    path: str
    batch_id: str
    created_at: str


@dataclass(frozen=True)
class _LogRecord:
    sha: str
    committed_at: str
    subject: str
    kind: SnapshotKind
    batch_id: str | None
    origin_detail: str | None
    reverts: str | None


@dataclass(frozen=True)
class _TreeChange:
    path: str
    status: str
    old_blob: str
    new_blob: str


@dataclass(frozen=True)
class _RollbackPlan:
    revert: list[_TreeChange]
    skipped: list[RollbackIssue]
    conflicts: list[RollbackIssue]


# --- errors -----------------------------------------------------------------------


class GitError(Exception):
    """Base class of the manager's errors; ``code`` is a stable string."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class GitCommandError(GitError):
    """A git command failed (``git_failed``), timed out or could not start."""

    def __init__(
        self, code: str, command: str, returncode: int | None, stderr: str
    ) -> None:
        super().__init__(code, f"git {command} (exit {returncode}): {stderr.strip()}")
        self.command = command
        self.returncode = returncode
        self.stderr = stderr


class GitStateError(GitError):
    """The repository is not in the ``ok`` state; ``code`` is the ``GitState``."""


class SnapshotFailedError(GitError):
    """An ``[agent-snapshot]`` commit failed; ``reason`` is the cause's code."""

    def __init__(self, reason: str) -> None:
        super().__init__("snapshot_failed", reason)
        self.reason = reason


class BatchCommitFailedError(GitError):
    """An ``[agent]`` or ``[rollback]`` commit failed; files stay on disk."""

    def __init__(self, reason: str) -> None:
        super().__init__("batch_commit_failed", reason)
        self.reason = reason


class RollbackNotApplicableError(GitError):
    """No ``[agent]`` commit for the batch, or it was already rolled back."""

    def __init__(self, batch_id: str, reason: str) -> None:
        super().__init__("rollback_not_applicable", f"{batch_id}: {reason}")
        self.batch_id = batch_id
        self.reason = reason


class SnapshotNotFoundError(GitError):
    def __init__(self, sha: str) -> None:
        super().__init__("snapshot_not_found", sha)
        self.sha = sha


class GitAdoptionError(GitError):
    """An existing repository cannot be adopted; nothing was written.

    ``paths`` are the uncommitted changes of ``adoption_dirty_worktree``;
    ``keys`` the local configuration keys of ``adoption_unsafe_git_config``.
    """

    def __init__(
        self,
        code: AdoptionErrorCode,
        paths: Sequence[str] = (),
        *,
        keys: Sequence[str] = (),
    ) -> None:
        detail = ", ".join(keys) if keys else f"{len(paths)} paths"
        super().__init__(code, detail)
        self.paths = list(paths)
        self.keys = list(keys)


# --- small helpers ----------------------------------------------------------------


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _fold(text: str) -> str:
    return _nfc(text).casefold()


def _decode_path(raw: bytes) -> str:
    return raw.decode(UTF8, errors="surrogateescape")


def _encode_path(path: str) -> bytes:
    return path.encode(UTF8, errors="surrogateescape")


def _pathspec_stdin(paths: Iterable[str]) -> bytes:
    return b"".join(_encode_path(path) + b"\0" for path in paths)


def _nul_tokens(raw: bytes) -> list[bytes]:
    tokens = raw.split(b"\0")
    if tokens and tokens[-1] == b"":
        tokens.pop()
    return tokens


def _single_line(text: str) -> str:
    return _CONTROL_CHARS.sub("", text)


def clean_action(action: str) -> str:
    """Drop line breaks and control characters and cut to 72 characters."""
    return _single_line(action)[:MAX_ACTION_CHARS]


def new_batch_id() -> str:
    """Return ``YYYYMMDDTHHMMSS-<6 hex>`` from the app clock."""
    stamp = now_local().strftime(BATCH_ID_TIME_FORMAT)
    return f"{stamp}-{secrets.token_hex(BATCH_TOKEN_BYTES)}"


def normalize_excluded_folder(folder: str) -> str:
    """Return ``folder`` as an NFC vault-relative folder ending in ``/``."""
    text = _nfc(folder)
    if not text or text.startswith("/") or "\\" in text or _CONTROL_CHARS.search(text):
        raise ValueError(f"invalid excluded folder: {folder!r}")
    parts = text.rstrip("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"invalid excluded folder: {folder!r}")
    return "/".join(parts) + "/"


def gitignore_literal(folder: str) -> str:
    """Escape glob characters so an exclude line matches ``folder`` literally."""
    escaped = _GITIGNORE_SPECIAL.sub(r"\\\1", folder)
    if escaped.startswith(("#", "!")):
        escaped = "\\" + escaped
    return escaped


def replace_marked_block(text: str, block_lines: Sequence[str]) -> str:
    """Replace the ``# >>> labsb`` … ``# <<< labsb`` block, or append one."""
    block = "".join(
        f"{line}\n" for line in (EXCLUDE_BEGIN_MARKER, *block_lines, EXCLUDE_END_MARKER)
    )
    lines = text.splitlines(keepends=True)
    stripped = [line.rstrip("\r\n") for line in lines]
    if EXCLUDE_BEGIN_MARKER in stripped:
        begin = stripped.index(EXCLUDE_BEGIN_MARKER)
        end = next(
            (
                index
                for index in range(begin + 1, len(stripped))
                if stripped[index] == EXCLUDE_END_MARKER
            ),
            len(lines) - 1,
        )
        return "".join(lines[:begin]) + block + "".join(lines[end + 1 :])
    prefix = text if not text or text.endswith("\n") else text + "\n"
    return prefix + block


def _fsync_directory(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # file systems without directory fsync
    finally:
        os.close(fd)


def atomic_replace(target: Path, data: bytes) -> None:
    """Write ``data`` to a ``.lsb-<16 hex>.tmp`` sibling, fsync and replace."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = stat.S_IMODE(os.lstat(target).st_mode)
    except FileNotFoundError:
        mode = NEW_FILE_MODE
    temp = target.parent / (
        f"{TEMP_FILE_PREFIX}{secrets.token_hex(TEMP_TOKEN_BYTES)}{TEMP_FILE_SUFFIX}"
    )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(temp, flags, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    _fsync_directory(target.parent)


def _kind_of(subject: str) -> SnapshotKind:
    for prefix, kind in KIND_PREFIXES:
        if subject.startswith(prefix):
            return kind
    return "other"


def _trailer_value(raw: str) -> str | None:
    lines = raw.strip().splitlines()
    return lines[0].strip() if lines and lines[0].strip() else None


def _parse_log(raw: bytes) -> list[_LogRecord]:
    records: list[_LogRecord] = []
    for chunk in raw.decode(UTF8, errors="replace").split(RECORD_SEPARATOR):
        chunk = chunk.lstrip("\n")
        if not chunk:
            continue
        fields = chunk.split(FIELD_SEPARATOR)
        if len(fields) != LOG_FIELD_COUNT:
            logger.warning("skipping unparsable git log record")
            continue
        sha, committed_at, subject, batch, origin_detail, reverts = fields
        records.append(
            _LogRecord(
                sha=sha,
                committed_at=committed_at,
                subject=subject,
                kind=_kind_of(subject),
                batch_id=_trailer_value(batch),
                origin_detail=_trailer_value(origin_detail),
                reverts=_trailer_value(reverts),
            )
        )
    return records


def _parse_porcelain(raw: bytes) -> list[str]:
    """Paths of ``status --porcelain=v1 -z`` (rename sources are skipped)."""
    paths: list[str] = []
    tokens = _nul_tokens(raw)
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        code = token[:2]
        paths.append(_decode_path(token[3:]))
        if b"R" in code or b"C" in code:
            index += 1
    return paths


def _parse_ignored(raw: bytes) -> list[str]:
    """``!!`` entries of ``status --ignored=matching``; folders end with ``/``."""
    return [
        _nfc(_decode_path(token[len(IGNORED_ENTRY_PREFIX) :]))
        for token in _nul_tokens(raw)
        if token.startswith(IGNORED_ENTRY_PREFIX)
    ]


def _is_ignored(path: str, ignored: Sequence[str]) -> bool:
    key = _nfc(path)
    return any(
        key.startswith(entry) if entry.endswith("/") else key == entry
        for entry in ignored
    )


def _parse_config_keys(raw: bytes) -> list[str]:
    """Keys of ``config --list -z --show-scope`` set by the repository itself."""
    tokens = _nul_tokens(raw)
    keys: list[str] = []
    for scope, entry in zip(tokens[0::2], tokens[1::2], strict=False):
        if scope.decode(UTF8, errors="replace") not in REPOSITORY_CONFIG_SCOPES:
            continue
        keys.append(entry.split(b"\n", 1)[0].decode(UTF8, errors="replace"))
    return keys


def unsafe_config_keys_of(keys: Iterable[str]) -> list[str]:
    """The keys that let the repository run commands (deduplicated, in order)."""
    return [
        key for key in dict.fromkeys(keys) if _UNSAFE_CONFIG_KEY.fullmatch(key.lower())
    ]


_TRASH_LOCK = threading.Lock()
"""Serialises the name choice and the move into ``.trash/`` across the writer and
the rollback, so two files with one basename never take the same name."""


def move_to_trash(vault: Path, source: Path) -> Path:
    """Move ``source`` to ``.trash/<name>`` or ``<stem> <YYYYMMDD-HHMMSS><ext>``.

    A name already in ``.trash/`` is never replaced: the choice and the rename
    happen under one lock, and the stamped name gets a counter when taken.
    """
    trash = vault / TRASH_DIRNAME
    with _TRASH_LOCK:
        os.makedirs(trash, mode=TRASH_DIR_MODE, exist_ok=True)
        destination = trash / source.name
        if os.path.lexists(destination):
            base = f"{source.stem} {now_local().strftime(TRASH_TIME_FORMAT)}"
            destination = trash / f"{base}{source.suffix}"
            counter = 2
            while os.path.lexists(destination):
                destination = trash / f"{base} {counter}{source.suffix}"
                counter += 1
        os.rename(source, destination)
    return destination


def _parse_raw_diff(raw: bytes) -> list[_TreeChange]:
    changes: list[_TreeChange] = []
    tokens = _nul_tokens(raw)
    for meta, path in zip(tokens[0::2], tokens[1::2], strict=False):
        fields = meta.lstrip(RAW_ENTRY_PREFIX).decode(UTF8).split()
        changes.append(
            _TreeChange(
                path=_decode_path(path),
                status=fields[RAW_STATUS_FIELD][:1],
                old_blob=fields[RAW_OLD_BLOB_FIELD],
                new_blob=fields[RAW_NEW_BLOB_FIELD],
            )
        )
    return changes


def _change_status(letter: str) -> ChangeStatus:
    if letter == "A":
        return "A"
    if letter == "D":
        return "D"
    return "M"


def _action_of(subject: str) -> str:
    return _BATCH_SUFFIX.sub("", subject.removeprefix(PREFIX_AGENT))


def _trailer_block(trailers: Sequence[tuple[str, str]]) -> str:
    return "\n".join(f"{key}: {_single_line(value)}" for key, value in trailers)


# --- rollback holds ----------------------------------------------------------------


class RollbackHoldStore:
    """``.labsb/rollback_holds.json``: paths a rollback restored (docs 02 7.4).

    An ``agent`` write to a held path is refused by the guardrails; a successful
    ``human_triggered`` write releases the hold.
    """

    def __init__(self, vault_path: Path) -> None:
        self._file = vault_path / LABSB_DIRNAME / HOLDS_FILENAME
        self._lock = threading.Lock()

    def list(self) -> list[RollbackHold]:
        with self._lock:
            return self._load()

    def is_held(self, path: str) -> bool:
        """Compared after NFC and casefold, like the path locks (02 6.3)."""
        key = _fold(path)
        with self._lock:
            return any(_fold(hold.path) == key for hold in self._load())

    def add(self, paths: Iterable[str], batch_id: str) -> None:
        """Hold ``paths``; the NFC spelling is stored, one hold per folded path."""
        added_by_key = {_fold(path): _nfc(path) for path in paths}
        if not added_by_key:
            return
        created_at = now_local().isoformat(timespec="seconds")
        with self._lock:
            kept = [
                hold for hold in self._load() if _fold(hold.path) not in added_by_key
            ]
            added = [
                RollbackHold(path, batch_id, created_at)
                for path in added_by_key.values()
            ]
            self._save(kept + added)

    def release(self, path: str) -> bool:
        key = _fold(path)
        with self._lock:
            holds = self._load()
            kept = [hold for hold in holds if _fold(hold.path) != key]
            if len(kept) == len(holds):
                return False
            self._save(kept)
            return True

    def _load(self) -> list[RollbackHold]:
        try:
            data = json.loads(self._file.read_text(encoding=UTF8))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            logger.warning("rollback holds file is unreadable; treating it as empty")
            return []
        if not isinstance(data, list):
            return []
        holds: list[RollbackHold] = []
        for item in data:
            if isinstance(item, dict) and all(
                isinstance(item.get(key), str) for key in ("path", "batch_id")
            ):
                holds.append(
                    RollbackHold(
                        path=item["path"],
                        batch_id=item["batch_id"],
                        created_at=str(item.get("created_at", "")),
                    )
                )
        return holds

    def _save(self, holds: Sequence[RollbackHold]) -> None:
        payload = json.dumps([asdict(hold) for hold in holds], ensure_ascii=False)
        atomic_replace(self._file, (payload + "\n").encode(UTF8))


# --- manager ----------------------------------------------------------------------


class GitSnapshotManager:
    """Snapshots, batch commits, listing, diffs and rollback (docs 02 chapter 7).

    Whole-tree commits (``snapshot``, ``commit_human_edits``) must be called
    inside the writer's batch mutex; this class only serialises the git calls.
    """

    def __init__(
        self,
        vault_path: Path,
        state_path: Path,
        *,
        excluded_folders: Sequence[str] = (),
        human_idle_seconds: float = DEFAULT_HUMAN_IDLE_S,
        on_human_idle: Callable[[], object] | None = None,
        audit_hook: AuditHook | None = None,
        lock_wait_attempts: int = LOCK_WAIT_ATTEMPTS,
        lock_wait_interval_s: float = LOCK_WAIT_INTERVAL_S,
        stale_lock_age_s: float = STALE_LOCK_AGE_S,
    ) -> None:
        self._vault = Path(vault_path).resolve()
        self._state = Path(state_path).resolve()
        self._git_dir = self._vault / GIT_DIRNAME
        self._excluded_folders = [
            normalize_excluded_folder(f) for f in excluded_folders
        ]
        self._human_idle_seconds = human_idle_seconds
        self._on_human_idle = on_human_idle
        self._audit_hook = audit_hook
        self._lock_wait_attempts = lock_wait_attempts
        self._lock_wait_interval_s = lock_wait_interval_s
        self._stale_lock_age_s = stale_lock_age_s
        self._queue = threading.RLock()
        self._timer_lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._human_pending = False
        self._config_cache: tuple[tuple[object, ...], list[str]] | None = None
        self._object_format_name: str | None = None
        self.holds = RollbackHoldStore(self._vault)

    # --- git invocation -------------------------------------------------------------

    def _environment(self, *, read_only: bool, commit_time: bool) -> dict[str, str]:
        home = self._state / STATE_HOME_DIRNAME
        home.mkdir(parents=True, exist_ok=True)
        env = {
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CEILING_DIRECTORIES": str(self._vault.parent),
            "GIT_LITERAL_PATHSPECS": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }
        if read_only:
            env["GIT_OPTIONAL_LOCKS"] = "0"
        if commit_time:
            stamp = now_local().isoformat()
            env["GIT_AUTHOR_DATE"] = stamp
            env["GIT_COMMITTER_DATE"] = stamp
        return env

    def _prefix(self) -> list[str]:
        vault = str(self._vault)
        settings = (
            f"safe.directory={vault}",
            "core.quotepath=false",
            f"core.hooksPath={os.devnull}",
            "core.fsmonitor=false",
            "core.autocrlf=false",
            "commit.gpgsign=false",
            f"user.name={APP_USER_NAME}",
            f"user.email={APP_USER_EMAIL}",
        )
        argv = [GIT_EXECUTABLE, "-C", vault]
        for setting in settings:
            argv += ["-c", setting]
        return argv

    def _git(
        self,
        *args: str,
        stdin: bytes | None = None,
        write: bool = False,
        commit_time: bool = False,
        config: Sequence[str] = (),
    ) -> ToolResult:
        argv = self._prefix()
        for setting in config:
            argv += ["-c", setting]
        argv += list(args)
        timeout_s = GIT_WRITE_TIMEOUT_S if write else GIT_TIMEOUT_S
        env = self._environment(read_only=not write, commit_time=commit_time)
        try:
            return run_tool(argv, stdin=stdin, timeout_s=timeout_s, extra_env=env)
        except ToolTimeoutError as error:
            raise GitCommandError("git_timeout", args[0], None, "") from error
        except ToolError as error:
            raise GitCommandError(
                "git_unavailable", args[0], None, str(error)
            ) from error

    def _git_ok(
        self,
        *args: str,
        stdin: bytes | None = None,
        write: bool = False,
        commit_time: bool = False,
        config: Sequence[str] = (),
    ) -> ToolResult:
        result = self._git(
            *args, stdin=stdin, write=write, commit_time=commit_time, config=config
        )
        if result.returncode != 0:
            stderr = result.stderr.decode(UTF8, errors="replace")
            raise GitCommandError("git_failed", args[0], result.returncode, stderr)
        return result

    def _text(self, *args: str) -> str | None:
        result = self._git(*args)
        if result.returncode != 0:
            return None
        return result.stdout.decode(UTF8, errors="replace").strip() or None

    # --- layout, init, adoption, exclude block ---------------------------------------

    def layout(self) -> RepositoryLayout:
        try:
            info = os.lstat(self._git_dir)
        except FileNotFoundError:
            return "absent"
        return "directory" if stat.S_ISDIR(info.st_mode) else "file"

    def init_repository(self) -> SnapshotInfo:
        """Create the repository and its ``[agent-snapshot] bootstrap`` commit."""
        with self._queue:
            if self.layout() != "absent":
                raise GitError("repository_exists", str(self._git_dir))
            self._git_ok("init", "-q", "-b", DEFAULT_BRANCH, write=True)
            self._git_ok("config", "--local", "core.autocrlf", "false", write=True)
            self._git_ok("config", "--local", "core.quotepath", "false", write=True)
            self._write_exclude_block()
            self._git_ok("add", "-A", "--", ".", write=True)
            self._git_ok(
                "commit",
                "-q",
                "--no-verify",
                "--allow-empty",
                "-m",
                BOOTSTRAP_SUBJECT,
                write=True,
                commit_time=True,
            )
            return self._snapshot_info(self._require_head())

    def check_adoption(self) -> AdoptionCheck:
        """Is the existing repository clean once the app's excludes apply?

        The exclude block goes to a temporary file under ``<STATE_PATH>/tmp/``
        passed with ``-c core.excludesFile``; the repository is not touched.
        """
        with self._queue:
            self._require_adoptable_layout()
            self._require_safe_config()
            paths = self._dirty_paths_with_app_excludes()
            return AdoptionCheck(clean=not paths, dirty_paths=paths)

    def adopt_repository(self) -> None:
        """Adopt a clean existing repository: add the exclude block, nothing else."""
        with self._queue:
            check = self.check_adoption()
            if not check.clean:
                raise GitAdoptionError("adoption_dirty_worktree", check.dirty_paths)
            self._write_exclude_block()

    def set_excluded_folders(self, folders: Sequence[str]) -> None:
        """Replace the Git-excluded folders (call ``write_exclude_block`` after)."""
        normalized = [normalize_excluded_folder(folder) for folder in folders]
        with self._queue:
            self._excluded_folders = normalized

    def exclude_entries(self) -> list[str]:
        """The lines between the block markers, in order."""
        folders = [gitignore_literal(folder) for folder in self._excluded_folders]
        return [*FIXED_EXCLUDE_ENTRIES, *folders]

    def write_exclude_block(self) -> None:
        """Rewrite only the managed block of ``.git/info/exclude`` (every start)."""
        with self._queue:
            if self.layout() != "directory":
                raise GitStateError("unsupported_layout", str(self._git_dir))
            self._write_exclude_block()

    def is_git_excluded(self, path: str) -> bool:
        """Is ``path`` under a folder of the exclude block (decided without git)?

        Compared after NFC and casefold, like the guardrail classes (docs 02 3.2):
        leaving a path out is safe, while passing git an ignored path fails the
        whole ``add`` and ``commit --only``.
        """
        key = _fold(path)
        folders = (*FIXED_EXCLUDED_FOLDERS, *self._excluded_folders)
        return any(key.startswith(_fold(folder)) for folder in folders)

    def split_git_excluded(self, paths: Iterable[str]) -> tuple[list[str], list[str]]:
        """Split ``paths`` (deduplicated, order kept) into (tracked, git-excluded)."""
        kept: list[str] = []
        dropped: list[str] = []
        for path in dict.fromkeys(paths):
            (dropped if self.is_git_excluded(path) else kept).append(path)
        return kept, dropped

    def _write_exclude_block(self) -> None:
        exclude_file = self._git_dir / "info" / "exclude"
        try:
            current = exclude_file.read_text(encoding=UTF8)
        except FileNotFoundError:
            current = ""
        updated = replace_marked_block(current, self.exclude_entries())
        if updated != current:
            atomic_replace(exclude_file, updated.encode(UTF8))

    def _require_adoptable_layout(self) -> None:
        if self.layout() != "directory":
            raise GitAdoptionError("unsupported_layout")
        if not self._vault_is_toplevel():
            raise GitAdoptionError("unsupported_layout")

    def _require_safe_config(self) -> None:
        """Refuse a repository whose own configuration can run commands.

        Runs before the first ``status``: a clean filter already runs there.
        """
        try:
            keys = self.unsafe_config_keys()
        except GitError as error:
            raise GitAdoptionError("unsupported_layout") from error
        if keys:
            raise GitAdoptionError("adoption_unsafe_git_config", keys=keys)

    # --- repository configuration (api-security-3) -----------------------------------

    def unsafe_config_keys(self) -> list[str]:
        """Local and worktree configuration keys that make git run commands.

        Read with ``config --list --no-includes``, which runs nothing the
        repository names. The answer is cached until a config file changes.
        """
        with self._queue:
            signature = self._config_signature()
            cached = self._config_cache
            if cached is not None and cached[0] == signature:
                return list(cached[1])
            raw = self._git_ok(
                "config", "--list", "-z", "--show-scope", "--no-includes"
            ).stdout
            keys = unsafe_config_keys_of(_parse_config_keys(raw))
            self._config_cache = (signature, keys)
            return list(keys)

    def _config_signature(self) -> tuple[object, ...]:
        signature: list[object] = []
        for name in CONFIG_FILES:
            try:
                info = os.lstat(self._git_dir / name)
            except OSError:
                signature.append(None)
                continue
            signature.append((info.st_ino, info.st_size, info.st_mtime_ns))
        return tuple(signature)

    def _has_unsafe_config(self) -> bool | None:
        """``None`` when the configuration cannot be read."""
        try:
            keys = self.unsafe_config_keys()
        except GitError as error:
            logger.warning("git config could not be read: %s", error)
            return None
        if keys:
            logger.warning("repository configuration can run commands: %s", keys)
        return bool(keys)

    def _dirty_paths_with_app_excludes(self) -> list[str]:
        tmp_dir = self._state / STATE_TMP_DIRNAME
        tmp_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=ADOPTION_EXCLUDE_PREFIX, dir=tmp_dir)
        try:
            with os.fdopen(fd, "w", encoding=UTF8) as handle:
                handle.write("".join(f"{line}\n" for line in self.exclude_entries()))
            result = self._git_ok(
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
                config=[f"core.excludesFile={name}"],
            )
        finally:
            Path(name).unlink(missing_ok=True)
        return _parse_porcelain(result.stdout)

    # --- state ------------------------------------------------------------------------

    def status(self) -> GitStatusInfo:
        """Read-only status; never waits for ``index.lock`` and never fetches."""
        with self._queue:
            state = self._current_state(wait_for_lock=False)
            if state in ("unsupported_layout", "unsafe_config"):
                return GitStatusInfo(state, None, None, 0, [], None, None)
            dirty = self._git_ok("status", "--porcelain=v1", "-z").stdout
            remotes = self._git_ok("remote").stdout.decode(UTF8, errors="replace")
            upstream = self._text(
                "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"
            )
            ahead = None
            if upstream is not None:
                count = self._text("rev-list", "--count", "@{upstream}..HEAD", "--")
                ahead = int(count) if count is not None else None
            return GitStatusInfo(
                state=state,
                branch=self._text("symbolic-ref", "--short", "-q", "HEAD"),
                head=self._head(),
                dirty_files=len(_parse_porcelain(dirty)),
                remotes=remotes.split(),
                upstream=upstream,
                ahead=ahead,
            )

    def _current_state(self, *, wait_for_lock: bool) -> GitState:
        if self.layout() != "directory":
            return "unsupported_layout"
        if not self._vault_is_toplevel():
            return "unsupported_layout"
        unsafe = self._has_unsafe_config()
        if unsafe is None:
            return "unsupported_layout"
        if unsafe:
            return "unsafe_config"
        if any((self._git_dir / marker).exists() for marker in OPERATION_MARKERS):
            return "operation_in_progress"
        if self._git("symbolic-ref", "-q", "HEAD").returncode != 0:
            return "detached_head"
        if wait_for_lock:
            return "ok" if self._await_index_lock() else "locked"
        return "locked" if (self._git_dir / INDEX_LOCK_NAME).exists() else "ok"

    def _vault_is_toplevel(self) -> bool:
        """The repository git finds from the vault is the vault's own."""
        toplevel = self._text("rev-parse", "--show-toplevel")
        if toplevel is None:
            return False
        try:
            return os.path.samefile(toplevel, self._vault)
        except OSError:
            return False

    def _require_ok_state(self) -> None:
        state = self._current_state(wait_for_lock=True)
        if state != "ok":
            raise GitStateError(state, str(self._vault))

    def _await_index_lock(self) -> bool:
        """Wait for ``index.lock`` to go; remove it when stale. True when free.

        Every app git call holds the Git queue, so while this runs no git
        process started by the app can own the lock.
        """
        lock = self._git_dir / INDEX_LOCK_NAME
        for attempt in range(self._lock_wait_attempts + 1):
            if not lock.exists() or self._remove_stale_lock(lock):
                return True
            if attempt < self._lock_wait_attempts:
                time.sleep(self._lock_wait_interval_s)
        return False

    def _remove_stale_lock(self, lock: Path) -> bool:
        try:
            modified = lock.stat().st_mtime
        except FileNotFoundError:
            return True
        age_s = now_local().timestamp() - modified
        if age_s <= self._stale_lock_age_s:
            return False
        lock.unlink(missing_ok=True)
        logger.warning("removed stale git index.lock (%.0f s old)", age_s)
        if self._audit_hook is not None:
            self._audit_hook(
                "stale_lock_removed",
                {"path": f"{GIT_DIRNAME}/{INDEX_LOCK_NAME}", "age_s": round(age_s)},
            )
        return True

    def _head(self) -> str | None:
        return self._text("rev-parse", "-q", "--verify", "HEAD")

    def _require_head(self) -> str:
        head = self._head()
        if head is None:
            raise GitError("no_head", str(self._vault))
        return head

    def _staged_paths(self) -> list[str]:
        raw = self._git_ok("diff", "--cached", "--name-only", "-z", "--no-renames")
        return [_decode_path(token) for token in _nul_tokens(raw.stdout)]

    # --- commits ----------------------------------------------------------------------

    def snapshot(self, action: str) -> SnapshotInfo | None:
        """``[agent-snapshot] <action>`` of the whole tree when it has changes."""
        subject = PREFIX_AGENT_SNAPSHOT + clean_action(action)
        with self._queue:
            try:
                sha = self._commit_whole_tree(lambda _count: subject)
                return None if sha is None else self._snapshot_info(sha)
            except GitError as error:
                raise SnapshotFailedError(error.code) from error

    def commit_batch(
        self,
        *,
        batch_id: str,
        action: str,
        origin: str,
        origin_detail: str,
        paths: Sequence[str],
        snapshot_sha: str | None = None,
        excluded_count: int = 0,
    ) -> BatchCommitResult:
        """``[agent] <action> (batch <id>)`` holding only the batch's tracked paths.

        ``origin`` is the ``WriteOrigin`` value as a string. ``paths`` are the
        disk-relative paths the batch wrote whose content is still the batch's;
        ``excluded_count`` is how many the caller left out because a person
        saved them after the batch wrote (``Lsb-Excluded``).
        """
        kept, git_excluded = self.split_git_excluded(paths)
        if not kept:
            return BatchCommitResult(commit=None, paths=[], git_excluded=git_excluded)
        subject = f"{PREFIX_AGENT}{clean_action(action)} (batch {batch_id})"
        trailers = [
            (TRAILER_BATCH, batch_id),
            (TRAILER_ORIGIN, origin),
            (TRAILER_ORIGIN_DETAIL, origin_detail),
            (TRAILER_SNAPSHOT, snapshot_sha or NO_SNAPSHOT),
            (TRAILER_EXCLUDED, str(excluded_count)),
        ]
        with self._queue:
            try:
                sha, committed, ignored = self._commit_paths(kept, subject, trailers)
            except GitError as error:
                raise BatchCommitFailedError(error.code) from error
        return BatchCommitResult(
            commit=sha, paths=committed, git_excluded=[*git_excluded, *ignored]
        )

    def snapshot_paths(self, paths: Sequence[str], action: str) -> SnapshotInfo | None:
        """``[agent-snapshot] <action>`` of only those ``paths`` that differ from HEAD.

        Called by an open non-human batch before it writes a path a person
        changed since the batch's snapshot, so the person's bytes become the
        parent of the ``[agent]`` commit (02 7.3). Call it inside the batch mutex.
        """
        kept, _ = self.split_git_excluded(paths)
        if not kept:
            return None
        subject = PREFIX_AGENT_SNAPSHOT + clean_action(action)
        with self._queue:
            try:
                changed = self._differ_from_head(kept)
                if not changed:
                    return None
                sha, _, _ = self._commit_paths(changed, subject, ())
                return None if sha is None else self._snapshot_info(sha)
            except GitError as error:
                raise SnapshotFailedError(error.code) from error

    def _differ_from_head(self, paths: Sequence[str]) -> list[str]:
        """Paths whose file (or its absence) is not what HEAD holds."""
        object_format = self._object_format()
        query = "".join(f"HEAD:{path}\n" for path in paths).encode(
            UTF8, "surrogateescape"
        )
        raw = self._git_ok("cat-file", "--batch-check", stdin=query).stdout
        lines = raw.decode(UTF8, errors="replace").splitlines()
        changed: list[str] = []
        for path, line in zip(paths, lines, strict=False):
            found = _BLOB_CHECK_LINE.fullmatch(line)
            in_head = found.group(1) if found is not None else None
            if self._worktree_blob(path, object_format) != in_head:
                changed.append(path)
        return changed

    def _object_format(self) -> str:
        """``sha1`` or ``sha256``; fixed when the repository was created."""
        if self._object_format_name is None:
            name = self._text("rev-parse", "--show-object-format")
            if name is None:
                return DEFAULT_OBJECT_FORMAT
            self._object_format_name = name
        return self._object_format_name

    def commit_human_edits(self) -> SnapshotInfo | None:
        """``[human] edits (<n> files)`` of the whole tree; ``None`` when clean."""
        with self._queue:
            sha = self._commit_whole_tree(
                lambda count: f"{PREFIX_HUMAN}edits ({count} files)"
            )
            with self._timer_lock:
                self._human_pending = False
            return None if sha is None else self._snapshot_info(sha)

    def _commit_whole_tree(self, subject_for: Callable[[int], str]) -> str | None:
        self._require_ok_state()
        dirty = self._git_ok("status", "--porcelain=v1", "-z", "--untracked-files=all")
        if not _parse_porcelain(dirty.stdout):
            return None
        self._git_ok("add", "-A", "--", ".", write=True)
        staged = self._staged_paths()
        if not staged:
            return None
        self._git_ok(
            "commit",
            "-q",
            "--no-verify",
            "-m",
            subject_for(len(staged)),
            write=True,
            commit_time=True,
        )
        return self._require_head()

    def _commit_paths(
        self, paths: Sequence[str], subject: str, trailers: Sequence[tuple[str, str]]
    ) -> tuple[str | None, list[str], list[str]]:
        """Commit ``paths`` only; returns (sha, committed, ignored by the user).

        Paths the user's own ignore rules match are left out before ``add``:
        one ignored path would fail the whole ``add`` (writer-rollback-2).
        """
        self._require_ok_state()
        ignored_entries = self._ignored_entries()
        ignored = [path for path in paths if _is_ignored(path, ignored_entries)]
        candidates = [path for path in paths if path not in ignored]
        if not candidates:
            return None, [], ignored
        pathspec_args = ("--pathspec-from-file=-", "--pathspec-file-nul")
        self._git_ok(
            "add", "-A", *pathspec_args, stdin=_pathspec_stdin(candidates), write=True
        )
        staged = {_nfc(path) for path in self._staged_paths()}
        changed = [path for path in candidates if _nfc(path) in staged]
        if not changed:
            return None, [], ignored
        message = ["-m", subject]
        if trailers:
            message += ["-m", _trailer_block(trailers)]
        self._git_ok(
            "commit",
            "-q",
            "--no-verify",
            "--only",
            *pathspec_args,
            *message,
            stdin=_pathspec_stdin(changed),
            write=True,
            commit_time=True,
        )
        return self._require_head(), changed, ignored

    def _ignored_entries(self) -> list[str]:
        """What the repository's ignore rules match now, from one whole-tree status.

        ``check-ignore`` does not work under ``GIT_LITERAL_PATHSPECS`` and
        ``status`` takes no ``--pathspec-from-file``, hence the whole tree.
        """
        raw = self._git_ok(
            "status",
            "--porcelain=v1",
            "-z",
            "--ignored=matching",
            "--untracked-files=all",
        ).stdout
        return _parse_ignored(raw)

    # --- human idle timer ------------------------------------------------------------

    @property
    def human_edits_pending(self) -> bool:
        with self._timer_lock:
            return self._human_pending

    def record_human_edit(self) -> None:
        """Restart the idle timer after a ``human_edit`` write."""
        with self._timer_lock:
            self._human_pending = True
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self._human_idle_seconds, self._human_idle)
            self._timer.daemon = True
            self._timer.start()

    def cancel_idle_timer(self) -> None:
        with self._timer_lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def shutdown(self) -> SnapshotInfo | None:
        """Stop the timer and make the final ``[human]`` commit."""
        self.cancel_idle_timer()
        return self.commit_human_edits()

    def _human_idle(self) -> None:
        with self._timer_lock:
            self._timer = None
        action = self._on_human_idle or self.commit_human_edits
        try:
            action()
        except Exception:  # the timer thread has no caller to report to
            logger.exception("deferred [human] commit failed")

    # --- listing and diffs -----------------------------------------------------------

    def list_snapshots(
        self, limit: int = DEFAULT_SNAPSHOT_LIMIT, *, kind: str | None = None
    ) -> list[SnapshotInfo]:
        """Newest first; ``kind`` filters by commit kind."""
        if limit <= 0:
            return []
        with self._queue:
            if self.layout() != "directory" or self._head() is None:
                return []
            reverted_batches: set[str] = set()
            selected: list[tuple[_LogRecord, bool]] = []
            for record in self._iter_log():
                if record.kind == "rollback" and record.reverts:
                    reverted_batches.add(record.reverts)
                if kind is not None and record.kind != kind:
                    continue
                rolled_back = record.kind == "agent" and (
                    record.batch_id in reverted_batches
                )
                selected.append((record, rolled_back))
                if len(selected) >= limit:
                    break
            counts = self._files_changed([record.sha for record, _ in selected])
            return [
                self._to_info(record, counts.get(record.sha, 0), rolled_back)
                for record, rolled_back in selected
            ]

    def changed_files(self, sha: str) -> list[FileChange]:
        with self._queue:
            commit = self._resolve_commit(sha)
            raw = self._git_ok(
                "diff-tree",
                "--root",
                "-r",
                "--no-renames",
                "--no-commit-id",
                "--name-status",
                "-z",
                commit,
            ).stdout
        tokens = _nul_tokens(raw)
        return [
            FileChange(path=_decode_path(path), status=_change_status(code.decode()))
            for code, path in zip(tokens[0::2], tokens[1::2], strict=False)
        ]

    def patch(self, sha: str, path: str) -> str:
        """Unified diff of ``path`` in commit ``sha`` with three lines of context."""
        with self._queue:
            commit = self._resolve_commit(sha)
            result = self._git_ok(
                "show",
                "--format=",
                "--patch",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "-U3",
                "--root",
                commit,
                "--",
                path,
            )
        return result.stdout.decode(UTF8, errors="replace")

    def _resolve_commit(self, sha: str) -> str:
        if not _SHA_PATTERN.fullmatch(sha) or self.layout() != "directory":
            raise SnapshotNotFoundError(sha)
        full = self._text("rev-parse", "-q", "--verify", f"{sha}^{{commit}}")
        if full is None:
            raise SnapshotNotFoundError(sha)
        return full

    def _iter_log(self) -> Iterator[_LogRecord]:
        skip = 0
        while True:
            raw = self._git_ok(
                "log",
                f"--skip={skip}",
                f"-n{LOG_PAGE_SIZE}",
                f"--format={LOG_FORMAT}",
                "HEAD",
                "--",
            ).stdout
            records = _parse_log(raw)
            yield from records
            if len(records) < LOG_PAGE_SIZE:
                return
            skip += LOG_PAGE_SIZE

    def _files_changed(self, shas: Sequence[str]) -> dict[str, int]:
        if not shas:
            return {}
        raw = self._git_ok(
            "diff-tree",
            "--stdin",
            "--always",
            "--root",
            "-r",
            "--no-renames",
            "--raw",
            "--no-abbrev",
            "-z",
            stdin="".join(f"{sha}\n" for sha in shas).encode(UTF8),
        ).stdout
        counts: dict[str, int] = {}
        current: str | None = None
        tokens = iter(_nul_tokens(raw))
        for token in tokens:
            if token.startswith(RAW_ENTRY_PREFIX):
                next(tokens, None)  # the path of this entry
                if current is not None:
                    counts[current] += 1
            else:
                current = token.decode(UTF8).strip()
                counts[current] = 0
        return counts

    def _snapshot_info(self, sha: str) -> SnapshotInfo:
        raw = self._git_ok("log", "-n1", f"--format={LOG_FORMAT}", sha, "--").stdout
        [record] = _parse_log(raw)
        return self._to_info(record, self._files_changed([sha]).get(sha, 0), False)

    @staticmethod
    def _to_info(
        record: _LogRecord, files_changed: int, rolled_back: bool
    ) -> SnapshotInfo:
        return SnapshotInfo(
            sha=record.sha,
            committed_at=record.committed_at,
            subject=record.subject,
            kind=record.kind,
            batch_id=record.batch_id,
            origin_detail=record.origin_detail,
            files_changed=files_changed,
            reverts=record.reverts,
            rolled_back=rolled_back,
        )

    # --- rollback ---------------------------------------------------------------------

    def rollback_preview(self, batch_id: str) -> RollbackResult:
        """Classify the batch's paths as ``rollback`` would, writing nothing."""
        with self._queue:
            record = self._find_rollback_target(batch_id)
            plan = self._plan_rollback(record.sha)
        return RollbackResult(
            batch_id=batch_id,
            commit=None,
            reverted=[change.path for change in plan.revert],
            skipped=plan.skipped,
            conflicts=plan.conflicts,
        )

    def rollback(
        self,
        batch_id: str,
        *,
        rollback_batch_id: str | None = None,
        restorable: Collection[str] | None = None,
    ) -> RollbackResult:
        """Undo one ``[agent]`` batch with a new ``[rollback]`` commit (docs 02 7.4).

        Files changed after the batch are left alone and reported as conflicts;
        files the batch created go to ``.trash/``. The restored paths get a
        rollback hold. Call it inside the writer's batch mutex. ``restorable``
        is the set of NFC paths the caller authorized; a re-planned revert of
        any other path is left alone as ``modified_after_batch``.
        """
        with self._queue:
            record = self._find_rollback_target(batch_id)
            own_batch_id = rollback_batch_id or new_batch_id()
            self.snapshot(f"rollback {batch_id}")
            plan = self._plan_rollback(record.sha)
            if restorable is not None:
                plan = _limit_plan(plan, restorable)
            for change in plan.revert:
                self._revert_change(change)
            reverted = [change.path for change in plan.revert]
            self.holds.add(reverted, batch_id)
            commit = self._commit_rollback(
                record, own_batch_id, reverted, len(plan.conflicts)
            )
        return RollbackResult(
            batch_id=batch_id,
            commit=commit,
            reverted=reverted,
            skipped=plan.skipped,
            conflicts=plan.conflicts,
        )

    def is_held(self, path: str) -> bool:
        return self.holds.is_held(path)

    def release_hold(self, path: str) -> bool:
        return self.holds.release(path)

    def _find_rollback_target(self, batch_id: str) -> _LogRecord:
        if self.layout() != "directory" or self._head() is None:
            raise RollbackNotApplicableError(batch_id, "batch_not_found")
        for record in self._iter_log():
            if record.kind == "rollback" and record.reverts == batch_id:
                raise RollbackNotApplicableError(batch_id, "already_rolled_back")
            if record.kind == "agent" and record.batch_id == batch_id:
                return record
        raise RollbackNotApplicableError(batch_id, "batch_not_found")

    def _plan_rollback(self, sha: str) -> _RollbackPlan:
        raw = self._git_ok(
            "diff-tree",
            "--root",
            "-r",
            "--no-renames",
            "--no-commit-id",
            "--raw",
            "--no-abbrev",
            "-z",
            sha,
        ).stdout
        object_format = self._object_format()
        plan = _RollbackPlan(revert=[], skipped=[], conflicts=[])
        for change in _parse_raw_diff(raw):
            current = self._worktree_blob(change.path, object_format)
            self._classify(change, current, plan)
        return plan

    @staticmethod
    def _classify(
        change: _TreeChange, current: str | None, plan: _RollbackPlan
    ) -> None:
        def skip(reason: RollbackReason) -> None:
            plan.skipped.append(RollbackIssue(change.path, reason))

        def conflict(reason: RollbackReason) -> None:
            plan.conflicts.append(RollbackIssue(change.path, reason))

        if change.status == "A":
            if current is None:
                skip("already_gone")
            elif current == change.new_blob:
                plan.revert.append(change)
            else:
                conflict("modified_after_batch")
        elif change.status == "M":
            if current is None:
                conflict("missing")
            elif current == change.new_blob:
                plan.revert.append(change)
            elif current == change.old_blob:
                skip("already_reverted")
            else:
                conflict("modified_after_batch")
        else:
            conflict("unsupported_change")

    def _worktree_blob(self, path: str, object_format: str) -> str | None:
        """Blob id of the file as ``hash-object --no-filters`` computes it."""
        target = self._vault / path
        try:
            info = os.lstat(target)
        except (FileNotFoundError, NotADirectoryError):
            return None
        if not stat.S_ISREG(info.st_mode) or self._has_symlinked_parent(path):
            return NOT_A_BLOB
        data = target.read_bytes()
        digest = hashlib.new(object_format)
        digest.update(b"blob %d\0" % len(data))
        digest.update(data)
        return digest.hexdigest()

    def _has_symlinked_parent(self, path: str) -> bool:
        """A folder on the way to ``path`` is a symlink (it may leave the vault)."""
        current = self._vault
        for part in Path(path).parts[:-1]:
            current = current / part
            try:
                if stat.S_ISLNK(os.lstat(current).st_mode):
                    return True
            except OSError:
                return True
        return False

    def _revert_change(self, change: _TreeChange) -> None:
        if change.status == "A":
            self._move_to_trash(change.path)
            return
        data = self._git_ok("cat-file", "blob", change.old_blob).stdout
        atomic_replace(self._vault / change.path, data)

    def _move_to_trash(self, path: str) -> Path:
        return move_to_trash(self._vault, self._vault / path)

    def _commit_rollback(
        self,
        record: _LogRecord,
        own_batch_id: str,
        reverted: Sequence[str],
        conflict_count: int,
    ) -> str | None:
        paths, _ = self.split_git_excluded(reverted)
        if not paths:
            return None
        subject = (
            f"{PREFIX_ROLLBACK}{clean_action(_action_of(record.subject))}"
            f" (batch {record.batch_id})"
        )
        trailers = [
            (TRAILER_BATCH, own_batch_id),
            (TRAILER_REVERTS, record.batch_id or ""),
            (TRAILER_CONFLICTS, str(conflict_count)),
        ]
        try:
            sha, _, _ = self._commit_paths(paths, subject, trailers)
        except GitError as error:
            raise BatchCommitFailedError(error.code) from error
        return sha


def _limit_plan(plan: _RollbackPlan, restorable: Collection[str]) -> _RollbackPlan:
    """Keep only the reverts the caller authorized; the rest become conflicts."""
    allowed = {_nfc(path) for path in restorable}
    kept = [change for change in plan.revert if _nfc(change.path) in allowed]
    refused = [
        RollbackIssue(change.path, "modified_after_batch")
        for change in plan.revert
        if _nfc(change.path) not in allowed
    ]
    return _RollbackPlan(
        revert=kept, skipped=plan.skipped, conflicts=[*plan.conflicts, *refused]
    )
