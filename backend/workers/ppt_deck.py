"""Reading one copied ``.pptx`` deck (docs 03 4.2 steps 1, 3, 4 and 5, D-16).

Everything here reads the private copy in ``tmp/ppt/<job_id>/`` and never the
watched file, except ``copy_with_hash`` which makes that copy. Nothing writes
into the vault.

- ``copy_with_hash``: copy the source and hash its bytes (``source_sha256``).
- ``check_limits``: file size, unpacked size and slide count (``DeckError``).
- ``content_hash``: the version of the slide contents (``docProps/`` left out).
- ``extract_slides``: numbered slides with text, speaker notes and hidden flag.
"""

from __future__ import annotations

import hashlib
import shutil
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.shapes.base import BaseShape
from pptx.slide import Slide

from backend.core.link_verification import normalize_evidence

MIB: Final = 1024 * 1024
MAX_FILE_BYTES: Final = 200 * MIB
MAX_UNPACKED_BYTES: Final = 1024 * MIB
MAX_SLIDES: Final = 300
COPY_CHUNK_BYTES: Final = MIB

CONTENT_TYPES_MEMBER: Final = "[Content_Types].xml"
DOC_PROPS_PREFIX: Final = "docProps/"
NAME_HASH_SEPARATOR: Final = "\x00"
SLIDE_HASH_LENGTH: Final = 16
HIDDEN_ATTRIBUTE: Final = "show"
HIDDEN_VALUE: Final = "0"
VERTICAL_TAB: Final = "\x0b"
LF: Final = "\n"
CELL_SEPARATOR: Final = " | "
FIRST_SLIDE: Final = 1

# ``params.code`` of ``ppt_failed`` (03 8.2) for the failures of this module.
CODE_TOO_LARGE: Final = "too_large"
CODE_UNPACKED_TOO_LARGE: Final = "unpacked_too_large"
CODE_TOO_MANY_SLIDES: Final = "too_many_slides"
CODE_UNREADABLE: Final = "unreadable"
CODE_EXTRACTION_FAILED: Final = "extraction_failed"

# What unpacking a broken member raises: a bad deflate stream (zlib.error), an
# unsupported compression method (NotImplementedError), an encrypted member
# (RuntimeError), a CRC mismatch (BadZipFile) or a short file (EOFError).
MEMBER_READ_ERRORS: Final = (
    zipfile.BadZipFile,
    OSError,
    EOFError,
    zlib.error,
    NotImplementedError,
    RuntimeError,
)


class DeckError(Exception):
    """The deck cannot be imported; ``code`` goes to ``ppt_failed`` (03 4.6)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class FileSignature:
    """``(size, mtime_ns)`` of a file: the cheap "did it change" test (03 4.1)."""

    size: int
    mtime_ns: int

    @classmethod
    def of(cls, path: Path) -> FileSignature:
        info = path.stat()
        return cls(info.st_size, info.st_mtime_ns)


@dataclass(frozen=True)
class SlideContent:
    """One slide as numbered in ``prs.slides`` order, hidden slides included."""

    number: int
    text: str
    notes: str
    hidden: bool

    @property
    def slide_hash(self) -> str:
        """``normalize_evidence(text + "\\n" + notes)`` SHA-256, first 16 (03 4.5)."""
        normalised = normalize_evidence(f"{self.text}{LF}{self.notes}")
        digest = hashlib.sha256(normalised.encode("utf-8")).hexdigest()
        return digest[:SLIDE_HASH_LENGTH]


# --- copying ------------------------------------------------------------------------


def copy_with_hash(source: Path, target: Path) -> str:
    """Copy ``source`` to ``target`` and return the SHA-256 of the copied bytes."""
    digest = hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as reader, target.open("wb") as writer:
        while chunk := reader.read(COPY_CHUNK_BYTES):
            digest.update(chunk)
            writer.write(chunk)
    return digest.hexdigest()


def remove_tree(folder: Path) -> None:
    """Delete a job's temporary folder; a missing folder is fine."""
    shutil.rmtree(folder, ignore_errors=True)


# --- ZIP checks ---------------------------------------------------------------------


def is_complete_zip(path: Path) -> bool:
    """The file opens as a ZIP that lists ``[Content_Types].xml`` (03 4.1 gate)."""
    try:
        with zipfile.ZipFile(path) as archive:
            archive.getinfo(CONTENT_TYPES_MEMBER)
    except (OSError, zipfile.BadZipFile, KeyError, ValueError):
        return False
    return True


def _open_zip(path: Path) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile, ValueError):
        raise DeckError(CODE_UNREADABLE) from None


def check_file_size(size: int) -> None:
    """Refuse a deck over 200 MiB on disk (03 4.2 step 3)."""
    if size > MAX_FILE_BYTES:
        raise DeckError(CODE_TOO_LARGE)


def check_limits(path: Path) -> None:
    """Refuse decks over 200 MiB on disk or 1 GiB unpacked (03 4.2 step 3)."""
    check_file_size(path.stat().st_size)
    with _open_zip(path) as archive:
        unpacked = sum(item.file_size for item in archive.infolist())
    if unpacked > MAX_UNPACKED_BYTES:
        raise DeckError(CODE_UNPACKED_TOO_LARGE)


def _content_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    return sorted(
        (
            item
            for item in archive.infolist()
            if not item.is_dir() and not item.filename.startswith(DOC_PROPS_PREFIX)
        ),
        key=lambda item: item.filename,
    )


def _member_sha256(archive: zipfile.ZipFile, item: zipfile.ZipInfo) -> str:
    digest = hashlib.sha256()
    with archive.open(item) as member:
        while chunk := member.read(COPY_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def content_hash(path: Path) -> str:
    """The deck's content version (03 4.2 step 4).

    The SHA-256 of ``name + NUL + sha256_hex(unpacked bytes)`` for every member
    except ``docProps/`` and directory entries, in name order. Re-saving a deck
    without changing a slide changes ``docProps/`` only, so the hash stays.
    """
    outer = hashlib.sha256()
    try:
        with _open_zip(path) as archive:
            for item in _content_members(archive):
                line = f"{item.filename}{NAME_HASH_SEPARATOR}"
                outer.update(line.encode("utf-8"))
                outer.update(_member_sha256(archive, item).encode("ascii"))
    except MEMBER_READ_ERRORS:
        raise DeckError(CODE_UNREADABLE) from None
    return outer.hexdigest()


# --- slide text (03 4.2 step 5) ---------------------------------------------------


def _clean(text: str) -> str:
    return text.replace(VERTICAL_TAB, LF)


def _table_lines(shape: BaseShape) -> Iterator[str]:
    for row in shape.table.rows:  # type: ignore[attr-defined]
        yield CELL_SEPARATOR.join(_clean(cell.text) for cell in row.cells)


def _frame_lines(shape: BaseShape) -> Iterator[str]:
    for paragraph in shape.text_frame.paragraphs:  # type: ignore[attr-defined]
        yield _clean(paragraph.text)


def _shape_texts(shapes: object) -> Iterator[str]:
    """Text of each shape in document order; groups are walked recursively."""
    for shape in shapes:  # type: ignore[attr-defined]
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _shape_texts(shape.shapes)
        elif getattr(shape, "has_table", False):
            yield LF.join(_table_lines(shape))
        elif getattr(shape, "has_text_frame", False):
            yield LF.join(_frame_lines(shape))


def slide_text(slide: Slide) -> str:
    """Text frames joined by line breaks; tables row by row (``a | b``)."""
    return LF.join(text for text in _shape_texts(slide.shapes) if text)


def slide_notes(slide: Slide) -> str:
    if not slide.has_notes_slide:
        return ""
    frame = slide.notes_slide.notes_text_frame
    return _clean(frame.text) if frame is not None else ""


def _is_hidden(slide: Slide) -> bool:
    return slide._element.get(HIDDEN_ATTRIBUTE) == HIDDEN_VALUE


def _open_presentation(path: Path) -> object:
    try:
        return Presentation(str(path))
    except Exception:  # python-pptx raises many kinds for broken or encrypted files
        raise DeckError(CODE_UNREADABLE) from None


def extract_slides(path: Path) -> tuple[SlideContent, ...]:
    """Every slide numbered from 1 in ``prs.slides`` order (hidden ones too).

    Charts and SmartArt keep their text to themselves (03 4.2 step 5).
    """
    presentation = _open_presentation(path)
    try:
        slides = list(presentation.slides)  # type: ignore[attr-defined]
    except Exception:  # a slide part python-pptx cannot load
        raise DeckError(CODE_EXTRACTION_FAILED) from None
    if len(slides) > MAX_SLIDES:
        raise DeckError(CODE_TOO_MANY_SLIDES)
    try:
        return tuple(
            SlideContent(
                number=number,
                text=slide_text(slide),
                notes=slide_notes(slide),
                hidden=_is_hidden(slide),
            )
            for number, slide in enumerate(slides, start=FIRST_SLIDE)
        )
    except Exception:
        raise DeckError(CODE_EXTRACTION_FAILED) from None
