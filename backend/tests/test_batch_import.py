"""Batch import of notes from CSV, JSON, BibTeX and CSL-JSON (docs 03 2.3).

Runs the real knap CLI on a vault seeded from ``sample_vault/`` (clock frozen at
2026-10-06 09:00 KST, ``evidence-lab`` active). Profiles are switched through
the registry and the index rebuilt, as the profile switch route does.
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
from backend.tests.conftest import FrozenClock

EVIDENCE_LAB = "evidence-lab"
DEVICE_ELN = "device-lineage-eln"
COMPUTATIONAL_SIM = "computational-sim"
IMPORT_DETAIL = "api:templates.batch"


# --- helpers -------------------------------------------------------------------------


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
        EVIDENCE_LAB,
        "sample",
        _csv("date,material", "2026-10-06,graphene", ",hBN"),
        ["10_Samples/S-261006-03.md", "10_Samples/S-261006-04.md"],
    ),
    (
        DEVICE_ELN,
        "flake",
        _csv("material,thickness_nm,Substrate", "hBN,12,SiO2", "Gr,3.5,"),
        ["12_Flakes/hBN-F16.md", "12_Flakes/Gr-F08.md"],
    ),
    (
        COMPUTATIONAL_SIM,
        "system",
        _csv("composition,n_atoms,codebase", "water box,300,CODE-lammps"),
        ["17_Systems/SYS-002.md"],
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
    _activate(app_ctx, DEVICE_ELN)
    service = _service(app_ctx)

    preview = service.preview(
        "flake", _csv("material,thickness_nm", "hBN,12"), format="csv"
    )
    service.commit(preview.job_id)

    text = _read(app_ctx, "12_Flakes/hBN-F16.md")
    assert "thickness_nm: 12\n" in text
    assert 'material: "hBN"' in text


def test_batch_import_json_array_of_objects(app_ctx: AppContext) -> None:
    _activate(app_ctx, DEVICE_ELN)
    upload = json.dumps(
        [{"material": "Gr", "thickness_nm": 2.5, "substrate": "hBN"}]
    ).encode()

    preview = _service(app_ctx).preview("flake", upload, format="json")

    assert preview.ok == 1
    assert preview.rows[0].name == "Gr-F08"


# --- the docs 03 2.3 tests ------------------------------------------------------------


def test_batch_preview_writes_nothing_to_vault(app_ctx: AppContext) -> None:
    vault = _vault(app_ctx)
    before = _vault_snapshot(vault)
    store = _store(app_ctx)

    preview = _service(app_ctx, store).preview(
        "sample", _csv("date,material", "2026-10-06,graphene"), format="csv"
    )

    assert preview.ok == 1
    assert _vault_snapshot(vault) == before
    assert (store.root / preview.job_id).is_dir()


def test_batch_preview_reports_every_bad_row(app_ctx: AppContext) -> None:
    upload = _csv(
        "technique,sample,date,raw_path",
        "Raman,S-261006-01,2026-10-06,raman/Raman-261006-01.csv",
        "FTIR,S-261006-01,2026-10-06,",
        "Raman,S-261006-01,2026/10/06,",
        "PL,S-999999-99,2026-10-06,",
        "PL,S-261006-02,2026-10-06,/abs/data.csv",
        ",S-261006-02,2026-10-06,",
        "PL,S-261006-02,2026-10-06,pl/missing.csv",
    )

    preview = _service(app_ctx).preview("measurement", upload, format="csv")

    assert preview.total == 7
    assert preview.ok == 2
    assert preview.errors == 5
    assert _codes(preview, 1) == []
    assert _codes(preview, 2) == [("enum_violation", "technique")]
    assert _codes(preview, 3) == [("bad_date", "date")]
    assert _codes(preview, 4) == [("unknown_link_target", "sample")]
    assert _codes(preview, 5) == [("bad_path", "raw_path")]
    assert _codes(preview, 6) == [("name_token_missing", "technique")]
    rows = _rows(preview)
    assert rows[7]["status"] == "ok"
    assert rows[7]["warnings"] == ["raw_not_found: raw_path"]
    assert rows[1]["name"] == "Raman-261006-02"
    assert rows[7]["path"] == "20_Measurements/PL/PL-261006-01.md"


def test_batch_preview_number_and_bool_errors_are_row_errors(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)
    service = _service(app_ctx)

    flakes = service.preview(
        "flake", _csv("material,thickness_nm", "hBN,thick", "Gr,inf"), format="csv"
    )
    stacks = service.preview(
        "stack",
        _csv("name,flakes,success", "STK-Q,hBN-F12; Gr-F07,maybe"),
        format="csv",
    )

    assert _codes(flakes, 1) == [("bad_number", "thickness_nm")]
    assert _codes(flakes, 2) == [("bad_number", "thickness_nm")]
    assert _codes(stacks, 1) == [("bad_bool", "success")]


def test_batch_commit_is_one_batch_and_rolls_back_as_one(app_ctx: AppContext) -> None:
    vault = _vault(app_ctx)
    service = _service(app_ctx)
    preview = service.preview(
        "sample",
        _csv("date,material", "2026-10-06,a", "2026-10-06,b", "2026-10-07,c"),
        format="csv",
    )

    result = service.commit(preview.job_id)

    assert result.created == [
        "10_Samples/S-261006-03.md",
        "10_Samples/S-261006-04.md",
        "10_Samples/S-261007-01.md",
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
        "sample",
        _csv("date,material", "2026-10-06,a", "2026-10-06,b"),
        format="csv",
    )
    assert [row.name for row in preview.rows] == ["S-261006-03", "S-261006-04"]
    assert app_ctx.indexer is not None and app_ctx.writer is not None
    human = NoteCreator(
        registry=app_ctx.registry,
        knap=app_ctx.knap,
        indexer=app_ctx.indexer,
        writer=app_ctx.writer,
    ).render(RenderRequest(FormRef("entity", "sample"), {}))
    assert human.name == "S-261006-03"

    result = service.commit(preview.job_id)

    assert result.created == ["10_Samples/S-261006-04.md", "10_Samples/S-261006-05.md"]
    assert "# S-261006-05\n" in _read(app_ctx, "10_Samples/S-261006-05.md")
    assert 'material: "b"' in _read(app_ctx, "10_Samples/S-261006-05.md")


def test_batch_plugin_owned_column_ignored(app_ctx: AppContext) -> None:
    upload = _csv(
        "technique,sample,peak_position,meas_id,unknown",
        "Raman,S-261006-01,2700.5,X-1,zzz",
    )
    service = _service(app_ctx)

    preview = service.preview("measurement", upload, format="csv")
    result = service.commit(preview.job_id)

    assert preview.ignored_columns == ["peak_position", "meas_id", "unknown"]
    text = _read(app_ctx, result.created[0])
    values = dict(parse_note(text).values())
    assert values["peak_position"] in (None, "")
    assert values["meas_id"] == "Raman-261006-02"


# --- header mapping -------------------------------------------------------------------


def test_batch_preview_label_headers_map_to_fields(app_ctx: AppContext) -> None:
    preview = _service(app_ctx).preview(
        "sample", _csv("제작일,Material", "2026-10-06,graphene"), format="csv"
    )

    assert preview.ignored_columns == []
    assert preview.rows[0].name == "S-261006-03"


def test_batch_preview_two_columns_for_one_field_raise_duplicate_column(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(DuplicateColumnError) as caught:
        _service(app_ctx).preview(
            "sample", _csv("material,Material", "a,b"), format="csv"
        )

    assert caught.value.code == "duplicate_column"
    assert caught.value.details == {
        "field": "material",
        "columns": ["material", "Material"],
    }


def test_batch_preview_column_map_replaces_header_matching(
    app_ctx: AppContext,
) -> None:
    preview = _service(app_ctx).preview(
        "sample",
        _csv("Mat,date,junk", "graphene,2026-10-06,x"),
        format="csv",
        column_map={"Mat": "material", "date": "date", "junk": None},
    )

    assert preview.ignored_columns == ["junk"]
    assert preview.ok == 1


def test_batch_preview_column_map_to_unknown_field_raises(app_ctx: AppContext) -> None:
    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview(
            "sample", _csv("Mat", "graphene"), format="csv", column_map={"Mat": "nope"}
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
    upload = _csv("material", *(["x"] * 2001))

    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview("sample", upload, format="csv")

    assert caught.value.code == "size_limit"


def test_batch_preview_unreadable_upload_raises_validation_error(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview("sample", b"\xff\xfe\x00", format="csv")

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
        service.preview("sample", upload, format="csv")
    peak = _peak_bytes(lambda: service.preview("sample", upload, format="csv"))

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
        _service(app_ctx).preview("sample", upload, format="json")

    assert caught.value.code == "size_limit"
    assert caught.value.details == {
        "limit_columns": MAX_COLUMNS,
        "columns": MAX_COLUMNS + 1,
    }


def test_batch_preview_json_with_too_many_items_raises_size_limit(
    app_ctx: AppContext,
) -> None:
    upload = json.dumps([{"material": "x"}] * (MAX_ROWS + 1)).encode()

    with pytest.raises(UploadTooLargeError) as caught:
        _service(app_ctx).preview("sample", upload, format="json")

    assert caught.value.details == {"limit_rows": MAX_ROWS, "rows": MAX_ROWS + 1}


def test_batch_preview_csv_too_many_rows_is_refused_while_reading(
    app_ctx: AppContext,
) -> None:
    service = _service(app_ctx)
    upload = _csv("material", *(["x"] * (MAX_ROWS + 1)))

    with pytest.raises(UploadTooLargeError) as caught:
        service.preview("sample", upload, format="csv")

    assert caught.value.details == {"limit_rows": MAX_ROWS, "rows": MAX_ROWS + 1}


def test_batch_preview_csv_short_row_reads_missing_cells_as_blank(
    app_ctx: AppContext,
) -> None:
    preview = _service(app_ctx).preview(
        "sample", _csv("material,date", "graphene"), format="csv"
    )

    assert preview.ok == 1
    assert preview.rows[0].name == "S-261006-03"


def test_batch_preview_deeply_nested_json_upload_raises_validation_error(
    app_ctx: AppContext,
) -> None:
    upload = ("[" * DEEP_JSON_LEVELS + "]" * DEEP_JSON_LEVELS).encode()

    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview("sample", upload, format="json")

    assert caught.value.code == "validation_error"


# --- names and conflicts --------------------------------------------------------------


def test_batch_preview_names_in_vault_and_upload_are_conflicts(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)
    upload = _csv(
        "name,status",
        "G-ZZ-001,fabricated",
        "G-ZZ-001,bonded",
        "G-JJ-003,fabricated",
        "bad name,fabricated",
    )

    preview = _service(app_ctx).preview("device", upload, format="csv")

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
        "sample",
        _csv("date,material", "2026-10-06,ok", "not-a-date,bad"),
        format="csv",
    )
    before = _vault_snapshot(vault)

    with pytest.raises(BatchHasErrorsError) as caught:
        service.commit(preview.job_id)
    assert caught.value.code == "batch_has_errors"
    assert _vault_snapshot(vault) == before

    result = service.commit(preview.job_id, skip_invalid=True)

    assert result.created == ["10_Samples/S-261006-03.md"]
    assert result.skipped == [{"row": 2, "code": "bad_date"}]


def test_batch_commit_row_taken_after_preview_is_skipped_and_others_created(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)
    service = _service(app_ctx)
    preview = service.preview(
        "device", _csv("name", "G-ZZ-001", "G-ZZ-002"), format="csv"
    )
    taken = _vault(app_ctx) / "50_Concepts/G-ZZ-001.md"
    assert app_ctx.writer is not None

    with app_ctx.writer.batch(WriteOrigin.HUMAN_EDIT, "api:notes.create", "x") as b:
        b.create("50_Concepts/G-ZZ-001.md", "---\ntype: concept\n---\n")

    result = service.commit(preview.job_id)

    assert result.created == ["14_Devices/G-ZZ-002.md"]
    assert result.skipped == [{"row": 1, "code": "name_conflict"}]
    assert taken.read_text(encoding="utf-8") == "---\ntype: concept\n---\n"


def test_batch_commit_after_thirty_minutes_raises_import_expired(
    app_ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    store = _store(app_ctx)
    service = _service(app_ctx, store)
    preview = service.preview("sample", _csv("material", "a"), format="csv")
    frozen_clock.advance(timedelta(minutes=31))

    with pytest.raises(ImportExpiredError) as caught:
        service.commit(preview.job_id)

    assert caught.value.code == "import_expired"
    assert not (store.root / preview.job_id).exists()


def test_batch_commit_unknown_job_raises_import_expired(app_ctx: AppContext) -> None:
    with pytest.raises(ImportExpiredError):
        _service(app_ctx).commit("20261006T090000-abcdef")


SAMPLE_UPLOAD = _csv("date,material", "2026-10-06,graphene", ",hBN")
SAMPLE_PATHS = ["10_Samples/S-261006-03.md", "10_Samples/S-261006-04.md"]
OVERLAP_DELAY_S = 0.3


def _sample_notes(ctx: AppContext) -> list[str]:
    folder = _vault(ctx) / "10_Samples"
    return sorted(f"10_Samples/{path.name}" for path in folder.glob("S-261006-*.md"))


def test_batch_commit_same_job_twice_creates_rows_once(app_ctx: AppContext) -> None:
    service = _service(app_ctx)
    before = _sample_notes(app_ctx)
    preview = service.preview("sample", SAMPLE_UPLOAD, format="csv")

    result = service.commit(preview.job_id)
    with pytest.raises(ImportExpiredError) as caught:
        service.commit(preview.job_id)

    assert result.created == SAMPLE_PATHS
    assert caught.value.code == "import_expired"
    assert _sample_notes(app_ctx) == sorted([*before, *SAMPLE_PATHS])


def test_batch_commit_same_job_concurrently_creates_rows_once(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(app_ctx)
    before = _sample_notes(app_ctx)
    preview = service.preview("sample", SAMPLE_UPLOAD, format="csv")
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
    assert [item.created for item in results] == [SAMPLE_PATHS]
    assert [item.code for item in refusals] == ["import_expired"]
    assert _sample_notes(app_ctx) == sorted([*before, *SAMPLE_PATHS])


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
    before = _sample_notes(app_ctx)
    preview = service.preview("sample", SAMPLE_UPLOAD, format="csv")
    _fail_second_sequence(monkeypatch)

    with pytest.raises(BatchPartiallyCommittedError) as caught:
        service.commit(preview.job_id)
    with pytest.raises(ImportExpiredError):
        service.commit(preview.job_id)

    error = caught.value
    assert error.code == "batch_partially_committed"
    assert error.details is not None
    assert error.details["created"] == [SAMPLE_PATHS[0]]
    assert error.details["cause"] == "index_not_ready"
    assert _sample_notes(app_ctx) == sorted([*before, SAMPLE_PATHS[0]])
    assert not (store.root / preview.job_id).exists()
    assert app_ctx.writer is not None
    rollback = app_ctx.writer.rollback(str(error.details["batch_id"]))
    assert rollback.reverted == [SAMPLE_PATHS[0]]
    assert _sample_notes(app_ctx) == before


def test_batch_commit_failure_before_any_row_raises_the_cause(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(app_ctx)
    before = _sample_notes(app_ctx)
    preview = service.preview("sample", _csv("material", "a"), format="csv")

    def unready(self: VaultWriter, *args: object, **kwargs: object) -> int:
        raise IndexNotReadyError("the index is being rebuilt")

    monkeypatch.setattr(VaultWriter, "next_sequence", unready)

    with pytest.raises(IndexNotReadyError):
        service.commit(preview.job_id)

    assert _sample_notes(app_ctx) == before


def test_batch_preview_expires_at_is_thirty_minutes_later(app_ctx: AppContext) -> None:
    preview = _service(app_ctx).preview("sample", _csv("material", "a"), format="csv")

    assert preview.expires_at == "2026-10-06T09:30:00+09:00"


# --- literature: BibTeX and CSL-JSON --------------------------------------------------

BIBTEX = """
@article{Kim2026Twist,
  author = {Kim, Minsu and Lee, Ji-Ho},
  title = {{Twisted} bilayer graphene},
  journal = {Journal of Invented Physics},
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
        "40_Literature/@kim2026twist.import.md",
        "40_Literature/@lovelace1843analytical.import.md",
    ]
    note = parse_note(_read(app_ctx, result.created[0]))
    values = dict(note.values())
    assert values["citekey"] == "kim2026twist"
    assert values["title"] == "Twisted bilayer graphene"
    assert values["authors"] == ["Minsu Kim", "Ji-Ho Lee"]
    assert values["year"] == 2026
    assert values["venue"] == "Journal of Invented Physics"
    assert values["status"] == "imported"
    assert values["generated_by"] == IMPORT_DETAIL
    assert len(str(values["body_sha256"])) == 64
    second = dict(parse_note(_read(app_ctx, result.created[1])).values())
    assert second["doi"] in ("", None)
    assert second["url"] in ("", None)


def test_batch_bibtex_same_key_and_doi_is_name_conflict(app_ctx: AppContext) -> None:
    upload = (
        b"@article{park2024disorder, title = {Again}, doi = {10.5555/ji2dm.2024.0317}}"
    )

    preview = _service(app_ctx).preview(None, upload, format="bibtex")

    assert preview.conflicts == 1
    assert _codes(preview, 1) == [("name_conflict", "name")]


def test_batch_bibtex_same_key_other_doi_gets_letter_suffix(
    app_ctx: AppContext,
) -> None:
    upload = (
        b"@article{park2024disorder, title = {Other}, doi = {10.5555/other}}\n"
        b"@article{park2024disorder, title = {Third}, doi = {10.5555/third}}\n"
    )

    preview = _service(app_ctx).preview(None, upload, format="bibtex")

    assert [row.name for row in preview.rows] == [
        "@park2024disordera.import",
        "@park2024disorderb.import",
    ]
    assert preview.rows[0].warnings == ("citekey_suffixed: park2024disordera",)


def test_batch_bibtex_entity_argument_other_than_import_entity_raises(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(BatchImportError) as caught:
        _service(app_ctx).preview("sample", BIBTEX.encode(), format="bibtex")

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
        "sample", _csv("material", "fine", "explode", "also fine"), format="csv"
    )

    assert knap.calls == 2
    assert [row.status for row in preview.rows] == ["ok", "error", "ok"]
    assert _codes(preview, 2) == [("render_error", None)]
    assert [row.name for row in preview.rows if row.status == "ok"] == [
        "S-261006-03",
        "S-261006-04",
    ]


def test_batch_preview_more_than_ten_render_errors_raises(app_ctx: AppContext) -> None:
    knap = FailingRecordKnap(app_ctx.knap, bad="explode")
    store = _store(app_ctx)
    service = _service(app_ctx, store=store, knap=knap)

    with pytest.raises(TooManyRenderErrorsError) as caught:
        service.preview("sample", _csv("material", *(["explode"] * 11)), format="csv")

    assert caught.value.code == "too_many_render_errors"
    assert not store.root.exists() or not any(store.root.iterdir())
