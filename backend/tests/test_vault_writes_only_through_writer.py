"""D-03: only the writer modules change files under the vault (02 6.3, 8.1).

Two checks:

- A static scan of every module under ``backend/`` (tests and Node tools left
  out). An AST pass marks the expressions derived from the vault root (names
  and attributes that mention ``vault``, ``ResolvedPath.abs_path``, the result of
  ``resolve_vault_path`` and of functions returning such a value, propagated
  through assignments and loops). It fails when a module other than the four
  allowed ones opens such a path for writing, renames, replaces, links,
  unlinks, removes or creates a folder at it, copies onto it, or opens a
  SQLite database there.
- A runtime check with ``sys.addaudithook``: a writer scenario runs while every
  ``open`` for writing, ``os.rename``, ``os.remove``, ``os.link``,
  ``os.mkdir`` and ``os.rmdir`` under the vault root is attributed to the
  innermost app module on the stack. It runs twice: a writer scenario, and the
  whole assembled app from the seed copy through the first tick of every worker
  (PPT import, knowledge sync, two plugin analyses, the weekly audit).

Allowed: ``vault_writer.py``, ``git_manager.py``, ``vault_state.py`` (the
``.labsb/`` state files and the seed copy) and ``audit_log.py`` (only its own
``.labsb/audit_log*.jsonl``; wave 2B moved those writes there).
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import os
import re
import sys
import textwrap
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType
from typing import Final

import pytest

from backend.core.guardrails import WriteOrigin
from backend.settings import Settings
from backend.tests.test_seed_first_tick import running_default_app, wait_for_first_tick
from backend.tests.test_vault_writer import WriterStack, build_stack

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
BACKEND: Final = REPO_ROOT / "backend"
SKIPPED_FOLDERS: Final = frozenset({"tests", "node_tools", "__pycache__"})
ALLOWED_WRITERS: Final = frozenset(
    {"vault_writer.py", "git_manager.py", "vault_state.py", "audit_log.py"}
)

VAULT_NAME: Final = re.compile(r"vault", re.IGNORECASE)
VAULT_ATTRIBUTES: Final = frozenset({"abs_path"})
VAULT_FUNCTIONS: Final = frozenset({"resolve_vault_path"})
WRITE_MODE_CHARS: Final = frozenset("wax+")
WRITE_FLAGS: Final = frozenset({"O_WRONLY", "O_RDWR", "O_CREAT", "O_APPEND", "O_TRUNC"})
WRITE_FLAG_BITS: Final = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

# Module functions that change the file named by the given argument positions.
FUNCTION_SINKS: Final[dict[str, tuple[int, ...]]] = {
    "os.rename": (0, 1),
    "os.replace": (0, 1),
    "os.renames": (0, 1),
    "os.remove": (0,),
    "os.unlink": (0,),
    "os.rmdir": (0,),
    "os.removedirs": (0,),
    "os.mkdir": (0,),
    "os.makedirs": (0,),
    "os.link": (0, 1),
    "os.symlink": (1,),
    "os.truncate": (0,),
    "os.mkfifo": (0,),
    "shutil.copy": (1,),
    "shutil.copy2": (1,),
    "shutil.copyfile": (1,),
    "shutil.copytree": (1,),
    "shutil.move": (0, 1),
    "shutil.rmtree": (0,),
    "sqlite3.connect": (0,),
}
# Path methods that change the receiver; ``replace`` needs exactly one argument
# (``str.replace`` takes two).
PATH_METHOD_SINKS: Final = frozenset(
    {
        "write_text",
        "write_bytes",
        "touch",
        "mkdir",
        "rename",
        "unlink",
        "rmdir",
        "symlink_to",
        "hardlink_to",
    }
)
TEMPFILE_FACTORIES: Final = frozenset(
    {
        "tempfile.mkstemp",
        "tempfile.mkdtemp",
        "tempfile.NamedTemporaryFile",
        "tempfile.TemporaryDirectory",
    }
)


# --- the static scan ---------------------------------------------------------------


@dataclass(frozen=True)
class Violation:
    module: str
    line: int
    sink: str

    def __str__(self) -> str:
        return f"{self.module}:{self.line}: {self.sink} on a vault path"


@dataclass
class _Taint:
    """Vault-derived names per function scope, ``self`` attributes per class."""

    names: set[tuple[str, str]] = field(default_factory=set)
    attributes: set[tuple[str, str]] = field(default_factory=set)
    functions: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _Context:
    scope: str
    owner: str


def _imports(tree: ast.Module) -> dict[str, str]:
    """Local name -> qualified name for ``import x as y`` and ``from x import y``."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _constants(tree: ast.Module) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.value is not None:
                found[node.target.id] = node.value
    return found


def _contexts(tree: ast.Module) -> Iterator[tuple[ast.AST, _Context]]:
    """Every node with its enclosing function (scope) and class (owner)."""

    def visit(node: ast.AST, context: _Context) -> Iterator[tuple[ast.AST, _Context]]:
        for child in ast.iter_child_nodes(node):
            inner = context
            if isinstance(child, ast.ClassDef):
                inner = _Context(context.scope, child.name)
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
                name = getattr(child, "name", "<lambda>")
                inner = _Context(
                    f"{context.scope}.{name}@{child.lineno}", context.owner
                )
            yield child, inner
            yield from visit(child, inner)

    yield from visit(tree, _Context("<module>", "<module>"))


RECEIVERS: Final = ("self", "cls")


@dataclass(frozen=True)
class _Definition:
    scope: str
    params: list[str]
    method: bool


def _definitions(
    nodes: Iterable[tuple[ast.AST, _Context]],
) -> dict[str, list[_Definition]]:
    """Function name -> its scopes and positional parameter names."""
    found: dict[str, list[_Definition]] = {}
    for node, context in nodes:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            arguments = node.args
            params = [a.arg for a in [*arguments.posonlyargs, *arguments.args]]
            params += [a.arg for a in arguments.kwonlyargs]
            method = bool(params) and params[0] in RECEIVERS
            if method:
                params = params[1:]
            found.setdefault(node.name, []).append(
                _Definition(context.scope, params, method)
            )
    return found


class _Scanner:
    def __init__(self, tree: ast.Module, module: str) -> None:
        self.tree = tree
        self.module = module
        self.imports = _imports(tree)
        self.constants = _constants(tree)
        self.nodes = list(_contexts(tree))
        self.taint = _Taint()
        self.definitions = _definitions(self.nodes)

    # --- naming -----------------------------------------------------------------------

    def qualified(self, func: ast.expr) -> str | None:
        if isinstance(func, ast.Name):
            if func.id == "open":
                return "builtins.open"
            return self.imports.get(func.id)
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            module = self.imports.get(func.value.id)
            if module is not None:
                return f"{module}.{func.attr}"
        return None

    # --- taint ------------------------------------------------------------------------

    def tainted(self, expr: ast.AST, context: _Context) -> bool:
        for node in ast.walk(expr):
            if isinstance(node, ast.Name) and (
                VAULT_NAME.search(node.id)
                or (context.scope, node.id) in self.taint.names
            ):
                return True
            if isinstance(node, ast.Attribute) and self._tainted_attribute(
                node, context
            ):
                return True
            if isinstance(node, ast.Call) and self._tainted_call(node):
                return True
        return False

    def _tainted_attribute(self, node: ast.Attribute, context: _Context) -> bool:
        if VAULT_NAME.search(node.attr) or node.attr in VAULT_ATTRIBUTES:
            return True
        return (
            isinstance(node.value, ast.Name)
            and node.value.id == "self"
            and (context.owner, node.attr) in self.taint.attributes
        )

    def _tainted_call(self, node: ast.Call) -> bool:
        func = node.func
        name = func.id if isinstance(func, ast.Name) else None
        if isinstance(func, ast.Attribute):
            name = func.attr
        return name is not None and (
            name in VAULT_FUNCTIONS or name in self.taint.functions
        )

    def _mark(self, target: ast.AST, context: _Context) -> bool:
        before = len(self.taint.names) + len(self.taint.attributes)
        self._mark_target(target, context)
        return len(self.taint.names) + len(self.taint.attributes) != before

    def _mark_target(self, target: ast.AST, context: _Context) -> None:
        """Taint what an assignment binds: names, ``self`` attributes, items."""
        if isinstance(target, ast.Name) and target.id not in RECEIVERS:
            self.taint.names.add((context.scope, target.id))
        elif isinstance(target, ast.Attribute):
            if isinstance(target.value, ast.Name) and target.value.id in RECEIVERS:
                self.taint.attributes.add((context.owner, target.attr))
        elif isinstance(target, ast.Subscript):
            self._mark_target(target.value, context)
        elif isinstance(target, ast.Starred):
            self._mark_target(target.value, context)
        elif isinstance(target, ast.Tuple | ast.List):
            for element in target.elts:
                self._mark_target(element, context)

    def _flows(self, node: ast.AST) -> Iterator[tuple[list[ast.AST], ast.AST]]:
        """(targets, source) pairs of one assignment-like node."""
        if isinstance(node, ast.Assign):
            yield list(node.targets), node.value
        elif isinstance(node, ast.AnnAssign | ast.AugAssign) and node.value:
            yield [node.target], node.value
        elif isinstance(node, ast.NamedExpr):
            yield [node.target], node.value
        elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
            yield [node.target], node.iter

    def _call_flows(
        self, call: ast.Call, context: _Context
    ) -> Iterator[tuple[str, str]]:
        """(callee scope, parameter) pairs that receive a tainted argument."""
        func = call.func
        name = func.id if isinstance(func, ast.Name) else None
        if isinstance(func, ast.Attribute):
            name = func.attr
        for definition in self.definitions.get(name or "", ()):
            if definition.method != isinstance(func, ast.Attribute):
                continue  # ``open(...)`` is not ``Indexer.open``
            for param, arg in zip(definition.params, call.args, strict=False):
                if isinstance(arg, ast.Starred):
                    break
                if self.tainted(arg, context):
                    yield definition.scope, param
            for keyword in call.keywords:
                if keyword.arg in definition.params and self.tainted(
                    keyword.value, context
                ):
                    yield definition.scope, keyword.arg

    def propagate(self) -> None:
        changed = True
        while changed:
            changed = False
            for node, context in self.nodes:
                if isinstance(node, ast.Call):
                    for scope, param in self._call_flows(node, context):
                        if (scope, param) not in self.taint.names:
                            self.taint.names.add((scope, param))
                            changed = True
                for targets, source in self._flows(node):
                    if self.tainted(source, context):
                        for target in targets:
                            changed |= self._mark(target, context)
                if (
                    isinstance(node, ast.Return)
                    and node.value is not None
                    and self.tainted(node.value, context)
                ):
                    function = context.scope.rsplit(".", 1)[-1].split("@")[0]
                    if function not in self.taint.functions:
                        self.taint.functions.add(function)
                        changed = True

    # --- sinks ------------------------------------------------------------------------

    def _opens_for_writing(self, call: ast.Call, mode_index: int) -> bool:
        mode = next((k.value for k in call.keywords if k.arg == "mode"), None)
        if mode is None and len(call.args) > mode_index:
            mode = call.args[mode_index]
        if mode is None:
            return False
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
            return bool(WRITE_MODE_CHARS & set(mode.value))
        return True  # a computed mode: assume the worst

    def _flag_names(self, expr: ast.AST, depth: int = 0) -> set[str]:
        names: set[str] = set()
        for node in ast.walk(expr):
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Name):
                names.add(node.id)
                value = self.constants.get(node.id)
                if value is not None and depth < 3:
                    names |= self._flag_names(value, depth + 1)
        return names

    def _sink_paths(self, call: ast.Call) -> Iterator[tuple[str, ast.AST]]:
        name = self.qualified(call.func)
        if name in ("builtins.open", "io.open"):
            if call.args and self._opens_for_writing(call, 1):
                yield name, call.args[0]
        elif name == "os.open":
            flags = call.args[1] if len(call.args) > 1 else None
            if (
                call.args
                and flags is not None
                and WRITE_FLAGS & self._flag_names(flags)
            ):
                yield name, call.args[0]
        elif name in FUNCTION_SINKS:
            for index in FUNCTION_SINKS[name]:
                if len(call.args) > index:
                    yield name, call.args[index]
            for keyword in call.keywords:
                if keyword.arg in ("dst", "src", "path", "database"):
                    yield name, keyword.value
        elif name in TEMPFILE_FACTORIES:
            for keyword in call.keywords:
                if keyword.arg == "dir":
                    yield name, keyword.value
        elif name is None and isinstance(call.func, ast.Attribute):
            yield from self._method_sink(call, call.func)

    def _method_sink(
        self, call: ast.Call, func: ast.Attribute
    ) -> Iterator[tuple[str, ast.AST]]:
        receiver = func.value
        if func.attr in PATH_METHOD_SINKS:
            yield f"Path.{func.attr}", receiver
        elif func.attr == "replace" and len(call.args) + len(call.keywords) == 1:
            yield "Path.replace", receiver
        elif func.attr == "open" and self._opens_for_writing(call, 0):
            yield "Path.open", receiver

    def violations(self) -> list[Violation]:
        self.propagate()
        found: list[Violation] = []
        for node, context in self.nodes:
            if not isinstance(node, ast.Call):
                continue
            for sink, path in self._sink_paths(node):
                if self.tainted(path, context):
                    found.append(Violation(self.module, node.lineno, sink))
        return found


def scan_source(source: str, module: str) -> list[Violation]:
    """Writes to vault-derived paths in one module's source."""
    return _Scanner(ast.parse(source), module).violations()


def scan_tree(
    root: Path, *, allowed: Iterable[str] = ALLOWED_WRITERS
) -> list[Violation]:
    """Every violation under ``root`` outside the allowed modules."""
    allowed_names = frozenset(allowed)
    found: list[Violation] = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)
        if SKIPPED_FOLDERS & set(relative.parts[:-1]) or path.name in allowed_names:
            continue
        found.extend(scan_source(path.read_text(encoding="utf-8"), relative.as_posix()))
    return found


def test_vault_writes_only_through_writer() -> None:
    violations = scan_tree(BACKEND)
    assert violations == [], "\n".join(str(item) for item in violations)


def test_static_scan_sees_the_writes_of_the_allowed_modules() -> None:
    """The scan is not vacuous: without the allow-list it flags the writers.

    ``audit_log.py`` receives its folder from another module, which an in-module
    scan cannot follow; the runtime check below sees its writes instead.
    """
    flagged = {
        item.module.rsplit("/", 1)[-1] for item in scan_tree(BACKEND, allowed=())
    }
    assert {"vault_writer.py", "vault_state.py", "git_manager.py"} <= flagged


PLANTED: Final[dict[str, str]] = {
    "write_text": """
        from pathlib import Path
        def save(vault_root: Path, name: str) -> None:
            target = vault_root / name
            target.write_text("x")
    """,
    "open_write": """
        def save(settings, name):
            folder = settings.vault_path / "00_Inbox"
            with open(folder / name, "w", encoding="utf-8") as handle:
                handle.write("x")
    """,
    "os_open_flags": """
        import os
        FLAGS = os.O_WRONLY | os.O_CREAT
        class Saver:
            def __init__(self, vault):
                self._root = vault
            def save(self, name):
                fd = os.open(self._root / name, FLAGS, 0o644)
                os.close(fd)
    """,
    "os_rename": """
        import os
        def move(resolved, other):
            os.rename(resolved.abs_path, other)
    """,
    "unlink_via_helper": """
        from pathlib import Path
        class Tidy:
            def __init__(self, root_of_vault: Path):
                self._base = root_of_vault
            def _abs(self, rel):
                return self._base / rel
            def drop(self, rel):
                self._abs(rel).unlink()
    """,
    "mkdir_in_loop": """
        import os
        def folders(vault, names):
            for name in names:
                path = vault / name
                os.makedirs(path, exist_ok=True)
    """,
    "path_replace": """
        def swap(vault_dir, temp):
            temp.replace(vault_dir / "note.md")
            (vault_dir / "x.md").replace(temp)
    """,
    "shutil_copy": """
        import shutil
        def copy_in(source, vault):
            shutil.copy2(source, vault / "copy.md")
    """,
    "resolved_path": """
        from backend.core.paths import resolve_vault_path
        def save(rel, config):
            target = resolve_vault_path(rel, purpose="write", config=config)
            target.abs_path.with_suffix(".bak").write_bytes(b"x")
    """,
    "helper_parameter": """
        import os
        def _store(target, data):
            fd = os.open(target, os.O_WRONLY | os.O_CREAT, 0o644)
            os.write(fd, data)
        def save(resolved, data):
            _store(resolved.abs_path, data)
    """,
    "sqlite_in_vault": """
        import sqlite3
        def connect(vault_root):
            return sqlite3.connect(vault_root / "index.sqlite")
    """,
}


@pytest.mark.parametrize("name", sorted(PLANTED))
def test_static_scan_fails_on_a_planted_violation(tmp_path: Path, name: str) -> None:
    package = tmp_path / "backend_like" / "core"
    package.mkdir(parents=True)
    (package / f"rogue_{name}.py").write_text(textwrap.dedent(PLANTED[name]))
    violations = scan_tree(tmp_path / "backend_like")
    assert violations, f"planted violation {name!r} was not found"
    assert {item.module for item in violations} == {f"core/rogue_{name}.py"}


def test_static_scan_allows_listed_modules_and_non_vault_writes(
    tmp_path: Path,
) -> None:
    root = tmp_path / "backend_like"
    (root / "core").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "core" / "vault_writer.py").write_text(
        textwrap.dedent(PLANTED["write_text"])
    )
    (root / "tests" / "test_x.py").write_text(textwrap.dedent(PLANTED["os_rename"]))
    (root / "core" / "staging.py").write_text(textwrap.dedent("""
            import os
            from pathlib import Path
            def stage(state_dir: Path, text: str) -> None:
                target = state_dir / "tmp" / "note.md"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
                with open(target, "r") as handle:
                    handle.read()
                os.replace(target, state_dir / "done.md")
                label = "vault".replace("v", "V")
            """))
    assert scan_tree(root) == []


# --- the runtime check (sys.addaudithook) ---------------------------------------------


@dataclass(frozen=True)
class FileEvent:
    module: str
    event: str
    path: str


@dataclass
class _Watch:
    root: str = ""
    app_roots: tuple[str, ...] = ()
    events: list[FileEvent] = field(default_factory=list)


_WATCH = _Watch()
_HOOK_INSTALLED: list[bool] = []
PATH_EVENTS: Final[dict[str, tuple[int, ...]]] = {
    "os.rename": (0, 1),
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.mkdir": (0,),
    "os.link": (0, 1),
    "os.symlink": (1,),
    "os.truncate": (0,),
    "shutil.rmtree": (0,),
}


def _app_module(frame: FrameType | None) -> str | None:
    """The innermost frame inside an app root, as a file name."""
    while frame is not None:
        filename = frame.f_code.co_filename
        for root in _WATCH.app_roots:
            if filename.startswith(root):
                return Path(filename).name
        frame = frame.f_back
    return None


def _under_root(raw: object) -> str | None:
    if not isinstance(raw, str | bytes | os.PathLike):
        return None
    path = os.path.realpath(os.fsdecode(raw))
    root = _WATCH.root
    return path if path == root or path.startswith(root + os.sep) else None


def _event_paths(event: str, args: tuple[object, ...]) -> list[object]:
    if event == "open":
        target, mode, flags = (list(args) + [None, None, None])[:3]
        writes = (isinstance(mode, str) and bool(WRITE_MODE_CHARS & set(mode))) or (
            isinstance(flags, int) and bool(flags & WRITE_FLAG_BITS)
        )
        return [target] if writes else []
    return [args[index] for index in PATH_EVENTS.get(event, ()) if index < len(args)]


def _audit_hook(event: str, args: tuple[object, ...]) -> None:
    if not _WATCH.root or (event != "open" and event not in PATH_EVENTS):
        return
    for raw in _event_paths(event, args):
        path = _under_root(raw)
        if path is None:
            continue
        module = _app_module(sys._getframe(1))
        if module is not None:
            _WATCH.events.append(FileEvent(module, event, path))


@dataclass
class Recorder:
    events: list[FileEvent]

    def offenders(self, allowed: Iterable[str] = ALLOWED_WRITERS) -> list[FileEvent]:
        allowed_names = frozenset(allowed)
        return [item for item in self.events if item.module not in allowed_names]


@pytest.fixture
def record_vault_writes() -> Iterator[Callable[[Path, Iterable[Path]], Recorder]]:
    """Start recording writes under a root, attributed to modules in app roots."""
    if not _HOOK_INSTALLED:
        sys.addaudithook(_audit_hook)  # permanent; idle while _WATCH.root is ""
        _HOOK_INSTALLED.append(True)

    def start(root: Path, app_roots: Iterable[Path]) -> Recorder:
        _WATCH.root = os.path.realpath(root)
        _WATCH.app_roots = tuple(os.path.realpath(app) + os.sep for app in app_roots)
        _WATCH.events = []
        return Recorder(_WATCH.events)

    yield start
    _WATCH.root = ""
    _WATCH.app_roots = ()


APP_ROOTS: Final = (BACKEND / "core", BACKEND / "api")


def _run_writer_scenario(stack: WriterStack) -> None:
    writer = stack.writer
    note = "00_Inbox/audit hook.md"
    knowledge = "30_Analysis/PPT_Knowledge/Hook.md"
    plot = "_attachments/Analysis_Plots/Raman-261006-01.hook.png"
    with writer.batch(WriteOrigin.HUMAN_EDIT, "api:notes.create", "create") as batch:
        batch.create(note, '---\ntitle: "hook"\n---\nbody\n')
        batch.write_canvas("90_Dashboards/hook.canvas", '{"nodes": []}')
    with writer.batch(WriteOrigin.AGENT, "plugin:raman_spectrum", "analyze") as batch:
        batch.patch_frontmatter(
            "20_Measurements/Raman/Raman-261006-01.md", {"quality": "check"}
        )
        batch.write_generated(knowledge, "---\ntype: ppt_knowledge\n---\nv1\n")
        batch.write_attachment(plot, b"\x89PNGhook")
        batch_id = batch.id
    (stack.vault / knowledge).write_text(
        (stack.vault / knowledge).read_text() + "edited\n"
    )
    with writer.batch(WriteOrigin.AGENT, "worker:knowledge_linker", "sync") as batch:
        with pytest.raises(Exception, match="generated_file_edited"):
            batch.write_generated(knowledge, "---\ntype: ppt_knowledge\n---\nv2\n")
    writer.rollback(batch_id)
    data = (stack.vault / note).read_bytes()
    with writer.batch(WriteOrigin.HUMAN_EDIT, "api:notes.trash", "trash") as batch:
        batch.trash(note, if_match=hashlib.sha256(data).hexdigest())
    writer.commit_human_edits()


def test_writer_scenario_touches_vault_only_from_allowed_modules(
    tmp_path: Path,
    record_vault_writes: Callable[[Path, Iterable[Path]], Recorder],
) -> None:
    stack = build_stack(tmp_path)
    try:
        recorder = record_vault_writes(stack.vault, APP_ROOTS)
        _run_writer_scenario(stack)
    finally:
        stack.close()
    assert recorder.offenders() == []
    seen = {item.module for item in recorder.events}
    assert {"vault_writer.py", "audit_log.py"} <= seen


FIRST_TICK_ROOTS: Final = (BACKEND,)
"""Every app module (main, app_context, core, api, workers, MCP); tests write
nothing under the vault in that scenario, so a test frame never hides a writer."""
FIRST_TICK_WRITERS: Final = frozenset(
    {"vault_state.py", "vault_writer.py", "audit_log.py"}
)


def test_seed_first_tick_touches_vault_only_from_allowed_modules(
    app_settings: Settings,
    record_vault_writes: Callable[[Path, Iterable[Path]], Recorder],
) -> None:
    """The seed copy, start-up and the first tick of every worker (07 6.3)."""
    recorder = record_vault_writes(app_settings.vault_path, FIRST_TICK_ROOTS)

    with running_default_app(app_settings) as client:
        wait_for_first_tick(client.ctx)

    assert recorder.offenders() == []
    assert FIRST_TICK_WRITERS <= {item.module for item in recorder.events}


def test_runtime_check_catches_a_planted_writer(
    tmp_path: Path,
    record_vault_writes: Callable[[Path, Iterable[Path]], Recorder],
) -> None:
    app = tmp_path / "app"
    app.mkdir()
    (app / "rogue_runtime.py").write_text(textwrap.dedent("""
            import os
            from pathlib import Path
            def scribble(vault: Path) -> None:
                (vault / "rogue.md").write_text("x")
                os.rename(vault / "rogue.md", vault / "rogue2.md")
                (vault / "rogue2.md").unlink()
            """))
    spec = importlib.util.spec_from_file_location(
        "rogue_runtime", app / "rogue_runtime.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    vault = tmp_path / "vault"
    vault.mkdir()
    recorder = record_vault_writes(vault, [app])
    module.scribble(vault)
    offenders = recorder.offenders()
    assert {(item.module, item.event) for item in offenders} == {
        ("rogue_runtime.py", "open"),
        ("rogue_runtime.py", "os.rename"),
        ("rogue_runtime.py", "os.remove"),
    }
