"""The sample data contract (docs 07 6.3, D-27, D-08, D-13, D-16).

``sample_vault/`` is the seed copied into an empty vault on first start,
``sample_raw_data/`` is the default raw root and ``sample_ppt_watch/`` the default
PPT watch folder. The counts here are the contract; the end-to-end scenarios of
07 6.1 rely on them.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

import jsonschema
import pytest
import yaml
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.slide import Slide

from backend.core.note_file import body_sha256
from backend.plugin_api import AnalysisContext, BaseAnalysisPlugin
from sample_ppt_watch.make_sample_deck import (
    seed_candidate_path,
    seed_candidate_record,
    seed_candidate_text,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLE_VAULT: Final = REPO_ROOT / "sample_vault"
SAMPLE_RAW: Final = REPO_ROOT / "sample_raw_data"
SAMPLE_PPT_WATCH: Final = REPO_ROOT / "sample_ppt_watch"
SAMPLE_DECK: Final = SAMPLE_PPT_WATCH / "TBG" / "LabMeeting-261006.pptx"
PROFILES_DIR: Final = REPO_ROOT / "profiles"
CANVAS_SCHEMA: Final = (
    REPO_ROOT / "backend" / "core" / "schemas" / "jsoncanvas-1.0.schema.json"
)

BUILTIN_IDS: Final = ("evidence-lab", "device-lineage-eln", "computational-sim")

# Role folders shared by the three built-ins (01 2.2).
PPT_REVIEW_FOLDER: Final = "00_Inbox/PPT_연결검토"
PPT_IMPORTS_FOLDER: Final = "30_Analysis/PPT_Imports"
PPT_KNOWLEDGE_FOLDER: Final = "30_Analysis/PPT_Knowledge"
DASHBOARDS_FOLDER: Final = "90_Dashboards"
TEMPLATES_FOLDER: Final = "99_Templates"
PLACEHOLDER_FILE: Final = ".gitkeep"

# Note types made by the core workers (01 2.3, 03).
CANDIDATE_TYPE: Final = "ppt_link_candidate"
WORKER_OUTPUT_TYPES: Final = frozenset({"ppt_import", "ppt_knowledge", "weekly_audit"})
WEEKLY_AUDIT_PREFIX: Final = "Weekly_Audit_"

# 07 6.3: note counts per type.
EXPECTED_COUNTS: Final[Mapping[str, Mapping[str, int]]] = {
    "common": {"project": 1, "literature_import": 2, "literature": 1, "concept": 3},
    "evidence-lab": {"sample": 2, "measurement": 4, "analysis": 1, "instrument": 1},
    "device-lineage-eln": {
        "protocol": 1,
        "flake": 3,
        "stack": 2,
        "device": 2,
        "cooldown": 2,
        "run": 4,
    },
    "computational-sim": {
        "codebase": 1,
        "sim_protocol": 1,
        "system": 1,
        "sim_input": 1,
        "sim_run": 2,
        "sim_analysis": 1,
    },
}
EXPECTED_TECHNIQUES: Final = {"Raman": 3, "PL": 1}
RAW_STATUS_TECHNIQUE: Final = "Raman"
RAW_STATUS_MEASUREMENTS: Final = 2
RAW_STATUS_RUN_KIND: Final = "IV-gate"
MIN_RAW_RUN_DEVICE_L_NM: Final = 500.0
SIM_RUN_KIND: Final = "md"
DEAD_DEVICE_STATUS: Final = "dead"
# 07 6.3: raw-status notes per raw-root folder (their CSVs are plugin inputs).
RAW_STATUS_FOLDERS: Final = {"raman": 2, "iv": 1, "sim": 1}
PRACTICE_CSV: Final = "raman/practice.csv"
# The tbg LAMMPS CSVs have no NPT columns, so trajectory_summary leaves its
# thermodynamic and structural outputs empty for them (03 3.4).
OUTPUTS_WITHOUT_COLUMNS: Final[Mapping[str, frozenset[str]]] = {
    "computational-sim": frozenset(
        {
            "temperature_mean",
            "pressure_mean",
            "density_mean",
            "energy_drift",
            "rmsd_mean",
            "rg_mean",
            "heat_capacity",
            "compressibility",
        }
    )
}
# 07 6.3: the device that heads top_icrn_short (L < max_L, IcRn filled).
TOP_ICRN_SHORT_DEVICE: Final = "G-JJ-003"
TOP_ICRN_MAX_L_NM: Final = 500.0

HUB_MERMAID_BLOCKS: Final = 1
HUB_MIN_RESOLVED_LINKS: Final = 3
DECK_SLIDES: Final = 6
DECK_HIDDEN_SLIDES: Final = 1
DECK_TARGET_ENTITY_TYPE: Final = "sample"
MIN_QUOTED_TITLE_CHARS: Final = 20
SEED_CANDIDATE_SLIDE: Final = 5
SEED_CANDIDATE_REASON_PREFIX: Final = "샘플 데이터"
UNCERTAIN_MARK: Final = "⟦?⟧"

FENCE_LINE: Final = "---"
BOM: Final = "﻿"
CODE_FENCE: Final = re.compile(r"^(```+|~~~+)")
MERMAID_FENCE: Final = re.compile(r"^(```+|~~~+)\s*mermaid\s*$")
INLINE_CODE: Final = re.compile(r"(`+)(?:(?!\1).)+?\1")
WIKILINK: Final = re.compile(r"!?\[\[([^\]]*)\]\]")
DISPLAY_MATH: Final = re.compile(r"\$\$.+?\$\$", re.DOTALL)
INLINE_MATH: Final = re.compile(r"(?<![\$\\])\$[^\s$][^$\n]*?\$(?!\$)")
HANGUL: Final = re.compile(r"[가-힣]")


# --- seed notes -----------------------------------------------------------------------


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


def vault_rel(path: Path) -> str:
    return path.relative_to(SAMPLE_VAULT).as_posix()


def is_hidden(path: Path) -> bool:
    return any(part.startswith(".") for part in path.relative_to(SAMPLE_VAULT).parts)


def vault_files() -> list[Path]:
    return sorted(
        p for p in SAMPLE_VAULT.rglob("*") if p.is_file() and not is_hidden(p)
    )


@cache
def seed_notes() -> tuple[SeedNote, ...]:
    """Every Markdown note of the seed outside the templates folder (D-12)."""
    notes: list[SeedNote] = []
    for path in vault_files():
        rel = vault_rel(path)
        if path.suffix != ".md" or rel.startswith(f"{TEMPLATES_FOLDER}/"):
            continue
        frontmatter_text, body = split_frontmatter(path.read_text(encoding="utf-8"))
        properties, error = parse_properties(frontmatter_text)
        notes.append(
            SeedNote(rel, path.stem, frontmatter_text, body, properties, error)
        )
    return tuple(notes)


def notes_of_type(note_type: str) -> list[SeedNote]:
    return [note for note in seed_notes() if note.note_type == note_type]


def name_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def notes_by_name() -> dict[str, SeedNote]:
    return {name_key(note.name): note for note in seed_notes()}


def is_empty(value: object) -> bool:
    """01 3.1: missing, null, "", [] and the uncertainty mark are empty."""
    return value is None or value in ("", [], UNCERTAIN_MARK)


def link_target(value: object) -> str | None:
    """The note name inside a ``"[[name]]"`` property value."""
    if not isinstance(value, str):
        return None
    match = WIKILINK.fullmatch(value.strip())
    return clean_link_target(match.group(1)) if match else None


def clean_link_target(raw: str) -> str:
    """Drop ``|alias``, ``#heading`` and ``^block`` like Obsidian (01 4)."""
    return re.split(r"[|#^]", raw, maxsplit=1)[0].strip()


# --- profiles -------------------------------------------------------------------------


@cache
def load_profile(profile_id: str) -> dict[str, Any]:
    path = PROFILES_DIR / profile_id / "profile.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), profile_id
    return data


def entity_owner() -> dict[str, tuple[str, dict[str, Any]]]:
    """Entity type -> (first declaring built-in, definition) in the 01 1.2 order."""
    owners: dict[str, tuple[str, dict[str, Any]]] = {}
    for profile_id in BUILTIN_IDS:
        for entity_type, entity in load_profile(profile_id)["entities"].items():
            owners.setdefault(entity_type, (profile_id, entity))
    return owners


def path_fields(note_type: str | None) -> list[str]:
    owner = entity_owner().get(note_type or "")
    if owner is None:
        return []
    return [f["key"] for f in owner[1].get("fields", []) if f.get("type") == "path"]


def ppt_target_types() -> set[str]:
    return {
        str(target["entity"])
        for profile_id in BUILTIN_IDS
        for target in load_profile(profile_id).get("ppt_target_entities") or []
    }


@dataclass(frozen=True)
class PendingAnalysis:
    profile_id: str
    note: SeedNote
    selector: str
    data_path: str


def pending_analyses() -> list[PendingAnalysis]:
    """Notes whose analysis state is the pending value, per built-in (01 2.5)."""
    pending: list[PendingAnalysis] = []
    for profile_id in BUILTIN_IDS:
        analysis = load_profile(profile_id).get("analysis")
        if not analysis:
            continue
        for note in notes_of_type(analysis["entity"]):
            if (
                note.properties.get(analysis["state_field"])
                != analysis["pending_value"]
            ):
                continue
            selector = str(note.properties.get(analysis["selector_field"]))
            data_path = str(note.properties.get(analysis["data_path_field"]) or "")
            pending.append(PendingAnalysis(profile_id, note, selector, data_path))
    return pending


def plugin_for(profile_id: str, selector: str) -> dict[str, Any]:
    plugins = load_profile(profile_id).get("analysis_plugins") or []
    matching = [p for p in plugins if selector in (p.get("when") or [])]
    assert len(matching) == 1, f"{profile_id}: no single plugin for {selector!r}"
    return matching[0]


def load_plugin(profile_id: str, module: str) -> BaseAnalysisPlugin:
    path = PROFILES_DIR / profile_id / "plugins" / f"{module}.py"
    module_name = f"sample_data_plugin_{profile_id.replace('-', '_')}_{module}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None, path
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded.Plugin()


# --- Markdown helpers -----------------------------------------------------------------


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


@cache
def resolvable_keys() -> frozenset[str]:
    """Names a wikilink may use: note basenames, file names and vault paths."""
    keys: set[str] = set()
    for path in vault_files():
        rel = vault_rel(path)
        keys.update({rel, path.name})
        if path.suffix == ".md":
            keys.update({rel.removesuffix(".md"), path.stem})
    return frozenset(name_key(key) for key in keys)


def resolves(target: str) -> bool:
    return name_key(target) in resolvable_keys()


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


# --- deck helpers ---------------------------------------------------------------------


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


@cache
def deck_slide_texts() -> tuple[str, ...]:
    return tuple(slide_text(slide) for slide in Presentation(str(SAMPLE_DECK)).slides)


# --- vault shape ----------------------------------------------------------------------


def test_sample_vault_contains_no_git_repository() -> None:
    git_entries = [p for p in SAMPLE_VAULT.rglob(".git") if p.name == ".git"]
    assert git_entries == []


def test_seed_note_frontmatter_is_flat_yaml() -> None:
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
    assert problems == []


def test_seed_note_frontmatter_quotes_every_wikilink() -> None:
    problems = [
        f"{note.rel}: {line.strip()}"
        for note in seed_notes()
        if note.frontmatter_text is not None
        for line in unquoted_wikilink_lines(note.frontmatter_text)
    ]
    assert problems == []


def test_seed_note_dates_are_quoted_strings() -> None:
    problems = [
        f"{note.rel}: {key}"
        for note in seed_notes()
        for key in date_valued_keys(note.properties)
    ]
    assert problems == []


def test_seed_note_types_are_declared_by_builtin_profiles() -> None:
    allowed = set(entity_owner()) | {CANDIDATE_TYPE}
    unknown = sorted(
        f"{note.rel}: {note.note_type!r}"
        for note in seed_notes()
        if note.note_type not in allowed
    )
    assert unknown == []


@pytest.mark.parametrize("group", list(EXPECTED_COUNTS))
def test_seed_note_counts_match_contract(group: str) -> None:
    expected = EXPECTED_COUNTS[group]
    counts = Counter(note.note_type for note in seed_notes())
    assert {t: counts.get(t, 0) for t in expected} == dict(expected)


def test_seed_has_no_worker_outputs() -> None:
    worker_notes = sorted(
        note.rel for note in seed_notes() if note.note_type in WORKER_OUTPUT_TYPES
    )
    assert worker_notes == []
    for folder in (PPT_IMPORTS_FOLDER, PPT_KNOWLEDGE_FOLDER):
        contents = sorted(
            vault_rel(p)
            for p in (SAMPLE_VAULT / folder).rglob("*")
            if p.is_file() and p.name != PLACEHOLDER_FILE
        )
        assert contents == [], folder
    audits = sorted((SAMPLE_VAULT / DASHBOARDS_FOLDER).glob(f"{WEEKLY_AUDIT_PREFIX}*"))
    assert audits == []


def test_every_seed_wikilink_resolves_to_an_existing_note() -> None:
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


# --- common entities ------------------------------------------------------------------


def test_project_hub_has_one_mermaid_block_a_formula_and_resolvable_links() -> None:
    hubs = notes_of_type("project")
    assert len(hubs) == 1
    body = hubs[0].body
    mermaid_blocks = [line for line in body.splitlines() if MERMAID_FENCE.match(line)]
    assert len(mermaid_blocks) == HUB_MERMAID_BLOCKS
    prose = strip_code(body)
    assert DISPLAY_MATH.search(prose) or INLINE_MATH.search(prose), "no formula"
    resolved = {name_key(t) for t in body_link_targets(body) if t and resolves(t)}
    assert len(resolved) >= HUB_MIN_RESOLVED_LINKS


# --- evidence-lab ---------------------------------------------------------------------


def test_evidence_lab_measurements_match_techniques_and_raw_status() -> None:
    measurements = notes_of_type("measurement")
    techniques = Counter(note.properties.get("technique") for note in measurements)
    assert dict(techniques) == EXPECTED_TECHNIQUES
    raw = [note for note in measurements if note.properties.get("status") == "raw"]
    assert len(raw) == RAW_STATUS_MEASUREMENTS
    assert {note.properties.get("technique") for note in raw} == {RAW_STATUS_TECHNIQUE}


# --- device-lineage-eln ---------------------------------------------------------------


def device_l_nm(device_name: str | None) -> float | None:
    device = notes_by_name().get(name_key(device_name or ""))
    if device is None or device.note_type != "device":
        return None
    value = device.properties.get("L")
    return float(value) if isinstance(value, int | float) else None


def test_device_lineage_has_one_dead_device_with_a_death_cause() -> None:
    devices = notes_of_type("device")
    dead = [d for d in devices if d.properties.get("status") == DEAD_DEVICE_STATUS]
    assert len(dead) == 1
    assert not is_empty(dead[0].properties.get("death_cause"))


def test_device_lineage_only_raw_run_is_iv_gate_on_a_long_device() -> None:
    raw_runs = [r for r in notes_of_type("run") if r.properties.get("status") == "raw"]
    assert len(raw_runs) == 1
    run = raw_runs[0]
    assert run.properties.get("kind") == RAW_STATUS_RUN_KIND
    length = device_l_nm(link_target(run.properties.get("device")))
    assert length is not None and length >= MIN_RAW_RUN_DEVICE_L_NM


def top_icrn_short_ranking(max_l_nm: float) -> list[tuple[float, str]]:
    """Python reading of preset 1 of 01 9.4: best IcRn per short device."""
    best: dict[str, float] = {}
    for run in notes_of_type("run"):
        device_name = link_target(run.properties.get("device"))
        icrn = run.properties.get("IcRn")
        length = device_l_nm(device_name)
        if device_name is None or length is None or length >= max_l_nm:
            continue
        if isinstance(icrn, bool) or not isinstance(icrn, int | float):
            continue
        best[device_name] = max(best.get(device_name, -math.inf), float(icrn))
    return sorted((-icrn, name) for name, icrn in best.items())


def test_top_icrn_short_first_row_is_the_named_device() -> None:
    ranking = top_icrn_short_ranking(TOP_ICRN_MAX_L_NM)
    assert ranking, "no short device has a run with IcRn"
    assert ranking[0][1] == TOP_ICRN_SHORT_DEVICE


def test_lineage_canvas_validates_against_schema_and_file_nodes_exist() -> None:
    canvases = sorted((SAMPLE_VAULT / DASHBOARDS_FOLDER).glob("*.canvas"))
    assert len(canvases) == 1
    canvas = json.loads(canvases[0].read_text(encoding="utf-8"))
    schema = json.loads(CANVAS_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(canvas)
    file_nodes = [n for n in canvas.get("nodes", []) if n.get("type") == "file"]
    assert file_nodes, "the lineage canvas has no note nodes"
    missing = [
        n["file"] for n in file_nodes if not (SAMPLE_VAULT / n["file"]).is_file()
    ]
    assert missing == []


# --- computational-sim ----------------------------------------------------------------


def test_computational_sim_runs_are_md_with_one_raw() -> None:
    runs = notes_of_type("sim_run")
    assert {run.properties.get("kind") for run in runs} == {SIM_RUN_KIND}
    raw = [run for run in runs if run.properties.get("status") == "raw"]
    assert len(raw) == 1


# --- sample_raw_data ------------------------------------------------------------------


def test_every_filled_raw_path_exists_under_sample_raw_data() -> None:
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
            elif not (SAMPLE_RAW / value).exists():
                problems.append(f"{note.rel}: {key} {value!r} does not exist")
    assert problems == []


def test_raw_status_notes_point_to_the_contract_folders() -> None:
    pending = pending_analyses()
    folders = Counter(item.data_path.split("/", 1)[0] for item in pending)
    assert dict(folders) == RAW_STATUS_FOLDERS


def test_raw_status_csvs_analyse_to_quality_ok(tmp_path: Path) -> None:
    pending = pending_analyses()
    assert pending
    for index, item in enumerate(pending):
        plugin_spec = plugin_for(item.profile_id, item.selector)
        plugin = load_plugin(item.profile_id, plugin_spec["module"])
        output_dir = tmp_path / str(index)
        output_dir.mkdir()
        result = plugin.run(
            AnalysisContext(
                note_name=item.note.name,
                note_type=str(item.note.note_type),
                selector=item.selector,
                data_path=SAMPLE_RAW / item.data_path,
                properties=dict(item.note.properties),
                params=plugin_spec.get("params") or {},
                output_dir=output_dir,
            )
        )
        assert result.quality == "ok", (item.note.rel, result.quality_reasons)
        absent = OUTPUTS_WITHOUT_COLUMNS.get(item.profile_id, frozenset())
        assert absent.isdisjoint(result.fields), item.note.rel
        for field_key in plugin_spec["output_fields"]:
            if field_key in absent:
                continue
            value = result.fields.get(field_key)
            assert value is not None and math.isfinite(value), (
                item.note.rel,
                field_key,
            )


def test_practice_csv_exists_and_no_note_points_to_it() -> None:
    assert (SAMPLE_RAW / PRACTICE_CSV).is_file()
    pointing = sorted(
        note.rel
        for note in seed_notes()
        for key in path_fields(note.note_type)
        if note.properties.get(key) == PRACTICE_CSV
    )
    assert pointing == []


# --- sample deck ----------------------------------------------------------------------


def test_sample_deck_has_six_slides_with_one_hidden() -> None:
    slides = list(Presentation(str(SAMPLE_DECK)).slides)
    assert len(slides) == DECK_SLIDES
    assert sum(is_hidden_slide(slide) for slide in slides) == DECK_HIDDEN_SLIDES


def test_sample_deck_mentions_exactly_one_entity_id_which_is_a_sample() -> None:
    text = "\n".join((SAMPLE_DECK.stem, *deck_slide_texts()))
    target_types = ppt_target_types()
    mentioned = sorted(
        (note.name, note.note_type)
        for note in seed_notes()
        if note.note_type in target_types and mentions_name(text, note.name)
    )
    assert len(mentioned) == 1, mentioned
    assert mentioned[0][1] == DECK_TARGET_ENTITY_TYPE


def test_sample_deck_links_a_concept_and_quotes_a_literature_title() -> None:
    texts = deck_slide_texts()
    concept_links = {f"[[{note.name}]]" for note in notes_of_type("concept")}
    assert any(link in text for text in texts for link in concept_links)
    titles = [
        str(note.properties.get("title"))
        for note in notes_of_type("literature_import")
        if len(str(note.properties.get("title") or "")) >= MIN_QUOTED_TITLE_CHARS
    ]
    assert any(title in text for text in texts for title in titles)


def test_sample_deck_has_a_slide_with_korean_text() -> None:
    assert any(HANGUL.search(text) for text in deck_slide_texts())


def test_seed_candidate_links_fifth_slide_to_a_concept() -> None:
    candidates = notes_of_type(CANDIDATE_TYPE)
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.rel.startswith(f"{PPT_REVIEW_FOLDER}/")
    props = candidate.properties
    assert props.get("decision") == "pending"
    assert props.get("link_method") == "llm_inferred"
    assert props.get("invalidated") is False
    assert str(props.get("reason", "")).startswith(SEED_CANDIDATE_REASON_PREFIX)
    assert props.get("slide_number") == SEED_CANDIDATE_SLIDE
    target = notes_by_name().get(name_key(str(props.get("target_note"))))
    assert target is not None and target.note_type == "concept"
    evidence = str(props.get("evidence_sentence") or "")
    assert evidence and evidence in deck_slide_texts()[SEED_CANDIDATE_SLIDE - 1]


def test_seed_candidate_file_is_derived_from_the_committed_deck() -> None:
    """07 6.3: the committed deck is the reference for every candidate hash."""
    record = seed_candidate_record(SAMPLE_DECK)
    path = seed_candidate_path(record, SAMPLE_VAULT)

    assert [note.rel for note in notes_of_type(CANDIDATE_TYPE)] == [vault_rel(path)]
    assert path.read_bytes() == seed_candidate_text(record).encode("utf-8")


def test_seed_candidate_carries_unedited_track_b_stamps() -> None:
    candidate = notes_of_type(CANDIDATE_TYPE)[0]
    props = candidate.properties
    assert props.get("generated_by") == "llm:track_b"
    assert props.get("body_sha256") == body_sha256(candidate.body)
