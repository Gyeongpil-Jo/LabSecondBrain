"""The measurement analyzer (docs 03 3, 01 7, 05 3.7).

It runs the active profile's analysis plugin on a note's raw data and patches the
result into the note's frontmatter. The plugin always runs in a child process
(``python -B -m backend.plugin_runner <job_dir>``, see ``backend/plugin_runner.py``)
with the trimmed environment of ``run_tool`` and no API key.

- ``precheck(path, *, waive=())`` is the manual verdict of 03 3.2: it only reads.
- ``scan(submit)`` judges every pending note of the active profile with the scan
  rules, raises the confirmation and warning notifications and submits an
  ``analyze`` job for each note that passes.
- ``analyze(path, *, origin, waive, job_id)`` repeats the verdict and the plugin
  trust check just before the run, starts the child, validates ``result.json``,
  writes the plots and the declared keys in one batch per note and records a row
  of ``analysis_runs``.

Nothing is written into the note body: provenance lives in the audit log, the
``[agent]`` commit and ``analysis_runs`` (03 3.3, D-18).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import shutil
import sqlite3
import sys
import threading
import unicodedata
import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from backend.app_context import ATTACHMENTS_ROLE, NOTIFICATIONS, ServiceKey
from backend.core.clock import local_zone, now_local
from backend.core.git_manager import SnapshotFailedError
from backend.core.guardrails import GuardrailViolationError, WriteOrigin
from backend.core.note_file import (
    PatchValue,
    PropertyValue,
    decode_note,
    is_empty_value,
    parse_note,
)
from backend.core.notifications import (
    MAX_LIST_LIMIT,
    Notification,
    NotificationAction,
    NotificationService,
    NotificationStoreUnavailableError,
)
from backend.core.paths import (
    ExternalPathError,
    ExternalRoot,
    ExternalRoots,
    VaultPathError,
    resolve_external_path,
    resolve_vault_path,
    safe_filename,
)
from backend.core.proc import (
    ToolResult,
    ToolTimeoutError,
    ToolUnavailableError,
    run_tool,
)
from backend.core.profile_model import (
    AnalysisDef,
    AnalysisPluginDef,
    EntityDef,
    PluginTrust,
    ProfileSnapshot,
)
from backend.core.profile_rules import field_types
from backend.core.vault_state import StateLayout
from backend.core.vault_writer import ALL_NOTES_LIMIT
from backend.plugin_api import (
    MAX_PLOT_BYTES,
    AnalysisResult,
    JsonValue,
)
from backend.plugin_runner import (
    EXIT_INPUT_ERROR,
    EXIT_OK,
    EXIT_PLUGIN_CHANGED,
    LOG_FILE,
    LOG_TAIL_CHARS,
    NOT_COMPUTED_KEY,
    OUTPUT_DIRNAME,
    REQUEST_FILE,
    RESULT_FILE,
)
from backend.settings import REPO_ROOT
from backend.workers.jobs import (
    PRIORITY_HUMAN,
    PRIORITY_PERIODIC,
    Job,
    JobFailedError,
    JobHandle,
    JobOutcome,
)
from backend.workers.supervisor import (
    SUPERVISOR,
    WORKER_MEASUREMENT_ANALYZER,
    BaseWorker,
    JobContext,
    SupervisorClosedError,
    Tick,
)

if TYPE_CHECKING:
    from backend.app_context import AppContext
    from backend.core.vault_indexer import IndexChange, Indexer
    from backend.core.vault_writer import VaultWriter, WriteBatch

logger = logging.getLogger(__name__)

# --- names ---

JOB_ANALYZE: Final = "analyze"
JOB_SCAN: Final = "analysis_scan"
PLUGIN_ORIGIN_PREFIX: Final = "plugin:"
ACTION_PREFIX: Final = "analyze "
WAIVE_KEY: Final = "waive"

PLOTS_FOLDER: Final = "Analysis_Plots"
PLOT_SUFFIX: Final = ".png"
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
PLUGINS_DIRNAME: Final = "plugins"
PLUGIN_SUFFIX: Final = ".py"
ANALYSIS_TMP_DIRNAME: Final = "analysis"
RUNNER_MODULE: Final = "backend.plugin_runner"
NOTE_SUFFIX: Final = ".md"

RECENT_CHANGE: Final = timedelta(seconds=10)
"""A note changed this recently is still being edited: the scan waits (03 3.2)."""
DATA_SHA_LIMIT_BYTES: Final = 256 * 1024 * 1024
"""``data_sha256`` is filled only for raw files up to this size (03 3.3)."""
MS_PER_S: Final = 1000
CHILD_ENV: Final[Mapping[str, str]] = {
    "MPLBACKEND": "Agg",
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
}

# Verdict errors and conditions (03 3.2, 05 3.7).
NOT_ANALYZABLE: Final = "not_analyzable"
NO_PLUGIN: Final = "no_plugin"
PLUGIN_UNTRUSTED: Final = "plugin_untrusted"
NEEDS_PATH: Final = "needs_path"
MISSING_CONDITIONS: Final = "missing_conditions"
OVERWRITE: Final = "overwrite"
ROLLBACK_HOLD: Final = "rollback_hold"
RAW_MISSING: Final = "raw_missing"
WAIVABLE: Final = frozenset({MISSING_CONDITIONS, OVERWRITE})
CONFIRMATION_REQUIRED: Final = "confirmation_required"
SAME_FAILURE: Final = "same_failure"
RECENTLY_CHANGED: Final = "recently_changed"

# Run outcomes and error codes (03 3.3).
OUTCOME_WRITTEN: Final = "written"
OUTCOME_REJECTED: Final = "rejected"
OUTCOME_FAILED: Final = "failed"
OUTCOME_STALE: Final = "stale"
PLUGIN_TIMEOUT: Final = "plugin_timeout"
PLUGIN_UNAVAILABLE: Final = "plugin_unavailable"
PLUGIN_INPUT_ERROR: Final = "plugin_input_error"
PLUGIN_ERROR: Final = "plugin_error"
RESULT_INVALID: Final = "result_invalid"
STALE_INPUT: Final = "stale_input"
PATCH_KEYS_INVALID: Final = "patch_keys_invalid"
WRITES_SUSPENDED: Final = "writes_suspended"
QUALITY_CHECK: Final = "check"

# Notification types (03 8.2).
N_NEEDS_PATH: Final = "analysis_needs_path"
N_MISSING: Final = "analysis_missing_conditions"
N_OVERWRITE: Final = "analysis_overwrite"
N_PATH_INVALID: Final = "analysis_path_invalid"
N_FAILED: Final = "analysis_failed"
N_UNTRUSTED: Final = "plugin_untrusted"
NOTE_NOTIFICATIONS: Final = (N_NEEDS_PATH, N_MISSING, N_OVERWRITE, N_PATH_INVALID)
PATH_NOTIFICATIONS: Final = (*NOTE_NOTIFICATIONS, N_FAILED)
"""Every analyzer notification raised for a note; ``plugin_untrusted`` is pathless."""

HUMAN_EDIT_ORIGIN: Final = WriteOrigin.HUMAN_EDIT.value
UTF8: Final = "utf-8"


# --- value types ---


@dataclass(frozen=True)
class Verdict:
    """03 3.2: ``error`` stops the run; ``conditions`` need a confirmation."""

    plugin_id: str | None
    error: str | None = None
    conditions: tuple[str, ...] = ()

    @property
    def runnable(self) -> bool:
        return self.error is None and not self.conditions

    @property
    def reason(self) -> str | None:
        """The code a refusal reports: the error, else the first condition."""
        if self.error is not None:
            return self.error
        return self.conditions[0] if self.conditions else None


@dataclass(frozen=True)
class DataPath:
    """05 3.7's ``DataPath``; ``abs_path`` is set when the value resolved."""

    field: str
    value: str | None
    display: str | None
    error: str | None
    abs_path: Path | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "field": self.field,
            "value": self.value,
            "display": self.display,
            "error": self.error,
        }


@dataclass(frozen=True)
class PluginRequest:
    """What ``request.json`` hands the child (03 3.3 step 2)."""

    plugin_file: Path
    plugin_sha256: str
    plugins_dir: Path
    module: str
    note_name: str
    note_type: str
    selector: str
    data_path: Path
    properties: Mapping[str, JsonValue]
    params: Mapping[str, JsonValue]

    def to_json(self, output_dir: Path) -> dict[str, JsonValue]:
        return {
            "plugin_file": str(self.plugin_file),
            "plugin_sha256": self.plugin_sha256,
            "plugins_dir": str(self.plugins_dir),
            "module": self.module,
            "note_name": self.note_name,
            "note_type": self.note_type,
            "selector": self.selector,
            "data_path": str(self.data_path),
            "properties": dict(self.properties),
            "params": dict(self.params),
            "output_dir": str(output_dir),
        }


@dataclass(frozen=True)
class NoteRead:
    """One read of the note file: its hash, mtime and frontmatter values."""

    sha256: str
    mtime: datetime
    fm_ok: bool
    note_type: str | None
    values: Mapping[str, PropertyValue]


@dataclass(frozen=True)
class Inspection:
    """Everything 03 3.2 looks at for one note, read once."""

    path: str
    name: str
    note: NoteRead | None
    snapshot: ProfileSnapshot | None = None
    entity: EntityDef | None = None
    plugin: AnalysisPluginDef | None = None
    trust: PluginTrust | None = None
    data_path: DataPath | None = None
    missing: tuple[str, ...] = ()
    filled_outputs: tuple[str, ...] = ()
    held: bool = False

    @property
    def analysis(self) -> AnalysisDef | None:
        return self.snapshot.analysis if self.snapshot is not None else None

    @property
    def is_target(self) -> bool:
        analysis = self.analysis
        note = self.note
        return (
            analysis is not None
            and note is not None
            and note.fm_ok
            and note.note_type == analysis.entity
        )

    def text_value(self, key: str | None) -> str | None:
        if key is None or self.note is None:
            return None
        value = self.note.values.get(key)
        return None if is_empty_value(value) else str(value)

    @property
    def selector(self) -> str | None:
        analysis = self.analysis
        return self.text_value(analysis.selector_field if analysis else None)

    @property
    def state(self) -> str | None:
        analysis = self.analysis
        return self.text_value(analysis.state_field if analysis else None)

    @property
    def is_pending(self) -> bool:
        analysis = self.analysis
        return analysis is not None and self.state == analysis.pending_value

    @property
    def untrusted(self) -> bool:
        return self.trust is not None and self.trust.trust == "required"

    @property
    def overwrite(self) -> bool:
        analysis = self.analysis
        done = analysis is not None and self.state == analysis.done_value
        return done or bool(self.filled_outputs)

    def plugin_sha256(self) -> str | None:
        if self.plugin is None or self.trust is None:
            return None
        wanted = plugin_relpath(self.plugin)
        found = next((f for f in self.trust.files if f.path == wanted), None)
        return found.sha256 if found is not None else None


@dataclass(frozen=True)
class RunRow:
    """One ``analysis_runs`` row (03 3.3)."""

    id: str
    note_path: str
    plugin_id: str
    plugin_sha256: str | None
    params_sha256: str
    data_path: str | None
    data_signature: str | None
    data_sha256: str | None
    origin: str
    started_at: str
    duration_ms: int | None
    outcome: str
    error_code: str | None = None
    quality: str | None = None
    quality_reasons: tuple[str, ...] = ()
    fields: Mapping[str, JsonValue] = field(default_factory=dict)
    plots: tuple[Mapping[str, str], ...] = ()
    batch_id: str | None = None
    log_tail: str | None = None

    def job_result(self) -> dict[str, JsonValue]:
        return {
            "outcome": self.outcome,
            "error_code": self.error_code,
            "quality": self.quality,
            "batch_id": self.batch_id,
        }

    def last_run(self) -> dict[str, JsonValue]:
        return {
            "id": self.id,
            "plugin_id": self.plugin_id,
            "origin": self.origin,
            "started_at": self.started_at,
            "duration_ms": self.duration_ms,
            "outcome": self.outcome,
            "error_code": self.error_code,
            "batch_id": self.batch_id,
        }


@dataclass(frozen=True)
class ChildRun:
    """What the child left behind: a result, or the error code of its failure."""

    result: AnalysisResult | None
    error_code: str | None
    log_tail: str
    duration_ms: int | None


@dataclass(frozen=True)
class Prepared:
    """The fixed inputs of one run, shared by every row it may record."""

    inspection: Inspection
    plugin: AnalysisPluginDef
    request: PluginRequest
    data_signature: str
    data_sha256: str | None
    origin: WriteOrigin
    started_at: str

    def failure_key(self) -> tuple[str, str, str]:
        note = self.inspection.note
        return (
            note.sha256 if note is not None else "",
            self.data_signature,
            self.request.plugin_sha256,
        )


# --- the child process ---


def plugin_relpath(plugin: AnalysisPluginDef) -> str:
    """The pack-relative file of ``plugin.module`` (``plugins/<module>.py``)."""
    return f"{PLUGINS_DIRNAME}/{plugin.module.replace('.', '/')}{PLUGIN_SUFFIX}"


def prepare_job_dir(job_dir: Path, request: PluginRequest) -> None:
    """Create ``job_dir`` with ``request.json`` and an empty ``out/`` (03 3.3)."""
    output_dir = job_dir / OUTPUT_DIRNAME
    output_dir.mkdir(parents=True)
    text = json.dumps(request.to_json(output_dir), ensure_ascii=False)
    (job_dir / REQUEST_FILE).write_text(text, encoding=UTF8)


def launch_plugin(job_dir: Path, *, timeout_s: float) -> ToolResult:
    """Run the plugin runner on ``job_dir`` in a child process.

    ``run_tool`` rebuilds the child's environment from its allow-list (03 1.4), so
    no API key reaches the plugin. ``-B`` and ``PYTHONDONTWRITEBYTECODE`` keep the
    child from writing byte code anywhere. The runner compiles every module of
    the pack from its source bytes; the installed libraries (numpy, scipy,
    matplotlib) load from their installed byte code, so a run does not recompile
    them.
    """
    extra_env = {**CHILD_ENV, "PYTHONPATH": str(REPO_ROOT)}
    argv = [sys.executable, "-B", "-m", RUNNER_MODULE, str(job_dir)]
    return run_tool(argv, timeout_s=timeout_s, cwd=job_dir, extra_env=extra_env)


Launcher = Callable[[Path], ToolResult]


def _tail(text: str) -> str:
    return text[-LOG_TAIL_CHARS:]


def _decode(data: bytes) -> str:
    return data.decode(UTF8, errors="replace")


def read_log(job_dir: Path, fallback: bytes = b"") -> str:
    try:
        return _tail((job_dir / LOG_FILE).read_text(encoding=UTF8, errors="replace"))
    except OSError:
        return _tail(_decode(fallback))


def exit_error(returncode: int) -> str:
    if returncode == EXIT_INPUT_ERROR:
        return PLUGIN_INPUT_ERROR
    if returncode == EXIT_PLUGIN_CHANGED:
        return PLUGIN_UNTRUSTED
    return PLUGIN_ERROR


def parse_result(job_dir: Path) -> AnalysisResult | None:
    """``result.json`` as an ``AnalysisResult``; ``None`` when it is not one."""
    try:
        data = json.loads((job_dir / RESULT_FILE).read_text(encoding=UTF8))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    fields, plots = data.get("fields"), data.get("plots")
    reasons = data.get("quality_reasons")
    if not (isinstance(fields, dict) and isinstance(plots, dict)):
        return None
    if not isinstance(reasons, list):
        return None
    not_computed = data.get(NOT_COMPUTED_KEY, [])
    if isinstance(not_computed, list):
        not_computed = tuple(not_computed)
    elif not isinstance(not_computed, str):  # a lone string is left to shape_errors
        return None
    return AnalysisResult(
        fields=fields,
        plots=plots,
        quality=data.get("quality"),  # type: ignore[arg-type]
        quality_reasons=tuple(reasons),
        not_computed=not_computed,
    )


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def result_errors(
    result: AnalysisResult, plugin: AnalysisPluginDef, output_dir: Path
) -> list[str]:
    """01 7.1: shape, keys outside ``output_fields`` and the plot files.

    ``not_computed`` names must be output fields too; a lone string there and
    entries that are not strings are already shape errors and are not looked up.
    """
    errors = list(result.shape_errors())
    allowed = set(plugin.output_fields)
    errors.extend(
        f"field {key!r} is not an output field"
        for key in result.fields
        if key not in allowed
    )
    if not isinstance(result.not_computed, str):
        errors.extend(
            f"not_computed {name!r} is not an output field"
            for name in result.not_computed
            if isinstance(name, str) and name not in allowed
        )
    errors.extend(
        f"plot {name!r}: {problem}"
        for name, file in result.plots.items()
        if (problem := plot_problem(output_dir, file)) is not None
    )
    return errors


def plot_problem(output_dir: Path, file: object) -> str | None:
    """Why ``file`` is not a usable plot inside ``output_dir``, or ``None``."""
    if not isinstance(file, str) or not file:
        return "file name is not text"
    candidate = output_dir / file
    root = output_dir.resolve()
    try:
        real = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return "file is missing"
    if candidate.is_symlink() or real.parent != root or not real.is_file():
        return "file is not a regular file in out/"
    if real.stat().st_size > MAX_PLOT_BYTES:
        return "file is larger than the limit"
    with real.open("rb") as handle:
        if handle.read(len(PNG_SIGNATURE)) != PNG_SIGNATURE:
            return "file is not a PNG"
    return None


def finite_number(value: object) -> bool:
    """A number that is a finite float; an integer too large for one is not."""
    if not _is_number(value):
        return False
    try:
        return math.isfinite(float(value))  # type: ignore[arg-type]
    except OverflowError:
        return False


def build_patch(
    analysis: AnalysisDef, plugin: AnalysisPluginDef, result: AnalysisResult
) -> tuple[dict[str, PatchValue], str, tuple[str, ...]]:
    """03 3.3's patch table: the outputs, the state and the quality.

    An output the plugin reports as not computed (its input column is absent)
    is written empty and leaves the quality alone; any other output without a
    finite value is written empty and lowers the quality to ``check``.
    """
    quality = str(result.quality)
    reasons = [str(reason) for reason in result.quality_reasons]
    not_computed = set(result.not_computed)
    patch: dict[str, PatchValue] = {}
    for key in plugin.output_fields:
        value = result.fields.get(key)
        if finite_number(value):
            patch[key] = value  # type: ignore[assignment]
            continue
        patch[key] = None
        if key in not_computed:
            continue
        quality = QUALITY_CHECK
        reasons.append(f"{key}: no finite value")
    patch[analysis.state_field] = analysis.done_value
    patch[analysis.quality_field] = quality
    return patch, quality, tuple(reasons)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def data_signature(path: Path) -> str:
    """``<size>:<mtime_ns>`` of a file; a folder adds up its files (03 3.3)."""
    if path.is_file():
        stat = path.stat()
        return f"{stat.st_size}:{stat.st_mtime_ns}"
    parts = sorted(
        f"{item.relative_to(path)}:{item.stat().st_size}:{item.stat().st_mtime_ns}"
        for item in path.rglob("*")
        if item.is_file()
    )
    return hashlib.sha256("\n".join(parts).encode(UTF8)).hexdigest()


def data_sha256(path: Path) -> str | None:
    if not path.is_file() or path.stat().st_size > DATA_SHA_LIMIT_BYTES:
        return None
    return file_sha256(path)


def params_sha256(params: Mapping[str, JsonValue]) -> str:
    text = json.dumps(params, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode(UTF8)).hexdigest()


def note_name(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return base[: -len(NOTE_SUFFIX)] if base.endswith(NOTE_SUFFIX) else base


# --- analysis_runs ---


_ROW_COLUMNS: Final = (
    "id, note_path, plugin_id, plugin_sha256, params_sha256, data_path, "
    "data_signature, data_sha256, origin, started_at, duration_ms, outcome, "
    "error_code, quality, quality_reasons_json, fields_json, plots_json, "
    "batch_id, log_tail"
)
_ROW_PLACEHOLDERS: Final = ", ".join("?" * len(_ROW_COLUMNS.split(", ")))


class AnalysisRunStore:
    """``app.sqlite``'s ``analysis_runs`` (the table comes from vault_state)."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def insert(self, row: RunRow) -> None:
        values = (
            row.id,
            row.note_path,
            row.plugin_id,
            row.plugin_sha256,
            row.params_sha256,
            row.data_path,
            row.data_signature,
            row.data_sha256,
            row.origin,
            row.started_at,
            row.duration_ms,
            row.outcome,
            row.error_code,
            row.quality,
            json.dumps(list(row.quality_reasons), ensure_ascii=False),
            json.dumps(dict(row.fields), ensure_ascii=False),
            json.dumps([dict(p) for p in row.plots], ensure_ascii=False),
            row.batch_id,
            row.log_tail,
        )
        with closing(sqlite3.connect(self._db_path)) as conn, conn:
            conn.execute(
                f"INSERT INTO analysis_runs ({_ROW_COLUMNS}) "
                f"VALUES ({_ROW_PLACEHOLDERS})",
                values,
            )

    def latest(self, note_path: str) -> RunRow | None:
        with closing(sqlite3.connect(self._db_path)) as conn:
            found = conn.execute(
                f"SELECT {_ROW_COLUMNS} FROM analysis_runs WHERE note_path = ? "
                "ORDER BY started_at DESC, rowid DESC LIMIT 1",
                (note_path,),
            ).fetchone()
        return _row_from_db(found) if found is not None else None


def _json_list(text: str | None) -> list[object]:
    value = json.loads(text) if text else []
    return value if isinstance(value, list) else []


def _row_from_db(found: Sequence[object]) -> RunRow:
    values = dict(zip(_ROW_COLUMNS.split(", "), found, strict=True))
    fields = json.loads(str(values["fields_json"] or "{}"))
    return RunRow(
        id=str(values["id"]),
        note_path=str(values["note_path"]),
        plugin_id=str(values["plugin_id"]),
        plugin_sha256=values["plugin_sha256"],  # type: ignore[arg-type]
        params_sha256=str(values["params_sha256"]),
        data_path=values["data_path"],  # type: ignore[arg-type]
        data_signature=values["data_signature"],  # type: ignore[arg-type]
        data_sha256=values["data_sha256"],  # type: ignore[arg-type]
        origin=str(values["origin"]),
        started_at=str(values["started_at"]),
        duration_ms=values["duration_ms"],  # type: ignore[arg-type]
        outcome=str(values["outcome"]),
        error_code=values["error_code"],  # type: ignore[arg-type]
        quality=values["quality"],  # type: ignore[arg-type]
        quality_reasons=tuple(
            str(r) for r in _json_list(values["quality_reasons_json"])  # type: ignore[arg-type]
        ),
        fields=fields if isinstance(fields, dict) else {},
        plots=tuple(
            p for p in _json_list(values["plots_json"]) if isinstance(p, dict)  # type: ignore[arg-type]
        ),
        batch_id=values["batch_id"],  # type: ignore[arg-type]
        log_tail=values["log_tail"],  # type: ignore[arg-type]
    )


# --- the scan's note notifications (03 8.1, 8.2) ---


@dataclass(frozen=True)
class NoteNotice:
    """A confirmation or warning the scan raises for one note.

    ``detail`` adds what defines the cause beyond ``params`` (the path value of
    a path warning), so a dismissal holds until the cause changes (8.1).
    """

    type: str
    params: dict[str, JsonValue]
    detail: str = ""

    def fingerprint(self) -> str:
        """The cause, not the note hash: saving the note again keeps one row."""
        return json.dumps(
            [self.params, self.detail], sort_keys=True, ensure_ascii=False
        )


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def open_note_notifications(
    notifier: NotificationService,
    types: Collection[str] = NOTE_NOTIFICATIONS,
) -> dict[tuple[str, str], list[Notification]]:
    """Every open row of ``types`` that has a path, by ``(type, path)``."""
    found: defaultdict[tuple[str, str], list[Notification]] = defaultdict(list)
    before: str | None = None
    while True:
        try:
            page = notifier.list(limit=MAX_LIST_LIMIT, before=before)
        except NotificationStoreUnavailableError:
            return {}
        for item in page:
            if item.type in types and item.path is not None:
                found[(item.type, item.path)].append(item)
        if len(page) < MAX_LIST_LIMIT:
            return dict(found)
        before = page[-1].id


class ScanNotices:
    """The note confirmations of one scan, settled against the open rows."""

    def __init__(self, notifier: NotificationService) -> None:
        self._notifier = notifier
        self._open = open_note_notifications(notifier)
        self._seen: set[str] = set()

    def settle(self, path: str, wanted: NoteNotice | None) -> None:
        """Keep or raise ``wanted`` for ``path``; resolve every other open row."""
        key = _nfc(path)
        self._seen.add(key)
        kept = False
        for type_ in NOTE_NOTIFICATIONS:
            rows = self._open.get((type_, key), [])
            if wanted is not None and type_ == wanted.type and self._same(rows, wanted):
                kept = True
            elif rows:
                self._notifier.resolve(type_, path)
        if wanted is not None and not kept:
            self._notifier.notify(
                wanted.type, wanted.params, wanted.fingerprint(), path=path
            )

    @staticmethod
    def _same(rows: Sequence[Notification], wanted: NoteNotice) -> bool:
        return len(rows) == 1 and rows[0].params == wanted.params

    def resolve_unseen(self) -> None:
        """Close the rows of notes that are no longer pending targets."""
        for type_, path in self._open:
            if path not in self._seen:
                self._notifier.resolve(type_, path)


# --- the analyzer ---


class MeasurementAnalyzer(BaseWorker):
    """The worker of 03 3: kinds ``analyze`` and ``analysis_scan``."""

    name = WORKER_MEASUREMENT_ANALYZER
    kinds = (JOB_ANALYZE, JOB_SCAN)

    def __init__(self, ctx: AppContext, *, launcher: Launcher | None = None) -> None:
        self._ctx = ctx
        self._launcher = launcher
        layout = StateLayout(ctx.settings.state_path)
        self._runs = AnalysisRunStore(layout.app_db)
        self._tmp_root = layout.tmp / ANALYSIS_TMP_DIRNAME
        settings = ctx.settings
        self._roots = ExternalRoots(
            raw=ExternalRoot(settings.raw_data_path, settings.host_paths.raw),
            ppt_watch=ExternalRoot(
                settings.ppt_watch_path, settings.host_paths.ppt_watch
            ),
        )
        self._failures: dict[str, tuple[str, str, str]] = {}
        self._lock = threading.Lock()
        self._unsubscribe: Callable[[], None] | None = None

    # --- lifecycle and the supervisor ---

    async def start(self) -> None:
        indexer = self._ctx.indexer
        if indexer is not None and self._unsubscribe is None:
            self._unsubscribe = indexer.subscribe(self.on_index_change)

    async def stop(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    def on_tick(self, tick: Tick) -> Sequence[Job]:
        snapshot = self._active()
        if snapshot is None or snapshot.analysis is None:
            return ()
        return (Job(JOB_SCAN, "", WriteOrigin.AGENT, PRIORITY_PERIODIC),)

    def on_profile_changed(self, profile_id: str | None = None) -> None:
        with self._lock:
            self._failures.clear()
        snapshot = self._active()
        if snapshot is None or snapshot.analysis is None:
            self._resolve_owned_notifications()

    def _resolve_owned_notifications(self) -> None:
        """Close every open analyzer notification: no scan will settle them (03 1.3)."""
        notifier = self._notifier()
        if notifier is None:
            return
        for type_, path in open_note_notifications(notifier, PATH_NOTIFICATIONS):
            notifier.resolve(type_, path)
        notifier.resolve(N_UNTRUSTED, None)

    def run(self, job: Job, context: JobContext) -> JobOutcome:
        if job.kind == JOB_SCAN:
            self.scan(context.submit)
            return JobOutcome.succeeded(None)
        waive = job.payload.get(WAIVE_KEY, ())
        row = self.analyze(
            job.key,
            origin=job.origin,
            waive=_waive_names(waive),
            job_id=context.job_id,
        )
        batches = (row.batch_id,) if row.batch_id else ()
        if row.outcome in (OUTCOME_FAILED, OUTCOME_REJECTED):
            return JobOutcome.failed(
                row.error_code or PLUGIN_ERROR,
                f"analysis {row.outcome}",
                result=row.job_result(),
                batch_ids=batches,
            )
        return JobOutcome.succeeded(row.job_result(), batches)

    def on_index_change(self, change: IndexChange) -> None:
        """A note edited by a person (or outside the app) queues a scan (03 1.1)."""
        if change.origin not in (None, HUMAN_EDIT_ORIGIN):
            return
        if not change.path.endswith(NOTE_SUFFIX):
            return
        if not self._inspect(change.path).is_target:
            return
        supervisor = self._ctx.services.find(SUPERVISOR)
        if supervisor is None:
            return
        try:
            supervisor.submit(Job(JOB_SCAN, "", WriteOrigin.AGENT, PRIORITY_HUMAN))
        except (ValueError, SupervisorClosedError):
            return

    # --- reading a note ---

    def _active(self) -> ProfileSnapshot | None:
        registry = self._ctx.registry
        profile_id = registry.active_id()
        return registry.get(profile_id) if profile_id is not None else None

    def _writer(self) -> VaultWriter | None:
        return self._ctx.writer

    def _read_note(self, path: str, entity: EntityDef | None) -> NoteRead | None:
        writer = self._writer()
        if writer is None:
            return None
        try:
            resolved = resolve_vault_path(path, purpose="read", config=writer.paths)
            if not resolved.exists or resolved.ext != NOTE_SUFFIX:
                return None
            data = resolved.abs_path.read_bytes()
            stat = resolved.abs_path.stat()
            text = decode_note(data)
        except (VaultPathError, OSError, ValueError):
            return None
        types = field_types(entity) if entity is not None else None
        parsed = parse_note(text, types=types)
        return NoteRead(
            sha256=hashlib.sha256(data).hexdigest(),
            mtime=datetime.fromtimestamp(stat.st_mtime, tz=local_zone()),
            fm_ok=parsed.fm_state == "ok",
            note_type=parsed.note_type,
            values=parsed.values(),
        )

    def _inspect(self, path: str) -> Inspection:
        snapshot = self._active()
        analysis = snapshot.analysis if snapshot is not None else None
        entity = snapshot.entities.get(analysis.entity) if analysis else None
        base = Inspection(
            path=path,
            name=note_name(path),
            note=self._read_note(path, entity),
            snapshot=snapshot,
            entity=entity,
        )
        if not base.is_target or snapshot is None or analysis is None:
            return base
        selector = base.selector
        plugin = next(
            (p for p in snapshot.analysis_plugins if selector in p.when), None
        )
        writer = self._writer()
        return Inspection(
            path=path,
            name=base.name,
            note=base.note,
            snapshot=snapshot,
            entity=entity,
            plugin=plugin,
            trust=self._ctx.registry.trust_status(snapshot.id) if plugin else None,
            data_path=self._data_path(base, analysis),
            missing=self._missing(base, analysis, snapshot),
            filled_outputs=_filled(base, plugin),
            held=writer.is_held(path) if writer is not None else False,
        )

    def _data_path(self, inspection: Inspection, analysis: AnalysisDef) -> DataPath:
        key = analysis.data_path_field
        value = inspection.text_value(key)
        try:
            found = resolve_external_path("raw", value or "", roots=self._roots)
        except ExternalPathError as error:
            return DataPath(key, value, None, error.code)
        return DataPath(key, value, found.display, None, found.abs_path)

    def _missing(
        self, inspection: Inspection, analysis: AnalysisDef, snapshot: ProfileSnapshot
    ) -> tuple[str, ...]:
        """Required fields left empty, apart from the ones the analysis fills."""
        note = inspection.note
        if note is None:
            return ()
        skipped = {
            analysis.data_path_field,
            analysis.state_field,
            analysis.quality_field,
        }
        skipped |= {k for p in snapshot.analysis_plugins for k in p.output_fields}
        values = {k: v for k, v in note.values.items()}
        required = self._ctx.registry.required_keys(analysis.entity, values)
        return tuple(
            key
            for key in required
            if key not in skipped and is_empty_value(note.values.get(key))
        )

    # --- verdicts (03 3.2) ---

    def precheck(self, path: str, *, waive: Collection[str] = ()) -> Verdict:
        """The manual verdict; reads only and never starts the plugin."""
        return self._manual_verdict(self._inspect(path), waive)

    def precheck_action(self, action: NotificationAction) -> str | None:
        """``NotificationService.set_action_check('analyze', ...)``."""
        waive = _waive_names(action.args.get(WAIVE_KEY, ()))
        return self.precheck(action.key, waive=waive).reason

    def _manual_verdict(
        self, inspection: Inspection, waive: Collection[str]
    ) -> Verdict:
        if not inspection.is_target:
            return Verdict(None, NOT_ANALYZABLE)
        plugin = inspection.plugin
        if plugin is None:
            return Verdict(None, NO_PLUGIN)
        if inspection.untrusted or inspection.plugin_sha256() is None:
            return Verdict(plugin.id, PLUGIN_UNTRUSTED)
        conditions: list[str] = []
        data_path = inspection.data_path
        if data_path is not None and data_path.error == RAW_MISSING:
            conditions.append(NEEDS_PATH)
        elif data_path is not None and data_path.error is not None:
            return Verdict(plugin.id, data_path.error)
        if inspection.missing:
            conditions.append(MISSING_CONDITIONS)
        if inspection.overwrite:
            conditions.append(OVERWRITE)
        waived = set(waive) & WAIVABLE
        return Verdict(plugin.id, None, tuple(c for c in conditions if c not in waived))

    def blocked_reason(self, inspection: Inspection) -> str | None:
        """05 3.7's ``blocked``: the scan-side condition, ``None`` when it would run."""
        if inspection.plugin is None:
            return NO_PLUGIN
        if inspection.untrusted or inspection.plugin_sha256() is None:
            return PLUGIN_UNTRUSTED
        data_path = inspection.data_path
        if data_path is not None and data_path.error == RAW_MISSING:
            return NEEDS_PATH
        if data_path is not None and data_path.error is not None:
            return data_path.error
        if inspection.missing:
            return MISSING_CONDITIONS
        if inspection.overwrite:
            return OVERWRITE
        if inspection.held:
            return ROLLBACK_HOLD
        return None

    def _scan_block(self, inspection: Inspection) -> str | None:
        blocked = self.blocked_reason(inspection)
        if blocked is not None:
            return blocked
        sha = inspection.plugin_sha256()
        data_path = inspection.data_path
        note = inspection.note
        if note is None or sha is None or data_path is None:
            return NOT_ANALYZABLE
        abs_path = data_path.abs_path
        signature = data_signature(abs_path) if abs_path is not None else ""
        with self._lock:
            last = self._failures.get(inspection.path)
        if last == (note.sha256, signature, sha):
            return SAME_FAILURE
        age = now_local() - note.mtime
        if timedelta(0) <= age < RECENT_CHANGE:
            return RECENTLY_CHANGED
        return None

    # --- the list of 05 3.7 ---

    def target_paths(self) -> list[str]:
        """Notes of the active ``analysis.entity`` type, by the index."""
        snapshot = self._active()
        indexer: Indexer | None = self._ctx.indexer
        if snapshot is None or snapshot.analysis is None or indexer is None:
            return []
        if indexer.status != "ready":
            return []
        entity = snapshot.analysis.entity
        items = indexer.tree(kinds=("md",), limit=ALL_NOTES_LIMIT).items
        return sorted(item.path for item in items if item.type == entity)

    def pending(self) -> list[Inspection]:
        found = (self._inspect(path) for path in self.target_paths())
        return [item for item in found if item.is_target and item.is_pending]

    # --- the scan ---

    def scan(self, submit: Callable[[Job], object]) -> list[str]:
        """Judge every pending note; submit an ``analyze`` job for each that passes.

        The note confirmations follow the verdict: one open row per note and
        cause, closed when the cause changes or the note leaves the pending list.
        """
        submitted: list[str] = []
        notifier = self._notifier()
        notices = ScanNotices(notifier) if notifier is not None else None
        for inspection in self.pending():
            block = self._scan_block(inspection)
            if notices is not None:
                notices.settle(inspection.path, self._note_notice(inspection, block))
            if block is None:
                path = inspection.path
                submit(Job(JOB_ANALYZE, path, WriteOrigin.AGENT, PRIORITY_PERIODIC))
                submitted.append(path)
            elif block == PLUGIN_UNTRUSTED:
                self._raise_untrusted(inspection)
        if notices is not None:
            notices.resolve_unseen()
        return submitted

    def _notifier(self) -> NotificationService | None:
        service = self._ctx.services.find(NOTIFICATIONS)
        return service if isinstance(service, NotificationService) else None

    def _raise_untrusted(self, inspection: Inspection) -> None:
        notifier = self._notifier()
        trust = inspection.trust
        if notifier is None or trust is None:
            return
        hashes = ",".join(sorted(f"{f.path}={f.sha256}" for f in trust.files))
        notifier.notify(
            N_UNTRUSTED, {"profile_id": trust.profile_id}, hashes, path=None
        )

    def _note_notice(
        self, inspection: Inspection, block: str | None
    ) -> NoteNotice | None:
        """The note confirmation or warning of ``block`` (03 8.2), if it has one."""
        data_path = inspection.data_path
        field_name = data_path.field if data_path is not None else ""
        if block is None:
            return None
        if block == NEEDS_PATH:
            return NoteNotice(N_NEEDS_PATH, {"field": field_name})
        if block.startswith("raw_"):
            value = data_path.value if data_path is not None else None
            params: dict[str, JsonValue] = {"code": block, "field": field_name}
            return NoteNotice(N_PATH_INVALID, params, value or "")
        if block == MISSING_CONDITIONS:
            return NoteNotice(N_MISSING, {"fields": list(inspection.missing)})
        if block == OVERWRITE:
            return NoteNotice(N_OVERWRITE, {"fields": list(inspection.filled_outputs)})
        return None

    # --- one run (03 3.3) ---

    def analyze(
        self,
        path: str,
        *,
        origin: WriteOrigin,
        waive: Collection[str] = (),
        job_id: str | None = None,
    ) -> RunRow:
        """Run the plugin on ``path`` and record the outcome (one batch per note).

        Raises ``JobFailedError`` when the verdict (repeated here, trust included)
        refuses the run; the code is the verdict's error or
        ``confirmation_required``.
        """
        inspection = self._inspect(path)
        self._check_runnable(inspection, origin, waive)
        prepared = self._prepare(inspection, origin)
        job_dir = self._tmp_root / (job_id or uuid.uuid4().hex)
        if job_dir.exists():
            shutil.rmtree(job_dir)
        try:
            prepare_job_dir(job_dir, prepared.request)
            child = self._run_child(job_dir, prepared.plugin)
            return self._finish_or_record(prepared, child, job_dir / OUTPUT_DIRNAME)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _finish_or_record(
        self, prepared: Prepared, child: ChildRun, output_dir: Path
    ) -> RunRow:
        """``_finish``; an unexpected error is a failed run, remembered like any other.

        Without this the error would leave no run row and no failure memory, and
        the next scan would start the plugin again (03 3.2 "같은 실패").
        Suspension and verdict refusals keep their own meaning for the supervisor.
        """
        try:
            return self._finish(prepared, child, output_dir)
        except (JobFailedError, GuardrailViolationError, SnapshotFailedError):
            raise
        except Exception:  # noqa: BLE001 - any other error ends this run as failed
            logger.exception("analysis of %s failed", prepared.inspection.path)
            failed = ChildRun(None, PLUGIN_ERROR, child.log_tail, child.duration_ms)
            return self._record_failure(prepared, failed, OUTCOME_FAILED, PLUGIN_ERROR)

    def _check_runnable(
        self, inspection: Inspection, origin: WriteOrigin, waive: Collection[str]
    ) -> None:
        if origin is WriteOrigin.AGENT:
            if not inspection.is_target:
                raise JobFailedError(NOT_ANALYZABLE, "not an analysis target")
            block = self.blocked_reason(inspection)
            if block is not None:
                raise JobFailedError(block, "the scan verdict refuses the run")
            return
        verdict = self._manual_verdict(inspection, waive)
        if verdict.error is not None:
            raise JobFailedError(verdict.error, "the verdict refuses the run")
        if verdict.conditions:
            raise JobFailedError(CONFIRMATION_REQUIRED, ",".join(verdict.conditions))

    def _prepare(self, inspection: Inspection, origin: WriteOrigin) -> Prepared:
        plugin = inspection.plugin
        data_path = inspection.data_path
        sha = inspection.plugin_sha256()
        snapshot = inspection.snapshot
        note = inspection.note
        if (
            plugin is None
            or sha is None
            or snapshot is None
            or note is None
            or data_path is None
            or data_path.abs_path is None
        ):
            raise JobFailedError(NOT_ANALYZABLE, "the note cannot be analysed")
        plugins_dir = self._pack_root(snapshot.id) / PLUGINS_DIRNAME
        request = PluginRequest(
            plugin_file=plugins_dir.parent / plugin_relpath(plugin),
            plugin_sha256=sha,
            plugins_dir=plugins_dir,
            module=plugin.module,
            note_name=inspection.name,
            note_type=snapshot.analysis.entity if snapshot.analysis else "",
            selector=inspection.selector or "",
            data_path=data_path.abs_path,
            properties=dict(note.values),
            params=dict(plugin.params),
        )
        return Prepared(
            inspection=inspection,
            plugin=plugin,
            request=request,
            data_signature=data_signature(data_path.abs_path),
            data_sha256=data_sha256(data_path.abs_path),
            origin=origin,
            started_at=now_local().isoformat(timespec="seconds"),
        )

    def _pack_root(self, profile_id: str) -> Path:
        reports = self._ctx.registry.reports()
        report = next((r for r in reports if r.id == profile_id), None)
        if report is None:
            raise JobFailedError(NO_PLUGIN, f"profile {profile_id!r} has no pack")
        return Path(report.dir)

    def _run_child(self, job_dir: Path, plugin: AnalysisPluginDef) -> ChildRun:
        try:
            if self._launcher is not None:
                tool = self._launcher(job_dir)
            else:
                tool = launch_plugin(job_dir, timeout_s=plugin.timeout_s)
        except ToolTimeoutError as error:
            log = read_log(job_dir, error.stdout + error.stderr)
            return ChildRun(None, PLUGIN_TIMEOUT, log, plugin.timeout_s * MS_PER_S)
        except ToolUnavailableError as error:
            return ChildRun(None, PLUGIN_UNAVAILABLE, _tail(str(error)), None)
        log = read_log(job_dir, tool.stdout + tool.stderr)
        duration = round(tool.duration_s * MS_PER_S)
        if tool.returncode != EXIT_OK:
            return ChildRun(None, exit_error(tool.returncode), log, duration)
        result = parse_result(job_dir)
        if result is None:
            return ChildRun(None, RESULT_INVALID, log, duration)
        return ChildRun(result, None, log, duration)

    def _finish(self, prepared: Prepared, child: ChildRun, output_dir: Path) -> RunRow:
        result = child.result
        if result is None:
            return self._record_failure(
                prepared, child, OUTCOME_FAILED, child.error_code or PLUGIN_ERROR
            )
        errors = result_errors(result, prepared.plugin, output_dir)
        if errors:
            log = _tail("\n".join(errors) + "\n" + child.log_tail)
            failed = ChildRun(result, RESULT_INVALID, log, child.duration_ms)
            return self._record_failure(
                prepared, failed, OUTCOME_REJECTED, RESULT_INVALID
            )
        return self._write(prepared, child, result, output_dir)

    def _base_row(
        self, prepared: Prepared, child: ChildRun, outcome: str, error_code: str | None
    ) -> RunRow:
        data_path = prepared.inspection.data_path
        return RunRow(
            id=uuid.uuid4().hex,
            note_path=prepared.inspection.path,
            plugin_id=prepared.plugin.id,
            plugin_sha256=prepared.request.plugin_sha256,
            params_sha256=params_sha256(prepared.request.params),
            data_path=data_path.value if data_path is not None else None,
            data_signature=prepared.data_signature,
            data_sha256=prepared.data_sha256,
            origin=prepared.origin.value,
            started_at=prepared.started_at,
            duration_ms=child.duration_ms,
            outcome=outcome,
            error_code=error_code,
            log_tail=child.log_tail or None,
        )

    def _record_failure(
        self, prepared: Prepared, child: ChildRun, outcome: str, code: str
    ) -> RunRow:
        row = self._base_row(prepared, child, outcome, code)
        self._runs.insert(row)
        with self._lock:
            self._failures[prepared.inspection.path] = prepared.failure_key()
        notifier = self._notifier()
        if notifier is not None:
            fingerprint = ":".join(prepared.failure_key())
            params: dict[str, JsonValue] = {
                "code": code,
                "plugin_id": prepared.plugin.id,
            }
            notifier.notify(
                N_FAILED, params, fingerprint, path=prepared.inspection.path
            )
        return row

    def _write(
        self,
        prepared: Prepared,
        child: ChildRun,
        result: AnalysisResult,
        output_dir: Path,
    ) -> RunRow:
        inspection = prepared.inspection
        analysis = inspection.analysis
        writer = self._writer()
        if analysis is None or writer is None:
            raise JobFailedError(WRITES_SUSPENDED, "no writer")
        patch, quality, reasons = build_patch(analysis, prepared.plugin, result)
        allowed = self._ctx.registry.agent_patch_keys(analysis.entity)
        if not set(patch) <= allowed:
            row = self._base_row(prepared, child, OUTCOME_FAILED, PATCH_KEYS_INVALID)
            self._runs.insert(row)
            return row
        detail = f"{PLUGIN_ORIGIN_PREFIX}{prepared.plugin.id}"
        action = f"{ACTION_PREFIX}{inspection.name}"
        plots: list[dict[str, str]] = []
        batch_id: str | None = None
        stale = False
        try:
            with writer.batch(prepared.origin, detail, action) as batch:
                if self._inputs_changed(inspection):
                    stale = True
                else:
                    batch_id = batch.id
                    plots = self._write_plots(batch, inspection, result, output_dir)
                    batch.patch_frontmatter(inspection.path, patch)
        except GuardrailViolationError as error:
            if error.code == WRITES_SUSPENDED:
                raise
            row = self._base_row(prepared, child, OUTCOME_FAILED, error.code)
            self._runs.insert(row)
            return row
        except SnapshotFailedError:
            raise
        if stale:
            row = self._base_row(prepared, child, OUTCOME_STALE, STALE_INPUT)
            self._runs.insert(row)
            return row
        return self._record_written(
            prepared, child, quality, reasons, patch, plots, batch_id
        )

    def _inputs_changed(self, inspection: Inspection) -> bool:
        """03 3.3 step 6: an input or an output key differs from the first read.

        The inputs are the data path, the selector and the state. The design
        lists only those; the output fields and the quality are added so that a
        value a person typed while the plugin ran is never overwritten without
        the overwrite confirmation (worker-writes-6).
        """
        analysis = inspection.analysis
        if analysis is None:
            return True
        current = self._read_note(inspection.path, inspection.entity)
        if current is None or not current.fm_ok:
            return True
        outputs = inspection.plugin.output_fields if inspection.plugin else ()
        keys = (
            analysis.data_path_field,
            analysis.selector_field,
            analysis.state_field,
            analysis.quality_field,
            *outputs,
        )
        before = inspection.note.values if inspection.note is not None else {}
        return any(before.get(key) != current.values.get(key) for key in keys)

    def _write_plots(
        self,
        batch: WriteBatch,
        inspection: Inspection,
        result: AnalysisResult,
        output_dir: Path,
    ) -> list[dict[str, str]]:
        folder = self._plots_folder(inspection)
        written: list[dict[str, str]] = []
        for name, file in result.plots.items():
            target = f"{folder}/{safe_filename(inspection.name)}.{name}{PLOT_SUFFIX}"
            data = (output_dir / str(file)).read_bytes()
            outcome = batch.write_attachment(target, data)
            written.append({"name": str(name), "path": outcome.path})
        return written

    def _plots_folder(self, inspection: Inspection) -> str:
        snapshot = inspection.snapshot
        folders = snapshot.folders if snapshot is not None else {}
        root = folders.get(ATTACHMENTS_ROLE, "").strip("/")
        return f"{root}/{PLOTS_FOLDER}" if root else PLOTS_FOLDER

    def _record_written(
        self,
        prepared: Prepared,
        child: ChildRun,
        quality: str,
        reasons: tuple[str, ...],
        patch: Mapping[str, PatchValue],
        plots: Sequence[Mapping[str, str]],
        batch_id: str | None,
    ) -> RunRow:
        outputs = {
            key: value  # type: ignore[misc]
            for key, value in patch.items()
            if key in prepared.plugin.output_fields
        }
        base = self._base_row(prepared, child, OUTCOME_WRITTEN, None)
        row = replace(
            base,
            quality=quality,
            quality_reasons=reasons,
            fields=outputs,
            plots=tuple(plots),
            batch_id=batch_id,
        )
        self._runs.insert(row)
        path = prepared.inspection.path
        with self._lock:
            self._failures.pop(path, None)
        notifier = self._notifier()
        if notifier is not None:
            for type_ in (*NOTE_NOTIFICATIONS, N_FAILED):
                notifier.resolve(type_, path)
        return row

    # --- reading results (05 3.7) ---

    def inspect(self, path: str) -> Inspection:
        return self._inspect(path)

    def latest_run(self, path: str) -> RunRow | None:
        return self._runs.latest(path)


def _filled(
    inspection: Inspection, plugin: AnalysisPluginDef | None
) -> tuple[str, ...]:
    note = inspection.note
    if plugin is None or note is None:
        return ()
    return tuple(
        key for key in plugin.output_fields if not is_empty_value(note.values.get(key))
    )


def _waive_names(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Iterable):
        return tuple(str(item) for item in value)
    return ()


def submit_analyze(
    ctx: AppContext, path: str, *, waive: Collection[str] = ()
) -> JobHandle:
    """Queue one manual ``analyze`` job (05 3.7): ``human_triggered``, priority 0."""
    supervisor = ctx.services.get(SUPERVISOR)
    payload = {WAIVE_KEY: sorted(set(waive))}
    job = Job(JOB_ANALYZE, path, WriteOrigin.HUMAN_TRIGGERED, PRIORITY_HUMAN, payload)
    return supervisor.submit(job)


MEASUREMENT_ANALYZER: Final = ServiceKey("measurement_analyzer", MeasurementAnalyzer)


def install(ctx: AppContext) -> None:
    """Register the analyzer, its worker and the ``analyze`` pre-check."""
    analyzer = MeasurementAnalyzer(ctx)
    ctx.services.register(MEASUREMENT_ANALYZER, analyzer, lifecycle=True)
    supervisor = ctx.services.find(SUPERVISOR)
    if supervisor is not None:
        supervisor.register(analyzer)
    notifier = ctx.services.find(NOTIFICATIONS)
    if isinstance(notifier, NotificationService):
        notifier.set_action_check(JOB_ANALYZE, analyzer.precheck_action)
