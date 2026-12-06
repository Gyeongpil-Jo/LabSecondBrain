"""Slide images through LibreOffice and ``pdftoppm`` (docs 03 4.3, 1.4, D-16).

The deck is always the job folder's ``input.pptx``; the PDF is ``input.pdf`` and
the pages ``page-<n>.png``. No file name from the watched folder reaches an
argument list. ``pdftoppm`` pads page numbers to the page count's width
(``page-1.png`` for 6 pages, ``page-01.png`` for 12), so the number is read from
the name and the caller names each image ``slide-NN.png`` itself.

A render never raises: ``RenderResult.error`` is ``""`` on success and a code
otherwise. ``failed`` tells a real failure (raise ``ppt_render_failed``) from
rendering being unavailable (the capability is off).
"""

from __future__ import annotations

import re
import shutil
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from backend.app_context import MACOS_SOFFICE, PDFTOPPM_EXECUTABLE, SOFFICE_EXECUTABLES
from backend.core.proc import (
    ToolResult,
    ToolTimeoutError,
    ToolUnavailableError,
    run_tool,
)

INPUT_DECK: Final = "input.pptx"
INPUT_PDF: Final = "input.pdf"
PAGE_ROOT: Final = "page"
PAGE_FILE: Final = re.compile(r"^page-(\d+)\.png$")

SOFFICE_BASE_TIMEOUT_S: Final = 120.0
SOFFICE_PER_SLIDE_S: Final = 2.0
PDFTOPPM_TIMEOUT_S: Final = 60.0
SCALE_TO_X: Final = "1600"
SCALE_TO_Y: Final = "-1"
PDF_EXPORT_FILTER: Final = (
    'pdf:impress_pdf_Export:{"ExportHiddenSlides":' '{"type":"boolean","value":"true"}}'
)
SOFFICE_FLAGS: Final = (
    "--headless",
    "--norestore",
    "--nologo",
    "--nodefault",
    "--nolockcheck",
)

ERROR_UNAVAILABLE: Final = "render_unavailable"
ERROR_SOFFICE_UNAVAILABLE: Final = "soffice_unavailable"
ERROR_SOFFICE_TIMEOUT: Final = "soffice_timeout"
ERROR_SOFFICE_NO_PDF: Final = "soffice_no_pdf"
ERROR_PDFTOPPM_UNAVAILABLE: Final = "pdftoppm_unavailable"
ERROR_PDFTOPPM_TIMEOUT: Final = "pdftoppm_timeout"
ERROR_PDFTOPPM_FAILED: Final = "pdftoppm_failed"
ERROR_PAGE_COUNT_MISMATCH: Final = "page_count_mismatch"
ERROR_IMAGE_UNREADABLE: Final = "image_unreadable"

ToolRunner = Callable[..., ToolResult]
"""``run_tool``'s signature: ``(argv, *, timeout_s, cwd=None, ...)``."""

_SOFFICE_LOCK: Final = threading.Lock()
"""One LibreOffice at a time: they share the profile folder (03 4.3)."""


@dataclass(frozen=True)
class RenderResult:
    """PNG bytes in slide order (empty unless every slide has one)."""

    images: tuple[bytes, ...]
    error: str
    failed: bool

    @property
    def rendered(self) -> bool:
        return not self.error


def _failure(code: str) -> RenderResult:
    return RenderResult((), code, True)


UNAVAILABLE: Final = RenderResult((), ERROR_UNAVAILABLE, False)


def find_soffice() -> str | None:
    """``soffice``, else ``libreoffice``, else the macOS app (03 1.4)."""
    for name in SOFFICE_EXECUTABLES:
        found = shutil.which(name)
        if found is not None:
            return found
    return str(MACOS_SOFFICE) if MACOS_SOFFICE.is_file() else None


def find_pdftoppm() -> str | None:
    return shutil.which(PDFTOPPM_EXECUTABLE)


def soffice_argv(soffice: str, profile_dir: Path, job_dir: Path) -> list[str]:
    """The 03 4.3 conversion command; only server-made paths are arguments."""
    return [
        soffice,
        *SOFFICE_FLAGS,
        f"-env:UserInstallation={profile_dir.absolute().as_uri()}",
        "--convert-to",
        PDF_EXPORT_FILTER,
        "--outdir",
        str(job_dir),
        str(job_dir / INPUT_DECK),
    ]


def pdftoppm_argv(pdftoppm: str, job_dir: Path) -> list[str]:
    return [
        pdftoppm,
        "-png",
        "-scale-to-x",
        SCALE_TO_X,
        "-scale-to-y",
        SCALE_TO_Y,
        str(job_dir / INPUT_PDF),
        str(job_dir / PAGE_ROOT),
    ]


def numbered_pages(job_dir: Path) -> Mapping[int, Path]:
    """``page-<n>.png`` files by page number, whatever the padding."""
    pages: dict[int, Path] = {}
    for entry in job_dir.iterdir():
        match = PAGE_FILE.match(entry.name)
        if match is not None and entry.is_file():
            pages[int(match[1])] = entry
    return pages


def soffice_timeout_s(slide_count: int) -> float:
    return SOFFICE_BASE_TIMEOUT_S + SOFFICE_PER_SLIDE_S * slide_count


class SlideRenderer:
    """Turns ``<job_dir>/input.pptx`` into one PNG per slide."""

    def __init__(
        self,
        *,
        available: bool,
        profile_dir: Path,
        soffice: str | None = None,
        pdftoppm: str | None = None,
        run: ToolRunner = run_tool,
    ) -> None:
        self._available = available
        self._profile_dir = profile_dir
        self._soffice = soffice
        self._pdftoppm = pdftoppm
        self._run = run

    @property
    def available(self) -> bool:
        """``Capabilities.ppt_render`` and both executables found."""
        return (
            self._available and self._soffice is not None and self._pdftoppm is not None
        )

    def render(self, job_dir: Path, slide_count: int) -> RenderResult:
        """Render every slide or none (a page count mismatch writes no image)."""
        if not self.available:
            return UNAVAILABLE
        problem = self._convert_to_pdf(job_dir, slide_count) or self._rasterise(job_dir)
        if problem:
            return _failure(problem)
        return self._collect(job_dir, slide_count)

    def _convert_to_pdf(self, job_dir: Path, slide_count: int) -> str:
        assert self._soffice is not None
        self._profile_dir.mkdir(parents=True, exist_ok=True)
        argv = soffice_argv(self._soffice, self._profile_dir, job_dir)
        with _SOFFICE_LOCK:
            problem = self._call(
                argv,
                soffice_timeout_s(slide_count),
                job_dir,
                (ERROR_SOFFICE_UNAVAILABLE, ERROR_SOFFICE_TIMEOUT),
            )
        if problem:
            return problem
        pdf = job_dir / INPUT_PDF
        if not pdf.is_file() or pdf.stat().st_size == 0:
            return ERROR_SOFFICE_NO_PDF
        return ""

    def _rasterise(self, job_dir: Path) -> str:
        assert self._pdftoppm is not None
        argv = pdftoppm_argv(self._pdftoppm, job_dir)
        result_problem = self._call(
            argv,
            PDFTOPPM_TIMEOUT_S,
            job_dir,
            (ERROR_PDFTOPPM_UNAVAILABLE, ERROR_PDFTOPPM_TIMEOUT),
        )
        if result_problem:
            return result_problem
        return "" if numbered_pages(job_dir) else ERROR_PDFTOPPM_FAILED

    def _call(
        self,
        argv: Sequence[str],
        timeout_s: float,
        job_dir: Path,
        codes: tuple[str, str],
    ) -> str:
        """Run one tool; ``""`` or the unavailable/timeout code. The exit code is
        not trusted: success is judged by the files it leaves (03 4.3)."""
        unavailable, timeout = codes
        try:
            self._run(argv, timeout_s=timeout_s, cwd=job_dir)
        except ToolUnavailableError:
            return unavailable
        except ToolTimeoutError:
            return timeout
        return ""

    @staticmethod
    def _collect(job_dir: Path, slide_count: int) -> RenderResult:
        pages = numbered_pages(job_dir)
        if sorted(pages) != list(range(1, slide_count + 1)):
            return _failure(ERROR_PAGE_COUNT_MISMATCH)
        try:
            images = tuple(pages[number].read_bytes() for number in sorted(pages))
        except OSError:
            return _failure(ERROR_IMAGE_UNREADABLE)
        return RenderResult(images, "", False)
