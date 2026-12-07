"""The sample data contract (docs 07 6.3, D-33, D-27, D-08, D-13, D-16).

``sample_vault/`` is the seed copied into an empty vault on first start
(``computational-sim``), ``sample_raw_data/`` the default raw root and
``sample_ppt_watch/`` the default PPT watch folder. The data is the protein MD
sample (apoE2–FH, Zenodo 7533587, CC BY 4.0). Besides the shape of the notes, the
checks pin that the processed run holds the plugin's real output, the generated
notes are what the app's own code writes, and the author's numbers in the
analysis note come from the CSVs. The end-to-end scenarios of 07 6.1 rely on it.
"""

from __future__ import annotations

import csv
import datetime as dt
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

import numpy as np
import pytest
import yaml
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.slide import Slide

from backend.app_context import AppContext, build_context
from backend.core.jsoncanvas import find_violations, loads_canvas
from backend.core.note_file import body_sha256
from backend.settings import build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    app_environ,
)
from backend.workers.vault_auditor import AuditSummary, VaultAuditor
from sample_ppt_watch import make_sample_deck as deck
from sample_ppt_watch import make_seed_notes as seed

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLE_VAULT: Final = REPO_ROOT / "sample_vault"
SAMPLE_RAW: Final = REPO_ROOT / "sample_raw_data"
SAMPLE_DECK: Final = deck.DECK_PATH
PROFILE_ID: Final = BUILTIN_PROFILE_ID

TEMPLATES_FOLDER: Final = "99_Templates"
PPT_REVIEW_FOLDER: Final = "00_Inbox/PPT_연결검토"
PPT_IMPORTS_FOLDER: Final = "30_Analysis/PPT_Imports"
PPT_KNOWLEDGE_FOLDER: Final = "30_Analysis/PPT_Knowledge"
DASHBOARDS_FOLDER: Final = "90_Dashboards"
PLACEHOLDER_FILE: Final = ".gitkeep"
NOTE_SUFFIX: Final = ".md"
CANDIDATE_TYPE: Final = "ppt_link_candidate"
WORKER_OUTPUT_TYPES: Final = frozenset({"ppt_import", "ppt_knowledge", "weekly_audit"})
UNCERTAIN_MARK: Final = "⟦?⟧"
REMOVED_SAMPLE_WORDS: Final = ("graphene", "raman", "twisted bilayer", "그래핀", "라만")
"""Words of the graphene sample that the app no longer ships (D-33)."""

# 07 6.3: note counts per type of the sample.
EXPECTED_COUNTS: Final[Mapping[str, int]] = {
    "codebase": 1,
    "sim_protocol": 1,
    "system": 2,
    "sim_input": 2,
    "sim_run": 2,
    "sim_analysis": 1,
    "project": 1,
    "literature_import": 1,
    "literature": 1,
    "concept": 4,
    CANDIDATE_TYPE: 1,
}
EXPECTED_NAMES: Final = frozenset(
    {
        "CODE-gromacs",
        "SPR-npt298-v1",
        "SYS-001",
        "SYS-002",
        "INP-261110-01",
        "INP-261110-02",
        "SIM-261112-01",
        "SIM-261112-02",
        "SAN-261115-01",
        "apoE2–FH 복합체 안정성",
        "@chernyaeva2023apoe.import",
        "@chernyaeva2023apoe",
        "RMSD",
        "Radius of gyration",
        "Heat capacity from fluctuations",
        "Isothermal compressibility",
    }
)
PROCESSED_RUN: Final = "SIM-261112-01"
RAW_RUN: Final = "SIM-261112-02"
RUN_OBSERVABLE: Final = "potential_kJmol"
RUN_KIND: Final = "md"
RUN_CSVS: Final[Mapping[str, str]] = {
    PROCESSED_RUN: "apoe-fh/c36_clust5_4.csv",
    RAW_RUN: "apoe-fh/ff14sb_clust5_4.csv",
}
PRACTICE_CSV: Final = "apoe-fh/practice.csv"
RUN_CSV_ROWS: Final = 2501
N_ATOMS: Final = 170210
PUBLISHED_STEPS: Final = 125_000_000  # 250 ns at 2 fs
SYSTEM_FORCE_FIELDS: Final = {"SYS-001": "CHARMM36m", "SYS-002": "Amber ff14SB"}
SYSTEM_WITH_STRUCTURE: Final = "SYS-001"
ANALYSIS_NOTE: Final = "SAN-261115-01"
QUARTERS: Final = 4
QUARTER_DECIMALS: Final = 2
QUARTER_ROWS: Final[Mapping[str, str]] = {
    "FH RMSD(apoE2 맞춤) 네 구간 평균 (nm)": "rmsd_fh_fit_apoe_nm",
    "회전 반경 네 구간 평균 (nm)": "rg_nm",
}
HUB_MERMAID_BLOCKS: Final = 1
HUB_MIN_RESOLVED_LINKS: Final = 3
DECK_SLIDES: Final = 6
DECK_HIDDEN_SLIDES: Final = 1
DECK_TARGET_ENTITY_TYPE: Final = "system"
SEED_CANDIDATE_REASON_PREFIX: Final = "샘플 데이터"
LITERATURE_IMPORT_ORIGIN: Final = "api:templates.batch"
LICENSE_MARKERS: Final = ("CC BY 4.0", "10.5281/zenodo.7533587", "가공본")
TABLE_ROW: Final = re.compile(r"^\|(.+)\|\s*$")
NUMBER: Final = re.compile(r"-?\d+(?:\.\d+)?")

FENCE_LINE: Final = "---"
BOM: Final = "\ufeff"
CODE_FENCE: Final = re.compile(r"^(```+|~~~+)")
MERMAID_FENCE: Final = re.compile(r"^(```+|~~~+)\s*mermaid\s*$")
INLINE_CODE: Final = re.compile(r"(`+)(?:(?!\1).)+?\1")
WIKILINK: Final = re.compile(r"!?\[\[([^\]]*)\]\]")
DISPLAY_MATH: Final = re.compile(r"\$\$.+?\$\$", re.DOTALL)
INLINE_MATH: Final = re.compile(r"(?<![\$\\])\$[^\s$][^$\n]*?\$(?!\$)")
HANGUL: Final = re.compile(r"[가-힣]")


# --- note parsing ---------------------------------------------------------------------


@dataclass(frozen=True)
class SeedNote:
    rel: str  # vault-relative, "/" separated
    name: str  # basename without ".md"
    frontmatter_text: str | None
    body: str
    properties: dict[str, Any]
    yaml_error: str | None

    @property
    def note_type(self) -> str | None:
        value = self.properties.get("type")
        return value if isinstance(value, str) else None


def split_frontmatter(text: str) -> tuple[str | None, str]:
    """Split like 02 2.1: a first ``---`` line opens, the next ``---`` closes."""
    text = text.removeprefix(BOM)
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip() != FENCE_LINE:
        return None, text
    for index in range(1, len(lines)):
        if lines[index].rstrip() == FENCE_LINE:
            return "".join(lines[1:index]), "".join(lines[index + 1 :])
    return None, text


def parse_properties(frontmatter_text: str | None) -> tuple[dict[str, Any], str | None]:
    if frontmatter_text is None:
        return {}, "no frontmatter"
    try:
        data = yaml.safe_load(frontmatter_text)
    except yaml.YAMLError as error:
        return {}, str(error)
    if data is None:
        return {}, None
    if not isinstance(data, dict):
        return {}, "frontmatter is not a mapping"
    return data, None


def name_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def is_empty(value: object) -> bool:
    """01 3.1: missing, null, "", [] and the uncertainty mark are empty."""
    return value is None or value in ("", [], UNCERTAIN_MARK)


def clean_link_target(raw: str) -> str:
    """Drop ``|alias``, ``#heading`` and ``^block`` like Obsidian (01 4)."""
    return re.split(r"[|#^]", raw, maxsplit=1)[0].strip()


def strip_code(body: str) -> str:
    """Remove fenced code blocks and inline code spans."""
    kept: list[str] = []
    open_fence: str | None = None
    for line in body.splitlines():
        fence = CODE_FENCE.match(line)
        if open_fence is None and fence:
            open_fence = fence.group(1)[0] * len(fence.group(1))
            continue
        if open_fence is not None:
            if line.strip().startswith(open_fence):
                open_fence = None
            continue
        kept.append(INLINE_CODE.sub("", line))
    return "\n".join(kept)


def body_link_targets(body: str) -> list[str]:
    return [clean_link_target(m) for m in WIKILINK.findall(strip_code(body))]


def property_link_targets(properties: Mapping[str, Any]) -> list[str]:
    targets: list[str] = []
    for value in properties.values():
        items = value if isinstance(value, list) else [value]
        targets.extend(
            clean_link_target(m)
            for item in items
            if isinstance(item, str)
            for m in WIKILINK.findall(item)
        )
    return targets


def flat_value_problem(key: str, value: object) -> str | None:
    scalars = (str, int, float, bool, type(None), dt.date)
    if isinstance(value, list):
        if all(isinstance(item, scalars) for item in value):
            return None
        return f"{key}: list holds a collection"
    if isinstance(value, scalars):
        return None
    return f"{key}: nested {type(value).__name__}"


def unquoted_wikilink_lines(frontmatter_text: str) -> list[str]:
    return [
        line
        for line in frontmatter_text.splitlines()
        if line.count("[[") != line.count('"[[')
    ]


def date_valued_keys(properties: Mapping[str, Any]) -> list[str]:
    def is_date(value: object) -> bool:
        return isinstance(value, dt.date)

    return [
        key
        for key, value in properties.items()
        if is_date(value) or (isinstance(value, list) and any(map(is_date, value)))
    ]


def mentions_name(text: str, name: str) -> bool:
    """03 4.4: a match whose neighbouring characters are not letters or digits."""
    for match in re.finditer(re.escape(name), text):
        before = text[match.start() - 1] if match.start() > 0 else ""
        after = text[match.end()] if match.end() < len(text) else ""
        if not before.isalnum() and not after.isalnum():
            return True
    return False


# --- deck parsing ---------------------------------------------------------------------


def shape_texts(shapes: Iterable[Any]) -> Iterator[str]:
    """Text of shapes in document order, groups recursively, tables by row (03 4.2)."""
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from shape_texts(shape.shapes)
            continue
        if shape.has_text_frame:
            yield shape.text_frame.text.replace("\x0b", "\n")
        if getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                yield " | ".join(cell.text for cell in row.cells)


def slide_text(slide: Slide) -> str:
    parts = list(shape_texts(slide.shapes))
    if slide.has_notes_slide:
        parts.append(slide.notes_slide.notes_text_frame.text)
    return "\n".join(parts)


def is_hidden_slide(slide: Slide) -> bool:
    return slide._element.get("show") == "0"


# --- seed notes -----------------------------------------------------------------------


def _vault_rel(path: Path, root: Path = SAMPLE_VAULT) -> str:
    return path.relative_to(root).as_posix()


def _vault_files(root: Path = SAMPLE_VAULT) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(root).parts)
        and "__pycache__" not in path.parts
    )


@cache
def seed_notes(root: Path = SAMPLE_VAULT) -> tuple[SeedNote, ...]:
    """Every Markdown note of a seed folder outside the templates folder."""
    notes: list[SeedNote] = []
    for path in _vault_files(root):
        rel = _vault_rel(path, root)
        if path.suffix != NOTE_SUFFIX or rel.startswith(f"{TEMPLATES_FOLDER}/"):
            continue
        frontmatter_text, body = split_frontmatter(path.read_text(encoding="utf-8"))
        properties, error = parse_properties(frontmatter_text)
        notes.append(
            SeedNote(rel, path.stem, frontmatter_text, body, properties, error)
        )
    return tuple(notes)


def notes_of_type(note_type: str) -> list[SeedNote]:
    return [note for note in seed_notes() if note.note_type == note_type]


def note_named(name: str) -> SeedNote:
    [note] = [note for note in seed_notes() if note.name == name]
    return note


@cache
def resolvable_keys() -> frozenset[str]:
    keys: set[str] = set()
    for path in _vault_files():
        rel = _vault_rel(path)
        keys.update({rel, path.name})
        if path.suffix == NOTE_SUFFIX:
            keys.update({rel.removesuffix(NOTE_SUFFIX), path.stem})
    return frozenset(name_key(key) for key in keys)


def resolves(target: str) -> bool:
    return name_key(target) in resolvable_keys()


def path_fields(note_type: str | None) -> list[str]:
    entity = seed.load_profile().entities.get(note_type or "")
    if entity is None:
        return []
    return [field.key for field in entity.fields if field.type == "path"]


@cache
def deck_slide_texts() -> tuple[str, ...]:
    return tuple(slide_text(slide) for slide in Presentation(str(SAMPLE_DECK)).slides)


def csv_column(rel: str, column: str) -> np.ndarray:
    with (SAMPLE_RAW / rel).open(encoding="utf-8", newline="") as handle:
        return np.array([float(row[column]) for row in csv.DictReader(handle)])


def table_cells(body: str, label: str) -> list[str]:
    """The cells after the first one of the Markdown table row labelled ``label``."""
    for line in body.splitlines():
        match = TABLE_ROW.match(line)
        if match is None:
            continue
        cells = [cell.strip() for cell in match.group(1).split("|")]
        if cells[0] == label:
            return cells[1:]
    raise AssertionError(f"no table row {label!r}")


@pytest.fixture
def seeded_ctx(tmp_path: Path) -> Iterator[AppContext]:
    """An app context over an empty vault seeded from ``sample_vault/``."""
    folders = [tmp_path / name for name in ("vault", "state", "user_profiles")]
    for folder in folders:
        folder.mkdir()
    ctx = build_context(build_settings(app_environ(*folders)))
    try:
        ctx.start_index()
        assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield ctx
    finally:
        ctx.close()


# --- vault shape ----------------------------------------------------------------------


def test_seed_contains_no_git_repository() -> None:
    assert [p for p in SAMPLE_VAULT.rglob(".git") if p.name == ".git"] == []


def test_seed_note_counts_match_contract() -> None:
    counts = Counter(note.note_type for note in seed_notes())
    assert dict(counts) == dict(EXPECTED_COUNTS)


def test_seed_note_names_match_contract() -> None:
    names = {note.name for note in seed_notes() if note.note_type != CANDIDATE_TYPE}
    assert names == EXPECTED_NAMES


def test_seed_frontmatter_is_flat_quoted_yaml() -> None:
    problems: list[str] = []
    for note in seed_notes():
        if note.yaml_error is not None:
            problems.append(f"{note.rel}: {note.yaml_error}")
            continue
        problems.extend(
            f"{note.rel}: {problem}"
            for key, value in note.properties.items()
            if (problem := flat_value_problem(str(key), value)) is not None
        )
        assert note.frontmatter_text is not None
        problems.extend(
            f"{note.rel}: unquoted {line.strip()}"
            for line in unquoted_wikilink_lines(note.frontmatter_text)
        )
        problems.extend(
            f"{note.rel}: date {k}" for k in date_valued_keys(note.properties)
        )
    assert problems == []


def test_seed_notes_sit_in_their_entity_folders() -> None:
    profile = seed.load_profile()
    problems: list[str] = []
    for note in seed_notes():
        entity = profile.entities.get(note.note_type or "")
        if entity is None:
            continue
        folder = entity.folder
        for role, path in profile.folders.items():
            folder = folder.replace(f"{{{role}}}", path)
        if not note.rel.startswith(f"{folder}/"):
            problems.append(f"{note.rel}: not in {folder}")
        if entity.id_pattern and not re.fullmatch(entity.id_pattern, note.name):
            problems.append(f"{note.rel}: name does not match {entity.id_pattern}")
    assert problems == []


def test_seed_has_no_worker_outputs() -> None:
    assert [n.rel for n in seed_notes() if n.note_type in WORKER_OUTPUT_TYPES] == []
    for folder in (PPT_IMPORTS_FOLDER, PPT_KNOWLEDGE_FOLDER):
        contents = [
            _vault_rel(p)
            for p in (SAMPLE_VAULT / folder).rglob("*")
            if p.is_file() and p.name != PLACEHOLDER_FILE
        ]
        assert contents == [], folder


def test_seed_every_wikilink_resolves() -> None:
    unresolved = sorted(
        f"{note.rel}: [[{target}]]"
        for note in seed_notes()
        for target in (
            *property_link_targets(note.properties),
            *body_link_targets(note.body),
        )
        if target and not resolves(target)
    )
    assert unresolved == []


def test_seed_and_deck_mention_no_word_of_the_removed_graphene_sample() -> None:
    texts = {
        **{note.rel: f"{note.frontmatter_text}\n{note.body}" for note in seed_notes()},
        SAMPLE_DECK.name: "\n".join(deck_slide_texts()),
    }
    leaks = sorted(
        f"{rel}: {word}"
        for rel, text in texts.items()
        for word in REMOVED_SAMPLE_WORDS
        if word in text.casefold()
    )
    assert leaks == []


def test_seed_audit_in_the_app_finds_only_the_designed_items(
    seeded_ctx: AppContext,
) -> None:
    """The app's own checks (01 chapter 5, 03 6.2) on the seeded vault."""
    report = VaultAuditor(seeded_ctx).report()

    assert report.profile == PROFILE_ID
    assert report.summary == AuditSummary(pending_analysis=1, pending_candidates=1)


# --- computational-sim notes ----------------------------------------------------------


def test_systems_record_the_published_composition() -> None:
    for name, force_field in SYSTEM_FORCE_FIELDS.items():
        props = note_named(name).properties
        assert props["force_field"] == force_field
        assert props["n_atoms"] == N_ATOMS
        assert props["water_model"] == "TIP3P"
        assert props["status"] == "in_use"
    structure = note_named(SYSTEM_WITH_STRUCTURE).properties["structure_path"]
    assert structure.endswith(".pdb")
    others = [n for n in SYSTEM_FORCE_FIELDS if n != SYSTEM_WITH_STRUCTURE]
    assert all(is_empty(note_named(n).properties["structure_path"]) for n in others)


def test_inputs_count_the_published_steps() -> None:
    for note in notes_of_type("sim_input"):
        props = note.properties
        assert props["n_steps"] == PUBLISHED_STEPS
        assert (props["ensemble"], props["temperature_K"]) == ("NPT", 298)
        assert (props["pressure_bar"], props["timestep_fs"]) == (1, 2)


def test_runs_are_md_with_only_the_ff14sb_run_raw() -> None:
    runs = {note.name: note.properties for note in notes_of_type("sim_run")}
    assert {props["kind"] for props in runs.values()} == {RUN_KIND}
    assert {props["observable"] for props in runs.values()} == {RUN_OBSERVABLE}
    assert {name: props["data_path"] for name, props in runs.items()} == RUN_CSVS
    assert [n for n, props in runs.items() if props["status"] == "raw"] == [RAW_RUN]
    assert runs[PROCESSED_RUN]["status"] == "processed"
    assert runs[PROCESSED_RUN]["quality"] == "ok"


def test_processed_run_holds_a_fresh_plugin_run(tmp_path: Path) -> None:
    path = SAMPLE_VAULT / seed.PROCESSED_RUN_REL
    text = path.read_text(encoding="utf-8")

    assert seed.processed_run_text(text, PROCESSED_RUN, tmp_path) == text
    _, plugin = seed.analysis_of(seed.load_profile())
    props = note_named(PROCESSED_RUN).properties
    assert all(
        isinstance(props[key], float) and math.isfinite(props[key])
        for key in plugin.output_fields
    )


def test_raw_run_analyses_to_quality_ok_with_every_output(tmp_path: Path) -> None:
    note = note_named(RAW_RUN)
    _, plugin = seed.analysis_of(seed.load_profile())

    result = seed.run_plugin(
        plugin,
        note_name=note.name,
        properties=dict(note.properties),
        data_path=SAMPLE_RAW / RUN_CSVS[RAW_RUN],
        output_dir=tmp_path,
    )

    assert result.quality == "ok", result.quality_reasons
    assert set(plugin.output_fields) <= set(result.fields)
    assert all(math.isfinite(result.fields[key]) for key in plugin.output_fields)


def test_analysis_quarter_means_come_from_the_csvs() -> None:
    body = note_named(ANALYSIS_NOTE).body
    for label, column in QUARTER_ROWS.items():
        cells = table_cells(body, label)
        for cell, run in zip(cells, (PROCESSED_RUN, RAW_RUN), strict=True):
            values = csv_column(RUN_CSVS[run], column)
            expected = [
                round(float(np.mean(part)), QUARTER_DECIMALS)
                for part in np.array_split(values, QUARTERS)
            ]
            written = [float(number) for number in NUMBER.findall(cell)]
            assert written == expected, (label, run)


# --- raw data -------------------------------------------------------------------------


def test_source_record_and_run_csvs_exist() -> None:
    assert (SAMPLE_RAW / "SOURCE.md").is_file()
    for rel in RUN_CSVS.values():
        assert csv_column(rel, "time").size == RUN_CSV_ROWS


def test_every_filled_path_field_exists_under_raw_root() -> None:
    problems: list[str] = []
    for note in seed_notes():
        for key in path_fields(note.note_type):
            value = note.properties.get(key)
            if is_empty(value):
                continue
            if not isinstance(value, str) or value.startswith(("/", "~")):
                problems.append(f"{note.rel}: {key} is not relative: {value!r}")
            elif "\\" in value or ".." in value.split("/"):
                problems.append(f"{note.rel}: {key} is not a clean path: {value!r}")
            elif not (SAMPLE_RAW / value).is_file():
                problems.append(f"{note.rel}: {key} {value!r} does not exist")
    assert problems == []


def test_practice_csv_exists_and_no_note_points_to_it() -> None:
    assert (SAMPLE_RAW / PRACTICE_CSV).is_file()
    pointing = [
        note.rel
        for note in seed_notes()
        for key in path_fields(note.note_type)
        if note.properties.get(key) == PRACTICE_CSV
    ]
    assert pointing == []


# --- common entities ------------------------------------------------------------------


def test_project_hub_has_one_mermaid_block_a_formula_and_resolvable_links() -> None:
    [hub] = notes_of_type("project")
    mermaid = [line for line in hub.body.splitlines() if MERMAID_FENCE.match(line)]
    assert len(mermaid) == HUB_MERMAID_BLOCKS
    prose = strip_code(hub.body)
    assert DISPLAY_MATH.search(prose) or INLINE_MATH.search(prose)
    resolved = {name_key(t) for t in body_link_targets(hub.body) if resolves(t)}
    assert len(resolved) >= HUB_MIN_RESOLVED_LINKS
    for key in ("key_literature", "key_measurements", "key_analyses", "key_concepts"):
        assert hub.properties[key], key


def test_literature_import_is_what_the_bibtex_import_writes(
    tmp_path: Path,
) -> None:
    path = SAMPLE_VAULT / seed.LITERATURE_IMPORT_REL

    assert seed.literature_import_text(tmp_path) == path.read_text(encoding="utf-8")


def test_literature_import_carries_unedited_import_stamps() -> None:
    [note] = notes_of_type("literature_import")
    assert note.properties["title"] == deck.LITERATURE_TITLE
    assert note.properties["generated_by"] == LITERATURE_IMPORT_ORIGIN
    assert note.properties["body_sha256"] == body_sha256(note.body)


def test_literature_note_names_source_and_license() -> None:
    [note] = notes_of_type("literature")
    assert all(marker in note.body for marker in LICENSE_MARKERS)


def test_concepts_define_their_quantity_with_a_formula() -> None:
    for note in notes_of_type("concept"):
        assert DISPLAY_MATH.search(strip_code(note.body)), note.rel


def test_lineage_canvas_is_the_app_export(tmp_path: Path) -> None:
    path = SAMPLE_VAULT / seed.LINEAGE_CANVAS_REL
    data = path.read_bytes()

    assert seed.lineage_canvas_text(tmp_path).encode("utf-8") == data
    document = loads_canvas(data)
    assert find_violations(document) == []
    files = [node["file"] for node in document["nodes"] if node["type"] == "file"]
    assert len(files) == sum(EXPECTED_COUNTS[t] for t in seed.LINEAGE_TYPES)
    assert all((SAMPLE_VAULT / file).is_file() for file in files)


# --- sample deck ----------------------------------------------------------------------


def test_deck_has_six_slides_with_the_third_hidden() -> None:
    slides = list(Presentation(str(SAMPLE_DECK)).slides)
    assert len(slides) == DECK_SLIDES
    hidden = [n for n, s in enumerate(slides, start=1) if is_hidden_slide(s)]
    assert hidden == [deck.HIDDEN_SLIDE_NUMBER]
    assert len(hidden) == DECK_HIDDEN_SLIDES


def test_deck_mentions_exactly_one_entity_id_which_is_a_system() -> None:
    text = "\n".join((SAMPLE_DECK.stem, *deck_slide_texts()))
    targets = {t.entity for t in seed.load_profile().ppt_target_entities}
    mentioned = sorted(
        (note.name, note.note_type)
        for note in seed_notes()
        if note.note_type in targets and mentions_name(text, note.name)
    )
    assert mentioned == [(deck.SYSTEM_ID, DECK_TARGET_ENTITY_TYPE)]


def test_deck_slides_have_their_roles() -> None:
    texts = deck_slide_texts()
    assert deck.CONCEPT_WIKILINK in texts[deck.OVERVIEW_SLIDE_NUMBER - 1]
    [literature_import] = notes_of_type("literature_import")
    title = str(literature_import.properties["title"])
    assert title in texts[deck.LITERATURE_SLIDE_NUMBER - 1]
    korean = Presentation(str(SAMPLE_DECK)).slides[deck.KOREAN_SLIDE_NUMBER - 1]
    assert HANGUL.search(korean.notes_slide.notes_text_frame.text)
    assert HANGUL.search(texts[deck.KOREAN_SLIDE_NUMBER - 1])
    assert deck.SEED_EVIDENCE_SENTENCE in texts[deck.SEED_SLIDE_NUMBER - 1]
    unrelated = texts[deck.UNRELATED_SLIDE_NUMBER - 1]
    assert "[[" not in unrelated
    assert not any(mentions_name(unrelated, note.name) for note in seed_notes())


# --- seed candidate -------------------------------------------------------------------


def test_seed_candidate_links_fifth_slide_to_the_compressibility_concept() -> None:
    [candidate] = notes_of_type(CANDIDATE_TYPE)
    assert candidate.rel.startswith(f"{PPT_REVIEW_FOLDER}/")
    props = candidate.properties
    assert props["decision"] == "pending"
    assert props["link_method"] == "llm_inferred"
    assert props["invalidated"] is False
    assert str(props["reason"]).startswith(SEED_CANDIDATE_REASON_PREFIX)
    assert props["slide_number"] == deck.SEED_SLIDE_NUMBER
    assert props["target_note"] == deck.SEED_TARGET_NOTE
    assert note_named(deck.SEED_TARGET_NOTE).note_type == "concept"
    assert props["source_path"] == deck.DECK_SOURCE_PATH


def test_seed_candidate_file_is_derived_from_the_committed_deck() -> None:
    record = deck.seed_candidate_record(SAMPLE_DECK)
    path = deck.seed_candidate_path(record, SAMPLE_VAULT)

    assert [n.rel for n in notes_of_type(CANDIDATE_TYPE)] == [_vault_rel(path)]
    assert path.read_bytes() == deck.seed_candidate_text(record).encode("utf-8")


def test_seed_candidate_carries_unedited_track_b_stamps() -> None:
    [candidate] = notes_of_type(CANDIDATE_TYPE)
    assert candidate.properties["generated_by"] == "llm:track_b"
    assert candidate.properties["body_sha256"] == body_sha256(candidate.body)


def test_deck_builder_builds_six_slides_with_fixed_properties() -> None:
    prs = deck.build_deck()
    assert len(prs.slides) == DECK_SLIDES
    assert prs.core_properties.created == deck.DECK_TIMESTAMP
    assert prs.core_properties.title == deck.DECK_TITLE


def test_sample_deck_name_is_the_deck_stem() -> None:
    assert deck.sample_deck_name() == SAMPLE_DECK.stem


def test_write_deck_and_candidate_write_into_given_paths(tmp_path: Path) -> None:
    written = deck.write_deck(tmp_path / "deck.pptx")
    candidate = deck.write_seed_candidate(written, tmp_path / "vault")

    assert len(Presentation(str(written)).slides) == DECK_SLIDES
    assert candidate.is_relative_to(tmp_path / "vault" / PPT_REVIEW_FOLDER)
    assert candidate.read_text(encoding="utf-8").startswith("---\n")


def test_seed_write_text_creates_parent_folders(tmp_path: Path) -> None:
    path = seed.write_text("a/b/c.md", "x\n", tmp_path)
    assert path.read_bytes() == b"x\n"


def test_field_types_map_every_run_field() -> None:
    profile = seed.load_profile()
    types = seed.field_types(profile.entities["sim_run"])
    assert types["obs_mean"] == "number"
    assert types["data_path"] == "path"


def test_deck_args_candidate_only_flag_is_parsed() -> None:
    assert deck.parse_args(["--candidate-only"]).candidate_only is True
    assert deck.parse_args([]).candidate_only is False
