"""Runtime settings from the process environment (docs 07 chapter 2, overview 6)."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from backend.settings import (
    DEFAULT_ACTIVE_PROFILE,
    DEFAULT_ALLOWED_HOSTS,
    DEFAULT_PPT_WATCH_PATH,
    DEFAULT_RAW_DATA_PATH,
    DEFAULT_SEED_SAMPLE_VAULT,
    REPO_ROOT,
    HostPaths,
    Settings,
    SettingsError,
    build_settings,
)

SENTINEL_KEY = "sk-ant-test-SENTINEL"

CONTAINER_ENVIRON: dict[str, str] = {
    "VAULT_PATH": "/data/vault",
    "RAW_DATA_PATH": "/data/raw",
    "PPT_WATCH_PATH": "/data/ppt_watch",
    "USER_PROFILES_PATH": "/data/user_profiles",
    "STATE_PATH": "/data/state",
    "VAULT_HOST_PATH": "~/Research/My Vault",
    "RAW_DATA_HOST_PATH": "./sample_raw_data",
    "PPT_WATCH_HOST_PATH": "D:\\Lab\\PPT",
    "USER_PROFILES_HOST_PATH": "./data/user_profiles",
    "CLAUDE_MODEL": "claude-opus-5-5",
    "ACTIVE_PROFILE": "my-clone",
    "SEED_SAMPLE_VAULT": "false",
    "TZ": "Europe/Berlin",
    "WATCH_MODE": "poll",
    "ALLOWED_HOSTS": "localhost,127.0.0.1,[::1],lab-pc.local",
}


def _problem_variables(error: SettingsError) -> set[str]:
    return {problem.variable for problem in error.problems}


def _env_file_values(path: Path) -> dict[str, str]:
    """``KEY=value`` lines of an env file; comments and blank lines skipped."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, _, value = stripped.partition("=")
            values[key.strip()] = value.strip()
    return values


def _compose_defaults(variable: str) -> set[str]:
    """Every ``${VARIABLE:-default}`` default written in docker-compose.yml."""
    text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    return set(re.findall(r"\$\{" + re.escape(variable) + r":-([^}]*)\}", text))


def test_empty_environ_uses_local_defaults(tmp_path: Path) -> None:
    settings = build_settings({}, base_dir=tmp_path)

    assert settings.vault_path == tmp_path / "data" / "vault"
    assert settings.raw_data_path == tmp_path / "sample_raw_data"
    assert settings.ppt_watch_path == tmp_path / "sample_ppt_watch"
    assert settings.user_profiles_path == tmp_path / "data" / "user_profiles"
    assert settings.state_path == tmp_path / "data" / "state"
    assert settings.allowed_hosts == ("localhost", "127.0.0.1", "[::1]")
    assert settings.allowed_hosts == DEFAULT_ALLOWED_HOSTS
    assert settings.app_port == 8080
    assert settings.watch_mode == "auto"
    assert settings.seed_sample_vault is True
    assert settings.claude_model == "claude-sonnet-5-5"
    assert settings.active_profile == "computational-sim"
    assert settings.timezone == "Asia/Seoul"
    assert settings.dev is False


def test_default_base_dir_is_repository_root() -> None:
    settings = build_settings({})

    assert settings.vault_path == REPO_ROOT / "data" / "vault"
    assert (REPO_ROOT / "env.example").is_file()


def test_missing_host_path_variables_show_absolute_local_paths(
    tmp_path: Path,
) -> None:
    settings = build_settings({}, base_dir=tmp_path)

    assert settings.host_paths == HostPaths(
        vault=str(tmp_path / "data" / "vault"),
        raw=str(tmp_path / "sample_raw_data"),
        ppt_watch=str(tmp_path / "sample_ppt_watch"),
        user_profiles=str(tmp_path / "data" / "user_profiles"),
    )


def test_container_environ_values_are_used(tmp_path: Path) -> None:
    settings = build_settings(CONTAINER_ENVIRON, base_dir=tmp_path)

    assert settings.vault_path == Path("/data/vault")
    assert settings.raw_data_path == Path("/data/raw")
    assert settings.ppt_watch_path == Path("/data/ppt_watch")
    assert settings.user_profiles_path == Path("/data/user_profiles")
    assert settings.state_path == Path("/data/state")
    assert settings.claude_model == "claude-opus-5-5"
    assert settings.active_profile == "my-clone"
    assert settings.seed_sample_vault is False
    assert settings.timezone == "Europe/Berlin"
    assert settings.watch_mode == "poll"
    assert settings.allowed_hosts == ("localhost", "127.0.0.1", "[::1]", "lab-pc.local")


def test_host_path_variables_are_kept_verbatim(tmp_path: Path) -> None:
    settings = build_settings(CONTAINER_ENVIRON, base_dir=tmp_path)

    assert settings.host_paths == HostPaths(
        vault="~/Research/My Vault",
        raw="./sample_raw_data",
        ppt_watch="D:\\Lab\\PPT",
        user_profiles="./data/user_profiles",
    )


def test_relative_path_is_resolved_from_base_dir(tmp_path: Path) -> None:
    settings = build_settings({"VAULT_PATH": "notes/../my vault/"}, base_dir=tmp_path)

    assert settings.vault_path == tmp_path / "my vault"


def test_tilde_path_expands_with_environ_home(tmp_path: Path) -> None:
    home = tmp_path / "home"
    environ = {"HOME": str(home), "RAW_DATA_PATH": "~/raw", "STATE_PATH": "~"}

    settings = build_settings(environ, base_dir=tmp_path / "repo")

    assert settings.raw_data_path == home / "raw"
    assert settings.state_path == home


def test_blank_values_fall_back_to_defaults(tmp_path: Path) -> None:
    environ = {
        "VAULT_PATH": "  ",
        "CLAUDE_MODEL": " ",
        "ACTIVE_PROFILE": "",
        "SEED_SAMPLE_VAULT": "",
        "TZ": "",
        "WATCH_MODE": "",
        "APP_PORT": "",
        "LSB_DEV": "",
        "RAW_DATA_HOST_PATH": "",
    }

    settings = build_settings(environ, base_dir=tmp_path)

    assert settings.vault_path == tmp_path / "data" / "vault"
    assert settings.claude_model == "claude-sonnet-5-5"
    assert settings.active_profile == "computational-sim"
    assert settings.seed_sample_vault is True
    assert settings.timezone == "Asia/Seoul"
    assert settings.watch_mode == "auto"
    assert settings.app_port == 8080
    assert settings.dev is False
    assert settings.host_paths.raw == str(tmp_path / "sample_raw_data")


def test_allowed_hosts_are_trimmed_lowercased_and_deduplicated(
    tmp_path: Path,
) -> None:
    environ = {"ALLOWED_HOSTS": " LocalHost , 127.0.0.1,localhost,,[0:0:0:0:0:0:0:1] "}

    settings = build_settings(environ, base_dir=tmp_path)

    assert settings.allowed_hosts == ("localhost", "127.0.0.1", "[::1]")


@pytest.mark.parametrize(
    "value",
    [
        "*",
        "localhost,*",
        "",
        " , ",
        "localhost:8080",
        "::1",
        "[::1]:8080",
        "http://localhost",
        "local host",
        "localhost.",
        "[fe80::1%en0]",
        "[not-ipv6]",
    ],
)
def test_invalid_allowed_hosts_raise_naming_variable(
    tmp_path: Path, value: str
) -> None:
    with pytest.raises(SettingsError) as caught:
        build_settings({"ALLOWED_HOSTS": value}, base_dir=tmp_path)

    assert _problem_variables(caught.value) == {"ALLOWED_HOSTS"}
    assert "ALLOWED_HOSTS" in str(caught.value)


@pytest.mark.parametrize("value", ["yes", "True", "1", "on", "FALSE"])
def test_boolean_other_than_true_or_false_raises(tmp_path: Path, value: str) -> None:
    with pytest.raises(SettingsError) as caught:
        build_settings({"SEED_SAMPLE_VAULT": value}, base_dir=tmp_path)

    assert _problem_variables(caught.value) == {"SEED_SAMPLE_VAULT"}


@pytest.mark.parametrize("value", ["inotify", "AUTO", "polling"])
def test_unknown_watch_mode_raises(tmp_path: Path, value: str) -> None:
    with pytest.raises(SettingsError) as caught:
        build_settings({"WATCH_MODE": value}, base_dir=tmp_path)

    assert _problem_variables(caught.value) == {"WATCH_MODE"}


@pytest.mark.parametrize("value", ["md", "tbg", "x"])
def test_stray_seed_sample_set_from_old_env_is_ignored(
    tmp_path: Path, value: str
) -> None:
    settings = build_settings({"SEED_SAMPLE_SET": value}, base_dir=tmp_path)

    assert settings == build_settings({}, base_dir=tmp_path)


@pytest.mark.parametrize("value", ["http", "0", "65536", "-1", "80.5", "８０８０"])
def test_invalid_app_port_raises(tmp_path: Path, value: str) -> None:
    with pytest.raises(SettingsError) as caught:
        build_settings({"APP_PORT": value}, base_dir=tmp_path)

    assert _problem_variables(caught.value) == {"APP_PORT"}


def test_app_port_is_parsed(tmp_path: Path) -> None:
    assert build_settings({"APP_PORT": " 18080 "}, base_dir=tmp_path).app_port == 18080


@pytest.mark.parametrize(("value", "expected"), [("1", True), ("0", False)])
def test_lsb_dev_flag_is_read(tmp_path: Path, value: str, expected: bool) -> None:
    assert build_settings({"LSB_DEV": value}, base_dir=tmp_path).dev is expected


def test_lsb_dev_other_value_raises(tmp_path: Path) -> None:
    with pytest.raises(SettingsError) as caught:
        build_settings({"LSB_DEV": "true"}, base_dir=tmp_path)

    assert _problem_variables(caught.value) == {"LSB_DEV"}


@pytest.mark.parametrize("value", ["Mars/Olympus_Mons", "Asia", "../etc/passwd"])
def test_unknown_time_zone_raises(tmp_path: Path, value: str) -> None:
    with pytest.raises(SettingsError) as caught:
        build_settings({"TZ": value}, base_dir=tmp_path)

    assert _problem_variables(caught.value) == {"TZ"}


def test_several_invalid_variables_are_all_reported(tmp_path: Path) -> None:
    environ = {
        "ALLOWED_HOSTS": "*",
        "WATCH_MODE": "x",
        "APP_PORT": "x",
        "TZ": "x",
        "SEED_SAMPLE_VAULT": "x",
    }

    with pytest.raises(SettingsError) as caught:
        build_settings(environ, base_dir=tmp_path)

    assert _problem_variables(caught.value) == {
        "ALLOWED_HOSTS",
        "WATCH_MODE",
        "APP_PORT",
        "TZ",
        "SEED_SAMPLE_VAULT",
    }


def test_api_key_in_environ_is_not_held_by_settings(tmp_path: Path) -> None:
    environ = {"ANTHROPIC_API_KEY": SENTINEL_KEY, "ANTHROPIC_AUTH_TOKEN": SENTINEL_KEY}

    settings = build_settings(environ, base_dir=tmp_path)

    assert SENTINEL_KEY not in repr(settings)
    field_names = {field.name for field in dataclasses.fields(Settings)}
    assert not any("key" in name or "token" in name for name in field_names)
    assert environ["ANTHROPIC_API_KEY"] == SENTINEL_KEY  # environ is not mutated


def test_settings_are_frozen(tmp_path: Path) -> None:
    settings = build_settings({}, base_dir=tmp_path)

    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.dev = True  # type: ignore[misc]


def test_default_paths_name_the_sample_folders() -> None:
    assert DEFAULT_RAW_DATA_PATH == "./sample_raw_data"
    assert DEFAULT_PPT_WATCH_PATH == "./sample_ppt_watch"
    assert (REPO_ROOT / DEFAULT_RAW_DATA_PATH).is_dir()
    assert (REPO_ROOT / DEFAULT_PPT_WATCH_PATH).is_dir()


def test_default_active_profile_is_the_builtin_profile() -> None:
    assert DEFAULT_ACTIVE_PROFILE == "computational-sim"
    assert (REPO_ROOT / "profiles" / DEFAULT_ACTIVE_PROFILE / "profile.yaml").is_file()


def test_env_example_values_match_settings_defaults() -> None:
    values = _env_file_values(REPO_ROOT / "env.example")

    assert values["ACTIVE_PROFILE"] == DEFAULT_ACTIVE_PROFILE
    assert values["RAW_DATA_PATH"] == DEFAULT_RAW_DATA_PATH
    assert values["PPT_WATCH_PATH"] == DEFAULT_PPT_WATCH_PATH
    assert values["SEED_SAMPLE_VAULT"] == str(DEFAULT_SEED_SAMPLE_VAULT).lower()
    assert "SEED_SAMPLE_SET" not in values


@pytest.mark.parametrize(
    ("variable", "default"),
    [
        ("ACTIVE_PROFILE", DEFAULT_ACTIVE_PROFILE),
        ("RAW_DATA_PATH", DEFAULT_RAW_DATA_PATH),
        ("PPT_WATCH_PATH", DEFAULT_PPT_WATCH_PATH),
        ("SEED_SAMPLE_VAULT", str(DEFAULT_SEED_SAMPLE_VAULT).lower()),
    ],
)
def test_compose_defaults_match_settings_defaults(variable: str, default: str) -> None:
    assert _compose_defaults(variable) == {default}


def test_compose_file_passes_no_seed_sample_set() -> None:
    text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert "SEED_SAMPLE_SET" not in text


def test_e2e_compose_env_pins_builtin_profile_and_sample_folders() -> None:
    values = _env_file_values(REPO_ROOT / "e2e" / "compose.env")

    assert values["ACTIVE_PROFILE"] == DEFAULT_ACTIVE_PROFILE
    assert values["RAW_DATA_PATH"] == DEFAULT_RAW_DATA_PATH
    assert values["PPT_WATCH_PATH"] == DEFAULT_PPT_WATCH_PATH
    assert "SEED_SAMPLE_SET" not in values
