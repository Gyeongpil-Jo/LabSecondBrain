"""Child-process entry that runs one analysis plugin (docs 01 7, 03 3.3).

Started by the measurement analyzer as ``python -B -m backend.plugin_runner
<job_dir>``. ``<job_dir>/request.json`` names the plugin file, its expected
SHA-256, the pack's ``plugins/`` folder and the ``AnalysisContext`` fields. The
runner

1. sends everything printed to ``sys.stdout``/``sys.stderr`` into a buffer that
   keeps only the last ``LOG_TAIL_CHARS`` characters and points file
   descriptors 1 and 2 at the null device, so a chatty plugin cannot flood the
   parent; the tail ends up in ``<job_dir>/log.txt``;
2. lets modules under ``plugins/`` load from source only: byte-code caches
   (``__pycache__``) and sourceless ``.pyc``/extension files of the pack are
   never read, and nothing is written anywhere (``-B`` and
   ``PYTHONDONTWRITEBYTECODE=1`` set by the parent). Modules outside the pack
   (the standard library, numpy, scipy, matplotlib, ``backend.plugin_api``)
   load the normal way, from their installed byte code when it is there;
3. reads the plugin file once, checks its SHA-256 against the request (the
   trust check of the parent ran just before) and executes those bytes;
4. calls ``Plugin().run(ctx)`` and writes ``<job_dir>/result.json``.

Exit codes: 0 result written, 3 ``PluginInputError``, 4 the plugin file changed
since the trust check, 2 an unusable request, 1 anything else. This module
imports nothing from the app except ``backend.plugin_api``.
"""

from __future__ import annotations

import hashlib
import importlib.abc
import importlib.machinery
import importlib.util
import io
import json
import numbers
import os
import sys
import traceback
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from types import CodeType, ModuleType
from typing import Final

from backend.plugin_api import (
    AnalysisContext,
    AnalysisResult,
    BaseAnalysisPlugin,
    JsonValue,
    PluginInputError,
)

REQUEST_FILE: Final = "request.json"
RESULT_FILE: Final = "result.json"
LOG_FILE: Final = "log.txt"
OUTPUT_DIRNAME: Final = "out"
NOT_COMPUTED_KEY: Final = "not_computed"
"""``result.json`` key of ``AnalysisResult.not_computed``; older results lack it."""

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_BAD_REQUEST: Final = 2
EXIT_INPUT_ERROR: Final = 3
EXIT_PLUGIN_CHANGED: Final = 4

LOG_TAIL_CHARS: Final = 4000
"""Only the end of the plugin's output is kept (03 3.3)."""
PLUGIN_CLASS_NAME: Final = "Plugin"
UTF8: Final = "utf-8"
STDOUT_FD: Final = 1
STDERR_FD: Final = 2

REQUEST_KEYS: Final = (
    "plugin_file",
    "plugin_sha256",
    "plugins_dir",
    "module",
    "note_name",
    "note_type",
    "selector",
    "data_path",
    "properties",
    "params",
    "output_dir",
)


class RunnerError(Exception):
    """A failure the runner reports with ``exit_code`` and a one-line message."""

    def __init__(self, exit_code: int, message: str) -> None:
        super().__init__(message)
        self.exit_code = exit_code


# --- output capture ---


class TailBuffer(io.TextIOBase):
    """A text stream that remembers only its last ``limit`` characters."""

    def __init__(self, limit: int = LOG_TAIL_CHARS) -> None:
        super().__init__()
        self._limit = limit
        self._text = ""

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        self._text = (self._text + str(text))[-self._limit :]
        return len(text)

    def tail(self) -> str:
        return self._text


def capture_output(buffer: TailBuffer) -> None:
    """Route Python-level output to ``buffer`` and C-level output to the null device."""
    sys.stdout.flush()
    sys.stderr.flush()
    null_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(null_fd, STDOUT_FD)
        os.dup2(null_fd, STDERR_FD)
    finally:
        os.close(null_fd)
    sys.stdout = buffer
    sys.stderr = buffer


# --- source-only imports from the pack ---


class SourceOnlyLoader(importlib.machinery.SourceFileLoader):
    """Compiles the ``.py`` file every time; never reads or writes byte code."""

    def get_code(self, fullname: str) -> CodeType:
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


def _is_within(path: str, root: str) -> bool:
    real = os.path.realpath(path)
    return real == root or real.startswith(root + os.sep)


def source_only_hook(
    plugins_dir: Path,
) -> Callable[[str], importlib.abc.PathEntryFinder]:
    """A ``sys.path_hooks`` entry that serves ``plugins_dir`` from ``.py`` files only.

    Sourceless ``.pyc`` and extension modules in the pack are invisible, so code
    outside the hashed ``plugins/**/*.py`` files cannot be imported from there.
    """
    root = os.path.realpath(plugins_dir)
    make_finder = importlib.machinery.FileFinder.path_hook(
        (SourceOnlyLoader, importlib.machinery.SOURCE_SUFFIXES)
    )

    def hook(entry: str) -> importlib.abc.PathEntryFinder:
        if not _is_within(entry or os.curdir, root):
            raise ImportError("not inside the plugin folder")
        return make_finder(entry)

    return hook


def install_plugin_path(plugins_dir: Path) -> None:
    """Put ``plugins_dir`` first on ``sys.path`` behind the source-only hook."""
    sys.path_hooks.insert(0, source_only_hook(plugins_dir))
    sys.path_importer_cache.clear()
    sys.path.insert(0, str(plugins_dir))


# --- request, plugin, result ---


def read_request(job_dir: Path) -> dict[str, object]:
    try:
        data = json.loads((job_dir / REQUEST_FILE).read_text(encoding=UTF8))
    except (OSError, ValueError) as error:
        raise RunnerError(EXIT_BAD_REQUEST, f"request unreadable: {error}") from None
    if not isinstance(data, dict):
        raise RunnerError(EXIT_BAD_REQUEST, "request is not an object")
    missing = [key for key in REQUEST_KEYS if key not in data]
    if missing:
        raise RunnerError(EXIT_BAD_REQUEST, f"request lacks {missing}")
    return data


def _mapping(value: object, name: str) -> Mapping[str, JsonValue]:
    if not isinstance(value, dict):
        raise RunnerError(EXIT_BAD_REQUEST, f"{name} is not an object")
    return value


def load_plugin_module(
    name: str, plugin_file: Path, expected_sha256: str
) -> ModuleType:
    """Execute the plugin file's bytes as module ``name`` if their hash is expected."""
    source = plugin_file.read_bytes()
    if hashlib.sha256(source).hexdigest() != expected_sha256:
        raise RunnerError(EXIT_PLUGIN_CHANGED, "plugin file changed since the check")
    spec = importlib.util.spec_from_loader(name, loader=None, origin=str(plugin_file))
    if spec is None:
        raise RunnerError(EXIT_FAILED, f"cannot create module {name!r}")
    module = importlib.util.module_from_spec(spec)
    module.__file__ = str(plugin_file)
    sys.modules[name] = module
    code = compile(source, str(plugin_file), "exec", dont_inherit=True)
    exec(code, module.__dict__)  # noqa: S102 - running the trusted plugin is the job
    return module


def plugin_class(module: ModuleType) -> type[BaseAnalysisPlugin]:
    found = getattr(module, PLUGIN_CLASS_NAME, None)
    if not isinstance(found, type) or not issubclass(found, BaseAnalysisPlugin):
        raise RunnerError(EXIT_FAILED, f"module has no {PLUGIN_CLASS_NAME} class")
    return found


def build_context(request: Mapping[str, object]) -> AnalysisContext:
    return AnalysisContext(
        note_name=str(request["note_name"]),
        note_type=str(request["note_type"]),
        selector=str(request["selector"]),
        data_path=Path(str(request["data_path"])),
        properties=_mapping(request["properties"], "properties"),
        params=_mapping(request["params"], "params"),
        output_dir=Path(str(request["output_dir"])),
    )


def _json_number(value: object) -> JsonValue:
    """Numbers as JSON numbers (NaN and infinity included); others as text.

    The parent's ``AnalysisResult.shape_errors()`` rejects the text and booleans.
    """
    if isinstance(value, bool | str) or value is None:
        return value
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        return float(value)
    return repr(value)


def _json_names(value: object) -> JsonValue:
    """``not_computed`` as a JSON list; a lone string stays a string.

    Entries that are not strings pass through like ``fields`` values, and a
    string in place of the sequence is kept as it is, so the parent's
    ``AnalysisResult.shape_errors()`` rejects both instead of guessing.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, Iterable):
        return [_json_number(name) for name in value]
    return repr(value)


def result_payload(result: AnalysisResult) -> dict[str, JsonValue]:
    return {
        "fields": {str(key): _json_number(v) for key, v in result.fields.items()},
        "plots": {str(name): str(file) for name, file in result.plots.items()},
        "quality": str(result.quality),
        "quality_reasons": [str(reason) for reason in result.quality_reasons],
        NOT_COMPUTED_KEY: _json_names(result.not_computed),
    }


def run_job(job_dir: Path) -> int:
    """Run the plugin of ``job_dir``; the return value is the exit code."""
    request = read_request(job_dir)
    plugins_dir = Path(str(request["plugins_dir"]))
    install_plugin_path(plugins_dir)
    module = load_plugin_module(
        str(request["module"]),
        Path(str(request["plugin_file"])),
        str(request["plugin_sha256"]),
    )
    plugin = plugin_class(module)()
    result = plugin.run(build_context(request))
    if not isinstance(result, AnalysisResult):
        raise RunnerError(EXIT_FAILED, f"run() returned {type(result).__name__}")
    text = json.dumps(result_payload(result), ensure_ascii=False)
    (job_dir / RESULT_FILE).write_text(text, encoding=UTF8)
    return EXIT_OK


def _report(buffer: TailBuffer, message: str) -> None:
    buffer.write(message.rstrip("\n") + "\n")


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        sys.stderr.write("usage: python -B -m backend.plugin_runner <job_dir>\n")
        return EXIT_BAD_REQUEST
    job_dir = Path(argv[0])
    buffer = TailBuffer()
    capture_output(buffer)
    try:
        code = run_job(job_dir)
    except RunnerError as error:
        _report(buffer, f"plugin_runner: {error}")
        code = error.exit_code
    except PluginInputError as error:
        _report(buffer, f"PluginInputError: {error}")
        code = EXIT_INPUT_ERROR
    except BaseException:  # noqa: BLE001 - any plugin failure, SystemExit included
        _report(buffer, traceback.format_exc())
        code = EXIT_FAILED
    try:
        (job_dir / LOG_FILE).write_text(buffer.tail(), encoding=UTF8)
    except OSError:
        pass
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
