"""The web clipper service (docs 03 7.1, 7.3-7.5).

Pages come from ``StubServer`` on 127.0.0.1 (or a fake fetcher for arXiv
addresses) and are parsed by the real ``clip-bridge.mjs``; notes are rendered by
the real knap CLI and written through ``VaultWriter`` into a seeded vault.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Iterator, Mapping
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from backend.app_context import DEFUDDLE_PACKAGE_DIR, NODE_EXECUTABLE, AppContext
from backend.core.guardrails import GuardrailViolationError
from backend.core.note_creation import InvalidNameError, NamePatternMismatchError
from backend.core.note_file import parse_note
from backend.core.profile_model import CitekeyRule
from backend.core.safe_fetch import ClipError, FetchedPage, SafeFetcher
from backend.core.vault_writer import NameConflictError
from backend.tests.conftest import FrozenClock
from backend.tests.test_safe_fetch import Route, StubServer
from backend.workers.web_clipper import (
    MAX_AUTHOR_CHARS,
    MAX_AUTHORS,
    MAX_DESCRIPTION_CHARS,
    MAX_DOI_CHARS,
    MAX_SITE_CHARS,
    MAX_TITLE_CHARS,
    WEB_CLIPPER,
    BridgePage,
    ClipBridge,
    ClipCache,
    ClipExpiredError,
    ClipOverrides,
    ClipResult,
    ClipSaveRequest,
    MetaTag,
    WebClipper,
    arxiv_urls,
    build_clipper,
    generate_citekey,
    install,
    normalise,
)

HTML_TYPE = "text/html; charset=utf-8"
CITEKEY_RULE = CitekeyRule(
    pattern="^[a-z][a-z0-9_-]{2,63}$", generate="{author}{year}{word}"
)
LITERATURE = "40_Literature"
INBOX = "00_Inbox"
ARTICLE_TITLE = "Josephson Junction Critical Current in Graphene"
ARTICLE_DOI = "10.1234/jj.2024.001"
ARTICLE_KEY = "kim2024josephson"
ARTICLE_PATH = f"{LITERATURE}/@{ARTICLE_KEY}.import.md"
FILLER = " ".join(
    "We measured the critical current of ballistic graphene junctions across"
    " several devices and gate voltages and compared it with the gap.".split()
)


def article_html(
    *,
    title: str = ARTICLE_TITLE,
    doi: str | None = ARTICLE_DOI,
    paragraph: str = FILLER,
    charset: str = "utf-8",
) -> str:
    doi_meta = f'<meta name="citation_doi" content="{doi}">' if doi else ""
    body = "\n".join(f"<p>{paragraph} Paragraph {n}.</p>" for n in range(6))
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="{charset}">
<title>{title}</title>
<meta name="citation_title" content="{title}">
<meta name="citation_author" content="Kim, Minsu">
<meta name="citation_author" content="Lee, Jae">
<meta name="citation_publication_date" content="2024/03/15">
<meta name="citation_journal_title" content="Journal of Test Physics">
{doi_meta}
<meta name="description" content="Critical current of graphene junctions.">
<meta property="og:site_name" content="Example Journal">
</head><body>
<article><h1>{title}</h1>
{body}
<p>The product $I_c R_n$ follows the gap.</p>
</article></body></html>
"""


# --- fixtures -------------------------------------------------------------------------


@pytest.fixture
def stub() -> Iterator[StubServer]:
    server = StubServer().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def vault(app_ctx: AppContext) -> Path:
    return app_ctx.vault_state.vault_path


@pytest.fixture
def clipper(app_ctx: AppContext) -> WebClipper:
    return build_clipper(
        app_ctx,
        fetcher=SafeFetcher(allow_private=True),
    )


def _vault(ctx: AppContext) -> Path:
    return ctx.vault_state.vault_path


def _vault_files(vault: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(vault)): path.read_bytes()
        for path in vault.rglob("*")
        if path.is_file() and ".git" not in path.parts and ".labsb" not in path.parts
    }


def _git(vault: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=vault, capture_output=True, text=True, check=True
    ).stdout


def _values(path: Path) -> Mapping[str, object]:
    return parse_note(path.read_text(encoding="utf-8")).values()


def _article(stub: StubServer, path: str = "/article", **kwargs: object) -> str:
    html = article_html(**kwargs)  # type: ignore[arg-type]
    return stub.add(path, Route(body=html.encode("utf-8")))


def _literature() -> ClipSaveRequest:
    return ClipSaveRequest(target="literature")


# --- arXiv addresses ------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.org/abs/2401.12345v2",
        "https://arxiv.org/pdf/2401.12345v2",
        "https://arxiv.org/pdf/2401.12345v2.pdf",
        "http://arxiv.org/html/2401.12345v2",
        "https://www.arxiv.org/abs/2401.12345v2?context=cond-mat#top",
    ],
)
def test_arxiv_pdf_url_rewritten_to_abs_and_html(url: str) -> None:
    found = arxiv_urls(url)
    assert found is not None
    assert found.arxiv_id == "2401.12345v2"
    assert found.abs_url == "https://arxiv.org/abs/2401.12345v2"
    assert found.html_url == "https://arxiv.org/html/2401.12345v2"


def test_arxiv_urls_old_style_id_kept() -> None:
    found = arxiv_urls("https://arxiv.org/pdf/cond-mat/0410550v1.pdf")
    assert found is not None
    assert found.abs_url == "https://arxiv.org/abs/cond-mat/0410550v1"


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/abs/2401.12345",
        "https://arxiv.org/list/cond-mat/new",
        "https://arxiv.org/abs/",
        "https://notarxiv.org/abs/2401.12345",
    ],
)
def test_arxiv_urls_other_address_returns_none(url: str) -> None:
    assert arxiv_urls(url) is None


# --- normalisation (7.4) --------------------------------------------------------------


def _page(**values: object) -> BridgePage:
    base = BridgePage(
        url="https://journal.example.org/a",
        title="Title",
        author="",
        published="",
        description="",
        site="",
        domain="journal.example.org",
        language="en",
        word_count=500,
        content_markdown="Body",
        meta_tags=(),
    )
    return replace(base, **values)  # type: ignore[arg-type]


def _meta(name: str, content: str) -> MetaTag:
    return MetaTag(name=name, property="", content=content)


def _normalise(page: BridgePage, **kwargs: object) -> ClipResult:
    return normalise(
        page,
        page,
        requested_url="https://journal.example.org/a?x=1",
        source_url="https://journal.example.org/a",
        **kwargs,  # type: ignore[arg-type]
    )


def test_normalise_arxiv_meta_recovers_authors_and_date() -> None:
    tags = (
        _meta("citation_title", "Twisted bilayer graphene"),
        _meta("citation_author", "Kim, Minsu"),
        _meta("citation_author", "Lee,  Jae   Won"),
        _meta("citation_date", "2024/03/15"),
        _meta("citation_online_date", "2024/03/20"),
        _meta("citation_pdf_url", "/pdf/2401.12345v2"),
        _meta("citation_arxiv_id", "2401.12345"),
    )
    page = _page(title="[2401.12345] Twisted bilayer graphene", meta_tags=tags)
    result = normalise(
        page,
        page,
        requested_url="https://arxiv.org/pdf/2401.12345v2",
        source_url="https://arxiv.org/abs/2401.12345v2",
    )
    assert result.authors == ["Minsu Kim", "Jae Won Lee"]
    assert (result.published, result.year) == ("2024-03-15", 2024)
    assert result.arxiv_id == "2401.12345"
    assert result.pdf_url == "https://arxiv.org/pdf/2401.12345v2"
    assert result.requested_url == "https://arxiv.org/pdf/2401.12345v2"
    assert "no_authors" not in result.warnings and "no_date" not in result.warnings


def test_normalise_title_unescaped_and_collapsed() -> None:
    result = _normalise(_page(title="  Ions &amp; \n  Junctions  "))
    assert result.title == "Ions & Junctions"
    assert _normalise(_page(title="  ")).title == "Untitled"


def test_normalise_authors_fall_back_to_dc_creator_then_author() -> None:
    dc = _normalise(_page(author="X Y", meta_tags=(_meta("DC.creator", "Ana Ruiz"),)))
    assert dc.authors == ["Ana Ruiz"]
    split = _normalise(_page(author="Minsu Kim, Jae Lee ,"))
    assert split.authors == ["Minsu Kim", "Jae Lee"]


def test_normalise_bridge_published_wins_over_meta_dates() -> None:
    page = _page(
        published="2023-01-02T10:00:00+09:00",
        meta_tags=(_meta("citation_publication_date", "2024/03/15"),),
    )
    assert _normalise(page).published == "2023-01-02"


def test_normalise_year_only_when_no_full_date() -> None:
    page = _page(
        meta_tags=(_meta("dc.date", "2021"), _meta("prism.publicationDate", ""))
    )
    result = _normalise(page)
    assert (result.published, result.year) == (None, 2021)
    assert "no_date" not in result.warnings


def test_normalise_doi_extracted_from_identifier() -> None:
    page = _page(meta_tags=(_meta("dc.identifier", "doi:10.1103/PhysRevB.99.1234."),))
    assert _normalise(page).doi == "10.1103/PhysRevB.99.1234"


def test_normalise_venue_falls_back_to_site() -> None:
    assert _normalise(_page(site="Lab Notes")).venue == "Lab Notes"
    journal = _page(
        site="Lab Notes", meta_tags=(_meta("citation_journal_title", "PRB"),)
    )
    assert (_normalise(journal).venue, _normalise(journal).site) == (
        "PRB",
        "Lab Notes",
    )


def test_normalise_counts_inline_and_display_math() -> None:
    markdown = "Here $a+b$ and $c$.\n\n$$\nE = mc^2\n$$\n\nPrices $5 and $10 stay."
    assert _normalise(_page(content_markdown=markdown)).math_count == 3


HOSTILE_CHARS = "\x00\x07\x1b\x7f\x9b  \u0085\r\n\t"
"""Control characters and every kind of line break a page could carry."""
LONG_TEXT = "graphene raman peak " * 2250


def _has_no_break_or_control(text: str) -> bool:
    """No line break, no control character (tab included), no lone surrogate."""
    return not any(
        unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") for char in text
    )


def _is_clean_line(text: str) -> bool:
    return text == text.strip() and _has_no_break_or_control(text)


def test_normalise_page_metadata_capped_and_single_line() -> None:
    tags = (
        _meta("citation_author", f"Kim,{HOSTILE_CHARS} Minsu"),
        _meta("citation_author", "Lee, " + LONG_TEXT),
        _meta("citation_journal_title", f"Journal{HOSTILE_CHARS}{LONG_TEXT}"),
    )
    page = _page(
        title=f"Ions{HOSTILE_CHARS}Junctions {LONG_TEXT}",
        site=f"Lab{HOSTILE_CHARS}{LONG_TEXT}",
        description=f"{HOSTILE_CHARS}About{HOSTILE_CHARS}{LONG_TEXT}",
        meta_tags=tags,
    )

    result = _normalise(page)

    assert result.title.startswith("Ions Junctions graphene")
    assert result.title.endswith("…") and len(result.title) <= MAX_TITLE_CHARS
    assert result.site.startswith("Lab graphene") and len(result.site) <= MAX_SITE_CHARS
    assert result.venue.startswith("Journal graphene")
    assert len(result.venue) <= MAX_SITE_CHARS
    assert result.description.startswith("About graphene")
    assert len(result.description) <= MAX_DESCRIPTION_CHARS
    assert result.authors[0] == "Minsu Kim"
    assert len(result.authors[1]) <= MAX_AUTHOR_CHARS
    texts = [result.title, result.site, result.venue, result.description]
    assert all(_is_clean_line(text) for text in [*texts, *result.authors])


def test_normalise_author_list_capped() -> None:
    names = ", ".join(f"Author {number}" for number in range(MAX_AUTHORS + 20))
    result = _normalise(_page(author=names))
    assert len(result.authors) == MAX_AUTHORS
    assert result.authors[-1] == f"Author {MAX_AUTHORS - 1}"


def test_normalise_identifiers_lose_control_characters() -> None:
    tags = (
        _meta("citation_doi", "10.1234/ab\x07c"),
        _meta("citation_arxiv_id", "2401.\x0012345"),
    )
    result = _normalise(_page(meta_tags=tags))
    assert (result.doi, result.arxiv_id) == ("10.1234/abc", "2401.12345")


def test_normalise_overlong_doi_dropped() -> None:
    tags = (_meta("citation_doi", "10.1234/" + "x" * MAX_DOI_CHARS),)
    assert _normalise(_page(meta_tags=tags)).doi is None


def test_normalise_malformed_pdf_url_dropped() -> None:
    tags = (_meta("citation_pdf_url", "http://[evil/paper.pdf"),)
    assert _normalise(_page(meta_tags=tags)).pdf_url is None


def test_normalise_warnings_for_missing_fields() -> None:
    result = _normalise(_page(word_count=40))
    assert result.warnings == ["no_authors", "no_date", "no_doi", "short_content"]
    arxiv = _normalise(_page(word_count=40), abstract_only=True)
    assert arxiv.warnings[-1] == "arxiv_abstract_only"


# --- citekeys (01 8.3) ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("authors", "year", "title", "expected"),
    [
        (["Minsu Kim"], 2024, ARTICLE_TITLE, ARTICLE_KEY),
        (["Kim, Minsu"], 2024, "The Quantum Hall Effect", "kim2024quantum"),
        (["Slavoj Žižek"], 1989, "On the Sublime", "zizek1989sublime"),
        ([], None, "그래핀 조셉슨", "anonnd"),
        (["Jean-Luc O'Neil"], 2020, "A (very) fine study", "oneil2020very"),
    ],
)
def test_generate_citekey_follows_profile_rule(
    authors: list[str], year: int | None, title: str, expected: str
) -> None:
    assert generate_citekey(CITEKEY_RULE, authors, year, title) == expected


# --- the preview cache ----------------------------------------------------------------


def _result() -> ClipResult:
    return _normalise(_page())


def test_clip_cache_expires_after_fifteen_minutes(frozen_clock: FrozenClock) -> None:
    cache = ClipCache()
    entry = cache.put(_result())
    frozen_clock.advance(timedelta(minutes=14, seconds=59))
    assert cache.get(entry.clip_id).result == entry.result
    frozen_clock.advance(timedelta(seconds=1))
    with pytest.raises(ClipExpiredError):
        cache.get(entry.clip_id)


def test_clip_cache_keeps_twenty_newest() -> None:
    cache = ClipCache()
    ids = [cache.put(_result()).clip_id for _ in range(21)]
    with pytest.raises(ClipExpiredError):
        cache.get(ids[0])
    assert cache.get(ids[1]).clip_id == ids[1]


# --- the bridge process (7.3) ---------------------------------------------------------


def _script_bridge(code: str, **kwargs: object) -> ClipBridge:
    return ClipBridge((sys.executable, "-c", code), **kwargs)  # type: ignore[arg-type]


PAGE = FetchedPage("https://example.org/", "text/html", b"<html></html>", ())


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            'print(\'{"ok": false, "error": {"code": "bad_input", "message": "x"}}\');'
            " raise SystemExit(2)",
            "internal",
        ),
        (
            'print(\'{"ok": false, "error": {"code": "too_large", "message": "x"}}\');'
            " raise SystemExit(7)",
            "too_large",
        ),
        (
            'print(\'{"ok": false, "error": {"code": "no_content", "message": "x"}}\');'
            " raise SystemExit(9)",
            "no_content",
        ),
        ("print('not json'); raise SystemExit(0)", "internal"),
        ("raise SystemExit(1)", "internal"),
        ('print(\'{"ok": true, "title": 5}\')', "internal"),
    ],
)
def test_bridge_failure_maps_to_clip_error_code(code: str, expected: str) -> None:
    with pytest.raises(ClipError) as caught:
        _script_bridge(code).parse(PAGE)
    assert caught.value.code == expected


def test_bridge_timeout_returns_timeout() -> None:
    bridge = _script_bridge("import time; time.sleep(5)", timeout_s=0.3)
    with pytest.raises(ClipError) as caught:
        bridge.parse(PAGE)
    assert caught.value.code == "timeout"


def test_bridge_missing_executable_returns_bridge_unavailable(tmp_path: Path) -> None:
    bridge = ClipBridge((str(tmp_path / "no-node"), "clip-bridge.mjs"))
    with pytest.raises(ClipError) as caught:
        bridge.parse(PAGE)
    assert caught.value.code == "bridge_unavailable"


UNICODE_LINE_BREAKS = "\u2028\u2029\u0085"
"""Line breaks for ``str.splitlines`` but not for the bridge's one-line JSON."""

UNESCAPED_SEPARATOR_PAYLOAD = (
    "import json, sys\n"
    "payload = {'ok': True, 'url': 'https://example.org/', 'title': 'T\\u2029x',\n"
    "    'author': '', 'published': '', 'description': 'd\\u0085e', 'site': '',\n"
    "    'domain': 'example.org', 'language': 'en', 'wordCount': 3,\n"
    "    'contentMarkdown': 'a\\u2028b\\u2029c\\u0085d',\n"
    "    'metaTags': [{'name': 'x', 'property': '', 'content': 'p\\u2028q'}]}\n"
    "text = json.dumps(payload, ensure_ascii=False) + '\\n'\n"
    "sys.stdout.buffer.write(text.encode('utf-8'))\n"
)


def test_bridge_output_with_unicode_line_breaks_parses() -> None:
    page = _script_bridge(UNESCAPED_SEPARATOR_PAYLOAD).parse(PAGE)

    assert page.content_markdown == "a\u2028b\u2029c\u0085d"
    assert page.title == "T\u2029x"
    assert page.meta_tags[0].content == "p\u2028q"


def _node_tools_installed() -> bool:
    return shutil.which(NODE_EXECUTABLE) is not None and DEFUDDLE_PACKAGE_DIR.is_dir()


@pytest.mark.skipif(not _node_tools_installed(), reason="node tools not installed")
def test_bridge_line_separator_in_text_still_parses() -> None:
    html = article_html(paragraph=f"Line\u2028separated {FILLER} next\u0085line")
    html = html.replace(
        "Critical current of graphene junctions.",
        "Critical\u0085current\u2028of graphene\u2029junctions.",
    )
    page = FetchedPage("https://example.org/a", HTML_TYPE, html.encode("utf-8"), ())

    parsed = ClipBridge().parse(page)

    descriptions = [
        tag.content for tag in parsed.meta_tags if tag.name == "description"
    ]
    assert "\u2028" in parsed.content_markdown
    assert descriptions == ["Critical\u0085current\u2028of graphene\u2029junctions."]


# --- preview (7.5 step 1) -------------------------------------------------------------


def test_preview_writes_nothing(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    before = (_vault_files(vault), _git(vault, "rev-parse", "HEAD"))

    preview = clipper.preview(_article(stub))

    assert (_vault_files(vault), _git(vault, "rev-parse", "HEAD")) == before
    assert preview.result.title == ARTICLE_TITLE
    assert preview.result.authors == ["Minsu Kim", "Jae Lee"]
    assert preview.result.doi == ARTICLE_DOI
    assert preview.result.published == "2024-03-15"
    assert preview.result.word_count >= 100
    assert preview.suggested_target == "literature"
    assert (preview.citekey, preview.citekey_conflict) == (ARTICLE_KEY, False)
    assert (preview.suggested_name, preview.name_conflict) == (ARTICLE_TITLE, False)


def test_preview_page_without_identifiers_suggests_inbox(
    clipper: WebClipper, stub: StubServer
) -> None:
    preview = clipper.preview(_article(stub, doi=None))
    assert preview.suggested_target == "inbox"
    assert "no_doi" in preview.result.warnings


def test_preview_decodes_euc_kr_page(clipper: WebClipper, stub: StubServer) -> None:
    html = article_html(
        title="그래핀 조셉슨 접합",
        paragraph="임계 전류를 측정했다 " * 20,
        charset="euc-kr",
    )
    url = stub.add(
        "/ko",
        Route(
            headers=(("Content-Type", "text/html; charset=euc-kr"),),
            body=html.encode("euc-kr"),
        ),
    )
    preview = clipper.preview(url)
    assert preview.result.title == "그래핀 조셉슨 접합"
    assert "임계 전류" in preview.result.markdown


def test_preview_pdf_address_returns_not_html(
    clipper: WebClipper, stub: StubServer
) -> None:
    url = stub.add(
        "/paper.pdf",
        Route(headers=(("Content-Type", "application/pdf"),), body=b"%PDF-1.7"),
    )
    with pytest.raises(ClipError) as caught:
        clipper.preview(url)
    assert (caught.value.code, caught.value.detail) == ("not_html", "pdf")


def test_preview_without_bridge_returns_bridge_unavailable(
    app_ctx: AppContext, stub: StubServer
) -> None:
    clipper = build_clipper(
        app_ctx, fetcher=SafeFetcher(allow_private=True), bridge_available=False
    )
    with pytest.raises(ClipError) as caught:
        clipper.preview(_article(stub))
    assert caught.value.code == "bridge_unavailable"
    assert stub.requests == []


class FakeFetcher:
    """Pages by URL; a missing URL answers ``http_error`` 404."""

    def __init__(self, pages: Mapping[str, bytes]) -> None:
        self._pages = pages
        self.requested: list[str] = []

    def fetch_html(self, url: str) -> FetchedPage:
        self.requested.append(url)
        body = self._pages.get(url)
        if body is None:
            raise ClipError("http_error", "missing", status=404)
        return FetchedPage(url, HTML_TYPE, body, ())


ARXIV_ABS = "https://arxiv.org/abs/2401.12345v2"
ARXIV_HTML = "https://arxiv.org/html/2401.12345v2"
ARXIV_ABS_PAGE = f"""<!doctype html><html><head>
<title>[2401.12345v2] Moire Flat Bands</title>
<meta name="citation_title" content="Moire Flat Bands">
<meta name="citation_author" content="Seo, Hana">
<meta name="citation_date" content="2024/01/22">
<meta name="citation_pdf_url" content="https://arxiv.org/pdf/2401.12345v2">
<meta name="citation_arxiv_id" content="2401.12345">
</head><body><blockquote class="abstract">Abstract: {FILLER}</blockquote>
</body></html>""".encode()
ARXIV_HTML_PAGE = f"""<!doctype html><html><head><title>Moire Flat Bands</title>
</head><body><article><h1>Moire Flat Bands</h1>
<p>FULLTEXT {FILLER} {FILLER}</p><p>{FILLER}</p></article></body></html>""".encode()


def _arxiv_clipper(app_ctx: AppContext, pages: Mapping[str, bytes]) -> WebClipper:
    return build_clipper(app_ctx, fetcher=FakeFetcher(pages))


def test_arxiv_preview_takes_abs_metadata_and_html_body(app_ctx: AppContext) -> None:
    pages = {ARXIV_ABS: ARXIV_ABS_PAGE, ARXIV_HTML: ARXIV_HTML_PAGE}
    clipper = _arxiv_clipper(app_ctx, pages)

    preview = clipper.preview("https://arxiv.org/pdf/2401.12345v2.pdf")

    result = preview.result
    assert result.authors == ["Hana Seo"]
    assert (result.published, result.arxiv_id) == ("2024-01-22", "2401.12345")
    assert "FULLTEXT" in result.markdown
    assert result.source_url == ARXIV_ABS
    assert "arxiv_abstract_only" not in result.warnings
    assert preview.suggested_target == "literature"


def test_arxiv_without_html_falls_back_to_abstract(app_ctx: AppContext) -> None:
    clipper = _arxiv_clipper(app_ctx, {ARXIV_ABS: ARXIV_ABS_PAGE})
    result = clipper.preview(ARXIV_ABS).result
    assert "FULLTEXT" not in result.markdown
    assert result.warnings[-1] == "arxiv_abstract_only"


# --- save to the literature folder (7.5 steps 2-4) ------------------------------------


def test_save_literature_creates_import_note_only(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    url = _article(stub)
    preview = clipper.preview(url)

    saved = clipper.save(preview.clip_id, _literature())

    assert (saved.path, saved.name) == (ARTICLE_PATH, f"@{ARTICLE_KEY}.import")
    assert saved.filled_keys == []
    assert not (vault / LITERATURE / f"@{ARTICLE_KEY}.md").exists()
    note = vault / ARTICLE_PATH
    values = _values(note)
    assert values["type"] == "literature_import"
    assert values["citekey"] == ARTICLE_KEY
    assert values["title"] == ARTICLE_TITLE
    assert values["authors"] == ["Minsu Kim", "Jae Lee"]
    assert values["year"] == 2024
    assert values["venue"] == "Journal of Test Physics"
    assert values["doi"] == ARTICLE_DOI
    assert values["url"] == url
    assert values["status"] == "imported"
    assert values["generated_by"] == "worker:web_clipper"
    text = note.read_text(encoding="utf-8")
    assert text.index("## 본문") < text.index("Paragraph 0")
    assert "2024-03-15" in text
    assert "clip 127.0.0.1" in _git(vault, "log", "-1", "--format=%s")


def test_reclip_same_source_overwrites_and_keeps_human_status(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    url = _article(stub)
    clipper.save(clipper.preview(url).clip_id, _literature())
    note = vault / ARTICLE_PATH
    note.write_text(
        note.read_text(encoding="utf-8").replace(
            'status: "imported"', 'status: "annotated"'
        ),
        encoding="utf-8",
    )
    _article(stub, paragraph=FILLER + " Updated wording")

    again = clipper.preview(url)
    saved = clipper.save(again.clip_id, _literature())

    assert (again.citekey, saved.path) == (ARTICLE_KEY, ARTICLE_PATH)
    assert _values(note)["status"] == "annotated"
    assert "Updated wording" in note.read_text(encoding="utf-8")


def test_reclip_edited_import_note_not_overwritten(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    url = _article(stub)
    clipper.save(clipper.preview(url).clip_id, _literature())
    note = vault / ARTICLE_PATH
    edited = note.read_text(encoding="utf-8") + "\nMy own reading notes.\n"
    note.write_text(edited, encoding="utf-8")
    _article(stub, paragraph=FILLER + " Updated wording")

    with pytest.raises(GuardrailViolationError) as caught:
        clipper.save(clipper.preview(url).clip_id, _literature())

    assert caught.value.code == "generated_file_edited"
    assert note.read_text(encoding="utf-8") == edited


def test_reclip_different_doi_gets_next_citekey(
    clipper: WebClipper, stub: StubServer
) -> None:
    clipper.save(clipper.preview(_article(stub)).clip_id, _literature())

    other = clipper.preview(_article(stub, "/other", doi="10.9999/other.1"))
    saved = clipper.save(other.clip_id, _literature())

    assert (other.citekey, other.citekey_conflict) == (f"{ARTICLE_KEY}a", False)
    assert saved.path == f"{LITERATURE}/@{ARTICLE_KEY}a.import.md"


def test_title_with_yaml_injection_stays_one_value(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    preview = clipper.preview(_article(stub))
    title = 'Evil: "x"\nstatus: applied\n---\ninjected: 1'
    request = ClipSaveRequest(
        target="literature", overrides=ClipOverrides(title=title, citekey="evil2024")
    )

    saved = clipper.save(preview.clip_id, request)

    values = _values(vault / saved.path)
    assert values["title"] == 'Evil: "x" status: applied --- injected: 1'
    assert values["status"] == "imported"
    assert "injected" not in values


def test_save_overrides_replace_extracted_values(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    preview = clipper.preview(_article(stub))
    overrides = ClipOverrides(
        authors=["Hana Seo"], year=2023, venue="PRL", doi="10.5555/x.1"
    )

    saved = clipper.save(
        preview.clip_id, ClipSaveRequest(target="literature", overrides=overrides)
    )

    assert saved.name == "@seo2023josephson.import"
    values = _values(vault / saved.path)
    assert (values["authors"], values["year"], values["venue"], values["doi"]) == (
        ["Hana Seo"],
        2023,
        "PRL",
        "10.5555/x.1",
    )


def test_save_override_citekey_must_match_pattern(
    clipper: WebClipper, stub: StubServer
) -> None:
    preview = clipper.preview(_article(stub))
    request = ClipSaveRequest(
        target="literature", overrides=ClipOverrides(citekey="Bad Key")
    )
    with pytest.raises(NamePatternMismatchError):
        clipper.save(preview.clip_id, request)


def test_save_with_expired_clip_raises_clip_expired(
    clipper: WebClipper, stub: StubServer, frozen_clock: FrozenClock
) -> None:
    preview = clipper.preview(_article(stub))
    frozen_clock.advance(timedelta(minutes=16))
    with pytest.raises(ClipExpiredError):
        clipper.save(preview.clip_id, _literature())
    with pytest.raises(ClipExpiredError):
        clipper.save("unknown", _literature())


# --- save to the inbox (7.5 step 5) ---------------------------------------------------


def test_save_inbox_creates_web_clip_note(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    url = _article(stub, doi=None)
    preview = clipper.preview(url)

    saved = clipper.save(preview.clip_id, ClipSaveRequest(target="inbox"))

    assert saved.path == f"{INBOX}/{ARTICLE_TITLE}.md"
    values = _values(vault / saved.path)
    assert values["type"] == "web_clip"
    assert values["url"] == url
    assert values["authors"] == ["Minsu Kim", "Jae Lee"]
    assert values["published"] == "2024-03-15"
    assert values["clipped"] == "2026-10-06"
    assert values["generated_by"] == "worker:web_clipper"
    assert "body_sha256" not in values
    assert "Paragraph 0" in (vault / saved.path).read_text(encoding="utf-8")


def test_save_inbox_existing_name_returns_name_conflict(
    clipper: WebClipper, stub: StubServer
) -> None:
    preview = clipper.preview(_article(stub, doi=None))
    clipper.save(preview.clip_id, ClipSaveRequest(target="inbox"))

    with pytest.raises(NameConflictError):
        clipper.save(preview.clip_id, ClipSaveRequest(target="inbox"))
    renamed = clipper.save(
        preview.clip_id,
        ClipSaveRequest(target="inbox", overrides=ClipOverrides(name="JJ clip 2")),
    )
    assert renamed.path == f"{INBOX}/JJ clip 2.md"


def test_save_inbox_unsafe_name_returns_invalid_name(
    clipper: WebClipper, stub: StubServer
) -> None:
    preview = clipper.preview(_article(stub, doi=None))
    request = ClipSaveRequest(target="inbox", overrides=ClipOverrides(name="../x"))
    with pytest.raises(InvalidNameError):
        clipper.save(preview.clip_id, request)


class FixedBridge:
    """Answers every page with the same parse result."""

    def __init__(self, page: BridgePage) -> None:
        self._page = page

    def parse(self, page: FetchedPage) -> BridgePage:
        return self._page


def _frontmatter_lines(text: str) -> list[str]:
    return text.split("---\n", 2)[1].splitlines()


def test_save_inbox_hostile_page_metadata_written_capped_on_one_line(
    app_ctx: AppContext, vault: Path
) -> None:
    url = "https://pages.example.org/hostile"
    hostile = _page(
        title=f"Ions{HOSTILE_CHARS}{LONG_TEXT}",
        site=f"Lab{HOSTILE_CHARS}{LONG_TEXT}",
        author=f"Minsu{HOSTILE_CHARS}Kim, {LONG_TEXT}",
        description=f"About{HOSTILE_CHARS}{LONG_TEXT}",
    )
    clipper = WebClipper(
        registry=app_ctx.registry,
        knap=app_ctx.knap,
        writer_source=lambda: app_ctx.writer,
        fetcher=FakeFetcher({url: b"<html></html>"}),
        bridge=FixedBridge(hostile),  # type: ignore[arg-type]
    )
    preview = clipper.preview(url)

    saved = clipper.save(preview.clip_id, ClipSaveRequest(target="inbox"))

    text = (vault / saved.path).read_text(encoding="utf-8")
    lines = _frontmatter_lines(text)
    assert all(_has_no_break_or_control(line) for line in lines)
    title_line = next(line for line in lines if line.startswith("title: "))
    assert len(title_line) <= len('title: ""') + MAX_TITLE_CHARS
    values = _values(vault / saved.path)
    assert str(values["title"]).startswith("Ions graphene")
    assert len(str(values["site"])) <= MAX_SITE_CHARS
    authors = values["authors"]
    assert isinstance(authors, list) and authors[0] == "Minsu Kim"
    assert all(len(str(author)) <= MAX_AUTHOR_CHARS for author in authors)


def test_preview_existing_note_with_malformed_url_counts_as_other_source(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    url = _article(stub, doi=None)
    saved = clipper.save(clipper.preview(url).clip_id, _literature())
    note = vault / saved.path
    note.write_text(
        note.read_text(encoding="utf-8").replace(f'url: "{url}"', 'url: "http://[x"'),
        encoding="utf-8",
    )
    assert _values(note)["url"] == "http://[x"

    again = clipper.preview(url)

    assert (again.citekey, again.citekey_conflict) == (f"{ARTICLE_KEY}a", False)


def test_clip_body_braces_are_not_rendered_again(
    vault: Path, clipper: WebClipper, stub: StubServer
) -> None:
    url = _article(stub, doi=None, paragraph=FILLER + " {{ title }} {% if x %}")
    saved = clipper.save(clipper.preview(url).clip_id, ClipSaveRequest(target="inbox"))
    text = (vault / saved.path).read_text(encoding="utf-8")
    assert "{{ title }} {% if x %}" in text


# --- the service ----------------------------------------------------------------------


def test_install_registers_clipper_service(app_ctx: AppContext) -> None:
    install(app_ctx)
    assert isinstance(app_ctx.services.get(WEB_CLIPPER), WebClipper)
