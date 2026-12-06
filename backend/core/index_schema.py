"""The SQLite index schema (docs 02 9.1, 9.2) as constants, free of side effects.

``INDEX_DDL`` creates the internal ``idx_`` tables, their indexes and the three
documented views. Only the views ``notes``, ``props`` and ``links`` are a contract
(02 9.2); the ``idx_`` tables are internal and may change.

``VIEW_SCHEMA`` creates the same three views empty and without any ``idx_`` table,
so a profile's SQL presets can be prepared before an index exists (01 1.2 stage
two). ``VIEW_COLUMNS`` is the single list of view columns both are built from.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

SCHEMA_VERSION: Final = "1"

META_SCHEMA_VERSION: Final = "schema_version"
META_VAULT_ID: Final = "vault_id"
META_PROFILE_FINGERPRINT: Final = "profile_fingerprint"

NOTES_VIEW: Final = "notes"
PROPS_VIEW: Final = "props"
LINKS_VIEW: Final = "links"
VIEW_NAMES: Final = frozenset({NOTES_VIEW, PROPS_VIEW, LINKS_VIEW})

PROP_TYPES: Final = (
    "text",
    "number",
    "date",
    "datetime",
    "bool",
    "enum",
    "link",
    "path",
)
LINK_KINDS: Final = ("property", "body", "embed")
FM_STATES: Final = ("ok", "none", "error")

# (column, SQL type) of each view, in the documented order (02 9.2).
VIEW_COLUMNS: Final[Mapping[str, tuple[tuple[str, str], ...]]] = {
    NOTES_VIEW: (
        ("note_id", "INTEGER"),
        ("path", "TEXT"),
        ("name", "TEXT"),
        ("type", "TEXT"),
        ("title", "TEXT"),
        ("mtime", "TEXT"),
    ),
    PROPS_VIEW: (
        ("note_id", "INTEGER"),
        ("key", "TEXT"),
        ("type", "TEXT"),
        ("text", "TEXT"),
        ("num", "REAL"),
        ("idx", "INTEGER"),
    ),
    LINKS_VIEW: (
        ("src_id", "INTEGER"),
        ("dst_name", "TEXT"),
        ("dst_id", "INTEGER"),
        ("field", "TEXT"),
        ("kind", "TEXT"),
    ),
}

# The internal table behind each view and the columns the view reads from it.
# The preset authorizer allows reads of exactly these through the view.
VIEW_SOURCES: Final[Mapping[str, tuple[str, frozenset[str]]]] = {
    NOTES_VIEW: (
        "idx_files",
        frozenset({"id", "path", "name", "type", "title", "mtime", "ext"}),
    ),
    PROPS_VIEW: (
        "idx_props",
        frozenset({"file_id", "key", "type", "text", "num", "idx"}),
    ),
    LINKS_VIEW: (
        "idx_links",
        frozenset({"src_id", "dst_name", "dst_file_id", "field", "kind"}),
    ),
}


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


_TABLES: Final = (
    "CREATE TABLE idx_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT",
    "CREATE TABLE idx_files ("
    " id INTEGER PRIMARY KEY,"
    " path TEXT NOT NULL UNIQUE, path_raw TEXT NOT NULL,"
    " path_key TEXT NOT NULL, name_key TEXT NOT NULL,"
    " folder TEXT NOT NULL, name TEXT NOT NULL, ext TEXT NOT NULL,"
    " size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, mtime TEXT NOT NULL,"
    " sha256 TEXT,"
    " type TEXT, title TEXT,"
    f" fm_state TEXT CHECK (fm_state IN ({_in_list(FM_STATES)})),"
    " fm_error TEXT, generated_by TEXT"
    ") STRICT",
    "CREATE TABLE idx_props ("
    " file_id INTEGER NOT NULL REFERENCES idx_files(id) ON DELETE CASCADE,"
    " key TEXT NOT NULL, idx INTEGER,"
    f" type TEXT NOT NULL CHECK (type IN ({_in_list(PROP_TYPES)})),"
    " text TEXT, num REAL, raw TEXT NOT NULL, issue TEXT"
    ") STRICT",
    "CREATE UNIQUE INDEX idx_props_pk ON idx_props(file_id, key, COALESCE(idx, -1))",
    "CREATE TABLE idx_links ("
    " src_id INTEGER NOT NULL REFERENCES idx_files(id) ON DELETE CASCADE,"
    " ord INTEGER NOT NULL, line INTEGER,"
    " dst_name TEXT NOT NULL, dst_key TEXT NOT NULL,"
    " subpath TEXT, display TEXT, field TEXT,"
    f" kind TEXT NOT NULL CHECK (kind IN ({_in_list(LINK_KINDS)})),"
    " dst_file_id INTEGER REFERENCES idx_files(id) ON DELETE SET NULL,"
    " ambiguous INTEGER NOT NULL DEFAULT 0,"
    " PRIMARY KEY (src_id, ord)"
    ") STRICT, WITHOUT ROWID",
    "CREATE VIRTUAL TABLE idx_fts USING fts5("
    "name, title, props, body, tokenize = 'trigram')",
)

_INDEXES: Final = (
    "CREATE INDEX idx_files_name_key ON idx_files(name_key)",
    "CREATE INDEX idx_files_path_key ON idx_files(path_key)",
    "CREATE INDEX idx_files_type ON idx_files(type)",
    "CREATE INDEX idx_props_key_text ON idx_props(key, text)",
    "CREATE INDEX idx_props_key_num ON idx_props(key, num)",
    "CREATE INDEX idx_links_dst_key ON idx_links(dst_key)",
    "CREATE INDEX idx_links_dst_file_id ON idx_links(dst_file_id)",
    "CREATE INDEX idx_links_field_dst ON idx_links(field, dst_file_id)",
)

VIEW_DDL: Final = (
    "CREATE VIEW notes AS SELECT id AS note_id, path, name, type, title, mtime"
    " FROM idx_files WHERE ext = 'md'",
    "CREATE VIEW props AS SELECT file_id AS note_id, key, type, text, num, idx"
    " FROM idx_props",
    "CREATE VIEW links AS SELECT src_id, dst_name, dst_file_id AS dst_id, field,"
    " kind FROM idx_links",
)

INDEX_DDL: Final = _TABLES + _INDEXES + VIEW_DDL


def _empty_view(name: str) -> str:
    columns = ", ".join(
        f"CAST(NULL AS {sql_type}) AS {column}"
        for column, sql_type in VIEW_COLUMNS[name]
    )
    return f"CREATE VIEW {name} AS SELECT {columns} WHERE 0"


# The three views with their documented columns and no rows (01 1.2 stage two).
VIEW_SCHEMA: Final = tuple(_empty_view(name) for name in VIEW_COLUMNS)
