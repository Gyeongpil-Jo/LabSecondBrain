"""Behaviour tests for the device-lineage-eln iv_transport plugin (docs 01 7.2, 9.5)."""

import importlib.util
import math
from collections.abc import Mapping, Sequence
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
    / "device-lineage-eln"
    / "plugins"
    / "iv_transport.py"
)

DEFAULT_PARAMS: Mapping[str, JsonValue] = {
    "v_threshold_V": 5.0e-6,
    "normal_fit_fraction": 0.2,
    "min_points": 50,
    "min_fit_points": 5,
    "min_r2": 0.98,
    "max_ic_fraction": 0.8,
    "max_bad_row_fraction": 0.01,
}

MICRO = 1.0e6
CRITICAL_CURRENT_A = 1.5e-6
NORMAL_RESISTANCE_OHM = 120.0
SWEEP_MAX_RATIO = 4.0
SWEEP_POINTS = 401
VOLTAGE_NOISE_V = 0.3e-6
IC_RELATIVE_TOLERANCE = 0.03
RN_RELATIVE_TOLERANCE = 0.06  # an RSJ branch at 4 Ic still bends below Rn
IV_HEADER = "current_A,voltage_V"


def _load_plugin_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("iv_transport", PLUGIN_FILE)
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


def _rsj_curve(
    *,
    critical_current: float = CRITICAL_CURRENT_A,
    normal_resistance: float = NORMAL_RESISTANCE_OHM,
    sweep_max: float = SWEEP_MAX_RATIO * CRITICAL_CURRENT_A,
    points: int = SWEEP_POINTS,
    noise: float = VOLTAGE_NOISE_V,
    seed: int = 11,
) -> tuple[np.ndarray, np.ndarray]:
    """Resistively shunted junction: V = Rn sign(I) sqrt(I^2 - Ic^2) above Ic."""
    current = np.linspace(-sweep_max, sweep_max, points)
    excess = np.clip(current**2 - critical_current**2, 0.0, None)
    voltage = normal_resistance * np.sign(current) * np.sqrt(excess)
    rng = np.random.default_rng(seed)
    return current, voltage + rng.normal(0.0, noise, current.size)


def _write_csv(
    path: Path,
    columns: Sequence[np.ndarray],
    *,
    header: str = IV_HEADER,
    extra_lines: tuple[str, ...] = (),
) -> Path:
    rows = [header]
    rows.extend(
        ",".join(f"{value:.6e}" for value in row) for row in zip(*columns, strict=True)
    )
    rows.extend(extra_lines)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def _context(
    tmp_path: Path,
    data_path: Path,
    params: Mapping[str, JsonValue] = DEFAULT_PARAMS,
) -> AnalysisContext:
    output_dir = tmp_path / "out"
    output_dir.mkdir(exist_ok=True)
    return AnalysisContext(
        note_name="2026-10-26 R01 G-JJ-003 gate sweep",
        note_type="run",
        selector="IV-gate",
        data_path=data_path,
        properties={"kind": "IV-gate", "device": "[[G-JJ-003]]"},
        params=params,
        output_dir=output_dir,
    )


def _run(plugin: BaseAnalysisPlugin, tmp_path: Path, csv: Path) -> AnalysisResult:
    return plugin.run(_context(tmp_path, csv))


def _assert_reason(result: AnalysisResult, fragment: str) -> None:
    assert result.quality == "check"
    assert any(
        fragment in reason for reason in result.quality_reasons
    ), result.quality_reasons
    assert result.shape_errors() == ()


def test_clean_rsj_curve_ic_rn_icrn_recovered_within_tolerance(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "clean.csv", _rsj_curve())

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
    assert result.quality_reasons == ()
    assert set(result.fields) == {"Ic", "Rn", "IcRn"}
    assert result.fields["Ic"] == pytest.approx(
        CRITICAL_CURRENT_A * MICRO, rel=IC_RELATIVE_TOLERANCE
    )
    assert result.fields["Rn"] == pytest.approx(
        NORMAL_RESISTANCE_OHM, rel=RN_RELATIVE_TOLERANCE
    )
    assert result.fields["IcRn"] == pytest.approx(
        result.fields["Ic"] * result.fields["Rn"]
    )
    assert result.shape_errors() == ()


def test_clean_rsj_curve_quicklook_plot_written_inside_output_dir(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "clean.csv", _rsj_curve())
    ctx = _context(tmp_path, csv)

    result = plugin.run(ctx)

    assert list(result.plots) == ["quicklook"]
    plot_file = ctx.output_dir / result.plots["quicklook"]
    assert plot_file.parent == ctx.output_dir
    assert plot_file.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_same_input_twice_returns_identical_result(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "clean.csv", _rsj_curve())

    first = _run(plugin, tmp_path, csv)
    second = _run(plugin, tmp_path, csv)

    assert first.fields == second.fields
    assert first.quality == second.quality
    assert tuple(first.quality_reasons) == tuple(second.quality_reasons)


def test_gate_column_records_curve_with_largest_ic(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    gates = (-10.0, 0.0, 10.0)
    critical_currents = (0.8e-6, 1.2e-6, 1.6e-6)
    resistances = (150.0, 120.0, 100.0)
    sweep_max = SWEEP_MAX_RATIO * max(critical_currents)
    columns: list[list[float]] = [[], [], []]
    for gate, ic, rn in zip(gates, critical_currents, resistances, strict=True):
        current, voltage = _rsj_curve(
            critical_current=ic, normal_resistance=rn, sweep_max=sweep_max
        )
        columns[0].extend([gate] * current.size)
        columns[1].extend(current)
        columns[2].extend(voltage)
    csv = _write_csv(
        tmp_path / "gate.csv",
        [np.array(column) for column in columns],
        header="gate_V,current_A,voltage_V",
    )

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
    assert result.fields["Ic"] == pytest.approx(1.6, rel=IC_RELATIVE_TOLERANCE)
    assert result.fields["Rn"] == pytest.approx(100.0, rel=RN_RELATIVE_TOLERANCE)


def test_bom_and_extra_columns_are_accepted(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    current, voltage = _rsj_curve()
    rows = ["﻿point,voltage_V,current_A,comment"]
    rows.extend(
        f"{index},{v:.6e},{i:.6e},sweep up"
        for index, (i, v) in enumerate(zip(current, voltage, strict=True))
    )
    csv = tmp_path / "bom.csv"
    csv.write_text("\n".join(rows) + "\n", encoding="utf-8")

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
    assert result.fields["Ic"] == pytest.approx(
        CRITICAL_CURRENT_A * MICRO, rel=IC_RELATIVE_TOLERANCE
    )


def test_missing_voltage_column_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "bad.csv", _rsj_curve(), header="current_A,volts")

    with pytest.raises(PluginInputError, match="voltage_V"):
        _run(plugin, tmp_path, csv)


def test_missing_file_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, tmp_path / "absent.csv")


def test_directory_data_path_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    folder = tmp_path / "sweeps"
    folder.mkdir()

    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, folder)


def test_non_utf8_file_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = tmp_path / "latin1.csv"
    csv.write_bytes(b"current_A,voltage_V\n1.0e-6,\xff\xfe\n")

    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, csv)


def test_too_few_rows_returns_check_with_min_points_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "sparse.csv", _rsj_curve(points=41))

    result = _run(plugin, tmp_path, csv)

    _assert_reason(result, "min_points")


def test_never_switching_curve_omits_ic_and_icrn(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    current, voltage = _rsj_curve(critical_current=10.0e-6, sweep_max=6.0e-6)
    csv = _write_csv(tmp_path / "super.csv", (current, voltage))

    result = _run(plugin, tmp_path, csv)

    _assert_reason(result, "v_threshold_V")
    assert "Ic" not in result.fields
    assert "IcRn" not in result.fields


def test_resistive_from_first_point_omits_ic_and_icrn(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    current = np.linspace(1.0e-6, 6.0e-6, 201)
    voltage = NORMAL_RESISTANCE_OHM * current
    csv = _write_csv(tmp_path / "ohmic.csv", (current, voltage))

    result = _run(plugin, tmp_path, csv)

    _assert_reason(result, "first point")
    assert "Ic" not in result.fields
    assert "IcRn" not in result.fields
    assert result.fields["Rn"] == pytest.approx(NORMAL_RESISTANCE_OHM, rel=1e-6)


def test_sweep_ending_near_ic_returns_check_with_max_ic_fraction_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    curve = _rsj_curve(sweep_max=1.1 * CRITICAL_CURRENT_A, noise=0.0)
    csv = _write_csv(tmp_path / "short_sweep.csv", curve)

    result = _run(plugin, tmp_path, csv)

    _assert_reason(result, "max_ic_fraction")


def test_noisy_normal_branch_returns_check_with_min_r2_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    current, voltage = _rsj_curve(noise=0.0)
    rng = np.random.default_rng(5)
    noisy = voltage + np.where(
        np.abs(current) > 0.8 * current.max(), rng.normal(0.0, 2.0e-4, current.size), 0
    )
    csv = _write_csv(tmp_path / "noisy.csv", (current, noisy))

    result = _run(plugin, tmp_path, csv)

    _assert_reason(result, "min_r2")
    assert all(math.isfinite(value) for value in result.fields.values())


def test_inverted_voltage_returns_check_with_rn_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    current, voltage = _rsj_curve()
    csv = _write_csv(tmp_path / "inverted.csv", (current, -voltage))

    result = _run(plugin, tmp_path, csv)

    _assert_reason(result, "Rn")


def test_bad_rows_over_fraction_returns_check_with_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    bad_rows = tuple("n/a,overflow" for _ in range(20))
    csv = _write_csv(tmp_path / "bad_rows.csv", _rsj_curve(), extra_lines=bad_rows)

    result = _run(plugin, tmp_path, csv)

    _assert_reason(result, "max_bad_row_fraction")
    assert result.fields["Ic"] == pytest.approx(
        CRITICAL_CURRENT_A * MICRO, rel=IC_RELATIVE_TOLERANCE
    )


def test_few_bad_rows_under_fraction_are_dropped_and_quality_ok(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "one_bad.csv", _rsj_curve(), extra_lines=("1.0e-6,nan", "x,y")
    )

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
