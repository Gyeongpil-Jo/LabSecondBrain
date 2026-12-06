"""The knap CLI as a pure function: template + JSON in, text out (docs 03 2.1, D-14).

Each call starts one ``knap`` process through ``backend.core.proc.run_tool``. knap
never writes into the vault: ``render`` returns stdout to the caller, and ``batch``
renders into a staging folder the server chose. ``check_rendered`` re-reads a
rendered note before it is written and rejects anything that is not flat YAML with
the values that were passed in (missing quotes, values that inject keys).
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Final, Literal

import yaml

from backend.core.note_file import NULL_WORDS, is_empty_value, parse_note
from backend.core.proc import (
    ToolResult,
    ToolTimeoutError,
    ToolUnavailableError,
    run_tool,
)
from backend.core.profile_rules import RESERVED_TYPES
from backend.plugin_api import JsonValue

__all__ = [
    "CORE_TEMPLATES_DIR",
    "KNAP_BIN",
    "SUPPORTED_KNAP_VERSION",
    "BatchResult",
    "JsonValue",
    "KnapDataError",
    "KnapDiagnostic",
    "KnapError",
    "KnapLimitError",
    "KnapOutputError",
    "KnapRunner",
    "KnapTemplateError",
    "KnapTimeoutError",
    "KnapUnavailableError",
    "KnapUsageError",
    "RenderResult",
    "check_rendered",
    "core_template_path",
    "parse_diagnostics",
]

KNAP_BIN: Final = (
    Path(__file__).resolve().parents[1]
    / "node_tools"
    / "node_modules"
    / ".bin"
    / "knap"
)
SUPPORTED_KNAP_VERSION: Final = "0.6.0"
CORE_TEMPLATES_DIR: Final = Path(__file__).resolve().parents[1] / "core_templates"
TEMPLATE_SUFFIX: Final = ".knap.md"
DEFAULT_TIMEOUT_S: Final = 10.0
DEFAULT_BATCH_TIMEOUT_S: Final = 60.0
STDIN_ARG: Final = "-"
STAGING_SUFFIX: Final = ".md"

TEMPLATE_ERROR_CODES: Final = frozenset(
    {"PARSE_ERROR", "UNKNOWN_FILTER", "INVALID_FILTER_ARGUMENTS"}
)
DATA_ERROR_CODES: Final = frozenset({"RENDER_ERROR", "FILTER_ERROR", "RESOLVE_ERROR"})
LIMIT_ERROR_CODES: Final = frozenset({"LIMIT_EXCEEDED"})

_DIAGNOSTIC_LINE: Final = re.compile(
    r"^(?P<source>.+?):(?P<line>\d+):(?P<column>\d+): (?P<severity>error|warning) "
    r"(?P<code>[A-Z_]+)(?: \((?P<filter>[^)]+)\))?: (?P<message>.*)$"
)
_RECORD_IN_SOURCE: Final = re.compile(r"record (\d+)")
_CLI_PREFIX: Final = "knap: "

ALWAYS_ALLOWED_KEYS: Final = frozenset({"type", "tags", "aliases", "cssclasses"})
TYPE_KEY: Final = "type"
UNTERMINATED_FENCE: Final = "unterminated_fence"
BOOL_WORDS: Final[Mapping[str, bool]] = {"true": True, "false": False}
WIKILINK_OPEN: Final = "[["
WIKILINK_CLOSE: Final = "]]"

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class KnapDiagnostic:
    """One stderr line of knap. ``line``, ``column`` and ``record`` start at 1."""

    severity: Severity
    code: str
    message: str
    line: int
    column: int
    filter: str | None = None
    record: int | None = None


@dataclass(frozen=True)
class RenderResult:
    output: str
    warnings: list[KnapDiagnostic] = field(default_factory=list)


@dataclass(frozen=True)
class BatchResult:
    """``files[i]`` is the staging file of ``records[i]``."""

    files: list[Path]
    warnings: list[KnapDiagnostic] = field(default_factory=list)


class KnapError(Exception):
    """Base class; ``code`` is the API error code (docs 03 2.1, 05 1.2)."""

    code: ClassVar[str] = "knap_error"

    def __init__(
        self, message: str, diagnostics: Sequence[KnapDiagnostic] = ()
    ) -> None:
        super().__init__(message)
        self.diagnostics = list(diagnostics)


class KnapUnavailableError(KnapError):
    """The CLI is missing, cannot run, or is not the pinned version."""

    code = "knap_unavailable"


class KnapTimeoutError(KnapError):
    """knap ran out of time (a runaway regex in a template included)."""

    code = "knap_timeout"


class KnapTemplateError(KnapError):
    """The template is broken; the diagnostics carry line and column."""

    code = "template_invalid"


class KnapDataError(KnapError):
    """The template is valid but these values cannot be rendered."""

    code = "template_data_error"

    @property
    def record(self) -> int | None:
        """The 1-based batch record that failed (knap stops at the first)."""
        for diagnostic in self.diagnostics:
            if diagnostic.record is not None:
                return diagnostic.record
        return None


class KnapLimitError(KnapError):
    """A knap render limit was exceeded (value length, operation count)."""

    code = "template_limit"


class KnapUsageError(KnapError):
    """Any other ``knap: ...`` failure: a defect on our side."""

    code = "knap_usage"


class KnapOutputError(KnapError):
    """``check_rendered()`` refused a rendered note."""

    code = "render_output_invalid"

    def __init__(self, reason: str, message: str, key: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.key = key


def core_template_path(note_type: str) -> Path:
    """``backend/core_templates/<type>.knap.md`` of a reserved core type (03 2.1).

    Entity templates live in their profile folder; this lookup only knows the
    five core types, so no request string ever becomes a template path.
    """
    if note_type not in RESERVED_TYPES:
        raise ValueError(f"{note_type!r} is not a core note type")
    return CORE_TEMPLATES_DIR / f"{note_type}{TEMPLATE_SUFFIX}"


# --- stderr ----------------------------------------------------------------------


def _record_number(source: str) -> int | None:
    matches = _RECORD_IN_SOURCE.findall(source)
    return int(matches[-1]) if matches else None


def _diagnostic_from_match(match: re.Match[str]) -> KnapDiagnostic:
    severity: Severity = "error" if match["severity"] == "error" else "warning"
    return KnapDiagnostic(
        severity=severity,
        code=match["code"],
        message=match["message"],
        line=int(match["line"]),
        column=int(match["column"]),
        filter=match["filter"],
        record=_record_number(match["source"]),
    )


def parse_diagnostics(stderr: str) -> tuple[list[KnapDiagnostic], list[str]]:
    """Split knap stderr into diagnostics and ``knap: ...`` CLI messages.

    ``Help:`` hints, the "Template is valid" line and batch summaries are dropped.
    """
    diagnostics: list[KnapDiagnostic] = []
    cli_messages: list[str] = []
    for line in stderr.splitlines():
        match = _DIAGNOSTIC_LINE.match(line)
        if match:
            diagnostics.append(_diagnostic_from_match(match))
        elif line.startswith(_CLI_PREFIX):
            cli_messages.append(line[len(_CLI_PREFIX) :])
    return diagnostics, cli_messages


def _summary(errors: Sequence[KnapDiagnostic], cli_messages: Sequence[str]) -> str:
    parts = [f"{d.line}:{d.column}: {d.code}: {d.message}" for d in errors]
    return "; ".join(parts or cli_messages) or "knap failed without a message"


def _failure(stderr: str) -> KnapError:
    """Map a non-zero knap exit to the exception of docs 03 2.1."""
    diagnostics, cli_messages = parse_diagnostics(stderr)
    errors = [d for d in diagnostics if d.severity == "error"]
    codes = {d.code for d in errors}
    message = _summary(errors, cli_messages)
    if codes & TEMPLATE_ERROR_CODES:
        return KnapTemplateError(message, errors)
    if codes & LIMIT_ERROR_CODES:
        return KnapLimitError(message, errors)
    if codes & DATA_ERROR_CODES:
        return KnapDataError(message, errors)
    return KnapUsageError(message, errors)


def _warnings(stderr: str) -> list[KnapDiagnostic]:
    diagnostics, _ = parse_diagnostics(stderr)
    return [d for d in diagnostics if d.severity == "warning"]


def _decode(data: bytes, what: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise KnapUsageError(f"knap {what} is not valid UTF-8: {error}") from error


def _json_input(value: object) -> bytes:
    """Strict JSON for stdin; NaN and infinities raise ``ValueError`` before spawn."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")


# --- runner ----------------------------------------------------------------------


class KnapRunner:
    """Starts the knap CLI once per call; see the argv table in docs 03 2.1."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        batch_timeout_s: float = DEFAULT_BATCH_TIMEOUT_S,
    ) -> None:
        if not command:
            raise ValueError("command must name the knap executable")
        self._command = list(command)
        self._timeout_s = timeout_s
        self._batch_timeout_s = batch_timeout_s
        self._version_checked = False

    def version(self) -> str:
        result = self._run(["--version"], stdin=None, timeout_s=self._timeout_s)
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace").strip()
            raise KnapUnavailableError(f"knap --version failed: {stderr}")
        return _decode(result.stdout, "version").strip()

    def validate(self, template_path: Path) -> list[KnapDiagnostic]:
        """Static check of a template file; ``[]`` means valid."""
        return self._validate([_absolute(template_path)], stdin=None)

    def validate_text(self, template_text: str) -> list[KnapDiagnostic]:
        """Static check of editor content that is not saved yet."""
        return self._validate([STDIN_ARG], stdin=template_text.encode("utf-8"))

    def render(
        self, template_path: Path, variables: Mapping[str, JsonValue]
    ) -> RenderResult:
        """Render one note; the whole stdout is the note text."""
        stdin = _json_input(dict(variables))
        argv = ["render", _absolute(template_path), "--data", STDIN_ARG]
        result = self._run_checked(argv, stdin=stdin, timeout_s=self._timeout_s)
        stderr = _decode(result.stderr, "stderr")
        if result.returncode != 0:
            raise _failure(stderr)
        return RenderResult(_decode(result.stdout, "output"), _warnings(stderr))

    def batch(
        self,
        template_path: Path,
        records: Sequence[Mapping[str, JsonValue]],
        *,
        staging_dir: Path,
    ) -> BatchResult:
        """Render ``records`` into ``staging_dir/1.md`` ... ``N.md`` in order."""
        if not records:
            raise ValueError("knap batch needs at least one record")
        stdin = _json_input([dict(record) for record in records])
        argv = [
            "batch",
            _absolute(template_path),
            "--data",
            STDIN_ARG,
            "--format",
            "json",
            "--output-dir",
            _absolute(staging_dir),
        ]
        result = self._run_checked(argv, stdin=stdin, timeout_s=self._batch_timeout_s)
        stderr = _decode(result.stderr, "stderr")
        if result.returncode != 0:
            raise _failure(stderr)
        files = _staging_files(Path(_absolute(staging_dir)), len(records))
        return BatchResult(files, _warnings(stderr))

    # -- process plumbing ---------------------------------------------------------

    def _validate(self, args: list[str], stdin: bytes | None) -> list[KnapDiagnostic]:
        result = self._run_checked(
            ["validate", *args], stdin=stdin, timeout_s=self._timeout_s
        )
        diagnostics, cli_messages = parse_diagnostics(_decode(result.stderr, "stderr"))
        if result.returncode != 0 and not diagnostics:
            raise KnapUsageError(_summary([], cli_messages))
        return diagnostics

    def _run_checked(
        self, args: list[str], *, stdin: bytes | None, timeout_s: float
    ) -> ToolResult:
        self._ensure_supported_version()
        return self._run(args, stdin=stdin, timeout_s=timeout_s)

    def _ensure_supported_version(self) -> None:
        if self._version_checked:
            return
        found = self.version()
        if found != SUPPORTED_KNAP_VERSION:
            raise KnapUnavailableError(
                f"knap {found!r} found, {SUPPORTED_KNAP_VERSION} required"
            )
        self._version_checked = True

    def _run(
        self, args: list[str], *, stdin: bytes | None, timeout_s: float
    ) -> ToolResult:
        try:
            return run_tool([*self._command, *args], stdin=stdin, timeout_s=timeout_s)
        except ToolUnavailableError as error:
            raise KnapUnavailableError(str(error)) from error
        except ToolTimeoutError as error:
            raise KnapTimeoutError(str(error)) from error


def _absolute(path: Path) -> str:
    return str(Path(path).absolute())


def _staging_files(staging_dir: Path, count: int) -> list[Path]:
    files = [
        staging_dir / f"{number}{STAGING_SUFFIX}" for number in range(1, count + 1)
    ]
    missing = [path.name for path in files if not path.is_file()]
    if missing:
        raise KnapUsageError(f"knap batch did not write {', '.join(missing)}")
    return files


# --- check_rendered ----------------------------------------------------------------


def check_rendered(
    text: str,
    *,
    note_type: str,
    expected: Mapping[str, JsonValue],
    allowed_keys: Collection[str],
) -> None:
    """Re-read a rendered note before it is written (docs 03 2.1, 02 2.1-2.2).

    Raises ``KnapOutputError`` unless the note has a valid, flat frontmatter whose
    ``type`` is ``note_type``, whose keys are ``allowed_keys`` or the Obsidian
    keys, and whose value for every key of ``expected`` equals the passed value.
    """
    mapping = _frontmatter_mapping(text)
    values = _flat_values(mapping)
    _check_type(values, note_type)
    _check_keys(values, allowed_keys)
    for key, value in expected.items():
        if not _matches(values.get(key), value):
            raise KnapOutputError(
                "value_mismatch", f"{key!r} does not read back as {value!r}", key
            )


def _frontmatter_mapping(text: str) -> yaml.MappingNode | None:
    """The frontmatter root node, once ``note_file`` reads it as ``ok`` (02 2.1).

    The state comes from ``parse_note`` so a rendered note passes here exactly
    when the vault reader would not mark it ``fm_state="error"``.
    """
    parsed = parse_note(text)
    yaml_text = parsed.parts.yaml_text
    if yaml_text is None or parsed.fm_error == UNTERMINATED_FENCE:
        raise KnapOutputError("no_frontmatter", "the rendered note has no frontmatter")
    if parsed.fm_error is not None:
        raise KnapOutputError(parsed.fm_error, f"frontmatter error {parsed.fm_error}")
    root = yaml.compose(yaml_text, Loader=yaml.CSafeLoader)
    return root if isinstance(root, yaml.MappingNode) else None


def _flat_values(mapping: yaml.MappingNode | None) -> dict[str, yaml.Node]:
    """Top-level values by key; ``parse_note`` already rejected bad keys."""
    values: dict[str, yaml.Node] = {}
    for key_node, value_node in _pairs(mapping):
        key = key_node.value
        if not _is_flat(value_node):
            raise KnapOutputError("nested_value", f"{key!r} has a nested value", key)
        values[key] = value_node
    return values


def _pairs(mapping: yaml.MappingNode | None) -> Iterator[tuple[yaml.Node, yaml.Node]]:
    if mapping is not None:
        yield from mapping.value


def _is_flat(node: yaml.Node) -> bool:
    if isinstance(node, yaml.ScalarNode):
        return True
    if isinstance(node, yaml.SequenceNode):
        return all(isinstance(item, yaml.ScalarNode) for item in node.value)
    return False


def _check_type(values: Mapping[str, yaml.Node], note_type: str) -> None:
    node = values.get(TYPE_KEY)
    if not isinstance(node, yaml.ScalarNode) or node.value != note_type:
        raise KnapOutputError("wrong_type", f"type is not {note_type!r}", TYPE_KEY)


def _check_keys(values: Mapping[str, yaml.Node], allowed_keys: Collection[str]) -> None:
    allowed = ALWAYS_ALLOWED_KEYS | set(allowed_keys)
    for key in values:
        if key not in allowed:
            raise KnapOutputError("unexpected_key", f"undeclared key {key!r}", key)


# --- value comparison (empty values per docs 01 3.1, lexical rules per 02 2.2) ------


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _is_plain(node: yaml.ScalarNode) -> bool:
    """Plain (unquoted) style: ``None`` from the Python composer, ``""`` from C."""
    return not node.style


def _is_empty_node(node: yaml.Node | None) -> bool:
    """Empty exactly when ``note_file`` reads the node as an empty value."""
    if node is None:
        return True
    if isinstance(node, yaml.SequenceNode):
        return all(
            isinstance(item, yaml.ScalarNode) and _is_empty_scalar(item)
            for item in node.value
        )
    return isinstance(node, yaml.ScalarNode) and _is_empty_scalar(node)


def _is_empty_scalar(node: yaml.ScalarNode) -> bool:
    if _is_plain(node) and node.value in NULL_WORDS:
        return True
    return is_empty_value(_nfc(node.value))


def _matches(node: yaml.Node | None, value: JsonValue) -> bool:
    if is_empty_value(value):
        return _is_empty_node(node)
    if node is None or _is_empty_node(node):
        return False
    if isinstance(value, list):
        return isinstance(node, yaml.SequenceNode) and _items_match(node, value)
    if isinstance(node, yaml.ScalarNode):
        return _scalar_matches(node.value, value)
    return False


def _items_match(node: yaml.SequenceNode, values: list[JsonValue]) -> bool:
    items = node.value
    return len(items) == len(values) and all(
        _scalar_matches(item.value, value)
        for item, value in zip(items, values, strict=True)
    )


def _scalar_matches(raw: str, value: JsonValue) -> bool:
    if isinstance(value, bool):
        return BOOL_WORDS.get(raw.lower()) is value
    if isinstance(value, int | float):
        return _number_matches(raw, value)
    if isinstance(value, str):
        text = _nfc(value)
        return _nfc(raw) in (text, f"{WIKILINK_OPEN}{text}{WIKILINK_CLOSE}")
    return False


def _number_matches(raw: str, value: float) -> bool:
    try:
        number = float(raw)
    except ValueError:
        return False
    return math.isfinite(number) and number == float(value)
