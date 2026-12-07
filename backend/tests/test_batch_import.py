"""Batch import of notes from CSV, JSON, BibTeX and CSL-JSON (docs 03 2.3).

Runs the real knap CLI on a vault seeded from ``sample_vault/`` (clock frozen at
2026-10-06 09:00 KST, ``computational-sim`` active). Name tokens from enum and
link fields, a folder token and a ``bool`` field run on the form-feature clone
of ``test_note_creation`` (``featured_ctx``), activated through the registry
with the index rebuilt, as the profile switch route does.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
import tracemalloc
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from pathlib import Path

import pytest

from backend.app_context import AppContext
from backend.core.batch_import import (
    MAX_COLUMNS,
    MAX_ROWS,
    BatchCommitResult,
    BatchHasErrorsError,
    BatchImportError,
    BatchImportService,
    BatchPartiallyCommittedError,
    BatchPreview,
    BatchPreviewStore,
    DuplicateColumnError,
    EntityNotImportableError,
    ImportExpiredError,
    TooManyRenderErrorsError,
    UploadTooLargeError,
)
from backend.core.guardrails import WriteOrigin
from backend.core.knap_runner import (
    BatchResult,
    KnapDataError,
    KnapDiagnostic,
    KnapRunner,
)
from backend.core.note_creation import FormRef, NoteCreator, RenderRequest
from backend.core.note_file import UNCERTAIN, parse_note
from backend.core.vault_indexer import IndexNotReadyError
from backend.core.vault_writer import VaultWriter
from backend.plugin_api import JsonValue
from backend.tests.conftest import BUILTIN_PROFILE_ID, FrozenClock
from backend.tests.test_note_creation import clone_with_form_features

IMPORT_DETAIL = "api:templates.batch"
INPUTS = "18_Sim_Inputs"
SEED_LITERATURE_KEY = "chernyaeva2023apoe"
SEED_LITERATURE_DOI = "10.15252/embr.202256467"


# --- helpers -------------------------------------------------------------------------


@pytest.fixture
def featured_ctx(app_ctx: AppContext) -> AppContext:
    """``app_ctx`` with the form-feature clone of ``test_note_creation`` active."""
    clone_with_form_features(app_ctx)
    return app_ctx


def _activate(ctx: AppContext, profile_id: str) -> None:
    ctx.registry.set_active(profile_id)
    assert ctx.indexer is not None
    ctx.indexer.on_profiles_changed()


def _store(ctx: AppContext) -> BatchPreviewStore:
    return BatchPreviewStore.for_state(ctx.settings.state_path)


def _service(
    ctx: AppContext,
    store: BatchPreviewStore | None = None,
    knap: KnapRunner | None = None,
) -> BatchImportService:
    assert ctx.indexer is not None and ctx.writer is not None
    return BatchImportService(
        registry=ctx.registry,
        knap=knap or ctx.knap,
        indexer=ctx.indexer,
        writer=ctx.writer,
        store=store or _store(ctx),
        raw_root=ctx.settings.raw_data_path,
    )


def _vault(ctx: AppContext) -> Path:
    return ctx.vault_state.vault_path


def _read(ctx: AppContext, rel: str) -> str:
    return (_vault(ctx) / rel).read_text(encoding="utf-8")


def _git(vault: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=vault, capture_output=True, text=True, check=True
    ).stdout


def _vault_snapshot(vault: Path) -> tuple[list[tuple[str, bytes]], str, str]:
    files = sorted(
        (str(path.relative_to(vault)), path.read_bytes())
        for path in vault.rglob("*")
        if path.is_file() and ".git" not in path.parts
    )
    return files, _git(vault, "rev-parse", "HEAD"), _git(vault, "status", "--porcelain")


def _csv(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


def _rows(preview: BatchPreview) -> dict[int, Mapping[str, object]]:
    return {row.row: row.to_dict() for row in preview.rows}


def _codes(preview: BatchPreview, row: int) -> list[tuple[str, str | None]]:
    found = next(item for item in preview.rows if item.row == row)
    return [(error.code, error.field) for error in found.errors]


# --- one batch per built-in profile ---------------------------------------------------

PROFILE_CASES: Sequence[tuple[str, str, bytes, list[str]]] = [
    (
        BUILTIN_PROFILE_ID,
        "sim_input",
        _csv("date,ensemble", "2026-10-06,NPT", ",NVT"),
        [f"{INPUTS}/INP-261006-01.md", f"{INPUTS}/INP-261006-02.md"],
    ),
    (
        BUILTIN_PROFILE_ID,
        "system",
        _csv("composition,n_atoms,codebase", "water box,300,CODE-gromacs"),
        ["17_Systems/SYS-003.md"],
    ),
]


@pytest.mark.parametrize(("profile_id", "entity", "upload", "paths"), PROFILE_CASES)
def test_batch_import_builtin_profile_entity_creates_every_row(
    app_ctx: AppContext,
    profile_id: str,
    entity: str,
    upload: bytes,
    paths: list[str],
) -> None:
    _activate(app_ctx, profile_id)
    service = _service(app_ctx)

    preview = service.preview(entity, upload, format="csv")
    result = service.commit(preview.job_id)

    assert preview.ok == len(paths)
    assert [row.path for row in preview.rows] == paths
    assert result.created == paths
    assert result.skipped == []
    for path in paths:
        note = parse_note(_read(app_ctx, path))
        assert note.note_type == entity


def test_batch_import_values_are_typed_in_created_notes(app_ctx: AppContext) -> None:
    service = _service(app_ctx)

    preview = service.preview(
        "sim_input", _csv("ensemble,temperature_K", "NPT,310"), format="csv"
    )
    service.commit(preview.job_id)

    text = _read(app_ctx, f"{INPUTS}/INP-261006-01.md")
    assert "temperature_K: 310\n" in text
    assert 'ensemble: "NPT"' in text


def test_batch_import_json_array_of_objects(app_ctx: AppContext) -> None:
    upload = json.dumps(
        [{"ensemble": "NVT", "temperature_K": 298.5, "system": "SYS-002"}]
    ).encode()

    preview = _service(app_ctx).preview("sim_input", upload, format="json")

    assert preview.ok == 1
    assert preview.rows[0].name == "INP-261006-01"


# --- the docs 03 2.3 tests ------------------------------------------------------------


def test_batch_preview_writes_nothing_to_vault(app_ctx: AppContext) -> None:
    vault = _vault(app_ctx)
    before = _vault_snapshot(vault)
    store = _store(app_ctx)

    preview = _service(app_ctx, store).preview(
        "sim_input", _csv("date,ensemble", "2026-10-06,NPT"), format="csv"
    )

    assert preview.ok == 1
    assert _vault_snapshot(vault) == before
    assert (store.root / preview.job_id).is_dir()


def test_batch_preview_reports_every_bad_row(featured_ctx: AppContext) -> None:
    upload = _csv(
        "kind,system,input,date,data_path",
        "md,SYS-001,INP-261110-01,2026-10-06,apoe-fh/c36_clust5_4.csv",
        "qm,SYS-001,INP-261110-01,2026-10-06,",
        "md,SYS-001,INP-261110-01,2026/10/06,",
        "mc,SYS-001,INP-999999-99,2026-10-06,",
        "mc,SYS-002,INP-261110-02,2026-10-06,/abs/data.csv",
        ",SYS-002,INP-261110-02,2026-10-06,",
        "mc,SYS-002,INP-261110-02,2026-10-06,apoe-fh/missing.csv",
    )

    preview = _service(featured_ctx).preview("sim_run", upload, format="csv")

    assert preview.total == 7
    assert preview.ok == 2
    assert preview.errors == 5
    assert _codes(preview, 1) == []
    assert _codes(preview, 2) == [("enum_violation", "kind")]
    assert _codes(preview, 3) == [("bad_date", "date")]
    assert _codes(preview, 4) == [("unknown_link_target", "input")]
    assert _codes(preview, 5) == [("bad_path", "data_path")]
    assert _codes(preview, 6) == [("name_token_missing", "kind")]
    rows = _rows(preview)
    assert rows[7]["status"] == "ok"
    assert rows[7]["warnings"] == ["raw_not_found: data_path"]
    assert rows[1]["name"] == "SIM-261006-01 SYS-001 MD"
    assert rows[7]["path"] == "25_Sim_Runs/mc/SIM-261006-02 SYS-002 mc.md"


def test_batch_preview_number_and_bool_errors_are_row_errors(
    featured_ctx: AppContext,
) -> None:
    service = _service(featured_ctx)

    inputs = service.preview(
        "sim_input", _csv("ensemble,temperature_K", "NPT,hot", "NVT,inf"), format="csv"
    )
    runs = service.preview(
        "sim_run",
        _csv("kind,system,input,restarted", "md,SYS-001,INP-261110-01,maybe"),
        format="csv",
    )

    assert _codes(inputs, 1) == [("bad_number", "temperature_K")]
    assert _codes(inputs, 2) == [("bad_number", "temperature_K")]
    assert _codes(runs, 1) == [("bad_bool", "restarted")]


def test_batch_commit_is_one_batch_and_rolls_back_as_one(app_ctx: AppContext) -> None:
    vault = _vault(app_ctx)
    service = _service(app_ctx)
    preview = service.preview(
        "sim_input",
        _csv("date,ensemble", "2026-10-06,a", "2026-10-06,b", "2026-10-07,c"),
        format="csv",
    )

    result = service.commit(preview.job_id)

    assert result.created == [
        f"{INPUTS}/INP-261006-01.md",
        f"{INPUTS}/INP-261006-02.md",
        f"{INPUTS}/INP-261007-01.md",
    ]
    subjects = _git(vault, "log", "--format=%s").splitlines()
    commits = [s for s in subjects if f"(batch {result.batch_id})" in s]
    assert len(commits) == 1
    assert commits[0].startswith("[agent] ")
    assert app_ctx.writer is not None
    rollback = app_ctx.writer.rollback(result.batch_id)
    assert sorted(rollback.reverted) == sorted(result.created)
    assert not any((vault / path).exists() for path in result.created)


def test_batch_commit_sequence_race_rerenders_row(app_ctx: AppContext) -> None:
    service = _service(app_ctx)
    preview = service.preview(
        "sim_input",
        _csv("date,ensemble", "2026-10-06,a", "2026-10-06,b"),
        format="csv",
    )
    assert [row.name for row in preview.rows] == ["INP-261006-01", "INP-261006-02"]
    assert app_ctx.indexer is not None and app_ctx.writer is not None
    human = NoteCreator(
        registry=app_ctx.registry,
        knap=app_ctx.knap,
        indexer=app_ctx.indexer,
        writer=app_ctx.writer,
    ).render(RenderRequest(FormRef("entity", "sim_input"), {}))
    assert human.name == "INP-261006-01"

    result = service.commit(preview.job_id)

    assert result.created == [
        f"{INPUTS}/INP-261006-02.md",
        f"{INPUTS}/INP-261006-03.md",
    ]
    assert "# INP-261006-03\n" in _read(app_ctx, f"{INPUTS}/INP-261006-03.md")
    assert 'ensemble: "b"' in _read(app_ctx, f"{INPUTS}/INP-261006-03.md")


def test_batch_plugin_owned_column_ignored(app_ctx: AppContext) -> None:
    upload = _csv(
        "kind,input,obs_mean,status,unknown",
        "md,INP-261110-01,-2293947.1,processed,zzz",
    )
    service = _service(app_ctx)

    preview = service.preview("sim_run", upload, format="csv")
    result = service.commit(preview.job_id)

    assert preview.ignored_columns == ["obs_mean", "status", "unknown"]
    text = _read(app_ctx, result.created[0])
    values = dict(parse_note(text).values())
    assert values["obs_mean"] in (None, "")
    assert values["status"] == "raw"


def test_batch_system_owned_id_field_column_ignored(featured_ctx: AppContext) -> None:
    upload = _csv("kind,system,input,run_id", "md,SYS-001,INP-261110-01,X-1")
    service = _service(featured_ctx)

    preview = service.preview("sim_run", upload, format="csv")
    result = service.commit(preview.job_id)

    assert preview.ignored_columns == ["run_id"]
    values = dict(parse_note(_read(featured_ctx, result.created[0])).values())
    assert values["run_id"] == "SIM-261006-01 SYS-001 MD"


# --- header mapping -------------------------------------------------------------------


def test_batch_preview_label_headers_map_to_fields(app_ctx: AppContext) -> None:
    preview = _service(app_ctx).preview(
        "sim_input", _csv("작성일,Ensemble", "2026-10-06,NPT"), format="csv"
    )

    assert preview.ignored_columns == []
    assert preview.rows[0].name == "INP-261006-01"


def test_batch_preview_two_columns_for_one_field_raise_duplicate_column(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(DuplicateColumnError) as caught:
        _service(app_ctx).preview(
            "sim_input", _csv("ensemble,Ensemble", "a,b"), format="csv"
        )

    assert caught.value.code == "duplicate_column"
    assert caught.value.details == {
        "field": "ensemble",
        "columns": ["ensemble", "Ensemble"],
    }


def test_batch_preview_column_map_replaces_header_matching(
    app_ctx: AppContext,
) -> None:
    preview = _service(app_ctx).preview(
        "sim_input",
        _csv("Ens,date,junk", "NPT,2026-10-06,x"),
        format="csv",
        column_map={"Ens": "ensemble", "date": "date", "junk": None},
    )

    assert preview.ignored_columns == ["junk"]
    assert preview.ok == 1


def test_batch_preview_column_map_to_unknown_field_raises(app_ctx: AppContext) -> None:
    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview(
            "sim_input", _csv("Ens", "NPT"), format="csv", column_map={"Ens": "nope"}
        )

    assert caught.value.code == "param_invalid"


# --- upload checks --------------------------------------------------------------------


@pytest.mark.parametrize("entity", ["literature", "project"])
def test_batch_preview_human_only_entity_raises_not_importable(
    app_ctx: AppContext, entity: str
) -> None:
    with pytest.raises(EntityNotImportableError) as caught:
        _service(app_ctx).preview(entity, _csv("citekey", "x"), format="csv")

    assert caught.value.code == "entity_not_importable"


def test_batch_preview_unknown_entity_raises_not_importable(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(EntityNotImportableError):
        _service(app_ctx).preview("run", _csv("kind", "x"), format="csv")


def test_batch_preview_too_many_rows_raises_size_limit(app_ctx: AppContext) -> None:
    upload = _csv("ensemble", *(["x"] * 2001))

    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview("sim_input", upload, format="csv")

    assert caught.value.code == "size_limit"


def test_batch_preview_unreadable_upload_raises_validation_error(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview("sim_input", b"\xff\xfe\x00", format="csv")

    assert caught.value.code == "validation_error"


PREVIEW_PEAK_LIMIT_BYTES = 4 * 1024 * 1024
"""A refused wide upload must not build its table: a few MiB at most."""
SHORT_ROWS = 2000
DEEP_JSON_LEVELS = 100_000


def _peak_bytes(action: Callable[[], object]) -> int:
    tracemalloc.start()
    try:
        action()
    except BatchImportError:
        pass
    finally:
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    return peak


def test_batch_preview_csv_with_too_many_columns_raises_size_limit(
    app_ctx: AppContext,
) -> None:
    service = _service(app_ctx)
    upload = ("," * MAX_COLUMNS + "\n" + "x\n" * SHORT_ROWS).encode()

    with pytest.raises(UploadTooLargeError) as caught:
        service.preview("sim_input", upload, format="csv")
    peak = _peak_bytes(lambda: service.preview("sim_input", upload, format="csv"))

    assert caught.value.code == "size_limit"
    assert caught.value.details == {
        "limit_columns": MAX_COLUMNS,
        "columns": MAX_COLUMNS + 1,
    }
    assert peak < PREVIEW_PEAK_LIMIT_BYTES


def test_batch_preview_json_with_too_many_keys_raises_size_limit(
    app_ctx: AppContext,
) -> None:
    item = {f"k{index}": index for index in range(MAX_COLUMNS + 1)}
    upload = json.dumps([item]).encode()

    with pytest.raises(UploadTooLargeError) as caught:
        _service(app_ctx).preview("sim_input", upload, format="json")

    assert caught.value.code == "size_limit"
    assert caught.value.details == {
        "limit_columns": MAX_COLUMNS,
        "columns": MAX_COLUMNS + 1,
    }


def test_batch_preview_json_with_too_many_items_raises_size_limit(
    app_ctx: AppContext,
) -> None:
    upload = json.dumps([{"ensemble": "x"}] * (MAX_ROWS + 1)).encode()

    with pytest.raises(UploadTooLargeError) as caught:
        _service(app_ctx).preview("sim_input", upload, format="json")

    assert caught.value.details == {"limit_rows": MAX_ROWS, "rows": MAX_ROWS + 1}


def test_batch_preview_csv_too_many_rows_is_refused_while_reading(
    app_ctx: AppContext,
) -> None:
    service = _service(app_ctx)
    upload = _csv("ensemble", *(["x"] * (MAX_ROWS + 1)))

    with pytest.raises(UploadTooLargeError) as caught:
        service.preview("sim_input", upload, format="csv")

    assert caught.value.details == {"limit_rows": MAX_ROWS, "rows": MAX_ROWS + 1}


def test_batch_preview_csv_short_row_reads_missing_cells_as_blank(
    app_ctx: AppContext,
) -> None:
    preview = _service(app_ctx).preview(
        "sim_input", _csv("ensemble,date", "NPT"), format="csv"
    )

    assert preview.ok == 1
    assert preview.rows[0].name == "INP-261006-01"


def test_batch_preview_deeply_nested_json_upload_raises_validation_error(
    app_ctx: AppContext,
) -> None:
    upload = ("[" * DEEP_JSON_LEVELS + "]" * DEEP_JSON_LEVELS).encode()

    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview("sim_input", upload, format="json")

    assert caught.value.code == "validation_error"


# --- names and conflicts --------------------------------------------------------------


def test_batch_preview_names_in_vault_and_upload_are_conflicts(
    app_ctx: AppContext,
) -> None:
    upload = _csv(
        "name,language",
        "CODE-lammps,C++",
        "CODE-lammps,C",
        "CODE-gromacs,C++",
        "bad name,C++",
    )

    preview = _service(app_ctx).preview("codebase", upload, format="csv")

    assert preview.ok == 1
    assert preview.conflicts == 2
    assert preview.errors == 1
    assert _codes(preview, 2) == [("duplicate_in_upload", "name")]
    assert _codes(preview, 3) == [("name_conflict", "name")]
    assert _codes(preview, 4) == [("name_pattern_mismatch", "name")]
    assert [row.status for row in preview.rows] == [
        "ok",
        "conflict",
        "conflict",
        "error",
    ]


def test_batch_commit_with_bad_rows_requires_skip_invalid(app_ctx: AppContext) -> None:
    vault = _vault(app_ctx)
    service = _service(app_ctx)
    preview = service.preview(
        "sim_input",
        _csv("date,ensemble", "2026-10-06,ok", "not-a-date,bad"),
        format="csv",
    )
    before = _vault_snapshot(vault)

    with pytest.raises(BatchHasErrorsError) as caught:
        service.commit(preview.job_id)
    assert caught.value.code == "batch_has_errors"
    assert _vault_snapshot(vault) == before

    result = service.commit(preview.job_id, skip_invalid=True)

    assert result.created == [f"{INPUTS}/INP-261006-01.md"]
    assert result.skipped == [{"row": 2, "code": "bad_date"}]


def test_batch_commit_row_taken_after_preview_is_skipped_and_others_created(
    app_ctx: AppContext,
) -> None:
    service = _service(app_ctx)
    preview = service.preview(
        "codebase", _csv("name", "CODE-zz1", "CODE-zz2"), format="csv"
    )
    taken = _vault(app_ctx) / "50_Concepts/CODE-zz1.md"
    assert app_ctx.writer is not None

    with app_ctx.writer.batch(WriteOrigin.HUMAN_EDIT, "api:notes.create", "x") as b:
        b.create("50_Concepts/CODE-zz1.md", "---\ntype: concept\n---\n")

    result = service.commit(preview.job_id)

    assert result.created == ["15_Codebases/CODE-zz2.md"]
    assert result.skipped == [{"row": 1, "code": "name_conflict"}]
    assert taken.read_text(encoding="utf-8") == "---\ntype: concept\n---\n"


def test_batch_commit_after_thirty_minutes_raises_import_expired(
    app_ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    store = _store(app_ctx)
    service = _service(app_ctx, store)
    preview = service.preview("sim_input", _csv("ensemble", "a"), format="csv")
    frozen_clock.advance(timedelta(minutes=31))

    with pytest.raises(ImportExpiredError) as caught:
        service.commit(preview.job_id)

    assert caught.value.code == "import_expired"
    assert not (store.root / preview.job_id).exists()


def test_batch_commit_unknown_job_raises_import_expired(app_ctx: AppContext) -> None:
    with pytest.raises(ImportExpiredError):
        _service(app_ctx).commit("20261006T090000-abcdef")


INPUT_UPLOAD = _csv("date,ensemble", "2026-10-06,NPT", ",NVT")
INPUT_PATHS = [f"{INPUTS}/INP-261006-01.md", f"{INPUTS}/INP-261006-02.md"]
OVERLAP_DELAY_S = 0.3


def _input_notes(ctx: AppContext) -> list[str]:
    folder = _vault(ctx) / INPUTS
    return sorted(f"{INPUTS}/{path.name}" for path in folder.glob("INP-261006-*.md"))


def test_batch_commit_same_job_twice_creates_rows_once(app_ctx: AppContext) -> None:
    service = _service(app_ctx)
    before = _input_notes(app_ctx)
    preview = service.preview("sim_input", INPUT_UPLOAD, format="csv")

    result = service.commit(preview.job_id)
    with pytest.raises(ImportExpiredError) as caught:
        service.commit(preview.job_id)

    assert result.created == INPUT_PATHS
    assert caught.value.code == "import_expired"
    assert _input_notes(app_ctx) == sorted([*before, *INPUT_PATHS])


def test_batch_commit_same_job_concurrently_creates_rows_once(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(app_ctx)
    before = _input_notes(app_ctx)
    preview = service.preview("sim_input", INPUT_UPLOAD, format="csv")
    create_row = BatchImportService._create_row

    def slow_create_row(self: BatchImportService, *args: object) -> str | None:
        time.sleep(OVERLAP_DELAY_S)
        return create_row(self, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(BatchImportService, "_create_row", slow_create_row)
    outcomes: list[BatchCommitResult | BatchImportError] = []

    def commit() -> None:
        try:
            outcomes.append(service.commit(preview.job_id))
        except BatchImportError as error:
            outcomes.append(error)

    threads = [threading.Thread(target=commit) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    results = [item for item in outcomes if isinstance(item, BatchCommitResult)]
    refusals = [item for item in outcomes if isinstance(item, BatchImportError)]
    assert [item.created for item in results] == [INPUT_PATHS]
    assert [item.code for item in refusals] == ["import_expired"]
    assert _input_notes(app_ctx) == sorted([*before, *INPUT_PATHS])


def _fail_second_sequence(monkeypatch: pytest.MonkeyPatch) -> None:
    """``next_sequence`` raises on its 2nd call, as a profile switch would."""
    next_sequence = VaultWriter.next_sequence
    calls: list[int] = []

    def flaky(self: VaultWriter, *args: object, **kwargs: object) -> int:
        calls.append(1)
        if len(calls) == 2:
            raise IndexNotReadyError("the index is being rebuilt")
        return next_sequence(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(VaultWriter, "next_sequence", flaky)


def test_batch_commit_failure_mid_batch_reports_created_rows_and_forgets_preview(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(app_ctx)
    service = _service(app_ctx, store)
    before = _input_notes(app_ctx)
    preview = service.preview("sim_input", INPUT_UPLOAD, format="csv")
    _fail_second_sequence(monkeypatch)

    with pytest.raises(BatchPartiallyCommittedError) as caught:
        service.commit(preview.job_id)
    with pytest.raises(ImportExpiredError):
        service.commit(preview.job_id)

    error = caught.value
    assert error.code == "batch_partially_committed"
    assert error.details is not None
    assert error.details["created"] == [INPUT_PATHS[0]]
    assert error.details["cause"] == "index_not_ready"
    assert _input_notes(app_ctx) == sorted([*before, INPUT_PATHS[0]])
    assert not (store.root / preview.job_id).exists()
    assert app_ctx.writer is not None
    rollback = app_ctx.writer.rollback(str(error.details["batch_id"]))
    assert rollback.reverted == [INPUT_PATHS[0]]
    assert _input_notes(app_ctx) == before


def test_batch_commit_failure_before_any_row_raises_the_cause(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(app_ctx)
    before = _input_notes(app_ctx)
    preview = service.preview("sim_input", _csv("ensemble", "a"), format="csv")

    def unready(self: VaultWriter, *args: object, **kwargs: object) -> int:
        raise IndexNotReadyError("the index is being rebuilt")

    monkeypatch.setattr(VaultWriter, "next_sequence", unready)

    with pytest.raises(IndexNotReadyError):
        service.commit(preview.job_id)

    assert _input_notes(app_ctx) == before


def test_batch_preview_expires_at_is_thirty_minutes_later(app_ctx: AppContext) -> None:
    preview = _service(app_ctx).preview(
        "sim_input", _csv("ensemble", "a"), format="csv"
    )

    assert preview.expires_at == "2026-10-06T09:30:00+09:00"


# --- literature: BibTeX and CSL-JSON --------------------------------------------------

BIBTEX = """
@article{Kim2026Hinge,
  author = {Kim, Minsu and Lee, Ji-Ho},
  title = {{Hinge} motions of apolipoprotein E},
  journal = {Journal of Invented Biophysics},
  year = {2026},
  doi = {10.5555/jip.2026.001},
}
@article{1843,
  author = {Lovelace, Ada},
  title = {On the Analytical Engine},
  year = {1843},
}
"""


def test_batch_bibtex_creates_stamped_literature_imports(app_ctx: AppContext) -> None:
    service = _service(app_ctx)

    preview = service.preview(None, BIBTEX.encode(), format="bibtex")
    result = service.commit(preview.job_id)

    assert preview.entity == "literature_import"
    assert result.created == [
        "40_Literature/@kim2026hinge.import.md",
        "40_Literature/@lovelace1843analytical.import.md",
    ]
    note = parse_note(_read(app_ctx, result.created[0]))
    values = dict(note.values())
    assert values["citekey"] == "kim2026hinge"
    assert values["title"] == "Hinge motions of apolipoprotein E"
    assert values["authors"] == ["Minsu Kim", "Ji-Ho Lee"]
    assert values["year"] == 2026
    assert values["venue"] == "Journal of Invented Biophysics"
    assert values["status"] == "imported"
    assert values["generated_by"] == IMPORT_DETAIL
    assert len(str(values["body_sha256"])) == 64
    second = dict(parse_note(_read(app_ctx, result.created[1])).values())
    assert second["doi"] in ("", None)
    assert second["url"] in ("", None)


def test_batch_bibtex_same_key_and_doi_is_name_conflict(app_ctx: AppContext) -> None:
    upload = (
        f"@article{{{SEED_LITERATURE_KEY}, title = {{Again}},"
        f" doi = {{{SEED_LITERATURE_DOI}}}}}"
    ).encode()

    preview = _service(app_ctx).preview(None, upload, format="bibtex")

    assert preview.conflicts == 1
    assert _codes(preview, 1) == [("name_conflict", "name")]


def test_batch_bibtex_same_key_other_doi_gets_letter_suffix(
    app_ctx: AppContext,
) -> None:
    upload = "".join(
        f"@article{{{SEED_LITERATURE_KEY}, title = {{{title}}},"
        f" doi = {{10.5555/{title.lower()}}}}}\n"
        for title in ("Other", "Third")
    ).encode()

    preview = _service(app_ctx).preview(None, upload, format="bibtex")

    assert [row.name for row in preview.rows] == [
        f"@{SEED_LITERATURE_KEY}a.import",
        f"@{SEED_LITERATURE_KEY}b.import",
    ]
    assert preview.rows[0].warnings == (f"citekey_suffixed: {SEED_LITERATURE_KEY}a",)


def test_batch_bibtex_entity_argument_other_than_import_entity_raises(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview("sim_input", BIBTEX.encode(), format="bibtex")

    assert caught.value.code == "param_invalid"


def test_batch_csl_json_creates_literature_import(app_ctx: AppContext) -> None:
    items: list[JsonValue] = [
        {
            "id": "Smith2020",
            "title": "A study of things",
            "author": [{"family": "Smith", "given": "Jo"}, {"literal": "Lab Team"}],
            "issued": {"date-parts": [[2020, 5]]},
            "container-title": "Journal of Things",
            "DOI": "10.1234/things.1",
            "URL": "https://example.org/things/1",
        }
    ]
    service = _service(app_ctx)

    preview = service.preview(None, json.dumps(items).encode(), format="csl_json")
    result = service.commit(preview.job_id)

    assert result.created == ["40_Literature/@smith2020.import.md"]
    values = dict(parse_note(_read(app_ctx, result.created[0])).values())
    assert values["authors"] == ["Jo Smith", "Lab Team"]
    assert values["year"] == 2020
    assert values["doi"] == "10.1234/things.1"


def test_batch_bibtex_empty_title_is_filled_with_marker(app_ctx: AppContext) -> None:
    preview = _service(app_ctx).preview(
        None, b"@misc{nobody2020x, year = {2020}}", format="bibtex"
    )

    assert preview.rows[0].filled_keys == ("title",)
    assert preview.ok == 1
    assert UNCERTAIN not in (preview.rows[0].name or "")


# --- knap batch render errors ---------------------------------------------------------


class FailingRecordKnap(KnapRunner):
    """``batch`` fails with a data error for every record holding ``bad``."""

    def __init__(self, base: KnapRunner, *, bad: str) -> None:
        super().__init__(["unused"])
        self._base = base
        self._bad = bad
        self.calls = 0

    def render(self, template_path: Path, variables: Mapping[str, JsonValue]):  # type: ignore[no-untyped-def] # noqa: ANN201
        return self._base.render(template_path, variables)

    def batch(
        self,
        template_path: Path,
        records: Sequence[Mapping[str, JsonValue]],
        *,
        staging_dir: Path,
    ) -> BatchResult:
        self.calls += 1
        for number, record in enumerate(records, start=1):
            if self._bad in record.values():
                diagnostic = KnapDiagnostic(
                    "error", "RENDER_ERROR", "boom", 1, 1, record=number
                )
                raise KnapDataError("boom", [diagnostic])
        return self._base.batch(template_path, records, staging_dir=staging_dir)


def test_batch_preview_render_error_marks_row_and_keeps_others(
    app_ctx: AppContext,
) -> None:
    knap = FailingRecordKnap(app_ctx.knap, bad="explode")
    service = _service(app_ctx, knap=knap)

    preview = service.preview(
        "sim_input", _csv("ensemble", "fine", "explode", "also fine"), format="csv"
    )

    assert knap.calls == 2
    assert [row.status for row in preview.rows] == ["ok", "error", "ok"]
    assert _codes(preview, 2) == [("render_error", None)]
    assert [row.name for row in preview.rows if row.status == "ok"] == [
        "INP-261006-01",
        "INP-261006-02",
    ]


def test_batch_preview_more_than_ten_render_errors_raises(app_ctx: AppContext) -> None:
    knap = FailingRecordKnap(app_ctx.knap, bad="explode")
    store = _store(app_ctx)
    service = _service(app_ctx, store=store, knap=knap)

    with pytest.raises(TooManyRenderErrorsError) as caught:
        service.preview(
            "sim_input", _csv("ensemble", *(["explode"] * 11)), format="csv"
        )

    assert caught.value.code == "too_many_render_errors"
    assert not store.root.exists() or not any(store.root.iterdir())
