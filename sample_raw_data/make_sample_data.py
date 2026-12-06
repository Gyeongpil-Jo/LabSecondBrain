"""Write the sample raw-data files that the seed notes in sample_vault/ point to.

Every file is generated from its own fixed seed, so running the script again
rewrites byte-identical files and adding a family never changes existing ones.
One function per data family; main() writes them all (docs 07 6.3).

Usage: .venv/bin/python sample_raw_data/make_sample_data.py
"""

import csv
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np

RAW_ROOT: Final = Path(__file__).resolve().parent

RAMAN_SHIFT_START_CM1: Final = 1200.0
RAMAN_SHIFT_STOP_CM1: Final = 3000.0
RAMAN_SHIFT_STEP_CM1: Final = 1.0
RAMAN_COLUMNS: Final = ("raman_shift_cm1", "intensity")

PL_WAVELENGTH_START_NM: Final = 550.0
PL_WAVELENGTH_STOP_NM: Final = 850.0
PL_WAVELENGTH_STEP_NM: Final = 0.5
PL_COLUMNS: Final = ("wavelength_nm", "intensity")


@dataclass(frozen=True)
class Peak:
    center: float
    fwhm: float
    height: float


@dataclass(frozen=True)
class RamanSpectrumSpec:
    file_name: str
    seed: int
    peaks: tuple[Peak, ...]
    background_offset: float
    background_slope: float
    noise_sigma: float


# Twisted bilayer graphene near the magic angle has a broadened 2D band; the
# Bernal bilayer reference and the monolayer practice flake are narrower.
RAMAN_SPECTRA: Final = (
    RamanSpectrumSpec(
        file_name="Raman-261006-01.csv",
        seed=261006_01,
        peaks=(
            Peak(1350.0, 30.0, 18.0),
            Peak(1582.0, 16.0, 420.0),
            Peak(2689.0, 46.0, 610.0),
        ),
        background_offset=150.0,
        background_slope=0.012,
        noise_sigma=3.0,
    ),
    RamanSpectrumSpec(
        file_name="Raman-261007-01.csv",
        seed=261007_01,
        peaks=(
            Peak(1350.0, 30.0, 12.0),
            Peak(1581.5, 15.0, 380.0),
            Peak(2687.0, 42.0, 640.0),
        ),
        background_offset=140.0,
        background_slope=0.010,
        noise_sigma=3.0,
    ),
    RamanSpectrumSpec(
        file_name="Raman-261007-02.csv",
        seed=261007_02,
        peaks=(Peak(1582.5, 14.0, 520.0), Peak(2692.0, 52.0, 470.0)),
        background_offset=160.0,
        background_slope=0.015,
        noise_sigma=3.0,
    ),
    RamanSpectrumSpec(
        file_name="practice.csv",
        seed=1_000_001,
        peaks=(Peak(1582.0, 13.0, 300.0), Peak(2679.0, 28.0, 900.0)),
        background_offset=120.0,
        background_slope=0.008,
        noise_sigma=2.5,
    ),
)

PL_SEED: Final = 261008_01
PL_FILE_NAME: Final = "PL-261008-01.csv"
PL_BACKGROUND_PEAK: Final = Peak(620.0, 160.0, 35.0)
PL_BACKGROUND_OFFSET: Final = 40.0
PL_NOISE_SIGMA: Final = 1.5


def lorentzian(x: np.ndarray, peak: Peak) -> np.ndarray:
    half_width = peak.fwhm / 2.0
    return peak.height * half_width**2 / ((x - peak.center) ** 2 + half_width**2)


def _axis(start: float, stop: float, step: float) -> np.ndarray:
    count = int(round((stop - start) / step)) + 1
    return start + step * np.arange(count)


def write_csv(
    path: Path, columns: Sequence[str], rows: Sequence[tuple[str, str]]
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)
    return path


def raman_rows(spec: RamanSpectrumSpec) -> list[tuple[str, str]]:
    shift = _axis(RAMAN_SHIFT_START_CM1, RAMAN_SHIFT_STOP_CM1, RAMAN_SHIFT_STEP_CM1)
    intensity = spec.background_offset + spec.background_slope * (
        shift - RAMAN_SHIFT_START_CM1
    )
    for peak in spec.peaks:
        intensity = intensity + lorentzian(shift, peak)
    rng = np.random.default_rng(spec.seed)
    intensity = intensity + rng.normal(0.0, spec.noise_sigma, shift.size)
    return [(f"{x:.1f}", f"{y:.2f}") for x, y in zip(shift, intensity, strict=True)]


def write_raman_family(raw_root: Path) -> list[Path]:
    return [
        write_csv(raw_root / "raman" / spec.file_name, RAMAN_COLUMNS, raman_rows(spec))
        for spec in RAMAN_SPECTRA
    ]


def pl_rows() -> list[tuple[str, str]]:
    wavelength = _axis(
        PL_WAVELENGTH_START_NM, PL_WAVELENGTH_STOP_NM, PL_WAVELENGTH_STEP_NM
    )
    intensity = PL_BACKGROUND_OFFSET + lorentzian(wavelength, PL_BACKGROUND_PEAK)
    rng = np.random.default_rng(PL_SEED)
    intensity = intensity + rng.normal(0.0, PL_NOISE_SIGMA, wavelength.size)
    return [
        (f"{x:.1f}", f"{y:.2f}") for x, y in zip(wavelength, intensity, strict=True)
    ]


def write_pl_family(raw_root: Path) -> list[Path]:
    return [write_csv(raw_root / "pl" / PL_FILE_NAME, PL_COLUMNS, pl_rows())]


SIM_COLUMNS: Final = ("time", "energy", "temperature")
SIM_TIME_STEP_PS: Final = 1.0
SIM_FRAMES: Final = 1001
SIM_TARGET_TEMPERATURE_K: Final = 300.0
SIM_TEMPERATURE_DIP_K: Final = 15.0
SIM_TEMPERATURE_TAU_PS: Final = 5.0
SIM_TEMPERATURE_NOISE_K: Final = 4.0


@dataclass(frozen=True)
class SimTrajectorySpec:
    file_name: str
    seed: int
    energy_plateau: float
    relax_amplitude: float
    relax_tau_ps: float
    energy_noise_sigma: float
    noise_correlation: float


# Two NVT replicas of the same small water box: the potential energy relaxes
# from the minimised start within a few tens of ps and then fluctuates.
SIM_TRAJECTORIES: Final = (
    SimTrajectorySpec(
        file_name="SIM-261101-01.csv",
        seed=261101_01,
        energy_plateau=-8962.0,
        relax_amplitude=640.0,
        relax_tau_ps=18.0,
        energy_noise_sigma=42.0,
        noise_correlation=0.3,
    ),
    SimTrajectorySpec(
        file_name="SIM-261102-01.csv",
        seed=261102_01,
        energy_plateau=-8958.0,
        relax_amplitude=580.0,
        relax_tau_ps=22.0,
        energy_noise_sigma=44.0,
        noise_correlation=0.3,
    ),
)


def _correlated_noise(
    rng: np.random.Generator, sigma: float, correlation: float, size: int
) -> np.ndarray:
    """AR(1) noise with stationary standard deviation ``sigma``."""
    innovations = rng.normal(0.0, sigma * np.sqrt(1.0 - correlation**2), size)
    noise = np.empty(size)
    noise[0] = rng.normal(0.0, sigma)
    for index in range(1, size):
        noise[index] = correlation * noise[index - 1] + innovations[index]
    return noise


def sim_rows(spec: SimTrajectorySpec) -> list[tuple[str, str, str]]:
    time = SIM_TIME_STEP_PS * np.arange(SIM_FRAMES)
    rng = np.random.default_rng(spec.seed)
    energy = (
        spec.energy_plateau
        + spec.relax_amplitude * np.exp(-time / spec.relax_tau_ps)
        + _correlated_noise(
            rng, spec.energy_noise_sigma, spec.noise_correlation, SIM_FRAMES
        )
    )
    temperature = (
        SIM_TARGET_TEMPERATURE_K
        - SIM_TEMPERATURE_DIP_K * np.exp(-time / SIM_TEMPERATURE_TAU_PS)
        + rng.normal(0.0, SIM_TEMPERATURE_NOISE_K, SIM_FRAMES)
    )
    return [
        (f"{t:.1f}", f"{e:.2f}", f"{k:.2f}")
        for t, e, k in zip(time, energy, temperature, strict=True)
    ]


def write_sim_family(raw_root: Path) -> list[Path]:
    paths: list[Path] = []
    for spec in SIM_TRAJECTORIES:
        path = raw_root / "sim" / spec.file_name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(SIM_COLUMNS)
            writer.writerows(sim_rows(spec))
        paths.append(path)
    return paths


IV_GATE_COLUMNS: Final = ("gate_V", "current_A", "voltage_V")
IV_COLUMNS: Final = ("current_A", "voltage_V")
FRAUNHOFER_COLUMNS: Final = ("field_mT", "critical_current_A")
IV_POINTS_PER_CURVE: Final = 401
IV_VOLTAGE_NOISE_V: Final = 0.4e-6
PLANCK_J_S: Final = 6.62607015e-34
ELEMENTARY_CHARGE_C: Final = 1.602176634e-19


@dataclass(frozen=True)
class JunctionCurve:
    gate_V: float
    critical_current_A: float
    normal_resistance_ohm: float


@dataclass(frozen=True)
class GateSweepSpec:
    file_name: str
    seed: int
    sweep_max_A: float
    curves: tuple[JunctionCurve, ...]


# Graphene Josephson junctions: Ic grows and Rn falls as the gate dopes the
# channel. The short junction G-JJ-003 carries more supercurrent than G-SQ-001.
IV_GATE_SWEEPS: Final = (
    GateSweepSpec(
        file_name="2026-10-26_R01_G-JJ-003_gate_sweep.csv",
        seed=261026_01,
        sweep_max_A=6.4e-6,
        curves=(
            JunctionCurve(-20.0, 0.62e-6, 182.0),
            JunctionCurve(-10.0, 0.95e-6, 141.0),
            JunctionCurve(0.0, 1.18e-6, 118.0),
            JunctionCurve(10.0, 1.41e-6, 104.0),
            JunctionCurve(20.0, 1.58e-6, 96.0),
        ),
    ),
    GateSweepSpec(
        file_name="2026-11-03_R01_G-SQ-001_gate_sweep.csv",
        seed=261103_01,
        sweep_max_A=3.2e-6,
        curves=(
            JunctionCurve(-20.0, 0.31e-6, 265.0),
            JunctionCurve(-10.0, 0.47e-6, 214.0),
            JunctionCurve(0.0, 0.58e-6, 188.0),
            JunctionCurve(10.0, 0.69e-6, 171.0),
            JunctionCurve(20.0, 0.76e-6, 160.0),
        ),
    ),
)

FRAUNHOFER_FILE_NAME: Final = "2026-10-26_R02_G-JJ-003_fraunhofer.csv"
FRAUNHOFER_SEED: Final = 261026_02
FRAUNHOFER_FIELD_MAX_MT: Final = 3.0
FRAUNHOFER_FIELD_STEP_MT: Final = 0.025
FRAUNHOFER_PERIOD_MT: Final = 0.85
FRAUNHOFER_OFFSET_MT: Final = 0.04
FRAUNHOFER_IC0_A: Final = 1.41e-6
FRAUNHOFER_NOISE_A: Final = 0.01e-6

SHAPIRO_FILE_NAME: Final = "2026-10-28_R01_G-SQ-001_shapiro.csv"
SHAPIRO_SEED: Final = 261028_01
SHAPIRO_FREQUENCY_HZ: Final = 6.0e9
SHAPIRO_JUNCTION: Final = JunctionCurve(0.0, 0.58e-6, 188.0)
SHAPIRO_SWEEP_MAX_A: Final = 3.2e-6
SHAPIRO_NOISE_V: Final = 0.2e-6


def rsj_voltage(current: np.ndarray, junction: JunctionCurve) -> np.ndarray:
    """Resistively shunted junction: V = Rn sign(I) sqrt(I^2 - Ic^2) above Ic."""
    excess = np.clip(current**2 - junction.critical_current_A**2, 0.0, None)
    return junction.normal_resistance_ohm * np.sign(current) * np.sqrt(excess)


def gate_sweep_rows(spec: GateSweepSpec) -> list[tuple[str, str, str]]:
    current = np.linspace(-spec.sweep_max_A, spec.sweep_max_A, IV_POINTS_PER_CURVE)
    rng = np.random.default_rng(spec.seed)
    rows: list[tuple[str, str, str]] = []
    for junction in spec.curves:
        voltage = rsj_voltage(current, junction) + rng.normal(
            0.0, IV_VOLTAGE_NOISE_V, current.size
        )
        rows.extend(
            (f"{junction.gate_V:.1f}", f"{i:.6e}", f"{v:.6e}")
            for i, v in zip(current, voltage, strict=True)
        )
    return rows


def fraunhofer_rows() -> list[tuple[str, str]]:
    field = _axis(
        -FRAUNHOFER_FIELD_MAX_MT, FRAUNHOFER_FIELD_MAX_MT, FRAUNHOFER_FIELD_STEP_MT
    )
    flux = (field - FRAUNHOFER_OFFSET_MT) / FRAUNHOFER_PERIOD_MT
    rng = np.random.default_rng(FRAUNHOFER_SEED)
    critical = FRAUNHOFER_IC0_A * np.abs(np.sinc(flux)) + np.abs(
        rng.normal(0.0, FRAUNHOFER_NOISE_A, field.size)
    )
    return [(f"{b:.3f}", f"{ic:.6e}") for b, ic in zip(field, critical, strict=True)]


def shapiro_rows() -> list[tuple[str, str]]:
    current = np.linspace(
        -SHAPIRO_SWEEP_MAX_A, SHAPIRO_SWEEP_MAX_A, IV_POINTS_PER_CURVE
    )
    step_v = PLANCK_J_S * SHAPIRO_FREQUENCY_HZ / (2.0 * ELEMENTARY_CHARGE_C)
    staircase = step_v * np.round(rsj_voltage(current, SHAPIRO_JUNCTION) / step_v)
    rng = np.random.default_rng(SHAPIRO_SEED)
    voltage = staircase + rng.normal(0.0, SHAPIRO_NOISE_V, current.size)
    return [(f"{i:.6e}", f"{v:.6e}") for i, v in zip(current, voltage, strict=True)]


def _write_iv_table(
    path: Path, columns: Sequence[str], rows: Sequence[Sequence[str]]
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)
    return path


def write_iv_family(raw_root: Path) -> list[Path]:
    folder = raw_root / "iv"
    paths = [
        _write_iv_table(folder / spec.file_name, IV_GATE_COLUMNS, gate_sweep_rows(spec))
        for spec in IV_GATE_SWEEPS
    ]
    paths.append(
        _write_iv_table(
            folder / FRAUNHOFER_FILE_NAME, FRAUNHOFER_COLUMNS, fraunhofer_rows()
        )
    )
    paths.append(
        _write_iv_table(folder / SHAPIRO_FILE_NAME, IV_COLUMNS, shapiro_rows())
    )
    return paths


def main() -> None:
    written = write_raman_family(RAW_ROOT) + write_pl_family(RAW_ROOT)
    written += write_sim_family(RAW_ROOT)
    written += write_iv_family(RAW_ROOT)
    for path in written:
        print(path.relative_to(RAW_ROOT).as_posix())


if __name__ == "__main__":
    main()
