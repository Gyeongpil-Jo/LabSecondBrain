"""The vault auditor: periodic checks and the weekly audit report (docs 03 6).

Every check is computed from the index (the ``notes``, ``props`` and ``links``
views, ``Indexer.unresolved_links()`` and ``Indexer.raw_properties_of()``), the
active profile and the files the core itself makes (link candidates, knowledge
notes and PPT import notes, read through ``knowledge_store``). No model is asked.
Raw data paths are only resolved under the read-only raw data root.

- ``VaultAuditor.summary()`` gives the eight counts of the Overview screen
  (05 3.14) and writes nothing.
- ``VaultAuditor.run(origin=...)`` renders ``backend/core_templates/
  weekly_audit.knap.md`` and writes ``{dashboards}/Weekly_Audit_<date>.md`` with
  ``write_generated`` as ``worker:vault_auditor``. A report a person edited is
  not overwritten: the writer keeps the new text pending and raises
  ``generated_blocked`` (02 chapter 4). The report holds no run time, so a rerun
  with the same result writes nothing (03 6.3).
- ``VaultAuditor.is_due()`` reads the latest ``date`` of the ``weekly_audit``
  notes in the vault; the start-up tick and every 60th tick queue a run when
  there is none or it is seven days old (03 6.4).

Links from audit reports are left out of the orphan check (03 6.2) and of the
broken-link check, so a report never changes the next report.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from backend.app_context import NOTIFICATIONS, AppContext, ServiceKey
from backend.core.clock import today_local
from backend.core.guardrails import GuardrailViolationError, WriteOrigin
from backend.core.knap_runner import KnapError, check_rendered, core_template_path
from backend.core.lineage_service import name_order_key, read_views
from backend.core.notifications import NotificationService
from backend.core.paths import (
    ExternalPathError,
    ExternalRoot,
    ExternalRoots,
    VaultPathConfig,
    resolve_external_path,
)
from backend.core.ppt_format import (
    CANDIDATE_TYPE,
    IMPORT_NOTE_TYPE,
    KNOWLEDGE_NOTE_TYPE,
    SLIDE_IMAGES_FOLDER,
    KnowledgeNoteFormatError,
    code_span,
    one_line,
    parse_knowledge_note,
)
from backend.core.profile_model import (
    AnalysisDef,
    AuditCheck,
    EntityDef,
    LocalizedText,
    ProfileSnapshot,
)
from backend.core.vault_indexer import (
    Indexer,
    PresetQueryError,
    TreeItem,
    UnresolvedLink,
)
from backend.core.vault_writer import (
    NameConflictError,
    VaultWriter,
    WriteBatch,
    WriteResult,
)
from backend.workers.jobs import (
    PRIORITY_HUMAN,
    PRIORITY_PERIODIC,
    Job,
    JobFailedError,
    JobOutcome,
)
from backend.workers.knowledge_store import (
    SEPARATOR,
    VaultSnapshot,
    note_name,
    parse_candidate,
    parse_deck,
    read_note_file,
)
from backend.workers.supervisor import (
    SUPERVISOR,
    WORKER_VAULT_AUDITOR,
    BaseWorker,
    JobContext,
    Tick,
    WorkerSupervisor,
)

logger = logging.getLogger(__name__)

JOB_KIND: Final = "vault_audit"
ORIGIN_DETAIL: Final = "worker:vault_auditor"
ACTION: Final = "weekly audit {date}"
REPORT_TYPE: Final = "weekly_audit"
REPORT_PREFIX: Final = "Weekly_Audit_"
NOTE_EXT: Final = ".md"
DASHBOARDS_ROLE: Final = "dashboards"
ATTACHMENTS_ROLE: Final = "attachments"
AUDIT_READY: Final = "audit_ready"
GENERATED_EDITED_CODE: Final = "generated_file_edited"
VAULT_NOT_READY_CODE: Final = "vault_not_ready"
INDEX_NOT_READY_CODE: Final = "index_not_ready"
NO_ACTIVE_PROFILE_CODE: Final = "no_active_profile"
NO_FOLDER_CODE: Final = "role_folder_missing"
RENDER_FAILED_MESSAGE: Final = "The weekly audit report did not render."

SCHEDULE_INTERVAL: Final = timedelta(days=7)
"""03 6.4 (검토 필요): a report older than this (or none) makes the audit due."""
MAX_LISTED_ROWS: Final = 50
"""03 6.3 (검토 필요): rows listed per section; the rest is "외 N건"."""
MAX_BODY_LINKS: Final = 20
"""03 6.2: broken body links and embeds listed before the rest is only counted."""
MAX_ID_PATTERN_NAME_CHARS: Final = 255
"""01 2.3: ``id_pattern`` applies only to basenames up to this length."""

QUALITY_CHECK_VALUE: Final = "check"
PROPERTY_LINK: Final = "property"
ENUM_TYPE: Final = "enum"
INVERSE_SEPARATOR: Final = "."
ITEM_SEPARATOR: Final = " · "
NFC: Final = "NFC"
UNKNOWN_TARGET_PREFIX: Final = "?"

# 01 chapter 5: the integrity codes in the table order, and their level.
WARNING: Final = "warning"
INFO: Final = "info"
MISSING_PARENT: Final = "missing_parent"
BROKEN_PARENT: Final = "broken_parent"
WRONG_PARENT_TYPE: Final = "wrong_parent_type"
BAD_CARDINALITY: Final = "bad_cardinality"
INVERSE_MISMATCH: Final = "inverse_mismatch"
REQUIRED_FIELD_MISSING: Final = "required_field_missing"
ENUM_VIOLATION: Final = "enum_violation"
NAME_PATTERN_MISMATCH: Final = "name_pattern_mismatch"
LINEAGE_CODES: Final = (
    MISSING_PARENT,
    BROKEN_PARENT,
    WRONG_PARENT_TYPE,
    BAD_CARDINALITY,
    INVERSE_MISMATCH,
    REQUIRED_FIELD_MISSING,
    ENUM_VIOLATION,
    NAME_PATTERN_MISMATCH,
)
LINEAGE_LEVELS: Final[Mapping[str, str]] = {
    MISSING_PARENT: WARNING,
    BROKEN_PARENT: WARNING,
    WRONG_PARENT_TYPE: WARNING,
    BAD_CARDINALITY: WARNING,
    INVERSE_MISMATCH: INFO,
    REQUIRED_FIELD_MISSING: WARNING,
    ENUM_VIOLATION: WARNING,
    NAME_PATTERN_MISMATCH: INFO,
}
NO_PLUGIN: Final = "no_plugin"
SQL_NOTE_COLUMN: Final = "note"
SQL_DETAIL_COLUMN: Final = "detail"
TYPE_MISMATCH_ISSUE: Final = "type_mismatch"
UNCERTAIN_ISSUE: Final = "uncertain"
FM_ERROR_STATE: Final = "error"
ALL_NOTES_LIMIT: Final = 1_000_000_000
"""``Indexer.tree`` limit that lists every file (the tree route cuts at 20,000)."""

# The report wording is Korean and fixed (03 6.3, 검토 필요).
TITLE_PENDING: Final = "분석 대기"
TITLE_QUALITY: Final = "품질 확인"
TITLE_CANDIDATES: Final = "미검토 후보"
TITLE_LINEAGE: Final = "계보 누락"
TITLE_BROKEN_LINKS: Final = "끊긴 링크"
TITLE_DATA_PATHS: Final = "빈 원본 경로"
TITLE_ORPHANS: Final = "고아 노트"
TITLE_VAULT_STATE: Final = "볼트 상태"
EMPTY_DATA_PATH: Final = "빈 값"
DATA_PATH_ERROR: Final = "원본 경로 오류"
LINE_INVALIDATED: Final = "무효화된 후보 {count}건"
LINE_STALE: Final = "`stale` 연결 {count}건"
LINE_CANDIDATE_INVALID: Final = "`candidate_invalid` {count}건"
LINE_BODY_LINKS: Final = "본문 링크와 임베드 {count}건 (앞 {shown}건만 적음)"
LINE_AMBIGUOUS: Final = "모호한 링크 {count}건"
LINE_SQL_ERROR: Final = "점검 SQL 오류 {code}"
LINE_FM_ERRORS: Final = "frontmatter 오류 노트 {count}건"
LINE_TYPE_MISMATCH: Final = "`type_mismatch` 값 {count}건"
LINE_UNCERTAIN: Final = "`⟦?⟧` 값 {count}건"
LINE_NFD: Final = "NFD 이름 {count}건"
LINE_SYMLINKS: Final = "심링크 {count}건"
LINE_PENDING: Final = "덮어쓰기가 막힌 생성 파일 {count}건"
LINE_SOURCE_MISSING: Final = "`source_missing` 가져오기 노트 {count}건"
LINE_NOT_RENDERED: Final = "`slides_rendered: false` 가져오기 노트 {count}건"
LINE_BROKEN_IMPORTS: Final = "형식이 깨진 가져오기 노트 {count}건"
LINE_SLIDE_STORAGE: Final = "{folder} 폴더 {folders}개, {size} 바이트"

SUMMARY_KEYS: Final = (
    "pending_analysis",
    "quality_check",
    "pending_candidates",
    "lineage_warnings",
    "broken_links",
    "data_path_issues",
    "orphans",
    "profile_issues",
)
REPORT_KEYS: Final = ("date", "profile", *SUMMARY_KEYS)


# --- results --------------------------------------------------------------------------


@dataclass(frozen=True)
class AuditSummary:
    """The eight counts of the report frontmatter (03 6.2, 05 3.14)."""

    pending_analysis: int = 0
    quality_check: int = 0
    pending_candidates: int = 0
    lineage_warnings: int = 0
    broken_links: int = 0
    data_path_issues: int = 0
    orphans: int = 0
    profile_issues: int = 0

    def to_dict(self) -> dict[str, int]:
        return {key: int(getattr(self, key)) for key in SUMMARY_KEYS}


@dataclass(frozen=True)
class AuditSection:
    """One ``## title (count)`` section of the report.

    ``lines`` are the finished list texts (without ``- ``); ``more`` is the
    number of rows the section counts but does not list ("외 N건").
    """

    title: str
    count: int
    lines: tuple[str, ...] = ()
    more: int = 0

    def variables(self) -> dict[str, JsonValue]:
        return {
            "title": self.title,
            "count": self.count,
            "items": list(self.lines),
            "more": self.more,
        }


@dataclass(frozen=True)
class AuditReport:
    """What one audit found: the counts and the sections in the 03 6.2 order."""

    date: str
    profile: str
    summary: AuditSummary
    sections: tuple[AuditSection, ...]

    def section(self, title: str) -> AuditSection | None:
        return next((item for item in self.sections if item.title == title), None)

    def variables(self) -> dict[str, JsonValue]:
        """The variables of ``weekly_audit.knap.md`` (wave-3A 1.7)."""
        return {
            "date": self.date,
            "profile": self.profile,
            **self.summary.to_dict(),
            "sections": [section.variables() for section in self.sections],
        }

    def frontmatter_values(self) -> dict[str, JsonValue]:
        return {"date": self.date, "profile": self.profile, **self.summary.to_dict()}


@dataclass(frozen=True)
class AuditRunResult:
    """``run()``: the report path, whether it was written, and the counts."""

    path: str
    written: bool
    summary: AuditSummary
    batch_ids: tuple[str, ...] = ()

    def to_result(self) -> dict[str, object]:
        """The ``vault_audit`` job result of 03 1.1."""
        return {
            "path": self.path,
            "written": self.written,
            "summary": self.summary.to_dict(),
        }


@dataclass(frozen=True)
class ReportListing:
    """One row of ``GET /api/audit/reports`` (05 3.14)."""

    path: str
    name: str
    date: str | None
    profile: str | None
    mtime: str
    sha256: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "name": self.name,
            "date": self.date,
            "profile": self.profile,
            "mtime": self.mtime,
            "sha256": self.sha256,
        }


# --- formatting -----------------------------------------------------------------------


def wikilink(name: str) -> str:
    return f"[[{name}]]"


def code(text: str) -> str:
    """A code span; an empty value cannot be one and is left out by callers."""
    return code_span(text)


def item(*parts: str | None) -> str:
    """Join the non-empty parts of one listed row with `` · ``."""
    return ITEM_SEPARATOR.join(part for part in parts if part)


def ko_text(text: LocalizedText) -> str:
    return text if isinstance(text, str) else text.ko


def listed_section(
    title: str,
    rows: Sequence[str],
    *,
    count: int | None = None,
    notes: Sequence[str] = (),
) -> AuditSection:
    """A section that lists up to ``MAX_LISTED_ROWS`` rows after its ``notes``.

    ``count`` defaults to the number of rows; rows the section counts but does
    not hand over (body links past the first 20) still go into "외 N건".
    """
    total = len(rows) if count is None else count
    shown = tuple(rows[:MAX_LISTED_ROWS])
    return AuditSection(title, total, (*notes, *shown), max(total - len(shown), 0))


def nonzero_lines(templates: Iterable[tuple[str, int]]) -> list[str]:
    """``template.format(count=n)`` for each ``n`` that is not zero."""
    return [template.format(count=count) for template, count in templates if count]


def nfc(text: str) -> str:
    return unicodedata.normalize(NFC, text)


# --- what the index says --------------------------------------------------------------


@dataclass(frozen=True)
class IndexedNote:
    note_id: int
    path: str
    name: str
    type: str | None


@dataclass(frozen=True)
class PropCell:
    """One ``props`` row: ``text`` and ``num`` are NULL for blank and ``⟦?⟧``."""

    prop_type: str
    text: str | None
    num: float | None
    idx: int | None


@dataclass(frozen=True)
class IndexedLink:
    src_id: int
    dst_name: str
    dst_id: int | None
    field: str | None
    kind: str


@dataclass
class IndexView:
    """The three views read once: notes, their properties and every link."""

    notes: dict[int, IndexedNote] = field(default_factory=dict)
    props: dict[int, dict[str, list[PropCell]]] = field(default_factory=dict)
    links: list[IndexedLink] = field(default_factory=list)

    def notes_of_types(self, types: Iterable[str]) -> list[IndexedNote]:
        wanted = set(types)
        found = [note for note in self.notes.values() if note.type in wanted]
        return sorted(found, key=note_order)

    def cells(self, note: IndexedNote, key: str) -> list[PropCell]:
        return self.props.get(note.note_id, {}).get(key, [])

    def text(self, note: IndexedNote, key: str) -> str | None:
        """The scalar text of ``key``; ``None`` when blank or ``⟦?⟧``."""
        scalar = [cell for cell in self.cells(note, key) if cell.idx is None]
        return scalar[0].text if scalar else None

    def filled(self, note: IndexedNote, key: str) -> bool:
        return any(
            cell.text is not None or cell.num is not None
            for cell in self.cells(note, key)
        )

    def listed(self, note: IndexedNote, key: str) -> bool:
        return any(cell.idx is not None for cell in self.cells(note, key))

    def values(self, note: IndexedNote) -> dict[str, JsonValue]:
        """Typed values for ``required_when`` (links keep their brackets)."""
        values: dict[str, JsonValue] = {}
        for key, cells in self.props.get(note.note_id, {}).items():
            items = sorted(
                (cell for cell in cells if cell.idx is not None),
                key=lambda cell: cell.idx or 0,
            )
            if items:
                values[key] = [cell_value(cell) for cell in items]
            else:
                values[key] = cell_value(cells[0]) if cells else None
        return values


def note_order(note: IndexedNote) -> tuple[str, str]:
    return name_order_key(note.name), note.path


def cell_value(cell: PropCell) -> JsonValue:
    if cell.text is None and cell.num is None:
        return None
    if cell.prop_type == "number":
        return cell.num
    if cell.prop_type == "bool":
        return bool(cell.num)
    if cell.prop_type == "link":
        return wikilink(cell.text or "")
    return cell.text


def load_view(connection: sqlite3.Connection) -> IndexView:
    view = IndexView()
    for note_id, path, name, note_type in connection.execute(
        "SELECT note_id, path, name, type FROM notes"
    ):
        view.notes[int(note_id)] = IndexedNote(int(note_id), path, name, note_type)
    for note_id, key, prop_type, text, num, idx in connection.execute(
        "SELECT note_id, key, type, text, num, idx FROM props"
    ):
        by_key = view.props.setdefault(int(note_id), {})
        by_key.setdefault(key, []).append(PropCell(prop_type, text, num, idx))
    for src_id, dst_name, dst_id, link_field, kind in connection.execute(
        "SELECT src_id, dst_name, dst_id, field, kind FROM links"
    ):
        view.links.append(
            IndexedLink(
                int(src_id),
                dst_name,
                int(dst_id) if dst_id is not None else None,
                link_field,
                kind,
            )
        )
    return view


# --- analysis sections (03 6.2 rows 1, 2 and 6) ---------------------------------------


def analysis_notes(view: IndexView, analysis: AnalysisDef | None) -> list[IndexedNote]:
    return view.notes_of_types([analysis.entity]) if analysis is not None else []


def pending_section(view: IndexView, profile: ProfileSnapshot) -> AuditSection:
    analysis = profile.analysis
    rows: list[str] = []
    for note in analysis_notes(view, analysis):
        assert analysis is not None
        if view.text(note, analysis.state_field) != analysis.pending_value:
            continue
        selector = view.text(note, analysis.selector_field)
        data_path = view.text(note, analysis.data_path_field)
        has_plugin = any(selector in plugin.when for plugin in profile.analysis_plugins)
        rows.append(
            item(
                wikilink(note.name),
                selector,
                code(data_path) if data_path else None,
                None if has_plugin else code(NO_PLUGIN),
            )
        )
    return listed_section(TITLE_PENDING, rows)


def quality_section(view: IndexView, profile: ProfileSnapshot) -> AuditSection:
    analysis = profile.analysis
    rows = [
        item(wikilink(note.name), view.text(note, analysis.selector_field))
        for note in analysis_notes(view, analysis)
        if analysis is not None
        and view.text(note, analysis.quality_field) == QUALITY_CHECK_VALUE
    ]
    return listed_section(TITLE_QUALITY, rows)


def data_path_section(
    view: IndexView, profile: ProfileSnapshot, roots: ExternalRoots
) -> AuditSection:
    """Blank data paths (``⟦?⟧`` included) and values the raw root refuses."""
    analysis = profile.analysis
    rows: list[str] = []
    for note in analysis_notes(view, analysis):
        assert analysis is not None
        value = view.text(note, analysis.data_path_field)
        if value is None:
            rows.append(item(wikilink(note.name), EMPTY_DATA_PATH))
            continue
        try:
            resolve_external_path("raw", value, roots=roots)
        except ExternalPathError as error:
            rows.append(
                item(
                    wikilink(note.name), DATA_PATH_ERROR, code(error.code), code(value)
                )
            )
    return listed_section(TITLE_DATA_PATHS, rows)


# --- link candidates (03 6.2 row 3) ---------------------------------------------------


@dataclass(frozen=True)
class CandidateCounts:
    rows: tuple[str, ...]
    invalidated: int
    invalid: int
    stale: int


def candidate_counts(snapshot: VaultSnapshot) -> CandidateCounts:
    rows: list[tuple[str, str]] = []
    invalidated = 0
    invalid = 0
    for tree_item in snapshot.items_of_type(CANDIDATE_TYPE):
        file = snapshot.read(tree_item.path)
        stored = parse_candidate(file) if file is not None else None
        if stored is None:
            invalid += 1
            continue
        record = stored.record
        if record.invalidated:
            invalidated += 1
        elif record.decision == "pending":
            line = item(wikilink(stored.name), code(record.target_note))
            rows.append((name_order_key(stored.name), line))
    rows.sort()
    return CandidateCounts(
        tuple(line for _, line in rows), invalidated, invalid, stale_links(snapshot)
    )


def stale_links(snapshot: VaultSnapshot) -> int:
    """Applied links whose evidence slide changed, over all knowledge notes."""
    count = 0
    for tree_item in snapshot.items_of_type(KNOWLEDGE_NOTE_TYPE):
        file = snapshot.read(tree_item.path)
        if file is None:
            continue
        try:
            note = parse_knowledge_note(file.text)
        except KnowledgeNoteFormatError:
            continue
        count += sum(1 for entry in note.entries if entry.stale)
    return count


def candidate_section(counts: CandidateCounts) -> AuditSection:
    notes = nonzero_lines(
        [
            (LINE_INVALIDATED, counts.invalidated),
            (LINE_STALE, counts.stale),
            (LINE_CANDIDATE_INVALID, counts.invalid),
        ]
    )
    return listed_section(TITLE_CANDIDATES, counts.rows, notes=notes)


# --- lineage (03 6.2 row 4, 01 chapter 5) ---------------------------------------------


@dataclass(frozen=True)
class LineageIssue:
    note: IndexedNote
    code: str
    field: str | None

    @property
    def level(self) -> str:
        return LINEAGE_LEVELS[self.code]

    def sort_key(self) -> tuple[int, str, str, int, str]:
        return (
            int(self.level != WARNING),
            name_order_key(self.note.name),
            self.note.path,
            LINEAGE_CODES.index(self.code),
            self.field or "",
        )

    def line(self) -> str:
        return item(
            wikilink(self.note.name),
            code(self.code),
            code(self.field) if self.field else None,
        )


class LineageChecker:
    """The integrity rules of 01 chapter 5 for the active profile's notes."""

    def __init__(
        self,
        view: IndexView,
        profile: ProfileSnapshot,
        required_keys: Callable[[str, Mapping[str, JsonValue]], Sequence[str]],
        patterns: Mapping[str, re.Pattern[str]],
    ) -> None:
        self._view = view
        self._profile = profile
        self._required_keys = required_keys
        self._patterns = patterns
        self._outgoing: dict[int, list[IndexedLink]] = {}
        for link in view.links:
            if link.kind == PROPERTY_LINK:
                self._outgoing.setdefault(link.src_id, []).append(link)

    def issues(self) -> list[LineageIssue]:
        found: list[LineageIssue] = []
        for note in self._view.notes_of_types(self._profile.entities):
            assert note.type is not None
            entity = self._profile.entities[note.type]
            found.extend(self._note_issues(note, entity))
        return sorted(found, key=LineageIssue.sort_key)

    def _note_issues(self, note: IndexedNote, entity: EntityDef) -> list[LineageIssue]:
        parents = self._parent_issues(note, entity)
        reported = {issue.field for issue in parents if issue.code == MISSING_PARENT}
        return [
            *parents,
            *self._inverse_issues(note, entity),
            *self._required_issues(note, reported),
            *self._enum_issues(note, entity),
            *self._name_issues(note),
        ]

    def _links(self, note: IndexedNote, key: str) -> list[IndexedLink]:
        return [
            link for link in self._outgoing.get(note.note_id, ()) if link.field == key
        ]

    def _target(self, link: IndexedLink) -> IndexedNote | None:
        return self._view.notes.get(link.dst_id) if link.dst_id is not None else None

    def _parent_issues(
        self, note: IndexedNote, entity: EntityDef
    ) -> list[LineageIssue]:
        issues: list[LineageIssue] = []
        for parent in entity.parent_link_fields:
            key = parent.field
            links = self._links(note, key)
            targets = [self._target(link) for link in links]
            if parent.required and not links and not self._view.filled(note, key):
                issues.append(LineageIssue(note, MISSING_PARENT, key))
            if any(target is None for target in targets):
                issues.append(LineageIssue(note, BROKEN_PARENT, key))
            if any(t is not None and t.type != parent.parent for t in targets):
                issues.append(LineageIssue(note, WRONG_PARENT_TYPE, key))
            if parent.cardinality == "one" and self._view.listed(note, key):
                issues.append(LineageIssue(note, BAD_CARDINALITY, key))
        return issues

    def _inverse_issues(
        self, note: IndexedNote, entity: EntityDef
    ) -> list[LineageIssue]:
        issues: list[LineageIssue] = []
        for declared in entity.fields:
            if declared.inverse_of is None:
                continue
            child_type, _, child_field = declared.inverse_of.partition(
                INVERSE_SEPARATOR
            )
            listed = {
                (
                    str(link.dst_id)
                    if self._target(link) is not None
                    else UNKNOWN_TARGET_PREFIX + link.dst_name
                )
                for link in self._links(note, declared.key)
            }
            actual = {
                str(link.src_id)
                for link in self._view.links
                if link.kind == PROPERTY_LINK
                and link.dst_id == note.note_id
                and link.field == child_field
                and self._view.notes[link.src_id].type == child_type
            }
            if listed != actual:
                issues.append(LineageIssue(note, INVERSE_MISMATCH, declared.key))
        return issues

    def _required_issues(
        self, note: IndexedNote, reported: set[str | None]
    ) -> list[LineageIssue]:
        assert note.type is not None
        required = self._required_keys(note.type, self._view.values(note))
        return [
            LineageIssue(note, REQUIRED_FIELD_MISSING, key)
            for key in required
            if key not in reported and not self._view.filled(note, key)
        ]

    def _enum_issues(self, note: IndexedNote, entity: EntityDef) -> list[LineageIssue]:
        issues: list[LineageIssue] = []
        for declared in entity.fields:
            if declared.type != ENUM_TYPE:
                continue
            allowed = entity.allowed_values(declared.key)
            value = self._view.text(note, declared.key)
            if allowed and value is not None and value not in allowed:
                issues.append(LineageIssue(note, ENUM_VIOLATION, declared.key))
        return issues

    def _name_issues(self, note: IndexedNote) -> list[LineageIssue]:
        pattern = self._patterns.get(note.type or "")
        name = nfc(note.name)
        if pattern is None or len(name) > MAX_ID_PATTERN_NAME_CHARS:
            return []
        if pattern.fullmatch(name) is not None:
            return []
        return [LineageIssue(note, NAME_PATTERN_MISMATCH, None)]


def lineage_section(issues: Sequence[LineageIssue]) -> AuditSection:
    return listed_section(TITLE_LINEAGE, [issue.line() for issue in issues])


# --- links (03 6.2 rows 5 and 7) ------------------------------------------------------


@dataclass(frozen=True)
class BrokenLinks:
    property_rows: tuple[str, ...]
    body_rows: tuple[str, ...]
    ambiguous: int

    @property
    def count(self) -> int:
        return len(self.property_rows) + len(self.body_rows)


def broken_links(
    unresolved: Iterable[UnresolvedLink], report_paths: frozenset[str]
) -> BrokenLinks:
    """Broken (not ambiguous) links outside audit reports, and the ambiguous count."""
    property_rows: list[str] = []
    body_rows: list[str] = []
    ambiguous = 0
    for link in unresolved:
        if link.src_path in report_paths:
            continue
        if link.ambiguous:
            ambiguous += 1
            continue
        source = wikilink(note_name(link.src_path))
        if link.kind == PROPERTY_LINK:
            target = f"{link.field}: {link.dst_name}" if link.field else link.dst_name
            property_rows.append(item(source, code(target)))
        else:
            body_rows.append(item(source, code(link.dst_name)))
    return BrokenLinks(tuple(property_rows), tuple(body_rows), ambiguous)


def broken_link_section(links: BrokenLinks) -> AuditSection:
    shown_body = links.body_rows[:MAX_BODY_LINKS]
    notes = nonzero_lines([(LINE_AMBIGUOUS, links.ambiguous)])
    if links.body_rows:
        body = LINE_BODY_LINKS.format(count=len(links.body_rows), shown=len(shown_body))
        notes.insert(0, body)
    return listed_section(
        TITLE_BROKEN_LINKS,
        [*links.property_rows, *shown_body],
        count=links.count,
        notes=notes,
    )


def orphans(view: IndexView, profile: ProfileSnapshot) -> list[IndexedNote]:
    """Entity notes without a resolved link out and without a link in.

    Links from ``weekly_audit`` reports do not count; a note's link to itself
    neither.
    """
    linked: set[int] = set()
    for link in view.links:
        if link.dst_id is None or link.dst_id == link.src_id:
            continue
        linked.add(link.src_id)
        source = view.notes.get(link.src_id)
        if source is not None and source.type != REPORT_TYPE:
            linked.add(link.dst_id)
    return [
        note
        for note in view.notes_of_types(profile.entities)
        if note.note_id not in linked
    ]


def orphan_section(notes: Sequence[IndexedNote]) -> AuditSection:
    return listed_section(TITLE_ORPHANS, [wikilink(note.name) for note in notes])


# --- profile checks (03 6.2 row 8) ----------------------------------------------------


def profile_check_section(indexer: Indexer, check: AuditCheck) -> AuditSection:
    """The rows of one ``audit_checks`` SQL: ``note`` and the optional ``detail``."""
    title = ko_text(check.title)
    try:
        result = indexer.run_preset_sql(check.sql, {})
    except PresetQueryError as error:
        logger.warning("audit check %s failed: %s", check.id, error.code)
        line = LINE_SQL_ERROR.format(code=code(error.code))
        return AuditSection(title, 0, (line,))
    if SQL_NOTE_COLUMN not in result.columns:
        return AuditSection(title, 0)
    note_at = result.columns.index(SQL_NOTE_COLUMN)
    detail_at = (
        result.columns.index(SQL_DETAIL_COLUMN)
        if SQL_DETAIL_COLUMN in result.columns
        else None
    )
    found: list[tuple[str, str, str]] = []
    for row in result.rows:
        note = row[note_at]
        if note is None:
            continue
        detail = row[detail_at] if detail_at is not None else None
        detail_text = one_line(str(detail)) if detail is not None else ""
        line = item(wikilink(str(note)), code(detail_text) if detail_text else None)
        found.append((name_order_key(str(note)), detail_text, line))
    found.sort()
    return listed_section(title, [line for _, _, line in found])


# --- vault state (03 6.2 row 9) -------------------------------------------------------


@dataclass(frozen=True)
class VaultStateCounts:
    fm_errors: int = 0
    type_mismatches: int = 0
    uncertain: int = 0
    nfd_names: int = 0
    symlinks: int = 0
    pending: int = 0
    source_missing: int = 0
    not_rendered: int = 0
    broken_imports: int = 0
    slide_folder: str = ""
    slide_folders: int = 0
    slide_bytes: int = 0

    @property
    def problems(self) -> int:
        return (
            self.fm_errors
            + self.type_mismatches
            + self.uncertain
            + self.nfd_names
            + self.symlinks
            + self.pending
            + self.source_missing
            + self.not_rendered
            + self.broken_imports
        )


def vault_state_section(counts: VaultStateCounts) -> AuditSection:
    lines = nonzero_lines(
        [
            (LINE_FM_ERRORS, counts.fm_errors),
            (LINE_TYPE_MISMATCH, counts.type_mismatches),
            (LINE_UNCERTAIN, counts.uncertain),
            (LINE_NFD, counts.nfd_names),
            (LINE_SYMLINKS, counts.symlinks),
            (LINE_PENDING, counts.pending),
            (LINE_SOURCE_MISSING, counts.source_missing),
            (LINE_NOT_RENDERED, counts.not_rendered),
            (LINE_BROKEN_IMPORTS, counts.broken_imports),
        ]
    )
    if counts.slide_folders:
        lines.append(
            LINE_SLIDE_STORAGE.format(
                folder=code(counts.slide_folder),
                folders=counts.slide_folders,
                size=counts.slide_bytes,
            )
        )
    return AuditSection(TITLE_VAULT_STATE, counts.problems, tuple(lines))


def property_issue_counts(indexer: Indexer, paths: Iterable[str]) -> tuple[int, int]:
    """``(type_mismatch, ⟦?⟧)`` properties, one per note and key."""
    mismatched: set[tuple[str, str]] = set()
    uncertain: set[tuple[str, str]] = set()
    for path, rows in indexer.raw_properties_of(paths).items():
        for row in rows:
            if row.issue == TYPE_MISMATCH_ISSUE:
                mismatched.add((path, row.key))
            elif row.issue == UNCERTAIN_ISSUE:
                uncertain.add((path, row.key))
    return len(mismatched), len(uncertain)


def disk_name_counts(root: Path, indexer: Indexer) -> tuple[int, int]:
    """``(NFD names, symlinks)`` of the vault outside the 02 9.5 exclusions.

    Reads folder listings only; symlinks are counted and never followed.
    """
    nfd_names = 0
    symlinks = 0
    folders: list[tuple[Path, str]] = [(root, "")]
    while folders:
        folder, rel = folders.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            entry_rel = f"{rel}{SEPARATOR}{entry.name}" if rel else entry.name
            if indexer.is_excluded(entry_rel):
                continue
            if nfc(entry.name) != entry.name:
                nfd_names += 1
            if entry.is_symlink():
                symlinks += 1
            elif entry.is_dir(follow_symlinks=False):
                folders.append((Path(entry.path), entry_rel))
    return nfd_names, symlinks


def import_note_counts(snapshot: VaultSnapshot) -> tuple[int, int, int]:
    """``(source_missing, slides not rendered, broken)`` PPT import notes."""
    missing = not_rendered = broken = 0
    for tree_item in snapshot.items_of_type(IMPORT_NOTE_TYPE):
        file = snapshot.read(tree_item.path)
        deck = parse_deck(file) if file is not None else None
        if deck is None:
            broken += 1
            continue
        frontmatter = deck.note.frontmatter
        missing += int(frontmatter.source_missing)
        not_rendered += int(not frontmatter.slides_rendered)
    return missing, not_rendered, broken


def slide_storage(attachments: Sequence[TreeItem], folder: str) -> tuple[int, int]:
    """``(deck folders, total bytes)`` under ``{attachments}/PPT_Imports``."""
    prefix = nfc(folder).casefold() + SEPARATOR
    decks: set[str] = set()
    size = 0
    for attachment in attachments:
        path = nfc(attachment.path)
        if not path.casefold().startswith(prefix):
            continue
        rest = path[len(prefix) :]
        if SEPARATOR in rest:
            decks.add(rest.split(SEPARATOR, 1)[0])
        size += attachment.size
    return len(decks), size


# --- the auditor ----------------------------------------------------------------------


class VaultAuditor(BaseWorker):
    """The worker of 03 6: kind ``vault_audit``; ``summary()`` for the Overview."""

    name = WORKER_VAULT_AUDITOR
    kinds = (JOB_KIND,)

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx
        settings = ctx.settings
        self._roots = ExternalRoots(
            raw=ExternalRoot(settings.raw_data_path, settings.host_paths.raw),
            ppt_watch=ExternalRoot(
                settings.ppt_watch_path, settings.host_paths.ppt_watch
            ),
        )

    # --- Worker -----------------------------------------------------------------

    def on_tick(self, tick: Tick) -> Sequence[Job]:
        """The weekly schedule: checked at start-up and every 60th tick (6.4)."""
        if not tick.checks_audit or not self.is_due():
            return ()
        job = Job(
            JOB_KIND,
            today_local().isoformat(),
            WriteOrigin.AGENT,
            priority=PRIORITY_PERIODIC,
        )
        return (job,)

    def run(self, job: Job, context: JobContext) -> JobOutcome:
        try:
            result = self.run_audit(origin=job.origin)
        except KnapError as error:
            return JobOutcome.failed(error.code, RENDER_FAILED_MESSAGE)
        return JobOutcome.succeeded(result.to_result(), result.batch_ids)

    # --- public contract (6.1) --------------------------------------------------

    def summary(self) -> AuditSummary:
        """The eight counts, computed now; nothing is written (05 3.14)."""
        return self.report().summary

    def is_due(self) -> bool:
        """No report in the vault, or the latest one is seven days old (6.4)."""
        latest = self.last_report_date()
        return latest is None or today_local() - latest >= SCHEDULE_INTERVAL

    def last_report_date(self) -> date | None:
        """The latest ``date`` of the ``weekly_audit`` notes in the vault."""
        dates = [
            parsed
            for listing in self.reports()
            if (parsed := _parse_date(listing.date)) is not None
        ]
        return max(dates, default=None)

    def run_audit(self, *, origin: WriteOrigin) -> AuditRunResult:
        """``run(*, origin)`` of 6.1: audit, render and write today's report."""
        writer = self._writer()
        report = self.report()
        path = self.report_path(report.date)
        if origin is WriteOrigin.AGENT and writer.is_held(path):
            return AuditRunResult(path, False, report.summary)
        text = self.render(report)
        action = ACTION.format(date=report.date)
        with writer.batch(origin, ORIGIN_DETAIL, action) as batch:
            result = _write_report(batch, path, text)
        batch_ids = (batch.id,) if batch.changed else ()
        written = result is not None and result.changed
        if result is not None and written and result.after_sha256 is not None:
            self._notify_ready(path, report.date, result.after_sha256)
        return AuditRunResult(path, written, report.summary, batch_ids)

    # --- computing ----------------------------------------------------------------

    def report(self) -> AuditReport:
        """Every check of 6.2 for the active profile, without writing."""
        profile = self._profile()
        indexer = self._indexer()
        with read_views(indexer) as connection:
            view = load_view(connection)
        snapshot = VaultSnapshot(indexer, self._paths())
        report_paths = frozenset(
            item.path for item in snapshot.items_of_type(REPORT_TYPE)
        )
        lineage = LineageChecker(
            view,
            profile,
            self._ctx.registry.required_keys,
            dict(self._ctx.registry.id_patterns()),
        ).issues()
        links = broken_links(indexer.unresolved_links(), report_paths)
        lonely = orphans(view, profile)
        pending = pending_section(view, profile)
        quality = quality_section(view, profile)
        candidates = candidate_section(candidate_counts(snapshot))
        data_paths = data_path_section(view, profile, self._roots)
        checks = [profile_check_section(indexer, c) for c in profile.audit_checks]
        sections = (
            pending,
            quality,
            candidates,
            lineage_section(lineage),
            broken_link_section(links),
            data_paths,
            orphan_section(lonely),
            *checks,
            vault_state_section(self._vault_state(indexer, snapshot, profile)),
        )
        summary = AuditSummary(
            pending_analysis=pending.count,
            quality_check=quality.count,
            pending_candidates=candidates.count,
            lineage_warnings=sum(1 for issue in lineage if issue.level == WARNING),
            broken_links=links.count,
            data_path_issues=data_paths.count,
            orphans=len(lonely),
            profile_issues=sum(section.count for section in checks),
        )
        return AuditReport(today_local().isoformat(), profile.id, summary, sections)

    def render(self, report: AuditReport) -> str:
        """The report through the core template, re-read before it is written."""
        output = self._ctx.knap.render(
            core_template_path(REPORT_TYPE), report.variables()
        ).output
        check_rendered(
            output,
            note_type=REPORT_TYPE,
            expected=report.frontmatter_values(),
            allowed_keys=REPORT_KEYS,
        )
        return output

    def report_path(self, report_date: str) -> str:
        folder = self._profile().folders.get(DASHBOARDS_ROLE)
        if not folder:
            raise JobFailedError(NO_FOLDER_CODE, "No dashboards folder.")
        name = f"{REPORT_PREFIX}{report_date}{NOTE_EXT}"
        return f"{folder.strip(SEPARATOR)}{SEPARATOR}{name}"

    def reports(self, limit: int | None = None) -> list[ReportListing]:
        """The ``weekly_audit`` notes of the vault, latest date first (05 3.14)."""
        with read_views(self._indexer()) as connection:
            rows = connection.execute(
                "SELECT n.path, n.name, n.mtime, d.text, p.text FROM notes n"
                " LEFT JOIN props d ON d.note_id = n.note_id AND d.key = 'date'"
                " AND d.idx IS NULL"
                " LEFT JOIN props p ON p.note_id = n.note_id AND p.key = 'profile'"
                " AND p.idx IS NULL"
                " WHERE n.type = :type",
                {"type": REPORT_TYPE},
            ).fetchall()
        rows.sort(key=lambda row: (row[3] or "", row[0]), reverse=True)
        chosen = rows if limit is None else rows[:limit]
        paths = self._paths()
        listings: list[ReportListing] = []
        for path, name, mtime, report_date, profile in chosen:
            file = read_note_file(paths, path)
            sha256 = file.sha256 if file is not None else None
            listings.append(
                ReportListing(path, name, report_date, profile, mtime, sha256)
            )
        return listings

    def _vault_state(
        self, indexer: Indexer, snapshot: VaultSnapshot, profile: ProfileSnapshot
    ) -> VaultStateCounts:
        notes = snapshot.items()
        mismatched, uncertain = property_issue_counts(
            indexer, (note.path for note in notes)
        )
        nfd_names, symlinks = disk_name_counts(self._paths().root, indexer)
        missing, not_rendered, broken = import_note_counts(snapshot)
        attachments = profile.folders.get(ATTACHMENTS_ROLE, "").strip(SEPARATOR)
        slide_folder = f"{attachments}{SEPARATOR}{SLIDE_IMAGES_FOLDER}"
        stored = indexer.tree(kinds=("attachment",), limit=ALL_NOTES_LIMIT).items
        slide_folders, slide_bytes = slide_storage(stored, slide_folder)
        pending = self._ctx.vault_state.pending.list()
        return VaultStateCounts(
            fm_errors=sum(1 for note in notes if note.fm_state == FM_ERROR_STATE),
            type_mismatches=mismatched,
            uncertain=uncertain,
            nfd_names=nfd_names,
            symlinks=symlinks,
            pending=sum(1 for entry in pending if not entry.dismissed),
            source_missing=missing,
            not_rendered=not_rendered,
            broken_imports=broken,
            slide_folder=slide_folder,
            slide_folders=slide_folders,
            slide_bytes=slide_bytes,
        )

    # --- services -----------------------------------------------------------------

    def _profile(self) -> ProfileSnapshot:
        registry = self._ctx.registry
        profile_id = registry.active_id()
        if profile_id is None:
            raise JobFailedError(NO_ACTIVE_PROFILE_CODE, "No profile is active.")
        return registry.get(profile_id)

    def _indexer(self) -> Indexer:
        indexer = self._ctx.indexer
        if indexer is None or indexer.status != "ready":
            raise JobFailedError(INDEX_NOT_READY_CODE, "The index is not ready.")
        return indexer

    def _writer(self) -> VaultWriter:
        writer = self._ctx.writer
        if writer is None:
            raise JobFailedError(VAULT_NOT_READY_CODE, "The vault is not ready.")
        return writer

    def _paths(self) -> VaultPathConfig:
        writer = self._ctx.writer
        if writer is not None:
            return writer.paths
        return VaultPathConfig(root=self._ctx.vault_state.vault_path)

    def _notify_ready(self, path: str, report_date: str, sha256: str) -> None:
        notifier = self._ctx.services.find(NOTIFICATIONS)
        if isinstance(notifier, NotificationService):
            notifier.notify(
                AUDIT_READY, {"path": path, "date": report_date}, sha256, path=path
            )


def _parse_date(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _write_report(batch: WriteBatch, path: str, text: str) -> WriteResult | None:
    """Write the report; ``None`` when a person's edit keeps it (02 chapter 4)."""
    try:
        return batch.write_generated(path, text)
    except GuardrailViolationError as error:
        if error.code != GENERATED_EDITED_CODE:
            raise
        logger.info("audit report %s was edited; the new text is pending", path)
    except NameConflictError:
        logger.warning("audit report name of %s is taken", path)
    return None


# --- jobs and installation (wave-3 preface) -------------------------------------------


def audit_job(report_date: str) -> Job:
    """``POST /api/audit/run``: a person's audit, whatever the date (6.4)."""
    return Job(
        JOB_KIND, report_date, WriteOrigin.HUMAN_TRIGGERED, priority=PRIORITY_HUMAN
    )


VAULT_AUDITOR: Final = ServiceKey("vault_auditor", VaultAuditor)


def install(ctx: AppContext) -> None:
    """Register the auditor with the supervisor (when there is one) and as a service."""
    auditor = VaultAuditor(ctx)
    supervisor = ctx.services.find(SUPERVISOR)
    if isinstance(supervisor, WorkerSupervisor):
        supervisor.register(auditor)
    ctx.services.register(VAULT_AUDITOR, auditor)


__all__ = [
    "JOB_KIND",
    "ORIGIN_DETAIL",
    "VAULT_AUDITOR",
    "AuditReport",
    "AuditRunResult",
    "AuditSection",
    "AuditSummary",
    "ReportListing",
    "VaultAuditor",
    "audit_job",
    "install",
]
