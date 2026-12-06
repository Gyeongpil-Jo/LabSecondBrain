"""Tests for the PPT text formats (docs 03 4.5, 5.3, 5.6) in ``ppt_format``.

Everything here is pure Python. The examples printed in the design are rebuilt
byte for byte after the stamp ``VaultWriter`` adds (02 chapter 4); the knap
templates that must produce the same bytes are checked in
``test_core_templates.py``.
"""

from __future__ import annotations

import dataclasses
import hashlib
from typing import Final

import pytest

from backend.core.note_file import (
    BODY_SHA256_KEY,
    GENERATED_BY_KEY,
    UNCERTAIN,
    body_sha256,
    parse_note,
    patch_frontmatter,
)
from backend.core.ppt_format import (
    CandidateFormatError,
    CandidateRecord,
    ImportFrontmatter,
    ImportNote,
    ImportNoteFormatError,
    KnowledgeEntry,
    KnowledgeNote,
    KnowledgeNoteFormatError,
    SlideSection,
    build_import_note,
    build_knowledge_note,
    candidate_name,
    code_span,
    fence_for,
    parse_import_note,
    parse_knowledge_note,
    read_candidate,
    serialise_candidate,
    slide_image_path,
    slide_label,
    validate_candidate,
)

SOURCE_SHA: Final = "9c1e" + "0123456789abcdef" * 3 + "0123456789ab"
CONTENT_HASH: Final = "3f9a" + "fedcba9876543210" * 3 + "fedcba987654"
SLIDE_HASH: Final = "a1b2c3d4e5f60718"
OTHER_SLIDE_HASH: Final = "0011223344556677"
BODY_PLACEHOLDER: Final = "<body sha256>"
DECK: Final = "그룹미팅 2026-10-26 발표"
TITLE: Final = "[그룹미팅] 2026-10-26 발표"
SOURCE_PATH: Final = "TBG/2026-10/[그룹미팅] 2026-10-26 발표.pptx"
ATTACHMENTS: Final = "_attachments"
SLIDE_TEXT: Final = (
    "Tc rises to 1.7 K at the magic angle.\n[[@cao2018unconventional]] 결과와 비교"
)
LITERATURE: Final = "@cao2018unconventional"
EVIDENCE: Final = "Tc rises to 1.7 K at the magic angle."
REASON: Final = "슬라이드의 임계온도 값이 이 논문의 주요 결과와 같다."
MANY_SLIDES: Final = 101

EXAMPLE_IMPORT_NOTE: Final = f"""---
type: ppt_import
title: "[그룹미팅] 2026-10-26 발표"
project: "TBG"
target: "[[S-261006-03]]"
source_path: "TBG/2026-10/[그룹미팅] 2026-10-26 발표.pptx"
source_sha256: "{SOURCE_SHA}"
content_hash: "{CONTENT_HASH}"
slide_count: 1
hidden_slides: []
slides_rendered: true
render_error: ""
source_missing: false
slide_hashes:
  - "a1b2c3d4e5f60718"
generated_by: "worker:ppt_watcher"
body_sha256: "{BODY_PLACEHOLDER}"
---
# 그룹미팅 2026-10-26 발표

## Slide 01

![[_attachments/PPT_Imports/{CONTENT_HASH}/slide-01.png]]

### 텍스트

```text
Tc rises to 1.7 K at the magic angle.
[[@cao2018unconventional]] 결과와 비교
```
"""

EXAMPLE_CANDIDATE: Final = f"""---
type: ppt_link_candidate
decision: pending
link_method: "llm_inferred"
slide_number: 1
evidence_sentence: "Tc rises to 1.7 K at the magic angle."
target_note: "@cao2018unconventional"
reason: "슬라이드의 임계온도 값이 이 논문의 주요 결과와 같다."
confidence: 0.82
invalidated: false
slide_hash: "a1b2c3d4e5f60718"
source_path: "TBG/2026-10/[그룹미팅] 2026-10-26 발표.pptx"
source_sha256: "{SOURCE_SHA}"
content_hash: "{CONTENT_HASH}"
generated_by: "llm:track_b"
body_sha256: "{BODY_PLACEHOLDER}"
---
# 연결 후보: 그룹미팅 2026-10-26 발표 · Slide 01

- 대상: `@cao2018unconventional`
- 근거 문장: `Tc rises to 1.7 K at the magic angle.`
- 이유(모델 출력): `슬라이드의 임계온도 값이 이 논문의 주요 결과와 같다.`
"""

EXAMPLE_KNOWLEDGE_NOTE: Final = f"""---
type: ppt_knowledge
title: "[그룹미팅] 2026-10-26 발표"
import_note: "[[그룹미팅 2026-10-26 발표.import]]"
source_path: "TBG/2026-10/[그룹미팅] 2026-10-26 발표.pptx"
source_sha256: "{SOURCE_SHA}"
content_hash: "{CONTENT_HASH}"
links:
  - "[[@cao2018unconventional]]"
link_count: 1
track_b_status: "done"
track_b_content_hash: "{CONTENT_HASH}"
generated_by: "worker:knowledge_linker"
body_sha256: "{BODY_PLACEHOLDER}"
---
# 그룹미팅 2026-10-26 발표: 지식 연결

## Slide 01 → [[@cao2018unconventional]]

- 근거 슬라이드: [[그룹미팅 2026-10-26 발표.import#Slide 01|Slide 01]]
- 근거 문장: `[[@cao2018unconventional]] 결과와 비교`
- 연결 방식: explicit_link
- 원본 SHA256: `{SOURCE_SHA}`
"""


# --- helpers --------------------------------------------------------------------------


def with_body_hash(example: str) -> str:
    """Fill the ``body_sha256`` placeholder of a printed example."""
    body = parse_note(example).body
    return example.replace(BODY_PLACEHOLDER, body_sha256(body))


def stamp(text: str, origin_detail: str) -> str:
    """What ``VaultWriter`` adds to a generated file (02 chapter 4)."""
    body = parse_note(text).body
    changes = {GENERATED_BY_KEY: origin_detail, BODY_SHA256_KEY: body_sha256(body)}
    return patch_frontmatter(text, changes, types={})


def example_import_note() -> ImportNote:
    frontmatter = ImportFrontmatter(
        title=TITLE,
        project="TBG",
        target="S-261006-03",
        source_path=SOURCE_PATH,
        source_sha256=SOURCE_SHA,
        content_hash=CONTENT_HASH,
        slide_hashes=(SLIDE_HASH,),
        slides_rendered=True,
    )
    image = slide_image_path(ATTACHMENTS, CONTENT_HASH, 1)
    slide = SlideSection(number=1, text=SLIDE_TEXT, image=image)
    return ImportNote(frontmatter=frontmatter, deck_name=DECK, slides=(slide,))


def example_candidate() -> CandidateRecord:
    return CandidateRecord(
        decision="pending",
        link_method="llm_inferred",
        slide_number=1,
        evidence_sentence=EVIDENCE,
        target_note=LITERATURE,
        reason=REASON,
        confidence=0.82,
        invalidated=False,
        slide_hash=SLIDE_HASH,
        source_path=SOURCE_PATH,
        source_sha256=SOURCE_SHA,
        content_hash=CONTENT_HASH,
    )


def example_knowledge_note() -> KnowledgeNote:
    entry = KnowledgeEntry(
        slide_number=1,
        target_note=LITERATURE,
        evidence_sentence="[[@cao2018unconventional]] 결과와 비교",
        link_method="explicit_link",
        source_sha256=SOURCE_SHA,
    )
    return KnowledgeNote(
        title=TITLE,
        deck_name=DECK,
        source_path=SOURCE_PATH,
        source_sha256=SOURCE_SHA,
        content_hash=CONTENT_HASH,
        track_b_status="done",
        track_b_content_hash=CONTENT_HASH,
        entries=(entry,),
    )


def slide_hash_of(number: int) -> str:
    return hashlib.sha256(str(number).encode()).hexdigest()[:16]


def many_slide_note(count: int) -> ImportNote:
    slides = tuple(
        SlideSection(
            number=number,
            text=f"slide {number}",
            notes="speaker" if number % 2 else "",
            hidden=number % 7 == 0,
            image=slide_image_path(ATTACHMENTS, CONTENT_HASH, number),
        )
        for number in range(1, count + 1)
    )
    frontmatter = dataclasses.replace(
        example_import_note().frontmatter,
        slide_hashes=tuple(slide_hash_of(slide.number) for slide in slides),
    )
    return ImportNote(frontmatter=frontmatter, deck_name=DECK, slides=slides)


def tricky_import_note() -> ImportNote:
    """Slide text that looks like structure: headings, fences, links, callouts."""
    texts = (
        "## Slide 02\n# heading\n### 텍스트\n> [!note] 숨김 슬라이드",
        "```text\ninside\n```\n````\n![[embed.png]] and [[link|alias]] <b>html</b>",
        "",
        "\n",
        "trailing newline\n",
    )
    slides = tuple(
        SlideSection(
            number=index,
            text=text,
            notes="## Slide 01\n```" if index == 2 else "",
            hidden=index in (1, 3),
            image=None,
        )
        for index, text in enumerate(texts, start=1)
    )
    frontmatter = ImportFrontmatter(
        title='Deck "quoted" [[not a link]] # hash',
        project=UNCERTAIN,
        target="",
        source_path="Deck.pptx",
        source_sha256=SOURCE_SHA,
        content_hash=CONTENT_HASH,
        slide_hashes=tuple(slide_hash_of(slide.number) for slide in slides),
        slides_rendered=False,
        render_error="page_count_mismatch",
        source_missing=True,
    )
    return ImportNote(frontmatter=frontmatter, deck_name="Deck", slides=slides)


# --- small helpers --------------------------------------------------------------------


def test_slide_number_is_two_digits_until_99_then_unpadded() -> None:
    assert [slide_label(n) for n in (1, 7, 10, 99, 100, 300)] == [
        "01",
        "07",
        "10",
        "99",
        "100",
        "300",
    ]


def test_slide_label_zero_or_negative_raises_value_error() -> None:
    with pytest.raises(ValueError):
        slide_label(0)


def test_slide_image_path_uses_padded_number() -> None:
    assert slide_image_path("_att", "abc", 7) == "_att/PPT_Imports/abc/slide-07.png"
    assert slide_image_path("_att", "abc", 100) == "_att/PPT_Imports/abc/slide-100.png"


def test_fence_for_text_is_longer_than_longest_backtick_run() -> None:
    assert fence_for("plain") == "```"
    assert fence_for("a ``` b") == "````"
    assert fence_for("`````") == "``````"


def test_code_span_collapses_whitespace_and_outgrows_backticks() -> None:
    assert code_span("a  b\n\tc") == "`a b c`"
    assert code_span("use `x` here") == "``use `x` here``"
    assert code_span("`edge`") == "`` `edge` ``"


def test_code_span_empty_text_raises_value_error() -> None:
    with pytest.raises(ValueError):
        code_span(" \n ")


# --- import note (03 4.5) -------------------------------------------------------------


def test_import_note_example_is_produced_byte_for_byte() -> None:
    built = build_import_note(example_import_note())
    assert stamp(built, "worker:ppt_watcher") == with_body_hash(EXAMPLE_IMPORT_NOTE)


def test_import_note_example_parses_to_model() -> None:
    parsed = parse_import_note(with_body_hash(EXAMPLE_IMPORT_NOTE))
    assert parsed == example_import_note()
    assert parsed.slide_count == 1
    assert parsed.hidden_slides == ()


def test_import_note_roundtrips_through_parser() -> None:
    for note in (example_import_note(), tricky_import_note(), many_slide_note(12)):
        assert parse_import_note(build_import_note(note)) == note


def test_import_note_over_99_slides_roundtrips_with_unpadded_headings() -> None:
    note = many_slide_note(MANY_SLIDES)
    text = build_import_note(note)
    assert "\n## Slide 99\n" in text
    assert "\n## Slide 100\n" in text
    assert "\n## Slide 101\n" in text
    assert "/slide-100.png]]" in text
    parsed = parse_import_note(text)
    assert parsed == note
    assert parsed.hidden_slides == tuple(range(7, MANY_SLIDES + 1, 7))


def test_import_note_frontmatter_lists_hidden_slides_and_count() -> None:
    values = parse_note(build_import_note(tricky_import_note())).values()
    assert values["slide_count"] == 5
    assert values["hidden_slides"] == ["1", "3"]
    assert values["target"] == ""
    assert values["project"] == UNCERTAIN


def test_slide_text_with_markdown_stays_inside_fence() -> None:
    note = tricky_import_note()
    text = build_import_note(note)
    body_lines = parse_note(text).body.split("\n")
    headings = [line for line in body_lines if line.startswith("## Slide ")]
    # Two fake headings sit inside fences; the parser must not cut there.
    assert len(headings) == len(note.slides) + 2
    assert parse_import_note(text).slides == note.slides
    assert "`````text\n```text\ninside\n```\n````\n![[embed.png]]" in text


def test_hidden_slide_gets_callout_and_empty_notes_get_no_section() -> None:
    text = build_import_note(tricky_import_note())
    first = text.split("## Slide 01\n", 1)[1].split("## Slide 02", 1)[0]
    assert first.startswith("\n> [!note] 숨김 슬라이드\n\n### 텍스트\n")
    assert "### 발표자 노트" not in first


def test_slide_text_line_breaks_are_normalised() -> None:
    slide = SlideSection(number=1, text="a\r\nb\rc\x0bd", notes="x\r\ny")
    assert slide.text == "a\nb\nc\nd"
    assert slide.notes == "x\ny"


def test_import_note_with_no_slides_roundtrips() -> None:
    note = dataclasses.replace(
        example_import_note(),
        slides=(),
        frontmatter=dataclasses.replace(
            example_import_note().frontmatter, slide_hashes=()
        ),
    )
    text = build_import_note(note)
    assert text.endswith("---\n# 그룹미팅 2026-10-26 발표\n")
    assert parse_import_note(text) == note


def test_import_note_ignores_extra_human_keys_and_stamp() -> None:
    text = stamp(build_import_note(example_import_note()), "worker:ppt_watcher")
    text = text.replace("type: ppt_import\n", "type: ppt_import\ntags:\n  - x\n")
    assert parse_import_note(text) == example_import_note()


def test_import_note_crlf_body_still_parses() -> None:
    text = build_import_note(example_import_note()).replace("\n", "\r\n")
    assert parse_import_note(text) == example_import_note()


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("type: ppt_import", "type: ppt_knowledge", "wrong_type"),
        ("slide_count: 1", "slide_count: 2", "slide_count_mismatch"),
        ("hidden_slides: []", "hidden_slides:\n  - 1", "hidden_slides_mismatch"),
        ("## Slide 01", "## Slide 02", "slide_out_of_order"),
        ("## Slide 01", "## Slide 001", "bad_slide_label"),
        ("### 텍스트", "### Text", "unexpected_line"),
        ("```text\nTc", "```python\nTc", "unexpected_line"),
        ("비교\n```\n", "비교\n", "unterminated_fence"),
        ("# 그룹미팅", "그룹미팅", "missing_heading"),
        ('  - "a1b2c3d4e5f60718"', '  - "xyz"', "bad_value"),
        ("slides_rendered: true", 'slides_rendered: "yes"', "bad_value"),
        ("source_missing: false\n", "", "missing_key"),
        ('target: "[[S-261006-03]]"', "target: [[S-261006-03]]", "bad_value"),
    ],
)
def test_broken_import_note_raises_format_error(
    old: str, new: str, reason: str
) -> None:
    text = build_import_note(example_import_note())
    assert old in text
    with pytest.raises(ImportNoteFormatError) as caught:
        parse_import_note(text.replace(old, new, 1))
    assert caught.value.reason == reason


def test_import_note_bad_frontmatter_raises_format_error() -> None:
    text = build_import_note(example_import_note())
    duplicated = text.replace("project:", 'project: "x"\nproject:', 1)
    with pytest.raises(ImportNoteFormatError) as caught:
        parse_import_note(duplicated)
    assert caught.value.reason == "frontmatter_invalid"


def test_import_note_human_text_between_sections_is_a_format_error() -> None:
    text = build_import_note(example_import_note()) + "\nmy own remark\n"
    with pytest.raises(ImportNoteFormatError):
        parse_import_note(text)


def test_build_import_note_inconsistent_hashes_raises_format_error() -> None:
    note = example_import_note()
    broken = dataclasses.replace(
        note, frontmatter=dataclasses.replace(note.frontmatter, slide_hashes=())
    )
    with pytest.raises(ImportNoteFormatError):
        build_import_note(broken)


def test_build_import_note_target_with_brackets_raises_format_error() -> None:
    note = example_import_note()
    broken = dataclasses.replace(
        note, frontmatter=dataclasses.replace(note.frontmatter, target="[[x]]")
    )
    with pytest.raises(ImportNoteFormatError):
        build_import_note(broken)


# --- candidate file (03 5.3) ----------------------------------------------------------


def test_candidate_example_is_produced_byte_for_byte() -> None:
    built = serialise_candidate(example_candidate(), deck_name=DECK)
    assert stamp(built, "llm:track_b") == with_body_hash(EXAMPLE_CANDIDATE)


def test_candidate_example_reads_to_model() -> None:
    assert read_candidate(with_body_hash(EXAMPLE_CANDIDATE)) == example_candidate()


def test_candidate_roundtrips_through_reader() -> None:
    unlink = dataclasses.replace(
        example_candidate(),
        decision="rejected",
        link_method="explicit_link",
        evidence_sentence="[[@cao2018unconventional]] `code` 결과와 비교\n둘째 줄",
        reason="",
        confidence=None,
        invalidated=True,
    )
    for record in (example_candidate(), unlink):
        assert read_candidate(serialise_candidate(record, deck_name=DECK)) == record


def test_candidate_without_reason_has_no_reason_line() -> None:
    record = dataclasses.replace(example_candidate(), reason="", confidence=None)
    text = serialise_candidate(record, deck_name=DECK)
    assert "이유(모델 출력)" not in text
    assert "\nconfidence: null\n" in text


def test_candidate_body_has_no_wikilink_outside_code_spans() -> None:
    record = dataclasses.replace(
        example_candidate(), evidence_sentence="see [[@cao2018unconventional]]"
    )
    body = parse_note(serialise_candidate(record, deck_name=DECK)).body
    assert "- 근거 문장: `see [[@cao2018unconventional]]`\n" in body
    assert "- 대상: `@cao2018unconventional`\n" in body


def test_candidate_integer_confidence_reads_as_float() -> None:
    record = dataclasses.replace(example_candidate(), confidence=1.0)
    text = serialise_candidate(record, deck_name=DECK)
    assert "\nconfidence: 1\n" in text
    assert read_candidate(text).confidence == 1.0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("decision", "maybe"),
        ("link_method", "guess"),
        ("slide_number", 0),
        ("evidence_sentence", "  "),
        ("target_note", "[[x]]"),
        ("target_note", ""),
        ("confidence", 1.5),
        ("confidence", float("nan")),
        ("slide_hash", "ABCDEF0123456789"),
        ("source_sha256", "short"),
        ("content_hash", ""),
        ("source_path", ""),
    ],
)
def test_invalid_candidate_raises_format_error(field: str, value: object) -> None:
    record = dataclasses.replace(example_candidate(), **{field: value})
    with pytest.raises(CandidateFormatError) as caught:
        validate_candidate(record)
    assert caught.value.key == field
    with pytest.raises(CandidateFormatError):
        serialise_candidate(record, deck_name=DECK)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("decision: pending", "decision: approved?"),
        ("decision: pending", "decision: pending\ndecision: approved"),
        ("type: ppt_link_candidate", "type: ppt_import"),
        ("slide_number: 1", "slide_number: 1.5"),
        ("invalidated: false", 'invalidated: "no"'),
        ('slide_hash: "a1b2c3d4e5f60718"\n', ""),
    ],
)
def test_broken_candidate_file_raises_format_error(old: str, new: str) -> None:
    text = serialise_candidate(example_candidate(), deck_name=DECK)
    assert old in text
    with pytest.raises(CandidateFormatError) as caught:
        read_candidate(text.replace(old, new, 1))
    assert caught.value.code == "candidate_invalid"


def test_candidate_name_follows_design_rule() -> None:
    record = example_candidate()
    name = candidate_name(record, deck_name=DECK)
    cid_input = "\n".join([SOURCE_PATH, "1", LITERATURE, EVIDENCE])
    cid = hashlib.sha256(cid_input.encode("utf-8")).hexdigest()[:8]
    assert name == f"{DECK} s01 {LITERATURE} {cid}"


def test_candidate_name_truncates_long_parts_to_60_bytes() -> None:
    record = dataclasses.replace(
        example_candidate(), slide_number=100, target_note="가" * 40
    )
    name = candidate_name(record, deck_name="덱" * 40)
    deck_part, rest = name.split(" s100 ", 1)
    target_part = rest.rsplit(" ", 1)[0]
    assert deck_part == "덱" * 20
    assert target_part == "가" * 20


# --- knowledge note (03 5.6) ----------------------------------------------------------


def test_knowledge_note_example_is_produced_byte_for_byte() -> None:
    built = build_knowledge_note(example_knowledge_note())
    expected = with_body_hash(EXAMPLE_KNOWLEDGE_NOTE)
    assert stamp(built, "worker:knowledge_linker") == expected


def test_knowledge_note_example_parses_to_model() -> None:
    parsed = parse_knowledge_note(with_body_hash(EXAMPLE_KNOWLEDGE_NOTE))
    assert parsed == example_knowledge_note()
    assert parsed.links == (LITERATURE,)
    assert parsed.link_count == 1
    assert parsed.import_note == f"{DECK}.import"


def rich_knowledge_note() -> KnowledgeNote:
    entries = (
        KnowledgeEntry(
            slide_number=100,
            target_note="Concept B",
            evidence_sentence="late slide",
            link_method="direct_quote",
            source_sha256=SOURCE_SHA,
        ),
        KnowledgeEntry(
            slide_number=2,
            target_note="Concept B",
            evidence_sentence="use `x` and [[y]]",
            link_method="llm_inferred",
            source_sha256=CONTENT_HASH,
            candidate_note="그룹미팅 s02 Concept B 1a2b3c4d",
            stale=True,
        ),
        KnowledgeEntry(
            slide_number=2,
            target_note="@a2020",
            evidence_sentence="doi 10.1000/xyz",
            link_method="direct_quote",
            source_sha256=SOURCE_SHA,
        ),
    )
    return dataclasses.replace(
        example_knowledge_note(),
        entries=entries,
        track_b_status="not_run",
        track_b_content_hash="",
    )


def test_knowledge_note_entries_sorted_by_slide_target_method() -> None:
    note = rich_knowledge_note()
    assert [(e.slide_number, e.target_note) for e in note.entries] == [
        (2, "@a2020"),
        (2, "Concept B"),
        (100, "Concept B"),
    ]
    assert note.links == ("@a2020", "Concept B")
    assert note.link_count == 3


def test_knowledge_note_roundtrips_through_parser() -> None:
    for note in (example_knowledge_note(), rich_knowledge_note()):
        assert parse_knowledge_note(build_knowledge_note(note)) == note


def test_knowledge_note_candidate_and_stale_lines() -> None:
    text = build_knowledge_note(rich_knowledge_note())
    section = text.split("## Slide 02 → [[Concept B]]\n", 1)[1].split("## ", 1)[0]
    assert section == (
        "\n"
        "- 근거 슬라이드: [[그룹미팅 2026-10-26 발표.import#Slide 02|Slide 02]]\n"
        "- 근거 문장: ``use `x` and [[y]]``\n"
        "- 연결 방식: llm_inferred `그룹미팅 s02 Concept B 1a2b3c4d`\n"
        f"- 원본 SHA256: `{CONTENT_HASH}`\n"
        "- 상태: 근거 슬라이드가 바뀜\n"
        "\n"
    )
    assert "\n## Slide 100 → [[Concept B]]\n" in text


def test_knowledge_note_without_links_keeps_heading_only() -> None:
    note = dataclasses.replace(example_knowledge_note(), entries=())
    text = build_knowledge_note(note)
    assert "\nlinks: []\nlink_count: 0\n" in text
    assert text.endswith("---\n# 그룹미팅 2026-10-26 발표: 지식 연결\n")
    assert parse_knowledge_note(text) == note


def test_knowledge_entry_evidence_is_collapsed_to_one_line() -> None:
    entry = KnowledgeEntry(
        slide_number=1,
        target_note="x",
        evidence_sentence="  a\n  b ",
        link_method="explicit_link",
        source_sha256=SOURCE_SHA,
    )
    assert entry.evidence_sentence == "a b"


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("link_count: 1", "link_count: 2", "link_count_mismatch"),
        ('  - "[[@cao2018unconventional]]"', '  - "[[other]]"', "links_mismatch"),
        ('track_b_status: "done"', 'track_b_status: "later"', "bad_value"),
        (
            'import_note: "[[그룹미팅 2026-10-26 발표.import]]"',
            'import_note: "[[other.import]]"',
            "import_note_mismatch",
        ),
        ("- 연결 방식: explicit_link", "- 연결 방식: magic", "bad_entry"),
        ("- 원본 SHA256: `", "- 원본: `", "bad_entry"),
        ("## Slide 01 →", "## Slide 1 →", "unexpected_line"),
    ],
)
def test_broken_knowledge_note_raises_format_error(
    old: str, new: str, reason: str
) -> None:
    text = build_knowledge_note(example_knowledge_note())
    assert old in text
    with pytest.raises(KnowledgeNoteFormatError) as caught:
        parse_knowledge_note(text.replace(old, new, 1))
    assert caught.value.reason == reason
