"""Built-in knap templates pass the real CLI and follow the template rules.

docs 07 5.2 (every template passes ``knap validate``; a missing CLI is a failure),
03 2.1 (no ``"now" | date``), 01 2.3 and 3.1 (one template per entity, template
format). The CLI is ``backend/node_tools/node_modules/.bin/knap`` (07 chapter 3).
"""

from __future__ import annotations

import os
import re
from functools import cache
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

from backend.core.proc import run_tool

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PROFILES_DIR: Final = REPO_ROOT / "profiles"
CORE_TEMPLATES_DIR: Final = REPO_ROOT / "backend" / "core_templates"
KNAP_BIN: Final = (
    REPO_ROOT / "backend" / "node_tools" / "node_modules" / ".bin" / "knap"
)
KNAP_VERSION: Final = "0.6.0"
KNAP_TIMEOUT_S: Final = 30.0

BUILTIN_IDS: Final = ("evidence-lab", "device-lineage-eln", "computational-sim")
TEMPLATE_SUFFIX: Final = ".knap.md"
TEMPLATE_GLOB: Final = f"*{TEMPLATE_SUFFIX}"

NOW_DATE_FILTER: Final = re.compile(r"""["']now["']\s*\|\s*date\b""")
KNAP_ERROR_LINE: Final = re.compile(r":\d+:\d+: error [A-Z_]+")
FENCE_LINE: Final = "---"
# 01 3.1: no tags, comments or whitespace control inside the frontmatter.
FORBIDDEN_FRONTMATTER_SYNTAX: Final = ("{%", "{#", "{{-", "-}}")


def builtin_template_files() -> list[Path]:
    """Every profile template plus the core templates once that folder exists."""
    files = sorted(PROFILES_DIR.glob(f"*/templates/{TEMPLATE_GLOB}"))
    if CORE_TEMPLATES_DIR.is_dir():
        files.extend(sorted(CORE_TEMPLATES_DIR.glob(TEMPLATE_GLOB)))
    return files


def template_id(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


TEMPLATE_FILES: Final = builtin_template_files()


@cache
def load_entities(profile_id: str) -> dict[str, dict[str, Any]]:
    path = PROFILES_DIR / profile_id / "profile.yaml"
    profile = yaml.safe_load(path.read_text(encoding="utf-8"))
    entities = profile.get("entities")
    assert isinstance(entities, dict), f"{profile_id}: entities is not a mapping"
    return entities


def templates_dir(profile_id: str) -> Path:
    return PROFILES_DIR / profile_id / "templates"


def frontmatter_lines(text: str) -> list[str] | None:
    """Lines between the opening and closing ``---`` fences, or None if unfenced."""
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != FENCE_LINE:
        return None
    for index, line in enumerate(lines[1:], start=1):
        if line.rstrip() == FENCE_LINE:
            return lines[1:index]
    return None


def test_knap_cli_is_installed_at_pinned_version() -> None:
    assert KNAP_BIN.exists(), "knap CLI missing: run npm ci in backend/node_tools"
    assert os.access(KNAP_BIN, os.X_OK)
    result = run_tool([str(KNAP_BIN), "--version"], timeout_s=KNAP_TIMEOUT_S)
    assert result.returncode == 0
    assert result.stdout.decode("utf-8").strip() == KNAP_VERSION


def test_builtin_templates_are_found() -> None:
    profiles_with_templates = {
        path.relative_to(PROFILES_DIR).parts[0]
        for path in TEMPLATE_FILES
        if path.is_relative_to(PROFILES_DIR)
    }
    assert profiles_with_templates == set(BUILTIN_IDS)


@pytest.mark.parametrize("template", TEMPLATE_FILES, ids=template_id)
def test_builtin_template_passes_knap_validate(template: Path) -> None:
    result = run_tool(
        [str(KNAP_BIN), "validate", str(template)], timeout_s=KNAP_TIMEOUT_S
    )
    stderr = result.stderr.decode("utf-8", errors="replace")
    assert result.returncode == 0, stderr
    assert KNAP_ERROR_LINE.search(stderr) is None, stderr


@pytest.mark.parametrize("template", TEMPLATE_FILES, ids=template_id)
def test_builtin_template_has_no_now_date_filter(template: Path) -> None:
    text = template.read_text(encoding="utf-8")
    assert NOW_DATE_FILTER.search(text) is None


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_every_builtin_entity_has_its_template_file(profile_id: str) -> None:
    missing = sorted(
        f"{entity_type}: {entity.get('template')!r}"
        for entity_type, entity in load_entities(profile_id).items()
        if not (templates_dir(profile_id) / str(entity.get("template"))).is_file()
    )
    assert missing == []


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_profile_has_no_orphan_template(profile_id: str) -> None:
    referenced = {
        str(entity.get("template")) for entity in load_entities(profile_id).values()
    }
    on_disk = {path.name for path in templates_dir(profile_id).glob(TEMPLATE_GLOB)}
    assert sorted(on_disk - referenced) == []


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_entity_template_declares_literal_type_in_plain_frontmatter(
    profile_id: str,
) -> None:
    problems: list[str] = []
    for entity_type, entity in load_entities(profile_id).items():
        path = templates_dir(profile_id) / str(entity.get("template"))
        if not path.is_file():
            continue  # reported by test_every_builtin_entity_has_its_template_file
        lines = frontmatter_lines(path.read_text(encoding="utf-8"))
        if lines is None:
            problems.append(f"{path.name}: does not start with a --- frontmatter")
            continue
        if f"type: {entity_type}" not in (line.rstrip() for line in lines):
            problems.append(f"{path.name}: no literal 'type: {entity_type}' line")
        problems.extend(
            f"{path.name}: {token!r} inside frontmatter"
            for token in FORBIDDEN_FRONTMATTER_SYNTAX
            if any(token in line for line in lines)
        )
    assert problems == []
