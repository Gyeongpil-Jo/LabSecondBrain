"""Which files of the PPT folder to import, and when (docs 03 4.1).

- ``list_decks``: every importable ``.pptx`` under the read-only watch root.
  Office owner files (``~$``), dot names, LibreOffice locks, ``*.tmp``, empty
  files and symlinks are ignored. ``source_path`` is the NFC path relative to
  the root and is the deck's identity.
- ``StabilityGate``: a file passes once ``(size, mtime_ns)`` has stayed the same
  for ``QUIET_S`` and it opens as a ZIP with ``[Content_Types].xml``. A file
  that stays the same for ``GIVE_UP_S`` without opening gives up
  (``incomplete_or_corrupt``). Observer events and folder scans only *poke* the
  gate; it never trusts the kind of an event.
- ``SeenCache``: ``<STATE_PATH>/cache/ppt_seen.json``, ``{source_path: {size,
  mtime_ns, source_sha256, content_hash, outcome, error_code}}``. A file whose
  ``(size, mtime_ns)`` is unchanged is not read again. Losing the cache costs
  only time: the import notes give the same answers (D-02).
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final

from backend.core.guardrails import WriteOrigin
from backend.workers.ppt_deck import FileSignature, is_complete_zip

QUIET_S: Final = 2.0
GIVE_UP_S: Final = 120.0
DECK_SUFFIX: Final = ".pptx"
OFFICE_OWNER_PREFIX: Final = "~$"
HIDDEN_PREFIX: Final = "."
LOCK_PREFIX: Final = ".~lock."
LOCK_SUFFIX: Final = "#"
TEMP_SUFFIX: Final = ".tmp"
SEPARATOR: Final = "/"

OUTCOME_IMPORTED: Final = "imported"
OUTCOME_UNCHANGED: Final = "unchanged"
OUTCOME_FAILED: Final = "failed"
CACHE_TEMP_SUFFIX: Final = ".tmp"
CACHE_TOKEN_BYTES: Final = 4

Monotonic = Callable[[], float]


# --- the folder -------------------------------------------------------------------


def is_deck_name(name: str) -> bool:
    """A ``.pptx`` name that is not an owner file, lock, temp or dot file."""
    folded = name.casefold()
    return (
        folded.endswith(DECK_SUFFIX)
        and not name.startswith(OFFICE_OWNER_PREFIX)
        and not name.startswith(HIDDEN_PREFIX)
        and not (name.startswith(LOCK_PREFIX) and name.endswith(LOCK_SUFFIX))
        and not folded.endswith(TEMP_SUFFIX)
    )


@dataclass(frozen=True)
class DeckFile:
    source_path: str
    path: Path
    signature: FileSignature


@dataclass(frozen=True)
class Listing:
    """The decks found; ``complete`` is false when a sub-folder could not be read."""

    decks: tuple[DeckFile, ...]
    complete: bool


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def deck_file(root: Path, source_path: str) -> DeckFile | None:
    """The deck at ``source_path`` if it is an importable regular file now."""
    path = root.joinpath(*source_path.split(SEPARATOR))
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
        return None
    if not is_deck_name(path.name):
        return None
    return DeckFile(source_path, path, FileSignature(info.st_size, info.st_mtime_ns))


class _Walk:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.decks: list[DeckFile] = []
        self.complete = True

    def folder(self, folder: Path, prefix: str) -> None:
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError:
            if folder == self.root:
                raise
            self.complete = False
            return
        for entry in entries:
            self.entry(entry, prefix)

    def entry(self, entry: os.DirEntry[str], prefix: str) -> None:
        name = _nfc(entry.name)
        if name.startswith(HIDDEN_PREFIX) or entry.is_symlink():
            return
        rel = f"{prefix}{name}"
        if entry.is_dir(follow_symlinks=False):
            self.folder(Path(entry.path), f"{rel}{SEPARATOR}")
            return
        if not is_deck_name(name):
            return
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            self.complete = False
            return
        if stat.S_ISREG(info.st_mode) and info.st_size > 0:
            signature = FileSignature(info.st_size, info.st_mtime_ns)
            self.decks.append(DeckFile(rel, Path(entry.path), signature))


def list_decks(root: Path) -> Listing:
    """Every importable deck under ``root``; ``OSError`` if ``root`` is unreadable."""
    walk = _Walk(root)
    walk.folder(root, "")
    return Listing(tuple(walk.decks), walk.complete)


def watch_root_problem(root: Path) -> str | None:
    """``missing`` or ``unreadable`` when the watch root cannot be listed."""
    if not root.is_dir():
        return "missing"
    if not os.access(root, os.R_OK | os.X_OK):
        return "unreadable"
    return None


# --- the stabilisation gate -------------------------------------------------------


@dataclass(frozen=True)
class GateEvent:
    """A file left the gate: ``stable`` to import, else it gave up."""

    source_path: str
    origin: WriteOrigin
    stable: bool


@dataclass
class _Watch:
    signature: FileSignature
    since: float
    origin: WriteOrigin


def _stronger(first: WriteOrigin, second: WriteOrigin) -> WriteOrigin:
    """A person's request wins over the periodic scan."""
    human = WriteOrigin.HUMAN_TRIGGERED
    return human if human in (first, second) else first


class StabilityGate:
    """Holds poked files until they are stable (03 4.1). Thread-safe."""

    def __init__(
        self,
        root: Path,
        *,
        quiet_s: float = QUIET_S,
        give_up_s: float = GIVE_UP_S,
        monotonic: Monotonic = time.monotonic,
    ) -> None:
        self._root = root
        self._quiet_s = quiet_s
        self._give_up_s = give_up_s
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._watches: dict[str, _Watch] = {}

    def poke(self, source_path: str, origin: WriteOrigin = WriteOrigin.AGENT) -> None:
        """Look at the file now; a new or changed signature restarts its quiet."""
        found = deck_file(self._root, source_path)
        with self._lock:
            if found is None:
                self._watches.pop(source_path, None)
                return
            self._observe(source_path, found.signature, origin)

    def _observe(
        self, source_path: str, signature: FileSignature, origin: WriteOrigin
    ) -> None:
        watch = self._watches.get(source_path)
        now = self._monotonic()
        if watch is None:
            self._watches[source_path] = _Watch(signature, now, origin)
            return
        watch.origin = _stronger(watch.origin, origin)
        if watch.signature != signature:
            watch.signature = signature
            watch.since = now

    def pending(self) -> list[str]:
        with self._lock:
            return sorted(self._watches)

    def check(self) -> list[GateEvent]:
        """Re-stat every held file; return those that left the gate."""
        with self._lock:
            held = list(self._watches)
        events: list[GateEvent] = []
        for source_path in held:
            event = self._check_one(source_path)
            if event is not None:
                events.append(event)
        return events

    def _check_one(self, source_path: str) -> GateEvent | None:
        found = deck_file(self._root, source_path)
        with self._lock:
            watch = self._watches.get(source_path)
            if watch is None:
                return None
            if found is None:
                del self._watches[source_path]
                return None
            if found.signature != watch.signature:
                self._observe(source_path, found.signature, watch.origin)
                return None
            quiet_for = self._monotonic() - watch.since
            origin = watch.origin
        if quiet_for < self._quiet_s:
            return None
        if is_complete_zip(found.path):
            return self._release(source_path, origin, stable=True)
        if quiet_for >= self._give_up_s:
            return self._release(source_path, origin, stable=False)
        return None

    def _release(
        self, source_path: str, origin: WriteOrigin, *, stable: bool
    ) -> GateEvent:
        with self._lock:
            self._watches.pop(source_path, None)
        return GateEvent(source_path, origin, stable)


# --- the processing cache -----------------------------------------------------------


@dataclass(frozen=True)
class SeenEntry:
    size: int
    mtime_ns: int
    source_sha256: str
    content_hash: str
    outcome: str
    error_code: str = ""

    @property
    def signature(self) -> FileSignature:
        return FileSignature(self.size, self.mtime_ns)

    @property
    def failed(self) -> bool:
        return self.outcome == OUTCOME_FAILED


def _entry_from(value: object) -> SeenEntry | None:
    if not isinstance(value, dict):
        return None
    try:
        return SeenEntry(
            size=int(value["size"]),
            mtime_ns=int(value["mtime_ns"]),
            source_sha256=str(value.get("source_sha256", "")),
            content_hash=str(value.get("content_hash", "")),
            outcome=str(value["outcome"]),
            error_code=str(value.get("error_code", "")),
        )
    except (KeyError, TypeError, ValueError):
        return None


@dataclass
class SeenCache:
    """``ppt_seen.json``; unreadable content counts as empty. Thread-safe."""

    path: Path
    _entries: dict[str, SeenEntry] | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def get(self, source_path: str) -> SeenEntry | None:
        with self._lock:
            return self._loaded().get(source_path)

    def unchanged(self, deck: DeckFile) -> SeenEntry | None:
        """The entry when the file's ``(size, mtime_ns)`` is the cached one."""
        entry = self.get(deck.source_path)
        return (
            entry if entry is not None and entry.signature == deck.signature else None
        )

    def put(self, source_path: str, entry: SeenEntry) -> None:
        with self._lock:
            self._loaded()[source_path] = entry
            self._save()

    def clear_failed(self, source_path: str | None = None) -> None:
        """Forget ``failed`` marks (all, or one deck's): a rescan retries them."""
        with self._lock:
            entries = self._loaded()
            stale = [
                key
                for key, entry in entries.items()
                if entry.failed and source_path in (None, key)
            ]
            for key in stale:
                del entries[key]
            if stale:
                self._save()

    def _loaded(self) -> dict[str, SeenEntry]:
        if self._entries is None:
            self._entries = self._read()
        return self._entries

    def _read(self) -> dict[str, SeenEntry]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        entries = {str(key): _entry_from(value) for key, value in data.items()}
        return {key: entry for key, entry in entries.items() if entry is not None}

    def _save(self) -> None:
        entries = self._entries or {}
        data = {key: asdict(entry) for key, entry in sorted(entries.items())}
        text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(CACHE_TOKEN_BYTES)
        temp = self.path.with_name(f"{self.path.name}.{token}{CACHE_TEMP_SUFFIX}")
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, self.path)
