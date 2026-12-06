"""Behaviour tests for the computational-sim trajectory_summary plugin (01 7.2, 10)."""

import importlib.util
import math
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from backend.plugin_api import (
    AnalysisContext,
    AnalysisResult,
    BaseAnalysisPlugin,
    JsonValue,
    PluginInputError,
)

PLUGIN_FILE = (
    Path(__file__).resolve().parents[2]
    / "profiles"
    / "computational-sim"
    / "plugins"
    / "trajectory_summary.py"
)

DEFAULT_PARAMS: Mapping[str, JsonValue] = {
    "time_column": "time",
    "observable": "energy",
    "min_frames": 100,
    "equil_tol": 0.25,
    "max_discard": 0.5,
    "n_blocks": 5,
    "max_drift_sigma": 1.0,
    "max_rel_sem": 0.02,
    "max_bad_row_fraction": 0.01,
}
OUTPUT_FIELDS = {"obs_mean", "obs_std", "obs_drift", "obs_sem", "equil_time"}

FRAMES = 1001
TIME_STEP_PS = 1.0
PLATEAU = -9000.0
NOISE_SIGMA = 40.0
RELAX_AMPLITUDE = 600.0
RELAX_TAU_PS = 20.0
MEAN_TOLERANCE = 10.0
STD_RELATIVE_TOLERANCE = 0.1


def _load_plugin_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("trajectory_summary", PLUGIN_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def plugin() -> BaseAnalysisPlugin:
    module = _load_plugin_module()
    instance = module.Plugin()
    assert isinstance(instance, BaseAnalysisPlugin)
    return instance


def _series(
    *,
    frames: int = FRAMES,
    relax_amplitude: float = RELAX_AMPLITUDE,
    drift_total: float = 0.0,
    noise_sigma: float = NOISE_SIGMA,
    plateau: float = PLATEAU,
    seed: int = 11,
) -> tuple[np.ndarray, np.ndarray]:
    time = TIME_STEP_PS * np.arange(frames)
    span = max(float(time[-1]), TIME_STEP_PS)
    rng = np.random.default_rng(seed)
    energy = (
        plateau
        + relax_amplitude * np.exp(-time / RELAX_TAU_PS)
        + drift_total * time / span
        + rng.normal(0.0, noise_sigma, frames)
    )
    return time, energy


def _write_csv(
    path: Path,
    time: np.ndarray,
    energy: np.ndarray,
    *,
    header: str = "time,energy,temperature",
    extra_lines: tuple[str, ...] = (),
) -> Path:
    rows = [header]
    rows.extend(f"{t:.1f},{e:.3f},300.0" for t, e in zip(time, energy, strict=True))
    rows.extend(extra_lines)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def _context(
    tmp_path: Path,
    data_path: Path,
    *,
    params: Mapping[str, JsonValue] = DEFAULT_PARAMS,
    properties: Mapping[str, JsonValue] | None = None,
) -> AnalysisContext:
    output_dir = tmp_path / "out"
    output_dir.mkdir(exist_ok=True)
    return AnalysisContext(
        note_name="SIM-261101-01",
        note_type="sim_run",
        selector="md",
        data_path=data_path,
        properties=(
            {"kind": "md", "observable": "energy"} if properties is None else properties
        ),
        params=params,
        output_dir=output_dir,
    )


def _run(plugin: BaseAnalysisPlugin, tmp_path: Path, csv: Path) -> AnalysisResult:
    return plugin.run(_context(tmp_path, csv))


def test_relaxing_series_equilibrates_and_returns_ok_with_all_fields(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "relax.csv", *_series())

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
    assert result.quality_reasons == ()
    assert set(result.fields) == OUTPUT_FIELDS
    assert all(math.isfinite(value) for value in result.fields.values())
    assert abs(result.fields["obs_mean"] - PLATEAU) < MEAN_TOLERANCE
    assert result.fields["obs_std"] == pytest.approx(
        NOISE_SIGMA, rel=STD_RELATIVE_TOLERANCE
    )
    assert 0.0 < result.fields["equil_time"] <= 0.5 * (FRAMES - 1) * TIME_STEP_PS
    assert result.fields["obs_sem"] > 0.0
    assert result.shape_errors() == ()


def test_stationary_series_equilibration_time_is_first_frame(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "flat.csv", *_series(relax_amplitude=0.0))

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
    assert result.fields["equil_time"] == 0.0


def test_quicklook_plot_written_inside_output_dir(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "relax.csv", *_series())
    ctx = _context(tmp_path, csv)

    result = plugin.run(ctx)

    assert list(result.plots) == ["quicklook"]
    plot_file = ctx.output_dir / result.plots["quicklook"]
    assert plot_file.parent == ctx.output_dir
    assert plot_file.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_same_input_twice_returns_identical_result(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "relax.csv", *_series())

    first = _run(plugin, tmp_path, csv)
    second = _run(plugin, tmp_path, csv)

    assert first.fields == second.fields
    assert first.quality == second.quality
    assert tuple(first.quality_reasons) == tuple(second.quality_reasons)


def test_steady_drift_without_equilibrium_omits_equil_time_and_returns_check(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "drift.csv", *_series(relax_amplitude=0.0, drift_total=1200.0)
    )

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert "equil_time" not in result.fields
    assert any("max_discard" in reason for reason in result.quality_reasons)
    assert any("max_drift_sigma" in reason for reason in result.quality_reasons)
    assert {"obs_mean", "obs_std", "obs_drift", "obs_sem"} <= set(result.fields)
    assert result.shape_errors() == ()


def test_large_block_error_returns_check_with_rel_sem_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "near_zero.csv",
        *_series(relax_amplitude=0.0, plateau=1.0, noise_sigma=40.0),
    )

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert any("max_rel_sem" in reason for reason in result.quality_reasons)
    assert math.isfinite(result.fields["obs_sem"])


def test_too_few_frames_returns_check_with_min_frames_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "short.csv", *_series(frames=60))

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert any("min_frames" in reason for reason in result.quality_reasons)
    assert all(math.isfinite(value) for value in result.fields.values())


def test_note_observable_overrides_param_observable(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    time, energy = _series()
    csv = _write_csv(
        tmp_path / "renamed.csv", time, energy, header="time,potential,temperature"
    )
    ctx = _context(tmp_path, csv, properties={"kind": "md", "observable": "potential"})

    result = plugin.run(ctx)

    assert result.quality == "ok", result.quality_reasons
    assert abs(result.fields["obs_mean"] - PLATEAU) < MEAN_TOLERANCE


@pytest.mark.parametrize("observable", ["", "⟦?⟧", None])
def test_empty_note_observable_falls_back_to_param(
    plugin: BaseAnalysisPlugin, tmp_path: Path, observable: JsonValue
) -> None:
    csv = _write_csv(tmp_path / "relax.csv", *_series())
    ctx = _context(tmp_path, csv, properties={"kind": "md", "observable": observable})

    result = plugin.run(ctx)

    assert result.quality == "ok", result.quality_reasons


def test_missing_observable_column_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "bad_header.csv", *_series(), header="time,pressure,temperature"
    )

    with pytest.raises(PluginInputError, match="energy"):
        _run(plugin, tmp_path, csv)


def test_missing_time_column_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "no_time.csv", *_series(), header="step,energy,temperature"
    )

    with pytest.raises(PluginInputError, match="time"):
        _run(plugin, tmp_path, csv)


def test_missing_file_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, tmp_path / "absent.csv")


def test_directory_data_path_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    folder = tmp_path / "frames"
    folder.mkdir()

    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, folder)


def test_non_utf8_file_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = tmp_path / "latin1.csv"
    csv.write_bytes(b"time,energy\n0.0,\xff\xfe\n")

    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, csv)


def test_bom_and_extra_columns_are_accepted(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    time, energy = _series()
    rows = ["﻿step,time,energy,pressure"]
    rows.extend(
        f"{index},{t:.1f},{e:.3f},1.0"
        for index, (t, e) in enumerate(zip(time, energy, strict=True))
    )
    csv = tmp_path / "bom.csv"
    csv.write_text("\n".join(rows) + "\n", encoding="utf-8")

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons


def test_bad_rows_over_fraction_returns_check_with_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    bad_rows = tuple("n/a,overflow,x" for _ in range(30))
    csv = _write_csv(tmp_path / "bad_rows.csv", *_series(), extra_lines=bad_rows)

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert any("max_bad_row_fraction" in reason for reason in result.quality_reasons)
    assert abs(result.fields["obs_mean"] - PLATEAU) < MEAN_TOLERANCE


def test_few_bad_rows_under_fraction_are_dropped_and_quality_ok(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "one_bad.csv", *_series(), extra_lines=("1001.0,nan,300.0", "x,y,z")
    )

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons


def test_no_valid_frames_omits_all_fields_and_returns_check(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = tmp_path / "header_only.csv"
    csv.write_text("time,energy\nx,y\n", encoding="utf-8")

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert result.fields == {}
    assert result.shape_errors() == ()
