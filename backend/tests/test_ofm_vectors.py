"""Shared OFM conformance vectors checked against the indexer's parsers (07 5.3).

The same file is read by vitest; pytest checks all 77 vectors in six bundles.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend.core.vault_indexer import (
    block_id,
    embed_size,
    extract_tags,
    extract_wikilinks,
    parse_callout,
    pdf_params,
)

VECTORS_FILE = Path(__file__).parent / "data" / "ofm" / "ofm_vectors.json"
VECTORS: dict[str, list[dict[str, Any]]] = json.loads(
    VECTORS_FILE.read_text(encoding="utf-8")
)
EXPECTED_COUNTS = {
    "wikilinks": 25,
    "embed_sizes": 6,
    "pdf_params": 3,
    "callouts": 28,
    "tags": 9,
    "block_ids": 6,
}
ID_LENGTH = 40


def _ids(bundle: str) -> list[str]:
    return [vector["in"][:ID_LENGTH].replace("\n", "\\n") for vector in VECTORS[bundle]]


def test_vector_file_has_the_documented_bundle_sizes() -> None:
    assert {name: len(items) for name, items in VECTORS.items()} == EXPECTED_COUNTS
    assert sum(EXPECTED_COUNTS.values()) == 77


@pytest.mark.parametrize("vector", VECTORS["wikilinks"], ids=_ids("wikilinks"))
def test_wikilink_vector_extracts_expected_links(vector: dict[str, Any]) -> None:
    links = extract_wikilinks(vector["in"])
    assert [link.as_dict() for link in links] == vector["out"]


@pytest.mark.parametrize("vector", VECTORS["embed_sizes"], ids=_ids("embed_sizes"))
def test_embed_size_vector_reads_width_and_height(vector: dict[str, Any]) -> None:
    link = extract_wikilinks(vector["in"])[0]
    width, height = embed_size(link.display)
    assert {"width": width, "height": height} == vector["out"]


@pytest.mark.parametrize("vector", VECTORS["pdf_params"], ids=_ids("pdf_params"))
def test_pdf_params_vector_reads_subpath_parameters(vector: dict[str, Any]) -> None:
    link = extract_wikilinks(vector["in"])[0]
    assert pdf_params(link.subpath) == vector["out"]


@pytest.mark.parametrize("vector", VECTORS["callouts"], ids=_ids("callouts"))
def test_callout_vector_parses_type_fold_and_title(vector: dict[str, Any]) -> None:
    callout = parse_callout(vector["in"])
    assert (callout.as_dict() if callout is not None else None) == vector["out"]


@pytest.mark.parametrize("vector", VECTORS["tags"], ids=_ids("tags"))
def test_tag_vector_extracts_expected_tags(vector: dict[str, Any]) -> None:
    assert extract_tags(vector["in"]) == vector["out"]


@pytest.mark.parametrize("vector", VECTORS["block_ids"], ids=_ids("block_ids"))
def test_block_id_vector_finds_trailing_id(vector: dict[str, Any]) -> None:
    assert block_id(vector["in"]) == vector["out"]


def test_code_spans_keep_line_positions_for_links() -> None:
    text = "```\n[[in fence]]\n```\nline four [[after]]\n`[[x]]` [[y]]"
    links = extract_wikilinks(text)
    assert [link.target for link in links] == ["after", "y"]
    lines = [text.count("\n", 0, link.offset) + 1 for link in links]
    assert lines == [4, 5]
