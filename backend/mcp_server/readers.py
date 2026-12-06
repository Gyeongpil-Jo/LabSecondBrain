"""What the MCP tools read: one port, a reader inside the app and a remote proxy.

``VaultReadPort`` has one ``async`` method per tool, with the tool's name and
arguments, returning the output models of ``schemas.py``. A failure the client
should read is a ``VaultReadError``; ``build_mcp_server()`` turns it into a
``ToolError`` (docs 04 5.1).

- ``LocalVaultReader`` runs inside the app. It reads only through the existing
  read services: the index views and helpers of ``Indexer``, ``TableService``,
  ``LineageService``, ``resolve_vault_path`` and ``parse_note``. Paths must be
  in the ``notes`` view, so dot folders (``.git``, ``.obsidian``, ``.trash``,
  ``.labsb``), template folders and paths outside the vault are refused.
- ``RemoteVaultReader`` is the stdio proxy (D-20): every call opens an MCP
  client on the running app's ``/mcp`` and calls the tool of the same name.

Nothing here writes: there is no writer, no Git and no state store in reach.
"""

from __future__ import annotations

import os
import unicodedata
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol, TypeVar

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import MCP_DEFAULT_SSE_READ_TIMEOUT, MCP_DEFAULT_TIMEOUT
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, ValidationError

from backend.core.lineage_service import LineageService, read_views
from backend.core.note_file import (
    GENERATED_BY_KEY,
    NoteEncodingError,
    ParsedNote,
    decode_note,
    is_empty_value,
    parse_note,
)
from backend.core.paths import (
    VaultPathConfig,
    VaultPathError,
    resolve_vault_path,
    to_nfc,
)
from backend.core.ppt_format import CANDIDATE_TYPE
from backend.core.profile_loader import NoActiveProfileError, ProfileRegistry
from backend.core.table_service import (
    TableFilter,
    TableQuery,
    TableResult,
    TableService,
    TableServiceError,
    TableSort,
)
from backend.core.vault_indexer import (
    ELLIPSIS,
    HIGHLIGHT_END,
    HIGHLIGHT_START,
    Indexer,
    IndexNotReadyError,
    QueryTimeoutError,
    SearchHit,
)
from backend.mcp_server.schemas import (
    LINEAGE_MAX_NODES,
    LINKS_MAX_ITEMS,
    MAX_OUTPUT_CHARS,
    READ_MIN_CHARS,
    SNIPPET_MAX_CHARS,
    CandidateOutput,
    Direction,
    LineageEdgeOutput,
    LineageNodeOutput,
    LineageOutput,
    LinkOutput,
    MissingParentOutput,
    PendingCandidatesOutput,
    QueryTableOutput,
    ReadNoteOutput,
    SearchHitOutput,
    SearchNotesOutput,
    TableFilterInput,
    TableRowOutput,
    TableSortInput,
)

OutputT = TypeVar("OutputT", bound=BaseModel)
ResultT = TypeVar("ResultT")

SEARCH_MIN_TERM_CHARS: Final = 2
SEARCH_MAX_TERMS: Final = 12
PUNCTUATION_CATEGORY: Final = "P"
NFKC: Final = "NFKC"
KNOWN_TYPES_SHOWN: Final = 30

CANDIDATE_COLUMNS: Final = (
    "slide_number",
    "slide_hash",
    "evidence_sentence",
    "target_note",
    "reason",
    "confidence",
    "link_method",
    "invalidated",
    "source_path",
    "source_sha256",
    "content_hash",
)
PENDING_FILTER: Final = TableFilter("decision", "eq", "pending")
VALID_FILTER: Final = TableFilter("invalidated", "eq", False)
CANDIDATE_ORDER: Final = (TableSort("confidence", "desc"),)

VAULT_NOT_READY: Final = (
    "The vault is not set up yet. Open Lab Second Brain in the browser first."
)
INDEX_BUILDING: Final = "The vault index is still being built. Try again shortly."
NO_ACTIVE_PROFILE: Final = (
    "No research profile is active, so there is no lineage. "
    "Choose a profile in Lab Second Brain first."
)
QUERY_TIMEOUT: Final = "The query ran past its time limit. Narrow it down."
NOT_UTF8: Final = "The note at '{path}' is not valid UTF-8 text."
NO_NOTE: Final = "No note at '{path}'. Use search_notes to find the path."
UNKNOWN_TYPE: Final = "Unknown type '{type}'. Known types: {known}."
UNREACHABLE: Final = (
    "Lab Second Brain is not reachable at {app_url}. "
    "Start it with: docker compose up -d"
)
NO_STRUCTURED_OUTPUT: Final = "The app returned no structured result for {tool}."
TOOL_ERROR_PREFIX: Final = "Error executing tool {tool}: "
MCP_PATH: Final = "/mcp"


class VaultReadError(Exception):
    """A read the client should be told about; the message is shown as is."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class VaultReadPort(Protocol):
    """One method per MCP tool, with the tool's name and arguments (04 5.1)."""

    async def search_notes(
        self, query: str, type: str | None, limit: int
    ) -> SearchNotesOutput: ...

    async def read_note(
        self, path: str, offset: int, max_chars: int
    ) -> ReadNoteOutput: ...

    async def query_table(
        self,
        type: str | None,
        filters: Sequence[TableFilterInput],
        columns: Sequence[str] | None,
        sort: Sequence[TableSortInput],
        limit: int,
        offset: int,
    ) -> QueryTableOutput: ...

    async def get_lineage(
        self, path: str, direction: Direction, depth: int
    ) -> LineageOutput: ...

    async def list_pending_candidates(
        self, limit: int, offset: int, include_invalidated: bool
    ) -> PendingCandidatesOutput: ...


# --- output size ----------------------------------------------------------------------


def json_chars(output: BaseModel) -> int:
    """Characters of the output as JSON, the measure of ``MAX_OUTPUT_CHARS``."""
    return len(output.model_dump_json())


def fits(output: BaseModel) -> bool:
    return json_chars(output) <= MAX_OUTPUT_CHARS


def largest_fitting(
    low: int, high: int, build: Callable[[int], OutputT]
) -> tuple[OutputT, bool]:
    """``build(n)`` for the largest ``n`` in ``[low, high]`` whose JSON fits.

    Returns the output and whether it fits; when none fits it is ``build(low)``.
    ``build`` must grow with ``n``.
    """
    best = build(high)
    if fits(best) or high <= low:
        return best, fits(best)
    smallest = build(low)
    if not fits(smallest):
        return smallest, False
    while high - low > 1:
        middle = (low + high) // 2
        if fits(build(middle)):
            low = middle
        else:
            high = middle
    return build(low), True


# --- value helpers --------------------------------------------------------------------


def search_terms(query: str) -> list[str]:
    """The 04 3.1 terms: NFKC, lower case, split at spaces and punctuation.

    Terms shorter than two characters are dropped; at most twelve, no repeats.
    """
    text = unicodedata.normalize(NFKC, query).lower()
    spaced = "".join(
        " " if unicodedata.category(char).startswith(PUNCTUATION_CATEGORY) else char
        for char in text
    )
    terms: list[str] = []
    for term in spaced.split():
        if len(term) >= SEARCH_MIN_TERM_CHARS and term not in terms:
            terms.append(term)
        if len(terms) == SEARCH_MAX_TERMS:
            break
    return terms


def plain_snippet(snippet: str) -> str:
    """The index snippet without its highlight marks, at most 300 characters."""
    text = snippet.replace(HIGHLIGHT_START, "").replace(HIGHLIGHT_END, "")
    if len(text) <= SNIPPET_MAX_CHARS:
        return text
    return text[: SNIPPET_MAX_CHARS - len(ELLIPSIS)] + ELLIPSIS


def _text_or_none(value: object) -> str | None:
    if value is None or isinstance(value, list):
        return None
    return value if isinstance(value, str) else str(value)


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _float_or_none(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _generated_by(note: ParsedNote) -> str | None:
    prop = note.get(GENERATED_BY_KEY)
    if prop is None or not isinstance(prop.value, str) or is_empty_value(prop.value):
        return None
    return prop.value


@dataclass(frozen=True)
class _NoteRow:
    """One row of the ``notes`` view."""

    path: str
    name: str
    type: str | None
    title: str | None
    mtime: str


# --- the reader inside the app --------------------------------------------------------


class LocalVaultReader:
    """Reads the vault through the app's index and read services (04 5.1).

    ``indexer_of`` returns the current index (``None`` until the vault is set
    up); ``vault_root`` is the vault folder the index belongs to.
    """

    def __init__(
        self,
        indexer_of: Callable[[], Indexer | None],
        registry: ProfileRegistry,
        vault_root: Path,
    ) -> None:
        self._indexer_of = indexer_of
        self._registry = registry
        self._paths = VaultPathConfig(root=vault_root)

    # --- the port -----------------------------------------------------------------

    async def search_notes(
        self, query: str, type: str | None, limit: int
    ) -> SearchNotesOutput:
        return await self._in_thread(lambda: self._search_notes(query, type, limit))

    async def read_note(self, path: str, offset: int, max_chars: int) -> ReadNoteOutput:
        return await self._in_thread(lambda: self._read_note(path, offset, max_chars))

    async def query_table(
        self,
        type: str | None,
        filters: Sequence[TableFilterInput],
        columns: Sequence[str] | None,
        sort: Sequence[TableSortInput],
        limit: int,
        offset: int,
    ) -> QueryTableOutput:
        query = TableQuery(
            type=type,
            filters=tuple(
                TableFilter(item.field, item.op, item.value) for item in filters
            ),
            columns=tuple(columns) if columns is not None else None,
            sort=tuple(TableSort(item.field, item.direction) for item in sort),
            limit=limit,
            offset=offset,
        )
        return await self._in_thread(lambda: self._query_table(query))

    async def get_lineage(
        self, path: str, direction: Direction, depth: int
    ) -> LineageOutput:
        return await self._in_thread(lambda: self._get_lineage(path, direction, depth))

    async def list_pending_candidates(
        self, limit: int, offset: int, include_invalidated: bool
    ) -> PendingCandidatesOutput:
        filters = (
            (PENDING_FILTER,)
            if include_invalidated
            else (
                PENDING_FILTER,
                VALID_FILTER,
            )
        )
        query = TableQuery(
            type=CANDIDATE_TYPE,
            filters=filters,
            columns=CANDIDATE_COLUMNS,
            sort=CANDIDATE_ORDER,
            limit=limit,
            offset=offset,
        )
        return await self._in_thread(lambda: self._pending_candidates(query))

    # --- shared -------------------------------------------------------------------

    async def _in_thread(self, work: Callable[[], ResultT]) -> ResultT:
        """Run a blocking read off the event loop; map service errors to text."""
        try:
            return await anyio.to_thread.run_sync(work)
        except IndexNotReadyError:
            raise VaultReadError(INDEX_BUILDING) from None
        except NoActiveProfileError:
            raise VaultReadError(NO_ACTIVE_PROFILE) from None
        except TableServiceError as error:
            raise VaultReadError(error.message) from None
        except QueryTimeoutError:
            raise VaultReadError(QUERY_TIMEOUT) from None

    def _indexer(self) -> Indexer:
        indexer = self._indexer_of()
        if indexer is None:
            raise VaultReadError(VAULT_NOT_READY)
        return indexer

    def _check_type(self, indexer: Indexer, note_type: str | None) -> None:
        """A ``type`` must be declared by a profile or appear in the index."""
        if note_type is None or self._registry.entity_for_type(note_type) is not None:
            return
        indexed = [item.type for item in TableService(indexer, self._registry).types()]
        if note_type in indexed:
            return
        known = ", ".join(indexed[:KNOWN_TYPES_SHOWN]) or "none"
        raise VaultReadError(UNKNOWN_TYPE.format(type=note_type, known=known))

    @staticmethod
    def _note_row(indexer: Indexer, path: str) -> _NoteRow:
        """The note at ``path`` in the ``notes`` view, or ``VaultReadError``."""
        with read_views(indexer) as connection:
            row = connection.execute(
                "SELECT path, name, type, title, mtime FROM notes WHERE path = ?",
                (to_nfc(path),),
            ).fetchone()
        if row is None:
            raise VaultReadError(NO_NOTE.format(path=path))
        return _NoteRow(*row)

    def _note_text(self, row: _NoteRow) -> str:
        """The file of an indexed note; the last component is never a symlink."""
        try:
            resolved = resolve_vault_path(row.path, purpose="read", config=self._paths)
            descriptor = os.open(resolved.abs_path, os.O_RDONLY | os.O_NOFOLLOW)
        except (VaultPathError, OSError):
            raise VaultReadError(NO_NOTE.format(path=row.path)) from None
        with open(descriptor, "rb") as handle:
            data = handle.read()
        try:
            return decode_note(data)
        except NoteEncodingError:
            raise VaultReadError(NOT_UTF8.format(path=row.path)) from None

    def _typed(self, text: str) -> ParsedNote:
        """The note read with its entity's declared field types (02 2.2)."""
        note = parse_note(text)
        note_type = note.note_type
        found = self._registry.entity_for_type(note_type) if note_type else None
        if found is None:
            return note
        return note.with_types({field.key: field.type for field in found[1].fields})

    # --- search_notes ---------------------------------------------------------------

    def _search_notes(
        self, query: str, note_type: str | None, limit: int
    ) -> SearchNotesOutput:
        indexer = self._indexer()
        self._check_type(indexer, note_type)
        terms = search_terms(query)
        if not terms:
            return SearchNotesOutput(results=[], total=0)
        types = (note_type,) if note_type is not None else ()
        found = indexer.search(" ".join(terms), mode="any", limit=limit, types=types)
        hits = [self._hit(hit) for hit in found.hits]
        output, _ = largest_fitting(
            0,
            len(hits),
            lambda count: SearchNotesOutput(results=hits[:count], total=found.total),
        )
        return output

    @staticmethod
    def _hit(hit: SearchHit) -> SearchHitOutput:
        return SearchHitOutput(
            path=hit.path,
            name=hit.name,
            type=hit.type,
            title=hit.title or hit.name,
            snippet=plain_snippet(hit.snippet),
            score=hit.score,
            generated_by=hit.generated_by,
        )

    # --- read_note ------------------------------------------------------------------

    def _read_note(self, path: str, offset: int, max_chars: int) -> ReadNoteOutput:
        indexer = self._indexer()
        row = self._note_row(indexer, path)
        note = self._typed(self._note_text(row))
        properties = note.values() if note.fm_state == "ok" else {}
        body = note.body
        chunk = body[offset : offset + max_chars]
        links = indexer.links_of(row.path, limit=LINKS_MAX_ITEMS)
        outlinks = [
            LinkOutput(name=item.name, path=item.path, field=item.field, kind=item.kind)
            for item in links.outlinks
        ]
        backlinks = [
            LinkOutput(name=item.name, path=item.path, field=item.field, kind=item.kind)
            for item in links.backlinks
        ]

        def build(body_chars: int, link_count: int) -> ReadNoteOutput:
            kept_body = chunk[:body_chars]
            end = offset + len(kept_body)
            kept_out = outlinks[:link_count]
            kept_back = backlinks[: max(0, link_count - len(outlinks))]
            return ReadNoteOutput(
                path=row.path,
                name=row.name,
                type=row.type,
                title=row.title or row.name,
                mtime=row.mtime,
                generated_by=_generated_by(note),
                properties=properties,
                body=kept_body,
                body_total_chars=len(body),
                next_offset=end if end < len(body) else None,
                outlinks=kept_out,
                backlinks=kept_back,
                links_truncated=links.truncated
                or len(kept_out) + len(kept_back) < len(outlinks) + len(backlinks),
            )

        return self._fit_note(build, len(chunk), len(outlinks) + len(backlinks))

    @staticmethod
    def _fit_note(
        build: Callable[[int, int], ReadNoteOutput], body_chars: int, link_count: int
    ) -> ReadNoteOutput:
        """Cut the body down to 1,000 characters, then the links, then the body."""
        floor = min(body_chars, READ_MIN_CHARS)
        output, fitted = largest_fitting(
            floor, body_chars, lambda chars: build(chars, link_count)
        )
        if fitted:
            return output
        output, fitted = largest_fitting(
            0, link_count, lambda count: build(floor, count)
        )
        if fitted:
            return output
        output, _ = largest_fitting(0, floor, lambda chars: build(chars, 0))
        return output

    # --- query_table ----------------------------------------------------------------

    def _query_table(self, query: TableQuery) -> QueryTableOutput:
        indexer = self._indexer()
        self._check_type(indexer, query.type)
        result = TableService(indexer, self._registry).query(query)
        return self._table_output(result)

    @staticmethod
    def _table_output(result: TableResult) -> QueryTableOutput:
        columns = [column.key for column in result.columns]
        rows = [
            TableRowOutput(
                path=row.path, name=row.name, type=row.type, values=dict(row.values)
            )
            for row in result.rows
        ]
        output, _ = largest_fitting(
            0,
            len(rows),
            lambda count: QueryTableOutput(
                columns=columns,
                rows=rows[:count],
                total=result.total,
                truncated=result.truncated or count < len(rows),
            ),
        )
        return output

    # --- get_lineage ----------------------------------------------------------------

    def _get_lineage(
        self, path: str, direction: Direction, depth: int
    ) -> LineageOutput:
        indexer = self._indexer()
        row = self._note_row(indexer, path)
        trace = LineageService(indexer, self._registry).trace(
            row.path, direction, depth, max_nodes=LINEAGE_MAX_NODES
        )
        graph = trace.graph
        nodes = [
            LineageNodeOutput(
                path=node.path,
                name=node.name,
                type=node.type,
                title=node.title,
                status=node.status,
            )
            for node in graph.nodes
        ]
        others = [node.path for node in nodes if node.path != row.path]

        def build(count: int) -> LineageOutput:
            kept = {row.path, *others[:count]}
            return LineageOutput(
                root=row.path,
                nodes=[node for node in nodes if node.path in kept],
                edges=[
                    LineageEdgeOutput(
                        source=edge.source, target=edge.target, field=edge.field
                    )
                    for edge in graph.edges
                    if edge.source in kept and edge.target in kept
                ],
                missing=[
                    MissingParentOutput(
                        from_path=item.from_path,
                        field=item.field,
                        target_name=item.target_name,
                    )
                    for item in graph.missing
                    if item.from_path in kept
                ],
                truncated=graph.truncated or count < len(others),
            )

        output, _ = largest_fitting(0, len(others), build)
        return output

    # --- list_pending_candidates ----------------------------------------------------

    def _pending_candidates(self, query: TableQuery) -> PendingCandidatesOutput:
        result = TableService(self._indexer(), self._registry).query(query)
        candidates = [
            CandidateOutput(
                path=row.path,
                slide_number=_int_or_none(row.values.get("slide_number")),
                slide_hash=_text_or_none(row.values.get("slide_hash")),
                evidence_sentence=_text_or_none(row.values.get("evidence_sentence")),
                target_note=_text_or_none(row.values.get("target_note")),
                reason=_text_or_none(row.values.get("reason")),
                confidence=_float_or_none(row.values.get("confidence")),
                link_method=_text_or_none(row.values.get("link_method")),
                invalidated=row.values.get("invalidated") is True,
                source_path=_text_or_none(row.values.get("source_path")),
                source_sha256=_text_or_none(row.values.get("source_sha256")),
                content_hash=_text_or_none(row.values.get("content_hash")),
            )
            for row in result.rows
        ]
        output, _ = largest_fitting(
            0,
            len(candidates),
            lambda count: PendingCandidatesOutput(
                candidates=candidates[:count], total=result.total
            ),
        )
        return output


# --- the stdio proxy ------------------------------------------------------------------

HttpClientFactory = Callable[[], httpx2.AsyncClient]
"""Builds the HTTP client of one call; the reader closes it afterwards."""


def direct_http_client() -> httpx2.AsyncClient:
    """An HTTP client to the local app that never goes through a proxy.

    ``trust_env=False`` ignores ``HTTP(S)_PROXY``, ``ALL_PROXY``, ``NO_PROXY`` and
    the system proxy settings: the app is always on this machine, and a proxy
    would see every query, note path and note body. Timeouts are the SDK's
    defaults (``create_mcp_http_client``); redirects stay off as there, because
    the MCP transport follows same-origin redirects itself.
    """
    return httpx2.AsyncClient(
        timeout=httpx2.Timeout(MCP_DEFAULT_TIMEOUT, read=MCP_DEFAULT_SSE_READ_TIMEOUT),
        trust_env=False,
    )


_UNREACHABLE_ERRORS: Final = (OSError, httpx2.HTTPError, MCPError, ExceptionGroup)


def _error_text(tool: str, result: CallToolResult) -> str:
    """The app's error message without the SDK's ``Error executing tool`` prefix."""
    text = "".join(
        block.text for block in result.content if isinstance(block, TextContent)
    )
    return text.removeprefix(TOOL_ERROR_PREFIX.format(tool=tool))


class RemoteVaultReader:
    """Calls the tools of a running app's ``/mcp`` (04 5.4, D-20).

    One MCP client per call, so a restarted app is picked up. The result is
    checked against the same output model the local reader returns. Without a
    ``http_client_factory`` every call uses ``direct_http_client()``, so no proxy
    from the environment or the system settings ever sees the calls.
    """

    def __init__(
        self, app_url: str, *, http_client_factory: HttpClientFactory | None = None
    ) -> None:
        self._app_url = app_url.rstrip("/")
        self._http_client_factory = http_client_factory or direct_http_client

    async def search_notes(
        self, query: str, type: str | None, limit: int
    ) -> SearchNotesOutput:
        arguments = {"query": query, "type": type, "limit": limit}
        return await self._call("search_notes", arguments, SearchNotesOutput)

    async def read_note(self, path: str, offset: int, max_chars: int) -> ReadNoteOutput:
        arguments = {"path": path, "offset": offset, "max_chars": max_chars}
        return await self._call("read_note", arguments, ReadNoteOutput)

    async def query_table(
        self,
        type: str | None,
        filters: Sequence[TableFilterInput],
        columns: Sequence[str] | None,
        sort: Sequence[TableSortInput],
        limit: int,
        offset: int,
    ) -> QueryTableOutput:
        arguments = {
            "type": type,
            "filters": [item.model_dump() for item in filters],
            "columns": list(columns) if columns is not None else None,
            "sort": [item.model_dump() for item in sort],
            "limit": limit,
            "offset": offset,
        }
        return await self._call("query_table", arguments, QueryTableOutput)

    async def get_lineage(
        self, path: str, direction: Direction, depth: int
    ) -> LineageOutput:
        arguments = {"path": path, "direction": direction, "depth": depth}
        return await self._call("get_lineage", arguments, LineageOutput)

    async def list_pending_candidates(
        self, limit: int, offset: int, include_invalidated: bool
    ) -> PendingCandidatesOutput:
        arguments = {
            "limit": limit,
            "offset": offset,
            "include_invalidated": include_invalidated,
        }
        return await self._call(
            "list_pending_candidates", arguments, PendingCandidatesOutput
        )

    async def _call(
        self, tool: str, arguments: dict[str, object], output: type[OutputT]
    ) -> OutputT:
        try:
            async with self._client() as client:
                result = await client.call_tool(tool, arguments)
        except _UNREACHABLE_ERRORS:
            raise VaultReadError(UNREACHABLE.format(app_url=self._app_url)) from None
        if result.is_error:
            raise VaultReadError(_error_text(tool, result))
        if result.structured_content is None:
            raise VaultReadError(NO_STRUCTURED_OUTPUT.format(tool=tool))
        try:
            return output.model_validate(result.structured_content)
        except ValidationError:
            raise VaultReadError(NO_STRUCTURED_OUTPUT.format(tool=tool)) from None

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[Client]:
        async with AsyncExitStack() as stack:
            http_client = await stack.enter_async_context(self._http_client_factory())
            transport = streamable_http_client(
                f"{self._app_url}{MCP_PATH}", http_client=http_client
            )
            yield await stack.enter_async_context(Client(transport))
