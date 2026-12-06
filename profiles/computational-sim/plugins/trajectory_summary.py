"""Trajectory summary plugin for the computational-sim profile (docs 01 7.2, 10).

Input is a UTF-8 CSV time series (BOM allowed, comma separated, header row) with
a time column (``params.time_column``) and at least one numeric observable
column. The column summarised is the note's ``observable`` value, or
``params.observable`` when the note leaves it empty.

Equilibration: discard 0%, 10%, ... up to ``max_discard`` of the frames from the
front; the first cut whose remaining segment has front-half and back-half means
within ``equil_tol`` x the segment's standard deviation marks the equilibration
time. Without such a cut ``equil_time`` is left out, the back half is used for
the other outputs and the quality is ``check``.

Outputs on the production segment: ``obs_mean``, ``obs_std`` (sample standard
deviation), ``obs_drift`` (slope of a straight-line fit x segment duration),
``obs_sem`` (standard error of ``n_blocks`` block means) and ``equil_time``.

The plugin is deterministic: no clock, no randomness, no global plotting state.
"""

import csv
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from backend.plugin_api import (
    AnalysisContext,
    AnalysisResult,
    BaseAnalysisPlugin,
    JsonValue,
    PluginInputError,
)

OBSERVABLE_PROPERTY: Final = "observable"
UNCERTAIN_MARKER: Final = "⟦?⟧"
DISCARD_STEP_FRACTION: Final = 0.1
FRACTION_EPSILON: Final = 1e-9
MIN_SEGMENT_FRAMES: Final = 2
MIN_BLOCKS: Final = 2
SAMPLE_DDOF: Final = 1
PLOT_NAME: Final = "quicklook"
PLOT_FILE: Final = "quicklook.png"
PLOT_SIZE_IN: Final = (8.0, 4.5)
PLOT_DPI: Final = 100

DEFAULT_PARAMS: Final[Mapping[str, JsonValue]] = {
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


@dataclass(frozen=True)
class Settings:
    time_column: str
    observable: str
    min_frames: int
    equil_tol: float
    max_discard: float
    n_blocks: int
    max_drift_sigma: float
    max_rel_sem: float
    max_bad_row_fraction: float


@dataclass(frozen=True)
class Series:
    observable: str
    time: np.ndarray
    values: np.ndarray
    total_rows: int
    bad_rows: int


@dataclass(frozen=True)
class Production:
    """The segment the outputs are computed on and how it was chosen."""

    start_index: int
    equilibrated: bool
    time: np.ndarray
    values: np.ndarray


@dataclass(frozen=True)
class Summary:
    fields: dict[str, float]
    reasons: tuple[str, ...]
    block_edges: tuple[tuple[float, float], ...]
    block_means: tuple[float, ...]


def _number(params: Mapping[str, JsonValue], key: str) -> float:
    value = params.get(key, DEFAULT_PARAMS[key])
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"param {key} must be a number: {value!r}")
    return float(value)


def _text(params: Mapping[str, JsonValue], key: str) -> str:
    value = params.get(key, DEFAULT_PARAMS[key])
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"param {key} must be a non-empty string: {value!r}")
    return value.strip()


def read_settings(params: Mapping[str, JsonValue]) -> Settings:
    n_blocks = int(_number(params, "n_blocks"))
    if n_blocks < MIN_BLOCKS:
        raise ValueError(f"param n_blocks must be at least {MIN_BLOCKS}: {n_blocks}")
    return Settings(
        time_column=_text(params, "time_column"),
        observable=_text(params, "observable"),
        min_frames=int(_number(params, "min_frames")),
        equil_tol=_number(params, "equil_tol"),
        max_discard=_number(params, "max_discard"),
        n_blocks=n_blocks,
        max_drift_sigma=_number(params, "max_drift_sigma"),
        max_rel_sem=_number(params, "max_rel_sem"),
        max_bad_row_fraction=_number(params, "max_bad_row_fraction"),
    )


def choose_observable(properties: Mapping[str, JsonValue], settings: Settings) -> str:
    """The note's observable unless it is empty (01 3.1), else the param default."""
    value = properties.get(OBSERVABLE_PROPERTY)
    if isinstance(value, str) and value.strip() and value.strip() != UNCERTAIN_MARKER:
        return value.strip()
    return settings.observable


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


def read_series(path: Path, time_column: str, observable: str) -> Series:
    header, rows = _read_rows(path)
    time_index = _column_index(header, time_column)
    value_index = _column_index(header, observable)
    data_rows = [row for row in rows if any(cell.strip() for cell in row)]
    points: list[tuple[float, float]] = []
    for row in data_rows:
        if len(row) <= max(time_index, value_index):
            continue
        time = _parse_float(row[time_index])
        value = _parse_float(row[value_index])
        if time is not None and value is not None:
            points.append((time, value))
    array = np.array(points, dtype=float).reshape(-1, 2)
    order = np.argsort(array[:, 0], kind="stable")
    return Series(
        observable=observable,
        time=array[order, 0],
        values=array[order, 1],
        total_rows=len(data_rows),
        bad_rows=len(data_rows) - len(points),
    )


def series_reasons(series: Series, settings: Settings) -> tuple[str, ...]:
    reasons: list[str] = []
    frames = series.values.size
    if frames < settings.min_frames:
        reasons.append(f"valid frames {frames} < min_frames {settings.min_frames}")
    if series.total_rows:
        fraction = series.bad_rows / series.total_rows
        if fraction > settings.max_bad_row_fraction:
            reasons.append(
                f"bad rows fraction {fraction:.3f} > max_bad_row_fraction "
                f"{settings.max_bad_row_fraction}"
            )
    return tuple(reasons)


def discard_fractions(max_discard: float) -> list[float]:
    steps = int(math.floor(max_discard / DISCARD_STEP_FRACTION + FRACTION_EPSILON))
    return [index * DISCARD_STEP_FRACTION for index in range(max(steps, 0) + 1)]


def halves_agree(segment: np.ndarray, equil_tol: float) -> bool:
    if segment.size < MIN_SEGMENT_FRAMES:
        return False
    half = segment.size // 2
    difference = abs(float(np.mean(segment[:half])) - float(np.mean(segment[half:])))
    return difference <= equil_tol * float(np.std(segment, ddof=SAMPLE_DDOF))


def find_production(series: Series, settings: Settings) -> Production:
    frames = series.values.size
    for fraction in discard_fractions(settings.max_discard):
        start = int(round(fraction * frames))
        if halves_agree(series.values[start:], settings.equil_tol):
            return Production(start, True, series.time[start:], series.values[start:])
    start = frames // 2
    return Production(start, False, series.time[start:], series.values[start:])


def segment_drift(time: np.ndarray, values: np.ndarray) -> float | None:
    duration = float(time[-1] - time[0])
    if duration <= 0.0:
        return None
    slope = float(np.polyfit(time, values, 1)[0])
    return slope * duration


def block_split(values: np.ndarray, n_blocks: int) -> list[np.ndarray]:
    return [block for block in np.array_split(values, n_blocks) if block.size]


def summarize(production: Production, settings: Settings) -> Summary:
    """Output fields and quality reasons for the production segment."""
    time, values = production.time, production.values
    if values.size < MIN_SEGMENT_FRAMES:
        return Summary(
            {}, (f"production frames {values.size} < {MIN_SEGMENT_FRAMES}",), (), ()
        )
    reasons: list[str] = []
    mean = float(np.mean(values))
    std = float(np.std(values, ddof=SAMPLE_DDOF))
    fields = {"obs_mean": mean, "obs_std": std}
    if production.equilibrated:
        fields["equil_time"] = float(time[0])
    else:
        reasons.append(
            f"no equilibration point within max_discard {settings.max_discard:g} "
            f"(equil_tol {settings.equil_tol:g})"
        )
    drift = segment_drift(time, values)
    if drift is None:
        reasons.append("production time span is 0")
    else:
        fields["obs_drift"] = drift
        if abs(drift) > settings.max_drift_sigma * std:
            reasons.append(
                f"|drift| {abs(drift):.4g} > max_drift_sigma "
                f"{settings.max_drift_sigma:g} x std {std:.4g}"
            )
    blocks = block_split(values, settings.n_blocks)
    edges = tuple(
        (float(t[0]), float(t[-1])) for t in block_split(time, settings.n_blocks)
    )
    means = tuple(float(np.mean(block)) for block in blocks)
    if len(blocks) < settings.n_blocks:
        reasons.append(
            f"production frames {values.size} < n_blocks {settings.n_blocks}"
        )
    else:
        sem = float(np.std(means, ddof=SAMPLE_DDOF)) / math.sqrt(len(means))
        fields["obs_sem"] = sem
        if sem > settings.max_rel_sem * abs(mean):
            reasons.append(
                f"block sem {sem:.4g} > max_rel_sem {settings.max_rel_sem:g} "
                f"x |mean| {abs(mean):.4g}"
            )
    return Summary(fields, tuple(reasons), edges, means)


def write_quicklook(
    path: Path,
    note_name: str,
    series: Series,
    production: Production,
    summary: Summary,
) -> None:
    figure = Figure(figsize=PLOT_SIZE_IN, dpi=PLOT_DPI, layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.add_subplot()
    axes.set_title(f"{note_name}: {series.observable} convergence")
    axes.set_xlabel("time")
    axes.set_ylabel(series.observable)
    axes.plot(series.time, series.values, linewidth=0.6, label="series")
    if production.equilibrated and production.time.size:
        axes.axvline(
            float(production.time[0]),
            linestyle="--",
            linewidth=0.8,
            color="black",
            label="equilibration",
        )
    for index, ((start, stop), mean) in enumerate(
        zip(summary.block_edges, summary.block_means, strict=True)
    ):
        axes.hlines(
            mean,
            start,
            stop,
            colors="tab:red",
            linewidth=2.0,
            label="block means" if index == 0 else None,
        )
    if "obs_mean" in summary.fields:
        axes.axhline(
            summary.fields["obs_mean"], linestyle=":", linewidth=0.8, label="mean"
        )
    if series.values.size:
        axes.legend(loc="best", fontsize="small")
    figure.savefig(path, format="png", metadata={"Software": None})


class Plugin(BaseAnalysisPlugin):
    def run(self, ctx: AnalysisContext) -> AnalysisResult:
        settings = read_settings(ctx.params)
        observable = choose_observable(ctx.properties, settings)
        series = read_series(ctx.data_path, settings.time_column, observable)
        production = find_production(series, settings)
        summary = summarize(production, settings)
        reasons = series_reasons(series, settings) + summary.reasons
        write_quicklook(
            ctx.output_dir / PLOT_FILE, ctx.note_name, series, production, summary
        )
        return AnalysisResult(
            fields=summary.fields,
            plots={PLOT_NAME: PLOT_FILE},
            quality="check" if reasons else "ok",
            quality_reasons=reasons,
        )
