"""End-to-end guardrail scenarios on a seeded vault (develop.md Step 2, 07 7).

develop.md Step 2 asks pytest to show:
1. an ``agent`` cannot delete a note, write ``@citekey.md`` or overwrite a
   machine-owned file a person edited;
2. a ``human`` edit is allowed and ends up in a Git commit;
3. ``.canvas`` files round-trip through ``jsoncanvas``;
4. ``knap validate`` and ``render`` work.

Every write goes through ``VaultWriter`` on a vault seeded from
``sample_vault/`` by ``VaultState`` (02 8.3), with the real profiles,
``config/rules.yaml``, index, audit log and git.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest

from backend.core.guardrails import GuardrailViolationError, WriteOrigin
from backend.core.jsoncanvas import dumps_canvas, loads_canvas
from backend.core.knap_runner import KNAP_BIN, KnapRunner, check_rendered
from backend.core.note_file import body_sha256, parse_note
from backend.core.vault_writer import WriteConflictError
from backend.tests.test_vault_state import run_git
from backend.tests.test_vault_writer import WriterStack, build_stack

HE: Final = WriteOrigin.HUMAN_EDIT
HT: Final = WriteOrigin.HUMAN_TRIGGERED
AG: Final = WriteOrigin.AGENT

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
TEMPLATES: Final = REPO_ROOT / "profiles" / "computational-sim" / "templates"
LIT_IMPORT: Final = "40_Literature/@chernyaeva2023apoe.import.md"
LIT_HUMAN: Final = "40_Literature/@chernyaeva2023apoe.md"
PROJECT_HUB: Final = "70_Projects/apoE2–FH 복합체 안정성.md"
RUN: Final = "25_Sim_Runs/SIM-261112-01.md"
RUN_2: Final = "25_Sim_Runs/SIM-261112-02.md"
SYSTEM_NOTE: Final = "17_Systems/SYS-001.md"
KNOWLEDGE_NAME: Final = "LabMeeting-261118"
KNOWLEDGE: Final = f"30_Analysis/PPT_Knowledge/{KNOWLEDGE_NAME}.md"
KNOWLEDGE_TEXT: Final = (
    '---\ntype: ppt_knowledge\ntitle: "Lab meeting"\n---\n# Lab meeting\n\n'
    "Slide 01 links [[SYS-001]].\n"
)
CANVAS: Final = "90_Dashboards/Simulation lineage.canvas"
NEW_CANVAS: Final = "90_Dashboards/Round trip.canvas"
PLUGIN: Final = "plugin:trajectory_summary"
PLUGIN_OUTPUT_KEYS: Final = frozenset(
    {
        "obs_mean",
        "obs_std",
        "obs_drift",
        "obs_sem",
        "equil_time",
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
CLIPPER: Final = "worker:web_clipper"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def seeded(tmp_path: Path) -> Iterator[WriterStack]:
    built = build_stack(tmp_path)
    yield built
    built.close()


def last_denied(stack: WriterStack) -> tuple[str | None, str | None, str | None]:
    record = [r for r in stack.records() if r.result == "denied"][-1]
    return record.code, record.path, record.origin


# --- 1. what an agent may not do ----------------------------------------------------


def test_agent_trash_of_note_is_delete_forbidden(seeded: WriterStack) -> None:
    original = seeded.read(SYSTEM_NOTE)
    with seeded.writer.batch(AG, "worker:vault_audit", "tidy") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.trash(SYSTEM_NOTE, if_match=sha(original))
    assert caught.value.code == "delete_forbidden"
    assert seeded.read(SYSTEM_NOTE) == original
    assert not (seeded.vault / ".trash").exists()
    assert last_denied(seeded) == ("delete_forbidden", SYSTEM_NOTE, "agent")


@pytest.mark.parametrize(
    ("origin", "detail", "code"),
    [
        (AG, "worker:knowledge_linker", "human_area"),
        (HT, CLIPPER, "human_area"),
        (AG, "llm:track_b", "llm_origin_forbidden"),
    ],
)
def test_non_human_write_of_citekey_note_is_refused(
    seeded: WriterStack, origin: WriteOrigin, detail: str, code: str
) -> None:
    original = seeded.read(LIT_HUMAN)
    new_note = "40_Literature/@javanainen2026force.md"
    with seeded.writer.batch(origin, detail, "literature") as batch:
        with pytest.raises(GuardrailViolationError) as overwrite:
            batch.overwrite(LIT_HUMAN, "---\ntype: literature\n---\nrewritten\n")
        with pytest.raises(GuardrailViolationError) as create:
            batch.create(new_note, "---\ntype: literature\n---\n# new\n")
    assert overwrite.value.code == create.value.code == code
    assert seeded.read(LIT_HUMAN) == original
    assert not (seeded.vault / new_note).exists()


def test_agent_overwrite_of_human_edited_generated_file_is_blocked(
    seeded: WriterStack,
) -> None:
    with seeded.writer.batch(AG, "worker:knowledge_linker", "sync") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
    edited = seeded.read(KNOWLEDGE).decode().replace("Slide 01", "Slide 01 (checked)")
    (seeded.vault / KNOWLEDGE).write_text(edited, encoding="utf-8")
    with seeded.writer.batch(AG, "worker:knowledge_linker", "sync") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT + "\nSlide 02.\n")
    assert caught.value.code == "generated_file_edited"
    assert seeded.read(KNOWLEDGE).decode() == edited
    pending = seeded.vault_state.pending.list()
    assert [entry.path for entry in pending] == [KNOWLEDGE]
    assert "generated_blocked" in seeded.notifier.kinds()


# --- 2. a human edit is allowed and committed ------------------------------------


def test_human_edit_allowed_and_human_commit_created(seeded: WriterStack) -> None:
    current = seeded.read(PROJECT_HUB)
    edited = current.decode() + "\n## 새 메모\n\n사람이 적은 내용.\n"
    with seeded.writer.batch(HE, "api:notes.save", "save note") as batch:
        result = batch.overwrite(PROJECT_HUB, edited, if_match=sha(current))
    assert result.changed
    assert seeded.read(PROJECT_HUB).decode() == edited
    assert seeded.git.human_edits_pending
    info = seeded.writer.commit_human_edits()
    assert info is not None and info.kind == "human"
    assert seeded.log("-1") == ["[human] edits (1 files)"]
    files = run_git(seeded.vault, "show", "--name-only", "--format=", "HEAD")
    assert files.splitlines() == [PROJECT_HUB]
    allowed = [r for r in seeded.records() if r.result == "allowed"][-1]
    assert (allowed.origin, allowed.path, allowed.op) == (
        "human_edit",
        PROJECT_HUB,
        "overwrite",
    )


# --- 3. .canvas round trip through jsoncanvas -------------------------------------


def test_canvas_round_trips_through_jsoncanvas_and_writer(seeded: WriterStack) -> None:
    seeded_bytes = seeded.read(CANVAS)
    document = loads_canvas(seeded_bytes)
    text = dumps_canvas(document)
    with seeded.writer.batch(HE, "api:canvas.create", "save as") as batch:
        batch.write_canvas(NEW_CANVAS, text)
        same = batch.write_canvas(NEW_CANVAS, text, if_match=sha(text.encode()))
    assert not same.changed
    assert loads_canvas(seeded.read(NEW_CANVAS)) == document
    assert dumps_canvas(loads_canvas(seeded.read(NEW_CANVAS))) == text


# --- 4. knap validate and render feed a human creation -----------------------------


def test_knap_rendered_sim_input_is_created_with_filled_required_keys(
    seeded: WriterStack,
) -> None:
    runner = KnapRunner([str(KNAP_BIN)])
    template = TEMPLATES / "sim_input.knap.md"
    assert runner.validate(template) == []
    variables = {
        "note_name": "INP-261110-03",
        "system": "SYS-001",
        "date": "",
        "ensemble": "NVT",
        "temperature_K": 310,
    }
    rendered = runner.render(template, variables).output
    check_rendered(
        rendered,
        note_type="sim_input",
        expected={"ensemble": "NVT", "temperature_K": 310},
        allowed_keys=(
            "system",
            "date",
            "ensemble",
            "temperature_K",
            "pressure_bar",
            "thermostat",
            "barostat",
            "timestep_fs",
            "n_steps",
            "input_path",
        ),
    )
    new_input = "18_Sim_Inputs/INP-261110-03.md"
    with seeded.writer.batch(HE, "api:templates.render", "quick capture") as batch:
        result = batch.create(new_input, rendered)
    assert result.filled_keys == ("date",)
    note = parse_note(seeded.read(new_input).decode())
    assert note.get("date").value == "⟦?⟧"  # type: ignore[union-attr]
    assert note.get("system").value == "[[SYS-001]]"  # type: ignore[union-attr]


# --- machine-owned files keep human-owned keys (02 chapter 4) ---------------------


def test_regenerated_literature_import_keeps_human_status(seeded: WriterStack) -> None:
    current = seeded.read(LIT_IMPORT)
    with seeded.writer.batch(HE, "api:notes.properties", "status") as batch:
        batch.patch_frontmatter(
            LIT_IMPORT, {"status": "annotated"}, if_match=sha(current)
        )
    regenerated = (
        current.decode()
        .replace("## 본문\n", "## 본문\n\nNew extracted text.\n")
        .replace('status: "imported"', 'status: "imported"')
    )
    with seeded.writer.batch(HT, CLIPPER, "clip again") as batch:
        result = batch.write_generated(LIT_IMPORT, regenerated)
    assert result.changed
    note = parse_note(seeded.read(LIT_IMPORT).decode())
    assert note.get("status").value == "annotated"  # type: ignore[union-attr]
    assert "New extracted text." in note.body
    assert note.get("generated_by").value == CLIPPER  # type: ignore[union-attr]
    assert note.get("body_sha256").value == body_sha256(note.body)  # type: ignore[union-attr]


# --- agents and LLM output on run frontmatter (D-05, 02 3.2) ----------------------


def test_llm_origin_patch_entity_note_denied(seeded: WriterStack) -> None:
    original = seeded.read(RUN)
    with seeded.writer.batch(AG, "llm:track_b", "suggest") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.patch_frontmatter(RUN, {"obs_mean": -2.29e6})
    assert caught.value.code == "llm_origin_forbidden"
    assert seeded.read(RUN) == original
    assert last_denied(seeded) == ("llm_origin_forbidden", RUN, "agent")


@pytest.mark.parametrize(
    ("changes", "keys"),
    [
        ({"input": "[[INP-261110-02]]"}, ["input"]),
        ({"type": "system"}, ["type"]),
        ({"quality": "ok", "data_path": "apoe-fh/other.csv"}, ["data_path"]),
    ],
)
def test_agent_patch_outside_agent_patch_keys_is_refused(
    seeded: WriterStack, changes: dict[str, str], keys: list[str]
) -> None:
    original = seeded.read(RUN)
    with seeded.writer.batch(AG, PLUGIN, "analyze") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.patch_frontmatter(RUN, changes)
    assert caught.value.code == "patch_key_not_allowed"
    assert caught.value.details["keys"] == keys
    assert seeded.read(RUN) == original


def test_agent_overwrite_of_run_note_is_refused(seeded: WriterStack) -> None:
    original = seeded.read(RUN)
    with seeded.writer.batch(AG, PLUGIN, "analyze") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.overwrite(RUN, original.decode() + "\nmore\n")
    assert caught.value.code == "default_deny"
    assert seeded.read(RUN) == original


def test_agent_patch_of_agent_patch_keys_is_allowed(seeded: WriterStack) -> None:
    keys = seeded.writer.policy.agent_patch_keys("sim_run")
    assert keys == {"status", "quality"} | PLUGIN_OUTPUT_KEYS
    with seeded.writer.batch(AG, PLUGIN, "analyze") as batch:
        batch.patch_frontmatter(RUN, {"quality": "check"})
    assert 'quality: "check"' in seeded.read(RUN).decode()


# --- {projects} is human-only (D-05) ------------------------------------------------


@pytest.mark.parametrize(
    ("origin", "detail"),
    [(HT, "worker:knowledge_linker"), (AG, "worker:knowledge_linker")],
)
def test_projects_folder_refuses_every_non_human_write(
    seeded: WriterStack, origin: WriteOrigin, detail: str
) -> None:
    original = seeded.read(PROJECT_HUB)
    new_hub = "70_Projects/New project.md"
    new_canvas = "70_Projects/Map.canvas"
    with seeded.writer.batch(origin, detail, "projects") as batch:
        attempts = [
            lambda: batch.create(new_hub, "---\ntype: project\n---\n# New\n"),
            lambda: batch.overwrite(PROJECT_HUB, original.decode() + "x\n"),
            lambda: batch.patch_frontmatter(PROJECT_HUB, {"status": "done"}),
            lambda: batch.write_generated(PROJECT_HUB, original.decode() + "y\n"),
            lambda: batch.write_canvas(new_canvas, '{"nodes": []}'),
        ]
        codes = []
        for attempt in attempts:
            with pytest.raises(GuardrailViolationError) as caught:
                attempt()
            codes.append(caught.value.code)
    assert codes[:4] == ["human_area"] * 4
    assert codes[4] == "default_deny"
    assert seeded.read(PROJECT_HUB) == original
    assert not (seeded.vault / new_hub).exists()
    assert not (seeded.vault / new_canvas).exists()


def test_projects_folder_accepts_human_edits(seeded: WriterStack) -> None:
    current = seeded.read(PROJECT_HUB)
    with seeded.writer.batch(HE, "api:notes.properties", "status") as batch:
        batch.patch_frontmatter(
            PROJECT_HUB, {"status": "paused"}, if_match=sha(current)
        )
        batch.create("70_Projects/New project.md", "---\ntype: project\n---\n# New\n")
    assert 'status: "paused"' in seeded.read(PROJECT_HUB).decode()


# --- rollback restores a batch and holds the paths (02 7.4) ------------------------


def run_analysis_batch(seeded: WriterStack) -> str:
    with seeded.writer.batch(AG, PLUGIN, "analyze runs") as batch:
        batch.patch_frontmatter(RUN, {"quality": "check"})
        batch.patch_frontmatter(RUN_2, {"quality": "check"})
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
        return batch.id


def test_rollback_restores_batch_and_sets_hold(seeded: WriterStack) -> None:
    before = {rel: seeded.read(rel) for rel in (RUN, RUN_2)}
    batch_id = run_analysis_batch(seeded)
    human = seeded.read(RUN_2).decode().replace("check", "ok, checked by me")
    (seeded.vault / RUN_2).write_text(human, encoding="utf-8")

    preview = seeded.writer.rollback_preview(batch_id)
    assert sorted(preview.reverted) == sorted([RUN, KNOWLEDGE])
    result = seeded.writer.rollback(batch_id)

    assert seeded.read(RUN) == before[RUN]
    assert seeded.read(RUN_2).decode() == human  # a conflict stays as is
    assert [issue.path for issue in result.conflicts] == [RUN_2]
    assert not (seeded.vault / KNOWLEDGE).exists()
    assert (seeded.vault / ".trash" / f"{KNOWLEDGE_NAME}.md").exists()
    assert seeded.index.find_by_name(KNOWLEDGE_NAME) == []
    assert seeded.log("-1")[0] == f"[rollback] analyze runs (batch {batch_id})"
    assert seeded.writer.is_held(RUN) and seeded.writer.is_held(KNOWLEDGE)

    records = seeded.records()
    summary = [r for r in records if r.result == "rollback"][-1]
    assert summary.commit == result.commit
    assert summary.details == {
        "reverts": batch_id,
        "paths": 2,
        "skipped": 0,
        "conflicts": 1,
    }
    restored = [r.path for r in records if r.op == "restore" and r.result == "allowed"]
    assert sorted(restored) == sorted([RUN, KNOWLEDGE])


def test_held_path_refuses_agent_until_human_triggered_write(
    seeded: WriterStack,
) -> None:
    batch_id = run_analysis_batch(seeded)
    seeded.writer.rollback(batch_id)
    restored = seeded.read(RUN)
    with seeded.writer.batch(AG, PLUGIN, "analyze runs") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.patch_frontmatter(RUN, {"quality": "check"})
    assert caught.value.code == "rollback_hold"
    assert seeded.read(RUN) == restored

    with seeded.writer.batch(HT, PLUGIN, "analyze again") as batch:
        batch.patch_frontmatter(RUN, {"quality": "check"})
    assert not seeded.writer.is_held(RUN)
    with seeded.writer.batch(AG, PLUGIN, "analyze runs") as batch:
        batch.patch_frontmatter(RUN, {"quality": "ok"})
    assert 'quality: "ok"' in seeded.read(RUN).decode()


def test_rollback_is_refused_while_writes_are_suspended(seeded: WriterStack) -> None:
    batch_id = run_analysis_batch(seeded)
    changed = seeded.read(RUN)
    (seeded.vault / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
    with pytest.raises(GuardrailViolationError) as caught:
        seeded.writer.rollback(batch_id)
    assert caught.value.code == "writes_suspended"
    assert seeded.read(RUN) == changed


# --- review fixes: a person's save during an open agent batch (paths-policy-1) -----

HUMAN_LINE: Final = "A note the person wrote while the analyzer ran."
CANDIDATES: Final = "00_Inbox/PPT_연결검토"
CANDIDATE_TEXT: Final = (
    "---\ntype: ppt_candidate\ndecision: pending\ninvalidated: false\n---\nslide 1\n"
)


def human_save_line(stack: WriterStack, rel: str) -> None:
    current = stack.read(rel)
    with stack.writer.batch(HE, "api:notes.save", "save") as batch:
        batch.overwrite(
            rel, current.decode() + f"\n{HUMAN_LINE}\n", if_match=sha(current)
        )


def test_human_save_during_agent_batch_then_agent_patch_rollback_keeps_human_edit(
    seeded: WriterStack,
) -> None:
    before = parse_note(seeded.read(RUN_2).decode()).get("quality")
    with seeded.writer.batch(AG, PLUGIN, "analyze runs") as batch:
        batch.patch_frontmatter(RUN, {"quality": "check"})
        human_save_line(seeded, RUN_2)
        batch.patch_frontmatter(RUN_2, {"quality": "check"})
        batch_id = batch.id
    patch = run_git(seeded.vault, "show", "--format=", "HEAD", "--", RUN_2)
    changed = [
        line
        for line in patch.splitlines()
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    ]
    assert len(changed) == 2 and all("quality" in line for line in changed)

    result = seeded.writer.rollback(batch_id)

    assert sorted(result.reverted) == sorted([RUN, RUN_2])
    restored = parse_note(seeded.read(RUN_2).decode())
    assert HUMAN_LINE in restored.body
    assert restored.get("quality") == before


def test_human_save_during_open_agent_batch_survives_rollback(
    seeded: WriterStack,
) -> None:
    with seeded.writer.batch(AG, PLUGIN, "analyze runs") as batch:
        batch.patch_frontmatter(RUN, {"quality": "check"})
        human_save_line(seeded, RUN_2)
        batch.patch_frontmatter(RUN_2, {"quality": "check"})
        batch_id = batch.id
    parent = run_git(seeded.vault, "show", f"HEAD~1:{RUN_2}")
    assert HUMAN_LINE in parent

    seeded.writer.rollback(batch_id)

    assert HUMAN_LINE in seeded.read(RUN_2).decode()


def test_human_decision_during_agent_batch_survives_rollback(
    seeded: WriterStack,
) -> None:
    first, second = f"{CANDIDATES}/c1.md", f"{CANDIDATES}/c2.md"
    with seeded.writer.batch(AG, "worker:ppt_linker", "propose links") as batch:
        batch.create(first, CANDIDATE_TEXT)
        batch.create(second, CANDIDATE_TEXT.replace("slide 1", "slide 2"))
    with seeded.writer.batch(AG, "worker:ppt_linker", "revalidate") as batch:
        batch.patch_frontmatter(first, {"invalidated": True})
        current = seeded.read(second)
        with seeded.writer.batch(HE, "api:notes.properties", "approve") as human:
            human.patch_frontmatter(
                second, {"decision": "approved"}, if_match=sha(current)
            )
        batch.patch_frontmatter(second, {"invalidated": True})
        batch_id = batch.id

    seeded.writer.rollback(batch_id)

    note = parse_note(seeded.read(second).decode())
    assert note.get("decision").value == "approved"  # type: ignore[union-attr]
    assert note.get("invalidated").value is False  # type: ignore[union-attr]


def test_agent_rewrite_of_path_a_person_saved_after_the_batch_wrote_is_a_conflict(
    seeded: WriterStack,
) -> None:
    with seeded.writer.batch(AG, PLUGIN, "analyze runs") as batch:
        batch.patch_frontmatter(RUN, {"quality": "check"})
        human_save_line(seeded, RUN)
        with pytest.raises(WriteConflictError):
            batch.patch_frontmatter(RUN, {"quality": "ok"})
    assert HUMAN_LINE in seeded.read(RUN).decode()
    assert 'quality: "check"' in seeded.read(RUN).decode()


# --- review fixes: rollback holds ignore case (paths-policy-3) ----------------------


def test_hold_on_path_refuses_agent_write_with_other_case_with_rollback_hold(
    seeded: WriterStack,
) -> None:
    other_case = KNOWLEDGE.replace("LabMeeting", "labmeeting")
    with seeded.writer.batch(AG, "worker:ppt_watcher", "sync") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
        batch_id = batch.id
    seeded.writer.rollback(batch_id)
    assert not (seeded.vault / KNOWLEDGE).exists()

    assert seeded.writer.is_held(other_case) is True
    with seeded.writer.batch(AG, "worker:ppt_watcher", "sync") as batch:
        with pytest.raises(GuardrailViolationError) as caught:
            batch.write_generated(other_case, KNOWLEDGE_TEXT)
    assert caught.value.code == "rollback_hold"

    with seeded.writer.batch(HT, "worker:ppt_watcher", "rescan") as batch:
        batch.write_generated(other_case, KNOWLEDGE_TEXT)
    assert seeded.writer.is_held(KNOWLEDGE) is False
