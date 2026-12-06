"""Note file model: split, safe loading, values, line patcher (docs 02 2, 4, 10.2)."""

from __future__ import annotations

import hashlib
import json
import sys
import time
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import pytest

from backend.core import note_file
from backend.core.note_file import (
    BODY_SHA256_KEY,
    DELETE,
    GENERATED_BY_KEY,
    STAMP_KEYS,
    UNCERTAIN,
    FrontmatterPatchError,
    NoteEncodingError,
    NoteParts,
    PatchValue,
    PropertyValue,
    body_sha256,
    decode_note,
    fill_required,
    format_number,
    is_body_sha256,
    is_empty_value,
    join_note,
    normalize_body,
    parse_note,
    patch_frontmatter,
    split_note,
)
from backend.tests.note_corpus import (
    CORPUS,
    ERROR_CODES,
    CorpusNote,
    corpus_by_name,
    rendered_template_notes,
    sample_vault_notes,
)

LF_NOTE: Final = '---\ntype: measurement\nstatus: "raw"\nquality: ok\n---\n# Body\n'
LINEAR_TIME_LIMIT_S: Final = 0.5
# Keys the design writes in YAML plain style although the patcher writes strings
# quoted (03 5.3 `decision: pending`); a set-then-revert cannot restore their bytes.
PLAIN_STYLE_KEYS: Final[dict[object, tuple[str, ...]]] = {
    "ppt_link_candidate": ("decision",),
}


def _all_inputs() -> list[tuple[str, bytes]]:
    entries = [(f"corpus:{note.name}", note.data) for note in CORPUS]
    entries += [(f"vault:{name}", data) for name, data in sample_vault_notes()]
    return entries


def _decodable_texts() -> list[tuple[str, str]]:
    texts: list[tuple[str, str]] = []
    for name, data in _all_inputs():
        try:
            texts.append((name, data.decode("utf-8")))
        except UnicodeDecodeError:
            continue
    return texts


DECODABLE: Final = _decodable_texts()
OK_TEXTS: Final = [
    (name, text) for name, text in DECODABLE if parse_note(text).fm_state == "ok"
]


def _ids(entries: list[tuple[str, object]]) -> list[str]:
    return [name for name, _ in entries]


def _patchable_keys(text: str) -> list[str]:
    note = parse_note(text)
    return [
        prop.key
        for prop in note.properties
        if prop.issue not in ("nested", "multiline", "unquoted_wikilink")
        and prop.type != "unsupported"
    ]


def _key_line_span(lines: list[str], key: str) -> tuple[int, int]:
    """Line indices ``[start, end)`` of a top-level key and its indented lines."""
    prefix = f"{key}:"
    start = next(
        index
        for index, line in enumerate(lines)
        if unicodedata.normalize("NFC", line).startswith(prefix)
    )

    def continues(line: str) -> bool:
        return line.startswith((" ", "\t", "- ")) or line.rstrip("\n") == "-"

    end = start + 1
    scan = end
    while scan < len(lines):
        if continues(lines[scan]):
            scan += 1
            end = scan
        elif lines[scan].strip() == "":
            scan += 1
        else:
            break
    return start, end


# --- 2.1 split and safe loading ---------------------------------------------------


@pytest.mark.parametrize(("name", "data"), _all_inputs(), ids=_ids(_all_inputs()))
def test_split_join_any_input_byte_identical(name: str, data: bytes) -> None:
    try:
        text = decode_note(data)
    except NoteEncodingError:
        assert corpus_by_name(name.removeprefix("corpus:")).fm_error == "encoding"
        return
    assert join_note(split_note(text)).encode("utf-8") == data


def test_split_join_rendered_templates_byte_identical() -> None:
    notes = rendered_template_notes()
    assert notes, "no built-in templates were rendered"
    for name, data in notes:
        text = decode_note(data)
        assert join_note(split_note(text)) == text, name
        parsed = parse_note(text)
        assert parsed.fm_state == "ok", name
        same: dict[str, PatchValue] = {}
        for prop in parsed.properties:
            assert prop.issue is None or prop.issue == "uncertain", (name, prop.key)
            same[prop.key] = prop.value
        assert patch_frontmatter(text, same, types={}) == text, name


@pytest.mark.parametrize("note", CORPUS, ids=[note.name for note in CORPUS])
def test_parse_note_corpus_entry_reports_expected_state(note: CorpusNote) -> None:
    if note.fm_error == "encoding":
        with pytest.raises(NoteEncodingError) as caught:
            decode_note(note.data)
        assert caught.value.code == "encoding"
        return
    parsed = parse_note(decode_note(note.data))
    assert parsed.fm_state == note.fm_state
    assert parsed.fm_error == note.fm_error


def test_parse_note_corpus_covers_every_error_code() -> None:
    covered = {note.fm_error for note in CORPUS if note.fm_error}
    assert covered == set(ERROR_CODES)


@pytest.mark.parametrize(("name", "data"), sample_vault_notes())
def test_parse_note_seed_vault_note_is_valid_frontmatter(
    name: str, data: bytes
) -> None:
    parsed = parse_note(decode_note(data))
    assert parsed.fm_state == "ok", name
    assert parsed.note_type, name


def test_split_note_bom_and_fences_kept_in_parts() -> None:
    parts = split_note("\ufeff---  \r\ntype: note\r\n---\t\r\nBody\r\n")
    assert parts == NoteParts(
        bom="\ufeff",
        open_fence="---  \r\n",
        yaml_text="type: note\r\n",
        close_fence="---\t\r\n",
        body="Body\r\n",
    )


def test_split_note_first_line_blank_has_no_frontmatter() -> None:
    parts = split_note("\n---\ntype: note\n---\n")
    assert parts.yaml_text is None
    assert parts.open_fence == ""
    assert parts.body == "\n---\ntype: note\n---\n"


def test_split_note_empty_frontmatter_yaml_is_empty_string() -> None:
    parts = split_note("---\n---\nBody")
    assert parts.yaml_text == ""
    assert parts.body == "Body"


def test_split_note_body_horizontal_rule_stays_in_body() -> None:
    parts = split_note("---\na: 1\n---\nx\n---\ny\n")
    assert parts.yaml_text == "a: 1\n"
    assert parts.body == "x\n---\ny\n"


def test_split_note_close_fence_at_end_of_file_has_no_newline() -> None:
    parts = split_note("---\na: 1\n---")
    assert parts.close_fence == "---"
    assert parts.body == ""


def test_split_note_unterminated_fence_whole_text_is_body() -> None:
    parsed = parse_note("---\na: 1\n")
    assert parsed.parts.yaml_text is None
    assert parsed.body == "---\na: 1\n"
    assert parsed.fm_error == "unterminated_fence"


def test_decode_note_bom_kept_in_text() -> None:
    assert decode_note(b"\xef\xbb\xbfx") == "\ufeffx"


def test_parse_note_body_offset_points_after_close_fence() -> None:
    text = "\ufeff---\na: 1\n---\nBody"
    parsed = parse_note(text)
    assert text[parsed.body_offset :] == "Body"


# --- 2.2 reading values ------------------------------------------------------------


def _prop_by_key(text: str, key: str, types: Mapping[str, str] | None = None) -> dict:
    prop = parse_note(text, types=types).get(key)
    assert prop is not None, key
    return prop.to_dict()


@pytest.mark.parametrize(
    ("raw", "expected_type", "expected_value"),
    [
        ("0.50", "number", 0.5),
        ("1e-3", "number", 0.001),
        ("-3", "number", -3),
        ("0", "number", 0),
        ("007", "text", "007"),
        ("1_000", "text", "1_000"),
        ("0x1F", "text", "0x1F"),
        (".inf", "text", ".inf"),
        ("yes", "text", "yes"),
        ("9:30", "text", "9:30"),
        ("true", "bool", True),
        ("False", "bool", False),
        ("2026-10-06", "date", "2026-10-06"),
        ('"2026-10-06"', "date", "2026-10-06"),
        ("2026-02-30", "text", "2026-02-30"),
        ('"2026-10-06 09:30"', "text", "2026-10-06 09:30"),
        ('"[[S-001]]"', "link", "[[S-001]]"),
        ('"5"', "text", "5"),
        ('"true"', "text", "true"),
        ("plain words", "text", "plain words"),
    ],
)
def test_read_value_undeclared_key_inferred_from_raw(
    raw: str, expected_type: str, expected_value: object
) -> None:
    prop = _prop_by_key(f"---\nk: {raw}\n---\n", "k")
    assert (prop["type"], prop["value"], prop["declared"]) == (
        expected_type,
        expected_value,
        False,
    )
    assert type(prop["value"]) is type(expected_value)
    assert prop["raw"] == raw
    assert prop["issue"] is None


@pytest.mark.parametrize("digits", [400, 5000])
def test_read_integer_too_large_for_a_float_is_text(digits: int) -> None:
    raw = "9" * digits
    inferred = _prop_by_key(f"---\nweight: {raw}\n---\n", "weight")
    declared = _prop_by_key(
        f"---\nweight: {raw}\n---\n", "weight", types={"weight": "number"}
    )
    assert (inferred["type"], inferred["value"], inferred["issue"]) == (
        "text",
        raw,
        None,
    )
    assert (declared["type"], declared["value"], declared["issue"]) == (
        "text",
        raw,
        "type_mismatch",
    )


def test_read_largest_integer_a_float_holds_stays_a_number() -> None:
    largest = int(sys.float_info.max)
    prop = _prop_by_key(f"---\nweight: {largest}\n---\n", "weight")
    assert (prop["type"], prop["value"]) == ("number", largest)


@pytest.mark.parametrize(
    ("raw", "declared", "expected_type", "expected_value", "issue"),
    [
        ('"1.5"', "number", "number", 1.5, None),
        ("12", "number", "number", 12, None),
        ("007", "number", "number", 7, None),
        ("1_000", "number", "text", "1_000", "type_mismatch"),
        ("nan", "number", "text", "nan", "type_mismatch"),
        ("TRUE", "bool", "bool", True, None),
        ("yes", "bool", "text", "yes", "type_mismatch"),
        ("2026-10-06", "text", "text", "2026-10-06", None),
        ("2026-13-01", "date", "text", "2026-13-01", "type_mismatch"),
        ('"2026-10-06 09:30"', "datetime", "datetime", "2026-10-06T09:30:00", None),
        ("2026-10-06T09:30:15", "datetime", "datetime", "2026-10-06T09:30:15", None),
        ('"[[S-001]]"', "link", "link", "[[S-001]]", None),
        ('"S-001"', "link", "text", "S-001", "type_mismatch"),
        ("12", "text", "text", "12", None),
        ("raw", "enum", "enum", "raw", None),
        ('"raman/a.csv"', "path", "path", "raman/a.csv", None),
    ],
)
def test_read_value_declared_type_decides(
    raw: str,
    declared: str,
    expected_type: str,
    expected_value: object,
    issue: str | None,
) -> None:
    prop = _prop_by_key(f"---\nk: {raw}\n---\n", "k", {"k": declared})
    assert (prop["type"], prop["value"], prop["issue"]) == (
        expected_type,
        expected_value,
        issue,
    )
    assert type(prop["value"]) is type(expected_value)
    assert prop["declared"] is True


def test_read_value_declared_lists_read_items() -> None:
    text = '---\nlinks:\n  - "[[A]]"\n  - "[[B]]"\nwords: [a, 1]\nbad:\n  - "x"\n---\n'
    types = {"links": "link_list", "words": "list", "bad": "link_list"}
    assert _prop_by_key(text, "links", types)["value"] == ["[[A]]", "[[B]]"]
    assert _prop_by_key(text, "links", types)["type"] == "link_list"
    words = _prop_by_key(text, "words", types)
    assert (words["type"], words["value"]) == ("list", ["a", "1"])
    bad = _prop_by_key(text, "bad", types)
    assert (bad["type"], bad["issue"]) == ("list", "type_mismatch")


def test_read_value_undeclared_list_of_quoted_links_is_link_list() -> None:
    text = '---\nl:\n  - "[[A]]"\n  - "[[B]]"\nm: [x, "[[A]]"]\n---\n'
    assert _prop_by_key(text, "l")["type"] == "link_list"
    assert _prop_by_key(text, "m")["type"] == "list"


@pytest.mark.parametrize(
    ("raw", "expected_value"),
    [("", None), ("~", None), ("null", None), ('""', ""), ("[]", [])],
)
def test_read_value_empty_forms_are_empty(raw: str, expected_value: object) -> None:
    prop = _prop_by_key(f"---\nk: {raw}\n---\n", "k", {"k": "number"})
    assert prop["value"] == expected_value
    assert prop["issue"] is None
    assert is_empty_value(prop["value"])


def test_read_value_uncertain_marker_marked_uncertain() -> None:
    note = decode_note(corpus_by_name("uncertain_marker").data)
    types = {"sample": "link", "measurements": "link_list", "raw": "path"}
    for key in ("sample", "measurements", "raw"):
        prop = _prop_by_key(note, key, types)
        assert prop["issue"] == "uncertain", key
        assert prop["type"] == types[key]
        assert is_empty_value(prop["value"])


def test_read_value_unquoted_wikilink_is_unsupported() -> None:
    note = decode_note(corpus_by_name("unquoted_wikilink").data)
    parsed = parse_note(note)
    assert parsed.fm_state == "ok"
    for key in ("sample", "samples"):
        prop = _prop_by_key(note, key, {"sample": "link"})
        assert (prop["type"], prop["issue"]) == ("unsupported", "unquoted_wikilink")
    assert _prop_by_key(note, "status")["value"] == "raw"


def test_read_value_nested_value_marks_only_that_property() -> None:
    note = decode_note(corpus_by_name("nested_mapping").data)
    assert _prop_by_key(note, "meta")["issue"] == "nested"
    assert _prop_by_key(note, "list_of_maps")["issue"] == "nested"
    assert _prop_by_key(note, "status")["issue"] is None


def test_read_value_multiline_scalars_marked_multiline() -> None:
    note = decode_note(corpus_by_name("multiline_scalars").data)
    for key in ("title", "quote", "folded"):
        assert _prop_by_key(note, key)["issue"] == "multiline", key
    assert _prop_by_key(note, "title")["value"] == "a long folded title"


def test_read_value_strings_returned_nfc_raw_untouched() -> None:
    nfd_value = unicodedata.normalize("NFD", "한글")
    prop = _prop_by_key(f'---\n제목: "{nfd_value}"\n---\n', "제목")
    assert prop["value"] == "한글"
    assert prop["raw"] == f'"{nfd_value}"'


def test_read_value_properties_follow_file_key_order() -> None:
    parsed = parse_note("---\nz: 1\na: 2\nm: 3\n---\n")
    assert [prop.key for prop in parsed.properties] == ["z", "a", "m"]
    assert parsed.values() == {"z": 1, "a": 2, "m": 3}


def test_parse_note_with_types_rereads_values() -> None:
    parsed = parse_note('---\ntype: run\nIc: "1.5"\n---\n')
    assert parsed.note_type == "run"
    assert parsed.get("Ic") is not None and parsed.get("Ic").value == "1.5"
    retyped = parsed.with_types({"Ic": "number"})
    assert retyped.get("Ic") is not None and retyped.get("Ic").value == 1.5


def test_property_to_dict_matches_api_shape() -> None:
    prop = _prop_by_key(
        '---\nsample: "[[S-261006-01]]"\n---\n', "sample", {"sample": "link"}
    )
    assert prop == {
        "key": "sample",
        "type": "link",
        "value": "[[S-261006-01]]",
        "raw": '"[[S-261006-01]]"',
        "declared": True,
        "issue": None,
    }


# --- 2.3 line patcher ----------------------------------------------------------------


@pytest.mark.parametrize(("name", "text"), OK_TEXTS, ids=_ids(OK_TEXTS))
def test_patch_empty_or_same_value_returns_input(name: str, text: str) -> None:
    assert patch_frontmatter(text, {}, types={}) == text
    parsed = parse_note(text)
    same: dict[str, PatchValue] = {}
    for key in _patchable_keys(text):
        prop = parsed.get(key)
        assert prop is not None
        same[key] = prop.value
    assert patch_frontmatter(text, same, types={}) == text, name


@pytest.mark.parametrize(("name", "text"), OK_TEXTS, ids=_ids(OK_TEXTS))
def test_patch_one_key_changes_only_its_lines(name: str, text: str) -> None:
    original = text.splitlines(keepends=True)
    for key in _patchable_keys(text):
        if "\r" in text or "\n" not in text:
            continue  # span helper below works on LF text
        start, end = _key_line_span(original, key)
        for new_value in ("patched value", ["a", "b"], None):
            try:
                patched = patch_frontmatter(text, {key: new_value}, types={})
            except FrontmatterPatchError as refused:
                assert refused.code == "comment_between_key_and_value", (name, key)
                continue
            lines = patched.splitlines(keepends=True)
            tail = len(original) - end
            assert lines[:start] == original[:start], (name, key)
            assert lines[len(lines) - tail :] == original[end:], (name, key)
            assert parse_note(patched).get(key) is not None


def test_patch_one_key_crlf_note_keeps_other_lines() -> None:
    text = decode_note(corpus_by_name("crlf").data)
    patched = patch_frontmatter(text, {"meas_id": "Raman-261006-02"}, types={})
    assert patched == text.replace("261006-01", "261006-02")


CANONICAL_NOTE: Final = (
    "---\n"
    "type: measurement\n"
    'sample: "[[S-261006-01]]"\n'
    'date: "2026-10-06"\n'
    "peak: 2689.1244823322286\n"
    "tiny: 1.0e-10\n"
    "big: 6.02e+23\n"
    "count: 3\n"
    "flag: true\n"
    "empty:\n"
    "tags: []\n"
    "authors:\n"
    '  - "Hana Seo"\n'
    '  - "서지우"\n'
    'quality: ""\n'
    "---\n"
    "# Body\n"
)
CANONICAL_TYPES: Final = {
    "sample": "link",
    "date": "date",
    "peak": "number",
    "tiny": "number",
    "big": "number",
    "count": "number",
    "flag": "bool",
    "tags": "list",
    "authors": "list",
    "quality": "enum",
}
OTHER_VALUES: Final[tuple[PatchValue, ...]] = ("other", None, ["x"], [])


@pytest.mark.parametrize("key", list(CANONICAL_TYPES) + ["empty"])
def test_patch_set_then_revert_restores_bytes(key: str) -> None:
    original = parse_note(CANONICAL_NOTE, types=CANONICAL_TYPES).get(key)
    assert original is not None
    for other in OTHER_VALUES:
        changed = patch_frontmatter(CANONICAL_NOTE, {key: other}, types={})
        assert changed != CANONICAL_NOTE or original.value == other, (key, other)
        reverted = patch_frontmatter(
            changed, {key: original.value}, types=CANONICAL_TYPES
        )
        assert reverted == CANONICAL_NOTE, (key, other)


@pytest.mark.parametrize(("name", "data"), sample_vault_notes())
def test_patch_set_then_revert_seed_note_restores_bytes(name: str, data: bytes) -> None:
    text = decode_note(data)
    parsed = parse_note(text)
    type_prop = parsed.get("type")
    plain_keys = PLAIN_STYLE_KEYS.get(type_prop.value if type_prop else None, ())
    for prop in parsed.properties:
        if prop.issue is not None or prop.key == "type" or prop.key in plain_keys:
            continue
        changed = patch_frontmatter(text, {prop.key: "changed"}, types={})
        reverted = patch_frontmatter(changed, {prop.key: prop.value}, types={})
        assert reverted == text, (name, prop.key)


@pytest.mark.parametrize(
    ("value", "expected_line"),
    [
        ("text: with colon", 'k: "text: with colon"'),
        ('say "hi"', 'k: "say \\"hi\\""'),
        ("한글 ⟦?⟧", 'k: "한글 ⟦?⟧"'),
        ("[[S-001]]", 'k: "[[S-001]]"'),
        (True, "k: true"),
        (False, "k: false"),
        (None, "k:"),
        (42, "k: 42"),
        (0.5, "k: 0.5"),
        (1e-10, "k: 1.0e-10"),
        (6.02e23, "k: 6.02e+23"),
        (1e16, "k: 1.0e+16"),
        ([], "k: []"),
        (["a", "[[B]]"], 'k:\n  - "a"\n  - "[[B]]"'),
    ],
)
def test_patch_new_value_written_in_template_format(
    value: PatchValue, expected_line: str
) -> None:
    patched = patch_frontmatter("---\nk: old\n---\n", {"k": value}, types={})
    assert patched == f"---\n{expected_line}\n---\n"
    prop = parse_note(patched).get("k")
    assert prop is not None
    if value is not None and not isinstance(value, list | bool):
        assert prop.value == value


@pytest.mark.parametrize("value", [10**400, -(10**5000)], ids=["e400", "e5000"])
def test_patch_integer_too_large_for_a_float_is_invalid_value(value: int) -> None:
    with pytest.raises(FrontmatterPatchError) as caught:
        patch_frontmatter("---\nweight: 1\n---\n", {"weight": value}, types={})
    assert (caught.value.code, caught.value.key) == ("invalid_value", "weight")


def test_format_number_fills_mantissa_dot_and_exponent_sign() -> None:
    assert format_number(1e-10) == "1.0e-10"
    assert format_number(1.5e-07) == "1.5e-07"
    assert format_number(7) == "7"
    assert format_number(2.0) == "2.0"


def test_patch_scalar_keeps_trailing_comment() -> None:
    text = "---\nstatus: raw  # set by analyzer\nquality: ok\n---\n"
    patched = patch_frontmatter(text, {"status": "processed"}, types={})
    assert patched == '---\nstatus: "processed"  # set by analyzer\nquality: ok\n---\n'


def test_patch_empty_value_with_comment_inserts_after_colon() -> None:
    text = "---\npeak:  # plugin output\n---\n"
    patched = patch_frontmatter(text, {"peak": 1.5}, types={"peak": "number"})
    assert patched == "---\npeak: 1.5  # plugin output\n---\n"


def test_patch_list_replaces_key_line_range_and_drops_item_comments() -> None:
    text = decode_note(corpus_by_name("block_list_with_comments").data)
    patched = patch_frontmatter(text, {"measurements": ["[[C]]"]}, types={})
    assert patched == (
        '---\nmeasurements:\n  - "[[C]]"\n# after list\nstatus: raw\n---\n'
    )


def test_patch_list_with_comment_before_first_item_refused() -> None:
    text = '---\nmeasurements:\n  # first\n  - "[[A]]"\n---\n'
    with pytest.raises(FrontmatterPatchError) as caught:
        patch_frontmatter(text, {"measurements": ["[[C]]"]}, types={})
    assert caught.value.code == "comment_between_key_and_value"


def test_patch_scalar_to_list_and_back() -> None:
    text = "---\na: x\nb: y\n---\n"
    as_list = patch_frontmatter(text, {"a": ["p", "q"]}, types={})
    assert as_list == '---\na:\n  - "p"\n  - "q"\nb: y\n---\n'
    back = patch_frontmatter(as_list, {"a": "x"}, types={})
    assert back == '---\na: "x"\nb: y\n---\n'


def test_patch_column_zero_list_replaced_whole() -> None:
    text = "---\ntags:\n- x\n- y\nstatus: raw\n---\n"
    patched = patch_frontmatter(text, {"tags": ["z"]}, types={})
    assert patched == '---\ntags:\n  - "z"\nstatus: raw\n---\n'


def test_patch_add_keys_before_close_fence_in_request_order() -> None:
    text = "---\ntype: note\n# trailing comment\n---\nBody\n"
    patched = patch_frontmatter(text, {"zeta": 1, "alpha": "a"}, types={})
    assert patched == (
        '---\ntype: note\n# trailing comment\nzeta: 1\nalpha: "a"\n---\nBody\n'
    )


def test_patch_add_key_crlf_frontmatter_uses_crlf() -> None:
    text = "---\r\ntype: note\r\n---\r\n"
    patched = patch_frontmatter(text, {"status": "raw"}, types={})
    assert patched == '---\r\ntype: note\r\nstatus: "raw"\r\n---\r\n'


def test_patch_add_key_to_empty_frontmatter() -> None:
    assert patch_frontmatter("---\n---\nB", {"a": 1}, types={}) == "---\na: 1\n---\nB"


def test_patch_delete_key_removes_only_its_lines() -> None:
    text = '---\na: 1  # c\nlist:\n  - "x"\n  - "y"\nb: 2\n---\n'
    assert patch_frontmatter(text, {"list": DELETE}, types={}) == (
        "---\na: 1  # c\nb: 2\n---\n"
    )
    assert patch_frontmatter(text, {"a": DELETE}, types={}) == (
        '---\nlist:\n  - "x"\n  - "y"\nb: 2\n---\n'
    )


def test_patch_delete_missing_key_returns_input() -> None:
    assert patch_frontmatter(LF_NOTE, {"nope": DELETE}, types={}) == LF_NOTE


def test_patch_no_frontmatter_creates_block_after_bom() -> None:
    text = "\ufeff# Title\nBody\n"
    patched = patch_frontmatter(text, {"type": "note"}, types={})
    assert patched == '\ufeff---\ntype: "note"\n---\n# Title\nBody\n'


def test_patch_no_frontmatter_all_crlf_body_uses_crlf() -> None:
    patched = patch_frontmatter("# T\r\nB\r\n", {"a": 1}, types={})
    assert patched == "---\r\na: 1\r\n---\r\n# T\r\nB\r\n"


def test_patch_no_frontmatter_mixed_body_uses_lf() -> None:
    patched = patch_frontmatter("# T\r\nB\n", {"a": 1}, types={})
    assert patched == "---\na: 1\n---\n# T\r\nB\n"


def test_patch_no_frontmatter_empty_file() -> None:
    assert patch_frontmatter("", {"a": True}, types={}) == "---\na: true\n---\n"


def test_patch_unquoted_wikilink_single_line_can_be_replaced() -> None:
    text = decode_note(corpus_by_name("unquoted_wikilink").data)
    patched = patch_frontmatter(text, {"sample": "[[S-001]]"}, types={"sample": "link"})
    assert 'sample: "[[S-001]]"  # unquoted\n' in patched
    deleted = patch_frontmatter(text, {"sample": DELETE}, types={})
    assert "sample:" not in deleted.split("samples:")[0]


def test_patch_value_on_next_line_replaced_in_place() -> None:
    text = decode_note(corpus_by_name("value_on_next_line").data)
    patched = patch_frontmatter(text, {"key": "new"}, types={})
    assert patched == '---\nkey: "new"\nother: x\n---\n'


def test_patch_nfc_key_matches_nfd_spelling_in_file() -> None:
    text = decode_note(corpus_by_name("nfd_text").data)
    patched = patch_frontmatter(text, {"제목": "새 제목"}, types={})
    assert patched.count("---") == 2
    assert parse_note(patched).get("제목") is not None
    assert parse_note(patched).get("제목").value == "새 제목"
    assert len(parse_note(patched).properties) == 1


def test_patch_uncertain_marker_allowed_for_any_type() -> None:
    patched = patch_frontmatter(
        LF_NOTE, {"quality": UNCERTAIN, "n": UNCERTAIN}, types={"n": "number"}
    )
    assert 'quality: "⟦?⟧"' in patched
    assert 'n: "⟦?⟧"' in patched


REFUSALS: Final[list[tuple[str, str, dict[str, PatchValue], dict[str, str]]]] = [
    ("error_yaml_syntax", "yaml_syntax", {"a": 1}, {}),
    ("error_unterminated_fence", "unterminated_fence", {"a": 1}, {}),
    ("error_duplicate_key", "duplicate_key", {"note": "y"}, {}),
    ("error_anchor_alias", "alias_or_tag", {"base": "y"}, {}),
    ("error_top_level_list", "not_block_mapping", {"a": 1}, {}),
    ("multiline_scalars", "target_multiline", {"title": "x"}, {}),
    ("multiline_scalars", "target_multiline", {"folded": DELETE}, {}),
    ("block_scalar_contains_fence", "target_multiline", {"summary": "x"}, {}),
    ("nested_mapping", "target_nested", {"meta": "x"}, {}),
    ("nested_mapping", "target_nested", {"list_of_maps": ["x"]}, {}),
    ("unquoted_wikilink", "target_nested", {"samples": ["[[S-002]]"]}, {}),
    (
        "comment_between_key_and_value",
        "comment_between_key_and_value",
        {"list": []},
        {},
    ),
    ("lf", "invalid_key", {"": "x"}, {}),
    ("lf", "invalid_key", {"has space": "x"}, {}),
    ("lf", "invalid_key", {"a:b": "x"}, {}),
    ("lf", "invalid_key", {"-dash": "x"}, {}),
    ("lf", "invalid_key", {"?q": "x"}, {}),
    ("lf", "invalid_key", {"#c": "x"}, {}),
    ("lf", "invalid_key", {"k" * 101: "x"}, {}),
    ("lf", "invalid_value", {"meas_id": "two\nlines"}, {}),
    ("lf", "invalid_value", {"meas_id": float("nan")}, {}),
    ("lf", "invalid_value", {"meas_id": float("inf")}, {}),
    ("lf", "invalid_value", {"meas_id": {"a": 1}}, {}),  # type: ignore[dict-item]
    ("lf", "invalid_value", {"meas_id": [["nested"]]}, {}),  # type: ignore[list-item]
    ("lf", "invalid_value", {"meas_id": 5}, {"meas_id": "text"}),
    ("lf", "invalid_value", {"n": "5"}, {"n": "number"}),
    ("lf", "invalid_value", {"n": True}, {"n": "number"}),
    ("lf", "invalid_value", {"b": 1}, {"b": "bool"}),
    ("lf", "invalid_value", {"l": "x"}, {"l": "link_list"}),
    ("lf", "invalid_value", {"l": [1]}, {"l": "list"}),
    ("lf", "invalid_value", {"meas_id": "bad\x7f"}, {}),
]


@pytest.mark.parametrize(
    ("entry", "code", "changes", "types"),
    REFUSALS,
    ids=[
        f"{code}-{entry}-{index}" for index, (entry, code, _, _) in enumerate(REFUSALS)
    ],
)
def test_patch_refusal_writes_nothing(
    tmp_path: Path,
    entry: str,
    code: str,
    changes: dict[str, PatchValue],
    types: dict[str, str],
) -> None:
    data = corpus_by_name(entry).data
    note_path = tmp_path / "note.md"
    note_path.write_bytes(data)
    text = decode_note(note_path.read_bytes())
    with pytest.raises(FrontmatterPatchError) as caught:
        note_path.write_bytes(
            patch_frontmatter(text, changes, types=types).encode("utf-8")
        )
    assert caught.value.code == code
    assert note_path.read_bytes() == data


def test_patch_wrong_output_refused_by_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(note_file, "_format_scalar", lambda value: '"wrong"')
    with pytest.raises(FrontmatterPatchError) as caught:
        patch_frontmatter(LF_NOTE, {"status": "processed"}, types={})
    assert caught.value.code == "verification_failed"


def test_patch_refusal_table_covers_every_code() -> None:
    codes = {code for _, code, _, _ in REFUSALS}
    assert {
        "target_multiline",
        "target_nested",
        "comment_between_key_and_value",
        "invalid_key",
        "invalid_value",
    } <= codes


# --- 4 body normalisation and stamp ------------------------------------------------


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("", ""),
        ("\n\n  \n", ""),
        ("a\r\nb\rc\n", "a\nb\nc\n"),
        ("line  \t\nnext\t\n", "line\nnext\n"),
        ("\n\n# Title\n\n\nText", "# Title\n\n\nText\n"),
        ("text\n\n\n", "text\n"),
        (unicodedata.normalize("NFD", "한글"), "한글\n"),
        ("  indented\n", "  indented\n"),
    ],
)
def test_normalize_body_rules_applied(body: str, expected: str) -> None:
    assert normalize_body(body) == expected


def test_normalize_body_long_blank_run_is_linear() -> None:
    body = "x" + " " * 200_000 + "b\n"
    started = time.perf_counter()
    normalized = normalize_body(body)
    elapsed = time.perf_counter() - started
    assert normalized == body
    assert elapsed < LINEAR_TIME_LIMIT_S
    assert normalize_body("a \t\nb  \n  \n") == "a\nb\n"


def test_body_sha256_ignores_line_endings_and_final_newline() -> None:
    lf = "# T\n\nBody text\n"
    assert body_sha256(lf) == body_sha256("# T\r\n\r\nBody text")
    assert body_sha256(lf) == body_sha256(lf + "\n\n")
    assert body_sha256(lf) == hashlib.sha256(lf.encode("utf-8")).hexdigest()
    assert body_sha256(lf) != body_sha256("# T\n\nBody text changed\n")


def test_body_sha256_seed_import_notes_match_their_stamp() -> None:
    checked = 0
    for name, data in sample_vault_notes():
        parsed = parse_note(decode_note(data))
        stamp = parsed.get(BODY_SHA256_KEY)
        if stamp is None:
            continue
        assert parsed.get(GENERATED_BY_KEY) is not None, name
        assert stamp.value == body_sha256(parsed.body), name
        checked += 1
    assert checked >= 2


def test_is_body_sha256_accepts_only_64_lowercase_hex() -> None:
    assert is_body_sha256("a" * 64)
    assert not is_body_sha256("A" * 64)
    assert not is_body_sha256("a" * 63)
    assert not is_body_sha256(None)
    assert STAMP_KEYS == (GENERATED_BY_KEY, BODY_SHA256_KEY)


# --- 10.2 required fields and the marker -------------------------------------------


def test_fill_required_empty_values_get_marker_and_keys_returned() -> None:
    text = (
        '---\ntype: measurement\nmeas_id: "M-1"\nsample: ""\nraw_path:\n'
        "measurements: []\nstatus: raw\n---\nBody\n"
    )
    filled, keys = fill_required(
        text,
        ["meas_id", "sample", "raw_path", "measurements", "date"],
        list_keys=["measurements"],
    )
    assert keys == ("sample", "raw_path", "measurements", "date")
    assert filled == (
        '---\ntype: measurement\nmeas_id: "M-1"\nsample: "⟦?⟧"\nraw_path: "⟦?⟧"\n'
        'measurements:\n  - "⟦?⟧"\nstatus: raw\ndate: "⟦?⟧"\n---\nBody\n'
    )


def test_fill_required_already_filled_text_unchanged() -> None:
    text = "---\ntype: run\ncooldown:\nruns: []\n---\n"
    once, keys = fill_required(text, ["cooldown", "runs"], list_keys=["runs"])
    twice, keys_again = fill_required(once, ["cooldown", "runs"], list_keys=["runs"])
    assert twice == once
    assert keys_again == keys == ("cooldown", "runs")


def test_fill_required_link_marker_not_wrapped_in_brackets() -> None:
    filled, _ = fill_required('---\ntype: run\ndevice: ""\n---\n', ["device"])
    assert 'device: "⟦?⟧"' in filled
    assert "[[" not in filled


def test_fill_required_nothing_empty_returns_input() -> None:
    assert fill_required(LF_NOTE, ["type", "status"]) == (LF_NOTE, ())


def test_fill_required_does_not_touch_unsupported_values() -> None:
    text = decode_note(corpus_by_name("unquoted_wikilink").data)
    assert fill_required(text, ["sample"]) == (text, ())


def test_fill_required_rendered_template_with_empty_data_fills_marker() -> None:
    rendered = dict(rendered_template_notes())
    name = "profiles/evidence-lab/templates/measurement.knap.md[empty]"
    text = decode_note(rendered[name])
    required = ["meas_id", "technique", "sample", "date", "raw_path", "status"]
    filled, keys = fill_required(text, required)
    assert keys == tuple(required)
    values = parse_note(filled).values()
    assert all(values[key] == UNCERTAIN for key in required)
    assert split_note(filled).body == split_note(text).body


def test_is_empty_value_matches_profile_rules() -> None:
    empties: list[PropertyValue] = [None, "", [], UNCERTAIN, [UNCERTAIN], ["", None]]
    for value in empties:
        assert is_empty_value(value), value
    for value in ["x", 0, False, ["x"], 0.0]:
        assert not is_empty_value(value), value


def test_uncertain_marker_code_points() -> None:
    assert [hex(ord(char)) for char in UNCERTAIN] == ["0x27e6", "0x3f", "0x27e7"]
    assert json.dumps(UNCERTAIN, ensure_ascii=False) == '"⟦?⟧"'
