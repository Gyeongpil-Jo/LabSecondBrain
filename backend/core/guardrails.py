"""Write policy: who may write what in the vault (docs 02 chapter 3, D-04, D-05).

The policy is data (``config/rules.yaml``) plus one evaluation path that
``VaultWriter`` calls for every write:

1. ``EffectivePolicy.authorize(intent)`` before the file is read (02 6.3 step 2):
   path class, origin, operation, ``origin_detail`` limits, rollback hold and
   rollback scope. It returns a ``PolicyDecision`` naming the content conditions
   that still have to hold.
2. ``EffectivePolicy.check_content(decision, facts)`` once the writer knows the
   new content and the state of the file on disk (02 6.3 step 5): size limits,
   flat frontmatter, the initial candidate ``decision`` and the ``when``
   conditions of the matched rule.

``evaluate()`` runs both. Every refusal is a ``GuardrailViolationError`` (02 3.5).
This module writes no files and calls no git.
"""

from __future__ import annotations

import itertools
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Protocol, TypeAlias

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationError,
)

from backend.core.note_file import STAMP_KEYS, UNSUPPORTED_TYPE, parse_note
from backend.core.profile_loader import UniqueKeySafeLoader

DEFAULT_RULES_PATH: Final = (
    Path(__file__).resolve().parents[2] / "config" / "rules.yaml"
)
RULES_VERSION: Final = 1
HUMAN_EDIT_RULE: Final = "human_edit"
ROLLBACK_DETAIL: Final = "system:rollback"
ALL_CLASSES: Final = "*"
ORIGIN_DETAIL_PATTERN: Final = re.compile(r"^([a-z]+):[a-z0-9_.\-]+$")
ORIGIN_DETAIL_PREFIXES: Final = frozenset({"api", "worker", "plugin", "llm", "system"})
LIMIT_PREFIX_PATTERN: Final = re.compile(r"^[a-z]+:$")
ROLE_TOKEN_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*$")
ENTITY_TOKEN: Final = "entity:*"
DOUBLE_STAR: Final = "**"
SEPARATOR: Final = "/"
NOTE_EXT: Final = ".md"
CANVAS_EXT: Final = ".canvas"
REQUIRED_NEVER_KEYS: Final = frozenset({"type", "decision"})
POLICY_ERROR_REASON: Final = "policy_error"
NOT_CHECKED_REASON: Final = "not_checked"
TEXT_MISSING_REASON: Final = "text_missing"


class WriteOrigin(StrEnum):
    """Who writes, fixed in code by each route and worker (D-04)."""

    HUMAN_EDIT = "human_edit"
    HUMAN_TRIGGERED = "human_triggered"
    AGENT = "agent"


class WriteOp(StrEnum):
    """The operations ``VaultWriter`` has (02 3.1). There is no unlink or rename."""

    CREATE = "create"
    OVERWRITE = "overwrite"
    PATCH_FRONTMATTER = "patch_frontmatter"
    TRASH = "trash"
    WRITE_ATTACHMENT = "write_attachment"
    WRITE_CANVAS = "write_canvas"
    RESTORE = "restore"


class PathClass(StrEnum):
    """The path classes of the policy table (02 3.2)."""

    TEMPLATE = "template"
    LIT_IMPORT = "lit_import"
    LIT_HUMAN = "lit_human"
    PROJECT_HUB = "project_hub"
    CANDIDATE = "candidate"
    PPT_IMPORT = "ppt_import"
    PPT_KNOWLEDGE = "ppt_knowledge"
    AUDIT_REPORT = "audit_report"
    CANVAS = "canvas"
    GENERATED_ATTACHMENT = "generated_attachment"
    ATTACHMENT = "attachment"
    INBOX_NOTE = "inbox_note"
    ENTITY_NOTE = "entity_note"
    OTHER_NOTE = "other_note"


class Condition(StrEnum):
    """The condition judges a rule's ``when`` may name (02 3.3); no others exist."""

    GENERATED_UNEDITED = "generated_unedited"
    MACHINE_KEYS = "machine_keys"
    DECLARED_AGENT_KEYS = "declared_agent_keys"
    ROLLBACK_SCOPE = "rollback_scope"


GuardrailCode: TypeAlias = Literal[
    "default_deny",
    "human_area",
    "delete_forbidden",
    "generated_file_edited",
    "patch_key_not_allowed",
    "patch_unknown_type",
    "not_generated",
    "llm_origin_forbidden",
    "candidate_decision_forged",
    "frontmatter_invalid",
    "rollback_hold",
    "restore_out_of_scope",
    "size_limit",
    "writes_suspended",
]
PolicyStatus: TypeAlias = Literal["ok", "error"]

HUMAN_AREA_CLASSES: Final = frozenset(
    {PathClass.TEMPLATE, PathClass.LIT_HUMAN, PathClass.PROJECT_HUB}
)
"""Refusals on these classes carry ``human_area`` instead of ``default_deny``."""

PROTECTED_CLASSES: Final = HUMAN_AREA_CLASSES | {
    PathClass.OTHER_NOTE,
    PathClass.ATTACHMENT,
}
"""No allow rule may give a non-human origin an operation here (02 3.4)."""

ORDER_EXEMPT: Final[Mapping[PathClass, frozenset[PathClass]]] = {
    PathClass.TEMPLATE: frozenset(),
    PathClass.LIT_HUMAN: frozenset({PathClass.LIT_IMPORT}),
    PathClass.PROJECT_HUB: frozenset({PathClass.LIT_IMPORT}),
}
"""Human-area classes precede every class an allow rule opens (first match wins),
so a folder nested in another role stays protected. ``lit_import`` is the one
exception: its narrower ``@*.import.md`` pattern must win over ``lit_human``."""

ATTACHMENT_CLASSES: Final = frozenset(
    {PathClass.GENERATED_ATTACHMENT, PathClass.ATTACHMENT}
)
CONTENT_OPS: Final = frozenset({WriteOp.CREATE, WriteOp.OVERWRITE})
STAMPED_OPS: Final = CONTENT_OPS
CANVAS_OPS: Final = frozenset({WriteOp.WRITE_CANVAS, WriteOp.TRASH, WriteOp.RESTORE})
FALLBACK_HUMAN_OPS: Final = (
    WriteOp.CREATE,
    WriteOp.OVERWRITE,
    WriteOp.PATCH_FRONTMATTER,
    WriteOp.TRASH,
    WriteOp.WRITE_CANVAS,
)
"""``human_edit`` while rules.yaml is broken: notes and canvases, no attachments."""

FALLBACK_IF_MATCH_OPS: Final = frozenset(FALLBACK_HUMAN_OPS) - {WriteOp.CREATE}


@dataclass(frozen=True)
class ContentCheckSpec:
    path_class: PathClass
    op: WriteOp
    code: GuardrailCode


CONTENT_CHECK_SPECS: Final[Mapping[str, ContentCheckSpec]] = {
    "candidate_initial": ContentCheckSpec(
        PathClass.CANDIDATE, WriteOp.CREATE, "candidate_decision_forged"
    ),
}
"""``content_checks`` names known to the code; each applies to one (class, op)."""


# --- errors ---------------------------------------------------------------------


class GuardrailViolationError(Exception):
    """A refused write (02 3.5). ``details`` never holds note content."""

    def __init__(
        self,
        code: GuardrailCode,
        *,
        path: str,
        op: WriteOp,
        origin: WriteOrigin,
        origin_detail: str,
        path_class: PathClass | None,
        rule: str | None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code: GuardrailCode = code
        self.path = path
        self.op = op
        self.origin = origin
        self.origin_detail = origin_detail
        self.path_class = path_class
        self.rule = rule
        self.details: dict[str, Any] = dict(details or {})
        super().__init__(
            f"{code}: {op.value} {path!r} by {origin.value} ({origin_detail})"
        )

    def with_details(self, **extra: object) -> GuardrailViolationError:
        """A copy with more details, e.g. the writer's ``pending_id``."""
        return GuardrailViolationError(
            self.code,
            path=self.path,
            op=self.op,
            origin=self.origin,
            origin_detail=self.origin_detail,
            path_class=self.path_class,
            rule=self.rule,
            details={**self.details, **extra},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "path": self.path,
            "op": self.op.value,
            "origin": self.origin.value,
            "origin_detail": self.origin_detail,
            "path_class": self.path_class.value if self.path_class else None,
            "rule": self.rule,
            "details": dict(self.details),
        }


class PolicyLoadError(Exception):
    """``rules.yaml`` is missing or malformed. The app suspends non-human writes."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


# --- rules.yaml model (02 3.3) ----------------------------------------------------


class _RulesModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReadOnlyRoot(_RulesModel):
    id: StrictStr
    container_path: StrictStr


class WritableExtensions(_RulesModel):
    anywhere: tuple[StrictStr, ...]
    attachments: tuple[StrictStr, ...]


class PathClassRule(_RulesModel):
    id: PathClass
    patterns: tuple[StrictStr, ...] = Field(min_length=1)


class HumanEditRules(_RulesModel):
    ops: tuple[WriteOp, ...]
    classes_excluded: tuple[PathClass, ...]
    require_if_match: tuple[WriteOp, ...]


class AllowRule(_RulesModel):
    id: StrictStr
    origins: tuple[WriteOrigin, ...] = Field(min_length=1)
    op: WriteOp
    classes: tuple[PathClass | Literal["*"], ...] = Field(min_length=1)
    details: tuple[StrictStr, ...] = ()
    when: tuple[Condition, ...] = ()

    def covers(self, path_class: PathClass | None) -> bool:
        if path_class is None:
            return False
        return ALL_CLASSES in self.classes or path_class in self.classes

    def matches(
        self,
        origin: WriteOrigin,
        origin_detail: str,
        op: WriteOp,
        path_class: PathClass | None,
    ) -> bool:
        return (
            origin in self.origins
            and op is self.op
            and self.covers(path_class)
            and (not self.details or origin_detail in self.details)
        )


class OriginDetailLimit(_RulesModel):
    prefix: StrictStr
    only_rules: tuple[StrictStr, ...]
    only_classes: tuple[PathClass, ...]

    def permits(self, rule: AllowRule | None, path_class: PathClass | None) -> bool:
        return (
            rule is not None
            and rule.id in self.only_rules
            and path_class in self.only_classes
        )


class GeneratedRules(_RulesModel):
    classes: tuple[PathClass, ...]
    stamp_keys: tuple[StrictStr, ...]
    human_owned_keys: dict[StrictStr, tuple[StrictStr, ...]]


class PatchRules(_RulesModel):
    never_keys: tuple[StrictStr, ...]


PositiveStrictInt: TypeAlias = Annotated[StrictInt, Field(gt=0)]


class Limits(_RulesModel):
    max_note_bytes: PositiveStrictInt
    max_attachment_bytes: PositiveStrictInt


class PolicyRules(_RulesModel):
    version: StrictInt
    read_only_roots: tuple[ReadOnlyRoot, ...]
    writable_extensions: WritableExtensions
    path_classes: tuple[PathClassRule, ...]
    human_edit: HumanEditRules
    allow: tuple[AllowRule, ...]
    origin_detail_limits: tuple[OriginDetailLimit, ...] = ()
    content_checks: dict[StrictStr, dict[StrictStr, StrictStr]] = {}
    generated: GeneratedRules
    patch: PatchRules
    limits: Limits


# --- pattern syntax (02 3.3) ------------------------------------------------------


@dataclass(frozen=True)
class _Literal:
    text: str


@dataclass(frozen=True)
class _Star:
    pass


@dataclass(frozen=True)
class _Token:
    name: str


@dataclass(frozen=True)
class _DoubleStar:
    pass


_Piece: TypeAlias = _Literal | _Star
_Segment: TypeAlias = tuple[_Piece, ...] | _Token | _DoubleStar
_PIECE_PATTERN: Final = re.compile(r"\*|[^{}*]+")
_TOKEN_SEGMENT: Final = re.compile(r"^\{([^{}]*)\}$")


def _parse_segment(segment: str, pattern: str) -> _Segment:
    if segment == DOUBLE_STAR:
        return _DoubleStar()
    token = _TOKEN_SEGMENT.match(segment)
    if token is not None:
        name = token.group(1)
        if name != ENTITY_TOKEN and not ROLE_TOKEN_PATTERN.fullmatch(name):
            raise PolicyLoadError(f"pattern {pattern!r}: unknown token {{{name}}}")
        return _Token(name)
    if DOUBLE_STAR in segment or "{" in segment or "}" in segment:
        raise PolicyLoadError(
            f"pattern {pattern!r}: '**' and tokens must be whole segments"
        )
    pieces = [
        _Star() if match.group() == "*" else _Literal(match.group())
        for match in _PIECE_PATTERN.finditer(segment)
    ]
    return tuple(pieces)


def parse_pattern(pattern: str) -> tuple[_Segment, ...]:
    """Split a path class pattern into segments; malformed ones raise."""
    if not pattern or "\\" in pattern:
        raise PolicyLoadError(f"pattern {pattern!r}: empty or has a backslash")
    segments = pattern.split(SEPARATOR)
    if any(not segment for segment in segments):
        raise PolicyLoadError(f"pattern {pattern!r}: empty segment or leading '/'")
    return tuple(_parse_segment(segment, pattern) for segment in segments)


def fold(text: str) -> str:
    """NFC + casefold: the comparison key of policy matching (02 3.2)."""
    nfc = unicodedata.normalize("NFC", text)
    return unicodedata.normalize("NFC", nfc.casefold())


def _segment_text(segment: _Segment) -> str:
    if isinstance(segment, _DoubleStar):
        return DOUBLE_STAR
    if isinstance(segment, _Token):
        return "{" + segment.name + "}"
    return "".join("*" if isinstance(p, _Star) else p.text for p in segment)


def _segment_regex(segment: tuple[_Piece, ...]) -> str:
    return "".join(
        "[^/]*" if isinstance(piece, _Star) else re.escape(fold(piece.text))
        for piece in segment
    )


def _glob_regex(segments: Sequence[_Segment]) -> str:
    parts: list[str] = []
    last = len(segments) - 1
    for index, segment in enumerate(segments):
        if isinstance(segment, _DoubleStar):
            parts.append(".+" if index == last else "(?:[^/]+/)*")
            continue
        assert not isinstance(segment, _Token)
        parts.append(_segment_regex(segment))
        if index != last:
            parts.append(SEPARATOR)
    return "".join(parts)


def _folder_segments(folder: str) -> tuple[_Segment, ...]:
    return tuple((_Literal(part),) for part in folder.split(SEPARATOR) if part)


@dataclass(frozen=True)
class ExpandedPattern:
    """One pattern with ``{role}`` and ``{entity:*}`` replaced by a real folder."""

    text: str
    regex: re.Pattern[str]


def expand_pattern(
    segments: Sequence[_Segment], values_for: Callable[[str], Sequence[str]]
) -> list[ExpandedPattern]:
    """Every combination of token values; a token without values yields nothing."""
    choices: list[list[tuple[_Segment, ...]]] = []
    for segment in segments:
        if isinstance(segment, _Token):
            folders = [value for value in values_for(segment.name) if value]
            choices.append([_folder_segments(value) for value in folders])
        else:
            choices.append([(segment,)])
    expanded: list[ExpandedPattern] = []
    for combination in itertools.product(*choices):
        flat = [segment for group in combination for segment in group]
        text = SEPARATOR.join(_segment_text(segment) for segment in flat)
        regex = re.compile(_glob_regex(flat))
        expanded.append(ExpandedPattern(text, regex))
    return expanded


# --- loading and validating rules.yaml (02 3.3, 3.4) --------------------------------


def _read_rules_text(path: Path) -> object:
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PolicyLoadError(
            f"{path.name}: cannot read: {type(exc).__name__}"
        ) from exc
    try:
        return yaml.load(text, Loader=UniqueKeySafeLoader)
    except yaml.YAMLError as exc:
        raise PolicyLoadError(f"{path.name}: YAML error: {exc}") from exc


def _class_problems(rules: PolicyRules) -> list[str]:
    ids = [item.id for item in rules.path_classes]
    problems: list[str] = []
    duplicates = sorted({c.value for c in ids if ids.count(c) > 1})
    if duplicates:
        problems.append(f"path_classes: duplicate ids {duplicates}")
    missing = sorted(c.value for c in set(PathClass) - set(ids))
    if missing:
        problems.append(f"path_classes: missing classes {missing}")
    for item in rules.path_classes:
        for pattern in item.patterns:
            try:
                parse_pattern(pattern)
            except PolicyLoadError as exc:
                problems.append(f"path_classes.{item.id.value}: {exc.message}")
    return problems


def _order_problems(rules: PolicyRules) -> list[str]:
    order = [item.id for item in rules.path_classes]
    opened = {cls for rule in rules.allow for cls in rule.classes if cls != ALL_CLASSES}
    problems: list[str] = []
    for first, exempt in ORDER_EXEMPT.items():
        if first not in order:
            continue
        earlier = sorted(
            cls.value
            for cls in opened - exempt
            if cls in order and order.index(cls) < order.index(first)
        )
        if earlier:
            problems.append(f"path_classes: {first.value} must precede {earlier}")
    return problems


def _allow_rule_problems(rule: AllowRule) -> list[str]:
    where = f"allow.{rule.id}"
    problems: list[str] = []
    if WriteOrigin.HUMAN_EDIT in rule.origins:
        problems.append(f"{where}: human_edit is governed by the human_edit block")
    if rule.op is WriteOp.TRASH:
        problems.append(f"{where}: no non-human origin may trash")
    scoped = Condition.ROLLBACK_SCOPE in rule.when
    if rule.op is WriteOp.RESTORE:
        if not scoped:
            problems.append(f"{where}: restore needs the rollback_scope condition")
        if rule.details != (ROLLBACK_DETAIL,):
            problems.append(f"{where}: restore is only for {ROLLBACK_DETAIL}")
    elif scoped:
        problems.append(f"{where}: rollback_scope applies to restore only")
    if not (rule.op is WriteOp.RESTORE and scoped):
        if ALL_CLASSES in rule.classes:
            problems.append(f"{where}: '*' is allowed only for a scoped restore")
        protected = sorted(c.value for c in PROTECTED_CLASSES if c in rule.classes)
        if protected:
            problems.append(f"{where}: protected classes {protected}")
    return problems


def _allow_problems(rules: PolicyRules) -> list[str]:
    ids = [rule.id for rule in rules.allow]
    problems = [
        f"allow: duplicate id {i!r}" for i in sorted(set(ids)) if ids.count(i) > 1
    ]
    for rule in rules.allow:
        problems.extend(_allow_rule_problems(rule))
    for limit in rules.origin_detail_limits:
        if not LIMIT_PREFIX_PATTERN.fullmatch(limit.prefix):
            problems.append(f"origin_detail_limits: bad prefix {limit.prefix!r}")
        unknown = sorted(set(limit.only_rules) - set(ids))
        if unknown:
            problems.append(f"origin_detail_limits: unknown rules {unknown}")
    return problems


def _human_edit_problems(rules: PolicyRules) -> list[str]:
    human = rules.human_edit
    problems: list[str] = []
    if WriteOp.RESTORE in human.ops:
        problems.append(f"human_edit: restore is only for {ROLLBACK_DETAIL}")
    stray = sorted(op.value for op in set(human.require_if_match) - set(human.ops))
    if stray:
        problems.append(f"human_edit: require_if_match not in ops {stray}")
    return problems


def _generated_problems(rules: PolicyRules) -> list[str]:
    generated = rules.generated
    problems: list[str] = []
    missing_stamps = sorted(set(STAMP_KEYS) - set(generated.stamp_keys))
    if missing_stamps:
        problems.append(f"generated.stamp_keys: missing {missing_stamps}")
    allowed_keys = {ALL_CLASSES} | {c.value for c in generated.classes}
    for key in generated.human_owned_keys:
        if key not in allowed_keys:
            problems.append(f"generated.human_owned_keys: {key!r} is not generated")
    missing_never = sorted(REQUIRED_NEVER_KEYS - set(rules.patch.never_keys))
    if missing_never:
        problems.append(f"patch.never_keys: missing {missing_never}")
    return problems


def _misc_problems(rules: PolicyRules) -> list[str]:
    problems: list[str] = []
    if rules.version != RULES_VERSION:
        problems.append(f"version: expected {RULES_VERSION}, got {rules.version}")
    root_ids = [root.id for root in rules.read_only_roots]
    if len(set(root_ids)) != len(root_ids):
        problems.append("read_only_roots: duplicate ids")
    extensions = rules.writable_extensions
    for ext in (*extensions.anywhere, *extensions.attachments):
        if not ext.startswith(".") or ext != ext.lower() or len(ext) < 2:
            problems.append(f"writable_extensions: bad extension {ext!r}")
    for name in rules.content_checks:
        if name not in CONTENT_CHECK_SPECS:
            problems.append(f"content_checks: unknown check {name!r}")
    return problems


def validate_rules(rules: PolicyRules) -> None:
    """Semantic checks beyond the model; any problem is a load error (02 3.4)."""
    problems = [
        *_misc_problems(rules),
        *_class_problems(rules),
        *_order_problems(rules),
        *_human_edit_problems(rules),
        *_allow_problems(rules),
        *_generated_problems(rules),
    ]
    if problems:
        raise PolicyLoadError("rules.yaml: " + "; ".join(problems))


def load_rules(path: Path = DEFAULT_RULES_PATH) -> PolicyRules:
    """Read and validate ``rules.yaml``; never falls back to other rules."""
    raw = _read_rules_text(path)
    if not isinstance(raw, dict):
        raise PolicyLoadError(f"{path.name}: the top level must be a mapping")
    try:
        rules = PolicyRules.model_validate(raw)
    except ValidationError as exc:
        raise PolicyLoadError(f"{path.name}: {exc}") from exc
    validate_rules(rules)
    return rules


# --- requests and decisions ---------------------------------------------------------


def validate_origin_detail(origin_detail: str) -> str:
    """Check ``<prefix>:<name>`` (02 3.1); a bad value is a programming error."""
    match = ORIGIN_DETAIL_PATTERN.fullmatch(origin_detail)
    if match is None or match.group(1) not in ORIGIN_DETAIL_PREFIXES:
        raise ValueError(f"invalid origin_detail {origin_detail!r}")
    return origin_detail


@dataclass(frozen=True)
class WriteIntent:
    """One write as the writer sees it before reading the file (02 6.3 step 2).

    ``path`` is the NFC vault path (``ResolvedPath.rel``). ``held`` says the path
    has a rollback hold (7.4). ``rollback_paths`` is the scope of a
    ``system:rollback`` batch: the paths the reverted batch wrote.
    """

    origin: WriteOrigin
    origin_detail: str
    op: WriteOp
    path: str
    held: bool = False
    rollback_paths: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ContentFacts:
    """What the writer knows after reading the file (02 6.3 step 5).

    ``size`` is the byte size of the bytes about to be written. ``text`` is the
    new note text for ``create`` and ``overwrite`` of a ``.md``. For a patch,
    ``patch_keys`` are the keys being changed, ``note_type`` is the note's
    ``type`` and ``has_generated_by`` says the file carries ``generated_by``.
    ``unedited`` is the result of the 02 4 pre-overwrite check and
    ``edit_reason`` its ``stamp_missing`` or ``body_edited``.
    """

    size: int
    text: str | None = None
    patch_keys: tuple[str, ...] = ()
    note_type: str | None = None
    has_generated_by: bool = False
    unedited: bool | None = None
    edit_reason: str | None = None


@dataclass(frozen=True)
class PolicyDecision:
    """An allowed write and what still has to hold for it (``conditions``)."""

    intent: WriteIntent
    path_class: PathClass | None
    rule: str
    conditions: tuple[Condition, ...] = ()
    require_if_match: bool = False
    generated: bool = False

    @property
    def is_human(self) -> bool:
        return self.intent.origin is WriteOrigin.HUMAN_EDIT

    @property
    def stamp(self) -> bool:
        """The writer stamps ``generated_by`` and ``body_sha256`` (02 4)."""
        return self.generated and not self.is_human and self.intent.op in STAMPED_OPS


def violation(
    code: GuardrailCode,
    intent: WriteIntent,
    *,
    path_class: PathClass | None = None,
    rule: str | None = None,
    details: Mapping[str, Any] | None = None,
) -> GuardrailViolationError:
    return GuardrailViolationError(
        code,
        path=intent.path,
        op=intent.op,
        origin=intent.origin,
        origin_detail=intent.origin_detail,
        path_class=path_class,
        rule=rule,
        details=details,
    )


def writes_suspended_error(intent: WriteIntent, reason: str) -> GuardrailViolationError:
    """The refusal for a suspended vault: policy, audit, git or vault state (3.5)."""
    return violation("writes_suspended", intent, details={"reason": reason})


def _decision_error(
    code: GuardrailCode,
    decision: PolicyDecision,
    details: Mapping[str, Any] | None = None,
) -> GuardrailViolationError:
    return violation(
        code,
        decision.intent,
        path_class=decision.path_class,
        rule=decision.rule,
        details=details,
    )


def _op_fits_class(op: WriteOp, path_class: PathClass) -> bool:
    """Canvases take only canvas writes and trash; notes take no canvas writes."""
    if path_class is PathClass.CANVAS:
        return op in CANVAS_OPS
    return op is not WriteOp.WRITE_CANVAS


def _fallback_class(path: str) -> PathClass:
    lowered = path.lower()
    if lowered.endswith(CANVAS_EXT):
        return PathClass.CANVAS
    if lowered.endswith(NOTE_EXT):
        return PathClass.OTHER_NOTE
    return PathClass.ATTACHMENT


# --- the effective policy (02 3.4) ---------------------------------------------------


class PolicyProfiles(Protocol):
    """What the policy reads from ``ProfileRegistry`` (01 1.2)."""

    def role_paths(self, role: str) -> list[str]: ...

    def entity_folders(self) -> list[str]: ...

    def agent_patch_keys(self, note_type: str) -> frozenset[str]: ...

    def entity_for_type(self, note_type: str) -> object | None: ...


@dataclass(frozen=True)
class _CompiledClass:
    path_class: PathClass
    patterns: tuple[ExpandedPattern, ...]

    def matches(self, folded_path: str) -> bool:
        return any(p.regex.fullmatch(folded_path) for p in self.patterns)


@dataclass(frozen=True)
class _Compiled:
    rules: PolicyRules
    classes: tuple[_CompiledClass, ...]
    human_owned: Mapping[PathClass, frozenset[str]] = field(default_factory=dict)


def _token_values(profiles: PolicyProfiles) -> Callable[[str], Sequence[str]]:
    def values_for(name: str) -> Sequence[str]:
        if name == ENTITY_TOKEN:
            return profiles.entity_folders()
        return profiles.role_paths(name)

    return values_for


def _compile(rules: PolicyRules, profiles: PolicyProfiles) -> _Compiled:
    values_for = _token_values(profiles)
    classes = tuple(
        _CompiledClass(
            item.id,
            tuple(
                expanded
                for pattern in item.patterns
                for expanded in expand_pattern(parse_pattern(pattern), values_for)
            ),
        )
        for item in rules.path_classes
    )
    owned = rules.generated.human_owned_keys
    common = frozenset(owned.get(ALL_CLASSES, ()))
    human_owned = {
        cls: common | frozenset(owned.get(cls.value, ()))
        for cls in rules.generated.classes
    }
    return _Compiled(rules, classes, human_owned)


class EffectivePolicy:
    """``rules.yaml`` expanded with the folder union of every profile (02 3.4).

    Build it at startup and again after ``ProfileRegistry.reload()``. When the
    rules failed to load, ``status`` is ``"error"``: non-human writes are refused
    with ``writes_suspended`` and ``human_edit`` keeps a fixed minimal rule set
    (notes and canvases, never attachments).
    """

    def __init__(
        self,
        compiled: _Compiled | None,
        profiles: PolicyProfiles,
        load_error: str | None = None,
    ) -> None:
        self._compiled = compiled
        self._profiles = profiles
        self._load_error = load_error

    @classmethod
    def build(cls, rules: PolicyRules, profiles: PolicyProfiles) -> EffectivePolicy:
        return cls(_compile(rules, profiles), profiles)

    @classmethod
    def suspended(cls, profiles: PolicyProfiles, load_error: str) -> EffectivePolicy:
        return cls(None, profiles, load_error)

    @classmethod
    def load(cls, path: Path, profiles: PolicyProfiles) -> EffectivePolicy:
        """Load ``rules.yaml``; a failure suspends the policy, never a default."""
        try:
            return cls.build(load_rules(path), profiles)
        except PolicyLoadError as exc:
            return cls.suspended(profiles, exc.message)

    # --- state ------------------------------------------------------------------

    @property
    def status(self) -> PolicyStatus:
        return "ok" if self._compiled is not None else "error"

    @property
    def load_error(self) -> str | None:
        return self._load_error

    @property
    def rules(self) -> PolicyRules | None:
        return self._compiled.rules if self._compiled is not None else None

    @property
    def limits(self) -> Limits:
        return self._require().rules.limits

    @property
    def stamp_keys(self) -> tuple[str, ...]:
        return self._require().rules.generated.stamp_keys

    def _require(self) -> _Compiled:
        if self._compiled is None:
            raise PolicyLoadError(self._load_error or "rules.yaml is not loaded")
        return self._compiled

    # --- lookups ----------------------------------------------------------------

    def classify(self, path: str) -> PathClass | None:
        """The first class whose pattern matches the NFC+casefold path."""
        folded = fold(path)
        for item in self._require().classes:
            if item.matches(folded):
                return item.path_class
        return None

    def is_generated(self, path_class: PathClass | None) -> bool:
        compiled = self._compiled
        return compiled is not None and path_class in compiled.rules.generated.classes

    def human_owned_keys(self, path_class: PathClass) -> frozenset[str]:
        """Keys carried over on regeneration: ``"*"`` plus the class's (02 4)."""
        return self._require().human_owned.get(path_class, frozenset())

    def agent_patch_keys(self, note_type: str) -> frozenset[str]:
        return self._profiles.agent_patch_keys(note_type)

    # --- phase 1: authorize -----------------------------------------------------

    def authorize(self, intent: WriteIntent) -> PolicyDecision:
        """Decide (origin, op, class) before the file is read; raise on refusal."""
        validate_origin_detail(intent.origin_detail)
        if self._compiled is None:
            return self._authorize_suspended(intent)
        path_class = self.classify(intent.path)
        if intent.origin is WriteOrigin.HUMAN_EDIT:
            decision = self._authorize_human(self._compiled, intent, path_class)
        else:
            decision = self._authorize_other(self._compiled, intent, path_class)
        self._check_detail_limits(self._compiled, decision)
        return decision

    def _authorize_suspended(self, intent: WriteIntent) -> PolicyDecision:
        if intent.origin is not WriteOrigin.HUMAN_EDIT:
            raise writes_suspended_error(intent, POLICY_ERROR_REASON)
        fallback = _fallback_class(intent.path)
        allowed = (
            intent.op in FALLBACK_HUMAN_OPS
            and fallback is not PathClass.ATTACHMENT
            and _op_fits_class(intent.op, fallback)
        )
        if not allowed:
            raise violation("default_deny", intent)
        return PolicyDecision(
            intent,
            None,
            HUMAN_EDIT_RULE,
            require_if_match=intent.op in FALLBACK_IF_MATCH_OPS,
        )

    def _authorize_human(
        self, compiled: _Compiled, intent: WriteIntent, path_class: PathClass | None
    ) -> PolicyDecision:
        human = compiled.rules.human_edit
        allowed = (
            path_class is not None
            and intent.op in human.ops
            and path_class not in human.classes_excluded
            and _op_fits_class(intent.op, path_class)
        )
        if not allowed:
            raise violation("default_deny", intent, path_class=path_class)
        return PolicyDecision(
            intent,
            path_class,
            HUMAN_EDIT_RULE,
            require_if_match=intent.op in human.require_if_match,
            generated=self.is_generated(path_class),
        )

    def _authorize_other(
        self, compiled: _Compiled, intent: WriteIntent, path_class: PathClass | None
    ) -> PolicyDecision:
        rule = next(
            (
                rule
                for rule in compiled.rules.allow
                if rule.matches(
                    intent.origin, intent.origin_detail, intent.op, path_class
                )
            ),
            None,
        )
        self._check_limit_for(compiled, intent, path_class, rule)
        if intent.op is WriteOp.TRASH:
            raise violation("delete_forbidden", intent, path_class=path_class)
        if rule is None:
            code: GuardrailCode = (
                "human_area" if path_class in HUMAN_AREA_CLASSES else "default_deny"
            )
            raise violation(code, intent, path_class=path_class)
        if intent.held and intent.origin is WriteOrigin.AGENT:
            raise violation(
                "rollback_hold", intent, path_class=path_class, rule=rule.id
            )
        conditions = tuple(c for c in rule.when if c is not Condition.ROLLBACK_SCOPE)
        if Condition.ROLLBACK_SCOPE in rule.when and not self._in_scope(intent):
            raise violation(
                "restore_out_of_scope", intent, path_class=path_class, rule=rule.id
            )
        return PolicyDecision(
            intent,
            path_class,
            rule.id,
            conditions=conditions,
            generated=self.is_generated(path_class),
        )

    @staticmethod
    def _in_scope(intent: WriteIntent) -> bool:
        wanted = fold(intent.path)
        return any(fold(path) == wanted for path in intent.rollback_paths)

    @staticmethod
    def _check_limit_for(
        compiled: _Compiled,
        intent: WriteIntent,
        path_class: PathClass | None,
        rule: AllowRule | None,
    ) -> None:
        for limit in compiled.rules.origin_detail_limits:
            if intent.origin_detail.startswith(limit.prefix) and not limit.permits(
                rule, path_class
            ):
                raise violation(
                    "llm_origin_forbidden",
                    intent,
                    path_class=path_class,
                    rule=rule.id if rule else None,
                )

    def _check_detail_limits(
        self, compiled: _Compiled, decision: PolicyDecision
    ) -> None:
        """``human_edit`` decisions also obey ``origin_detail_limits``."""
        if not decision.is_human:
            return
        for limit in compiled.rules.origin_detail_limits:
            if decision.intent.origin_detail.startswith(limit.prefix):
                raise _decision_error("llm_origin_forbidden", decision)

    # --- phase 2: content -------------------------------------------------------

    def check_content(self, decision: PolicyDecision, facts: ContentFacts) -> None:
        """Content-dependent checks (02 6.3 step 5); raise on refusal."""
        compiled = self._compiled
        if compiled is None:
            return
        self._check_size(compiled, decision, facts)
        if decision.is_human:
            return
        if self._writes_note_text(decision):
            parsed_values = self._check_frontmatter(decision, facts.text)
            self._check_initial_content(compiled, decision, parsed_values)
        if decision.intent.op is WriteOp.PATCH_FRONTMATTER:
            self._check_never_keys(compiled, decision, facts)
        for condition in decision.conditions:
            CONDITION_JUDGES[condition](self, compiled, decision, facts)

    def evaluate(self, intent: WriteIntent, facts: ContentFacts) -> PolicyDecision:
        """Both phases at once, for callers that already know the content."""
        decision = self.authorize(intent)
        self.check_content(decision, facts)
        return decision

    @staticmethod
    def _check_size(
        compiled: _Compiled, decision: PolicyDecision, facts: ContentFacts
    ) -> None:
        limits = compiled.rules.limits
        is_attachment = (
            decision.intent.op is WriteOp.WRITE_ATTACHMENT
            or decision.path_class in ATTACHMENT_CLASSES
        )
        limit = limits.max_attachment_bytes if is_attachment else limits.max_note_bytes
        if facts.size > limit:
            raise _decision_error(
                "size_limit", decision, {"size": facts.size, "limit": limit}
            )

    @staticmethod
    def _writes_note_text(decision: PolicyDecision) -> bool:
        intent = decision.intent
        return intent.op in CONTENT_OPS and intent.path.lower().endswith(NOTE_EXT)

    @staticmethod
    def _check_frontmatter(
        decision: PolicyDecision, text: str | None
    ) -> Mapping[str, object]:
        if text is None:
            raise _decision_error(
                "frontmatter_invalid", decision, {"reason": TEXT_MISSING_REASON}
            )
        parsed = parse_note(text)
        if parsed.fm_state == "error":
            raise _decision_error(
                "frontmatter_invalid", decision, {"fm_error": parsed.fm_error}
            )
        nested = [p.key for p in parsed.properties if p.type == UNSUPPORTED_TYPE]
        if nested:
            raise _decision_error("frontmatter_invalid", decision, {"keys": nested})
        return parsed.values()

    @staticmethod
    def _check_initial_content(
        compiled: _Compiled, decision: PolicyDecision, values: Mapping[str, object]
    ) -> None:
        for name, required in compiled.rules.content_checks.items():
            spec = CONTENT_CHECK_SPECS[name]
            if (spec.path_class, spec.op) != (decision.path_class, decision.intent.op):
                continue
            wrong = sorted(
                key
                for key, expected in required.items()
                if values.get(key) != unicodedata.normalize("NFC", expected)
            )
            if wrong:
                raise _decision_error(spec.code, decision, {"keys": wrong})

    @staticmethod
    def _check_never_keys(
        compiled: _Compiled, decision: PolicyDecision, facts: ContentFacts
    ) -> None:
        never = set(compiled.rules.patch.never_keys)
        _refuse_keys(decision, [key for key in facts.patch_keys if key in never])

    def _judge_generated_unedited(
        self, compiled: _Compiled, decision: PolicyDecision, facts: ContentFacts
    ) -> None:
        if facts.unedited is not True:
            reason = facts.edit_reason or NOT_CHECKED_REASON
            raise _decision_error("generated_file_edited", decision, {"reason": reason})

    def _judge_machine_keys(
        self, compiled: _Compiled, decision: PolicyDecision, facts: ContentFacts
    ) -> None:
        if not facts.has_generated_by:
            raise _decision_error("not_generated", decision)
        owned = (
            compiled.human_owned.get(decision.path_class, frozenset())
            if decision.path_class is not None
            else frozenset()
        )
        forbidden = (
            set(owned)
            | set(compiled.rules.patch.never_keys)
            | set(compiled.rules.generated.stamp_keys)
        )
        _refuse_keys(decision, [key for key in facts.patch_keys if key in forbidden])

    def _judge_declared_agent_keys(
        self, compiled: _Compiled, decision: PolicyDecision, facts: ContentFacts
    ) -> None:
        note_type = facts.note_type
        if note_type is None or self._profiles.entity_for_type(note_type) is None:
            raise _decision_error(
                "patch_unknown_type", decision, {"note_type": note_type}
            )
        allowed = self._profiles.agent_patch_keys(note_type)
        _refuse_keys(decision, [key for key in facts.patch_keys if key not in allowed])

    def _judge_rollback_scope(
        self, compiled: _Compiled, decision: PolicyDecision, facts: ContentFacts
    ) -> None:
        if not self._in_scope(decision.intent):
            raise _decision_error("restore_out_of_scope", decision)

    # --- describe (02 3.4, 05 3.14) ---------------------------------------------

    def describe(self) -> dict[str, Any]:
        """Read-only roots, expanded patterns with their allowed operations."""
        compiled = self._compiled
        if compiled is None:
            return {}
        rules = compiled.rules
        return {
            "version": rules.version,
            "read_only_roots": [
                root.model_dump(mode="json") for root in rules.read_only_roots
            ],
            "writable_extensions": rules.writable_extensions.model_dump(mode="json"),
            "classes": [
                self._describe_class(compiled, item) for item in compiled.classes
            ],
            "protected_classes": sorted(c.value for c in PROTECTED_CLASSES),
            "origin_detail_limits": [
                limit.model_dump(mode="json") for limit in rules.origin_detail_limits
            ],
            "limits": rules.limits.model_dump(mode="json"),
        }

    def _describe_class(
        self, compiled: _Compiled, item: _CompiledClass
    ) -> dict[str, Any]:
        cls = item.path_class
        human = compiled.rules.human_edit
        human_ops = [
            {"op": op.value, "rule": HUMAN_EDIT_RULE, "when": []}
            for op in human.ops
            if cls not in human.classes_excluded and _op_fits_class(op, cls)
        ]
        allowed: dict[str, list[dict[str, Any]]] = {
            WriteOrigin.HUMAN_EDIT.value: human_ops
        }
        for origin in (WriteOrigin.HUMAN_TRIGGERED, WriteOrigin.AGENT):
            allowed[origin.value] = [
                {"op": r.op.value, "rule": r.id, "when": [c.value for c in r.when]}
                for r in compiled.rules.allow
                if origin in r.origins and r.covers(cls)
            ]
        return {
            "id": cls.value,
            "patterns": [pattern.text for pattern in item.patterns],
            "protected": cls in PROTECTED_CLASSES,
            "generated": self.is_generated(cls),
            "allowed": allowed,
        }


def _refuse_keys(decision: PolicyDecision, keys: Iterable[str]) -> None:
    bad = sorted(dict.fromkeys(keys))
    if bad:
        raise _decision_error("patch_key_not_allowed", decision, {"keys": bad})


ConditionJudge: TypeAlias = Callable[
    [EffectivePolicy, _Compiled, PolicyDecision, ContentFacts], None
]
CONDITION_JUDGES: Final[Mapping[Condition, ConditionJudge]] = {
    Condition.GENERATED_UNEDITED: EffectivePolicy._judge_generated_unedited,
    Condition.MACHINE_KEYS: EffectivePolicy._judge_machine_keys,
    Condition.DECLARED_AGENT_KEYS: EffectivePolicy._judge_declared_agent_keys,
    Condition.ROLLBACK_SCOPE: EffectivePolicy._judge_rollback_scope,
}
"""The code-side judges behind ``when`` names (02 3.3)."""
