"""TableService: table queries and the cross-query presets (docs 05 3.8, 01 6).

The read-only tests index a copy of ``sample_vault/`` under ``computational-sim``.
Preset kinds the built-in profile does not declare (``sql``, ``backlinks``, a
lineage with ``include_types``, a table with ``where``) run as presets defined
here over the same seed notes.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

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
    preset_info,
)
from backend.core.vault_indexer import (
    PRESET_MAX_ROWS,
    Indexer,
    PresetQueryError,
    QueryTimeoutError,
)
from backend.tests.conftest import BUILTIN_PROFILE_ID, FrozenClock

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_VAULT = REPO_ROOT / "sample_vault"
PROFILES_DIR = REPO_ROOT / "profiles"
BUILTIN_PROFILES = (BUILTIN_PROFILE_ID,)

# Seed notes for the ``note`` parameters of the built-in presets.
NOTE_PARAMS: dict[str, dict[str, str]] = {
    "system_lineage": {"system": "SYS-001"},
}
TABLE_RESULT_KINDS = ("table", "sql", "backlinks")

SYSTEM_1 = "17_Systems/SYS-001.md"
INPUT_1 = "18_Sim_Inputs/INP-261110-01.md"
INPUT_2 = "18_Sim_Inputs/INP-261110-02.md"
RUN_1 = "25_Sim_Runs/SIM-261112-01.md"
ANALYSIS = "35_Sim_Analysis/SAN-261115-01.md"
RUN_1_RG_MEAN: Final = 2.7230392642942824
CONCEPTS_BY_NAME: Final = [
    "Heat capacity from fluctuations",
    "Isothermal compressibility",
    "Radius of gyration",
    "RMSD",
]

# Presets of kinds ``computational-sim`` does not declare, over the seed notes.
RUN_RANK: Final = QueryPreset.model_validate(
    {
        "id": "rg_rank",
        "title": {"ko": "회전 반경 상위 계", "en": "Top systems by radius of gyration"},
        "kind": "sql",
        "params": [
            {
                "name": "max_rg",
                "label": {"ko": "최대 회전 반경 (nm)", "en": "Max Rg (nm)"},
                "type": "number",
                "default": 5,
                "required": True,
            },
            {
                "name": "top_n",
                "label": {"ko": "상위 개수", "en": "Top N"},
                "type": "integer",
                "default": 5,
                "required": True,
                "min": 1,
            },
        ],
        "spec": {
            "sql": (
                "SELECT s.name AS system, MAX(pr.num) AS rg_max_nm, COUNT(*) AS runs"
                " FROM notes s"
                " JOIN links li ON li.dst_id = s.note_id AND li.kind = 'property'"
                " AND li.field = 'system'"
                " JOIN notes i ON i.note_id = li.src_id AND i.type = 'sim_input'"
                " JOIN links lr ON lr.dst_id = i.note_id AND lr.kind = 'property'"
                " AND lr.field = 'input'"
                " JOIN notes r ON r.note_id = lr.src_id AND r.type = 'sim_run'"
                " JOIN props pr ON pr.note_id = r.note_id AND pr.key = 'rg_mean'"
                " AND pr.num IS NOT NULL"
                " WHERE s.type = 'system' AND pr.num < :max_rg"
                " GROUP BY s.note_id, s.name ORDER BY rg_max_nm DESC, s.name"
                " LIMIT :top_n"
            ),
            "note_columns": ["system"],
        },
        "view": {"type": "table"},
    }
)
FORCE_FIELD_SYSTEMS: Final = QueryPreset.model_validate(
    {
        "id": "force_field_systems",
        "title": "Systems of a force field",
        "kind": "sql",
        "params": [
            {"name": "force_field", "type": "text", "default": "CHARMM36m"},
        ],
        "spec": {
            "sql": (
                "SELECT s.name FROM notes s JOIN props p ON p.note_id = s.note_id"
                " AND p.key = 'force_field' AND p.text = :force_field"
                " WHERE s.type = 'system'"
            )
        },
    }
)
RUN_LINEAGE: Final = QueryPreset.model_validate(
    {
        "id": "run_lineage",
        "title": "Run lineage",
        "kind": "lineage",
        "params": [
            {
                "name": "system",
                "type": "note",
                "note_types": ["system"],
                "required": True,
            }
        ],
        "spec": {
            "root_param": "system",
            "direction": "descendants",
            "include_types": ["system", "sim_input", "sim_run"],
        },
    }
)
TERM_RUNS: Final = QueryPreset.model_validate(
    {
        "id": "term_runs",
        "title": "Runs linking a term",
        "kind": "backlinks",
        "params": [{"name": "term", "type": "note", "required": True}],
        "spec": {
            "target_param": "term",
            "source_types": ["sim_run"],
            "columns": ["input", "kind", "date"],
        },
    }
)
PROCESSED_QUALITY: Final = QueryPreset.model_validate(
    {
        "id": "processed_quality",
        "title": "Processed runs by quality",
        "kind": "table",
        "spec": {
            "entity": "sim_run",
            "where": "status == processed",
            "group_by": "quality",
            "aggregates": [{"fn": "count", "as": "runs"}],
            "sort": [{"by": "runs", "dir": "desc"}],
        },
        "view": {"type": "bar", "x": "quality", "y": "runs"},
    }
)
RG_BY_DATA_PATH: Final = QueryPreset.model_validate(
    {
        "id": "rg_by_data_path",
        "title": "Mean radius of gyration by data file",
        "kind": "table",
        "spec": {
            "entity": "sim_run",
            "group_by": "data_path",
            "aggregates": [{"fn": "avg", "field": "rg_mean", "as": "rg"}],
        },
    }
)
INLINE_PRESETS: Final = {
    preset.id: preset
    for preset in (
        RUN_RANK,
        FORCE_FIELD_SYSTEMS,
        RUN_LINEAGE,
        TERM_RUNS,
        PROCESSED_QUALITY,
        RG_BY_DATA_PATH,
    )
}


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
    index = Indexer(vault, base / "state", registries[BUILTIN_PROFILE_ID])
    index.open()
    index.build()
    yield index
    index.close()


def service_for(
    indexer: Indexer, registry: ProfileRegistry, **options: float
) -> TableService:
    return TableService(indexer, registry, LineageService(indexer, registry), **options)


@pytest.fixture
def sim(
    seeded_indexer: Indexer, registries: dict[str, ProfileRegistry]
) -> TableService:
    return service_for(seeded_indexer, registries[BUILTIN_PROFILE_ID])


def run_named(
    service: TableService, preset_id: str, params: dict[str, object]
) -> dict[str, object]:
    """A preset defined in this module, else one of the active profile."""
    preset = INLINE_PRESETS.get(preset_id)
    if preset is None:
        return service.run_preset(preset_id, params)  # type: ignore[arg-type]
    return service.run(preset, params)  # type: ignore[arg-type]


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
    sim: TableService,
) -> None:
    types = {item.type: item for item in sim.types()}
    assert types["sim_run"].count == 2
    assert types["sim_run"].label == {"ko": "시뮬레이션 런", "en": "Simulation run"}
    assert types["sim_run"].profile_id == BUILTIN_PROFILE_ID
    assert types["concept"].count == 4
    candidate = types["ppt_link_candidate"]
    assert (candidate.count, candidate.label, candidate.profile_id) == (1, None, None)


def test_query_declared_type_lists_declared_columns_first(
    sim: TableService,
) -> None:
    result = sim.query(TableQuery(type="sim_input"))
    keys = [column.key for column in result.columns]
    assert keys == [
        "system",
        "date",
        "ensemble",
        "temperature_K",
        "pressure_bar",
        "thermostat",
        "barostat",
        "timestep_fs",
        "n_steps",
        "input_path",
    ]
    columns = {column.key: column for column in result.columns}
    assert columns["temperature_K"].declared
    assert columns["temperature_K"].unit == "K"
    assert columns["temperature_K"].type == "number"
    assert result.total == 2 and not result.truncated
    first = next(row for row in result.rows if row.path == INPUT_1)
    assert first.values["temperature_K"] == 298
    assert first.values["system"] == "[[SYS-001]]"
    assert first.type == "sim_input"


def test_query_link_list_values_keep_brackets_in_order(sim: TableService) -> None:
    result = sim.query(TableQuery(type="project", columns=("key_concepts", "status")))
    [row] = result.rows
    assert row.values == {
        "key_concepts": [
            "[[RMSD]]",
            "[[Radius of gyration]]",
            "[[Heat capacity from fluctuations]]",
            "[[Isothermal compressibility]]",
        ],
        "status": "active",
    }


def test_query_without_type_lists_all_notes_without_columns(
    sim: TableService,
) -> None:
    result = sim.query(TableQuery(type=None))
    assert result.columns == ()
    assert result.total == len(list(SAMPLE_VAULT.rglob("*.md")))
    assert all(row.values == {} for row in result.rows)


@pytest.mark.parametrize(
    ("table_filter", "expected"),
    [
        (TableFilter("status", "eq", "processed"), {"SIM-261112-01"}),
        (TableFilter("status", "ne", "processed"), {"SIM-261112-02"}),
        (TableFilter("rg_mean", "lt", 3), {"SIM-261112-01"}),
        (TableFilter("rg_mean", "le", RUN_1_RG_MEAN), {"SIM-261112-01"}),
        (TableFilter("rg_mean", "gt", 3), set()),
        (TableFilter("date", "ge", "2026-11-12"), {"SIM-261112-01", "SIM-261112-02"}),
        (
            TableFilter("observable", "contains", "kJmol"),
            {"SIM-261112-01", "SIM-261112-02"},
        ),
        (TableFilter("input", "eq", "INP-261110-02"), {"SIM-261112-02"}),
        (TableFilter("quality", "exists", True), {"SIM-261112-01"}),
        (TableFilter("quality", "exists", False), {"SIM-261112-02"}),
        (TableFilter("name", "eq", "SIM-261112-02"), {"SIM-261112-02"}),
    ],
)
def test_query_each_filter_operator(
    sim: TableService, table_filter: TableFilter, expected: set[str]
) -> None:
    result = sim.query(TableQuery(type="sim_run", filters=(table_filter,)))
    assert {row.name for row in result.rows} == expected


def test_query_filters_combine_with_and(sim: TableService) -> None:
    filters = (
        TableFilter("ensemble", "eq", "NPT"),
        TableFilter("system", "eq", "SYS-002"),
    )
    result = sim.query(TableQuery(type="sim_input", filters=filters))
    assert [row.name for row in result.rows] == ["INP-261110-02"]


def test_query_date_and_list_contains(sim: TableService) -> None:
    result = sim.query(
        TableQuery(
            type="sim_analysis",
            filters=(
                TableFilter("runs", "contains", "SIM-261112-02"),
                TableFilter("date", "ge", "2026-11-15"),
            ),
        )
    )
    assert [row.name for row in result.rows] == ["SAN-261115-01"]


@pytest.mark.parametrize(
    "table_filter",
    [
        TableFilter("thermostat", "lt", "x"),  # ordering on text
        TableFilter("temperature_K", "eq", "warm"),  # not a number
        TableFilter("temperature_K", "contains", 3),  # contains on a number
        TableFilter("ensemble", "exists", "yes"),  # exists takes a boolean
        TableFilter("ensemble", "eq", ""),  # empty value: use exists
        TableFilter("ensemble", "eq", ["NPT"]),  # not a scalar
    ],
)
def test_query_operator_misfitting_the_type_raises_param_invalid(
    sim: TableService, table_filter: TableFilter
) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        sim.query(TableQuery(type="sim_input", filters=(table_filter,)))
    assert caught.value.code == "param_invalid"
    assert caught.value.details is not None
    assert caught.value.details["field"] == table_filter.field


def test_query_huge_integer_filter_value_is_param_invalid(
    sim: TableService,
) -> None:
    table_filter = TableFilter("temperature_K", "lt", 10**400)
    with pytest.raises(ParamInvalidError) as caught:
        sim.query(TableQuery(type="sim_input", filters=(table_filter,)))
    assert caught.value.details == {"field": "temperature_K"}


def test_query_unknown_field_is_empty_everywhere(sim: TableService) -> None:
    absent = sim.query(
        TableQuery(type="sim_input", filters=(TableFilter("nope", "exists", False),))
    )
    present = sim.query(
        TableQuery(type="sim_input", filters=(TableFilter("nope", "eq", "x"),))
    )
    assert absent.total == 2 and present.total == 0


def test_query_sort_and_paging(sim: TableService) -> None:
    query = TableQuery(
        type=None,
        columns=("date",),
        sort=(TableSort("date", "desc"), TableSort("name")),
    )
    result = sim.query(query)
    assert [(row.name, row.values["date"]) for row in result.rows[:5]] == [
        ("SAN-261115-01", "2026-11-15"),
        ("SIM-261112-01", "2026-11-12"),
        ("SIM-261112-02", "2026-11-12"),
        ("INP-261110-01", "2026-11-10"),
        ("INP-261110-02", "2026-11-10"),
    ]
    page = sim.query(
        TableQuery(type="concept", sort=(TableSort("name"),), limit=2, offset=1)
    )
    assert page.total == 4 and page.truncated
    every = sim.query(TableQuery(type="concept", sort=(TableSort("name"),)))
    assert [row.name for row in page.rows] == [row.name for row in every.rows][1:3]
    assert [row.name for row in every.rows] == CONCEPTS_BY_NAME
    last = sim.query(TableQuery(type="concept", limit=2, offset=2))
    assert not last.truncated


# --- blank and uncertain values -------------------------------------------------

BLANK_INPUTS = {
    "18_Sim_Inputs/INP-261111-01.md": (
        '---\ntype: sim_input\ntemperature_K: ""\nensemble: "NVT"\n---\n'
    ),
    "18_Sim_Inputs/INP-261111-02.md": (
        '---\ntype: sim_input\ntemperature_K: "⟦?⟧"\nensemble: "⟦?⟧"\n---\n'
    ),
    "18_Sim_Inputs/INP-261111-03.md": "---\ntype: sim_input\nensemble:\n---\n",
    "18_Sim_Inputs/INP-261111-04.md": (
        '---\ntype: sim_input\ntemperature_K: ""\n'
        'notes:\n  - "checked"\n  - "⟦?⟧"\n  - ""\n---\n'
    ),
}
BLANKS = {"INP-261111-01", "INP-261111-02", "INP-261111-03", "INP-261111-04"}
WARM_INPUT = (
    "18_Sim_Inputs/INP-261111-05.md",
    '---\ntype: sim_input\ntemperature_K: 310\nensemble: "NPT"\n---\n',
)
"""One more filled value, so the sort direction shows among the filled values."""


@pytest.fixture
def blank_service(
    vault_dir: Path, state_dir: Path, registries: dict[str, ProfileRegistry]
) -> Iterator[TableService]:
    shutil.copytree(SAMPLE_VAULT, vault_dir, dirs_exist_ok=True)
    for rel, text in [*BLANK_INPUTS.items(), WARM_INPUT]:
        write(vault_dir, rel, text)
    registry = registries[BUILTIN_PROFILE_ID]
    index = Indexer(vault_dir, state_dir, registry)
    index.open()
    index.build()
    yield service_for(index, registry)
    index.close()


@pytest.mark.parametrize(
    ("table_filter", "blank_included"),
    [
        (TableFilter("temperature_K", "eq", 298), False),
        (TableFilter("temperature_K", "ne", 298), True),
        (TableFilter("temperature_K", "lt", 10_000), False),
        (TableFilter("temperature_K", "ge", 0), False),
        (TableFilter("temperature_K", "exists", False), True),
        (TableFilter("temperature_K", "exists", True), False),
        (TableFilter("ensemble", "ne", "NPT"), True),
        (TableFilter("ensemble", "eq", "NVT"), False),
    ],
)
def test_query_blank_and_uncertain_values_are_empty_for_every_operator(
    blank_service: TableService, table_filter: TableFilter, blank_included: bool
) -> None:
    result = blank_service.query(TableQuery(type="sim_input", filters=(table_filter,)))
    found = {row.name for row in result.rows}
    if table_filter.field == "ensemble" and table_filter.op == "eq":
        assert found == {"INP-261111-01"}
        return
    if blank_included:
        assert {"INP-261111-02", "INP-261111-03"} <= found
    else:
        assert not found & {"INP-261111-02", "INP-261111-03"}


def test_query_blank_and_uncertain_values_sort_last_both_directions(
    blank_service: TableService,
) -> None:
    for direction in ("asc", "desc"):
        result = blank_service.query(
            TableQuery(type="sim_input", sort=(TableSort("temperature_K", direction),))
        )
        order = [row.name for row in result.rows]
        assert set(order[-len(BLANKS) :]) == BLANKS
        filled = [row.values["temperature_K"] for row in result.rows[:3]]
        assert filled == ([298, 298, 310] if direction == "asc" else [310, 298, 298])


def test_query_uncertain_value_shows_uncertain_marker(
    blank_service: TableService,
) -> None:
    result = blank_service.query(
        TableQuery(type="sim_input", columns=("temperature_K", "ensemble"))
    )
    rows = {row.name: row.values for row in result.rows}
    assert rows["INP-261111-02"] == {"temperature_K": UNCERTAIN, "ensemble": UNCERTAIN}
    assert rows["INP-261111-01"] == {"temperature_K": None, "ensemble": "NVT"}
    assert rows["INP-261111-03"] == {"temperature_K": None, "ensemble": None}


def test_query_uncertain_list_item_shows_marker_at_its_position(
    blank_service: TableService,
) -> None:
    result = blank_service.query(TableQuery(type="sim_input", columns=("notes",)))
    rows = {row.name: row.values for row in result.rows}
    assert rows["INP-261111-04"] == {"notes": ["checked", UNCERTAIN, None]}


def test_query_uncertain_marker_still_filters_as_empty(
    blank_service: TableService,
) -> None:
    result = blank_service.query(
        TableQuery(
            type="sim_input",
            columns=("temperature_K",),
            filters=(TableFilter("temperature_K", "exists", False),),
        )
    )
    rows = {row.name: row.values for row in result.rows}
    assert rows["INP-261111-02"] == {"temperature_K": UNCERTAIN}


def test_query_uncertain_marker_sorts_last_both_directions(
    blank_service: TableService,
) -> None:
    for direction in ("asc", "desc"):
        result = blank_service.query(
            TableQuery(
                type="sim_input",
                columns=("temperature_K",),
                sort=(TableSort("temperature_K", direction),),
            )
        )
        values = [row.values["temperature_K"] for row in result.rows]
        assert sorted(values[:3]) == [298, 298, 310]
        assert UNCERTAIN in values[3:]


def test_sql_preset_keeps_uncertain_value_null(blank_service: TableService) -> None:
    result = blank_service.run(
        sql_preset(
            "SELECT n.name, p.text FROM notes n JOIN props p ON p.note_id = n.note_id"
            " WHERE n.name = 'INP-261111-02' AND p.key = 'temperature_K'"
        ),
        {},
    )
    assert result["rows"] == [["INP-261111-02", None]]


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
    assert len(BUILTIN_PRESETS) == 4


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


def test_sql_preset_ranks_system_of_processed_run_first(sim: TableService) -> None:
    result = sim.run(RUN_RANK, {})
    assert [c["key"] for c in result["columns"]] == ["system", "rg_max_nm", "runs"]
    first = result["rows"][0]
    assert first[0] == {"name": "SYS-001", "path": SYSTEM_1}
    assert first[1] == pytest.approx(RUN_1_RG_MEAN)
    assert first[2] == 1
    assert result["columns"][0]["note"] is True
    assert result["view"] == {"type": "table"}


def test_system_lineage_preset_returns_seed_notes(sim: TableService) -> None:
    result = sim.run_preset("system_lineage", {"system": "SYS-001"})
    assert result["root"] == SYSTEM_1
    assert {node["path"] for node in result["graph"]["nodes"]} == {
        SYSTEM_1,
        INPUT_1,
        RUN_1,
        ANALYSIS,
    }


def test_lineage_preset_include_types_leaves_other_types_out(sim: TableService) -> None:
    result = sim.run(RUN_LINEAGE, {"system": "SYS-001"})
    assert {node["path"] for node in result["graph"]["nodes"]} == {
        SYSTEM_1,
        INPUT_1,
        RUN_1,
    }


def test_backlinks_preset_returns_seed_run_linking_term(sim: TableService) -> None:
    result = sim.run(TERM_RUNS, {"term": "RMSD"})
    assert [c["key"] for c in result["columns"]] == [
        "note",
        "type",
        "link",
        "input",
        "kind",
        "date",
    ]
    assert result["rows"] == [
        [
            {"name": "SIM-261112-01", "path": RUN_1},
            "sim_run",
            "body",
            "[[INP-261110-01]]",
            "md",
            "2026-11-12",
        ]
    ]
    assert result["view"] is None


def test_note_param_accepts_a_vault_path(sim: TableService) -> None:
    result = sim.run_preset("system_lineage", {"system": SYSTEM_1})
    assert result["root"] == SYSTEM_1


def test_table_preset_where_and_count_group_for_bar_view(sim: TableService) -> None:
    result = sim.run(PROCESSED_QUALITY, {})
    assert result["view"] == {"type": "bar", "x": "quality", "y": "runs"}
    assert result["rows"] == [["ok", 1]]
    assert result["columns"][1] == {
        "key": "runs",
        "label": "runs",
        "type": "number",
        "note": False,
    }


def test_table_preset_columns_render_names_and_links_as_note_cells(
    sim: TableService,
) -> None:
    result = sim.run_preset("pending_runs", {})
    keys = [column["key"] for column in result["columns"]]
    assert keys == ["name", "kind", "input", "date", "data_path"]
    notes = {c["key"]: c["note"] for c in result["columns"]}
    assert notes["name"] and notes["input"] and not notes["kind"]
    assert names(result["rows"]) == ["SIM-261112-02"]
    run_input = result["rows"][0][2]
    assert run_input == {"name": "INP-261110-02", "path": INPUT_2}


def test_group_by_avg_aggregate(sim: TableService) -> None:
    result = sim.run(RG_BY_DATA_PATH, {})
    assert result["rows"] == [
        ["apoe-fh/c36_clust5_4.csv", pytest.approx(RUN_1_RG_MEAN)],
        ["apoe-fh/ff14sb_clust5_4.csv", None],
    ]


# --- presets: parameters --------------------------------------------------------


def test_presets_list_has_preset_info_shape(sim: TableService) -> None:
    listing = sim.presets()
    assert listing["profile_id"] == BUILTIN_PROFILE_ID
    items = {item["id"]: item for item in listing["items"]}
    lineage = items["system_lineage"]
    assert lineage["kind"] == "lineage"
    assert lineage["title"] == {"ko": "계 계보", "en": "System lineage"}
    assert lineage["params"] == [
        {
            "name": "system",
            "label": {"ko": "계", "en": "System"},
            "type": "note",
            "default": None,
            "required": True,
            "values": None,
            "note_types": ["system"],
            "min": None,
            "max": None,
        }
    ]
    assert lineage["view"] is None
    assert items["quality_overview"]["description"] is None


def test_preset_info_lists_integer_param_with_min_and_default() -> None:
    info = preset_info(RUN_RANK)
    assert info["kind"] == "sql"
    assert info["title"] == {
        "ko": "회전 반경 상위 계",
        "en": "Top systems by radius of gyration",
    }
    assert info["params"][1] == {  # type: ignore[index]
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


@pytest.mark.parametrize(
    ("preset_id", "params", "param"),
    [
        ("rg_rank", {"top_n": 0}, "top_n"),  # below min
        ("rg_rank", {"top_n": 2.5}, "top_n"),  # not an integer
        ("rg_rank", {"max_rg": "big"}, "max_rg"),  # not a number
        ("rg_rank", {"other": 1}, "other"),  # not declared
        ("system_lineage", {}, "system"),  # required, no default
        ("system_lineage", {"system": "no-such-note"}, "system"),  # unresolved
        ("system_lineage", {"system": "SIM-261112-01"}, "system"),  # wrong note type
        ("force_field_systems", {"force_field": 5}, "force_field"),  # not text
    ],
)
def test_bad_parameter_raises_param_invalid_naming_it(
    sim: TableService, preset_id: str, params: dict[str, object], param: str
) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        run_named(sim, preset_id, params)
    assert caught.value.details == {"param": param}


@pytest.mark.parametrize(
    ("params", "param"),
    [
        ({"max_rg": 10**400}, "max_rg"),  # no float holds it
        ({"max_rg": -(10**5000)}, "max_rg"),  # past Python's int-to-text limit
        ({"top_n": 2**63}, "top_n"),  # past SQLite's 64-bit integers
    ],
    ids=["e400", "e5000", "int64"],
)
def test_run_preset_huge_integer_param_is_param_invalid(
    sim: TableService, params: dict[str, object], param: str
) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        sim.run(RUN_RANK, params)  # type: ignore[arg-type]
    assert caught.value.details == {"param": param}


def test_run_preset_large_integer_number_param_is_bound_as_float(
    sim: TableService,
) -> None:
    huge = sim.run(RUN_RANK, {"max_rg": 10**30})
    large = sim.run(RUN_RANK, {"max_rg": 1e30})
    assert huge["rows"] == large["rows"]
    assert [row[0]["name"] for row in huge["rows"]] == ["SYS-001"]


def test_unknown_preset_raises_preset_not_found(sim: TableService) -> None:
    with pytest.raises(PresetNotFoundError) as caught:
        sim.run_preset("nope", {})
    assert caught.value.code == "preset_not_found"


def test_sql_parameters_are_bound_never_interpolated(sim: TableService) -> None:
    hostile = "CHARMM36m' OR '1'='1"
    assert sim.run(FORCE_FIELD_SYSTEMS, {})["rows"] == [["SYS-001"]]
    result = sim.run(FORCE_FIELD_SYSTEMS, {"force_field": hostile})
    assert result["rows"] == []
    echoed = sim.run(
        sql_preset(
            "SELECT :material AS material",
            params=[{"name": "material", "type": "text"}],
        ),
        {"material": hostile + " -- :other"},
    )
    assert echoed["rows"] == [[hostile + " -- :other"]]


def test_note_parameter_binds_note_id(sim: TableService) -> None:
    preset = sql_preset(
        "SELECT name FROM notes WHERE note_id = :system",
        params=[{"name": "system", "type": "note", "note_types": ["system"]}],
    )
    result = sim.run(preset, {"system": "SYS-002"})
    assert result["rows"] == [["SYS-002"]]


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
    sim: TableService, seeded_indexer: Indexer, sql: str
) -> None:
    with pytest.raises(PresetQueryError):
        sim.run(sql_preset(sql), {})
    assert sim.query(TableQuery(type="sim_run")).total == 2


def test_sql_preset_stops_at_row_limit(sim: TableService) -> None:
    result = sim.run(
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
    sim: TableService, frozen_clock: FrozenClock
) -> None:
    start = frozen_clock.now

    def ticking() -> datetime:
        frozen_clock.advance(timedelta(milliseconds=100))
        return frozen_clock.now

    clock.set_clock(ticking)
    try:
        with pytest.raises(QueryTimeoutError):
            sim.run(
                sql_preset(
                    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r)"
                    " SELECT COUNT(*) FROM r"
                ),
                {},
            )
    finally:
        clock.set_clock(frozen_clock)
    assert frozen_clock.now - start >= timedelta(seconds=2)
