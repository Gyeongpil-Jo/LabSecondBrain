"""Tests for the profile loader and registry (docs 01 1.2, 2-7, 11, 12)."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

from backend.core.knap_runner import (
    KNAP_BIN,
    KnapDiagnostic,
    KnapRunner,
    RenderResult,
)
from backend.core.profile_files import sha256_bytes
from backend.core.profile_loader import (
    BUILTIN_ORDER,
    MAX_PROFILE_BYTES,
    PLUGIN_TRUST_FILE,
    BadProfileIdError,
    FileNotEditableError,
    LocalizedPair,
    NoActiveProfileError,
    PluginFile,
    PluginFilesChangedError,
    PluginTrustRequiredError,
    ProfileFileExistsError,
    ProfileFileNotFoundError,
    ProfileIdTakenError,
    ProfileInvalidError,
    ProfileLoadReport,
    ProfileNotFoundError,
    ProfilePathInvalidError,
    ProfileReadOnlyError,
    ProfileRegistry,
    ProfileWriteConflictError,
    UniqueKeySafeLoader,
)
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    clone_builtin_profile,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PROFILES_DIR: Final = REPO_ROOT / "profiles"
BUILTIN_ID: Final = BUILTIN_PROFILE_ID
BUILTIN_PLUGIN: Final = "plugins/trajectory_summary.py"
BUILTIN_TEMPLATE: Final = "templates/sim_run.knap.md"
MINI_ID: Final = "mini-lab"
COMMON_FOLDERS: Final[Mapping[str, str]] = {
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
SAMPLE_TEMPLATE: Final = """---
type: sample
date: {{ date | yaml }}
status: {{ status | yaml }}
issue: {{ issue | yaml }}
---
# {{ note_name }}
"""
RUN_TEMPLATE: Final = """---
type: run
sample: {{ sample | wikilink | yaml }}
kind: {{ kind | yaml }}
data_path: {{ data_path | yaml }}
state: {{ state | yaml }}
quality: {{ quality | yaml }}
value:
---
# {{ note_name }}
"""
PLUGIN_SOURCE: Final = """from backend.plugin_api import BaseAnalysisPlugin


class Plugin(BaseAnalysisPlugin):
    def run(self, ctx):
        raise NotImplementedError
"""


# --- fixtures and builders ------------------------------------------------------


def minimal_profile(profile_id: str = MINI_ID) -> dict[str, Any]:
    """A small pack that passes both stages: two entities, one edge, one plugin."""
    return {
        "schema_version": 1,
        "id": profile_id,
        "name": {"ko": "미니 랩", "en": "Mini lab"},
        "folders": dict(COMMON_FOLDERS),
        "entities": {
            "sample": {
                "label": "Sample",
                "folder": "10_Mini_Samples",
                "id_pattern": "^S-[0-9]{2,}$",
                "id_example": "S-01",
                "template": "sample.knap.md",
                "required_fields": ["date"],
                "fields": [
                    {"key": "date", "type": "date", "default": "$today"},
                    {"key": "status", "type": "enum", "values": ["ok", "issue"]},
                    {
                        "key": "issue",
                        "type": "text",
                        "required_when": "status == issue",
                    },
                ],
            },
            "run": {
                "label": {"ko": "런", "en": "Run"},
                "folder": "20_Mini_Runs/{kind}",
                "template": "run.knap.md",
                "fields": [
                    {"key": "sample", "type": "link", "link_to": ["sample"]},
                    {"key": "kind", "type": "enum", "values": ["a", "b"]},
                    {"key": "data_path", "type": "path"},
                    {
                        "key": "state",
                        "type": "enum",
                        "values": ["raw", "done"],
                        "owner": "system",
                    },
                    {
                        "key": "quality",
                        "type": "enum",
                        "values": ["ok", "check"],
                        "owner": "system",
                    },
                    {"key": "value", "type": "number", "owner": "plugin"},
                ],
                "parent_link_fields": [
                    {
                        "field": "sample",
                        "parent": "sample",
                        "cardinality": "one",
                        "required": True,
                    }
                ],
            },
        },
        "lineage_chain": ["sample", "run"],
        "analysis": {
            "entity": "run",
            "selector_field": "kind",
            "state_field": "state",
            "pending_value": "raw",
            "done_value": "done",
            "quality_field": "quality",
            "data_path_field": "data_path",
        },
        "analysis_plugins": [
            {"id": "mini", "when": ["a"], "module": "mini", "output_fields": ["value"]}
        ],
    }


def write_pack(
    root: Path,
    profile: Mapping[str, Any] | str,
    *,
    dir_name: str = MINI_ID,
    templates: Mapping[str, str] | None = None,
    plugins: Mapping[str, str] | None = None,
) -> Path:
    pack = root / dir_name
    (pack / "templates").mkdir(parents=True, exist_ok=True)
    text = profile if isinstance(profile, str) else dump_yaml(profile)
    (pack / "profile.yaml").write_text(text, encoding="utf-8")
    default_templates = {"sample.knap.md": SAMPLE_TEMPLATE, "run.knap.md": RUN_TEMPLATE}
    for name, body in (default_templates if templates is None else templates).items():
        (pack / "templates" / name).write_text(body, encoding="utf-8")
    plugin_sources = {"mini.py": PLUGIN_SOURCE} if plugins is None else plugins
    if plugin_sources:
        (pack / "plugins").mkdir(exist_ok=True)
    for name, body in plugin_sources.items():
        (pack / "plugins" / name).write_text(body, encoding="utf-8")
    return pack


def dump_yaml(data: Mapping[str, Any]) -> str:
    return yaml.safe_dump(dict(data), allow_unicode=True, sort_keys=False)


@pytest.fixture
def knap() -> KnapRunner:
    return KnapRunner([str(KNAP_BIN)])


@pytest.fixture
def user_root(tmp_path: Path) -> Path:
    path = tmp_path / "user_profiles"
    path.mkdir()
    return path


@pytest.fixture
def empty_builtin_root(tmp_path: Path) -> Path:
    path = tmp_path / "builtin"
    path.mkdir()
    return path


RegistryFactory = Callable[..., ProfileRegistry]


@pytest.fixture
def make_registry(
    user_root: Path, state_dir: Path, knap: KnapRunner
) -> RegistryFactory:
    def build(
        builtin_root: Path = PROFILES_DIR,
        active_profile: str | None = None,
        persist_active: Callable[[str], None] | None = None,
    ) -> ProfileRegistry:
        return ProfileRegistry(
            builtin_root,
            user_root,
            state_dir,
            active_profile=active_profile,
            knap=knap,
            persist_active=persist_active,
        )

    return build


@pytest.fixture
def registry(make_registry: RegistryFactory) -> ProfileRegistry:
    return make_registry()


def report_for(
    registry: ProfileRegistry, profile_id: str, source: str | None = None
) -> ProfileLoadReport:
    return next(
        report
        for report in registry.reports()
        if report.id == profile_id and source in (None, report.source)
    )


def error_codes(report: ProfileLoadReport) -> set[str]:
    return {item.code for item in report.errors}


def stage1_codes(
    make_registry: RegistryFactory,
    user_root: Path,
    profile: Mapping[str, Any] | str,
    **pack_options: object,
) -> set[str]:
    write_pack(user_root, profile, **pack_options)
    registry = make_registry()
    dir_name = str(pack_options.get("dir_name", MINI_ID))
    return error_codes(report_for(registry, dir_name, "user"))


def mutated(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    profile = copy.deepcopy(minimal_profile())
    change(profile)
    return profile


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- built-in packs -------------------------------------------------------------


def test_builtin_profiles_load_without_errors(registry: ProfileRegistry) -> None:
    reports = registry.reports()
    assert [report.id for report in reports] == list(BUILTIN_ORDER)
    assert all(report.valid and not report.errors for report in reports), reports
    assert [snapshot.id for snapshot in registry.installed()] == list(BUILTIN_ORDER)


@pytest.mark.parametrize("profile_id", BUILTIN_ORDER)
def test_builtin_profile_passes_stage_two(
    registry: ProfileRegistry, profile_id: str
) -> None:
    report = registry.validate(profile_id)
    assert report.errors == ()
    assert report.valid


def test_minimal_user_profile_passes_both_stages(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    write_pack(user_root, minimal_profile())
    registry = make_registry()
    assert report_for(registry, MINI_ID).valid
    assert registry.validate(MINI_ID).errors == ()


def test_snapshot_dump_uses_profile_yaml_keys(registry: ProfileRegistry) -> None:
    dumped = registry.get(BUILTIN_ID).model_dump(mode="json")
    assert dumped["entities"]["sim_run"]["status_enum"] == ["raw", "processed"]
    quality = next(p for p in dumped["query_presets"] if p["id"] == "quality_overview")
    assert quality["spec"]["aggregates"] == [
        {"fn": "count", "field": None, "as": "runs"}
    ]
    assert dumped["analysis"]["pending_value"] == "raw"


def test_snapshot_is_immutable(registry: ProfileRegistry) -> None:
    snapshot = registry.get(BUILTIN_ID)
    with pytest.raises(ValueError):
        snapshot.id = "other"  # type: ignore[misc]


# --- yaml_error -----------------------------------------------------------------


def test_profile_yaml_duplicate_key_is_yaml_error(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    text = dump_yaml(minimal_profile()) + "lineage_chain: [sample]\n"
    assert stage1_codes(make_registry, user_root, text) == {"yaml_error"}


def test_nested_duplicate_key_raises_in_unique_key_loader() -> None:
    with pytest.raises(yaml.constructor.ConstructorError):
        yaml.load("a:\n  b: 1\n  b: 2\n", Loader=UniqueKeySafeLoader)


@pytest.mark.parametrize(
    "text",
    [
        "- just\n- a list\n",
        "key: [unclosed\n",
        "x: '" + "a" * MAX_PROFILE_BYTES + "'\n",
    ],
    ids=["not_a_mapping", "parse_failure", "too_large"],
)
def test_unreadable_profile_yaml_is_yaml_error(
    make_registry: RegistryFactory, user_root: Path, text: str
) -> None:
    assert stage1_codes(make_registry, user_root, text) == {"yaml_error"}


def test_profile_yaml_that_is_not_utf8_is_yaml_error(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    pack = write_pack(user_root, minimal_profile())
    (pack / "profile.yaml").write_bytes(b"id: \xff\xfe\n")
    assert error_codes(report_for(make_registry(), MINI_ID)) == {"yaml_error"}


# --- schema_error ---------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p.update(colour="red"),
        lambda p: p["entities"]["sample"].update(colour="red"),
        lambda p: p.update(schema_version=2),
        lambda p: p.pop("lineage_chain"),
        lambda p: p["entities"]["sample"].update(quick_capture="yes"),
        lambda p: p["entities"]["sample"]["fields"].append({"key": "x", "type": "int"}),
        lambda p: p["entities"]["sample"]["fields"].append(
            {"key": "u", "type": "enum"}
        ),
    ],
    ids=[
        "unknown_top_level_key",
        "unknown_entity_key",
        "schema_version_two",
        "missing_required_key",
        "type_mismatch",
        "unknown_field_type",
        "enum_without_values",
    ],
)
def test_schema_violation_is_schema_error(
    make_registry: RegistryFactory,
    user_root: Path,
    change: Callable[[dict[str, Any]], None],
) -> None:
    codes = stage1_codes(make_registry, user_root, mutated(change))
    assert codes == {"schema_error"}


@pytest.mark.parametrize(
    "plugin_id", ["Trajectory-Summary", "trajectory summary", "1trajectory"]
)
def test_plugin_id_outside_origin_detail_grammar_is_schema_error(
    make_registry: RegistryFactory, user_root: Path, plugin_id: str
) -> None:
    profile = mutated(lambda p: p["analysis_plugins"][0].update(id=plugin_id))
    write_pack(user_root, profile)
    registry = make_registry()

    report = registry.validate(MINI_ID)

    assert not report.valid
    assert [(e.code, e.path) for e in report.errors] == [
        ("schema_error", "analysis_plugins[0].id")
    ]


# --- bad_id ---------------------------------------------------------------------


def test_id_that_differs_from_directory_is_bad_id(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    profile = minimal_profile("other-lab")
    assert stage1_codes(make_registry, user_root, profile) == {"bad_id"}


def test_malformed_id_is_bad_id(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    profile = minimal_profile("Mini_Lab")
    codes = stage1_codes(make_registry, user_root, profile, dir_name="Mini_Lab")
    assert codes == {"bad_id"}


def test_user_profile_with_builtin_id_is_bad_id(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    profile = minimal_profile(BUILTIN_ID)
    codes = stage1_codes(make_registry, user_root, profile, dir_name=BUILTIN_ID)
    assert codes == {"bad_id"}


# --- bad_folders ----------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["folders"].pop("ppt_review"),
        lambda p: p["folders"].update(inbox="00_Inbox/../x"),
        lambda p: p["folders"].update(inbox="/00_Inbox"),
        lambda p: p["folders"].update(concepts="40_Literature"),
        lambda p: p["entities"]["sample"].update(folder="{attachments}"),
        lambda p: p["entities"]["sample"].update(folder="_attachments/Samples"),
        lambda p: p["entities"]["run"].update(folder="20_Mini_Runs/{data_path}"),
    ],
    ids=[
        "missing_common_role",
        "dot_dot_segment",
        "leading_slash",
        "two_roles_share_a_folder",
        "entity_in_forbidden_role",
        "entity_under_forbidden_folder",
        "folder_token_of_wrong_type",
    ],
)
def test_folder_rule_violation_is_bad_folders(
    make_registry: RegistryFactory,
    user_root: Path,
    change: Callable[[dict[str, Any]], None],
) -> None:
    codes = stage1_codes(make_registry, user_root, mutated(change))
    assert codes == {"bad_folders"}


# --- reserved_name --------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["entities"].update(ppt_import=p["entities"].pop("sample")),
        lambda p: p["entities"]["sample"]["fields"].append(
            {"key": "type", "type": "text"}
        ),
        lambda p: p["entities"]["sample"]["fields"].append(
            {"key": "seq", "type": "text"}
        ),
        lambda p: p["entities"]["sample"]["fields"].append(
            {"key": "tags", "type": "text"}
        ),
    ],
    ids=["reserved_type", "type_key", "reserved_variable", "tags_not_a_list"],
)
def test_reserved_name_is_reserved_name(
    make_registry: RegistryFactory,
    user_root: Path,
    change: Callable[[dict[str, Any]], None],
) -> None:
    profile = mutated(change)
    if "ppt_import" in profile["entities"]:
        profile["lineage_chain"] = ["ppt_import", "run"]
        link = profile["entities"]["run"]
        link["fields"][0]["link_to"] = ["ppt_import"]
        link["parent_link_fields"][0]["parent"] = "ppt_import"
    assert "reserved_name" in stage1_codes(make_registry, user_root, profile)


# --- unknown_reference ----------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "templates", "plugins"),
    [
        (lambda p: p["lineage_chain"].append("ghost"), None, None),
        (
            lambda p: p["entities"]["sample"].update(required_fields=["nope"]),
            None,
            None,
        ),
        (lambda p: p["entities"]["sample"].update(folder="{shelf}"), None, None),
        (lambda p: None, {"sample.knap.md": SAMPLE_TEMPLATE}, None),
        (lambda p: None, None, {}),
        (lambda p: None, None, {"mini.py": "def run():\n    return 1\n"}),
        (lambda p: p["analysis_plugins"][0].update(when=["zzz"]), None, None),
    ],
    ids=[
        "undeclared_type",
        "undeclared_field",
        "undeclared_role",
        "missing_template",
        "missing_plugin_file",
        "plugin_without_class",
        "plugin_selector_value",
    ],
)
def test_dangling_reference_is_unknown_reference(
    make_registry: RegistryFactory,
    user_root: Path,
    change: Callable[[dict[str, Any]], None],
    templates: Mapping[str, str] | None,
    plugins: Mapping[str, str] | None,
) -> None:
    profile = mutated(change)
    codes = stage1_codes(
        make_registry, user_root, profile, templates=templates, plugins=plugins
    )
    assert "unknown_reference" in codes
    assert codes <= {"unknown_reference", "bad_lineage"}


def test_preset_variable_without_parameter_is_unknown_reference(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    preset = {
        "id": "by_kind",
        "title": "By kind",
        "kind": "table",
        "spec": {"entity": "run", "where": "kind == $wanted"},
    }
    profile = mutated(lambda p: p.update(query_presets=[preset]))
    assert stage1_codes(make_registry, user_root, profile) == {"unknown_reference"}


# --- bad_pattern ----------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["entities"]["sample"].update(id_pattern="^S-[0-9"),
        lambda p: p["entities"]["sample"].update(id_pattern="a" * 201),
        lambda p: p["entities"]["sample"].update(id_example="X-01"),
        lambda p: p["entities"]["sample"].update(filename_template="S-{colour}"),
        lambda p: p["entities"]["sample"].update(filename_template="S-{status:YYMMDD}"),
        lambda p: p["entities"]["sample"].update(filename_template="S-{seq:02d}"),
        lambda p: p["entities"]["sample"].update(filename_template="S-{date"),
    ],
    ids=[
        "pattern_does_not_compile",
        "pattern_too_long",
        "example_does_not_match",
        "unknown_token_field",
        "date_format_on_enum",
        "seq_without_sequence",
        "unbalanced_brace",
    ],
)
def test_name_rule_error_is_bad_pattern(
    make_registry: RegistryFactory,
    user_root: Path,
    change: Callable[[dict[str, Any]], None],
) -> None:
    codes = stage1_codes(make_registry, user_root, mutated(change))
    assert codes == {"bad_pattern"}


# --- bad_filter -----------------------------------------------------------------


@pytest.mark.parametrize(
    "expression",
    ["status === issue", "status == issue or date is empty", "date contains 5"],
    ids=["syntax", "or_is_not_supported", "operator_for_type"],
)
def test_broken_filter_is_bad_filter(
    make_registry: RegistryFactory, user_root: Path, expression: str
) -> None:
    def change(profile: dict[str, Any]) -> None:
        profile["entities"]["sample"]["fields"][2]["required_when"] = expression

    codes = stage1_codes(make_registry, user_root, mutated(change))
    assert codes == {"bad_filter"}


def test_filter_on_undeclared_field_is_unknown_reference(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    def change(profile: dict[str, Any]) -> None:
        profile["entities"]["sample"]["fields"][2]["required_when"] = "colour == red"

    codes = stage1_codes(make_registry, user_root, mutated(change))
    assert codes == {"unknown_reference"}


# --- bad_lineage ----------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p.update(lineage_chain=["run", "sample"]),
        lambda p: p.update(lineage_chain=["sample"]),
        lambda p: p["entities"]["run"]["parent_link_fields"][0].update(
            cardinality="many"
        ),
        lambda p: p["entities"]["run"]["fields"][0].update(link_to=["run"]),
    ],
    ids=[
        "parent_after_child",
        "edge_type_not_in_chain",
        "cardinality_mismatch",
        "link_to_without_parent",
    ],
)
def test_lineage_rule_violation_is_bad_lineage(
    make_registry: RegistryFactory,
    user_root: Path,
    change: Callable[[dict[str, Any]], None],
) -> None:
    codes = stage1_codes(make_registry, user_root, mutated(change))
    assert codes == {"bad_lineage"}


# --- bad_preset -----------------------------------------------------------------


def preset(kind: str, spec: Mapping[str, Any], **extra: object) -> dict[str, Any]:
    return {"id": "p1", "title": "P", "kind": kind, "spec": dict(spec), **extra}


@pytest.mark.parametrize(
    "item",
    [
        preset("sql", {"sql": "SELECT name FROM notes; DROP TABLE notes"}),
        preset("sql", {"sql": "DELETE FROM notes"}),
        preset("table", {"sql": "SELECT 1"}),
        preset("table", {"entity": "run", "group_by": "kind"}),
        preset("table", {"entity": "run", "limit": 9000}),
        preset(
            "lineage", {"root_param": "root"}, params=[{"name": "root", "type": "text"}]
        ),
        preset("table", {"entity": "run"}, view={"type": "bar", "x": "kind"}),
    ],
    ids=[
        "semicolon",
        "not_select",
        "spec_for_other_kind",
        "group_without_aggregates",
        "limit_over_maximum",
        "root_param_not_a_note",
        "bar_without_y",
    ],
)
def test_preset_spec_error_is_bad_preset(
    make_registry: RegistryFactory, user_root: Path, item: dict[str, Any]
) -> None:
    profile = mutated(lambda p: p.update(query_presets=[item]))
    assert stage1_codes(make_registry, user_root, profile) == {"bad_preset"}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT name FROM idx_files",
        "SELECT nme FROM notes",
        "SELECT * FROM sqlite_master",
    ],
    ids=["internal_table", "unknown_column", "schema_table"],
)
def test_sql_that_does_not_prepare_is_bad_preset_in_stage_two(
    make_registry: RegistryFactory, user_root: Path, sql: str
) -> None:
    audit = {"id": "a1", "title": "A", "severity": "info", "sql": sql}
    write_pack(user_root, mutated(lambda p: p.update(audit_checks=[audit])))
    registry = make_registry()
    assert report_for(registry, MINI_ID).valid
    assert error_codes(registry.validate(MINI_ID)) == {"bad_preset"}


def test_sql_preset_with_parameters_prepares(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    item = preset(
        "sql",
        {"sql": "SELECT n.name AS note FROM notes n WHERE n.name = :who LIMIT :top"},
        params=[{"name": "who", "type": "text"}, {"name": "top", "type": "integer"}],
    )
    write_pack(user_root, mutated(lambda p: p.update(query_presets=[item])))
    assert make_registry().validate(MINI_ID).errors == ()


# --- bad_template ---------------------------------------------------------------


def test_template_with_knap_syntax_error_is_bad_template(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    broken = SAMPLE_TEMPLATE.replace("{{ issue | yaml }}", "{{ issue | yaml ")
    templates = {"sample.knap.md": broken, "run.knap.md": RUN_TEMPLATE}
    write_pack(user_root, minimal_profile(), templates=templates)
    registry = make_registry()
    assert report_for(registry, MINI_ID).valid
    report = registry.validate(MINI_ID)
    assert error_codes(report) == {"bad_template"}
    assert {item.path for item in report.errors} == {"templates/sample.knap.md"}


@pytest.mark.parametrize(
    "template",
    [
        SAMPLE_TEMPLATE.replace("issue: {{ issue | yaml }}\n", ""),
        SAMPLE_TEMPLATE.replace("type: sample", "type: run"),
        SAMPLE_TEMPLATE.replace("---\n#", "extra: 1\n---\n#"),
    ],
    ids=["declared_key_missing", "wrong_type", "undeclared_key"],
)
def test_trial_render_mismatch_is_bad_template(
    make_registry: RegistryFactory, user_root: Path, template: str
) -> None:
    templates = {"sample.knap.md": template, "run.knap.md": RUN_TEMPLATE}
    write_pack(user_root, minimal_profile(), templates=templates)
    report = make_registry().validate(MINI_ID)
    assert error_codes(report) == {"bad_template"}


def test_stage_two_without_knap_is_bad_template(
    user_root: Path, state_dir: Path
) -> None:
    write_pack(user_root, minimal_profile())
    registry = ProfileRegistry(PROFILES_DIR, user_root, state_dir, knap=None)
    assert error_codes(registry.validate(MINI_ID)) == {"bad_template"}


def test_validate_uses_draft_files_without_writing(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    pack = write_pack(user_root, minimal_profile())
    before = (pack / "profile.yaml").read_bytes()
    registry = make_registry()
    draft = dump_yaml(mutated(lambda p: p.update(colour="red")))
    report = registry.validate(MINI_ID, {"profile.yaml": draft})
    assert error_codes(report) == {"schema_error"}
    assert (pack / "profile.yaml").read_bytes() == before


# --- active profile and lookups (01 1.2, 12, D-06) ------------------------------


def test_active_without_profile_raises_no_active_profile(
    make_registry: RegistryFactory,
) -> None:
    registry = make_registry(active_profile="not-installed")
    with pytest.raises(NoActiveProfileError):
        registry.active()
    assert registry.id_patterns() == []
    assert registry.lineage_edges() == []


def test_get_unknown_profile_raises_profile_not_found(
    registry: ProfileRegistry,
) -> None:
    with pytest.raises(ProfileNotFoundError):
        registry.get("no-such-lab")


def test_set_active_persists_through_callback(make_registry: RegistryFactory) -> None:
    saved: list[str] = []
    registry = make_registry(persist_active=saved.append)
    snapshot = registry.set_active(BUILTIN_ID)
    assert snapshot.id == BUILTIN_ID
    assert registry.active().id == BUILTIN_ID
    assert saved == [BUILTIN_ID]


def test_set_active_to_confirmed_clone_switches_from_builtin(
    make_registry: RegistryFactory,
) -> None:
    saved: list[str] = []
    registry = make_registry(active_profile=BUILTIN_ID, persist_active=saved.append)

    clone_id = clone_builtin_profile(registry)

    assert clone_id == CLONE_PROFILE_ID
    assert registry.trust_status(clone_id).trust == "confirmed"
    assert registry.set_active(clone_id).cloned_from == BUILTIN_ID
    assert registry.active_id() == clone_id
    assert saved == [clone_id]


def test_set_active_on_invalid_profile_raises_profile_invalid(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    write_pack(user_root, mutated(lambda p: p.update(colour="red")))
    registry = make_registry()
    with pytest.raises(ProfileInvalidError):
        registry.set_active(MINI_ID)
    with pytest.raises(NoActiveProfileError):
        registry.active()


def test_common_type_without_active_profile_uses_first_builtin(
    registry: ProfileRegistry,
) -> None:
    assert registry.entity_for_type("concept") is not None
    assert registry.entity_for_type("concept")[0] == BUILTIN_ID  # type: ignore[index]


def test_common_type_resolves_to_active_profile_first(
    make_registry: RegistryFactory,
) -> None:
    make_registry().clone(BUILTIN_ID, "my-sim")
    registry = make_registry(active_profile=BUILTIN_ID)
    found = registry.entity_for_type("project")
    assert found is not None and found[0] == BUILTIN_ID


def test_clone_declaration_wins_only_when_active(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    registry = make_registry()
    registry.clone(BUILTIN_ID, "my-sim")
    found = registry.entity_for_type("sim_run")
    assert found is not None and found[0] == BUILTIN_ID
    active_clone = make_registry(active_profile="my-sim")
    found = active_clone.entity_for_type("sim_run")
    assert found is not None and found[0] == "my-sim"


def test_unknown_type_has_no_entity(registry: ProfileRegistry) -> None:
    assert registry.entity_for_type("ppt_import") is None
    assert registry.field_type("ppt_import", "slide_number") is None
    assert registry.required_keys("ppt_import", {}) == ()


@pytest.mark.parametrize(
    ("note_type", "key", "expected"),
    [
        ("sim_run", "input", ("link", False)),
        ("sim_analysis", "runs", ("link", True)),
        ("sim_protocol", "changes", ("text", True)),
        ("sim_run", "walltime_h", ("number", False)),
        ("sim_input", "date", ("date", False)),
        ("sim_run", "data_path", ("path", False)),
        ("sim_run", "undeclared", None),
    ],
)
def test_field_type_returns_value_type_and_list_flag(
    registry: ProfileRegistry,
    note_type: str,
    key: str,
    expected: tuple[str, bool] | None,
) -> None:
    assert registry.field_type(note_type, key) == expected


def test_required_keys_add_required_when_that_holds(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    write_pack(user_root, minimal_profile())
    registry = make_registry(active_profile=MINI_ID)
    assert registry.required_keys("sample", {"status": "ok"}) == ("date",)
    issue = registry.required_keys("sample", {"status": "issue"})
    assert issue == ("date", "issue")


def test_required_keys_of_builtin_sim_run_are_its_required_fields(
    registry: ProfileRegistry,
) -> None:
    assert registry.required_keys("sim_run", {}) == (
        "input",
        "date",
        "kind",
        "status",
    )


def test_agent_patch_keys_cover_analysis_entity_only(
    registry: ProfileRegistry,
) -> None:
    (plugin,) = registry.get(BUILTIN_ID).analysis_plugins
    assert registry.agent_patch_keys("sim_run") == frozenset(
        {*plugin.output_fields, "status", "quality"}
    )
    assert "obs_mean" in registry.agent_patch_keys("sim_run")
    assert registry.agent_patch_keys("system") == frozenset()
    assert registry.agent_patch_keys("unknown_type") == frozenset()


def test_role_paths_and_entity_folders_union_installed_profiles(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    write_pack(
        user_root, mutated(lambda p: p["folders"].update(dashboards="91_Mini_Boards"))
    )
    registry = make_registry()
    assert registry.role_paths("literature") == ["40_Literature"]
    assert registry.role_paths("dashboards") == ["90_Dashboards", "91_Mini_Boards"]
    assert registry.role_paths("no_such_role") == []
    folders = registry.entity_folders()
    for expected in ("15_Codebases", "17_Systems", "25_Sim_Runs", "10_Mini_Samples"):
        assert expected in folders
    assert "40_Literature" in folders and "50_Concepts" in folders
    assert len(folders) == len(set(folders))


def test_invalid_user_profile_still_protects_its_role_folders(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    def change(profile: dict[str, Any]) -> None:
        profile["folders"]["inbox"] = "01_Mini_Inbox"
        profile["folders"]["bad role"] = "x"
        profile["folders"]["concepts"] = "../escape"
        profile["colour"] = "red"

    write_pack(user_root, mutated(change))
    registry = make_registry()
    assert not report_for(registry, MINI_ID).valid
    assert registry.role_paths("inbox") == ["00_Inbox", "01_Mini_Inbox"]
    assert registry.role_paths("concepts") == ["50_Concepts"]
    assert "10_Mini_Samples" not in registry.entity_folders()
    assert registry.entity_for_type("sample") is None


def test_literature_follows_lookup_order(make_registry: RegistryFactory) -> None:
    found = make_registry().literature()
    assert found is not None
    assert found[0] == BUILTIN_ID
    assert found[1].import_entity == "literature_import"
    make_registry().clone(BUILTIN_ID, "my-sim")
    found = make_registry(active_profile="my-sim").literature()
    assert found is not None and found[0] == "my-sim"


def test_id_patterns_come_from_active_profile(make_registry: RegistryFactory) -> None:
    registry = make_registry(active_profile=BUILTIN_ID)
    patterns = dict(registry.id_patterns())
    assert "concept" not in patterns
    assert patterns["system"].fullmatch("SYS-001")
    assert patterns["sim_run"].fullmatch("SIM-261112-01")
    assert not patterns["sim_run"].fullmatch("SIM-1")


def test_lineage_edges_come_from_active_parent_link_fields(
    make_registry: RegistryFactory,
) -> None:
    registry = make_registry(active_profile=BUILTIN_ID)
    edges = {
        (edge.parent, edge.child, edge.field, edge.cardinality, edge.required)
        for edge in registry.lineage_edges()
    }
    assert edges == {
        ("codebase", "system", "codebase", "one", False),
        ("sim_protocol", "system", "protocol", "one", False),
        ("system", "sim_input", "system", "one", True),
        ("sim_input", "sim_run", "input", "one", True),
        ("sim_run", "sim_analysis", "runs", "many", True),
    }


# --- clone (01 11) --------------------------------------------------------------


def test_clone_copies_bytes_and_rewrites_only_header(
    registry: ProfileRegistry, user_root: Path
) -> None:
    name = LocalizedPair(ko="내 시뮬레이션", en="My simulation")
    report = registry.clone(BUILTIN_ID, "my-sim", name)
    assert report.valid and report.source == "user"
    source = PROFILES_DIR / BUILTIN_ID
    target = user_root / "my-sim"
    for rel in (BUILTIN_TEMPLATE, BUILTIN_PLUGIN):
        assert (target / rel).read_bytes() == (source / rel).read_bytes()
    assert not (target / "plugins" / "__pycache__").exists()
    original = (source / "profile.yaml").read_text(encoding="utf-8").splitlines()
    cloned = (target / "profile.yaml").read_text(encoding="utf-8").splitlines()
    assert set(original) - set(cloned) == {
        f"id: {BUILTIN_ID}",
        "name: {ko: 계산 시뮬레이션, en: Computational simulation}",
    }
    assert set(cloned) - set(original) == {
        "id: my-sim",
        'name: {ko: "내 시뮬레이션", en: "My simulation"}',
        f'cloned_from: "{BUILTIN_ID}"',
    }
    snapshot = registry.get("my-sim")
    assert snapshot.cloned_from == BUILTIN_ID
    assert snapshot.name == name


def test_clone_without_name_keeps_original_name(registry: ProfileRegistry) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    assert registry.get("copy-lab").name == registry.get(BUILTIN_ID).name


@pytest.mark.parametrize("new_id", [BUILTIN_ID, "copy-lab"])
def test_clone_to_existing_id_raises_profile_id_taken(
    registry: ProfileRegistry, new_id: str
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    with pytest.raises(ProfileIdTakenError):
        registry.clone(BUILTIN_ID, new_id)


@pytest.mark.parametrize("new_id", ["Bad_Id", "x", "../escape", ".hidden"])
def test_clone_to_malformed_id_raises_bad_id(
    registry: ProfileRegistry, new_id: str
) -> None:
    with pytest.raises(BadProfileIdError):
        registry.clone(BUILTIN_ID, new_id)


def test_clone_of_unknown_profile_raises_profile_not_found(
    registry: ProfileRegistry,
) -> None:
    with pytest.raises(ProfileNotFoundError):
        registry.clone("no-such-lab", "new-lab")


# --- files and saving (01 11) ---------------------------------------------------


def test_list_files_marks_only_user_yaml_and_templates_editable(
    registry: ProfileRegistry,
) -> None:
    builtin = {item.path: item for item in registry.list_files(BUILTIN_ID)}
    assert "profile.yaml" in builtin and BUILTIN_PLUGIN in builtin
    assert not any(item.editable for item in builtin.values())
    assert not any("__pycache__" in path for path in builtin)
    registry.clone(BUILTIN_ID, "copy-lab")
    cloned = {item.path: item for item in registry.list_files("copy-lab")}
    assert cloned["profile.yaml"].editable
    assert cloned[BUILTIN_TEMPLATE].editable
    assert not cloned[BUILTIN_PLUGIN].editable
    plugin = PROFILES_DIR / BUILTIN_ID / BUILTIN_PLUGIN
    assert cloned[BUILTIN_PLUGIN].sha256 == sha256_of(plugin)


def test_read_file_returns_text_and_hash(registry: ProfileRegistry) -> None:
    text, digest = registry.read_file(BUILTIN_ID, BUILTIN_TEMPLATE)
    path = PROFILES_DIR / BUILTIN_ID / BUILTIN_TEMPLATE
    assert text == path.read_text(encoding="utf-8")
    assert digest == sha256_of(path)


@pytest.mark.parametrize(
    ("path", "error"),
    [
        (BUILTIN_PLUGIN, FileNotEditableError),
        (f"../{BUILTIN_ID}/profile.yaml", ProfilePathInvalidError),
        ("templates/Bad Name.knap.md", ProfilePathInvalidError),
    ],
)
def test_read_file_outside_editable_set_is_refused(
    registry: ProfileRegistry, path: str, error: type[Exception]
) -> None:
    with pytest.raises(error):
        registry.read_file(BUILTIN_ID, path)


def test_save_file_on_builtin_raises_profile_read_only(
    registry: ProfileRegistry,
) -> None:
    text, digest = registry.read_file(BUILTIN_ID, "profile.yaml")
    with pytest.raises(ProfileReadOnlyError):
        registry.save_file(BUILTIN_ID, "profile.yaml", text, if_match=digest)


def test_save_profile_yaml_with_matching_hash_updates_registry(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    text, digest = registry.read_file("copy-lab", "profile.yaml")
    edited = text.replace(
        "label: {ko: 시뮬레이션 분석, en: Simulation analysis}",
        "label: {ko: 런 비교, en: Run comparison}",
    )
    report = registry.save_file("copy-lab", "profile.yaml", edited, if_match=digest)
    assert report.valid
    assert (user_root / "copy-lab" / "profile.yaml").read_text(
        encoding="utf-8"
    ) == edited
    assert registry.get("copy-lab").entities["sim_analysis"].label == LocalizedPair(
        ko="런 비교", en="Run comparison"
    )


def test_save_file_with_stale_hash_raises_write_conflict(
    registry: ProfileRegistry,
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    text, _digest = registry.read_file("copy-lab", "profile.yaml")
    with pytest.raises(ProfileWriteConflictError) as raised:
        registry.save_file("copy-lab", "profile.yaml", text, if_match="0" * 64)
    assert raised.value.current_text == text


def test_save_invalid_profile_yaml_keeps_file_and_raises_profile_invalid(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    path = user_root / "copy-lab" / "profile.yaml"
    before = path.read_bytes()
    text, digest = registry.read_file("copy-lab", "profile.yaml")
    with pytest.raises(ProfileInvalidError) as raised:
        registry.save_file(
            "copy-lab", "profile.yaml", text + "colour: red\n", if_match=digest
        )
    assert error_codes(raised.value.report) == {"schema_error"}
    assert path.read_bytes() == before


def test_save_new_template_creates_it_and_existing_needs_hash(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    body = "---\ntype: note\n---\n# {{ note_name }}\n"
    report = registry.save_file(
        "copy-lab", "templates/extra.knap.md", body, if_match=None
    )
    assert report.valid
    saved = user_root / "copy-lab" / "templates" / "extra.knap.md"
    assert saved.read_text(encoding="utf-8") == body
    with pytest.raises(ProfileFileExistsError):
        registry.save_file("copy-lab", "templates/extra.knap.md", body, if_match=None)


def test_save_template_that_breaks_knap_is_refused(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    text, digest = registry.read_file("copy-lab", "templates/concept.knap.md")
    broken = text.replace("}}", "", 1)
    with pytest.raises(ProfileInvalidError) as raised:
        registry.save_file(
            "copy-lab", "templates/concept.knap.md", broken, if_match=digest
        )
    assert error_codes(raised.value.report) == {"bad_template"}
    saved = user_root / "copy-lab" / "templates" / "concept.knap.md"
    assert saved.read_text(encoding="utf-8") == text


def test_save_plugin_file_raises_file_not_editable(registry: ProfileRegistry) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    with pytest.raises(FileNotEditableError):
        registry.save_file("copy-lab", BUILTIN_PLUGIN, "x = 1\n", if_match=None)


# --- plugin trust (01 11) -------------------------------------------------------


def test_builtin_profile_trust_is_not_required(registry: ProfileRegistry) -> None:
    trust = registry.trust_status(BUILTIN_ID)
    assert trust.trust == "not_required"
    assert [item.path for item in trust.files] == [BUILTIN_PLUGIN]


def test_user_profile_without_plugins_trust_is_not_required(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    profile = mutated(lambda p: (p.pop("analysis"), p.pop("analysis_plugins")))
    write_pack(user_root, profile, plugins={})
    assert make_registry().trust_status(MINI_ID).trust == "not_required"


def test_trust_is_required_until_confirmed(
    registry: ProfileRegistry, state_dir: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    before = registry.trust_status("copy-lab")
    assert before.trust == "required"
    assert before.confirmed_at is None
    with pytest.raises(PluginTrustRequiredError) as raised:
        registry.set_active("copy-lab")
    assert raised.value.trust.files == before.files

    shown = [PluginFile(path=f.path, sha256=f.sha256) for f in before.files]
    after = registry.confirm_trust("copy-lab", shown)
    assert after.trust == "confirmed"
    assert after.confirmed_at == "2026-10-06T09:00:00+09:00"
    record = json.loads((state_dir / PLUGIN_TRUST_FILE).read_text(encoding="utf-8"))
    assert record["copy-lab"]["files"] == [
        {"path": f.path, "sha256": f.sha256} for f in before.files
    ]
    assert registry.set_active("copy-lab").id == "copy-lab"


def test_changed_plugin_file_invalidates_trust(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    files = registry.trust_status("copy-lab").files
    registry.confirm_trust("copy-lab", files)
    plugin = user_root / "copy-lab" / BUILTIN_PLUGIN
    plugin.write_text(
        plugin.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8"
    )
    assert registry.trust_status("copy-lab").trust == "required"


def test_added_plugin_file_invalidates_trust(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    registry.confirm_trust("copy-lab", registry.trust_status("copy-lab").files)
    (user_root / "copy-lab" / "plugins" / "helper.py").write_text("X = 1\n")
    status = registry.trust_status("copy-lab")
    assert status.trust == "required"
    assert "plugins/helper.py" in {item.path for item in status.files}


def test_missing_trust_record_invalidates_trust(
    registry: ProfileRegistry, state_dir: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    registry.confirm_trust("copy-lab", registry.trust_status("copy-lab").files)
    (state_dir / PLUGIN_TRUST_FILE).unlink()
    assert registry.trust_status("copy-lab").trust == "required"


def test_confirm_with_stale_file_list_raises_plugin_files_changed(
    registry: ProfileRegistry, state_dir: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    current = registry.trust_status("copy-lab").files
    stale = [PluginFile(path=current[0].path, sha256="0" * 64)]
    with pytest.raises(PluginFilesChangedError) as raised:
        registry.confirm_trust("copy-lab", stale)
    assert raised.value.files == current
    assert not (state_dir / PLUGIN_TRUST_FILE).exists()


def test_reload_picks_up_new_user_profile(
    registry: ProfileRegistry, user_root: Path
) -> None:
    assert MINI_ID not in {report.id for report in registry.reports()}
    write_pack(user_root, minimal_profile())
    reports = registry.reload()
    assert report_for(registry, MINI_ID).valid
    assert reports[-1].id == MINI_ID


def test_hidden_and_underscore_directories_are_not_discovered(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    write_pack(user_root, minimal_profile(".hidden"), dir_name=".hidden")
    write_pack(user_root, minimal_profile("_draft"), dir_name="_draft")
    ids = {report.id for report in make_registry().reports()}
    assert ids == set(BUILTIN_ORDER)


def test_only_user_profiles_from_empty_builtin_root_are_listed(
    make_registry: RegistryFactory, user_root: Path, empty_builtin_root: Path
) -> None:
    write_pack(user_root, minimal_profile())
    registry = make_registry(builtin_root=empty_builtin_root)
    assert [report.id for report in registry.reports()] == [MINI_ID]
    found = registry.entity_for_type("sample")
    assert found is not None and found[0] == MINI_ID


def test_active_profile_returns_after_broken_pack_is_fixed(
    make_registry: RegistryFactory, user_root: Path
) -> None:
    pack = write_pack(user_root, minimal_profile())
    registry = make_registry(active_profile=MINI_ID)
    assert registry.active().id == MINI_ID
    good = (pack / "profile.yaml").read_bytes()
    (pack / "profile.yaml").write_bytes(good + b"colour: red\n")
    registry.reload()
    assert registry.active_id() is None
    (pack / "profile.yaml").write_bytes(good)
    registry.reload()
    assert registry.active().id == MINI_ID


# --- pack confinement (review api-security-1, api-security-5) -------------------


def _link_folder_out(pack: Path, folder: str, outside: Path) -> None:
    """Move ``pack/folder`` to ``outside`` and leave a symlink in its place."""
    (pack / folder).rename(outside)
    (pack / folder).symlink_to(outside, target_is_directory=True)


def test_user_pack_with_symlinked_plugins_dir_is_invalid(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    pack = user_root / "copy-lab"
    _link_folder_out(pack, "plugins", pack / "lib")
    registry.reload()

    assert report_for(registry, "copy-lab").valid is False
    assert registry.validate("copy-lab").valid is False
    with pytest.raises(ProfileInvalidError):
        registry.set_active("copy-lab")
    assert registry.trust_status("copy-lab").trust == "required"


def test_user_pack_with_symlinked_folder_under_plugins_is_invalid(
    registry: ProfileRegistry, user_root: Path, tmp_path: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    helpers = tmp_path / "helpers"
    helpers.mkdir()
    (helpers / "util.py").write_text("X = 1\n", encoding="utf-8")
    (user_root / "copy-lab" / "plugins" / "util").symlink_to(helpers)
    registry.reload()

    report = report_for(registry, "copy-lab")
    assert report.valid is False
    assert any(item.path.startswith("plugins") for item in report.errors)
    assert registry.trust_status("copy-lab").trust == "required"


def test_user_pack_with_non_python_file_under_plugins_is_invalid(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    (user_root / "copy-lab" / "plugins" / "colorsys.pyc").write_bytes(b"\x00")
    registry.reload()

    report = report_for(registry, "copy-lab")
    assert report.valid is False
    assert "plugins/colorsys.pyc" in {item.path for item in report.errors}


def test_pyc_added_under_plugins_invalidates_trust(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    registry.confirm_trust("copy-lab", registry.trust_status("copy-lab").files)
    assert registry.trust_status("copy-lab").trust == "confirmed"
    cache = user_root / "copy-lab" / "plugins" / "__pycache__"
    cache.mkdir()
    (cache / "x.cpython-311.pyc").write_bytes(b"\x00")

    assert registry.trust_status("copy-lab").trust == "required"
    with pytest.raises(ProfileInvalidError):
        registry.confirm_trust("copy-lab", registry.trust_status("copy-lab").files)


def test_builtin_pack_with_pycache_under_plugins_stays_valid(
    make_registry: RegistryFactory, tmp_path: Path
) -> None:
    builtin = tmp_path / "builtin_copy"
    builtin.mkdir()
    pack = builtin / BUILTIN_ID
    (pack / "plugins").mkdir(parents=True)
    for rel in ("profile.yaml", BUILTIN_PLUGIN):
        (pack / rel).write_bytes((PROFILES_DIR / BUILTIN_ID / rel).read_bytes())
    (pack / "templates").mkdir()
    for template in (PROFILES_DIR / BUILTIN_ID / "templates").iterdir():
        (pack / "templates" / template.name).write_bytes(template.read_bytes())
    cache = pack / "plugins" / "__pycache__"
    cache.mkdir()
    (cache / "trajectory_summary.cpython-311.pyc").write_bytes(b"\x00")

    registry = make_registry(builtin_root=builtin)

    assert report_for(registry, BUILTIN_ID).valid is True
    trust = registry.trust_status(BUILTIN_ID)
    assert trust.trust == "not_required"
    assert [item.path for item in trust.files] == [BUILTIN_PLUGIN]


def test_read_file_through_symlinked_templates_dir_is_not_found(
    registry: ProfileRegistry, user_root: Path, tmp_path: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    outside = tmp_path / "outside"
    _link_folder_out(user_root / "copy-lab", "templates", outside)
    registry.reload()

    with pytest.raises(ProfileFileNotFoundError):
        registry.read_file("copy-lab", BUILTIN_TEMPLATE)
    assert report_for(registry, "copy-lab").valid is False


def test_save_file_through_symlinked_templates_dir_is_refused(
    registry: ProfileRegistry, user_root: Path, tmp_path: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    outside = tmp_path / "outside"
    _link_folder_out(user_root / "copy-lab", "templates", outside)
    registry.reload()
    body = "---\ntype: note\n---\n# {{ note_name }}\n"
    existing = (outside / "sim_run.knap.md").read_bytes()

    with pytest.raises(FileNotEditableError):
        registry.save_file("copy-lab", "templates/x.knap.md", body, if_match=None)
    with pytest.raises(FileNotEditableError):
        registry.save_file(
            "copy-lab",
            BUILTIN_TEMPLATE,
            body,
            if_match=sha256_bytes(existing),
        )
    assert not (outside / "x.knap.md").exists()
    assert (outside / "sim_run.knap.md").read_bytes() == existing


def test_save_file_symlinked_profile_yaml_is_refused(
    registry: ProfileRegistry, user_root: Path, tmp_path: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    yaml_path = user_root / "copy-lab" / "profile.yaml"
    outside = tmp_path / "profile.yaml"
    yaml_path.rename(outside)
    yaml_path.symlink_to(outside)
    before = outside.read_bytes()

    with pytest.raises(FileNotEditableError):
        registry.save_file(
            "copy-lab", "profile.yaml", "x: 1\n", if_match=sha256_bytes(before)
        )
    assert outside.read_bytes() == before


def test_write_conflict_carries_actual_mtime(registry: ProfileRegistry) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")
    text, _digest = registry.read_file("copy-lab", "profile.yaml")

    with pytest.raises(ProfileWriteConflictError) as raised:
        registry.save_file("copy-lab", "profile.yaml", text, if_match="0" * 64)

    mtime = raised.value.actual_mtime
    assert mtime is not None
    assert datetime.fromisoformat(mtime).utcoffset() is not None


def test_write_conflict_on_missing_file_has_no_mtime(
    registry: ProfileRegistry,
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")

    with pytest.raises(ProfileWriteConflictError) as raised:
        registry.save_file(
            "copy-lab", "templates/new.knap.md", "x\n", if_match="0" * 64
        )

    assert raised.value.actual_mtime is None


def test_report_json_names_pack_dir_without_server_path(
    registry: ProfileRegistry, user_root: Path
) -> None:
    registry.clone(BUILTIN_ID, "copy-lab")

    loaded = report_for(registry, "copy-lab")
    validated = registry.validate("copy-lab")

    assert Path(loaded.dir) == user_root / "copy-lab"
    for report in (loaded, validated):
        dumped = report.model_dump(mode="json")
        assert dumped["dir"] == "copy-lab"
        assert str(user_root) not in json.dumps(dumped)


class _PathEchoingKnap:
    """A knap stand-in whose diagnostics name the template file it was given."""

    def validate(self, template_path: Path) -> list[KnapDiagnostic]:
        message = f"cannot read {template_path}"
        return [KnapDiagnostic("error", "IO_ERROR", message, 1, 1)]

    def render(self, template_path: Path, variables: Mapping[str, Any]) -> RenderResult:
        raise AssertionError("validate fails first")


def test_validate_messages_name_no_server_path(
    user_root: Path, state_dir: Path
) -> None:
    registry = ProfileRegistry(
        PROFILES_DIR, user_root, state_dir, knap=_PathEchoingKnap()
    )
    registry.clone(BUILTIN_ID, "copy-lab")
    draft = (PROFILES_DIR / BUILTIN_ID / "templates" / "concept.knap.md").read_text(
        encoding="utf-8"
    )

    report = registry.validate("copy-lab", {"templates/concept.knap.md": draft})

    messages = [item.message for item in report.errors]
    assert any(text.endswith(f"cannot read {BUILTIN_TEMPLATE}") for text in messages)
    assert any(text.endswith("cannot read concept.knap.md") for text in messages)
    assert not any(
        str(user_root) in text or str(state_dir) in text for text in messages
    )
