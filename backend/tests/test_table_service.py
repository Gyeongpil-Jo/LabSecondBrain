"""TableService: table queries and the cross-query presets (docs 05 3.8, 01 6)."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

from backend.core import clock
from backend.core.lineage_service import LineageService
from backend.core.note_file import UNCERTAIN
from backend.core.profile_loader import ProfileRegistry, QueryPreset
from backend.core.table_service import (
    ParamInvalidError,
    PresetNotFoundError,
    TableFilter,
    TableQuery,
    TableService,
    TableSort,
)
from backend.core.vault_indexer import (
    PRESET_MAX_ROWS,
    Indexer,
    PresetQueryError,
    QueryTimeoutError,
)
from backend.tests.conftest import FrozenClock

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_VAULT = REPO_ROOT / "sample_vault"
PROFILES_DIR = REPO_ROOT / "profiles"
BUILTIN_PROFILES = ("evidence-lab", "device-lineage-eln", "computational-sim")

# Seed notes for the ``note`` parameters of the built-in presets.
NOTE_PARAMS: dict[str, dict[str, str]] = {
    "sample_lineage": {"sample": "S-261006-01"},
    "concept_backlinks": {"concept": "Raman 2D band"},
    "flake_usage": {"flake": "hBN-F12"},
    "term_backlink_runs": {"term": "Fraunhofer pattern"},
    "system_lineage": {"system": "SYS-001"},
}
TABLE_RESULT_KINDS = ("table", "sql", "backlinks")

DEVICE_JJ = "14_Devices/G-JJ-003.md"
DEVICE_SQ = "14_Devices/G-SQ-001.md"


def _registry(base: Path, active: str) -> ProfileRegistry:
    (base / "user").mkdir(parents=True, exist_ok=True)
    (base / "state").mkdir(parents=True, exist_ok=True)
    return ProfileRegistry(
        PROFILES_DIR, base / "user", base / "state", active_profile=active, knap=None
    )


@pytest.fixture(scope="module")
def registries(tmp_path_factory: pytest.TempPathFactory) -> dict[str, ProfileRegistry]:
    base = tmp_path_factory.mktemp("registries")
    return {pid: _registry(base / pid, pid) for pid in BUILTIN_PROFILES}


@pytest.fixture(scope="module")
def seeded_indexer(
    tmp_path_factory: pytest.TempPathFactory,
    registries: dict[str, ProfileRegistry],
) -> Iterator[Indexer]:
    """The sample vault, indexed once for the read-only tests of this module."""
    base = tmp_path_factory.mktemp("seeded")
    vault = base / "vault"
    shutil.copytree(SAMPLE_VAULT, vault)
    index = Indexer(vault, base / "state", registries["device-lineage-eln"])
    index.open()
    index.build()
    yield index
    index.close()


def service_for(
    indexer: Indexer, registry: ProfileRegistry, **options: float
) -> TableService:
    return TableService(indexer, registry, LineageService(indexer, registry), **options)


@pytest.fixture
def device(
    seeded_indexer: Indexer, registries: dict[str, ProfileRegistry]
) -> TableService:
    return service_for(seeded_indexer, registries["device-lineage-eln"])


def write(vault: Path, rel: str, text: str) -> None:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def sql_preset(sql: str, **extra: object) -> QueryPreset:
    return QueryPreset.model_validate(
        {
            "id": "custom",
            "title": "Custom",
            "kind": "sql",
            "spec": {"sql": sql},
            **extra,
        }
    )


def names(result_rows: list[list[object]], column: int = 0) -> list[object]:
    cells = [row[column] for row in result_rows]
    return [cell["name"] if isinstance(cell, dict) else cell for cell in cells]


# --- types and queries ----------------------------------------------------------


def test_types_list_every_indexed_type_with_label_and_count(
    device: TableService,
) -> None:
    types = {item.type: item for item in device.types()}
    assert types["device"].count == 2
    assert types["device"].label == {"ko": "소자", "en": "Device"}
    assert types["device"].profile_id == "device-lineage-eln"
    assert types["run"].count == 4
    assert types["sample"].profile_id == "evidence-lab"


def test_query_declared_type_lists_declared_columns_first(
    device: TableService,
) -> None:
    result = device.query(TableQuery(type="device"))
    keys = [column.key for column in result.columns]
    assert keys == ["stack", "L", "W", "contact", "status", "death_cause"]
    columns = {column.key: column for column in result.columns}
    assert columns["L"].declared and columns["L"].unit == "nm"
    assert columns["L"].type == "number"
    assert result.total == 2 and not result.truncated
    jj = next(row for row in result.rows if row.path == DEVICE_JJ)
    assert jj.values["L"] == 350
    assert jj.values["stack"] == "[[STK-A]]"
    assert jj.type == "device"


def test_query_link_list_values_keep_brackets_in_order(device: TableService) -> None:
    result = device.query(TableQuery(type="stack", columns=("flakes", "success")))
    row = next(row for row in result.rows if row.name == "STK-A")
    assert row.values == {"flakes": ["[[hBN-F12]]", "[[Gr-F07]]"], "success": True}


def test_query_without_type_lists_all_notes_without_columns(
    device: TableService,
) -> None:
    result = device.query(TableQuery(type=None))
    assert result.columns == ()
    assert result.total == len(list(SAMPLE_VAULT.rglob("*.md")))
    assert all(row.values == {} for row in result.rows)


@pytest.mark.parametrize(
    ("table_filter", "expected"),
    [
        (TableFilter("status", "eq", "dead"), {"G-JJ-003"}),
        (TableFilter("status", "ne", "dead"), {"G-SQ-001"}),
        (TableFilter("L", "lt", 500), {"G-JJ-003"}),
        (TableFilter("L", "le", 350), {"G-JJ-003"}),
        (TableFilter("L", "gt", 350), {"G-SQ-001"}),
        (TableFilter("L", "ge", 350), {"G-JJ-003", "G-SQ-001"}),
        (TableFilter("contact", "contains", "Ti/Au"), {"G-JJ-003", "G-SQ-001"}),
        (TableFilter("stack", "eq", "STK-A"), {"G-JJ-003", "G-SQ-001"}),
        (TableFilter("death_cause", "exists", True), {"G-JJ-003"}),
        (TableFilter("death_cause", "exists", False), {"G-SQ-001"}),
        (TableFilter("name", "eq", "G-SQ-001"), {"G-SQ-001"}),
    ],
)
def test_query_each_filter_operator(
    device: TableService, table_filter: TableFilter, expected: set[str]
) -> None:
    result = device.query(TableQuery(type="device", filters=(table_filter,)))
    assert {row.name for row in result.rows} == expected


def test_query_filters_combine_with_and(device: TableService) -> None:
    filters = (
        TableFilter("kind", "eq", "IV-gate"),
        TableFilter("date", "ge", "2026-11-01"),
    )
    result = device.query(TableQuery(type="run", filters=filters))
    assert [row.name for row in result.rows] == ["2026-11-03 R01 G-SQ-001 gate sweep"]


def test_query_date_and_list_contains(device: TableService) -> None:
    result = device.query(
        TableQuery(
            type="cooldown", filters=(TableFilter("devices", "contains", "G-JJ-003"),)
        )
    )
    assert [row.name for row in result.rows] == ["CD-261024-01"]


@pytest.mark.parametrize(
    "table_filter",
    [
        TableFilter("contact", "lt", "x"),  # ordering on text
        TableFilter("L", "eq", "short"),  # not a number
        TableFilter("L", "contains", 3),  # contains on a number
        TableFilter("status", "exists", "yes"),  # exists takes a boolean
        TableFilter("status", "eq", ""),  # empty value: use exists
        TableFilter("status", "eq", ["dead"]),  # not a scalar
    ],
)
def test_query_operator_misfitting_the_type_raises_param_invalid(
    device: TableService, table_filter: TableFilter
) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        device.query(TableQuery(type="device", filters=(table_filter,)))
    assert caught.value.code == "param_invalid"
    assert caught.value.details is not None
    assert caught.value.details["field"] == table_filter.field


def test_query_huge_integer_filter_value_is_param_invalid(
    device: TableService,
) -> None:
    table_filter = TableFilter("L", "lt", 10**400)
    with pytest.raises(ParamInvalidError) as caught:
        device.query(TableQuery(type="device", filters=(table_filter,)))
    assert caught.value.details == {"field": "L"}


def test_query_unknown_field_is_empty_everywhere(device: TableService) -> None:
    absent = device.query(
        TableQuery(type="device", filters=(TableFilter("nope", "exists", False),))
    )
    present = device.query(
        TableQuery(type="device", filters=(TableFilter("nope", "eq", "x"),))
    )
    assert absent.total == 2 and present.total == 0


def test_query_sort_and_paging(device: TableService) -> None:
    query = TableQuery(type="run", sort=(TableSort("date", "desc"), TableSort("name")))
    result = device.query(query)
    assert [row.values["date"] for row in result.rows] == [
        "2026-11-03",
        "2026-10-28",
        "2026-10-26",
        "2026-10-26",
    ]
    page = device.query(
        TableQuery(type="run", sort=(TableSort("name"),), limit=2, offset=1)
    )
    assert page.total == 4 and page.truncated
    assert [row.name for row in page.rows] == [
        "2026-10-26 R02 G-JJ-003 Fraunhofer",
        "2026-10-28 R01 G-SQ-001 Shapiro",
    ]
    last = device.query(TableQuery(type="run", limit=2, offset=2))
    assert not last.truncated


# --- blank and uncertain values -------------------------------------------------

BLANK_DEVICES = {
    "14_Devices/G-BL-001.md": '---\ntype: device\nL: ""\nstatus: "bonded"\n---\n',
    "14_Devices/G-BL-002.md": '---\ntype: device\nL: "⟦?⟧"\nstatus: "⟦?⟧"\n---\n',
    "14_Devices/G-BL-003.md": "---\ntype: device\nstatus:\n---\n",
    "14_Devices/G-BL-004.md": (
        '---\ntype: device\nL: ""\nnotes:\n  - "checked"\n  - "⟦?⟧"\n  - ""\n---\n'
    ),
}
BLANKS = {"G-BL-001", "G-BL-002", "G-BL-003", "G-BL-004"}


@pytest.fixture
def blank_service(
    vault_dir: Path, state_dir: Path, registries: dict[str, ProfileRegistry]
) -> Iterator[TableService]:
    shutil.copytree(SAMPLE_VAULT, vault_dir, dirs_exist_ok=True)
    for rel, text in BLANK_DEVICES.items():
        write(vault_dir, rel, text)
    registry = registries["device-lineage-eln"]
    index = Indexer(vault_dir, state_dir, registry)
    index.open()
    index.build()
    yield service_for(index, registry)
    index.close()


@pytest.mark.parametrize(
    ("table_filter", "blank_included"),
    [
        (TableFilter("L", "eq", 350), False),
        (TableFilter("L", "ne", 350), True),
        (TableFilter("L", "lt", 10_000), False),
        (TableFilter("L", "ge", 0), False),
        (TableFilter("L", "exists", False), True),
        (TableFilter("L", "exists", True), False),
        (TableFilter("status", "ne", "dead"), True),
        (TableFilter("status", "eq", "bonded"), False),
    ],
)
def test_query_blank_and_uncertain_values_are_empty_for_every_operator(
    blank_service: TableService, table_filter: TableFilter, blank_included: bool
) -> None:
    result = blank_service.query(TableQuery(type="device", filters=(table_filter,)))
    found = {row.name for row in result.rows}
    if table_filter.field == "status" and table_filter.op == "eq":
        assert found == {"G-BL-001"}
        return
    if blank_included:
        assert {"G-BL-002", "G-BL-003"} <= found
    else:
        assert not found & {"G-BL-002", "G-BL-003"}


def test_query_blank_and_uncertain_values_sort_last_both_directions(
    blank_service: TableService,
) -> None:
    for direction in ("asc", "desc"):
        result = blank_service.query(
            TableQuery(type="device", sort=(TableSort("L", direction),))
        )
        order = [row.name for row in result.rows]
        assert set(order[-len(BLANKS) :]) == BLANKS
        assert order[:2] == (
            ["G-JJ-003", "G-SQ-001"] if direction == "asc" else ["G-SQ-001", "G-JJ-003"]
        )


def test_query_uncertain_value_shows_uncertain_marker(
    blank_service: TableService,
) -> None:
    result = blank_service.query(TableQuery(type="device", columns=("L", "status")))
    rows = {row.name: row.values for row in result.rows}
    assert rows["G-BL-002"] == {"L": UNCERTAIN, "status": UNCERTAIN}
    assert rows["G-BL-001"] == {"L": None, "status": "bonded"}
    assert rows["G-BL-003"] == {"L": None, "status": None}


def test_query_uncertain_list_item_shows_marker_at_its_position(
    blank_service: TableService,
) -> None:
    result = blank_service.query(TableQuery(type="device", columns=("notes",)))
    rows = {row.name: row.values for row in result.rows}
    assert rows["G-BL-004"] == {"notes": ["checked", UNCERTAIN, None]}


def test_query_uncertain_marker_still_filters_as_empty(
    blank_service: TableService,
) -> None:
    result = blank_service.query(
        TableQuery(
            type="device",
            columns=("L",),
            filters=(TableFilter("L", "exists", False),),
        )
    )
    rows = {row.name: row.values for row in result.rows}
    assert rows["G-BL-002"] == {"L": UNCERTAIN}


def test_query_uncertain_marker_sorts_last_both_directions(
    blank_service: TableService,
) -> None:
    for direction in ("asc", "desc"):
        result = blank_service.query(
            TableQuery(type="device", columns=("L",), sort=(TableSort("L", direction),))
        )
        values = [row.values["L"] for row in result.rows]
        assert values[:2] in ([350, 600], [600, 350])
        assert UNCERTAIN in values[2:]


def test_sql_preset_keeps_uncertain_value_null(blank_service: TableService) -> None:
    result = blank_service.run(
        sql_preset(
            "SELECT n.name, p.text FROM notes n JOIN props p ON p.note_id = n.note_id"
            " WHERE n.name = 'G-BL-002' AND p.key = 'L'"
        ),
        {},
    )
    assert result["rows"] == [["G-BL-002", None]]


# --- presets: the built-in profiles ---------------------------------------------


def _builtin_cases() -> list[tuple[str, str]]:
    """(profile id, preset id) of every built-in preset, read from the YAML."""
    cases = []
    for profile_id in BUILTIN_PROFILES:
        text = (PROFILES_DIR / profile_id / "profile.yaml").read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        cases.extend((profile_id, preset["id"]) for preset in data["query_presets"])
    return cases


BUILTIN_PRESETS = _builtin_cases()


def test_builtin_profiles_declare_presets() -> None:
    assert len(BUILTIN_PRESETS) == 16


@pytest.mark.parametrize(("profile_id", "preset_id"), BUILTIN_PRESETS)
def test_every_builtin_preset_runs_and_returns_preset_result_shape(
    seeded_indexer: Indexer,
    registries: dict[str, ProfileRegistry],
    profile_id: str,
    preset_id: str,
) -> None:
    service = service_for(seeded_indexer, registries[profile_id])
    result = service.run_preset(preset_id, NOTE_PARAMS.get(preset_id, {}))
    if result["kind"] == "lineage":
        assert set(result) == {"kind", "root", "graph"}
        assert result["graph"]["nodes"]
        return
    assert result["kind"] in TABLE_RESULT_KINDS
    assert set(result) == {"kind", "columns", "rows", "total", "truncated", "view"}
    columns = result["columns"]
    assert all(set(c) == {"key", "label", "type", "note"} for c in columns)
    assert all(len(row) == len(columns) for row in result["rows"])
    assert result["total"] >= len(result["rows"])
    assert result["truncated"] is False
    for index, column in enumerate(columns):
        if column["note"]:
            for row in result["rows"]:
                cell = row[index]
                assert cell is None or set(cell) == {"name", "path"}


def test_top_icrn_short_ranks_g_jj_003_first(device: TableService) -> None:
    result = device.run_preset("top_icrn_short", {})
    assert [c["key"] for c in result["columns"]] == [
        "device",
        "L_nm",
        "IcRn_max_uV",
        "runs",
    ]
    first = result["rows"][0]
    assert first[0] == {"name": "G-JJ-003", "path": DEVICE_JJ}
    assert first[1] == 350
    assert first[2] == pytest.approx(144.7793152051884)
    assert result["columns"][0]["note"] is True
    assert result["view"] == {"type": "table"}


def test_flake_usage_lineage_preset_returns_seed_notes(device: TableService) -> None:
    result = device.run_preset("flake_usage", {"flake": "hBN-F12"})
    assert result["root"] == "12_Flakes/hBN-F12.md"
    assert {node["path"] for node in result["graph"]["nodes"]} == {
        "12_Flakes/hBN-F12.md",
        "13_Stacks/STK-A.md",
        DEVICE_JJ,
        DEVICE_SQ,
    }


def test_fraunhofer_backlinks_preset_returns_seed_run(device: TableService) -> None:
    result = device.run_preset("term_backlink_runs", {"term": "Fraunhofer pattern"})
    assert [c["key"] for c in result["columns"]] == [
        "note",
        "type",
        "link",
        "device",
        "kind",
        "date",
    ]
    assert result["rows"] == [
        [
            {
                "name": "2026-10-26 R02 G-JJ-003 Fraunhofer",
                "path": "22_Runs/2026-10-26 R02 G-JJ-003 Fraunhofer.md",
            },
            "run",
            "body",
            "[[G-JJ-003]]",
            "Fraunhofer",
            "2026-10-26",
        ]
    ]
    assert result["view"] is None


def test_note_param_accepts_a_vault_path(device: TableService) -> None:
    result = device.run_preset("flake_usage", {"flake": "12_Flakes/hBN-F12.md"})
    assert result["root"] == "12_Flakes/hBN-F12.md"


def test_death_causes_groups_dead_devices_for_bar_view(device: TableService) -> None:
    result = device.run_preset("death_causes", {})
    assert result["view"] == {"type": "bar", "x": "death_cause", "y": "devices"}
    assert result["rows"] == [["와이어 재본딩 중 정전기 방전으로 게이트 누설", 1]]
    assert result["columns"][1] == {
        "key": "devices",
        "label": "devices",
        "type": "number",
        "note": False,
    }


def test_yield_presets_count_stacks(device: TableService) -> None:
    thickness = device.run_preset("yield_by_hbn_thickness", {})
    assert thickness["rows"] == [[15, 1, 1, 100.0], [25, 1, 0, 0.0]]
    protocol = device.run_preset("yield_by_protocol", {})
    assert protocol["rows"][0][0] == {
        "name": "PRT-stack-v2",
        "path": "11_Protocols/PRT-stack-v2.md",
    }
    assert protocol["rows"][0][3:] == [2, 1, 50.0]


def test_table_preset_columns_render_names_and_links_as_note_cells(
    seeded_indexer: Indexer, registries: dict[str, ProfileRegistry]
) -> None:
    service = service_for(seeded_indexer, registries["evidence-lab"])
    result = service.run_preset("pending_analysis", {})
    keys = [column["key"] for column in result["columns"]]
    assert keys == ["name", "technique", "sample", "date", "raw_path"]
    notes = {c["key"]: c["note"] for c in result["columns"]}
    assert notes["name"] and notes["sample"] and not notes["technique"]
    dates = [row[3] for row in result["rows"]]
    assert dates == sorted(dates, reverse=True)
    sample = result["rows"][0][2]
    assert sample["path"] is not None and sample["path"].startswith("10_Samples/")


def test_group_by_avg_aggregate(
    seeded_indexer: Indexer, registries: dict[str, ProfileRegistry]
) -> None:
    service = service_for(seeded_indexer, registries["computational-sim"])
    result = service.run_preset("walltime_by_host", {})
    assert result["rows"] == [["cluster-a", 3.2], ["cluster-b", 2.7]]


# --- presets: parameters --------------------------------------------------------


def test_presets_list_has_preset_info_shape(device: TableService) -> None:
    listing = device.presets()
    assert listing["profile_id"] == "device-lineage-eln"
    items = {item["id"]: item for item in listing["items"]}
    top = items["top_icrn_short"]
    assert top["kind"] == "sql"
    assert top["title"] == {
        "ko": "짧은 소자의 IcRn 상위",
        "en": "Top IcRn of short devices",
    }
    assert top["params"][1] == {
        "name": "top_n",
        "label": {"ko": "상위 개수", "en": "Top N"},
        "type": "integer",
        "default": 5,
        "required": True,
        "values": None,
        "note_types": None,
        "min": 1,
        "max": None,
    }
    assert items["flake_usage"]["view"] is None
    assert items["death_causes"]["description"] is None


@pytest.mark.parametrize(
    ("preset_id", "params", "param"),
    [
        ("top_icrn_short", {"top_n": 0}, "top_n"),  # below min
        ("top_icrn_short", {"top_n": 2.5}, "top_n"),  # not an integer
        ("top_icrn_short", {"max_L": "big"}, "max_L"),  # not a number
        ("top_icrn_short", {"other": 1}, "other"),  # not declared
        ("flake_usage", {}, "flake"),  # required, no default
        ("flake_usage", {"flake": "no-such-note"}, "flake"),  # unresolved
        ("flake_usage", {"flake": "G-JJ-003"}, "flake"),  # wrong note type
        ("yield_by_hbn_thickness", {"material": 5}, "material"),  # not text
    ],
)
def test_bad_parameter_raises_param_invalid_naming_it(
    device: TableService, preset_id: str, params: dict[str, object], param: str
) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        device.run_preset(preset_id, params)
    assert caught.value.details == {"param": param}


@pytest.mark.parametrize(
    ("params", "param"),
    [
        ({"max_L": 10**400}, "max_L"),  # no float holds it
        ({"max_L": -(10**5000)}, "max_L"),  # past Python's int-to-text limit
        ({"top_n": 2**63}, "top_n"),  # past SQLite's 64-bit integers
    ],
    ids=["e400", "e5000", "int64"],
)
def test_run_preset_huge_integer_param_is_param_invalid(
    device: TableService, params: dict[str, object], param: str
) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        device.run_preset("top_icrn_short", params)
    assert caught.value.details == {"param": param}


def test_run_preset_large_integer_number_param_is_bound_as_float(
    device: TableService,
) -> None:
    huge = device.run_preset("top_icrn_short", {"max_L": 10**30})
    large = device.run_preset("top_icrn_short", {"max_L": 1e30})
    assert huge["rows"] == large["rows"]
    assert [row[0]["name"] for row in huge["rows"]] == ["G-JJ-003"]


def test_unknown_preset_raises_preset_not_found(device: TableService) -> None:
    with pytest.raises(PresetNotFoundError) as caught:
        device.run_preset("nope", {})
    assert caught.value.code == "preset_not_found"


def test_sql_parameters_are_bound_never_interpolated(device: TableService) -> None:
    hostile = "hBN' OR '1'='1"
    result = device.run_preset("yield_by_hbn_thickness", {"material": hostile})
    assert result["rows"] == []
    echoed = device.run(
        sql_preset(
            "SELECT :material AS material",
            params=[{"name": "material", "type": "text"}],
        ),
        {"material": hostile + " -- :other"},
    )
    assert echoed["rows"] == [[hostile + " -- :other"]]


def test_note_parameter_binds_note_id(device: TableService) -> None:
    preset = sql_preset(
        "SELECT name FROM notes WHERE note_id = :device",
        params=[{"name": "device", "type": "note", "note_types": ["device"]}],
    )
    result = device.run(preset, {"device": "G-SQ-001"})
    assert result["rows"] == [["G-SQ-001"]]


# --- presets: the SQL guarantees ------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM idx_files",
        "SELECT raw FROM idx_props",
        "SELECT name FROM sqlite_master",
        "WITH x AS (SELECT 1) DELETE FROM notes",
        "SELECT 1; DROP TABLE idx_files",
        "UPDATE notes SET name = 'x'",
        "PRAGMA table_info(notes)",
    ],
)
def test_sql_preset_cannot_write_or_read_outside_the_views(
    device: TableService, seeded_indexer: Indexer, sql: str
) -> None:
    with pytest.raises(PresetQueryError):
        device.run(sql_preset(sql), {})
    assert device.query(TableQuery(type="device")).total == 2


def test_sql_preset_stops_at_row_limit(device: TableService) -> None:
    result = device.run(
        sql_preset(
            "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r"
            " WHERE n < 6000) SELECT n FROM r"
        ),
        {},
    )
    assert len(result["rows"]) == PRESET_MAX_ROWS
    assert result["truncated"] is True
    assert result["columns"] == [
        {"key": "n", "label": "n", "type": "number", "note": False}
    ]


def test_sql_preset_stops_at_time_limit(
    device: TableService, frozen_clock: FrozenClock
) -> None:
    start = frozen_clock.now

    def ticking() -> datetime:
        frozen_clock.advance(timedelta(milliseconds=100))
        return frozen_clock.now

    clock.set_clock(ticking)
    try:
        with pytest.raises(QueryTimeoutError):
            device.run(
                sql_preset(
                    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r)"
                    " SELECT COUNT(*) FROM r"
                ),
                {},
            )
    finally:
        clock.set_clock(frozen_clock)
    assert frozen_clock.now - start >= timedelta(seconds=2)
