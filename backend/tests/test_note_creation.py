"""Single-note creation from profile entities (docs 03 2.2, 01 3.2 and 4).

Runs the real knap CLI on a vault seeded from ``sample_vault/`` (clock frozen at
2026-10-06 09:00 KST). The active profile is switched through the registry and
the index rebuilt, as the profile switch route does.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path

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
from backend.core.vault_writer import NameConflictError
from backend.plugin_api import JsonValue

EVIDENCE_LAB = "evidence-lab"
DEVICE_ELN = "device-lineage-eln"
COMPUTATIONAL_SIM = "computational-sim"
TODAY = "2026-10-06"
LIVE_DEVICE = "G-SQ-001"
DEAD_DEVICE = "G-JJ-003"
ACTIVE_COOLDOWN = "CD-261101-01"
MEASUREMENT_FORM = FormRef("entity", "measurement")

# One Quick-Capture submission per entity: (name for name-input forms, values).
# Only name tokens and names are given; every other field stays empty.
QUICK_CAPTURE_CASES: Mapping[str, Mapping[str, tuple[str | None, dict[str, JsonValue]]]]
QUICK_CAPTURE_CASES = {
    EVIDENCE_LAB: {
        "sample": (None, {}),
        "measurement": (None, {"technique": "Raman"}),
        "analysis": (None, {}),
        "instrument": ("Raman-Test-785", {}),
        "idea": (None, {}),
        "literature": (None, {"citekey": "test2026capture"}),
        "concept": ("Test concept", {}),
        "project": ("Test project", {}),
    },
    DEVICE_ELN: {
        "protocol": ("PRT-test-v9", {}),
        "flake": (None, {"material": "hBN"}),
        "stack": ("STK-Z", {}),
        "device": ("G-ZZ-999", {}),
        "cooldown": (None, {}),
        "run": (None, {"device": LIVE_DEVICE, "kind": "Shapiro"}),
        "literature": (None, {"citekey": "test2026capture"}),
        "concept": ("Test concept", {}),
        "project": ("Test project", {}),
    },
    COMPUTATIONAL_SIM: {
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


# --- every Quick-Capture entity of the built-in profiles ------------------------------


@pytest.mark.parametrize("profile_id", [EVIDENCE_LAB, DEVICE_ELN, COMPUTATIONAL_SIM])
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
    _activate(app_ctx, DEVICE_ELN)

    result = _creator(app_ctx).render(_entity("cooldown", {}))

    assert result.name == "CD-261006-01"
    assert set(result.filled_keys) == {"fridge", "devices"}
    text = _read(app_ctx, result.path)
    assert f'fridge: "{UNCERTAIN}"' in text
    assert f'devices:\n  - "{UNCERTAIN}"' in text
    assert f"date_start: {TODAY}" in text or f'date_start: "{TODAY}"' in text
    assert "date_start" in result.auto_filled


def test_quick_capture_existing_name_returns_conflict_and_keeps_file(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)
    before = _read(app_ctx, f"14_Devices/{DEAD_DEVICE}.md")

    with pytest.raises(NameConflictError):
        _creator(app_ctx).render(_entity("device", {}, name=DEAD_DEVICE))

    assert _read(app_ctx, f"14_Devices/{DEAD_DEVICE}.md") == before


def test_quick_capture_name_used_in_other_folder_returns_conflict(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)

    with pytest.raises(NameConflictError) as caught:
        _creator(app_ctx).render(_entity("concept", {}, name="STK-A"))

    assert caught.value.existing_path == "13_Stacks/STK-A.md"
    assert not (app_ctx.vault_state.vault_path / "50_Concepts/STK-A.md").exists()


def test_new_run_links_single_active_cooldown(app_ctx: AppContext) -> None:
    _activate(app_ctx, DEVICE_ELN)
    request = RenderRequest(
        FormRef("action", "new_run"), {"device": LIVE_DEVICE, "kind": "IV-gate"}
    )

    result = _creator(app_ctx).render(request)

    assert result.name == f"{TODAY} R01 {LIVE_DEVICE} gate sweep"
    assert result.path == f"22_Runs/{result.name}.md"
    assert "cooldown" in result.auto_filled
    assert result.filled_keys == ()
    note = parse_note(_read(app_ctx, result.path))
    assert note.get("cooldown").value == f"[[{ACTIVE_COOLDOWN}]]"  # type: ignore[union-attr]
    assert note.get("device").value == f"[[{LIVE_DEVICE}]]"  # type: ignore[union-attr]
    assert note.get("status").value == "raw"  # type: ignore[union-attr]


def test_new_run_without_device_is_name_token_missing(app_ctx: AppContext) -> None:
    _activate(app_ctx, DEVICE_ELN)
    request = RenderRequest(FormRef("action", "new_run"), {"kind": "Shapiro"})

    with pytest.raises(NameTokenMissingError) as caught:
        _creator(app_ctx).render(request)

    assert caught.value.field == "device"


def test_quick_action_patch_empty_required_field_gets_uncertain_marker(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)
    path = f"14_Devices/{LIVE_DEVICE}.md"
    before = (app_ctx.vault_state.vault_path / path).read_bytes()
    request = RenderRequest(
        FormRef("action", "set_device_status"), {"status": "dead"}, target=LIVE_DEVICE
    )
    result = _creator(app_ctx).render(
        request, if_match=hashlib.sha256(before).hexdigest()
    )

    assert result.op == "patch"
    assert result.path == path
    assert result.filled_keys == ("death_cause",)
    after = _read(app_ctx, path)
    assert 'status: "dead"' in after
    assert f'death_cause: "{UNCERTAIN}"' in after
    changed = [
        (old, new)
        for old, new in zip(
            before.decode().splitlines(), after.splitlines(), strict=True
        )
        if old != new
    ]
    assert [old.split(":")[0] for old, _ in changed] == ["status", "death_cause"]


def test_patch_preview_reports_marker_and_writes_nothing(app_ctx: AppContext) -> None:
    _activate(app_ctx, DEVICE_ELN)
    path = f"14_Devices/{LIVE_DEVICE}.md"
    before = _read(app_ctx, path)
    request = RenderRequest(
        FormRef("action", "set_device_status"),
        {"status": "dead", "death_cause": ""},
        target=f"14_Devices/{LIVE_DEVICE}.md",
    )

    preview = _creator(app_ctx).preview(request)

    assert preview.filled_keys == ("death_cause",)
    assert f'death_cause: "{UNCERTAIN}"' in preview.text
    assert _read(app_ctx, path) == before


def test_patch_target_outside_target_entity_is_param_invalid(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)
    request = RenderRequest(
        FormRef("action", "set_device_status"), {"status": "dead"}, target="STK-A"
    )

    with pytest.raises(ParamInvalidError) as caught:
        _creator(app_ctx).preview(request)

    assert caught.value.field == "target"


# --- previews and sequences -----------------------------------------------------------


def test_preview_writes_nothing_and_predicts_the_sequence(app_ctx: AppContext) -> None:
    vault = app_ctx.vault_state.vault_path
    files, head = _vault_files(vault), _git_head(vault)
    creator = _creator(app_ctx)

    preview = creator.preview(_entity("sample", {"material": "hBN"}))

    assert preview.name == "S-261006-03"
    assert preview.path == "10_Samples/S-261006-03.md"
    assert "material: " in preview.text
    assert _vault_files(vault) == files
    assert _git_head(vault) == head
    assert creator.render(_entity("sample", {"material": "hBN"})).name == preview.name
    assert creator.render(_entity("sample", {})).name == "S-261006-04"


def test_measurement_folder_token_and_id_field_take_their_values(
    app_ctx: AppContext,
) -> None:
    result = _creator(app_ctx).render(
        _entity("measurement", {"technique": "PL", "sample": "S-261006-01"})
    )

    assert result.path == "20_Measurements/PL/PL-261006-01.md"
    note = parse_note(_read(app_ctx, result.path))
    assert note.get("meas_id").value == "PL-261006-01"  # type: ignore[union-attr]
    assert "raw_path" in result.filled_keys
    assert "sample" not in result.filled_keys


# --- request checks -------------------------------------------------------------------


def test_system_owned_key_in_values_is_param_invalid(app_ctx: AppContext) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        _creator(app_ctx).preview(_entity("measurement", {"status": "processed"}))

    assert caught.value.field == "status"


def test_undeclared_key_in_values_is_param_invalid(app_ctx: AppContext) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        _creator(app_ctx).preview(_entity("sample", {"colour": "red"}))

    assert caught.value.field == "colour"


def test_enum_value_outside_values_is_param_invalid(app_ctx: AppContext) -> None:
    with pytest.raises(ParamInvalidError) as caught:
        _creator(app_ctx).preview(_entity("measurement", {"technique": "SEM"}))

    assert caught.value.field == "technique"


def test_link_to_missing_note_is_unknown_link_target(app_ctx: AppContext) -> None:
    with pytest.raises(UnknownLinkTargetError) as caught:
        _creator(app_ctx).preview(
            _entity("measurement", {"technique": "PL", "sample": "S-999999-99"})
        )

    assert caught.value.field == "sample"


def test_link_to_note_of_other_type_is_unknown_link_target(
    app_ctx: AppContext,
) -> None:
    with pytest.raises(UnknownLinkTargetError):
        _creator(app_ctx).preview(
            _entity("measurement", {"technique": "PL", "sample": "STK-A"})
        )


# --- lookups past the row limit (review queries-index-9) ------------------------------

SMALL_ROW_LIMIT = 10
EXTRA_SAMPLES = 20


def _many_samples(ctx: AppContext) -> list[str]:
    """Index ``EXTRA_SAMPLES`` sample notes with several properties each."""
    vault = ctx.vault_state.vault_path
    names = [f"S-261007-{number:02d}" for number in range(1, EXTRA_SAMPLES + 1)]
    for name in names:
        (vault / "10_Samples" / f"{name}.md").write_text(
            '---\ntype: sample\ndate: "2026-10-07"\nsubstrate: "SiO2"\n'
            'projects:\n  - "[[P1]]"\n  - "[[P2]]"\n  - "[[P3]]"\n---\n',
            encoding="utf-8",
        )
    assert ctx.indexer is not None
    ctx.indexer.reconcile()
    return names


def test_link_name_target_past_row_limit_is_accepted(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    last = _many_samples(app_ctx)[-1]
    monkeypatch.setattr(note_creation, "NOTE_QUERY_MAX_ROWS", SMALL_ROW_LIMIT)

    preview = _creator(app_ctx).preview(
        _entity("measurement", {"technique": "PL", "sample": last})
    )

    assert f"[[{last}]]" in preview.text


def test_link_candidates_truncated_result_is_not_silent(
    app_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = _many_samples(app_ctx)
    creator = _creator(app_ctx)
    expected = {
        o.name for o in creator.link_options(MEASUREMENT_FORM, "sample", {}).options
    }
    monkeypatch.setattr(note_creation, "NOTE_QUERY_MAX_ROWS", SMALL_ROW_LIMIT)

    options = creator.link_options(MEASUREMENT_FORM, "sample", {}).options

    assert {option.name for option in options} == expected
    assert set(names) <= expected


def test_name_against_id_pattern_is_name_pattern_mismatch(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)

    with pytest.raises(NamePatternMismatchError) as caught:
        _creator(app_ctx).preview(_entity("device", {}, name="not a device"))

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
        creator.form(FormRef("action", "new_run"))


# --- link options (01 3.3) ------------------------------------------------------------


def test_link_options_apply_options_filter_and_default_query(
    app_ctx: AppContext,
) -> None:
    _activate(app_ctx, DEVICE_ELN)
    creator = _creator(app_ctx)

    devices = creator.link_options(FormRef("action", "new_run"), "device", {})
    cooldowns = creator.link_options(
        FormRef("entity", "run"), "cooldown", {"device": LIVE_DEVICE}
    )

    assert [option.name for option in devices.options] == [LIVE_DEVICE]
    assert cooldowns.default == ACTIVE_COOLDOWN
    assert cooldowns.preferred == ()
    assert {option.name for option in cooldowns.options} == {
        "CD-261024-01",
        ACTIVE_COOLDOWN,
    }
