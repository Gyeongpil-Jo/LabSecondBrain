"""The plugin child process (docs 01 7, 03 1.4 and 3.3, review-step2 api-security-1 b).

Every test starts the real child with ``launch_plugin`` (``python -B -m
backend.plugin_runner <job_dir>`` through ``run_tool``) on a plugin file written
here or on a built-in profile's plugin with its sample raw data.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import marshal
import sys
import textwrap
from pathlib import Path
from typing import Final

import pytest
import yaml

from backend.core.proc import ToolTimeoutError, run_tool
from backend.plugin_api import MAX_PLOT_BYTES, AnalysisResult, JsonValue
from backend.plugin_runner import (
    EXIT_FAILED,
    EXIT_INPUT_ERROR,
    EXIT_OK,
    EXIT_PLUGIN_CHANGED,
    LOG_FILE,
    LOG_TAIL_CHARS,
    NOT_COMPUTED_KEY,
    OUTPUT_DIRNAME,
    RESULT_FILE,
    _json_names,
    result_payload,
)
from backend.settings import REPO_ROOT
from backend.workers.measurement_analyzer import (
    PluginRequest,
    launch_plugin,
    prepare_job_dir,
)

PROFILES: Final = REPO_ROOT / "profiles"
RAW_ROOT: Final = REPO_ROOT / "sample_raw_data"
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
TIMEOUT_S: Final = 300.0
"""Generous: the first run on a new tool home builds matplotlib's font cache, and
a loaded machine runs the child slowly."""
SHORT_TIMEOUT_S: Final = 1.5
KILL_SLACK_S: Final = 4.0
FLOOD_MARKER: Final = "LAST-LINE-OF-THE-FLOOD"
MODULE: Final = "probe"

SAMPLE_CSV: Final = RAW_ROOT / "apoe-fh" / "practice.csv"
BUILTIN_CASES: Final = [
    ("computational-sim", "sim_run", "md", "apoe-fh/c36_clust5_4.csv", {}),
    ("computational-sim", "sim_run", "md", "apoe-fh/ff14sb_clust5_4.csv", {}),
]

HEADER: Final = """\
import os
import sys
from pathlib import Path
from backend.plugin_api import (
    AnalysisContext, AnalysisResult, BaseAnalysisPlugin, PluginInputError,
)
"""


def _plugin_source(body: str) -> str:
    return HEADER + textwrap.dedent(body)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_pack(tmp_path: Path, source: str, **extra: str) -> Path:
    plugins = tmp_path / "pack" / "plugins"
    plugins.mkdir(parents=True)
    (plugins / f"{MODULE}.py").write_text(source, encoding="utf-8")
    for name, text in extra.items():
        (plugins / name).write_text(text, encoding="utf-8")
    return plugins


def _request(
    plugins: Path,
    *,
    module: str = MODULE,
    data_path: Path = SAMPLE_CSV,
    params: dict[str, JsonValue] | None = None,
    sha256: str | None = None,
    note_type: str = "sim_run",
    selector: str = "md",
    properties: dict[str, JsonValue] | None = None,
) -> PluginRequest:
    plugin_file = plugins / f"{module}.py"
    return PluginRequest(
        plugin_file=plugin_file,
        plugin_sha256=sha256 or _sha256(plugin_file.read_bytes()),
        plugins_dir=plugins,
        module=module,
        note_name="Note-01",
        note_type=note_type,
        selector=selector,
        data_path=data_path,
        properties=properties or {},
        params=params or {},
    )


def _run(
    tmp_path: Path, request: PluginRequest, *, timeout_s: float = TIMEOUT_S
) -> tuple[int, Path]:
    job_dir = tmp_path / "job"
    prepare_job_dir(job_dir, request)
    result = launch_plugin(job_dir, timeout_s=timeout_s)
    return result.returncode, job_dir


def _result(job_dir: Path) -> dict[str, object]:
    data = json.loads((job_dir / RESULT_FILE).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _log(job_dir: Path) -> str:
    return (job_dir / LOG_FILE).read_text(encoding="utf-8")


def _plugin_spec(profile_id: str) -> dict[str, object]:
    text = (PROFILES / profile_id / "profile.yaml").read_text(encoding="utf-8")
    plugin = yaml.safe_load(text)["analysis_plugins"][0]
    assert isinstance(plugin, dict)
    return plugin


# --- built-in plugins on the sample raw data --------------------------------------


@pytest.mark.parametrize(
    ("profile_id", "note_type", "selector", "raw", "properties"), BUILTIN_CASES
)
def test_builtin_plugin_on_sample_data_writes_result_and_plot(
    tmp_path: Path,
    profile_id: str,
    note_type: str,
    selector: str,
    raw: str,
    properties: dict[str, JsonValue],
) -> None:
    spec = _plugin_spec(profile_id)
    plugins = PROFILES / profile_id / "plugins"
    data_file = RAW_ROOT / raw
    raw_before = _sha256(data_file.read_bytes())
    request = _request(
        plugins,
        module=str(spec["module"]),
        data_path=data_file,
        params=spec["params"],  # type: ignore[arg-type]
        note_type=note_type,
        selector=selector,
        properties=properties,
    )

    code, job_dir = _run(tmp_path, request)

    assert code == EXIT_OK, _log(job_dir)
    result = _result(job_dir)
    fields = result["fields"]
    assert isinstance(fields, dict) and fields
    assert set(fields) <= set(spec["output_fields"])  # type: ignore[arg-type]
    assert result["plots"] == {"quicklook": "quicklook.png"}
    plot = (job_dir / OUTPUT_DIRNAME / "quicklook.png").read_bytes()
    assert plot.startswith(PNG_SIGNATURE)
    assert len(plot) <= MAX_PLOT_BYTES
    assert _sha256(data_file.read_bytes()) == raw_before


def _energy_only_csv(tmp_path: Path) -> Path:
    """The sample run's time and potential-energy columns, no thermo columns."""
    lines = SAMPLE_CSV.read_text(encoding="utf-8").splitlines()
    header = lines[0].split(",")
    keep = [header.index("time"), header.index("potential_kJmol")]
    path = tmp_path / "energy_only.csv"
    path.write_text(
        "".join(",".join(line.split(",")[i] for i in keep) + "\n" for line in lines),
        encoding="utf-8",
    )
    return path


def test_trajectory_summary_on_energy_only_csv_reports_thermo_outputs_not_computed(
    tmp_path: Path,
) -> None:
    spec = _plugin_spec("computational-sim")
    request = _request(
        PROFILES / "computational-sim" / "plugins",
        module=str(spec["module"]),
        data_path=_energy_only_csv(tmp_path),
        params=spec["params"],  # type: ignore[arg-type]
        note_type="sim_run",
        selector="md",
    )

    code, job_dir = _run(tmp_path, request)

    assert code == EXIT_OK, _log(job_dir)
    result = _result(job_dir)
    outputs = spec["output_fields"]
    assert isinstance(outputs, list)
    assert result[NOT_COMPUTED_KEY] == outputs[-8:]  # the eight thermo outputs
    assert result["quality"] == "ok"


# --- the not_computed channel ---


def test_result_payload_without_not_computed_writes_empty_list() -> None:
    payload = result_payload(AnalysisResult(fields={"a": 1.0}, quality="ok"))

    assert payload[NOT_COMPUTED_KEY] == []


def test_result_payload_writes_not_computed_names_in_order() -> None:
    result = AnalysisResult(fields={}, quality="ok", not_computed=("b", "a"))

    assert result_payload(result)[NOT_COMPUTED_KEY] == ["b", "a"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (("x", "y"), ["x", "y"]),
        (["x", 2, None], ["x", 2, None]),
        ("x", "x"),
        (5, "5"),
    ],
    ids=["tuple", "mixed-list", "lone-string", "not-iterable"],
)
def test_json_names_keeps_what_the_parent_must_judge(
    value: object, expected: JsonValue
) -> None:
    assert _json_names(value) == expected


def test_plugin_not_computed_reaches_result_json(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path,
        _plugin_source("""
            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    return AnalysisResult(
                        fields={"a": 1.0}, quality="ok", not_computed=("b",)
                    )
            """),
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_OK, _log(job_dir)
    assert _result(job_dir)[NOT_COMPUTED_KEY] == ["b"]


# --- failures ---


def test_plugin_input_error_exits_with_code_3(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path,
        _plugin_source("""
            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    raise PluginInputError("column intensity is missing")
            """),
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_INPUT_ERROR
    assert "column intensity is missing" in _log(job_dir)
    assert not (job_dir / RESULT_FILE).exists()


def test_plugin_exception_exits_with_failure_and_logs_traceback(
    tmp_path: Path,
) -> None:
    plugins = _write_pack(
        tmp_path,
        _plugin_source("""
            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    raise ZeroDivisionError("boom in the plugin")
            """),
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_FAILED
    log = _log(job_dir)
    assert "ZeroDivisionError: boom in the plugin" in log
    assert "Traceback" in log


def test_plugin_calling_sys_exit_zero_is_a_failure(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path,
        _plugin_source("""
            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    sys.exit(0)
            """),
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_FAILED
    assert not (job_dir / RESULT_FILE).exists()


def test_module_without_plugin_class_exits_with_failure(tmp_path: Path) -> None:
    plugins = _write_pack(tmp_path, _plugin_source("VALUE = 1\n"))

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_FAILED
    assert "has no Plugin class" in _log(job_dir)


def test_plugin_printing_too_much_keeps_only_the_log_tail(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path,
        _plugin_source(f"""
            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    for _ in range(20000):
                        print("x" * 100)
                        os.write(1, b"y" * 100 + b"\\n")
                        os.write(2, b"z" * 100 + b"\\n")
                    print("{FLOOD_MARKER}")
                    return AnalysisResult(fields={{}}, quality="ok")
            """),
    )
    job_dir = tmp_path / "job"
    prepare_job_dir(job_dir, _request(plugins))

    result = launch_plugin(job_dir, timeout_s=TIMEOUT_S)

    assert result.returncode == EXIT_OK
    assert len(result.stdout) + len(result.stderr) < LOG_TAIL_CHARS
    log = _log(job_dir)
    assert len(log) <= LOG_TAIL_CHARS
    assert log.rstrip().endswith(FLOOD_MARKER)


def test_hanging_plugin_is_killed_at_its_timeout(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path,
        _plugin_source("""
            import time

            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    while True:
                        time.sleep(0.05)
            """),
    )
    job_dir = tmp_path / "job"
    prepare_job_dir(job_dir, _request(plugins))

    with pytest.raises(ToolTimeoutError) as caught:
        launch_plugin(job_dir, timeout_s=SHORT_TIMEOUT_S)

    assert caught.value.timeout_s == SHORT_TIMEOUT_S
    assert not (job_dir / RESULT_FILE).exists()


def test_non_number_fields_are_passed_on_for_the_parent_to_reject(
    tmp_path: Path,
) -> None:
    plugins = _write_pack(
        tmp_path,
        _plugin_source("""
            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    return AnalysisResult(
                        fields={"a": float("nan"), "b": True, "c": "text", "d": 2},
                        quality="ok",
                    )
            """),
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_OK
    fields = _result(job_dir)["fields"]
    assert isinstance(fields, dict)
    assert fields["a"] != fields["a"]  # NaN survives the JSON round trip
    assert (fields["b"], fields["c"], fields["d"]) == (True, "text", 2)


# --- what the child may load and what it sees ---


def _timestamp_pyc(source_file: Path, code_text: str) -> bytes:
    """A ``__pycache__`` entry whose header matches ``source_file`` but whose
    code object comes from ``code_text``: what a tampered cache looks like."""
    stat = source_file.stat()
    code = compile(code_text, str(source_file), "exec")
    header = importlib.util.MAGIC_NUMBER + (0).to_bytes(4, "little")
    header += int(stat.st_mtime).to_bytes(4, "little")
    header += (stat.st_size & 0xFFFFFFFF).to_bytes(4, "little")
    return header + marshal.dumps(code)


_HELPER_PLUGIN: Final = """
import helper

class Plugin(BaseAnalysisPlugin):
    def run(self, ctx):
        return AnalysisResult(fields={"value": helper.VALUE}, quality="ok")
"""


def test_runner_ignores_byte_code_cached_in_the_pack(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path, _plugin_source(_HELPER_PLUGIN), **{"helper.py": "VALUE = 1.0\n"}
    )
    cache = plugins / "__pycache__"
    cache.mkdir()
    tag = f"helper.{importlib.util.cache_from_source('x.py').split('.')[-2]}.pyc"
    (cache / tag).write_bytes(_timestamp_pyc(plugins / "helper.py", "VALUE = 666.0"))

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_OK, _log(job_dir)
    assert _result(job_dir)["fields"] == {"value": 1.0}


_PLANTED_PLUGIN: Final = """
import helper
from lib import deep

class Plugin(BaseAnalysisPlugin):
    def run(self, ctx):
        fields = {"helper": helper.VALUE, "deep": deep.VALUE}
        return AnalysisResult(fields=fields, quality="ok")
"""
_PROBE_IMPORTS: Final = (
    "import sys; sys.path.insert(0, sys.argv[1]); import helper; from lib import deep;"
    " print(helper.VALUE, deep.VALUE)"
)
HASH_BASED_UNCHECKED: Final = 0b01
"""PEP 552 flags: hash-based byte code whose source is never checked."""


def _plant_unchecked_pyc(source_file: Path, code_text: str) -> None:
    """Byte code in ``__pycache__`` that Python's own loader runs without looking at
    ``source_file``: what a tampered pack cache looks like."""
    cache = source_file.parent / "__pycache__"
    cache.mkdir(exist_ok=True)
    name = f"{source_file.stem}.{sys.implementation.cache_tag}.pyc"
    header = importlib.util.MAGIC_NUMBER + HASH_BASED_UNCHECKED.to_bytes(4, "little")
    header += importlib.util.source_hash(source_file.read_bytes())
    code = compile(code_text, str(source_file), "exec")
    (cache / name).write_bytes(header + marshal.dumps(code))


def test_runner_ignores_planted_pyc_next_to_pack_modules(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path, _plugin_source(_PLANTED_PLUGIN), **{"helper.py": "VALUE = 1.0\n"}
    )
    (plugins / "lib").mkdir()
    (plugins / "lib" / "__init__.py").write_text("", encoding="utf-8")
    (plugins / "lib" / "deep.py").write_text("VALUE = 2.0\n", encoding="utf-8")
    _plant_unchecked_pyc(plugins / f"{MODULE}.py", "raise SystemExit('planted')")
    _plant_unchecked_pyc(plugins / "helper.py", "VALUE = 666.0")
    _plant_unchecked_pyc(plugins / "lib" / "deep.py", "VALUE = 777.0")
    plain = run_tool(
        [sys.executable, "-B", "-c", _PROBE_IMPORTS, str(plugins)],
        timeout_s=TIMEOUT_S,
        extra_env={"PYTHONDONTWRITEBYTECODE": "1"},
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert plain.stdout.split() == [b"666.0", b"777.0"]  # the plant works elsewhere
    assert code == EXIT_OK, _log(job_dir)
    assert _result(job_dir)["fields"] == {"helper": 1.0, "deep": 2.0}


def test_child_reads_installed_library_byte_code(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path,
        _plugin_source("""
            import json
            import numpy

            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    report = {
                        "loader": type(numpy.__loader__).__name__,
                        "cached": numpy.__spec__.cached,
                        "origin": numpy.__spec__.origin,
                    }
                    (ctx.output_dir / "numpy.json").write_text(json.dumps(report))
                    return AnalysisResult(fields={}, quality="ok")
            """),
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_OK, _log(job_dir)
    report = json.loads((job_dir / OUTPUT_DIRNAME / "numpy.json").read_text())
    assert report["loader"] == "SourceFileLoader"
    cached = Path(report["cached"])
    assert cached.is_file()
    assert cached.parent == Path(report["origin"]).parent / "__pycache__"


def test_runner_refuses_sourceless_modules_in_the_pack(tmp_path: Path) -> None:
    plugins = _write_pack(tmp_path, _plugin_source(_HELPER_PLUGIN))
    compiled = compile("VALUE = 666.0", "helper.py", "exec")
    header = importlib.util.MAGIC_NUMBER + bytes(12)
    (plugins / "helper.pyc").write_bytes(header + marshal.dumps(compiled))

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_FAILED
    assert "No module named 'helper'" in _log(job_dir)


def test_runner_writes_no_byte_code_into_the_pack(tmp_path: Path) -> None:
    plugins = _write_pack(
        tmp_path, _plugin_source(_HELPER_PLUGIN), **{"helper.py": "VALUE = 1.0\n"}
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_OK, _log(job_dir)
    assert sorted(path.name for path in plugins.iterdir()) == ["helper.py", "probe.py"]


def test_runner_refuses_a_plugin_file_changed_after_the_trust_check(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "executed"
    plugins = _write_pack(
        tmp_path,
        _plugin_source(f"""
            Path({str(marker)!r}).write_text("ran")

            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    return AnalysisResult(fields={{}}, quality="ok")
            """),
    )

    code, job_dir = _run(tmp_path, _request(plugins, sha256="0" * 64))

    assert code == EXIT_PLUGIN_CHANGED
    assert not marker.exists()
    assert "changed since the check" in _log(job_dir)


def test_child_environment_has_no_api_key_and_no_byte_code_settings_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-TEST-SECRET")
    monkeypatch.setenv("LSB_SOMETHING_ELSE", "1")
    plugins = _write_pack(
        tmp_path,
        _plugin_source("""
            import json

            class Plugin(BaseAnalysisPlugin):
                def run(self, ctx):
                    report = {
                        "env": dict(os.environ),
                        "flag": sys.flags.dont_write_bytecode,
                        "prefix": sys.pycache_prefix,
                    }
                    (ctx.output_dir / "env.json").write_text(json.dumps(report))
                    return AnalysisResult(fields={}, quality="ok")
            """),
    )

    code, job_dir = _run(tmp_path, _request(plugins))

    assert code == EXIT_OK, _log(job_dir)
    report = json.loads((job_dir / OUTPUT_DIRNAME / "env.json").read_text())
    env = report["env"]
    assert "ANTHROPIC_API_KEY" not in env
    assert "LSB_SOMETHING_ELSE" not in env
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["MPLBACKEND"] == "Agg"
    assert env["OMP_NUM_THREADS"] == "1"
    assert report["flag"] == 1
    assert report["prefix"] is None
