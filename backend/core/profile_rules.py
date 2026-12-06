"""Shared constants and small rule helpers of profile validation (docs 01 1-7).

This module has no dependency on the other ``profile_*`` modules except the model,
so the checkers, the validator and the registry can all import it.
"""

from __future__ import annotations

import ast
import os
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode

from backend.core.profile_model import EntityDef, ErrorCode, ProfileError

PROFILE_FILE: Final = "profile.yaml"
TEMPLATES_DIR: Final = "templates"
PLUGINS_DIR: Final = "plugins"
MAX_PROFILE_BYTES: Final = 256 * 1024
MAX_ID_PATTERN_CHARS: Final = 200
MAX_SQL_CHARS: Final = 4000

PROFILE_ID_PATTERN: Final = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
ROLE_NAME_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*$")
TYPE_NAME_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*$")
FIELD_KEY_PATTERN: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ITEM_ID_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*$")
MODULE_NAME_PATTERN: Final = re.compile(r"^[a-z_][a-z0-9_]*$")
TEMPLATE_NAME_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*\.knap\.md$")
SQL_START_PATTERN: Final = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
SQL_PARAM_PATTERN: Final = re.compile(r"(?<![:\w]):([A-Za-z_][A-Za-z0-9_]*)")
TOKEN_PATTERN: Final = re.compile(r"\{([^{}]*)\}")
FIELD_TOKEN_PATTERN: Final = re.compile(r"^\{([A-Za-z_][A-Za-z0-9_]*)\}$")

COMMON_ROLES: Final = (
    "inbox",
    "ppt_review",
    "analysis",
    "ppt_imports",
    "ppt_knowledge",
    "literature",
    "concepts",
    "projects",
    "dashboards",
    "templates",
    "attachments",
)
ENTITY_FORBIDDEN_ROLES: Final = frozenset(
    {"ppt_review", "ppt_imports", "ppt_knowledge", "templates", "attachments"}
)
RESERVED_TYPES: Final = frozenset(
    {"ppt_import", "ppt_link_candidate", "ppt_knowledge", "weekly_audit", "web_clip"}
)
RESERVED_VARIABLES: Final = frozenset({"note_name", "seq", "today", "now"})
CLIP_VARIABLES: Final = (
    "clip_markdown",
    "clip_description",
    "clip_published",
    "clip_arxiv_id",
    "clip_pdf_url",
)
GENERATED_FILE_KEYS: Final = frozenset(
    {"generated_by", "body_sha256", "source_path", "source_sha256", "content_hash"}
)
OBSIDIAN_RESERVED_KEYS: Final = frozenset(
    {"publish", "permalink", "description", "image", "cover"}
)
KNAP_KEYWORDS: Final = frozenset(
    "if elseif else endif for in endfor set and or not contains true false null".split()
)
RESERVED_FIELD_KEYS: Final = (
    RESERVED_VARIABLES
    | GENERATED_FILE_KEYS
    | OBSIDIAN_RESERVED_KEYS
    | KNAP_KEYWORDS
    | {"type", "loop"}
)
LIST_ONLY_KEYS: Final = frozenset({"tags", "aliases", "cssclasses"})
NAME_COLUMN: Final = "name"


# --- YAML -----------------------------------------------------------------------


def _construct_unique_mapping(
    loader: yaml.BaseLoader, node: MappingNode, deep: bool = False
) -> dict[Any, Any]:
    seen: set[Any] = set()
    for key_node, _value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


class UniqueKeySafeLoader(yaml.SafeLoader):
    """``SafeLoader`` that refuses a repeated mapping key at any depth (01 1.2).

    ``yaml.safe_load`` silently keeps the last value of a repeated key.
    """


UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


# --- pack files -----------------------------------------------------------------


def pack_file(root: Path, rel: str) -> Path | None:
    """``root/rel`` when it stays inside the pack, else ``None``.

    No component between ``root`` and the file may be a symlink, and the real
    path must be the real pack root followed by ``rel`` unchanged (so ``..`` and
    linked folders such as ``templates -> ../../vault`` are refused). The file
    itself need not exist, so a new template can be checked before it is written.
    """
    real_root = Path(os.path.realpath(root))
    if Path(os.path.realpath(root / rel)) != real_root / rel:
        return None
    return root / rel


@dataclass(frozen=True)
class PackView:
    """A pack directory, optionally overlaid with unsaved drafts (01 1.2 ``files``).

    Disk reads go through ``pack_file``: nothing is read through a symlink.
    """

    root: Path
    overlay: Mapping[str, str] = field(default_factory=dict)

    def read_bytes(self, rel: str) -> bytes | None:
        if rel in self.overlay:
            return self.overlay[rel].encode("utf-8")
        path = pack_file(self.root, rel)
        if path is None or not path.is_file():
            return None
        return path.read_bytes()

    def is_file(self, rel: str) -> bool:
        if rel in self.overlay:
            return True
        path = pack_file(self.root, rel)
        return path is not None and path.is_file()


def template_name(rel: str) -> str | None:
    """The file name when ``rel`` is ``templates/<name>.knap.md`` (01 11)."""
    folder, _, name = rel.partition("/")
    if folder == TEMPLATES_DIR and TEMPLATE_NAME_PATTERN.fullmatch(name):
        return name
    return None


# --- small rules ----------------------------------------------------------------


def error(code: ErrorCode, path: str, message: str) -> ProfileError:
    return ProfileError(code=code, path=path, message=message)


def folder_value_problem(value: object) -> str | None:
    """Return why a role folder value breaks 01 2.2, or ``None`` when it is fine."""
    if not isinstance(value, str) or not value:
        return "folder must be a non-empty string"
    if unicodedata.normalize("NFC", value) != value:
        return "folder must be NFC"
    if value.startswith("/") or value.endswith("/"):
        return "folder must not start or end with '/'"
    for segment in value.split("/"):
        if not segment or segment == ".." or segment.startswith("."):
            return f"bad folder segment {segment!r}"
    return None


def regex_problem(pattern: str) -> str | None:
    """01 2.3: at most 200 characters and compiles with the standard ``re``."""
    if len(pattern) > MAX_ID_PATTERN_CHARS:
        return f"longer than {MAX_ID_PATTERN_CHARS} characters"
    try:
        re.compile(pattern)
    except re.error as exc:
        return f"does not compile: {exc}"
    return None


def sql_text_problem(sql: str) -> str | None:
    """01 6: one SELECT or WITH statement, no ``;``, at most 4000 characters."""
    if not SQL_START_PATTERN.match(sql):
        return "sql must start with SELECT or WITH"
    if ";" in sql:
        return "sql must not contain ';'"
    if len(sql) > MAX_SQL_CHARS:
        return f"sql is longer than {MAX_SQL_CHARS} characters"
    return None


def field_types(entity: EntityDef) -> dict[str, str]:
    """Field key -> declared type, the ``fields`` argument of ``parse_filter``."""
    return {item.key: item.type for item in entity.fields}


def defines_top_level_class(source: bytes, class_name: str) -> bool:
    """Whether the module defines ``class <class_name>`` (parsed, never imported)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return False
    return any(
        isinstance(node, ast.ClassDef) and node.name == class_name for node in tree.body
    )
