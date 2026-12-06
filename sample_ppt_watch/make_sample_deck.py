"""Build the sample lab-meeting deck and the seed link candidate that goes with it.

Run from the repository root:

    .venv/bin/python -m sample_ppt_watch.make_sample_deck
    .venv/bin/python -m sample_ppt_watch.make_sample_deck --candidate-only

The committed .pptx is the reference (docs 07 section 6.3). python-pptx stamps
the ZIP entries with the save time, so a rebuilt deck has other bytes (and so
another ``source_sha256``) even when every slide is the same. The seed candidate
is therefore always derived from the deck file on disk: the default run rebuilds
the deck and then rewrites the candidate from the new file; ``--candidate-only``
rewrites the candidate from the committed deck and leaves the deck alone. Re-run
the default only when the slide contents below change.
"""

import argparse
import hashlib
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml
from pptx import Presentation
from pptx.presentation import Presentation as PresentationType
from pptx.slide import Slide
from pptx.util import Emu, Pt

from backend.core.note_file import (
    BODY_SHA256_KEY,
    GENERATED_BY_KEY,
    body_sha256,
    parse_note,
    patch_frontmatter,
)
from backend.core.ppt_format import CandidateRecord, candidate_name, serialise_candidate
from backend.workers.ppt_assign import deck_name
from backend.workers.ppt_deck import content_hash, extract_slides

# --- Slide contents (imported by tests) -------------------------------------

SAMPLE_ID = "S-261006-01"
CONCEPT_WIKILINK = "[[Raman 2D band]]"
LITERATURE_CITEKEY = "seo2025moire"
LITERATURE_TITLE = "Moiré renormalization of the Raman 2D band near the magic angle"
SEED_EVIDENCE_SENTENCE = (
    "Near a twist angle of about 1.1 degrees the superlattice bands become "
    "nearly flat, so electron correlations should dominate."
)
SEED_TARGET_NOTE = "Magic angle"

OVERVIEW_SLIDE_TITLE = f"Sample overview: {SAMPLE_ID}"
OVERVIEW_SLIDE_BODY = (
    "Twisted bilayer graphene, target twist 1.1°, hBN encapsulated",
    "Clean central area of about 8 × 10 µm, two bubbles near the edge",
    f"Background: {CONCEPT_WIKILINK}",
)
OVERVIEW_SLIDE_NOTES = (
    "Show the optical image first and point out the clean central area."
)

LITERATURE_SLIDE_TITLE = "Literature"
LITERATURE_SLIDE_BODY = (
    "Seo et al. (2025)",
    LITERATURE_TITLE,
    "Linewidth grows from 26 to above 40 cm⁻¹ below 1.3°",
)

BACKUP_SLIDE_TITLE = "Backup data"
BACKUP_SLIDE_BODY = (
    "2D linewidth by position (cm⁻¹)",
    "Center: 39.3  |  Edge: 34.1  |  Bernal reference: 51.8",
    "2D/G intensity ratio at center: 1.41",
)

KOREAN_SLIDE_TITLE = "측정 계획"
KOREAN_SLIDE_BODY = (
    "다음 주에는 시료 중심부에서 1 µm 간격으로 Raman 맵을 얻는다.",
    "2D 반치폭과 2D/G 세기 비의 분포를 함께 본다.",
    "G 피크 위치로 변형 성분을 따로 추정해 각 무질서와 구분한다.",
)
KOREAN_SLIDE_NOTES = "레이저 출력은 0.5 mW로 유지하고 맵 하나에 두 시간을 잡는다."

SEED_SLIDE_TITLE = "Why the twist angle matters"
SEED_SLIDE_BODY = (SEED_EVIDENCE_SENTENCE,)

LOGISTICS_SLIDE_TITLE = "Lab logistics"
LOGISTICS_SLIDE_BODY = (
    "The cryostat is booked on Thursday afternoon.",
    "Please return the tweezers to the glovebox drawer after use.",
    "Next group meeting moves to room 302.",
)

# --- Deck layout -------------------------------------------------------------

SLIDE_WIDTH = Emu(12_192_000)  # 13.333 in, 16:9
SLIDE_HEIGHT = Emu(6_858_000)  # 7.5 in
MARGIN = Emu(457_200)  # 0.5 in
TITLE_HEIGHT = Emu(1_143_000)  # 1.25 in
BODY_GAP = Emu(228_600)  # 0.25 in
TITLE_FONT_SIZE = Pt(36)
BODY_FONT_SIZE = Pt(24)
BLANK_LAYOUT_INDEX = 6
HIDDEN_ATTRIBUTE = "show"
HIDDEN_VALUE = "0"

DECK_DIR = Path(__file__).resolve().parent
PROJECT_FOLDER = "TBG"
DECK_FILE_NAME = "LabMeeting-261006.pptx"
DECK_PATH = DECK_DIR / PROJECT_FOLDER / DECK_FILE_NAME
DECK_SOURCE_PATH = f"{PROJECT_FOLDER}/{DECK_FILE_NAME}"
"""The deck's ``source_path``: its path under the PPT watch root (docs 03 4.2)."""
DECK_TITLE = "Lab meeting 2026-10-06"
DECK_AUTHOR = "Lab Second Brain sample data"
# Fixed so that docProps/core.xml does not depend on when the script ran.
DECK_TIMESTAMP = datetime(2026, 10, 6, 9, 0, 0)


@dataclass(frozen=True)
class SlideSpec:
    """Plain text content of one slide."""

    title: str
    body: tuple[str, ...]
    notes: str = ""
    hidden: bool = False


SLIDES: tuple[SlideSpec, ...] = (
    SlideSpec(OVERVIEW_SLIDE_TITLE, OVERVIEW_SLIDE_BODY, notes=OVERVIEW_SLIDE_NOTES),
    SlideSpec(LITERATURE_SLIDE_TITLE, LITERATURE_SLIDE_BODY),
    SlideSpec(BACKUP_SLIDE_TITLE, BACKUP_SLIDE_BODY, hidden=True),
    SlideSpec(KOREAN_SLIDE_TITLE, KOREAN_SLIDE_BODY, notes=KOREAN_SLIDE_NOTES),
    SlideSpec(SEED_SLIDE_TITLE, SEED_SLIDE_BODY),
    SlideSpec(LOGISTICS_SLIDE_TITLE, LOGISTICS_SLIDE_BODY),
)

# 1-based slide numbers, as the import note counts them (docs 03 section 4.2).
OVERVIEW_SLIDE_NUMBER = 1
LITERATURE_SLIDE_NUMBER = 2
HIDDEN_SLIDE_NUMBER = 3
KOREAN_SLIDE_NUMBER = 4
SEED_SLIDE_NUMBER = 5
UNRELATED_SLIDE_NUMBER = 6


def add_text_box(
    slide: Slide, top: Emu, height: Emu, lines: tuple[str, ...], size: Pt
) -> None:
    """Add a full-width text box with one paragraph per line."""
    width = Emu(SLIDE_WIDTH - 2 * MARGIN)
    text_frame = slide.shapes.add_textbox(MARGIN, top, width, height).text_frame
    text_frame.word_wrap = True
    for index, line in enumerate(lines):
        paragraph = (
            text_frame.paragraphs[0] if index == 0 else text_frame.add_paragraph()
        )
        paragraph.text = line
        paragraph.font.size = size


def add_slide(prs: PresentationType, spec: SlideSpec) -> Slide:
    """Append one plain text slide built from spec."""
    slide = prs.slides.add_slide(prs.slide_layouts[BLANK_LAYOUT_INDEX])
    add_text_box(slide, MARGIN, TITLE_HEIGHT, (spec.title,), TITLE_FONT_SIZE)
    body_top = Emu(MARGIN + TITLE_HEIGHT + BODY_GAP)
    body_height = Emu(SLIDE_HEIGHT - body_top - MARGIN)
    add_text_box(slide, body_top, body_height, spec.body, BODY_FONT_SIZE)
    if spec.notes:
        slide.notes_slide.notes_text_frame.text = spec.notes
    if spec.hidden:
        slide._element.set(HIDDEN_ATTRIBUTE, HIDDEN_VALUE)
    return slide


def set_core_properties(prs: PresentationType) -> None:
    """Write fixed document properties so reruns differ only in ZIP metadata."""
    properties = prs.core_properties
    properties.title = DECK_TITLE
    properties.author = DECK_AUTHOR
    properties.last_modified_by = DECK_AUTHOR
    properties.revision = 1
    properties.created = DECK_TIMESTAMP
    properties.modified = DECK_TIMESTAMP


def build_deck(slides: tuple[SlideSpec, ...] = SLIDES) -> PresentationType:
    """Return a 16:9 presentation with one plain text slide per spec."""
    prs = Presentation()
    prs.slide_width = SLIDE_WIDTH
    prs.slide_height = SLIDE_HEIGHT
    for spec in slides:
        add_slide(prs, spec)
    set_core_properties(prs)
    return prs


def write_deck(path: Path = DECK_PATH) -> Path:
    """Build the sample deck and save it to path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    build_deck().save(str(path))
    return path


# --- Seed link candidate (docs 07 section 6.3, 03 section 5.3) ---------------------

REPO_ROOT = DECK_DIR.parent
SAMPLE_VAULT_DIR = REPO_ROOT / "sample_vault"
REVIEW_PROFILE_FILE = REPO_ROOT / "profiles" / "evidence-lab" / "profile.yaml"
FOLDERS_KEY = "folders"
REVIEW_ROLE = "ppt_review"
NOTE_SUFFIX = ".md"

SEED_CANDIDATE_DECISION = "pending"
SEED_CANDIDATE_LINK_METHOD = "llm_inferred"
SEED_CANDIDATE_REASON = (
    "샘플 데이터: 슬라이드가 말하는 1.1도 근처의 평탄한 띠는 이 개념 노트의 주제다."
)
SEED_CANDIDATE_CONFIDENCE = 0.8
SEED_CANDIDATE_ORIGIN = "llm:track_b"
"""``generated_by`` of a Track B candidate (docs 03 5.4 step 7)."""


def review_folder(profile_file: Path = REVIEW_PROFILE_FILE) -> str:
    """The ``{ppt_review}`` role folder; the three built-ins share it (01 2.2)."""
    profile = yaml.safe_load(profile_file.read_text(encoding="utf-8"))
    return str(profile[FOLDERS_KEY][REVIEW_ROLE]).strip("/")


def file_sha256(path: Path) -> str:
    """SHA-256 of the file's bytes: the ``source_sha256`` of an import (03 4.2)."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sample_deck_name() -> str:
    """The import note's deck name, as the PPT watcher derives it (03 4.4)."""
    return deck_name(DECK_SOURCE_PATH, clashes=lambda _name: False)


def seed_candidate_record(deck_path: Path = DECK_PATH) -> CandidateRecord:
    """The pending candidate between the fifth slide and ``Magic angle``.

    Every hash comes from ``deck_path`` with the functions the PPT watcher uses,
    so importing that file leaves the candidate valid (03 5.5 step 2).
    """
    slide = extract_slides(deck_path)[SEED_SLIDE_NUMBER - 1]
    return CandidateRecord(
        decision=SEED_CANDIDATE_DECISION,
        link_method=SEED_CANDIDATE_LINK_METHOD,
        slide_number=SEED_SLIDE_NUMBER,
        evidence_sentence=SEED_EVIDENCE_SENTENCE,
        target_note=SEED_TARGET_NOTE,
        reason=SEED_CANDIDATE_REASON,
        confidence=SEED_CANDIDATE_CONFIDENCE,
        invalidated=False,
        slide_hash=slide.slide_hash,
        source_path=DECK_SOURCE_PATH,
        source_sha256=file_sha256(deck_path),
        content_hash=content_hash(deck_path),
    )


def seed_candidate_text(record: CandidateRecord) -> str:
    """The candidate file as Track B leaves it: core format plus writer stamps.

    The stamps are the ones ``VaultWriter.write_generated`` adds (02 chapter 4),
    so the seed file counts as an unedited generated file.
    """
    text = serialise_candidate(record, deck_name=sample_deck_name())
    stamps = {
        GENERATED_BY_KEY: SEED_CANDIDATE_ORIGIN,
        BODY_SHA256_KEY: body_sha256(parse_note(text).body),
    }
    return patch_frontmatter(text, stamps, types={})


def seed_candidate_path(
    record: CandidateRecord, vault_root: Path = SAMPLE_VAULT_DIR
) -> Path:
    """``{ppt_review}/<deck>/<candidate name>.md`` (03 5.3)."""
    deck = sample_deck_name()
    name = candidate_name(record, deck_name=deck)
    return vault_root / review_folder() / deck / f"{name}{NOTE_SUFFIX}"


def write_seed_candidate(
    deck_path: Path = DECK_PATH, vault_root: Path = SAMPLE_VAULT_DIR
) -> Path:
    """Write the seed candidate derived from ``deck_path`` into ``vault_root``."""
    record = seed_candidate_record(deck_path)
    path = seed_candidate_path(record, vault_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(seed_candidate_text(record).encode("utf-8"))
    return path


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--candidate-only",
        action="store_true",
        help="rewrite the seed candidate from the committed deck; keep the deck",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Write the sample deck (unless asked not to) and the seed candidate."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if not args.candidate_only:
        deck = write_deck()
        print(f"wrote {deck} ({len(SLIDES)} slides)")
    candidate = write_seed_candidate()
    print(f"wrote {candidate}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
