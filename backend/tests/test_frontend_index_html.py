"""The page has no inline script (docs 05 2.3, D-24).

The app serves every page with ``script-src 'self'``: an inline script, an inline
event handler or a ``javascript:`` URL in ``index.html`` would be blocked by the
browser. ``frontend/index.html`` (the Vite source) and ``frontend/dist/index.html``
(the production build) are parsed with ``html.parser``, whichever of them exists:
a checkout always has the source, the image holds only the build.
"""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
from typing import Final

import pytest

from backend.settings import REPO_ROOT

SOURCE_INDEX: Final = REPO_ROOT / "frontend" / "index.html"
BUILT_INDEX: Final = REPO_ROOT / "frontend" / "dist" / "index.html"
SCRIPT_TAG: Final = "script"
EVENT_HANDLER_PREFIX: Final = "on"
JAVASCRIPT_SCHEME: Final = "javascript:"
URL_NOISE: Final = frozenset(chr(code) for code in range(0x21)) | {"\x7f"}
"""Characters a browser drops from a URL before reading its scheme."""


def _scheme_text(value: str) -> str:
    return "".join(char for char in value if char not in URL_NOISE).lower()


class InlineScriptFinder(HTMLParser):
    """Collects the places of an HTML page that run script without a file."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.findings: list[str] = []
        self._open_script: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._check_attributes(tag, attrs)
        if tag == SCRIPT_TAG:
            if not any(name == "src" and value for name, value in attrs):
                self.findings.append(f"line {self.getpos()[0]}: <script> without src")
            self._open_script = f"line {self.getpos()[0]}"

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._check_attributes(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag == SCRIPT_TAG:
            self._open_script = None

    def handle_data(self, data: str) -> None:
        if self._open_script is not None and data.strip():
            self.findings.append(f"{self._open_script}: <script> with inline code")

    def _check_attributes(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line = self.getpos()[0]
        for name, value in attrs:
            if name.startswith(EVENT_HANDLER_PREFIX):
                self.findings.append(f"line {line}: <{tag} {name}=...> event handler")
            if value is not None and _scheme_text(value).startswith(JAVASCRIPT_SCHEME):
                self.findings.append(f"line {line}: <{tag} {name}> javascript: URL")


def inline_script_findings(html: str) -> list[str]:
    finder = InlineScriptFinder()
    finder.feed(html)
    finder.close()
    return finder.findings


def _index_files() -> list[Path]:
    """The pages that exist: a checkout has the source, the image only the build."""
    return [index for index in (SOURCE_INDEX, BUILT_INDEX) if index.is_file()]


def test_index_html_exists_as_source_or_build() -> None:
    assert _index_files(), "neither frontend/index.html nor its build exists"


@pytest.mark.parametrize(
    "index", _index_files(), ids=lambda path: str(path.relative_to(REPO_ROOT))
)
def test_index_html_has_no_inline_script(index: Path) -> None:
    html = index.read_text(encoding="utf-8")

    assert inline_script_findings(html) == []
    assert "<script" in html, "the page loads no script file at all"


@pytest.mark.parametrize(
    ("html", "finding"),
    [
        ("<script>alert(1)</script>", "line 1: <script> without src"),
        (
            '<script src="/a.js">alert(1)</script>',
            "line 1: <script> with inline code",
        ),
        ('<body onload="go()"></body>', "line 1: <body onload=...> event handler"),
        (
            '<img src="x.png" onerror="go()"/>',
            "line 1: <img onerror=...> event handler",
        ),
        ('<a href="javascript:go()">x</a>', "line 1: <a href> javascript: URL"),
        ('<a href=" Java\tScript:go()">x</a>', "line 1: <a href> javascript: URL"),
        (
            '<form action="&#106;avascript:go()"></form>',
            "line 1: <form action> javascript: URL",
        ),
    ],
)
def test_inline_script_findings_with_inline_code_reports_it(
    html: str, finding: str
) -> None:
    assert finding in inline_script_findings(html)


def test_inline_script_findings_with_module_file_and_stylesheet_is_empty() -> None:
    html = (
        '<html><head><script type="module" crossorigin src="/assets/i.js"></script>'
        '<link rel="stylesheet" href="/assets/i.css"></head>'
        '<body><div id="root"></div><a href="/notes">notes</a></body></html>'
    )

    assert inline_script_findings(html) == []
