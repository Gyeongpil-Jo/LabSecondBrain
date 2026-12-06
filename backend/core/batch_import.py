"""Batch import of notes from CSV, JSON, BibTeX and CSL-JSON (docs 03 2.3, 05 3.4).

``BatchImportService.preview`` checks the upload, maps its columns to the fields
of one entity, converts every row to the declared types, names the notes (01 4)
and renders the rows that passed into a staging folder with ``knap batch``. It
writes nothing into the vault. ``commit`` then creates the ``ok`` rows in one
``human_triggered`` batch (``api:templates.batch``), so one import is one
``[agent]`` commit and one rollback.

The single-note flow of ``backend.core.note_creation`` is reused for value
conversion, defaults and ``default_query``, the name rule, template variables,
``check_rendered`` and ``fill_required``. A row whose ``{seq}`` changed between
preview and commit is rendered again with ``NoteCreator.render_note``.

Previews live in ``BatchPreviewStore`` (memory plus ``<STATE_PATH>/tmp/batch/
<job_id>/``) for 30 minutes; ``tmp/`` is emptied at start-up (02 8.2). The
``job_id`` is the preview's id, not a worker ``Job``.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import shutil
import threading
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import ClassVar, Final, Literal, TypeAlias
from urllib.parse import urlsplit, urlunsplit

from backend.core.bibtex import (
    BibtexError,
    Reference,
    find_doi,
    parse_bibtex,
    reference_from_entry,
)
from backend.core.clock import now_local
from backend.core.git_manager import new_batch_id
from backend.core.guardrails import (
    GuardrailViolationError,
    WriteIntent,
    WriteOp,
    WriteOrigin,
)
from backend.core.knap_runner import (
    KnapDataError,
    KnapDiagnostic,
    KnapOutputError,
    KnapRunner,
    check_rendered,
)
from backend.core.note_creation import (
    EMPTY_BY_TYPE,
    FORM_OWNER,
    PLUGIN_OWNER,
    EntityForm,
    FormRef,
    NoteCreationError,
    NoteCreator,
    ParamInvalidError,
    PreparedNote,
    UnknownLinkTargetError,
    ValueConverter,
    _check_name,
    default_value,
    form_field_keys,
    name_plan,
)
from backend.core.note_file import LIST_FIELD_TYPES, is_empty_value
from backend.core.paths import (
    ExternalPathError,
    ExternalRoot,
    ExternalRoots,
    resolve_external_path,
)
from backend.core.profile_model import (
    EntityDef,
    FieldDef,
    LiteratureDef,
    ProfileSnapshot,
)
from backend.core.profile_registry import ProfileRegistry
from backend.core.profile_rules import FIELD_TOKEN_PATTERN, TOKEN_PATTERN
from backend.core.vault_indexer import Indexer
from backend.core.vault_writer import (
    NameConflictError,
    NoteExistsError,
    SequenceExhaustedError,
    VaultWriter,
    WriteBatch,
)
from backend.plugin_api import JsonValue

__all__ = [
    "MAX_COLUMNS",
    "MAX_ROWS",
    "MAX_UPLOAD_BYTES",
    "ORIGIN_DETAIL",
    "PREVIEW_TTL",
    "BatchCommitResult",
    "BatchHasErrorsError",
    "BatchImportError",
    "BatchImportService",
    "BatchParamInvalidError",
    "BatchPartiallyCommittedError",
    "BatchPreview",
    "BatchPreviewStore",
    "BatchRow",
    "DuplicateColumnError",
    "EntityNotImportableError",
    "ImportExpiredError",
    "ImportFormat",
    "RowError",
    "TooManyRenderErrorsError",
    "UploadInvalidError",
    "UploadTooLargeError",
    "citekey_for",
    "reference_identity",
]

logger = logging.getLogger(__name__)

ORIGIN_DETAIL: Final = "api:templates.batch"
MAX_UPLOAD_BYTES: Final = 5 * 1024 * 1024
MAX_ROWS: Final = 2000
MAX_COLUMNS: Final = 1000
"""Columns of a CSV header or keys across a JSON upload (03 2.3, review fix)."""
PREVIEW_TTL: Final = timedelta(minutes=30)
MAX_RENDER_ERRORS: Final = 10
"""More render failures than this reject the whole preview (03 2.3 step 6)."""

ImportFormat: TypeAlias = Literal["csv", "json", "bibtex", "csl_json"]
RowStatus: TypeAlias = Literal["ok", "error", "conflict"]
LITERATURE_FORMATS: Final = frozenset({"bibtex", "csl_json"})
TABLE_FORMATS: Final = frozenset({"csv", "json"})

STATE_TMP_DIRNAME: Final = "tmp"
STAGING_DIRNAME: Final = "batch"
UPLOAD_FILENAME: Final = "upload"
COLUMN_MAP_FILENAME: Final = "column_map.json"
OUT_DIR_PREFIX: Final = "out-"
UTF8_WITH_BOM: Final = "utf-8-sig"

NAME_COLUMN: Final = "name"
ENTITY_PARAM: Final = "entity"
FORMAT_PARAM: Final = "format"
LIST_SEPARATOR: Final = ";"
PROBE_TOKEN: Final = "x"
SEPARATOR: Final = "/"
BOOL_TEXT: Final[Mapping[str, bool]] = {
    "true": True,
    "false": False,
    "1": True,
    "0": False,
}
CONVERSION_CODES: Final[Mapping[str, str]] = {
    "number": "bad_number",
    "bool": "bad_bool",
    "date": "bad_date",
    "datetime": "bad_datetime",
    "enum": "enum_violation",
}
DEFAULT_CONVERSION_CODE: Final = "param_invalid"
CONFLICT_CODES: Final = frozenset({"name_conflict", "duplicate_in_upload"})
BAD_PATH: Final = "bad_path"
RAW_NOT_FOUND: Final = "raw_not_found"
RENDER_ERROR: Final = "render_error"
RENDER_OUTPUT_INVALID: Final = "render_output_invalid"
NAME_CONFLICT: Final = "name_conflict"
DUPLICATE_IN_UPLOAD: Final = "duplicate_in_upload"
SEQUENCE_EXHAUSTED: Final = "sequence_exhausted"
CITEKEY_SUFFIXED: Final = "citekey_suffixed"
INTERNAL_CAUSE: Final = "internal"

CITEKEY_FOREIGN_CHARS: Final = re.compile(r"[^a-z0-9_-]")
SLUG_FOREIGN_CHARS: Final = re.compile(r"[^a-z0-9]")
TITLE_STOPWORDS: Final = frozenset(
    {"a", "an", "the", "on", "of", "in", "for", "and", "to"}
)
CITEKEY_SUFFIXES: Final = "abcdefghijklmnopqrstuvwxyz"
ANONYMOUS_AUTHOR: Final = "anon"
NO_YEAR: Final = "nd"
YEAR_DIGITS: Final = 4
AUTHOR_TOKEN: Final = "{author}"
YEAR_TOKEN: Final = "{year}"
WORD_TOKEN: Final = "{word}"
_YEAR_IN_TEXT: Final = re.compile(r"[0-9]{4}")
_WHITESPACE: Final = re.compile(r"\s+")


# --- errors -------------------------------------------------------------------------


class BatchImportError(Exception):
    """A refused upload or commit; ``code`` is the docs 05 1.2 code."""

    code: ClassVar[str] = "validation_error"

    def __init__(
        self, message: str, *, details: Mapping[str, object] | None = None
    ) -> None:
        super().__init__(message)
        self.details: dict[str, object] | None = (
            dict(details) if details is not None else None
        )


class UploadInvalidError(BatchImportError):
    """The file cannot be read as the chosen format (422 ``validation_error``)."""

    code = "validation_error"


class UploadTooLargeError(BatchImportError):
    """More than 5 MiB or 2,000 rows (413 ``size_limit``)."""

    code = "size_limit"


class BatchParamInvalidError(BatchImportError):
    code = "param_invalid"


class EntityNotImportableError(BatchImportError):
    code = "entity_not_importable"


class DuplicateColumnError(BatchImportError):
    code = "duplicate_column"


class TooManyRenderErrorsError(BatchImportError):
    code = "too_many_render_errors"


class BatchHasErrorsError(BatchImportError):
    code = "batch_has_errors"


class ImportExpiredError(BatchImportError):
    code = "import_expired"


class BatchPartiallyCommittedError(BatchImportError):
    """A commit stopped after some rows were created and committed.

    ``details``: ``batch_id`` (roll it back with ``POST /api/git/rollback``),
    ``created`` (the paths written) and ``cause`` (the stopping error's code).
    """

    code = "batch_partially_committed"


# --- results ------------------------------------------------------------------------


@dataclass(frozen=True)
class RowError:
    code: str
    field: str | None
    message: str

    def to_dict(self) -> dict[str, object]:
        return {"code": self.code, "field": self.field, "message": self.message}


@dataclass(frozen=True)
class BatchRow:
    """One row of ``BatchPreview.rows``; ``row`` counts data rows from 1."""

    row: int
    status: RowStatus
    name: str | None
    path: str | None
    filled_keys: tuple[str, ...]
    warnings: tuple[str, ...]
    errors: tuple[RowError, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "row": self.row,
            "status": self.status,
            "name": self.name,
            "path": self.path,
            "filled_keys": list(self.filled_keys),
            "warnings": list(self.warnings),
            "errors": [error.to_dict() for error in self.errors],
        }


@dataclass(frozen=True)
class BatchPreview:
    """``BatchPreview`` of docs 03 2.3; nothing was written into the vault."""

    job_id: str
    entity: str
    total: int
    ok: int
    errors: int
    conflicts: int
    ignored_columns: list[str]
    expires_at: str
    rows: tuple[BatchRow, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "job_id": self.job_id,
            "entity": self.entity,
            "total": self.total,
            "ok": self.ok,
            "errors": self.errors,
            "conflicts": self.conflicts,
            "ignored_columns": list(self.ignored_columns),
            "expires_at": self.expires_at,
            "rows": [row.to_dict() for row in self.rows],
        }


@dataclass(frozen=True)
class BatchCommitResult:
    """``skipped`` holds the rows not created, by row number, with their code."""

    batch_id: str
    created: list[str]
    skipped: list[dict[str, object]]

    def to_dict(self) -> dict[str, object]:
        return {
            "batch_id": self.batch_id,
            "created": list(self.created),
            "skipped": [dict(item) for item in self.skipped],
        }


# --- working state of one row ---------------------------------------------------------


@dataclass
class _Row:
    """A row through conversion, naming and staging."""

    number: int
    given: dict[str, JsonValue] = field(default_factory=dict)
    requested_name: str | None = None
    errors: list[RowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    prepared: PreparedNote | None = None
    render_failed: RowError | None = None
    # naming (recomputed for every staging attempt)
    name_errors: list[RowError] = field(default_factory=list)
    seq: int | None = None
    note_name: str | None = None
    path: str | None = None
    # staging
    text: str | None = None
    filled_keys: tuple[str, ...] = ()
    render_warnings: list[str] = field(default_factory=list)

    def all_errors(self) -> list[RowError]:
        failed = [self.render_failed] if self.render_failed is not None else []
        return [*self.errors, *self.name_errors, *failed]

    @property
    def is_candidate(self) -> bool:
        """Converted and prepared, and knap did not refuse it."""
        return self.prepared is not None and self.render_failed is None

    @property
    def status(self) -> RowStatus:
        errors = self.all_errors()
        if not errors:
            return "ok"
        if all(error.code in CONFLICT_CODES for error in errors):
            return "conflict"
        return "error"

    def result(self) -> BatchRow:
        return BatchRow(
            row=self.number,
            status=self.status,
            name=self.note_name,
            path=self.path,
            filled_keys=self.filled_keys if self.status == "ok" else (),
            warnings=tuple([*self.warnings, *self.render_warnings]),
            errors=tuple(self.all_errors()),
        )


@dataclass(frozen=True)
class _StagedRow:
    """An ``ok`` row ready to be created at commit."""

    number: int
    prepared: PreparedNote
    seq: int | None
    path: str
    text: str


@dataclass(frozen=True)
class _StagedImport:
    job_id: str
    entity: str
    rows: tuple[_StagedRow, ...]
    problems: tuple[tuple[int, str], ...]
    expires_at: datetime


# --- the preview store ----------------------------------------------------------------


class BatchPreviewStore:
    """Previews of one application: in memory, staged under ``root/<job_id>/``."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._items: dict[str, _StagedImport] = {}
        self._lock = threading.Lock()

    @classmethod
    def for_state(cls, state_path: Path) -> BatchPreviewStore:
        """The store under ``<STATE_PATH>/tmp/batch`` (03 1.4, 2.3)."""
        return cls(state_path / STATE_TMP_DIRNAME / STAGING_DIRNAME)

    def directory(self, job_id: str) -> Path:
        path = self.root / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def put(self, item: _StagedImport) -> None:
        self.sweep()
        with self._lock:
            self._items[item.job_id] = item

    def get(self, job_id: str) -> _StagedImport | None:
        self.sweep()
        with self._lock:
            return self._items.get(job_id)

    def take(self, job_id: str) -> _StagedImport | None:
        """Remove and return a preview: only one caller can ever commit it."""
        self.sweep()
        with self._lock:
            return self._items.pop(job_id, None)

    def discard(self, job_id: str) -> None:
        with self._lock:
            self._items.pop(job_id, None)
        shutil.rmtree(self.root / job_id, ignore_errors=True)

    def sweep(self) -> None:
        """Forget previews past ``expires_at`` and remove their folders."""
        now = now_local()
        with self._lock:
            expired = [
                key for key, item in self._items.items() if item.expires_at <= now
            ]
        for job_id in expired:
            self.discard(job_id)


# --- the single-note flow, reused -----------------------------------------------------


class _ImportNotes(NoteCreator):
    """``NoteCreator`` steps for forms that are not Quick-Capture forms."""

    def converter(self, entity: EntityDef) -> ValueConverter:
        return ValueConverter(entity, self._lookup)

    def template_for(self, form: EntityForm) -> Path:
        return self._template_path(form)

    def row_values(
        self, form: EntityForm, given: Mapping[str, JsonValue]
    ) -> tuple[dict[str, JsonValue], tuple[str, ...]]:
        """Every non-plugin field: the given value, ``default``, ``default_query``."""
        values: dict[str, JsonValue] = {}
        auto_filled: list[str] = []
        for declared in form.entity.fields:
            if declared.owner == PLUGIN_OWNER:
                continue
            value = given.get(declared.key, EMPTY_BY_TYPE[declared.type])
            if is_empty_value(value) and declared.default is not None:
                value = default_value(declared)
                auto_filled.append(declared.key)
            values[declared.key] = value
        auto_filled += self._apply_default_queries(form, values)
        return values, tuple(auto_filled)

    def variables(
        self, prepared: PreparedNote, name: str, seq: int | None
    ) -> dict[str, JsonValue]:
        return self._variables(prepared, name, seq)

    def finish(
        self, prepared: PreparedNote, variables: Mapping[str, JsonValue], text: str
    ) -> tuple[str, tuple[str, ...]]:
        """``check_rendered`` and ``fill_required`` of one staged note (03 2.2 4)."""
        form = prepared.form
        expected = {key: variables[key] for key in prepared.values if key in variables}
        check_rendered(
            text,
            note_type=form.entity_type,
            expected=expected,
            allowed_keys=[item.key for item in form.entity.fields],
        )
        return self._fill_required(form, text)

    def literature_identities(self, note_type: str) -> dict[str, str | None]:
        """Citekey of every indexed import note and the paper it names."""
        identities: dict[str, str | None] = {}
        for record in self._lookup.notes([note_type]):
            citekey = record.values.get("citekey")
            if isinstance(citekey, str) and citekey:
                identities[citekey.lower()] = reference_identity(
                    _opt_text(record.values.get("doi")),
                    _opt_text(record.values.get("url")),
                )
        return identities


# --- small helpers --------------------------------------------------------------------


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _fold(text: str) -> str:
    return _nfc(_nfc(text).casefold())


def _opt_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _one_line(text: str) -> str:
    return _WHITESPACE.sub(" ", _nfc(text)).strip()


def _labels(declared: FieldDef) -> set[str]:
    label = declared.label
    if label is None:
        return set()
    if isinstance(label, str):
        return {_fold(label)}
    return {_fold(label.ko), _fold(label.en)}


def _diagnostic_text(item: KnapDiagnostic) -> str:
    return f"{item.line}:{item.column} {item.code}: {item.message}"


def reference_identity(doi: str | None, url: str | None) -> str | None:
    """The paper a reference names: its DOI in lower case, else its URL (03 7.5)."""
    if doi:
        return f"doi:{doi.strip().lower()}"
    if not url:
        return None
    parts = urlsplit(url.strip())
    normalized = urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, "")
    )
    return f"url:{normalized.rstrip(SEPARATOR)}"


def _slug(text: str | None) -> str:
    """NFKD, combining marks removed, lower case ``[a-z0-9]`` only (01 8.3)."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return SLUG_FOREIGN_CHARS.sub("", plain.lower())


def _title_word(title: str) -> str:
    for word in title.split():
        slug = _slug(word)
        if slug and slug not in TITLE_STOPWORDS:
            return slug
    return ""


def citekey_for(reference: Reference, rule: LiteratureDef) -> str:
    """Steps 1 and 2 of the docs 01 8.3 citekey rule (no suffix yet)."""
    if reference.key:
        cleaned = CITEKEY_FOREIGN_CHARS.sub("", reference.key.lower())
        if re.fullmatch(rule.citekey.pattern, cleaned):
            return cleaned
    year = str(reference.year) if reference.year is not None else ""
    return (
        rule.citekey.generate.replace(
            AUTHOR_TOKEN, _slug(reference.first_family) or ANONYMOUS_AUTHOR
        )
        .replace(YEAR_TOKEN, year if len(year) == YEAR_DIGITS else NO_YEAR)
        .replace(WORD_TOKEN, _title_word(reference.title))
    )


def _unique_citekey(
    base: str,
    identity: str | None,
    taken: Mapping[str, str | None],
) -> str:
    """Step 3: append ``a``…``z`` while the key names a different paper."""
    for candidate in (base, *(base + letter for letter in CITEKEY_SUFFIXES)):
        if candidate not in taken:
            return candidate
        holder = taken[candidate]
        if identity is None or holder is None or holder == identity:
            return candidate
    return base


# --- parsing the upload ---------------------------------------------------------------


@dataclass(frozen=True)
class _Table:
    """CSV or JSON rows: ``records[i][j]`` is the cell of ``columns[j]``."""

    columns: tuple[str, ...]
    records: tuple[tuple[object, ...], ...]


def _decode(upload: bytes) -> str:
    try:
        return upload.decode(UTF8_WITH_BOM)
    except UnicodeDecodeError as error:
        raise UploadInvalidError("the file is not UTF-8 text") from error


def _parse_csv(upload: bytes) -> _Table:
    """Header and non-blank rows; the limits are checked while reading.

    The header is refused before any row is read. A row keeps at most one cell
    per column and is not padded (a missing cell reads as blank, ``_cell``);
    rows past ``MAX_ROWS`` are counted, not kept. Memory follows the upload.
    """
    reader = csv.reader(io.StringIO(_decode(upload), newline=""))
    try:
        header = next(reader, None)
        if header is None:
            return _Table((), ())
        _check_column_count(len(header))
        columns = tuple(_nfc(cell).strip() for cell in header)
        records: list[tuple[object, ...]] = []
        count = 0
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            count += 1
            if count <= MAX_ROWS:
                records.append(tuple(row[: len(columns)]))
    except csv.Error as error:
        raise UploadInvalidError(f"the file is not CSV: {error}") from error
    _check_row_count(count)
    return _Table(columns, tuple(records))


def _json_array(upload: bytes) -> list[object]:
    try:
        data = json.loads(_decode(upload))
    except json.JSONDecodeError as error:
        raise UploadInvalidError(f"the file is not JSON: {error}") from error
    except RecursionError:
        raise UploadInvalidError("the JSON file nests values too deeply") from None
    if not isinstance(data, list) or not all(isinstance(i, dict) for i in data):
        raise UploadInvalidError("the JSON file must be an array of objects")
    _check_row_count(len(data))
    return data


def _parse_json(upload: bytes) -> _Table:
    """One record per object; each object's keys are normalised once."""
    columns: dict[str, None] = {}
    normalised: list[dict[str, object]] = []
    for item in _json_array(upload):
        if not isinstance(item, dict):
            continue
        record = {_nfc(str(key)): value for key, value in item.items()}
        columns.update(dict.fromkeys(record))
        _check_column_count(len(columns))
        normalised.append(record)
    names = tuple(columns)
    records = tuple(tuple(record.get(name) for name in names) for record in normalised)
    return _Table(names, records)


def _csl_text(value: object) -> str:
    if isinstance(value, list) and value:
        value = value[0]
    if isinstance(value, str):
        return _one_line(value)
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    return ""


def _csl_authors(value: object) -> tuple[tuple[str, ...], str | None]:
    names: list[str] = []
    families: list[str] = []
    for person in value if isinstance(value, list) else []:
        if not isinstance(person, dict):
            continue
        family = _csl_text(person.get("family"))
        given = _csl_text(person.get("given"))
        literal = _csl_text(person.get("literal"))
        shown = " ".join(part for part in (given, family) if part) or literal
        if shown:
            names.append(shown)
            families.append(family or shown.split()[-1])
    return tuple(names), families[0] if families else None


def _csl_year(issued: object) -> int | None:
    if not isinstance(issued, dict):
        return None
    parts = issued.get("date-parts")
    if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
        first = parts[0][0]
        if isinstance(first, int) and not isinstance(first, bool):
            return first
        if isinstance(first, str) and first.isdigit():
            return int(first)
    found = _YEAR_IN_TEXT.search(_csl_text(issued.get("raw") or issued.get("literal")))
    return int(found.group(0)) if found is not None else None


def _csl_reference(item: Mapping[str, object]) -> Reference:
    """CSL-JSON fields the import reads (03 2.3 step 2)."""
    authors, first_family = _csl_authors(item.get("author"))
    return Reference(
        key=_csl_text(item.get("id")) or None,
        title=_csl_text(item.get("title")),
        authors=authors,
        first_family=first_family,
        year=_csl_year(item.get("issued")),
        venue=_csl_text(item.get("container-title")) or None,
        doi=find_doi(_csl_text(item.get("DOI"))),
        url=_csl_text(item.get("URL")) or None,
    )


def _references(upload: bytes, upload_format: ImportFormat) -> list[Reference]:
    """The upload's references; the row limit is checked before mapping them."""
    if upload_format == "csl_json":
        return [
            _csl_reference(item)
            for item in _json_array(upload)
            if isinstance(item, dict)
        ]
    try:
        entries = parse_bibtex(_decode(upload))
    except BibtexError as error:
        raise UploadInvalidError(
            f"the file is not BibTeX: {error}", details={"line": error.line}
        ) from error
    _check_row_count(len(entries))
    return [reference_from_entry(entry) for entry in entries]


# --- header mapping (03 2.3 step 3) ---------------------------------------------------


def _check_target(entity: EntityDef, column: str, target: str) -> str | None:
    """The column's target, ``None`` to ignore it; unknown keys are refused."""
    if target == NAME_COLUMN and entity.filename_template is None:
        return target
    declared = entity.field(target)
    if declared is None:
        raise BatchParamInvalidError(
            f"column {column!r} maps to an unknown field {target!r}",
            details={"field": column},
        )
    return target if declared.owner == FORM_OWNER else None


def _auto_target(entity: EntityDef, column: str) -> str | None:
    folded = _fold(column)
    if entity.filename_template is None and folded == NAME_COLUMN:
        return NAME_COLUMN
    for declared in entity.fields:
        if declared.owner != FORM_OWNER:
            continue
        if column == declared.key or folded in _labels(declared):
            return declared.key
    return None


def _column_targets(
    entity: EntityDef,
    columns: Sequence[str],
    column_map: Mapping[str, str | None] | None,
) -> tuple[dict[int, str], list[str]]:
    """Column index → field key (or ``name``) and the ignored columns."""
    targets: dict[int, str] = {}
    ignored: list[str] = []
    for index, column in enumerate(columns):
        if column_map is not None:
            wanted = column_map.get(column)
            target = _check_target(entity, column, wanted) if wanted else None
        else:
            target = _auto_target(entity, column)
        if target is None:
            ignored.append(column)
        else:
            targets[index] = target
    _refuse_duplicates(columns, targets)
    return targets, ignored


def _refuse_duplicates(columns: Sequence[str], targets: Mapping[int, str]) -> None:
    by_target: dict[str, list[str]] = {}
    for index, target in targets.items():
        by_target.setdefault(target, []).append(columns[index])
    for target, sources in by_target.items():
        if len(sources) > 1:
            raise DuplicateColumnError(
                f"columns {sources!r} all map to {target!r}",
                details={"field": target, "columns": sources},
            )


# --- cell conversion (03 2.3 step 4) --------------------------------------------------


class _CellError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _is_blank(raw: object) -> bool:
    return raw is None or (isinstance(raw, str) and not raw.strip())


def _scalar_text(raw: object) -> str:
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if isinstance(raw, str | int | float):
        return _nfc(str(raw)).strip()
    raise _CellError(DEFAULT_CONVERSION_CODE, "expected a single value")


def _number(raw: object) -> JsonValue:
    if isinstance(raw, int | float) and not isinstance(raw, bool):
        return raw
    text = _scalar_text(raw)
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError as error:
        raise _CellError("bad_number", f"{text!r} is not a number") from error


def _boolean(raw: object) -> JsonValue:
    if isinstance(raw, bool):
        return raw
    text = _scalar_text(raw).lower()
    if text not in BOOL_TEXT:
        raise _CellError("bad_bool", f"{text!r} is not true, false, 1 or 0")
    return BOOL_TEXT[text]


def _items(raw: object) -> JsonValue:
    if isinstance(raw, list):
        return [_scalar_text(item) for item in raw if not _is_blank(item)]
    text = _scalar_text(raw)
    return [part.strip() for part in text.split(LIST_SEPARATOR) if part.strip()]


def _json_typed(declared: FieldDef, raw: object) -> JsonValue:
    """A cell as the JSON value ``ValueConverter`` takes for the declared type."""
    if declared.type == "number":
        return _number(raw)
    if declared.type == "bool":
        return _boolean(raw)
    if declared.type in LIST_FIELD_TYPES:
        return _items(raw)
    return _scalar_text(raw)


# --- the service ----------------------------------------------------------------------


@dataclass(frozen=True)
class _Target:
    form: EntityForm
    template: Path
    is_import: bool
    literature: LiteratureDef | None

    @property
    def entity(self) -> EntityDef:
        return self.form.entity

    @property
    def entity_type(self) -> str:
        return self.form.entity_type


class BatchImportService:
    """Preview and commit of one batch import (docs 03 2.3)."""

    def __init__(
        self,
        *,
        registry: ProfileRegistry,
        knap: KnapRunner,
        indexer: Indexer,
        writer: VaultWriter,
        store: BatchPreviewStore,
        raw_root: Path | None = None,
    ) -> None:
        self._registry = registry
        self._knap = knap
        self._indexer = indexer
        self._writer = writer
        self._store = store
        self._notes = _ImportNotes(
            registry=registry, knap=knap, indexer=indexer, writer=writer
        )
        self._roots = (
            ExternalRoots(raw=ExternalRoot(raw_root), ppt_watch=ExternalRoot(raw_root))
            if raw_root is not None
            else None
        )

    # --- preview ------------------------------------------------------------------

    def preview(
        self,
        entity: str | None,
        upload: bytes,
        *,
        format: ImportFormat,
        column_map: Mapping[str, str | None] | None = None,
    ) -> BatchPreview:
        """Steps 1-7 of 03 2.3; the vault is not written."""
        if len(upload) > MAX_UPLOAD_BYTES:
            raise UploadTooLargeError(
                "the file is larger than 5 MiB",
                details={"limit_bytes": MAX_UPLOAD_BYTES, "bytes": len(upload)},
            )
        target = self._target(entity, format)
        self._check_importable(target)
        rows, ignored = self._read_rows(target, upload, format, column_map)
        job_id = new_batch_id()
        directory = self._store.directory(job_id)
        try:
            self._keep_upload(directory, upload, column_map)
            for row in rows:
                self._prepare(target, row)
            self._stage(target, rows, directory)
        except BaseException:
            self._store.discard(job_id)
            raise
        expires_at = now_local() + PREVIEW_TTL
        self._store.put(_staged(job_id, target.entity_type, rows, expires_at))
        return _preview(job_id, target.entity_type, rows, ignored, expires_at)

    def _target(self, entity: str | None, upload_format: ImportFormat) -> _Target:
        if upload_format in LITERATURE_FORMATS:
            return self._literature_target(entity)
        if upload_format not in TABLE_FORMATS:
            raise BatchParamInvalidError(
                f"unknown format {upload_format!r}", details={"field": FORMAT_PARAM}
            )
        if not entity:
            raise BatchParamInvalidError(
                "an entity is required for CSV and JSON",
                details={"field": ENTITY_PARAM},
            )
        profile = self._registry.active()
        definition = profile.entities.get(entity)
        if definition is None:
            raise EntityNotImportableError(
                f"{entity!r} is not an entity of the active profile",
                details={"entity": entity},
            )
        literature = profile.literature
        is_import = literature is not None and literature.import_entity == entity
        return self._make_target(entity, definition, profile, is_import, literature)

    def _literature_target(self, entity: str | None) -> _Target:
        found = self._registry.literature()
        if found is None:
            raise EntityNotImportableError("no profile declares literature notes")
        profile = self._registry.get(found[0])
        literature = found[1]
        if entity and entity != literature.import_entity:
            raise BatchParamInvalidError(
                "BibTeX and CSL-JSON always create literature imports",
                details={"field": ENTITY_PARAM},
            )
        definition = profile.entities.get(literature.import_entity)
        if definition is None:
            raise EntityNotImportableError("the literature import entity is missing")
        return self._make_target(
            literature.import_entity, definition, profile, True, literature
        )

    def _make_target(
        self,
        entity_type: str,
        definition: EntityDef,
        profile: ProfileSnapshot,
        is_import: bool,
        literature: LiteratureDef | None,
    ) -> _Target:
        form = EntityForm(
            ref=FormRef("entity", entity_type),
            action="create",
            entity_type=entity_type,
            entity=definition,
            profile=profile,
            title=definition.label,
            field_keys=form_field_keys(definition),
        )
        return _Target(form, self._notes.template_for(form), is_import, literature)

    def _check_importable(self, target: _Target) -> None:
        """03 2.3 step 1: the entity's folder must allow ``human_triggered`` C."""
        intent = WriteIntent(
            WriteOrigin.HUMAN_TRIGGERED, ORIGIN_DETAIL, WriteOp.CREATE, _probe(target)
        )
        try:
            self._writer.policy.authorize(intent)
        except GuardrailViolationError as error:
            if error.code == "writes_suspended":
                raise
            raise EntityNotImportableError(
                f"{target.entity_type!r} notes are written by people only",
                details={"entity": target.entity_type},
            ) from error

    def _read_rows(
        self,
        target: _Target,
        upload: bytes,
        upload_format: ImportFormat,
        column_map: Mapping[str, str | None] | None,
    ) -> tuple[list[_Row], list[str]]:
        if upload_format in LITERATURE_FORMATS:
            references = _references(upload, upload_format)
            return self._literature_rows(target, references), []
        table = _parse_csv(upload) if upload_format == "csv" else _parse_json(upload)
        targets, ignored = _column_targets(target.entity, table.columns, column_map)
        converter = self._notes.converter(target.entity)
        rows = [
            self._table_row(target, converter, number, record, targets)
            for number, record in enumerate(table.records, start=1)
        ]
        return rows, ignored

    @staticmethod
    def _keep_upload(
        directory: Path, upload: bytes, column_map: Mapping[str, str | None] | None
    ) -> None:
        (directory / UPLOAD_FILENAME).write_bytes(upload)
        mapping = json.dumps(column_map or {}, ensure_ascii=False)
        (directory / COLUMN_MAP_FILENAME).write_text(mapping, encoding="utf-8")

    # --- rows -------------------------------------------------------------------------

    def _table_row(
        self,
        target: _Target,
        converter: ValueConverter,
        number: int,
        record: Sequence[object],
        targets: Mapping[int, str],
    ) -> _Row:
        row = _Row(number)
        for index, key in targets.items():
            raw = _cell(record, index)
            if _is_blank(raw):
                continue
            if key == NAME_COLUMN:
                row.requested_name = _scalar_text(raw)
                continue
            declared = target.entity.field(key)
            if declared is not None:
                self._convert_cell(row, converter, declared, raw)
        return row

    def _convert_cell(
        self, row: _Row, converter: ValueConverter, declared: FieldDef, raw: object
    ) -> None:
        key = declared.key
        try:
            value = converter.convert(declared, _json_typed(declared, raw))
        except _CellError as error:
            row.errors.append(RowError(error.code, key, str(error)))
            return
        except UnknownLinkTargetError as error:
            row.errors.append(RowError(error.code, key, str(error)))
            return
        except ParamInvalidError as error:
            code = CONVERSION_CODES.get(declared.type, DEFAULT_CONVERSION_CODE)
            row.errors.append(RowError(code, key, str(error)))
            return
        if declared.type == "path" and isinstance(value, str):
            self._check_path(row, key, value)
        if not any(error.field == key for error in row.errors):
            row.given[key] = value

    def _check_path(self, row: _Row, key: str, value: str) -> None:
        """Syntax errors are row errors; a missing file is a warning (02 1.2)."""
        if self._roots is None:
            return
        try:
            resolve_external_path("raw", value, roots=self._roots)
        except ExternalPathError as error:
            if error.code == RAW_NOT_FOUND:
                row.warnings.append(f"{RAW_NOT_FOUND}: {key}")
            else:
                row.errors.append(RowError(BAD_PATH, key, error.code))

    def _literature_rows(
        self, target: _Target, references: Sequence[Reference]
    ) -> list[_Row]:
        assert target.literature is not None
        taken = self._notes.literature_identities(target.entity_type)
        rows: list[_Row] = []
        for number, reference in enumerate(references, start=1):
            identity = reference_identity(reference.doi, reference.url)
            base = citekey_for(reference, target.literature)
            citekey = _unique_citekey(base, identity, taken)
            taken.setdefault(citekey, identity)
            row = _Row(number, given=_reference_values(reference, citekey))
            if citekey != base:
                row.warnings.append(f"{CITEKEY_SUFFIXED}: {citekey}")
            rows.append(row)
        return rows

    def _prepare(self, target: _Target, row: _Row) -> None:
        """Defaults and the name rule of a converted row (03 2.3 steps 4-5)."""
        if row.errors:
            return
        values, auto_filled = self._notes.row_values(target.form, row.given)
        try:
            plan = name_plan(
                target.entity, target.form.profile, values, row.requested_name
            )
        except NoteCreationError as error:
            row.errors.append(RowError(error.code, error.field, str(error)))
            return
        row.prepared = PreparedNote(
            form=target.form,
            values=values,
            auto_filled=auto_filled,
            plan=plan,
            template=target.template,
            is_import=target.is_import,
        )

    # --- names (03 2.3 step 5) --------------------------------------------------------

    def _assign_names(self, target: _Target, rows: Sequence[_Row]) -> None:
        """Predict ``{seq}`` in row order and find name conflicts."""
        next_seq: dict[str, int] = {}
        seen: set[str] = set()
        for row in rows:
            row.name_errors, row.seq, row.note_name, row.path = [], None, None, None
            if not row.is_candidate or row.prepared is None:
                continue
            plan = row.prepared.plan
            scope = plan.scope
            if scope is not None:
                if scope.pattern not in next_seq:
                    next_seq[scope.pattern] = self._writer.peek_sequence(scope)
                row.seq = next_seq[scope.pattern]
            name = plan.name(row.seq)
            row.note_name, row.path = name, plan.path(name)
            problem = self._name_problem(target, name, seen)
            if problem is not None:
                row.name_errors.append(problem)
                continue
            seen.add(_fold(name))
            if scope is not None:
                next_seq[scope.pattern] += 1

    def _name_problem(
        self, target: _Target, name: str, seen: Collection[str]
    ) -> RowError | None:
        try:
            _check_name(target.entity, name)
        except NoteCreationError as error:
            return RowError(error.code, error.field, str(error))
        if _fold(name) in seen:
            return RowError(
                DUPLICATE_IN_UPLOAD, NAME_COLUMN, "an earlier row has this name"
            )
        existing = self._indexer.find_by_name(name)
        if existing:
            return RowError(NAME_CONFLICT, NAME_COLUMN, f"{existing[0]} exists")
        return None

    # --- staging (03 2.3 step 6) ------------------------------------------------------

    def _stage(self, target: _Target, rows: Sequence[_Row], directory: Path) -> None:
        """Render the ``ok`` rows with ``knap batch``, dropping refused records."""
        for attempt in range(1, MAX_RENDER_ERRORS + 2):
            self._assign_names(target, rows)
            ready = [row for row in rows if row.is_candidate and row.status == "ok"]
            if not ready:
                return
            try:
                self._render_ready(
                    target, ready, directory / f"{OUT_DIR_PREFIX}{attempt}"
                )
                return
            except KnapDataError as error:
                failed = _failed_row(ready, error)
                failed.render_failed = RowError(RENDER_ERROR, None, str(error))
        raise TooManyRenderErrorsError(
            f"more than {MAX_RENDER_ERRORS} rows could not be rendered",
            details={"limit": MAX_RENDER_ERRORS},
        )

    def _render_ready(
        self, target: _Target, ready: Sequence[_Row], out_dir: Path
    ) -> None:
        variables = [
            self._notes.variables(row.prepared, row.note_name, row.seq)
            for row in ready
            if row.prepared is not None and row.note_name is not None
        ]
        result = self._knap.batch(target.template, variables, staging_dir=out_dir)
        for warning in result.warnings:
            if warning.record is not None and 0 < warning.record <= len(ready):
                ready[warning.record - 1].render_warnings.append(
                    _diagnostic_text(warning)
                )
        for row, values, path in zip(ready, variables, result.files, strict=True):
            self._finish_row(row, values, path.read_text(encoding="utf-8"))

    def _finish_row(
        self, row: _Row, variables: Mapping[str, JsonValue], output: str
    ) -> None:
        assert row.prepared is not None
        try:
            row.text, row.filled_keys = self._notes.finish(
                row.prepared, variables, output
            )
        except KnapOutputError as error:
            row.render_failed = RowError(RENDER_OUTPUT_INVALID, error.key, str(error))

    # --- commit (03 2.3 step 8) -------------------------------------------------------

    def commit(self, job_id: str, *, skip_invalid: bool = False) -> BatchCommitResult:
        """Create the ``ok`` rows of a preview in one ``human_triggered`` batch.

        The preview is taken from the store before the first write, so a second
        or concurrent commit of the same ``job_id`` gets ``import_expired`` and a
        retry never creates a row twice. A failure after some rows were created
        raises ``BatchPartiallyCommittedError`` naming the batch to roll back.
        """
        staged = self._store.get(job_id)
        if staged is not None and staged.problems and not skip_invalid:
            raise BatchHasErrorsError(
                "the preview has error or conflict rows",
                details={"rows": [number for number, _ in staged.problems]},
            )
        staged = self._store.take(job_id)
        if staged is None:
            raise ImportExpiredError(
                "the preview has expired", details={"job_id": job_id}
            )
        try:
            return self._commit_rows(staged)
        finally:
            self._store.discard(job_id)

    def _commit_rows(self, staged: _StagedImport) -> BatchCommitResult:
        skipped = [{"row": number, "code": code} for number, code in staged.problems]
        created: list[str] = []
        action = f"batch import {len(staged.rows)} {staged.entity}"
        opened: WriteBatch | None = None
        try:
            with self._writer.batch(
                WriteOrigin.HUMAN_TRIGGERED, ORIGIN_DETAIL, action
            ) as batch:
                opened = batch
                for row in staged.rows:
                    code = self._create_row(batch, row, created)
                    if code is not None:
                        skipped.append({"row": row.number, "code": code})
        except Exception as error:
            if opened is None or not opened.written():
                raise
            raise _partially_committed(opened, created, error) from error
        skipped.sort(key=lambda item: int(str(item["row"])))
        return BatchCommitResult(batch.id, created, skipped)

    def _create_row(
        self, batch: WriteBatch, row: _StagedRow, created: list[str]
    ) -> str | None:
        """Create one row; the code of a row-level failure, ``None`` on success."""
        try:
            created.append(self._create(batch, row))
        except (NoteExistsError, NameConflictError):
            return NAME_CONFLICT
        except SequenceExhaustedError:
            return SEQUENCE_EXHAUSTED
        except (KnapDataError, KnapOutputError, NoteCreationError) as error:
            return error.code
        return None

    def _create(self, batch: WriteBatch, row: _StagedRow) -> str:
        scope = row.prepared.plan.scope
        if scope is None:
            return batch.create(row.path, row.text).path

        def render(seq: int) -> tuple[str, str]:
            if seq == row.seq:
                return row.path, row.text
            note = self._notes.render_note(row.prepared, seq)
            return note.path, note.text

        return batch.create_with_sequence(scope, render).path


# --- module helpers -------------------------------------------------------------------


def _check_row_count(count: int) -> None:
    if count > MAX_ROWS:
        raise UploadTooLargeError(
            f"the file has more than {MAX_ROWS} rows",
            details={"limit_rows": MAX_ROWS, "rows": count},
        )


def _check_column_count(count: int) -> None:
    if count > MAX_COLUMNS:
        raise UploadTooLargeError(
            f"the file has more than {MAX_COLUMNS} columns",
            details={"limit_columns": MAX_COLUMNS, "columns": count},
        )


def _cell(record: Sequence[object], index: int) -> object:
    """A CSV row is not padded: a cell past its end is blank."""
    return record[index] if index < len(record) else ""


def _partially_committed(
    batch: WriteBatch, created: Sequence[str], error: Exception
) -> BatchPartiallyCommittedError:
    """The refusal for a commit that stopped after writing some rows."""
    cause = getattr(error, "code", None)
    written = [*created, *(path for path in batch.written() if path not in created)]
    logger.warning(
        "batch import %s stopped after %d notes", batch.id, len(written), exc_info=error
    )
    return BatchPartiallyCommittedError(
        f"the import stopped after {len(written)} notes; roll back batch {batch.id}",
        details={
            "batch_id": batch.id,
            "created": written,
            "cause": cause if isinstance(cause, str) else INTERNAL_CAUSE,
        },
    )


def _probe(target: _Target) -> str:
    """A path the entity's notes would get, for the policy check of step 1."""
    entity = target.entity
    segments = entity.folder.split(SEPARATOR)
    role = FIELD_TOKEN_PATTERN.fullmatch(segments[0])
    folders = target.form.profile.folders
    if role is not None and role.group(1) in folders:
        segments[0] = folders[role.group(1)]
    folder = SEPARATOR.join(TOKEN_PATTERN.sub(PROBE_TOKEN, part) for part in segments)
    name = TOKEN_PATTERN.sub(PROBE_TOKEN, entity.filename_template or PROBE_TOKEN)
    return f"{folder}{SEPARATOR}{name}.md"


def _reference_values(reference: Reference, citekey: str) -> dict[str, JsonValue]:
    """The ``system`` fields of a literature import (docs 01 8.4)."""
    values: dict[str, JsonValue] = {
        "citekey": citekey,
        "title": _one_line(reference.title),
        "authors": [_one_line(name) for name in reference.authors],
        "year": reference.year,
        "venue": _one_line(reference.venue or ""),
        "doi": reference.doi or "",
        "url": reference.url or "",
    }
    return {key: value for key, value in values.items() if not is_empty_value(value)}


def _failed_row(ready: Sequence[_Row], error: KnapDataError) -> _Row:
    record = error.record
    if record is None or not 0 < record <= len(ready):
        raise error
    return ready[record - 1]


def _staged(
    job_id: str, entity: str, rows: Sequence[_Row], expires_at: datetime
) -> _StagedImport:
    ok_rows: list[_StagedRow] = []
    problems: list[tuple[int, str]] = []
    for row in rows:
        if row.status == "ok" and row.prepared is not None:
            ok_rows.append(_staged_row(row))
        else:
            problems.append((row.number, row.all_errors()[0].code))
    return _StagedImport(job_id, entity, tuple(ok_rows), tuple(problems), expires_at)


def _staged_row(row: _Row) -> _StagedRow:
    assert row.prepared is not None
    assert row.path is not None and row.text is not None
    return _StagedRow(row.number, row.prepared, row.seq, row.path, row.text)


def _preview(
    job_id: str,
    entity: str,
    rows: Sequence[_Row],
    ignored: Sequence[str],
    expires_at: datetime,
) -> BatchPreview:
    results = tuple(row.result() for row in rows)
    return BatchPreview(
        job_id=job_id,
        entity=entity,
        total=len(results),
        ok=_count(results, "ok"),
        errors=_count(results, "error"),
        conflicts=_count(results, "conflict"),
        ignored_columns=list(ignored),
        expires_at=expires_at.isoformat(timespec="seconds"),
        rows=results,
    )


def _count(rows: Sequence[BatchRow], status: RowStatus) -> int:
    return sum(1 for row in rows if row.status == status)
