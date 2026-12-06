"""File helpers of the profile registry: discovery, listing, hashing, cloning.

Docs 01 1.1 (discovery), 11 (clone, edit, plugin trust). Profile files live
outside the vault, so they are written here directly, not through VaultWriter.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Final

from backend.core.clock import now_local
from backend.core.profile_model import LocalizedText, PluginFile, ProfileError
from backend.core.profile_rules import (
    PLUGINS_DIR,
    PROFILE_FILE,
    TEMPLATES_DIR,
    error,
    pack_file,
    template_name,
)

PYCACHE_DIRNAME: Final = "__pycache__"
PLUGIN_SUFFIX: Final = ".py"
HASH_CHUNK_BYTES: Final = 1024 * 1024
TOP_LEVEL_KEY: Final = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")
INDENT_CHARS: Final = (" ", "\t")
COMMENT_PREFIX: Final = "#"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def discover_packs(root: Path | None) -> list[Path]:
    """Directories directly under ``root`` that hold a ``profile.yaml`` (01 1.1).

    Names starting with ``.`` or ``_`` and symlinks are skipped.
    """
    if root is None or not root.is_dir():
        return []
    return [
        child
        for child in root.iterdir()
        if not child.name.startswith((".", "_"))
        and not child.is_symlink()
        and child.is_dir()
        and (child / PROFILE_FILE).is_file()
    ]


def local_mtime(path: Path) -> str:
    """A file's mtime as ISO-8601 with the offset of the app clock's zone (05 1.1)."""
    zone = now_local().tzinfo
    seconds = path.stat().st_mtime
    return datetime.fromtimestamp(seconds, tz=zone).isoformat(timespec="seconds")


def file_kind(rel: str) -> str | None:
    """``profile``, ``template``, ``plugin`` or ``None`` for a pack-relative path."""
    if rel == PROFILE_FILE:
        return "profile"
    if template_name(rel) is not None:
        return "template"
    parts = rel.split("/")
    is_python = rel.endswith(PLUGIN_SUFFIX)
    if parts[0] == PLUGINS_DIR and is_python and ".." not in parts and "" not in parts:
        return "plugin"
    return None


def atomic_write(path: Path, data: bytes) -> None:
    """Write through a temporary file in the same folder and ``os.replace`` it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


# --- listing --------------------------------------------------------------------


def plugin_paths(root: Path) -> list[str]:
    """Every ``plugins/**/*.py`` except ``__pycache__`` and symlinks, sorted."""
    plugins = root / PLUGINS_DIR
    if not plugins.is_dir() or plugins.is_symlink():
        return []
    paths: list[str] = []
    for directory, dirnames, filenames in os.walk(plugins):
        dirnames[:] = _walkable(directory, dirnames)
        for name in filenames:
            path = Path(directory, name)
            if name.endswith(PLUGIN_SUFFIX) and not path.is_symlink():
                paths.append(path.relative_to(root).as_posix())
    return sorted(paths)


def plugin_files(root: Path) -> tuple[PluginFile, ...]:
    return tuple(
        PluginFile(
            path=rel, sha256=sha256_file(root / rel), size=(root / rel).stat().st_size
        )
        for rel in plugin_paths(root)
    )


def pack_files(root: Path) -> list[tuple[str, Path]]:
    """``profile.yaml``, the files in ``templates/`` and the plugin modules.

    Nothing reached through a symlink is listed (``pack_file``).
    """
    profile = pack_file(root, PROFILE_FILE)
    found = [(PROFILE_FILE, profile)] if profile is not None else []
    templates = pack_file(root, TEMPLATES_DIR)
    if templates is not None and templates.is_dir():
        found += [
            (f"{TEMPLATES_DIR}/{path.name}", path)
            for path in sorted(templates.iterdir())
            if path.is_file() and not path.is_symlink()
        ]
    found += [(rel, root / rel) for rel in plugin_paths(root)]
    return found


def plugin_tree_errors(root: Path, *, python_only: bool) -> list[ProfileError]:
    """What in ``plugins/`` Python could load without it being hashed (01 7, 11).

    Every pack: ``plugins`` must be a real folder, and no folder or file under
    it may be a symlink or anything but a regular file. With ``python_only``
    (user packs) every file must be a ``.py`` module, ``__pycache__`` included,
    because the trust list hashes ``.py`` files only. Built-in packs skip
    ``__pycache__``: their code is part of the image and needs no trust.
    """
    plugins = root / PLUGINS_DIR
    if not os.path.lexists(plugins):
        return []
    if plugins.is_symlink() or not plugins.is_dir():
        return [error("schema_error", PLUGINS_DIR, "plugins must be a real folder")]
    problems: list[ProfileError] = []
    for directory, dirnames, filenames in os.walk(plugins):
        kept: list[str] = []
        for name in sorted(dirnames):
            path = Path(directory, name)
            if path.is_symlink():
                problems.append(_plugin_error(root, path, "is a symlink"))
            elif python_only or name != PYCACHE_DIRNAME:
                kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            problem = _plugin_file_problem(Path(directory, name), python_only)
            if problem is not None:
                problems.append(_plugin_error(root, Path(directory, name), problem))
    return problems


def _plugin_file_problem(path: Path, python_only: bool) -> str | None:
    if not stat.S_ISREG(path.lstat().st_mode):
        return "is not a regular file"
    if python_only and not path.name.endswith(PLUGIN_SUFFIX):
        return "is not a .py module"
    return None


def _plugin_error(root: Path, path: Path, problem: str) -> ProfileError:
    rel = path.relative_to(root).as_posix()
    return error("schema_error", rel, f"{rel} {problem}")


def _walkable(directory: str, dirnames: list[str]) -> list[str]:
    return sorted(
        name
        for name in dirnames
        if name != PYCACHE_DIRNAME and not Path(directory, name).is_symlink()
    )


# --- clone (01 11) --------------------------------------------------------------


def copy_pack(source: Path, target: Path) -> None:
    """Copy every regular file byte for byte; skip symlinks and ``__pycache__``."""
    for directory, dirnames, filenames in os.walk(source):
        dirnames[:] = _walkable(directory, dirnames)
        relative = Path(directory).relative_to(source)
        (target / relative).mkdir(parents=True, exist_ok=True)
        for name in filenames:
            path = Path(directory, name)
            if path.is_file() and not path.is_symlink():
                shutil.copyfile(path, target / relative / name)


def _flow_text(value: LocalizedText) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    ko = json.dumps(value.ko, ensure_ascii=False)
    en = json.dumps(value.en, ensure_ascii=False)
    return f"{{ko: {ko}, en: {en}}}"


def _key_block(lines: list[str], key: str) -> tuple[int, int] | None:
    """Line range of a top-level key and its indented continuation lines."""
    start = None
    for index, line in enumerate(lines):
        match = TOP_LEVEL_KEY.match(line)
        if match is not None and match.group(1) == key:
            start = index
            break
    if start is None:
        return None
    end = start + 1
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.startswith(INDENT_CHARS):
            end = index + 1
        elif line.strip() and not line.startswith(COMMENT_PREFIX):
            break
    return start, end


def _replace_key(lines: list[str], key: str, new_line: str, after: str | None) -> None:
    block = _key_block(lines, key)
    if block is not None:
        lines[block[0] : block[1]] = [new_line]
        return
    anchor = _key_block(lines, after) if after is not None else None
    lines.insert(anchor[1] if anchor is not None else 0, new_line)


def rewrite_clone_header(
    text: str, new_id: str, name: LocalizedText | None, source_id: str
) -> str:
    """Change only the ``id`` and ``name`` lines and set ``cloned_from`` (01 11).

    Every other line keeps its bytes. ``name=None`` keeps the original name.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    _replace_key(lines, "id", f"id: {new_id}{newline}", None)
    if name is not None:
        _replace_key(lines, "name", f"name: {_flow_text(name)}{newline}", "id")
    cloned = f"cloned_from: {json.dumps(source_id)}{newline}"
    _replace_key(lines, "cloned_from", cloned, "id")
    return "".join(lines)
