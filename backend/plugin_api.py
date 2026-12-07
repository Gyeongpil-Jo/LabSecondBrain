"""Analysis plugin contract (docs 01 chapter 7).

This is the only app module a profile plugin may import. It must stay free of
other backend imports so plugin child processes load nothing else from the app.
"""

import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Final, Literal, TypeAlias

PLUGIN_API_VERSION: Final = 1

JsonValue: TypeAlias = (
    None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
)

QUALITY_VALUES: Final = ("ok", "check")
PLOT_NAME_PATTERN: Final = re.compile(r"^[a-z0-9_]{1,40}$")
MAX_PLOTS: Final = 4
MAX_PLOT_BYTES: Final = 5 * 1024 * 1024


@dataclass(frozen=True)
class AnalysisContext:
    note_name: str  # note basename
    note_type: str  # analysis.entity
    selector: str  # technique / kind value
    data_path: Path  # real path under the raw root (file or folder); read-only
    properties: Mapping[str, JsonValue]  # frontmatter copy, converted to declared types
    params: Mapping[str, JsonValue]  # analysis_plugins[].params
    output_dir: Path  # empty temp folder; plots are written here only


@dataclass(frozen=True)
class AnalysisResult:
    fields: Mapping[str, float]  # keys are a subset of output_fields
    # name (^[a-z0-9_]{1,40}$) -> PNG inside output_dir; at most 4, each <= 5 MiB
    plots: Mapping[str, str] = field(default_factory=dict)
    quality: Literal["ok", "check"] = "check"
    quality_reasons: Sequence[str] = ()  # at least one when quality is "check"
    # output_fields not computed because their input column is absent: the
    # analyzer writes them empty and keeps ``quality`` (01 7.1, 03 3.3)
    not_computed: Sequence[str] = ()

    def shape_errors(self) -> tuple[str, ...]:
        """Return contract violations that need no profile or filesystem context.

        Never raises: the runner turns a non-empty result into a "rejected" run
        (01 7.1). Checks that need context (keys outside ``output_fields``, plot
        files inside ``output_dir`` and their size) belong to the runner. NaN and
        infinity are not flagged here; the analyzer blanks those fields.
        """
        errors: list[str] = []
        if self.quality not in QUALITY_VALUES:
            errors.append(f"quality must be one of {QUALITY_VALUES}: {self.quality!r}")
        if self.quality == "check" and not self.quality_reasons:
            errors.append("quality 'check' requires at least one quality_reasons entry")
        errors.extend(
            f"quality_reasons entry is not a non-empty string: {reason!r}"
            for reason in self.quality_reasons
            if not isinstance(reason, str) or not reason.strip()
        )
        errors.extend(
            f"field {key!r} is not a number: {value!r}"
            for key, value in self.fields.items()
            if isinstance(value, bool) or not isinstance(value, int | float)
        )
        if len(self.plots) > MAX_PLOTS:
            errors.append(f"too many plots: {len(self.plots)} > {MAX_PLOTS}")
        errors.extend(
            f"plot name {name!r} does not match {PLOT_NAME_PATTERN.pattern}"
            for name in self.plots
            if not isinstance(name, str) or not PLOT_NAME_PATTERN.fullmatch(name)
        )
        errors.extend(self._not_computed_errors())
        return tuple(errors)

    def _not_computed_errors(self) -> list[str]:
        """``not_computed`` is a sequence of names that ``fields`` does not hold.

        A lone string or a value that cannot be iterated (``None``, a number) is
        one contract error, not a ``TypeError``.
        """
        value: object = self.not_computed
        if isinstance(value, str | bytes) or not isinstance(value, Iterable):
            return [f"not_computed must be a sequence of names: {value!r}"]
        names = tuple(value)
        errors = [
            f"not_computed entry is not a non-empty string: {name!r}"
            for name in names
            if not isinstance(name, str) or not name.strip()
        ]
        errors.extend(
            f"field {name!r} is both returned and not computed"
            for name in names
            if isinstance(name, str) and name in self.fields
        )
        return errors


class PluginInputError(Exception):
    """The input data cannot be read or has the wrong format."""


class BaseAnalysisPlugin(ABC):
    api_version: ClassVar[int] = PLUGIN_API_VERSION

    @abstractmethod
    def run(self, ctx: AnalysisContext) -> AnalysisResult: ...
