"""Tests for the child process runner (docs 03 section 1.4)."""

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from backend.core import proc
from backend.core.proc import (
    ToolResult,
    ToolTimeoutError,
    ToolUnavailableError,
    end_tool_process_groups,
    run_tool,
    running_tool_groups,
)

PROCESS_GONE_WAIT_S = 5.0
POLL_INTERVAL_S = 0.05
PID_FILE_WAIT_S = 5.0


def _python(code: str, *args: str) -> list[str]:
    return [sys.executable, "-c", code, *args]


def _child_env(**extra: str) -> dict[str, str]:
    code = "import json, os, sys; sys.stdout.write(json.dumps(dict(os.environ)))"
    result = run_tool(_python(code), timeout_s=10, extra_env=extra or None)
    return json.loads(result.stdout)


def _process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_until_gone(pid: int) -> bool:
    deadline = time.monotonic() + PROCESS_GONE_WAIT_S
    while time.monotonic() < deadline:
        if not _process_exists(pid):
            return True
        time.sleep(POLL_INTERVAL_S)
    return False


def _read_pid(pid_file: Path) -> int:
    deadline = time.monotonic() + PID_FILE_WAIT_S
    while time.monotonic() < deadline:
        text = pid_file.read_text() if pid_file.exists() else ""
        if text.strip():
            return int(text)
        time.sleep(POLL_INTERVAL_S)
    raise AssertionError("grandchild pid was never written")


def test_run_tool_returns_stdout_stderr_returncode_and_duration() -> None:
    code = "import sys; sys.stdout.write('out'); sys.stderr.write('err')"

    result = run_tool(_python(code), timeout_s=10)

    assert isinstance(result, ToolResult)
    assert result.returncode == 0
    assert result.stdout == b"out"
    assert result.stderr == b"err"
    assert result.duration_s >= 0


def test_run_tool_nonzero_exit_is_reported_not_raised() -> None:
    result = run_tool(_python("import sys; sys.exit(3)"), timeout_s=10)

    assert result.returncode == 3


def test_run_tool_passes_stdin_bytes() -> None:
    code = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()[::-1])"

    result = run_tool(_python(code), stdin="가나".encode(), timeout_s=10)

    assert result.stdout == "가나".encode()[::-1]


def test_run_tool_without_stdin_gives_child_empty_input() -> None:
    code = "import sys; sys.stdout.write(repr(sys.stdin.read()))"

    assert run_tool(_python(code), timeout_s=10).stdout == b"''"


@pytest.mark.parametrize(
    "argument",
    [
        "two words",
        "측정 노트 2026.csv",
        "--overwrite",
        "-o",
        "$(echo injected)",
        "a;b && c | d",
        "'quoted' \"double\"",
        "*",
        "",
    ],
)
def test_run_tool_arguments_pass_unchanged(argument: str) -> None:
    code = "import json, sys; sys.stdout.write(json.dumps(sys.argv[1:]))"

    result = run_tool(_python(code, argument, "tail"), timeout_s=10)

    assert json.loads(result.stdout) == [argument, "tail"]


def test_run_tool_environment_excludes_variables_outside_allow_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-secret")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "token")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws")
    monkeypatch.setenv("PYTHONPATH", "/somewhere")

    env = _child_env()

    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "PYTHONPATH",
    ):
        assert name not in env
    assert "sk-ant-test-secret" not in json.dumps(env)


def test_run_tool_environment_contains_only_allow_list_and_extra_env(
    monkeypatch: pytest.MonkeyPatch, state_dir: Path
) -> None:
    monkeypatch.setenv("TZ", "Asia/Seoul")
    proc.configure_tool_home(state_dir)

    env = _child_env(KNAP_FLAG="1")

    home = state_dir / "home"
    assert env["HOME"] == str(home)
    assert Path(env["XDG_CACHE_HOME"]).is_relative_to(home)
    assert Path(env["MPLCONFIGDIR"]).is_relative_to(home)
    assert Path(env["XDG_CACHE_HOME"]).is_dir()
    assert Path(env["MPLCONFIGDIR"]).is_dir()
    assert env["LANG"] == "C.UTF-8"
    assert env["LC_ALL"] == "C.UTF-8"
    assert env["TZ"] == "Asia/Seoul"
    assert env["NO_COLOR"] == "1"
    assert env["PATH"] == os.environ["PATH"]
    assert env["KNAP_FLAG"] == "1"
    allowed = {
        "PATH",
        "HOME",
        "XDG_CACHE_HOME",
        "MPLCONFIGDIR",
        "LANG",
        "LC_ALL",
        "TZ",
        "NO_COLOR",
        "KNAP_FLAG",
    }
    # The platform may add a few variables of its own when a process starts.
    platform_added = {"__CF_USER_TEXT_ENCODING", "LC_CTYPE"}
    assert set(env) - allowed <= platform_added


def test_run_tool_uses_given_working_directory(tmp_path: Path) -> None:
    code = "import os, sys; sys.stdout.write(os.getcwd())"

    result = run_tool(_python(code), timeout_s=10, cwd=tmp_path)

    assert os.path.realpath(result.stdout.decode()) == os.path.realpath(tmp_path)


def test_run_tool_timeout_kills_whole_process_group(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    code = (
        "import pathlib, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(60)'])\n"
        "pathlib.Path(sys.argv[1]).write_text(str(child.pid))\n"
        "time.sleep(60)\n"
    )

    with pytest.raises(ToolTimeoutError) as excinfo:
        run_tool(_python(code, str(pid_file)), timeout_s=1.5)

    assert excinfo.value.timeout_s == 1.5
    assert _wait_until_gone(_read_pid(pid_file))


def test_run_tool_timeout_escalates_to_sigkill_when_sigterm_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(proc, "KILL_GRACE_S", 0.3)
    pid_file = tmp_path / "stubborn.pid"
    stubborn = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "time.sleep(60)"
    )
    code = (
        "import pathlib, subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', {stubborn!r}])\n"
        "time.sleep(0.3)\n"
        "pathlib.Path(sys.argv[1]).write_text(str(child.pid))\n"
        "time.sleep(60)\n"
    )

    with pytest.raises(ToolTimeoutError):
        run_tool(_python(code, str(pid_file)), timeout_s=2.0)

    assert _wait_until_gone(_read_pid(pid_file))


def test_run_tool_missing_executable_raises_tool_unavailable(tmp_path: Path) -> None:
    with pytest.raises(ToolUnavailableError):
        run_tool([str(tmp_path / "no-such-tool")], timeout_s=5)


def test_run_tool_non_executable_file_raises_tool_unavailable(tmp_path: Path) -> None:
    script = tmp_path / "plain.txt"
    script.write_text("echo hi\n")

    with pytest.raises(ToolUnavailableError):
        run_tool([str(script)], timeout_s=5)


def test_run_tool_empty_argv_raises_value_error() -> None:
    with pytest.raises(ValueError):
        run_tool([], timeout_s=5)


# --- ending running tool groups (03 1.3, 1.4) -------------------------------------

GROUP_WAIT_S = 5.0


def _start_sleeping_tool(
    pid_file: Path, *, ignore_sigterm: bool = False
) -> tuple[threading.Thread, list[ToolResult]]:
    """Run a tool with a grandchild in a thread; both pids go to ``pid_file``."""
    guard = (
        "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        if ignore_sigterm
        else ""
    )
    grandchild = f"{guard}import time; time.sleep(60)"
    code = (
        f"{guard}import os, pathlib, subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
        "time.sleep(0.3)\n"
        "pathlib.Path(sys.argv[1]).write_text(f'{os.getpid()} {child.pid}')\n"
        "time.sleep(60)\n"
    )
    results: list[ToolResult] = []

    def run() -> None:
        results.append(run_tool(_python(code, str(pid_file)), timeout_s=60))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, results


def _read_pids(pid_file: Path) -> list[int]:
    deadline = time.monotonic() + PID_FILE_WAIT_S
    while time.monotonic() < deadline:
        text = pid_file.read_text() if pid_file.exists() else ""
        if len(text.split()) == 2:
            return [int(value) for value in text.split()]
        time.sleep(POLL_INTERVAL_S)
    raise AssertionError("tool pids were never written")


def test_end_tool_process_groups_terminates_running_tools_and_children(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "pids"
    thread, results = _start_sleeping_tool(pid_file)
    pids = _read_pids(pid_file)

    ended = end_tool_process_groups()

    assert ended == 1
    assert all(_wait_until_gone(pid) for pid in pids)
    thread.join(GROUP_WAIT_S)
    assert not thread.is_alive()
    assert results[0].returncode != 0
    assert running_tool_groups() == frozenset()


def test_end_tool_process_groups_kills_group_that_ignores_sigterm(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "pids"
    thread, _results = _start_sleeping_tool(pid_file, ignore_sigterm=True)
    pids = _read_pids(pid_file)

    end_tool_process_groups(grace_s=0.3)

    assert all(_wait_until_gone(pid) for pid in pids)
    thread.join(GROUP_WAIT_S)
    assert not thread.is_alive()


def test_end_tool_process_groups_of_one_thread_leaves_other_tools_running(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "pids"
    thread, _results = _start_sleeping_tool(pid_file)
    pids = _read_pids(pid_file)

    ended = end_tool_process_groups(thread_id=threading.get_ident())

    assert ended == 0
    assert all(_process_exists(pid) for pid in pids)
    assert len(running_tool_groups()) == 1
    assert end_tool_process_groups(thread_id=thread.ident) == 1
    assert all(_wait_until_gone(pid) for pid in pids)
    thread.join(GROUP_WAIT_S)


def test_finished_tool_leaves_no_running_group() -> None:
    run_tool(_python("pass"), timeout_s=10)

    assert running_tool_groups() == frozenset()
    assert end_tool_process_groups() == 0
