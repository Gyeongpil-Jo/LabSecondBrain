"""The core templates of ``backend/core_templates`` (docs 03 2.1, 4.5, 5.3, 5.6, 6.3,
7.5; 01 2.3).

Every template is rendered with the real knap CLI (D-28). The examples printed in
the design come out byte for byte (after the stamp ``VaultWriter`` adds to the
four machine-owned types), and the PPT templates produce exactly the text of the
pure builders in ``ppt_format`` so that ``parse(render(x)) == x``.
"""

from __future__ import annotations

import dataclasses
import itertools
import re
from pathlib import Path
from typing import Final

import pytest

from backend.core.knap_runner import (
    CORE_TEMPLATES_DIR,
    KNAP_BIN,
    JsonValue,
    KnapRunner,
    check_rendered,
    core_template_path,
)
from backend.core.note_file import UNCERTAIN, fill_required, parse_note
from backend.core.ppt_format import (
    CANDIDATE_KEYS,
    CANDIDATE_TYPE,
    IMPORT_NOTE_KEYS,
    IMPORT_NOTE_TYPE,
    KNOWLEDGE_NOTE_KEYS,
    KNOWLEDGE_NOTE_TYPE,
    ImportNote,
    KnowledgeEntry,
    SlideSection,
    build_import_note,
    build_knowledge_note,
    candidate_values,
    candidate_variables,
    import_note_values,
    import_note_variables,
    knowledge_note_values,
    knowledge_note_variables,
    parse_import_note,
    parse_knowledge_note,
    read_candidate,
    serialise_candidate,
)
from backend.core.profile_rules import RESERVED_TYPES
from backend.tests.test_ppt_format import (
    DECK,
    EXAMPLE_CANDIDATE,
    EXAMPLE_IMPORT_NOTE,
    EXAMPLE_KNOWLEDGE_NOTE,
    example_candidate,
    example_import_note,
    example_knowledge_note,
    many_slide_note,
    rich_knowledge_note,
    slide_hash_of,
    stamp,
    tricky_import_note,
    with_body_hash,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PROFILES_DIR: Final = REPO_ROOT / "profiles"
TEMPLATE_GLOB: Final = "*.knap.md"
CORE_TEMPLATE_FILES: Final = sorted(CORE_TEMPLATES_DIR.glob(TEMPLATE_GLOB))
NOW_DATE_FILTER: Final = re.compile(r"""["']now["']\s*\|\s*date\b""")
MANY_SLIDES: Final = 101

WEEKLY_AUDIT_TYPE: Final = "weekly_audit"
WEB_CLIP_TYPE: Final = "web_clip"
AUDIT_COUNT_KEYS: Final = (
    "pending_analysis",
    "quality_check",
    "pending_candidates",
    "lineage_warnings",
    "broken_links",
    "data_path_issues",
    "orphans",
    "profile_issues",
)
WEEKLY_AUDIT_KEYS: Final = ("date", "profile", *AUDIT_COUNT_KEYS)
WEB_CLIP_KEYS: Final = (
    "title",
    "url",
    "authors",
    "published",
    "site",
    "clipped",
    "generated_by",
)

EXAMPLE_WEEKLY_AUDIT: Final = """---
type: weekly_audit
date: "2026-12-07"
profile: "computational-sim"
pending_analysis: 3
quality_check: 1
pending_candidates: 7
lineage_warnings: 2
broken_links: 4
data_path_issues: 1
orphans: 5
profile_issues: 1
generated_by: "worker:vault_auditor"
body_sha256: "<body sha256>"
---
# 주간 점검 2026-12-07

## 분석 대기 (3)

- [[SIM-261112-02]] · Simulation run · `apoe-fh/ff14sb_clust5_4.csv`
"""

EXAMPLE_WEB_CLIP: Final = """---
type: web_clip
title: "Josephson Junction Critical Current in Graphene"
url: "https://example.org/notes/jj-graphene"
authors:
  - "Minsu Kim"
published: "2024-03-15"
site: "Example Lab Notes"
clipped: "2026-12-06"
generated_by: "worker:web_clipper"
---
# Josephson Junction Critical Current in Graphene
"""


@pytest.fixture(scope="module")
def runner() -> KnapRunner:
    return KnapRunner([str(KNAP_BIN)])


def render(runner: KnapRunner, note_type: str, variables: dict[str, JsonValue]) -> str:
    return runner.render(core_template_path(note_type), variables).output


def template_id(path: Path) -> str:
    return path.name


def example_audit_variables() -> dict[str, JsonValue]:
    counts: dict[str, JsonValue] = dict(
        zip(AUDIT_COUNT_KEYS, (3, 1, 7, 2, 4, 1, 5, 1), strict=True)
    )
    section: dict[str, JsonValue] = {
        "title": "분석 대기",
        "count": 3,
        "items": ["[[SIM-261112-02]] · Simulation run · `apoe-fh/ff14sb_clust5_4.csv`"],
        "more": 0,
    }
    return {
        "date": "2026-12-07",
        "profile": "computational-sim",
        **counts,
        "sections": [section],
    }


def example_clip_variables() -> dict[str, JsonValue]:
    return {
        "title": "Josephson Junction Critical Current in Graphene",
        "url": "https://example.org/notes/jj-graphene",
        "authors": ["Minsu Kim"],
        "published": "2024-03-15",
        "site": "Example Lab Notes",
        "clipped": "2026-12-06",
        "clip_markdown": "",
    }


# --- the folder and the lookup --------------------------------------------------------


def test_core_template_exists_for_every_reserved_type() -> None:
    assert {path.name for path in CORE_TEMPLATE_FILES} == {
        f"{note_type}.knap.md" for note_type in RESERVED_TYPES
    }


def test_core_template_path_reserved_type_points_into_core_templates() -> None:
    for note_type in RESERVED_TYPES:
        path = core_template_path(note_type)
        assert path == REPO_ROOT / "backend" / "core_templates" / f"{note_type}.knap.md"
        assert path.is_file()


def test_core_template_path_profile_type_raises_value_error() -> None:
    with pytest.raises(ValueError):
        core_template_path("measurement")
    with pytest.raises(ValueError):
        core_template_path("../profiles/x")


@pytest.mark.parametrize("template", CORE_TEMPLATE_FILES, ids=template_id)
def test_core_templates_pass_knap_validate(runner: KnapRunner, template: Path) -> None:
    assert runner.validate(template) == []


@pytest.mark.parametrize(
    "template",
    [*CORE_TEMPLATE_FILES, *sorted(PROFILES_DIR.glob(f"*/templates/{TEMPLATE_GLOB}"))],
    ids=template_id,
)
def test_templates_do_not_use_now_filter(template: Path) -> None:
    assert NOW_DATE_FILTER.search(template.read_text(encoding="utf-8")) is None


@pytest.mark.parametrize("template", CORE_TEMPLATE_FILES, ids=template_id)
def test_core_template_with_empty_data_renders_flat_frontmatter(
    runner: KnapRunner, template: Path
) -> None:
    note = parse_note(runner.render(template, {}).output)
    assert note.fm_state == "ok"
    assert note.note_type == template.name.removesuffix(".knap.md")


# --- ppt_import (03 4.5) --------------------------------------------------------------


def test_import_template_example_is_produced_byte_for_byte(runner: KnapRunner) -> None:
    note = example_import_note()
    rendered = render(runner, IMPORT_NOTE_TYPE, import_note_variables(note))
    assert stamp(rendered, "worker:ppt_watcher") == with_body_hash(EXAMPLE_IMPORT_NOTE)


def test_import_template_matches_builder_and_parser(runner: KnapRunner) -> None:
    for note in (tricky_import_note(), many_slide_note(MANY_SLIDES)):
        rendered = render(runner, IMPORT_NOTE_TYPE, import_note_variables(note))
        assert rendered == build_import_note(note)
        assert parse_import_note(rendered) == note


def every_section_shape_note() -> ImportNote:
    """One slide for each mix of hidden, image and speaker notes, in every order."""
    shapes = list(itertools.product((False, True), repeat=3))
    shapes += list(reversed(shapes))
    slides = tuple(
        SlideSection(
            number=number,
            text=f"text {number}",
            notes=f"notes {number}" if has_notes else "",
            hidden=hidden,
            image=f"_att/PPT_Imports/x/slide-{number:02d}.png" if has_image else None,
        )
        for number, (hidden, has_image, has_notes) in enumerate(shapes, start=1)
    )
    note = example_import_note()
    hashes = tuple(slide_hash_of(slide.number) for slide in slides)
    return dataclasses.replace(
        note,
        slides=slides,
        frontmatter=dataclasses.replace(note.frontmatter, slide_hashes=hashes),
    )


def test_import_template_every_section_shape_matches_builder(
    runner: KnapRunner,
) -> None:
    note = every_section_shape_note()
    rendered = render(runner, IMPORT_NOTE_TYPE, import_note_variables(note))
    assert rendered == build_import_note(note)
    assert parse_import_note(rendered) == note


def test_import_template_without_slides_matches_builder(runner: KnapRunner) -> None:
    note = example_import_note()
    empty = dataclasses.replace(
        note,
        slides=(),
        frontmatter=dataclasses.replace(note.frontmatter, slide_hashes=()),
    )
    rendered = render(runner, IMPORT_NOTE_TYPE, import_note_variables(empty))
    assert rendered == build_import_note(empty)


def test_import_template_passes_check_rendered(runner: KnapRunner) -> None:
    for note in (example_import_note(), tricky_import_note()):
        rendered = render(runner, IMPORT_NOTE_TYPE, import_note_variables(note))
        check_rendered(
            rendered,
            note_type=IMPORT_NOTE_TYPE,
            expected=import_note_values(note),
            allowed_keys=IMPORT_NOTE_KEYS,
        )


def test_import_template_unassigned_target_gets_marker_from_fill_required(
    runner: KnapRunner,
) -> None:
    note = example_import_note()
    unassigned = dataclasses.replace(
        note, frontmatter=dataclasses.replace(note.frontmatter, project="", target="")
    )
    rendered = render(runner, IMPORT_NOTE_TYPE, import_note_variables(unassigned))
    filled, keys = fill_required(rendered, ["project", "target"])
    assert keys == ("project", "target")
    parsed = parse_import_note(filled)
    assert parsed.frontmatter.project == UNCERTAIN
    assert parsed.frontmatter.target == UNCERTAIN


# --- ppt_link_candidate (03 5.3) ------------------------------------------------------


def test_candidate_template_example_is_produced_byte_for_byte(
    runner: KnapRunner,
) -> None:
    variables = candidate_variables(example_candidate(), deck_name=DECK)
    rendered = render(runner, CANDIDATE_TYPE, variables)
    assert stamp(rendered, "llm:track_b") == with_body_hash(EXAMPLE_CANDIDATE)


def test_candidate_template_matches_serialiser_and_reader(runner: KnapRunner) -> None:
    unlink = dataclasses.replace(
        example_candidate(),
        decision="rejected",
        evidence_sentence="see [[@cao2018unconventional]] `x`\nnext line\x85",
        reason="",
        confidence=None,
    )
    for record in (example_candidate(), unlink):
        rendered = render(
            runner, CANDIDATE_TYPE, candidate_variables(record, deck_name=DECK)
        )
        assert rendered == serialise_candidate(record, deck_name=DECK)
        assert read_candidate(rendered) == record
        check_rendered(
            rendered,
            note_type=CANDIDATE_TYPE,
            expected=candidate_values(record),
            allowed_keys=CANDIDATE_KEYS,
        )


# --- ppt_knowledge (03 5.6) -----------------------------------------------------------


def test_knowledge_template_example_is_produced_byte_for_byte(
    runner: KnapRunner,
) -> None:
    variables = knowledge_note_variables(example_knowledge_note())
    rendered = render(runner, KNOWLEDGE_NOTE_TYPE, variables)
    expected = with_body_hash(EXAMPLE_KNOWLEDGE_NOTE)
    assert stamp(rendered, "worker:knowledge_linker") == expected


def test_knowledge_template_matches_builder_and_parser(runner: KnapRunner) -> None:
    empty = dataclasses.replace(example_knowledge_note(), entries=())
    stale_last = KnowledgeEntry(
        slide_number=300,
        target_note="Z",
        evidence_sentence="last",
        link_method="llm_inferred",
        source_sha256=example_knowledge_note().source_sha256,
        candidate_note="c",
        stale=True,
    )
    rich = rich_knowledge_note()
    with_stale_last = dataclasses.replace(rich, entries=(*rich.entries, stale_last))
    for note in (rich, empty, with_stale_last):
        rendered = render(runner, KNOWLEDGE_NOTE_TYPE, knowledge_note_variables(note))
        assert rendered == build_knowledge_note(note)
        assert parse_knowledge_note(rendered) == note
        check_rendered(
            rendered,
            note_type=KNOWLEDGE_NOTE_TYPE,
            expected=knowledge_note_values(note),
            allowed_keys=KNOWLEDGE_NOTE_KEYS,
        )


# --- weekly_audit (03 6.3) ------------------------------------------------------------


def test_weekly_audit_template_example_is_produced_byte_for_byte(
    runner: KnapRunner,
) -> None:
    rendered = render(runner, WEEKLY_AUDIT_TYPE, example_audit_variables())
    expected = with_body_hash(EXAMPLE_WEEKLY_AUDIT)
    assert stamp(rendered, "worker:vault_auditor") == expected


def test_weekly_audit_template_empty_and_long_sections(runner: KnapRunner) -> None:
    variables = example_audit_variables()
    variables["sections"] = [
        {"title": "분석 대기", "count": 0, "items": [], "more": 0},
        {"title": "끊긴 링크", "count": 52, "items": ["[[a]]", "[[b]]"], "more": 50},
        {"title": "장비 이슈", "count": 1, "items": ["[[X-1]] · `issue`"], "more": 0},
    ]
    body = parse_note(render(runner, WEEKLY_AUDIT_TYPE, variables)).body
    assert body == (
        "# 주간 점검 2026-12-07\n"
        "\n"
        "## 분석 대기 (0)\n"
        "\n"
        "없음\n"
        "\n"
        "## 끊긴 링크 (52)\n"
        "\n"
        "- [[a]]\n"
        "- [[b]]\n"
        "- 외 50건\n"
        "\n"
        "## 장비 이슈 (1)\n"
        "\n"
        "- [[X-1]] · `issue`\n"
    )


AUDIT_SECTIONS: Final[tuple[dict[str, JsonValue], ...]] = (
    {"title": "분석 대기", "count": 0, "items": [], "more": 0},
    {"title": "끊긴 링크", "count": 3, "items": ["[[a]]", "[[b]]"], "more": 1},
    {"title": "장비 이슈", "count": 1, "items": ["[[X-1]] · `issue`"], "more": 0},
)


def expected_audit_body(date: str, sections: list[dict[str, JsonValue]]) -> str:
    lines = [f"# 주간 점검 {date}"]
    for section in sections:
        items = section["items"]
        assert isinstance(items, list)
        lines += ["", f"## {section['title']} ({section['count']})", ""]
        lines += [f"- {item}" for item in items] or ["없음"]
        if section["more"]:
            lines.append(f"- 외 {section['more']}건")
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize(
    "order",
    [(), *itertools.permutations(range(len(AUDIT_SECTIONS)))],
    ids=str,
)
def test_weekly_audit_template_spacing_does_not_depend_on_section_order(
    runner: KnapRunner, order: tuple[int, ...]
) -> None:
    variables = example_audit_variables()
    sections = [AUDIT_SECTIONS[index] for index in order]
    variables["sections"] = list(sections)
    body = parse_note(render(runner, WEEKLY_AUDIT_TYPE, variables)).body
    assert body == expected_audit_body("2026-12-07", sections)


def test_weekly_audit_template_passes_check_rendered(runner: KnapRunner) -> None:
    variables = example_audit_variables()
    check_rendered(
        render(runner, WEEKLY_AUDIT_TYPE, variables),
        note_type=WEEKLY_AUDIT_TYPE,
        expected={key: variables[key] for key in WEEKLY_AUDIT_KEYS},
        allowed_keys=WEEKLY_AUDIT_KEYS,
    )


# --- web_clip (03 7.5) ----------------------------------------------------------------


def test_web_clip_template_example_is_produced_byte_for_byte(
    runner: KnapRunner,
) -> None:
    assert render(runner, WEB_CLIP_TYPE, example_clip_variables()) == EXAMPLE_WEB_CLIP


def test_web_clip_template_puts_markdown_under_heading_unevaluated(
    runner: KnapRunner,
) -> None:
    variables = example_clip_variables()
    variables["clip_markdown"] = "Body {{ title }} {% if x %}\n\n---\n\nEnd"
    variables["title"] = 'Title: "quoted" [[x]]'
    rendered = render(runner, WEB_CLIP_TYPE, variables)
    assert parse_note(rendered).body == (
        '# Title: "quoted" [[x]]\n\n' "Body {{ title }} {% if x %}\n\n---\n\nEnd\n"
    )
    expected = {k: v for k, v in variables.items() if k in WEB_CLIP_KEYS}
    expected["generated_by"] = "worker:web_clipper"
    check_rendered(
        rendered,
        note_type=WEB_CLIP_TYPE,
        expected=expected,
        allowed_keys=WEB_CLIP_KEYS,
    )
