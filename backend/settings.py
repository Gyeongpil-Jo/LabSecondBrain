"""Runtime settings built from the process environment (docs 07 chapter 2).

The application reads only the process environment: compose passes the variables
and local runs fall back to the local defaults below, so no ``.env`` file is read
here. ``ANTHROPIC_API_KEY`` is not part of the settings; ``claude_client`` takes it
from the environment at start-up (docs 04 chapter 6).
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, TypeVar, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.core.claude_client import resolve_model

REPO_ROOT: Final = Path(__file__).resolve().parent.parent

WatchMode = Literal["auto", "poll"]
SampleSet = Literal["md", "tbg"]
"""Bundled sample sets: ``md`` (protein MD, the default) and ``tbg`` (regression)."""

DEFAULT_VAULT_PATH: Final = "./data/vault"
DEFAULT_RAW_DATA_PATH: Final = "./sample_raw_data_md"
DEFAULT_PPT_WATCH_PATH: Final = "./sample_ppt_watch_md"
DEFAULT_USER_PROFILES_PATH: Final = "./data/user_profiles"
DEFAULT_STATE_PATH: Final = "./data/state"
DEFAULT_ALLOWED_HOSTS: Final = ("localhost", "127.0.0.1", "[::1]")
DEFAULT_APP_PORT: Final = 8080
DEFAULT_WATCH_MODE: Final[WatchMode] = "auto"
DEFAULT_SEED_SAMPLE_VAULT: Final = True
DEFAULT_SEED_SAMPLE_SET: Final[SampleSet] = "md"
DEFAULT_ACTIVE_PROFILE: Final = "computational-sim"
DEFAULT_TIMEZONE: Final = "Asia/Seoul"

MIN_PORT: Final = 1
MAX_PORT: Final = 65535
TRUE_TEXT: Final = "true"
FALSE_TEXT: Final = "false"
DEV_ON: Final = "1"
DEV_OFF: Final = "0"
HOST_LIST_SEPARATOR: Final = ","
WILDCARD_HOST: Final = "*"

_HOSTNAME = re.compile(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*")
_IPV6_LITERAL = re.compile(r"\[([0-9a-f:.]+)\]")
_PORT_DIGITS = re.compile(r"[0-9]+")

_T = TypeVar("_T")


@dataclass(frozen=True)
class HostPaths:
    """Host-side path strings for display only; the server never opens them (D-13).

    Each value is the ``*_HOST_PATH`` variable exactly as compose passed it (it may
    be relative), or the absolute container-side path when the variable is unset.
    """

    vault: str
    raw: str
    ppt_watch: str
    user_profiles: str


@dataclass(frozen=True)
class Settings:
    vault_path: Path
    raw_data_path: Path
    ppt_watch_path: Path
    user_profiles_path: Path
    state_path: Path
    host_paths: HostPaths
    allowed_hosts: tuple[str, ...]
    app_port: int
    watch_mode: WatchMode
    seed_sample_vault: bool
    seed_sample_set: SampleSet
    claude_model: str
    active_profile: str
    timezone: str
    dev: bool


@dataclass(frozen=True)
class SettingProblem:
    variable: str
    message: str


class SettingsError(ValueError):
    """Invalid environment variables; every problem names its variable."""

    def __init__(self, problems: tuple[SettingProblem, ...]) -> None:
        super().__init__(
            "; ".join(f"{problem.variable}: {problem.message}" for problem in problems)
        )
        self.problems = problems


class _InvalidValue(ValueError):
    pass


def normalize_host_name(text: str) -> str | None:
    """Lower-case host name without a port, or ``None`` when it is not one.

    IPv6 literals keep their brackets and are written in compressed form, so
    ``[0:0:0:0:0:0:0:1]`` and ``[::1]`` compare equal. Trailing dots, zone ids,
    user info and anything outside the host-name alphabet are rejected.
    """
    lowered = text.lower()
    literal = _IPV6_LITERAL.fullmatch(lowered)
    if literal is not None:
        try:
            address = ipaddress.IPv6Address(literal.group(1))
        except ValueError:
            return None
        return f"[{address.compressed}]"
    if _HOSTNAME.fullmatch(lowered) is None:
        return None
    return lowered


def parse_allowed_hosts(value: str) -> tuple[str, ...]:
    """Parse ``ALLOWED_HOSTS``: comma separated host names, no ports, no wildcard."""
    hosts: list[str] = []
    for item in value.split(HOST_LIST_SEPARATOR):
        entry = item.strip()
        if not entry:
            continue
        if entry == WILDCARD_HOST:
            raise _InvalidValue("'*' is not allowed; list the host names")
        host = normalize_host_name(entry)
        if host is None:
            raise _InvalidValue(
                f"{entry!r} is not a host name (no ports or schemes; "
                "write IPv6 addresses in brackets, e.g. [::1])"
            )
        if host not in hosts:
            hosts.append(host)
    if not hosts:
        raise _InvalidValue("the list is empty")
    return tuple(hosts)


def _parse_port(value: str) -> int:
    if _PORT_DIGITS.fullmatch(value) is None:
        raise _InvalidValue(f"{value!r} is not a port number")
    port = int(value)
    if not MIN_PORT <= port <= MAX_PORT:
        raise _InvalidValue(f"{port} is outside {MIN_PORT}-{MAX_PORT}")
    return port


def _parse_bool(value: str) -> bool:
    if value == TRUE_TEXT:
        return True
    if value == FALSE_TEXT:
        return False
    raise _InvalidValue(f"{value!r} is not {TRUE_TEXT!r} or {FALSE_TEXT!r}")


def _parse_dev_flag(value: str) -> bool:
    if value == DEV_ON:
        return True
    if value == DEV_OFF:
        return False
    raise _InvalidValue(f"{value!r} is not {DEV_ON!r} or {DEV_OFF!r}")


def _parse_watch_mode(value: str) -> WatchMode:
    for mode in get_args(WatchMode):
        if value == mode:
            return mode
    raise _InvalidValue(f"{value!r} is not one of {', '.join(get_args(WatchMode))}")


def _parse_sample_set(value: str) -> SampleSet:
    for sample_set in get_args(SampleSet):
        if value == sample_set:
            return sample_set
    raise _InvalidValue(f"{value!r} is not one of {', '.join(get_args(SampleSet))}")


def _parse_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise _InvalidValue(f"{value!r} is not a known time zone") from exc
    return value


@dataclass
class _EnvironmentReader:
    """Reads variables, collecting every problem instead of stopping at the first."""

    environ: Mapping[str, str]
    base_dir: Path
    problems: list[SettingProblem] = field(default_factory=list)

    def text(self, variable: str) -> str | None:
        """The stripped value, or ``None`` when the variable is unset or blank."""
        stripped = self.environ.get(variable, "").strip()
        return stripped or None

    def parsed(self, variable: str, parse: Callable[[str], _T], default: _T) -> _T:
        value = self.text(variable)
        if value is None:
            return default
        try:
            return parse(value)
        except _InvalidValue as exc:
            self.problems.append(SettingProblem(variable, str(exc)))
            return default

    def path(self, variable: str, default: str) -> Path:
        return self._absolute(self.text(variable) or default)

    def host_display(self, variable: str, container_path: Path) -> str:
        raw = self.environ.get(variable, "")
        return raw if raw.strip() else str(container_path)

    def allowed_hosts(self, variable: str) -> tuple[str, ...]:
        if variable not in self.environ:
            return DEFAULT_ALLOWED_HOSTS
        try:
            return parse_allowed_hosts(self.environ[variable])
        except _InvalidValue as exc:
            self.problems.append(SettingProblem(variable, str(exc)))
            return DEFAULT_ALLOWED_HOSTS

    def _absolute(self, value: str) -> Path:
        expanded = self._expand_home(value)
        return Path(os.path.normpath(self.base_dir / expanded))

    def _expand_home(self, value: str) -> str:
        if value != "~" and not value.startswith("~/"):
            return os.path.expanduser(value)
        home = self.environ.get("HOME") or str(Path.home())
        return home + value[1:]


def build_settings(
    environ: Mapping[str, str], *, base_dir: Path = REPO_ROOT
) -> Settings:
    """Build the settings from ``environ``; relative paths resolve from ``base_dir``.

    Raises ``SettingsError`` listing every invalid variable.
    """
    reader = _EnvironmentReader(environ, base_dir)
    vault_path = reader.path("VAULT_PATH", DEFAULT_VAULT_PATH)
    raw_data_path = reader.path("RAW_DATA_PATH", DEFAULT_RAW_DATA_PATH)
    ppt_watch_path = reader.path("PPT_WATCH_PATH", DEFAULT_PPT_WATCH_PATH)
    user_profiles_path = reader.path("USER_PROFILES_PATH", DEFAULT_USER_PROFILES_PATH)
    settings = Settings(
        vault_path=vault_path,
        raw_data_path=raw_data_path,
        ppt_watch_path=ppt_watch_path,
        user_profiles_path=user_profiles_path,
        state_path=reader.path("STATE_PATH", DEFAULT_STATE_PATH),
        host_paths=HostPaths(
            vault=reader.host_display("VAULT_HOST_PATH", vault_path),
            raw=reader.host_display("RAW_DATA_HOST_PATH", raw_data_path),
            ppt_watch=reader.host_display("PPT_WATCH_HOST_PATH", ppt_watch_path),
            user_profiles=reader.host_display(
                "USER_PROFILES_HOST_PATH", user_profiles_path
            ),
        ),
        allowed_hosts=reader.allowed_hosts("ALLOWED_HOSTS"),
        app_port=reader.parsed("APP_PORT", _parse_port, DEFAULT_APP_PORT),
        watch_mode=reader.parsed("WATCH_MODE", _parse_watch_mode, DEFAULT_WATCH_MODE),
        seed_sample_vault=reader.parsed(
            "SEED_SAMPLE_VAULT", _parse_bool, DEFAULT_SEED_SAMPLE_VAULT
        ),
        seed_sample_set=reader.parsed(
            "SEED_SAMPLE_SET", _parse_sample_set, DEFAULT_SEED_SAMPLE_SET
        ),
        claude_model=resolve_model(reader.text("CLAUDE_MODEL")),
        active_profile=reader.text("ACTIVE_PROFILE") or DEFAULT_ACTIVE_PROFILE,
        timezone=reader.parsed("TZ", _parse_timezone, DEFAULT_TIMEZONE),
        dev=reader.parsed("LSB_DEV", _parse_dev_flag, False),
    )
    if reader.problems:
        raise SettingsError(tuple(reader.problems))
    return settings
