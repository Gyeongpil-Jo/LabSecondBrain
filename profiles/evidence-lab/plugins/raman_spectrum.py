"""Raman spectrum analysis plugin for the evidence-lab profile (docs 01 7.2, 8.3).

Input is a UTF-8 CSV (BOM allowed, comma separated, header row) with the columns
``raman_shift_cm1`` and ``intensity``; other columns are ignored. In each window
the straight line through the medians of the outer 10% of points on either side
is subtracted as a baseline and one Lorentzian is fitted.

Outputs: ``peak_position`` and ``peak_width`` (FWHM) of the primary-window peak,
and ``intensity_ratio`` = primary peak height / reference peak height (2D / G
with the default windows). Values that cannot be fitted are left out.

The plugin is deterministic: no clock, no randomness, no global plotting state.
"""

import csv
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from scipy.optimize import curve_fit

from backend.plugin_api import (
    AnalysisContext,
    AnalysisResult,
    BaseAnalysisPlugin,
    JsonValue,
    PluginInputError,
)

SHIFT_COLUMN: Final = "raman_shift_cm1"
INTENSITY_COLUMN: Final = "intensity"
BASELINE_EDGE_FRACTION: Final = 0.1
MAX_FIT_EVALUATIONS: Final = 5000
INITIAL_WIDTH_FRACTION: Final = 0.1
PLOT_NAME: Final = "quicklook"
PLOT_FILE: Final = "quicklook.png"
PLOT_SIZE_IN: Final = (8.0, 6.0)
PLOT_DPI: Final = 100

DEFAULT_PARAMS: Final[Mapping[str, JsonValue]] = {
    "primary_window_cm1": [2600, 2800],
    "reference_window_cm1": [1500, 1650],
    "min_points": 50,
    "min_window_points": 10,
    "min_snr": 5.0,
    "min_r2": 0.90,
    "width_range_cm1": [5, 150],
    "max_bad_row_fraction": 0.01,
}


@dataclass(frozen=True)
class Settings:
    primary_window: tuple[float, float]
    reference_window: tuple[float, float]
    min_points: int
    min_window_points: int
    min_snr: float
    min_r2: float
    width_range: tuple[float, float]
    max_bad_row_fraction: float


@dataclass(frozen=True)
class Spectrum:
    shift: np.ndarray
    intensity: np.ndarray
    total_rows: int
    bad_rows: int


@dataclass(frozen=True)
class WindowFit:
    label: str
    x: np.ndarray
    corrected: np.ndarray
    baseline: np.ndarray
    center: float
    fwhm: float
    height: float
    snr: float
    r2: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class WindowFailure:
    label: str
    reason: str


def _number(params: Mapping[str, JsonValue], key: str) -> float:
    value = params.get(key, DEFAULT_PARAMS[key])
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"param {key} must be a number: {value!r}")
    return float(value)


def _pair(params: Mapping[str, JsonValue], key: str) -> tuple[float, float]:
    value = params.get(key, DEFAULT_PARAMS[key])
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"param {key} must be a list of two numbers: {value!r}")
    low, high = (_number({key: item}, key) for item in value)
    if not low < high:
        raise ValueError(f"param {key} must be increasing: {value!r}")
    return low, high


def read_settings(params: Mapping[str, JsonValue]) -> Settings:
    return Settings(
        primary_window=_pair(params, "primary_window_cm1"),
        reference_window=_pair(params, "reference_window_cm1"),
        min_points=int(_number(params, "min_points")),
        min_window_points=int(_number(params, "min_window_points")),
        min_snr=_number(params, "min_snr"),
        min_r2=_number(params, "min_r2"),
        width_range=_pair(params, "width_range_cm1"),
        max_bad_row_fraction=_number(params, "max_bad_row_fraction"),
    )


def _parse_float(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _read_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    if not path.is_file():
        raise PluginInputError(f"data_path is not a file: {path.name}")
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        raise PluginInputError(f"cannot read {path.name}: {error}") from error
    if not rows:
        raise PluginInputError(f"{path.name} is empty")
    header = [name.strip() for name in rows[0]]
    return header, rows[1:]


def _column_index(header: Sequence[str], name: str) -> int:
    if name not in header:
        raise PluginInputError(f"missing column {name!r}; found {list(header)}")
    return header.index(name)


def read_spectrum(path: Path) -> Spectrum:
    header, rows = _read_rows(path)
    shift_index = _column_index(header, SHIFT_COLUMN)
    intensity_index = _column_index(header, INTENSITY_COLUMN)
    data_rows = [row for row in rows if any(cell.strip() for cell in row)]
    points: list[tuple[float, float]] = []
    for row in data_rows:
        if len(row) <= max(shift_index, intensity_index):
            continue
        shift = _parse_float(row[shift_index])
        intensity = _parse_float(row[intensity_index])
        if shift is not None and intensity is not None:
            points.append((shift, intensity))
    points.sort()
    array = np.array(points, dtype=float).reshape(-1, 2)
    return Spectrum(
        shift=array[:, 0],
        intensity=array[:, 1],
        total_rows=len(data_rows),
        bad_rows=len(data_rows) - len(points),
    )


def lorentzian(x: np.ndarray, height: float, center: float, fwhm: float) -> np.ndarray:
    half_width = fwhm / 2.0
    return height * half_width**2 / ((x - center) ** 2 + half_width**2)


def _baseline(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    edge = max(1, int(round(BASELINE_EDGE_FRACTION * x.size)))
    x_left, y_left = float(np.median(x[:edge])), float(np.median(y[:edge]))
    x_right, y_right = float(np.median(x[-edge:])), float(np.median(y[-edge:]))
    slope = (y_right - y_left) / (x_right - x_left)
    return y_left + slope * (x - x_left)


def _fit_lorentzian(
    x: np.ndarray, y: np.ndarray, window: tuple[float, float]
) -> tuple[float, float, float] | None:
    low, high = window
    span = high - low
    peak_index = int(np.argmax(y))
    initial = (
        max(float(y[peak_index]), np.finfo(float).eps),
        float(x[peak_index]),
        INITIAL_WIDTH_FRACTION * span,
    )
    bounds = ([0.0, low, np.finfo(float).eps], [np.inf, high, 2.0 * span])
    try:
        params, _ = curve_fit(
            lorentzian, x, y, p0=initial, bounds=bounds, max_nfev=MAX_FIT_EVALUATIONS
        )
    except (RuntimeError, ValueError):
        return None
    height, center, fwhm = (float(value) for value in params)
    if not all(math.isfinite(value) for value in (height, center, fwhm)):
        return None
    return height, center, fwhm


def _quality_reasons(
    label: str,
    x: np.ndarray,
    height: float,
    center: float,
    fwhm: float,
    snr: float,
    r2: float,
    settings: Settings,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if snr < settings.min_snr:
        reasons.append(f"{label} snr {snr:.1f} < min_snr {settings.min_snr}")
    if r2 < settings.min_r2:
        reasons.append(f"{label} r2 {r2:.3f} < min_r2 {settings.min_r2}")
    width_low, width_high = settings.width_range
    if not width_low <= fwhm <= width_high:
        reasons.append(
            f"{label} fwhm {fwhm:.1f} outside width_range_cm1 "
            f"[{width_low:g}, {width_high:g}]"
        )
    if center <= x[1] or center >= x[-2]:
        reasons.append(f"{label} center {center:.1f} within one point of window edge")
    if height <= 0.0:
        reasons.append(f"{label} peak height {height:.3g} <= 0")
    return tuple(reasons)


def fit_window(
    spectrum: Spectrum, window: tuple[float, float], label: str, settings: Settings
) -> WindowFit | WindowFailure:
    low, high = window
    inside = (spectrum.shift >= low) & (spectrum.shift <= high)
    x, y = spectrum.shift[inside], spectrum.intensity[inside]
    if x.size < max(settings.min_window_points, 2) or x[0] == x[-1]:
        return WindowFailure(
            label,
            f"{label} points {x.size} < min_window_points "
            f"{settings.min_window_points}",
        )
    baseline = _baseline(x, y)
    corrected = y - baseline
    fit = _fit_lorentzian(x, corrected, window)
    if fit is None:
        return WindowFailure(label, f"{label} lorentzian fit did not converge")
    height, center, fwhm = fit
    residual = corrected - lorentzian(x, height, center, fwhm)
    residual_std = float(np.std(residual))
    snr = height / residual_std if residual_std > 0.0 else math.inf
    total = float(np.sum((corrected - np.mean(corrected)) ** 2))
    r2 = 1.0 - float(np.sum(residual**2)) / total if total > 0.0 else 0.0
    reasons = _quality_reasons(label, x, height, center, fwhm, snr, r2, settings)
    return WindowFit(
        label, x, corrected, baseline, center, fwhm, height, snr, r2, reasons
    )


def spectrum_reasons(spectrum: Spectrum, settings: Settings) -> tuple[str, ...]:
    reasons: list[str] = []
    valid = spectrum.shift.size
    if valid < settings.min_points:
        reasons.append(f"valid rows {valid} < min_points {settings.min_points}")
    if spectrum.total_rows:
        fraction = spectrum.bad_rows / spectrum.total_rows
        if fraction > settings.max_bad_row_fraction:
            reasons.append(
                f"bad rows fraction {fraction:.3f} > max_bad_row_fraction "
                f"{settings.max_bad_row_fraction}"
            )
    return tuple(reasons)


def output_fields(
    primary: WindowFit | WindowFailure, reference: WindowFit | WindowFailure
) -> dict[str, float]:
    """Fields that were fitted; the window reasons already explain any omission."""
    if not isinstance(primary, WindowFit):
        return {}
    fields = {"peak_position": primary.center, "peak_width": primary.fwhm}
    if isinstance(reference, WindowFit) and reference.height > 0.0:
        fields["intensity_ratio"] = primary.height / reference.height
    return fields


def _window_reasons(fit: WindowFit | WindowFailure) -> tuple[str, ...]:
    if isinstance(fit, WindowFailure):
        return (fit.reason,)
    return fit.reasons


def _draw_window(axes: Axes, fit: WindowFit | WindowFailure, title: str) -> None:
    axes.set_title(title)
    axes.set_xlabel("Raman shift (cm$^{-1}$)")
    axes.set_ylabel("Intensity - baseline (a.u.)")
    if not isinstance(fit, WindowFit):
        axes.text(
            0.5,
            0.5,
            fit.reason,
            ha="center",
            va="center",
            wrap=True,
            fontsize="small",
            transform=axes.transAxes,
        )
        return
    model = lorentzian(fit.x, fit.height, fit.center, fit.fwhm)
    axes.plot(fit.x, fit.corrected, ".", markersize=2, label="data")
    axes.plot(fit.x, model, "-", label="Lorentzian fit")
    axes.axvline(fit.center, linestyle="--", linewidth=0.8)
    axes.legend(loc="upper right", fontsize="small")


def write_quicklook(
    path: Path,
    note_name: str,
    spectrum: Spectrum,
    primary: WindowFit | WindowFailure,
    reference: WindowFit | WindowFailure,
) -> None:
    figure = Figure(figsize=PLOT_SIZE_IN, dpi=PLOT_DPI, layout="constrained")
    FigureCanvasAgg(figure)
    grid = figure.add_gridspec(2, 2)
    overview = figure.add_subplot(grid[0, :])
    overview.plot(spectrum.shift, spectrum.intensity, linewidth=0.8)
    overview.set_title(f"{note_name}: Raman spectrum")
    overview.set_xlabel("Raman shift (cm$^{-1}$)")
    overview.set_ylabel("Intensity (a.u.)")
    for fit in (primary, reference):
        if isinstance(fit, WindowFit):
            overview.plot(fit.x, fit.baseline, linewidth=0.8, linestyle=":")
    _draw_window(figure.add_subplot(grid[1, 0]), reference, "Reference window")
    _draw_window(figure.add_subplot(grid[1, 1]), primary, "Primary window")
    figure.savefig(path, format="png", metadata={"Software": None})


class Plugin(BaseAnalysisPlugin):
    def run(self, ctx: AnalysisContext) -> AnalysisResult:
        settings = read_settings(ctx.params)
        spectrum = read_spectrum(ctx.data_path)
        primary = fit_window(
            spectrum, settings.primary_window, "primary window", settings
        )
        reference = fit_window(
            spectrum, settings.reference_window, "reference window", settings
        )
        reasons = (
            spectrum_reasons(spectrum, settings)
            + _window_reasons(primary)
            + _window_reasons(reference)
        )
        write_quicklook(
            ctx.output_dir / PLOT_FILE, ctx.note_name, spectrum, primary, reference
        )
        return AnalysisResult(
            fields=output_fields(primary, reference),
            plots={PLOT_NAME: PLOT_FILE},
            quality="check" if reasons else "ok",
            quality_reasons=reasons,
        )
