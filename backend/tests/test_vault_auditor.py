"""The vault auditor: checks, the weekly report and its schedule (docs 03 6).

The auditor runs against the seeded sample vault with the real index, writer,
Git and knap CLI. Notes that trigger a check are written behind the app's back
(as Obsidian would) and indexed with ``Indexer.refresh_paths``.
"""

from __future__ import annotations

import hashlib
import os
import threading
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Final

import pytest

from backend.app_context import AppContext, build_context
from backend.core import notifications
from backend.core.guardrails import WriteOrigin
from backend.core.note_file import body_sha256, parse_note
from backend.core.ppt_format import (
    CandidateRecord,
    ImportFrontmatter,
    ImportNote,
    KnowledgeEntry,
    KnowledgeNote,
    SlideSection,
    build_import_note,
    build_knowledge_note,
    serialise_candidate,
)
from backend.settings import build_settings
from backend.tests.conftest import INDEX_READY_TIMEOUT_S, FrozenClock, app_environ
from backend.tests.test_git_manager import commit_count
from backend.workers import supervisor as supervisor_module
from backend.workers.jobs import PRIORITY_PERIODIC, Job
from backend.workers.supervisor import SUPERVISOR, JobContext, Tick
from backend.workers.vault_auditor import (
    VAULT_AUDITOR,
    AuditReport,
    VaultAuditor,
    install,
)

TODAY: Final = "2026-10-06"
REPORT_PATH: Final = f"90_Dashboards/Weekly_Audit_{TODAY}.md"
EVIDENCE: Final = "evidence-lab"
DEVICE: Final = "device-lineage-eln"
SIMULATION: Final = "computational-sim"
REVIEW_FOLDER: Final = "00_Inbox/PPT_연결검토/deck"
SOURCE: Final = "TBG/deck.pptx"
SHA_A: Final = "a" * 64
SLIDE_HASH: Final = "0123456789abcdef"


# --- helpers ------------------------------------------------------------------------


def put_file(ctx: AppContext, rel: str, text: str) -> None:
    """Write a file behind the app's back and index it."""
    target = ctx.settings.vault_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    assert ctx.indexer is not None
    ctx.indexer.refresh_paths([rel])


def put_bytes(ctx: AppContext, rel: str, data: bytes) -> None:
    target = ctx.settings.vault_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    assert ctx.indexer is not None
    ctx.indexer.refresh_paths([rel])


def note(note_type: str, body: str = "", **values: str | list[str]) -> str:
    lines = ["---", f"type: {note_type}"]
    for key, value in values.items():
        if isinstance(value, list):
            lines.append(f"{key}:")
            lines.extend(f'  - "{item}"' for item in value)
        else:
            lines.append(f'{key}: "{value}"')
    lines += ["---", body]
    return "\n".join(lines) + "\n"


def measurement(name: str, **values: str) -> str:
    fields = {
        "meas_id": name,
        "technique": "Raman",
        "sample": "[[S-261006-01]]",
        "date": "2026-10-09",
        "raw_path": "raman/Raman-261007-01.csv",
        "status": "processed",
        "quality": "ok",
    }
    fields.update(values)
    return note("measurement", f"# {name}", **fields)


def device(name: str, **values: str | list[str]) -> str:
    fields: dict[str, str | list[str]] = {"stack": "[[STK-A]]", "status": "measured"}
    fields.update(values)
    return note("device", f"# {name}", **fields)


def lines_of(report: AuditReport, title: str) -> tuple[str, ...]:
    section = report.section(title)
    assert section is not None, title
    return section.lines


def disk(ctx: AppContext, rel: str) -> str:
    return (ctx.settings.vault_path / rel).read_text(encoding="utf-8")


@contextmanager
def profile_context(tmp_path: Path, profile: str) -> Iterator[AppContext]:
    """A seeded vault with ``profile`` active and the index ready."""
    folders = [tmp_path / name for name in ("vault", "state", "user_profiles")]
    for folder in folders:
        folder.mkdir()
    environ = app_environ(*folders, ACTIVE_PROFILE=profile)
    ctx = build_context(build_settings(environ))
    try:
        ctx.start_index()
        assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        yield ctx
    finally:
        ctx.close()


@pytest.fixture
def device_ctx(tmp_path: Path) -> Iterator[AppContext]:
    with profile_context(tmp_path, DEVICE) as ctx:
        yield ctx


@pytest.fixture
def auditor(app_ctx: AppContext) -> VaultAuditor:
    return VaultAuditor(app_ctx)


def candidate(
    *, decision: str = "pending", invalidated: bool = False, target: str = "Magic angle"
) -> CandidateRecord:
    return CandidateRecord(
        decision=decision,
        link_method="llm_inferred",
        slide_number=1,
        evidence_sentence="Flat bands appear near the magic angle.",
        target_note=target,
        reason="The slide names the concept.",
        confidence=0.8,
        invalidated=invalidated,
        slide_hash=SLIDE_HASH,
        source_path=SOURCE,
        source_sha256=SHA_A,
        content_hash=SHA_A,
    )


def import_note(*, source_missing: bool, slides_rendered: bool) -> str:
    frontmatter = ImportFrontmatter(
        title="deck",
        project="TBG",
        target="",
        source_path=SOURCE,
        source_sha256=SHA_A,
        content_hash=SHA_A,
        slide_hashes=(SLIDE_HASH,),
        slides_rendered=slides_rendered,
        source_missing=source_missing,
    )
    slides = (SlideSection(number=1, text="Flat bands"),)
    return build_import_note(
        ImportNote(frontmatter=frontmatter, deck_name="deck", slides=slides)
    )


# --- the seeded vault (03 6.3) ------------------------------------------------------

# The seed vault's own pending candidate (docs 07 6.3).
SEED_CANDIDATE_LINE: Final = (
    "[[LabMeeting-261006 s05 Magic angle f6e9e1cb]] · `Magic angle`"
)
DEVICE_PENDING_LINE: Final = (
    "- [[2026-11-03 R01 G-SQ-001 gate sweep]] · IV-gate"
    " · `iv/2026-11-03_R01_G-SQ-001_gate_sweep.csv`"
)
SEEDED_BODIES: Final[dict[str, str]] = {
    EVIDENCE: f"""# 주간 점검 2026-10-06

## 분석 대기 (2)

- [[Raman-261007-01]] · Raman · `raman/Raman-261007-01.csv`
- [[Raman-261007-02]] · Raman · `raman/Raman-261007-02.csv`

## 품질 확인 (0)

없음

## 미검토 후보 (1)

- {SEED_CANDIDATE_LINE}

## 계보 누락 (0)

없음

## 끊긴 링크 (0)

없음

## 빈 원본 경로 (0)

없음

## 고아 노트 (0)

없음

## 장비 이슈 (0)

없음

## 볼트 상태 (0)

없음
""",
    DEVICE: f"""# 주간 점검 2026-10-06

## 분석 대기 (1)

{DEVICE_PENDING_LINE}

## 품질 확인 (0)

없음

## 미검토 후보 (1)

- {SEED_CANDIDATE_LINE}

## 계보 누락 (0)

없음

## 끊긴 링크 (0)

없음

## 빈 원본 경로 (0)

없음

## 고아 노트 (0)

없음

## 쿨다운에 넣었지만 런이 없는 소자 (0)

없음

## 볼트 상태 (0)

없음
""",
    SIMULATION: f"""# 주간 점검 2026-10-06

## 분석 대기 (1)

- [[SIM-261102-01]] · md · `sim/SIM-261102-01.csv`

## 품질 확인 (0)

없음

## 미검토 후보 (1)

- {SEED_CANDIDATE_LINE}

## 계보 누락 (0)

없음

## 끊긴 링크 (0)

없음

## 빈 원본 경로 (0)

없음

## 고아 노트 (0)

없음

## 볼트 상태 (0)

없음
""",
}
SEEDED_PENDING: Final = {EVIDENCE: 2, DEVICE: 1, SIMULATION: 1}


def expected_seeded_report(profile: str) -> str:
    body = SEEDED_BODIES[profile]
    return f"""---
type: weekly_audit
date: "{TODAY}"
profile: "{profile}"
pending_analysis: {SEEDED_PENDING[profile]}
quality_check: 0
pending_candidates: 1
lineage_warnings: 0
broken_links: 0
data_path_issues: 0
orphans: 0
profile_issues: 0
generated_by: "worker:vault_auditor"
body_sha256: "{body_sha256(body)}"
---
{body}"""


@pytest.mark.parametrize("profile", [EVIDENCE, DEVICE, SIMULATION])
def test_seeded_vault_report_matches_design_format(
    tmp_path: Path, profile: str
) -> None:
    with profile_context(tmp_path, profile) as ctx:
        result = VaultAuditor(ctx).run_audit(origin=WriteOrigin.HUMAN_TRIGGERED)
        assert result.path == REPORT_PATH
        assert result.written is True
        assert disk(ctx, REPORT_PATH) == expected_seeded_report(profile)


def test_run_audit_writes_report_as_worker_in_one_batch(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    before = commit_count(app_ctx.settings.vault_path)
    result = auditor.run_audit(origin=WriteOrigin.HUMAN_TRIGGERED)
    assert len(result.batch_ids) == 1
    assert commit_count(app_ctx.settings.vault_path) > before
    assert app_ctx.audit is not None
    record = app_ctx.audit.tail(1, result="allowed")[0]
    assert record.path == REPORT_PATH
    assert record.origin == "human_triggered"
    assert record.origin_detail == "worker:vault_auditor"
    assert record.action == f"weekly audit {TODAY}"


def test_summary_counts_without_writing(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    summary = auditor.summary()
    assert summary.to_dict() == {
        "pending_analysis": 2,
        "quality_check": 0,
        "pending_candidates": 1,
        "lineage_warnings": 0,
        "broken_links": 0,
        "data_path_issues": 0,
        "orphans": 0,
        "profile_issues": 0,
    }
    assert not (app_ctx.settings.vault_path / REPORT_PATH).exists()


# --- analysis sections (03 6.2) -----------------------------------------------------


def test_pending_analysis_lists_pending_notes_only(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-01.md",
        measurement("Raman-261009-01", status="raw", raw_path="raman/practice.csv"),
    )
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-02.md",
        measurement("Raman-261009-02", status="processed"),
    )
    lines = lines_of(auditor.report(), "분석 대기")
    assert "[[Raman-261009-01]] · Raman · `raman/practice.csv`" in lines
    assert not any("Raman-261009-02" in line for line in lines)
    assert not any("Raman-261006-01" in line for line in lines)


def test_pending_note_without_plugin_marked_no_plugin(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        "20_Measurements/PL/PL-261009-01.md",
        measurement(
            "PL-261009-01", technique="PL", status="raw", raw_path="pl/PL-261008-01.csv"
        ),
    )
    report = auditor.report()
    lines = lines_of(report, "분석 대기")
    assert "[[PL-261009-01]] · PL · `pl/PL-261008-01.csv` · `no_plugin`" in lines
    assert "[[Raman-261007-01]] · Raman · `raman/Raman-261007-01.csv`" in lines
    assert report.summary.pending_analysis == 3


def test_quality_check_lists_check_notes_only(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-01.md",
        measurement("Raman-261009-01", quality="check"),
    )
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-02.md",
        measurement("Raman-261009-02", quality="ok"),
    )
    report = auditor.report()
    assert lines_of(report, "품질 확인") == ("[[Raman-261009-01]] · Raman",)
    assert report.summary.quality_check == 1


def test_uncertain_marker_counts_as_empty_data_path(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-01.md",
        measurement("Raman-261009-01", raw_path="⟦?⟧"),
    )
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-02.md",
        measurement("Raman-261009-02", raw_path="raman/missing.csv"),
    )
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-03.md",
        measurement("Raman-261009-03", raw_path="/etc/hosts"),
    )
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-04.md",
        measurement("Raman-261009-04", raw_path="raman/practice.csv"),
    )
    report = auditor.report()
    assert lines_of(report, "빈 원본 경로") == (
        "[[Raman-261009-01]] · 빈 값",
        "[[Raman-261009-02]] · 원본 경로 오류 · `raw_not_found` · `raman/missing.csv`",
        "[[Raman-261009-03]] · 원본 경로 오류 · `raw_absolute` · `/etc/hosts`",
    )
    assert report.summary.data_path_issues == 3


# --- link candidates ----------------------------------------------------------------


def test_invalidated_candidates_excluded_from_pending_count(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        f"{REVIEW_FOLDER}/pending.md",
        serialise_candidate(candidate(), deck_name="deck"),
    )
    put_file(
        app_ctx,
        f"{REVIEW_FOLDER}/invalidated.md",
        serialise_candidate(candidate(invalidated=True), deck_name="deck"),
    )
    put_file(
        app_ctx,
        f"{REVIEW_FOLDER}/approved.md",
        serialise_candidate(candidate(decision="approved"), deck_name="deck"),
    )
    report = auditor.report()
    assert lines_of(report, "미검토 후보") == (
        "무효화된 후보 1건",
        SEED_CANDIDATE_LINE,
        "[[pending]] · `Magic angle`",
    )
    assert report.summary.pending_candidates == 2


def test_stale_links_and_broken_candidates_counted_separately(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        f"{REVIEW_FOLDER}/broken.md",
        note("ppt_link_candidate", "# broken", decision="pending"),
    )
    entries = (
        KnowledgeEntry(1, "Magic angle", "Flat bands", "explicit_link", SHA_A),
        KnowledgeEntry(1, "Raman 2D band", "2D", "explicit_link", SHA_A, stale=True),
    )
    knowledge = KnowledgeNote(
        title="deck",
        deck_name="deck",
        source_path=SOURCE,
        source_sha256=SHA_A,
        content_hash=SHA_A,
        track_b_status="not_run",
        track_b_content_hash="",
        entries=entries,
    )
    put_file(
        app_ctx,
        "30_Analysis/PPT_Knowledge/deck.knowledge.md",
        build_knowledge_note(knowledge),
    )
    report = auditor.report()
    assert lines_of(report, "미검토 후보") == (
        "`stale` 연결 1건",
        "`candidate_invalid` 1건",
        SEED_CANDIDATE_LINE,
    )
    assert report.summary.pending_candidates == 1


# --- lineage (01 chapter 5) ---------------------------------------------------------


def test_missing_parent_reported_for_required_link_only(
    device_ctx: AppContext,
) -> None:
    run = note(
        "run",
        "# run",
        device="⟦?⟧",
        cooldown="",
        kind="Shapiro",
        date="2026-10-29",
        data_path="iv/2026-10-28_R01_G-SQ-001_shapiro.csv",
        status="processed",
    )
    put_file(device_ctx, "22_Runs/2026-10-29 R01 G-SQ-001 Shapiro.md", run)
    put_file(device_ctx, "13_Stacks/STK-C.md", note("stack", flakes=["[[Gr-F07]]"]))
    report = VaultAuditor(device_ctx).report()
    assert lines_of(report, "계보 누락") == (
        "[[2026-10-29 R01 G-SQ-001 Shapiro]] · `missing_parent` · `device`",
    )
    assert report.summary.lineage_warnings == 1


def test_lineage_codes_reported_for_triggering_notes_only(
    device_ctx: AppContext,
) -> None:
    put_file(device_ctx, "14_Devices/X-AB-100.md", device("X-AB-100", stack="[[No]]"))
    put_file(
        device_ctx, "14_Devices/X-AB-101.md", device("X-AB-101", stack="[[hBN-F12]]")
    )
    put_file(
        device_ctx,
        "14_Devices/X-AB-102.md",
        device("X-AB-102", stack=["[[STK-A]]", "[[STK-B]]"]),
    )
    put_file(device_ctx, "14_Devices/X-AB-103.md", device("X-AB-103", status="gone"))
    put_file(device_ctx, "14_Devices/X-AB-104.md", device("X-AB-104"))
    put_file(device_ctx, "14_Devices/weird device.md", device("weird device"))
    put_file(
        device_ctx,
        "21_Cooldowns/CD-261110-01.md",
        note(
            "cooldown",
            fridge="",
            devices=["[[X-AB-104]]"],
            date_start="2026-11-10",
        ),
    )
    put_file(
        device_ctx,
        "11_Protocols/PRT-test-v1.md",
        note("protocol", version="1", stacks=["[[STK-A]]"]),
    )
    report = VaultAuditor(device_ctx).report()
    assert lines_of(report, "계보 누락") == (
        "[[CD-261110-01]] · `required_field_missing` · `fridge`",
        "[[X-AB-100]] · `broken_parent` · `stack`",
        "[[X-AB-101]] · `wrong_parent_type` · `stack`",
        "[[X-AB-102]] · `bad_cardinality` · `stack`",
        "[[X-AB-103]] · `enum_violation` · `status`",
        "[[PRT-test-v1]] · `inverse_mismatch` · `stacks`",
        "[[weird device]] · `name_pattern_mismatch`",
    )
    assert report.summary.lineage_warnings == 5


# --- links --------------------------------------------------------------------------


def test_broken_property_link_listed_and_body_links_counted(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    missing = [f"Missing {number:02d}" for number in range(1, 26)]
    body = "\n".join(f"- [[{name}]]" for name in missing) + "\n- [[Dup]]\n"
    put_file(app_ctx, "00_Inbox/Dup.md", "# Dup\n")
    put_file(app_ctx, "50_Concepts/Dup.md", "# Dup\n")
    put_file(app_ctx, "00_Inbox/Linker.md", f'---\nrelated: "[[Nowhere]]"\n---\n{body}')
    report = auditor.report()
    section = report.section("끊긴 링크")
    assert section is not None
    assert section.count == 26
    assert section.lines[:3] == (
        "본문 링크와 임베드 25건 (앞 20건만 적음)",
        "모호한 링크 1건",
        "[[Linker]] · `related: Nowhere`",
    )
    assert section.lines[3:] == tuple(f"[[Linker]] · `{name}`" for name in missing[:20])
    assert section.more == 5
    assert report.summary.broken_links == 26


def test_broken_links_from_audit_reports_not_counted(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        "90_Dashboards/Weekly_Audit_2026-09-29.md",
        note("weekly_audit", "- [[Gone note]]", date="2026-09-29"),
    )
    put_file(app_ctx, "00_Inbox/Idea.md", "- [[Gone note]]\n")
    report = auditor.report()
    assert lines_of(report, "끊긴 링크") == (
        "본문 링크와 임베드 1건 (앞 1건만 적음)",
        "[[Idea]] · `Gone note`",
    )


def test_orphan_ignores_links_from_audit_reports(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(app_ctx, "50_Concepts/Lonely.md", note("concept", "# Lonely"))
    put_file(app_ctx, "50_Concepts/Reported.md", note("concept", "# Reported"))
    put_file(app_ctx, "50_Concepts/Cited.md", note("concept", "# Cited"))
    put_file(app_ctx, "50_Concepts/Self.md", note("concept", "See [[Self]]"))
    put_file(app_ctx, "00_Inbox/Untyped.md", "# no links at all\n")
    put_file(
        app_ctx,
        "90_Dashboards/Weekly_Audit_2026-09-29.md",
        note("weekly_audit", "- [[Reported]]", date="2026-09-29"),
    )
    put_file(app_ctx, "00_Inbox/Reader.md", "Read [[Cited]].\n")
    report = auditor.report()
    assert lines_of(report, "고아 노트") == ("[[Lonely]]", "[[Reported]]", "[[Self]]")
    assert report.summary.orphans == 3


# --- profile checks and exclusions --------------------------------------------------


def test_profile_audit_check_rows_become_section(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        "60_Instruments/AFM-1.md",
        note("instrument", "# AFM-1", status="issue", issue="tip broken"),
    )
    put_file(
        app_ctx, "60_Instruments/AFM-2.md", note("instrument", "# AFM-2", status="ok")
    )
    report = auditor.report()
    assert lines_of(report, "장비 이슈") == ("[[AFM-1]] · `tip broken`",)
    assert report.summary.profile_issues == 1


def test_templates_folder_notes_are_not_audited(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(
        app_ctx,
        "99_Templates/Raman-261009-09.md",
        measurement("Raman-261009-09", status="raw", raw_path="⟦?⟧", sample="[[No]]"),
    )
    report = auditor.report()
    text = "\n".join(line for section in report.sections for line in section.lines)
    assert "Raman-261009-09" not in text
    assert report.summary.to_dict() == VaultAuditor(app_ctx).summary().to_dict()
    assert report.summary.pending_analysis == 2


# --- vault state --------------------------------------------------------------------


def test_vault_state_counts_problem_files(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    put_file(app_ctx, "00_Inbox/Broken fm.md", "---\ntitle: [unclosed\n---\n# x\n")
    put_file(
        app_ctx,
        "20_Measurements/Raman/Raman-261009-01.md",
        measurement("Raman-261009-01", date="⟦?⟧", peak_position="high"),
    )
    nfd_name = unicodedata.normalize("NFD", "한글 노트") + ".md"
    put_file(app_ctx, f"00_Inbox/{nfd_name}", "# nfd\n")
    os.symlink(
        app_ctx.settings.vault_path / "00_Inbox" / "Broken fm.md",
        app_ctx.settings.vault_path / "00_Inbox" / "link.md",
    )
    put_file(
        app_ctx,
        "30_Analysis/PPT_Imports/TBG/deck.import.md",
        import_note(source_missing=True, slides_rendered=False),
    )
    put_file(
        app_ctx,
        "30_Analysis/PPT_Imports/TBG/bad.import.md",
        note("ppt_import", "# bad"),
    )
    put_bytes(app_ctx, "_attachments/PPT_Imports/abc/slide-01.png", b"0" * 10)
    put_bytes(app_ctx, "_attachments/PPT_Imports/abc/slide-02.png", b"0" * 5)
    put_bytes(app_ctx, "_attachments/PPT_Imports/def/slide-01.png", b"0" * 1)
    section = auditor.report().section("볼트 상태")
    assert section is not None
    assert section.lines == (
        "frontmatter 오류 노트 1건",
        "`type_mismatch` 값 1건",
        "`⟦?⟧` 값 1건",
        "NFD 이름 1건",
        "심링크 1건",
        "`source_missing` 가져오기 노트 1건",
        "`slides_rendered: false` 가져오기 노트 1건",
        "형식이 깨진 가져오기 노트 1건",
        "`_attachments/PPT_Imports` 폴더 2개, 16 바이트",
    )
    assert section.count == 8


# --- writing the report (03 6.3, 02 chapter 4) --------------------------------------


def test_same_day_rerun_with_same_result_writes_nothing(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    first = auditor.run_audit(origin=WriteOrigin.AGENT)
    assert first.written is True
    text = disk(app_ctx, REPORT_PATH)
    commits = commit_count(app_ctx.settings.vault_path)
    second = auditor.run_audit(origin=WriteOrigin.HUMAN_TRIGGERED)
    assert second.written is False
    assert second.batch_ids == ()
    assert disk(app_ctx, REPORT_PATH) == text
    assert commit_count(app_ctx.settings.vault_path) == commits


def test_changed_result_overwrites_same_day_report(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    auditor.run_audit(origin=WriteOrigin.AGENT)
    put_file(app_ctx, "50_Concepts/Lonely.md", note("concept", "# Lonely"))
    result = auditor.run_audit(origin=WriteOrigin.AGENT)
    assert result.written is True
    assert "- [[Lonely]]" in disk(app_ctx, REPORT_PATH)
    assert parse_note(disk(app_ctx, REPORT_PATH)).values()["orphans"] == 1


def test_edited_report_not_overwritten(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    auditor.run_audit(origin=WriteOrigin.AGENT)
    edited = disk(app_ctx, REPORT_PATH) + "\n사람이 남긴 메모\n"
    put_file(app_ctx, REPORT_PATH, edited)
    put_file(app_ctx, "50_Concepts/Lonely.md", note("concept", "# Lonely"))
    result = auditor.run_audit(origin=WriteOrigin.AGENT)
    assert result.written is False
    assert disk(app_ctx, REPORT_PATH) == edited
    pending = app_ctx.vault_state.pending.get_for_path(REPORT_PATH)
    assert pending is not None
    assert pending.reason == "body_edited"


def test_written_report_raises_audit_ready_notification(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    service = notifications.register(app_ctx)
    job = Job("vault_audit", TODAY, WriteOrigin.HUMAN_TRIGGERED)
    context = JobContext(
        "job-1", lambda _: pytest.fail("no follow-up"), threading.Event()
    )
    outcome = auditor.run(job, context)
    assert outcome.result is not None
    assert outcome.result["path"] == REPORT_PATH
    assert outcome.result["written"] is True
    assert outcome.result["summary"] == auditor.summary().to_dict()
    assert len(outcome.batch_ids) == 1
    opened = service.list()
    assert [item.type for item in opened] == ["audit_ready"]
    assert opened[0].path == REPORT_PATH


# --- schedule (03 6.4) --------------------------------------------------------------


def test_schedule_runs_when_last_report_older_than_seven_days(
    app_ctx: AppContext, auditor: VaultAuditor, frozen_clock: FrozenClock
) -> None:
    assert auditor.is_due() is True
    auditor.run_audit(origin=WriteOrigin.AGENT)
    assert auditor.is_due() is False
    frozen_clock.advance(timedelta(days=6))
    assert auditor.is_due() is False
    assert auditor.on_tick(Tick(0, frozen_clock.now)) == ()
    frozen_clock.advance(timedelta(days=1))
    assert auditor.is_due() is True
    jobs = auditor.on_tick(Tick(60, frozen_clock.now))
    assert len(jobs) == 1
    assert jobs[0].kind == "vault_audit"
    assert jobs[0].key == "2026-10-13"
    assert jobs[0].origin is WriteOrigin.AGENT
    assert jobs[0].priority == PRIORITY_PERIODIC
    assert auditor.on_tick(Tick(1, frozen_clock.now)) == ()


def test_schedule_reads_last_run_from_vault_not_state(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    report = "90_Dashboards/Weekly_Audit_2026-10-01.md"
    put_file(app_ctx, report, note("weekly_audit", "# old", date="2026-10-01"))
    assert auditor.is_due() is False
    put_file(app_ctx, report, note("weekly_audit", "# old", date="2026-09-29"))
    assert auditor.is_due() is True
    assert VaultAuditor(app_ctx).last_report_date() is not None


def test_install_registers_worker_and_service(app_ctx: AppContext) -> None:
    supervisor_module.install(app_ctx)
    install(app_ctx)
    auditor = app_ctx.services.get(VAULT_AUDITOR)
    handle = app_ctx.services.get(SUPERVISOR).submit(
        Job("vault_audit", TODAY, WriteOrigin.HUMAN_TRIGGERED)
    )
    assert handle.kind == "vault_audit"
    assert auditor.name == "vault_auditor"


def test_report_listing_has_file_hash(
    app_ctx: AppContext, auditor: VaultAuditor
) -> None:
    auditor.run_audit(origin=WriteOrigin.AGENT)
    listing = auditor.reports()
    assert [item.path for item in listing] == [REPORT_PATH]
    data = (app_ctx.settings.vault_path / REPORT_PATH).read_bytes()
    assert listing[0].sha256 == hashlib.sha256(data).hexdigest()
    assert listing[0].date == TODAY
    assert listing[0].profile == EVIDENCE
