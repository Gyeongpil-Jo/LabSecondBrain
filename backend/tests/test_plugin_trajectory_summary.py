"""Behaviour tests for the computational-sim trajectory_summary plugin (01 7.2, 10)."""

import importlib.util
import math
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Final

import numpy as np
import pytest
import yaml

from backend.core.note_file import decode_note, parse_note
from backend.plugin_api import (
    AnalysisContext,
    AnalysisResult,
    BaseAnalysisPlugin,
    JsonValue,
    PluginInputError,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PROFILE_DIR: Final = REPO_ROOT / "profiles" / "computational-sim"
PLUGIN_FILE = PROFILE_DIR / "plugins" / "trajectory_summary.py"
MD_RAW: Final = REPO_ROOT / "sample_raw_data" / "apoe-fh"
MD_RUNS: Final = ("c36_clust5_4.csv", "ff14sb_clust5_4.csv")
SEED_PROCESSED_NOTE: Final = (
    REPO_ROOT / "sample_vault" / "25_Sim_Runs" / "SIM-261112-01.md"
)
"""The processed seed run; its plugin fields come from ``SEED_PROCESSED_CSV``."""
SEED_PROCESSED_CSV: Final = MD_RAW / "c36_clust5_4.csv"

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


@pytest.fixture(scope="module")
def module() -> ModuleType:
    return _load_plugin_module()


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
        note_name="SIM-261112-01",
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


# --- thermodynamic and structural outputs (03 3.4) ------------------------------------

THERMO_FIELDS = {
    "temperature_mean",
    "pressure_mean",
    "density_mean",
    "energy_drift",
    "rmsd_mean",
    "rg_mean",
    "heat_capacity",
    "compressibility",
}
NPT_HEADER = (
    "time,potential_kJmol,kinetic_kJmol,total_kJmol,conserved_kJmol,enthalpy_kJmol,"
    "temperature_K,pressure_bar,density_kgm3,volume_nm3,rmsd_backbone_nm,"
    "rmsd_fh_fit_apoe_nm,rg_nm"
)
NPT_FRAMES = 400
NPT_TIME_STEP_PS = 100.0
GAS_CONSTANT = 0.0083144626
BOLTZMANN = 1.380649e-23
ALTERNATING = np.where(np.arange(NPT_FRAMES) % 2 == 0, 1.0, -1.0)
"""+1, -1, +1, ... : mean 0, sample variance n / (n - 1) for even n."""
ALTERNATING_VARIANCE = NPT_FRAMES / (NPT_FRAMES - 1)


def _npt_columns(
    *,
    temperature: float = 300.0,
    enthalpy_amplitude: float = 50.0,
    volume_mean: float = 1700.0,
    volume_amplitude: float = 2.0,
    drift_per_ps: float = 0.5,
    rmsd_ramp: bool = False,
) -> dict[str, np.ndarray]:
    time = NPT_TIME_STEP_PS * np.arange(NPT_FRAMES)
    rmsd = (
        np.where(time < time[NPT_FRAMES // 2], 0.1, 0.5)
        if rmsd_ramp
        else np.full(NPT_FRAMES, 0.25)
    )
    return {
        "time": time,
        "potential_kJmol": np.full(NPT_FRAMES, -2.0e6) + ALTERNATING,
        "kinetic_kJmol": np.full(NPT_FRAMES, 4.3e5),
        "total_kJmol": np.full(NPT_FRAMES, -1.57e6),
        "conserved_kJmol": -1.57e6 + drift_per_ps * time,
        "enthalpy_kJmol": -1.57e6 + enthalpy_amplitude * ALTERNATING,
        "temperature_K": np.full(NPT_FRAMES, temperature),
        "pressure_bar": 1.0 + 50.0 * ALTERNATING,
        "density_kgm3": np.full(NPT_FRAMES, 1018.0),
        "volume_nm3": volume_mean + volume_amplitude * ALTERNATING,
        "rmsd_backbone_nm": rmsd,
        "rmsd_fh_fit_apoe_nm": np.full(NPT_FRAMES, 1.0),
        "rg_nm": np.full(NPT_FRAMES, 2.7),
    }


def _write_columns(path: Path, columns: Mapping[str, np.ndarray]) -> Path:
    names = list(columns)
    rows = [",".join(names)]
    rows.extend(
        ",".join(repr(float(columns[name][index])) for name in names)
        for index in range(NPT_FRAMES)
    )
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def _npt_context(tmp_path: Path, csv: Path) -> AnalysisContext:
    return _context(
        tmp_path, csv, properties={"kind": "md", "observable": "potential_kJmol"}
    )


def test_npt_csv_header_matches_contract_columns() -> None:
    assert ",".join(_npt_columns()) == NPT_HEADER


def test_npt_csv_returns_all_thirteen_fields_and_quality_ok(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_columns(tmp_path / "npt.csv", _npt_columns())

    result = plugin.run(_npt_context(tmp_path, csv))

    assert result.quality == "ok", result.quality_reasons
    assert set(result.fields) == OUTPUT_FIELDS | THERMO_FIELDS
    assert result.fields["equil_time"] == 0.0
    assert result.fields["temperature_mean"] == pytest.approx(300.0)
    assert result.fields["pressure_mean"] == pytest.approx(1.0)
    assert result.fields["density_mean"] == pytest.approx(1018.0)
    assert result.fields["rmsd_mean"] == pytest.approx(0.25)
    assert result.fields["rg_mean"] == pytest.approx(2.7)
    assert result.shape_errors() == ()


def test_heat_capacity_from_known_enthalpy_variance_is_exact(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    amplitude, temperature = 50.0, 300.0
    columns = _npt_columns(enthalpy_amplitude=amplitude, temperature=temperature)
    csv = _write_columns(tmp_path / "cp.csv", columns)

    result = plugin.run(_npt_context(tmp_path, csv))

    variance = amplitude**2 * ALTERNATING_VARIANCE  # kJ^2/mol^2
    expected = variance / (GAS_CONSTANT * temperature**2)  # kJ/mol/K
    assert result.fields["heat_capacity"] == pytest.approx(expected, rel=1e-12)
    assert result.fields["heat_capacity"] == pytest.approx(3.349272, rel=1e-6)


def test_compressibility_from_known_volume_variance_is_exact_in_per_bar(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    amplitude, mean, temperature = 2.0, 1700.0, 300.0
    columns = _npt_columns(
        volume_amplitude=amplitude, volume_mean=mean, temperature=temperature
    )
    csv = _write_columns(tmp_path / "kappa.csv", columns)

    result = plugin.run(_npt_context(tmp_path, csv))

    variance_m6 = amplitude**2 * ALTERNATING_VARIANCE * 1e-54
    kappa_per_pa = variance_m6 / (BOLTZMANN * temperature * mean * 1e-27)
    assert result.fields["compressibility"] == pytest.approx(
        kappa_per_pa * 1e5, rel=1e-12
    )
    assert result.fields["compressibility"] == pytest.approx(5.694999e-5, rel=1e-6)


def test_energy_drift_converts_ps_slope_to_per_ns(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_columns(tmp_path / "drift.csv", _npt_columns(drift_per_ps=0.5))

    result = plugin.run(_npt_context(tmp_path, csv))

    assert result.fields["energy_drift"] == pytest.approx(500.0, rel=1e-9)


def test_thermo_outputs_use_production_segment_of_observable(
    plugin: BaseAnalysisPlugin, module: ModuleType, tmp_path: Path
) -> None:
    columns = _npt_columns(rmsd_ramp=True)
    columns["potential_kJmol"] = (
        np.concatenate(
            (np.linspace(-1.9e6, -2.0e6, 100), np.full(NPT_FRAMES - 100, -2.0e6))
        )
        + 0.5 * ALTERNATING
    )
    csv = _write_columns(tmp_path / "relax.csv", columns)

    result = plugin.run(_npt_context(tmp_path, csv))

    settings = module.read_settings(DEFAULT_PARAMS)
    table = module.read_table(csv)
    series = module.series_from_table(table, "time", "potential_kJmol")
    production = module.find_production(series, settings)
    start = result.fields["equil_time"]
    assert start == float(production.time[0]) > 0.0
    kept = columns["rmsd_backbone_nm"][columns["time"] >= start]
    assert result.fields["rmsd_mean"] == pytest.approx(float(np.mean(kept)))
    assert result.fields["rmsd_mean"] != pytest.approx(
        float(np.mean(columns["rmsd_backbone_nm"]))
    )


def test_missing_thermo_columns_leave_fields_out_and_quality_ok(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    columns = _npt_columns()
    for name in ("pressure_bar", "volume_nm3", "rg_nm"):
        del columns[name]
    csv = _write_columns(tmp_path / "partial.csv", columns)

    result = plugin.run(_npt_context(tmp_path, csv))

    assert result.quality == "ok", result.quality_reasons
    missing = {"pressure_mean", "compressibility", "rg_mean"}
    assert set(result.fields) == OUTPUT_FIELDS | (THERMO_FIELDS - missing)


def test_missing_temperature_column_leaves_cp_and_kappa_out(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    columns = _npt_columns()
    del columns["temperature_K"]
    csv = _write_columns(tmp_path / "no_t.csv", columns)

    result = plugin.run(_npt_context(tmp_path, csv))

    missing = {"temperature_mean", "heat_capacity", "compressibility"}
    assert set(result.fields) == OUTPUT_FIELDS | (THERMO_FIELDS - missing)


def test_lammps_style_csv_returns_obs_fields_only(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "lammps.csv", *_series())

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
    assert set(result.fields) == OUTPUT_FIELDS


def test_column_params_rename_the_columns_read(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    columns = _npt_columns()
    columns["T"] = columns.pop("temperature_K")
    csv = _write_columns(tmp_path / "renamed.csv", columns)
    params = {**DEFAULT_PARAMS, "temperature_column": "T"}
    ctx = _context(
        tmp_path,
        csv,
        params=params,
        properties={"kind": "md", "observable": "potential_kJmol"},
    )

    result = plugin.run(ctx)

    assert result.fields["temperature_mean"] == pytest.approx(300.0)
    assert "heat_capacity" in result.fields


def test_blank_column_param_raises_value_error(module: ModuleType) -> None:
    with pytest.raises(ValueError, match="rg_column"):
        module.read_settings({**DEFAULT_PARAMS, "rg_column": " "})


# --- helper functions -----------------------------------------------------------------


def test_absent_outputs_lists_outputs_whose_columns_are_missing(
    module: ModuleType,
) -> None:
    columns = module.read_settings(DEFAULT_PARAMS).columns
    header = ["time", "energy", "temperature_K", "enthalpy_kJmol"]

    absent = module.absent_outputs(header, columns)

    assert set(absent) == THERMO_FIELDS - {"temperature_mean", "heat_capacity"}


def test_absent_outputs_with_full_header_is_empty(module: ModuleType) -> None:
    columns = module.read_settings(DEFAULT_PARAMS).columns

    assert module.absent_outputs(NPT_HEADER.split(","), columns) == ()


def test_column_segment_of_missing_column_is_none(
    module: ModuleType, tmp_path: Path
) -> None:
    table = module.Table(["time", "energy"], [["0", "1"]])

    assert module.column_segment(table, "time", "rg_nm", 0.0) is None


def test_column_segment_keeps_finite_rows_from_start_time_sorted(
    module: ModuleType,
) -> None:
    rows = [["3", "30"], ["1", "10"], ["2", "nan"], ["4", "x"], ["0", "0"]]
    table = module.Table(["time", "rg_nm"], rows)

    time, values = module.column_segment(table, "time", "rg_nm", 1.0)

    assert time.tolist() == [1.0, 3.0]
    assert values.tolist() == [10.0, 30.0]


def test_mean_or_none_of_empty_array_is_none(module: ModuleType) -> None:
    assert module.mean_or_none(np.array([])) is None
    assert module.mean_or_none(np.array([1.0, 3.0])) == 2.0


def test_sample_variance_uses_n_minus_one_and_needs_two_values(
    module: ModuleType,
) -> None:
    assert module.sample_variance(np.array([5.0])) is None
    assert module.sample_variance(np.array([1.0, 3.0])) == 2.0


def test_drift_per_ns_of_zero_span_is_none(module: ModuleType) -> None:
    assert module.drift_per_ns(np.array([5.0, 5.0]), np.array([1.0, 2.0])) is None
    assert module.drift_per_ns(np.array([0.0, 10.0]), np.array([0.0, 1.0])) == (
        pytest.approx(100.0)
    )


def test_heat_capacity_formula_and_non_positive_temperature(
    module: ModuleType,
) -> None:
    assert module.heat_capacity(GAS_CONSTANT * 100.0**2, 100.0) == pytest.approx(1.0)
    assert module.heat_capacity(1.0, 0.0) is None


def test_compressibility_of_water_like_fluctuation_is_order_1e_minus_5(
    module: ModuleType,
) -> None:
    # 1 nm^3 water-like box: kappa_T 4.5e-5 / bar -> var(V) = kappa kB T <V>
    kappa = 4.5e-5
    variance = kappa / 1e5 * BOLTZMANN * 298.0 * 1.0 * 1e27 * 1.0

    assert module.compressibility(variance, 1.0, 298.0) == pytest.approx(kappa)
    assert module.compressibility(1.0, 0.0, 298.0) is None
    assert module.compressibility(1.0, 1.0, 0.0) is None


def test_thermo_summary_of_empty_production_has_no_fields(
    module: ModuleType,
) -> None:
    settings = module.read_settings(DEFAULT_PARAMS)
    table = module.Table(NPT_HEADER.split(","), [])
    empty = np.array([])
    production = module.Production(0, False, empty, empty)

    summary = module.thermo_summary(table, production, settings)

    assert summary.fields == {}
    assert summary.absent == ()


def test_series_from_table_counts_bad_rows(module: ModuleType) -> None:
    table = module.Table(["time", "energy"], [["0", "1"], ["1", "x"], ["2"]])

    series = module.series_from_table(table, "time", "energy")

    assert series.values.tolist() == [1.0]
    assert (series.total_rows, series.bad_rows) == (3, 2)


def test_read_table_drops_blank_rows(module: ModuleType, tmp_path: Path) -> None:
    csv = tmp_path / "blank.csv"
    csv.write_text("time, energy\n0,1\n,\n\n1,2\n", encoding="utf-8")

    table = module.read_table(csv)

    assert table.header == ["time", "energy"]
    assert table.rows == [["0", "1"], ["1", "2"]]


# --- the profile's params on the bundled sample CSVs ----------------------------------


def _profile_plugin_spec() -> dict[str, object]:
    profile = yaml.safe_load((PROFILE_DIR / "profile.yaml").read_text("utf-8"))
    (spec,) = [
        p for p in profile["analysis_plugins"] if p["id"] == "trajectory_summary"
    ]
    return spec


def _run_with_profile(
    plugin: BaseAnalysisPlugin, tmp_path: Path, csv: Path, observable: str
) -> AnalysisResult:
    params = _profile_plugin_spec()["params"]
    assert isinstance(params, dict)
    ctx = _context(
        tmp_path,
        csv,
        params=params,
        properties={"kind": "md", "observable": observable},
    )
    return plugin.run(ctx)


def _seed_note_plugin_fields() -> dict[str, JsonValue]:
    """The plugin output fields as written in the processed seed run's frontmatter."""
    values = parse_note(decode_note(SEED_PROCESSED_NOTE.read_bytes())).values()
    return {key: values[key] for key in sorted(OUTPUT_FIELDS | THERMO_FIELDS)}


def test_seed_csv_reproduces_processed_seed_note_fields_and_quality_ok(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    result = _run_with_profile(plugin, tmp_path, SEED_PROCESSED_CSV, "potential_kJmol")

    assert result.quality == "ok", result.quality_reasons
    assert result.quality_reasons == ()
    assert dict(result.fields) == _seed_note_plugin_fields()


def test_profile_plugin_declares_thermo_outputs_and_column_params(
    module: ModuleType,
) -> None:
    spec = _profile_plugin_spec()
    params = spec["params"]
    assert isinstance(params, dict)

    assert spec["output_fields"] == [
        "obs_mean",
        "obs_std",
        "obs_drift",
        "obs_sem",
        "equil_time",
        *module.THERMO_OUTPUTS,
    ]
    assert {key: params[key] for key in module.COLUMN_PARAMS} == {
        key: module.DEFAULT_PARAMS[key] for key in module.COLUMN_PARAMS
    }
    assert set(module.THERMO_OUTPUTS) == THERMO_FIELDS


@pytest.mark.parametrize("run", MD_RUNS)
def test_md_sample_run_returns_all_fields_in_physical_ranges(
    plugin: BaseAnalysisPlugin, tmp_path: Path, run: str
) -> None:
    result = _run_with_profile(plugin, tmp_path, MD_RAW / run, "potential_kJmol")

    assert result.quality == "ok", result.quality_reasons
    fields = result.fields
    assert set(fields) == OUTPUT_FIELDS | THERMO_FIELDS
    assert fields["temperature_mean"] == pytest.approx(298.0, abs=0.1)
    assert abs(fields["pressure_mean"]) < 10.0
    assert 990.0 < fields["density_mean"] < 1025.0
    assert 3e-5 < fields["compressibility"] < 1e-4
    assert 4000.0 < fields["heat_capacity"] < 8000.0
    assert 0.0 < fields["rmsd_mean"] < 1.5
    assert 2.4 < fields["rg_mean"] < 3.2


def test_absent_outputs_without_any_column_lists_every_thermo_output(
    module: ModuleType,
) -> None:
    columns = module.read_settings(DEFAULT_PARAMS).columns

    assert module.absent_outputs(["time", "energy"], columns) == module.THERMO_OUTPUTS


def test_energy_only_csv_reports_every_thermo_output_absent(
    module: ModuleType, tmp_path: Path
) -> None:
    table = module.read_table(_write_csv(tmp_path / "energy.csv", *_series()))
    columns = module.read_settings(DEFAULT_PARAMS).columns

    assert module.absent_outputs(table.header, columns) == module.THERMO_OUTPUTS


@pytest.mark.parametrize("run", MD_RUNS)
def test_md_sample_csv_reports_no_thermo_output_absent(
    module: ModuleType, run: str
) -> None:
    table = module.read_table(MD_RAW / run)
    columns = module.read_settings(DEFAULT_PARAMS).columns

    assert module.absent_outputs(table.header, columns) == ()


def test_energy_only_csv_result_names_every_thermo_output_not_computed(
    plugin: BaseAnalysisPlugin, module: ModuleType, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "energy.csv", *_series())

    result = _run_with_profile(plugin, tmp_path, csv, "energy")

    assert tuple(result.not_computed) == module.THERMO_OUTPUTS
    assert result.shape_errors() == ()


@pytest.mark.parametrize("run", MD_RUNS)
def test_md_sample_run_result_has_nothing_not_computed(
    plugin: BaseAnalysisPlugin, tmp_path: Path, run: str
) -> None:
    result = _run_with_profile(plugin, tmp_path, MD_RAW / run, "potential_kJmol")

    assert tuple(result.not_computed) == ()


def test_missing_thermo_columns_are_named_not_computed_and_not_in_fields(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    columns = _npt_columns()
    for name in ("pressure_bar", "volume_nm3", "rg_nm"):
        del columns[name]
    csv = _write_columns(tmp_path / "partial.csv", columns)

    result = plugin.run(_npt_context(tmp_path, csv))

    assert set(result.not_computed) == {"pressure_mean", "compressibility", "rg_mean"}
    assert not set(result.not_computed) & set(result.fields)
    assert result.quality == "ok", result.quality_reasons


# --- observable candidates for an empty note observable (01 7.2, 10) ------------------

CANDIDATE_PARAMS: Mapping[str, JsonValue] = {
    **DEFAULT_PARAMS,
    "observable": ["energy", "potential_kJmol"],
}


def test_read_settings_single_string_observable_is_one_candidate(
    module: ModuleType,
) -> None:
    assert module.read_settings(DEFAULT_PARAMS).observables == ("energy",)


def test_read_settings_observable_list_keeps_order_and_drops_repeats(
    module: ModuleType,
) -> None:
    params = {**DEFAULT_PARAMS, "observable": [" potential_kJmol", "energy", "energy"]}

    assert module.read_settings(params).observables == ("potential_kJmol", "energy")


@pytest.mark.parametrize("value", [[], [""], ["energy", 3], " ", None])
def test_read_settings_bad_observable_param_raises_value_error(
    module: ModuleType, value: JsonValue
) -> None:
    with pytest.raises(ValueError, match="observable"):
        module.read_settings({**DEFAULT_PARAMS, "observable": value})


def test_choose_observable_empty_note_takes_first_candidate_in_header(
    module: ModuleType,
) -> None:
    settings = module.read_settings(CANDIDATE_PARAMS)
    header = ["time", "potential_kJmol", "energy"]

    assert module.choose_observable({"observable": ""}, settings, header) == "energy"
    assert (
        module.choose_observable({}, settings, ["time", "potential_kJmol"])
        == "potential_kJmol"
    )


def test_choose_observable_note_value_wins_over_candidates(module: ModuleType) -> None:
    settings = module.read_settings(CANDIDATE_PARAMS)

    chosen = module.choose_observable({"observable": " rg_nm "}, settings, ["time"])

    assert chosen == "rg_nm"


def test_choose_observable_without_candidate_in_header_names_every_candidate(
    module: ModuleType,
) -> None:
    settings = module.read_settings(CANDIDATE_PARAMS)

    with pytest.raises(PluginInputError) as error:
        module.choose_observable({"observable": "⟦?⟧"}, settings, ["time", "rg_nm"])

    assert "'energy' or 'potential_kJmol'" in str(error.value)


def test_empty_note_observable_on_npt_csv_summarises_potential_column(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_columns(tmp_path / "npt.csv", _npt_columns())
    ctx = _context(tmp_path, csv, params=CANDIDATE_PARAMS, properties={"kind": "md"})

    result = plugin.run(ctx)

    assert result.quality == "ok", result.quality_reasons
    assert result.fields["obs_mean"] == pytest.approx(-2.0e6)


def test_empty_note_observable_prefers_earlier_candidate_when_both_present(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    time, energy = _series()
    # the second column is potential_kJmol, the constant third column is energy
    csv = _write_csv(
        tmp_path / "both.csv", time, energy, header="time,potential_kJmol,energy"
    )
    ctx = _context(
        tmp_path, csv, params=CANDIDATE_PARAMS, properties={"observable": ""}
    )

    result = plugin.run(ctx)

    assert result.fields["obs_mean"] == pytest.approx(300.0)


def test_empty_note_observable_without_candidate_column_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "none.csv", *_series(), header="time,pressure,temperature"
    )
    ctx = _context(tmp_path, csv, params=CANDIDATE_PARAMS, properties={})

    with pytest.raises(PluginInputError, match="'energy' or 'potential_kJmol'"):
        plugin.run(ctx)


def test_profile_observable_param_lists_energy_then_potential() -> None:
    params = _profile_plugin_spec()["params"]
    assert isinstance(params, dict)

    assert params["observable"] == ["energy", "potential_kJmol"]


@pytest.mark.parametrize("run", MD_RUNS)
def test_md_sample_run_with_empty_observable_equals_explicit_potential(
    plugin: BaseAnalysisPlugin, tmp_path: Path, run: str
) -> None:
    explicit = _run_with_profile(plugin, tmp_path, MD_RAW / run, "potential_kJmol")
    empty = _run_with_profile(plugin, tmp_path, MD_RAW / run, "")

    assert empty == explicit


def test_seed_csv_with_empty_observable_reproduces_processed_seed_note_fields(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    result = _run_with_profile(plugin, tmp_path, SEED_PROCESSED_CSV, "")

    assert result.quality_reasons == ()
    assert dict(result.fields) == _seed_note_plugin_fields()


# --- bad rows in the thermo columns (03 3.4) ------------------------------------------


def _spoil_cells(path: Path, column: str, rows: range) -> Path:
    """Replace ``column`` in the given data rows (0-based) with text."""
    lines = path.read_text(encoding="utf-8").splitlines()
    index = lines[0].split(",").index(column)
    for row in rows:
        cells = lines[row + 1].split(",")
        cells[index] = "n/a"
        lines[row + 1] = ",".join(cells)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_thermo_column_bad_rows_over_fraction_returns_check_with_column_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_columns(tmp_path / "npt.csv", _npt_columns())
    _spoil_cells(csv, "pressure_bar", range(100, 110))  # 10 of 400 rows

    result = plugin.run(_npt_context(tmp_path, csv))

    assert result.quality == "check"
    assert result.quality_reasons == ("pressure_bar: 2.5% bad rows",)
    assert set(result.fields) == OUTPUT_FIELDS | THERMO_FIELDS
    assert result.shape_errors() == ()


def test_thermo_column_bad_rows_under_fraction_keep_quality_ok(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_columns(tmp_path / "npt.csv", _npt_columns())
    _spoil_cells(csv, "rg_nm", range(200, 204))  # 4 of 400 rows = 1%

    result = plugin.run(_npt_context(tmp_path, csv))

    assert result.quality == "ok", result.quality_reasons
    assert result.fields["rg_mean"] == pytest.approx(2.7)


def test_thermo_column_bad_rows_before_production_do_not_lower_quality(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    columns = _npt_columns()
    columns["potential_kJmol"] = (
        np.concatenate(
            (np.linspace(-1.9e6, -2.0e6, 100), np.full(NPT_FRAMES - 100, -2.0e6))
        )
        + 0.5 * ALTERNATING
    )
    spoiled = range(20)
    csv = _spoil_cells(
        _write_columns(tmp_path / "relax.csv", columns), "volume_nm3", spoiled
    )

    result = plugin.run(_npt_context(tmp_path, csv))

    assert result.fields["equil_time"] > float(columns["time"][spoiled[-1]])
    assert result.quality == "ok", result.quality_reasons
    assert "compressibility" in result.fields


def test_bad_row_fraction_counts_window_rows_without_a_number(
    module: ModuleType,
) -> None:
    rows = [["0", "1"], ["1", "x"], ["2"], ["3", "nan"], ["4", "5"], ["y", "x"]]
    table = module.Table(["time", "rg_nm"], rows)

    assert module.bad_row_fraction(table, "time", "rg_nm", 1.0) == pytest.approx(3 / 4)
    assert module.bad_row_fraction(table, "time", "rg_nm", 0.0) == pytest.approx(3 / 5)


def test_bad_row_fraction_of_absent_column_or_empty_window_is_none(
    module: ModuleType,
) -> None:
    table = module.Table(["time", "rg_nm"], [["0", "1"]])

    assert module.bad_row_fraction(table, "time", "pressure_bar", 0.0) is None
    assert module.bad_row_fraction(table, "time", "rg_nm", 5.0) is None


def test_bad_row_reasons_name_each_present_column_once(module: ModuleType) -> None:
    params = {**DEFAULT_PARAMS, "density_column": "pressure_bar"}
    settings = module.read_settings(params)
    rows = [["0", "x", "1"], ["1", "2", "1"]]
    table = module.Table(["time", "pressure_bar", "rg_nm"], rows)

    reasons = module.bad_row_reasons(table, settings, 0.0)

    assert reasons == ("pressure_bar: 50.0% bad rows",)


def test_missing_thermo_columns_add_no_bad_row_reason(module: ModuleType) -> None:
    settings = module.read_settings(DEFAULT_PARAMS)
    table = module.Table(["time", "energy"], [["0", "x"]])

    assert module.bad_row_reasons(table, settings, 0.0) == ()
