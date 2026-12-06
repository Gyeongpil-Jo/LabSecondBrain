"""Path resolution for the vault and the read-only external roots (docs 02 chapter 1).

Code that opens a vault file opens only the ``abs_path`` returned by
``resolve_vault_path``. Code that opens a ``raw_path``/``data_path``/``source_path``
value opens only the ``abs_path`` returned by ``resolve_external_path``.
"""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

PathPurpose = Literal["read", "write", "create"]
ExternalRootName = Literal["raw", "ppt_watch"]
ExternalKind = Literal["file", "dir"]

VaultPathErrorCode = Literal[
    "path_empty",
    "path_too_long",
    "path_control_char",
    "path_backslash",
    "path_absolute",
    "path_traversal",
    "path_dot_component",
    "path_symlink",
    "path_outside_root",
    "path_ambiguous",
    "path_not_found",
    "path_is_directory",
    "ext_not_writable",
    "path_unsafe_name",
    "path_case_conflict",
]
ExternalPathErrorCode = Literal[
    "raw_missing",
    "raw_absolute",
    "raw_backslash",
    "raw_traversal",
    "raw_control_char",
    "raw_outside_root",
    "raw_not_found",
]

MAX_PATH_BYTES = 1024
MAX_COMPONENT_BYTES = 255
SAFE_FILENAME_MAX_BYTES = 120
DEFAULT_FILENAME_FALLBACK = "untitled"
UNCERTAIN_MARK = "⟦?⟧"
SEPARATOR = "/"

DEFAULT_WRITABLE_ANYWHERE: frozenset[str] = frozenset({".md", ".canvas"})
DEFAULT_WRITABLE_IN_ATTACHMENTS: frozenset[str] = frozenset({".png"})

FORBIDDEN_NAME_CHARS = frozenset('<>:"/\\|?*#^[]')
LEADING_FORBIDDEN = (".", "-", " ")
TRAILING_FORBIDDEN = (" ", ".")
WINDOWS_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{digit}" for digit in range(1, 10)}
    | {f"LPT{digit}" for digit in range(1, 10)}
)

_CONTROL_CHAR = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_EXTERNAL_ABSOLUTE = re.compile(r"^(?:/|~|[A-Za-z]:|\\\\)")
_WHITESPACE_RUN = re.compile(r"\s+")


class VaultPathError(Exception):
    """A vault path was rejected; ``code`` is one of ``VaultPathErrorCode``."""

    def __init__(self, code: VaultPathErrorCode, rel: str) -> None:
        super().__init__(f"{code}: {rel!r}")
        self.code: VaultPathErrorCode = code
        self.rel = rel


class ExternalPathError(Exception):
    """A path under an external root was rejected (docs 02 1.2)."""

    def __init__(self, code: ExternalPathErrorCode, value: str) -> None:
        super().__init__(f"{code}: {value!r}")
        self.code: ExternalPathErrorCode = code
        self.value = value


@dataclass(frozen=True)
class ResolvedPath:
    rel: str  # vault-relative, "/" separated, NFC: the key for index, policy, API
    disk_rel: str  # spelling stored on disk (may be NFD); missing parts are NFC
    abs_path: Path  # realpath(vault root) / disk_rel
    exists: bool
    ext: str  # lowercase with the dot, "" when there is none


@dataclass(frozen=True)
class VaultPathConfig:
    """What ``resolve_vault_path`` needs to decide.

    ``root`` is resolved with ``realpath`` once, so the vault root itself may be a
    symlink. ``attachment_dirs`` are the ``{attachments}`` role folders of every
    installed profile (the union, docs 02 3.4), vault-relative.
    """

    root: Path
    attachment_dirs: tuple[str, ...] = ()
    writable_anywhere: frozenset[str] = DEFAULT_WRITABLE_ANYWHERE
    writable_in_attachments: frozenset[str] = DEFAULT_WRITABLE_IN_ATTACHMENTS
    _attachment_keys: tuple[str, ...] = field(init=False, repr=False, default=())

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(os.path.realpath(self.root)))
        keys = tuple(
            _fold(folder.strip(SEPARATOR))
            for folder in self.attachment_dirs
            if folder.strip(SEPARATOR)
        )
        object.__setattr__(self, "_attachment_keys", keys)

    def is_under_attachments(self, rel: str) -> bool:
        key = _fold(rel)
        return any(
            key.startswith(folder + SEPARATOR) for folder in self._attachment_keys
        )


@dataclass(frozen=True)
class ExternalRoot:
    """A read-only root. ``host_display`` defaults to the absolute root path."""

    path: Path
    host_display: str = ""

    def __post_init__(self) -> None:
        if not self.host_display:
            object.__setattr__(self, "host_display", str(Path(self.path).absolute()))
        object.__setattr__(self, "path", Path(os.path.realpath(self.path)))


@dataclass(frozen=True)
class ExternalRoots:
    raw: ExternalRoot
    ppt_watch: ExternalRoot

    def get(self, name: ExternalRootName) -> ExternalRoot:
        return self.raw if name == "raw" else self.ppt_watch


@dataclass(frozen=True)
class ExternalPath:
    rel: str
    abs_path: Path
    kind: ExternalKind
    display: str


# --- shared helpers -------------------------------------------------------------


def to_nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _fold(text: str) -> str:
    """NFC + casefold, the comparison key for policy matching and case conflicts."""
    return to_nfc(to_nfc(text).casefold())


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _has_control_char(text: str) -> bool:
    return _CONTROL_CHAR.search(text) is not None


def _is_within(path: str, root: Path) -> bool:
    root_text = str(root)
    return path == root_text or path.startswith(root_text.rstrip(os.sep) + os.sep)


def _list_names(directory: Path) -> list[str]:
    try:
        return os.listdir(directory)
    except (FileNotFoundError, NotADirectoryError):
        return []


def _nfc_matches(directory: Path, component: str) -> list[str]:
    return [name for name in _list_names(directory) if to_nfc(name) == component]


def extension_of(name: str) -> str:
    return Path(name).suffix.lower()


# --- new-name rule and safe_filename -------------------------------------------


def _is_device_name(name: str) -> bool:
    stem = name.split(".", 1)[0].strip()
    return stem.upper() in WINDOWS_DEVICE_NAMES


def is_safe_name(name: str) -> bool:
    """Return whether ``name`` may be used for a new file or folder (docs 02 1.1)."""
    if not name or _has_control_char(name):
        return False
    if any(char in FORBIDDEN_NAME_CHARS for char in name):
        return False
    if name.startswith(LEADING_FORBIDDEN) or name.endswith(TRAILING_FORBIDDEN):
        return False
    return not _is_device_name(name)


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def safe_filename(text: str, *, fallback: str = DEFAULT_FILENAME_FALLBACK) -> str:
    """Turn external text (PPT file name, page title) into a safe file name."""
    cleaned = "".join(
        " " if char in FORBIDDEN_NAME_CHARS or _has_control_char(char) else char
        for char in to_nfc(text)
    )
    cleaned = _WHITESPACE_RUN.sub(" ", cleaned).lstrip("".join(LEADING_FORBIDDEN))
    cleaned = _truncate_utf8(cleaned, SAFE_FILENAME_MAX_BYTES)
    cleaned = cleaned.rstrip("".join(TRAILING_FORBIDDEN))
    if not cleaned or _is_device_name(cleaned):
        return fallback
    return cleaned


# --- vault paths ----------------------------------------------------------------


def _check_vault_syntax(rel: str) -> list[str]:
    """Validate the request string and return its NFC components."""
    if rel == "":
        raise VaultPathError("path_empty", rel)
    nfc_rel = to_nfc(rel)
    if _utf8_len(nfc_rel) > MAX_PATH_BYTES:
        raise VaultPathError("path_too_long", rel)
    if _has_control_char(nfc_rel):
        raise VaultPathError("path_control_char", rel)
    if "\\" in nfc_rel:
        raise VaultPathError("path_backslash", rel)
    if nfc_rel.startswith((SEPARATOR, "~")) or _DRIVE_PREFIX.match(nfc_rel):
        raise VaultPathError("path_absolute", rel)
    components = nfc_rel.split(SEPARATOR)
    if any(component in ("", ".", "..") for component in components):
        raise VaultPathError("path_traversal", rel)
    if any(_utf8_len(component) > MAX_COMPONENT_BYTES for component in components):
        raise VaultPathError("path_too_long", rel)
    if any(component.startswith(".") for component in components):
        raise VaultPathError("path_dot_component", rel)
    return components


def _disk_name_in(directory: Path, component: str, rel: str) -> str | None:
    """Find the on-disk spelling of an NFC component; the case must match."""
    matches = _nfc_matches(directory, component)
    if len(matches) > 1:
        raise VaultPathError("path_ambiguous", rel)
    return matches[0] if matches else None


def _check_new_component(directory: Path, component: str, rel: str) -> None:
    if not is_safe_name(component):
        raise VaultPathError("path_unsafe_name", rel)
    key = _fold(component)
    if any(_fold(name) == key for name in _list_names(directory)):
        raise VaultPathError("path_case_conflict", rel)


def _walk_vault(
    root: Path, components: Iterable[str], purpose: PathPurpose, rel: str
) -> tuple[list[str], bool]:
    """Map NFC components to disk names, lstat-ing every existing component."""
    parts = list(components)
    disk_parts: list[str] = []
    current = root
    exists = True
    for index, component in enumerate(parts):
        disk_name = _disk_name_in(current, component, rel) if exists else None
        if disk_name is None:
            if purpose != "create":
                raise VaultPathError("path_not_found", rel)
            _check_new_component(current, component, rel)
            exists = False
            disk_parts.append(component)
            current = current / component
            continue
        current = current / disk_name
        mode = os.lstat(current).st_mode
        if stat.S_ISLNK(mode):
            raise VaultPathError("path_symlink", rel)
        is_last = index == len(parts) - 1
        if not is_last and not stat.S_ISDIR(mode):
            raise VaultPathError("path_not_found", rel)
        if is_last and stat.S_ISDIR(mode):
            raise VaultPathError("path_is_directory", rel)
        disk_parts.append(disk_name)
    return disk_parts, exists


def _check_writable_extension(
    nfc_rel: str, ext: str, config: VaultPathConfig, rel: str
) -> None:
    if ext in config.writable_anywhere:
        return
    if ext in config.writable_in_attachments and config.is_under_attachments(nfc_rel):
        return
    raise VaultPathError("ext_not_writable", rel)


def resolve_vault_path(
    rel: str, *, purpose: PathPurpose = "read", config: VaultPathConfig
) -> ResolvedPath:
    """Validate a vault-relative path and map it to the file on disk (docs 02 1.1).

    Symlinks are never followed, not even for reads. ``create`` accepts a target
    that already exists (``exists=True``); exclusive creation is the writer's job.
    """
    components = _check_vault_syntax(rel)
    nfc_rel = SEPARATOR.join(components)
    disk_parts, exists = _walk_vault(config.root, components, purpose, rel)
    abs_path = config.root.joinpath(*disk_parts)
    if not _is_within(os.path.realpath(abs_path), config.root):
        raise VaultPathError("path_outside_root", rel)
    ext = extension_of(components[-1])
    if purpose in ("write", "create"):
        _check_writable_extension(nfc_rel, ext, config, rel)
    return ResolvedPath(
        rel=nfc_rel,
        disk_rel=SEPARATOR.join(disk_parts),
        abs_path=abs_path,
        exists=exists,
        ext=ext,
    )


# --- external roots -------------------------------------------------------------


def _is_missing_value(value: str) -> bool:
    stripped = value.strip()
    return stripped == "" or stripped == UNCERTAIN_MARK


def _check_external_syntax(value: str) -> list[str]:
    """Validate a root-relative value and return its NFC components."""
    if _is_missing_value(value):
        raise ExternalPathError("raw_missing", value)
    if _EXTERNAL_ABSOLUTE.match(value):
        raise ExternalPathError("raw_absolute", value)
    if "\\" in value:
        raise ExternalPathError("raw_backslash", value)
    if _has_control_char(value):
        raise ExternalPathError("raw_control_char", value)
    raw_components = to_nfc(value).split(SEPARATOR)
    if ".." in raw_components:
        raise ExternalPathError("raw_traversal", value)
    components = [part for part in raw_components if part not in ("", ".")]
    if not components:
        raise ExternalPathError("raw_missing", value)
    return components


def _external_disk_parts(root: Path, components: list[str]) -> list[str]:
    """Map NFC components to disk names; unmatched components stay as given."""
    disk_parts: list[str] = []
    current = root
    for component in components:
        if os.path.lexists(current / component):
            disk_name = component
        else:
            matches = _nfc_matches(current, component)
            disk_name = matches[0] if len(matches) == 1 else component
        disk_parts.append(disk_name)
        current = current / disk_name
    return disk_parts


def _display_path(host_display: str, rel: str) -> str:
    uses_backslash = "\\" in host_display and SEPARATOR not in host_display
    separator = "\\" if uses_backslash else SEPARATOR
    host = host_display.rstrip("/\\")
    return host + separator + rel.replace(SEPARATOR, separator)


def resolve_external_path(
    root: ExternalRootName, value: str, *, roots: ExternalRoots
) -> ExternalPath:
    """Resolve a ``raw_path``-style value under a read-only root (docs 02 1.2).

    Symlinks are allowed when they end inside the root. ``.`` and empty components
    are dropped from ``rel``.
    """
    external_root = roots.get(root)
    components = _check_external_syntax(value)
    abs_path = external_root.path.joinpath(
        *_external_disk_parts(external_root.path, components)
    )
    real_path = os.path.realpath(abs_path)
    if not _is_within(real_path, external_root.path):
        raise ExternalPathError("raw_outside_root", value)
    if os.path.isdir(real_path):
        kind: ExternalKind = "dir"
    elif os.path.isfile(real_path):
        kind = "file"
    else:
        raise ExternalPathError("raw_not_found", value)
    rel = SEPARATOR.join(components)
    return ExternalPath(
        rel=rel,
        abs_path=abs_path,
        kind=kind,
        display=_display_path(external_root.host_display, rel),
    )
