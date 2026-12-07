"""Tests for the knap runner (docs 03 section 2.1, D-14).

Everything that starts knap uses the real CLI at
``backend/node_tools/node_modules/.bin/knap`` (D-28): a missing CLI fails these
tests instead of skipping them. Only the version-mismatch test uses a stand-in
command, because the pinned CLI cannot report another version.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

from backend.core import clock
from backend.core.knap_runner import (
    KNAP_BIN,
    SUPPORTED_KNAP_VERSION,
    JsonValue,
    KnapDataError,
    KnapDiagnostic,
    KnapError,
    KnapLimitError,
    KnapOutputError,
    KnapRunner,
    KnapTemplateError,
    KnapTimeoutError,
    KnapUnavailableError,
    KnapUsageError,
    check_rendered,
    parse_diagnostics,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PROFILES_DIR: Final = REPO_ROOT / "profiles"
TEMPLATE_FILES: Final = sorted(PROFILES_DIR.glob("*/templates/*.knap.md"))

MAX_VALUE_LENGTH: Final = 5_000_000
ACCEPTED_VALUE_LENGTH: Final = 4_900_000
OPERATION_FLOOD_ITEMS: Final = 120_000
SHORT_TIMEOUT_S: Final = 1.0
CATASTROPHIC_INPUT: Final = "a" * 32 + "b"

KOREAN_TEXT: Final = '조성: apoE2/FH — 수렴 약함. "RMSD" 증가 # 주석 아님'
KOREAN_LINK: Final = "apoE2–FH 복합체 안정성"
LINK_WITH_COLON: Final = "역장: CHARMM36m vs ff14SB"
INJECTED_DECISION: Final = "x\ndecision: approved"
CLIP_VALUES: Final[Mapping[str, str]] = {
    "clip_markdown": "본문 {{ not_a_variable }} {% if x %} 그대로",
    "clip_description": "설명: 단백질 복합체",
    "clip_published": "2026-10-06",
    "clip_arxiv_id": "2610.01234",
    "clip_pdf_url": "https://arxiv.org/pdf/2610.01234",
}
EMPTY_BY_TYPE: Final[Mapping[str, JsonValue]] = {
    "text": "",
    "enum": "",
    "path": "",
    "date": "",
    "datetime": "",
    "number": None,
    "bool": None,
    "link": "",
    "link_list": [],
    "list": [],
}
TEMPLATE_VARIABLE_OWNERS: Final = frozenset({"human", "system"})


def template_id(path: Path) -> str:
    return path.relative_to(PROFILES_DIR).as_posix()


@pytest.fixture
def runner() -> KnapRunner:
    return KnapRunner([str(KNAP_BIN)])


def write_template(directory: Path, text: str, name: str = "t.knap.md") -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


# --- built-in templates ---------------------------------------------------------


@cache
def load_profile(profile_id: str) -> dict[str, Any]:
    path = PROFILES_DIR / profile_id / "profile.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def entity_for_template(template: Path) -> tuple[str, dict[str, Any], bool]:
    profile_id = template.relative_to(PROFILES_DIR).parts[0]
    profile = load_profile(profile_id)
    for entity_type, entity in profile["entities"].items():
        if entity["template"] == template.name:
            is_import = profile["literature"]["import_entity"] == entity_type
            return entity_type, entity, is_import
    raise AssertionError(f"no entity uses {template}")


def first_enum_value(field: Mapping[str, Any], entity: Mapping[str, Any]) -> str:
    values = field.get("values") or entity.get("status_enum") or []
    if values:
        first = values[0]
        return first["value"] if isinstance(first, dict) else str(first)
    return str(field.get("default", "value"))


def plausible_value(field: Mapping[str, Any], entity: Mapping[str, Any]) -> JsonValue:
    field_type = field["type"]
    key = field["key"]
    if field_type == "text":
        return f"{key} {KOREAN_TEXT}"
    if field_type == "enum":
        return first_enum_value(field, entity)
    if field_type == "path":
        return "apoe-fh/2026-11-12/c36 run.csv"
    if field_type == "date":
        return clock.today_local().isoformat()
    if field_type == "datetime":
        return clock.now_local().strftime("%Y-%m-%dT%H:%M:%S")
    if field_type == "number":
        return 0.012
    if field_type == "bool":
        return True
    if field_type == "link":
        return KOREAN_LINK
    if field_type == "link_list":
        return ["SIM-261112-01", LINK_WITH_COLON]
    if field_type == "list":
        return ["첫 항목", "second: item"]
    raise AssertionError(f"unknown field type {field_type}")


def template_fields(entity: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [
        field
        for field in entity["fields"]
        if field.get("owner", "human") in TEMPLATE_VARIABLE_OWNERS
    ]


def reserved_variables(is_import: bool) -> dict[str, JsonValue]:
    variables: dict[str, JsonValue] = {
        "note_name": "테스트 노트 001",
        "seq": 1,
        "today": clock.today_local().isoformat(),
        "now": clock.now_local().strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if is_import:
        variables.update(CLIP_VALUES)
    return variables


def render_and_check(
    runner: KnapRunner, template: Path, field_values: Mapping[str, JsonValue]
) -> str:
    entity_type, entity, is_import = entity_for_template(template)
    variables = {**field_values, **reserved_variables(is_import)}
    result = runner.render(template, variables)
    assert result.warnings == []
    check_rendered(
        result.output,
        note_type=entity_type,
        expected=field_values,
        allowed_keys=[field["key"] for field in entity["fields"]],
    )
    return result.output


def test_builtin_templates_are_found() -> None:
    assert len(TEMPLATE_FILES) > 0


@pytest.mark.parametrize("template", TEMPLATE_FILES, ids=template_id)
def test_builtin_template_with_plausible_values_passes_check_rendered(
    runner: KnapRunner, template: Path
) -> None:
    _, entity, _ = entity_for_template(template)
    values = {f["key"]: plausible_value(f, entity) for f in template_fields(entity)}
    output = render_and_check(runner, template, values)
    assert output.startswith("---\n")


@pytest.mark.parametrize("template", TEMPLATE_FILES, ids=template_id)
def test_builtin_template_with_empty_values_passes_check_rendered(
    runner: KnapRunner, template: Path
) -> None:
    _, entity, _ = entity_for_template(template)
    values = {f["key"]: EMPTY_BY_TYPE[f["type"]] for f in template_fields(entity)}
    render_and_check(runner, template, values)


def test_render_korean_and_wikilink_values_are_quoted(runner: KnapRunner) -> None:
    templates = PROFILES_DIR / "computational-sim" / "templates"
    system_values: dict[str, JsonValue] = {
        "codebase": KOREAN_LINK,
        "protocol": LINK_WITH_COLON,
        "composition": KOREAN_TEXT,
        "n_atoms": 170210,
        "force_field": "CHARMM36m",
        "water_model": "TIP3P",
        "ions": "",
        "box": "",
        "structure_path": "",
        "status": "prepared",
    }
    system = render_and_check(runner, templates / "system.knap.md", system_values)
    assert f'codebase: "[[{KOREAN_LINK}]]"' in system
    assert f'protocol: "[[{LINK_WITH_COLON}]]"' in system
    assert '"조성: apoE2/FH — 수렴 약함. \\"RMSD\\" 증가 # 주석 아님"' in system
    literature_values: dict[str, JsonValue] = {
        "citekey": "chernyaeva2023apoe",
        "topics": ["RMSD"],
        "projects": [KOREAN_LINK, LINK_WITH_COLON],
    }
    literature = render_and_check(
        runner, templates / "literature.knap.md", literature_values
    )
    assert f'  - "[[{KOREAN_LINK}]]"' in literature
    assert f'  - "[[{LINK_WITH_COLON}]]"' in literature


def test_render_value_with_newline_stays_inside_quoted_scalar(
    runner: KnapRunner,
) -> None:
    template = PROFILES_DIR / "computational-sim" / "templates" / "codebase.knap.md"
    values: dict[str, JsonValue] = {
        "repo_url": INJECTED_DECISION,
        "version": "",
        "language": "",
    }
    output = render_and_check(runner, template, values)
    assert "\ndecision:" not in output


def test_render_template_variables_in_data_are_not_evaluated(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "{{ body }}")
    result = runner.render(template, {"body": "{{ x | upper }} {% if y %}"})
    assert result.output == "{{ x | upper }} {% if y %}"


# --- render: process and errors ---------------------------------------------------


def test_version_reports_pinned_version(runner: KnapRunner) -> None:
    assert runner.version() == SUPPORTED_KNAP_VERSION


def test_render_missing_binary_raises_unavailable(tmp_path: Path) -> None:
    template = write_template(tmp_path, "x")
    missing = KnapRunner([str(tmp_path / "missing" / "knap")])
    with pytest.raises(KnapUnavailableError) as raised:
        missing.render(template, {})
    assert raised.value.code == "knap_unavailable"


def test_version_missing_binary_raises_unavailable(tmp_path: Path) -> None:
    missing = KnapRunner([str(tmp_path / "missing" / "knap")])
    with pytest.raises(KnapUnavailableError):
        missing.version()


def test_render_unsupported_version_raises_unavailable(tmp_path: Path) -> None:
    template = write_template(tmp_path, "x")
    stand_in = KnapRunner([sys.executable, "-c", "print('0.5.1')"])
    with pytest.raises(KnapUnavailableError) as raised:
        stand_in.render(template, {})
    assert "0.5.1" in str(raised.value)


def test_render_returns_stdout_unchanged(runner: KnapRunner, tmp_path: Path) -> None:
    template = write_template(tmp_path, "\n  {{ a }}  \r\n\n")
    result = runner.render(template, {"a": "한글 🙂"})
    assert result.output == "\n  한글 🙂  \r\n\n"
    assert result.warnings == []


def test_render_template_error_carries_line_and_column(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "---\ntype: x\n{% bogus x %}\n---\n")
    with pytest.raises(KnapTemplateError) as raised:
        runner.render(template, {"title": "t"})
    error = raised.value
    assert error.code == "template_invalid"
    assert [(d.code, d.line, d.column) for d in error.diagnostics] == [
        ("PARSE_ERROR", 3, 4)
    ]


def test_render_unknown_filter_raises_template_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "한글 {{ a | nope }}")
    with pytest.raises(KnapTemplateError) as raised:
        runner.render(template, {"a": "x"})
    diagnostic = raised.value.diagnostics[0]
    assert (diagnostic.code, diagnostic.line, diagnostic.column) == (
        "UNKNOWN_FILTER",
        1,
        11,
    )


def test_render_loop_over_string_raises_data_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "a\n{% for i in items %}{{ i }}{% endfor %}")
    with pytest.raises(KnapDataError) as raised:
        runner.render(template, {"items": "not a list"})
    assert raised.value.code == "template_data_error"
    assert raised.value.diagnostics[0].code == "RENDER_ERROR"
    assert raised.value.record is None


def test_render_bad_date_returns_warning_not_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, 'd: {{ d | date:"YYYY-MM-DD" }}')
    result = runner.render(template, {"d": "garbage"})
    assert result.output == "d: garbage"
    assert result.warnings == [
        KnapDiagnostic(
            severity="warning",
            code="INVALID_FILTER_INPUT",
            message='Could not parse "garbage" as a date',
            line=1,
            column=11,
            filter="date",
            record=None,
        )
    ]


def test_render_value_over_size_limit_raises_limit_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "{{ memo }}")
    with pytest.raises(KnapLimitError) as raised:
        runner.render(template, {"memo": "가" * (MAX_VALUE_LENGTH + 1)})
    assert raised.value.code == "template_limit"


def test_render_value_at_size_limit_succeeds(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "{{ memo }}")
    memo = "a" * ACCEPTED_VALUE_LENGTH
    assert runner.render(template, {"memo": memo}).output == memo


def test_render_operation_flood_raises_limit_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "{{ a }}")
    unused = [f"s{index}" for index in range(OPERATION_FLOOD_ITEMS)]
    with pytest.raises(KnapLimitError):
        runner.render(template, {"a": 1, "unused": unused})


def test_render_runaway_regex_raises_timeout(tmp_path: Path) -> None:
    template = write_template(tmp_path, '{{ s | replace:"/(a+)+$/":"x" }}')
    slow = KnapRunner([str(KNAP_BIN)], timeout_s=SHORT_TIMEOUT_S)
    with pytest.raises(KnapTimeoutError) as raised:
        slow.render(template, {"s": CATASTROPHIC_INPUT})
    assert raised.value.code == "knap_timeout"


def test_render_non_finite_number_rejected_before_spawn(tmp_path: Path) -> None:
    template = write_template(tmp_path, "{{ a }}")
    never_started = KnapRunner([str(tmp_path / "missing" / "knap")])
    with pytest.raises(ValueError):
        never_started.render(template, {"a": float("nan")})


def test_render_missing_template_raises_usage_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    with pytest.raises(KnapUsageError) as raised:
        runner.render(tmp_path / "absent.knap.md", {})
    assert raised.value.code == "knap_usage"
    assert "ENOENT" in str(raised.value)


def test_knap_errors_share_base_class() -> None:
    for error_type in (
        KnapUnavailableError,
        KnapTimeoutError,
        KnapTemplateError,
        KnapDataError,
        KnapLimitError,
        KnapUsageError,
        KnapOutputError,
    ):
        assert issubclass(error_type, KnapError)


# --- validate -----------------------------------------------------------------------


def test_validate_valid_template_returns_empty_list(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "---\ntype: x\n---\n{{ title | upper }}\n")
    assert runner.validate(template) == []


@pytest.mark.parametrize("template", TEMPLATE_FILES, ids=template_id)
def test_validate_builtin_template_returns_empty_list(
    runner: KnapRunner, template: Path
) -> None:
    assert runner.validate(template) == []


def test_validate_broken_template_returns_diagnostics_without_raising(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "ok\n{{ a | uper }}\n")
    diagnostics = runner.validate(template)
    assert [(d.severity, d.code, d.line, d.column) for d in diagnostics] == [
        ("error", "UNKNOWN_FILTER", 2, 8)
    ]


def test_validate_text_reports_parse_error_position(runner: KnapRunner) -> None:
    diagnostics = runner.validate_text("{% if x %}unclosed")
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "PARSE_ERROR"
    assert (diagnostics[0].line, diagnostics[0].column) == (1, 19)


def test_validate_text_valid_text_returns_empty_list(runner: KnapRunner) -> None:
    assert runner.validate_text("---\ntype: x\n---\n# {{ note_name }}\n") == []


def test_validate_missing_template_raises_usage_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    with pytest.raises(KnapUsageError):
        runner.validate(tmp_path / "absent.knap.md")


# --- batch ----------------------------------------------------------------------------


def test_batch_writes_one_file_per_record_in_order(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(
        tmp_path, "---\ntype: x\ntitle: {{ title | yaml }}\n---\n"
    )
    staging = tmp_path / "staging"
    records: list[Mapping[str, JsonValue]] = [
        {"title": "첫째: 노트"},
        {"title": "second"},
        {"title": KOREAN_LINK},
    ]
    result = runner.batch(template, records, staging_dir=staging)
    assert result.files == [staging / "1.md", staging / "2.md", staging / "3.md"]
    assert result.warnings == []
    texts = [path.read_text(encoding="utf-8") for path in result.files]
    assert texts[0] == '---\ntype: x\ntitle: "첫째: 노트"\n---\n'
    for text, record in zip(texts, records, strict=True):
        check_rendered(text, note_type="x", expected=record, allowed_keys=["title"])


def test_batch_bad_record_raises_data_error_with_record(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "{% for i in items %}{{ i }}{% endfor %}")
    staging = tmp_path / "staging"
    records: list[Mapping[str, JsonValue]] = [
        {"items": ["a"]},
        {"items": "bad"},
        {"items": "also bad"},
    ]
    with pytest.raises(KnapDataError) as raised:
        runner.batch(template, records, staging_dir=staging)
    assert raised.value.record == 2
    assert raised.value.diagnostics[0].record == 2
    assert not staging.exists()


def test_batch_warnings_carry_record_number(runner: KnapRunner, tmp_path: Path) -> None:
    template = write_template(tmp_path, 'd: {{ d | date:"YYYY-MM-DD" }}')
    records: list[Mapping[str, JsonValue]] = [{"d": "2026-10-06"}, {"d": "bad"}]
    result = runner.batch(template, records, staging_dir=tmp_path / "out")
    assert [(w.code, w.record, w.filter) for w in result.warnings] == [
        ("INVALID_FILTER_INPUT", 2, "date")
    ]


def test_batch_empty_records_raises_value_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "x")
    with pytest.raises(ValueError):
        runner.batch(template, [], staging_dir=tmp_path / "out")


def test_batch_existing_staging_file_raises_usage_error(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "new")
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "1.md").write_text("human edit", encoding="utf-8")
    with pytest.raises(KnapUsageError):
        runner.batch(template, [{"a": 1}], staging_dir=staging)
    assert (staging / "1.md").read_text(encoding="utf-8") == "human edit"


def test_batch_runaway_regex_uses_batch_timeout(tmp_path: Path) -> None:
    template = write_template(tmp_path, '{{ s | replace:"/(a+)+$/":"x" }}')
    slow = KnapRunner([str(KNAP_BIN)], batch_timeout_s=SHORT_TIMEOUT_S)
    with pytest.raises(KnapTimeoutError):
        slow.batch(template, [{"s": CATASTROPHIC_INPUT}], staging_dir=tmp_path / "out")


# --- stderr parsing -------------------------------------------------------------------


def test_parse_diagnostics_reads_errors_warnings_and_cli_lines() -> None:
    stderr = (
        "/t.knap.md (<stdin> record 3):2:14: warning INVALID_FILTER_INPUT (date): "
        'Could not parse "x" as a date\n'
        '/t.knap.md:1:8: error UNKNOWN_FILTER: Unknown filter "uper". '
        'Did you mean "upper"?\n'
        "  Help: knap help filter upper\n"
        "knap: Batch stopped before writing files.\n"
        "<stdin>: Template is valid (static checks only).\n"
    )
    diagnostics, cli_messages = parse_diagnostics(stderr)
    assert diagnostics == [
        KnapDiagnostic(
            severity="warning",
            code="INVALID_FILTER_INPUT",
            message='Could not parse "x" as a date',
            line=2,
            column=14,
            filter="date",
            record=3,
        ),
        KnapDiagnostic(
            severity="error",
            code="UNKNOWN_FILTER",
            message='Unknown filter "uper". Did you mean "upper"?',
            line=1,
            column=8,
            filter=None,
            record=None,
        ),
    ]
    assert cli_messages == ["Batch stopped before writing files."]


# --- check_rendered -------------------------------------------------------------------

ALLOWED: Final = ("title", "sample", "n", "flag", "items", "decision")


def check(
    text: str, expected: Mapping[str, JsonValue] | None = None, note_type: str = "x"
) -> None:
    check_rendered(
        text, note_type=note_type, expected=expected or {}, allowed_keys=ALLOWED
    )


def assert_rejected(
    text: str,
    reason: str,
    expected: Mapping[str, JsonValue] | None = None,
) -> KnapOutputError:
    with pytest.raises(KnapOutputError) as raised:
        check(text, expected)
    assert raised.value.code == "render_output_invalid"
    assert raised.value.reason == reason
    return raised.value


def test_check_rendered_injected_decision_key_rejected(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(tmp_path, "---\ntype: x\ntitle: {{ title }}\n---\n")
    output = runner.render(template, {"title": INJECTED_DECISION}).output
    with pytest.raises(KnapOutputError) as raised:
        check_rendered(
            output,
            note_type="x",
            expected={"title": INJECTED_DECISION},
            allowed_keys=["title"],
        )
    assert raised.value.reason == "unexpected_key"
    assert raised.value.key == "decision"


def test_check_rendered_injected_declared_decision_key_rejected() -> None:
    text = "---\ntype: x\ntitle: x\ndecision: approved\n---\n"
    error = assert_rejected(
        text, "value_mismatch", expected={"title": INJECTED_DECISION, "decision": ""}
    )
    assert error.key == "title"


def test_check_rendered_unquoted_wikilink_rejected(
    runner: KnapRunner, tmp_path: Path
) -> None:
    template = write_template(
        tmp_path, "---\ntype: x\nsystem: {{ system | wikilink }}\n---\n"
    )
    output = runner.render(template, {"system": "SYS-001"}).output
    assert "system: [[SYS-001]]" in output
    with pytest.raises(KnapOutputError) as raised:
        check_rendered(
            output,
            note_type="x",
            expected={"system": "SYS-001"},
            allowed_keys=["system"],
        )
    assert raised.value.reason == "nested_value"
    assert raised.value.key == "system"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("# no frontmatter\n", "no_frontmatter"),
        ("---\ntype: x\nno closing fence\n", "no_frontmatter"),
        ("\n---\ntype: x\n---\n", "no_frontmatter"),
        ('---\ntype: x\ntitle: "unclosed\n---\n', "yaml_syntax"),
        ("---\n- type\n- x\n---\n", "not_block_mapping"),
        ("---\n{type: x}\n---\n", "not_block_mapping"),
        ("---\n  type: x\n  title: y\n---\n", "not_block_mapping"),
        ("---\ntype: x\ntitle: a\ntitle: b\n---\n", "duplicate_key"),
        ("---\ntype: x\ntitle: &a v\nsample: *a\n---\n", "alias_or_tag"),
        ("---\ntype: x\ntitle: !!str 1\n---\n", "alias_or_tag"),
        ("---\ntype: x\n<<: {title: y}\n---\n", "alias_or_tag"),
        ("---\ntype: x\ntitle:\n  inner: 1\n---\n", "nested_value"),
        ("---\ntype: x\nitems:\n  - [a, b]\n---\n", "nested_value"),
        ("---\ntype: x\nitems:\n  - k: v\n---\n", "nested_value"),
        ("---\ntitle: y\n---\n", "wrong_type"),
        ("---\ntype: y\n---\n", "wrong_type"),
        ("---\ntype: [x]\n---\n", "wrong_type"),
        ("---\n---\n", "wrong_type"),
        ("---\ntype: x\nstatus: raw\n---\n", "unexpected_key"),
        ("---\ntype: x\n? [a]\n: b\n---\n", "not_block_mapping"),
        ("---\ntype: x\ncafé: a\ncafé: b\n---\n", "duplicate_key"),
    ],
)
def test_check_rendered_invalid_frontmatter_rejected(text: str, reason: str) -> None:
    assert_rejected(text, reason)


def test_check_rendered_always_allowed_keys_accepted() -> None:
    check("---\ntype: x\ntags: [a]\naliases:\n  - b\ncssclasses: []\n---\nbody\n")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('title: "a: b"', "a: b"),
        ("title: plain", "plain"),
        ('sample: "[[S-01]]"', "S-01"),
        ('sample: "[[S-01]]"', "[[S-01]]"),
        ('title: "한글"', "한글"),
        ("n: 0.012", 0.012),
        ('n: "450"', 450),
        ("n: 1e-9", 1e-9),
        ("n: 0", 0),
        ("flag: true", True),
        ("flag: False", False),
        ("title:", ""),
        ('title: ""', ""),
        ("title: null", None),
        ("title: ~", None),
        ("title: Null", None),
        ("title: NULL", None),
        ("items: []", []),
        ('items:\n  - "⟦?⟧"\n  - ~', []),
        ('title: "⟦?⟧"', ""),
        ('items:\n  - "[[a]]"\n  - "[[b: c]]"', ["a", "b: c"]),
        ("items: [1, 2]", [1, 2]),
    ],
)
def test_check_rendered_matching_value_accepted(line: str, expected: JsonValue) -> None:
    key = line.split(":", 1)[0]
    check(f"---\ntype: x\n{line}\n---\n", {key: expected})


def test_check_rendered_absent_key_with_empty_expected_accepted() -> None:
    check("---\ntype: x\n---\n", {"title": "", "items": [], "n": None})


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('title: "other"', "a"),
        ('title: "[[a]]x"', "a"),
        ("title:", "a"),
        ('title: "⟦?⟧"', "a"),
        ('title: "Null"', None),
        ("title: nULL", None),
        ("n: 1.5", 2),
        ("n: abc", 2),
        ('n: ""', 0),
        ("flag: true", False),
        ("flag: yes", True),
        ('items:\n  - "[[a]]"', ["a", "b"]),
        ('items: "[[a]]"', ["a"]),
        ("items: []", ["a"]),
        ("title: a", ["a"]),
        ("title: a", {"k": "a"}),
    ],
)
def test_check_rendered_mismatched_value_rejected(
    line: str, expected: JsonValue
) -> None:
    key = line.split(":", 1)[0]
    error = assert_rejected(
        f"---\ntype: x\n{line}\n---\n", "value_mismatch", {key: expected}
    )
    assert error.key == key


def test_check_rendered_missing_key_with_value_rejected() -> None:
    error = assert_rejected("---\ntype: x\n---\n", "value_mismatch", {"title": "a"})
    assert error.key == "title"
