"""Project, target and path of a new import note (docs 03 4.4, D-16).

- The **project** is the first folder of ``source_path``; a deck straight under
  the watch root has none.
- **Target candidates** are the names of the indexed notes of each
  ``ppt_target_entities`` entity. A name matches where it appears with no letter
  or digit right before or after it (``str.isalnum``), case-sensitive; of
  overlapping matches only the longest stays. With ``via`` the match stands for
  the note its ``link`` field points at (a measurement ID means its sample).
- The **target** is the one candidate found in the file name; with none there,
  the one found in all slide text and speaker notes. Two or more: unassigned.
- Unassigned parts go into the path as ``_Unassigned``; the caller writes
  ``⟦?⟧`` into the frontmatter with ``fill_required``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from backend.core.paths import safe_filename

UNASSIGNED_FOLDER: Final = "_Unassigned"
IMPORT_NAME_SUFFIX: Final = ".import"
IMPORT_NOTE_SUFFIX: Final = f"{IMPORT_NAME_SUFFIX}.md"
SOURCE_ID_LENGTH: Final = 8
SEPARATOR: Final = "/"
DECK_EXTENSION_SEPARATOR: Final = "."


@dataclass(frozen=True)
class TargetName:
    """A candidate name and the note name it assigns (itself without ``via``)."""

    name: str
    target: str


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    candidate: TargetName

    def overlaps(self, other: Match) -> bool:
        return self.start < other.end and other.start < self.end

    @property
    def length(self) -> int:
        return self.end - self.start


def project_of(source_path: str) -> str:
    """The first folder of ``source_path``; ``""`` at the watch root."""
    parts = source_path.split(SEPARATOR)
    return parts[0] if len(parts) > 1 else ""


def deck_stem(source_path: str) -> str:
    """The PPT file name without its extension: the note's ``title``."""
    name = source_path.rsplit(SEPARATOR, 1)[-1]
    stem, _, _ = name.rpartition(DECK_EXTENSION_SEPARATOR)
    return stem or name


def _bounded(text: str, start: int, end: int) -> bool:
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    return not before.isalnum() and not after.isalnum()


def _occurrences(text: str, candidate: TargetName) -> Iterable[Match]:
    name = candidate.name
    start = text.find(name)
    while start >= 0:
        end = start + len(name)
        if _bounded(text, start, end):
            yield Match(start, end, candidate)
        start = text.find(name, start + 1)


def matches_in(text: str, candidates: Sequence[TargetName]) -> list[Match]:
    """Bounded matches of every candidate; overlapping ones keep the longest."""
    found = [match for c in candidates if c.name for match in _occurrences(text, c)]
    found.sort(key=lambda match: (-match.length, match.start))
    kept: list[Match] = []
    for match in found:
        if not any(match.overlaps(other) for other in kept):
            kept.append(match)
    return kept


def targets_in(text: str, candidates: Sequence[TargetName]) -> set[str]:
    return {match.candidate.target for match in matches_in(text, candidates)}


def choose_target(
    file_name: str, slide_texts: Iterable[str], candidates: Sequence[TargetName]
) -> str:
    """03 4.4: one target in the file name, else exactly one in the slides."""
    in_name = targets_in(file_name, candidates)
    if in_name:
        return next(iter(in_name)) if len(in_name) == 1 else ""
    in_slides: set[str] = set()
    for text in slide_texts:
        in_slides |= targets_in(text, candidates)
    return next(iter(in_slides)) if len(in_slides) == 1 else ""


def build_candidates(
    names_by_entity: Mapping[str, Sequence[tuple[str, str]]],
    entities: Sequence[tuple[str, str | None]],
    resolve_via: Callable[[str, str], str | None],
) -> list[TargetName]:
    """Candidates of the ``ppt_target_entities`` in declaration order.

    ``names_by_entity[entity]`` lists ``(name, path)`` of the indexed notes of
    that type; ``resolve_via(path, field)`` names the note a ``link`` field
    points at. A ``via`` that does not resolve drops the candidate.
    """
    candidates: list[TargetName] = []
    for entity, via in entities:
        for name, path in names_by_entity.get(entity, ()):
            target = name if via is None else resolve_via(path, via)
            if target:
                candidates.append(TargetName(name, target))
    return candidates


def folder_name(value: str) -> str:
    """A path component for a project or target; empty means unassigned."""
    if not value:
        return UNASSIGNED_FOLDER
    return safe_filename(value, fallback=UNASSIGNED_FOLDER)


def source_id(source_path: str) -> str:
    """The first 8 hex of the SHA-256 of ``source_path`` (name clash suffix)."""
    digest = hashlib.sha256(source_path.encode("utf-8")).hexdigest()
    return digest[:SOURCE_ID_LENGTH]


def deck_name(source_path: str, *, clashes: Callable[[str], bool]) -> str:
    """``safe_filename`` of the file stem; `` (<id>)`` when the name is taken."""
    name = safe_filename(deck_stem(source_path))
    if clashes(name):
        return f"{name} ({source_id(source_path)})"
    return name


def import_note_path(imports_folder: str, project: str, target: str, deck: str) -> str:
    """``{ppt_imports}/<project>/<target>/<deck>.import.md`` (03 4.4)."""
    return SEPARATOR.join(
        (
            imports_folder.strip(SEPARATOR),
            folder_name(project),
            folder_name(target),
            f"{deck}{IMPORT_NOTE_SUFFIX}",
        )
    )
