"""Static checks of the three built-in profile packs (docs 01 1.2, 2, 8.4; 07 5.2).

These tests read ``profiles/<id>/profile.yaml`` as plain YAML. They do not use the
profile loader (Step 2); they pin the contract the loader will enforce so the
packs shipped in Step 1 already satisfy it.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Mapping
from functools import cache
from pathlib import Path
from typing import Any, Final

import pytest
import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PROFILES_DIR: Final = REPO_ROOT / "profiles"
PROFILE_FILE: Final = "profile.yaml"
TEMPLATES_DIRNAME: Final = "templates"
PLUGINS_DIRNAME: Final = "plugins"

BUILTIN_IDS: Final = ("evidence-lab", "device-lineage-eln", "computational-sim")
MAX_PROFILE_BYTES: Final = 256 * 1024
SCHEMA_VERSION: Final = 1
PROFILE_ID_PATTERN: Final = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
MAX_ID_PATTERN_CHARS: Final = 200

REQUIRED_TOP_LEVEL_KEYS: Final = frozenset(
    {"schema_version", "id", "name", "folders", "entities", "lineage_chain"}
)
OPTIONAL_TOP_LEVEL_KEYS: Final = frozenset(
    {
        "description",
        "cloned_from",
        "quick_actions",
        "query_presets",
        "analysis",
        "analysis_plugins",
        "ppt_target_entities",
        "literature",
        "audit_checks",
    }
)

# 01 2.2: the eleven common roles and the values all three built-ins share.
COMMON_ROLE_FOLDERS: Final[Mapping[str, str]] = {
    "inbox": "00_Inbox",
    "ppt_review": "00_Inbox/PPT_연결검토",
    "analysis": "30_Analysis",
    "ppt_imports": "30_Analysis/PPT_Imports",
    "ppt_knowledge": "30_Analysis/PPT_Knowledge",
    "literature": "40_Literature",
    "concepts": "50_Concepts",
    "projects": "70_Projects",
    "dashboards": "90_Dashboards",
    "templates": "99_Templates",
    "attachments": "_attachments",
}
ROLE_NAME_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*$")

# 01 8.4: the entities every built-in declares with the same definition.
COMMON_ENTITY_TYPES: Final = frozenset(
    {"literature_import", "literature", "concept", "project"}
)

PLUGIN_MODULE_PATTERN: Final = re.compile(r"^[a-z_][a-z0-9_]*$")
PLUGIN_CLASS_NAME: Final = "Plugin"

PRESET_ID_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*$")
PRESET_KINDS: Final = frozenset({"table", "sql", "lineage", "backlinks"})
AGGREGATE_FUNCTIONS: Final = frozenset({"count", "sum", "avg", "min", "max"})
NOTE_PARAM_TYPE: Final = "note"
SQL_START_PATTERN: Final = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
MAX_SQL_CHARS: Final = 4000

FIELD_TOKEN_PATTERN: Final = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


# --- loading --------------------------------------------------------------------------


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate mapping keys (01 1.2, ``yaml_error``)."""


def _construct_unique_mapping(
    loader: _UniqueKeySafeLoader, node: MappingNode, deep: bool = False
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


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def profile_path(profile_id: str) -> Path:
    return PROFILES_DIR / profile_id / PROFILE_FILE


@cache
def load_profile(profile_id: str) -> dict[str, Any]:
    text = profile_path(profile_id).read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert isinstance(data, dict), f"{profile_id}: top level is not a mapping"
    return data


def entities_of(profile_id: str) -> dict[str, dict[str, Any]]:
    entities = load_profile(profile_id).get("entities")
    assert isinstance(entities, dict), f"{profile_id}: entities is not a mapping"
    return entities


def discovered_profile_ids() -> set[str]:
    """Directories the registry would discover under ``profiles/`` (01 1.1)."""
    return {
        child.name
        for child in PROFILES_DIR.iterdir()
        if child.is_dir()
        and not child.is_symlink()
        and not child.name.startswith((".", "_"))
        and (child / PROFILE_FILE).is_file()
    }


def entity_folder_prefix(folder: str, roles: Mapping[str, str]) -> str:
    """Resolve a leading ``{role}`` and cut before the first ``{field}`` (01 1.2)."""
    segments = folder.split("/")
    first = FIELD_TOKEN_PATTERN.fullmatch(segments[0])
    if first is not None and first.group(1) in roles:
        segments[0] = roles[first.group(1)]
    kept: list[str] = []
    for segment in segments:
        if FIELD_TOKEN_PATTERN.search(segment):
            break
        kept.append(segment)
    return "/".join(kept)


def entity_folders_by_type(profile_id: str) -> dict[str, str]:
    roles = load_profile(profile_id)["folders"]
    return {
        entity_type: entity_folder_prefix(str(entity["folder"]), roles)
        for entity_type, entity in entities_of(profile_id).items()
    }


def template_bytes(profile_id: str, template_name: str) -> bytes:
    return (PROFILES_DIR / profile_id / TEMPLATES_DIRNAME / template_name).read_bytes()


def declaring_profiles() -> dict[str, list[str]]:
    """Entity type -> built-in profiles that declare it."""
    declared: dict[str, list[str]] = {}
    for profile_id in BUILTIN_IDS:
        for entity_type in entities_of(profile_id):
            declared.setdefault(entity_type, []).append(profile_id)
    return declared


def is_valid_relative_folder(value: object) -> bool:
    """01 2.2: ``/``-separated, no empty, ``.``-prefixed or ``..`` segments."""
    if not isinstance(value, str) or not value:
        return False
    if value.startswith("/") or value.endswith("/"):
        return False
    return all(segment and not segment.startswith(".") for segment in value.split("/"))


def defines_top_level_class(source: str, class_name: str) -> bool:
    tree = ast.parse(source)
    return any(
        isinstance(node, ast.ClassDef) and node.name == class_name for node in tree.body
    )


def preset_param_types(preset: Mapping[str, Any]) -> dict[str, str]:
    params = preset.get("params") or []
    return {str(param.get("name")): str(param.get("type")) for param in params}


def missing_items(required: Iterable[str], present: Iterable[str]) -> list[str]:
    return sorted(set(required) - set(present))


# --- discovery and parsing ------------------------------------------------------------


def test_builtin_profile_directories_are_the_three_designed_ids() -> None:
    assert discovered_profile_ids() == set(BUILTIN_IDS)


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_profile_yaml_parses_to_mapping(profile_id: str) -> None:
    raw = profile_path(profile_id).read_bytes()
    assert len(raw) <= MAX_PROFILE_BYTES
    data = yaml.safe_load(raw.decode("utf-8"))
    assert isinstance(data, dict)


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_profile_yaml_has_no_duplicate_keys(profile_id: str) -> None:
    text = profile_path(profile_id).read_text(encoding="utf-8")
    yaml.load(text, Loader=_UniqueKeySafeLoader)


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_profile_has_required_top_level_keys_only(profile_id: str) -> None:
    keys = set(load_profile(profile_id))
    assert missing_items(REQUIRED_TOP_LEVEL_KEYS, keys) == []
    unknown = keys - REQUIRED_TOP_LEVEL_KEYS - OPTIONAL_TOP_LEVEL_KEYS
    assert sorted(unknown) == []


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_profile_id_matches_directory_and_schema_version(
    profile_id: str,
) -> None:
    profile = load_profile(profile_id)
    assert profile["id"] == profile_id
    assert PROFILE_ID_PATTERN.fullmatch(profile_id)
    assert profile["schema_version"] == SCHEMA_VERSION
    assert isinstance(profile["lineage_chain"], list)
    assert entities_of(profile_id), "a profile declares at least one entity"


# --- folders --------------------------------------------------------------------------


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_profile_declares_common_role_folders_with_shared_values(
    profile_id: str,
) -> None:
    folders = load_profile(profile_id)["folders"]
    common = {role: folders.get(role) for role in COMMON_ROLE_FOLDERS}
    assert common == dict(COMMON_ROLE_FOLDERS)


def test_builtin_profiles_share_identical_common_role_folders() -> None:
    shared = [
        {role: load_profile(pid)["folders"].get(role) for role in COMMON_ROLE_FOLDERS}
        for pid in BUILTIN_IDS
    ]
    assert all(values == shared[0] for values in shared)


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_profile_folder_values_are_unique_relative_paths(
    profile_id: str,
) -> None:
    folders: dict[str, Any] = load_profile(profile_id)["folders"]
    assert [role for role in folders if not ROLE_NAME_PATTERN.fullmatch(role)] == []
    invalid = {
        role: value
        for role, value in folders.items()
        if not is_valid_relative_folder(value)
    }
    assert invalid == {}
    values = list(folders.values())
    assert len(values) == len(set(values)), "two roles share one folder"


# --- shared entities (01 1.2, 8.4) ----------------------------------------------------


def test_builtin_profiles_share_only_common_entities() -> None:
    declared = declaring_profiles()
    shared_types = {t for t, owners in declared.items() if len(owners) > 1}
    assert shared_types == set(COMMON_ENTITY_TYPES)
    for entity_type in COMMON_ENTITY_TYPES:
        assert declared[entity_type] == list(BUILTIN_IDS), entity_type

    reference_id = BUILTIN_IDS[0]
    for entity_type in sorted(shared_types):
        reference = entities_of(reference_id)[entity_type]
        reference_template = template_bytes(reference_id, reference["template"])
        for profile_id in declared[entity_type][1:]:
            entity = entities_of(profile_id)[entity_type]
            assert entity == reference, f"{entity_type}: {profile_id} differs"
            assert (
                template_bytes(profile_id, entity["template"]) == reference_template
            ), f"{entity_type}: template of {profile_id} differs"

    folders = {pid: entity_folders_by_type(pid) for pid in BUILTIN_IDS}
    for profile_id in BUILTIN_IDS:
        own = {
            folder
            for entity_type, folder in folders[profile_id].items()
            if entity_type not in shared_types
        }
        for other_id in BUILTIN_IDS:
            if other_id == profile_id:
                continue
            clash = own & set(folders[other_id].values())
            assert clash == set(), f"{profile_id} and {other_id} share {clash}"


def test_builtin_profiles_share_identical_literature_block() -> None:
    blocks = [load_profile(pid).get("literature") for pid in BUILTIN_IDS]
    assert blocks[0] is not None
    assert all(block == blocks[0] for block in blocks)


# --- names and patterns ---------------------------------------------------------------


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_entity_id_example_matches_id_pattern(profile_id: str) -> None:
    mismatched: list[str] = []
    for entity_type, entity in entities_of(profile_id).items():
        pattern = entity.get("id_pattern")
        if pattern is None:
            continue
        assert len(pattern) <= MAX_ID_PATTERN_CHARS, entity_type
        example = entity.get("id_example")
        if example is None or re.fullmatch(pattern, str(example)) is None:
            mismatched.append(f"{entity_type}: {example!r} !~ {pattern}")
    assert mismatched == []


# Names of the default sample set ``md`` (overview D-33, 01 8.4 and 10).
MD_COMMON_ID_EXAMPLES: Final[Mapping[str, str]] = {
    "literature_import": "@chernyaeva2023apoe.import",
    "literature": "@chernyaeva2023apoe",
    "concept": "Isothermal compressibility",
    "project": "apoE2–FH 복합체 안정성",
}
MD_SIM_ID_EXAMPLES: Final[Mapping[str, str]] = {
    "codebase": "CODE-gromacs",
    "sim_protocol": "SPR-npt298-v1",
    "system": "SYS-001",
    "sim_input": "INP-261110-01",
    "sim_run": "SIM-261112-01",
    "sim_analysis": "SAN-261115-01",
}


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_common_entity_id_examples_are_md_sample_names(profile_id: str) -> None:
    entities = entities_of(profile_id)
    examples = {t: entities[t].get("id_example") for t in MD_COMMON_ID_EXAMPLES}
    assert examples == MD_COMMON_ID_EXAMPLES


def test_computational_sim_id_examples_are_md_sample_names_matching_pattern() -> None:
    entities = entities_of("computational-sim")
    for entity_type, example in MD_SIM_ID_EXAMPLES.items():
        entity = entities[entity_type]
        assert entity["id_example"] == example
        assert re.fullmatch(entity["id_pattern"], example), entity_type


def _field_types(entity: Mapping[str, Any]) -> dict[str, tuple[str, str | None]]:
    return {
        f["key"]: (f["type"], f.get("owner") or f.get("unit")) for f in entity["fields"]
    }


def test_computational_sim_declares_npt_system_and_input_fields() -> None:
    entities = entities_of("computational-sim")
    system = _field_types(entities["system"])
    sim_input = _field_types(entities["sim_input"])

    assert {
        key: system[key]
        for key in ("force_field", "water_model", "ions", "box", "structure_path")
    } == {
        "force_field": ("text", None),
        "water_model": ("text", None),
        "ions": ("text", None),
        "box": ("text", None),
        "structure_path": ("path", None),
    }
    assert {
        key: sim_input[key] for key in ("pressure_bar", "thermostat", "barostat")
    } == {
        "pressure_bar": ("number", "bar"),
        "thermostat": ("text", None),
        "barostat": ("text", None),
    }


def test_computational_sim_thermo_outputs_are_plugin_numbers_with_units() -> None:
    sim_run = {
        f["key"]: f for f in entities_of("computational-sim")["sim_run"]["fields"]
    }
    units = {
        "temperature_mean": "K",
        "pressure_mean": "bar",
        "density_mean": "kg/m^3",
        "energy_drift": "kJ/mol/ns",
        "rmsd_mean": "nm",
        "rg_mean": "nm",
        "heat_capacity": "kJ/mol/K",
        "compressibility": "1/bar",
    }
    (plugin,) = load_profile("computational-sim")["analysis_plugins"]

    for key, unit in units.items():
        field = sim_run[key]
        assert (field["type"], field["owner"], field["unit"]) == (
            "number",
            "plugin",
            unit,
        ), key
    assert plugin["output_fields"][5:] == list(units)


# --- plugins --------------------------------------------------------------------------


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_plugin_modules_exist_and_define_plugin_class(
    profile_id: str,
) -> None:
    plugins = load_profile(profile_id).get("analysis_plugins") or []
    problems: list[str] = []
    for plugin in plugins:
        module = str(plugin.get("module"))
        if not PLUGIN_MODULE_PATTERN.fullmatch(module):
            problems.append(f"{module}: invalid module name")
            continue
        path = PROFILES_DIR / profile_id / PLUGINS_DIRNAME / f"{module}.py"
        if not path.is_file():
            problems.append(f"{module}: {path} is missing")
        elif not defines_top_level_class(
            path.read_text(encoding="utf-8"), PLUGIN_CLASS_NAME
        ):
            problems.append(f"{module}: no top-level class {PLUGIN_CLASS_NAME}")
    assert problems == []


# --- presets (01 6) -------------------------------------------------------------------


def preset_problems(preset: Mapping[str, Any], entity_types: set[str]) -> list[str]:
    """Keys a preset's ``kind`` requires (01 6); an empty list means valid."""
    preset_id = preset.get("id")
    kind = preset.get("kind")
    spec = preset.get("spec")
    problems = [
        f"missing {key}" for key in ("id", "title", "kind", "spec") if key not in preset
    ]
    if not isinstance(preset_id, str) or not PRESET_ID_PATTERN.fullmatch(preset_id):
        problems.append(f"bad id {preset_id!r}")
    if kind not in PRESET_KINDS:
        problems.append(f"bad kind {kind!r}")
    if not isinstance(spec, dict):
        return [*problems, "spec is not a mapping"]
    if kind == "table":
        problems.extend(_table_spec_problems(spec, entity_types))
    elif kind == "sql":
        problems.extend(_sql_spec_problems(spec))
    elif kind == "lineage":
        problems.extend(_note_param_problems(preset, spec, "root_param"))
    elif kind == "backlinks":
        problems.extend(_note_param_problems(preset, spec, "target_param"))
    return [f"{preset_id}: {problem}" for problem in problems]


def _table_spec_problems(spec: Mapping[str, Any], entity_types: set[str]) -> list[str]:
    problems: list[str] = []
    if spec.get("entity") not in entity_types:
        problems.append(f"table entity {spec.get('entity')!r} is not declared")
    if "group_by" not in spec:
        return problems
    aggregates = spec.get("aggregates")
    if not aggregates:
        return [*problems, "group_by needs aggregates"]
    for aggregate in aggregates:
        fn = aggregate.get("fn")
        if fn not in AGGREGATE_FUNCTIONS or "as" not in aggregate:
            problems.append(f"bad aggregate {aggregate!r}")
        elif (fn == "count") == ("field" in aggregate):
            problems.append(f"aggregate field does not fit {fn}: {aggregate!r}")
    return problems


def _sql_spec_problems(spec: Mapping[str, Any]) -> list[str]:
    sql = spec.get("sql")
    if not isinstance(sql, str) or not SQL_START_PATTERN.match(sql):
        return ["sql must be one SELECT or WITH statement"]
    if ";" in sql or len(sql) > MAX_SQL_CHARS:
        return ["sql has ';' or is too long"]
    return []


def _note_param_problems(
    preset: Mapping[str, Any], spec: Mapping[str, Any], key: str
) -> list[str]:
    param_name = spec.get(key)
    if preset_param_types(preset).get(str(param_name)) != NOTE_PARAM_TYPE:
        return [f"{key} {param_name!r} is not a note parameter"]
    return []


@pytest.mark.parametrize("profile_id", BUILTIN_IDS)
def test_builtin_presets_have_keys_their_kind_requires(profile_id: str) -> None:
    presets = load_profile(profile_id).get("query_presets") or []
    entity_types = set(entities_of(profile_id))
    problems = [p for preset in presets for p in preset_problems(preset, entity_types)]
    assert problems == []
    ids = [preset.get("id") for preset in presets]
    assert len(ids) == len(set(ids)), "preset ids repeat"
