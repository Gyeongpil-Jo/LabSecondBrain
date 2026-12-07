"""Extract C-alpha coordinates of three frames of the c36 run for the slide-8 figures.

Needs c36_clust5_4.tpr and .xtc from Zenodo 7533587 (see sample_raw_data/SOURCE.md).
Copy them to a folder outside the sample (MDAnalysis writes offset files next to the
xtc) and run from the repository root:
    uv run --python 3.12 --with "MDAnalysis==2.11.0" --with "numpy==2.5.5" \\
        --with "pandas==3.1.2" --with "panedr==0.8.0" \\
        python -I docs/presentation/scripts/extract_frames.py <traj dir>
Writes docs/presentation/flow/frames.npz.
"""

import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "sample_raw_data"))
import convert_zenodo_7533587 as cz  # noqa: E402

TRAJ = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("traj")
TPR = TRAJ / "c36_clust5_4.tpr"
XTC = TRAJ / "c36_clust5_4.xtc"
WANTED_PS = (0.0, 125_000.0, 250_000.0)


def main() -> None:
    protein, topo = cz.load_topology(TPR)
    names = np.array(list(protein.names))
    is_ca = names == "CA"
    ca_apoe = topo.apoe[is_ca[topo.apoe]]
    ca_fh = topo.fh[is_ca[topo.fh]]
    frames: dict[float, np.ndarray] = {}
    box0 = None
    for time, coords, box in cz.iterate_frames(XTC, topo.n_atoms):
        if any(abs(time - w) < 1e-3 for w in WANTED_PS):
            frames[time] = cz.whole_complex(coords, box, topo)
            if box0 is None:
                box0 = box
        if time > WANTED_PS[-1]:
            break
    ca = np.concatenate([ca_apoe, ca_fh])
    weights = np.ones(len(ca))
    ref = frames[WANTED_PS[0]][ca]
    fitted = []
    for w in WANTED_PS:
        mob = frames[w][ca]
        fit = cz.superpose(mob, ref, weights)
        fitted.append(fit.apply(mob))
    # system info for the box picture
    universe = protein.universe
    n_total = universe.atoms.n_atoms
    resnames = universe.atoms.residues.resnames
    n_water = int(np.sum(np.isin(resnames, ["SOL", "TIP3", "HOH", "WAT"])))
    n_ions = int(np.sum(np.isin(resnames, ["CL", "CLA", "Cl-", "NA", "SOD"])))
    np.savez(
        REPO / "docs" / "presentation" / "flow" / "frames.npz",
        times_ns=np.array(WANTED_PS) / 1000.0,
        ca=np.stack(fitted),
        n_apoe=len(ca_apoe),
        box_nm=box0,
        n_total=n_total,
        n_water=n_water,
        n_ions=n_ions,
    )
    print(len(ca_apoe), len(ca_fh), box0, n_total, n_water, n_ions, sorted(frames))


if __name__ == "__main__":
    main()
