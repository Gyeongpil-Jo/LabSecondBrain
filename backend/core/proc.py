"""The single way to start an external tool (docs 03 section 1.4).

Tools run from an argument array (never a shell) in a new session, with an
environment rebuilt from an allow-list, so secrets such as ``ANTHROPIC_API_KEY``
never reach a child process (docs 04 chapter 6). On timeout the whole process
group gets SIGTERM, then SIGKILL after ``KILL_GRACE_S``.

Every running tool's process group is recorded with the thread that started
it, so shutdown can end the children of a job it abandons (03 1.3):
``end_tool_process_groups()``.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

KILL_GRACE_S = 2.0
GROUP_POLL_S = 0.05
STATE_PATH_ENV = "STATE_PATH"
LOCAL_STATE_PATH = Path("data/state")
HOME_DIRNAME = "home"
CACHE_DIRNAME = ".cache"
MPLCONFIG_DIRNAME = ".matplotlib"
UTF8_LOCALE = "C.UTF-8"
DEFAULT_TIMEZONE = "Asia/Seoul"

_tool_home: Path | None = None
_groups_lock = threading.Lock()
_running_groups: dict[int, int] = {}
"""Process group id -> ident of the thread whose ``run_tool`` started it."""


@dataclass(frozen=True)
class ToolResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    duration_s: float


class ToolError(Exception):
    """Base class for failures to run a tool (not for a non-zero exit)."""


class ToolUnavailableError(ToolError):
    """The executable is missing or cannot be executed."""

    def __init__(self, executable: str, reason: str) -> None:
        super().__init__(f"{executable}: {reason}")
        self.executable = executable
        self.reason = reason


class ToolTimeoutError(ToolError):
    """The tool ran longer than ``timeout_s``; its process group was killed."""

    def __init__(
        self, executable: str, timeout_s: float, stdout: bytes, stderr: bytes
    ) -> None:
        super().__init__(f"{executable}: timed out after {timeout_s} s")
        self.executable = executable
        self.timeout_s = timeout_s
        self.stdout = stdout
        self.stderr = stderr


def configure_tool_home(state_path: Path) -> None:
    """Point HOME, XDG_CACHE_HOME and MPLCONFIGDIR of children at ``<state>/home``."""
    global _tool_home
    _tool_home = Path(state_path).absolute() / HOME_DIRNAME


def _resolved_tool_home() -> Path:
    if _tool_home is not None:
        return _tool_home
    state_path = Path(os.environ.get(STATE_PATH_ENV) or LOCAL_STATE_PATH)
    return state_path.expanduser().absolute() / HOME_DIRNAME


def _tool_environment(extra_env: Mapping[str, str] | None) -> dict[str, str]:
    home = _resolved_tool_home()
    cache_dir = home / CACHE_DIRNAME
    mpl_dir = home / MPLCONFIG_DIRNAME
    for directory in (home, cache_dir, mpl_dir):
        directory.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH") or os.defpath,
        "HOME": str(home),
        "XDG_CACHE_HOME": str(cache_dir),
        "MPLCONFIGDIR": str(mpl_dir),
        "LANG": UTF8_LOCALE,
        "LC_ALL": UTF8_LOCALE,
        "TZ": os.environ.get("TZ") or DEFAULT_TIMEZONE,
        "NO_COLOR": "1",
    }
    if extra_env:
        env.update(extra_env)
    return env


def _signal_group(pgid: int, signum: signal.Signals) -> None:
    try:
        os.killpg(pgid, signum)
    except (ProcessLookupError, PermissionError):
        pass


def _kill_process_group(process: subprocess.Popen[bytes]) -> tuple[bytes, bytes]:
    """SIGTERM the group, wait ``KILL_GRACE_S``, SIGKILL it, and drain the pipes."""
    pgid = process.pid  # start_new_session=True makes the child its group leader
    _signal_group(pgid, signal.SIGTERM)
    try:
        output = process.communicate(timeout=KILL_GRACE_S)
    except subprocess.TimeoutExpired:
        _signal_group(pgid, signal.SIGKILL)
    else:
        _signal_group(pgid, signal.SIGKILL)  # members that ignored SIGTERM
        return output
    try:
        return process.communicate(timeout=KILL_GRACE_S)
    except subprocess.TimeoutExpired:
        # A process that left the group still holds the pipes; stop reading.
        return _abandon_pipes(process)


def _register_group(pgid: int) -> None:
    with _groups_lock:
        _running_groups[pgid] = threading.get_ident()


def _forget_group(pgid: int) -> None:
    with _groups_lock:
        _running_groups.pop(pgid, None)


def running_tool_groups() -> frozenset[int]:
    """Process group ids of the tools ``run_tool`` is running right now."""
    with _groups_lock:
        return frozenset(_running_groups)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def end_tool_process_groups(
    *, thread_id: int | None = None, grace_s: float = KILL_GRACE_S
) -> int:
    """SIGTERM running tool groups, SIGKILL what is left after ``grace_s``.

    ``thread_id`` limits it to the tools started by that thread (a job thread
    the supervisor abandons); ``None`` ends all of them. Returns how many
    groups were signalled. The ``run_tool`` calls return as usual afterwards,
    with the signal in ``returncode``.
    """
    with _groups_lock:
        groups = [
            pgid
            for pgid, owner in _running_groups.items()
            if thread_id is None or owner == thread_id
        ]
    for pgid in groups:
        _signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline and any(_group_alive(g) for g in groups):
        time.sleep(GROUP_POLL_S)
    for pgid in groups:
        _signal_group(pgid, signal.SIGKILL)
    return len(groups)


def _abandon_pipes(process: subprocess.Popen[bytes]) -> tuple[bytes, bytes]:
    for pipe in (process.stdout, process.stderr):
        if pipe is not None:
            pipe.close()
    process.kill()
    process.wait()
    return b"", b""


def run_tool(
    argv: Sequence[str],
    *,
    stdin: bytes | None = None,
    timeout_s: float,
    cwd: Path | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> ToolResult:
    """Run ``argv`` and return its result; a non-zero exit is reported, not raised.

    Raises ``ToolUnavailableError`` when the executable cannot be started and
    ``ToolTimeoutError`` after killing the process group on timeout.
    """
    if not argv:
        raise ValueError("argv must name an executable")
    if cwd is not None and not Path(cwd).is_dir():
        raise NotADirectoryError(str(cwd))
    args = list(argv)
    executable = args[0]
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=_tool_environment(extra_env),
            start_new_session=True,
            shell=False,
        )
    except (FileNotFoundError, PermissionError, NotADirectoryError) as error:
        raise ToolUnavailableError(executable, type(error).__name__) from error
    except OSError as error:
        raise ToolUnavailableError(executable, str(error)) from error
    _register_group(process.pid)  # start_new_session: the pid is the group id
    try:
        stdout, stderr = process.communicate(input=stdin, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        partial_out, partial_err = _kill_process_group(process)
        raise ToolTimeoutError(
            executable, timeout_s, partial_out, partial_err
        ) from None
    except BaseException:
        _kill_process_group(process)
        raise
    finally:
        _forget_group(process.pid)
    return ToolResult(
        returncode=process.returncode,
        stdout=stdout,
        stderr=stderr,
        duration_s=time.monotonic() - started,
    )
