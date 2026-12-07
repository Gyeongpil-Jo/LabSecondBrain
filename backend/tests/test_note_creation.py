"""Single-note creation from profile entities (docs 03 2.2, 01 3.2 and 4).

Runs the real knap CLI on a vault seeded from ``sample_vault/`` (clock frozen at
2026-10-06 09:00 KST, ``computational-sim`` active). Form features the built-in
profile does not use (quick actions, name tokens from link and enum fields, a
folder token, ``id_field``, ``options_filter``, ``default_query``,
``required_when``) run on a user clone of it that ``clone_with_form_features``
edits through the registry, then activates as the profile switch route does.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import pytest

from backend.app_context import AppContext
from backend.core import note_creation
from backend.core.note_creation import (
    UNCERTAIN,
    FormNotFoundError,
    FormRef,
    InvalidNameError,
    NamePatternMismatchError,
    NameTokenMissingError,
    NoteCreator,
    ParamInvalidError,
    RenderRequest,
    UnknownLinkTargetError,
)
from backend.core.note_file import parse_note
from backend.core.profile_registry import BUILTIN_ORDER, ProfileRegistry
from backend.core.vault_writer import NameConflictError
from backend.plugin_api import JsonValue
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    clone_builtin_profile,
)

TODAY = "2026-10-06"
LIVE_SYSTEM = "SYS-001"
EMPTY_PATH_SYSTEM = "SYS-002"
"""A seeded system whose ``structure_path`` is empty."""
RETIRED_SYSTEM = "SYS-003"
SYSTEM_INPUT = "INP-261110-01"
"""The one seeded input of ``LIVE_SYSTEM``."""
SIM_RUN_FORM = FormRef("entity", "sim_run")
NEW_RUN = FormRef("action", "new_run")
SET_SYSTEM_STATUS = FormRef("action", "set_system_status")

# --- the form-feature clone ----------------------------------------------------------

PROFILE_FILE: Final = "profile.yaml"
SIM_RUN_TEMPLATE: Final = "templates/sim_run.knap.md"
FEATURED_TEMPLATE: Final = "templates/sim_run_featured.knap.md"
"""A new file, so the profile and its template change together (each save is
validated against the other files on disk)."""
PROFILE_EDITS: Final[tuple[tuple[str, str], ...]] = (
    (
        """    folder: 25_Sim_Runs
    id_pattern: "^SIM-[0-9]{6}-[0-9]{2,}$"
    id_example: SIM-261112-01
    filename_template: "SIM-{date:YYMMDD}-{seq:02d}"
    sequence: {scope: [date]}
    template: sim_run.knap.md
    required_fields: [input, date, kind, status]
    status_enum: [raw, processed]
    fields:
      - {key: input, type: link, label: {ko: 입력, en: Input}, link_to: [sim_input]}
      - {key: date, type: date, label: {ko: 실행일, en: Date}, default: "$today"}
      - {key: kind, type: enum, label: {ko: 종류, en: Kind}, values: [md, mc, scf]}
""",
        """    folder: "25_Sim_Runs/{kind}"
    id_pattern: "^SIM-[0-9]{6}-[0-9]{2,}( .+)?$"
    id_example: SIM-261112-01
    filename_template: "SIM-{date:YYMMDD}-{seq:02d} {system} {kind:label}"
    sequence: {scope: [date]}
    id_field: run_id
    template: sim_run_featured.knap.md
    required_fields: [run_id, input, date, kind, status]
    status_enum: [raw, processed]
    fields:
      - {key: run_id, type: text, label: {ko: 런 ID, en: Run ID}, owner: system}
      - {key: system, type: link, label: {ko: 계, en: System}, link_to: [system],
         options_filter: "status != retired"}
      - {key: input, type: link, label: {ko: 입력, en: Input}, link_to: [sim_input],
         default_query: {entity: sim_input, where: "system == $system"}}
      - {key: date, type: date, label: {ko: 실행일, en: Date}, default: "$today"}
      - {key: kind, type: enum, label: {ko: 종류, en: Kind},
         values: [{value: md, file_label: MD}, mc, scf]}
      - {key: restarted, type: bool, label: {ko: 재시작 런, en: Restarted run}}
""",
    ),
    (
        "      - {key: structure_path, type: path, "
        "label: {ko: 시작 구조 파일, en: Structure file}}\n",
        "      - {key: structure_path, type: path, "
        "label: {ko: 시작 구조 파일, en: Structure file},\n"
        '         required_when: "status == retired"}\n',
    ),
    (
        "lineage_chain:",
        """quick_actions:
  - id: new_run
    title: {ko: 새 런, en: New run}
    action: create
    entity: sim_run
    fields: [system, kind, date]
  - id: set_system_status
    title: {ko: 계 상태 변경, en: Set system status}
    action: patch
    entity: system
    fields: [status, structure_path]

lineage_chain:""",
    ),
)
TEMPLATE_EDITS: Final[tuple[tuple[str, str], ...]] = (
    (
        "type: sim_run\n",
        "type: sim_run\nrun_id: {{ run_id | yaml }}\n"
        "system: {{ system | wikilink | yaml }}\n",
    ),
    (
        "kind: {{ kind | yaml }}\n",
        "kind: {{ kind | yaml }}\nrestarted: {{ restarted | yaml }}\n",
    ),
)


def _edit_clone_file(
    registry: ProfileRegistry,
    profile_id: str,
    path: str,
    edits: tuple[tuple[str, str], ...],
    *,
    save_as: str | None = None,
) -> None:
    text, sha = registry.read_file(profile_id, path)
    for old, new in edits:
        assert text.count(old) == 1, (path, old)
        text = text.replace(old, new)
    if save_as is None:
        registry.save_file(profile_id, path, text, if_match=sha)
    else:
        registry.save_file(profile_id, save_as, text, if_match=None)


def clone_with_form_features(ctx: AppContext) -> str:
    """Clone ``computational-sim`` and give its ``sim_run`` and ``system`` the
    form features of 01 3 the built-in does not use; activate the clone.

    ``sim_run``: folder token ``{kind}``, name tokens ``{system}`` and
    ``{kind:label}``, ``id_field: run_id``, a ``system`` link with
    ``options_filter``, an ``input`` ``default_query`` and a ``bool`` field.
    ``system``: ``structure_path`` ``required_when`` it is retired. Quick actions
    ``new_run`` (create) and ``set_system_status`` (patch).
    """
    registry = ctx.registry
    profile_id = clone_builtin_profile(registry)
    _edit_clone_file(
        registry,
        profile_id,
        SIM_RUN_TEMPLATE,
        TEMPLATE_EDITS,
        save_as=FEATURED_TEMPLATE,
    )
    _edit_clone_file(registry, profile_id, PROFILE_FILE, PROFILE_EDITS)
    _activate(ctx, profile_id)
    return profile_id


@pytest.fixture
def featured_ctx(app_ctx: AppContext) -> AppContext:
    """``app_ctx`` with the form-feature clone active."""
    clone_with_form_features(app_ctx)
    return app_ctx


# One Quick-Capture submission per entity: (name for name-input forms, values).
# Only name tokens and names are given; every other field stays empty.
QUICK_CAPTURE_CASES: Mapping[str, Mapping[str, tuple[str | None, dict[str, JsonValue]]]]
QUICK_CAPTURE_CASES = {
    BUILTIN_PROFILE_ID: {
        "codebase": ("CODE-test", {}),
        "sim_protocol": ("SPR-test-v1", {}),
        "system": (None, {}),
        "sim_input": (None, {}),
        "sim_run": (None, {"kind": "md"}),
        "sim_analysis": (None, {}),
        "literature": (None, {"citekey": "test2026capture"}),
        "concept": ("Test concept", {}),
        "project": ("Test project", {}),
    },
}


def _activate(ctx: AppContext, profile_id: str) -> None:
    ctx.registry.set_active(profile_id)
    assert ctx.indexer is not None
    ctx.indexer.on_profiles_changed()


def _creator(ctx: AppContext) -> NoteCreator:
    assert ctx.indexer is not None and ctx.writer is not None
    return NoteCreator(
        registry=ctx.registry, knap=ctx.knap, indexer=ctx.indexer, writer=ctx.writer
    )


def _entity(
    type_name: str, values: dict[str, JsonValue], name: str | None = None
) -> RenderRequest:
    return RenderRequest(FormRef("entity", type_name), values, name=name)


def _read(ctx: AppContext, rel: str) -> str:
    return (ctx.vault_state.vault_path / rel).read_text(encoding="utf-8")


def _git_head(vault: Path) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=vault, capture_output=True, text=True
    )
    return result.stdout.strip()


def _vault_files(vault: Path) -> list[str]:
    return sorted(
        str(path.relative_to(vault))
        for path in vault.rglob("*")
        if path.is_file() and ".git" not in path.parts
    )


def _put_retired_system(ctx: AppContext) -> None:
    """A retired system, written as Obsidian would, and indexed."""
    path = ctx.vault_state.vault_path / f"17_Systems/{RETIRED_SYSTEM}.md"
    path.write_text('---\ntype: system\nstatus: "retired"\n---\n', encoding="utf-8")
    assert ctx.indexer is not None
    ctx.indexer.reconcile()


def test_form_feature_clone_is_valid_and_active(featured_ctx: AppContext) -> None:
    profile = featured_ctx.registry.active()

    assert profile.id == CLONE_PROFILE_ID
    assert [action.id for action in profile.quick_actions] == [
        "new_run",
        "set_system_status",
    ]
    assert profile.entities["sim_run"].id_field == "run_id"


# --- every Quick-Capture entity of the built-in profiles ------------------------------


@pytest.mark.parametrize("profile_id", BUILTIN_ORDER)
def test_quick_capture_every_entity_of_builtin_profile_creates_one_note(
    app_ctx: AppContext, profile_id: str
) -> None:
    _activate(app_ctx, profile_id)
    creator = _creator(app_ctx)
    profile = app_ctx.registry.active()
    capturable = {t for t, e in profile.entities.items() if e.quick_capture}
    cases = QUICK_CAPTURE_CASES[profile_id]
    assert set(cases) == capturable

    for type_name, (name, values) in cases.items():
        result = creator.render(_entity(type_name, dict(values), name))

        assert result.op == "create"
        note = parse_note(_read(app_ctx, result.path))
        assert note.note_type == type_name, type_name
        assert result.path.endswith(f"/{result.name}.md")
        entity = profile.entities[type_name]
        if entity.id_pattern is not None:
            assert re.fullmatch(entity.id_pattern, result.name), result.name
        for key in result.filled_keys:
            prop = note.get(key)
            assert prop is not None
            assert UNCERTAIN in str(prop.raw), (type_name, key)


# --- required fields and the marker (D-05) --------------------------------------------


def test_quick_capture_empty_required_writes_uncertain_marker(
    app_ctx: AppContext,
) -> None:
    result = _creator(app_ctx).render(_entity("sim_analysis", {}))

    assert result.name == "SAN-261006-01"
    assert set(result.filled_keys) == {"runs"}
    text = _read(app_ctx, result.path)
    assert f'runs:\n  - "{UNCERTAIN}"' in text
    assert f"date: {TODAY}" in text or f'date: "{TODAY}"' in text
    assert "date" in result.auto_filled


def test_quick_capture_existing_name_returns_conflict_and_keeps_file(
    app_ctx: AppContext,
) -> None:
    before = _read(app_ctx, "15_Codebases/CODE-gromacs.md")

    with pytest.raises(NameConflictError):
        _creator(app_ctx).render(_entity("codebase", {}, name="CODE-gromacs"))

    assert _read(app_ctx, "15_Codebases/CODE-gromacs.md") == before


def test_quick_capture_name_used_in_other_folder_returns_conflict(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(NameConflictError) as caught:
        _creator(app_ctx).render(_entity("concept", {}, name=LIVE_SYSTEM))

    assert caught.value.existing_path == f"17_Systems/{LIVE_SYSTEM}.md"
    assert not (
        app_ctx.vault_state.vault_path / f"50_Concepts/{LIVE_SYSTEM}.md"
    ).exists()


def test_new_run_links_single_input_of_system(featured_ctx: AppContext) -> None:
    request = RenderRequest(NEW_RUN, {"system": LIVE_SYSTEM, "kind": "md"})

    result = _creator(featured_ctx).render(request)

    assert result.name == f"SIM-261006-01 {LIVE_SYSTEM} MD"
    assert result.path == f"25_Sim_Runs/md/{result.name}.md"
    assert "input" in result.auto_filled
    assert result.filled_keys == ()
    note = parse_note(_read(featured_ctx, result.path))
    assert note.get("input").value == f"[[{SYSTEM_INPUT}]]"  # type: ignore[union-attr]
    assert note.get("system").value == f"[[{LIVE_SYSTEM}]]"  # type: ignore[union-attr]
    assert note.get("status").value == "raw"  # type: ignore[union-attr]


def test_new_run_without_system_is_name_token_missing(
    featured_ctx: AppContext,
) -> None:
    request = RenderRequest(NEW_RUN, {"kind": "mc"})

    with pytest.raises(NameTokenMissingError) as caught:
        _creator(featured_ctx).render(request)

    assert caught.value.field == "system"


def test_quick_action_patch_empty_required_field_gets_uncertain_marker(
    featured_ctx: AppContext,
) -> None:
    path = f"17_Systems/{EMPTY_PATH_SYSTEM}.md"
    before = (featured_ctx.vault_state.vault_path / path).read_bytes()
    request = RenderRequest(
        SET_SYSTEM_STATUS, {"status": "retired"}, target=EMPTY_PATH_SYSTEM
    )
    result = _creator(featured_ctx).render(
        request, if_match=hashlib.sha256(before).hexdigest()
    )

    assert result.op == "patch"
    assert result.path == path
    assert result.filled_keys == ("structure_path",)
    after = _read(featured_ctx, path)
    assert 'status: "retired"' in after
    assert f'structure_path: "{UNCERTAIN}"' in after
    changed = [
        (old, new)
        for old, new in zip(
            before.decode().splitlines(), after.splitlines(), strict=True
        )
        if old != new
    ]
    assert [old.split(":")[0] for old, _ in changed] == ["structure_path", "status"]


def test_patch_preview_reports_marker_and_writes_nothing(
    featured_ctx: AppContext,
) -> None:
    path = f"17_Systems/{EMPTY_PATH_SYSTEM}.md"
    before = _read(featured_ctx, path)
    request = RenderRequest(
        SET_SYSTEM_STATUS,
        {"status": "retired", "structure_path": ""},
        target=path,
    )

    preview = _creator(featured_ctx).preview(request)

    assert preview.filled_keys == ("structure_path",)
    assert f'structure_path: "{UNCERTAIN}"' in preview.text
    assert _read(featured_ctx, path) == before


def test_patch_target_outside_target_entity_is_param_invalid(
    featured_ctx: AppContext,
) -> None:
    request = RenderRequest(
        SET_SYSTEM_STATUS, {"status": "retired"}, target="SIM-261112-01"
    )

    with pytest.raises(ParamInvalidError) as caught:
        _creator(featured_ctx).preview(request)

    assert caught.value.field == "target"


# --- previews and sequences -----------------------------------------------------------


def test_preview_writes_nothing_and_predicts_the_sequence(app_ctx: AppContext) -> None:
    vault = app_ctx.vault_state.vault_path
    files, head = _vault_files(vault), _git_head(vault)
    creator = _creator(app_ctx)

    preview = creator.preview(_entity("sim_input", {"ensemble": "NPT"}))

    assert preview.name == "INP-261006-01"
    assert preview.path == "18_Sim_Inputs/INP-261006-01.md"
    assert "ensemble: " in preview.text
    assert _vault_files(vault) == files
    assert _git_head(vault) == head
    assert creator.render(_entity("sim_input", {"ensemble": "NPT"})).name == (
        preview.name
    )
    assert creator.render(_entity("sim_input", {})).name == "INP-261006-02"


def test_run_folder_token_and_id_field_take_their_values(
    featured_ctx: AppContext,
) -> None:
    result = _creator(featured_ctx).render(
        _entity(
            "sim_run",
            {"kind": "mc", "system": LIVE_SYSTEM, "input": SYSTEM_INPUT},
        )
    )

    name = f"SIM-261006-01 {LIVE_SYSTEM} mc"
    assert result.path == f"25_Sim_Runs/mc/{name}.md"
    note = parse_note(_read(featured_ctx, result.path))
    assert note.get("run_id").value == name  # type: ignore[union-attr]
    assert "input" not in result.filled_keys
    assert "input" not in result.auto_filled


# --- request checks -------------------------------------------------------------------


def test_system_owned_key_in_values_is_param_invalid(app_ctx: AppContext) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        _creator(app_ctx).preview(_entity("sim_run", {"status": "processed"}))

    assert caught.value.field == "status"


def test_undeclared_key_in_values_is_param_invalid(app_ctx: AppContext) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        _creator(app_ctx).preview(_entity("sim_input", {"colour": "red"}))

    assert caught.value.field == "colour"


def test_enum_value_outside_values_is_param_invalid(app_ctx: AppContext) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        _creator(app_ctx).preview(_entity("sim_run", {"kind": "qm"}))

    assert caught.value.field == "kind"


def test_link_to_missing_note_is_unknown_link_target(app_ctx: AppContext) -> None:
    with pytest.raises(UnknownLinkTargetError) as caught:
        _creator(app_ctx).preview(
            _entity("sim_run", {"kind": "md", "input": "INP-999999-99"})
        )

    assert caught.value.field == "input"


def test_link_to_note_of_other_type_is_unknown_link_target(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(UnknownLinkTargetError):
        _creator(app_ctx).preview(
            _entity("sim_run", {"kind": "md", "input": LIVE_SYSTEM})
        )


# --- lookups past the row limit (review queries-index-9) ------------------------------

SMALL_ROW_LIMIT = 10
EXTRA_INPUTS = 20


def _many_inputs(ctx: AppContext) -> list[str]:
    """Index ``EXTRA_INPUTS`` input notes with several properties each."""
    vault = ctx.vault_state.vault_path
    names = [f"INP-261007-{number:02d}" for number in range(1, EXTRA_INPUTS + 1)]
    for name in names:
        (vault / "18_Sim_Inputs" / f"{name}.md").write_text(
            f'---\ntype: sim_input\nsystem: "[[{LIVE_SYSTEM}]]"\n'
            'date: "2026-10-07"\nensemble: "NPT"\ntemperature_K: 298\n'
            "pressure_bar: 1\n---\n",
            encoding="utf-8",
        )
    assert ctx.indexer is not None
    ctx.indexer.reconcile()
    return names


def test_link_name_target_past_row_limit_is_accepted(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    last = _many_inputs(app_ctx)[-1]
    monkeypatch.setattr(note_creation, "NOTE_QUERY_MAX_ROWS", SMALL_ROW_LIMIT)

    preview = _creator(app_ctx).preview(
        _entity("sim_run", {"kind": "md", "input": last})
    )

    assert f"[[{last}]]" in preview.text


def test_link_candidates_truncated_result_is_not_silent(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = _many_inputs(app_ctx)
    creator = _creator(app_ctx)
    expected = {o.name for o in creator.link_options(SIM_RUN_FORM, "input", {}).options}
    monkeypatch.setattr(note_creation, "NOTE_QUERY_MAX_ROWS", SMALL_ROW_LIMIT)

    options = creator.link_options(SIM_RUN_FORM, "input", {}).options

    assert {option.name for option in options} == expected
    assert set(names) <= expected


def test_name_against_id_pattern_is_name_pattern_mismatch(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(NamePatternMismatchError) as caught:
        _creator(app_ctx).preview(_entity("codebase", {}, name="not a codebase"))

    assert caught.value.code == "name_pattern_mismatch"


def test_unsafe_name_is_invalid_name(app_ctx: AppContext) -> None:
    with pytest.raises(InvalidNameError):
        _creator(app_ctx).preview(_entity("concept", {}, name="a/b"))


def test_unknown_form_is_form_not_found(app_ctx: AppContext) -> None:
    creator = _creator(app_ctx)

    with pytest.raises(FormNotFoundError):
        creator.form(FormRef("entity", "run"))
    with pytest.raises(FormNotFoundError):
        creator.form(FormRef("entity", "literature_import"))
    with pytest.raises(FormNotFoundError):
        creator.form(NEW_RUN)


# --- link options (01 3.3) ------------------------------------------------------------


def test_link_options_apply_options_filter_and_default_query(
    featured_ctx: AppContext,
) -> None:
    _put_retired_system(featured_ctx)
    creator = _creator(featured_ctx)

    systems = creator.link_options(NEW_RUN, "system", {})
    inputs = creator.link_options(SIM_RUN_FORM, "input", {"system": LIVE_SYSTEM})

    assert [option.name for option in systems.options] == [
        LIVE_SYSTEM,
        EMPTY_PATH_SYSTEM,
    ]
    assert inputs.default == SYSTEM_INPUT
    assert inputs.preferred == ()
    assert {option.name for option in inputs.options} == {
        SYSTEM_INPUT,
        "INP-261110-02",
    }
