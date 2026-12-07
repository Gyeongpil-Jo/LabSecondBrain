"""Tests for the write policy (docs 02 chapter 3, D-04, D-05, D-06)."""

from __future__ import annotations

import copy
import shutil
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

from backend.core.guardrails import (
    DEFAULT_RULES_PATH,
    HUMAN_AREA_CLASSES,
    PROTECTED_CLASSES,
    Condition,
    ContentFacts,
    EffectivePolicy,
    GuardrailViolationError,
    PathClass,
    PolicyDecision,
    PolicyLoadError,
    WriteIntent,
    WriteOp,
    WriteOrigin,
    load_rules,
    validate_origin_detail,
    writes_suspended_error,
)
from backend.core.knap_runner import KNAP_BIN, KnapRunner
from backend.core.profile_loader import ProfileRegistry
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    clone_builtin_profile,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
PROFILES_DIR: Final = REPO_ROOT / "profiles"

HE: Final = WriteOrigin.HUMAN_EDIT
HT: Final = WriteOrigin.HUMAN_TRIGGERED
AG: Final = WriteOrigin.AGENT
C: Final = WriteOp.CREATE
O: Final = WriteOp.OVERWRITE  # noqa: E741
P: Final = WriteOp.PATCH_FRONTMATTER
T: Final = WriteOp.TRASH
A: Final = WriteOp.WRITE_ATTACHMENT
W: Final = WriteOp.WRITE_CANVAS
TABLE_OPS: Final = (C, O, P, T, A, W)
DETAIL_BY_ORIGIN: Final[Mapping[WriteOrigin, str]] = {
    HE: "api:notes.save",
    HT: "worker:ppt_watcher",
    AG: "worker:ppt_watcher",
}
GU: Final = (Condition.GENERATED_UNEDITED,)
MK: Final = (Condition.MACHINE_KEYS,)
DK: Final = (Condition.DECLARED_AGENT_KEYS,)

SAMPLE_PATHS: Final[Mapping[PathClass, str]] = {
    PathClass.TEMPLATE: "99_Templates/Daily.md",
    PathClass.LIT_IMPORT: "40_Literature/@smith2020.import.md",
    PathClass.LIT_HUMAN: "40_Literature/@smith2020.md",
    PathClass.PROJECT_HUB: "70_Projects/apoE-FH.md",
    PathClass.CANDIDATE: "00_Inbox/PPT_연결검토/LabMeeting-261118.s07.md",
    PathClass.PPT_IMPORT: "30_Analysis/PPT_Imports/apoE-FH/LabMeeting-261118.import.md",
    PathClass.PPT_KNOWLEDGE: "30_Analysis/PPT_Knowledge/LabMeeting-261118.md",
    PathClass.AUDIT_REPORT: "90_Dashboards/Weekly_Audit_2026-10-06.md",
    PathClass.CANVAS: "90_Dashboards/lineage.canvas",
    PathClass.GENERATED_ATTACHMENT: "_attachments/Analysis_Plots/SIM-1.summary.png",
    PathClass.ATTACHMENT: "_attachments/photo.png",
    PathClass.INBOX_NOTE: "00_Inbox/clip.md",
    PathClass.ENTITY_NOTE: "25_Sim_Runs/SIM-261112-01.md",
    PathClass.OTHER_NOTE: "Scratch/note.md",
}

HUMAN_NOTE_OPS: Final = {C: (), O: (), P: (), T: ()}
HUMAN_ONLY: Final = {HE: HUMAN_NOTE_OPS, HT: {}, AG: {}}
GENERATED_ROW: Final = {
    HE: HUMAN_NOTE_OPS,
    HT: {C: (), O: GU, P: MK},
    AG: {C: (), O: GU, P: MK},
}
# 02 3.2: allowed operations per (class, origin) with the conditions they carry.
POLICY_TABLE: Final[
    Mapping[PathClass, Mapping[WriteOrigin, Mapping[WriteOp, tuple[Condition, ...]]]]
] = {
    PathClass.TEMPLATE: HUMAN_ONLY,
    PathClass.LIT_HUMAN: HUMAN_ONLY,
    PathClass.PROJECT_HUB: HUMAN_ONLY,
    PathClass.OTHER_NOTE: HUMAN_ONLY,
    PathClass.LIT_IMPORT: {HE: HUMAN_NOTE_OPS, HT: {C: (), O: GU, P: MK}, AG: {}},
    PathClass.CANDIDATE: {HE: HUMAN_NOTE_OPS, HT: {C: (), P: MK}, AG: {C: (), P: MK}},
    PathClass.PPT_IMPORT: GENERATED_ROW,
    PathClass.PPT_KNOWLEDGE: GENERATED_ROW,
    PathClass.AUDIT_REPORT: GENERATED_ROW,
    PathClass.INBOX_NOTE: {HE: HUMAN_NOTE_OPS, HT: {C: ()}, AG: {}},
    PathClass.ENTITY_NOTE: {HE: HUMAN_NOTE_OPS, HT: {C: (), P: DK}, AG: {P: DK}},
    PathClass.CANVAS: {HE: {W: (), T: ()}, HT: {}, AG: {}},
    PathClass.GENERATED_ATTACHMENT: {HE: {}, HT: {A: ()}, AG: {A: ()}},
    PathClass.ATTACHMENT: {HE: {}, HT: {}, AG: {}},
}

CANDIDATE_TEXT: Final = """---
type: ppt_link_candidate
decision: {decision}
slide_number: 7
target_note: "[[SYS-001]]"
---
Evidence.
"""
OK_NOTE: Final = '---\ntype: ppt_knowledge\ntitle: "x"\n---\nBody\n'


# --- fixtures and helpers ------------------------------------------------------


def make_registry(
    tmp_path: Path, user_root: Path | None = None, *, knap: KnapRunner | None = None
) -> ProfileRegistry:
    users = user_root if user_root is not None else tmp_path / "user_profiles"
    users.mkdir(exist_ok=True)
    state = tmp_path / "registry_state"
    state.mkdir(exist_ok=True)
    return ProfileRegistry(
        PROFILES_DIR, users, state, active_profile=BUILTIN_PROFILE_ID, knap=knap
    )


@pytest.fixture(scope="module")
def registry(tmp_path_factory: pytest.TempPathFactory) -> ProfileRegistry:
    return make_registry(tmp_path_factory.mktemp("registry"))


@pytest.fixture(scope="module")
def policy(registry: ProfileRegistry) -> EffectivePolicy:
    return EffectivePolicy.build(load_rules(DEFAULT_RULES_PATH), registry)


def intent(
    origin: WriteOrigin,
    op: WriteOp,
    path: str,
    *,
    detail: str | None = None,
    held: bool = False,
    rollback_paths: frozenset[str] = frozenset(),
) -> WriteIntent:
    return WriteIntent(
        origin=origin,
        origin_detail=detail if detail is not None else DETAIL_BY_ORIGIN[origin],
        op=op,
        path=path,
        held=held,
        rollback_paths=rollback_paths,
    )


def refusal(action: Callable[[], object]) -> GuardrailViolationError:
    with pytest.raises(GuardrailViolationError) as caught:
        action()
    return caught.value


def expected_refusal_code(
    origin: WriteOrigin, op: WriteOp, path_class: PathClass
) -> str:
    if origin is HE:
        return "default_deny"
    if op is T:
        return "delete_forbidden"
    if path_class in HUMAN_AREA_CLASSES:
        return "human_area"
    return "default_deny"


def table_cells(allowed: bool) -> list[Any]:
    return list(_table_cells(allowed))


def _table_cells(allowed: bool) -> Iterator[Any]:
    for path_class, row in POLICY_TABLE.items():
        for origin in (HE, HT, AG):
            ops = row[origin]
            for op in TABLE_OPS:
                if (op in ops) is allowed:
                    yield pytest.param(
                        path_class,
                        origin,
                        op,
                        id=f"{path_class.value}-{origin.value}-{op.value}",
                    )


def rules_dict() -> dict[str, Any]:
    loaded = yaml.safe_load(DEFAULT_RULES_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def write_rules(tmp_path: Path, data: Mapping[str, Any]) -> Path:
    target = tmp_path / "rules.yaml"
    target.write_text(yaml.safe_dump(dict(data), allow_unicode=True), "utf-8")
    return target


# --- classification (02 3.2, 3.3) -----------------------------------------------


@pytest.mark.parametrize(
    ("path_class", "path"),
    [pytest.param(cls, path, id=cls.value) for cls, path in SAMPLE_PATHS.items()],
)
def test_classify_sample_path_returns_its_class(
    policy: EffectivePolicy, path_class: PathClass, path: str
) -> None:
    assert policy.classify(path) is path_class


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("40_literature/@x.md", PathClass.LIT_HUMAN),
        ("40_LITERATURE/Sub/@x.IMPORT.md", PathClass.LIT_IMPORT),
        ("99_Templates/sub/deep/x.md", PathClass.TEMPLATE),
        ("70_Projects/apoE-FH/board.canvas", PathClass.CANVAS),
        ("70_Projects/Sub/hub.md", PathClass.PROJECT_HUB),
        ("90_Dashboards/Sub/Weekly_Audit_x.md", PathClass.OTHER_NOTE),
        ("90_Dashboards/Overview.md", PathClass.OTHER_NOTE),
        ("_attachments/PPT_Imports/abc/slide-07.png", PathClass.GENERATED_ATTACHMENT),
        ("_attachments/PPT_Imports/abc/notes.pdf", PathClass.ATTACHMENT),
        ("17_Systems/SYS-001.md", PathClass.ENTITY_NOTE),
        ("25_sim_runs/SIM-1.md", PathClass.ENTITY_NOTE),
        ("35_Sim_Analysis/SAN-1.md", PathClass.ENTITY_NOTE),
        ("35_Sim_Analysis/PPT_Imports/x.import.md", PathClass.ENTITY_NOTE),
        ("30_Analysis/PPT_Imports/x.md", PathClass.OTHER_NOTE),
        ("README.md", PathClass.OTHER_NOTE),
    ],
)
def test_classify_folds_case_and_takes_first_match(
    policy: EffectivePolicy, path: str, expected: PathClass
) -> None:
    assert policy.classify(path) is expected


def test_classify_nfd_path_matches_nfc_pattern(policy: EffectivePolicy) -> None:
    import unicodedata

    nfd = unicodedata.normalize("NFD", "00_Inbox/PPT_연결검토/c.md")
    assert policy.classify(nfd) is PathClass.CANDIDATE


def test_classify_unknown_extension_outside_folders_returns_none(
    policy: EffectivePolicy,
) -> None:
    assert policy.classify("Scratch/data.csv") is None


def test_unclassified_path_is_refused_for_every_origin(
    policy: EffectivePolicy,
) -> None:
    for origin in (HE, HT, AG):
        error = refusal(lambda o=origin: policy.authorize(intent(o, C, "x/data.csv")))
        assert error.code == "default_deny"
        assert error.path_class is None


# --- the policy table (02 3.2) ---------------------------------------------------


@pytest.mark.parametrize(("path_class", "origin", "op"), table_cells(allowed=True))
def test_policy_table_listed_op_is_allowed(
    policy: EffectivePolicy, path_class: PathClass, origin: WriteOrigin, op: WriteOp
) -> None:
    decision = policy.authorize(intent(origin, op, SAMPLE_PATHS[path_class]))
    assert decision.path_class is path_class
    assert decision.conditions == POLICY_TABLE[path_class][origin][op]
    assert decision.rule is not None


@pytest.mark.parametrize(("path_class", "origin", "op"), table_cells(allowed=False))
def test_policy_table_unlisted_op_is_refused(
    policy: EffectivePolicy, path_class: PathClass, origin: WriteOrigin, op: WriteOp
) -> None:
    path = SAMPLE_PATHS[path_class]
    error = refusal(lambda: policy.authorize(intent(origin, op, path)))
    assert error.code == expected_refusal_code(origin, op, path_class)
    assert (error.path, error.op, error.origin) == (path, op, origin)
    assert error.origin_detail == DETAIL_BY_ORIGIN[origin]
    assert error.path_class is path_class
    assert error.rule is None


def test_human_edit_decision_names_rule_and_if_match(
    policy: EffectivePolicy,
) -> None:
    created = policy.authorize(intent(HE, C, SAMPLE_PATHS[PathClass.OTHER_NOTE]))
    patched = policy.authorize(intent(HE, P, SAMPLE_PATHS[PathClass.OTHER_NOTE]))
    canvas = policy.authorize(intent(HE, W, SAMPLE_PATHS[PathClass.CANVAS]))
    assert created.rule == "human_edit"
    assert created.require_if_match is False
    assert patched.require_if_match is True
    assert canvas.require_if_match is True


def test_non_human_decision_names_matching_allow_rule(
    policy: EffectivePolicy,
) -> None:
    decision = policy.authorize(intent(AG, P, SAMPLE_PATHS[PathClass.ENTITY_NOTE]))
    assert decision.rule == "patch.declared_keys"
    assert decision.require_if_match is False


def test_agent_trash_is_delete_forbidden_everywhere(policy: EffectivePolicy) -> None:
    for path in SAMPLE_PATHS.values():
        for origin in (HT, AG):
            error = refusal(lambda o=origin, p=path: policy.authorize(intent(o, T, p)))
            assert error.code == "delete_forbidden"


# --- restore (02 3.1, 7.4) -------------------------------------------------------


def test_rollback_restore_in_scope_is_allowed_for_any_class(
    policy: EffectivePolicy,
) -> None:
    for path_class, path in SAMPLE_PATHS.items():
        decision = policy.authorize(
            intent(
                HT, WriteOp.RESTORE, path, detail="system:rollback",
                rollback_paths=frozenset({path}),
            )
        )  # fmt: skip
        assert decision.path_class is path_class
        assert decision.rule == "restore.rollback"
        assert decision.conditions == ()


def test_rollback_restore_out_of_scope_is_refused(policy: EffectivePolicy) -> None:
    path = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    other = SAMPLE_PATHS[PathClass.INBOX_NOTE]
    error = refusal(
        lambda: policy.authorize(
            intent(HT, WriteOp.RESTORE, path, detail="system:rollback",
                   rollback_paths=frozenset({other}))
        )
    )  # fmt: skip
    assert error.code == "restore_out_of_scope"
    assert error.rule == "restore.rollback"


@pytest.mark.parametrize(
    ("origin", "detail"),
    [
        (AG, "system:rollback"),
        (HT, "worker:ppt_watcher"),
        (HE, "api:notes.save"),
    ],
)
def test_restore_without_rollback_origin_is_refused(
    policy: EffectivePolicy, origin: WriteOrigin, detail: str
) -> None:
    path = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    error = refusal(
        lambda: policy.authorize(
            intent(origin, WriteOp.RESTORE, path, detail=detail,
                   rollback_paths=frozenset({path}))
        )
    )  # fmt: skip
    assert error.code == "default_deny"


# --- {projects} is human-only (D-05, 02 3.2) -------------------------------------


@pytest.mark.parametrize("origin", [HT, AG])
@pytest.mark.parametrize("op", [C, O, P])
def test_projects_note_refuses_non_human_create_frontmatter_and_body(
    policy: EffectivePolicy, origin: WriteOrigin, op: WriteOp
) -> None:
    error = refusal(lambda: policy.authorize(intent(origin, op, "70_Projects/New.md")))
    assert error.code == "human_area"
    assert error.path_class is PathClass.PROJECT_HUB


@pytest.mark.parametrize("origin", [HT, AG])
def test_projects_canvas_refuses_non_human_canvas_write(
    policy: EffectivePolicy, origin: WriteOrigin
) -> None:
    path = "70_Projects/apoE-FH.canvas"
    error = refusal(lambda: policy.authorize(intent(origin, W, path)))
    assert error.code == "default_deny"
    assert error.path_class is PathClass.CANVAS


def test_projects_note_is_hub_even_though_project_is_an_entity(
    policy: EffectivePolicy, registry: ProfileRegistry
) -> None:
    assert "70_Projects" in registry.entity_folders()
    assert policy.classify(SAMPLE_PATHS[PathClass.PROJECT_HUB]) is PathClass.PROJECT_HUB


def test_projects_note_human_edit_is_allowed(policy: EffectivePolicy) -> None:
    for op in (C, O, P, T):
        decision = policy.authorize(intent(HE, op, SAMPLE_PATHS[PathClass.PROJECT_HUB]))
        assert decision.rule == "human_edit"


# --- agent patches are limited to agent_patch_keys (02 3.2 P(선언 키)) ------------


def check_patch(
    policy: EffectivePolicy,
    origin: WriteOrigin,
    path: str,
    keys: tuple[str, ...],
    note_type: str | None,
    *,
    has_generated_by: bool = False,
) -> PolicyDecision:
    decision = policy.authorize(intent(origin, P, path))
    facts = ContentFacts(
        size=100,
        patch_keys=keys,
        note_type=note_type,
        has_generated_by=has_generated_by,
    )
    policy.check_content(decision, facts)
    return decision


@pytest.mark.parametrize("origin", [HT, AG])
def test_agent_patch_declared_analysis_keys_is_allowed(
    policy: EffectivePolicy, origin: WriteOrigin
) -> None:
    keys = ("obs_mean", "rmsd_mean", "rg_mean", "status", "quality")
    path = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    check_patch(policy, origin, path, keys, "sim_run")


def test_agent_patch_keys_from_other_profile_analysis_entity_are_allowed(
    tmp_path: Path, policy: EffectivePolicy
) -> None:
    user_root = tmp_path / "users"
    user_root.mkdir()
    install_second_profile(user_root)
    union = EffectivePolicy.build(
        load_rules(DEFAULT_RULES_PATH), make_registry(tmp_path, user_root)
    )
    keys = ("obs_mean", "rg_mean", "status")
    check_patch(union, AG, SECOND_RUN_NOTE, keys, SECOND_RUN_TYPE)
    assert union.classify(SECOND_RUN_NOTE) is PathClass.ENTITY_NOTE
    error = refusal(
        lambda: check_patch(policy, AG, SECOND_RUN_NOTE, keys, SECOND_RUN_TYPE)
    )
    assert error.path_class is PathClass.OTHER_NOTE


@pytest.mark.parametrize("key", ["input", "date", "data_path", "kind", "type"])
def test_agent_patch_undeclared_key_is_refused(
    policy: EffectivePolicy, key: str
) -> None:
    path = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    error = refusal(lambda: check_patch(policy, AG, path, ("quality", key), "sim_run"))
    assert error.code == "patch_key_not_allowed"
    assert error.details["keys"] == [key]


def test_agent_patch_non_analysis_entity_is_refused(policy: EffectivePolicy) -> None:
    error = refusal(
        lambda: check_patch(policy, AG, "17_Systems/SYS-1.md", ("status",), "system")
    )
    assert error.code == "patch_key_not_allowed"


@pytest.mark.parametrize("note_type", [None, "no_such_type", "ppt_import"])
def test_agent_patch_unknown_type_is_refused(
    policy: EffectivePolicy, note_type: str | None
) -> None:
    path = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    error = refusal(lambda: check_patch(policy, AG, path, ("quality",), note_type))
    assert error.code == "patch_unknown_type"


def test_agent_patch_keys_match_registry(
    policy: EffectivePolicy, registry: ProfileRegistry
) -> None:
    for note_type in ("sim_run", "system", "codebase", "nothing"):
        assert policy.agent_patch_keys(note_type) == registry.agent_patch_keys(
            note_type
        )
    assert "obs_mean" in policy.agent_patch_keys("sim_run")
    assert policy.agent_patch_keys("system") == frozenset()


def test_llm_origin_patch_entity_note_denied(policy: EffectivePolicy) -> None:
    path = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    error = refusal(lambda: policy.authorize(intent(AG, P, path, detail="llm:track_b")))
    assert error.code == "llm_origin_forbidden"
    assert error.origin_detail == "llm:track_b"


@pytest.mark.parametrize(
    ("op", "path_class"),
    [
        (C, PathClass.PPT_KNOWLEDGE),
        (P, PathClass.CANDIDATE),
        (O, PathClass.PPT_IMPORT),
        (A, PathClass.GENERATED_ATTACHMENT),
        (T, PathClass.CANDIDATE),
        (C, PathClass.PROJECT_HUB),
    ],
)
def test_llm_origin_other_than_candidate_create_is_refused(
    policy: EffectivePolicy, op: WriteOp, path_class: PathClass
) -> None:
    path = SAMPLE_PATHS[path_class]
    error = refusal(
        lambda: policy.authorize(intent(AG, op, path, detail="llm:track_b"))
    )
    assert error.code == "llm_origin_forbidden"


def test_llm_origin_candidate_create_is_allowed(policy: EffectivePolicy) -> None:
    path = SAMPLE_PATHS[PathClass.CANDIDATE]
    decision = policy.authorize(intent(AG, C, path, detail="llm:track_b"))
    policy.check_content(
        decision,
        ContentFacts(size=10, text=CANDIDATE_TEXT.format(decision="pending")),
    )
    assert decision.rule == "create.machine"


# --- protection is a union over profiles (02 3.4, 01 1.2, D-06) -------------------


BUILTIN_RUN_TYPE: Final = "sim_run"
SECOND_RUN_TYPE: Final = "sim_job"
"""The second profile's analysis entity: a type no other profile declares."""
SECOND_RUN_NOTE: Final = "26_Sim_Jobs/SIM-261120-01.md"


def install_second_profile(user_root: Path) -> None:
    """A user copy of ``computational-sim`` with other folders, whose analysis
    entity ``sim_run`` is renamed ``sim_job`` (folder ``26_Sim_Jobs``)."""
    target = user_root / "hub-lab"
    shutil.copytree(
        PROFILES_DIR / BUILTIN_PROFILE_ID,
        target,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    templates = target / "templates"
    run_template = templates / f"{BUILTIN_RUN_TYPE}.knap.md"
    (templates / f"{SECOND_RUN_TYPE}.knap.md").write_text(
        run_template.read_text(encoding="utf-8").replace(
            BUILTIN_RUN_TYPE, SECOND_RUN_TYPE
        ),
        encoding="utf-8",
    )
    run_template.unlink()
    profile_file = target / "profile.yaml"
    text = profile_file.read_text(encoding="utf-8")
    text = text.replace(BUILTIN_RUN_TYPE, SECOND_RUN_TYPE)
    data = yaml.safe_load(text.replace("25_Sim_Runs", "26_Sim_Jobs"))
    data["id"] = "hub-lab"
    data["folders"]["projects"] = "80_Hubs"
    data["folders"]["templates"] = "98_Tpl"
    data["entities"]["system"]["folder"] = "19_Hub_Systems"
    profile_file.write_text(yaml.safe_dump(data, allow_unicode=True), "utf-8")


def install_invalid_profile(user_root: Path) -> None:
    target = user_root / "broken-lab"
    target.mkdir()
    (target / "profile.yaml").write_text(
        "schema_version: 1\n"
        "id: broken-lab\n"
        "folders:\n"
        "  projects: 81_Broken_Projects\n"
        "  templates: 97_Broken_Templates\n"
        "  ppt_review: 01_Broken_Review\n"
        "entities:\n"
        "  gadget: {folder: 60_Broken_Gadgets}\n",
        encoding="utf-8",
    )


def test_second_profile_folders_are_protected_too(tmp_path: Path) -> None:
    user_root = tmp_path / "users"
    user_root.mkdir()
    install_second_profile(user_root)
    registry = make_registry(tmp_path, user_root)
    assert any(r.id == "hub-lab" and r.valid for r in registry.reports())
    policy = EffectivePolicy.build(load_rules(DEFAULT_RULES_PATH), registry)
    assert policy.classify("80_Hubs/apoE-FH.md") is PathClass.PROJECT_HUB
    assert policy.classify("98_Tpl/x.md") is PathClass.TEMPLATE
    assert policy.classify(SAMPLE_PATHS[PathClass.PROJECT_HUB]) is PathClass.PROJECT_HUB
    assert policy.classify("19_Hub_Systems/SYS-1.md") is PathClass.ENTITY_NOTE
    for origin in (HT, AG):
        error = refusal(
            lambda o=origin: policy.authorize(intent(o, C, "80_Hubs/apoE-FH.md"))
        )
        assert error.code == "human_area"


def test_invalid_user_profile_folders_join_the_protection_union(
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "users"
    user_root.mkdir()
    install_invalid_profile(user_root)
    registry = make_registry(tmp_path, user_root)
    assert any(r.id == "broken-lab" and not r.valid for r in registry.reports())
    policy = EffectivePolicy.build(load_rules(DEFAULT_RULES_PATH), registry)
    assert policy.classify("81_Broken_Projects/x.md") is PathClass.PROJECT_HUB
    assert policy.classify("97_Broken_Templates/x.md") is PathClass.TEMPLATE
    assert policy.classify("01_Broken_Review/c.md") is PathClass.CANDIDATE
    error = refusal(lambda: policy.authorize(intent(HT, C, "81_Broken_Projects/x.md")))
    assert error.code == "human_area"


def test_invalid_user_profile_entity_folders_are_not_entity_notes(
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "users"
    user_root.mkdir()
    install_invalid_profile(user_root)
    policy = EffectivePolicy.build(
        load_rules(DEFAULT_RULES_PATH), make_registry(tmp_path, user_root)
    )
    path = "60_Broken_Gadgets/G-1.md"
    assert policy.classify(path) is PathClass.OTHER_NOTE
    assert refusal(lambda: policy.authorize(intent(HT, C, path))).code == (
        "default_deny"
    )


def test_policy_is_the_same_whatever_profile_is_active(tmp_path: Path) -> None:
    rules = load_rules(DEFAULT_RULES_PATH)
    first = make_registry(tmp_path, knap=KnapRunner([str(KNAP_BIN)]))
    first.set_active(clone_builtin_profile(first))
    assert first.active_id() == CLONE_PROFILE_ID
    second = make_registry(tmp_path)
    assert second.active_id() == BUILTIN_PROFILE_ID
    assert EffectivePolicy.build(rules, first).describe() == (
        EffectivePolicy.build(rules, second).describe()
    )


# --- machine-owned files and human_owned_keys (02 3.2, 4) ------------------------


def test_generated_classes_are_machine_owned(policy: EffectivePolicy) -> None:
    generated = {cls for cls in PathClass if policy.is_generated(cls)}
    assert generated == {
        PathClass.LIT_IMPORT,
        PathClass.CANDIDATE,
        PathClass.PPT_IMPORT,
        PathClass.PPT_KNOWLEDGE,
        PathClass.AUDIT_REPORT,
    }
    assert policy.stamp_keys == ("generated_by", "body_sha256")


@pytest.mark.parametrize(
    ("path_class", "expected"),
    [
        (PathClass.CANDIDATE, {"decision"}),
        (PathClass.PPT_IMPORT, {"project", "target"}),
        (PathClass.LIT_IMPORT, {"status"}),
        (PathClass.PPT_KNOWLEDGE, set()),
        (PathClass.AUDIT_REPORT, set()),
    ],
)
def test_human_owned_keys_are_common_plus_class_keys(
    policy: EffectivePolicy, path_class: PathClass, expected: set[str]
) -> None:
    common = {"tags", "aliases", "cssclasses"}
    assert policy.human_owned_keys(path_class) == frozenset(common | expected)


def test_stamp_applies_to_non_human_create_and_overwrite_of_generated(
    policy: EffectivePolicy,
) -> None:
    path = SAMPLE_PATHS[PathClass.PPT_KNOWLEDGE]
    assert policy.authorize(intent(AG, C, path)).stamp is True
    assert policy.authorize(intent(AG, O, path)).stamp is True
    assert policy.authorize(intent(AG, P, path)).stamp is False
    assert policy.authorize(intent(HE, O, path)).stamp is False
    entity = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    assert policy.authorize(intent(HT, C, entity)).stamp is False


@pytest.mark.parametrize("origin", [HT, AG])
def test_overwrite_generated_unedited_is_allowed(
    policy: EffectivePolicy, origin: WriteOrigin
) -> None:
    decision = policy.authorize(intent(origin, O, SAMPLE_PATHS[PathClass.PPT_IMPORT]))
    policy.check_content(decision, ContentFacts(size=10, text=OK_NOTE, unedited=True))


@pytest.mark.parametrize("reason", ["body_edited", "stamp_missing"])
def test_overwrite_generated_edited_by_human_is_refused(
    policy: EffectivePolicy, reason: str
) -> None:
    decision = policy.authorize(intent(AG, O, SAMPLE_PATHS[PathClass.PPT_KNOWLEDGE]))
    facts = ContentFacts(size=10, text=OK_NOTE, unedited=False, edit_reason=reason)
    error = refusal(lambda: policy.check_content(decision, facts))
    assert error.code == "generated_file_edited"
    assert error.details == {"reason": reason}
    assert error.rule == "overwrite.generated"
    with_pending = error.with_details(pending_id="0123456789abcdef")
    assert with_pending.details == {"reason": reason, "pending_id": "0123456789abcdef"}
    assert with_pending.code == error.code
    assert with_pending.path == error.path


def test_overwrite_generated_without_edit_check_is_refused(
    policy: EffectivePolicy,
) -> None:
    decision = policy.authorize(intent(AG, O, SAMPLE_PATHS[PathClass.PPT_KNOWLEDGE]))
    error = refusal(
        lambda: policy.check_content(decision, ContentFacts(size=10, text=OK_NOTE))
    )
    assert error.code == "generated_file_edited"


@pytest.mark.parametrize(
    ("path_class", "keys"),
    [
        (PathClass.CANDIDATE, ("invalidated",)),
        (PathClass.CANDIDATE, ("slide_hash", "source_sha256", "content_hash")),
        (PathClass.PPT_IMPORT, ("source_missing",)),
        (PathClass.LIT_IMPORT, ("source_missing",)),
    ],
)
def test_patch_machine_keys_is_allowed(
    policy: EffectivePolicy, path_class: PathClass, keys: tuple[str, ...]
) -> None:
    check_patch(policy, HT, SAMPLE_PATHS[path_class], keys, None, has_generated_by=True)


@pytest.mark.parametrize(
    ("path_class", "key"),
    [
        (PathClass.CANDIDATE, "decision"),
        (PathClass.CANDIDATE, "tags"),
        (PathClass.PPT_IMPORT, "project"),
        (PathClass.PPT_IMPORT, "target"),
        (PathClass.LIT_IMPORT, "status"),
        (PathClass.PPT_KNOWLEDGE, "aliases"),
        (PathClass.PPT_KNOWLEDGE, "generated_by"),
        (PathClass.AUDIT_REPORT, "body_sha256"),
        (PathClass.AUDIT_REPORT, "type"),
    ],
)
def test_patch_human_owned_never_or_stamp_key_is_refused(
    policy: EffectivePolicy, path_class: PathClass, key: str
) -> None:
    path = SAMPLE_PATHS[path_class]
    error = refusal(
        lambda: check_patch(policy, HT, path, (key,), None, has_generated_by=True)
    )
    assert error.code == "patch_key_not_allowed"
    assert error.details == {"keys": [key]}


def test_patch_machine_keys_without_generated_by_is_refused(
    policy: EffectivePolicy,
) -> None:
    path = SAMPLE_PATHS[PathClass.CANDIDATE]
    error = refusal(lambda: check_patch(policy, AG, path, ("invalidated",), None))
    assert error.code == "not_generated"


def test_human_patch_of_human_owned_key_is_allowed(policy: EffectivePolicy) -> None:
    path = SAMPLE_PATHS[PathClass.CANDIDATE]
    check_patch(policy, HE, path, ("decision", "type", "tags"), None)


# --- content checks (02 3.2 위조 방지, 3.3 content_checks, limits) ------------------


@pytest.mark.parametrize("origin", [HT, AG])
@pytest.mark.parametrize("value", ["approved", "rejected", '""'])
def test_non_human_candidate_with_decided_value_is_forged(
    policy: EffectivePolicy, origin: WriteOrigin, value: str
) -> None:
    decision = policy.authorize(intent(origin, C, SAMPLE_PATHS[PathClass.CANDIDATE]))
    facts = ContentFacts(size=10, text=CANDIDATE_TEXT.format(decision=value))
    error = refusal(lambda: policy.check_content(decision, facts))
    assert error.code == "candidate_decision_forged"


def test_non_human_candidate_without_decision_is_forged(
    policy: EffectivePolicy,
) -> None:
    decision = policy.authorize(intent(AG, C, SAMPLE_PATHS[PathClass.CANDIDATE]))
    facts = ContentFacts(size=10, text="---\ntype: ppt_link_candidate\n---\n")
    error = refusal(lambda: policy.check_content(decision, facts))
    assert error.code == "candidate_decision_forged"


def test_non_human_candidate_pending_is_allowed(policy: EffectivePolicy) -> None:
    decision = policy.authorize(intent(AG, C, SAMPLE_PATHS[PathClass.CANDIDATE]))
    text = CANDIDATE_TEXT.format(decision='"pending"')
    policy.check_content(decision, ContentFacts(size=10, text=text))


def test_human_unlink_candidate_may_be_rejected(policy: EffectivePolicy) -> None:
    decision = policy.authorize(
        intent(HE, C, SAMPLE_PATHS[PathClass.CANDIDATE], detail="api:approvals.unlink")
    )
    text = CANDIDATE_TEXT.format(decision="rejected")
    policy.check_content(decision, ContentFacts(size=10, text=text))


@pytest.mark.parametrize(
    "text",
    [
        "---\ntype: x\ntype: y\n---\n",
        "---\nsample: [[S-001]]\n---\n",
        "---\nnested:\n  a: 1\n---\n",
        "---\ntype: x\n",
        "---\n- a\n- b\n---\n",
        "---\nkey: &a 1\nother: *a\n---\n",
    ],
)
def test_non_human_md_with_invalid_frontmatter_is_refused(
    policy: EffectivePolicy, text: str
) -> None:
    decision = policy.authorize(intent(HT, C, SAMPLE_PATHS[PathClass.INBOX_NOTE]))
    error = refusal(
        lambda: policy.check_content(decision, ContentFacts(size=10, text=text))
    )
    assert error.code == "frontmatter_invalid"


def test_non_human_md_without_text_is_refused(policy: EffectivePolicy) -> None:
    decision = policy.authorize(intent(HT, C, SAMPLE_PATHS[PathClass.INBOX_NOTE]))
    error = refusal(lambda: policy.check_content(decision, ContentFacts(size=10)))
    assert error.code == "frontmatter_invalid"


def test_human_md_with_invalid_frontmatter_is_allowed(
    policy: EffectivePolicy,
) -> None:
    decision = policy.authorize(intent(HE, O, SAMPLE_PATHS[PathClass.OTHER_NOTE]))
    text = "---\nnested:\n  a: 1\n---\n"
    policy.check_content(decision, ContentFacts(size=10, text=text))


@pytest.mark.parametrize("origin", [HE, HT, AG])
def test_note_over_size_limit_is_refused(
    policy: EffectivePolicy, origin: WriteOrigin
) -> None:
    decision = policy.authorize(intent(origin, C, SAMPLE_PATHS[PathClass.CANDIDATE]))
    limit = policy.limits.max_note_bytes
    assert limit == 5 * 1024 * 1024
    text = CANDIDATE_TEXT.format(decision="pending")
    policy.check_content(decision, ContentFacts(size=limit, text=text))
    error = refusal(
        lambda: policy.check_content(decision, ContentFacts(size=limit + 1, text=text))
    )
    assert error.code == "size_limit"
    assert error.details == {"size": limit + 1, "limit": limit}


def test_attachment_over_size_limit_is_refused(policy: EffectivePolicy) -> None:
    decision = policy.authorize(
        intent(AG, A, SAMPLE_PATHS[PathClass.GENERATED_ATTACHMENT])
    )
    limit = policy.limits.max_attachment_bytes
    assert limit == 20 * 1024 * 1024
    policy.check_content(decision, ContentFacts(size=limit))
    error = refusal(
        lambda: policy.check_content(decision, ContentFacts(size=limit + 1))
    )
    assert error.code == "size_limit"


def test_evaluate_runs_both_phases(policy: EffectivePolicy) -> None:
    path = SAMPLE_PATHS[PathClass.CANDIDATE]
    good = ContentFacts(size=10, text=CANDIDATE_TEXT.format(decision="pending"))
    bad = ContentFacts(size=10, text=CANDIDATE_TEXT.format(decision="approved"))
    assert policy.evaluate(intent(AG, C, path), good).rule == "create.machine"
    assert refusal(lambda: policy.evaluate(intent(AG, C, path), bad)).code == (
        "candidate_decision_forged"
    )


# --- rollback hold (02 3.2 그 밖, 7.4) --------------------------------------------


def test_agent_write_on_held_path_is_refused(policy: EffectivePolicy) -> None:
    path = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    error = refusal(lambda: policy.authorize(intent(AG, P, path, held=True)))
    assert error.code == "rollback_hold"


def test_human_triggered_write_on_held_path_is_allowed(
    policy: EffectivePolicy,
) -> None:
    path = SAMPLE_PATHS[PathClass.ENTITY_NOTE]
    assert policy.authorize(intent(HT, P, path, held=True)).rule == (
        "patch.declared_keys"
    )


# --- origin_detail and suspension (02 3.1, 3.4, 3.5) -----------------------------


@pytest.mark.parametrize(
    "detail",
    ["api:notes.save", "worker:ppt_watcher", "plugin:trajectory_summary", "llm:track_b",
     "system:rollback", "system:bootstrap", "api:approvals.unlink"],
)  # fmt: skip
def test_valid_origin_detail_is_accepted(detail: str) -> None:
    assert validate_origin_detail(detail) == detail


@pytest.mark.parametrize(
    "detail", ["", "api", "API:x", "api:", "user:x", "api:Notes", "api:a b", "a:b"]
)
def test_invalid_origin_detail_raises_value_error(detail: str) -> None:
    with pytest.raises(ValueError):
        validate_origin_detail(detail)


def test_authorize_with_invalid_origin_detail_raises_value_error(
    policy: EffectivePolicy,
) -> None:
    with pytest.raises(ValueError):
        policy.authorize(intent(AG, C, "x.md", detail="nope"))


def test_writes_suspended_error_carries_reason(policy: EffectivePolicy) -> None:
    error = writes_suspended_error(
        intent(AG, C, SAMPLE_PATHS[PathClass.CANDIDATE]), "audit_degraded"
    )
    assert error.code == "writes_suspended"
    assert error.details == {"reason": "audit_degraded"}


def test_violation_error_exposes_design_fields(policy: EffectivePolicy) -> None:
    error = refusal(lambda: policy.authorize(intent(AG, C, "70_Projects/x.md")))
    assert error.to_dict() == {
        "code": "human_area",
        "path": "70_Projects/x.md",
        "op": "create",
        "origin": "agent",
        "origin_detail": "worker:ppt_watcher",
        "path_class": "project_hub",
        "rule": None,
        "details": {},
    }
    assert "human_area" in str(error)


# --- describe() (02 3.4, 05 3.14) -------------------------------------------------


def test_describe_lists_roots_expanded_patterns_and_protected_classes(
    policy: EffectivePolicy,
) -> None:
    described = policy.describe()
    assert described["read_only_roots"] == [
        {"id": "raw", "container_path": "/data/raw"},
        {"id": "ppt_watch", "container_path": "/data/ppt_watch"},
    ]
    assert set(described["protected_classes"]) == {c.value for c in PROTECTED_CLASSES}
    classes = {item["id"]: item for item in described["classes"]}
    assert list(classes) == [item["id"] for item in rules_dict()["path_classes"]]
    assert classes["project_hub"]["patterns"] == ["70_Projects/**/*.md"]
    assert "25_Sim_Runs/**/*.md" in classes["entity_note"]["patterns"]
    assert classes["project_hub"]["protected"] is True
    assert classes["candidate"]["allowed"]["agent"] == [
        {"op": "create", "rule": "create.machine", "when": []},
        {"op": "patch_frontmatter", "rule": "patch.machine_keys",
         "when": ["machine_keys"]},
    ]  # fmt: skip
    assert classes["canvas"]["allowed"]["human_edit"] == [
        {"op": "trash", "rule": "human_edit", "when": []},
        {"op": "write_canvas", "rule": "human_edit", "when": []},
    ]
    assert described["limits"] == {
        "max_note_bytes": 5242880,
        "max_attachment_bytes": 20971520,
    }


# --- loading rules.yaml (02 3.3, 3.4) ---------------------------------------------


def test_shipped_rules_load(policy: EffectivePolicy) -> None:
    assert policy.status == "ok"
    assert policy.load_error is None
    rules = load_rules(DEFAULT_RULES_PATH)
    assert rules.version == 1
    assert [rule.id for rule in rules.allow][0] == "create.machine"


Mutation = Callable[[dict[str, Any]], None]
YamlPath = tuple[str | int, ...]


def _parent(data: dict[str, Any], path: YamlPath) -> Any:  # noqa: ANN401
    target: Any = data
    for part in path:
        target = target[part]
    return target


def _set(path: YamlPath, value: object) -> Mutation:
    def mutate(data: dict[str, Any]) -> None:
        _parent(data, path[:-1])[path[-1]] = copy.deepcopy(value)

    return mutate


def _delete(path: YamlPath) -> Mutation:
    def mutate(data: dict[str, Any]) -> None:
        del _parent(data, path[:-1])[path[-1]]

    return mutate


def _append(path: YamlPath, value: object) -> Mutation:
    def mutate(data: dict[str, Any]) -> None:
        _parent(data, path).append(copy.deepcopy(value))

    return mutate


def _move_class(class_id: str, index: int) -> Mutation:
    def mutate(data: dict[str, Any]) -> None:
        classes = data["path_classes"]
        item = next(c for c in classes if c["id"] == class_id)
        classes.remove(item)
        classes.insert(index, item)

    return mutate


def _patterns(*patterns: str) -> Mutation:
    return _set(("path_classes", 0, "patterns"), list(patterns))


def _extra_class(class_id: str) -> Mutation:
    return _append(("path_classes",), {"id": class_id, "patterns": ["x/**"]})


def _extra_rule(
    op: str = "create", classes: str = "candidate", **fields: str
) -> Mutation:
    rule = {"id": "extra.rule", "origins": ["agent"], "op": op, "classes": [classes]}
    return _append(("allow",), {**rule, **fields})


LAST_CLASS: Final = len(PathClass) - 1
RESTORE_RULE: Final = 8
OVERWRITE_RULE: Final = 2
OWNED: Final = ("generated", "human_owned_keys")

MALFORMED_RULES: Final[Mapping[str, Mutation]] = {
    "unknown_top_key": _set(("surprise",), 1),
    "missing_top_key": _delete(("allow",)),
    "wrong_version": _set(("version",), 2),
    "version_bool": _set(("version",), True),
    "unknown_class_key": _set(("path_classes", 0, "extra"), 1),
    "unknown_class_id": _extra_class("mystery"),
    "missing_class": _delete(("path_classes", 3)),
    "duplicate_class": _extra_class("template"),
    "empty_patterns": _patterns(),
    "bad_pattern_token": _patterns("{Templates}/**"),
    "unbalanced_brace": _patterns("{templates/**"),
    "partial_double_star": _patterns("{templates}/a**"),
    "absolute_pattern": _patterns("/{templates}/**"),
    "backslash_pattern": _patterns("{templates}\\**"),
    "hub_after_writable_class": _move_class("project_hub", LAST_CLASS),
    "template_after_writable_class": _move_class("template", 5),
    "lit_human_after_entity_note": _move_class("lit_human", LAST_CLASS),
    "unknown_op": _set(("allow", 0, "op"), "delete"),
    "unknown_origin": _set(("allow", 0, "origins"), ["robot"]),
    "human_edit_origin_in_allow": _set(("allow", 0, "origins"), ["human_edit"]),
    "empty_origins": _set(("allow", 0, "origins"), []),
    "unknown_when": _set(("allow", OVERWRITE_RULE, "when"), ["always"]),
    "unknown_rule_class": _set(("allow", 0, "classes"), ["mystery"]),
    "duplicate_rule_id": _extra_rule(id="create.machine"),
    "allow_trash": _extra_rule(op="trash"),
    "allow_template": _extra_rule(classes="template"),
    "allow_lit_human": _extra_rule(classes="lit_human"),
    "allow_project_hub": _extra_rule(op="patch_frontmatter", classes="project_hub"),
    "allow_other_note": _extra_rule(classes="other_note"),
    "allow_attachment": _extra_rule(op="write_attachment", classes="attachment"),
    "wildcard_without_restore": _extra_rule(classes="*"),
    "restore_without_scope": _set(("allow", RESTORE_RULE, "when"), []),
    "restore_without_rollback_detail": _set(("allow", RESTORE_RULE, "details"), []),
    "scope_on_non_restore": _set(("allow", 0, "when"), ["rollback_scope"]),
    "human_edit_restore": _set(("human_edit", "ops"), ["create", "restore"]),
    "human_if_match_not_in_ops": _set(
        ("human_edit", "require_if_match"), ["write_attachment"]
    ),
    "never_keys_without_type": _set(("patch", "never_keys"), ["decision", "tags"]),
    "never_keys_without_decision": _set(("patch", "never_keys"), ["type", "tags"]),
    "stamp_keys_incomplete": _set(("generated", "stamp_keys"), ["generated_by"]),
    "human_owned_for_unknown_class": _set((*OWNED, "mystery"), ["x"]),
    "human_owned_for_non_generated": _set((*OWNED, "entity_note"), ["x"]),
    "generated_unknown_class": _set(("generated", "classes"), ["mystery"]),
    "limit_prefix_bad": _set(("origin_detail_limits", 0, "prefix"), "llm"),
    "limit_unknown_rule": _set(("origin_detail_limits", 0, "only_rules"), ["nope"]),
    "unknown_content_check": _set(("content_checks", "mystery"), {"a": "b"}),
    "content_check_value_not_string": _set(
        ("content_checks", "candidate_initial"), {"decision": 1}
    ),
    "negative_limit": _set(("limits", "max_note_bytes"), -1),
    "limit_as_string": _set(("limits", "max_note_bytes"), "5242880"),
    "extension_without_dot": _set(("writable_extensions", "anywhere"), ["md"]),
    "duplicate_root": _append(
        ("read_only_roots",), {"id": "raw", "container_path": "/x"}
    ),
}


@pytest.mark.parametrize(
    "mutation",
    [pytest.param(mutate, id=name) for name, mutate in MALFORMED_RULES.items()],
)
def test_malformed_rules_yaml_is_rejected(tmp_path: Path, mutation: Mutation) -> None:
    data = rules_dict()
    mutation(data)
    with pytest.raises(PolicyLoadError):
        load_rules(write_rules(tmp_path, data))


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("version: [1\n", id="yaml_syntax"),
        pytest.param("- 1\n- 2\n", id="not_mapping"),
        pytest.param("", id="empty"),
        pytest.param("version: 1\nversion: 1\n", id="duplicate_key"),
        pytest.param("version: !!python/object:os.system 1\n", id="unsafe_tag"),
    ],
)
def test_unparsable_rules_yaml_is_rejected(tmp_path: Path, text: str) -> None:
    target = tmp_path / "rules.yaml"
    target.write_text(text, encoding="utf-8")
    with pytest.raises(PolicyLoadError):
        load_rules(target)


def test_rules_yaml_not_utf8_is_rejected(tmp_path: Path) -> None:
    target = tmp_path / "rules.yaml"
    target.write_bytes(b"version: \xff\n")
    with pytest.raises(PolicyLoadError):
        load_rules(target)


def test_missing_rules_yaml_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(PolicyLoadError):
        load_rules(tmp_path / "absent.yaml")


def test_broken_rules_suspend_non_human_writes(
    tmp_path: Path, registry: ProfileRegistry
) -> None:
    data = rules_dict()
    data["patch"]["never_keys"] = ["tags"]
    policy = EffectivePolicy.load(write_rules(tmp_path, data), registry)
    assert policy.status == "error"
    assert policy.load_error is not None and "never_keys" in policy.load_error
    path = SAMPLE_PATHS[PathClass.CANDIDATE]
    for origin in (HT, AG):
        error = refusal(lambda o=origin: policy.authorize(intent(o, C, path)))
        assert error.code == "writes_suspended"
        assert error.details == {"reason": "policy_error"}
    assert policy.describe() == {}


def test_broken_rules_keep_human_edits_on_notes_and_canvases(
    tmp_path: Path, registry: ProfileRegistry
) -> None:
    policy = EffectivePolicy.load(tmp_path / "absent.yaml", registry)
    assert policy.status == "error"
    assert (
        policy.authorize(intent(HE, O, SAMPLE_PATHS[PathClass.PROJECT_HUB])).rule
        == "human_edit"
    )
    assert policy.authorize(intent(HE, W, "x/board.canvas")).require_if_match
    for op, path in ((W, "x/note.md"), (C, "x/board.canvas"), (C, "_a/p.png")):
        error = refusal(lambda o=op, p=path: policy.authorize(intent(HE, o, p)))
        assert error.code == "default_deny"


def test_load_with_valid_rules_returns_working_policy(
    registry: ProfileRegistry,
) -> None:
    policy = EffectivePolicy.load(DEFAULT_RULES_PATH, registry)
    assert policy.status == "ok"
    assert policy.classify(SAMPLE_PATHS[PathClass.PROJECT_HUB]) is PathClass.PROJECT_HUB
