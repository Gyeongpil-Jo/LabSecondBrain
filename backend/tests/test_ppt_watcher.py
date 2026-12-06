"""The PPT watcher (docs 03 chapter 4, D-16).

Rendering is faked with a ``run_tool`` stand-in that writes ``input.pdf`` and
``page-<n>.png`` like LibreOffice and ``pdftoppm`` do, so everything but the real
conversion runs on any machine. Tests marked ``requires_soffice`` use the real
tools (they run in the Docker image, docs 07).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final

import pytest
from pptx import Presentation

from backend.app_context import NOTIFICATIONS, AppContext, build_context
from backend.core import notifications as notifications_module
from backend.core.guardrails import WriteOrigin
from backend.core.note_file import UNCERTAIN, parse_note
from backend.core.notifications import NotificationService
from backend.core.ppt_format import parse_import_note, slide_label
from backend.core.proc import ToolResult, ToolUnavailableError
from backend.settings import build_settings
from backend.tests.conftest import INDEX_READY_TIMEOUT_S, app_environ
from backend.tests.worker_fakes import make_supervisor, running_supervisor, wait_for_job
from backend.workers import ppt_watcher as watcher_module
from backend.workers import supervisor as supervisor_module
from backend.workers.jobs import PRIORITY_HUMAN, PRIORITY_PERIODIC, Job, JobHandle
from backend.workers.ppt_deck import copy_with_hash, extract_slides
from backend.workers.ppt_gate import SeenEntry, StabilityGate, list_decks
from backend.workers.ppt_render import (
    SlideRenderer,
    find_pdftoppm,
    find_soffice,
)
from backend.workers.ppt_watcher import (
    PPT_WATCHER,
    PptWatcher,
    build_watcher,
    imported_decks,
)
from backend.workers.supervisor import SUPERVISOR
from sample_ppt_watch.make_sample_deck import (
    DECK_PATH,
    HIDDEN_SLIDE_NUMBER,
    KOREAN_SLIDE_BODY,
    KOREAN_SLIDE_NUMBER,
    SAMPLE_ID,
    SLIDES,
    SlideSpec,
    build_deck,
)

PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
PROJECT: Final = "TBG"
SAMPLE_DECK: Final = f"{PROJECT}/LabMeeting-261006.pptx"
IMPORTS: Final = "30_Analysis/PPT_Imports"
ATTACHMENT_IMAGES: Final = "_attachments/PPT_Imports"
SAMPLE_NOTE: Final = f"{IMPORTS}/{PROJECT}/{SAMPLE_ID}/LabMeeting-261006.import.md"
OTHER_SAMPLE: Final = "S-261006-02"
MEASUREMENT_ID: Final = "Raman-261007-01"
JOB_ID: Final = "20261006T090000-abcdef"
QUIET_S: Final = 2.0
GIVE_UP_S: Final = 120.0
HUNDRED: Final = 100
REQUIRE_SOFFICE_ENV: Final = "LSB_REQUIRE_SOFFICE"


# --- fakes ------------------------------------------------------------------------


@dataclass
class FakeClock:
    """The gate's monotonic clock."""

    now: float = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class FakeTools:
    """``run_tool`` for ``soffice`` and ``pdftoppm``: writes their output files.

    ``pages`` overrides the page count; ``missing`` makes ``soffice`` absent.
    """

    calls: list[list[str]] = field(default_factory=list)
    pages: int | None = None
    missing: bool = False

    def __call__(
        self, argv: Sequence[str], *, timeout_s: float, cwd: Path | None = None
    ) -> ToolResult:
        self.calls.append(list(argv))
        assert cwd is not None
        if self.missing:
            raise ToolUnavailableError(argv[0], "FileNotFoundError")
        if argv[0] == "soffice":
            (cwd / "input.pdf").write_bytes(b"%PDF-1.4 fake")
        else:
            self._pages(cwd)
        return ToolResult(0, b"", b"", 0.0)

    def _pages(self, job_dir: Path) -> None:
        count = self.pages
        if count is None:
            count = len(Presentation(str(job_dir / "input.pptx")).slides)
        width = len(str(count))
        for number in range(1, count + 1):
            data = PNG_MAGIC + f"page {number}".encode()
            (job_dir / f"page-{number:0{width}d}.png").write_bytes(data)


def fake_renderer(
    tmp_path: Path, tools: FakeTools, *, available: bool = True
) -> SlideRenderer:
    return SlideRenderer(
        available=available,
        profile_dir=tmp_path / "lo_profile",
        soffice="soffice",
        pdftoppm="pdftoppm",
        run=tools,
    )


@dataclass
class Submitted:
    """A ``submit`` stand-in that keeps the jobs."""

    jobs: list[Job] = field(default_factory=list)

    def __call__(self, job: Job) -> JobHandle:
        self.jobs.append(job)
        return JobHandle(
            id=str(len(self.jobs)),
            kind=job.kind,
            key=job.key,
            state="queued",
            created_at="",
        )


# --- fixtures -----------------------------------------------------------------------


@pytest.fixture
def ppt_root(tmp_path: Path) -> Path:
    root = tmp_path / "ppt_watch"
    (root / PROJECT).mkdir(parents=True)
    return root


@pytest.fixture
def ctx(tmp_path: Path, ppt_root: Path) -> Iterator[AppContext]:
    """A context over the seeded sample vault, the PPT root at ``ppt_root``."""
    folders = [tmp_path / name for name in ("vault", "state", "user_profiles")]
    for folder in folders:
        folder.mkdir()
    environ = app_environ(*folders, PPT_WATCH_PATH=str(ppt_root))
    context = build_context(build_settings(environ))
    try:
        context.start_index()
        assert context.wait_index_ready(INDEX_READY_TIMEOUT_S)
        notifications_module.install(context)
        yield context
    finally:
        context.close()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def tools() -> FakeTools:
    return FakeTools()


@pytest.fixture
def watcher(
    ctx: AppContext, tmp_path: Path, ppt_root: Path, tools: FakeTools, clock: FakeClock
) -> PptWatcher:
    gate = StabilityGate(ppt_root, monotonic=clock)
    return build_watcher(ctx, renderer=fake_renderer(tmp_path, tools), gate=gate)


# --- helpers ------------------------------------------------------------------------


def save_deck(path: Path, slides: Sequence[SlideSpec]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    build_deck(tuple(slides)).save(str(path))
    return path


def copy_sample(ppt_root: Path, source_path: str = SAMPLE_DECK) -> Path:
    target = ppt_root / source_path
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DECK_PATH, target)
    return target


@dataclass
class ImportRun:
    result: dict[str, object]
    follow_ups: list[str]
    batch_ids: list[str]


def run_import(
    watcher: PptWatcher,
    source_path: str = SAMPLE_DECK,
    *,
    origin: WriteOrigin = WriteOrigin.AGENT,
) -> ImportRun:
    follow_ups: list[str] = []
    batch_ids: list[str] = []
    result = watcher.import_file(
        source_path,
        origin=origin,
        job_id=JOB_ID,
        batch_ids=batch_ids,
        follow_up=follow_ups.append,
    )
    return ImportRun(result, follow_ups, batch_ids)


def vault_path(ctx: AppContext, rel: str) -> Path:
    return ctx.settings.vault_path / rel


def read_note(ctx: AppContext, rel: str) -> str:
    return vault_path(ctx, rel).read_text(encoding="utf-8")


def frontmatter(ctx: AppContext, rel: str) -> dict[str, object]:
    note = parse_note(read_note(ctx, rel))
    return {prop.key: prop.value for prop in note.properties}


def notifier(ctx: AppContext) -> NotificationService:
    service = ctx.services.get(NOTIFICATIONS)
    assert isinstance(service, NotificationService)
    return service


def open_notifications(ctx: AppContext, type: str) -> list[dict[str, object]]:
    return [item.to_dict() for item in notifier(ctx).list() if item.type == type]


def image_folders(ctx: AppContext) -> list[str]:
    folder = vault_path(ctx, ATTACHMENT_IMAGES)
    return sorted(entry.name for entry in folder.iterdir()) if folder.is_dir() else []


def audit_count(ctx: AppContext) -> int:
    assert ctx.audit is not None
    return len(ctx.audit.tail(limit=1000))


def edited_slides(text: str) -> tuple[SlideSpec, ...]:
    """The sample deck with the first slide's body replaced."""
    first = SlideSpec(SLIDES[0].title, (text,), notes=SLIDES[0].notes)
    return (first, *SLIDES[1:])


# --- the folder and the stabilisation gate (03 4.1) ----------------------------------


def test_gate_slow_copy_emits_one_stable_event(
    ppt_root: Path, clock: FakeClock
) -> None:
    data = DECK_PATH.read_bytes()
    target = ppt_root / SAMPLE_DECK
    gate = StabilityGate(ppt_root, monotonic=clock)
    chunk = len(data) // 4 + 1
    events = []
    for start in range(0, len(data), chunk):
        with target.open("ab") as handle:
            handle.write(data[start : start + chunk])
        gate.poke(SAMPLE_DECK)
        events += gate.check()
        clock.advance(1.0)
    events += gate.check()
    clock.advance(QUIET_S)
    events += gate.check()
    events += gate.check()

    assert [(event.source_path, event.stable) for event in events] == [
        (SAMPLE_DECK, True)
    ]
    assert gate.pending() == []


def test_gate_ignores_office_owner_file(ppt_root: Path, clock: FakeClock) -> None:
    folder = ppt_root / PROJECT
    copy_sample(ppt_root)
    for name in ("~$LabMeeting-261006.pptx", ".hidden.pptx", ".~lock.deck.pptx#"):
        shutil.copyfile(DECK_PATH, folder / name)
    (folder / "deck.pptx.tmp").write_bytes(DECK_PATH.read_bytes())
    (folder / "empty.pptx").write_bytes(b"")
    (folder / "link.pptx").symlink_to(DECK_PATH)
    gate = StabilityGate(ppt_root, monotonic=clock)

    gate.poke(f"{PROJECT}/~$LabMeeting-261006.pptx")
    gate.poke(f"{PROJECT}/link.pptx")
    gate.poke(f"{PROJECT}/empty.pptx")

    assert [deck.source_path for deck in list_decks(ppt_root).decks] == [SAMPLE_DECK]
    assert gate.pending() == []


def test_gate_gives_up_on_a_file_that_never_opens(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path, clock: FakeClock
) -> None:
    broken = f"{PROJECT}/broken.pptx"
    (ppt_root / broken).write_bytes(b"PK\x03\x04 not really a zip")
    watcher.gate.poke(broken)
    clock.advance(QUIET_S)
    assert watcher.drain_gate(Submitted()) == 0
    assert open_notifications(ctx, "ppt_failed") == []

    clock.advance(GIVE_UP_S)
    assert watcher.drain_gate(Submitted()) == 0

    [notification] = open_notifications(ctx, "ppt_failed")
    assert notification["params"] == {
        "code": "incomplete_or_corrupt",
        "source_path": broken,
    }
    assert notification["actions"] == ["confirm", "dismiss"]
    seen = watcher.cache.get(broken)
    assert seen is not None and seen.failed


# --- import (03 4.2, 4.5) -----------------------------------------------------------


def test_import_sample_deck_writes_note_images_and_follow_ups(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    copy_sample(ppt_root)

    run = run_import(watcher)

    assert run.result == {
        "outcome": "imported",
        "path": SAMPLE_NOTE,
        "slides_rendered": True,
        "error_code": None,
    }
    assert run.follow_ups == ["knowledge_sync", "track_b"]
    assert len(run.batch_ids) == 1
    values = frontmatter(ctx, SAMPLE_NOTE)
    assert values["project"] == PROJECT
    assert values["target"] == f"[[{SAMPLE_ID}]]"
    assert values["generated_by"] == "worker:ppt_watcher"
    assert values["slides_rendered"] is True
    content_hash = str(values["content_hash"])
    assert image_folders(ctx) == [content_hash]
    images = sorted(vault_path(ctx, f"{ATTACHMENT_IMAGES}/{content_hash}").iterdir())
    assert [image.name for image in images] == [
        f"slide-{slide_label(n)}.png" for n in range(1, len(SLIDES) + 1)
    ]
    assert images[0].read_bytes() == PNG_MAGIC + b"page 1"


def test_import_note_roundtrips_through_parser(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path, tmp_path: Path
) -> None:
    copy_sample(ppt_root)
    run_import(watcher)
    copy = tmp_path / "copy.pptx"
    copy_with_hash(DECK_PATH, copy)

    note = parse_import_note(read_note(ctx, SAMPLE_NOTE))

    extracted = extract_slides(copy)
    assert note.deck_name == "LabMeeting-261006"
    assert note.frontmatter.title == "LabMeeting-261006"
    assert note.frontmatter.source_path == SAMPLE_DECK
    assert note.frontmatter.target == SAMPLE_ID
    assert [(s.number, s.text, s.notes, s.hidden) for s in note.slides] == [
        (s.number, s.text, s.notes, s.hidden) for s in extracted
    ]
    assert note.frontmatter.slide_hashes == tuple(s.slide_hash for s in extracted)
    assert all(slide.image is not None for slide in note.slides)


def test_hidden_slide_keeps_numbering(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    copy_sample(ppt_root)
    run_import(watcher)

    note = parse_import_note(read_note(ctx, SAMPLE_NOTE))

    assert note.hidden_slides == (HIDDEN_SLIDE_NUMBER,)
    assert frontmatter(ctx, SAMPLE_NOTE)["hidden_slides"] == [str(HIDDEN_SLIDE_NUMBER)]
    korean = note.slides[KOREAN_SLIDE_NUMBER - 1]
    assert korean.number == KOREAN_SLIDE_NUMBER
    assert KOREAN_SLIDE_BODY[0] in korean.text
    assert korean.image is not None and korean.image.endswith("slide-04.png")


def test_same_bytes_writes_nothing(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    copy_sample(ppt_root)
    run_import(watcher)
    before = vault_path(ctx, SAMPLE_NOTE).stat().st_mtime_ns
    records = audit_count(ctx)

    again = run_import(watcher, origin=WriteOrigin.HUMAN_TRIGGERED)
    cached = run_import(watcher)

    assert again.result["outcome"] == "unchanged"
    assert again.result["path"] == SAMPLE_NOTE
    assert again.follow_ups == [] and again.batch_ids == []
    assert cached.result["outcome"] == "unchanged"
    assert vault_path(ctx, SAMPLE_NOTE).stat().st_mtime_ns == before
    assert audit_count(ctx) == records


def test_resaved_same_content_writes_nothing(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    target = save_deck(ppt_root / SAMPLE_DECK, SLIDES)
    run_import(watcher)
    old_sha = frontmatter(ctx, SAMPLE_NOTE)["source_sha256"]
    records = audit_count(ctx)
    resaved = build_deck(SLIDES)
    resaved.core_properties.modified = datetime(2026, 10, 7, 12, 0, 0)
    resaved.core_properties.revision = 2
    resaved.save(str(target))

    run = run_import(watcher)

    assert run.result["outcome"] == "unchanged"
    assert frontmatter(ctx, SAMPLE_NOTE)["source_sha256"] == old_sha
    seen = watcher.cache.get(SAMPLE_DECK)
    assert seen is not None and seen.source_sha256 != old_sha
    assert audit_count(ctx) == records


def _set_target_as_person(ctx: AppContext, path: str, target: str) -> None:
    writer = ctx.writer
    assert writer is not None
    current = vault_path(ctx, path).read_bytes()
    from backend.core.vault_writer import sha256_hex

    with writer.batch(WriteOrigin.HUMAN_EDIT, "api:notes.properties", "edit") as batch:
        batch.patch_frontmatter(path, {"target": target}, if_match=sha256_hex(current))


def test_changed_content_overwrites_and_keeps_old_png_folder(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    target = save_deck(ppt_root / SAMPLE_DECK, SLIDES)
    run_import(watcher)
    old_hash = str(frontmatter(ctx, SAMPLE_NOTE)["content_hash"])
    _set_target_as_person(ctx, SAMPLE_NOTE, f"[[{OTHER_SAMPLE}]]")
    save_deck(target, edited_slides("A new first slide"))

    run = run_import(watcher)

    assert run.result["outcome"] == "imported"
    assert run.follow_ups == ["knowledge_sync", "track_b"]
    values = frontmatter(ctx, SAMPLE_NOTE)
    new_hash = str(values["content_hash"])
    assert new_hash != old_hash
    assert values["target"] == f"[[{OTHER_SAMPLE}]]"
    assert values["project"] == PROJECT
    assert image_folders(ctx) == sorted([old_hash, new_hash])
    assert "A new first slide" in read_note(ctx, SAMPLE_NOTE)


def test_human_edited_import_note_not_overwritten_and_pending_stored(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    target = save_deck(ppt_root / SAMPLE_DECK, SLIDES)
    run_import(watcher)
    note_file = vault_path(ctx, SAMPLE_NOTE)
    edited = note_file.read_text(encoding="utf-8") + "\nMy own remark.\n"
    note_file.write_text(edited, encoding="utf-8")
    assert ctx.indexer is not None
    ctx.indexer.refresh_paths([SAMPLE_NOTE])
    save_deck(target, edited_slides("Changed after the edit"))

    run = run_import(watcher)

    assert run.result["outcome"] == "failed"
    assert run.result["error_code"] == "generated_file_edited"
    assert note_file.read_text(encoding="utf-8") == edited
    [pending] = ctx.vault_state.pending.list()
    assert pending.path == SAMPLE_NOTE
    assert len(image_folders(ctx)) == 2
    assert len(open_notifications(ctx, "generated_blocked")) == 1


def test_source_changed_during_copy_is_retried(
    watcher: PptWatcher,
    ctx: AppContext,
    ppt_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = copy_sample(ppt_root)

    def copy_then_change(src: Path, dst: Path) -> str:
        digest = copy_with_hash(src, dst)
        with source.open("ab") as handle:
            handle.write(b"still copying")
        return digest

    monkeypatch.setattr(watcher_module, "copy_with_hash", copy_then_change)

    run = run_import(watcher)

    assert run.result["outcome"] == "unchanged"
    assert run.result["error_code"] == "source_changed"
    assert not vault_path(ctx, SAMPLE_NOTE).exists()
    assert watcher.gate.pending() == [SAMPLE_DECK]
    assert watcher.cache.get(SAMPLE_DECK) is None


# --- rendering (03 4.3) -------------------------------------------------------------


def test_page_count_mismatch_writes_no_images(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path, tools: FakeTools
) -> None:
    copy_sample(ppt_root)
    tools.pages = len(SLIDES) - 1

    run = run_import(watcher)

    assert run.result["outcome"] == "imported"
    assert run.result["slides_rendered"] is False
    assert run.result["error_code"] == "page_count_mismatch"
    values = frontmatter(ctx, SAMPLE_NOTE)
    assert values["slides_rendered"] is False
    assert values["render_error"] == "page_count_mismatch"
    assert image_folders(ctx) == []
    assert "![[" not in read_note(ctx, SAMPLE_NOTE)
    [notification] = open_notifications(ctx, "ppt_render_failed")
    assert notification["path"] == SAMPLE_NOTE
    assert notification["params"] == {
        "code": "page_count_mismatch",
        "source_path": SAMPLE_DECK,
    }


def test_render_unavailable_sets_slides_rendered_false(
    ctx: AppContext, ppt_root: Path, tmp_path: Path, tools: FakeTools
) -> None:
    renderer = fake_renderer(tmp_path, tools, available=False)
    watcher = build_watcher(ctx, renderer=renderer)
    copy_sample(ppt_root)

    run = run_import(watcher)

    assert run.result["outcome"] == "imported"
    assert run.result["slides_rendered"] is False
    assert tools.calls == []
    values = frontmatter(ctx, SAMPLE_NOTE)
    assert values["slides_rendered"] is False
    assert values["render_error"] == "render_unavailable"
    assert "![[" not in read_note(ctx, SAMPLE_NOTE)
    assert image_folders(ctx) == []
    assert open_notifications(ctx, "ppt_render_failed") == []


def test_missing_soffice_at_run_time_writes_text_only_and_notifies(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path, tools: FakeTools
) -> None:
    copy_sample(ppt_root)
    tools.missing = True

    run = run_import(watcher)

    assert run.result["slides_rendered"] is False
    assert run.result["error_code"] == "soffice_unavailable"
    assert frontmatter(ctx, SAMPLE_NOTE)["render_error"] == "soffice_unavailable"
    assert len(open_notifications(ctx, "ppt_render_failed")) == 1


def test_renderer_without_executables_is_unavailable(tmp_path: Path) -> None:
    renderer = SlideRenderer(
        available=True, profile_dir=tmp_path, soffice=None, pdftoppm="pdftoppm"
    )

    assert renderer.available is False
    assert renderer.render(tmp_path, 1).error == "render_unavailable"


def test_human_rescan_rerenders_deck_imported_without_images(
    ctx: AppContext, ppt_root: Path, tmp_path: Path, tools: FakeTools
) -> None:
    copy_sample(ppt_root)
    text_only = build_watcher(
        ctx, renderer=fake_renderer(tmp_path, tools, available=False)
    )
    run_import(text_only)
    watcher = build_watcher(ctx, renderer=fake_renderer(tmp_path, tools))

    periodic = run_import(watcher)
    retried = run_import(watcher, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert periodic.result["outcome"] == "unchanged"
    assert retried.result["outcome"] == "imported"
    assert retried.follow_ups == ["knowledge_sync"]
    assert frontmatter(ctx, SAMPLE_NOTE)["slides_rendered"] is True
    assert len(image_folders(ctx)) == 1


def test_slide_number_is_two_digits_until_99_then_unpadded(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    slides = [SlideSpec(f"Slide {n}", (f"Body {n}",)) for n in range(1, HUNDRED + 1)]
    save_deck(ppt_root / PROJECT / "Long deck.pptx", slides)

    run = run_import(watcher, f"{PROJECT}/Long deck.pptx")

    path = str(run.result["path"])
    text = read_note(ctx, path)
    content_hash = str(frontmatter(ctx, path)["content_hash"])
    folder = vault_path(ctx, f"{ATTACHMENT_IMAGES}/{content_hash}")
    names = {image.name for image in folder.iterdir()}
    assert {"slide-07.png", "slide-99.png", "slide-100.png"} <= names
    assert "slide-007.png" not in names
    assert "## Slide 07\n" in text and "## Slide 100\n" in text
    assert "## Slide 007" not in text
    assert (folder / "slide-07.png").read_bytes() == PNG_MAGIC + b"page 7"
    assert [slide_label(7), slide_label(99), slide_label(HUNDRED)] == [
        "07",
        "99",
        "100",
    ]


def test_dash_prefixed_deck_name_never_reaches_argv(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path, tools: FakeTools
) -> None:
    source_path = f"{PROJECT}/-rf --help.pptx"
    copy_sample(ppt_root, source_path)

    run = run_import(watcher, source_path)

    assert run.result["outcome"] == "imported"
    assert [Path(call[0]).name for call in tools.calls] == ["soffice", "pdftoppm"]
    for argv in tools.calls:
        assert not any("rf --help" in argument for argument in argv)
        assert not any(argument.startswith("-rf") for argument in argv)
    assert str(run.result["path"]).endswith("/rf --help.import.md")


# --- target assignment (03 4.4) -----------------------------------------------------


def test_target_single_filename_match_assigned(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    source_path = f"{PROJECT}/{OTHER_SAMPLE} Raman summary.pptx"
    copy_sample(ppt_root, source_path)  # the slides name S-261006-01

    run = run_import(watcher, source_path)

    path = f"{IMPORTS}/{PROJECT}/{OTHER_SAMPLE}/{OTHER_SAMPLE} Raman summary.import.md"
    assert run.result["path"] == path
    assert frontmatter(ctx, path)["target"] == f"[[{OTHER_SAMPLE}]]"


def test_target_ambiguous_goes_to_unassigned_with_marker(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    ambiguous = f"{PROJECT}/{SAMPLE_ID} vs {OTHER_SAMPLE}.pptx"
    copy_sample(ppt_root, ambiguous)
    loose = "Overview.pptx"
    save_deck(ppt_root / loose, [SlideSpec("Plans", ("Nothing to match here",))])

    first = run_import(watcher, ambiguous)
    second = run_import(watcher, loose)

    first_path = (
        f"{IMPORTS}/{PROJECT}/_Unassigned/{SAMPLE_ID} vs {OTHER_SAMPLE}.import.md"
    )
    assert first.result["path"] == first_path
    assert frontmatter(ctx, first_path)["target"] == UNCERTAIN
    second_path = f"{IMPORTS}/_Unassigned/_Unassigned/Overview.import.md"
    assert second.result["path"] == second_path
    assert frontmatter(ctx, second_path)["project"] == UNCERTAIN
    assert frontmatter(ctx, second_path)["target"] == UNCERTAIN
    note = parse_import_note(read_note(ctx, second_path))
    assert note.frontmatter.target == UNCERTAIN


def test_measurement_id_resolves_to_sample_via_link(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    source_path = f"{PROJECT}/Weekly.pptx"
    save_deck(
        ppt_root / source_path,
        [SlideSpec("Raman", (f"Map {MEASUREMENT_ID}: linewidth grows",))],
    )

    run = run_import(watcher, source_path)

    assert run.result["path"] == f"{IMPORTS}/{PROJECT}/{SAMPLE_ID}/Weekly.import.md"
    assert frontmatter(ctx, str(run.result["path"]))["target"] == f"[[{SAMPLE_ID}]]"


def test_name_clash_with_other_deck_gets_source_suffix(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    copy_sample(ppt_root)
    copy_sample(ppt_root, "Other/LabMeeting-261006.pptx")
    run_import(watcher)

    run = run_import(watcher, "Other/LabMeeting-261006.pptx")

    path = str(run.result["path"])
    assert path.rsplit("/", 1)[-1].startswith("LabMeeting-261006 (")
    note = parse_import_note(read_note(ctx, path))
    assert note.deck_name == path.rsplit("/", 1)[-1].removesuffix(".import.md")


def test_slide_text_with_markdown_stays_inside_fence(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    body = (
        "# Not a heading",
        "## Slide 02",
        "[[Fake link]] and ![[embed.png]]",
        "```",
        "> [!warning] not a callout",
        "<script>alert(1)</script>",
    )
    source_path = f"{PROJECT}/Markdown.pptx"
    save_deck(ppt_root / source_path, [SlideSpec("Tricky", body)])

    run = run_import(watcher, source_path)

    path = str(run.result["path"])
    note = parse_import_note(read_note(ctx, path))
    assert note.slide_count == 1
    assert note.slides[0].text == "\n".join(("Tricky", *body))
    assert "````text\nTricky\n# Not a heading" in read_note(ctx, path)
    assert ctx.indexer is not None
    linked = {link.name for link in ctx.indexer.links_of(path).outlinks}
    assert "Fake link" not in linked and "embed.png" not in linked


# --- failures (03 4.6) --------------------------------------------------------------


def test_corrupt_deck_raises_ppt_failed_and_same_bytes_are_not_retried(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    broken = f"{PROJECT}/broken.pptx"
    (ppt_root / broken).write_bytes(b"this is not a presentation")

    first = run_import(watcher, broken)
    cached = run_import(watcher, broken)

    assert first.result == {
        "outcome": "failed",
        "path": None,
        "slides_rendered": None,
        "error_code": "unreadable",
    }
    assert cached.result["error_code"] == "unreadable"
    [notification] = open_notifications(ctx, "ppt_failed")
    assert notification["count"] == 1
    assert notification["params"] == {"code": "unreadable", "source_path": broken}

    retried = run_import(watcher, broken, origin=WriteOrigin.HUMAN_TRIGGERED)

    assert retried.result["error_code"] == "unreadable"
    assert open_notifications(ctx, "ppt_failed")[0]["count"] == 2


def test_missing_source_file_is_failed_without_notification(
    watcher: PptWatcher, ctx: AppContext
) -> None:
    run = run_import(watcher, f"{PROJECT}/gone.pptx")

    assert run.result["outcome"] == "failed"
    assert run.result["error_code"] == "raw_not_found"
    assert open_notifications(ctx, "ppt_failed") == []


def test_unavailable_watch_folder_disables_worker_and_notifies(
    ctx: AppContext, tmp_path: Path, tools: FakeTools, ppt_root: Path
) -> None:
    shutil.rmtree(ppt_root)
    watcher = build_watcher(ctx, renderer=fake_renderer(tmp_path, tools))

    assert watcher.enabled() is False
    assert watcher.enabled() is False
    [notification] = open_notifications(ctx, "ppt_watch_unavailable")
    assert notification["count"] == 1
    assert notification["params"] == {"reason": "missing"}
    assert notification["actions"] == ["dismiss"]

    ppt_root.mkdir()

    assert watcher.enabled() is True
    assert open_notifications(ctx, "ppt_watch_unavailable") == []


# --- rescan and the job flow --------------------------------------------------------


def test_rescan_hands_changed_decks_through_the_gate(
    watcher: PptWatcher, ppt_root: Path, clock: FakeClock
) -> None:
    copy_sample(ppt_root)
    submitted = Submitted()

    summary = watcher.rescan(origin=WriteOrigin.AGENT, submit=submitted)

    assert summary == {"scanned": 1, "queued": 1}
    assert submitted.jobs == []
    clock.advance(QUIET_S)
    assert watcher.drain_gate(submitted) == 1
    [job] = submitted.jobs
    assert (job.kind, job.key, job.origin, job.priority) == (
        "ppt_import",
        SAMPLE_DECK,
        WriteOrigin.AGENT,
        PRIORITY_PERIODIC,
    )
    run_import(watcher)
    assert watcher.rescan(origin=WriteOrigin.AGENT, submit=submitted) == {
        "scanned": 1,
        "queued": 0,
    }


def test_human_rescan_retries_failed_deck(
    watcher: PptWatcher, ppt_root: Path, clock: FakeClock
) -> None:
    source = copy_sample(ppt_root)
    info = source.stat()
    failed = SeenEntry(info.st_size, info.st_mtime_ns, "", "", "failed", "unreadable")
    watcher.cache.put(SAMPLE_DECK, failed)
    submitted = Submitted()

    periodic = watcher.rescan(origin=WriteOrigin.AGENT, submit=submitted)
    human = watcher.rescan(origin=WriteOrigin.HUMAN_TRIGGERED, submit=submitted)
    clock.advance(QUIET_S)
    watcher.drain_gate(submitted)

    assert periodic["queued"] == 0
    assert human["queued"] == 1
    assert watcher.cache.get(SAMPLE_DECK) is None
    [job] = submitted.jobs
    assert (job.origin, job.priority) == (WriteOrigin.HUMAN_TRIGGERED, PRIORITY_HUMAN)


def test_missing_source_is_marked_after_full_listing(
    watcher: PptWatcher, ctx: AppContext, ppt_root: Path
) -> None:
    source = copy_sample(ppt_root)
    run_import(watcher)
    source.unlink()

    watcher.rescan(origin=WriteOrigin.AGENT, submit=Submitted())

    assert frontmatter(ctx, SAMPLE_NOTE)["source_missing"] is True
    assert ctx.indexer is not None
    [deck] = imported_decks(ctx.indexer)
    assert deck.source_missing is True

    copy_sample(ppt_root)
    watcher.rescan(origin=WriteOrigin.AGENT, submit=Submitted())

    assert frontmatter(ctx, SAMPLE_NOTE)["source_missing"] is False


def test_tick_queues_one_periodic_rescan(watcher: PptWatcher) -> None:
    from backend.workers.supervisor import Tick

    [job] = watcher.on_tick(Tick(0, datetime(2026, 10, 6, 9, 0)))

    assert (job.kind, job.key, job.origin, job.priority) == (
        "ppt_rescan",
        "",
        WriteOrigin.AGENT,
        PRIORITY_PERIODIC,
    )


def test_supervisor_runs_import_job_and_reports_result(
    watcher: PptWatcher, ppt_root: Path
) -> None:
    copy_sample(ppt_root)
    supervisor = make_supervisor()
    supervisor.register(watcher)

    with running_supervisor(supervisor):
        handle = supervisor.submit(
            Job("ppt_import", SAMPLE_DECK, WriteOrigin.HUMAN_TRIGGERED)
        )
        finished = wait_for_job(supervisor.jobs, handle.id, timeout_s=60.0)

    assert finished.state == "succeeded"
    assert finished.result is not None
    assert finished.result["outcome"] == "imported"
    assert len(finished.batch_ids) == 1


def test_install_registers_worker_with_supervisor(ctx: AppContext) -> None:
    supervisor_module.install(ctx)

    watcher_module.install(ctx)

    watcher = ctx.services.get(PPT_WATCHER)
    supervisor = ctx.services.get(SUPERVISOR)
    assert watcher in ctx.services.lifecycles()
    assert "ppt_watcher" in [status.name for status in supervisor.status()]


def test_install_without_supervisor_registers_watcher_only(ctx: AppContext) -> None:
    watcher_module.install(ctx)

    assert ctx.services.find(SUPERVISOR) is None
    assert ctx.services.get(PPT_WATCHER) in ctx.services.lifecycles()


# --- real rendering (in the Docker image) -------------------------------------------


@pytest.fixture
def real_renderer(tmp_path: Path) -> SlideRenderer:
    soffice, pdftoppm = find_soffice(), find_pdftoppm()
    if soffice is None or pdftoppm is None:
        message = "soffice and pdftoppm are not installed"
        if os.environ.get(REQUIRE_SOFFICE_ENV) == "1":
            pytest.fail(message)
        pytest.skip(message)
    return SlideRenderer(
        available=True,
        profile_dir=tmp_path / "libreoffice" / "profile",
        soffice=soffice,
        pdftoppm=pdftoppm,
    )


@pytest.mark.requires_soffice
def test_real_render_writes_one_png_per_slide_including_hidden(
    ctx: AppContext, ppt_root: Path, real_renderer: SlideRenderer
) -> None:
    watcher = build_watcher(ctx, renderer=real_renderer)
    copy_sample(ppt_root)

    run = run_import(watcher)

    assert run.result["slides_rendered"] is True, run.result
    content_hash = str(frontmatter(ctx, SAMPLE_NOTE)["content_hash"])
    folder = vault_path(ctx, f"{ATTACHMENT_IMAGES}/{content_hash}")
    images = sorted(folder.iterdir())
    assert [image.name for image in images] == [
        f"slide-{slide_label(n)}.png" for n in range(1, len(SLIDES) + 1)
    ]
    assert all(image.read_bytes().startswith(PNG_MAGIC) for image in images)


@pytest.mark.requires_soffice
def test_real_render_twelve_pages_are_renamed_from_padded_names(
    ctx: AppContext, ppt_root: Path, real_renderer: SlideRenderer
) -> None:
    watcher = build_watcher(ctx, renderer=real_renderer)
    slides = [SlideSpec(f"Slide {n}", (f"Body {n}",)) for n in range(1, 13)]
    source_path = f"{PROJECT}/Twelve.pptx"
    save_deck(ppt_root / source_path, slides)

    run = run_import(watcher, source_path)

    assert run.result["slides_rendered"] is True, run.result
    content_hash = str(frontmatter(ctx, str(run.result["path"]))["content_hash"])
    folder = vault_path(ctx, f"{ATTACHMENT_IMAGES}/{content_hash}")
    assert sorted(image.name for image in folder.iterdir()) == [
        f"slide-{n:02d}.png" for n in range(1, 13)
    ]
