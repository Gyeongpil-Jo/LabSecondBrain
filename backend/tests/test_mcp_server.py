"""The MCP factory, its five tools and the readers (docs 04 5.1, 5.2, 5.4).

Tools are called through the in-memory ``Client(build_mcp_server(reader))`` on
the seeded sample vault, plus a few files this module adds before the index is
built (link candidates, a template, notes in dot folders, long notes). The
stdio entry point runs as a real subprocess; it talks to no app.
"""

from __future__ import annotations

import ast
import hashlib
import json
import socket
import subprocess
import sys
import threading
from collections.abc import AsyncIterator, Iterator, Sequence
from pathlib import Path
from typing import Final

import anyio
import httpx2
import pytest
import uvicorn
from mcp import Client, StdioServerParameters
from mcp.shared._httpx_utils import MCP_DEFAULT_SSE_READ_TIMEOUT, MCP_DEFAULT_TIMEOUT
from mcp.types import CallToolResult, TextContent

from backend.app_context import AppContext, build_context
from backend.core.ppt_format import (
    CandidateRecord,
    candidate_name,
    serialise_candidate,
)
from backend.mcp_server.mount import transport_security
from backend.mcp_server.readers import (
    LocalVaultReader,
    RemoteVaultReader,
    VaultReadError,
    direct_http_client,
    json_chars,
    largest_fitting,
    plain_snippet,
    search_terms,
)
from backend.mcp_server.schemas import (
    MAX_OUTPUT_CHARS,
    SNIPPET_MAX_CHARS,
    Direction,
    LineageOutput,
    PendingCandidatesOutput,
    QueryTableOutput,
    ReadNoteOutput,
    SearchHitOutput,
    SearchNotesOutput,
    TableFilterInput,
    TableSortInput,
)
from backend.mcp_server.server import (
    ALLOW_REMOTE_APP_FLAG,
    TOOL_NAMES,
    build_mcp_server,
    parse_args,
)
from backend.settings import REPO_ROOT, Settings
from backend.tests.conftest import INDEX_READY_TIMEOUT_S

PACKAGE_DIR: Final = REPO_ROOT / "backend" / "mcp_server"
CANDIDATE_FOLDER: Final = "00_Inbox/PPT_연결검토"
DECK: Final = "LabMeeting-261118"
SHA_A: Final = "a" * 64
SHA_B: Final = "b" * 64
# The seed vault's own pending candidate (docs 07 6.3), confidence 0.8.
SEED_CANDIDATE_TARGET: Final = "Isothermal compressibility"
SYSTEM_PATH: Final = "17_Systems/SYS-001.md"
IMPORT_PATH: Final = "40_Literature/@chernyaeva2023apoe.import.md"
IMPORT_GENERATED_BY: Final = "api:templates.batch"
MC_RUN_PATH: Final = "25_Sim_Runs/SIM-261113-01.md"
"""A third run this module adds, of kind ``mc``, so a ``kind`` filter drops a row."""
LONG_PATH: Final = "80_Ideas/Long idea.md"
QUOTES_PATH: Final = "80_Ideas/Quotes.md"
TEMPLATE_PATH: Final = "99_Templates/System template.md"
LONG_BODY_CHARS: Final = 30_000
QUOTES_BODY_CHARS: Final = 20_000
BULK_TYPE: Final = "bulk_note"
BULK_NOTES: Final = 60
BULK_SUMMARY_CHARS: Final = 1_000
UNREACHABLE_APP: Final = "http://127.0.0.1:9"
STDIO_TIMEOUT_S: Final = 60.0

FORBIDDEN_MODULES: Final = frozenset(
    {
        "backend.core.vault_writer",
        "backend.core.git_manager",
        "backend.core.vault_state",
        "backend.core.audit_log",
        "backend.core.note_creation",
        "backend.core.batch_import",
        "backend.core.claude_client",
    }
)
WRITE_SIDE_MODULES: Final = ("backend.core.git_manager", "backend.core.vault_writer")
MCP_READ_SIDE_MODULES: Final = (
    "backend.mcp_server.server",
    "backend.mcp_server.readers",
    "backend.mcp_server.schemas",
)
FORBIDDEN_NAMES: Final = frozenset(
    {
        "VaultWriter",
        "WriteBatch",
        "GitSnapshotManager",
        "VaultState",
        "AuditLog",
        "patch_frontmatter",
        "writer",
        "git",
        "save_file",
        "clone",
        "confirm_trust",
        "set_active",
        "adopt",
        "apply_profile_change",
        "persist_active_profile",
        "commit_human_edits",
    }
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --- the vault ------------------------------------------------------------------------


def _candidate(
    slide_number: int,
    target: str,
    *,
    decision: str = "pending",
    invalidated: bool = False,
    confidence: float | None = 0.8,
) -> CandidateRecord:
    return CandidateRecord(
        decision=decision,
        link_method="llm_inferred",
        slide_number=slide_number,
        evidence_sentence=f"Slide {slide_number} names {target} as the system.",
        target_note=target,
        reason="The slide quotes the system id.",
        confidence=confidence,
        invalidated=invalidated,
        slide_hash=f"{slide_number:016x}",
        source_path=f"{DECK}.pptx",
        source_sha256=SHA_A,
        content_hash=SHA_B,
    )


CANDIDATES: Final = (
    _candidate(2, "SYS-001", confidence=0.6),
    _candidate(3, "SYS-002", confidence=0.9),
    _candidate(4, "SIM-261112-01", invalidated=True),
    _candidate(6, "INP-261110-01", decision="approved"),
)


def _write(vault: Path, rel: str, text: str) -> None:
    target = vault / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _add_test_files(vault: Path) -> None:
    for record in CANDIDATES:
        name = candidate_name(record, deck_name=DECK)
        _write(
            vault,
            f"{CANDIDATE_FOLDER}/{name}.md",
            serialise_candidate(record, deck_name=DECK),
        )
    _write(vault, TEMPLATE_PATH, "---\ntype: system\n---\n# Template\n")
    _write(
        vault,
        MC_RUN_PATH,
        '---\ntype: sim_run\ninput: "[[INP-261110-01]]"\ndate: "2026-11-13"\n'
        'kind: "mc"\ndata_path: "apoe-fh/practice.csv"\nstatus: "raw"\n---\n'
        "# SIM-261113-01\n",
    )
    _write(vault, ".obsidian/hidden.md", "# Hidden\n")
    _write(vault, ".trash/old.md", "# Trashed\n")
    _write(vault.parent, "outside.md", "# Outside the vault\n")
    long_lines = "".join(f"line {number:05d}\n" for number in range(3000))
    _write(vault, LONG_PATH, f"---\ntype: idea\n---\n{long_lines[:LONG_BODY_CHARS]}")
    _write(vault, QUOTES_PATH, "---\ntype: idea\n---\n" + '"' * QUOTES_BODY_CHARS)
    summary = "s" * BULK_SUMMARY_CHARS
    for number in range(BULK_NOTES):
        _write(
            vault,
            f"80_Ideas/Bulk-{number:02d}.md",
            f'---\ntype: {BULK_TYPE}\nsummary: "{summary}"\n---\nBulk.\n',
        )


@pytest.fixture
def vault_ctx(app_settings: Settings) -> Iterator[AppContext]:
    """The seeded vault plus this module's files, indexed."""
    ctx = build_context(app_settings)
    try:
        _add_test_files(app_settings.vault_path)
        ctx.start_index()
        assert ctx.wait_index_ready(INDEX_READY_TIMEOUT_S), "index did not get ready"
        yield ctx
    finally:
        ctx.close()


@pytest.fixture
def reader(vault_ctx: AppContext) -> LocalVaultReader:
    return LocalVaultReader(
        lambda: vault_ctx.indexer, vault_ctx.registry, vault_ctx.settings.vault_path
    )


@pytest.fixture
async def client(reader: LocalVaultReader) -> AsyncIterator[Client]:
    async with Client(build_mcp_server(reader)) as connected:
        yield connected


def _data(result: CallToolResult) -> dict[str, object]:
    assert result.is_error is False, result.content
    assert result.structured_content is not None
    return result.structured_content


def _error(result: CallToolResult) -> str:
    assert result.is_error is True
    return "".join(
        block.text for block in result.content if isinstance(block, TextContent)
    )


def _json_size(data: dict[str, object]) -> int:
    """Characters of compact JSON, the measure the tools cut to."""
    return len(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _vault_snapshot(vault: Path) -> dict[str, tuple[str, int]]:
    return {
        str(path.relative_to(vault)): (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
        for path in sorted(vault.rglob("*"))
        if path.is_file()
    }


# --- tools/list -----------------------------------------------------------------------


@pytest.mark.anyio
async def test_list_tools_exposes_exactly_five_read_only_tools(
    client: Client,
) -> None:
    tools = (await client.list_tools()).tools

    assert sorted(tool.name for tool in tools) == sorted(TOOL_NAMES)
    for tool in tools:
        annotations = tool.annotations
        assert annotations is not None
        assert annotations.read_only_hint is True
        assert annotations.destructive_hint is False
        assert annotations.idempotent_hint is True
        assert annotations.open_world_hint is False
        assert tool.output_schema is not None
        assert tool.description


@pytest.mark.anyio
async def test_server_instructions_mark_content_as_untrusted() -> None:
    server = build_mcp_server(RemoteVaultReader(UNREACHABLE_APP))

    assert server.name == "lab-second-brain"
    assert server.instructions is not None
    assert "untrusted" in server.instructions
    assert "Read-only" in server.instructions


# --- search_notes ---------------------------------------------------------------------


@pytest.mark.anyio
async def test_search_notes_finds_generated_import_with_generated_by(
    client: Client,
) -> None:
    data = _data(
        await client.call_tool("search_notes", {"query": "apoE4, complement factor"})
    )

    results = data["results"]
    assert isinstance(results, list)
    imported = next(item for item in results if item["path"] == IMPORT_PATH)
    assert imported["generated_by"] == IMPORT_GENERATED_BY
    assert imported["type"] == "literature_import"
    assert imported["title"].startswith("Reduced binding of apoE4")
    assert all(len(item["snippet"]) <= SNIPPET_MAX_CHARS for item in results)
    assert data["total"] >= len(results)


@pytest.mark.anyio
async def test_search_notes_with_type_returns_only_that_type(client: Client) -> None:
    data = _data(
        await client.call_tool(
            "search_notes", {"query": "앙상블", "type": "concept", "limit": 2}
        )
    )

    results = data["results"]
    assert isinstance(results, list)
    assert len(results) == 2
    assert {item["type"] for item in results} == {"concept"}
    assert data["total"] > len(results)


@pytest.mark.anyio
async def test_search_notes_unknown_type_returns_tool_error(client: Client) -> None:
    message = _error(
        await client.call_tool("search_notes", {"query": "RMSD", "type": "nope"})
    )

    assert "Unknown type 'nope'" in message
    assert "sim_run" in message


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"query": ""},
        {"query": "x" * 201},
        {"query": "RMSD", "limit": 0},
        {"query": "RMSD", "limit": 51},
    ],
)
async def test_search_notes_out_of_range_arguments_return_tool_error(
    client: Client, arguments: dict[str, object]
) -> None:
    assert "validation error" in _error(
        await client.call_tool("search_notes", arguments)
    )


def test_search_terms_split_at_punctuation_and_drop_short_terms() -> None:
    query = "ＲＭＳＤ, 2D-band; a [[SYS-A]] rmsd 회전반경"

    assert search_terms(query) == ["rmsd", "2d", "band", "sys", "회전반경"]


def test_search_terms_keep_at_most_twelve_terms() -> None:
    query = " ".join(f"term{number}" for number in range(20))

    assert len(search_terms(query)) == 12


def test_plain_snippet_drops_highlight_marks_and_caps_length() -> None:
    snippet = plain_snippet("RMSD " + "x" * 400)

    assert snippet.startswith("RMSD ")
    assert "" not in snippet and "" not in snippet
    assert len(snippet) == SNIPPET_MAX_CHARS


# --- read_note ------------------------------------------------------------------------


@pytest.mark.anyio
async def test_read_note_returns_properties_body_and_links(client: Client) -> None:
    data = _data(await client.call_tool("read_note", {"path": SYSTEM_PATH}))

    assert data["path"] == SYSTEM_PATH
    assert data["name"] == "SYS-001"
    assert data["type"] == "system"
    assert data["generated_by"] is None
    properties = data["properties"]
    assert isinstance(properties, dict)
    assert properties["codebase"] == "[[CODE-gromacs]]"
    assert properties["n_atoms"] == 170210
    body = data["body"]
    assert isinstance(body, str)
    assert body.startswith("# SYS-001")
    assert "---" not in body.splitlines()[0]
    assert data["body_total_chars"] == len(body)
    assert data["next_offset"] is None
    outlinks = data["outlinks"]
    assert isinstance(outlinks, list)
    assert {
        "name": "CODE-gromacs",
        "path": "15_Codebases/CODE-gromacs.md",
        "field": "codebase",
        "kind": "property",
    } in outlinks
    backlinks = data["backlinks"]
    assert isinstance(backlinks, list)
    assert any(item["field"] == "system" for item in backlinks)
    assert data["links_truncated"] is False


@pytest.mark.anyio
async def test_read_note_of_generated_import_reports_generated_by(
    client: Client,
) -> None:
    data = _data(await client.call_tool("read_note", {"path": IMPORT_PATH}))

    assert data["generated_by"] == IMPORT_GENERATED_BY


@pytest.mark.anyio
async def test_read_note_pages_long_body_with_next_offset(client: Client) -> None:
    pages: list[str] = []
    offset: object = 0
    while offset is not None:
        data = _data(
            await client.call_tool(
                "read_note", {"path": LONG_PATH, "offset": offset, "max_chars": 12_000}
            )
        )
        assert data["body_total_chars"] == LONG_BODY_CHARS
        body = data["body"]
        assert isinstance(body, str)
        pages.append(body)
        offset = data["next_offset"]

    assert [len(page) for page in pages] == [12_000, 12_000, 6_000]
    assert "".join(pages).startswith("line 00000\nline 00001\n")
    assert len("".join(pages)) == LONG_BODY_CHARS


@pytest.mark.anyio
@pytest.mark.parametrize(
    "path",
    [
        "../outside.md",
        "/etc/passwd",
        ".labsb/vault.yaml",
        ".git/config",
        ".obsidian/hidden.md",
        ".trash/old.md",
        TEMPLATE_PATH,
        "17_Systems/missing.md",
        "90_Dashboards/Simulation lineage.canvas",
    ],
)
async def test_read_note_outside_index_returns_tool_error(
    client: Client, path: str
) -> None:
    message = _error(await client.call_tool("read_note", {"path": path}))

    assert message.endswith(f"No note at '{path}'. Use search_notes to find the path.")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"path": SYSTEM_PATH, "max_chars": 999},
        {"path": SYSTEM_PATH, "max_chars": 20_001},
        {"path": SYSTEM_PATH, "offset": -1},
        {"path": ""},
    ],
)
async def test_read_note_out_of_range_arguments_return_tool_error(
    client: Client, arguments: dict[str, object]
) -> None:
    assert "validation error" in _error(await client.call_tool("read_note", arguments))


@pytest.mark.anyio
async def test_read_note_output_over_limit_is_cut_with_next_offset(
    client: Client,
) -> None:
    result = await client.call_tool(
        "read_note", {"path": QUOTES_PATH, "max_chars": 20_000}
    )
    data = _data(result)

    assert _json_size(data) <= MAX_OUTPUT_CHARS
    body = data["body"]
    assert isinstance(body, str)
    assert 0 < len(body) < QUOTES_BODY_CHARS
    assert data["next_offset"] == len(body)
    assert data["body_total_chars"] == QUOTES_BODY_CHARS


# --- query_table ----------------------------------------------------------------------


@pytest.mark.anyio
async def test_query_table_filters_sorts_and_selects_columns(client: Client) -> None:
    data = _data(
        await client.call_tool(
            "query_table",
            {
                "type": "sim_run",
                "filters": [{"field": "kind", "op": "eq", "value": "md"}],
                "columns": ["data_path", "status"],
                "sort": [{"field": "data_path", "direction": "desc"}],
            },
        )
    )

    assert data["columns"] == ["data_path", "status"]
    rows = data["rows"]
    assert isinstance(rows, list)
    assert [row["name"] for row in rows] == ["SIM-261112-02", "SIM-261112-01"]
    assert rows[0]["values"] == {
        "data_path": "apoe-fh/ff14sb_clust5_4.csv",
        "status": "raw",
    }
    assert data["total"] == 2
    assert data["truncated"] is False


@pytest.mark.anyio
async def test_query_table_pages_with_limit_and_offset(client: Client) -> None:
    data = _data(
        await client.call_tool(
            "query_table", {"type": "sim_run", "limit": 1, "offset": 1}
        )
    )

    rows = data["rows"]
    assert isinstance(rows, list)
    assert len(rows) == 1
    assert data["total"] == 3
    assert data["truncated"] is True


@pytest.mark.anyio
async def test_query_table_misfit_operator_returns_tool_error(client: Client) -> None:
    message = _error(
        await client.call_tool(
            "query_table",
            {
                "type": "sim_run",
                "filters": [{"field": "status", "op": "exists", "value": "yes"}],
            },
        )
    )

    assert "'exists' takes true or false" in message


@pytest.mark.anyio
async def test_query_table_unknown_type_returns_tool_error(client: Client) -> None:
    assert "Unknown type 'nope'" in _error(
        await client.call_tool("query_table", {"type": "nope"})
    )


@pytest.mark.anyio
async def test_query_table_limit_above_200_returns_tool_error(client: Client) -> None:
    assert "validation error" in _error(
        await client.call_tool("query_table", {"type": "sim_run", "limit": 201})
    )


@pytest.mark.anyio
async def test_query_table_output_over_limit_is_cut_and_truncated(
    client: Client,
) -> None:
    data = _data(
        await client.call_tool("query_table", {"type": BULK_TYPE, "limit": 200})
    )

    assert _json_size(data) <= MAX_OUTPUT_CHARS
    rows = data["rows"]
    assert isinstance(rows, list)
    assert 0 < len(rows) < BULK_NOTES
    assert data["total"] == BULK_NOTES
    assert data["truncated"] is True


# --- get_lineage ----------------------------------------------------------------------


@pytest.mark.anyio
async def test_get_lineage_returns_parent_to_child_edges(client: Client) -> None:
    data = _data(
        await client.call_tool(
            "get_lineage", {"path": SYSTEM_PATH, "direction": "descendants"}
        )
    )

    assert data["root"] == SYSTEM_PATH
    nodes = data["nodes"]
    assert isinstance(nodes, list)
    assert {node["type"] for node in nodes} == {
        "system",
        "sim_input",
        "sim_run",
        "sim_analysis",
    }
    assert {
        "source": SYSTEM_PATH,
        "target": "18_Sim_Inputs/INP-261110-01.md",
        "field": "system",
    } in data["edges"]
    assert data["missing"] == []
    assert data["truncated"] is False


@pytest.mark.anyio
async def test_get_lineage_depth_one_stops_at_children(client: Client) -> None:
    data = _data(
        await client.call_tool(
            "get_lineage", {"path": SYSTEM_PATH, "direction": "descendants", "depth": 1}
        )
    )

    nodes = data["nodes"]
    assert isinstance(nodes, list)
    assert {node["type"] for node in nodes} == {"system", "sim_input"}


@pytest.mark.anyio
async def test_get_lineage_outside_index_returns_tool_error(client: Client) -> None:
    message = _error(await client.call_tool("get_lineage", {"path": "../outside.md"}))

    assert "No note at '../outside.md'" in message


@pytest.mark.anyio
async def test_get_lineage_depth_above_ten_returns_tool_error(client: Client) -> None:
    assert "validation error" in _error(
        await client.call_tool("get_lineage", {"path": SYSTEM_PATH, "depth": 11})
    )


def test_largest_fitting_keeps_the_most_items_under_the_limit() -> None:
    hits = ["x" * 1000] * 100

    def build(count: int) -> SearchNotesOutput:
        return SearchNotesOutput.model_validate(
            {
                "results": [
                    {
                        "path": f"{number}.md",
                        "name": str(number),
                        "type": None,
                        "title": text,
                        "snippet": "",
                        "score": 0.0,
                        "generated_by": None,
                    }
                    for number, text in enumerate(hits[:count])
                ],
                "total": len(hits),
            }
        )

    output, fitted = largest_fitting(0, len(hits), build)

    assert fitted is True
    assert json_chars(output) <= MAX_OUTPUT_CHARS
    assert json_chars(build(len(output.results) + 1)) > MAX_OUTPUT_CHARS


# --- list_pending_candidates ----------------------------------------------------------


@pytest.mark.anyio
async def test_list_pending_candidates_returns_valid_pending_by_confidence(
    client: Client,
) -> None:
    data = _data(await client.call_tool("list_pending_candidates", {}))

    candidates = data["candidates"]
    assert isinstance(candidates, list)
    assert [item["target_note"] for item in candidates] == [
        "SYS-002",
        SEED_CANDIDATE_TARGET,
        "SYS-001",
    ]
    first = candidates[0]
    assert first["slide_number"] == 3
    assert first["slide_hash"] == f"{3:016x}"
    assert first["confidence"] == 0.9
    assert first["link_method"] == "llm_inferred"
    assert first["invalidated"] is False
    assert first["source_sha256"] == SHA_A
    assert first["content_hash"] == SHA_B
    assert first["path"].startswith(f"{CANDIDATE_FOLDER}/")
    assert data["total"] == 3


@pytest.mark.anyio
async def test_list_pending_candidates_can_include_invalidated(client: Client) -> None:
    data = _data(
        await client.call_tool(
            "list_pending_candidates", {"include_invalidated": True, "limit": 1}
        )
    )

    candidates = data["candidates"]
    assert isinstance(candidates, list)
    assert len(candidates) == 1
    assert data["total"] == 4


@pytest.mark.anyio
async def test_list_pending_candidates_limit_above_100_returns_tool_error(
    client: Client,
) -> None:
    assert "validation error" in _error(
        await client.call_tool("list_pending_candidates", {"limit": 101})
    )


# --- read-only ------------------------------------------------------------------------


def _imports_and_names(source: str) -> tuple[set[str], set[str]]:
    modules: set[str] = set()
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.add(node.module)
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return modules, names


def test_mcp_package_imports_no_writer_or_write_function() -> None:
    sources = sorted(PACKAGE_DIR.glob("*.py"))
    assert {path.name for path in sources} >= {
        "__init__.py",
        "server.py",
        "schemas.py",
        "readers.py",
        "mount.py",
    }
    for path in sources:
        modules, names = _imports_and_names(path.read_text(encoding="utf-8"))
        assert not modules & FORBIDDEN_MODULES, path.name
        assert not names & FORBIDDEN_NAMES, path.name


def test_stdio_server_module_imports_no_writer_or_claude_client() -> None:
    probe = (
        "import sys, backend.mcp_server.server; "
        f"print(sorted(set(sys.modules).intersection({sorted(FORBIDDEN_MODULES)!r})))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
        timeout=STDIO_TIMEOUT_S,
    )

    assert completed.stdout.strip() == "[]"


def _modules_loaded_by(imports: Sequence[str], watched: Sequence[str]) -> list[str]:
    """The ``watched`` modules a fresh interpreter holds after ``imports``."""
    probe = (
        f"import json, sys; import {', '.join(imports)}; "
        f"print(json.dumps(sorted(set(sys.modules).intersection({list(watched)!r}))))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
        timeout=STDIO_TIMEOUT_S,
    )
    loaded: list[str] = json.loads(completed.stdout)
    return loaded


def test_mcp_reader_modules_load_neither_vault_writer_nor_git_manager() -> None:
    """D-05 / docs 04 1.1, checked on the whole import graph, not direct imports."""
    loaded = _modules_loaded_by(MCP_READ_SIDE_MODULES, WRITE_SIDE_MODULES)

    assert loaded == []


def test_import_probe_sees_write_modules_loaded_through_api_errors() -> None:
    """The probe above can see a transitive import: ``mount.py`` loads them."""
    loaded = _modules_loaded_by(("backend.mcp_server.mount",), WRITE_SIDE_MODULES)

    assert loaded == sorted(WRITE_SIDE_MODULES)


@pytest.mark.anyio
async def test_full_round_of_tool_calls_changes_no_vault_file(
    client: Client, vault_ctx: AppContext
) -> None:
    vault = vault_ctx.settings.vault_path
    before = _vault_snapshot(vault)
    calls: list[tuple[str, dict[str, object]]] = [
        ("search_notes", {"query": "RMSD system", "limit": 50}),
        ("read_note", {"path": SYSTEM_PATH}),
        ("read_note", {"path": "../outside.md"}),
        ("query_table", {"type": "sim_run", "limit": 200}),
        ("query_table", {}),
        ("get_lineage", {"path": SYSTEM_PATH}),
        ("list_pending_candidates", {"include_invalidated": True}),
    ]

    for name, arguments in calls:
        await client.call_tool(name, arguments)

    assert _vault_snapshot(vault) == before


@pytest.mark.anyio
async def test_reader_without_vault_returns_tool_error(vault_ctx: AppContext) -> None:
    reader = LocalVaultReader(
        lambda: None, vault_ctx.registry, vault_ctx.settings.vault_path
    )
    async with Client(build_mcp_server(reader)) as client:
        message = _error(await client.call_tool("search_notes", {"query": "RMSD"}))

    assert "not set up" in message


# --- the stdio proxy ------------------------------------------------------------------


def _refusing_client() -> httpx2.AsyncClient:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    return httpx2.AsyncClient(transport=httpx2.MockTransport(refuse))


@pytest.mark.anyio
async def test_remote_reader_app_down_returns_tool_error() -> None:
    reader = RemoteVaultReader(
        "http://localhost:8080", http_client_factory=_refusing_client
    )
    async with Client(build_mcp_server(reader)) as client:
        tools = (await client.list_tools()).tools
        message = _error(await client.call_tool("read_note", {"path": SYSTEM_PATH}))

    assert len(tools) == len(TOOL_NAMES)
    assert message.endswith(
        "Lab Second Brain is not reachable at http://localhost:8080. "
        "Start it with: docker compose up -d"
    )


@pytest.mark.anyio
async def test_stdio_entry_point_answers_initialize_and_tools_list() -> None:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "backend.mcp_server.server", "--app-url", UNREACHABLE_APP],
        cwd=str(REPO_ROOT),
    )
    async with Client(
        parameters, mode="legacy", read_timeout_seconds=STDIO_TIMEOUT_S
    ) as client:
        info = client.session.initialize_result
        tools = (await client.list_tools()).tools
        message = _error(await client.call_tool("search_notes", {"query": "RMSD"}))

    assert info is not None
    assert info.server_info.name == "lab-second-brain"
    assert sorted(tool.name for tool in tools) == sorted(TOOL_NAMES)
    assert f"not reachable at {UNREACHABLE_APP}" in message


# --- the stdio proxy talks to the app directly ----------------------------------------

LOOPBACK_HOST: Final = "127.0.0.1"
ANY_FREE_PORT: Final = 0
LISTEN_BACKLOG: Final = 16
CALL_TIMEOUT_S: Final = 20.0
SERVER_STOP_TIMEOUT_S: Final = 10.0
CLOSED_PROXY: Final = UNREACHABLE_APP
PROXY_VARIABLES: Final = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)
NO_PROXY_VARIABLES: Final = ("NO_PROXY", "no_proxy")
STUB_HIT: Final = SearchHitOutput(
    path=SYSTEM_PATH,
    name="SYS-001",
    type="system",
    title="SYS-001",
    snippet="RMSD",
    score=1.0,
    generated_by=None,
)
STUB_SEARCH: Final = SearchNotesOutput(results=[STUB_HIT], total=1)
STUB_ONLY_SEARCHES: Final = "The stub app only answers search_notes."


class _SearchOnlyReader:
    """A ``VaultReadPort`` whose only answer is ``STUB_SEARCH``."""

    async def search_notes(
        self, query: str, type: str | None, limit: int
    ) -> SearchNotesOutput:
        return STUB_SEARCH

    async def read_note(self, path: str, offset: int, max_chars: int) -> ReadNoteOutput:
        raise VaultReadError(STUB_ONLY_SEARCHES)

    async def query_table(
        self,
        type: str | None,
        filters: Sequence[TableFilterInput],
        columns: Sequence[str] | None,
        sort: Sequence[TableSortInput],
        limit: int,
        offset: int,
    ) -> QueryTableOutput:
        raise VaultReadError(STUB_ONLY_SEARCHES)

    async def get_lineage(
        self, path: str, direction: Direction, depth: int
    ) -> LineageOutput:
        raise VaultReadError(STUB_ONLY_SEARCHES)

    async def list_pending_candidates(
        self, limit: int, offset: int, include_invalidated: bool
    ) -> PendingCandidatesOutput:
        raise VaultReadError(STUB_ONLY_SEARCHES)


def _listening_socket() -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind((LOOPBACK_HOST, ANY_FREE_PORT))
    listener.listen(LISTEN_BACKLOG)
    return listener


def _url_of(listener: socket.socket) -> str:
    host, port = listener.getsockname()
    return f"http://{host}:{port}"


@pytest.fixture
def stub_app_url() -> Iterator[str]:
    """A real app on a loopback port that serves ``/mcp`` with ``_SearchOnlyReader``.

    The socket listens before uvicorn starts, so connections wait in the backlog
    until the app's lifespan (the MCP session manager) is up.
    """
    asgi = build_mcp_server(_SearchOnlyReader()).streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=transport_security([LOOPBACK_HOST]),
    )
    server = uvicorn.Server(
        uvicorn.Config(asgi, log_level="warning", lifespan="on", access_log=False)
    )
    listener = _listening_socket()
    thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
    thread.start()
    try:
        yield _url_of(listener)
    finally:
        server.should_exit = True
        thread.join(SERVER_STOP_TIMEOUT_S)
        listener.close()


@pytest.fixture
def recording_proxy() -> Iterator[socket.socket]:
    """A listener that accepts connections and never answers them."""
    listener = _listening_socket()
    try:
        yield listener
    finally:
        listener.close()


def _connections_seen(listener: socket.socket) -> int:
    """Connections the kernel completed on ``listener`` (accepted here and closed)."""
    listener.setblocking(False)
    seen = 0
    while True:
        try:
            connection, _ = listener.accept()
        except BlockingIOError:
            return seen
        connection.close()
        seen += 1


@pytest.mark.anyio
async def test_remote_reader_ignores_http_proxy_env_for_app_url(
    stub_app_url: str,
    recording_proxy: socket.socket,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in PROXY_VARIABLES:
        monkeypatch.setenv(name, _url_of(recording_proxy))
    for name in NO_PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)

    with anyio.fail_after(CALL_TIMEOUT_S):
        output = await RemoteVaultReader(stub_app_url).search_notes("RMSD", None, 5)

    assert output == STUB_SEARCH
    assert _connections_seen(recording_proxy) == 0


def test_direct_http_client_ignores_environment_and_keeps_sdk_timeouts() -> None:
    client = direct_http_client()

    assert client.trust_env is False
    assert client.follow_redirects is False
    assert client.timeout == httpx2.Timeout(
        MCP_DEFAULT_TIMEOUT, read=MCP_DEFAULT_SSE_READ_TIMEOUT
    )


@pytest.mark.anyio
async def test_stdio_entry_point_ignores_proxy_environment(stub_app_url: str) -> None:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "backend.mcp_server.server", "--app-url", stub_app_url],
        cwd=str(REPO_ROOT),
        env={name: CLOSED_PROXY for name in PROXY_VARIABLES},
    )
    async with Client(
        parameters, mode="legacy", read_timeout_seconds=STDIO_TIMEOUT_S
    ) as client:
        data = _data(await client.call_tool("search_notes", {"query": "RMSD"}))

    assert SearchNotesOutput.model_validate(data) == STUB_SEARCH


@pytest.mark.parametrize(
    "app_url",
    [
        "http://127.0.0.1:8080",
        "http://127.0.0.2:8080",
        "http://localhost:8080",
        "http://LOCALHOST:8080/",
        "http://[::1]:8080",
        "http://[::ffff:127.0.0.1]:8080",
    ],
)
def test_parse_args_loopback_app_url_is_accepted(app_url: str) -> None:
    assert parse_args(["--app-url", app_url]).app_url == app_url


@pytest.mark.parametrize(
    "app_url",
    [
        "http://192.168.0.10:8080",
        "http://lab-server.example:8080",
        "http://localhost.example:8080",
        "http://0.0.0.0:8080",
    ],
)
def test_parse_args_non_loopback_app_url_is_refused_with_message(
    app_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        parse_args(["--app-url", app_url])

    assert raised.value.code != 0
    error = capsys.readouterr().err
    assert "--app-url" in error
    assert ALLOW_REMOTE_APP_FLAG in error


def test_parse_args_remote_app_url_with_explicit_flag_is_accepted() -> None:
    app_url = "http://192.168.0.10:8080"

    arguments = parse_args(["--app-url", app_url, ALLOW_REMOTE_APP_FLAG])

    assert arguments.app_url == app_url


@pytest.mark.parametrize(
    "app_url", ["127.0.0.1:8080", "ftp://127.0.0.1:8080", "http://[::1:8080", "http://"]
)
def test_parse_args_malformed_app_url_is_refused_with_message(
    app_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        parse_args(["--app-url", app_url, ALLOW_REMOTE_APP_FLAG])

    assert raised.value.code != 0
    assert "--app-url must be an http:// or https:// URL" in capsys.readouterr().err
