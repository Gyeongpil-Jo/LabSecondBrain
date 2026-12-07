"""What the knowledge linker reads from the vault (docs 03 5.1, 5.3, 5.6).

A ``VaultSnapshot`` lists the indexed notes once and reads the PPT import notes,
link candidates and knowledge notes it is asked for. Notes are found by their
``type`` in the index, not by folder (03 1.1), so decks and candidates in the
folders of another profile keep being processed. Reading never writes: every
change goes through ``VaultWriter`` in ``knowledge_linker``.

A broken import note leaves its deck out (03 4.5) and a broken candidate is not
applied (03 5.5 step 6); the vault auditor reports both. A note the app may not
read counts as broken, so one such file never fails a whole sync or a route.
"""

from __future__ import annotations

import errno
import hashlib
import os
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Final

from backend.core.note_file import (
    GENERATED_BY_KEY,
    NoteEncodingError,
    decode_note,
    is_empty_value,
    parse_note,
)
from backend.core.paths import VaultPathConfig, VaultPathError, resolve_vault_path
from backend.core.ppt_format import (
    CANDIDATE_TYPE,
    IMPORT_NOTE_TYPE,
    KNOWLEDGE_NOTE_TYPE,
    CandidateFormatError,
    CandidateRecord,
    ImportNote,
    ImportNoteFormatError,
    SlideSection,
    parse_import_note,
    read_candidate,
)
from backend.core.profile_registry import ProfileRegistry
from backend.core.vault_indexer import Indexer, TreeItem

NOTE_EXT: Final = ".md"
IMPORT_NOTE_SUFFIX: Final = ".import.md"
KNOWLEDGE_NOTE_SUFFIX: Final = ".knowledge.md"
SEPARATOR: Final = "/"
SLIDE_PARTS_SEPARATOR: Final = "\n"
ALL_NOTES_LIMIT: Final = 1_000_000_000
"""``Indexer.tree`` limit that lists every note (the tree route cuts at 20,000)."""

PPT_REVIEW_ROLE: Final = "ppt_review"
PPT_KNOWLEDGE_ROLE: Final = "ppt_knowledge"
PPT_IMPORTS_ROLE: Final = "ppt_imports"
LITERATURE_ROLE: Final = "literature"
CONCEPTS_ROLE: Final = "concepts"

SOURCE_PATH_KEY: Final = "source_path"
TRACK_B_STATUS_KEY: Final = "track_b_status"
TRACK_B_CONTENT_HASH_KEY: Final = "track_b_content_hash"
TRACK_B_NOT_RUN: Final = "not_run"

UNREADABLE_ERRNOS: Final = frozenset(
    {errno.ELOOP, errno.EACCES, errno.EPERM, errno.EISDIR, errno.ENOTDIR}
)
"""Read failures that mean "not a note we can read", not a broken disk."""


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def note_name(path: str) -> str:
    """The basename without ``.md``: the name a wikilink resolves (01 4)."""
    basename = path.rsplit(SEPARATOR, 1)[-1]
    if basename.lower().endswith(NOTE_EXT):
        return basename[: -len(NOTE_EXT)]
    return basename


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def slide_text(slide: SlideSection) -> str:
    """``SlideInput.text`` of 04 2.1: the slide text, then the speaker notes."""
    return SLIDE_PARTS_SEPARATOR.join(
        part for part in (slide.text, slide.notes) if part
    )


def under_folder(path: str, folders: Iterable[str]) -> bool:
    """Is ``path`` inside one of ``folders`` (vault-relative, NFC)?"""
    folded = nfc(path).casefold()
    return any(
        folded.startswith(nfc(folder).strip(SEPARATOR).casefold() + SEPARATOR)
        for folder in folders
        if folder.strip(SEPARATOR)
    )


def role_folder(registry: ProfileRegistry, role: str) -> str | None:
    """Where new files of ``role`` go: the active profile's folder, else the first."""
    active_id = registry.active_id()
    if active_id is not None:
        folder = registry.get(active_id).folders.get(role)
        if folder:
            return folder.strip(SEPARATOR)
    folders = registry.role_paths(role)
    return folders[0].strip(SEPARATOR) if folders else None


# --- files ----------------------------------------------------------------------------


@dataclass(frozen=True)
class NoteFile:
    """The text of one note and the SHA-256 of its bytes (the ``If-Match`` value)."""

    path: str
    text: str
    sha256: str


def read_note_file(paths: VaultPathConfig, path: str) -> NoteFile | None:
    """Read a note without following a symlink; ``None`` when it cannot be read.

    A symlink, a folder or a file the app may not read is treated like a missing
    note; any other ``OSError`` (a failing disk) is raised.
    """
    try:
        resolved = resolve_vault_path(path, purpose="read", config=paths)
        fd = os.open(resolved.abs_path, os.O_RDONLY | os.O_NOFOLLOW)
        with open(fd, "rb") as handle:
            data = handle.read()
    except (VaultPathError, FileNotFoundError):
        return None
    except OSError as error:
        if error.errno in UNREADABLE_ERRNOS:
            return None
        raise
    try:
        return NoteFile(resolved.rel, decode_note(data), sha256_hex(data))
    except NoteEncodingError:
        return None


# --- decks, candidates and knowledge notes --------------------------------------------


@dataclass(frozen=True)
class Deck:
    """One parsed PPT import note (03 4.5)."""

    path: str
    sha256: str
    note: ImportNote

    @property
    def source_path(self) -> str:
        return self.note.frontmatter.source_path

    @property
    def deck_name(self) -> str:
        """The import note's basename without ``.import`` (03 5.6)."""
        basename = self.path.rsplit(SEPARATOR, 1)[-1]
        return basename[: -len(IMPORT_NOTE_SUFFIX)]

    @property
    def title(self) -> str:
        return self.note.frontmatter.title or self.deck_name

    @property
    def source_sha256(self) -> str:
        return self.note.frontmatter.source_sha256

    @property
    def content_hash(self) -> str:
        return self.note.frontmatter.content_hash

    def slide(self, number: int) -> SlideSection | None:
        if 1 <= number <= len(self.note.slides):
            return self.note.slides[number - 1]
        return None

    def slide_hash(self, number: int) -> str | None:
        hashes = self.note.frontmatter.slide_hashes
        return hashes[number - 1] if 1 <= number <= len(hashes) else None

    def slide_text(self, number: int) -> str | None:
        slide = self.slide(number)
        return slide_text(slide) if slide is not None else None


@dataclass(frozen=True)
class StoredCandidate:
    """One valid candidate file; ``stamped`` when a machine wrote it (03 5.2)."""

    path: str
    sha256: str
    record: CandidateRecord
    stamped: bool

    @property
    def name(self) -> str:
        return note_name(self.path)

    @property
    def pair(self) -> tuple[int, str]:
        return self.record.slide_number, self.record.target_note


@dataclass(frozen=True)
class KnowledgeFile:
    """What the linker keeps from an existing knowledge note."""

    path: str
    sha256: str
    source_path: str
    track_b_status: str
    track_b_content_hash: str


def _text_value(value: object) -> str:
    return value if isinstance(value, str) and not is_empty_value(value) else ""


def _is_stamped(text: str) -> bool:
    prop = parse_note(text).get(GENERATED_BY_KEY)
    return prop is not None and bool(_text_value(prop.value))


def parse_deck(file: NoteFile) -> Deck | None:
    """The deck of an import note; ``None`` when the note is broken."""
    if not file.path.lower().endswith(IMPORT_NOTE_SUFFIX):
        return None
    try:
        return Deck(file.path, file.sha256, parse_import_note(file.text))
    except ImportNoteFormatError:
        return None


def parse_candidate(file: NoteFile) -> StoredCandidate | None:
    """The candidate of a file; ``None`` when it breaks 03 5.3 (not applied)."""
    try:
        record = read_candidate(file.text)
    except CandidateFormatError:
        return None
    return StoredCandidate(file.path, file.sha256, record, _is_stamped(file.text))


def parse_knowledge_file(file: NoteFile) -> KnowledgeFile | None:
    """The source path and Track B state of a knowledge note, read leniently."""
    note = parse_note(file.text)
    if note.fm_state != "ok" or note.note_type != KNOWLEDGE_NOTE_TYPE:
        return None
    values = note.values()
    source_path = _text_value(values.get(SOURCE_PATH_KEY))
    if not source_path:
        return None
    return KnowledgeFile(
        path=file.path,
        sha256=file.sha256,
        source_path=source_path,
        track_b_status=_text_value(values.get(TRACK_B_STATUS_KEY)) or TRACK_B_NOT_RUN,
        track_b_content_hash=_text_value(values.get(TRACK_B_CONTENT_HASH_KEY)),
    )


PathTest = Callable[[str], bool]
"""Answers a yes/no question about a vault path."""


def _anywhere(path: str) -> bool:
    return True


class VaultSnapshot:
    """The typed notes of the index at one moment, read from disk on demand.

    ``knowledge_place`` says whether a path is where the linker may write a
    knowledge note (the policy's ``ppt_knowledge`` class). When several notes
    claim one deck, as after a person copied one, the note in such a place
    named ``<deck>.knowledge.md`` wins over a copy (03 4.2, 5.6).
    """

    def __init__(
        self,
        indexer: Indexer,
        paths: VaultPathConfig,
        *,
        knowledge_place: PathTest = _anywhere,
    ) -> None:
        self.indexer = indexer
        self.paths = paths
        self._knowledge_place = knowledge_place
        items = indexer.tree(kinds=("md",), limit=ALL_NOTES_LIMIT).items
        self._items = {item.path: item for item in items}
        self._by_type: dict[str, list[TreeItem]] = {}
        for item in items:
            if item.type is not None:
                self._by_type.setdefault(item.type, []).append(item)

    def items(self) -> Sequence[TreeItem]:
        return list(self._items.values())

    def items_of_type(self, note_type: str) -> list[TreeItem]:
        return list(self._by_type.get(note_type, ()))

    def item(self, path: str) -> TreeItem | None:
        return self._items.get(nfc(path))

    def read(self, path: str) -> NoteFile | None:
        return read_note_file(self.paths, path)

    @cached_property
    def decks(self) -> list[Deck]:
        found = (self.read(item.path) for item in self.items_of_type(IMPORT_NOTE_TYPE))
        decks = (parse_deck(file) for file in found if file is not None)
        return [deck for deck in decks if deck is not None]

    def deck_by_source(self, source_path: str) -> Deck | None:
        wanted = nfc(source_path)
        return next((d for d in self.decks if nfc(d.source_path) == wanted), None)

    def deck_at(self, path: str) -> Deck | None:
        file = self.read(path)
        return parse_deck(file) if file is not None else None

    @cached_property
    def candidates(self) -> list[StoredCandidate]:
        found = (self.read(item.path) for item in self.items_of_type(CANDIDATE_TYPE))
        parsed = (parse_candidate(file) for file in found if file is not None)
        return [candidate for candidate in parsed if candidate is not None]

    def candidates_of(self, source_path: str) -> list[StoredCandidate]:
        wanted = nfc(source_path)
        return [c for c in self.candidates if nfc(c.record.source_path) == wanted]

    @cached_property
    def knowledge_files(self) -> dict[str, KnowledgeFile]:
        """Knowledge notes by ``source_path``; the machine-placed one wins."""
        claims: dict[str, list[KnowledgeFile]] = {}
        for item in self.items_of_type(KNOWLEDGE_NOTE_TYPE):
            file = self.read(item.path)
            parsed = parse_knowledge_file(file) if file is not None else None
            if parsed is not None:
                claims.setdefault(nfc(parsed.source_path), []).append(parsed)
        return {
            source: min(found, key=self._knowledge_rank)
            for source, found in claims.items()
        }

    def _knowledge_rank(self, file: KnowledgeFile) -> tuple[bool, bool, str]:
        """Writable place first, then the ``.knowledge.md`` name, then path order."""
        named = file.path.casefold().endswith(KNOWLEDGE_NOTE_SUFFIX)
        return not self._knowledge_place(file.path), not named, file.path

    def knowledge_file(self, source_path: str) -> KnowledgeFile | None:
        return self.knowledge_files.get(nfc(source_path))

    def unique_note(self, target: str) -> str | None:
        """The one ``.md`` a link target resolves to (02 9.3), or ``None``."""
        found = self.indexer.resolve_link(target)
        if found.path is None or not found.path.lower().endswith(NOTE_EXT):
            return None
        return found.path

    def unique_note_name(self, target: str) -> str | None:
        """The name ``[[name]]`` that reaches the same single note as ``target``."""
        path = self.unique_note(target)
        if path is None:
            return None
        name = note_name(path)
        return name if self.indexer.find_by_name(name) == [path] else None
