"""Trajectory summary plugin for the computational-sim profile (docs 01 7.2, 10).

Input is a UTF-8 CSV time series (BOM allowed, comma separated, header row) with
a time column (``params.time_column``) and at least one numeric observable
column. The column summarised is the note's ``observable`` value. When the note
leaves it empty, ``params.observable`` names the column: one name, or an ordered
list of candidates of which the first one in the CSV header is used (a LAMMPS
``energy`` or a GROMACS ``potential_kJmol``). Without any of them the run is an
input error that names the candidates.

Equilibration: discard 0%, 10%, ... up to ``max_discard`` of the frames from the
front; the first cut whose remaining segment has front-half and back-half means
within ``equil_tol`` x the segment's standard deviation marks the equilibration
time. Without such a cut ``equil_time`` is left out, the back half is used for
the other outputs and the quality is ``check``.

Outputs on the production segment: ``obs_mean``, ``obs_std`` (sample standard
deviation), ``obs_drift`` (slope of a straight-line fit x segment duration),
``obs_sem`` (standard error of ``n_blocks`` block means) and ``equil_time``.

Thermodynamic and structural outputs (03 3.4) use the same production segment,
selected by time (frames at or after its first time): ``temperature_mean``,
``pressure_mean``, ``density_mean``, ``rmsd_mean``, ``rg_mean`` (means),
``energy_drift`` (slope of the conserved energy in kJ/mol/ns, time in ps),
``heat_capacity`` (NPT Cp = var(H) / (R T^2) in kJ/mol/K) and ``compressibility``
(kappa_T = var(V) / (kB T <V>) in 1/bar, V in nm^3). Their columns are the
``*_column`` params. An output whose column is absent from the CSV is not
computed: it is left out of the fields and named in the result's
``not_computed``, so the analyzer writes it empty without lowering the quality
(01 7.1, 7.2, 03 3.4). A column that is present is computed from its numeric
rows; when more than ``max_bad_row_fraction`` of its rows inside the production
window are not numeric, the reason ``"<column>: <pct> bad rows"`` is added and
the quality is ``check``.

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

GAS_CONSTANT_KJ_PER_MOL_K: Final = 0.0083144626
BOLTZMANN_J_PER_K: Final = 1.380649e-23
PS_PER_NS: Final = 1000.0
NM3_PER_M3: Final = 1e27
PA_PER_BAR: Final = 1e5
KAPPA_NM3_J_TO_PER_BAR: Final = PA_PER_BAR / NM3_PER_M3
"""var(V)/<V> in nm^3 over kB*T in J gives nm^3/J; x 1e-27 is 1/Pa, x 1e5 is 1/bar."""

MEAN_OUTPUTS: Final = (
    ("temperature_mean", "temperature_column"),
    ("pressure_mean", "pressure_column"),
    ("density_mean", "density_column"),
    ("rmsd_mean", "rmsd_column"),
    ("rg_mean", "rg_column"),
)
DRIFT_OUTPUT: Final = ("energy_drift", "conserved_column")
FLUCTUATION_OUTPUTS: Final = (
    ("heat_capacity", "enthalpy_column"),
    ("compressibility", "volume_column"),
)
TEMPERATURE_PARAM: Final = "temperature_column"
THERMO_OUTPUTS: Final = (
    "temperature_mean",
    "pressure_mean",
    "density_mean",
    "energy_drift",
    "rmsd_mean",
    "rg_mean",
    "heat_capacity",
    "compressibility",
)
"""The order of ``output_fields`` in profile.yaml (03 3.4)."""

DEFAULT_PARAMS: Final[Mapping[str, JsonValue]] = {
    "time_column": "time",
    "observable": ["energy", "potential_kJmol"],
    "min_frames": 100,
    "equil_tol": 0.25,
    "max_discard": 0.5,
    "n_blocks": 5,
    "max_drift_sigma": 1.0,
    "max_rel_sem": 0.02,
    "max_bad_row_fraction": 0.01,
    "temperature_column": "temperature_K",
    "pressure_column": "pressure_bar",
    "density_column": "density_kgm3",
    "volume_column": "volume_nm3",
    "enthalpy_column": "enthalpy_kJmol",
    "conserved_column": "conserved_kJmol",
    "rmsd_column": "rmsd_backbone_nm",
    "rg_column": "rg_nm",
}
COLUMN_PARAMS: Final = (
    "temperature_column",
    "pressure_column",
    "density_column",
    "volume_column",
    "enthalpy_column",
    "conserved_column",
    "rmsd_column",
    "rg_column",
)


@dataclass(frozen=True)
class Settings:
    time_column: str
    observables: tuple[str, ...]  # candidate columns for an empty note observable
    min_frames: int
    equil_tol: float
    max_discard: float
    n_blocks: int
    max_drift_sigma: float
    max_rel_sem: float
    max_bad_row_fraction: float
    columns: Mapping[str, str]  # ``*_column`` param -> CSV column name


@dataclass(frozen=True)
class Table:
    header: list[str]
    rows: list[list[str]]  # data rows; blank rows already dropped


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


@dataclass(frozen=True)
class ThermoSummary:
    fields: dict[str, float]
    absent: tuple[str, ...]  # outputs not computed because a column is missing
    reasons: tuple[str, ...] = ()  # columns with too many bad rows in production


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


def _names(params: Mapping[str, JsonValue], key: str) -> tuple[str, ...]:
    """One non-empty column name or a non-empty list of them, as a tuple."""
    value = params.get(key, DEFAULT_PARAMS[key])
    items = value if isinstance(value, list | tuple) else [value]
    if not items or not all(isinstance(item, str) and item.strip() for item in items):
        raise ValueError(
            f"param {key} must be a non-empty string or list of them: {value!r}"
        )
    return tuple(dict.fromkeys(item.strip() for item in items))


def read_settings(params: Mapping[str, JsonValue]) -> Settings:
    n_blocks = int(_number(params, "n_blocks"))
    if n_blocks < MIN_BLOCKS:
        raise ValueError(f"param n_blocks must be at least {MIN_BLOCKS}: {n_blocks}")
    return Settings(
        time_column=_text(params, "time_column"),
        observables=_names(params, "observable"),
        min_frames=int(_number(params, "min_frames")),
        equil_tol=_number(params, "equil_tol"),
        max_discard=_number(params, "max_discard"),
        n_blocks=n_blocks,
        max_drift_sigma=_number(params, "max_drift_sigma"),
        max_rel_sem=_number(params, "max_rel_sem"),
        max_bad_row_fraction=_number(params, "max_bad_row_fraction"),
        columns={key: _text(params, key) for key in COLUMN_PARAMS},
    )


def choose_observable(
    properties: Mapping[str, JsonValue], settings: Settings, header: Sequence[str]
) -> str:
    """The note's observable unless it is empty (01 3.1), else a param candidate.

    The candidate is the first of ``settings.observables`` in ``header``; when
    none is there the run is an input error naming every candidate.
    """
    value = properties.get(OBSERVABLE_PROPERTY)
    if isinstance(value, str) and value.strip() and value.strip() != UNCERTAIN_MARKER:
        return value.strip()
    for candidate in settings.observables:
        if candidate in header:
            return candidate
    names = " or ".join(repr(name) for name in settings.observables)
    raise PluginInputError(f"missing column {names}; found {list(header)}")


def _parse_float(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def read_table(path: Path) -> Table:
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
    data_rows = [row for row in rows[1:] if any(cell.strip() for cell in row)]
    return Table(header, data_rows)


def _column_index(header: Sequence[str], name: str) -> int:
    if name not in header:
        raise PluginInputError(f"missing column {name!r}; found {list(header)}")
    return header.index(name)


def _points(
    rows: Sequence[Sequence[str]], time_index: int, value_index: int
) -> np.ndarray:
    """Finite (time, value) pairs sorted by time; shape (n, 2)."""
    points: list[tuple[float, float]] = []
    for row in rows:
        if len(row) <= max(time_index, value_index):
            continue
        time = _parse_float(row[time_index])
        value = _parse_float(row[value_index])
        if time is not None and value is not None:
            points.append((time, value))
    array = np.array(points, dtype=float).reshape(-1, 2)
    return array[np.argsort(array[:, 0], kind="stable")]


def series_from_table(table: Table, time_column: str, observable: str) -> Series:
    time_index = _column_index(table.header, time_column)
    value_index = _column_index(table.header, observable)
    array = _points(table.rows, time_index, value_index)
    return Series(
        observable=observable,
        time=array[:, 0],
        values=array[:, 1],
        total_rows=len(table.rows),
        bad_rows=len(table.rows) - array.shape[0],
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


def column_segment(
    table: Table, time_column: str, column: str, start_time: float
) -> tuple[np.ndarray, np.ndarray] | None:
    """Finite (time, values) of ``column`` from ``start_time``; ``None`` if absent."""
    if column not in table.header:
        return None
    array = _points(
        table.rows, table.header.index(time_column), table.header.index(column)
    )
    kept = array[array[:, 0] >= start_time]
    return kept[:, 0], kept[:, 1]


def bad_row_fraction(
    table: Table, time_column: str, column: str, start_time: float
) -> float | None:
    """Share of the rows from ``start_time`` whose ``column`` is not a finite number.

    A row is in the window when its time is a finite number at or after
    ``start_time``; ``None`` when no row is (or the column is absent).
    """
    if column not in table.header:
        return None
    time_index = table.header.index(time_column)
    value_index = table.header.index(column)
    in_window = bad = 0
    for row in table.rows:
        time = _parse_float(row[time_index]) if len(row) > time_index else None
        if time is None or time < start_time:
            continue
        in_window += 1
        if len(row) <= value_index or _parse_float(row[value_index]) is None:
            bad += 1
    return bad / in_window if in_window else None


def bad_row_reasons(
    table: Table, settings: Settings, start_time: float
) -> tuple[str, ...]:
    """Quality reasons for present thermo columns over ``max_bad_row_fraction``."""
    reasons: list[str] = []
    for column in dict.fromkeys(settings.columns[param] for param in COLUMN_PARAMS):
        fraction = bad_row_fraction(table, settings.time_column, column, start_time)
        if fraction is not None and fraction > settings.max_bad_row_fraction:
            reasons.append(f"{column}: {fraction:.1%} bad rows")
    return tuple(reasons)


def mean_or_none(values: np.ndarray) -> float | None:
    return float(np.mean(values)) if values.size else None


def sample_variance(values: np.ndarray) -> float | None:
    if values.size < MIN_SEGMENT_FRAMES:
        return None
    return float(np.var(values, ddof=SAMPLE_DDOF))


def drift_per_ns(time_ps: np.ndarray, values: np.ndarray) -> float | None:
    """Least-squares slope of ``values`` against time in ps, per ns."""
    if values.size < MIN_SEGMENT_FRAMES or float(time_ps[-1] - time_ps[0]) <= 0.0:
        return None
    return float(np.polyfit(time_ps, values, 1)[0]) * PS_PER_NS


def heat_capacity(enthalpy_variance: float, temperature: float) -> float | None:
    """NPT Cp = var(H) / (R T^2) in kJ/mol/K for H in kJ/mol and T in K."""
    if temperature <= 0.0:
        return None
    return enthalpy_variance / (GAS_CONSTANT_KJ_PER_MOL_K * temperature**2)


def compressibility(
    volume_variance: float, volume_mean: float, temperature: float
) -> float | None:
    """Isothermal kappa_T = var(V) / (kB T <V>) in 1/bar for V in nm^3, T in K."""
    if temperature <= 0.0 or volume_mean <= 0.0:
        return None
    kt_joule = BOLTZMANN_J_PER_K * temperature
    return volume_variance / (kt_joule * volume_mean) * KAPPA_NM3_J_TO_PER_BAR


def absent_outputs(
    header: Sequence[str], columns: Mapping[str, str]
) -> tuple[str, ...]:
    """Thermo outputs that cannot be computed because a column they read is absent."""
    needs = {name: (param,) for name, param in (*MEAN_OUTPUTS, DRIFT_OUTPUT)}
    needs |= {name: (param, TEMPERATURE_PARAM) for name, param in FLUCTUATION_OUTPUTS}
    return tuple(
        name
        for name in THERMO_OUTPUTS
        if any(columns[param] not in header for param in needs[name])
    )


def thermo_summary(
    table: Table, production: Production, settings: Settings
) -> ThermoSummary:
    """The eight NPT/structure outputs on the production segment (03 3.4).

    An output is listed in ``absent`` when one of its columns is not in the
    header; it is left out of ``fields`` when it is absent or has no value.
    ``reasons`` names the present columns with too many bad production rows.
    """
    columns = settings.columns
    absent = absent_outputs(table.header, columns)
    if not production.time.size:
        return ThermoSummary({}, absent)
    start = float(production.time[0])

    def segment(param: str) -> tuple[np.ndarray, np.ndarray] | None:
        return column_segment(table, settings.time_column, columns[param], start)

    values: dict[str, float | None] = {}
    for name, param in MEAN_OUTPUTS:
        part = segment(param)
        values[name] = None if part is None else mean_or_none(part[1])
    conserved = segment(DRIFT_OUTPUT[1])
    values[DRIFT_OUTPUT[0]] = None if conserved is None else drift_per_ns(*conserved)
    temperature = values["temperature_mean"]
    enthalpy = segment("enthalpy_column")
    if enthalpy is not None and temperature is not None:
        variance = sample_variance(enthalpy[1])
        values["heat_capacity"] = (
            None if variance is None else heat_capacity(variance, temperature)
        )
    volume = segment("volume_column")
    if volume is not None and temperature is not None:
        variance = sample_variance(volume[1])
        volume_mean = mean_or_none(volume[1])
        values["compressibility"] = (
            None
            if variance is None or volume_mean is None
            else compressibility(variance, volume_mean, temperature)
        )
    fields = {
        name: value
        for name, value in values.items()
        if value is not None and math.isfinite(value)
    }
    return ThermoSummary(fields, absent, bad_row_reasons(table, settings, start))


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
        table = read_table(ctx.data_path)
        observable = choose_observable(ctx.properties, settings, table.header)
        series = series_from_table(table, settings.time_column, observable)
        production = find_production(series, settings)
        summary = summarize(production, settings)
        thermo = thermo_summary(table, production, settings)
        reasons = series_reasons(series, settings) + summary.reasons + thermo.reasons
        write_quicklook(
            ctx.output_dir / PLOT_FILE, ctx.note_name, series, production, summary
        )
        return AnalysisResult(
            fields={**summary.fields, **thermo.fields},
            plots={PLOT_NAME: PLOT_FILE},
            quality="check" if reasons else "ok",
            quality_reasons=reasons,
            not_computed=thermo.absent,
        )
