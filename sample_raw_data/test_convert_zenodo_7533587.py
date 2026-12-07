# /// script
# requires-python = "==3.12.*"
# dependencies = [
#     "MDAnalysis==2.11.0",
#     "numpy==2.5.5",
#     "pandas==3.1.2",
#     "panedr==0.8.0",
#     "pytest==9.0.2",
# ]
# [tool.uv]
# exclude-newer = "2026-12-07T00:00:00Z"
# ///
"""Tests for convert_zenodo_7533587.py (not part of backend/tests: own deps).

Run from the repository root:
    uv run --script sample_raw_data_md/test_convert_zenodo_7533587.py

With MD_SAMPLE_DOWNLOADS=<folder holding the Zenodo files> the full conversion
also runs into a temporary folder and must reproduce the committed files byte for
byte; without it that test is skipped.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Final

import numpy as np
import pytest

SCRIPT_DIR: Final = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import convert_zenodo_7533587 as conv  # noqa: E402

BOX: Final = np.array([5.0, 6.0, 7.0])


def _rotation_z(angle: float) -> np.ndarray:
    c, s = np.cos(angle), np.sin(angle)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def _chain(n: int, start: np.ndarray, step: np.ndarray) -> np.ndarray:
    return start + np.arange(n)[:, None] * step


def _toy_topology() -> conv.ComplexTopology:
    # Two 6-atom chains; each residue is N, CA, C (all backbone) of mass 14, 12, 12.
    names = ["N", "CA", "C"] * 4
    masses = np.array([14.0, 12.0, 12.0] * 4)
    return conv.complex_topology(
        segment_atoms=[np.arange(0, 6), np.arange(6, 12)],
        segment_resnames=[["GLY", "GLY"], ["LEU", "ARG"]],
        masses=masses,
        names=names,
    )


# --- downloads -------------------------------------------------------------------


def test_md5_of_known_bytes_matches_reference(tmp_path: Path) -> None:
    path = tmp_path / "x"
    path.write_bytes(b"abc")
    assert conv.md5_of(path) == "900150983cd24fb0d6963f7d28e17f72"


def test_sha256_of_known_bytes_matches_reference(tmp_path: Path) -> None:
    path = tmp_path / "x"
    path.write_bytes(b"abc")
    assert conv.sha256_of(path).startswith("ba7816bf8f01cfea")


def test_verify_source_wrong_md5_raises(tmp_path: Path) -> None:
    path = tmp_path / "a.mdp"
    path.write_bytes(b"abc")
    with pytest.raises(ValueError, match="md5"):
        conv.verify_source(path, conv.SourceFile("a.mdp", 3, "0" * 32))


def test_verify_source_wrong_size_raises(tmp_path: Path) -> None:
    path = tmp_path / "a.mdp"
    path.write_bytes(b"abc")
    with pytest.raises(ValueError, match="size"):
        conv.verify_source(path, conv.SourceFile("a.mdp", 4, conv.md5_of(path)))


def test_download_file_url_copies_bytes(tmp_path: Path) -> None:
    source = tmp_path / "src.bin"
    source.write_bytes(b"payload")
    target = tmp_path / "dst.bin"
    conv._download(source.as_uri(), target)
    assert target.read_bytes() == b"payload"


def test_ensure_source_missing_file_fetches_and_verifies(tmp_path: Path) -> None:
    spec = conv.SourceFile("a.mdp", 3, "900150983cd24fb0d6963f7d28e17f72")
    urls: list[str] = []

    def fake_fetch(url: str, target: Path) -> None:
        urls.append(url)
        target.write_bytes(b"abc")

    path = conv.ensure_source(tmp_path, spec, fetch=fake_fetch)
    assert path.read_bytes() == b"abc"
    assert urls == [conv.ZENODO_URL.format(name="a.mdp")]
    assert not (tmp_path / "a.mdp.part").exists()


def test_ensure_source_present_file_does_not_fetch(tmp_path: Path) -> None:
    (tmp_path / "a.mdp").write_bytes(b"abc")
    spec = conv.SourceFile("a.mdp", 3, "900150983cd24fb0d6963f7d28e17f72")

    def failing_fetch(url: str, target: Path) -> None:
        raise AssertionError("must not download")

    assert conv.ensure_source(tmp_path, spec, fetch=failing_fetch).exists()


def test_ensure_source_corrupt_download_is_not_kept(tmp_path: Path) -> None:
    spec = conv.SourceFile("a.mdp", 3, "900150983cd24fb0d6963f7d28e17f72")

    def bad_fetch(url: str, target: Path) -> None:
        target.write_bytes(b"abd")

    with pytest.raises(ValueError, match="md5"):
        conv.ensure_source(tmp_path, spec, fetch=bad_fetch)
    assert not (tmp_path / "a.mdp").exists()


# --- formatting -------------------------------------------------------------------


def test_format_value_small_negative_drops_minus_sign() -> None:
    assert conv.format_value(-0.04, 1) == "0.0"
    assert conv.format_value(-0.06, 1) == "-0.1"
    assert conv.format_value(1.23456, 4) == "1.2346"


def test_rounded_table_uses_column_decimals() -> None:
    columns = (conv.Column("a", 1), conv.Column("b", 3))
    table = {"a": np.array([1.26]), "b": np.array([2.0])}
    assert conv.rounded_table(table, columns) == {"a": ["1.3"], "b": ["2.000"]}


def test_csv_text_limited_rows_writes_header_and_prefix() -> None:
    columns = (conv.Column("a", 0), conv.Column("b", 0))
    text = conv.csv_text({"a": ["1", "2"], "b": ["3", "4"]}, columns, 1)
    assert text == "a,b\n1,3\n"


def test_parse_table_text_values_become_floats() -> None:
    parsed = conv.parse_table({"a": ["1.5", "-2"]})
    assert parsed["a"].tolist() == [1.5, -2.0]


def test_write_text_writes_utf8_without_newline_translation(tmp_path: Path) -> None:
    path = tmp_path / "t.csv"
    conv.write_text(path, "a\nb\n")
    assert path.read_bytes() == b"a\nb\n"


# --- periodic boundaries and fitting -------------------------------------------


def test_orthorhombic_box_triclinic_angles_raise() -> None:
    assert conv.orthorhombic_box([1, 2, 3, 90, 90, 90]).tolist() == [1, 2, 3]
    with pytest.raises(ValueError, match="orthorhombic"):
        conv.orthorhombic_box([1, 2, 3, 60, 60, 90])


def test_minimum_image_long_vector_wraps_into_half_box() -> None:
    wrapped = conv.minimum_image(np.array([[4.0, -5.0, 3.0]]), BOX)
    assert np.allclose(wrapped, [[-1.0, 1.0, 3.0]])


def test_make_chain_whole_wrapped_chain_is_restored() -> None:
    chain = _chain(20, np.array([0.5, 0.5, 0.5]), np.array([0.4, 0.35, 0.3]))
    wrapped = chain % BOX
    assert np.allclose(conv.make_chain_whole(wrapped, BOX), chain)


def test_weighted_center_masses_shift_center() -> None:
    coords = np.array([[0.0, 0.0, 0.0], [3.0, 0.0, 0.0]])
    center = conv.weighted_center(coords, np.array([2.0, 1.0]))
    assert np.allclose(center, [1.0, 0.0, 0.0])


def test_place_near_far_image_moves_next_to_anchor() -> None:
    coords = np.array([[4.8, 0.0, 0.0], [4.6, 0.0, 0.0]])
    placed = conv.place_near(coords, np.ones(2), np.array([0.2, 0.0, 0.0]), BOX)
    assert np.allclose(placed[:, 0], [-0.2, -0.4])


def test_superpose_rotated_copy_is_recovered() -> None:
    rng = np.random.default_rng(1)
    reference = rng.normal(size=(12, 3))
    weights = rng.uniform(1.0, 2.0, size=12)
    mobile = reference @ _rotation_z(0.7).T + np.array([1.0, -2.0, 0.5])
    fit = conv.superpose(mobile, reference, weights)
    assert np.allclose(fit.apply(mobile), reference)
    assert np.isclose(np.linalg.det(fit.rotation), 1.0)


def test_weighted_rmsd_single_displaced_atom_matches_hand_value() -> None:
    a = np.zeros((2, 3))
    b = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
    assert conv.weighted_rmsd(a, b, np.array([3.0, 1.0])) == pytest.approx(1.0)


def test_radius_of_gyration_two_points_is_half_distance() -> None:
    coords = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
    assert conv.radius_of_gyration(coords, np.ones(2)) == pytest.approx(1.0)


# --- topology ---------------------------------------------------------------------


def test_one_letter_sequence_force_field_names_map_to_residues() -> None:
    assert conv.one_letter_sequence(["HSD", "HIE", "CYX", "XYZ"]) == "HHCX"


def test_identify_partners_apoe_motif_selects_chain() -> None:
    assert conv.identify_partners(["EFEKSCD", "AHLRKLRKRLLRD"]) == (1, 0)


def test_identify_partners_no_motif_raises() -> None:
    with pytest.raises(ValueError, match="motif"):
        conv.identify_partners(["AAA", "CCC"])
    with pytest.raises(ValueError, match="2 protein chains"):
        conv.identify_partners(["LRKLRKRLL"])


def test_complex_topology_non_leading_protein_atoms_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conv, "APOE_MOTIF", "LR")
    with pytest.raises(ValueError, match="leading"):
        conv.complex_topology(
            segment_atoms=[np.array([0]), np.array([2])],
            segment_resnames=[["LEU", "ARG"], ["GLY"]],
            masses=np.ones(3),
            names=["CA", "CA", "CA"],
        )


def test_complex_topology_apoe_found_by_sequence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conv, "APOE_MOTIF", "LR")
    topo = _toy_topology()
    assert topo.apoe.tolist() == list(range(6, 12))
    assert topo.fh.tolist() == list(range(6))
    assert topo.backbone.all()
    assert topo.n_atoms == 12


def test_chain_ids_apoe_is_a_and_fh_is_b(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conv, "APOE_MOTIF", "LR")
    assert conv.chain_ids(_toy_topology()) == ["B"] * 6 + ["A"] * 6


def test_whole_complex_split_partner_is_rejoined(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conv, "APOE_MOTIF", "LR")
    topo = _toy_topology()
    box = np.array([8.0, 6.0, 7.0])
    step = np.array([0.3, 0.1, 0.0])
    # FH (atoms 0-5) crosses the x=0 face; apoE2 (atoms 6-11) sits inside the box.
    truth = np.vstack(
        [
            _chain(6, np.array([-0.5, 1.0, 1.0]), step),
            _chain(6, np.array([1.5, 1.5, 1.0]), step),
        ]
    )
    whole = conv.whole_complex(truth % box, box, topo)
    assert np.allclose(whole, truth)


def test_frame_metrics_rigid_motion_gives_zero_rmsd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conv, "APOE_MOTIF", "LR")
    topo = _toy_topology()
    rng = np.random.default_rng(2)
    reference = rng.normal(size=(12, 3))
    moved = reference @ _rotation_z(1.1).T + 3.0
    metrics = conv.frame_metrics(moved, reference, topo)
    assert metrics.rmsd_backbone == pytest.approx(0.0, abs=1e-9)
    assert metrics.rmsd_fh_fit_apoe == pytest.approx(0.0, abs=1e-9)
    assert metrics.radius_of_gyration == pytest.approx(
        conv.radius_of_gyration(reference, topo.masses)
    )


def test_frame_metrics_fh_shift_shows_only_in_fh_rmsd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conv, "APOE_MOTIF", "LR")
    topo = _toy_topology()
    rng = np.random.default_rng(3)
    reference = rng.normal(size=(12, 3))
    moved = reference.copy()
    moved[topo.fh] += np.array([0.5, 0.0, 0.0])
    metrics = conv.frame_metrics(moved, reference, topo)
    assert metrics.rmsd_fh_fit_apoe == pytest.approx(0.5)
    assert 0.0 < metrics.rmsd_backbone < 0.5


# --- run conversion ---------------------------------------------------------------


def test_check_time_alignment_mismatch_raises() -> None:
    conv.check_time_alignment(np.array([0.0, 100.0]), np.array([0.0, 100.0001]))
    with pytest.raises(ValueError, match="frames"):
        conv.check_time_alignment(np.array([0.0]), np.array([0.0, 100.0]))
    with pytest.raises(ValueError, match="differ"):
        conv.check_time_alignment(np.array([0.0, 100.0]), np.array([0.0, 200.0]))


def test_merged_table_aligned_series_are_combined() -> None:
    structure = conv.StructureSeries(
        time=np.array([0.0, 100.0]),
        table={"rg_nm": np.array([2.0, 2.1])},
        max_partner_distance_nm=3.0,
        frame0=np.zeros((1, 3)),
        frame0_box=BOX,
    )
    merged = conv.merged_table({"time": np.array([0.0, 100.0])}, structure)
    assert sorted(merged) == ["rg_nm", "time"]


# --- sanity summary ---------------------------------------------------------------


def test_linear_slope_line_returns_gradient() -> None:
    x = np.arange(5.0)
    assert conv.linear_slope(x, 3.0 * x + 1.0) == pytest.approx(3.0)


def test_fluctuation_summary_known_variances_give_cp_and_kappa() -> None:
    n = 11
    time = np.arange(n) * 100.0
    half = np.array([False] * 5 + [True] * 6)
    enthalpy = np.where(np.arange(n) % 2 == 0, 10.0, -10.0)
    volume = np.where(np.arange(n) % 2 == 0, 1001.0, 999.0)
    table = {
        "time": time,
        "temperature_K": np.full(n, 300.0),
        "pressure_bar": np.ones(n),
        "density_kgm3": np.full(n, 1000.0),
        "volume_nm3": volume,
        "enthalpy_kJmol": enthalpy,
        "conserved_kJmol": time * 2.0,
        "rmsd_backbone_nm": np.ones(n),
        "rmsd_fh_fit_apoe_nm": np.ones(n),
        "rg_nm": np.ones(n),
    }
    summary = conv.fluctuation_summary(table)
    assert summary["frames"] == half.sum()
    var_h = 100.0
    assert summary["heat_capacity_kJmolK"] == pytest.approx(
        var_h / (conv.GAS_CONSTANT_KJ_PER_MOL_K * 300.0**2)
    )
    var_v = float(volume[half].var())
    kappa = var_v * 1e-27 / (conv.BOLTZMANN_J_PER_K * 300.0 * volume[half].mean())
    assert summary["compressibility_per_bar"] == pytest.approx(kappa * 1e5)
    assert summary["conserved_drift_kJmol_per_ns"] == pytest.approx(2000.0)


def test_quarter_means_ramp_increases() -> None:
    assert conv.quarter_means(np.arange(8.0)) == [0.5, 2.5, 4.5, 6.5]


# --- command line -----------------------------------------------------------------


def test_parse_args_output_defaults_to_apoe_fh(tmp_path: Path) -> None:
    args = conv.parse_args(["--downloads", str(tmp_path)])
    assert args.output == conv.DEFAULT_OUTPUT_DIR
    assert args.downloads == tmp_path


def test_tool_versions_lists_pinned_packages() -> None:
    versions = conv.tool_versions()
    assert versions["numpy"] == np.__version__
    assert {"python", "MDAnalysis", "panedr", "pandas"} <= versions.keys()


def test_print_report_small_run_prints_summary(
    capsys: pytest.CaptureFixture[str],
) -> None:
    n = 8
    text = {name: ["1.0"] * n for name in (c.name for c in conv.ALL_COLUMNS)}
    text["time"] = [f"{i * 100.0:.1f}" for i in range(n)]
    conv.print_report("toy", text, {"extra_value": 2.5})
    out = capsys.readouterr().out
    assert "== toy (8 frames) ==" in out
    assert "extra_value: 2.5" in out


@pytest.mark.skipif(
    "MD_SAMPLE_DOWNLOADS" not in os.environ,
    reason="set MD_SAMPLE_DOWNLOADS to the folder with the Zenodo files",
)
def test_main_real_downloads_reproduce_committed_files(tmp_path: Path) -> None:
    """Covers read_energies, load_topology, iterate_frames, structure_series,
    write_frame0_pdb, convert_run and main against the committed outputs."""
    downloads = Path(os.environ["MD_SAMPLE_DOWNLOADS"])
    assert conv.main(["--downloads", str(downloads), "--output", str(tmp_path)]) == 0
    produced = sorted(p.name for p in tmp_path.iterdir())
    assert produced == sorted(p.name for p in conv.DEFAULT_OUTPUT_DIR.iterdir())
    for name in produced:
        committed = (conv.DEFAULT_OUTPUT_DIR / name).read_bytes()
        assert (tmp_path / name).read_bytes() == committed, name


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "-rs", "-p", "no:cacheprovider"]))
