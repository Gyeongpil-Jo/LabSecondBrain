"""Stage-one rules of ``entities.<type>`` blocks (docs 01 2.3, 2.4, 4, 5).

``CheckContext`` collects errors and resolves references for every checker;
``profile_checks.CrossReferenceChecker`` extends it with the profile-wide rules.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from itertools import takewhile
from typing import Final

from backend.core.filter_expr import FilterError, parse_filter
from backend.core.profile_model import (
    EntityDef,
    ErrorCode,
    FieldDef,
    ProfileError,
    ProfileSnapshot,
)
from backend.core.profile_rules import (
    CLIP_VARIABLES,
    ENTITY_FORBIDDEN_ROLES,
    FIELD_KEY_PATTERN,
    FIELD_TOKEN_PATTERN,
    LIST_ONLY_KEYS,
    RESERVED_FIELD_KEYS,
    RESERVED_TYPES,
    TEMPLATE_NAME_PATTERN,
    TEMPLATES_DIR,
    TOKEN_PATTERN,
    TYPE_NAME_PATTERN,
    PackView,
    error,
    field_types,
    folder_value_problem,
    regex_problem,
)

FOLDER_TOKEN_TYPES: Final = frozenset({"text", "enum"})
NAME_TOKEN_TYPES: Final = frozenset({"text", "enum", "link", "date"})
SEQ_TOKEN: Final = "seq"
SEQ_FORMAT_PATTERN: Final = re.compile(r"^0[1-6]d$")
LABEL_FORMAT: Final = "label"
DATE_FORMATS: Final = frozenset({"YYYY-MM-DD", "YYMMDD", "YYYYMMDD"})
LINK_TYPES: Final = frozenset({"link", "link_list"})
UNKNOWN_FIELD: Final = "unknown_field"


class CheckContext:
    """Error list plus the reference lookups every stage-one checker needs."""

    def __init__(self, snapshot: ProfileSnapshot, pack: PackView) -> None:
        self.profile = snapshot
        self.pack = pack
        self.errors: list[ProfileError] = []

    def add(self, code: ErrorCode, path: str, message: str) -> None:
        self.errors.append(error(code, path, message))

    def entity(self, type_name: str) -> EntityDef | None:
        return self.profile.entities.get(type_name)

    def require_type(self, type_name: str, path: str) -> EntityDef | None:
        entity = self.entity(type_name)
        if entity is None:
            self.add("unknown_reference", path, f"type {type_name!r} is not declared")
        return entity

    def require_field(self, entity: EntityDef, key: str, path: str) -> FieldDef | None:
        declared = entity.field(key)
        if declared is None:
            self.add("unknown_reference", path, f"field {key!r} is not declared")
        return declared

    def check_regex(self, pattern: str, path: str) -> bool:
        problem = regex_problem(pattern)
        if problem is not None:
            self.add("bad_pattern", path, problem)
        return problem is None

    def check_filter(
        self,
        text: str,
        fields: Mapping[str, str] | None,
        path: str,
        variables: Iterable[str] | None = None,
    ) -> None:
        """Parse with ``filter_expr`` (01 3.3); ``variables`` limits ``$names``.

        An undeclared field is a reference error (01 1.2 ``unknown_reference``);
        every other parse or type error is ``bad_filter``.
        """
        try:
            expression = parse_filter(text, fields)
        except FilterError as exc:
            code: ErrorCode = (
                "unknown_reference" if exc.code == UNKNOWN_FIELD else "bad_filter"
            )
            self.add(code, path, str(exc))
            return
        if variables is None:
            return
        for name in sorted(set(expression.variable_names) - set(variables)):
            self.add("unknown_reference", path, f"${name} is not declared")


class EntityChecker:
    """Rules of one ``entities.<type>`` block."""

    def __init__(
        self, context: CheckContext, type_name: str, entity: EntityDef
    ) -> None:
        self.context = context
        self.type_name = type_name
        self.entity = entity
        self.path = f"entities.{type_name}"
        literature = context.profile.literature
        self.is_import = (
            literature is not None and literature.import_entity == type_name
        )

    def run(self) -> None:
        if not TYPE_NAME_PATTERN.fullmatch(self.type_name):
            self.context.add("schema_error", self.path, "bad type name")
        if self.type_name in RESERVED_TYPES:
            self.context.add("reserved_name", self.path, "this type is reserved")
        self._check_fields()
        self._check_key_lists()
        self._check_status()
        self._check_template()
        FolderChecker(self).run()
        self._check_id_pattern()
        NameTemplateChecker(self).run()
        self._check_parent_links()

    def _check_fields(self) -> None:
        seen: set[str] = set()
        for index, declared in enumerate(self.entity.fields):
            path = f"{self.path}.fields[{index}]"
            if not FIELD_KEY_PATTERN.fullmatch(declared.key) or declared.key in seen:
                message = f"bad or repeated key {declared.key!r}"
                self.context.add("schema_error", path, message)
            seen.add(declared.key)
            self._check_field_name(declared, path)
            FieldChecker(self, declared, path).run()

    def _check_field_name(self, declared: FieldDef, path: str) -> None:
        reserved = set(RESERVED_FIELD_KEYS)
        if self.is_import:
            reserved |= set(CLIP_VARIABLES)
        if declared.key in reserved:
            self.context.add("reserved_name", path, f"{declared.key!r} is reserved")
        if declared.key in LIST_ONLY_KEYS and declared.type != "list":
            self.context.add("reserved_name", path, f"{declared.key!r} must be a list")

    def _check_key_lists(self) -> None:
        for key in self.entity.required_fields:
            self.context.require_field(self.entity, key, f"{self.path}.required_fields")
        if self.entity.id_field is None:
            return
        path = f"{self.path}.id_field"
        declared = self.context.require_field(self.entity, self.entity.id_field, path)
        if declared is not None and declared.owner != "system":
            self.context.add("schema_error", path, "the id field needs owner: system")

    def _check_status(self) -> None:
        status = self.entity.field("status")
        if self.entity.status_enum is not None:
            if status is None or status.type != "enum" or status.values is not None:
                message = "status_enum needs a status enum field without values"
                self.context.add("schema_error", f"{self.path}.status_enum", message)
        colors = self.entity.status_colors
        if colors is None:
            return
        unknown = sorted(set(colors) - set(self.entity.status_enum or ()))
        if unknown:
            message = f"status_colors names values outside status_enum: {unknown}"
            self.context.add("unknown_reference", f"{self.path}.status_colors", message)

    def _check_template(self) -> None:
        name = self.entity.template
        path = f"{self.path}.template"
        if not TEMPLATE_NAME_PATTERN.fullmatch(name):
            self.context.add("schema_error", path, f"bad template file name {name!r}")
        elif not self.context.pack.is_file(f"{TEMPLATES_DIR}/{name}"):
            self.context.add("unknown_reference", path, f"templates/{name} is missing")

    def _check_id_pattern(self) -> None:
        pattern = self.entity.id_pattern
        if pattern is None:
            return
        if not self.context.check_regex(pattern, f"{self.path}.id_pattern"):
            return
        example = self.entity.id_example
        if example is not None and re.fullmatch(pattern, example) is None:
            message = f"id_example {example!r} does not match id_pattern"
            self.context.add("bad_pattern", f"{self.path}.id_example", message)

    def _check_parent_links(self) -> None:
        for index, link in enumerate(self.entity.parent_link_fields):
            path = f"{self.path}.parent_link_fields[{index}]"
            self.context.require_type(link.parent, f"{path}.parent")
            declared = self.context.require_field(
                self.entity, link.field, f"{path}.field"
            )
            if declared is None:
                continue
            expected = "link" if link.cardinality == "one" else "link_list"
            if declared.type != expected:
                message = f"{link.field!r} must be {expected} for {link.cardinality}"
                self.context.add("bad_lineage", path, message)
            targets = declared.link_to if isinstance(declared.link_to, tuple) else ()
            if link.parent not in targets:
                message = f"link_to of {link.field!r} does not name {link.parent!r}"
                self.context.add("bad_lineage", path, message)


class FolderChecker:
    """An entity ``folder``: ``{role}`` first, then literal or ``{field}`` parts."""

    def __init__(self, owner: EntityChecker) -> None:
        self.context = owner.context
        self.entity = owner.entity
        self.path = f"{owner.path}.folder"

    def run(self) -> None:
        segments = self.entity.folder.split("/")
        role = FIELD_TOKEN_PATTERN.fullmatch(segments[0])
        if role is not None:
            self._check_role(role.group(1))
        else:
            self._check_literal(segments[0])
            self._check_not_protected(segments)
        for segment in segments[1:]:
            if "{" in segment:
                self._check_tokens(segment)
            else:
                self._check_literal(segment)

    def _check_literal(self, segment: str) -> None:
        problem = folder_value_problem(segment)
        if problem is not None:
            self.context.add("bad_folders", self.path, problem)

    def _check_role(self, role: str) -> None:
        if role not in self.context.profile.folders:
            message = f"role {role!r} is not declared"
            self.context.add("unknown_reference", self.path, message)
        elif role in ENTITY_FORBIDDEN_ROLES:
            message = f"entities may not live in {{{role}}}"
            self.context.add("bad_folders", self.path, message)

    def _check_tokens(self, segment: str) -> None:
        for key in TOKEN_PATTERN.findall(segment):
            declared = self.context.require_field(self.entity, key, self.path)
            if declared is not None and declared.type not in FOLDER_TOKEN_TYPES:
                message = f"{{{key}}} must be a text or enum field"
                self.context.add("bad_folders", self.path, message)

    def _check_not_protected(self, segments: list[str]) -> None:
        literal = "/".join(takewhile(lambda segment: "{" not in segment, segments))
        for role in sorted(ENTITY_FORBIDDEN_ROLES):
            value = self.context.profile.folders.get(role)
            if value is not None and (literal + "/").startswith(value + "/"):
                message = f"the folder lies under {{{role}}}"
                self.context.add("bad_folders", self.path, message)


class FieldChecker:
    """Rules of one ``fields[]`` item (01 2.4)."""

    def __init__(self, owner: EntityChecker, declared: FieldDef, path: str) -> None:
        self.owner = owner
        self.context = owner.context
        self.declared = declared
        self.path = path

    def run(self) -> None:
        self._check_type_specific_keys()
        self._check_links()
        self._check_filters()
        self._check_inverse()

    def _misplaced(self, key: str, rule: str) -> None:
        self.context.add("schema_error", f"{self.path}.{key}", rule)

    def _check_type_specific_keys(self) -> None:
        item = self.declared
        uses_status_enum = (
            item.key == "status" and self.owner.entity.status_enum is not None
        )
        if item.type == "enum" and item.values is None and not uses_status_enum:
            self._misplaced("values", "an enum field needs values")
        if item.type != "enum" and item.values is not None:
            self._misplaced("values", "only enum fields take values")
        if item.unit is not None and item.type != "number":
            self._misplaced("unit", "only number fields take a unit")
        if item.owner == "plugin" and item.type != "number":
            self._misplaced("owner", "plugin-owned fields must be numbers")
        if item.default_query is not None and item.type != "link":
            self._misplaced("default_query", "only link fields take default_query")
        if item.inverse_of is not None and item.type != "link_list":
            self._misplaced("inverse_of", "only link_list fields take inverse_of")

    def _check_links(self) -> None:
        item = self.declared
        is_link = item.type in LINK_TYPES
        if is_link and item.link_to is None:
            self._misplaced("link_to", "link fields need link_to")
        has_link_keys = item.link_to is not None or item.options_filter is not None
        if not is_link and has_link_keys:
            self._misplaced("link_to", "only link fields take link_to, options_filter")
        if isinstance(item.link_to, tuple):
            for type_name in item.link_to:
                self.context.require_type(type_name, f"{self.path}.link_to")

    def _check_filters(self) -> None:
        item = self.declared
        own = field_types(self.owner.entity)
        if item.required_when is not None:
            path = f"{self.path}.required_when"
            self.context.check_filter(item.required_when, own, path, own)
        if item.options_filter is not None:
            path = f"{self.path}.options_filter"
            for fields in self._target_field_sets():
                self.context.check_filter(item.options_filter, fields, path, own)
        query = item.default_query
        if query is None:
            return
        target = self.context.require_type(query.entity, f"{self.path}.default_query")
        if target is not None:
            path = f"{self.path}.default_query.where"
            self.context.check_filter(query.where, field_types(target), path, own)

    def _target_field_sets(self) -> Iterator[Mapping[str, str] | None]:
        link_to = self.declared.link_to
        if not isinstance(link_to, tuple):
            yield None  # link_to: any, the fields are unknown
            return
        for type_name in link_to:
            target = self.context.entity(type_name)
            if target is not None:
                yield field_types(target)

    def _check_inverse(self) -> None:
        inverse = self.declared.inverse_of
        if inverse is None:
            return
        path = f"{self.path}.inverse_of"
        type_name, dot, key = inverse.partition(".")
        if not dot:
            self.context.add(
                "schema_error", path, "inverse_of must be '<type>.<field>'"
            )
            return
        target = self.context.require_type(type_name, path)
        if target is not None:
            self.context.require_field(target, key, path)


class NameTemplateChecker:
    """``filename_template`` tokens and ``sequence`` (01 2.3, 4): ``bad_pattern``."""

    def __init__(self, owner: EntityChecker) -> None:
        self.context = owner.context
        self.entity = owner.entity
        self.owner_path = owner.path
        self.path = f"{owner.path}.filename_template"

    def _bad(self, message: str) -> None:
        self.context.add("bad_pattern", self.path, message)

    def run(self) -> None:
        template = self.entity.filename_template
        sequence = self.entity.sequence
        if sequence is not None:
            for key in sequence.scope:
                path = f"{self.owner_path}.sequence.scope"
                self.context.require_field(self.entity, key, path)
        if template is None:
            if sequence is not None:
                self._bad("sequence needs a filename_template")
            return
        if any(brace in TOKEN_PATTERN.sub("", template) for brace in "{}"):
            self._bad("unbalanced braces")
            return
        has_seq = False
        for token in TOKEN_PATTERN.findall(template):
            has_seq = self._check_token(token) or has_seq
        if has_seq != (sequence is not None):
            self._bad("{seq:0Nd} and sequence must appear together")

    def _check_token(self, token: str) -> bool:
        """Report a bad token; return whether it is the ``{seq}`` token."""
        name, _, fmt = token.partition(":")
        if name == SEQ_TOKEN:
            if not SEQ_FORMAT_PATTERN.fullmatch(fmt):
                self._bad(f"{{{token}}} must be {{seq:0Nd}} with N from 1 to 6")
            return True
        problem = self._field_token_problem(name, fmt)
        if problem is not None:
            self._bad(f"{{{token}}}: {problem}")
        return False

    def _field_token_problem(self, name: str, fmt: str) -> str | None:
        declared = self.entity.field(name)
        if declared is None:
            return "names an undeclared field"
        if not fmt:
            if declared.type in NAME_TOKEN_TYPES:
                return None
            return f"a {declared.type} field cannot be a name token"
        if fmt == LABEL_FORMAT:
            return None if declared.type == "enum" else "':label' needs an enum field"
        if fmt in DATE_FORMATS:
            return None if declared.type == "date" else "a date format needs a date"
        return f"unknown format {fmt!r}"
