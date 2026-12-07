"""The seeded vault end to end on the first tick (docs 07 6.1, 6.3, 02 8.3, 03 1.1).

An empty vault is seeded from ``sample_vault/`` with ``computational-sim`` active
and ``sample_raw_data/`` and ``sample_ppt_watch/`` mounted. The app starts with
every Step 3 service, and the first tick of the four workers produces, without a
person:

- the import note of the sample deck, filed under ``SYS-001`` (``ppt_watcher``),
- its knowledge note with the two Track A links (``knowledge_linker``),
- the analysis of the ``status: raw`` run ``SIM-261112-02``
  (``measurement_analyzer``), equal to a fresh plugin run,
- the weekly audit report (``vault_auditor``),

the seed candidate stays ``pending`` and valid, and no file outside the vault
(the seed, raw and PPT folders) changes. Slide rendering needs LibreOffice and
``pdftoppm``: the ``requires_soffice`` variant checks the PNGs, the other variant
checks the designed text-only import (03 4.3: ``slides_rendered: false``,
``render_error: render_unavailable``, no notification).

The helpers here are reused by ``test_vault_writes_only_through_writer.py``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import math
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import pytest

from backend.app_context import (
    NOTIFICATIONS,
    REASON_NOT_INSTALLED,
    AppContext,
    ToolCapabilities,
    ToolProbe,
    probe_tools,
)
from backend.core import notifications
from backend.core.guardrails import WriteOrigin
from backend.core.knap_runner import KnapRunner
from backend.core.note_file import parse_note
from backend.core.notifications import NotificationService
from backend.core.ppt_format import (
    parse_import_note,
    parse_knowledge_note,
    read_candidate,
    slide_label,
)
from backend.main import (
    DEFAULT_ROUTE_INSTALLERS,
    DEFAULT_SERVICE_INSTALLERS,
    create_app,
)
from backend.settings import Settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    open_api_client,
)
from backend.workers.jobs import JOBS
from backend.workers.knowledge_linker import KnowledgeLinker
from backend.workers.ppt_render import SlideRenderer, find_pdftoppm, find_soffice
from backend.workers.ppt_watcher import build_watcher
from backend.workers.supervisor import SUPERVISOR
from sample_ppt_watch import make_sample_deck as deck
from sample_ppt_watch import make_seed_notes as seed

FIRST_TICK_TIMEOUT_S: Final = 300.0
"""One plugin run (a fresh child that imports numpy, scipy, matplotlib), one deck
import and the audit; generous for a loaded machine."""
POLL_INTERVAL_S: Final = 0.2
REQUIRE_SOFFICE_ENV: Final = "LSB_REQUIRE_SOFFICE"

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLE_FOLDERS: Final = (
    REPO_ROOT / "sample_vault",
    REPO_ROOT / "sample_raw_data",
    REPO_ROOT / "sample_ppt_watch",
)
SKIPPED_PARTS: Final = frozenset({"__pycache__", ".DS_Store"})

DECK_NAME: Final = deck.sample_deck_name()
IMPORT_NOTE: Final = (
    f"30_Analysis/PPT_Imports/{deck.PROJECT_FOLDER}/{deck.SYSTEM_ID}/"
    f"{DECK_NAME}.import.md"
)
KNOWLEDGE_NOTE: Final = f"30_Analysis/PPT_Knowledge/{DECK_NAME}.knowledge.md"
SLIDE_IMAGES: Final = "_attachments/PPT_Imports"
PLOTS: Final = "_attachments/Analysis_Plots"
DASHBOARDS: Final = "90_Dashboards"
AUDIT_REPORT_GLOB: Final = "Weekly_Audit_*.md"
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
RENDER_FAILED_TYPE: Final = "ppt_render_failed"
PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
IMPORT_JOB_ID: Final = "20261006T090000-5eed00"


# --- helpers (also used by test_vault_writes_only_through_writer.py) ---------------


def without_slide_rendering(knap: KnapRunner) -> ToolCapabilities:
    """``probe_tools`` with ``ppt_render`` off, as on a machine without LibreOffice."""
    found = probe_tools(knap)
    reasons = {**found.reasons, "ppt_render": REASON_NOT_INSTALLED}
    return dataclasses.replace(found, ppt_render=False, reasons=reasons)


@contextmanager
def running_default_app(
    settings: Settings, *, tool_probe: ToolProbe = without_slide_rendering
) -> Iterator[ApiTestClient]:
    """The app as uvicorn serves it (every default installer), index ready."""
    app = create_app(
        settings,
        route_installers=DEFAULT_ROUTE_INSTALLERS,
        service_installers=DEFAULT_SERVICE_INSTALLERS,
        tool_probe=tool_probe,
    )
    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield client


def vault_text(ctx: AppContext, rel: str) -> str | None:
    path = ctx.settings.vault_path / rel
    return path.read_text(encoding="utf-8") if path.is_file() else None


def properties(ctx: AppContext, rel: str) -> dict[str, object]:
    text = vault_text(ctx, rel)
    assert text is not None, rel
    return {prop.key: prop.value for prop in parse_note(text).properties}


def audit_reports(ctx: AppContext) -> list[Path]:
    return sorted((ctx.settings.vault_path / DASHBOARDS).glob(AUDIT_REPORT_GLOB))


def _job_errors(ctx: AppContext) -> list[str]:
    jobs = ctx.services.get(JOBS)
    return [
        f"{job.kind} {job.key}: {job.error.code}"
        for job in jobs.list()
        if job.error is not None
    ]


def _git(vault: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(vault), *args], capture_output=True, text=True, check=True
    )
    return result.stdout


def _open_notification_types(ctx: AppContext) -> list[str]:
    service = ctx.services.get(NOTIFICATIONS)
    assert isinstance(service, NotificationService)
    return [item.type for item in service.list()]


def folder_hashes(roots: tuple[Path, ...] = SAMPLE_FOLDERS) -> dict[str, str]:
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


def missing_first_tick_outputs(ctx: AppContext) -> list[str]:
    """What the first tick has not written yet (empty when everything is there)."""
    checks: dict[str, Callable[[], bool]] = {
        "import note": lambda: vault_text(ctx, IMPORT_NOTE) is not None,
        "knowledge note": lambda: _knowledge_written(ctx),
        "run analysis": lambda: properties(ctx, RAW_RUN_NOTE).get("status")
        == PROCESSED,
        "audit report": lambda: bool(audit_reports(ctx)),
    }
    return [name for name, done in checks.items() if not done()]


def wait_for_first_tick(ctx: AppContext) -> None:
    """Poll until every first-tick output exists and the job queue is empty."""
    deadline = time.monotonic() + FIRST_TICK_TIMEOUT_S
    missing = missing_first_tick_outputs(ctx)
    while missing and time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL_S)
        missing = missing_first_tick_outputs(ctx)
    assert missing == [], f"missing {missing}; job errors {_job_errors(ctx)}"
    supervisor = ctx.services.get(SUPERVISOR)
    assert supervisor.wait_idle(max(deadline - time.monotonic(), POLL_INTERVAL_S))


def candidate_state(ctx: AppContext) -> tuple[str, bool, str]:
    rel = deck.seed_candidate_path(deck.seed_candidate_record(), Path()).as_posix()
    record = read_candidate(vault_text(ctx, rel) or "")
    return record.decision, record.invalidated, record.slide_hash


def assert_first_tick_outputs(ctx: AppContext, tmp_path: Path) -> None:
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
        data_path=REPO_ROOT / "sample_raw_data" / RAW_RUN_CSV,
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


def test_seed_first_tick_without_slide_rendering_writes_every_output(
    app_settings: Settings, tmp_path: Path
) -> None:
    before = folder_hashes()

    with running_default_app(app_settings) as client:
        ctx = client.ctx
        assert ctx.registry.active().id == BUILTIN_PROFILE_ID
        assert not ctx.tools.ppt_render
        wait_for_first_tick(ctx)

        assert_first_tick_outputs(ctx, tmp_path)
        values = properties(ctx, IMPORT_NOTE)
        assert values["slides_rendered"] is False
        assert values["render_error"] == RENDER_UNAVAILABLE
        assert not (ctx.settings.vault_path / SLIDE_IMAGES).exists()
        assert RENDER_FAILED_TYPE not in _open_notification_types(ctx)
        assert client.get("/api/health").status_code == 200

    assert folder_hashes() == before


@pytest.mark.requires_soffice
def test_seed_first_tick_with_slide_rendering_writes_one_png_per_slide(
    app_settings: Settings, tmp_path: Path
) -> None:
    if find_soffice() is None or find_pdftoppm() is None:
        message = "soffice and pdftoppm are not installed"
        if os.environ.get(REQUIRE_SOFFICE_ENV) == "1":
            pytest.fail(message)
        pytest.skip(message)
    before = folder_hashes()

    with running_default_app(app_settings, tool_probe=probe_tools) as client:
        ctx = client.ctx
        assert ctx.tools.ppt_render, ctx.tools.reasons
        wait_for_first_tick(ctx)

        assert_first_tick_outputs(ctx, tmp_path)
        values = properties(ctx, IMPORT_NOTE)
        assert values["slides_rendered"] is True
        folder = ctx.settings.vault_path / SLIDE_IMAGES / str(values["content_hash"])
        images = sorted(folder.iterdir())
        assert [image.name for image in images] == [
            f"slide-{slide_label(n)}.png" for n in range(1, len(deck.SLIDES) + 1)
        ]
        assert all(image.read_bytes().startswith(PNG_MAGIC) for image in images)

    assert folder_hashes() == before


# --- the seed candidate (07 6.3) ------------------------------------------------------


def test_seed_candidate_survives_sample_deck_import(
    app_ctx: AppContext, tmp_path: Path
) -> None:
    notifications.register(app_ctx)
    renderer = SlideRenderer(available=False, profile_dir=tmp_path / "lo_profile")
    watcher = build_watcher(app_ctx, renderer=renderer)
    before = candidate_state(app_ctx)

    result = watcher.import_file(
        deck.DECK_SOURCE_PATH, origin=WriteOrigin.AGENT, job_id=IMPORT_JOB_ID
    )
    KnowledgeLinker(app_ctx).sync(deck.DECK_SOURCE_PATH)

    assert result["outcome"] == "imported", result
    import_note = parse_import_note(vault_text(app_ctx, IMPORT_NOTE) or "")
    candidate_slide = deck.seed_candidate_record().slide_number
    assert before[2] == import_note.frontmatter.slide_hashes[candidate_slide - 1]
    assert candidate_state(app_ctx) == before
    assert before[:2] == ("pending", False)


def test_folder_hashes_change_when_a_file_changes(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("1", encoding="utf-8")
    before = folder_hashes((tmp_path,))
    (tmp_path / "a.txt").write_text("2", encoding="utf-8")

    assert folder_hashes((tmp_path,)) != before
