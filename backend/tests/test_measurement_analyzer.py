"""The measurement analyzer (docs 03 3, 03 8.2, 01 7 and 11).

The app context runs on a vault seeded from ``sample_vault/`` with
``computational-sim`` active and ``sample_raw_data/`` as the raw root. Next to the
seed's raw run ``SIM-261112-02`` the ``app_ctx`` fixture of this module adds a
second raw run, ``SIM-261112-03`` on ``apoe-fh/practice.csv``, so a scan has two
pending notes. Most tests swap the child process for a ``launcher`` that writes a
chosen ``result.json``; the tests marked "child" start the real plugin runner.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sys
import textwrap
from collections.abc import Callable, Iterator, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Final

import pytest

from backend.app_context import NOTIFICATIONS, AppContext, build_context
from backend.core import notifications
from backend.core.guardrails import GuardrailViolationError, WriteOrigin
from backend.core.note_file import parse_note
from backend.core.notifications import NotificationAction, NotificationService
from backend.core.proc import ToolResult, ToolTimeoutError
from backend.plugin_api import JsonValue
from backend.plugin_runner import EXIT_FAILED, EXIT_OK, OUTPUT_DIRNAME, RESULT_FILE
from backend.settings import REPO_ROOT, build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    FrozenClock,
    app_environ,
    clone_builtin_profile,
)
from backend.workers import measurement_analyzer, supervisor
from backend.workers.jobs import Job, JobFailedError
from backend.workers.measurement_analyzer import (
    MEASUREMENT_ANALYZER,
    MeasurementAnalyzer,
    Verdict,
)
from backend.workers.supervisor import SUPERVISOR

RUN_01: Final = "25_Sim_Runs/SIM-261112-02.md"
"""The seed's raw run (Amber ff14SB)."""
RUN_02: Final = "25_Sim_Runs/SIM-261112-03.md"
"""The raw run the ``app_ctx`` fixture adds."""
RUN_DONE: Final = "25_Sim_Runs/SIM-261112-01.md"
"""The seed's processed run (CHARMM36m)."""
SYSTEM_NOTE: Final = "17_Systems/SYS-001.md"
RAW_ROOT: Final = REPO_ROOT / "sample_raw_data"
PLOT_01: Final = "_attachments/Analysis_Plots/SIM-261112-02.quicklook.png"
PNG_BYTES: Final = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
CLONE_ID: Final = "my-lab"
PLUGIN_ID: Final = "trajectory_summary"
PLUGIN_FILE: Final = f"plugins/{PLUGIN_ID}.py"
RAW_LINE: Final = 'data_path: "apoe-fh/ff14sb_clust5_4.csv"'
INPUT_LINE: Final = 'input: "[[INP-261110-02]]"'
MEMO: Final = "## 메모"
ENERGY_ONLY_CSV: Final = "energy_only.csv"

OBS_FIELDS: Final = ("obs_mean", "obs_std", "obs_drift", "obs_sem", "equil_time")
THERMO_FIELDS: Final = (
    "temperature_mean",
    "pressure_mean",
    "density_mean",
    "energy_drift",
    "rmsd_mean",
    "rg_mean",
    "heat_capacity",
    "compressibility",
)
"""``trajectory_summary`` outputs read from a CSV column of their own."""
DECLARED_KEYS: Final = frozenset({*OBS_FIELDS, *THERMO_FIELDS, "status", "quality"})
GOOD_FIELDS: Final[dict[str, JsonValue]] = {
    "obs_mean": -2251000.5,
    "obs_std": 1650.25,
    "obs_drift": 6.5,
    "obs_sem": 26.0,
    "equil_time": 0.0,
    "temperature_mean": 298.0,
    "pressure_mean": 1.5,
    "density_mean": 997.5,
    "energy_drift": 25939.0,
    "rmsd_mean": 0.498,
    "rg_mean": 2.664,
    "heat_capacity": 6027.0,
    "compressibility": 6.63e-05,
}
"""A value for every declared output, so a fake result keeps quality ``ok``."""


CHILD_TIMEOUT_S: Final = 300.0
"""The first real child run on a new tool home builds matplotlib's font cache; a
loaded machine can need more than the profile's 60 s for it."""

# --- fixtures and helpers ----------------------------------------------------------


def second_raw_run(text: str) -> str:
    """``SIM-261112-03``: the seed's raw run, renamed, on ``apoe-fh/practice.csv``."""
    for old, new in (
        ("# SIM-261112-02", "# SIM-261112-03"),
        (RAW_LINE, 'data_path: "apoe-fh/practice.csv"'),
        ('observable: "potential_kJmol"', 'observable: ""'),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


@pytest.fixture
def app_ctx(app_ctx: AppContext) -> AppContext:
    """The seeded context with a second raw run, created as the editor creates it."""
    assert app_ctx.writer is not None and app_ctx.indexer is not None
    text = second_raw_run(read_note(app_ctx, RUN_01))
    with app_ctx.writer.batch(WriteOrigin.HUMAN_EDIT, "api:notes.create", "new") as b:
        b.create(RUN_02, text)
    app_ctx.indexer.refresh_paths([RUN_02])
    return app_ctx


@pytest.fixture
def notifier(app_ctx: AppContext) -> NotificationService:
    notifications.install(app_ctx)
    service = app_ctx.services.get(NOTIFICATIONS)
    assert isinstance(service, NotificationService)
    return service


class FakeLauncher:
    """Stands in for the child: writes ``result`` and ``plots`` into the job folder."""

    def __init__(
        self,
        result: Mapping[str, object] | None = None,
        *,
        returncode: int = EXIT_OK,
        plots: Mapping[str, bytes] | None = None,
        during: Callable[[], None] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.returncode = returncode
        self.plots = plots or {}
        self.during = during
        self.error = error
        self.calls = 0

    def __call__(self, job_dir: Path) -> ToolResult:
        self.calls += 1
        if self.during is not None:
            self.during()
        if self.error is not None:
            raise self.error
        for file, data in self.plots.items():
            (job_dir / OUTPUT_DIRNAME / file).write_bytes(data)
        if self.result is not None:
            text = json.dumps(self.result)
            (job_dir / RESULT_FILE).write_text(text, encoding="utf-8")
        return ToolResult(self.returncode, b"", b"", 0.25)


def good_result(**fields: JsonValue) -> dict[str, object]:
    return {
        "fields": {**GOOD_FIELDS, **fields},
        "plots": {"quicklook": "quicklook.png"},
        "quality": "ok",
        "quality_reasons": [],
    }


def good_launcher(**fields: JsonValue) -> FakeLauncher:
    return FakeLauncher(good_result(**fields), plots={"quicklook.png": PNG_BYTES})


def vault_file(ctx: AppContext, path: str) -> Path:
    assert ctx.writer is not None
    return ctx.writer.root / path


def read_note(ctx: AppContext, path: str) -> str:
    return vault_file(ctx, path).read_text(encoding="utf-8")


def edit_note(ctx: AppContext, path: str, old: str, new: str) -> None:
    text = read_note(ctx, path)
    assert old in text
    vault_file(ctx, path).write_text(text.replace(old, new, 1), encoding="utf-8")


def values(ctx: AppContext, path: str) -> dict[str, object]:
    return dict(parse_note(read_note(ctx, path)).values())


def raw_hashes() -> dict[str, str]:
    return {
        str(path.relative_to(RAW_ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(RAW_ROOT.rglob("*"))
        if path.is_file()
    }


def open_notifications(service: NotificationService) -> list[tuple[str, str | None]]:
    return [(item.type, item.path) for item in service.list()]


def params_of(service: NotificationService, type_: str) -> Mapping[str, JsonValue]:
    found = [item for item in service.list() if item.type == type_]
    assert found, f"no open {type_}"
    return found[0].params


def scan(analyzer: MeasurementAnalyzer) -> list[Job]:
    jobs: list[Job] = []
    analyzer.scan(jobs.append)
    return jobs


def switch_profile(ctx: AppContext, profile_id: str) -> None:
    ctx.registry.set_active(profile_id)
    ctx.apply_profile_change()
    assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def changed_lines(before: str, after: str) -> list[tuple[str, str]]:
    old, new = before.splitlines(), after.splitlines()
    assert len(old) == len(new)
    return [(a, b) for a, b in zip(old, new, strict=True) if a != b]


@pytest.fixture
def slow_child(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give real child runs ``CHILD_TIMEOUT_S`` instead of the profile's limit."""
    original = measurement_analyzer.launch_plugin
    monkeypatch.setattr(
        measurement_analyzer,
        "launch_plugin",
        lambda job_dir, *, timeout_s: original(job_dir, timeout_s=CHILD_TIMEOUT_S),
    )


@pytest.fixture
def unchanged_raw_data() -> Iterator[None]:
    before = raw_hashes()
    yield
    assert raw_hashes() == before


# --- the scan and a full run with the real child -------------------------------------


def test_scan_raw_note_writes_declared_keys_only(
    app_ctx: AppContext,
    notifier: NotificationService,
    unchanged_raw_data: None,
    slow_child: None,
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx)
    before = read_note(app_ctx, RUN_01)

    jobs = scan(analyzer)
    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="scan-01")

    assert [(j.kind, j.key, j.origin) for j in jobs] == [
        ("analyze", RUN_01, WriteOrigin.AGENT),
        ("analyze", RUN_02, WriteOrigin.AGENT),
    ]
    assert row.outcome == "written", row.log_tail
    assert row.batch_id is not None
    after = read_note(app_ctx, RUN_01)
    keys = {
        line.split(":", 1)[0] for pair in changed_lines(before, after) for line in pair
    }
    assert keys <= DECLARED_KEYS
    assert before.split("---", 2)[2] == after.split("---", 2)[2]  # body untouched
    note = values(app_ctx, RUN_01)
    assert note["status"] == "processed"
    assert note["quality"] in ("ok", "check")
    assert isinstance(note["obs_mean"], float)
    assert vault_file(app_ctx, PLOT_01).read_bytes().startswith(PNG_BYTES[:8])
    latest = analyzer.latest_run(RUN_01)
    assert latest is not None and latest.id == row.id
    assert latest.plots == ({"name": "quicklook", "path": PLOT_01},)
    assert latest.origin == "agent" and latest.plugin_id == PLUGIN_ID
    assert app_ctx.audit is not None
    allowed = [r for r in app_ctx.audit.tail(20) if r.batch_id == row.batch_id]
    assert {r.origin_detail for r in allowed} == {f"plugin:{PLUGIN_ID}"}
    assert {r.action for r in allowed} == {"analyze SIM-261112-02"}
    assert not (app_ctx.settings.state_path / "tmp" / "analysis" / "scan-01").exists()


def test_seed_raw_run_is_analysed_with_plot_and_values_of_the_analysis_note(
    app_ctx: AppContext, unchanged_raw_data: None, slow_child: None
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED, job_id="b1")

    assert row.outcome == "written", row.log_tail
    assert (row.quality, row.quality_reasons) == ("ok", ())
    note = values(app_ctx, RUN_01)
    assert note["status"] == "processed"
    assert all(isinstance(note[key], float) for key in (*OBS_FIELDS, *THERMO_FIELDS))
    # the ff14SB column of the table in 35_Sim_Analysis/SAN-261115-01.md
    assert note["equil_time"] == 0.0
    assert note["temperature_mean"] == pytest.approx(297.99, abs=5e-3)
    assert note["density_mean"] == pytest.approx(997.5, abs=0.05)
    assert note["rmsd_mean"] == pytest.approx(0.498, abs=5e-4)
    assert note["rg_mean"] == pytest.approx(2.664, abs=5e-4)
    plot = row.plots[0]["path"]
    assert plot == PLOT_01
    assert vault_file(app_ctx, plot).read_bytes().startswith(PNG_BYTES[:8])


@pytest.fixture
def energy_only_ctx(
    vault_dir: Path, state_dir: Path, user_profiles_dir: Path, tmp_path: Path
) -> Iterator[AppContext]:
    """A seeded context whose raw root also holds a CSV without thermo columns."""
    raw_root = tmp_path / "raw"
    shutil.copytree(RAW_ROOT / "apoe-fh", raw_root / "apoe-fh")
    lines = (RAW_ROOT / "apoe-fh" / "ff14sb_clust5_4.csv").read_text().splitlines()
    header = lines[0].split(",")
    keep = [header.index("time"), header.index("potential_kJmol")]
    (raw_root / "apoe-fh" / ENERGY_ONLY_CSV).write_text(
        "".join(",".join(line.split(",")[i] for i in keep) + "\n" for line in lines),
        encoding="utf-8",
    )
    environ = app_environ(
        vault_dir, state_dir, user_profiles_dir, RAW_DATA_PATH=str(raw_root)
    )
    ctx = build_context(build_settings(environ))
    try:
        ctx.start_index()
        assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield ctx
    finally:
        ctx.close()


def test_sim_run_without_thermo_columns_keeps_quality_ok_and_empties_them(
    energy_only_ctx: AppContext, unchanged_raw_data: None, slow_child: None
) -> None:
    ctx = energy_only_ctx
    edit_note(ctx, RUN_01, RAW_LINE, f'data_path: "apoe-fh/{ENERGY_ONLY_CSV}"')
    analyzer = MeasurementAnalyzer(ctx)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED, job_id="t1")

    assert row.outcome == "written", row.log_tail
    assert (row.quality, row.quality_reasons) == ("ok", ())
    note = values(ctx, RUN_01)
    assert note["quality"] == "ok"
    assert all(isinstance(note[key], float) for key in OBS_FIELDS)
    assert {key: note.get(key) for key in THERMO_FIELDS} == dict.fromkeys(THERMO_FIELDS)
    text = read_note(ctx, RUN_01)
    assert all(f"\n{key}:\n" in text for key in THERMO_FIELDS)
    assert {key: row.fields[key] for key in THERMO_FIELDS} == dict.fromkeys(
        THERMO_FIELDS
    )


def test_plugin_runs_in_child_process_not_app_process(
    app_ctx: AppContext, user_pack: Callable[[str], None], slow_child: None
) -> None:
    user_pack("""
        import os
        import sys

        from backend.plugin_api import AnalysisResult, BaseAnalysisPlugin

        class Plugin(BaseAnalysisPlugin):
            def run(self, ctx):
                return AnalysisResult(
                    fields={"obs_mean": float(os.getpid()),
                            "obs_std": float(os.getppid()),
                            "obs_drift": 1.0},
                    quality="ok",
                )
        """)
    analyzer = MeasurementAnalyzer(app_ctx)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED, job_id="c1")

    assert row.outcome == "written", row.log_tail
    note = values(app_ctx, RUN_01)
    assert note["obs_mean"] != float(os.getpid())
    assert note["obs_std"] == float(os.getpid())  # the app started the child
    assert PLUGIN_ID not in sys.modules


# --- results the analyzer clears or refuses -------------------------------------------


def test_analyze_nan_output_cleared_and_quality_check(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    edit_note(app_ctx, RUN_01, "obs_std:", "obs_std: 12.5")
    edit_note(app_ctx, RUN_01, "obs_drift:", "obs_drift: 0.5")
    launcher = good_launcher(obs_std=math.nan)
    result = good_result(obs_std=math.nan)
    del result["fields"]["obs_drift"]  # type: ignore[attr-defined]
    launcher.result = result
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(
        RUN_01,
        origin=WriteOrigin.HUMAN_TRIGGERED,
        waive=("overwrite",),
        job_id="nan",
    )

    assert row.outcome == "written"
    assert row.quality == "check"
    note = values(app_ctx, RUN_01)
    assert note["obs_mean"] == GOOD_FIELDS["obs_mean"]
    assert note["obs_std"] is None
    assert note["obs_drift"] is None
    assert note["quality"] == "check"
    assert note["status"] == "processed"
    assert any("obs_std" in reason for reason in row.quality_reasons)
    assert any("obs_drift" in reason for reason in row.quality_reasons)
    assert "obs_std:\n" in read_note(app_ctx, RUN_01)


def test_plugin_huge_integer_output_cleared_and_quality_check(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher(obs_std=10**400))

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="huge")
    again = scan(analyzer)

    assert row.outcome == "written"
    assert row.quality == "check"
    assert any("obs_std" in reason for reason in row.quality_reasons)
    note = values(app_ctx, RUN_01)
    assert note["obs_std"] is None
    assert note["obs_mean"] == GOOD_FIELDS["obs_mean"]
    assert note["quality"] == "check"
    assert RUN_01 not in [job.key for job in again]


def test_analyze_not_computed_output_cleared_and_quality_kept(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    edit_note(app_ctx, RUN_01, "obs_drift:", "obs_drift: 0.5")
    result = good_result()
    del result["fields"]["obs_drift"]  # type: ignore[attr-defined]
    result["not_computed"] = ["obs_drift"]
    launcher = FakeLauncher(result, plots={"quicklook.png": PNG_BYTES})
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(
        RUN_01,
        origin=WriteOrigin.HUMAN_TRIGGERED,
        waive=("overwrite",),
        job_id="nc",
    )

    assert row.outcome == "written"
    assert (row.quality, row.quality_reasons) == ("ok", ())
    note = values(app_ctx, RUN_01)
    assert note["obs_drift"] is None
    assert note["obs_mean"] == GOOD_FIELDS["obs_mean"]
    assert note["quality"] == "ok"
    assert "obs_drift:\n" in read_note(app_ctx, RUN_01)


def test_analyze_missing_output_not_declared_not_computed_still_lowers_quality(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    result = good_result()
    del result["fields"]["obs_drift"]  # type: ignore[attr-defined]
    del result["fields"]["obs_std"]  # type: ignore[attr-defined]
    result["not_computed"] = ["obs_drift"]
    launcher = FakeLauncher(result, plots={"quicklook.png": PNG_BYTES})
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="nc2")

    assert row.outcome == "written"
    assert row.quality == "check"
    assert row.quality_reasons == ("obs_std: no finite value",)
    note = values(app_ctx, RUN_01)
    assert (note["obs_std"], note["obs_drift"]) == (None, None)
    assert note["quality"] == "check"


def test_analyze_result_without_not_computed_key_behaves_as_before(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    result = good_result()
    del result["fields"]["obs_drift"]  # type: ignore[attr-defined]
    assert "not_computed" not in result
    launcher = FakeLauncher(result, plots={"quicklook.png": PNG_BYTES})
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="old")

    assert row.outcome == "written"
    assert row.quality == "check"
    assert row.quality_reasons == ("obs_drift: no finite value",)
    assert values(app_ctx, RUN_01)["obs_drift"] is None


def test_parse_result_without_not_computed_key_gives_empty_tuple(
    tmp_path: Path,
) -> None:
    (tmp_path / RESULT_FILE).write_text(json.dumps(good_result()), encoding="utf-8")

    parsed = measurement_analyzer.parse_result(tmp_path)

    assert parsed is not None
    assert tuple(parsed.not_computed) == ()


@pytest.mark.parametrize(
    ("value", "expected"),
    [(["a", "b"], ("a", "b")), ("a", "a"), ({"a": 1}, None), (3, None)],
    ids=["list", "lone-string", "object", "number"],
)
def test_parse_result_not_computed_list_or_string_kept_else_unreadable(
    tmp_path: Path, value: object, expected: object
) -> None:
    payload = {**good_result(), "not_computed": value}
    (tmp_path / RESULT_FILE).write_text(json.dumps(payload), encoding="utf-8")

    parsed = measurement_analyzer.parse_result(tmp_path)

    if expected is None:
        assert parsed is None
    else:
        assert parsed is not None and parsed.not_computed == expected


@pytest.mark.parametrize(
    ("owner", "attribute"),
    [(measurement_analyzer, "build_patch"), (MeasurementAnalyzer, "_write_plots")],
    ids=["before-the-batch", "inside-the-batch"],
)
def test_unexpected_error_after_child_run_is_recorded_and_not_rescanned(
    app_ctx: AppContext,
    notifier: NotificationService,
    monkeypatch: pytest.MonkeyPatch,
    owner: object,
    attribute: str,
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(owner, attribute, broken)
    before = read_note(app_ctx, RUN_01)
    launcher = good_launcher()
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="boom")
    again = scan(analyzer)

    assert (row.outcome, row.error_code) == ("failed", "plugin_error")
    latest = analyzer.latest_run(RUN_01)
    assert latest is not None and latest.id == row.id
    assert params_of(notifier, "analysis_failed")["code"] == "plugin_error"
    assert [job.key for job in again] == [RUN_02]
    assert read_note(app_ctx, RUN_01) == before
    assert launcher.calls == 1


def test_plugin_extra_field_discards_whole_result(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    before = read_note(app_ctx, RUN_01)
    launcher = good_launcher(bogus=1.0)
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="extra")

    assert (row.outcome, row.error_code) == ("rejected", "result_invalid")
    assert "bogus" in (row.log_tail or "")
    assert read_note(app_ctx, RUN_01) == before
    assert not vault_file(app_ctx, PLOT_01).exists()
    assert ("analysis_failed", RUN_01) in open_notifications(notifier)
    assert params_of(notifier, "analysis_failed")["code"] == "result_invalid"


@pytest.mark.parametrize(
    ("result", "plots"),
    [
        (good_result(obs_std="31"), {"quicklook.png": PNG_BYTES}),
        ({**good_result(), "quality": "great"}, {"quicklook.png": PNG_BYTES}),
        (good_result(), {}),
        (good_result(), {"quicklook.png": b"GIF89a not a png"}),
        ({**good_result(), "plots": {"quicklook": "../escape.png"}}, {}),
        (
            {**good_result(), "not_computed": ["bogus"]},
            {"quicklook.png": PNG_BYTES},
        ),
        (
            {**good_result(), "not_computed": ["obs_std"]},
            {"quicklook.png": PNG_BYTES},
        ),
        (
            {**good_result(), "not_computed": "obs_std"},
            {"quicklook.png": PNG_BYTES},
        ),
        (
            {**good_result(), "not_computed": [{"name": "obs_std"}]},
            {"quicklook.png": PNG_BYTES},
        ),
    ],
    ids=[
        "text-field",
        "bad-quality",
        "missing-plot",
        "not-png",
        "plot-outside",
        "not-computed-outside-outputs",
        "not-computed-also-returned",
        "not-computed-lone-string",
        "not-computed-object-entry",
    ],
)
def test_result_outside_the_contract_is_rejected_and_note_unchanged(
    app_ctx: AppContext,
    notifier: NotificationService,
    result: dict[str, object],
    plots: dict[str, bytes],
) -> None:
    before = read_note(app_ctx, RUN_01)
    analyzer = MeasurementAnalyzer(app_ctx, launcher=FakeLauncher(result, plots=plots))

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="bad")

    assert (row.outcome, row.error_code) == ("rejected", "result_invalid")
    assert read_note(app_ctx, RUN_01) == before


@pytest.mark.parametrize(
    ("launcher", "code"),
    [
        (FakeLauncher(None, returncode=EXIT_FAILED), "plugin_error"),
        (FakeLauncher(None, returncode=3), "plugin_input_error"),
        (
            FakeLauncher(None, error=ToolTimeoutError("python", 60.0, b"", b"")),
            "plugin_timeout",
        ),
        (FakeLauncher(None, returncode=EXIT_OK), "result_invalid"),
    ],
    ids=["crash", "input-error", "timeout", "no-result"],
)
def test_failed_plugin_leaves_note_unchanged_and_notifies(
    app_ctx: AppContext,
    notifier: NotificationService,
    launcher: FakeLauncher,
    code: str,
) -> None:
    before = read_note(app_ctx, RUN_01)
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="fail")

    assert (row.outcome, row.error_code) == ("failed", code)
    assert read_note(app_ctx, RUN_01) == before
    assert params_of(notifier, "analysis_failed")["code"] == code
    latest = analyzer.latest_run(RUN_01)
    assert latest is not None and latest.outcome == "failed"


def test_hanging_plugin_is_killed_and_recorded_as_timeout(
    app_ctx: AppContext,
    notifier: NotificationService,
    user_pack: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_pack("""
        import time

        from backend.plugin_api import BaseAnalysisPlugin

        class Plugin(BaseAnalysisPlugin):
            def run(self, ctx):
                print("still working")
                while True:
                    time.sleep(0.05)
        """)
    original = measurement_analyzer.launch_plugin
    monkeypatch.setattr(
        measurement_analyzer,
        "launch_plugin",
        lambda job_dir, *, timeout_s: original(job_dir, timeout_s=1.0),
    )
    before = read_note(app_ctx, RUN_01)
    analyzer = MeasurementAnalyzer(app_ctx)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED, job_id="h")

    assert (row.outcome, row.error_code) == ("failed", "plugin_timeout")
    assert read_note(app_ctx, RUN_01) == before


def test_analyze_note_changed_during_run_discards_result(
    app_ctx: AppContext, unchanged_raw_data: None
) -> None:
    def human_edits_path() -> None:
        edit_note(app_ctx, RUN_01, RAW_LINE, 'data_path: "apoe-fh/practice.csv"')

    launcher = good_launcher()
    launcher.during = human_edits_path
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="stale")

    assert (row.outcome, row.error_code) == ("stale", "stale_input")
    assert row.batch_id is None
    note = values(app_ctx, RUN_01)
    assert note["status"] == "raw"
    assert note["obs_mean"] is None
    assert not vault_file(app_ctx, PLOT_01).exists()


@pytest.mark.parametrize(
    ("old", "new", "key", "typed"),
    [
        ("obs_mean:", "obs_mean: 2600", "obs_mean", 2600.0),
        ('quality: ""', 'quality: "ok"', "quality", "ok"),
    ],
    ids=["output-field", "quality-field"],
)
def test_analyze_output_value_typed_during_run_discards_result(
    app_ctx: AppContext,
    unchanged_raw_data: None,
    old: str,
    new: str,
    key: str,
    typed: object,
) -> None:
    launcher = good_launcher()
    launcher.during = lambda: edit_note(app_ctx, RUN_01, old, new)
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    row = analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="typed")

    assert (row.outcome, row.error_code) == ("stale", "stale_input")
    assert row.batch_id is None
    note = values(app_ctx, RUN_01)
    assert note[key] == typed
    assert note["status"] == "raw"
    assert not vault_file(app_ctx, PLOT_01).exists()


# --- the verdict of 03 3.2 ---------------------------------------------------------


def test_analyze_missing_path_raises_confirmation_and_does_not_run(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    edit_note(app_ctx, RUN_01, RAW_LINE, "data_path:")
    launcher = good_launcher()
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    jobs = scan(analyzer)
    verdict = analyzer.precheck(RUN_01, waive=("overwrite", "missing_conditions"))
    with pytest.raises(JobFailedError) as caught:
        analyzer.analyze(RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED, waive=())

    assert [job.key for job in jobs] == [RUN_02]
    assert ("analysis_needs_path", RUN_01) in open_notifications(notifier)
    assert verdict == Verdict(PLUGIN_ID, None, ("needs_path",))
    assert caught.value.code == "confirmation_required"
    assert launcher.calls == 0


def test_analyze_processed_note_requires_overwrite_waiver(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    launcher = good_launcher()
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    refused = analyzer.precheck(RUN_DONE)
    waived = analyzer.precheck(RUN_DONE, waive=("overwrite",))
    with pytest.raises(JobFailedError) as caught:
        analyzer.analyze(RUN_DONE, origin=WriteOrigin.HUMAN_TRIGGERED)
    row = analyzer.analyze(
        RUN_DONE, origin=WriteOrigin.HUMAN_TRIGGERED, waive=("overwrite",)
    )

    assert refused == Verdict(PLUGIN_ID, None, ("overwrite",))
    assert waived.runnable
    assert caught.value.code == "confirmation_required"
    assert row.outcome == "written"
    assert values(app_ctx, RUN_DONE)["obs_mean"] == GOOD_FIELDS["obs_mean"]
    assert launcher.calls == 1


def test_scan_with_filled_output_field_asks_overwrite_confirmation(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    edit_note(app_ctx, RUN_01, "obs_mean:", "obs_mean: 2600")
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())

    jobs = scan(analyzer)

    assert [job.key for job in jobs] == [RUN_02]
    assert params_of(notifier, "analysis_overwrite") == {"fields": ["obs_mean"]}


def test_analyze_missing_conditions_requires_waiver(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    edit_note(app_ctx, RUN_01, INPUT_LINE, "input:")
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())

    jobs = scan(analyzer)
    raised = params_of(notifier, "analysis_missing_conditions")
    refused = analyzer.precheck(RUN_01)
    waived = analyzer.precheck(RUN_01, waive=("missing_conditions",))
    row = analyzer.analyze(
        RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED, waive=("missing_conditions",)
    )

    assert [job.key for job in jobs] == [RUN_02]
    assert raised == {"fields": ["input"]}
    assert open_notifications(notifier) == []  # the written run resolved it
    assert refused.conditions == ("missing_conditions",)
    assert waived.runnable
    assert row.outcome == "written"
    assert values(app_ctx, RUN_01)["input"] is None


def test_analyze_absolute_path_warns_and_does_not_run(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    edit_note(app_ctx, RUN_01, RAW_LINE, 'data_path: "/etc/passwd"')
    launcher = good_launcher()
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    jobs = scan(analyzer)
    verdict = analyzer.precheck(RUN_01, waive=("overwrite", "missing_conditions"))
    with pytest.raises(JobFailedError) as caught:
        analyzer.analyze(RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert [job.key for job in jobs] == [RUN_02]
    assert params_of(notifier, "analysis_path_invalid")["code"] == "raw_absolute"
    assert verdict == Verdict(PLUGIN_ID, "raw_absolute", ())
    assert caught.value.code == "raw_absolute"
    assert launcher.calls == 0


@pytest.mark.parametrize(
    ("path", "error"),
    [
        (RUN_DONE, "no_plugin"),  # its kind is set to scf, which no plugin takes
        (SYSTEM_NOTE, "not_analyzable"),
        ("25_Sim_Runs/nope.md", "not_analyzable"),
    ],
)
def test_precheck_refuses_notes_it_cannot_analyse(
    app_ctx: AppContext, path: str, error: str
) -> None:
    edit_note(app_ctx, RUN_DONE, 'kind: "md"', 'kind: "scf"')
    analyzer = MeasurementAnalyzer(app_ctx)

    verdict = analyzer.precheck(path, waive=("overwrite",))

    assert verdict.error == error


def test_scan_does_not_repeat_same_failure(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    launcher = FakeLauncher(None, returncode=EXIT_FAILED)
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)
    analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT, job_id="f1")

    again = scan(analyzer)
    edit_note(app_ctx, RUN_01, "## 메모", "## 메모\n\n- 다시 확인")
    after_edit = scan(analyzer)

    assert [job.key for job in again] == [RUN_02]
    assert [job.key for job in after_edit] == [RUN_01, RUN_02]


def open_count_of(service: NotificationService, type_: str, path: str) -> int:
    return open_notifications(service).count((type_, path))


def open_types_of(service: NotificationService, path: str) -> list[str]:
    return sorted(
        type_ for type_, found in open_notifications(service) if found == path
    )


def test_scan_repeated_edits_keep_one_needs_path_notification_and_resolve_when_path_filled(  # noqa: E501 - name from review-step3
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())
    edit_note(app_ctx, RUN_01, RAW_LINE, "data_path:")
    scan(analyzer)
    for number in range(2):
        edit_note(app_ctx, RUN_01, MEMO, f"{MEMO}\n\n- edit {number}")
        scan(analyzer)
    open_while_empty = open_count_of(notifier, "analysis_needs_path", RUN_01)

    edit_note(app_ctx, RUN_01, "data_path:", RAW_LINE)
    jobs = scan(analyzer)

    assert open_while_empty == 1
    assert open_count_of(notifier, "analysis_needs_path", RUN_01) == 0
    assert RUN_01 in [job.key for job in jobs]


def test_scan_resolves_confirmation_whose_cause_changed(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())
    edit_note(app_ctx, RUN_01, RAW_LINE, "data_path:")
    scan(analyzer)
    first = open_types_of(notifier, RUN_01)

    edit_note(app_ctx, RUN_01, "data_path:", RAW_LINE)
    edit_note(app_ctx, RUN_01, INPUT_LINE, "input:")
    scan(analyzer)
    second = open_types_of(notifier, RUN_01)
    edit_note(app_ctx, RUN_01, "obs_mean:", "obs_mean: 2600")
    scan(analyzer)
    third = open_types_of(notifier, RUN_01)

    assert first == ["analysis_needs_path"]
    assert second == ["analysis_missing_conditions"]
    assert third == ["analysis_missing_conditions"]  # still the first cause in order
    assert params_of(notifier, "analysis_missing_conditions") == {"fields": ["input"]}


def test_scan_replaces_confirmation_when_its_fields_change(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())
    edit_note(app_ctx, RUN_01, "obs_mean:", "obs_mean: 2600")
    scan(analyzer)
    edit_note(app_ctx, RUN_01, "obs_std:", "obs_std: 30")
    scan(analyzer)

    assert open_count_of(notifier, "analysis_overwrite", RUN_01) == 1
    assert params_of(notifier, "analysis_overwrite") == {
        "fields": ["obs_mean", "obs_std"]
    }


@pytest.mark.parametrize("change", ["processed", "deleted"])
def test_scan_resolves_confirmation_of_note_that_left_the_pending_list(
    app_ctx: AppContext, notifier: NotificationService, change: str
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())
    edit_note(app_ctx, RUN_01, RAW_LINE, "data_path:")
    scan(analyzer)
    raised = open_types_of(notifier, RUN_01)

    if change == "processed":
        edit_note(app_ctx, RUN_01, 'status: "raw"', 'status: "processed"')
    else:
        vault_file(app_ctx, RUN_01).unlink()
    scan(analyzer)

    assert raised == ["analysis_needs_path"]
    assert open_types_of(notifier, RUN_01) == []


def test_dismissed_needs_path_stays_silent_across_body_edits(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())
    edit_note(app_ctx, RUN_01, RAW_LINE, "data_path:")
    scan(analyzer)
    raised = [item for item in notifier.list() if item.path == RUN_01]
    notifier.dismiss(raised[0].id)

    edit_note(app_ctx, RUN_01, MEMO, f"{MEMO}\n\n- still no path")
    scan(analyzer)

    assert len(raised) == 1
    assert open_types_of(notifier, RUN_01) == []


def test_target_paths_ignores_tree_limit(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    indexer = app_ctx.indexer
    assert indexer is not None
    original = indexer.tree

    def tree_with_default_limit_one(
        *, kinds: tuple[str, ...] = ("md",), limit: int = 1
    ) -> object:
        return original(kinds=kinds, limit=limit)

    monkeypatch.setattr(indexer, "tree", tree_with_default_limit_one)
    analyzer = MeasurementAnalyzer(app_ctx)

    found = analyzer.target_paths()

    assert {RUN_01, RUN_02, RUN_DONE} <= set(found)


def test_scan_defers_note_changed_in_the_last_seconds(
    app_ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx)
    mtime = vault_file(app_ctx, RUN_01).stat().st_mtime
    frozen_clock.set(frozen_clock.now.fromtimestamp(mtime, tz=frozen_clock.now.tzinfo))
    frozen_clock.advance(timedelta(seconds=3))

    jobs = scan(analyzer)

    assert RUN_01 not in [job.key for job in jobs]


def test_rollback_hold_skips_scan_but_manual_run_proceeds_and_releases(
    app_ctx: AppContext,
) -> None:
    assert app_ctx.writer is not None
    app_ctx.writer.git.holds.add([RUN_01], "b-rolled-back")
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())

    jobs = scan(analyzer)
    verdict = analyzer.precheck(RUN_01)
    row = analyzer.analyze(RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert [job.key for job in jobs] == [RUN_02]
    assert verdict.runnable
    assert row.outcome == "written"
    assert not app_ctx.writer.is_held(RUN_01)


def test_agent_run_on_held_note_is_refused(app_ctx: AppContext) -> None:
    assert app_ctx.writer is not None
    app_ctx.writer.git.holds.add([RUN_01], "b-rolled-back")
    launcher = good_launcher()
    analyzer = MeasurementAnalyzer(app_ctx, launcher=launcher)

    with pytest.raises(JobFailedError) as caught:
        analyzer.analyze(RUN_01, origin=WriteOrigin.AGENT)

    assert caught.value.code == "rollback_hold"
    assert launcher.calls == 0


def test_action_check_answers_for_the_notification_confirm(
    app_ctx: AppContext,
) -> None:
    analyzer = MeasurementAnalyzer(app_ctx)

    plain = analyzer.precheck_action(NotificationAction("analyze", RUN_DONE, {}))
    waived = analyzer.precheck_action(
        NotificationAction("analyze", RUN_DONE, {"waive": ["overwrite"]})
    )

    assert plain == "overwrite"
    assert waived is None


# --- the profile and its plugin pack ------------------------------------------------


@pytest.fixture
def user_pack(app_ctx: AppContext) -> Callable[[str], None]:
    """Clone ``computational-sim``, replace its plugin, trust it and switch to it."""

    def make(source: str) -> None:
        registry = app_ctx.registry
        report = registry.clone(BUILTIN_PROFILE_ID, CLONE_ID)
        plugin = Path(report.dir) / PLUGIN_FILE
        plugin.write_text(textwrap.dedent(source), encoding="utf-8")
        registry.confirm_trust(CLONE_ID, registry.trust_status(CLONE_ID).files)
        switch_profile(app_ctx, CLONE_ID)

    return make


def test_untrusted_user_plugin_is_not_executed(
    app_ctx: AppContext,
    notifier: NotificationService,
    user_pack: Callable[[str], None],
    tmp_path: Path,
) -> None:
    marker = tmp_path / "plugin-ran"
    user_pack("""
        from backend.plugin_api import BaseAnalysisPlugin

        class Plugin(BaseAnalysisPlugin):
            def run(self, ctx):
                raise RuntimeError("trusted version")
        """)
    pack = Path(next(r.dir for r in app_ctx.registry.reports() if r.id == CLONE_ID))
    (pack / PLUGIN_FILE).write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n",
        encoding="utf-8",
    )
    analyzer = MeasurementAnalyzer(app_ctx)

    jobs = scan(analyzer)
    verdict = analyzer.precheck(RUN_01)
    with pytest.raises(JobFailedError) as caught:
        analyzer.analyze(RUN_01, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert jobs == []
    assert verdict.error == "plugin_untrusted"
    assert caught.value.code == "plugin_untrusted"
    assert ("plugin_untrusted", None) in open_notifications(notifier)
    assert not marker.exists()


SCF_CLONE_ID: Final = "scf-lab"
PLUGIN_WHEN: Final = "    when: [md, mc]\n"


@pytest.fixture
def scf_profile(app_ctx: AppContext) -> str:
    """A trusted clone of ``computational-sim`` whose plugin takes only scf runs."""
    registry = app_ctx.registry
    clone_builtin_profile(registry, SCF_CLONE_ID)
    pack = Path(next(r.dir for r in registry.reports() if r.id == SCF_CLONE_ID))
    profile_file = pack / "profile.yaml"
    text = profile_file.read_text(encoding="utf-8")
    assert text.count(PLUGIN_WHEN) == 1
    profile_file.write_text(
        text.replace(PLUGIN_WHEN, "    when: [scf]\n"), encoding="utf-8"
    )
    registry.reload()
    assert registry.trust_status(SCF_CLONE_ID).trust == "confirmed"
    return SCF_CLONE_ID


def test_profile_switch_changes_scan_target(
    app_ctx: AppContext, scf_profile: str
) -> None:
    edit_note(app_ctx, RUN_02, 'kind: "md"', 'kind: "scf"')
    analyzer = MeasurementAnalyzer(app_ctx)

    before = [job.key for job in scan(analyzer)]
    switch_profile(app_ctx, scf_profile)
    after = [job.key for job in scan(analyzer)]

    assert before == [RUN_01]
    assert after == [RUN_02]


NO_ANALYSIS_ID: Final = "no-analysis"
ANALYSIS_BLOCKS: Final = re.compile(
    r"^analysis:\n.*?(?=^ppt_target_entities:)", re.S | re.M
)


@pytest.fixture
def no_analysis_profile(app_ctx: AppContext) -> str:
    """A trusted clone of ``computational-sim`` without ``analysis`` and its plugins."""
    registry = app_ctx.registry
    report = registry.clone(BUILTIN_PROFILE_ID, NO_ANALYSIS_ID)
    profile_file = Path(report.dir) / "profile.yaml"
    text = profile_file.read_text(encoding="utf-8")
    stripped, count = ANALYSIS_BLOCKS.subn("", text)
    assert count == 1
    profile_file.write_text(stripped, encoding="utf-8")
    registry.reload()
    registry.confirm_trust(NO_ANALYSIS_ID, registry.trust_status(NO_ANALYSIS_ID).files)
    assert registry.get(NO_ANALYSIS_ID).analysis is None
    return NO_ANALYSIS_ID


def raise_analyzer_notifications(
    app_ctx: AppContext, notifier: NotificationService
) -> MeasurementAnalyzer:
    """A confirmation, a failure, an untrusted plugin and one row of another worker."""
    edit_note(app_ctx, RUN_01, RAW_LINE, "data_path:")
    analyzer = MeasurementAnalyzer(
        app_ctx, launcher=FakeLauncher(None, returncode=EXIT_FAILED)
    )
    scan(analyzer)
    analyzer.analyze(RUN_02, origin=WriteOrigin.AGENT, job_id="fail")
    notifier.notify("plugin_untrusted", {"profile_id": CLONE_ID}, "plugin-hashes")
    notifier.notify("audit_ready", {"path": "audit.md", "date": "2026-12-07"}, "audit")
    assert sorted(open_notifications(notifier), key=str) == sorted(
        [
            ("analysis_needs_path", RUN_01),
            ("analysis_failed", RUN_02),
            ("plugin_untrusted", None),
            ("audit_ready", None),
        ],
        key=str,
    )
    return analyzer


def test_switch_to_profile_without_analysis_resolves_analyzer_notifications(
    app_ctx: AppContext, notifier: NotificationService, no_analysis_profile: str
) -> None:
    analyzer = raise_analyzer_notifications(app_ctx, notifier)

    switch_profile(app_ctx, no_analysis_profile)
    analyzer.on_profile_changed(no_analysis_profile)

    assert open_notifications(notifier) == [("audit_ready", None)]


def test_no_active_profile_resolves_analyzer_notifications(
    app_ctx: AppContext,
    notifier: NotificationService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analyzer = raise_analyzer_notifications(app_ctx, notifier)
    monkeypatch.setattr(app_ctx.registry, "active_id", lambda: None)

    analyzer.on_profile_changed(None)

    assert open_notifications(notifier) == [("audit_ready", None)]


def test_switch_to_profile_with_analysis_leaves_analyzer_notifications_open(
    app_ctx: AppContext, notifier: NotificationService
) -> None:
    analyzer = raise_analyzer_notifications(app_ctx, notifier)
    before = open_notifications(notifier)
    clone_id = clone_builtin_profile(app_ctx.registry)

    switch_profile(app_ctx, clone_id)
    analyzer.on_profile_changed(clone_id)

    assert open_notifications(notifier) == before


# --- guardrails on measurement frontmatter (02 3.2) ---------------------------------


def test_llm_origin_patch_entity_note_denied(app_ctx: AppContext) -> None:
    writer = app_ctx.writer
    assert writer is not None and app_ctx.audit is not None
    before = read_note(app_ctx, RUN_01)

    with writer.batch(WriteOrigin.AGENT, "llm:track_b", "suggest") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.patch_frontmatter(RUN_01, {"obs_mean": 2700.0})

    assert caught.value.code == "llm_origin_forbidden"
    assert read_note(app_ctx, RUN_01) == before
    denied = app_ctx.audit.tail(5, result="denied")
    assert denied[0].code == "llm_origin_forbidden"
    assert (denied[0].path, denied[0].origin) == (RUN_01, "agent")
    assert denied[0].origin_detail == "llm:track_b"


def test_plugin_origin_cannot_patch_undeclared_measurement_keys(
    app_ctx: AppContext,
) -> None:
    writer = app_ctx.writer
    assert writer is not None and app_ctx.audit is not None

    with writer.batch(WriteOrigin.AGENT, f"plugin:{PLUGIN_ID}", "x") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.patch_frontmatter(RUN_01, {"input": "[[INP-261110-01]]"})

    assert caught.value.code != "writes_suspended"
    assert app_ctx.audit.tail(1, result="denied")[0].path == RUN_01


# --- the worker inside the supervisor ---------------------------------------------


def test_install_registers_worker_and_action_check(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    checks: dict[str, object] = {}
    monkeypatch.setattr(
        NotificationService,
        "set_action_check",
        lambda self, kind, check: checks.__setitem__(kind, check),
    )
    notifications.install(app_ctx)
    supervisor.install(app_ctx)
    measurement_analyzer.install(app_ctx)

    analyzer = app_ctx.services.get(MEASUREMENT_ANALYZER)
    statuses = app_ctx.services.get(SUPERVISOR).status()
    assert "measurement_analyzer" in [status.name for status in statuses]
    assert checks == {"analyze": analyzer.precheck_action}


def test_scan_job_queues_analyze_jobs_through_the_supervisor(
    app_ctx: AppContext,
) -> None:
    from backend.tests.worker_fakes import (
        make_supervisor,
        run_tick,
        running_supervisor,
        wait_idle,
    )
    from backend.workers.jobs import JobService

    jobs = JobService()
    runner = make_supervisor(jobs)
    analyzer = MeasurementAnalyzer(app_ctx, launcher=good_launcher())
    runner.register(analyzer)

    with running_supervisor(runner):
        run_tick(runner)
        wait_idle(runner)

    assert values(app_ctx, RUN_01)["status"] == "processed"
    assert values(app_ctx, RUN_02)["status"] == "processed"


@pytest.mark.parametrize(
    ("origin", "path", "queued"),
    [
        (None, RUN_01, 1),
        ("human_edit", RUN_01, 1),
        ("agent", RUN_01, 0),
        (None, SYSTEM_NOTE, 0),
    ],
)
def test_index_change_of_analysis_note_queues_scan(
    app_ctx: AppContext, origin: str | None, path: str, queued: int
) -> None:
    from backend.core.vault_indexer import IndexChange
    from backend.tests.worker_fakes import make_supervisor
    from backend.workers.jobs import JobService

    jobs = JobService()
    runner = make_supervisor(jobs)
    app_ctx.services.register(SUPERVISOR, runner)
    analyzer = MeasurementAnalyzer(app_ctx)
    runner.register(analyzer)

    analyzer.on_index_change(IndexChange(path, "modified", origin, None))

    assert len(jobs.list(kind="analysis_scan")) == queued
