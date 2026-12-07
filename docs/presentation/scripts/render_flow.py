"""Render the four flow images (system, input, run, analysis) for slide 8.

Run from the repository root with the repository .venv (numpy, scipy, matplotlib):
    .venv/bin/python docs/presentation/scripts/render_flow.py
Reads docs/presentation/flow/frames.npz (from extract_frames.py) and the sample CSVs,
writes PNGs at 3x of 372 x 300 slide points next to frames.npz.
"""

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.collections import LineCollection  # noqa: E402
from scipy.interpolate import splev, splprep  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
OUT = REPO / "docs" / "presentation" / "flow"
RAW = REPO / "sample_raw_data" / "apoe-fh"

W_IN, H_IN, DPI = 3.72, 3.00, 300
TEXT = "#1A1A1A"
MUTED = "#6B6B6B"
LINE = "#D0D0D0"
APOE = "#2F66B3"
FH = "#C98A3A"
WATER = "#8FB4E3"
FONT = "DejaVu Sans"
MONO = "DejaVu Sans Mono"

data = np.load(OUT / "frames.npz")
CA = data["ca"]  # (3, n, 3) nm, fitted on frame 0
N_APOE = int(data["n_apoe"])
BOX = float(data["box_nm"][0])
TIMES = data["times_ns"]


def principal_frame(xyz: np.ndarray) -> np.ndarray:
    center = xyz.mean(axis=0)
    _, _, vt = np.linalg.svd(xyz - center)
    rot = vt
    if np.linalg.det(rot) < 0:
        rot[2] *= -1
    return rot, center


ROT, CENTER = principal_frame(CA[0])


def tilt(deg_x: float, deg_y: float) -> np.ndarray:
    ax, ay = np.radians(deg_x), np.radians(deg_y)
    rx = np.array(
        [[1, 0, 0], [0, np.cos(ax), -np.sin(ax)], [0, np.sin(ax), np.cos(ax)]]
    )
    ry = np.array(
        [[np.cos(ay), 0, np.sin(ay)], [0, 1, 0], [-np.sin(ay), 0, np.cos(ay)]]
    )
    return rx @ ry


VIEW = tilt(-20, 25)


def to_view(xyz: np.ndarray) -> np.ndarray:
    return ((xyz - CENTER) @ ROT.T) @ VIEW.T


def smooth(chain: np.ndarray, factor: int = 6) -> np.ndarray:
    tck, _ = splprep(chain.T, s=len(chain) * 0.02, k=3)
    u = np.linspace(0, 1, len(chain) * factor)
    return np.array(splev(u, tck)).T


def shade(hex_color: str, k: float) -> tuple[float, float, float]:
    rgb = np.array(matplotlib.colors.to_rgb(hex_color))
    return tuple(np.clip(rgb * k, 0, 1))


def tube(ax: plt.Axes, xyz_view: np.ndarray, lw: float) -> None:
    """Depth-sorted tube for both chains of one frame (view coordinates)."""
    parts = [(xyz_view[:N_APOE], APOE), (xyz_view[N_APOE:], FH)]
    segs, depth, color = [], [], []
    for chain, col in parts:
        pts = smooth(chain)
        for a, b in zip(pts[:-1], pts[1:], strict=True):
            segs.append([a[:2], b[:2]])
            depth.append((a[2] + b[2]) / 2)
            color.append(col)
    order = np.argsort(depth)
    zmin, zmax = min(depth), max(depth)
    lines, widths, colors = [], [], []
    for i in order:
        k = 0.78 + 0.32 * (depth[i] - zmin) / (zmax - zmin + 1e-9)
        lines += [segs[i], segs[i]]
        widths += [lw * 1.45, lw]
        colors += [shade(color[i], 0.55 * k), shade(color[i], k)]
    ax.add_collection(
        LineCollection(
            lines, linewidths=widths, colors=colors, capstyle="round", joinstyle="round"
        )
    )


def new_fig() -> plt.Figure:
    fig = plt.figure(figsize=(W_IN, H_IN), dpi=DPI)
    fig.patch.set_facecolor("white")
    return fig


def system_image() -> None:
    fig = new_fig()
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    half = BOX / 2
    corners = np.array(
        [[x, y, z] for x in (-half, half) for y in (-half, half) for z in (-half, half)]
    )
    cview = corners @ VIEW.T
    edges = [
        (i, j) for i in range(8) for j in range(i + 1, 8) if bin(i ^ j).count("1") == 1
    ]
    rng = np.random.default_rng(7)
    water = rng.uniform(-half, half, size=(2200, 3)) @ VIEW.T
    back = water[:, 2] < 0
    protein = to_view(CA[0])
    # back edges, back water, protein, front water, front edges
    for i, j in edges:
        zmean = (cview[i, 2] + cview[j, 2]) / 2
        if zmean < 0:
            ax.plot(*cview[[i, j], :2].T, color=LINE, lw=1.2, zorder=1)
    ax.scatter(*water[back, :2].T, s=5, color=WATER, alpha=0.45, lw=0, zorder=2)
    tube(ax, protein, lw=3.6)
    ax.scatter(*water[~back, :2].T, s=5, color=WATER, alpha=0.5, lw=0, zorder=4)
    ions = rng.uniform(-half * 0.8, half * 0.8, size=(3, 3)) @ VIEW.T
    ax.scatter(*ions[:, :2].T, s=40, color="#3E8E5A", lw=0, zorder=5)
    for i, j in edges:
        zmean = (cview[i, 2] + cview[j, 2]) / 2
        if zmean >= 0:
            ax.plot(*cview[[i, j], :2].T, color="#A8A8A8", lw=1.4, zorder=6)
    lim = np.abs(cview[:, :2]).max() * 1.04
    ax.set_xlim(-lim * W_IN / H_IN, lim * W_IN / H_IN)
    ax.set_ylim(-lim, lim)
    ax.set_aspect("equal")
    fig.savefig(OUT / "flow-1-system.png", dpi=DPI)
    plt.close(fig)


def input_image() -> None:
    lines = [
        ("integrator", "md", False),
        ("dt", "0.002", True),
        ("tcoupl", "Nose-Hoover", False),
        ("ref_t", "298 298", True),
        ("pcoupl", "Parrinello-Rahman", False),
        ("ref_p", "1.0", True),
        ("constraints", "h-bonds", False),
    ]
    fig = new_fig()
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, W_IN)
    ax.set_ylim(0, H_IN)
    ax.add_patch(
        plt.Rectangle(
            (0.22, 0.18), W_IN - 0.44, H_IN - 0.36, fc="#F6F6F6", ec=LINE, lw=1.0
        )
    )
    ax.text(
        0.38,
        H_IN - 0.40,
        "c36.mdp",
        family=MONO,
        fontsize=11.5,
        color=MUTED,
        va="center",
    )
    ax.plot([0.22, W_IN - 0.22], [H_IN - 0.58, H_IN - 0.58], color=LINE, lw=1.0)
    y = H_IN - 0.86
    step = 0.285
    for key, value, strong in lines:
        if strong:
            ax.add_patch(
                plt.Rectangle(
                    (0.30, y - 0.125), W_IN - 0.60, 0.25, fc="#E3ECF8", ec="none"
                )
            )
        col = TEXT if strong else "#9A9A9A"
        ax.text(
            0.40,
            y,
            f"{key:<12}= {value}",
            family=MONO,
            fontsize=11.5,
            color=col,
            va="center",
            weight="bold" if strong else "normal",
        )
        y -= step
    fig.savefig(OUT / "flow-2-input.png", dpi=DPI)
    plt.close(fig)


def run_image() -> None:
    fig = new_fig()
    views = [to_view(f) for f in CA]
    allxy = np.concatenate([v[:, :2] for v in views])
    xspan = allxy[:, 0].max() - allxy[:, 0].min()
    yspan = allxy[:, 1].max() - allxy[:, 1].min()
    rows = len(views)
    top, bottom, left, right = 0.04, 0.04, 0.30, 0.02
    hrow = (1 - top - bottom) / rows
    cx = (allxy[:, 0].max() + allxy[:, 0].min()) / 2
    cy = (allxy[:, 1].max() + allxy[:, 1].min()) / 2
    aspect = (1 - left - right) * W_IN / (hrow * H_IN)
    hx = max(xspan / 2, yspan / 2 * aspect) * 1.06
    hy = hx / aspect
    for r, (v, t) in enumerate(zip(views, TIMES, strict=True)):
        ax = fig.add_axes([left, 1 - top - hrow * (r + 1), 1 - left - right, hrow])
        ax.set_axis_off()
        tube(ax, v, lw=1.7)
        ax.set_xlim(cx - hx, cx + hx)
        ax.set_ylim(cy - hy, cy + hy)
        fig.text(
            0.03,
            1 - top - hrow * (r + 0.5),
            f"{t:g} ns",
            family=FONT,
            fontsize=12,
            color=TEXT,
            va="center",
        )
    # time axis on the left
    x = 0.245
    fig.add_artist(
        plt.Line2D(
            [x, x],
            [1 - top - 0.02, bottom + 0.04],
            transform=fig.transFigure,
            color="#A8A8A8",
            lw=1.2,
        )
    )
    fig.add_artist(
        matplotlib.patches.FancyArrow(
            x,
            bottom + 0.07,
            0,
            -0.035,
            width=0.0,
            head_width=0.03,
            head_length=0.03,
            transform=fig.transFigure,
            color="#A8A8A8",
            length_includes_head=True,
        )
    )
    fig.savefig(OUT / "flow-3-run.png", dpi=DPI)
    plt.close(fig)


def read_rmsd(name: str) -> tuple[np.ndarray, np.ndarray]:
    with (RAW / name).open() as fh:
        rows = list(csv.DictReader(fh))
    t = np.array([float(r["time"]) for r in rows]) / 1000.0
    y = np.array([float(r["rmsd_backbone_nm"]) for r in rows])
    return t, y


def running_mean(y: np.ndarray, n: int) -> np.ndarray:
    pad = np.pad(y, (n // 2, n - 1 - n // 2), mode="edge")
    return np.convolve(pad, np.ones(n) / n, mode="valid")


def analysis_image() -> None:
    fig = new_fig()
    ax = fig.add_axes([0.17, 0.16, 0.78, 0.78])
    series = [
        ("c36_clust5_4.csv", "CHARMM36m", TEXT),
        ("ff14sb_clust5_4.csv", "ff14SB", "#9A9A9A"),
    ]
    for name, label, col in series:
        t, y = read_rmsd(name)
        ax.plot(t, y, color=col, lw=0.5, alpha=0.22)
        sm = running_mean(y, 50)
        ax.plot(t, sm, color=col, lw=2.0, label=label)
    leg = ax.legend(
        loc="lower right",
        frameon=False,
        fontsize=11.5,
        handlelength=1.4,
        borderaxespad=0.2,
    )
    for txt, (_, _, col) in zip(leg.get_texts(), series, strict=True):
        txt.set_color(col)
    ax.set_xlim(0, 250)
    ax.set_ylim(0, 1.2)
    ax.set_xticks([0, 125, 250])
    ax.set_yticks([0, 0.5, 1.0])
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#A8A8A8")
    ax.tick_params(colors=MUTED, labelsize=11, length=3)
    ax.set_xlabel("ns", family=FONT, fontsize=11, color=MUTED, labelpad=2)
    ax.set_ylabel("RMSD (nm)", family=FONT, fontsize=11, color=MUTED, labelpad=4)
    fig.savefig(OUT / "flow-4-analysis.png", dpi=DPI)
    plt.close(fig)


if __name__ == "__main__":
    system_image()
    input_image()
    run_image()
    analysis_image()
    print(sorted(p.name for p in OUT.iterdir()))
