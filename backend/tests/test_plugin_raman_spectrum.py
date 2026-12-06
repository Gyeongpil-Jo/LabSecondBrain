"""Behaviour tests for the evidence-lab raman_spectrum plugin (docs 01 7.2, 8.3)."""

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
    / "evidence-lab"
    / "plugins"
    / "raman_spectrum.py"
)

DEFAULT_PARAMS: Mapping[str, JsonValue] = {
    "primary_window_cm1": [2600, 2800],
    "reference_window_cm1": [1500, 1650],
    "min_points": 50,
    "min_window_points": 10,
    "min_snr": 5.0,
    "min_r2": 0.90,
    "width_range_cm1": [5, 150],
    "max_bad_row_fraction": 0.01,
}

PRIMARY_CENTER = 2685.0
PRIMARY_FWHM = 30.0
PRIMARY_HEIGHT = 900.0
REFERENCE_CENTER = 1582.0
REFERENCE_FWHM = 15.0
REFERENCE_HEIGHT = 450.0
CENTER_TOLERANCE_CM1 = 1.0
WIDTH_RELATIVE_TOLERANCE = 0.15
RATIO_RELATIVE_TOLERANCE = 0.15


def _load_plugin_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("raman_spectrum", PLUGIN_FILE)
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


def _lorentz(x: np.ndarray, center: float, fwhm: float, height: float) -> np.ndarray:
    half = fwhm / 2.0
    return height * half**2 / ((x - center) ** 2 + half**2)


def _spectrum(
    *,
    primary_center: float = PRIMARY_CENTER,
    primary_height: float = PRIMARY_HEIGHT,
    reference_height: float = REFERENCE_HEIGHT,
    noise_sigma: float = 2.0,
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    shift = np.arange(1200.0, 3000.0 + 0.5, 1.0)
    background = 120.0 + 0.01 * (shift - 1200.0)
    intensity = (
        background
        + _lorentz(shift, primary_center, PRIMARY_FWHM, primary_height)
        + _lorentz(shift, REFERENCE_CENTER, REFERENCE_FWHM, reference_height)
    )
    rng = np.random.default_rng(seed)
    intensity = intensity + rng.normal(0.0, noise_sigma, shift.size)
    return shift, intensity


def _write_csv(
    path: Path,
    shift: np.ndarray,
    intensity: np.ndarray,
    *,
    header: str = "raman_shift_cm1,intensity",
    extra_lines: tuple[str, ...] = (),
) -> Path:
    rows = [header]
    rows.extend(f"{x:.1f},{y:.3f}" for x, y in zip(shift, intensity, strict=True))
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
        note_name="Raman-261006-01",
        note_type="measurement",
        selector="Raman",
        data_path=data_path,
        properties={"technique": "Raman", "sample": "[[S-261006-01]]"},
        params=params,
        output_dir=output_dir,
    )


def _run(plugin: BaseAnalysisPlugin, tmp_path: Path, csv: Path) -> AnalysisResult:
    return plugin.run(_context(tmp_path, csv))


def test_clean_spectrum_known_peaks_recovered_within_tolerance(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "clean.csv", *_spectrum())

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
    assert result.quality_reasons == ()
    assert set(result.fields) == {"peak_position", "peak_width", "intensity_ratio"}
    assert abs(result.fields["peak_position"] - PRIMARY_CENTER) < CENTER_TOLERANCE_CM1
    assert result.fields["peak_width"] == pytest.approx(
        PRIMARY_FWHM, rel=WIDTH_RELATIVE_TOLERANCE
    )
    assert result.fields["intensity_ratio"] == pytest.approx(
        PRIMARY_HEIGHT / REFERENCE_HEIGHT, rel=RATIO_RELATIVE_TOLERANCE
    )
    assert result.shape_errors() == ()


def test_clean_spectrum_quicklook_plot_written_inside_output_dir(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "clean.csv", *_spectrum())
    ctx = _context(tmp_path, csv)

    result = plugin.run(ctx)

    assert list(result.plots) == ["quicklook"]
    plot_file = ctx.output_dir / result.plots["quicklook"]
    assert plot_file.parent == ctx.output_dir
    assert plot_file.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_same_input_twice_returns_identical_result(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "clean.csv", *_spectrum())

    first = _run(plugin, tmp_path, csv)
    second = _run(plugin, tmp_path, csv)

    assert first.fields == second.fields
    assert first.quality == second.quality
    assert tuple(first.quality_reasons) == tuple(second.quality_reasons)


def test_bom_and_extra_columns_are_accepted(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    shift, intensity = _spectrum()
    rows = ["﻿point,raman_shift_cm1,intensity,comment"]
    rows.extend(
        f"{index},{x:.1f},{y:.3f},spot A"
        for index, (x, y) in enumerate(zip(shift, intensity, strict=True))
    )
    csv = tmp_path / "bom.csv"
    csv.write_text("\n".join(rows) + "\n", encoding="utf-8")

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
    assert abs(result.fields["peak_position"] - PRIMARY_CENTER) < CENTER_TOLERANCE_CM1


def test_missing_intensity_column_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "bad_header.csv", *_spectrum(), header="raman_shift_cm1,counts"
    )

    with pytest.raises(PluginInputError, match="intensity"):
        _run(plugin, tmp_path, csv)


def test_missing_file_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, tmp_path / "absent.csv")


def test_directory_data_path_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    folder = tmp_path / "spectra"
    folder.mkdir()

    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, folder)


def test_non_utf8_file_raises_plugin_input_error(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = tmp_path / "latin1.csv"
    csv.write_bytes(b"raman_shift_cm1,intensity\n1200.0,\xff\xfe\n")

    with pytest.raises(PluginInputError):
        _run(plugin, tmp_path, csv)


def test_noisy_spectrum_returns_check_with_snr_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "noisy.csv", *_spectrum(noise_sigma=400.0))

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert any("min_snr" in reason for reason in result.quality_reasons)
    assert result.shape_errors() == ()
    assert all(math.isfinite(value) for value in result.fields.values())


def test_peak_outside_primary_window_returns_check_with_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "shifted.csv", *_spectrum(primary_center=2900.0))

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert any("primary window" in reason for reason in result.quality_reasons)
    assert result.shape_errors() == ()


def test_spectrum_not_covering_windows_omits_fields_and_returns_check(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    shift, intensity = _spectrum()
    keep = shift < 2000.0
    csv = _write_csv(tmp_path / "short.csv", shift[keep], intensity[keep])

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert "peak_position" not in result.fields
    assert "intensity_ratio" not in result.fields
    assert any("min_window_points" in reason for reason in result.quality_reasons)


def test_reference_without_peak_omits_ratio_and_returns_check(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(tmp_path / "no_g.csv", *_spectrum(reference_height=0.0))

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert "intensity_ratio" not in result.fields
    assert "peak_position" in result.fields
    assert any("reference window" in reason for reason in result.quality_reasons)


def test_too_few_rows_returns_check_with_min_points_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    shift, intensity = _spectrum()
    csv = _write_csv(tmp_path / "sparse.csv", shift[::40], intensity[::40])

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert any("min_points" in reason for reason in result.quality_reasons)


def test_bad_rows_over_fraction_returns_check_with_reason(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    bad_rows = tuple("n/a,overflow" for _ in range(40))
    csv = _write_csv(tmp_path / "bad_rows.csv", *_spectrum(), extra_lines=bad_rows)

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "check"
    assert any("max_bad_row_fraction" in reason for reason in result.quality_reasons)
    assert abs(result.fields["peak_position"] - PRIMARY_CENTER) < CENTER_TOLERANCE_CM1


def test_few_bad_rows_under_fraction_are_dropped_and_quality_ok(
    plugin: BaseAnalysisPlugin, tmp_path: Path
) -> None:
    csv = _write_csv(
        tmp_path / "one_bad.csv", *_spectrum(), extra_lines=("2999.5,nan", "x,y")
    )

    result = _run(plugin, tmp_path, csv)

    assert result.quality == "ok", result.quality_reasons
