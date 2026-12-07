"""The md seed end to end on the first tick (docs 07 6.3, 02 8.3, 03 1.1).

The ``md`` counterpart of ``test_seed_first_tick.py``. The tests pin the ``tbg``
set in ``conftest.app_environ``; here the pin is overridden for this module only:
an empty vault is seeded from ``sample_vault_md/`` with ``computational-sim``
active and the md raw and PPT folders mounted. The first tick of the workers then
produces, without a person:

- the import note of the md sample deck, filed under ``SYS-001`` (``ppt_watcher``),
- its knowledge note with the two Track A links (``knowledge_linker``),
- the analysis of the ``status: raw`` run ``SIM-261112-02``
  (``measurement_analyzer``), equal to a fresh plugin run,
- the weekly audit report (``vault_auditor``),

the seed candidate stays ``pending`` and valid, and no file outside the vault
(the md seed, raw and PPT folders) changes.
"""

from __future__ import annotations

import hashlib
import math
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest

from backend.app_context import AppContext, probe_tools
from backend.core.ppt_format import (
    parse_import_note,
    parse_knowledge_note,
    read_candidate,
    slide_label,
)
from backend.settings import Settings, build_settings
from backend.tests.conftest import app_environ
from backend.tests.test_seed_first_tick import (
    FIRST_TICK_TIMEOUT_S,
    POLL_INTERVAL_S,
    REQUIRE_SOFFICE_ENV,
    _git,
    _job_errors,
    audit_reports,
    properties,
    running_default_app,
    vault_text,
)
from backend.workers.ppt_render import find_pdftoppm, find_soffice
from backend.workers.supervisor import SUPERVISOR
from sample_ppt_watch_md import make_sample_deck as deck
from sample_ppt_watch_md import make_seed_notes as seed

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
MD_FOLDERS: Final = (
    REPO_ROOT / "sample_vault_md",
    REPO_ROOT / "sample_raw_data_md",
    REPO_ROOT / "sample_ppt_watch_md",
)
MD_OVERRIDES: Final = {
    "SEED_SAMPLE_SET": "md",
    "ACTIVE_PROFILE": "computational-sim",
    "RAW_DATA_PATH": str(REPO_ROOT / "sample_raw_data_md"),
    "PPT_WATCH_PATH": str(REPO_ROOT / "sample_ppt_watch_md"),
}
SKIPPED_PARTS: Final = frozenset({"__pycache__", ".DS_Store"})

DECK_NAME: Final = deck.sample_deck_name()
IMPORT_NOTE: Final = (
    f"30_Analysis/PPT_Imports/{deck.PROJECT_FOLDER}/{deck.SYSTEM_ID}/"
    f"{DECK_NAME}.import.md"
)
KNOWLEDGE_NOTE: Final = f"30_Analysis/PPT_Knowledge/{DECK_NAME}.knowledge.md"
SLIDE_IMAGES: Final = "_attachments/PPT_Imports"
PLOTS: Final = "_attachments/Analysis_Plots"
AUDIT_REPORT_TYPE: Final = "weekly_audit"
RAW_RUN: Final = "SIM-261112-02"
RAW_RUN_NOTE: Final = f"25_Sim_Runs/{RAW_RUN}.md"
RAW_RUN_CSV: Final = "apoe-fh/ff14sb_clust5_4.csv"
PROCESSED: Final = "processed"
QUALITY_OK: Final = "ok"
TRACK_A_LINKS: Final = {
    (deck.OVERVIEW_SLIDE_NUMBER, "RMSD", "explicit_link"),
    (deck.LITERATURE_SLIDE_NUMBER, f"@{deck.LITERATURE_CITEKEY}", "direct_quote"),
}
TRACK_B_DISABLED: Final = "disabled"
RENDER_UNAVAILABLE: Final = "render_unavailable"
PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def md_settings(vault_dir: Path, state_dir: Path, user_profiles_dir: Path) -> Settings:
    """``app_settings`` with the tbg pin replaced by the md set."""
    return build_settings(
        app_environ(vault_dir, state_dir, user_profiles_dir, **MD_OVERRIDES)
    )


def folder_hashes(roots: tuple[Path, ...] = MD_FOLDERS) -> dict[str, str]:
    """SHA-256 of every file under ``roots``, Python byte caches left out."""
    return {
        path.as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for root in roots
        for path in sorted(root.rglob("*"))
        if path.is_file() and SKIPPED_PARTS.isdisjoint(path.parts)
    }


def _knowledge_written(ctx: AppContext) -> bool:
    text = vault_text(ctx, KNOWLEDGE_NOTE)
    return (
        text is not None
        and parse_knowledge_note(text).track_b_status == TRACK_B_DISABLED
    )


def missing_md_first_tick_outputs(ctx: AppContext) -> list[str]:
    """What the md first tick has not written yet (empty when everything is there)."""
    checks: dict[str, Callable[[], bool]] = {
        "import note": lambda: vault_text(ctx, IMPORT_NOTE) is not None,
        "knowledge note": lambda: _knowledge_written(ctx),
        "run analysis": lambda: properties(ctx, RAW_RUN_NOTE).get("status")
        == PROCESSED,
        "audit report": lambda: bool(audit_reports(ctx)),
    }
    return [name for name, done in checks.items() if not done()]


def wait_for_md_first_tick(ctx: AppContext) -> None:
    deadline = time.monotonic() + FIRST_TICK_TIMEOUT_S
    missing = missing_md_first_tick_outputs(ctx)
    while missing and time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL_S)
        missing = missing_md_first_tick_outputs(ctx)
    assert missing == [], f"missing {missing}; job errors {_job_errors(ctx)}"
    supervisor = ctx.services.get(SUPERVISOR)
    assert supervisor.wait_idle(max(deadline - time.monotonic(), POLL_INTERVAL_S))


def candidate_state(ctx: AppContext) -> tuple[str, bool, str]:
    rel = deck.seed_candidate_path(deck.seed_candidate_record(), Path()).as_posix()
    record = read_candidate(vault_text(ctx, rel) or "")
    return record.decision, record.invalidated, record.slide_hash


def assert_md_first_tick_outputs(ctx: AppContext, tmp_path: Path) -> None:
    import_note = parse_import_note(vault_text(ctx, IMPORT_NOTE) or "")
    assert import_note.frontmatter.source_path == deck.DECK_SOURCE_PATH
    assert import_note.frontmatter.target == deck.SYSTEM_ID
    assert import_note.slide_count == len(deck.SLIDES)

    knowledge = parse_knowledge_note(vault_text(ctx, KNOWLEDGE_NOTE) or "")
    links = {(e.slide_number, e.target_note, e.link_method) for e in knowledge.entries}
    assert links == TRACK_A_LINKS
    assert knowledge.content_hash == import_note.frontmatter.content_hash

    values = properties(ctx, RAW_RUN_NOTE)
    assert (values["status"], values["quality"]) == (PROCESSED, QUALITY_OK)
    _, plugin = seed.analysis_of(seed.load_profile())
    fresh = seed.run_plugin(
        plugin,
        note_name=RAW_RUN,
        properties={"type": "sim_run", "kind": "md", "observable": "potential_kJmol"},
        data_path=REPO_ROOT / "sample_raw_data_md" / RAW_RUN_CSV,
        output_dir=tmp_path,
    )
    for key in plugin.output_fields:
        value = values[key]
        assert isinstance(value, float) and math.isfinite(value), key
        assert value == fresh.fields[key], key
    assert list((ctx.settings.vault_path / PLOTS).glob(f"{RAW_RUN}.*.png"))

    [report] = audit_reports(ctx)
    report_rel = report.relative_to(ctx.settings.vault_path).as_posix()
    assert properties(ctx, report_rel)["type"] == AUDIT_REPORT_TYPE

    record = deck.seed_candidate_record()
    assert candidate_state(ctx) == ("pending", False, record.slide_hash)
    assert import_note.frontmatter.slide_hashes[record.slide_number - 1] == (
        record.slide_hash
    )
    subjects = _git(ctx.settings.vault_path, "log", "--format=%s").splitlines()
    assert any(s.startswith(f"[agent] analyze {RAW_RUN}") for s in subjects)


# --- the first tick -------------------------------------------------------------------


def test_md_seed_first_tick_without_slide_rendering_writes_every_output(
    md_settings: Settings, tmp_path: Path
) -> None:
    before = folder_hashes()

    with running_default_app(md_settings) as client:
        ctx = client.ctx
        assert ctx.settings.seed_sample_set == "md"
        assert ctx.registry.active().id == "computational-sim"
        assert not ctx.tools.ppt_render
        wait_for_md_first_tick(ctx)

        assert_md_first_tick_outputs(ctx, tmp_path)
        values = properties(ctx, IMPORT_NOTE)
        assert values["slides_rendered"] is False
        assert values["render_error"] == RENDER_UNAVAILABLE
        assert not (ctx.settings.vault_path / SLIDE_IMAGES).exists()
        assert client.get("/api/health").status_code == 200

    assert folder_hashes() == before


@pytest.mark.requires_soffice
def test_md_seed_first_tick_with_slide_rendering_writes_one_png_per_slide(
    md_settings: Settings, tmp_path: Path
) -> None:
    if find_soffice() is None or find_pdftoppm() is None:
        message = "soffice and pdftoppm are not installed"
        if os.environ.get(REQUIRE_SOFFICE_ENV) == "1":
            pytest.fail(message)
        pytest.skip(message)
    before = folder_hashes()

    with running_default_app(md_settings, tool_probe=probe_tools) as client:
        ctx = client.ctx
        assert ctx.tools.ppt_render, ctx.tools.reasons
        wait_for_md_first_tick(ctx)

        assert_md_first_tick_outputs(ctx, tmp_path)
        values = properties(ctx, IMPORT_NOTE)
        assert values["slides_rendered"] is True
        folder = ctx.settings.vault_path / SLIDE_IMAGES / str(values["content_hash"])
        images = sorted(folder.iterdir())
        assert [image.name for image in images] == [
            f"slide-{slide_label(n)}.png" for n in range(1, len(deck.SLIDES) + 1)
        ]
        assert all(image.read_bytes().startswith(PNG_MAGIC) for image in images)

    assert folder_hashes() == before


def test_folder_hashes_change_when_a_file_changes(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("1", encoding="utf-8")
    before = folder_hashes((tmp_path,))
    (tmp_path / "a.txt").write_text("2", encoding="utf-8")

    assert folder_hashes((tmp_path,)) != before
