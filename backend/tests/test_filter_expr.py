"""Tests for the filter expression language (docs 01 3.3, 3.1, 2.4)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

import pytest
import yaml

from backend.core.filter_expr import (
    MAX_FILTER_CHARS,
    UNCERTAIN_MARKER,
    Clause,
    FilterError,
    FilterExpr,
    LiteralValue,
    VariableRef,
    parse_filter,
)
from backend.tests.conftest import FrozenClock

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PROFILES_DIR: Final = REPO_ROOT / "profiles"
BUILTIN_IDS: Final = ("evidence-lab", "device-lineage-eln", "computational-sim")

DEVICE_FIELDS: Final[Mapping[str, str]] = {
    "stack": "link",
    "L": "number",
    "W": "number",
    "contact": "text",
    "status": "enum",
    "death_cause": "text",
}
COOLDOWN_FIELDS: Final[Mapping[str, str]] = {
    "fridge": "text",
    "base_T": "number",
    "devices": "link_list",
    "wiring": "list",
    "date_start": "date",
    "date_end": "date",
}
MIXED_FIELDS: Final[Mapping[str, str]] = {
    "flag": "bool",
    "when": "datetime",
    "raw_path": "path",
    "tags": "list",
}


def _error_of(text: str, fields: Mapping[str, str] | None = None) -> FilterError:
    with pytest.raises(FilterError) as info:
        parse_filter(text, fields)
    return info.value


def _matches(
    text: str,
    values: Mapping[str, Any],
    variables: Mapping[str, Any] | None = None,
    fields: Mapping[str, str] | None = None,
    note_name: str | None = None,
) -> bool:
    return parse_filter(text, fields).matches(values, variables, note_name=note_name)


# --- parsing: structure ---------------------------------------------------------


def test_simple_comparison_parses_into_one_clause() -> None:
    expr = parse_filter("status == dead")
    assert expr.clauses == (
        Clause(field="status", op="==", operands=(LiteralValue("dead"),)),
    )


def test_and_joins_clauses_in_order() -> None:
    expr = parse_filter("date_end is empty and devices contains $device")
    assert [clause.op for clause in expr.clauses] == ["is empty", "contains"]
    assert expr.clauses[1].operands == (VariableRef("device"),)


def test_in_list_parses_every_value() -> None:
    expr = parse_filter('kind in [IV-gate, "PCARS", 3]')
    assert expr.clauses[0].op == "in"
    assert expr.clauses[0].operands == (
        LiteralValue("IV-gate"),
        LiteralValue("PCARS"),
        LiteralValue("3"),
    )


def test_is_not_empty_parses_without_operands() -> None:
    expr = parse_filter("raw_path is not empty")
    assert expr.clauses == (Clause(field="raw_path", op="is not empty", operands=()),)


@pytest.mark.parametrize("op", ["==", "!=", "<", "<=", ">", ">="])
def test_every_comparison_operator_parses(op: str) -> None:
    assert parse_filter(f"L {op} 5").clauses[0].op == op


def test_field_keys_lists_referenced_keys_once_in_order() -> None:
    expr = parse_filter("status != dead and L < 500 and status != bonded and name == x")
    assert expr.field_keys == ("status", "L", "name")


def test_variable_names_excludes_builtin_today() -> None:
    expr = parse_filter("date <= $today and device == $device and L < $max_L")
    assert expr.variable_names == ("device", "max_L")


def test_extra_whitespace_between_tokens_is_accepted() -> None:
    expr = parse_filter("  status   ==  dead  and\tL <= 5 ")
    assert [clause.field for clause in expr.clauses] == ["status", "L"]


def test_list_without_spaces_after_commas_is_accepted() -> None:
    assert len(parse_filter("kind in [a,b,c]").clauses[0].operands) == 3


def test_programmatic_expression_matches_like_parsed_one() -> None:
    clause = Clause(field="status", op="!=", operands=(LiteralValue("dead"),))
    expr = FilterExpr(clauses=(clause,))
    assert expr.matches({"status": "bonded"})
    assert not expr.matches({"status": "dead"})


# --- quoting and escapes --------------------------------------------------------


def test_quoted_string_keeps_spaces() -> None:
    expr = parse_filter('name == "2026-10-26 R01 G-JJ-001 gate sweep"')
    assert expr.clauses[0].operands == (
        LiteralValue("2026-10-26 R01 G-JJ-001 gate sweep"),
    )


def test_escaped_quote_and_backslash_are_unescaped() -> None:
    expr = parse_filter(r'note == "say \"hi\" C:\\tmp"')
    assert expr.clauses[0].operands == (LiteralValue('say "hi" C:\\tmp'),)


def test_quoted_keyword_is_a_plain_value() -> None:
    expr = parse_filter('status == "and" and kind == "is"')
    assert [clause.operands[0] for clause in expr.clauses] == [
        LiteralValue("and"),
        LiteralValue("is"),
    ]


def test_quoted_dollar_is_a_literal_not_a_variable() -> None:
    expr = parse_filter('price == "$today"')
    assert expr.clauses[0].operands == (LiteralValue("$today"),)
    assert expr.variable_names == ()


def test_quoted_value_may_contain_brackets_and_commas() -> None:
    expr = parse_filter('note == "[[a, b]]" and x in ["(1)", "o r"]')
    assert expr.clauses[0].operands == (LiteralValue("[[a, b]]"),)
    assert len(expr.clauses[1].operands) == 2


# --- Korean keys and values -----------------------------------------------------


def test_korean_key_and_value_parse_and_match() -> None:
    expr = parse_filter("상태 == 사용중 and 메모 contains 박막")
    assert expr.field_keys == ("상태", "메모")
    assert expr.matches({"상태": "사용중", "메모": "그래핀 박막 전사"})
    assert not expr.matches({"상태": "폐기", "메모": "그래핀 박막 전사"})


def test_decomposed_hangul_matches_composed_value() -> None:
    decomposed = "\u1109\u1161\u110b\u116d\u11bc"  # "사용" in NFD jamo
    assert _matches(f"상태 == {decomposed}", {"상태": "사용"})
    assert _matches("상태 == 사용", {"상태": decomposed})


def test_korean_folder_link_matches_basename() -> None:
    assert _matches(
        'source == "트위스트 이중층 그래핀"',
        {"source": "[[70_Projects/트위스트 이중층 그래핀|허브]]"},
        fields={"source": "link"},
    )


# --- evaluation: equality and types ---------------------------------------------


def test_text_equality_is_case_sensitive() -> None:
    assert _matches("status == dead", {"status": "dead"})
    assert not _matches("status == dead", {"status": "Dead"})


def test_number_equality_compares_numerically() -> None:
    assert _matches("L == 500", {"L": 500.0})
    assert _matches("L == 5.0e2", {"L": 500})
    assert not _matches("L == 501", {"L": 500})


def test_bool_equality_reads_true_and_false() -> None:
    assert _matches("success == true", {"success": True})
    assert _matches("success == false", {"success": False})
    assert not _matches("success == true", {"success": False})
    assert _matches('success == "TRUE"', {"success": True})


def test_bool_value_does_not_equal_number_one() -> None:
    assert not _matches("success == 1", {"success": True})


def test_link_equality_ignores_brackets_alias_heading_and_case() -> None:
    values = {"device": "[[g-jj-001#Notes|the device]]"}
    assert _matches("device == G-JJ-001", values)
    assert _matches('device == "[[G-JJ-001]]"', values)
    assert not _matches("device == G-JJ-002", values)


def test_declared_link_compares_bare_names_case_insensitively() -> None:
    fields = {"device": "link"}
    assert _matches("device == G-JJ-001", {"device": "g-jj-001"}, fields=fields)


def test_date_equality_compares_dates() -> None:
    assert _matches("date == 2026-10-06", {"date": "2026-10-06"})
    assert not _matches("date == 2026-10-07", {"date": "2026-10-06"})


def test_datetime_equality_ignores_separator_and_missing_seconds() -> None:
    fields = {"when": "datetime"}
    assert _matches(
        'when == "2026-10-06 09:30"', {"when": "2026-10-06T09:30:00"}, fields=fields
    )


def test_in_matches_any_listed_value() -> None:
    assert _matches("kind in [IV-gate, Shapiro]", {"kind": "Shapiro"})
    assert not _matches("kind in [IV-gate, Shapiro]", {"kind": "PCARS"})


def test_name_field_reads_note_name_argument() -> None:
    assert _matches("name == G-JJ-001", {}, note_name="G-JJ-001")
    assert not _matches("name == G-JJ-001", {}, note_name="G-JJ-002")


def test_name_field_falls_back_to_values() -> None:
    assert _matches("name == G-JJ-001", {"name": "G-JJ-001"})


# --- evaluation: ordering -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("L < 500", True),
        ("L <= 300", True),
        ("L > 300", False),
        ("L >= 300", True),
        ("L < 300", False),
        ("L > 100", True),
    ],
)
def test_number_ordering_follows_operator(text: str, expected: bool) -> None:
    assert _matches(text, {"L": 300}) is expected


def test_date_ordering_compares_calendar_dates() -> None:
    values = {"date": "2026-10-06"}
    assert _matches("date < 2026-10-07", values)
    assert _matches("date >= 2026-01-31", values)
    assert not _matches("date > 2026-10-06", values)


def test_datetime_ordering_against_date_uses_midnight() -> None:
    values = {"when": "2026-10-06T09:00:00"}
    assert _matches("when > 2026-10-06", values, fields=MIXED_FIELDS)
    assert _matches("when < 2026-10-07", values, fields=MIXED_FIELDS)


def test_ordering_on_text_is_false() -> None:
    assert not _matches("contact < zzz", {"contact": "Ti/Au"})


def test_ordering_number_against_non_number_is_false() -> None:
    assert not _matches("L < abc", {"L": 300})


# --- evaluation: contains -------------------------------------------------------


def test_contains_on_link_list_checks_link_targets() -> None:
    values = {"devices": ["[[G-JJ-001]]", "[[G-SQ-001|squid]]"]}
    assert _matches("devices contains G-SQ-001", values)
    assert _matches("devices contains g-jj-001", values)
    assert not _matches("devices contains G-JJ-003", values)


def test_contains_on_declared_link_list_accepts_bare_names() -> None:
    values = {"devices": ["G-JJ-001", "G-SQ-001"]}
    assert _matches("devices contains g-sq-001", values, fields=COOLDOWN_FIELDS)


def test_contains_on_list_checks_items_exactly() -> None:
    values = {"wiring": ["L1=G-JJ-001/P1", "L2=G-JJ-001/P2"]}
    assert _matches('wiring contains "L1=G-JJ-001/P1"', values)
    assert not _matches("wiring contains L1", values)


def test_contains_on_text_checks_substring() -> None:
    assert _matches("contact contains Au", {"contact": "Ti/Au"})
    assert not _matches("contact contains au", {"contact": "Ti/Au"})


def test_contains_on_number_is_false() -> None:
    assert not _matches("L contains 5", {"L": 500})


def test_contains_with_variable_resolves_form_value() -> None:
    values = {"date_end": "", "devices": ["[[G-JJ-001]]"]}
    expr = parse_filter(
        "date_end is empty and devices contains $device", COOLDOWN_FIELDS
    )
    assert expr.matches(values, {"device": "G-JJ-001"})
    assert not expr.matches(values, {"device": "G-JJ-002"})
    assert not expr.matches(
        {**values, "date_end": "2026-10-30"}, {"device": "G-JJ-001"}
    )


# --- variables ------------------------------------------------------------------


def test_today_variable_uses_frozen_clock() -> None:
    assert _matches("date == $today", {"date": "2026-10-06"})
    assert _matches("date < $today", {"date": "2026-10-05"})


def test_today_variable_follows_clock_changes(frozen_clock: FrozenClock) -> None:
    frozen_clock.set(datetime(2027, 1, 2, 8, 0, tzinfo=ZoneInfo("Asia/Seoul")))
    assert _matches("date == $today", {"date": "2027-01-02"})


def test_today_variable_cannot_be_overridden() -> None:
    assert _matches("date == $today", {"date": "2026-10-06"}, {"today": "1999-01-01"})


def test_number_variable_compares_numerically() -> None:
    assert _matches("L < $max_L", {"L": 300}, {"max_L": 500})
    assert not _matches("L < $max_L", {"L": 600}, {"max_L": 500})


def test_missing_variable_is_empty() -> None:
    assert not _matches("device == $device", {"device": "G-JJ-001"})
    assert _matches("device != $device", {"device": "G-JJ-001"})


def test_list_variable_matches_any_item() -> None:
    assert _matches(
        "kind == $kinds", {"kind": "PCARS"}, {"kinds": ["IV-gate", "PCARS"]}
    )
    assert not _matches("kind == $kinds", {"kind": "Shapiro"}, {"kinds": ["IV-gate"]})


# --- empty values and the uncertainty marker ------------------------------------


EMPTY_VALUES: Final = (None, "", [], UNCERTAIN_MARKER, [UNCERTAIN_MARKER], ["", None])


@pytest.mark.parametrize("empty", EMPTY_VALUES)
def test_empty_value_is_true_only_for_is_empty_and_not_equal(empty: object) -> None:
    values = {"status": empty}
    assert _matches("status is empty", values)
    assert _matches("status != dead", values)
    assert not _matches("status is not empty", values)
    assert not _matches("status == dead", values)
    assert not _matches("status in [dead, bonded]", values)
    assert not _matches("status contains d", values)
    assert not _matches("status < 5", values)
    assert not _matches("status >= 2026-01-01", values)


def test_missing_key_is_empty() -> None:
    assert _matches("death_cause is empty", {"status": "dead"})
    assert _matches("death_cause != short", {"status": "dead"})


def test_marker_inside_list_is_skipped_by_contains() -> None:
    values = {"devices": [UNCERTAIN_MARKER, "[[G-JJ-001]]"]}
    assert _matches("devices contains G-JJ-001", values)
    assert _matches("devices is not empty", values)
    assert not _matches(f'devices contains "x{UNCERTAIN_MARKER}"', values)


def test_marker_with_surrounding_spaces_is_empty() -> None:
    assert _matches("status is empty", {"status": f" {UNCERTAIN_MARKER} "})


def test_zero_and_false_are_not_empty() -> None:
    assert _matches("L is not empty", {"L": 0})
    assert _matches("success is not empty", {"success": False})


def test_required_when_example_from_profiles() -> None:
    expr = parse_filter("status == dead", DEVICE_FIELDS)
    assert expr.matches({"status": "dead", "death_cause": ""})
    assert not expr.matches({"status": "bonded"})
    assert not expr.matches({})


def test_options_filter_includes_devices_without_status() -> None:
    expr = parse_filter("status != dead", DEVICE_FIELDS)
    assert expr.matches({"status": None})
    assert expr.matches({"status": UNCERTAIN_MARKER})
    assert not expr.matches({"status": "dead"})


# --- syntax errors --------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "code", "position"),
    [
        ("", "empty_expression", 0),
        ("   ", "empty_expression", 0),
        ('name == "abc', "unterminated_string", 8),
        ('name == "a\\nb"', "bad_escape", 10),
        ("(status == dead)", "unsupported_syntax", 0),
        ("status == dead or L < 5", "unsupported_syntax", 15),
        ("== dead", "expected_field", 0),
        ("1abc == dead", "expected_field", 0),
        ("status==dead", "expected_field", 0),
        ("status", "expected_operator", 6),
        ("status = dead", "expected_operator", 7),
        ("status is dead", "expected_operator", 10),
        ("status is not dead", "expected_operator", 14),
        ("status ==", "expected_value", 9),
        ("status == and L < 5", "expected_value", 10),
        ("status contains", "expected_value", 15),
        ("kind in IV-gate", "expected_list", 8),
        ("kind in [IV-gate, ]", "expected_value", 18),
        ("kind in []", "expected_value", 9),
        ("kind in [a b]", "unexpected_token", 11),
        ("kind in [a, b", "unclosed_list", 13),
        ("status == dead L < 5", "unexpected_token", 15),
        ("status == dead and", "expected_field", 18),
        ("status == dead and and", "expected_field", 19),
        ("device == $", "bad_variable", 10),
        ("device == $1x", "bad_variable", 10),
        ('status == ""', "empty_value_literal", 10),
        (f"status == {UNCERTAIN_MARKER}", "empty_value_literal", 10),
        ("status == dead]", "unexpected_token", 14),
        ("status == [dead]", "expected_value", 10),
    ],
)
def test_syntax_error_reports_code_and_position(
    text: str, code: str, position: int
) -> None:
    error = _error_of(text)
    assert (error.code, error.position) == (code, position)
    assert error.message
    assert str(position) in str(error)


def test_expression_over_limit_is_too_long() -> None:
    text = "name == " + "x" * (MAX_FILTER_CHARS - len("name == ") + 1)
    error = _error_of(text)
    assert (error.code, error.position) == ("too_long", MAX_FILTER_CHARS)


def test_expression_at_limit_parses() -> None:
    text = "name == " + "x" * (MAX_FILTER_CHARS - len("name == "))
    assert len(text) == MAX_FILTER_CHARS
    assert parse_filter(text).clauses


def test_filter_error_is_a_value_error() -> None:
    assert isinstance(_error_of("status"), ValueError)


# --- type errors against declared fields ----------------------------------------


@pytest.mark.parametrize(
    ("text", "code", "position"),
    [
        ("colour == red", "unknown_field", 0),
        ("fridge == BF1 and colour == red", "unknown_field", 18),
        ("devices == G-JJ-001", "operator_not_allowed", 8),
        ("wiring in [a]", "operator_not_allowed", 7),
        ("fridge < 5", "operator_not_allowed", 7),
        ("date_end contains 2026", "operator_not_allowed", 9),
        ("base_T contains 5", "operator_not_allowed", 7),
        ("base_T == cold", "value_type_mismatch", 10),
        ("base_T in [1, warm]", "value_type_mismatch", 14),
        ("date_start == 2026-13-01", "value_type_mismatch", 14),
        ("date_start < yesterday", "value_type_mismatch", 13),
        ("base_T < $today", "value_type_mismatch", 9),
    ],
)
def test_type_error_reports_code_and_position(
    text: str, code: str, position: int
) -> None:
    error = _error_of(text, COOLDOWN_FIELDS)
    assert (error.code, error.position) == (code, position)


def test_bool_field_rejects_non_bool_literal() -> None:
    error = _error_of("flag == yes", MIXED_FIELDS)
    assert error.code == "value_type_mismatch"


def test_link_field_rejects_contains() -> None:
    assert _error_of("stack contains x", DEVICE_FIELDS).code == "operator_not_allowed"


def test_enum_and_path_reject_contains_and_ordering() -> None:
    assert _error_of("status contains d", DEVICE_FIELDS).code == "operator_not_allowed"
    assert _error_of("raw_path < x", MIXED_FIELDS).code == "operator_not_allowed"


def test_declared_fields_accept_every_allowed_operator() -> None:
    parse_filter(
        "base_T < 4 and date_start >= $today and date_end is empty and "
        "devices contains $device and wiring contains L1 and fridge contains BF "
        "and fridge in [BF1, BF2] and name == CD-261024-01",
        COOLDOWN_FIELDS,
    )
    parse_filter(
        'flag == true and when > "2026-10-06 09:00" and raw_path == a/b.csv '
        "and tags is not empty",
        MIXED_FIELDS,
    )


def test_variables_are_not_type_checked_at_parse_time() -> None:
    parse_filter("base_T < $max_T and date_start == $start", COOLDOWN_FIELDS)


def test_name_is_always_a_known_text_field() -> None:
    parse_filter("name contains CD and name == CD-261024-01", COOLDOWN_FIELDS)


def test_unknown_field_type_name_is_programming_error() -> None:
    with pytest.raises(ValueError, match="unknown field type"):
        parse_filter("x == 1", {"x": "integer"})


def test_check_types_validates_programmatic_expression() -> None:
    clause = Clause(field="devices", op="<", operands=(LiteralValue("5"),))
    with pytest.raises(FilterError) as info:
        FilterExpr(clauses=(clause,)).check_types(COOLDOWN_FIELDS)
    assert info.value.code == "operator_not_allowed"


# --- every expression in the built-in profiles ----------------------------------


def _entity_fields(entity: Mapping[str, Any]) -> dict[str, str]:
    return {field["key"]: field["type"] for field in entity["fields"]}


def _builtin_expressions() -> Iterator[tuple[str, str, str, dict[str, str]]]:
    """Yield (profile id, location, expression, fields of the entity it filters)."""
    for profile_id in BUILTIN_IDS:
        data = yaml.safe_load((PROFILES_DIR / profile_id / "profile.yaml").read_text())
        entities = data["entities"]
        for type_name, entity in entities.items():
            for field in entity["fields"]:
                where = f"{type_name}.{field['key']}"
                if "required_when" in field:
                    own = _entity_fields(entity)
                    yield profile_id, where, field["required_when"], own
                if "options_filter" in field:
                    for target in field["link_to"]:
                        target_fields = _entity_fields(entities[target])
                        yield profile_id, where, field["options_filter"], target_fields
                if "default_query" in field:
                    query = field["default_query"]
                    target_fields = _entity_fields(entities[query["entity"]])
                    yield profile_id, where, query["where"], target_fields
        for action in data.get("quick_actions", []):
            if "target_filter" in action:
                target_fields = _entity_fields(entities[action["entity"]])
                yield profile_id, action["id"], action["target_filter"], target_fields
        for preset in data.get("query_presets", []):
            spec = preset.get("spec", {})
            if preset["kind"] == "table" and "where" in spec:
                target_fields = _entity_fields(entities[spec["entity"]])
                yield profile_id, preset["id"], spec["where"], target_fields


def _raw_filter_strings(node: object) -> Iterator[str]:
    filter_keys = {"required_when", "options_filter", "target_filter", "where"}
    if isinstance(node, Mapping):
        for key, value in node.items():
            if key in filter_keys and isinstance(value, str):
                yield value
            yield from _raw_filter_strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _raw_filter_strings(item)


def test_builtin_profile_filters_all_parse_against_their_entities() -> None:
    found = list(_builtin_expressions())
    raw_texts = [
        text
        for profile_id in BUILTIN_IDS
        for text in _raw_filter_strings(
            yaml.safe_load((PROFILES_DIR / profile_id / "profile.yaml").read_text())
        )
    ]
    assert raw_texts, "the built-in profiles declare filter expressions"
    assert sorted({text for *_, text, _ in found}) == sorted(set(raw_texts))
    for profile_id, location, text, fields in found:
        try:
            parse_filter(text, fields)
        except FilterError as error:  # pragma: no cover - failure path
            pytest.fail(f"{profile_id} {location}: {text!r}: {error}")
