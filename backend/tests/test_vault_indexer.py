"""The vault indexer (docs 02 chapter 9): schema, views, links, search, refresh."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import time
import unicodedata
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from backend.core import clock, vault_indexer
from backend.core.index_schema import VIEW_COLUMNS, VIEW_SCHEMA
from backend.core.profile_loader import ProfileRegistry
from backend.core.vault_indexer import (
    IndexChange,
    Indexer,
    IndexNotReadyError,
    PresetQueryError,
    PropertyRaw,
    QueryTimeoutError,
)
from backend.tests.conftest import FrozenClock

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_VAULT = REPO_ROOT / "sample_vault"
PROFILES_DIR = REPO_ROOT / "profiles"
VAULT_ID = "3f6c1d0a-9b7e-4c55-8a21-5e0f6d2b7c14"
HIGHLIGHT_START = ""
HIGHLIGHT_END = ""
DEBOUNCE = timedelta(seconds=0.5)
RECONCILE_INTERVAL = timedelta(seconds=60)
POLL_WAIT_S = 10.0
POLL_STEP_S = 0.05

Row = tuple[object, ...]


# --- fixtures -------------------------------------------------------------------


@pytest.fixture(scope="module")
def registry(tmp_path_factory: pytest.TempPathFactory) -> ProfileRegistry:
    base = tmp_path_factory.mktemp("registry")
    (base / "user").mkdir()
    (base / "state").mkdir()
    return ProfileRegistry(
        PROFILES_DIR,
        base / "user",
        base / "state",
        active_profile="device-lineage-eln",
        knap=None,
    )


@pytest.fixture
def vault(vault_dir: Path) -> Path:
    shutil.copytree(SAMPLE_VAULT, vault_dir, dirs_exist_ok=True)
    return vault_dir


@pytest.fixture
def indexer(
    vault: Path, state_dir: Path, registry: ProfileRegistry
) -> Iterator[Indexer]:
    index = Indexer(vault, state_dir, registry, vault_id=VAULT_ID)
    index.open()
    index.build()
    yield index
    index.close()


def write(vault: Path, rel: str, text: str) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def bump_mtime(path: Path) -> None:
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))


def view(index: Indexer, sql: str, params: dict[str, object] | None = None) -> list:
    return index.run_preset_sql(sql, params or {}).rows


def internal(index: Indexer, sql: str, params: tuple[object, ...] = ()) -> list[Row]:
    connection = sqlite3.connect(index.db_path)
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def note_id(index: Indexer, name: str) -> int:
    rows = view(index, "SELECT note_id FROM notes WHERE name = :name", {"name": name})
    assert len(rows) == 1, rows
    return int(rows[0][0])


def prop_rows(index: Indexer, name: str, key: str) -> list[Row]:
    return view(
        index,
        "SELECT type, text, num, idx FROM props WHERE note_id = :id AND key = :key"
        " ORDER BY idx",
        {"id": note_id(index, name), "key": key},
    )


def link_rows(index: Indexer, name: str) -> list[Row]:
    return view(
        index,
        "SELECT dst_name, dst_id, field, kind FROM links WHERE src_id = :id",
        {"id": note_id(index, name)},
    )


def sample_markdown_count() -> int:
    return sum(
        1
        for path in SAMPLE_VAULT.rglob("*.md")
        if not any(part.startswith(".") for part in path.parts)
    )


# --- schema ---------------------------------------------------------------------


def test_view_schema_has_the_columns_of_the_real_views(indexer: Indexer) -> None:
    empty = sqlite3.connect(":memory:")
    for statement in VIEW_SCHEMA:
        empty.execute(statement)
    for name, columns in VIEW_COLUMNS.items():
        expected = [column for column, _ in columns]
        stand_in = [row[1] for row in empty.execute(f"PRAGMA table_info({name})")]
        real = [row[1] for row in internal(indexer, f"PRAGMA table_info({name})")]
        assert stand_in == expected
        assert real == expected
        assert empty.execute(f"SELECT COUNT(*) FROM {name}").fetchone() == (0,)


def test_open_writes_meta_and_reuses_matching_index(
    vault: Path, state_dir: Path, registry: ProfileRegistry
) -> None:
    first = Indexer(vault, state_dir, registry, vault_id=VAULT_ID)
    first.open()
    first.build()
    meta = dict(internal(first, "SELECT key, value FROM idx_meta"))
    first.close()
    assert meta["vault_id"] == VAULT_ID
    assert meta["schema_version"] == "1"
    assert len(meta["profile_fingerprint"]) == 64

    again = Indexer(vault, state_dir, registry, vault_id=VAULT_ID)
    again.open()
    assert internal(again, "SELECT COUNT(*) FROM idx_files")[0][0] > 0
    again.close()


def test_open_with_other_vault_id_recreates_index(
    vault: Path, state_dir: Path, registry: ProfileRegistry
) -> None:
    first = Indexer(vault, state_dir, registry, vault_id=VAULT_ID)
    first.open()
    first.build()
    first.close()
    other = Indexer(vault, state_dir, registry, vault_id="another-vault")
    other.open()
    assert internal(other, "SELECT COUNT(*) FROM idx_files") == [(0,)]
    assert other.status == "building"
    other.close()


# --- build and the three views (9.1, 9.2) -------------------------------------


def test_build_over_sample_vault_indexes_notes_canvas_and_ready(
    indexer: Indexer,
) -> None:
    assert indexer.status == "ready"
    count = view(indexer, "SELECT COUNT(*) FROM notes")[0][0]
    assert count == sample_markdown_count()
    canvases = internal(indexer, "SELECT path FROM idx_files WHERE ext = 'canvas'")
    assert canvases == [("90_Dashboards/Device lineage.canvas",)]
    assert internal(indexer, "SELECT COUNT(*) FROM idx_files WHERE name LIKE '.%'") == [
        (0,)
    ]


def test_notes_view_row_has_type_title_folder_and_local_mtime(
    indexer: Indexer,
) -> None:
    rows = view(
        indexer,
        "SELECT path, name, type, title, mtime FROM notes WHERE name = 'G-JJ-003'",
    )
    assert rows[0][:4] == ("14_Devices/G-JJ-003.md", "G-JJ-003", "device", "G-JJ-003")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", str(rows[0][4]))
    title = view(indexer, "SELECT title FROM notes WHERE name = '@seo2025moire.import'")
    assert title == [
        ("Moiré renormalization of the Raman 2D band near the magic angle",)
    ]


def test_notes_view_note_without_frontmatter_has_null_type(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, "00_Inbox/plain.md", "no frontmatter here\n")
    write(vault, "00_Inbox/broken.md", "---\na: 1\na: 2\n---\nbody\n")
    indexer.reconcile()
    rows = view(
        indexer,
        "SELECT name, type, title FROM notes WHERE name IN ('plain', 'broken')"
        " ORDER BY name",
    )
    assert rows == [("broken", None, "broken"), ("plain", None, "plain")]
    states = internal(
        indexer,
        "SELECT name, fm_state, fm_error FROM idx_files"
        " WHERE name IN ('plain', 'broken') ORDER BY name",
    )
    assert states == [("broken", "error", "duplicate_key"), ("plain", "none", None)]


def test_note_that_is_not_utf8_is_indexed_as_encoding_error(
    indexer: Indexer, vault: Path
) -> None:
    (vault / "00_Inbox/latin.md").write_bytes(b"---\ntype: concept\n---\n\xff\xfe\n")
    indexer.reconcile()
    rows = internal(
        indexer,
        "SELECT type, title, fm_state, fm_error, sha256 IS NOT NULL FROM idx_files"
        " WHERE name = 'latin'",
    )
    assert rows == [(None, "latin", "error", "encoding", 1)]
    assert prop_rows(indexer, "latin", "type") == []


def test_frontmatter_title_wins_over_heading(indexer: Indexer, vault: Path) -> None:
    write(vault, "00_Inbox/titled.md", '---\ntitle: "제목 속성"\n---\n# 본문 제목\n')
    indexer.reconcile()
    assert view(indexer, "SELECT title FROM notes WHERE name = 'titled'") == [
        ("제목 속성",)
    ]


def test_props_view_number_keeps_written_text_and_real_value(indexer: Indexer) -> None:
    assert prop_rows(indexer, "G-JJ-003", "L") == [("number", "350", 350.0, None)]


def test_props_view_bool_is_text_true_and_num_one(indexer: Indexer) -> None:
    assert prop_rows(indexer, "STK-A", "success") == [("bool", "true", 1.0, None)]


def test_props_view_date_and_link_store_plain_text(indexer: Indexer) -> None:
    run = "2026-10-26 R01 G-JJ-003 gate sweep"
    assert prop_rows(indexer, run, "date") == [("date", "2026-10-26", None, None)]
    assert prop_rows(indexer, run, "device") == [("link", "G-JJ-003", None, None)]


def test_props_view_list_items_have_index_from_zero(indexer: Indexer) -> None:
    assert prop_rows(indexer, "STK-A", "flakes") == [
        ("link", "hBN-F12", None, 0),
        ("link", "Gr-F07", None, 1),
    ]
    authors = prop_rows(indexer, "@seo2025moire.import", "authors")
    assert [row[0] for row in authors] == ["text", "text", "text"]
    assert [row[3] for row in authors] == [0, 1, 2]


def test_props_view_empty_values_are_null_rows(indexer: Indexer) -> None:
    assert prop_rows(indexer, "Raman-261007-01", "quality") == [
        ("enum", None, None, None)
    ]
    assert prop_rows(indexer, "Raman-261007-01", "peak_position") == [
        ("number", None, None, None)
    ]


def test_props_view_empty_list_and_unsupported_have_no_rows(
    indexer: Indexer, vault: Path
) -> None:
    assert prop_rows(indexer, "트위스트 이중층 그래핀", "ideas") == []
    write(
        vault, "00_Inbox/nested.md", "---\nsample: [[S-261006-01]]\nm:\n  a: 1\n---\n"
    )
    indexer.reconcile()
    assert prop_rows(indexer, "nested", "sample") == []
    assert prop_rows(indexer, "nested", "m") == []
    assert link_rows(indexer, "nested") == []


def test_props_view_marker_is_null_but_raw_and_issue_are_kept(
    indexer: Indexer, vault: Path
) -> None:
    write(
        vault,
        "14_Devices/G-XX-009.md",
        '---\ntype: device\nstack: "⟦?⟧"\nL: "⟦?⟧"\nstatus: "dead"\n'
        'death_cause: "⟦?⟧"\nnotes:\n  - "⟦?⟧"\n---\n',
    )
    indexer.reconcile()
    assert prop_rows(indexer, "G-XX-009", "L") == [("number", None, None, None)]
    assert prop_rows(indexer, "G-XX-009", "stack") == [("link", None, None, None)]
    assert prop_rows(indexer, "G-XX-009", "notes") == [("text", None, None, 0)]
    raw = internal(
        indexer,
        "SELECT p.key, p.raw, p.issue FROM idx_props p JOIN idx_files f"
        " ON f.id = p.file_id WHERE f.name = 'G-XX-009' AND p.key IN"
        " ('death_cause', 'notes') ORDER BY p.key",
    )
    assert raw == [("death_cause", '"⟦?⟧"', "uncertain"), ("notes", "⟦?⟧", "uncertain")]
    assert link_rows(indexer, "G-XX-009") == []


def test_props_view_type_mismatch_falls_back_to_text(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, "14_Devices/G-XX-010.md", '---\ntype: device\nL: "long"\n---\n')
    indexer.reconcile()
    assert prop_rows(indexer, "G-XX-010", "L") == [("text", "long", None, None)]


def test_props_view_undeclared_keys_use_inferred_types(
    indexer: Indexer, vault: Path
) -> None:
    write(
        vault,
        "00_Inbox/free.md",
        "---\ncount: 0.50\ncode: 007\nflag: yes\nwhen: 2026-01-02\n"
        'ref: "[[G-JJ-003]]"\n---\n',
    )
    indexer.reconcile()
    rows = view(
        indexer,
        "SELECT key, type, text, num FROM props WHERE note_id = :id ORDER BY key",
        {"id": note_id(indexer, "free")},
    )
    assert rows == [
        ("code", "text", "007", None),
        ("count", "number", "0.50", 0.5),
        ("flag", "text", "yes", None),
        ("ref", "link", "G-JJ-003", None),
        ("when", "date", "2026-01-02", None),
    ]


def test_links_view_property_links_resolve_to_note_ids(indexer: Indexer) -> None:
    run = "2026-10-26 R01 G-JJ-003 gate sweep"
    rows = link_rows(indexer, run)
    assert ("G-JJ-003", note_id(indexer, "G-JJ-003"), "device", "property") in rows
    assert (
        "CD-261024-01",
        note_id(indexer, "CD-261024-01"),
        "cooldown",
        "property",
    ) in (rows)


def test_links_view_body_links_have_line_and_no_field(indexer: Indexer) -> None:
    rows = internal(
        indexer,
        "SELECT l.dst_name, l.kind, l.field, l.line FROM idx_links l"
        " JOIN idx_files f ON f.id = l.src_id WHERE f.name = 'STK-A'"
        " AND l.kind = 'body' ORDER BY l.ord",
    )
    assert rows[0] == ("PRT-stack-v2", "body", None, 5)
    assert [row[0] for row in rows] == ["PRT-stack-v2", "G-JJ-003", "G-SQ-001"]


def test_links_embed_and_code_and_same_note_heading(
    indexer: Indexer, vault: Path
) -> None:
    write(
        vault,
        "00_Inbox/embeds.md",
        "![[pic.png|300]]\n`[[in code]]`\n```\n[[in fence]]\n```\n[[#Local]]\n",
    )
    write(vault, "_attachments/pic.png", "not really a png")
    indexer.reconcile()
    rows = link_rows(indexer, "embeds")
    pic_id = internal(indexer, "SELECT id FROM idx_files WHERE name = 'pic.png'")[0][0]
    assert rows == [("pic.png", pic_id, None, "embed")]
    assert view(
        indexer, "SELECT COUNT(*) FROM notes WHERE note_id = :id", {"id": pic_id}
    ) == [(0,)]


# --- link resolution (9.3) ----------------------------------------------------------


def test_link_to_name_in_two_folders_is_ambiguous_until_path_form(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, "A/Dup.md", "a\n")
    write(vault, "B/Dup.md", "b\n")
    write(vault, "00_Inbox/refs.md", "[[Dup]] and [[B/Dup]] and [[a/dup.md]]\n")
    indexer.reconcile()
    rows = internal(
        indexer,
        "SELECT l.dst_name, l.dst_key, l.dst_file_id, l.ambiguous FROM idx_links l"
        " JOIN idx_files f ON f.id = l.src_id WHERE f.name = 'refs' ORDER BY l.ord",
    )
    ids = dict(internal(indexer, "SELECT path, id FROM idx_files WHERE name = 'Dup'"))
    assert rows[0] == ("Dup", "dup", None, 1)
    assert rows[1] == ("B/Dup", "b/dup", ids["B/Dup.md"], 0)
    assert rows[2] == ("a/dup", "a/dup", ids["A/Dup.md"], 0)
    target = indexer.resolve_link("Dup")
    assert target.path is None and target.ambiguous
    assert target.candidates == ["A/Dup.md", "B/Dup.md"]


def test_link_display_and_heading_are_split_and_aliases_are_not_names(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, "00_Inbox/alias.md", "[[Magic angle#정의|매직각]] [[매직각]]\n")
    indexer.reconcile()
    rows = internal(
        indexer,
        "SELECT l.dst_name, l.subpath, l.display, l.dst_file_id FROM idx_links l"
        " JOIN idx_files f ON f.id = l.src_id WHERE f.name = 'alias' ORDER BY l.ord",
    )
    magic = note_id(indexer, "Magic angle")
    assert rows == [
        ("Magic angle", "정의", "매직각", magic),
        ("매직각", None, None, None),
    ]


def test_link_resolution_ignores_case_and_normalization(
    indexer: Indexer, vault: Path
) -> None:
    nfd_name = unicodedata.normalize("NFD", "그래핀 노트")
    write(vault, f"00_Inbox/{nfd_name}.md", "nfd\n")
    write(vault, "00_Inbox/caser.md", "[[magic ANGLE]] [[그래핀 노트]]\n")
    indexer.reconcile()
    rows = internal(
        indexer,
        "SELECT l.dst_file_id FROM idx_links l JOIN idx_files f ON f.id = l.src_id"
        " WHERE f.name = 'caser' ORDER BY l.ord",
    )
    nfc_path = "00_Inbox/그래핀 노트.md"
    stored = internal(
        indexer, "SELECT id, path_raw FROM idx_files WHERE path = ?", (nfc_path,)
    )
    assert stored and stored[0][1] == f"00_Inbox/{nfd_name}.md"
    assert rows == [(note_id(indexer, "Magic angle"),), (stored[0][0],)]
    assert (
        indexer.resolve_link("[[magic angle|x]]").path == "50_Concepts/Magic angle.md"
    )


def test_link_resolves_when_target_appears_and_breaks_when_removed(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, "00_Inbox/later.md", "[[Not yet]]\n")
    indexer.reconcile()
    assert link_rows(indexer, "later") == [("Not yet", None, None, "body")]
    target = write(vault, "50_Concepts/Not yet.md", "now\n")
    indexer.refresh_paths(["50_Concepts/Not yet.md"])
    assert link_rows(indexer, "later") == [
        ("Not yet", note_id(indexer, "Not yet"), None, "body")
    ]
    target.unlink()
    indexer.refresh_paths(["50_Concepts/Not yet.md"])
    assert link_rows(indexer, "later") == [("Not yet", None, None, "body")]
    unresolved = [item.dst_name for item in indexer.unresolved_links()]
    assert "Not yet" in unresolved


def test_link_without_note_falls_back_to_other_file_with_that_name(
    indexer: Indexer,
) -> None:
    target = indexer.resolve_link("Device lineage.canvas")
    assert target.path == "90_Dashboards/Device lineage.canvas"
    assert indexer.resolve_link("Projects/none").path is None


def test_unresolved_links_tell_broken_from_ambiguous(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, "A/Twin.md", "a\n")
    write(vault, "B/Twin.md", "b\n")
    write(vault, "00_Inbox/u.md", '---\nref: "[[Gone]]"\n---\n[[Twin]]\n')
    indexer.reconcile()
    found = {
        (item.src_path, item.dst_name): (item.kind, item.field, item.ambiguous)
        for item in indexer.unresolved_links()
    }
    assert found[("00_Inbox/u.md", "Gone")] == ("property", "ref", False)
    assert found[("00_Inbox/u.md", "Twin")] == ("body", None, True)


# --- search (9.4) -----------------------------------------------------------------


def test_search_korean_three_char_term_ranks_and_highlights(indexer: Indexer) -> None:
    result = indexer.search("이중층")
    paths = [hit.path for hit in result.hits]
    assert "70_Projects/트위스트 이중층 그래핀.md" in paths
    assert result.total == len(paths)
    assert any(HIGHLIGHT_START in hit.snippet for hit in result.hits)


def test_search_two_char_korean_term_uses_like(indexer: Indexer) -> None:
    result = indexer.search("봉지")
    paths = {hit.path for hit in result.hits}
    assert "10_Samples/S-261006-01.md" in paths
    hit = next(hit for hit in result.hits if hit.path == "10_Samples/S-261006-01.md")
    assert f"{HIGHLIGHT_START}봉지{HIGHLIGHT_END}" in hit.snippet


def test_search_mode_all_requires_every_term_and_any_takes_either(
    indexer: Indexer,
) -> None:
    both = {hit.path for hit in indexer.search("hBN 스택").hits}
    either = {hit.path for hit in indexer.search("hBN 스택", mode="any").hits}
    only_hbn = {hit.path for hit in indexer.search("hBN").hits}
    assert both <= only_hbn
    assert only_hbn <= either
    assert both < either


def test_search_quoted_phrase_is_one_term(indexer: Indexer) -> None:
    hits = indexer.search('"Raman 2D band"').hits
    assert "50_Concepts/Raman 2D band.md" in {hit.path for hit in hits}
    assert indexer.search('"band Raman 2D"').total == 0


def test_search_filters_by_type_folder_and_pages(indexer: Indexer) -> None:
    hits = indexer.search("Raman", types=["measurement"]).hits
    assert hits and {hit.type for hit in hits} == {"measurement"}
    folder = indexer.search("Raman", folder="20_Measurements/Raman")
    assert folder.hits
    assert all(hit.path.startswith("20_Measurements/Raman/") for hit in folder.hits)
    page = indexer.search("Raman", limit=2, offset=1)
    assert len(page.hits) == 2
    assert page.total == indexer.search("Raman").total


def test_search_empty_query_returns_nothing(indexer: Indexer) -> None:
    assert indexer.search("   ").total == 0


# --- incremental refresh (9.5) -----------------------------------------------------


def test_refresh_create_modify_delete_rename_updates_rows_and_notifies(
    indexer: Indexer, vault: Path
) -> None:
    changes: list[IndexChange] = []
    unsubscribe = indexer.subscribe(changes.append)
    path = write(vault, "00_Inbox/new note.md", "---\ntype: concept\n---\nfirst\n")
    indexer.refresh_paths(["00_Inbox/new note.md"])
    assert indexer.search("first").total == 1

    path.write_text("---\ntype: concept\n---\nsecond version\n", encoding="utf-8")
    bump_mtime(path)
    indexer.refresh_paths(["00_Inbox/new note.md"])
    assert indexer.search("first").total == 0
    assert indexer.search("second version").total == 1

    renamed = path.with_name("renamed note.md")
    path.rename(renamed)
    indexer.refresh_paths(["00_Inbox/new note.md", "00_Inbox/renamed note.md"])
    assert indexer.find_by_name("new note") == []
    assert indexer.find_by_name("renamed note") == ["00_Inbox/renamed note.md"]

    renamed.unlink()
    indexer.refresh_paths(["00_Inbox/renamed note.md"])
    assert indexer.find_by_name("renamed note") == []
    unsubscribe()

    summary = [(change.path, change.change) for change in changes]
    assert summary == [
        ("00_Inbox/new note.md", "created"),
        ("00_Inbox/new note.md", "modified"),
        ("00_Inbox/new note.md", "removed"),
        ("00_Inbox/renamed note.md", "created"),
        ("00_Inbox/renamed note.md", "removed"),
    ]
    assert all(change.origin is None for change in changes)


def test_refresh_same_bytes_with_new_mtime_changes_nothing(
    indexer: Indexer, vault: Path
) -> None:
    changes: list[IndexChange] = []
    indexer.subscribe(changes.append)
    path = vault / "14_Devices/G-JJ-003.md"
    bump_mtime(path)
    indexer.refresh_paths(["14_Devices/G-JJ-003.md"])
    assert changes == []
    stored = internal(
        indexer, "SELECT mtime_ns FROM idx_files WHERE name = 'G-JJ-003'"
    )[0][0]
    assert stored == path.stat().st_mtime_ns


def test_refresh_of_moved_folder_reindexes_its_subtree(
    indexer: Indexer, vault: Path
) -> None:
    (vault / "12_Flakes").rename(vault / "12_Flakes_moved")
    indexer.refresh_paths(["12_Flakes", "12_Flakes_moved"])
    assert indexer.find_by_name("Gr-F07") == ["12_Flakes_moved/Gr-F07.md"]
    flakes = prop_rows(indexer, "STK-A", "flakes")
    assert [row[1] for row in flakes] == ["hBN-F12", "Gr-F07"]
    assert link_rows(indexer, "STK-A")[1][1] == note_id(indexer, "Gr-F07")


def test_remove_path_drops_the_row(indexer: Indexer) -> None:
    assert indexer.remove_path("50_Concepts/Magic angle.md")
    assert indexer.find_by_name("Magic angle") == []
    assert not indexer.remove_path("50_Concepts/Magic angle.md")


def test_apply_own_write_updates_at_once_with_origin(
    indexer: Indexer, vault: Path
) -> None:
    changes: list[IndexChange] = []
    indexer.subscribe(changes.append)
    data = b"---\ntype: concept\n---\nwritten by the app\n"
    (vault / "50_Concepts/Own.md").write_bytes(data)
    indexer.apply_own_write("50_Concepts/Own.md", data, "human_edit", "batch-1")
    assert indexer.find_by_name("own") == ["50_Concepts/Own.md"]
    assert changes[-1].change == "created"
    assert (changes[-1].origin, changes[-1].batch_id) == ("human_edit", "batch-1")
    assert changes[-1].sha256 is not None

    changes.clear()
    indexer.refresh_paths(["50_Concepts/Own.md"])
    assert changes == []

    (vault / "50_Concepts/Own.md").unlink()
    indexer.apply_own_write("50_Concepts/Own.md", None, "human_edit", "batch-2")
    assert changes[-1].change == "removed"
    assert indexer.find_by_name("Own") == []


def test_refresh_many_changes_runs_analyze(indexer: Indexer, vault: Path) -> None:
    for number in range(vault_indexer.ANALYZE_THRESHOLD + 1):
        write(vault, f"bulk/n{number:03d}.md", f"[[n{number + 1:03d}]]\n")
    indexer.reconcile()
    assert internal(indexer, "SELECT COUNT(*) FROM sqlite_stat1")[0][0] > 0


# --- exclusions (9.5) ---------------------------------------------------------------


def test_excluded_paths_are_not_indexed(indexer: Indexer, vault: Path) -> None:
    excluded = [
        ".obsidian/app.md",
        ".trash/old.md",
        ".labsb/pending/x.md",
        "99_Templates/sample.md",
        "00_Inbox/~$lock.md",
        "00_Inbox/a.tmp",
        "00_Inbox/x.md.sb-12ab-34cd",
        "00_Inbox/page.crdownload",
        "00_Inbox/movie.part",
        "00_Inbox/note.md~",
        "00_Inbox/.hidden.md",
    ]
    for rel in excluded:
        write(vault, rel, "[[Magic angle]]\n")
    (vault / "linked").symlink_to(vault / "50_Concepts", target_is_directory=True)
    os.symlink(vault / "50_Concepts/Magic angle.md", vault / "00_Inbox/link.md")
    symlinked = ["linked/Magic angle.md", "00_Inbox/link.md"]
    indexer.reconcile()
    indexer.refresh_paths([*excluded, *symlinked])
    for rel in [*excluded, *symlinked]:
        assert internal(indexer, "SELECT 1 FROM idx_files WHERE path = ?", (rel,)) == []
    assert all(indexer.is_excluded(rel) for rel in excluded)
    assert not indexer.is_excluded("50_Concepts/Magic angle.md")
    backlinks = indexer.links_of("50_Concepts/Magic angle.md").backlinks
    assert all(
        not item.path.startswith(("99_", ".", "00_Inbox/~")) for item in backlinks
    )


def test_tree_lists_files_and_folders_without_excluded_ones(indexer: Indexer) -> None:
    tree = indexer.tree()
    paths = [item.path for item in tree.items]
    assert "90_Dashboards/Device lineage.canvas" in paths
    assert all(item.ext in ("md", "canvas") for item in tree.items)
    assert "99_Templates" not in tree.folders
    assert "20_Measurements" in tree.folders and "20_Measurements/Raman" in tree.folders
    assert not tree.truncated
    assert indexer.tree(limit=3).truncated


# --- read helpers (9.6) ------------------------------------------------------------


def test_suggest_names_prefix_before_substring_and_unique(
    indexer: Indexer, vault: Path
) -> None:
    newest = write(vault, "00_Inbox/Lab raman log.md", "x\n")
    bump_mtime(newest)
    indexer.reconcile()
    hits = indexer.suggest_names("raman", limit=50)
    names = [hit.name for hit in hits]
    assert names[-1] == "Lab raman log"
    assert all(name.lower().startswith("raman") for name in names[:-1])
    assert all(hit.ext == "md" for hit in hits)
    write(vault, "A/Same.md", "x\n")
    write(vault, "B/same.md", "y\n")
    indexer.reconcile()
    same = indexer.suggest_names("same")
    assert {hit.unique for hit in same} == {False}
    files = indexer.suggest_names("device", kind="file")
    assert [hit.path for hit in files] == ["90_Dashboards/Device lineage.canvas"]
    typed = indexer.suggest_names("", types=["device"])
    assert {hit.type for hit in typed} == {"device"}


def test_links_of_returns_outlinks_and_backlinks(indexer: Indexer) -> None:
    links = indexer.links_of("14_Devices/G-JJ-003.md")
    out = {(item.name, item.kind, item.field) for item in links.outlinks}
    assert ("STK-A", "property", "stack") in out
    stack = next(item for item in links.outlinks if item.name == "STK-A")
    assert stack.path == "13_Stacks/STK-A.md" and stack.target_type == "stack"
    back = {(item.path, item.kind, item.field) for item in links.backlinks}
    assert ("22_Runs/2026-10-26 R01 G-JJ-003 gate sweep.md", "property", "device") in (
        back
    )
    assert not links.truncated
    assert indexer.links_of("14_Devices/G-JJ-003.md", limit=1).truncated


def test_find_by_name_is_case_and_nfc_insensitive(indexer: Indexer) -> None:
    assert indexer.find_by_name("g-jj-003") == ["14_Devices/G-JJ-003.md"]
    decomposed = unicodedata.normalize("NFD", "트위스트 이중층 그래핀")
    assert indexer.find_by_name(decomposed) == ["70_Projects/트위스트 이중층 그래핀.md"]
    assert indexer.find_by_name("G-JJ-003.md") == ["14_Devices/G-JJ-003.md"]


def test_read_helpers_raise_while_building(
    vault: Path, state_dir: Path, registry: ProfileRegistry
) -> None:
    index = Indexer(vault, state_dir, registry, vault_id=VAULT_ID)
    index.open()
    assert index.status == "building"
    with pytest.raises(IndexNotReadyError):
        index.find_by_name("x")
    with pytest.raises(IndexNotReadyError):
        index.search("Raman")
    with pytest.raises(IndexNotReadyError):
        index.run_preset_sql("SELECT 1", {})
    index.build()
    assert index.status == "ready"
    index.close()


UNCERTAIN_DEVICE = "14_Devices/G-XX-011.md"
UNCERTAIN_DEVICE_TEXT = (
    '---\ntype: device\nL: "⟦?⟧"\nstatus: "dead"\nnotes:\n  - "ok"\n' '  - "⟦?⟧"\n---\n'
)


def test_raw_properties_returns_raw_text_and_issue_in_file_order(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, UNCERTAIN_DEVICE, UNCERTAIN_DEVICE_TEXT)
    indexer.reconcile()

    rows = indexer.raw_properties(UNCERTAIN_DEVICE)

    assert [(row.key, row.idx) for row in rows] == [
        ("type", None),
        ("L", None),
        ("status", None),
        ("notes", 0),
        ("notes", 1),
    ]
    by_place = {(row.key, row.idx): row for row in rows}
    assert by_place[("L", None)] == PropertyRaw("L", None, '"⟦?⟧"', "uncertain")
    assert by_place[("status", None)] == PropertyRaw("status", None, '"dead"', None)
    assert by_place[("notes", 1)].raw == "⟦?⟧"
    assert by_place[("notes", 1)].issue == "uncertain"


def test_raw_properties_accepts_nfd_path_and_unknown_path_is_empty(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, "00_Inbox/메모.md", '---\ntitle: "⟦?⟧"\n---\n')
    indexer.reconcile()

    decomposed = unicodedata.normalize("NFD", "00_Inbox/메모.md")

    assert [row.issue for row in indexer.raw_properties(decomposed)] == ["uncertain"]
    assert indexer.raw_properties("00_Inbox/missing.md") == []


def test_raw_properties_of_maps_each_indexed_path(
    indexer: Indexer, vault: Path
) -> None:
    write(vault, UNCERTAIN_DEVICE, UNCERTAIN_DEVICE_TEXT)
    write(vault, "00_Inbox/plain.md", "# no frontmatter\n")
    indexer.reconcile()

    found = indexer.raw_properties_of(
        [UNCERTAIN_DEVICE, "00_Inbox/plain.md", "00_Inbox/missing.md"]
    )

    assert set(found) == {UNCERTAIN_DEVICE, "00_Inbox/plain.md"}
    assert found["00_Inbox/plain.md"] == []
    assert found[UNCERTAIN_DEVICE] == indexer.raw_properties(UNCERTAIN_DEVICE)


def test_raw_properties_of_reads_more_paths_than_one_chunk(
    indexer: Indexer, vault: Path
) -> None:
    paths = [
        f"00_Inbox/bulk-{number:04d}.md"
        for number in range(vault_indexer.RAW_PROPERTIES_CHUNK + 1)
    ]
    for path in paths:
        write(vault, path, '---\ntitle: "⟦?⟧"\n---\n')
    indexer.reconcile()

    found = indexer.raw_properties_of(paths)

    assert set(found) == set(paths)
    assert all(rows[0].issue == "uncertain" for rows in found.values())


def test_raw_properties_raise_while_building(
    vault: Path, state_dir: Path, registry: ProfileRegistry
) -> None:
    index = Indexer(vault, state_dir, registry, vault_id=VAULT_ID)
    index.open()
    try:
        with pytest.raises(IndexNotReadyError):
            index.raw_properties(UNCERTAIN_DEVICE)
        with pytest.raises(IndexNotReadyError):
            index.raw_properties_of([UNCERTAIN_DEVICE])
    finally:
        index.close()


# --- the preset connection (9.2, 01 6) --------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO idx_meta VALUES ('x', 'y')",
        "ATTACH DATABASE ':memory:' AS other",
        "PRAGMA query_only = OFF",
        "PRAGMA user_version = 3",
        "DELETE FROM idx_files",
        "SELECT * FROM idx_files",
        "SELECT name FROM sqlite_master",
        "WITH notes AS (SELECT sha256 FROM idx_files) SELECT * FROM notes",
        "SELECT * FROM idx_fts",
    ],
)
def test_preset_connection_refuses_writes_and_internal_tables(
    indexer: Indexer, sql: str
) -> None:
    connection = indexer.open_preset_connection()
    try:
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute(sql).fetchall()
    finally:
        connection.close()
    assert internal(indexer, "SELECT COUNT(*) FROM idx_meta")[0][0] == 3


def test_preset_connection_allows_views_ctes_and_functions(indexer: Indexer) -> None:
    connection = indexer.open_preset_connection()
    try:
        rows = connection.execute(
            "WITH d AS (SELECT note_id, upper(name) AS n FROM notes"
            " WHERE type = 'device') SELECT COUNT(*) FROM d"
            " JOIN props p ON p.note_id = d.note_id AND p.key = 'L'"
        ).fetchall()
    finally:
        connection.close()
    assert rows == [(2,)]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1; SELECT 2",
        "UPDATE notes SET name = 'x'",
        "   ",
        "SELECT '" + "x" * 4000 + "'",
    ],
)
def test_run_preset_sql_rejects_statements_outside_the_rules(
    indexer: Indexer, sql: str
) -> None:
    with pytest.raises(PresetQueryError):
        indexer.run_preset_sql(sql, {})


def test_run_preset_sql_truncates_at_row_limit(indexer: Indexer) -> None:
    result = indexer.run_preset_sql(
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r"
        " WHERE n < 6000) SELECT n FROM r",
        {},
    )
    assert len(result.rows) == vault_indexer.PRESET_MAX_ROWS
    assert result.truncated
    assert result.columns == ["n"]


def test_run_preset_sql_stops_after_time_limit(
    indexer: Indexer, frozen_clock: FrozenClock
) -> None:
    start = frozen_clock.now

    def ticking() -> datetime:
        frozen_clock.advance(timedelta(milliseconds=100))
        return frozen_clock.now

    clock.set_clock(ticking)
    try:
        with pytest.raises(QueryTimeoutError):
            indexer.run_preset_sql(
                "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r)"
                " SELECT COUNT(*) FROM r",
                {},
            )
    finally:
        clock.set_clock(frozen_clock)
    assert frozen_clock.now - start >= timedelta(seconds=2)


def test_builtin_sql_presets_and_audit_checks_run_on_built_index(
    indexer: Indexer, registry: ProfileRegistry
) -> None:
    ran = 0
    for snapshot in registry.installed():
        for preset in snapshot.query_presets:
            if preset.kind != "sql":
                continue
            params = {param.name: param.default for param in preset.params or ()}
            result = indexer.run_preset_sql(preset.spec.sql, params)
            assert not result.truncated
            ran += 1
        for check in snapshot.audit_checks:
            indexer.run_preset_sql(check.sql, {})
            ran += 1
    assert ran >= 5
    device = registry.get("device-lineage-eln")
    top = next(p for p in device.query_presets if p.id == "top_icrn_short")
    params = {param.name: param.default for param in top.params or ()}
    result = indexer.run_preset_sql(top.spec.sql, params)
    assert result.columns == ["device", "L_nm", "IcRn_max_uV", "runs"]
    assert result.rows[0][0] == "G-JJ-003"


# --- watching: hints, debounce, periodic reconcile (9.5) ----------------------------


def test_hint_is_processed_only_after_stat_is_stable(
    indexer: Indexer, vault: Path, frozen_clock: FrozenClock
) -> None:
    path = write(vault, "00_Inbox/hinted.md", "one\n")
    indexer.hint(str(path))
    assert indexer.process_hints() == 0
    frozen_clock.advance(DEBOUNCE / 2)
    path.write_text("one two\n", encoding="utf-8")
    bump_mtime(path)
    assert indexer.process_hints() == 0
    frozen_clock.advance(DEBOUNCE / 2)
    assert indexer.process_hints() == 0
    assert indexer.find_by_name("hinted") == []
    frozen_clock.advance(DEBOUNCE)
    assert indexer.process_hints() == 1
    assert indexer.find_by_name("hinted") == ["00_Inbox/hinted.md"]
    assert indexer.search("one two").total == 1


def test_hint_for_deleted_file_removes_it_after_debounce(
    indexer: Indexer, vault: Path, frozen_clock: FrozenClock
) -> None:
    path = vault / "50_Concepts/Fraunhofer pattern.md"
    path.unlink()
    indexer.hint(str(path))
    assert indexer.process_hints() == 0
    frozen_clock.advance(DEBOUNCE)
    assert indexer.process_hints() == 1
    assert indexer.find_by_name("Fraunhofer pattern") == []


def test_hint_for_excluded_or_outside_path_is_dropped(
    indexer: Indexer, vault: Path, tmp_path: Path
) -> None:
    indexer.hint(str(vault / ".git/index"))
    indexer.hint(str(tmp_path / "elsewhere.md"))
    assert indexer.pending_hints() == 0


def test_tick_reconciles_after_interval_and_on_request(
    indexer: Indexer, vault: Path, frozen_clock: FrozenClock
) -> None:
    write(vault, "00_Inbox/silent.md", "no event\n")
    indexer.tick()
    assert indexer.find_by_name("silent") == []
    frozen_clock.advance(RECONCILE_INTERVAL)
    indexer.tick()
    assert indexer.find_by_name("silent") == ["00_Inbox/silent.md"]
    write(vault, "00_Inbox/requested.md", "x\n")
    indexer.request_reconcile()
    indexer.tick()
    assert indexer.find_by_name("requested") == ["00_Inbox/requested.md"]


def test_events_lost_schedules_full_reconcile(indexer: Indexer, vault: Path) -> None:
    from watchdog.events import EventsLostEvent

    write(vault, "00_Inbox/lost.md", "x\n")
    indexer.event_handler().dispatch(EventsLostEvent(""))
    indexer.tick()
    assert indexer.find_by_name("lost") == ["00_Inbox/lost.md"]


def test_auto_mode_falls_back_to_poll_when_native_observer_fails(
    vault: Path,
    state_dir: Path,
    registry: ProfileRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_observer() -> object:
        raise OSError("no native watcher")

    monkeypatch.setattr(vault_indexer, "Observer", broken_observer)
    index = Indexer(vault, state_dir, registry, vault_id=VAULT_ID, watch_mode="auto")
    index.open()
    index.build()
    try:
        assert index.start_watching() == "poll"
        assert index.watch_mode == "poll"
    finally:
        index.close()


def test_poll_mode_watcher_indexes_new_file(
    vault: Path, state_dir: Path, registry: ProfileRegistry, frozen_clock: FrozenClock
) -> None:
    index = Indexer(
        vault,
        state_dir,
        registry,
        vault_id=VAULT_ID,
        watch_mode="poll",
        poll_timeout_s=0.1,
        tick_interval_s=0.05,
    )
    index.open()
    index.build()
    try:
        assert index.start_watching() == "poll"
        write(vault, "00_Inbox/polled.md", "polled\n")
        deadline = time.monotonic() + POLL_WAIT_S
        while time.monotonic() < deadline and not index.find_by_name("polled"):
            frozen_clock.advance(DEBOUNCE)
            time.sleep(POLL_STEP_S)
        assert index.find_by_name("polled") == ["00_Inbox/polled.md"]
    finally:
        index.close()


def test_profile_change_with_new_fingerprint_rebuilds(
    indexer: Indexer, registry: ProfileRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not indexer.on_profiles_changed()
    monkeypatch.setattr(registry, "active_id", lambda: "evidence-lab")
    assert indexer.on_profiles_changed()
    assert indexer.status == "ready"
    meta = dict(internal(indexer, "SELECT key, value FROM idx_meta"))
    assert meta["profile_fingerprint"] == indexer.profile_fingerprint()
