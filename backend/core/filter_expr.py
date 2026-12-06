"""Filter expressions shared by profiles, forms, tables and lineage (docs 01 3.3).

One grammar serves ``options_filter``, ``required_when``, ``target_filter``,
``default_query.where`` and the ``where`` of ``table`` presets::

    expr   = clause { "and" clause }
    clause = field cmp value | field "in" "[" value { "," value } "]"
           | field "contains" value | field "is empty" | field "is not empty"
    cmp    = "==" | "!=" | "<" | "<=" | ">" | ">="
    value  = number | true | false | "double-quoted string" | bare-word | $name

There is no ``or``, no parentheses and no function. Tokens are separated by any
whitespace; ``[``, ``]`` and ``,`` need no spaces around them. Inside a quoted
string ``\\"`` and ``\\\\`` are the only escapes. The text is NFC-normalised
before parsing, so error positions refer to the normalised text.

Evaluation follows docs 01 3.1 and 3.3: empty values (missing key, ``None``,
``""``, ``[]``, the marker ``⟦?⟧``) are true only for ``is empty`` and ``!=``;
strings compare case-sensitively; links compare by the note they name (basename,
case-insensitive); ``<`` and friends order numbers, dates and datetimes;
``contains`` looks at list items, link-list targets and text substrings.
``$today`` is always today's date from :mod:`backend.core.clock`.
"""

from __future__ import annotations

import math
import operator
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime
from typing import Final, Literal, cast

from backend.core.clock import today_local

MAX_FILTER_CHARS: Final = 300
UNCERTAIN_MARKER: Final = "⟦?⟧"
NAME_FIELD: Final = "name"
NAME_FIELD_TYPE: Final = "text"
TODAY_VARIABLE: Final = "today"
BUILTIN_VARIABLES: Final = frozenset({TODAY_VARIABLE})

ComparisonOp = Literal["==", "!=", "<", "<=", ">", ">="]
ClauseOp = Literal[
    "==", "!=", "<", "<=", ">", ">=", "in", "contains", "is empty", "is not empty"
]

COMPARISON_OPS: Final[tuple[ComparisonOp, ...]] = ("==", "!=", "<", "<=", ">", ">=")
IN_OP: Final = "in"
CONTAINS_OP: Final = "contains"
IS_EMPTY_OP: Final = "is empty"
IS_NOT_EMPTY_OP: Final = "is not empty"
AND_WORD: Final = "and"
RESERVED_WORDS: Final = frozenset({AND_WORD, "or"})
UNSUPPORTED_JOINERS: Final = frozenset({"or"})

FIELD_TYPES: Final = frozenset(
    {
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
    }
)
SCALAR_TYPES: Final = frozenset(
    {"text", "enum", "path", "date", "datetime", "number", "bool", "link"}
)
ORDERED_TYPES: Final = frozenset({"number", "date", "datetime"})
CONTAINS_TYPES: Final = frozenset({"list", "link_list", "text"})
ALLOWED_TYPES_BY_OP: Final[Mapping[str, frozenset[str]]] = {
    **{op: SCALAR_TYPES for op in ("==", "!=", IN_OP)},
    **{op: ORDERED_TYPES for op in ("<", "<=", ">", ">=")},
    CONTAINS_OP: CONTAINS_TYPES,
    IS_EMPTY_OP: FIELD_TYPES,
    IS_NOT_EMPTY_OP: FIELD_TYPES,
}
LIST_ITEM_TYPES: Final[Mapping[str, str]] = {"link_list": "link", "list": "text"}
TODAY_COMPATIBLE_TYPES: Final = frozenset({"date", "datetime", "text", "enum", "path"})

SYNTAX_ERROR_CODES: Final = frozenset(
    {
        "too_long",
        "empty_expression",
        "unterminated_string",
        "bad_escape",
        "unsupported_syntax",
        "expected_field",
        "expected_operator",
        "expected_value",
        "expected_list",
        "unclosed_list",
        "unexpected_token",
        "bad_variable",
        "empty_value_literal",
    }
)
TYPE_ERROR_CODES: Final = frozenset(
    {"unknown_field", "operator_not_allowed", "value_type_mismatch"}
)

NUMBER_PATTERN: Final = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
DATE_PATTERN: Final = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
DATETIME_PATTERN: Final = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?"
)
TRUE_TEXT: Final = "true"
FALSE_TEXT: Final = "false"
WIKILINK_OPEN: Final = "[["
WIKILINK_CLOSE: Final = "]]"
MARKDOWN_SUFFIX: Final = ".md"
QUOTE: Final = '"'
BACKSLASH: Final = "\\"
ESCAPABLE: Final = frozenset({QUOTE, BACKSLASH})
PARENTHESES: Final = frozenset("()")
_TokenKind = Literal["word", "string", "lbracket", "rbracket", "comma", "end"]
PUNCTUATION_KINDS: Final[Mapping[str, _TokenKind]] = {
    "[": "lbracket",
    "]": "rbracket",
    ",": "comma",
}
WORD_BREAKS: Final = frozenset(PUNCTUATION_KINDS) | PARENTHESES | {QUOTE}


class FilterError(ValueError):
    """A filter expression that does not parse or does not fit the declared fields.

    ``code`` is one of :data:`SYNTAX_ERROR_CODES` or :data:`TYPE_ERROR_CODES`;
    ``position`` is a 0-based character offset into the NFC-normalised text.
    """

    def __init__(self, code: str, position: int, message: str) -> None:
        super().__init__(f"{message} (code {code}, position {position})")
        self.code = code
        self.position = position
        self.message = message


@dataclass(frozen=True)
class LiteralValue:
    """A number, ``true``/``false``, bare word or quoted string, kept as text."""

    text: str
    position: int = dataclass_field(default=0, compare=False)


@dataclass(frozen=True)
class VariableRef:
    """``$name``: a preset parameter, another form field, or ``$today``."""

    name: str
    position: int = dataclass_field(default=0, compare=False)


Operand = LiteralValue | VariableRef


@dataclass(frozen=True)
class Clause:
    """One ``field op value`` condition; positions point into the source text."""

    field: str
    op: ClauseOp
    operands: tuple[Operand, ...] = ()
    position: int = dataclass_field(default=0, compare=False)
    op_position: int = dataclass_field(default=0, compare=False)


@dataclass(frozen=True)
class FilterExpr:
    """A parsed expression: every clause must hold (``and``).

    ``field_types`` maps field keys to the field types of docs 01 3.1. When it is
    set, comparisons use the declared type; otherwise they follow the runtime
    type of each value (a ``[[...]]`` string is read as a link).
    """

    clauses: tuple[Clause, ...]
    text: str = ""
    field_types: Mapping[str, str] | None = None

    @property
    def field_keys(self) -> tuple[str, ...]:
        """Referenced field keys, first occurrence order, without repeats."""
        return tuple(dict.fromkeys(clause.field for clause in self.clauses))

    @property
    def variable_names(self) -> tuple[str, ...]:
        """Referenced ``$`` names other than built-ins such as ``today``."""
        names = (
            operand.name
            for clause in self.clauses
            for operand in clause.operands
            if isinstance(operand, VariableRef)
            and operand.name not in BUILTIN_VARIABLES
        )
        return tuple(dict.fromkeys(names))

    def check_types(self, fields: Mapping[str, str]) -> None:
        """Raise :class:`FilterError` if an operator or literal misfits ``fields``."""
        _validate_field_type_names(fields)
        for clause in self.clauses:
            _check_clause_types(clause, fields)

    def matches(
        self,
        values: Mapping[str, object],
        variables: Mapping[str, object] | None = None,
        *,
        note_name: str | None = None,
    ) -> bool:
        """Evaluate against one note's typed values.

        ``variables`` supplies ``$name`` values (a missing one is empty).
        ``note_name`` is the basename used for the ``name`` field; without it
        ``values["name"]`` is used.
        """
        bound = variables or {}
        return all(
            self._clause_matches(clause, values, bound, note_name)
            for clause in self.clauses
        )

    def _clause_matches(
        self,
        clause: Clause,
        values: Mapping[str, object],
        variables: Mapping[str, object],
        note_name: str | None,
    ) -> bool:
        value = _field_value(clause.field, values, note_name)
        kind = self._field_kind(clause.field)
        candidates = tuple(
            candidate
            for operand in clause.operands
            for candidate in _resolve_operand(operand, variables)
        )
        return _evaluate(clause.op, value, candidates, kind)

    def _field_kind(self, key: str) -> str | None:
        if key == NAME_FIELD:
            return NAME_FIELD_TYPE
        if self.field_types is None:
            return None
        return self.field_types.get(key)


def parse_filter(text: str, fields: Mapping[str, str] | None = None) -> FilterExpr:
    """Parse ``text``; with ``fields`` (key -> field type) also check the types.

    ``name`` (the note basename) is always a known ``text`` field.
    """
    normalized = unicodedata.normalize("NFC", text)
    if len(normalized) > MAX_FILTER_CHARS:
        raise FilterError(
            "too_long",
            MAX_FILTER_CHARS,
            f"filter is longer than {MAX_FILTER_CHARS} characters",
        )
    if not normalized.strip():
        raise FilterError("empty_expression", 0, "filter is empty")
    clauses = _Parser(_tokenize(normalized)).parse()
    if fields is None:
        return FilterExpr(clauses=clauses, text=normalized)
    expr = FilterExpr(clauses=clauses, text=normalized, field_types=dict(fields))
    expr.check_types(fields)
    return expr


# --- tokenizer ------------------------------------------------------------------


@dataclass(frozen=True)
class _Token:
    kind: _TokenKind
    text: str
    position: int


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
        elif char in PARENTHESES:
            raise FilterError(
                "unsupported_syntax", index, "parentheses are not allowed"
            )
        elif char in PUNCTUATION_KINDS:
            tokens.append(_Token(PUNCTUATION_KINDS[char], char, index))
            index += 1
        elif char == QUOTE:
            token, index = _read_string(text, index)
            tokens.append(token)
        else:
            token, index = _read_word(text, index)
            tokens.append(token)
    tokens.append(_Token("end", "", len(text)))
    return tokens


def _read_string(text: str, start: int) -> tuple[_Token, int]:
    chars: list[str] = []
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == QUOTE:
            return _Token("string", "".join(chars), start), index + 1
        if char == BACKSLASH:
            escaped = text[index + 1] if index + 1 < len(text) else ""
            if not escaped:
                break
            if escaped not in ESCAPABLE:
                raise FilterError(
                    "bad_escape", index, 'only \\" and \\\\ are valid escapes'
                )
            chars.append(escaped)
            index += 2
            continue
        chars.append(char)
        index += 1
    raise FilterError("unterminated_string", start, "string has no closing quote")


def _read_word(text: str, start: int) -> tuple[_Token, int]:
    index = start
    while index < len(text):
        char = text[index]
        if char.isspace() or char in WORD_BREAKS:
            break
        index += 1
    return _Token("word", text[start:index], start), index


# --- parser ---------------------------------------------------------------------


class _Parser:
    def __init__(self, tokens: Sequence[_Token]) -> None:
        self._tokens = tokens
        self._index = 0

    def parse(self) -> tuple[Clause, ...]:
        clauses = [self._clause()]
        while (token := self._advance()).kind != "end":
            if _is_word(token, AND_WORD):
                clauses.append(self._clause())
            elif token.kind == "word" and token.text in UNSUPPORTED_JOINERS:
                raise FilterError(
                    "unsupported_syntax", token.position, "only 'and' joins clauses"
                )
            else:
                raise FilterError(
                    "unexpected_token",
                    token.position,
                    f"expected 'and' or the end, found {token.text!r}",
                )
        return tuple(clauses)

    def _advance(self) -> _Token:
        token = self._tokens[self._index]
        if token.kind != "end":
            self._index += 1
        return token

    def _clause(self) -> Clause:
        field_token = self._advance()
        if field_token.kind != "word" or not _is_field_key(field_token.text):
            raise FilterError(
                "expected_field", field_token.position, "expected a field key"
            )
        op_token = self._advance()
        op, operands = self._operator_and_operands(op_token)
        return Clause(
            field=field_token.text,
            op=op,
            operands=operands,
            position=field_token.position,
            op_position=op_token.position,
        )

    def _operator_and_operands(
        self, op_token: _Token
    ) -> tuple[ClauseOp, tuple[Operand, ...]]:
        if op_token.kind == "word":
            word = op_token.text
            if word in COMPARISON_OPS:
                return cast(ComparisonOp, word), (self._value(),)
            if word == IN_OP:
                return IN_OP, self._value_list()
            if word == CONTAINS_OP:
                return CONTAINS_OP, (self._value(),)
            if word == "is":
                return self._emptiness(), ()
        raise FilterError(
            "expected_operator",
            op_token.position,
            "expected ==, !=, <, <=, >, >=, in, contains or is [not] empty",
        )

    def _emptiness(self) -> ClauseOp:
        token = self._advance()
        negated = _is_word(token, "not")
        if negated:
            token = self._advance()
        if _is_word(token, "empty"):
            return IS_NOT_EMPTY_OP if negated else IS_EMPTY_OP
        raise FilterError(
            "expected_operator", token.position, "expected 'is [not] empty'"
        )

    def _value_list(self) -> tuple[Operand, ...]:
        opening = self._advance()
        if opening.kind != "lbracket":
            raise FilterError("expected_list", opening.position, "expected '['")
        operands = [self._value()]
        while (token := self._advance()).kind != "rbracket":
            if token.kind == "comma":
                operands.append(self._value())
            elif token.kind == "end":
                raise FilterError("unclosed_list", token.position, "expected ']'")
            else:
                raise FilterError(
                    "unexpected_token", token.position, "expected ',' or ']'"
                )
        return tuple(operands)

    def _value(self) -> Operand:
        token = self._advance()
        if token.kind == "string":
            return _literal(token)
        if token.kind != "word" or token.text in RESERVED_WORDS:
            raise FilterError("expected_value", token.position, "expected a value")
        if token.text.startswith("$"):
            return _variable(token)
        return _literal(token)


def _is_word(token: _Token, word: str) -> bool:
    return token.kind == "word" and token.text == word


def _is_field_key(text: str) -> bool:
    return text.isidentifier() and text not in RESERVED_WORDS


def _literal(token: _Token) -> LiteralValue:
    if _is_empty(token.text):
        raise FilterError(
            "empty_value_literal",
            token.position,
            "compare with an empty value using 'is empty' or 'is not empty'",
        )
    return LiteralValue(token.text, position=token.position)


def _variable(token: _Token) -> VariableRef:
    name = token.text[1:]
    if not _is_field_key(name):
        raise FilterError(
            "bad_variable", token.position, "'$' must be followed by a name"
        )
    return VariableRef(name, position=token.position)


# --- type checking --------------------------------------------------------------


def _validate_field_type_names(fields: Mapping[str, str]) -> None:
    unknown = sorted(set(fields.values()) - FIELD_TYPES)
    if unknown:
        raise ValueError(f"unknown field type(s): {', '.join(unknown)}")


def _declared_type(key: str, fields: Mapping[str, str]) -> str | None:
    if key == NAME_FIELD:
        return NAME_FIELD_TYPE
    return fields.get(key)


def _check_clause_types(clause: Clause, fields: Mapping[str, str]) -> None:
    field_type = _declared_type(clause.field, fields)
    if field_type is None:
        raise FilterError(
            "unknown_field", clause.position, f"unknown field {clause.field!r}"
        )
    if field_type not in ALLOWED_TYPES_BY_OP[clause.op]:
        raise FilterError(
            "operator_not_allowed",
            clause.op_position,
            f"'{clause.op}' does not apply to {field_type} field {clause.field!r}",
        )
    for operand in clause.operands:
        if not _operand_fits(operand, field_type):
            raise FilterError(
                "value_type_mismatch",
                operand.position,
                f"value does not fit {field_type} field {clause.field!r}",
            )


def _operand_fits(operand: Operand, field_type: str) -> bool:
    if isinstance(operand, VariableRef):
        return operand.name != TODAY_VARIABLE or field_type in TODAY_COMPATIBLE_TYPES
    parser = LITERAL_CHECKS.get(field_type)
    return parser is None or parser(operand.text) is not None


# --- value helpers --------------------------------------------------------------


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _is_empty(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        stripped = _nfc(value).strip()
        return stripped in ("", UNCERTAIN_MARKER)
    if isinstance(value, list | tuple):
        return all(_is_empty(item) for item in value)
    if isinstance(value, Mapping):
        return not value
    return False


def _as_text(value: object) -> str:
    if isinstance(value, bool):
        return TRUE_TEXT if value else FALSE_TEXT
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, date | datetime):
        return value.isoformat()
    return _nfc(str(value))


def _as_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in (TRUE_TEXT, FALSE_TEXT):
            return lowered == TRUE_TEXT
    return None


def _as_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str) and NUMBER_PATTERN.fullmatch(value.strip()):
        number = float(value.strip())
    else:
        return None
    return number if math.isfinite(number) else None


def _as_date(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if not isinstance(value, str):
        return None
    match = DATE_PATTERN.fullmatch(value.strip())
    if match is None:
        return None
    try:
        return datetime(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def _as_temporal(value: object) -> datetime | None:
    """A date (as midnight) or a naive datetime, or ``None``."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    as_date = _as_date(value)
    if as_date is not None or not isinstance(value, str):
        return as_date
    match = DATETIME_PATTERN.fullmatch(value.strip())
    if match is None:
        return None
    try:
        return datetime(*(int(part) for part in match.groups(default="0")))
    except ValueError:
        return None


LITERAL_CHECKS: Final[Mapping[str, Callable[[str], object | None]]] = {
    "number": _as_number,
    "bool": _as_bool,
    "date": _as_date,
    "datetime": _as_temporal,
}


def _is_wikilink(value: object) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return stripped.startswith(WIKILINK_OPEN) and stripped.endswith(WIKILINK_CLOSE)


def _link_key(value: object) -> str:
    """The case-folded basename a link value or note name points at."""
    target = _as_text(value).strip()
    if _is_wikilink(target):
        target = target[len(WIKILINK_OPEN) : -len(WIKILINK_CLOSE)]
    target = target.split("|", 1)[0].split("#", 1)[0].strip()
    if target.casefold().endswith(MARKDOWN_SUFFIX):
        target = target[: -len(MARKDOWN_SUFFIX)]
    return target.rsplit("/", 1)[-1].casefold()


# --- evaluation -----------------------------------------------------------------


def _field_value(
    key: str, values: Mapping[str, object], note_name: str | None
) -> object:
    if key == NAME_FIELD and note_name is not None:
        return note_name
    return values.get(key)


def _resolve_operand(
    operand: Operand, variables: Mapping[str, object]
) -> tuple[object, ...]:
    if isinstance(operand, LiteralValue):
        raw: object = operand.text
    elif operand.name == TODAY_VARIABLE:
        raw = today_local().isoformat()
    else:
        raw = variables.get(operand.name)
    items = raw if isinstance(raw, list | tuple) else (raw,)
    return tuple(item for item in items if not _is_empty(item))


def _evaluate(
    op: ClauseOp, value: object, candidates: tuple[object, ...], kind: str | None
) -> bool:
    if op == IS_EMPTY_OP:
        return _is_empty(value)
    if op == IS_NOT_EMPTY_OP:
        return not _is_empty(value)
    if op == "!=":
        return not _evaluate("==", value, candidates, kind)
    if _is_empty(value):
        return False
    if op in ("==", IN_OP):
        return any(_equals(value, candidate, kind) for candidate in candidates)
    if op == CONTAINS_OP:
        return any(_contains(value, candidate, kind) for candidate in candidates)
    return any(_ordered(value, candidate, kind, op) for candidate in candidates)


def _items(value: object, kind: str | None) -> tuple[tuple[object, str | None], ...]:
    """The non-empty scalars to compare: list items with their item type."""
    if isinstance(value, list | tuple):
        item_kind = LIST_ITEM_TYPES.get(kind) if kind is not None else None
        return tuple((item, item_kind) for item in value if not _is_empty(item))
    return ((value, kind),)


def _equals(value: object, candidate: object, kind: str | None) -> bool:
    return any(
        _scalar_equals(item, candidate, item_kind)
        for item, item_kind in _items(value, kind)
    )


def _scalar_equals(item: object, candidate: object, kind: str | None) -> bool:
    if kind == "link" or (
        kind is None and (_is_wikilink(item) or _is_wikilink(candidate))
    ):
        return _link_key(item) == _link_key(candidate)
    if kind == "bool" or isinstance(item, bool):
        left_bool = _as_bool(item)
        return left_bool is not None and left_bool == _as_bool(candidate)
    if kind == "number" or (kind is None and _as_number_value(item) is not None):
        left_number = _as_number(item)
        return left_number is not None and left_number == _as_number(candidate)
    if kind in ("date", "datetime"):
        left_time, right_time = _as_temporal(item), _as_temporal(candidate)
        if left_time is not None and right_time is not None:
            return left_time == right_time
    return _as_text(item) == _as_text(candidate)


def _as_number_value(value: object) -> float | None:
    """A runtime number (not a numeric string): how undeclared values are typed."""
    if isinstance(value, str):
        return None
    return _as_number(value)


def _contains(value: object, candidate: object, kind: str | None) -> bool:
    if isinstance(value, list | tuple):
        return _equals(value, candidate, kind)
    if isinstance(value, str) and kind in (None, "text"):
        return _as_text(candidate) in _nfc(value)
    return False


def _ordered(value: object, candidate: object, kind: str | None, op: str) -> bool:
    return any(
        _compare_scalars(item, candidate, item_kind, op)
        for item, item_kind in _items(value, kind)
    )


def _compare_scalars(
    item: object, candidate: object, kind: str | None, op: str
) -> bool:
    if kind in ("bool", "link") or isinstance(item, bool):
        return False
    pair: tuple[float, float] | tuple[datetime, datetime] | None = None
    if kind == "number" or (kind is None and _as_number_value(item) is not None):
        left_number, right_number = _as_number(item), _as_number(candidate)
        if left_number is not None and right_number is not None:
            pair = (left_number, right_number)
    else:
        left_time, right_time = _as_temporal(item), _as_temporal(candidate)
        if left_time is not None and right_time is not None:
            pair = (left_time, right_time)
    return pair is not None and ORDERINGS[op](pair[0], pair[1])


ORDERINGS: Final[Mapping[str, Callable[[object, object], bool]]] = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
