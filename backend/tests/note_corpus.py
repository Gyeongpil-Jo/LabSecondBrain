"""Byte-identity corpus for the note file model (docs 02 2.3).

The entries are bytes literals, not fixture files, so Git line-ending conversion
and editors cannot change them. ``sample_vault_notes()`` and
``rendered_template_notes()`` add every seed note and every built-in template
rendered with the real knap CLI. Other test modules import from here.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final, Literal

import yaml

from backend.core.proc import run_tool

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLE_VAULT_DIR: Final = REPO_ROOT / "sample_vault"
PROFILES_DIR: Final = REPO_ROOT / "profiles"
CORE_TEMPLATES_DIR: Final = REPO_ROOT / "backend" / "core_templates"
KNAP_BIN: Final = (
    REPO_ROOT / "backend" / "node_tools" / "node_modules" / ".bin" / "knap"
)
KNAP_TIMEOUT_S: Final = 30.0
TEMPLATE_GLOB: Final = "*.knap.md"

FmState = Literal["ok", "none", "error"]


@dataclass(frozen=True)
class CorpusNote:
    """One corpus entry: raw bytes plus the state the reader must report."""

    name: str
    data: bytes
    fm_state: FmState = "ok"
    fm_error: str | None = None


def _nfd(text: str) -> bytes:
    return unicodedata.normalize("NFD", text).encode("utf-8")


BOM: Final = b"\xef\xbb\xbf"

CORPUS: Final[tuple[CorpusNote, ...]] = (
    # --- line endings ---------------------------------------------------------
    CorpusNote(
        "lf",
        b'---\ntype: measurement\nmeas_id: "Raman-261006-01"\n---\n# T\n\nBody\n',
    ),
    CorpusNote(
        "crlf",
        b'---\r\ntype: measurement\r\nmeas_id: "Raman-261006-01"\r\n---\r\n'
        b"# T\r\n\r\nBody\r\n",
    ),
    CorpusNote(
        "mixed_newlines",
        b"---\r\ntype: note\nstatus: raw\r\n---\nBody\r\nline\n",
    ),
    CorpusNote("lone_cr", b"---\rtype: note\rstatus: raw\r---\rBody\r"),
    CorpusNote("no_final_newline", b"---\ntype: note\n---\nlast line"),
    CorpusNote("close_fence_at_eof", b"---\ntype: note\n---"),
    # --- presence of the parts -------------------------------------------------
    CorpusNote("empty_file", b"", "none"),
    CorpusNote("bom_with_frontmatter", BOM + b"---\ntype: note\n---\nBody\n"),
    CorpusNote("bom_without_frontmatter", BOM + b"# Title\n\nText\n", "none"),
    CorpusNote("bom_only", BOM, "none"),
    CorpusNote("no_frontmatter", b"# Title\n\nJust text.\n", "none"),
    CorpusNote("empty_frontmatter", b"---\n---\nBody\n"),
    CorpusNote("comment_only_frontmatter", b"---\n# nothing yet\n---\nBody\n"),
    CorpusNote("no_body", b"---\ntype: note\nstatus: raw\n---\n"),
    CorpusNote("first_line_blank", b"\n---\ntype: note\n---\nBody\n", "none"),
    CorpusNote("fence_with_text_is_not_fence", b"--- x\ntype: note\n---\n", "none"),
    CorpusNote("four_dashes_is_not_fence", b"----\ntype: note\n---\n", "none"),
    # --- fences inside the body or YAML ---------------------------------------
    CorpusNote(
        "body_horizontal_rule",
        b"---\ntype: note\n---\nAbove\n\n---\n\nBelow\n---\n",
    ),
    CorpusNote(
        "block_scalar_contains_fence",
        b"---\ntype: note\nsummary: |\n  ---\n  indented\nstatus: raw\n---\nBody\n",
    ),
    CorpusNote(
        "body_only_rules_no_frontmatter",
        b"Intro\n---\nnot: yaml\n---\n",
        "none",
    ),
    # --- comments, blank lines and whitespace ----------------------------------
    CorpusNote(
        "comments",
        b"---\n# full-line comment\ntype: note  # trailing comment\n"
        b'status: "raw" # c\n  # indented comment\nquality: ok\n---\nBody\n',
    ),
    CorpusNote(
        "blank_lines_in_yaml",
        b"---\ntype: note\n\nstatus: raw\n\n\nquality: ok\n\n---\n",
    ),
    CorpusNote(
        "trailing_spaces",
        b'---  \ntype: note   \nstatus: "raw"  \nempty:   \n---\t\nBody  \n',
    ),
    # --- scalar styles ----------------------------------------------------------
    CorpusNote(
        "quote_styles",
        b"---\nplain: raw value\nsingle: 'it''s'\n"
        b'double: "say \\"hi\\" \\u00e9"\n---\n',
    ),
    CorpusNote(
        "empty_values",
        b"---\nquality: \"\"\nstatus:\nnote: ~\nother: null\nsingle_empty: ''\n---\n",
    ),
    CorpusNote(
        "ambiguous_scalars",
        b"---\nratio: 0.50\nsmall: 1e-3\ncode: 007\nbig: 1_000\nanswer: yes\n"
        b"time: 9:30\nhex: 0x1F\nforever: .inf\nflag: true\nsci: 1.0e-10\n"
        b"neg: -3\n---\n",
    ),
    CorpusNote(
        "dates",
        b'---\ndate: 2026-10-06\nquoted_date: "2026-10-06"\n'
        b'start: "2026-10-06 09:30"\nbad_date: "2026-13-01"\n---\n',
    ),
    CorpusNote("value_on_next_line", b"---\nkey:\n  value\nother: x\n---\n"),
    CorpusNote(
        "multiline_scalars",
        b'---\ntitle: a long\n  folded title\nquote: "one\n  two"\n'
        b"folded: >-\n  x\n  y\nstatus: raw\n---\n",
    ),
    # --- lists --------------------------------------------------------------------
    CorpusNote(
        "block_lists",
        b'---\nauthors:\n  - "Hana Seo"\n  - "Jiwoo Lim"\ntags:\n- x\n- y\n'
        b"status: raw\n---\n",
    ),
    CorpusNote(
        "block_list_with_comments",
        b'---\nmeasurements:\n  - "[[A]]"  # c\n  # between\n\n  - "[[B]]"\n'
        b"# after list\nstatus: raw\n---\n",
    ),
    CorpusNote("flow_lists", b"---\ntags: [a, b]\nprojects: []\nstatus: raw\n---\n"),
    # --- unicode --------------------------------------------------------------------
    CorpusNote(
        "korean",
        '---\n시료: "그래핀"\n메모: 박막 측정\n분류:\n  - "이중층"\n---\n'
        "# 한글 본문\n\n내용\n".encode(),
    ),
    CorpusNote(
        "uncertain_marker",
        '---\ntype: measurement\nsample: "⟦?⟧"\nmeasurements:\n  - "⟦?⟧"\n'
        "raw: ⟦?⟧\n---\n".encode(),
    ),
    CorpusNote(
        "astral_plane",
        '---\nemoji: "😀 𝔸"\nplain: 𝄞 clef\n---\n𝄞 body 😀\n'.encode(),
    ),
    CorpusNote("nfd_text", _nfd('---\n제목: "한글 노트"\n---\n한글 본문\n')),
    # --- wikilinks --------------------------------------------------------------------
    CorpusNote(
        "quoted_wikilinks",
        b'---\nsample: "[[S-001|alias]]"\nsamples:\n  - "[[S-001]]"\n'
        b'  - "[[S-002#Heading]]"\n---\nSee [[Note#Heading]] and ![[img.png]].\n',
    ),
    CorpusNote(
        "unquoted_wikilink",
        b"---\ntype: measurement\nsample: [[S-001]]  # unquoted\n"
        b"samples:\n  - [[S-001]]\nstatus: raw\n---\n",
    ),
    CorpusNote(
        "nested_mapping",
        b"---\ntype: note\nmeta:\n  a: 1\n  b: 2\nlist_of_maps:\n  - a: 1\n"
        b"status: raw\n---\n",
    ),
    CorpusNote(
        "comment_between_key_and_value",
        b"---\nlist: # note\n  - a\nstatus: raw\n---\n",
    ),
    # --- the six error states of 02 2.1 -----------------------------------------
    CorpusNote(
        "error_encoding",
        b"---\ntype: note\n---\n\xff\xfe broken\n",
        "error",
        "encoding",
    ),
    CorpusNote(
        "error_unterminated_fence",
        b"---\ntype: note\nno closing fence\n",
        "error",
        "unterminated_fence",
    ),
    CorpusNote(
        "error_fence_only",
        b"---",
        "error",
        "unterminated_fence",
    ),
    CorpusNote(
        "error_yaml_syntax",
        b"---\ntype: [unclosed\n---\nBody\n",
        "error",
        "yaml_syntax",
    ),
    CorpusNote(
        "error_yaml_tab_indent",
        b"---\nkey:\n\t- a\n---\n",
        "error",
        "yaml_syntax",
    ),
    CorpusNote(
        "error_top_level_list",
        b"---\n- a\n- b\n---\n",
        "error",
        "not_block_mapping",
    ),
    CorpusNote(
        "error_flow_mapping",
        b"---\n{a: 1, b: 2}\n---\n",
        "error",
        "not_block_mapping",
    ),
    CorpusNote(
        "error_indented_mapping",
        b"---\n  a: 1\n  b: 2\n---\n",
        "error",
        "not_block_mapping",
    ),
    CorpusNote(
        "error_scalar_root",
        b"---\njust text\n---\n",
        "error",
        "not_block_mapping",
    ),
    CorpusNote(
        "error_duplicate_key",
        b"---\ndecision: pending\nnote: x\ndecision: approved\n---\n",
        "error",
        "duplicate_key",
    ),
    CorpusNote(
        "error_anchor_alias",
        b"---\nbase: &b x\ncopy: *b\n---\n",
        "error",
        "alias_or_tag",
    ),
    CorpusNote(
        "error_explicit_tag",
        b"---\nvalue: !!str 5\n---\n",
        "error",
        "alias_or_tag",
    ),
    CorpusNote(
        "error_merge_key",
        b"---\n<<: {a: 1}\nb: 2\n---\n",
        "error",
        "alias_or_tag",
    ),
)

ERROR_CODES: Final = (
    "encoding",
    "unterminated_fence",
    "yaml_syntax",
    "not_block_mapping",
    "duplicate_key",
    "alias_or_tag",
)


def corpus_by_name(name: str) -> CorpusNote:
    for note in CORPUS:
        if note.name == name:
            return note
    raise KeyError(name)


# --- seed notes and rendered templates ---------------------------------------------


def sample_vault_notes() -> list[tuple[str, bytes]]:
    """Every ``.md`` file of the seed vault as ``(relative path, bytes)``."""
    return [
        (path.relative_to(SAMPLE_VAULT_DIR).as_posix(), path.read_bytes())
        for path in sorted(SAMPLE_VAULT_DIR.rglob("*.md"))
    ]


def builtin_template_files() -> list[Path]:
    files = sorted(PROFILES_DIR.glob(f"*/templates/{TEMPLATE_GLOB}"))
    if CORE_TEMPLATES_DIR.is_dir():
        files.extend(sorted(CORE_TEMPLATES_DIR.glob(TEMPLATE_GLOB)))
    return files


_SAMPLE_BY_TYPE: Final[dict[str, Any]] = {
    "text": "샘플 text: with colon",
    "enum": "raw",
    "path": "raman/S-001.csv",
    "date": "2026-10-06",
    "datetime": "2026-10-06T09:00:00",
    "number": 1.5,
    "bool": True,
    "link": "S-261006-01",
    "link_list": ["S-261006-01", "한글 노트"],
    "list": ["alpha", "베타"],
}
_RESERVED_SAMPLE: Final[dict[str, Any]] = {
    "note_name": "Sample-261006-01",
    "seq": 1,
    "today": "2026-10-06",
    "now": "2026-10-06T09:00:00",
    "clip_markdown": "Clipped *text*\n\n---\n\nMore",
    "clip_description": "A description",
    "clip_published": "2026-03-14",
    "clip_arxiv_id": "2501.00001",
    "clip_pdf_url": "https://example.org/a.pdf",
}


@cache
def _field_types_by_template() -> dict[str, dict[str, str]]:
    """Template file name per profile -> ``{field key: field type}``."""
    result: dict[str, dict[str, str]] = {}
    for profile_file in sorted(PROFILES_DIR.glob("*/profile.yaml")):
        profile = yaml.safe_load(profile_file.read_text(encoding="utf-8"))
        for entity in (profile.get("entities") or {}).values():
            template = entity.get("template")
            if not isinstance(template, str):
                continue
            key = f"{profile_file.parent.name}/{template}"
            result[key] = {
                field["key"]: field["type"] for field in entity.get("fields") or []
            }
    return result


def _sample_data(template: Path) -> dict[str, Any]:
    key = f"{template.parent.parent.name}/{template.name}"
    fields = _field_types_by_template().get(key, {})
    data: dict[str, Any] = dict(_RESERVED_SAMPLE)
    for field_key, field_type in fields.items():
        data[field_key] = _SAMPLE_BY_TYPE.get(field_type, "")
    return data


def _render(template: Path, data: dict[str, Any]) -> bytes:
    result = run_tool(
        [str(KNAP_BIN), "render", str(template), "--data", "-"],
        stdin=json.dumps(data, ensure_ascii=False).encode("utf-8"),
        timeout_s=KNAP_TIMEOUT_S,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"knap render failed for {template}: {result.stderr.decode()}"
        )
    return result.stdout


@cache
def rendered_template_notes() -> tuple[tuple[str, bytes], ...]:
    """Every built-in template rendered twice: with sample values and with ``{}``."""
    notes: list[tuple[str, bytes]] = []
    for template in builtin_template_files():
        name = template.relative_to(REPO_ROOT).as_posix()
        notes.append((f"{name}[sample]", _render(template, _sample_data(template))))
        notes.append((f"{name}[empty]", _render(template, {})))
    return tuple(notes)
