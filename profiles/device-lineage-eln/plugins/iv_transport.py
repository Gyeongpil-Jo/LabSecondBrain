"""IV transport analysis plugin for the device-lineage-eln profile (docs 01 7.2, 9.5).

Input is a UTF-8 CSV (BOM allowed, comma separated, header row) with the columns
``current_A`` and ``voltage_V`` and an optional ``gate_V``; other columns are
ignored. With ``gate_V`` every gate value is one curve, and the values of the
curve with the largest ``Ic`` are recorded.

Per curve, points are ordered by current:

- ``Ic`` is the current of the last positive-current point before ``|V|`` first
  exceeds ``v_threshold_V``. Without such a crossing (or when the first point
  already exceeds it) ``Ic`` and ``IcRn`` are left out.
- ``Rn`` is the slope of a straight line fitted to the points whose ``|I|`` is at
  least ``1 - normal_fit_fraction`` of the largest ``|I|``.
- ``IcRn`` is their product.

Units: ``Ic`` in uA, ``Rn`` in ohm, ``IcRn`` in uV. The plugin is deterministic:
no clock, no randomness, no global plotting state.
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

from backend.plugin_api import (
    AnalysisContext,
    AnalysisResult,
    BaseAnalysisPlugin,
    JsonValue,
    PluginInputError,
)

CURRENT_COLUMN: Final = "current_A"
VOLTAGE_COLUMN: Final = "voltage_V"
GATE_COLUMN: Final = "gate_V"
MICRO: Final = 1.0e6
MIN_LINE_POINTS: Final = 2
PLOT_NAME: Final = "quicklook"
PLOT_FILE: Final = "quicklook.png"
PLOT_SIZE_IN: Final = (10.0, 4.5)
PLOT_DPI: Final = 100

DEFAULT_PARAMS: Final[Mapping[str, JsonValue]] = {
    "v_threshold_V": 5.0e-6,
    "normal_fit_fraction": 0.2,
    "min_points": 50,
    "min_fit_points": 5,
    "min_r2": 0.98,
    "max_ic_fraction": 0.8,
    "max_bad_row_fraction": 0.01,
}


@dataclass(frozen=True)
class Settings:
    v_threshold: float
    normal_fit_fraction: float
    min_points: int
    min_fit_points: int
    min_r2: float
    max_ic_fraction: float
    max_bad_row_fraction: float


@dataclass(frozen=True)
class Curve:
    gate: float | None
    current: np.ndarray
    voltage: np.ndarray

    @property
    def label(self) -> str:
        return "curve" if self.gate is None else f"gate_V={self.gate:g}"


@dataclass(frozen=True)
class Sweep:
    curves: tuple[Curve, ...]
    total_rows: int
    bad_rows: int


@dataclass(frozen=True)
class LineFit:
    slope: float
    intercept: float
    r2: float
    points: int


@dataclass(frozen=True)
class CurveResult:
    curve: Curve
    critical_current: float | None
    normal_fit: LineFit | None
    reasons: tuple[str, ...]


def _number(params: Mapping[str, JsonValue], key: str) -> float:
    value = params.get(key, DEFAULT_PARAMS[key])
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"param {key} must be a number: {value!r}")
    return float(value)


def read_settings(params: Mapping[str, JsonValue]) -> Settings:
    return Settings(
        v_threshold=_number(params, "v_threshold_V"),
        normal_fit_fraction=_number(params, "normal_fit_fraction"),
        min_points=int(_number(params, "min_points")),
        min_fit_points=int(_number(params, "min_fit_points")),
        min_r2=_number(params, "min_r2"),
        max_ic_fraction=_number(params, "max_ic_fraction"),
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


def _parse_row(row: Sequence[str], indexes: Sequence[int]) -> tuple[float, ...] | None:
    if len(row) <= max(indexes):
        return None
    values = tuple(_parse_float(row[index]) for index in indexes)
    if any(value is None for value in values):
        return None
    return tuple(value for value in values if value is not None)


def _build_curve(gate: float | None, points: list[tuple[float, float]]) -> Curve:
    array = np.array(sorted(points), dtype=float).reshape(-1, 2)
    return Curve(gate=gate, current=array[:, 0], voltage=array[:, 1])


def read_sweep(path: Path) -> Sweep:
    header, rows = _read_rows(path)
    indexes = [
        _column_index(header, CURRENT_COLUMN),
        _column_index(header, VOLTAGE_COLUMN),
    ]
    has_gate = GATE_COLUMN in header
    if has_gate:
        indexes.append(header.index(GATE_COLUMN))
    data_rows = [row for row in rows if any(cell.strip() for cell in row)]
    groups: dict[float | None, list[tuple[float, float]]] = {}
    good_rows = 0
    for row in data_rows:
        values = _parse_row(row, indexes)
        if values is None:
            continue
        good_rows += 1
        gate = values[2] if has_gate else None
        groups.setdefault(gate, []).append((values[0], values[1]))
    ordered_gates = sorted(groups, key=lambda gate: -math.inf if gate is None else gate)
    curves = tuple(_build_curve(gate, groups[gate]) for gate in ordered_gates)
    if not curves:
        curves = (_build_curve(None, []),)
    return Sweep(
        curves=curves, total_rows=len(data_rows), bad_rows=len(data_rows) - good_rows
    )


def critical_current(
    curve: Curve, settings: Settings
) -> tuple[float | None, tuple[str, ...]]:
    """Return Ic in amperes, or None with the reason it is undefined."""
    positive = curve.current >= 0.0
    current, voltage = curve.current[positive], curve.voltage[positive]
    above = np.flatnonzero(np.abs(voltage) > settings.v_threshold)
    label = curve.label
    if above.size == 0:
        return None, (
            f"{label} no point with |V| above v_threshold_V {settings.v_threshold:g}",
        )
    first = int(above[0])
    if first == 0:
        return None, (
            f"{label} first point already above v_threshold_V "
            f"{settings.v_threshold:g}",
        )
    return float(current[first - 1]), ()


def fit_normal_branch(curve: Curve, settings: Settings) -> LineFit | None:
    if curve.current.size == 0:
        return None
    magnitude = np.abs(curve.current)
    selected = magnitude >= (1.0 - settings.normal_fit_fraction) * magnitude.max()
    x, y = curve.current[selected], curve.voltage[selected]
    if x.size < MIN_LINE_POINTS or np.ptp(x) == 0.0:
        return None
    slope, intercept = (float(value) for value in np.polyfit(x, y, 1))
    residual = y - (slope * x + intercept)
    total = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - float(np.sum(residual**2)) / total if total > 0.0 else 0.0
    return LineFit(slope=slope, intercept=intercept, r2=r2, points=int(x.size))


def _ic_fraction_reasons(
    curve: Curve, ic: float | None, settings: Settings
) -> tuple[str, ...]:
    if ic is None or curve.current.size == 0:
        return ()
    max_current = float(curve.current.max())
    if max_current > 0.0 and ic <= settings.max_ic_fraction * max_current:
        return ()
    return (
        f"{curve.label} Ic {ic * MICRO:.3g} uA > max_ic_fraction "
        f"{settings.max_ic_fraction} of max current {max_current * MICRO:.3g} uA",
    )


def _fit_reasons(
    curve: Curve, fit: LineFit | None, settings: Settings
) -> tuple[str, ...]:
    label = curve.label
    points = 0 if fit is None else fit.points
    if fit is None or points < settings.min_fit_points:
        return (
            f"{label} normal-branch points {points} < min_fit_points "
            f"{settings.min_fit_points}",
        )
    reasons: list[str] = []
    if fit.r2 < settings.min_r2:
        reasons.append(f"{label} r2 {fit.r2:.3f} < min_r2 {settings.min_r2}")
    if fit.slope <= 0.0:
        reasons.append(f"{label} Rn {fit.slope:.3g} ohm <= 0")
    return tuple(reasons)


def analyse_curve(curve: Curve, settings: Settings) -> CurveResult:
    reasons: list[str] = []
    if curve.current.size < settings.min_points:
        reasons.append(
            f"{curve.label} valid rows {curve.current.size} < min_points "
            f"{settings.min_points}"
        )
    ic, ic_reasons = critical_current(curve, settings)
    fit = fit_normal_branch(curve, settings)
    reasons.extend(ic_reasons)
    reasons.extend(_ic_fraction_reasons(curve, ic, settings))
    reasons.extend(_fit_reasons(curve, fit, settings))
    usable_fit = (
        fit if fit is not None and fit.points >= settings.min_fit_points else None
    )
    return CurveResult(curve, ic, usable_fit, tuple(reasons))


def select_curve(results: Sequence[CurveResult]) -> CurveResult:
    """The curve with the largest Ic; the first curve when none has an Ic."""
    with_ic = [result for result in results if result.critical_current is not None]
    if not with_ic:
        return results[0]
    return max(with_ic, key=lambda result: result.critical_current or 0.0)


def bad_row_reasons(sweep: Sweep, settings: Settings) -> tuple[str, ...]:
    if not sweep.total_rows:
        return ()
    fraction = sweep.bad_rows / sweep.total_rows
    if fraction <= settings.max_bad_row_fraction:
        return ()
    return (
        f"bad rows fraction {fraction:.3f} > max_bad_row_fraction "
        f"{settings.max_bad_row_fraction}",
    )


def output_fields(result: CurveResult) -> dict[str, float]:
    """Fields that could be computed; the reasons already explain any omission."""
    fields: dict[str, float] = {}
    ic = result.critical_current
    if ic is not None:
        fields["Ic"] = ic * MICRO
    if result.normal_fit is not None:
        fields["Rn"] = result.normal_fit.slope
    if ic is not None and result.normal_fit is not None:
        fields["IcRn"] = ic * result.normal_fit.slope * MICRO
    return fields


def _draw_curves(axes: Axes, results: Sequence[CurveResult], title: str) -> None:
    axes.set_title(title)
    axes.set_xlabel("Current (uA)")
    axes.set_ylabel("Voltage (uV)")
    for result in results:
        curve = result.curve
        axes.plot(
            curve.current * MICRO,
            curve.voltage * MICRO,
            linewidth=0.8,
            label=curve.label,
        )
    if len(results) > 1:
        axes.legend(loc="upper left", fontsize="small")


def _draw_selected(axes: Axes, result: CurveResult, settings: Settings) -> None:
    curve = result.curve
    axes.set_title(f"Selected {curve.label}")
    axes.set_xlabel("Current (uA)")
    axes.set_ylabel("Voltage (uV)")
    axes.plot(curve.current * MICRO, curve.voltage * MICRO, ".", markersize=2)
    threshold_uv = settings.v_threshold * MICRO
    axes.axhline(threshold_uv, linestyle=":", linewidth=0.8)
    axes.axhline(-threshold_uv, linestyle=":", linewidth=0.8)
    if result.critical_current is not None:
        axes.axvline(
            result.critical_current * MICRO,
            linestyle="--",
            linewidth=0.8,
            label="Ic",
        )
    fit = result.normal_fit
    if fit is not None and curve.current.size:
        x = np.array([curve.current.min(), curve.current.max()])
        axes.plot(
            x * MICRO,
            (fit.slope * x + fit.intercept) * MICRO,
            "-",
            linewidth=0.8,
            label="normal-branch fit",
        )
    if result.critical_current is not None or fit is not None:
        axes.legend(loc="upper left", fontsize="small")


def write_quicklook(
    path: Path,
    note_name: str,
    results: Sequence[CurveResult],
    selected: CurveResult,
    settings: Settings,
) -> None:
    figure = Figure(figsize=PLOT_SIZE_IN, dpi=PLOT_DPI, layout="constrained")
    FigureCanvasAgg(figure)
    overview, detail = figure.subplots(1, 2)
    _draw_curves(overview, results, f"{note_name}: IV curves")
    _draw_selected(detail, selected, settings)
    figure.savefig(path, format="png", metadata={"Software": None})


class Plugin(BaseAnalysisPlugin):
    def run(self, ctx: AnalysisContext) -> AnalysisResult:
        settings = read_settings(ctx.params)
        sweep = read_sweep(ctx.data_path)
        results = [analyse_curve(curve, settings) for curve in sweep.curves]
        selected = select_curve(results)
        reasons = bad_row_reasons(sweep, settings) + selected.reasons
        write_quicklook(
            ctx.output_dir / PLOT_FILE, ctx.note_name, results, selected, settings
        )
        return AnalysisResult(
            fields=output_fields(selected),
            plots={PLOT_NAME: PLOT_FILE},
            quality="check" if reasons else "ok",
            quality_reasons=reasons,
        )
