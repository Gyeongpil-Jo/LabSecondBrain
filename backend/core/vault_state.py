"""Vault state, the state volume and first run (docs 02 chapter 8, chapter 4).

Owns the vault's ``.labsb/`` state files (``vault.yaml`` and ``pending/``), the
state volume layout (``app.sqlite`` with ``user_version`` migrations, the
instance lock, ``tmp/``, ``home/``), the start-up evaluation that yields a
``VaultStatus``, seeding an empty vault from the seed folder of the sample set
(``SEED_SAMPLE_SET``: ``sample_vault_md/`` or ``sample_vault/``), and adopting
an existing folder.

With ``vault_writer.py`` and ``git_manager.py`` this is one of the three modules
allowed to write inside the vault (D-03). Every such write sits in a function
whose name says so: ``write_vault_yaml``, ``copy_seed_vault`` and the
``PendingStore`` methods ``put``, ``dismiss`` and ``remove``.
``.labsb/rollback_holds.json`` is written by ``git_manager.RollbackHoldStore``.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import threading
import unicodedata
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from types import TracebackType
from typing import IO, Final, Literal, Protocol, get_args

import yaml

from backend.core.clock import now_local
from backend.core.git_manager import (
    AdoptionCheck,
    GitAdoptionError,
    GitError,
    GitSnapshotManager,
    GitState,
    GitStatusInfo,
    RepositoryLayout,
    atomic_replace,
)
from backend.core.note_file import NoteEncodingError, decode_note, parse_note

logger = logging.getLogger(__name__)

VaultCondition = Literal["initialized", "adoption_required", "unavailable", "read_only"]
IndexState = Literal["building", "ready"]
AuditState = Literal["ok", "degraded"]
PolicyState = Literal["ok", "error"]
WatchMode = Literal["auto", "poll"]
Bootstrap = Literal["seeded", "empty", "adopted"]
PendingReason = Literal["stamp_missing", "body_edited"]
ADOPTION_UNSAFE_GIT_CONFIG: Final = "adoption_unsafe_git_config"
ATTACHMENTS_ROLE: Final = "attachments"
GENERATED_ATTACHMENT_FOLDERS: Final = ("PPT_Imports", "Analysis_Plots")
"""The generated folders under every ``{attachments}`` role folder (02 7.2)."""

VAULT_FORMAT_VERSION: Final = 1
UTF8: Final = "utf-8"

LABSB_DIRNAME: Final = ".labsb"
VAULT_YAML_NAME: Final = "vault.yaml"
PENDING_DIRNAME: Final = "pending"
GIT_DIRNAME: Final = ".git"
OBSIDIAN_DIRNAME: Final = ".obsidian"
DS_STORE_NAME: Final = ".DS_Store"
MD_EXT: Final = ".md"
CANVAS_EXT: Final = ".canvas"
JSON_EXT: Final = ".json"

INDEX_DB_NAME: Final = "index.sqlite"
APP_DB_NAME: Final = "app.sqlite"
PLUGIN_TRUST_NAME: Final = "plugin_trust.json"
INSTANCE_LOCK_NAME: Final = "instance.lock"
HOME_DIRNAME: Final = "home"
HOME_CACHE_DIRNAME: Final = ".cache"
HOME_MPL_DIRNAME: Final = ".matplotlib"
LIBREOFFICE_DIRNAME: Final = "libreoffice"
CACHE_DIRNAME: Final = "cache"
TMP_DIRNAME: Final = "tmp"
APP_DB_BACKUP_ID_CHARS: Final = 8
APP_DB_SIDECAR_SUFFIXES: Final = ("-wal", "-shm")

PENDING_ID_CHARS: Final = 16
DIRTY_PATHS_LIMIT: Final = 200
LARGEST_FILES_LIMIT: Final = 5
NEW_FILE_MODE: Final = 0o644

# Files the app excludes from Git besides the exclude-block folders (02 7.2).
APP_EXCLUDED_NAME_PATTERNS: Final = (
    re.compile(r"(?:^|/)\.DS_Store$"),
    re.compile(r"(?:^|/)\.lsb-[^/]*\.tmp$"),
    re.compile(r"^\.obsidian/workspace[^/]*\.json$"),
)
_PENDING_ID = re.compile(r"^[0-9a-f]{16}$")


# --- app.sqlite schema (docs 03 3.2 and 8.1, docs 04 3.5) -------------------------

_MIGRATION_1: Final = """
CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
CREATE TABLE notifications (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  severity TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('open', 'resolved', 'dismissed')),
  path TEXT,
  params_json TEXT NOT NULL,
  action_json TEXT,
  dedupe_key TEXT NOT NULL,
  count INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  closed_at TEXT
) STRICT;
CREATE INDEX notifications_dedupe ON notifications(dedupe_key, state);
CREATE INDEX notifications_state ON notifications(state, updated_at);
CREATE TABLE assistant_conversations (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE assistant_turns (
  conversation_id TEXT NOT NULL
    REFERENCES assistant_conversations(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  question TEXT NOT NULL,
  user_content_json TEXT NOT NULL,
  assistant_content_json TEXT NOT NULL,
  display_json TEXT NOT NULL,
  stop_reason TEXT NOT NULL,
  usage_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (conversation_id, seq)
) STRICT;
CREATE TABLE analysis_runs (
  id TEXT PRIMARY KEY,
  note_path TEXT NOT NULL,
  plugin_id TEXT,
  plugin_sha256 TEXT,
  params_sha256 TEXT,
  data_path TEXT,
  data_signature TEXT,
  data_sha256 TEXT,
  origin TEXT NOT NULL,
  started_at TEXT NOT NULL,
  duration_ms INTEGER,
  outcome TEXT NOT NULL CHECK (outcome IN ('written', 'rejected', 'failed', 'stale')),
  error_code TEXT,
  quality TEXT,
  quality_reasons_json TEXT,
  fields_json TEXT,
  plots_json TEXT,
  batch_id TEXT,
  log_tail TEXT
) STRICT;
CREATE INDEX analysis_runs_note ON analysis_runs(note_path, started_at);
"""

APP_DB_MIGRATIONS: Final[tuple[str, ...]] = (_MIGRATION_1,)
"""Step ``n`` (1-based) brings ``PRAGMA user_version`` from ``n - 1`` to ``n``."""
APP_DB_VERSION: Final = len(APP_DB_MIGRATIONS)
_VAULT_ID_KEY: Final = "vault_id"


# --- errors -----------------------------------------------------------------------


class VaultStateError(Exception):
    """Base class of this module's errors; ``code`` is a stable string."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


class VaultAdoptionError(VaultStateError):
    """``vault_not_adoptable``, ``adoption_dirty_worktree`` (docs 02 8.3) or
    ``adoption_unsafe_git_config`` (the repository's own configuration can run
    commands; ``keys`` names the settings)."""

    def __init__(
        self, code: str, paths: Sequence[str] = (), *, keys: Sequence[str] = ()
    ) -> None:
        if keys:
            message = ", ".join(keys)
        else:
            message = f"{len(paths)} paths" if paths else ""
        super().__init__(code, message)
        self.paths = list(paths)
        self.keys = list(keys)


class AttachmentRoles(Protocol):
    """``ProfileRegistry.role_paths``: the role folders of every installed profile."""

    def role_paths(self, role: str) -> list[str]: ...


def generated_attachment_folders(attachment_roots: Iterable[str]) -> list[str]:
    """``<root>/PPT_Imports/`` and ``<root>/Analysis_Plots/`` for every root."""
    return [
        f"{root.strip('/')}/{folder}/"
        for root in attachment_roots
        for folder in GENERATED_ATTACHMENT_FOLDERS
    ]


class InstanceLockedError(VaultStateError):
    """Another process holds ``<STATE_PATH>/instance.lock``."""

    def __init__(self, path: Path) -> None:
        super().__init__("instance_locked", str(path))
        self.path = path


class AppDatabaseError(VaultStateError):
    """``app.sqlite`` cannot be brought to this app's schema."""


class VaultConfigError(VaultStateError):
    """``vault.yaml`` is missing a valid value (code ``vault_yaml_invalid``)."""

    def __init__(self, message: str) -> None:
        super().__init__("vault_yaml_invalid", message)


class PendingNotFoundError(VaultStateError):
    def __init__(self, pending_id: str) -> None:
        super().__init__("pending_not_found", pending_id)
        self.pending_id = pending_id


# --- small helpers ----------------------------------------------------------------


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _timestamp() -> str:
    return now_local().isoformat(timespec="seconds")


def _clean_profile_id(profile_id: str | None) -> str | None:
    if profile_id is None:
        return None
    cleaned = profile_id.strip()
    return cleaned or None


def _labsb_dir(vault: Path) -> Path:
    return vault / LABSB_DIRNAME


def vault_yaml_path(vault: Path) -> Path:
    return _labsb_dir(vault) / VAULT_YAML_NAME


# --- vault.yaml (docs 02 8.1) -----------------------------------------------------


@dataclass(frozen=True)
class VaultConfig:
    format_version: int
    vault_id: str
    created_at: str
    bootstrap: Bootstrap
    active_profile: str | None
    track_generated_attachments: bool = False


def _require_str(mapping: Mapping[str, object], key: str) -> str:
    value = mapping.get(key)
    if hasattr(value, "isoformat"):
        return str(value.isoformat())  # an unquoted timestamp written by hand
    if not isinstance(value, str) or not value.strip():
        raise VaultConfigError(f"{key} must be a non-empty string")
    return value


def _read_format_version(mapping: Mapping[str, object]) -> int:
    value = mapping.get("format_version")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise VaultConfigError("format_version must be a positive integer")
    return value


def _read_bootstrap(mapping: Mapping[str, object]) -> Bootstrap:
    value = mapping.get("bootstrap")
    for allowed in get_args(Bootstrap):
        if value == allowed:
            return allowed
    raise VaultConfigError(f"bootstrap must be one of {get_args(Bootstrap)}")


def _read_active_profile(mapping: Mapping[str, object]) -> str | None:
    value = mapping.get("active_profile")
    if value is None:
        return None
    if not isinstance(value, str):
        raise VaultConfigError("active_profile must be a string or null")
    return _clean_profile_id(value)


def _read_track_attachments(mapping: Mapping[str, object]) -> bool:
    git_block = mapping.get("git")
    if git_block is None:
        return False
    if not isinstance(git_block, Mapping):
        raise VaultConfigError("git must be a mapping")
    value = git_block.get("track_generated_attachments", False)
    if not isinstance(value, bool):
        raise VaultConfigError("git.track_generated_attachments must be a boolean")
    return value


def parse_vault_config(mapping: Mapping[str, object]) -> VaultConfig:
    """Validate a loaded ``vault.yaml`` mapping (unknown keys are ignored)."""
    return VaultConfig(
        format_version=_read_format_version(mapping),
        vault_id=_require_str(mapping, "vault_id"),
        created_at=_require_str(mapping, "created_at"),
        bootstrap=_read_bootstrap(mapping),
        active_profile=_read_active_profile(mapping),
        track_generated_attachments=_read_track_attachments(mapping),
    )


def load_vault_yaml(vault: Path) -> dict[str, object]:
    """Read ``.labsb/vault.yaml`` as a mapping; ``VaultConfigError`` when broken.

    ``FileNotFoundError`` and other ``OSError`` pass through unchanged.
    """
    text = vault_yaml_path(vault).read_text(encoding=UTF8)
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise VaultConfigError(f"YAML syntax: {error}") from None
    if not isinstance(loaded, dict):
        raise VaultConfigError("top level must be a mapping")
    return loaded


def read_vault_config(vault: Path) -> VaultConfig:
    return parse_vault_config(load_vault_yaml(vault))


def render_vault_yaml(mapping: Mapping[str, object]) -> str:
    return yaml.safe_dump(
        dict(mapping), sort_keys=False, allow_unicode=True, default_flow_style=False
    )


def new_vault_mapping(
    bootstrap: Bootstrap, active_profile: str | None
) -> dict[str, object]:
    """The ``vault.yaml`` content written on first run or adoption."""
    return {
        "format_version": VAULT_FORMAT_VERSION,
        "vault_id": str(uuid.uuid4()),
        "created_at": _timestamp(),
        "bootstrap": bootstrap,
        "active_profile": _clean_profile_id(active_profile),
        "git": {"track_generated_attachments": False},
    }


def write_vault_yaml(vault: Path, mapping: Mapping[str, object]) -> VaultConfig:
    """Validate ``mapping`` and write ``.labsb/vault.yaml`` atomically (D-03)."""
    config = parse_vault_config(mapping)
    data = render_vault_yaml(mapping).encode(UTF8)
    atomic_replace(vault_yaml_path(vault), data)
    return config


# --- seeding (docs 02 8.3, D-27) --------------------------------------------------


def _nfc_relative(path: Path, root: Path) -> Path:
    return Path(*(_nfc(part) for part in path.relative_to(root).parts))


def _write_new_file(target: Path, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(target, flags, NEW_FILE_MODE)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def copy_seed_vault(source: Path, vault: Path) -> int:
    """Copy the seed's regular files into ``vault`` under NFC names (D-03, D-27).

    Symlinks and ``.DS_Store`` are skipped; existing files are never replaced.
    Returns the number of files written.
    """
    copied = 0
    for dirpath, dirnames, filenames in os.walk(source):
        here = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not (here / d).is_symlink())
        target_dir = vault / _nfc_relative(here, source)
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(filenames):
            origin = here / name
            if name == DS_STORE_NAME or not stat.S_ISREG(os.lstat(origin).st_mode):
                continue
            _write_new_file(target_dir / _nfc(name), origin.read_bytes())
            copied += 1
    return copied


# --- state volume (docs 02 8.2) ---------------------------------------------------


@dataclass(frozen=True)
class StateLayout:
    """Paths under ``STATE_PATH``; ``prepare`` creates the folders."""

    root: Path

    @property
    def index_db(self) -> Path:
        return self.root / INDEX_DB_NAME

    @property
    def app_db(self) -> Path:
        return self.root / APP_DB_NAME

    @property
    def plugin_trust(self) -> Path:
        return self.root / PLUGIN_TRUST_NAME

    @property
    def instance_lock(self) -> Path:
        return self.root / INSTANCE_LOCK_NAME

    @property
    def home(self) -> Path:
        return self.root / HOME_DIRNAME

    @property
    def libreoffice(self) -> Path:
        return self.root / LIBREOFFICE_DIRNAME

    @property
    def cache(self) -> Path:
        return self.root / CACHE_DIRNAME

    @property
    def tmp(self) -> Path:
        return self.root / TMP_DIRNAME

    def prepare(self) -> None:
        folders = (
            self.home / HOME_CACHE_DIRNAME,
            self.home / HOME_MPL_DIRNAME,
            self.libreoffice,
            self.cache,
            self.tmp,
        )
        for folder in folders:
            folder.mkdir(parents=True, exist_ok=True)

    def clear_tmp(self) -> None:
        """Empty ``tmp/`` (done at start, while holding the instance lock)."""
        if self.tmp.is_dir():
            shutil.rmtree(self.tmp)
        self.tmp.mkdir(parents=True, exist_ok=True)


class InstanceLock:
    """``flock`` on ``instance.lock``: one app process per state folder."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle: IO[bytes] | None = None

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self) -> None:
        if self._handle is not None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self._path, "ab")  # kept open: the flock lives with it
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            raise InstanceLockedError(self._path) from None
        self._handle = handle

    def release(self) -> None:
        if self._handle is None:
            return
        fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        self._handle.close()
        self._handle = None

    def __enter__(self) -> InstanceLock:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


# --- app.sqlite (docs 02 8.2) -----------------------------------------------------


def connect_app_database(path: Path) -> sqlite3.Connection:
    """Open ``app.sqlite`` with foreign keys on (callers own the connection)."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _user_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _require_known_version(conn: sqlite3.Connection, migrations: Sequence[str]) -> int:
    current = _user_version(conn)
    if current > len(migrations):
        raise AppDatabaseError(
            "app_db_newer", f"user_version {current} > {len(migrations)}"
        )
    return current


def migrate_app_database(
    conn: sqlite3.Connection, migrations: Sequence[str] = APP_DB_MIGRATIONS
) -> int:
    """Run the steps after ``user_version`` in order, each in one transaction."""
    current = _require_known_version(conn, migrations)
    for version in range(current + 1, len(migrations) + 1):
        script = f"BEGIN;\n{migrations[version - 1]}\nPRAGMA user_version = {version};"
        try:
            conn.executescript(script + "\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    return _user_version(conn)


def _stored_vault_id(conn: sqlite3.Connection) -> str | None:
    if _user_version(conn) < 1:
        return None
    row = conn.execute(
        "SELECT value FROM app_meta WHERE key = ?", (_VAULT_ID_KEY,)
    ).fetchone()
    return str(row[0]) if row is not None else None


def _backup_name(path: Path, old_vault_id: str) -> Path:
    stem = f"{path.name}.{old_vault_id[:APP_DB_BACKUP_ID_CHARS]}"
    candidate = path.with_name(f"{stem}.bak")
    counter = 1
    while candidate.exists():
        candidate = path.with_name(f"{stem}.{counter}.bak")
        counter += 1
    return candidate


def _move_app_database_aside(path: Path, old_vault_id: str) -> Path:
    backup = _backup_name(path, old_vault_id)
    os.replace(path, backup)
    for suffix in APP_DB_SIDECAR_SUFFIXES:
        sidecar = path.with_name(path.name + suffix)
        if sidecar.exists():
            os.replace(sidecar, backup.with_name(backup.name + suffix))
    logger.warning("app.sqlite belonged to another vault; moved to %s", backup.name)
    return backup


def prepare_app_database(
    path: Path, vault_id: str, *, migrations: Sequence[str] = APP_DB_MIGRATIONS
) -> Path:
    """Migrate ``app.sqlite`` and bind it to ``vault_id`` (docs 02 8.2).

    A file whose stored ``vault_id`` differs is moved to
    ``app.sqlite.<old id, 8 chars>.bak`` and a new one is created.
    """
    if path.exists():
        conn = connect_app_database(path)
        try:
            _require_known_version(conn, migrations)
            stored = _stored_vault_id(conn)
        finally:
            conn.close()
        if stored is not None and stored != vault_id:
            _move_app_database_aside(path, stored)
    conn = connect_app_database(path)
    try:
        migrate_app_database(conn, migrations)
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO app_meta (key, value) VALUES (?, ?)",
                (_VAULT_ID_KEY, vault_id),
            )
    finally:
        conn.close()
    return path


# --- PendingStore (docs 02 chapter 4) ---------------------------------------------


@dataclass(frozen=True)
class PendingEntry:
    """Metadata of one blocked generated write (``<pending_id>.json``)."""

    id: str
    path: str
    reason: PendingReason
    created_at: str
    origin: str
    origin_detail: str
    batch_id: str | None
    action: str
    current_sha256: str | None
    new_sha256: str
    dismissed: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class PendingItem:
    entry: PendingEntry
    text: str


@dataclass(frozen=True)
class PendingPutResult:
    """``first_seen`` is false when the same ``(path, new_sha256)`` was waiting.

    Only a first-seen block gets an audit ``blocked`` record and a
    ``generated_blocked`` notification (docs 02 chapter 4).
    """

    entry: PendingEntry
    first_seen: bool


def _entry_from_json(data: object) -> PendingEntry | None:
    if not isinstance(data, dict):
        return None
    try:
        return PendingEntry(**data)
    except TypeError:
        return None


class PendingStore:
    """``.labsb/pending/``: new content of generated files a human edited.

    One entry per NFC path; its id is the first 16 hex of the path's SHA-256.
    """

    def __init__(self, vault: Path) -> None:
        self._dir = _labsb_dir(vault) / PENDING_DIRNAME
        self._lock = threading.Lock()

    @staticmethod
    def id_for(path: str) -> str:
        return _sha256_hex(_nfc(path).encode(UTF8))[:PENDING_ID_CHARS]

    def list(self) -> list[PendingEntry]:
        with self._lock:
            if not self._dir.is_dir():
                return []
            entries = [
                self._read_entry(meta.stem)
                for meta in sorted(self._dir.glob(f"*{JSON_EXT}"))
            ]
        return sorted((e for e in entries if e is not None), key=lambda e: e.path)

    def get(self, pending_id: str) -> PendingItem:
        with self._lock:
            entry = self._require_entry(pending_id)
            try:
                text = self._content_file(pending_id).read_text(encoding=UTF8)
            except FileNotFoundError:
                raise PendingNotFoundError(pending_id) from None
        return PendingItem(entry=entry, text=text)

    def get_for_path(self, path: str) -> PendingEntry | None:
        with self._lock:
            return self._read_entry(self.id_for(path))

    def put(
        self,
        path: str,
        text: str,
        *,
        reason: PendingReason,
        origin: str,
        origin_detail: str,
        batch_id: str | None,
        action: str,
        current_sha256: str | None,
    ) -> PendingPutResult:
        """Store ``text`` as the waiting new content of ``path`` (D-03 write).

        The same content again changes nothing, so a dismissal holds; newer
        content replaces the entry and clears the dismissal.
        """
        data = text.encode(UTF8)
        nfc_path = _nfc(path)
        pending_id = self.id_for(nfc_path)
        new_sha256 = _sha256_hex(data)
        with self._lock:
            existing = self._read_entry(pending_id)
            if existing is not None and existing.new_sha256 == new_sha256:
                return PendingPutResult(entry=existing, first_seen=False)
            entry = PendingEntry(
                id=pending_id,
                path=nfc_path,
                reason=reason,
                created_at=_timestamp(),
                origin=origin,
                origin_detail=origin_detail,
                batch_id=batch_id,
                action=action,
                current_sha256=current_sha256,
                new_sha256=new_sha256,
                dismissed=False,
            )
            atomic_replace(self._content_file(pending_id), data)
            self._write_entry(entry)
        return PendingPutResult(entry=entry, first_seen=True)

    def dismiss(self, pending_id: str) -> PendingEntry:
        """ "Keep mine": mark the entry so the same content is not offered again."""
        with self._lock:
            entry = replace(self._require_entry(pending_id), dismissed=True)
            self._write_entry(entry)
        return entry

    def remove(self, pending_id: str) -> None:
        """Delete the entry after its content was adopted (``adopt_pending``)."""
        with self._lock:
            self._require_entry(pending_id)
            for path in (self._meta_file(pending_id), self._content_file(pending_id)):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(path)  # called here so D-03's audit hook sees this module

    def _meta_file(self, pending_id: str) -> Path:
        return self._dir / f"{pending_id}{JSON_EXT}"

    def _content_file(self, pending_id: str) -> Path:
        return self._dir / f"{pending_id}{MD_EXT}"

    def _read_entry(self, pending_id: str) -> PendingEntry | None:
        if not _PENDING_ID.match(pending_id):
            return None
        try:
            raw = self._meta_file(pending_id).read_text(encoding=UTF8)
        except FileNotFoundError:
            return None
        try:
            return _entry_from_json(json.loads(raw))
        except ValueError:
            logger.warning("pending entry %s is unreadable", pending_id)
            return None

    def _require_entry(self, pending_id: str) -> PendingEntry:
        entry = self._read_entry(pending_id)
        if entry is None:
            raise PendingNotFoundError(pending_id)
        return entry

    def _write_entry(self, entry: PendingEntry) -> None:
        payload = json.dumps(entry.to_dict(), ensure_ascii=False, indent=2) + "\n"
        atomic_replace(self._meta_file(entry.id), payload.encode(UTF8))


# --- status and adoption preview (docs 02 8.3) ------------------------------------


@dataclass(frozen=True)
class VaultStatus:
    """Status summary (docs 02 8.3); ``05`` 3.1 sends these fields.

    ``reason`` says why the vault is ``unavailable`` or ``read_only``.
    ``index``, ``audit`` and ``policy`` are owned by the indexer, the audit log
    and the policy loader; callers pass their values to ``VaultState.status``.
    """

    vault: VaultCondition
    git: GitState
    index: IndexState = "building"
    audit: AuditState = "ok"
    policy: PolicyState = "ok"
    watch_mode: WatchMode = "auto"
    reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class FileSize:
    path: str
    bytes: int


@dataclass(frozen=True)
class AdoptionPreview:
    """What adopting the folder would do (docs 02 8.3).

    ``dirty_count`` and ``dirty_paths`` come from the same ``status`` call as
    the adoption check; ``initial_commit_*`` are set only when there is no
    ``.git`` and the first commit would add the files.
    """

    md_count: int
    canvas_count: int
    git_layout: RepositoryLayout
    git_branch: str | None
    dirty_count: int | None
    dirty_paths: list[str]
    adoptable: bool
    has_obsidian: bool
    initial_commit_files: int | None
    initial_commit_bytes: int | None
    largest_files: list[FileSize]
    nfd_names: int
    symlinks: int
    frontmatter_errors: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class _FolderScan:
    md_count: int = 0
    canvas_count: int = 0
    nfd_names: int = 0
    symlinks: int = 0
    frontmatter_errors: int = 0
    commit_files: list[FileSize] = field(default_factory=list)


def _is_dot_path(rel: str) -> bool:
    return any(part.startswith(".") for part in rel.split("/"))


def _has_frontmatter_error(path: Path) -> bool:
    try:
        text = decode_note(path.read_bytes())
    except NoteEncodingError:
        return True
    return parse_note(text).fm_state == "error"


class VaultState:
    """The vault's ``.labsb/`` state, the state volume and the first run.

    Call ``start()`` once at start-up (it takes the instance lock) and
    ``close()`` at shutdown. ``set_active_profile`` is the ``persist_active``
    callback of ``ProfileRegistry``; ``active_profile()`` gives the stored id
    to pass as its ``active_profile``.
    """

    def __init__(
        self,
        vault_path: Path,
        state_path: Path,
        *,
        git: GitSnapshotManager,
        sample_vault_path: Path | None = None,
        seed_foreign_profiles: Sequence[str] = (),
        seed_sample_vault: bool = True,
        initial_profile: str | None = None,
        generated_attachment_folders: Sequence[str] = (),
        watch_mode: WatchMode = "auto",
    ) -> None:
        self._vault = Path(os.path.realpath(vault_path))
        self.layout = StateLayout(Path(state_path))
        self._git = git
        self._sample = sample_vault_path
        self._seed_foreign_profiles = frozenset(seed_foreign_profiles)
        self._seed = seed_sample_vault
        self._initial_profile = _clean_profile_id(initial_profile)
        self._attachment_folders = list(generated_attachment_folders)
        self._watch_mode: WatchMode = watch_mode
        self._instance_lock = InstanceLock(self.layout.instance_lock)
        self._lock = threading.RLock()
        self._condition: VaultCondition = "unavailable"
        self._reason: str | None = "not_started"
        self._config: VaultConfig | None = None
        self.pending = PendingStore(self._vault)

    # --- lifecycle ------------------------------------------------------------------

    def start(self) -> VaultStatus:
        """Take the instance lock, prepare the state volume, evaluate the vault."""
        with self._lock:
            self._instance_lock.acquire()
            self.layout.prepare()
            self.layout.clear_tmp()
            self._evaluate()
            if self._config is not None:
                prepare_app_database(self.layout.app_db, self._config.vault_id)
            return self.status()

    def close(self) -> None:
        with self._lock:
            self._instance_lock.release()

    # --- reading --------------------------------------------------------------------

    @property
    def vault_path(self) -> Path:
        return self._vault

    @property
    def app_db_path(self) -> Path:
        return self.layout.app_db

    @property
    def condition(self) -> VaultCondition:
        return self._condition

    def config(self) -> VaultConfig | None:
        return self._config

    def active_profile(self) -> str | None:
        return self._config.active_profile if self._config is not None else None

    def track_generated_attachments(self) -> bool:
        config = self._config
        return config.track_generated_attachments if config is not None else False

    def writes_allowed(self) -> bool:
        """Only an ``initialized`` vault takes writes (read-only suspends them)."""
        return self._condition == "initialized"

    def git_status(self) -> GitStatusInfo:
        return self._git.status()

    def status(
        self,
        *,
        index: IndexState = "building",
        audit: AuditState = "ok",
        policy: PolicyState = "ok",
    ) -> VaultStatus:
        return VaultStatus(
            vault=self._condition,
            git=self._git_state(),
            index=index,
            audit=audit,
            policy=policy,
            watch_mode=self._watch_mode,
            reason=self._reason,
        )

    def _git_state(self) -> GitState:
        if self._condition == "unavailable":
            return "unsupported_layout"
        try:
            return self._git.status().state
        except GitError as error:
            logger.warning("git status failed: %s", error)
            return "unsupported_layout"

    # --- active profile -------------------------------------------------------------

    def set_active_profile(self, profile_id: str) -> None:
        """Store ``profile_id`` as ``active_profile`` in ``vault.yaml`` (D-06)."""
        with self._lock:
            if not self.writes_allowed():
                raise VaultStateError("writes_suspended", f"vault is {self.condition}")
            mapping = load_vault_yaml(self._vault)
            mapping["active_profile"] = _clean_profile_id(profile_id)
            self._config = write_vault_yaml(self._vault, mapping)

    # --- evaluation (docs 02 8.3) ---------------------------------------------------

    def _set_condition(self, condition: VaultCondition, reason: str | None) -> None:
        self._condition = condition
        self._reason = reason

    def _evaluate(self) -> None:
        self._config = None
        problem = self._availability_problem()
        if problem is not None:
            self._set_condition("unavailable", problem)
            return
        if vault_yaml_path(self._vault).exists():
            self._open_existing()
        elif self._is_empty_folder():
            self._bootstrap_empty()
        else:
            self._set_condition("adoption_required", None)

    def _availability_problem(self) -> str | None:
        if not self._vault.exists():
            return "missing"
        if not self._vault.is_dir():
            return "not_directory"
        if not os.access(self._vault, os.W_OK | os.X_OK):
            return "not_writable"
        return None

    def _is_empty_folder(self) -> bool:
        return all(name == DS_STORE_NAME for name in os.listdir(self._vault))

    def _open_existing(self) -> None:
        try:
            config = read_vault_config(self._vault)
        except VaultConfigError as error:
            logger.warning("vault.yaml is invalid: %s", error)
            self._set_condition("unavailable", error.code)
            return
        except OSError as error:
            logger.warning("vault.yaml is unreadable: %s", error)
            self._set_condition("unavailable", "vault_yaml_unreadable")
            return
        self._config = config
        if config.format_version > VAULT_FORMAT_VERSION:
            self._set_condition("read_only", "format_version_newer")
            return
        self._set_condition("initialized", None)
        self._prepare_repository()

    def seed_profile_mismatch(self) -> bool:
        """The initial profile is one the seed folder was not written for (02 8.3).

        ``seed_foreign_profiles`` lists them; any other id (none given, a user
        profile, ``None``) is no mismatch.
        """
        return self._initial_profile in self._seed_foreign_profiles

    def _bootstrap_empty(self) -> None:
        bootstrap: Bootstrap = "empty"
        if self._seed:
            if self._sample is None or not self._sample.is_dir():
                self._set_condition("unavailable", "seed_source_missing")
                return
            if self.seed_profile_mismatch():
                logger.warning(
                    "not seeding: the sample vault was not written for "
                    "ACTIVE_PROFILE %s; set SEED_SAMPLE_SET to the set of "
                    "ACTIVE_PROFILE or SEED_SAMPLE_VAULT=false",
                    self._initial_profile,
                )
                self._set_condition("unavailable", "seed_profile_mismatch")
                return
            copied = copy_seed_vault(self._sample, self._vault)
            logger.info("seeded the vault with %d sample files", copied)
            bootstrap = "seeded"
        mapping = new_vault_mapping(bootstrap, self._initial_profile)
        self._config = write_vault_yaml(self._vault, mapping)
        self._set_condition("initialized", None)
        self._prepare_repository()

    # --- git (docs 02 7.2) ----------------------------------------------------------

    def _apply_git_excludes(self) -> None:
        folders = [] if self.track_generated_attachments() else self._attachment_folders
        self._git.set_excluded_folders(folders)

    def _prepare_repository(self) -> None:
        """Init a missing repository; rewrite the exclude block of an existing one.

        A git failure is logged and shows up as the ``git`` state of ``status``.
        """
        self._apply_git_excludes()
        try:
            layout = self._git.layout()
            if layout == "absent":
                self._git.init_repository()
            elif layout == "directory":
                self._git.write_exclude_block()
        except GitError as error:
            logger.warning("git preparation failed: %s", error)

    def refresh_git_excludes(self, profiles: AttachmentRoles) -> list[str]:
        """Recompute the Git-excluded generated attachment folders (02 7.2).

        The folders come from the current ``{attachments}`` role paths of
        ``profiles`` (the registry). An initialized vault gets its exclude block
        rewritten at once; before adoption only the list for the adoption check
        changes. Returns the folders now excluded (none when
        ``git.track_generated_attachments`` is true).
        """
        folders = generated_attachment_folders(profiles.role_paths(ATTACHMENTS_ROLE))
        with self._lock:
            self._attachment_folders = folders
            self._apply_git_excludes()
            if self._condition == "initialized" and self._git.layout() == "directory":
                try:
                    self._git.write_exclude_block()
                except GitError as error:
                    logger.warning("git exclude block not rewritten: %s", error)
            return [] if self.track_generated_attachments() else list(folders)

    def _check_existing_repository(self) -> AdoptionCheck | None:
        """The 7.2 adoption check, or ``None`` for a layout the app cannot use.

        A repository whose configuration can run commands is refused before
        any ``status`` runs (``adoption_unsafe_git_config``).
        """
        self._apply_git_excludes()
        try:
            return self._git.check_adoption()
        except GitAdoptionError as error:
            if error.code == ADOPTION_UNSAFE_GIT_CONFIG:
                raise VaultAdoptionError(error.code, keys=error.keys) from error
            return None

    # --- adoption (docs 02 8.3, 05 3.1) ---------------------------------------------

    def _require_adoptable(self) -> None:
        if self._condition != "adoption_required":
            raise VaultAdoptionError("vault_not_adoptable")

    def adoption_preview(self) -> AdoptionPreview:
        with self._lock:
            self._require_adoptable()
            layout = self._git.layout()
            check = self._check_existing_repository() if layout == "directory" else None
            scan = self._scan_folder(commit_stats=layout == "absent")
            commit_files = scan.commit_files if layout == "absent" else None
            largest = sorted(
                commit_files or [], key=lambda item: (-item.bytes, item.path)
            )[:LARGEST_FILES_LIMIT]
            return AdoptionPreview(
                md_count=scan.md_count,
                canvas_count=scan.canvas_count,
                git_layout=layout,
                git_branch=self._branch() if check is not None else None,
                dirty_count=len(check.dirty_paths) if check is not None else None,
                dirty_paths=check.dirty_paths[:DIRTY_PATHS_LIMIT] if check else [],
                adoptable=check is None or check.clean,
                has_obsidian=(self._vault / OBSIDIAN_DIRNAME).is_dir(),
                initial_commit_files=(
                    len(commit_files) if commit_files is not None else None
                ),
                initial_commit_bytes=(
                    sum(item.bytes for item in commit_files)
                    if commit_files is not None
                    else None
                ),
                largest_files=largest,
                nfd_names=scan.nfd_names,
                symlinks=scan.symlinks,
                frontmatter_errors=scan.frontmatter_errors,
            )

    def adopt(self, profile_id: str) -> VaultStatus:
        """Write ``vault.yaml`` (``bootstrap: adopted``), then init or adopt Git.

        An existing repository must be clean (docs 02 7.2); otherwise nothing is
        written and ``VaultAdoptionError("adoption_dirty_worktree")`` is raised.
        Whether ``profile_id`` is installed is checked by the caller.
        """
        active = _clean_profile_id(profile_id)
        if active is None:
            raise ValueError("profile_id must not be empty")
        with self._lock:
            self._require_adoptable()
            layout = self._git.layout()
            if layout == "directory":
                check = self._check_existing_repository()
                if check is not None and not check.clean:
                    raise VaultAdoptionError(
                        "adoption_dirty_worktree", check.dirty_paths
                    )
            mapping = new_vault_mapping("adopted", active)
            self._config = write_vault_yaml(self._vault, mapping)
            self._set_condition("initialized", None)
            self._adopt_repository(layout)
            prepare_app_database(self.layout.app_db, self._config.vault_id)
            return self.status()

    def _adopt_repository(self, layout: RepositoryLayout) -> None:
        try:
            if layout == "absent":
                self._git.init_repository()
            elif layout == "directory":
                self._git.adopt_repository()
        except GitAdoptionError as error:
            logger.warning("repository not adopted: %s", error)
        except GitError as error:
            logger.warning("git preparation failed: %s", error)

    def _branch(self) -> str | None:
        try:
            return self._git.status().branch
        except GitError:
            return None

    def _would_commit(self, rel: str) -> bool:
        if self._git.is_git_excluded(rel):
            return False
        return not any(pattern.search(rel) for pattern in APP_EXCLUDED_NAME_PATTERNS)

    def _scan_folder(self, *, commit_stats: bool) -> _FolderScan:
        scan = _FolderScan()
        for dirpath, dirnames, filenames in os.walk(self._vault):
            here = Path(dirpath)
            kept: list[str] = []
            for name in dirnames:
                if name == GIT_DIRNAME and here == self._vault:
                    continue
                if (here / name).is_symlink():
                    scan.symlinks += 1
                else:
                    kept.append(name)
                if _nfc(name) != name:
                    scan.nfd_names += 1
            dirnames[:] = kept
            for name in filenames:
                self._scan_file(here / name, scan, commit_stats=commit_stats)
        return scan

    def _scan_file(self, path: Path, scan: _FolderScan, *, commit_stats: bool) -> None:
        if _nfc(path.name) != path.name:
            scan.nfd_names += 1
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            scan.symlinks += 1
            return
        if not stat.S_ISREG(info.st_mode):
            return
        rel = _nfc(path.relative_to(self._vault).as_posix())
        if commit_stats and self._would_commit(rel):
            scan.commit_files.append(FileSize(path=rel, bytes=info.st_size))
        if _is_dot_path(rel):
            return
        ext = path.suffix.lower()
        if ext == CANVAS_EXT:
            scan.canvas_count += 1
        elif ext == MD_EXT:
            scan.md_count += 1
            if _has_frontmatter_error(path):
                scan.frontmatter_errors += 1
