"""Two-stage validation of a profile pack (docs 01 1.2).

Stage one is static: YAML with unique keys, the pydantic model and every cross
reference (``profile_checks``). Stage two runs tools: ``knap validate`` and a trial
render of every template (01 3.1), and a prepare of every ``sql`` preset and
``audit_checks`` statement against an empty copy of the three index views (02 9.2).
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

import yaml
from pydantic import ValidationError

from backend.core import clock
from backend.core.knap_runner import (
    KnapDiagnostic,
    KnapError,
    KnapOutputError,
    RenderResult,
    check_rendered,
)
from backend.core.note_file import parse_note
from backend.core.profile_checks import CrossReferenceChecker
from backend.core.profile_model import (
    SCHEMA_VERSION,
    EntityDef,
    ErrorCode,
    FieldDef,
    ProfileError,
    ProfileSnapshot,
    SqlSpec,
)
from backend.core.profile_rules import (
    CLIP_VARIABLES,
    COMMON_ROLES,
    MAX_PROFILE_BYTES,
    PROFILE_FILE,
    PROFILE_ID_PATTERN,
    ROLE_NAME_PATTERN,
    SQL_PARAM_PATTERN,
    TEMPLATES_DIR,
    PackView,
    UniqueKeySafeLoader,
    error,
    folder_value_problem,
    template_name,
)

DATETIME_FORMAT: Final = "%Y-%m-%dT%H:%M:%S"
SAMPLE_TEXT: Final = "sample text"
SAMPLE_PATH: Final = "sample/data.csv"
SAMPLE_NUMBER: Final = 1.5
SAMPLE_LINK: Final = "Sample note"
SAMPLE_ITEM: Final = "sample item"
SAMPLE_SEQ: Final = 1
VIEW_SCHEMA: Final = (
    "CREATE TABLE notes (note_id INTEGER, path TEXT, name TEXT, type TEXT,"
    " title TEXT, mtime TEXT)",
    "CREATE TABLE props (note_id INTEGER, key TEXT, type TEXT, text TEXT,"
    " num REAL, idx INTEGER)",
    "CREATE TABLE links (src_id INTEGER, dst_name TEXT, dst_id INTEGER,"
    " field TEXT, kind TEXT)",
)
VIEW_NAMES: Final = frozenset({"notes", "props", "links"})


# --- stage one ------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedProfile:
    raw: dict[str, Any] | None
    errors: tuple[ProfileError, ...]


@dataclass(frozen=True)
class Stage1Result:
    snapshot: ProfileSnapshot | None  # set only when there are no errors
    raw: dict[str, Any] | None  # the parsed YAML, also for an invalid profile
    errors: tuple[ProfileError, ...]


def parse_profile_yaml(data: bytes | None) -> ParsedProfile:
    """Read ``profile.yaml`` bytes; every failure here is ``yaml_error``."""
    if data is None:
        return _yaml_failure("profile.yaml is missing")
    if len(data) > MAX_PROFILE_BYTES:
        return _yaml_failure(f"profile.yaml is larger than {MAX_PROFILE_BYTES} bytes")
    try:
        loaded = yaml.load(data.decode("utf-8"), Loader=UniqueKeySafeLoader)
    except UnicodeDecodeError:
        return _yaml_failure("profile.yaml is not UTF-8")
    except yaml.YAMLError as exc:
        return _yaml_failure(f"YAML error: {exc}")
    if not isinstance(loaded, dict):
        return _yaml_failure("the top level of profile.yaml is not a mapping")
    return ParsedProfile(raw=loaded, errors=())


def _yaml_failure(message: str) -> ParsedProfile:
    return ParsedProfile(raw=None, errors=(error("yaml_error", PROFILE_FILE, message),))


def readable_role_folders(raw: Mapping[str, Any] | None) -> dict[str, str]:
    """Role folders that obey 01 2.2, read from a possibly invalid profile (D-06)."""
    folders = raw.get("folders") if raw is not None else None
    if not isinstance(folders, dict):
        return {}
    return {
        role: value
        for role, value in folders.items()
        if isinstance(role, str)
        and ROLE_NAME_PATTERN.fullmatch(role)
        and folder_value_problem(value) is None
    }


def _id_errors(
    raw: Mapping[str, Any], dir_name: str, is_user: bool, builtin_ids: Iterable[str]
) -> list[ProfileError]:
    profile_id = raw.get("id")
    if not isinstance(profile_id, str) or not PROFILE_ID_PATTERN.fullmatch(profile_id):
        return [error("bad_id", "id", f"{profile_id!r} is not a valid profile id")]
    if profile_id != dir_name:
        return [error("bad_id", "id", f"{profile_id!r} differs from {dir_name!r}")]
    if is_user and profile_id in set(builtin_ids):
        return [error("bad_id", "id", f"{profile_id!r} is a built-in profile id")]
    return []


def _schema_version_errors(raw: Mapping[str, Any]) -> list[ProfileError]:
    version = raw.get("schema_version")
    if type(version) is int and version == SCHEMA_VERSION:
        return []
    message = f"schema_version must be {SCHEMA_VERSION}, got {version!r}"
    return [error("schema_error", "schema_version", message)]


def _folder_errors(raw: Mapping[str, Any]) -> list[ProfileError]:
    folders = raw.get("folders")
    if not isinstance(folders, dict):
        return []  # the model reports the wrong type as schema_error
    problems = [
        error("bad_folders", "folders", f"common role {role!r} is missing")
        for role in COMMON_ROLES
        if role not in folders
    ]
    owners: dict[str, str] = {}
    for role, value in folders.items():
        location = f"folders.{role}"
        if not isinstance(role, str) or not ROLE_NAME_PATTERN.fullmatch(role):
            problems.append(error("bad_folders", location, "bad role name"))
            continue
        problem = folder_value_problem(value)
        if problem is None and value in owners:
            problem = f"{role!r} and {owners[value]!r} share {value!r}"
        if problem is not None:
            problems.append(error("bad_folders", location, problem))
        else:
            owners[value] = role
    return problems


def _model_errors(exc: ValidationError) -> list[ProfileError]:
    problems: list[ProfileError] = []
    for item in exc.errors(include_url=False):
        loc = item["loc"]
        in_spec = len(loc) > 2 and loc[0] == "query_presets" and loc[2] == "spec"
        code: ErrorCode = "bad_preset" if in_spec else "schema_error"
        problems.append(error(code, _loc_text(loc), item["msg"]))
    return problems


def _loc_text(loc: Iterable[int | str]) -> str:
    parts: list[str] = []
    for part in loc:
        if isinstance(part, int):
            parts.append(f"[{part}]")
        else:
            parts.append(f".{part}" if parts else part)
    return "".join(parts)


def validate_stage1(
    pack: PackView, *, dir_name: str, is_user: bool, builtin_ids: Iterable[str]
) -> Stage1Result:
    """Static validation (01 1.2 stage one)."""
    parsed = parse_profile_yaml(pack.read_bytes(PROFILE_FILE))
    raw = parsed.raw
    if raw is None:
        return Stage1Result(snapshot=None, raw=None, errors=parsed.errors)
    problems = _id_errors(raw, dir_name, is_user, builtin_ids)
    problems += _schema_version_errors(raw) + _folder_errors(raw)
    try:
        snapshot = ProfileSnapshot.model_validate(raw)
    except ValidationError as exc:
        problems += _model_errors(exc)
        return Stage1Result(snapshot=None, raw=raw, errors=tuple(problems))
    problems += CrossReferenceChecker(snapshot, pack).run()
    if problems:
        return Stage1Result(snapshot=None, raw=raw, errors=tuple(problems))
    return Stage1Result(snapshot=snapshot, raw=raw, errors=())


# --- stage two: SQL -------------------------------------------------------------


def _authorize_views(
    action: int, arg1: str | None, _arg2: str | None, _db: str | None, _src: str | None
) -> int:
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and arg1 in VIEW_NAMES:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def prepare_problem(sql: str) -> str | None:
    """Prepare ``sql`` on an empty copy of the three views; return the failure.

    Only reads of ``notes``, ``props``, ``links`` and function calls are allowed,
    like the indexer's preset connection (02 9.2).
    """
    connection = sqlite3.connect(":memory:")
    try:
        for statement in VIEW_SCHEMA:
            connection.execute(statement)
        connection.set_authorizer(_authorize_views)
        names = set(SQL_PARAM_PATTERN.findall(sql))
        connection.execute(f"EXPLAIN {sql}", dict.fromkeys(names))
    except (sqlite3.Error, sqlite3.Warning) as exc:
        return f"sql does not prepare: {exc}"
    finally:
        connection.close()
    return None


def sql_errors(snapshot: ProfileSnapshot) -> list[ProfileError]:
    statements = [
        (f"query_presets[{index}].spec.sql", preset.spec.sql)
        for index, preset in enumerate(snapshot.query_presets)
        if isinstance(preset.spec, SqlSpec)
    ]
    statements += [
        (f"audit_checks[{index}].sql", check.sql)
        for index, check in enumerate(snapshot.audit_checks)
    ]
    problems: list[ProfileError] = []
    for path, sql in statements:
        message = prepare_problem(sql)
        if message is not None:
            problems.append(error("bad_preset", path, message))
    return problems


# --- stage two: templates -------------------------------------------------------


class TemplateRunner(Protocol):
    """The part of ``KnapRunner`` (03 2.1) that stage two uses."""

    def validate(self, template_path: Path) -> list[KnapDiagnostic]: ...

    def render(
        self, template_path: Path, variables: Mapping[str, Any]
    ) -> RenderResult: ...


def sample_value(declared: FieldDef, entity: EntityDef) -> object:
    """A typed sample of one field for the trial render (01 3.1)."""
    now = clock.now_local()
    if declared.type == "enum":
        allowed = entity.allowed_values(declared.key)
        return allowed[0] if allowed else SAMPLE_TEXT
    samples: dict[str, object] = {
        "text": SAMPLE_TEXT,
        "path": SAMPLE_PATH,
        "date": now.date().isoformat(),
        "datetime": now.strftime(DATETIME_FORMAT),
        "number": SAMPLE_NUMBER,
        "bool": True,
        "link": SAMPLE_LINK,
        "link_list": [SAMPLE_LINK],
        "list": [SAMPLE_ITEM],
    }
    return samples[declared.type]


def sample_variables(entity: EntityDef, *, is_import: bool) -> dict[str, object]:
    """Every ``human`` and ``system`` field plus the reserved variables (01 3.1)."""
    now = clock.now_local()
    variables: dict[str, object] = {
        "note_name": entity.id_example or SAMPLE_LINK,
        "seq": SAMPLE_SEQ,
        "today": now.date().isoformat(),
        "now": now.strftime(DATETIME_FORMAT),
    }
    for declared in entity.fields:
        if declared.owner != "plugin":
            variables[declared.key] = sample_value(declared, entity)
    if is_import:
        variables.update(dict.fromkeys(CLIP_VARIABLES, SAMPLE_TEXT))
    return variables


def rendered_frontmatter_problems(
    text: str, type_name: str, entity: EntityDef
) -> list[str]:
    """Flat frontmatter, ``type`` equal to the entity, exactly its keys (01 3.1).

    The first three checks are the ones ``check_rendered`` (03 2.1) applies to
    every rendered note, so a template that passes here passes there as well.
    """
    declared = [item.key for item in entity.fields]
    try:
        check_rendered(text, note_type=type_name, expected={}, allowed_keys=declared)
    except KnapOutputError as exc:
        return [f"{exc.reason}: {exc}"]
    present = {prop.key for prop in parse_note(text).properties}
    missing = sorted(set(declared) - present)
    return [f"declared keys are missing: {missing}"] if missing else []


def _diagnostic_text(item: KnapDiagnostic) -> str:
    return f"line {item.line}:{item.column} {item.code}: {item.message}"


class TemplateTrial:
    """``knap validate`` plus the trial render of every entity template."""

    def __init__(
        self, snapshot: ProfileSnapshot, pack: PackView, runner: TemplateRunner
    ) -> None:
        self.snapshot = snapshot
        self.pack = pack
        self.runner = runner
        literature = snapshot.literature
        self.import_entity = literature.import_entity if literature else None

    def run(self, scratch: Path) -> list[ProfileError]:
        drafts = {name for rel in self.pack.overlay if (name := template_name(rel))}
        used = {entity.template for entity in self.snapshot.entities.values()}
        paths = {name: self._path(name, scratch) for name in sorted(used | drafts)}
        problems = [
            p for name, path in paths.items() for p in self._validate(name, path)
        ]
        if problems:
            return problems
        for type_name, entity in self.snapshot.entities.items():
            problems += self._render(type_name, entity, paths[entity.template])
        return problems

    def _path(self, name: str, scratch: Path) -> Path:
        rel = f"{TEMPLATES_DIR}/{name}"
        if rel not in self.pack.overlay:
            return self.pack.root / rel
        draft = scratch / name
        draft.write_bytes(self.pack.overlay[rel].encode("utf-8"))
        return draft

    def _validate(self, name: str, path: Path) -> list[ProfileError]:
        location = f"{TEMPLATES_DIR}/{name}"
        try:
            diagnostics = self.runner.validate(path)
        except KnapError as exc:
            return [error("bad_template", location, f"{exc.code}: {exc}")]
        return [
            error("bad_template", location, _diagnostic_text(item))
            for item in diagnostics
            if item.severity == "error"
        ]

    def _render(
        self, type_name: str, entity: EntityDef, path: Path
    ) -> list[ProfileError]:
        location = f"{TEMPLATES_DIR}/{entity.template}"
        is_import = type_name == self.import_entity
        variables = sample_variables(entity, is_import=is_import)
        try:
            output = self.runner.render(path, variables).output
        except KnapError as exc:
            message = f"trial render of {type_name!r}: {exc.code}: {exc}"
            return [error("bad_template", location, message)]
        return [
            error("bad_template", location, f"trial render of {type_name!r}: {text}")
            for text in rendered_frontmatter_problems(output, type_name, entity)
        ]


def validate_stage2(
    snapshot: ProfileSnapshot,
    pack: PackView,
    runner: TemplateRunner | None,
    *,
    scratch_dir: Path,
) -> list[ProfileError]:
    """Tool-backed validation (01 1.2 stage two). Needs knap; none fails it."""
    problems = sql_errors(snapshot)
    if runner is None:
        message = "knap is not configured, templates cannot be checked"
        return [*problems, error("bad_template", TEMPLATES_DIR, message)]
    scratch_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_dir) as scratch:
        problems += TemplateTrial(snapshot, pack, runner).run(Path(scratch))
    return problems
