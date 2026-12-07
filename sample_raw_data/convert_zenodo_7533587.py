# /// script
# requires-python = "==3.12.*"
# dependencies = [
#     "MDAnalysis==2.11.0",
#     "numpy==2.5.5",
#     "pandas==3.1.2",
#     "panedr==0.8.0",
# ]
# [tool.uv]
# exclude-newer = "2026-12-07T00:00:00Z"
# ///
"""Convert the apoE2-FH GROMACS runs of Zenodo record 7533587 into sample CSVs.

Source: Javanainen M., Kajander T., Zenodo, doi:10.5281/zenodo.7533587,
CC BY 4.0, described in Chernyaeva et al., EMBO Reports 24(7): e56467 (2023).

For each run (CHARMM36m ``c36_clust5_4`` and Amber ff14SB ``ff14sb_clust5_4``)
the script reads the energy file (.edr) with panedr and the protein trajectory
(.xtc + .tpr) with MDAnalysis, and writes one CSV row per energy frame
(every 100 ps, 2,501 frames). Structural columns:

- ``rmsd_backbone_nm``: backbone (N, CA, C) RMSD of the whole complex against
  frame 0 after a mass-weighted fit on the same atoms.
- ``rmsd_fh_fit_apoe_nm``: FH CCP5-7 backbone RMSD against frame 0 after a
  mass-weighted fit on the apoE2 backbone only (no refit on FH).
- ``rg_nm``: mass-weighted radius of gyration of all protein atoms.

Both chains are made whole and FH is moved to the periodic image nearest apoE2
before any fit. Output is rounded with fixed decimals, so a rerun writes
byte-identical files. Downloads (about 115 MB) are md5-checked and stay in the
folder given with --downloads; they are never written next to this script.

Usage (repository root):
    uv run --script sample_raw_data_md/convert_zenodo_7533587.py \
        --downloads /path/to/scratch/md-data
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import shutil
import sys
import urllib.request
import warnings
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Final

import numpy as np

SCRIPT_DIR: Final = Path(__file__).resolve().parent
DEFAULT_OUTPUT_DIR: Final = SCRIPT_DIR / "apoe-fh"
ZENODO_URL: Final = "https://zenodo.org/api/records/7533587/files/{name}/content"
DOWNLOAD_CHUNK_BYTES: Final = 1 << 20
DOWNLOAD_TIMEOUT_S: Final = 120
USER_AGENT: Final = "lsb-sample-converter/1.0"


@dataclass(frozen=True)
class SourceFile:
    name: str
    size: int
    md5: str


# Sizes and md5 sums as published in the Zenodo record; the .mdp md5 sums were
# taken from the downloaded files, whose sizes match the record.
SOURCE_FILES: Final = (
    SourceFile("c36.mdp", 1_062, "df6b33566969646c5273ffe60fbc40b1"),
    SourceFile("ff14sb.mdp", 1_041, "9fa7e4512fcf6605004aa6298c5b1a4d"),
    SourceFile("c36_clust5_4.edr", 1_621_424, "6c5e1c7b03053ceb1344ca4ae1d79904"),
    SourceFile("ff14sb_clust5_4.edr", 1_651_456, "041a42b2ee372e0967b597da79d0bdf7"),
    SourceFile("c36_clust5_4.tpr", 6_060_980, "9142157ae54464ff81bbe02ec57809a4"),
    SourceFile("ff14sb_clust5_4.tpr", 5_877_108, "b3846f7ef14f055a10e13e91ee9d7964"),
    SourceFile("c36_clust5_4.xtc", 49_936_204, "42f9468edee156a3ab095535b10a5aa2"),
    SourceFile("ff14sb_clust5_4.xtc", 49_942_912, "72dbfcd1b97876fdc91803aa3d5a6cf2"),
)
RUNS: Final = ("c36_clust5_4", "ff14sb_clust5_4")
MDP_FILES: Final = ("c36.mdp", "ff14sb.mdp")
PDB_RUN: Final = "c36_clust5_4"
PDB_FILE_NAME: Final = "c36_clust5_4_frame0_protein.pdb"
PRACTICE_RUN: Final = "ff14sb_clust5_4"
PRACTICE_FILE_NAME: Final = "practice.csv"
PRACTICE_FRAMES: Final = 600


@dataclass(frozen=True)
class Column:
    name: str
    decimals: int


# Output columns in CSV order (contract item 3) with their rounding.
ENERGY_COLUMNS: Final = (
    (Column("time", 1), "Time"),
    (Column("potential_kJmol", 1), "Potential"),
    (Column("kinetic_kJmol", 1), "Kinetic En."),
    (Column("total_kJmol", 1), "Total Energy"),
    (Column("conserved_kJmol", 1), "Conserved En."),
    (Column("enthalpy_kJmol", 1), "Enthalpy"),
    (Column("temperature_K", 2), "Temperature"),
    (Column("pressure_bar", 1), "Pressure"),
    (Column("density_kgm3", 2), "Density"),
    (Column("volume_nm3", 3), "Volume"),
)
STRUCTURE_COLUMNS: Final = (
    Column("rmsd_backbone_nm", 4),
    Column("rmsd_fh_fit_apoe_nm", 4),
    Column("rg_nm", 4),
)
ALL_COLUMNS: Final = tuple(c for c, _ in ENERGY_COLUMNS) + STRUCTURE_COLUMNS

BACKBONE_NAMES: Final = frozenset({"N", "CA", "C"})
ANGSTROM_PER_NM: Final = 10.0
TIME_TOLERANCE_PS: Final = 1e-3
ORTHORHOMBIC_ANGLE_DEG: Final = 90.0
ANGLE_TOLERANCE_DEG: Final = 1e-3

# apoE receptor-binding region (residues 141-149); FH CCP5-7 lacks it.
APOE_MOTIF: Final = "LRKLRKRLL"
THREE_TO_ONE: Final = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "ASH": "D", "CYS": "C",
    "CYX": "C", "CYM": "C", "GLN": "Q", "GLU": "E", "GLH": "E", "GLY": "G",
    "HIS": "H", "HID": "H", "HIE": "H", "HIP": "H", "HSD": "H", "HSE": "H",
    "HSP": "H", "ILE": "I", "LEU": "L", "LYS": "K", "LYN": "K", "MET": "M",
    "PHE": "F", "PRO": "P", "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y",
    "VAL": "V",
}  # fmt: skip

GAS_CONSTANT_KJ_PER_MOL_K: Final = 0.0083144626
BOLTZMANN_J_PER_K: Final = 1.380649e-23
M3_PER_NM3: Final = 1e-27
PA_PER_BAR: Final = 1e5
PS_PER_NS: Final = 1000.0


# --- downloads -------------------------------------------------------------------


def md5_of(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(DOWNLOAD_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_source(path: Path, spec: SourceFile) -> None:
    size = path.stat().st_size
    if size != spec.size:
        raise ValueError(f"{path.name}: size {size} B, expected {spec.size} B")
    digest = md5_of(path)
    if digest != spec.md5:
        raise ValueError(f"{path.name}: md5 {digest}, expected {spec.md5}")


def _download(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_S) as response:
        with target.open("wb") as handle:
            shutil.copyfileobj(response, handle, DOWNLOAD_CHUNK_BYTES)


def ensure_source(
    downloads: Path,
    spec: SourceFile,
    fetch: Callable[[str, Path], None] = _download,
) -> Path:
    """Return the verified local copy of ``spec``, downloading it when missing."""
    path = downloads / spec.name
    if not path.exists():
        partial = path.with_name(path.name + ".part")
        print(f"download {spec.name} ({spec.size:,} B)", file=sys.stderr)
        fetch(ZENODO_URL.format(name=spec.name), partial)
        verify_source(partial, spec)
        partial.replace(path)
    verify_source(path, spec)
    return path


# --- formatting -------------------------------------------------------------------


def format_value(value: float, decimals: int) -> str:
    """Fixed-decimal text without a negative zero."""
    text = f"{value:.{decimals}f}"
    if text.startswith("-") and float(text) == 0.0:
        return text[1:]
    return text


def rounded_table(
    table: dict[str, np.ndarray], columns: Sequence[Column]
) -> dict[str, list[str]]:
    return {
        c.name: [format_value(float(v), c.decimals) for v in table[c.name]]
        for c in columns
    }


def csv_text(
    text_table: dict[str, list[str]], columns: Sequence[Column], n_rows: int
) -> str:
    names = [c.name for c in columns]
    lines = [",".join(names)]
    lines.extend(
        ",".join(text_table[name][row] for name in names) for row in range(n_rows)
    )
    return "\n".join(lines) + "\n"


def parse_table(
    text_table: dict[str, list[str]],
) -> dict[str, np.ndarray]:
    return {
        name: np.array([float(v) for v in values])
        for name, values in text_table.items()
    }


# --- periodic boundaries and fitting -------------------------------------------


def orthorhombic_box(dimensions: Sequence[float]) -> np.ndarray:
    """Box edge lengths from MDAnalysis ``[a, b, c, alpha, beta, gamma]``."""
    angles = np.asarray(dimensions[3:6], dtype=float)
    if np.any(np.abs(angles - ORTHORHOMBIC_ANGLE_DEG) > ANGLE_TOLERANCE_DEG):
        raise ValueError(f"only orthorhombic boxes are handled, got angles {angles}")
    return np.asarray(dimensions[:3], dtype=float)


def minimum_image(vectors: np.ndarray, box: np.ndarray) -> np.ndarray:
    return vectors - box * np.round(vectors / box)


def make_chain_whole(coords: np.ndarray, box: np.ndarray) -> np.ndarray:
    """Undo periodic wrapping along topology order.

    Consecutive atoms of a protein chain are always far closer than half the box,
    so each step is replaced by its minimum image and the chain re-accumulated.
    """
    steps = minimum_image(np.diff(coords, axis=0), box)
    origin = coords[:1].astype(float)
    return np.vstack([origin, origin + np.cumsum(steps, axis=0)])


def weighted_center(coords: np.ndarray, weights: np.ndarray) -> np.ndarray:
    return (weights[:, None] * coords).sum(axis=0) / weights.sum()


def place_near(
    coords: np.ndarray, weights: np.ndarray, anchor: np.ndarray, box: np.ndarray
) -> np.ndarray:
    """Translate ``coords`` by box vectors so its center is nearest ``anchor``."""
    offset = weighted_center(coords, weights) - anchor
    return coords + (minimum_image(offset, box) - offset)


@dataclass(frozen=True)
class Fit:
    rotation: np.ndarray
    mobile_center: np.ndarray
    reference_center: np.ndarray

    def apply(self, coords: np.ndarray) -> np.ndarray:
        return (coords - self.mobile_center) @ self.rotation.T + self.reference_center


def superpose(mobile: np.ndarray, reference: np.ndarray, weights: np.ndarray) -> Fit:
    """Weighted Kabsch fit of ``mobile`` onto ``reference`` (proper rotation)."""
    mobile_center = weighted_center(mobile, weights)
    reference_center = weighted_center(reference, weights)
    covariance = (weights[:, None] * (mobile - mobile_center)).T @ (
        reference - reference_center
    )
    u, _, vt = np.linalg.svd(covariance)
    handedness = np.sign(np.linalg.det(vt.T @ u.T))
    correction = np.diag([1.0, 1.0, handedness])
    rotation = vt.T @ correction @ u.T
    return Fit(rotation, mobile_center, reference_center)


def weighted_rmsd(a: np.ndarray, b: np.ndarray, weights: np.ndarray) -> float:
    squared = ((a - b) ** 2).sum(axis=1)
    return float(np.sqrt((weights * squared).sum() / weights.sum()))


def radius_of_gyration(coords: np.ndarray, weights: np.ndarray) -> float:
    squared = ((coords - weighted_center(coords, weights)) ** 2).sum(axis=1)
    return float(np.sqrt((weights * squared).sum() / weights.sum()))


# --- topology ---------------------------------------------------------------------


def one_letter_sequence(resnames: Sequence[str]) -> str:
    return "".join(THREE_TO_ONE.get(name, "X") for name in resnames)


def identify_partners(sequences: Sequence[str]) -> tuple[int, int]:
    """Indices (apoE2, FH) among the protein segments, found by the apoE motif."""
    if len(sequences) != 2:
        raise ValueError(f"expected 2 protein chains, found {len(sequences)}")
    hits = [i for i, seq in enumerate(sequences) if APOE_MOTIF in seq]
    if len(hits) != 1:
        raise ValueError(f"apoE motif {APOE_MOTIF} found in {len(hits)} chains")
    apoe = hits[0]
    return apoe, 1 - apoe


@dataclass(frozen=True)
class ComplexTopology:
    apoe: np.ndarray  # protein atom indices of apoE2, topology order
    fh: np.ndarray  # protein atom indices of FH CCP5-7, topology order
    masses: np.ndarray  # per protein atom
    backbone: np.ndarray  # bool per protein atom
    apoe_sequence: str
    fh_sequence: str

    @property
    def n_atoms(self) -> int:
        return len(self.masses)


def complex_topology(
    segment_atoms: Sequence[np.ndarray],
    segment_resnames: Sequence[Sequence[str]],
    masses: np.ndarray,
    names: Sequence[str],
) -> ComplexTopology:
    sequences = [one_letter_sequence(r) for r in segment_resnames]
    apoe, fh = identify_partners(sequences)
    covered = np.sort(np.concatenate(segment_atoms))
    if not np.array_equal(covered, np.arange(len(masses))):
        raise ValueError("protein atoms are not the leading atoms of the topology")
    backbone = np.array([name in BACKBONE_NAMES for name in names])
    return ComplexTopology(
        apoe=segment_atoms[apoe],
        fh=segment_atoms[fh],
        masses=np.asarray(masses, dtype=float),
        backbone=backbone,
        apoe_sequence=sequences[apoe],
        fh_sequence=sequences[fh],
    )


def whole_complex(
    coords: np.ndarray, box: np.ndarray, topo: ComplexTopology
) -> np.ndarray:
    """Protein coordinates with both chains whole and FH next to apoE2."""
    out = np.empty((topo.n_atoms, 3))
    out[topo.apoe] = make_chain_whole(coords[topo.apoe], box)
    fh_whole = make_chain_whole(coords[topo.fh], box)
    anchor = weighted_center(out[topo.apoe], topo.masses[topo.apoe])
    out[topo.fh] = place_near(fh_whole, topo.masses[topo.fh], anchor, box)
    return out


@dataclass(frozen=True)
class FrameMetrics:
    rmsd_backbone: float
    rmsd_fh_fit_apoe: float
    radius_of_gyration: float
    partner_distance: float


def frame_metrics(
    coords: np.ndarray, reference: np.ndarray, topo: ComplexTopology
) -> FrameMetrics:
    """Metrics of one whole-complex frame against the whole-complex reference."""
    bb = topo.backbone
    bb_mass = topo.masses[bb]
    fit_all = superpose(coords[bb], reference[bb], bb_mass)
    rmsd_backbone = weighted_rmsd(fit_all.apply(coords[bb]), reference[bb], bb_mass)

    apoe_bb = topo.apoe[bb[topo.apoe]]
    fh_bb = topo.fh[bb[topo.fh]]
    fit_apoe = superpose(coords[apoe_bb], reference[apoe_bb], topo.masses[apoe_bb])
    rmsd_fh = weighted_rmsd(
        fit_apoe.apply(coords[fh_bb]), reference[fh_bb], topo.masses[fh_bb]
    )
    distance = float(
        np.linalg.norm(
            weighted_center(coords[topo.apoe], topo.masses[topo.apoe])
            - weighted_center(coords[topo.fh], topo.masses[topo.fh])
        )
    )
    return FrameMetrics(
        rmsd_backbone=rmsd_backbone,
        rmsd_fh_fit_apoe=rmsd_fh,
        radius_of_gyration=radius_of_gyration(coords, topo.masses),
        partner_distance=distance,
    )


# --- run conversion ---------------------------------------------------------------


def read_energies(edr: Path) -> dict[str, np.ndarray]:
    import panedr

    frame = panedr.edr_to_df(str(edr))
    return {
        column.name: frame[source].to_numpy(dtype=float)
        for column, source in ENERGY_COLUMNS
    }


def load_topology(tpr: Path) -> tuple[object, ComplexTopology]:
    import MDAnalysis as mda

    universe = mda.Universe(str(tpr))
    protein = universe.select_atoms("protein")
    segments = protein.segments
    topo = complex_topology(
        segment_atoms=[seg.atoms.intersection(protein).indices for seg in segments],
        segment_resnames=[list(seg.residues.resnames) for seg in segments],
        masses=protein.masses,
        names=list(protein.names),
    )
    return protein, topo


def iterate_frames(
    xtc: Path, n_protein_atoms: int
) -> Iterator[tuple[float, np.ndarray, np.ndarray]]:
    """Yield (time ps, protein coordinates in nm, box edges in nm) per frame."""
    from MDAnalysis.coordinates.XTC import XTCReader

    reader = XTCReader(str(xtc))
    try:
        for ts in reader:
            box = orthorhombic_box(ts.dimensions) / ANGSTROM_PER_NM
            coords = ts.positions[:n_protein_atoms].astype(float) / ANGSTROM_PER_NM
            yield float(ts.time), coords, box
    finally:
        reader.close()


@dataclass(frozen=True)
class StructureSeries:
    time: np.ndarray
    table: dict[str, np.ndarray]
    max_partner_distance_nm: float
    frame0: np.ndarray  # whole-complex protein coordinates of frame 0, nm
    frame0_box: np.ndarray  # box edge lengths of frame 0, nm


def structure_series(xtc: Path, topo: ComplexTopology) -> StructureSeries:
    times: list[float] = []
    metrics: list[FrameMetrics] = []
    reference: np.ndarray | None = None
    reference_box = np.zeros(3)
    for time, coords, box in iterate_frames(xtc, topo.n_atoms):
        whole = whole_complex(coords, box, topo)
        if reference is None:
            reference, reference_box = whole, box
        times.append(time)
        metrics.append(frame_metrics(whole, reference, topo))
    if reference is None:
        raise ValueError(f"{xtc.name} has no frames")
    return StructureSeries(
        time=np.array(times),
        table={
            "rmsd_backbone_nm": np.array([m.rmsd_backbone for m in metrics]),
            "rmsd_fh_fit_apoe_nm": np.array([m.rmsd_fh_fit_apoe for m in metrics]),
            "rg_nm": np.array([m.radius_of_gyration for m in metrics]),
        },
        max_partner_distance_nm=max(m.partner_distance for m in metrics),
        frame0=reference,
        frame0_box=reference_box,
    )


def check_time_alignment(energy_time: np.ndarray, structure_time: np.ndarray) -> None:
    if energy_time.shape != structure_time.shape:
        raise ValueError(
            f"{len(energy_time)} energy frames but {len(structure_time)} xtc frames"
        )
    worst = float(np.max(np.abs(energy_time - structure_time), initial=0.0))
    if worst > TIME_TOLERANCE_PS:
        raise ValueError(f"energy and xtc times differ by up to {worst} ps")


def merged_table(
    energies: dict[str, np.ndarray], structure: StructureSeries
) -> dict[str, np.ndarray]:
    check_time_alignment(energies["time"], structure.time)
    return {**energies, **structure.table}


def chain_ids(topo: ComplexTopology) -> list[str]:
    """PDB chain identifier per protein atom: A for apoE2, B for FH."""
    ids = np.empty(topo.n_atoms, dtype=object)
    ids[topo.apoe] = "A"
    ids[topo.fh] = "B"
    return [str(i) for i in ids]


def write_frame0_pdb(
    protein: object, topo: ComplexTopology, structure: StructureSeries, path: Path
) -> None:
    """Protein-only PDB of frame 0 (whole complex); chain A apoE2, chain B FH."""
    import MDAnalysis as mda

    merged = mda.Merge(protein)
    if merged.atoms.n_atoms != len(structure.frame0):
        raise ValueError("frame-0 coordinates do not match the protein atoms")
    merged.atoms.positions = structure.frame0 * ANGSTROM_PER_NM
    merged.dimensions = np.concatenate(
        [structure.frame0_box * ANGSTROM_PER_NM, np.full(3, ORTHORHOMBIC_ANGLE_DEG)]
    )
    merged.add_TopologyAttr("chainIDs", chain_ids(topo))
    for segment in merged.segments:
        segment.segid = ""
    # The writer warns once per PDB column the topology lacks (B-factor, altLoc,
    # ...); their defaults are what the file should hold.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Found no information for attr")
        with mda.Writer(str(path), n_atoms=merged.atoms.n_atoms, bonds=None) as out:
            out.write(merged.atoms)


# --- sanity summary ---------------------------------------------------------------


def linear_slope(x: np.ndarray, y: np.ndarray) -> float:
    centered = x - x.mean()
    return float((centered * (y - y.mean())).sum() / (centered**2).sum())


def fluctuation_summary(table: dict[str, np.ndarray]) -> dict[str, float]:
    """Means and fluctuation properties over the second half of a run."""
    time = table["time"]
    half = time >= time[-1] / 2
    temperature = float(table["temperature_K"][half].mean())
    volume = table["volume_nm3"][half]
    var_h = float(table["enthalpy_kJmol"][half].var())
    var_v = float(volume.var())
    kappa_per_pa = (
        var_v * M3_PER_NM3 / (BOLTZMANN_J_PER_K * temperature * float(volume.mean()))
    )
    return {
        "frames": float(half.sum()),
        "temperature_mean_K": temperature,
        "pressure_mean_bar": float(table["pressure_bar"][half].mean()),
        "pressure_sd_bar": float(table["pressure_bar"][half].std()),
        "density_mean_kgm3": float(table["density_kgm3"][half].mean()),
        "volume_mean_nm3": float(volume.mean()),
        "conserved_drift_kJmol_per_ns": linear_slope(
            time[half] / PS_PER_NS, table["conserved_kJmol"][half]
        ),
        "enthalpy_var_kJmol2": var_h,
        "volume_var_nm6": var_v,
        "heat_capacity_kJmolK": var_h / (GAS_CONSTANT_KJ_PER_MOL_K * temperature**2),
        "compressibility_per_bar": kappa_per_pa * PA_PER_BAR,
        "rmsd_backbone_mean_nm": float(table["rmsd_backbone_nm"][half].mean()),
        "rmsd_fh_fit_apoe_mean_nm": float(table["rmsd_fh_fit_apoe_nm"][half].mean()),
        "rg_mean_nm": float(table["rg_nm"][half].mean()),
    }


def quarter_means(values: np.ndarray) -> list[float]:
    return [float(part.mean()) for part in np.array_split(values, 4)]


# --- main -------------------------------------------------------------------------


def write_text(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8"))


def convert_run(
    run: str, downloads: Path, output: Path
) -> tuple[dict[str, list[str]], StructureSeries, ComplexTopology, object]:
    sources = {spec.name: spec for spec in SOURCE_FILES}
    edr = ensure_source(downloads, sources[f"{run}.edr"])
    tpr = ensure_source(downloads, sources[f"{run}.tpr"])
    xtc = ensure_source(downloads, sources[f"{run}.xtc"])
    energies = read_energies(edr)
    protein, topo = load_topology(tpr)
    structure = structure_series(xtc, topo)
    text_table = rounded_table(merged_table(energies, structure), ALL_COLUMNS)
    n_rows = len(energies["time"])
    write_text(output / f"{run}.csv", csv_text(text_table, ALL_COLUMNS, n_rows))
    return text_table, structure, topo, protein


def tool_versions() -> dict[str, str]:
    versions = {"python": platform.python_version()}
    for package in ("MDAnalysis", "panedr", "pyedr", "numpy", "pandas"):
        versions[package] = metadata.version(package)
    return versions


def print_report(run: str, text_table: dict[str, list[str]], extra: dict) -> None:
    table = parse_table(text_table)
    print(f"\n== {run} ({len(table['time'])} frames) ==")
    for key, value in {**fluctuation_summary(table), **extra}.items():
        print(f"  {key}: {value:.6g}")
    for name in ("rmsd_backbone_nm", "rmsd_fh_fit_apoe_nm", "rg_nm"):
        series = table[name]
        quarters = ", ".join(f"{q:.3f}" for q in quarter_means(series))
        print(
            f"  {name}: min {series.min():.3f} max {series.max():.3f}"
            f" quarter means [{quarters}]"
        )


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--downloads", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args(argv)


def main(argv: Sequence[str]) -> int:
    args = parse_args(argv)
    downloads: Path = args.downloads.resolve()
    output: Path = args.output.resolve()
    downloads.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    sources = {spec.name: spec for spec in SOURCE_FILES}

    for name in MDP_FILES:
        shutil.copyfile(ensure_source(downloads, sources[name]), output / name)

    for run in RUNS:
        text_table, structure, topo, protein = convert_run(run, downloads, output)
        print_report(
            run,
            text_table,
            {"max_partner_com_distance_nm": structure.max_partner_distance_nm},
        )
        print(f"  apoE2 chain ({len(topo.apoe_sequence)} res): {topo.apoe_sequence}")
        print(f"  FH chain ({len(topo.fh_sequence)} res): {topo.fh_sequence}")
        if run == PRACTICE_RUN:
            write_text(
                output / PRACTICE_FILE_NAME,
                csv_text(text_table, ALL_COLUMNS, PRACTICE_FRAMES),
            )
        if run == PDB_RUN:
            write_frame0_pdb(protein, topo, structure, output / PDB_FILE_NAME)

    print("\n== versions ==")
    for package, version in tool_versions().items():
        print(f"  {package} {version}")
    print("\n== sha256 of derived files ==")
    for path in sorted(output.iterdir()):
        print(f"  {sha256_of(path)}  {path.name}  {path.stat().st_size:,} B")
    print("\n== md5 of downloaded files ==")
    for spec in SOURCE_FILES:
        print(f"  {spec.md5}  {spec.name}  {spec.size:,} B")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
