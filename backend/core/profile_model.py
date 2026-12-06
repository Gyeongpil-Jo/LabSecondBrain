"""Typed model of a profile pack (docs 01 chapter 2) and the registry's value types.

Every model is frozen and forbids unknown keys. ``ProfileSnapshot.model_dump(
mode="json")`` produces the keys of the ``profile.yaml`` tables in 01 chapter 2.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePath
from typing import Annotated, Any, Literal, TypeAlias

from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    Tag,
    field_serializer,
)

SCHEMA_VERSION = 1
DEFAULT_PRESET_LIMIT = 500
MAX_PRESET_LIMIT = 5000
DEFAULT_LINEAGE_DEPTH = 10
DEFAULT_PLUGIN_TIMEOUT_S = 60
MAX_PLUGIN_TIMEOUT_S = 600

FieldType: TypeAlias = Literal[
    "text",
    "number",
    "date",
    "datetime",
    "bool",
    "enum",
    "link",
    "link_list",
    "list",
    "path",
]
Owner: TypeAlias = Literal["human", "plugin", "system"]
Cardinality: TypeAlias = Literal["one", "many"]
CanvasColor: TypeAlias = Literal["1", "2", "3", "4", "5", "6"]
PresetKind: TypeAlias = Literal["table", "sql", "lineage", "backlinks"]
ParamType: TypeAlias = Literal["number", "integer", "text", "enum", "date", "note"]
LinkKind: TypeAlias = Literal["property", "body", "embed"]
ProfileSource: TypeAlias = Literal["builtin", "user"]
TrustState: TypeAlias = Literal["not_required", "confirmed", "required"]

Scalar: TypeAlias = StrictBool | StrictInt | StrictFloat | StrictStr
ParamValue: TypeAlias = Scalar | tuple[Scalar, ...]


class FrozenModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        serialize_by_alias=True,
        validate_by_alias=True,
        validate_by_name=True,
    )


class LocalizedPair(FrozenModel):
    ko: StrictStr
    en: StrictStr


LocalizedText: TypeAlias = StrictStr | LocalizedPair


# --- entities (01 2.3, 2.4) ------------------------------------------------------


class EnumValue(FrozenModel):
    value: StrictStr
    label: LocalizedText | None = None
    file_label: StrictStr | None = None


class DefaultQuery(FrozenModel):
    entity: StrictStr
    where: StrictStr


class FieldDef(FrozenModel):
    key: StrictStr
    type: FieldType
    label: LocalizedText | None = None
    values: tuple[StrictStr | EnumValue, ...] | None = None
    link_to: Literal["any"] | tuple[StrictStr, ...] | None = None
    options_filter: StrictStr | None = None
    default: Scalar | None = None
    default_query: DefaultQuery | None = None
    unit: StrictStr | None = None
    owner: Owner = "human"
    in_form: StrictBool = True
    required_when: StrictStr | None = None
    inverse_of: StrictStr | None = None

    def enum_values(self) -> tuple[str, ...]:
        """The allowed values of an ``enum`` field's own ``values`` list."""
        return tuple(
            item if isinstance(item, str) else item.value for item in self.values or ()
        )


class SequenceDef(FrozenModel):
    scope: tuple[StrictStr, ...]


class ParentLinkField(FrozenModel):
    field: StrictStr
    parent: StrictStr
    cardinality: Cardinality
    required: StrictBool


class EntityDef(FrozenModel):
    label: LocalizedText
    folder: StrictStr
    id_pattern: StrictStr | None = None
    id_example: StrictStr | None = None
    filename_template: StrictStr | None = None
    sequence: SequenceDef | None = None
    id_field: StrictStr | None = None
    template: StrictStr
    quick_capture: StrictBool = True
    fields: tuple[FieldDef, ...]
    required_fields: tuple[StrictStr, ...] = ()
    status_enum: tuple[StrictStr, ...] | None = None
    status_colors: dict[StrictStr, CanvasColor] | None = None
    parent_link_fields: tuple[ParentLinkField, ...] = ()

    def field(self, key: str) -> FieldDef | None:
        return next((item for item in self.fields if item.key == key), None)

    def allowed_values(self, key: str) -> tuple[str, ...]:
        """Enum values of ``key``; ``status`` takes ``status_enum`` when declared."""
        if key == "status" and self.status_enum is not None:
            return self.status_enum
        declared = self.field(key)
        return declared.enum_values() if declared is not None else ()


# --- other blocks (01 2.5, chapter 6) ---------------------------------------------


class QuickAction(FrozenModel):
    id: StrictStr
    title: LocalizedText
    action: Literal["create", "patch"]
    entity: StrictStr
    fields: tuple[StrictStr, ...]
    target_filter: StrictStr | None = None


class PresetParam(FrozenModel):
    name: StrictStr
    label: LocalizedText | None = None
    type: ParamType
    default: Scalar | None = None
    required: StrictBool = False
    values: tuple[StrictStr, ...] | None = None
    note_types: tuple[StrictStr, ...] | None = None
    min: StrictInt | StrictFloat | None = None
    max: StrictInt | StrictFloat | None = None


class Aggregate(FrozenModel):
    fn: Literal["count", "sum", "avg", "min", "max"]
    field: StrictStr | None = None
    as_: StrictStr = Field(alias="as")


class SortKey(FrozenModel):
    by: StrictStr
    dir: Literal["asc", "desc"] = "asc"


class TableSpec(FrozenModel):
    entity: StrictStr
    where: StrictStr | None = None
    columns: tuple[StrictStr, ...] | None = None
    group_by: StrictStr | None = None
    aggregates: tuple[Aggregate, ...] = ()
    sort: tuple[SortKey, ...] = ()
    limit: StrictInt = Field(default=DEFAULT_PRESET_LIMIT, ge=1, le=MAX_PRESET_LIMIT)


class SqlSpec(FrozenModel):
    sql: StrictStr
    note_columns: tuple[StrictStr, ...] = ()


class LineageSpec(FrozenModel):
    root_param: StrictStr
    direction: Literal["ancestors", "descendants", "both"] = "descendants"
    include_types: tuple[StrictStr, ...] | None = None
    max_depth: StrictInt = Field(default=DEFAULT_LINEAGE_DEPTH, ge=1)


class BacklinksSpec(FrozenModel):
    target_param: StrictStr
    source_types: tuple[StrictStr, ...] | None = None
    link_kinds: tuple[LinkKind, ...] = ("property", "body", "embed")
    columns: tuple[StrictStr, ...] = ()


def spec_tag(value: Any) -> str:  # noqa: ANN401 - raw YAML or a model instance
    """Pick the spec model from the keys that only one ``kind`` has (01 6)."""
    if isinstance(value, BaseModel):
        return SPEC_TAGS[type(value)]
    keys = set(value) if isinstance(value, dict) else set()
    if "sql" in keys:
        return "sql"
    if "root_param" in keys:
        return "lineage"
    if "target_param" in keys:
        return "backlinks"
    return "table"


PresetSpec: TypeAlias = Annotated[
    Annotated[TableSpec, Tag("table")]
    | Annotated[SqlSpec, Tag("sql")]
    | Annotated[LineageSpec, Tag("lineage")]
    | Annotated[BacklinksSpec, Tag("backlinks")],
    Discriminator(spec_tag),
]
SPEC_TAGS: dict[type[BaseModel], str] = {
    TableSpec: "table",
    SqlSpec: "sql",
    LineageSpec: "lineage",
    BacklinksSpec: "backlinks",
}


class PresetView(FrozenModel):
    type: Literal["table", "bar"] = "table"
    x: StrictStr | None = None
    y: StrictStr | None = None


class QueryPreset(FrozenModel):
    id: StrictStr
    title: LocalizedText
    description: LocalizedText | None = None
    kind: PresetKind
    params: tuple[PresetParam, ...] = ()
    spec: PresetSpec
    view: PresetView | None = None


class AnalysisDef(FrozenModel):
    entity: StrictStr
    selector_field: StrictStr
    state_field: StrictStr
    pending_value: StrictStr
    done_value: StrictStr
    quality_field: StrictStr
    data_path_field: StrictStr


class AnalysisPluginDef(FrozenModel):
    id: StrictStr
    when: tuple[StrictStr, ...]
    module: StrictStr
    output_fields: tuple[StrictStr, ...]
    params: dict[StrictStr, ParamValue] = Field(default_factory=dict)
    timeout_s: StrictInt = Field(
        default=DEFAULT_PLUGIN_TIMEOUT_S, ge=1, le=MAX_PLUGIN_TIMEOUT_S
    )


class PptTargetEntity(FrozenModel):
    entity: StrictStr
    via: StrictStr | None = None


class CitekeyRule(FrozenModel):
    pattern: StrictStr
    generate: StrictStr


class LiteratureDef(FrozenModel):
    import_entity: StrictStr
    note_entity: StrictStr
    citekey: CitekeyRule


class AuditCheck(FrozenModel):
    id: StrictStr
    title: LocalizedText
    severity: Literal["warning", "info"]
    sql: StrictStr


class ProfileSnapshot(FrozenModel):
    """One validated ``profile.yaml`` (01 2.1). Immutable; shared by every caller."""

    schema_version: StrictInt
    id: StrictStr
    name: LocalizedText
    description: LocalizedText | None = None
    cloned_from: StrictStr | None = None
    folders: dict[StrictStr, StrictStr]
    entities: dict[StrictStr, EntityDef] = Field(min_length=1)
    lineage_chain: tuple[StrictStr, ...]
    quick_actions: tuple[QuickAction, ...] = ()
    query_presets: tuple[QueryPreset, ...] = ()
    analysis: AnalysisDef | None = None
    analysis_plugins: tuple[AnalysisPluginDef, ...] = ()
    ppt_target_entities: tuple[PptTargetEntity, ...] = ()
    literature: LiteratureDef | None = None
    audit_checks: tuple[AuditCheck, ...] = ()


# --- registry value types (01 1.2, 11) --------------------------------------------


ErrorCode: TypeAlias = Literal[
    "yaml_error",
    "schema_error",
    "bad_id",
    "bad_folders",
    "reserved_name",
    "unknown_reference",
    "bad_pattern",
    "bad_filter",
    "bad_lineage",
    "bad_preset",
    "bad_template",
]


class ProfileError(FrozenModel):
    code: ErrorCode
    path: StrictStr  # location in profile.yaml ("entities.run.fields[2]") or a file
    message: StrictStr


class ProfileLoadReport(FrozenModel):
    """``dir`` is the pack folder on the server, for the app's own use.

    JSON output (API payloads) carries only its name, which is the pack's path
    relative to its profiles root: no host path leaves the server (05 1.2).
    """

    id: StrictStr
    source: ProfileSource
    dir: StrictStr
    valid: StrictBool
    errors: tuple[ProfileError, ...] = ()

    @field_serializer("dir", when_used="json")
    def _dir_relative_to_profiles_root(self, value: str) -> str:
        return PurePath(value).name


class ProfileFile(FrozenModel):
    path: StrictStr  # pack-relative, "/" separated
    size: StrictInt
    sha256: StrictStr
    editable: StrictBool


class PluginFile(FrozenModel):
    path: StrictStr
    sha256: StrictStr
    size: StrictInt | None = None


class PluginTrust(FrozenModel):
    profile_id: StrictStr
    trust: TrustState
    confirmed_at: StrictStr | None = None
    files: tuple[PluginFile, ...] = ()


@dataclass(frozen=True)
class LineageEdge:
    child: str
    field: str
    parent: str
    cardinality: Cardinality
    required: bool
