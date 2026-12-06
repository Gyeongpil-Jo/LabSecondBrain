"""The seeded vault end to end on the first tick (docs 07 6.1, 6.3, 02 8.3, 03 1.1).

An empty vault is seeded from ``sample_vault/``, the app starts with every Step 3
service, and the first tick of the four workers produces, without a person:

- the import note of the sample deck (``ppt_watcher``),
- its knowledge note with the two Track A links (``knowledge_linker``),
- the analysis results of the two ``status: raw`` Raman notes
  (``measurement_analyzer``),
- the weekly audit report (``vault_auditor``),

and the seed candidate stays ``pending`` and valid. Slide rendering needs
LibreOffice and ``pdftoppm``: the ``requires_soffice`` variant checks the PNGs, the
other variant checks the designed text-only import (03 4.3: ``slides_rendered:
false``, ``render_error: render_unavailable``, no notification).

The helpers here are reused by ``test_vault_writes_only_through_writer.py``.
"""

from __future__ import annotations

import dataclasses
import math
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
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
from backend.tests.conftest import INDEX_READY_TIMEOUT_S, ApiTestClient, open_api_client
from backend.workers.jobs import JOBS
from backend.workers.knowledge_linker import KnowledgeLinker
from backend.workers.ppt_render import SlideRenderer, find_pdftoppm, find_soffice
from backend.workers.ppt_watcher import build_watcher
from backend.workers.supervisor import SUPERVISOR
from sample_ppt_watch.make_sample_deck import (
    DECK_SOURCE_PATH,
    SAMPLE_ID,
    SLIDES,
    seed_candidate_path,
    seed_candidate_record,
)

FIRST_TICK_TIMEOUT_S: Final = 300.0
"""Two plugin runs (each a fresh child that imports numpy, scipy, matplotlib),
one deck import and the audit; generous for a loaded machine."""
POLL_INTERVAL_S: Final = 0.2
REQUIRE_SOFFICE_ENV: Final = "LSB_REQUIRE_SOFFICE"

DECK_NAME: Final = "LabMeeting-261006"
IMPORT_NOTE: Final = f"30_Analysis/PPT_Imports/TBG/{SAMPLE_ID}/{DECK_NAME}.import.md"
KNOWLEDGE_NOTE: Final = f"30_Analysis/PPT_Knowledge/{DECK_NAME}.knowledge.md"
SLIDE_IMAGES: Final = "_attachments/PPT_Imports"
PLOTS: Final = "_attachments/Analysis_Plots"
DASHBOARDS: Final = "90_Dashboards"
AUDIT_REPORT_GLOB: Final = "Weekly_Audit_*.md"
AUDIT_REPORT_TYPE: Final = "weekly_audit"
RAW_RAMAN_NOTES: Final = (
    "20_Measurements/Raman/Raman-261007-01.md",
    "20_Measurements/Raman/Raman-261007-02.md",
)
RAMAN_OUTPUTS: Final = ("peak_position", "peak_width", "intensity_ratio")
PROCESSED: Final = "processed"
TRACK_A_LINKS: Final = {
    (1, "Raman 2D band", "explicit_link"),
    (2, "@seo2025moire", "direct_quote"),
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


def _knowledge_written(ctx: AppContext) -> bool:
    text = vault_text(ctx, KNOWLEDGE_NOTE)
    return (
        text is not None
        and parse_knowledge_note(text).track_b_status == TRACK_B_DISABLED
    )


def _raw_notes_processed(ctx: AppContext) -> bool:
    return all(
        properties(ctx, note).get("status") == PROCESSED for note in RAW_RAMAN_NOTES
    )


def missing_first_tick_outputs(ctx: AppContext) -> list[str]:
    """What the first tick has not written yet (empty when everything is there)."""
    checks: dict[str, Callable[[], bool]] = {
        "import note": lambda: vault_text(ctx, IMPORT_NOTE) is not None,
        "knowledge note": lambda: _knowledge_written(ctx),
        "analysis results": lambda: _raw_notes_processed(ctx),
        "audit report": lambda: bool(audit_reports(ctx)),
    }
    return [name for name, done in checks.items() if not done()]


def _job_errors(ctx: AppContext) -> list[str]:
    jobs = ctx.services.get(JOBS)
    return [
        f"{job.kind} {job.key}: {job.error.code}"
        for job in jobs.list()
        if job.error is not None
    ]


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


def _git(vault: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(vault), *args], capture_output=True, text=True, check=True
    )
    return result.stdout


def _open_notification_types(ctx: AppContext) -> list[str]:
    service = ctx.services.get(NOTIFICATIONS)
    assert isinstance(service, NotificationService)
    return [item.type for item in service.list()]


def _seed_candidate_rel() -> str:
    path = seed_candidate_path(seed_candidate_record(), Path())
    return path.as_posix()


@dataclass(frozen=True)
class SeedCandidateState:
    decision: str
    invalidated: bool
    slide_hash: str


def seed_candidate_state(ctx: AppContext) -> SeedCandidateState:
    text = vault_text(ctx, _seed_candidate_rel())
    assert text is not None
    record = read_candidate(text)
    return SeedCandidateState(record.decision, record.invalidated, record.slide_hash)


# --- the checks shared by both variants -----------------------------------------------


def assert_first_tick_outputs(ctx: AppContext) -> None:
    import_note = parse_import_note(vault_text(ctx, IMPORT_NOTE) or "")
    assert import_note.frontmatter.source_path == DECK_SOURCE_PATH
    assert import_note.frontmatter.target == SAMPLE_ID
    assert import_note.slide_count == len(SLIDES)

    knowledge = parse_knowledge_note(vault_text(ctx, KNOWLEDGE_NOTE) or "")
    links = {(e.slide_number, e.target_note, e.link_method) for e in knowledge.entries}
    assert links == TRACK_A_LINKS
    assert knowledge.content_hash == import_note.frontmatter.content_hash

    for note in RAW_RAMAN_NOTES:
        values = properties(ctx, note)
        assert values["status"] == PROCESSED, note
        for key in RAMAN_OUTPUTS:
            value = values[key]
            assert isinstance(value, int | float) and math.isfinite(value), (note, key)
        stem = Path(note).stem
        plots = list((ctx.settings.vault_path / PLOTS).glob(f"{stem}.*.png"))
        assert plots, note

    [report] = audit_reports(ctx)
    report_rel = report.relative_to(ctx.settings.vault_path).as_posix()
    assert properties(ctx, report_rel)["type"] == AUDIT_REPORT_TYPE

    assert seed_candidate_state(ctx) == SeedCandidateState(
        "pending", False, seed_candidate_record().slide_hash
    )
    subjects = _git(ctx.settings.vault_path, "log", "--format=%s").splitlines()
    for note in RAW_RAMAN_NOTES:
        assert any(s.startswith(f"[agent] analyze {Path(note).stem}") for s in subjects)


# --- the first tick -------------------------------------------------------------------


def test_seed_first_tick_without_slide_rendering_writes_text_only_import(
    app_settings: Settings,
) -> None:
    with running_default_app(app_settings) as client:
        ctx = client.ctx
        assert not ctx.tools.ppt_render
        wait_for_first_tick(ctx)

        assert_first_tick_outputs(ctx)
        values = properties(ctx, IMPORT_NOTE)
        assert values["slides_rendered"] is False
        assert values["render_error"] == RENDER_UNAVAILABLE
        assert not (ctx.settings.vault_path / SLIDE_IMAGES).exists()
        assert RENDER_FAILED_TYPE not in _open_notification_types(ctx)
        assert client.get("/api/health").status_code == 200


@pytest.mark.requires_soffice
def test_seed_first_tick_with_slide_rendering_writes_one_png_per_slide(
    app_settings: Settings,
) -> None:
    if find_soffice() is None or find_pdftoppm() is None:
        message = "soffice and pdftoppm are not installed"
        if os.environ.get(REQUIRE_SOFFICE_ENV) == "1":
            pytest.fail(message)
        pytest.skip(message)

    with running_default_app(app_settings, tool_probe=probe_tools) as client:
        ctx = client.ctx
        assert ctx.tools.ppt_render, ctx.tools.reasons
        wait_for_first_tick(ctx)

        assert_first_tick_outputs(ctx)
        values = properties(ctx, IMPORT_NOTE)
        assert values["slides_rendered"] is True
        folder = ctx.settings.vault_path / SLIDE_IMAGES / str(values["content_hash"])
        images = sorted(folder.iterdir())
        assert [image.name for image in images] == [
            f"slide-{slide_label(n)}.png" for n in range(1, len(SLIDES) + 1)
        ]
        assert all(image.read_bytes().startswith(PNG_MAGIC) for image in images)


# --- the seed candidate (07 6.3) ------------------------------------------------------


def test_seed_candidate_survives_sample_deck_import(
    app_ctx: AppContext, tmp_path: Path
) -> None:
    notifications.register(app_ctx)
    renderer = SlideRenderer(available=False, profile_dir=tmp_path / "lo_profile")
    watcher = build_watcher(app_ctx, renderer=renderer)
    before = seed_candidate_state(app_ctx)

    result = watcher.import_file(
        DECK_SOURCE_PATH, origin=WriteOrigin.AGENT, job_id=IMPORT_JOB_ID
    )
    KnowledgeLinker(app_ctx).sync(DECK_SOURCE_PATH)

    assert result["outcome"] == "imported", result
    import_note = parse_import_note(vault_text(app_ctx, IMPORT_NOTE) or "")
    candidate_slide = seed_candidate_record().slide_number
    assert (
        before.slide_hash == import_note.frontmatter.slide_hashes[candidate_slide - 1]
    )
    assert seed_candidate_state(app_ctx) == before
    assert before.decision == "pending" and before.invalidated is False
