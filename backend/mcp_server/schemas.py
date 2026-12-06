"""Inputs, outputs and size limits of the five MCP tools (docs 04 5.2).

The tool functions in ``server.py`` take these limits as their argument bounds,
so the SDK refuses an argument out of range before a tool runs. The output
models are the tools' output schemas and what every ``VaultReadPort`` returns.
"""

from __future__ import annotations

from typing import Final, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field

# --- argument bounds ------------------------------------------------------------------

QUERY_MIN_CHARS: Final = 1
QUERY_MAX_CHARS: Final = 200
SEARCH_MIN_LIMIT: Final = 1
SEARCH_MAX_LIMIT: Final = 50
SEARCH_DEFAULT_LIMIT: Final = 10

PATH_MAX_CHARS: Final = 1024
READ_MIN_CHARS: Final = 1_000
READ_MAX_CHARS: Final = 20_000
READ_DEFAULT_CHARS: Final = 12_000

TABLE_MIN_LIMIT: Final = 1
TABLE_MAX_LIMIT: Final = 200
TABLE_DEFAULT_LIMIT: Final = 50
TABLE_MAX_FILTERS: Final = 20
TABLE_MAX_COLUMNS: Final = 50
TABLE_MAX_SORT_KEYS: Final = 5
FIELD_MAX_CHARS: Final = 100

LINEAGE_MIN_DEPTH: Final = 1
LINEAGE_MAX_DEPTH: Final = 10
LINEAGE_DEFAULT_DEPTH: Final = 3

CANDIDATES_MIN_LIMIT: Final = 1
CANDIDATES_MAX_LIMIT: Final = 100
CANDIDATES_DEFAULT_LIMIT: Final = 20

# --- output limits --------------------------------------------------------------------

MAX_OUTPUT_CHARS: Final = 40_000
"""One tool result as JSON stays below this; cuts are shown by ``truncated``,
``links_truncated``, ``next_offset`` or a ``total`` above the items returned."""
SNIPPET_MAX_CHARS: Final = 300
LINKS_MAX_ITEMS: Final = 200
LINEAGE_MAX_NODES: Final = 300

# --- value shapes ---------------------------------------------------------------------

Scalar: TypeAlias = str | int | float | bool | None
FlatValue: TypeAlias = Scalar | list[Scalar]
"""A flat YAML property value: a scalar or a list of scalars (docs 02 2.2)."""

FilterOp = Literal["eq", "ne", "lt", "le", "gt", "ge", "contains", "exists"]
SortDirection = Literal["asc", "desc"]
Direction = Literal["ancestors", "descendants", "both"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- inputs ---------------------------------------------------------------------------


class TableFilterInput(_Model):
    """One condition; the conditions of a query are combined with AND."""

    field: str = Field(
        min_length=1,
        max_length=FIELD_MAX_CHARS,
        description="Property key, or 'name' for the note name.",
    )
    op: FilterOp = Field(
        description="'exists' takes true (not empty) or false (empty) as value."
    )
    value: Scalar = None


class TableSortInput(_Model):
    field: str = Field(min_length=1, max_length=FIELD_MAX_CHARS)
    direction: SortDirection = "asc"


# --- search_notes ---------------------------------------------------------------------


class SearchHitOutput(_Model):
    path: str = Field(description="Vault-relative path; pass it to read_note.")
    name: str
    type: str | None
    title: str
    snippet: str
    score: float
    generated_by: str | None = Field(
        description="Set on machine-owned notes and web clips; null otherwise."
    )


class SearchNotesOutput(_Model):
    results: list[SearchHitOutput]
    total: int


# --- read_note ------------------------------------------------------------------------


class LinkOutput(_Model):
    name: str
    path: str | None
    field: str | None = Field(description="Property key of a link; null in the body.")
    kind: str


class ReadNoteOutput(_Model):
    path: str
    name: str
    type: str | None
    title: str
    mtime: str
    generated_by: str | None
    properties: dict[str, FlatValue]
    body: str = Field(description="Body text without frontmatter, from offset.")
    body_total_chars: int
    next_offset: int | None = Field(
        description="Offset of the rest of the body; null when nothing is left."
    )
    outlinks: list[LinkOutput]
    backlinks: list[LinkOutput]
    links_truncated: bool


# --- query_table ----------------------------------------------------------------------


class TableRowOutput(_Model):
    path: str
    name: str
    type: str | None
    values: dict[str, FlatValue]


class QueryTableOutput(_Model):
    columns: list[str]
    rows: list[TableRowOutput]
    total: int
    truncated: bool


# --- get_lineage ----------------------------------------------------------------------


class LineageNodeOutput(_Model):
    path: str
    name: str
    type: str
    title: str
    status: str | None


class LineageEdgeOutput(_Model):
    source: str = Field(description="Path of the parent.")
    target: str = Field(description="Path of the child.")
    field: str = Field(description="Link field of the child note.")


class MissingParentOutput(_Model):
    from_path: str
    field: str
    target_name: str


class LineageOutput(_Model):
    root: str
    nodes: list[LineageNodeOutput]
    edges: list[LineageEdgeOutput]
    missing: list[MissingParentOutput]
    truncated: bool


# --- list_pending_candidates ----------------------------------------------------------


class CandidateOutput(_Model):
    path: str
    slide_number: int | None
    slide_hash: str | None
    evidence_sentence: str | None
    target_note: str | None
    reason: str | None
    confidence: float | None
    link_method: str | None
    invalidated: bool
    source_path: str | None
    source_sha256: str | None
    content_hash: str | None


class PendingCandidatesOutput(_Model):
    candidates: list[CandidateOutput]
    total: int
