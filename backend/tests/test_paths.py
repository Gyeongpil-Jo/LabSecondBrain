"""Tests for vault and external path resolution (docs 02 chapter 1)."""

import os
import unicodedata
from pathlib import Path

import pytest

from backend.core import paths
from backend.core.paths import (
    ExternalPathError,
    ExternalRoot,
    ExternalRoots,
    VaultPathConfig,
    VaultPathError,
    is_safe_name,
    resolve_external_path,
    resolve_vault_path,
    safe_filename,
)

KOREAN_NFC = unicodedata.normalize("NFC", "측정 노트")
KOREAN_NFD = unicodedata.normalize("NFD", KOREAN_NFC)
ATTACHMENTS = "_attachments"


@pytest.fixture
def config(vault_dir: Path) -> VaultPathConfig:
    return VaultPathConfig(root=vault_dir, attachment_dirs=(ATTACHMENTS,))


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _code(rel: str, config: VaultPathConfig, purpose: str = "read") -> str:
    with pytest.raises(VaultPathError) as excinfo:
        resolve_vault_path(rel, purpose=purpose, config=config)  # type: ignore[arg-type]
    assert excinfo.value.rel == rel
    return excinfo.value.code


# --- vault paths: happy paths -------------------------------------------------


def test_resolve_existing_note_returns_rel_disk_rel_and_abs_path(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "20_Measurements" / "S12.md")

    resolved = resolve_vault_path("20_Measurements/S12.md", config=config)

    assert resolved.rel == "20_Measurements/S12.md"
    assert resolved.disk_rel == "20_Measurements/S12.md"
    assert resolved.abs_path == Path(os.path.realpath(vault_dir)) / resolved.disk_rel
    assert resolved.exists is True
    assert resolved.ext == ".md"


def test_resolve_create_missing_note_returns_not_existing_nfc_path(
    config: VaultPathConfig,
) -> None:
    resolved = resolve_vault_path(
        f"00_Inbox/{KOREAN_NFD}.md", purpose="create", config=config
    )

    assert resolved.exists is False
    assert resolved.rel == f"00_Inbox/{KOREAN_NFC}.md"
    assert resolved.disk_rel == resolved.rel


def test_resolve_uppercase_extension_is_reported_lowercase(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "Note.MD")

    resolved = resolve_vault_path("Note.MD", purpose="write", config=config)

    assert resolved.ext == ".md"


def test_resolve_file_without_extension_has_empty_ext(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "README")

    assert resolve_vault_path("README", config=config).ext == ""


def test_config_resolves_root_symlink_once(tmp_path: Path) -> None:
    real_root = tmp_path / "real_vault"
    _write(real_root / "a.md")
    link_root = tmp_path / "vault_link"
    link_root.symlink_to(real_root, target_is_directory=True)

    resolved = resolve_vault_path("a.md", config=VaultPathConfig(root=link_root))

    assert resolved.abs_path == Path(os.path.realpath(real_root)) / "a.md"


# --- vault paths: syntax rejections -------------------------------------------


def test_resolve_empty_path_raises_path_empty(config: VaultPathConfig) -> None:
    assert _code("", config) == "path_empty"


@pytest.mark.parametrize(
    "rel",
    ["a/" * 600 + "b.md", "a" * 256 + ".md", "dir/" + "가" * 90 + ".md"],
)
def test_resolve_overlong_path_raises_path_too_long(
    config: VaultPathConfig, rel: str
) -> None:
    assert _code(rel, config) == "path_too_long"


@pytest.mark.parametrize("rel", ["a\x00.md", "a\nb.md", "a\x1fb.md", "a\x7fb.md"])
def test_resolve_control_character_raises_path_control_char(
    config: VaultPathConfig, rel: str
) -> None:
    assert _code(rel, config) == "path_control_char"


@pytest.mark.parametrize("rel", ["a\\b.md", "..\\x.md", "notes\\..\\..\\x.md"])
def test_resolve_backslash_raises_path_backslash(
    config: VaultPathConfig, rel: str
) -> None:
    assert _code(rel, config) == "path_backslash"


@pytest.mark.parametrize(
    "rel", ["/etc/passwd", "~/notes.md", "C:/x.md", "c:x.md", "//server/x.md"]
)
def test_resolve_absolute_path_raises_path_absolute(
    config: VaultPathConfig, rel: str
) -> None:
    assert _code(rel, config) == "path_absolute"


@pytest.mark.parametrize(
    "rel", ["../x.md", "a/../b.md", "a/..", "./a.md", "a/./b.md", "a//b.md", "a/"]
)
def test_resolve_traversal_raises_path_traversal(
    config: VaultPathConfig, rel: str
) -> None:
    assert _code(rel, config) == "path_traversal"


@pytest.mark.parametrize(
    "rel",
    [
        ".git/config",
        ".labsb/vault.yaml",
        ".obsidian/app.json",
        ".trash/old.md",
        "notes/.hidden.md",
        ".lsb-123.tmp",
    ],
)
@pytest.mark.parametrize("purpose", ["read", "write", "create"])
def test_resolve_dot_component_raises_path_dot_component(
    config: VaultPathConfig, vault_dir: Path, rel: str, purpose: str
) -> None:
    _write(vault_dir / rel)

    assert _code(rel, config, purpose) == "path_dot_component"


# --- vault paths: symlinks ----------------------------------------------------


def test_resolve_file_symlink_leaving_vault_raises_path_symlink(
    config: VaultPathConfig, vault_dir: Path, tmp_path: Path
) -> None:
    outside = _write(tmp_path / "outside" / "secret.md")
    (vault_dir / "leak.md").symlink_to(outside)

    assert _code("leak.md", config) == "path_symlink"
    assert _code("leak.md", config, "write") == "path_symlink"


def test_resolve_directory_symlink_leaving_vault_raises_path_symlink(
    config: VaultPathConfig, vault_dir: Path, tmp_path: Path
) -> None:
    _write(tmp_path / "outside" / "secret.md")
    (vault_dir / "linked").symlink_to(tmp_path / "outside", target_is_directory=True)

    assert _code("linked/secret.md", config) == "path_symlink"
    assert _code("linked/new.md", config, "create") == "path_symlink"


def test_resolve_symlink_inside_vault_is_not_followed(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "real.md")
    (vault_dir / "alias.md").symlink_to(vault_dir / "real.md")
    (vault_dir / "sub").symlink_to(vault_dir, target_is_directory=True)

    assert _code("alias.md", config) == "path_symlink"
    assert _code("sub/real.md", config) == "path_symlink"


def test_resolve_dangling_symlink_raises_path_symlink(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    (vault_dir / "dangling.md").symlink_to(vault_dir / "missing.md")

    assert _code("dangling.md", config, "create") == "path_symlink"


# --- vault paths: NFC and disk spelling ---------------------------------------


def test_resolve_nfd_input_resolves_to_nfc_name(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / f"{KOREAN_NFC}.md")

    resolved = resolve_vault_path(f"{KOREAN_NFD}.md", config=config)

    assert resolved.rel == f"{KOREAN_NFC}.md"
    assert unicodedata.is_normalized("NFC", resolved.rel)
    assert resolved.exists is True


def test_resolve_nfd_name_on_disk_is_opened_with_disk_spelling(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    folder = vault_dir / KOREAN_NFD
    _write(folder / f"{KOREAN_NFD}.md")
    disk_folder = os.listdir(vault_dir)[0]
    disk_file = os.listdir(vault_dir / disk_folder)[0]

    resolved = resolve_vault_path(f"{KOREAN_NFC}/{KOREAN_NFC}.md", config=config)

    assert resolved.rel == f"{KOREAN_NFC}/{KOREAN_NFC}.md"
    assert resolved.disk_rel == f"{disk_folder}/{disk_file}"
    assert resolved.abs_path.read_text(encoding="utf-8") == "x"


def test_resolve_two_names_with_same_nfc_raises_path_ambiguous(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / f"{KOREAN_NFC}.md", "nfc")
    _write(vault_dir / f"{KOREAN_NFD}.md", "nfd")
    if len(os.listdir(vault_dir)) < 2:
        pytest.skip("file system treats NFC and NFD names as the same entry")

    assert _code(f"{KOREAN_NFC}.md", config) == "path_ambiguous"


def test_resolve_listing_with_nfc_and_nfd_twins_raises_path_ambiguous(
    config: VaultPathConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Normalization-insensitive file systems (APFS) cannot hold both names, so
    # the directory listing is simulated.
    twins = [f"{KOREAN_NFC}.md", f"{KOREAN_NFD}.md"]
    monkeypatch.setattr(paths, "_list_names", lambda directory: twins)

    assert _code(f"{KOREAN_NFD}.md", config) == "path_ambiguous"


def test_resolve_wrong_case_raises_path_not_found(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "Notes" / "Alpha.md")

    assert _code("notes/Alpha.md", config) == "path_not_found"
    assert _code("Notes/alpha.md", config, "write") == "path_not_found"


# --- vault paths: existence and kind ------------------------------------------


@pytest.mark.parametrize("purpose", ["read", "write"])
def test_resolve_missing_file_raises_path_not_found(
    config: VaultPathConfig, purpose: str
) -> None:
    assert _code("missing/nothing.md", config, purpose) == "path_not_found"


def test_resolve_file_used_as_folder_raises_path_not_found(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "a.md")

    assert _code("a.md/b.md", config) == "path_not_found"
    assert _code("a.md/b.md", config, "create") == "path_not_found"


@pytest.mark.parametrize("purpose", ["read", "write", "create"])
def test_resolve_directory_raises_path_is_directory(
    config: VaultPathConfig, vault_dir: Path, purpose: str
) -> None:
    (vault_dir / "folder.md").mkdir()

    assert _code("folder.md", config, purpose) == "path_is_directory"


# --- vault paths: write extensions --------------------------------------------


@pytest.mark.parametrize(
    "rel",
    [
        "notes/a.md",
        "a.canvas",
        "Dashboards/Lineage.CANVAS",
        f"{ATTACHMENTS}/Analysis_Plots/S12.raman.png",
        f"{ATTACHMENTS}/x.PNG",
        "_Attachments/PPT_Imports/deck/slide-07.png",
    ],
)
def test_resolve_create_allowed_extension_succeeds(
    config: VaultPathConfig, rel: str
) -> None:
    assert resolve_vault_path(rel, purpose="create", config=config).exists is False


@pytest.mark.parametrize(
    "rel", ["notes/plot.png", "a.txt", "a.yaml", "a.py", "Makefile", "a.md.bak"]
)
@pytest.mark.parametrize("purpose", ["write", "create"])
def test_resolve_write_disallowed_extension_raises_ext_not_writable(
    config: VaultPathConfig, vault_dir: Path, rel: str, purpose: str
) -> None:
    if purpose == "write":
        _write(vault_dir / rel)

    assert _code(rel, config, purpose) == "ext_not_writable"


def test_resolve_read_of_non_writable_extension_is_allowed(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "notes" / "data.txt")

    assert resolve_vault_path("notes/data.txt", config=config).ext == ".txt"


def test_resolve_png_outside_attachments_without_roles_is_not_writable(
    vault_dir: Path,
) -> None:
    bare = VaultPathConfig(root=vault_dir)

    assert _code(f"{ATTACHMENTS}/x.png", bare, "create") == "ext_not_writable"


# --- vault paths: new names ---------------------------------------------------


@pytest.mark.parametrize(
    "rel",
    [
        "note:x.md",
        "what?.md",
        "a#b.md",
        "x[1].md",
        "pipe|.md",
        "-lead.md",
        " space.md",
        "trailing dot./a.md",
        "trailing space /a.md",
        "CON.md",
        "nul.md",
        "com1.canvas",
    ],
)
def test_resolve_create_unsafe_name_raises_path_unsafe_name(
    config: VaultPathConfig, rel: str
) -> None:
    assert _code(rel, config, "create") == "path_unsafe_name"


def test_resolve_existing_unsafe_name_can_be_read_and_written(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "odd#name [1].md")

    assert resolve_vault_path("odd#name [1].md", config=config).exists
    assert resolve_vault_path("odd#name [1].md", purpose="write", config=config)


def test_resolve_create_case_variant_of_sibling_raises_path_case_conflict(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "Notes" / "Alpha.md")

    assert _code("Notes/alpha.md", config, "create") == "path_case_conflict"
    assert _code("notes/new.md", config, "create") == "path_case_conflict"


def test_resolve_create_existing_file_reports_exists(
    config: VaultPathConfig, vault_dir: Path
) -> None:
    _write(vault_dir / "a.md")

    assert resolve_vault_path("a.md", purpose="create", config=config).exists is True


# --- safe_filename and is_safe_name -------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Lab meeting: 10/06 [draft]", "Lab meeting 10 06 draft"),
        ("  ..--Hidden title  ", "Hidden title"),
        ("a\tb\n\nc", "a b c"),
        ("ends with dots...", "ends with dots"),
        ("Graphene #3 | Raman?", "Graphene 3 Raman"),
        (KOREAN_NFD, KOREAN_NFC),
    ],
)
def test_safe_filename_cleans_external_text(text: str, expected: str) -> None:
    assert safe_filename(text) == expected


def test_safe_filename_truncates_at_code_point_boundary() -> None:
    result = safe_filename("가" * 50)

    assert result == "가" * 40
    assert len(result.encode("utf-8")) == 120


def test_safe_filename_truncation_strips_new_trailing_space_and_dot() -> None:
    result = safe_filename("a" * 118 + " .tail")

    assert result == "a" * 118


@pytest.mark.parametrize("text", ["", "   ", "...", "///", "CON", "lpt9", "aux.txt"])
def test_safe_filename_empty_or_device_name_returns_fallback(text: str) -> None:
    assert safe_filename(text) == "untitled"
    assert safe_filename(text, fallback="deck") == "deck"


@pytest.mark.parametrize(
    "text",
    ["-x", ". hidden", "a<b>c", 'q"uote', "x*y", "^caret", "\x00\x1f\x7f", "가 . "],
)
def test_safe_filename_result_is_always_safe(text: str) -> None:
    assert is_safe_name(safe_filename(text))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("S12-raman.md", True),
        (f"{KOREAN_NFC}.md", True),
        ("", False),
        (".hidden", False),
        ("-dash", False),
        ("end.", False),
        ("end ", False),
        ("PRN", False),
        ("prn.md", False),
        ("console.md", True),
        ("a/b", False),
    ],
)
def test_is_safe_name_applies_new_name_rule(name: str, expected: bool) -> None:
    assert is_safe_name(name) is expected


# --- external paths -----------------------------------------------------------


@pytest.fixture
def raw_root(tmp_path: Path) -> Path:
    root = tmp_path / "raw"
    _write(root / "Raman" / "2026-10-06" / "S12.csv", "1,2\n")
    return root


@pytest.fixture
def roots(raw_root: Path, tmp_path: Path) -> ExternalRoots:
    ppt_root = tmp_path / "ppt_watch"
    _write(ppt_root / "TBG" / "LabMeeting-261006.pptx")
    return ExternalRoots(
        raw=ExternalRoot(path=raw_root, host_display="/Users/me/lab/raw"),
        ppt_watch=ExternalRoot(path=ppt_root),
    )


def _external_code(value: str, roots: ExternalRoots) -> str:
    with pytest.raises(ExternalPathError) as excinfo:
        resolve_external_path("raw", value, roots=roots)
    assert excinfo.value.value == value
    return excinfo.value.code


def test_external_file_returns_rel_abs_kind_and_display(
    roots: ExternalRoots, raw_root: Path
) -> None:
    result = resolve_external_path("raw", "Raman/2026-10-06/S12.csv", roots=roots)

    assert result.rel == "Raman/2026-10-06/S12.csv"
    assert result.abs_path == Path(os.path.realpath(raw_root)) / result.rel
    assert result.kind == "file"
    assert result.display == "/Users/me/lab/raw/Raman/2026-10-06/S12.csv"


def test_external_directory_has_dir_kind(roots: ExternalRoots) -> None:
    assert resolve_external_path("raw", "Raman/2026-10-06", roots=roots).kind == "dir"


def test_external_display_without_host_path_uses_absolute_root(
    roots: ExternalRoots, tmp_path: Path
) -> None:
    result = resolve_external_path(
        "ppt_watch", "TBG/LabMeeting-261006.pptx", roots=roots
    )

    assert result.display == f"{tmp_path / 'ppt_watch'}/TBG/LabMeeting-261006.pptx"
    assert result.kind == "file"


def test_external_display_with_windows_host_path_uses_backslashes(
    raw_root: Path, roots: ExternalRoots
) -> None:
    windows = ExternalRoots(
        raw=ExternalRoot(path=raw_root, host_display="D:\\lab\\raw\\"),
        ppt_watch=roots.ppt_watch,
    )

    result = resolve_external_path("raw", "Raman/2026-10-06/S12.csv", roots=windows)

    assert result.display == "D:\\lab\\raw\\Raman\\2026-10-06\\S12.csv"


@pytest.mark.parametrize("value", ["", "   ", "⟦?⟧", " ⟦?⟧ "])
def test_external_empty_or_uncertain_value_raises_raw_missing(
    roots: ExternalRoots, value: str
) -> None:
    assert _external_code(value, roots) == "raw_missing"


@pytest.mark.parametrize(
    "value",
    ["/data/raw/x.csv", "~/x.csv", "D:\\data\\x.csv", "d:/data/x.csv", "\\\\srv\\x"],
)
def test_external_absolute_value_raises_raw_absolute(
    roots: ExternalRoots, value: str
) -> None:
    assert _external_code(value, roots) == "raw_absolute"


def test_external_backslash_raises_raw_backslash(roots: ExternalRoots) -> None:
    assert _external_code("Raman\\S12.csv", roots) == "raw_backslash"


@pytest.mark.parametrize("value", ["../secret.csv", "Raman/../../x.csv", "a/.."])
def test_external_parent_component_raises_raw_traversal(
    roots: ExternalRoots, value: str
) -> None:
    assert _external_code(value, roots) == "raw_traversal"


@pytest.mark.parametrize("value", ["a\x00b.csv", "Raman/\nS12.csv", "a\x7f"])
def test_external_control_character_raises_raw_control_char(
    roots: ExternalRoots, value: str
) -> None:
    assert _external_code(value, roots) == "raw_control_char"


def test_external_symlink_leaving_root_raises_raw_outside_root(
    roots: ExternalRoots, raw_root: Path, tmp_path: Path
) -> None:
    _write(tmp_path / "elsewhere" / "secret.csv")
    (raw_root / "escape").symlink_to(tmp_path / "elsewhere", target_is_directory=True)

    assert _external_code("escape/secret.csv", roots) == "raw_outside_root"


def test_external_symlink_inside_root_is_allowed(
    roots: ExternalRoots, raw_root: Path
) -> None:
    (raw_root / "latest").symlink_to(
        raw_root / "Raman" / "2026-10-06", target_is_directory=True
    )

    result = resolve_external_path("raw", "latest/S12.csv", roots=roots)

    assert result.kind == "file"
    assert result.abs_path.read_text(encoding="utf-8") == "1,2\n"


def test_external_missing_file_raises_raw_not_found(roots: ExternalRoots) -> None:
    assert _external_code("Raman/2026-10-06/missing.csv", roots) == "raw_not_found"


def test_external_nfd_value_resolves_to_nfc_rel(
    roots: ExternalRoots, raw_root: Path
) -> None:
    _write(raw_root / f"{KOREAN_NFC}.csv")

    result = resolve_external_path("raw", f"{KOREAN_NFD}.csv", roots=roots)

    assert result.rel == f"{KOREAN_NFC}.csv"
    assert result.kind == "file"


def test_external_nfd_name_on_disk_is_found_from_nfc_value(
    roots: ExternalRoots, raw_root: Path
) -> None:
    _write(raw_root / KOREAN_NFD / "a.csv")

    result = resolve_external_path("raw", f"{KOREAN_NFC}/a.csv", roots=roots)

    assert result.rel == f"{KOREAN_NFC}/a.csv"
    assert result.abs_path.is_file()


def test_external_dot_and_empty_components_are_normalized(
    roots: ExternalRoots,
) -> None:
    result = resolve_external_path("raw", "./Raman//2026-10-06/", roots=roots)

    assert result.rel == "Raman/2026-10-06"
    assert result.kind == "dir"
