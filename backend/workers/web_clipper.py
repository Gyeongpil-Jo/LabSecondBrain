"""The web clipper: preview a page, then save it as a note (docs 03 chapter 7, D-15).

``WebClipper.preview(url)`` fetches the page through ``safe_fetch`` (7.2), parses
it with ``clip-bridge.mjs`` through ``run_tool`` (7.3), normalises the result
(7.4) and keeps it in memory for 15 minutes. Nothing is written. ``save(clip_id,
request)`` writes what the person saw, without fetching again (7.5):

- ``literature``: the profile's ``literature.import_entity`` template is rendered
  to ``{literature}/@<citekey>.import.md`` and written with ``write_generated``
  (a re-clip overwrites only an unedited body; ``status`` stays the person's);
- ``inbox``: ``backend/core_templates/web_clip.knap.md`` is rendered to
  ``{inbox}/<name>.md`` and created exclusively.

Both writes run in one ``human_triggered`` batch with ``origin_detail``
``worker:web_clipper`` and the action ``clip <domain>`` (7.1). The clipper runs in
the request (no job queue) and never creates ``@<citekey>.md``.
"""

from __future__ import annotations

import html
import json
import re
import secrets
import string
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Final, Literal, Protocol, TypeAlias
from urllib.parse import urljoin, urlsplit, urlunsplit

from backend.app_context import (
    CLIP_BRIDGE_SCRIPT,
    NODE_EXECUTABLE,
    AppContext,
    ServiceKey,
)
from backend.core.clock import now_local, today_local
from backend.core.guardrails import WriteOrigin
from backend.core.knap_runner import KnapRunner, check_rendered
from backend.core.note_creation import (
    EMPTY_BY_TYPE,
    InvalidNameError,
    NamePatternMismatchError,
    ParamInvalidError,
    name_plan,
)
from backend.core.note_file import decode_note, is_empty_value, parse_note
from backend.core.paths import (
    VaultPathError,
    is_safe_name,
    resolve_vault_path,
    safe_filename,
)
from backend.core.proc import ToolTimeoutError, ToolUnavailableError, run_tool
from backend.core.profile_model import CitekeyRule, EntityDef, ProfileSnapshot
from backend.core.profile_registry import ProfileRegistry
from backend.core.profile_rules import TEMPLATES_DIR
from backend.core.safe_fetch import MAX_BODY_BYTES, ClipError, FetchedPage, SafeFetcher
from backend.core.vault_writer import NameConflictError, NoteExistsError, VaultWriter
from backend.plugin_api import JsonValue

ORIGIN_DETAIL: Final = "worker:web_clipper"
CORE_TEMPLATES_DIR: Final = Path(__file__).resolve().parents[1] / "core_templates"
WEB_CLIP_TEMPLATE: Final = "web_clip.knap.md"
WEB_CLIP_TYPE: Final = "web_clip"
WEB_CLIP_KEYS: Final = (
    "title",
    "url",
    "authors",
    "published",
    "site",
    "clipped",
    "generated_by",
)
"""Frontmatter keys of an inbox clip (03 7.5)."""
CLIP_MARKDOWN_VARIABLE: Final = "clip_markdown"
"""The extracted body, passed as a value to both note templates (never evaluated)."""

BRIDGE_TIMEOUT_S: Final = 20.0
CLIP_TTL: Final = timedelta(minutes=15)
CLIP_CAPACITY: Final = 20
CLIP_ID_BYTES: Final = 16
SHORT_CONTENT_WORDS: Final = 100
UNTITLED: Final = "Untitled"
STATUS_IMPORTED: Final = "imported"
CITEKEY_FIELD: Final = "citekey"
NAME_FIELD: Final = "name"
TARGET_FIELD: Final = "target"
INBOX_ROLE: Final = "inbox"
PLUGIN_OWNER: Final = "plugin"
MD_SUFFIX: Final = ".md"
DATETIME_FORMAT: Final = "%Y-%m-%dT%H:%M:%S"
CITEKEY_SUFFIXES: Final = ("", *string.ascii_lowercase)
CITEKEY_STOPWORDS: Final = frozenset(
    {"a", "an", "the", "on", "of", "in", "for", "and", "to"}
)
ANONYMOUS_AUTHOR: Final = "anon"
NO_YEAR: Final = "nd"
CITEKEY_TOKEN: Final = re.compile(r"\{(author|year|word)\}")
NON_KEY_CHARS: Final = re.compile(r"[^a-z0-9]")
WHITESPACE_RUN: Final = re.compile(r"\s+")

MAX_TITLE_CHARS: Final = 300
MAX_SITE_CHARS: Final = 200
"""Bound of ``site`` and of ``venue`` (a journal title or the site name)."""
MAX_AUTHOR_CHARS: Final = 200
MAX_AUTHORS: Final = 500
MAX_DESCRIPTION_CHARS: Final = 1000
MAX_DOI_CHARS: Final = 300
"""Longer DOIs are dropped, not cut: a cut DOI names another work."""
ELLIPSIS: Final = "…"
CONTROL_CHARS: Final = re.compile(
    r"[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\ud800-\udfff]"
)
"""Control characters (Cc) that are not whitespace, and lone surrogates (Cs): they
are dropped. The whitespace ones (tab, line feed, U+0085 ...) and U+2028/U+2029
collapse to one space with ``WHITESPACE_RUN``."""

BridgeCode: TypeAlias = Literal["too_large", "no_content"]
BRIDGE_CODES: Final[frozenset[str]] = frozenset({"too_large", "no_content"})
"""Bridge failure codes passed on as they are; the rest are ``internal`` (7.3)."""

DATE_KEYS: Final = (
    "citation_publication_date",
    "citation_date",
    "citation_online_date",
    "dc.date",
    "prism.publicationdate",
    "article:published_time",
)
DOI_KEYS: Final = ("citation_doi", "prism.doi", "dc.identifier", "doi")
DOI_PATTERN: Final = re.compile(r"10\.\d{4,9}/\S+")
DOI_TRAILING: Final = ".,;:)]}>\"'"
FULL_DATE: Final = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
ANY_YEAR: Final = re.compile(r"(?<!\d)(\d{4})(?!\d)")
TEXT_DATE_FORMATS: Final = ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y")
MIN_YEAR: Final = 1000
MAX_YEAR: Final = 2999
DISPLAY_MATH: Final = re.compile(r"\$\$.+?\$\$", re.DOTALL)
INLINE_MATH: Final = re.compile(r"(?<![\\$])\$(?!\s)[^$\n]+?(?<![\\\s])\$(?!\d)")
WEB_SCHEMES: Final = frozenset({"http", "https"})

ARXIV_HOSTS: Final = frozenset({"arxiv.org", "www.arxiv.org", "export.arxiv.org"})
ARXIV_PATH: Final = re.compile(
    r"^/(?:abs|pdf|html)/"
    r"(?P<id>\d{4}\.\d{4,5}(?:v\d+)?|[a-z][a-z.\-]*(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)"
    r"(?:\.pdf)?/?$"
)
ARXIV_ABS_URL: Final = "https://arxiv.org/abs/{id}"
ARXIV_HTML_URL: Final = "https://arxiv.org/html/{id}"

ClipTarget: TypeAlias = Literal["literature", "inbox"]
WarningCode: TypeAlias = Literal[
    "no_authors", "no_date", "no_doi", "short_content", "arxiv_abstract_only"
]


# --- results (7.4, 7.5) ---------------------------------------------------------------


@dataclass(frozen=True)
class ClipResult:
    """Flat extraction result of 7.4; ``metaTags`` were used and dropped."""

    source_url: str
    requested_url: str
    title: str
    authors: list[str]
    published: str | None
    year: int | None
    venue: str
    site: str
    doi: str | None
    arxiv_id: str | None
    pdf_url: str | None
    description: str
    language: str
    word_count: int
    markdown: str
    math_count: int
    warnings: list[str]


@dataclass(frozen=True)
class ClipPreview:
    clip_id: str
    expires_at: datetime
    result: ClipResult
    suggested_target: ClipTarget
    citekey: str | None
    citekey_conflict: bool
    suggested_name: str
    name_conflict: bool


@dataclass(frozen=True)
class ClipOverrides:
    """What the person corrected in the preview; every key is optional."""

    title: str | None = None
    authors: list[str] | None = None
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    citekey: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class ClipSaveRequest:
    target: ClipTarget
    overrides: ClipOverrides = field(default_factory=ClipOverrides)


@dataclass(frozen=True)
class ClipSaveResult:
    path: str
    name: str
    sha256: str
    filled_keys: list[str]


class ClipExpiredError(Exception):
    """The preview of ``clip_id`` is gone (15 minutes or 20 newer previews)."""

    code: Final = "clip_expired"

    def __init__(self, clip_id: str) -> None:
        super().__init__("the preview expired; fetch the page again")
        self.clip_id = clip_id


# --- the preview cache (7.5 step 1) ---------------------------------------------------


@dataclass(frozen=True)
class ClipEntry:
    clip_id: str
    expires_at: datetime
    result: ClipResult


class ClipCache:
    """The newest ``capacity`` previews, each kept for ``ttl``."""

    def __init__(
        self, *, capacity: int = CLIP_CAPACITY, ttl: timedelta = CLIP_TTL
    ) -> None:
        self._capacity = capacity
        self._ttl = ttl
        self._entries: OrderedDict[str, ClipEntry] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, result: ClipResult) -> ClipEntry:
        now = now_local()
        entry = ClipEntry(secrets.token_hex(CLIP_ID_BYTES), now + self._ttl, result)
        with self._lock:
            self._drop_expired(now)
            self._entries[entry.clip_id] = entry
            while len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
        return entry

    def get(self, clip_id: str) -> ClipEntry:
        with self._lock:
            entry = self._entries.get(clip_id)
        if entry is None or now_local() >= entry.expires_at:
            raise ClipExpiredError(clip_id)
        return entry

    def _drop_expired(self, now: datetime) -> None:
        for clip_id in [k for k, e in self._entries.items() if now >= e.expires_at]:
            del self._entries[clip_id]


# --- the bridge (7.3) -----------------------------------------------------------------


@dataclass(frozen=True)
class MetaTag:
    name: str
    property: str
    content: str


@dataclass(frozen=True)
class BridgePage:
    """The success JSON of ``clip-bridge.mjs``; missing metadata is ``""``."""

    url: str
    title: str
    author: str
    published: str
    description: str
    site: str
    domain: str
    language: str
    word_count: int
    content_markdown: str
    meta_tags: tuple[MetaTag, ...]


BRIDGE_TEXT_KEYS: Final = {
    "url": "url",
    "title": "title",
    "author": "author",
    "published": "published",
    "description": "description",
    "site": "site",
    "domain": "domain",
    "language": "language",
    "content_markdown": "contentMarkdown",
}


def _bridge_internal(message: str) -> ClipError:
    return ClipError("internal", message)


def _meta_tags(raw: object) -> tuple[MetaTag, ...]:
    if not isinstance(raw, list):
        raise _bridge_internal("the bridge result has no metaTags list")
    tags: list[MetaTag] = []
    for item in raw:
        values = item if isinstance(item, dict) else {}
        texts = [values.get(key) for key in ("name", "property", "content")]
        if not all(isinstance(text, str) for text in texts):
            raise _bridge_internal("the bridge result has a malformed meta tag")
        tags.append(MetaTag(*texts))  # type: ignore[arg-type]
    return tuple(tags)


def bridge_page(payload: Mapping[str, object]) -> BridgePage:
    """Check the types of a success payload; anything else is ``internal``."""
    texts: dict[str, str] = {}
    for attribute, key in BRIDGE_TEXT_KEYS.items():
        value = payload.get(key)
        if not isinstance(value, str):
            raise _bridge_internal(f"the bridge result has no text {key!r}")
        texts[attribute] = value
    words = payload.get("wordCount")
    if not isinstance(words, int) or isinstance(words, bool):
        raise _bridge_internal("the bridge result has no wordCount")
    return BridgePage(
        word_count=words, meta_tags=_meta_tags(payload.get("metaTags")), **texts
    )


def _first_json(stdout: bytes) -> object:
    """The JSON line of the bridge, cut at the first line feed only.

    ``JSON.stringify`` leaves U+2028, U+2029 and U+0085 unescaped, and
    ``str.splitlines`` would break the line there.
    """
    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        return json.loads(text.split("\n", 1)[0])
    except json.JSONDecodeError:
        return None


class ClipBridge:
    """``node clip-bridge.mjs`` through ``run_tool`` (03 1.4): bytes in, JSON out."""

    def __init__(
        self,
        command: Sequence[str] = (NODE_EXECUTABLE, str(CLIP_BRIDGE_SCRIPT)),
        *,
        timeout_s: float = BRIDGE_TIMEOUT_S,
        max_bytes: int = MAX_BODY_BYTES,
    ) -> None:
        self._command = tuple(command)
        self._timeout_s = timeout_s
        self._max_bytes = max_bytes

    def parse(self, page: FetchedPage) -> BridgePage:
        """Parse one fetched page; failures are ``ClipError`` with 7.3's codes."""
        argv = [
            *self._command,
            f"--base-url={page.final_url}",
            f"--content-type={page.content_type}",
            f"--max-bytes={self._max_bytes}",
        ]
        try:
            result = run_tool(argv, stdin=page.body, timeout_s=self._timeout_s)
        except ToolTimeoutError as error:
            raise ClipError("timeout", "the page took too long to parse") from error
        except ToolUnavailableError as error:
            raise ClipError("bridge_unavailable", "the clip bridge cannot run") from (
                error
            )
        payload = _first_json(result.stdout)
        if not isinstance(payload, dict):
            raise _bridge_internal("the clip bridge gave no result")
        if payload.get("ok") is True:
            return bridge_page(payload)
        error = payload.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        if code in BRIDGE_CODES:
            raise ClipError(str(code), "the page has no content that can be clipped")
        raise _bridge_internal("the clip bridge failed")


# --- arXiv (7.4) ----------------------------------------------------------------------


@dataclass(frozen=True)
class ArxivUrls:
    arxiv_id: str
    abs_url: str
    html_url: str


def arxiv_urls(url: str) -> ArxivUrls | None:
    """The abstract and HTML pages of an ``arxiv.org`` abs, pdf or html address."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in WEB_SCHEMES:
        return None
    if (parts.hostname or "").lower() not in ARXIV_HOSTS:
        return None
    match = ARXIV_PATH.fullmatch(parts.path)
    if match is None:
        return None
    arxiv_id = match.group("id")
    return ArxivUrls(
        arxiv_id,
        ARXIV_ABS_URL.format(id=arxiv_id),
        ARXIV_HTML_URL.format(id=arxiv_id),
    )


# --- normalisation (7.4) --------------------------------------------------------------


def _collapse(text: str) -> str:
    """One line: control characters dropped, every whitespace run one space."""
    return WHITESPACE_RUN.sub(" ", CONTROL_CHARS.sub("", text)).strip()


def _clean(text: str) -> str:
    return _collapse(html.unescape(text))


def _capped(text: str, max_chars: int) -> str:
    """``text`` cut to ``max_chars`` characters, the last one an ellipsis."""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - len(ELLIPSIS)].rstrip() + ELLIPSIS


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _meta_values(tags: Sequence[MetaTag], key: str) -> list[str]:
    """Contents of the tags whose ``name`` or ``property`` is ``key`` (any case)."""
    return _unique(
        _clean(tag.content)
        for tag in tags
        if key in (tag.name.lower(), tag.property.lower())
    )


def _first_meta(tags: Sequence[MetaTag], key: str) -> str | None:
    values = _meta_values(tags, key)
    return values[0] if values else None


def _given_name_first(author: str) -> str:
    """``Surname, Given`` as ``Given Surname`` (``citation_author``)."""
    surname, comma, given = author.partition(",")
    if not comma or not given.strip():
        return author
    return _collapse(f"{given} {surname}")


def _found_authors(page: BridgePage) -> list[str]:
    cited = _meta_values(page.meta_tags, "citation_author")
    if cited:
        return _unique(_given_name_first(author) for author in cited)
    creators = _meta_values(page.meta_tags, "dc.creator")
    if creators:
        return creators
    return _unique(_clean(part) for part in page.author.split(","))


def _authors(page: BridgePage) -> list[str]:
    """At most ``MAX_AUTHORS`` names, each at most ``MAX_AUTHOR_CHARS`` long."""
    found = _found_authors(page)[:MAX_AUTHORS]
    return _unique(_capped(author, MAX_AUTHOR_CHARS) for author in found)


def _year(text: str) -> int | None:
    year = int(text)
    return year if MIN_YEAR <= year <= MAX_YEAR else None


def _full_date(text: str) -> date | None:
    match = FULL_DATE.match(text)
    if match is not None:
        try:
            return date(*(int(part) for part in match.groups()))
        except ValueError:
            return None
    for fmt in TEXT_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _publication_date(page: BridgePage) -> tuple[str | None, int | None]:
    """The first full date of the 7.4 sources; else the first year found."""
    sources = [_clean(page.published)]
    sources += [
        value for key in DATE_KEYS for value in _meta_values(page.meta_tags, key)
    ]
    year: int | None = None
    for text in sources:
        found = _full_date(text) if text else None
        if found is not None and MIN_YEAR <= found.year <= MAX_YEAR:
            return found.isoformat(), found.year
        match = ANY_YEAR.search(text)
        if year is None and match is not None:
            year = _year(match.group(1))
    return None, year


def _doi(tags: Sequence[MetaTag]) -> str | None:
    for key in DOI_KEYS:
        for value in _meta_values(tags, key):
            match = DOI_PATTERN.search(value)
            if match is None:
                continue
            doi = match.group(0).rstrip(DOI_TRAILING)
            if len(doi) <= MAX_DOI_CHARS:
                return doi
    return None


def _absolute_web_url(base: str, value: str | None) -> str | None:
    """``value`` made absolute against ``base``; ``None`` unless a valid web URL."""
    if not value:
        return None
    try:
        absolute = urljoin(base, value)
        scheme = urlsplit(absolute).scheme.lower()
    except ValueError:
        return None
    return absolute if scheme in WEB_SCHEMES else None


def count_math(markdown: str) -> int:
    """``$$…$$`` blocks plus inline ``$…$`` spans (prices like ``$5`` excluded)."""
    display = len(DISPLAY_MATH.findall(markdown))
    rest = DISPLAY_MATH.sub(" ", markdown)
    return display + len(INLINE_MATH.findall(rest))


def _warnings(result: ClipResult, *, abstract_only: bool) -> list[str]:
    checks: tuple[tuple[WarningCode, bool], ...] = (
        ("no_authors", not result.authors),
        ("no_date", result.published is None and result.year is None),
        ("no_doi", result.doi is None),
        ("short_content", result.word_count < SHORT_CONTENT_WORDS),
        ("arxiv_abstract_only", abstract_only),
    )
    return [code for code, applies in checks if applies]


def normalise(
    meta: BridgePage,
    body: BridgePage,
    *,
    requested_url: str,
    source_url: str,
    arxiv_id: str | None = None,
    abstract_only: bool = False,
) -> ClipResult:
    """7.4: metadata from ``meta``, text from ``body`` (the same page but on arXiv)."""
    tags = meta.meta_tags
    published, year = _publication_date(meta)
    site = _capped(_clean(meta.site), MAX_SITE_CHARS)
    journal = _capped(_first_meta(tags, "citation_journal_title") or "", MAX_SITE_CHARS)
    result = ClipResult(
        source_url=source_url,
        requested_url=requested_url,
        title=_capped(_clean(meta.title), MAX_TITLE_CHARS) or UNTITLED,
        authors=_authors(meta),
        published=published,
        year=year,
        venue=journal or site,
        site=site,
        doi=_doi(tags),
        arxiv_id=_first_meta(tags, "citation_arxiv_id") or arxiv_id,
        pdf_url=_absolute_web_url(source_url, _first_meta(tags, "citation_pdf_url")),
        description=_capped(_clean(meta.description), MAX_DESCRIPTION_CHARS),
        language=_clean(body.language or meta.language),
        word_count=body.word_count,
        markdown=body.content_markdown,
        math_count=count_math(body.content_markdown),
        warnings=[],
    )
    return replace(result, warnings=_warnings(result, abstract_only=abstract_only))


# --- citekeys (01 8.3, 03 7.5 step 3) -------------------------------------------------


def _key_part(text: str) -> str:
    """NFKD without combining marks, lower-case ``[a-z0-9]`` only."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return NON_KEY_CHARS.sub("", plain.lower())


def surname(author: str) -> str:
    """Before the comma if there is one, else the last word (7.5 step 3)."""
    before, comma, _ = author.partition(",")
    if comma:
        return before.strip()
    words = author.split()
    return words[-1] if words else ""


def _title_word(title: str) -> str:
    for word in title.split():
        part = _key_part(word)
        if part and part not in CITEKEY_STOPWORDS:
            return part
    return ""


def generate_citekey(
    rule: CitekeyRule, authors: Sequence[str], year: int | None, title: str
) -> str:
    """``rule.generate`` with ``{author}``, ``{year}`` and ``{word}`` filled in."""
    parts = {
        "author": _key_part(surname(authors[0])) if authors else "",
        "year": str(year) if year is not None else "",
        "word": _title_word(title),
    }
    parts["author"] = parts["author"] or ANONYMOUS_AUTHOR
    parts["year"] = parts["year"] or NO_YEAR
    return CITEKEY_TOKEN.sub(lambda match: parts[match.group(1)], rule.generate)


def _normal_url(url: str) -> str:
    """Scheme and host lower-cased, no fragment and no trailing ``/``."""
    parts = urlsplit(url.strip())
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/"),
            parts.query,
            "",
        )
    )


def _text_value(value: object) -> str:
    return value if isinstance(value, str) and not is_empty_value(value) else ""


# --- helpers for saving ---------------------------------------------------------------


def _check_note_name(name: str, id_pattern: str | None, field_name: str) -> None:
    if not is_safe_name(name) or not is_safe_name(name + MD_SUFFIX):
        raise InvalidNameError(
            f"{name!r} is not an allowed note name", field=field_name
        )
    if id_pattern is not None and re.fullmatch(id_pattern, name) is None:
        raise NamePatternMismatchError(
            f"{name!r} does not match {id_pattern!r}", field=field_name
        )


def apply_overrides(result: ClipResult, overrides: ClipOverrides) -> ClipResult:
    """The preview result with the person's corrections (7.5 step 2)."""
    changes: dict[str, object] = {}
    if overrides.title is not None:
        changes["title"] = _collapse(overrides.title) or UNTITLED
    if overrides.authors is not None:
        changes["authors"] = _unique(_collapse(name) for name in overrides.authors)
    if overrides.year is not None:
        changes["year"] = overrides.year
    if overrides.venue is not None:
        changes["venue"] = _collapse(overrides.venue)
    if overrides.doi is not None:
        changes["doi"] = _collapse(overrides.doi) or None
    return replace(result, **changes)  # type: ignore[arg-type]


def _action(result: ClipResult) -> str:
    return f"clip {urlsplit(result.source_url).hostname or 'page'}"


def _reserved_variables(name: str) -> dict[str, JsonValue]:
    return {
        "note_name": name,
        "seq": None,
        "today": today_local().isoformat(),
        "now": now_local().strftime(DATETIME_FORMAT),
    }


def _clip_variables(result: ClipResult) -> dict[str, JsonValue]:
    """The reserved ``clip_*`` variables of the import template (01 3.1)."""
    return {
        CLIP_MARKDOWN_VARIABLE: result.markdown,
        "clip_description": result.description,
        "clip_published": result.published or "",
        "clip_arxiv_id": result.arxiv_id or "",
        "clip_pdf_url": result.pdf_url or "",
    }


def _web_clip_values(result: ClipResult) -> dict[str, JsonValue]:
    """The frontmatter values of an inbox clip (03 7.5)."""
    return {
        "title": result.title,
        "url": result.source_url,
        "authors": list(result.authors),
        "published": result.published or "",
        "site": result.site,
        "clipped": today_local().isoformat(),
    }


@dataclass(frozen=True)
class _LiteratureTarget:
    """The import entity of ``ProfileRegistry.literature()`` and its template."""

    profile: ProfileSnapshot
    import_type: str
    entity: EntityDef
    rule: CitekeyRule
    template: Path

    def note_path(self, citekey: str) -> tuple[str, str]:
        plan = name_plan(self.entity, self.profile, {CITEKEY_FIELD: citekey}, None)
        name = plan.name(None)
        return name, plan.path(name)


@dataclass(frozen=True)
class _CitekeyChoice:
    """``citekey`` is ``None`` when no key fits the pattern or all are taken."""

    citekey: str | None
    conflict: bool
    taken_path: str | None = None


# --- the service ----------------------------------------------------------------------


class PageFetcher(Protocol):
    def fetch_html(self, url: str) -> FetchedPage: ...


WriterSource: TypeAlias = Callable[[], VaultWriter | None]


class WebClipper:
    """``preview(url)`` and ``save(clip_id, request)`` of 03 7.1."""

    def __init__(
        self,
        *,
        registry: ProfileRegistry,
        knap: KnapRunner,
        writer_source: WriterSource,
        fetcher: PageFetcher | None = None,
        bridge: ClipBridge | None = None,
        bridge_available: bool = True,
        core_templates_dir: Path = CORE_TEMPLATES_DIR,
        cache: ClipCache | None = None,
    ) -> None:
        self._registry = registry
        self._knap = knap
        self._writer_source = writer_source
        self._fetcher: PageFetcher = fetcher or SafeFetcher()
        self._bridge = bridge or ClipBridge()
        self._bridge_available = bridge_available
        self._core_templates_dir = core_templates_dir
        self._cache = cache or ClipCache()

    # --- preview (7.5 step 1) ---------------------------------------------------

    def preview(self, url: str) -> ClipPreview:
        """Fetch, parse and normalise ``url``; nothing is written to the vault."""
        if not self._bridge_available:
            raise ClipError("bridge_unavailable", "the clip bridge is not installed")
        result = self._extract(url.strip())
        writer = self._writer_source()
        literature = self._literature_target()
        choice = (
            self._choose_citekey(writer, literature, result)
            if literature is not None
            else _CitekeyChoice(None, False)
        )
        name = safe_filename(result.title)
        entry = self._cache.put(result)
        return ClipPreview(
            clip_id=entry.clip_id,
            expires_at=entry.expires_at,
            result=result,
            suggested_target="literature" if result.doi or result.arxiv_id else "inbox",
            citekey=choice.citekey,
            citekey_conflict=choice.conflict,
            suggested_name=name,
            name_conflict=self._name_taken(writer, name),
        )

    def _extract(self, url: str) -> ClipResult:
        arxiv = arxiv_urls(url)
        if arxiv is None:
            page = self._fetcher.fetch_html(url)
            parsed = self._bridge.parse(page)
            return normalise(
                parsed, parsed, requested_url=url, source_url=page.final_url
            )
        abstract = self._fetcher.fetch_html(arxiv.abs_url)
        meta = self._bridge.parse(abstract)
        body, abstract_only = self._arxiv_body(arxiv, meta)
        return normalise(
            meta,
            body,
            requested_url=url,
            source_url=abstract.final_url,
            arxiv_id=arxiv.arxiv_id,
            abstract_only=abstract_only,
        )

    def _arxiv_body(
        self, arxiv: ArxivUrls, meta: BridgePage
    ) -> tuple[BridgePage, bool]:
        """The HTML version's text, or the abstract page's when there is none."""
        try:
            page = self._fetcher.fetch_html(arxiv.html_url)
        except ClipError as error:
            if error.code != "http_error":
                raise
            return meta, True
        return self._bridge.parse(page), False

    @staticmethod
    def _name_taken(writer: VaultWriter | None, name: str) -> bool:
        return writer is not None and bool(writer.index.find_by_name(name))

    # --- citekeys ----------------------------------------------------------------

    def _literature_target(self) -> _LiteratureTarget | None:
        found = self._registry.literature()
        if found is None:
            return None
        profile_id, literature = found
        profile = self._registry.get(profile_id)
        entity = profile.entities.get(literature.import_entity)
        report = next(
            (item for item in self._registry.reports() if item.id == profile_id), None
        )
        if entity is None or report is None:
            return None
        return _LiteratureTarget(
            profile=profile,
            import_type=literature.import_entity,
            entity=entity,
            rule=literature.citekey,
            template=Path(report.dir) / TEMPLATES_DIR / entity.template,
        )

    def _choose_citekey(
        self,
        writer: VaultWriter | None,
        target: _LiteratureTarget,
        result: ClipResult,
    ) -> _CitekeyChoice:
        """01 8.3 steps 2-3: the generated key, suffixed while another source has it."""
        base = generate_citekey(target.rule, result.authors, result.year, result.title)
        pattern = re.compile(target.rule.pattern)
        taken: str | None = None
        for suffix in CITEKEY_SUFFIXES:
            key = base + suffix
            if pattern.fullmatch(key) is None:
                return _CitekeyChoice(None, True)
            taken = self._taken_by(writer, target, key, result)
            if taken is None:
                return _CitekeyChoice(key, False)
        return _CitekeyChoice(None, True, taken)

    def _taken_by(
        self,
        writer: VaultWriter | None,
        target: _LiteratureTarget,
        key: str,
        result: ClipResult,
    ) -> str | None:
        """The path holding ``key`` for another source, or ``None`` when usable."""
        if writer is None:
            return None
        name, path = target.note_path(key)
        found = writer.index.find_by_name(name)
        if not found:
            return None
        if found == [path] and self._same_source(writer, path, result):
            return None
        return found[0]

    @staticmethod
    def _same_source(writer: VaultWriter, path: str, result: ClipResult) -> bool:
        """Same DOI (lower case) when both have one, else the same address."""
        try:
            resolved = resolve_vault_path(path, purpose="read", config=writer.paths)
            values = parse_note(decode_note(resolved.abs_path.read_bytes())).values()
        except (OSError, ValueError, VaultPathError):
            return False
        their_doi = _text_value(values.get("doi"))
        if their_doi and result.doi:
            return their_doi.lower() == result.doi.lower()
        their_url = _text_value(values.get("url"))
        if not their_url:
            return False
        try:
            return _normal_url(their_url) == _normal_url(result.source_url)
        except ValueError:  # a person's note may hold a URL that does not parse
            return False

    # --- save (7.5 steps 2-5) ----------------------------------------------------

    def save(self, clip_id: str, request: ClipSaveRequest) -> ClipSaveResult:
        """Write the previewed clip; the page is not fetched again."""
        result = apply_overrides(self._cache.get(clip_id).result, request.overrides)
        writer = self._writer_source()
        if writer is None:
            raise ParamInvalidError("the vault is not ready", field=TARGET_FIELD)
        if request.target == "literature":
            return self._save_literature(writer, result, request.overrides.citekey)
        return self._save_inbox(writer, result, request.overrides.name)

    def _final_citekey(
        self,
        writer: VaultWriter,
        target: _LiteratureTarget,
        result: ClipResult,
        requested: str | None,
    ) -> str:
        if requested is not None:
            key = requested.strip()
            if re.fullmatch(target.rule.pattern, key) is None:
                raise NamePatternMismatchError(
                    f"{key!r} does not match {target.rule.pattern!r}",
                    field=CITEKEY_FIELD,
                )
            return key
        choice = self._choose_citekey(writer, target, result)
        if choice.citekey is not None:
            return choice.citekey
        if choice.taken_path is not None:
            name = choice.taken_path.rpartition("/")[2].removesuffix(MD_SUFFIX)
            raise NameConflictError(name, choice.taken_path)
        raise NamePatternMismatchError(
            "no citekey can be generated; give one", field=CITEKEY_FIELD
        )

    def _save_literature(
        self, writer: VaultWriter, result: ClipResult, citekey: str | None
    ) -> ClipSaveResult:
        target = self._literature_target()
        if target is None:
            raise ParamInvalidError(
                "no profile declares literature notes", field=TARGET_FIELD
            )
        key = self._final_citekey(writer, target, result, citekey)
        name, path = target.note_path(key)
        _check_note_name(name, target.entity.id_pattern, CITEKEY_FIELD)
        values = _literature_values(target.entity, key, result)
        variables = {**values, **_reserved_variables(name), **_clip_variables(result)}
        rendered = self._knap.render(target.template, variables)
        check_rendered(
            rendered.output,
            note_type=target.import_type,
            expected=values,
            allowed_keys=[item.key for item in target.entity.fields],
        )
        with writer.batch(
            WriteOrigin.HUMAN_TRIGGERED, ORIGIN_DETAIL, _action(result)
        ) as batch:
            write = batch.write_generated(path, rendered.output)
        return ClipSaveResult(
            write.path, name, write.after_sha256 or "", list(write.filled_keys)
        )

    def _inbox_folder(self) -> str:
        active_id = self._registry.active_id()
        folder = (
            self._registry.get(active_id).folders.get(INBOX_ROLE)
            if active_id is not None
            else None
        )
        if folder is None:
            folder = next(iter(self._registry.role_paths(INBOX_ROLE)), None)
        if folder is None:
            raise ParamInvalidError(
                "no profile has an inbox folder", field=TARGET_FIELD
            )
        return folder

    def _save_inbox(
        self, writer: VaultWriter, result: ClipResult, requested_name: str | None
    ) -> ClipSaveResult:
        name = (
            unicodedata.normalize("NFC", requested_name).strip()
            if requested_name is not None
            else safe_filename(result.title)
        )
        _check_note_name(name, None, NAME_FIELD)
        path = f"{self._inbox_folder()}/{name}{MD_SUFFIX}"
        values = _web_clip_values(result)
        variables = {
            **values,
            **_reserved_variables(name),
            CLIP_MARKDOWN_VARIABLE: result.markdown,
        }
        rendered = self._knap.render(
            self._core_templates_dir / WEB_CLIP_TEMPLATE, variables
        )
        check_rendered(
            rendered.output,
            note_type=WEB_CLIP_TYPE,
            expected=values,
            allowed_keys=WEB_CLIP_KEYS,
        )
        with writer.batch(
            WriteOrigin.HUMAN_TRIGGERED, ORIGIN_DETAIL, _action(result)
        ) as batch:
            try:
                write = batch.create(path, rendered.output)
            except NoteExistsError as error:
                raise NameConflictError(name, error.path) from error
        return ClipSaveResult(
            write.path, name, write.after_sha256 or "", list(write.filled_keys)
        )


def _literature_values(
    entity: EntityDef, citekey: str, result: ClipResult
) -> dict[str, JsonValue]:
    """Every declared field of the import entity (7.5 step 4); others are empty."""
    known: dict[str, JsonValue] = {
        "citekey": citekey,
        "title": result.title,
        "authors": list(result.authors),
        "year": result.year,
        "venue": result.venue,
        "doi": result.doi or "",
        "url": result.source_url,
        "status": STATUS_IMPORTED,
    }
    return {
        item.key: known.get(item.key, EMPTY_BY_TYPE[item.type])
        for item in entity.fields
        if item.owner != PLUGIN_OWNER
    }


# --- installation (wave-3 preface) ----------------------------------------------------

WEB_CLIPPER: Final = ServiceKey("web_clipper", WebClipper)


def build_clipper(
    ctx: AppContext,
    *,
    fetcher: PageFetcher | None = None,
    bridge_available: bool | None = None,
    core_templates_dir: Path = CORE_TEMPLATES_DIR,
) -> WebClipper:
    """A clipper over ``ctx``; the writer is looked up per call (it may come later)."""

    def current_writer() -> VaultWriter | None:
        return ctx.writer

    return WebClipper(
        registry=ctx.registry,
        knap=ctx.knap,
        writer_source=current_writer,
        fetcher=fetcher,
        bridge_available=(
            ctx.tools.clip_bridge if bridge_available is None else bridge_available
        ),
        core_templates_dir=core_templates_dir,
    )


def install(ctx: AppContext) -> None:
    """Register the clipper; it has no background work, so no lifecycle."""
    ctx.services.register(WEB_CLIPPER, build_clipper(ctx))
