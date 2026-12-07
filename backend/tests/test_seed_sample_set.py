"""``SEED_SAMPLE_SET``: which bundled sample set an empty vault is seeded with.

The app defaults to ``md`` (protein MD, ``computational-sim``); the tests pin
``tbg`` (``sample_vault/``, ``evidence-lab``) in ``conftest.app_environ`` and
``e2e/compose.env``. The deployment files must agree with ``backend.settings``.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Final, get_args

import pytest

from backend.app_context import (
    SAMPLE_SET_PROFILES,
    SAMPLE_VAULT_DIRS,
    build_context,
    sample_vault_dir,
    sample_vault_profiles,
    seed_foreign_profiles,
)
from backend.settings import (
    DEFAULT_ACTIVE_PROFILE,
    DEFAULT_PPT_WATCH_PATH,
    DEFAULT_RAW_DATA_PATH,
    DEFAULT_SEED_SAMPLE_SET,
    REPO_ROOT,
    SampleSet,
    build_settings,
)
from backend.tests.conftest import app_environ

SKIPPED_SEED_NAMES: Final = frozenset({".DS_Store"})
MD_ENVIRON: Final = {
    "SEED_SAMPLE_SET": "md",
    "ACTIVE_PROFILE": "computational-sim",
    "RAW_DATA_PATH": str(REPO_ROOT / "sample_raw_data_md"),
    "PPT_WATCH_PATH": str(REPO_ROOT / "sample_ppt_watch_md"),
}
TBG_PIN: Final = {
    "SEED_SAMPLE_SET": "tbg",
    "ACTIVE_PROFILE": "evidence-lab",
    "RAW_DATA_PATH": "./sample_raw_data",
    "PPT_WATCH_PATH": "./sample_ppt_watch",
}


def _seed_files(root: Path) -> dict[str, bytes]:
    """Regular files under ``root`` by NFC relative path (what seeding copies)."""
    return {
        unicodedata.normalize("NFC", path.relative_to(root).as_posix()): (
            path.read_bytes()
        )
        for path in root.rglob("*")
        if path.is_file()
        and not path.is_symlink()
        and path.name not in SKIPPED_SEED_NAMES
    }


def _env_file_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, _, value = stripped.partition("=")
            values[key.strip()] = value.strip()
    return values


def _compose_default(variable: str) -> set[str]:
    """Every ``${VARIABLE:-default}`` default written in docker-compose.yml."""
    text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    return set(re.findall(r"\$\{" + re.escape(variable) + r":-([^}]*)\}", text))


def _seeded_vault(tmp_path: Path, overrides: dict[str, str]) -> Path:
    """Build and close an app context over an empty vault; return the vault."""
    vault, state, profiles = tmp_path / "vault", tmp_path / "state", tmp_path / "up"
    for folder in (vault, state, profiles):
        folder.mkdir()
    ctx = build_context(
        build_settings(app_environ(vault, state, profiles, **overrides))
    )
    try:
        assert ctx.vault_state.condition == "initialized"
    finally:
        ctx.close()
    return vault


# --- the seed folder of each set ------------------------------------------------------


def test_sample_set_md_selects_sample_vault_md() -> None:
    assert sample_vault_dir("md") == REPO_ROOT / "sample_vault_md"


def test_sample_set_tbg_selects_sample_vault() -> None:
    assert sample_vault_dir("tbg") == REPO_ROOT / "sample_vault"


@pytest.mark.parametrize("sample_set", get_args(SampleSet))
def test_every_sample_set_has_existing_seed_folder(sample_set: SampleSet) -> None:
    assert sample_set in SAMPLE_VAULT_DIRS
    assert sample_vault_dir(sample_set).is_dir()


def test_sample_set_md_declares_only_computational_sim() -> None:
    assert sample_vault_profiles("md") == ("computational-sim",)


def test_sample_set_tbg_declares_evidence_lab_first_and_every_builtin_profile() -> None:
    profiles = sample_vault_profiles("tbg")

    assert profiles[0] == TBG_PIN["ACTIVE_PROFILE"]
    builtin = {path.name for path in (REPO_ROOT / "profiles").iterdir()}
    assert set(profiles) == builtin


@pytest.mark.parametrize("sample_set", get_args(SampleSet))
def test_every_sample_set_declares_profiles(sample_set: SampleSet) -> None:
    assert SAMPLE_SET_PROFILES[sample_set]


def test_seed_foreign_profiles_of_md_are_the_other_builtin_profiles() -> None:
    assert set(seed_foreign_profiles("md")) == {"evidence-lab", "device-lineage-eln"}


def test_seed_foreign_profiles_of_tbg_is_empty() -> None:
    assert seed_foreign_profiles("tbg") == ()


def test_default_sample_set_profile_is_default_active_profile() -> None:
    assert sample_vault_profiles(DEFAULT_SEED_SAMPLE_SET)[0] == DEFAULT_ACTIVE_PROFILE


def test_default_sample_set_is_md() -> None:
    assert DEFAULT_SEED_SAMPLE_SET == "md"
    assert build_settings({}).seed_sample_set == "md"


# --- seeding an empty vault -----------------------------------------------------------


def test_empty_vault_with_md_set_is_seeded_from_sample_vault_md(
    tmp_path: Path,
) -> None:
    md_seed = _seed_files(sample_vault_dir("md"))
    tbg_only = set(_seed_files(sample_vault_dir("tbg"))) - set(md_seed)

    vault = _seeded_vault(tmp_path, MD_ENVIRON)

    seeded = _seed_files(vault)
    assert md_seed.items() <= seeded.items()
    assert not tbg_only & set(seeded)


def test_empty_vault_with_tbg_set_is_seeded_from_sample_vault(tmp_path: Path) -> None:
    tbg_seed = _seed_files(sample_vault_dir("tbg"))

    vault = _seeded_vault(tmp_path, {"SEED_SAMPLE_SET": "tbg"})

    assert tbg_seed.items() <= _seed_files(vault).items()


def test_old_env_without_seed_sample_set_leaves_new_empty_vault_unseeded(
    tmp_path: Path,
) -> None:
    """An old ``.env``: ``evidence-lab`` and no ``SEED_SAMPLE_SET`` (md default)."""
    vault, state, profiles = tmp_path / "vault", tmp_path / "state", tmp_path / "up"
    for folder in (vault, state, profiles):
        folder.mkdir()
    environ = app_environ(vault, state, profiles, ACTIVE_PROFILE="evidence-lab")
    del environ["SEED_SAMPLE_SET"]

    ctx = build_context(build_settings(environ))
    try:
        status = ctx.vault_state.status()
        assert (status.vault, status.reason) == (
            "unavailable",
            "seed_profile_mismatch",
        )
    finally:
        ctx.close()
    assert list(vault.iterdir()) == []


def test_md_set_with_unlisted_profile_is_still_seeded(tmp_path: Path) -> None:
    vault = _seeded_vault(tmp_path, {**MD_ENVIRON, "ACTIVE_PROFILE": "my-clone"})

    assert (vault / "25_Sim_Runs").is_dir()


def test_tbg_set_with_computational_sim_active_is_still_seeded(tmp_path: Path) -> None:
    vault = _seeded_vault(tmp_path, {"ACTIVE_PROFILE": "computational-sim"})

    assert (vault / "25_Sim_Runs").is_dir()


def test_test_environ_pins_tbg_sample_set(tmp_path: Path) -> None:
    settings = build_settings(app_environ(tmp_path, tmp_path, tmp_path))

    assert settings.seed_sample_set == "tbg"
    assert settings.active_profile == "evidence-lab"
    assert settings.raw_data_path == REPO_ROOT / "sample_raw_data"
    assert settings.ppt_watch_path == REPO_ROOT / "sample_ppt_watch"


# --- deployment files agree with the settings defaults --------------------------------


def test_env_example_values_match_settings_defaults() -> None:
    values = _env_file_values(REPO_ROOT / "env.example")

    assert values["SEED_SAMPLE_SET"] == DEFAULT_SEED_SAMPLE_SET
    assert values["ACTIVE_PROFILE"] == DEFAULT_ACTIVE_PROFILE
    assert values["RAW_DATA_PATH"] == DEFAULT_RAW_DATA_PATH
    assert values["PPT_WATCH_PATH"] == DEFAULT_PPT_WATCH_PATH


@pytest.mark.parametrize(
    ("variable", "default"),
    [
        ("SEED_SAMPLE_SET", DEFAULT_SEED_SAMPLE_SET),
        ("ACTIVE_PROFILE", DEFAULT_ACTIVE_PROFILE),
        ("RAW_DATA_PATH", DEFAULT_RAW_DATA_PATH),
        ("PPT_WATCH_PATH", DEFAULT_PPT_WATCH_PATH),
    ],
)
def test_compose_defaults_match_settings_defaults(variable: str, default: str) -> None:
    assert _compose_default(variable) == {default}


def test_e2e_compose_env_pins_tbg_sample_set() -> None:
    values = _env_file_values(REPO_ROOT / "e2e" / "compose.env")

    assert {key: values.get(key) for key in TBG_PIN} == TBG_PIN
