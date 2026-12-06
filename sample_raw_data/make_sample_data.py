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


def main() -> None:
    written = write_raman_family(RAW_ROOT) + write_pl_family(RAW_ROOT)
    for path in written:
        print(path.relative_to(RAW_ROOT).as_posix())


if __name__ == "__main__":
    main()
