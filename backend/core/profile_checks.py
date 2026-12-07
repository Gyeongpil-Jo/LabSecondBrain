"""Stage-one cross references across a whole profile (docs 01 2.5, 5, 6, 7).

Entity blocks are checked by ``profile_entity_checks``; this module adds the
lineage chain, quick actions, presets, the analysis block, PPT targets, the
literature block and audit checks.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from backend.core.profile_entity_checks import CheckContext, EntityChecker
from backend.core.profile_model import (
    SPEC_TAGS,
    BacklinksSpec,
    EntityDef,
    ErrorCode,
    FieldDef,
    LineageSpec,
    ProfileError,
    QueryPreset,
    SqlSpec,
    TableSpec,
)
from backend.core.profile_rules import (
    ITEM_ID_PATTERN,
    MODULE_NAME_PATTERN,
    NAME_COLUMN,
    PLUGINS_DIR,
    SQL_PARAM_PATTERN,
    defines_top_level_class,
    field_types,
    sql_text_problem,
)

PLUGIN_CLASS_NAME: Final = "Plugin"
QUALITY_VALUES: Final = frozenset({"ok", "check"})
LITERATURE_FOLDER: Final = "{literature}"
LITERATURE_IMPORT_TEMPLATE: Final = "@{citekey}.import"
LITERATURE_NOTE_TEMPLATE: Final = "@{citekey}"
VIEW_KINDS: Final = frozenset({"table", "sql"})


class CrossReferenceChecker(CheckContext):
    """Every stage-one rule that needs the whole parsed profile."""

    def run(self) -> list[ProfileError]:
        for type_name, entity in self.profile.entities.items():
            EntityChecker(self, type_name, entity).run()
        self._check_lineage_chain()
        self._check_quick_actions()
        self._check_presets()
        self._check_analysis()
        self._check_ppt_targets()
        self._check_literature()
        self._check_audit_checks()
        return self.errors

    def _check_unique_ids(self, ids: Iterable[str], path: str, code: ErrorCode) -> None:
        seen: set[str] = set()
        for index, item_id in enumerate(ids):
            if not ITEM_ID_PATTERN.fullmatch(item_id) or item_id in seen:
                message = f"bad or repeated id {item_id!r}"
                self.add(code, f"{path}[{index}].id", message)
            seen.add(item_id)

    # lineage (01 5)

    def _check_lineage_chain(self) -> None:
        chain = self.profile.lineage_chain
        for index, type_name in enumerate(chain):
            self.require_type(type_name, f"lineage_chain[{index}]")
        if len(set(chain)) != len(chain):
            self.add("bad_lineage", "lineage_chain", "a type appears more than once")
        column = {type_name: index for index, type_name in enumerate(chain)}
        for child, entity in self.profile.entities.items():
            for index, link in enumerate(entity.parent_link_fields):
                path = f"entities.{child}.parent_link_fields[{index}]"
                missing = [name for name in (link.parent, child) if name not in column]
                if missing:
                    self.add("bad_lineage", path, f"{missing} not in lineage_chain")
                elif column[link.parent] >= column[child]:
                    message = f"{link.parent!r} must come before {child!r}"
                    self.add("bad_lineage", path, message)

    # quick actions (01 2.5)

    def _check_quick_actions(self) -> None:
        actions = self.profile.quick_actions
        self._check_unique_ids((a.id for a in actions), "quick_actions", "schema_error")
        for index, action in enumerate(actions):
            path = f"quick_actions[{index}]"
            entity = self.require_type(action.entity, f"{path}.entity")
            if entity is None:
                continue
            for key in action.fields:
                self.require_field(entity, key, f"{path}.fields")
            if action.target_filter is not None:
                if action.action != "patch":
                    message = "only patch actions take target_filter"
                    self.add("schema_error", f"{path}.target_filter", message)
                own = field_types(entity)
                self.check_filter(action.target_filter, own, f"{path}.target_filter")
            if action.action == "create":
                self._check_create_defaults(entity, action.fields, path)

    def _check_create_defaults(
        self, entity: EntityDef, form_fields: Iterable[str], path: str
    ) -> None:
        shown = set(form_fields)
        for key in entity.required_fields:
            declared = entity.field(key)
            if declared is None or key in shown or declared.owner != "human":
                continue
            if declared.default is None and declared.default_query is None:
                message = f"required {key!r} is not in the form and has no default"
                self.add("schema_error", f"{path}.fields", message)

    # presets (01 6)

    def _check_presets(self) -> None:
        presets = self.profile.query_presets
        self._check_unique_ids((p.id for p in presets), "query_presets", "bad_preset")
        for index, preset in enumerate(presets):
            PresetChecker(self, preset, f"query_presets[{index}]").run()

    # analysis (01 2.5, 7)

    def _check_analysis(self) -> None:
        analysis = self.profile.analysis
        if analysis is None:
            if self.profile.analysis_plugins:
                self.add("schema_error", "analysis_plugins", "needs an analysis block")
            return
        entity = self.require_type(analysis.entity, "analysis.entity")
        if entity is not None:
            AnalysisChecker(self, entity).run()

    # PPT targets (01 2.5)

    def _check_ppt_targets(self) -> None:
        for index, target in enumerate(self.profile.ppt_target_entities):
            path = f"ppt_target_entities[{index}]"
            entity = self.require_type(target.entity, f"{path}.entity")
            if entity is None or target.via is None:
                continue
            declared = self.require_field(entity, target.via, f"{path}.via")
            if declared is not None and declared.type != "link":
                self.add("schema_error", f"{path}.via", "via must be a link field")

    # literature (01 2.5, 8.3)

    def _check_literature(self) -> None:
        block = self.profile.literature
        if block is None:
            return
        self.check_regex(block.citekey.pattern, "literature.citekey.pattern")
        pairs = (
            (block.import_entity, "import_entity", LITERATURE_IMPORT_TEMPLATE),
            (block.note_entity, "note_entity", LITERATURE_NOTE_TEMPLATE),
        )
        for type_name, key, template in pairs:
            entity = self.require_type(type_name, f"literature.{key}")
            if entity is None:
                continue
            if (
                entity.folder != LITERATURE_FOLDER
                or entity.filename_template != template
            ):
                message = f"needs folder {LITERATURE_FOLDER} and name {template}"
                self.add("schema_error", f"literature.{key}", message)
        importer = self.entity(block.import_entity)
        if importer is not None:
            self._check_import_entity(importer)

    def _check_import_entity(self, entity: EntityDef) -> None:
        path = "literature.import_entity"
        if entity.quick_capture:
            self.add(
                "schema_error", path, "the import entity needs quick_capture: false"
            )
        human = [item.key for item in entity.fields if item.owner == "human"]
        if set(human) - {"status"}:
            self.add("schema_error", path, f"only status may be human-owned: {human}")

    # audit checks (01 5)

    def _check_audit_checks(self) -> None:
        checks = self.profile.audit_checks
        self._check_unique_ids((c.id for c in checks), "audit_checks", "bad_preset")
        for index, check in enumerate(checks):
            problem = sql_text_problem(check.sql)
            if problem is not None:
                self.add("bad_preset", f"audit_checks[{index}].sql", problem)
            for name in sorted(set(SQL_PARAM_PATTERN.findall(check.sql))):
                message = f"audit SQL takes no parameters: :{name}"
                self.add("unknown_reference", f"audit_checks[{index}].sql", message)


class PresetChecker:
    """One ``query_presets[]`` item (01 6)."""

    def __init__(self, context: CheckContext, preset: QueryPreset, path: str) -> None:
        self.context = context
        self.preset = preset
        self.path = path
        self.params = {param.name: param for param in preset.params}

    def _bad(self, where: str, message: str) -> None:
        self.context.add("bad_preset", f"{self.path}.{where}", message)

    def run(self) -> None:
        if len(self.params) != len(self.preset.params):
            self._bad("params", "parameter names repeat")
        for index, param in enumerate(self.preset.params):
            for type_name in param.note_types or ():
                self.context.require_type(type_name, f"{self.path}.params[{index}]")
        spec = self.preset.spec
        if SPEC_TAGS[type(spec)] != self.preset.kind:
            self._bad("spec", f"the spec keys do not fit kind {self.preset.kind!r}")
            return
        if isinstance(spec, TableSpec):
            self._check_table(spec)
        elif isinstance(spec, SqlSpec):
            self._check_sql(spec)
        elif isinstance(spec, LineageSpec):
            self._check_lineage(spec)
        else:
            self._check_backlinks(spec)
        self._check_view()

    def _check_view(self) -> None:
        view = self.preset.view
        if view is None:
            return
        if self.preset.kind not in VIEW_KINDS:
            self._bad("view", "only table and sql presets take a view")
        if view.type == "bar" and (view.x is None or view.y is None):
            self._bad("view", "a bar view needs x and y")

    def _check_table(self, spec: TableSpec) -> None:
        entity = self.context.require_type(spec.entity, f"{self.path}.spec.entity")
        if entity is None:
            return
        if spec.where is not None:
            path = f"{self.path}.spec.where"
            fields = field_types(entity)
            self.context.check_filter(spec.where, fields, path, self.params)
        grouped = [spec.group_by] if spec.group_by is not None else []
        for key in (*(spec.columns or ()), *grouped):
            if key != NAME_COLUMN:
                self.context.require_field(entity, key, f"{self.path}.spec")
        self._check_aggregates(spec, entity)
        aliases = {aggregate.as_ for aggregate in spec.aggregates}
        for sort in spec.sort:
            if sort.by != NAME_COLUMN and sort.by not in aliases:
                self.context.require_field(entity, sort.by, f"{self.path}.spec.sort")

    def _check_aggregates(self, spec: TableSpec, entity: EntityDef) -> None:
        if spec.group_by is not None and not spec.aggregates:
            self._bad("spec.aggregates", "group_by needs aggregates")
        for aggregate in spec.aggregates:
            if (aggregate.fn == "count") == (aggregate.field is not None):
                self._bad("spec.aggregates", f"field does not fit {aggregate.fn}")
            elif aggregate.field is not None:
                path = f"{self.path}.spec.aggregates"
                self.context.require_field(entity, aggregate.field, path)

    def _check_sql(self, spec: SqlSpec) -> None:
        problem = sql_text_problem(spec.sql)
        if problem is not None:
            self._bad("spec.sql", problem)
        for name in sorted(set(SQL_PARAM_PATTERN.findall(spec.sql))):
            if name not in self.params:
                message = f":{name} is not a declared parameter"
                self.context.add("unknown_reference", f"{self.path}.spec.sql", message)

    def _check_note_param(self, name: str, key: str) -> None:
        param = self.params.get(name)
        if param is None:
            message = f"parameter {name!r} is not declared"
            self.context.add("unknown_reference", f"{self.path}.spec.{key}", message)
        elif param.type != "note":
            self._bad(f"spec.{key}", f"parameter {name!r} must have type note")

    def _check_lineage(self, spec: LineageSpec) -> None:
        self._check_note_param(spec.root_param, "root_param")
        for type_name in spec.include_types or ():
            self.context.require_type(type_name, f"{self.path}.spec.include_types")

    def _check_backlinks(self, spec: BacklinksSpec) -> None:
        self._check_note_param(spec.target_param, "target_param")
        for type_name in spec.source_types or ():
            self.context.require_type(type_name, f"{self.path}.spec.source_types")


class AnalysisChecker:
    """The ``analysis`` block and ``analysis_plugins`` (01 2.5, 7)."""

    def __init__(self, context: CheckContext, entity: EntityDef) -> None:
        analysis = context.profile.analysis
        assert analysis is not None
        self.context = context
        self.entity = entity
        self.analysis = analysis

    def _field(
        self, key: str, expected: str, owner: str | None, path: str
    ) -> FieldDef | None:
        declared = self.context.require_field(self.entity, key, path)
        if declared is None:
            return None
        if declared.type != expected or (owner is not None and declared.owner != owner):
            rule = expected + (f" with owner {owner}" if owner else "")
            self.context.add("schema_error", path, f"{key!r} must be {rule}")
            return None
        return declared

    def run(self) -> None:
        analysis = self.analysis
        self._field(analysis.selector_field, "enum", None, "analysis.selector_field")
        if self._field(analysis.state_field, "enum", "system", "analysis.state_field"):
            allowed = self.entity.allowed_values(analysis.state_field)
            for key, value in (
                ("pending_value", analysis.pending_value),
                ("done_value", analysis.done_value),
            ):
                if value not in allowed:
                    message = f"{value!r} is not a value of {analysis.state_field!r}"
                    self.context.add("unknown_reference", f"analysis.{key}", message)
        path = "analysis.quality_field"
        if self._field(analysis.quality_field, "enum", "system", path):
            values = set(self.entity.allowed_values(analysis.quality_field))
            if values != QUALITY_VALUES:
                self.context.add(
                    "schema_error", path, "quality values must be ok, check"
                )
        self._field(analysis.data_path_field, "path", None, "analysis.data_path_field")
        self._check_plugins()

    def _check_plugins(self) -> None:
        selector_values = set(self.entity.allowed_values(self.analysis.selector_field))
        claimed: set[str] = set()
        ids: set[str] = set()
        for index, plugin in enumerate(self.context.profile.analysis_plugins):
            path = f"analysis_plugins[{index}]"
            if not ITEM_ID_PATTERN.fullmatch(plugin.id):
                # The id is the name in ``origin_detail`` ``plugin:<id>`` (01 2.5).
                message = f"bad plugin id {plugin.id!r}"
                self.context.add("schema_error", f"{path}.id", message)
            elif plugin.id in ids:
                self.context.add("schema_error", f"{path}.id", "repeated plugin id")
            ids.add(plugin.id)
            for value in plugin.when:
                if value not in selector_values:
                    message = f"{value!r} is not a selector value"
                    self.context.add("unknown_reference", f"{path}.when", message)
                elif value in claimed:
                    message = f"{value!r} is claimed twice"
                    self.context.add("schema_error", f"{path}.when", message)
                claimed.add(value)
            for key in plugin.output_fields:
                self._field(key, "number", "plugin", f"{path}.output_fields")
            self._check_module(plugin.module, f"{path}.module")

    def _check_module(self, module: str, path: str) -> None:
        """The module file must exist and define ``Plugin``; it is never imported."""
        if not MODULE_NAME_PATTERN.fullmatch(module):
            self.context.add("schema_error", path, f"bad module name {module!r}")
            return
        data = self.context.pack.read_bytes(f"{PLUGINS_DIR}/{module}.py")
        if data is None:
            message = f"plugins/{module}.py is missing"
            self.context.add("unknown_reference", path, message)
        elif not defines_top_level_class(data, PLUGIN_CLASS_NAME):
            message = f"plugins/{module}.py defines no class {PLUGIN_CLASS_NAME}"
            self.context.add("unknown_reference", path, message)
