"""Behavior tests for the analysis plugin contract (docs 01 chapter 7)."""

import dataclasses
from pathlib import Path

import pytest

from backend.plugin_api import (
    MAX_PLOTS,
    PLUGIN_API_VERSION,
    AnalysisContext,
    AnalysisResult,
    BaseAnalysisPlugin,
    PluginInputError,
)


def _context(tmp_path: Path) -> AnalysisContext:
    return AnalysisContext(
        note_name="S12-raman",
        note_type="measurement",
        selector="Raman",
        data_path=tmp_path / "S12.csv",
        properties={"sample": "[[S12]]", "laser_nm": 532},
        params={"min_snr": 5.0},
        output_dir=tmp_path / "out",
    )


class _EchoPlugin(BaseAnalysisPlugin):
    def run(self, ctx: AnalysisContext) -> AnalysisResult:
        if not ctx.data_path.exists():
            raise PluginInputError(f"missing input: {ctx.data_path.name}")
        return AnalysisResult(fields={"snr": 12.5}, quality="ok")


def test_subclass_without_run_cannot_be_instantiated() -> None:
    class Incomplete(BaseAnalysisPlugin):
        pass

    with pytest.raises(TypeError):
        Incomplete()  # type: ignore[abstract]


def test_base_plugin_without_subclass_cannot_be_instantiated() -> None:
    with pytest.raises(TypeError):
        BaseAnalysisPlugin()  # type: ignore[abstract]


def test_plugin_subclass_defaults_to_current_api_version() -> None:
    assert PLUGIN_API_VERSION == 1
    assert _EchoPlugin.api_version == PLUGIN_API_VERSION
    assert _EchoPlugin().api_version == 1


def test_plugin_with_unreadable_input_raises_plugin_input_error(
    tmp_path: Path,
) -> None:
    with pytest.raises(PluginInputError):
        _EchoPlugin().run(_context(tmp_path))
    assert issubclass(PluginInputError, Exception)


def test_plugin_with_readable_input_returns_result(tmp_path: Path) -> None:
    (tmp_path / "S12.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    result = _EchoPlugin().run(_context(tmp_path))
    assert result.fields == {"snr": 12.5}
    assert result.quality == "ok"
    assert result.shape_errors() == ()


def test_context_is_frozen_assignment_raises(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    with pytest.raises(dataclasses.FrozenInstanceError):
        ctx.note_name = "other"  # type: ignore[misc]


def test_result_is_frozen_assignment_raises() -> None:
    result = AnalysisResult(fields={})
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.quality = "ok"  # type: ignore[misc]


def test_result_defaults_quality_check_with_no_plots_or_reasons() -> None:
    result = AnalysisResult(fields={"snr": 1.0})
    assert result.quality == "check"
    assert dict(result.plots) == {}
    assert tuple(result.quality_reasons) == ()


def test_result_defaults_do_not_share_plot_mapping() -> None:
    first = AnalysisResult(fields={})
    second = AnalysisResult(fields={})
    assert first.plots is not second.plots


def test_result_check_without_reasons_is_flagged() -> None:
    errors = AnalysisResult(fields={"snr": 3.1}).shape_errors()
    assert any("quality_reasons" in error for error in errors)


def test_result_check_with_reason_is_not_flagged() -> None:
    result = AnalysisResult(
        fields={"snr": 3.1},
        quality="check",
        quality_reasons=("snr 3.1 < min_snr 5.0",),
    )
    assert result.shape_errors() == ()


def test_result_unknown_quality_is_flagged() -> None:
    result = AnalysisResult(fields={}, quality="good")  # type: ignore[arg-type]
    assert any("quality" in error for error in result.shape_errors())


def test_result_bad_plot_name_is_flagged() -> None:
    result = AnalysisResult(
        fields={}, plots={"Quick-Look": "quicklook.png"}, quality="ok"
    )
    assert any("Quick-Look" in error for error in result.shape_errors())


def test_result_too_many_plots_is_flagged() -> None:
    plots = {f"plot_{i}": f"plot_{i}.png" for i in range(MAX_PLOTS + 1)}
    result = AnalysisResult(fields={}, plots=plots, quality="ok")
    assert any("plots" in error for error in result.shape_errors())


def test_result_non_numeric_field_is_flagged() -> None:
    result = AnalysisResult(
        fields={"snr": "high", "flag": True},  # type: ignore[dict-item]
        quality="ok",
    )
    errors = result.shape_errors()
    assert any("snr" in error for error in errors)
    assert any("flag" in error for error in errors)


def test_result_nan_field_is_not_flagged() -> None:
    # NaN/inf are not a contract breach: the analyzer blanks the field and
    # lowers quality to check (01 7.1), so the result itself stays usable.
    result = AnalysisResult(fields={"snr": float("nan")}, quality="ok")
    assert result.shape_errors() == ()


def test_result_invalid_shape_is_constructible_without_raising() -> None:
    # Validation flags instead of raising so the runner can classify the run as
    # "rejected" rather than "failed" (01 7.1, 03 3).
    result = AnalysisResult(fields={}, quality="check", quality_reasons=())
    assert result.shape_errors() != ()


def test_result_without_not_computed_defaults_to_empty_and_is_not_flagged() -> None:
    result = AnalysisResult(fields={"snr": 1.0}, quality="ok")
    assert tuple(result.not_computed) == ()
    assert result.shape_errors() == ()


def test_result_not_computed_names_outside_fields_are_not_flagged() -> None:
    result = AnalysisResult(
        fields={"obs_mean": 1.0}, quality="ok", not_computed=("pressure_mean",)
    )
    assert result.shape_errors() == ()


def test_result_not_computed_field_also_returned_is_flagged() -> None:
    result = AnalysisResult(
        fields={"pressure_mean": 1.0}, quality="ok", not_computed=("pressure_mean",)
    )
    assert any("pressure_mean" in error for error in result.shape_errors())


def test_result_not_computed_entry_not_a_name_is_flagged() -> None:
    result = AnalysisResult(
        fields={},
        quality="ok",
        not_computed=("", 3),  # type: ignore[arg-type]
    )
    errors = result.shape_errors()
    assert sum("not_computed entry" in error for error in errors) == 2


def test_result_not_computed_lone_string_is_flagged() -> None:
    result = AnalysisResult(fields={}, quality="ok", not_computed="pressure_mean")
    assert any("sequence" in error for error in result.shape_errors())


@pytest.mark.parametrize("not_computed", [None, 5])
def test_result_not_computed_not_iterable_is_flagged_without_raising(
    not_computed: object,
) -> None:
    result = AnalysisResult(
        fields={},
        quality="ok",
        not_computed=not_computed,  # type: ignore[arg-type]
    )
    assert any("sequence" in error for error in result.shape_errors())


def test_result_not_computed_generator_is_read_once_for_both_checks() -> None:
    result = AnalysisResult(
        fields={"pressure_mean": 1.0},
        quality="ok",
        not_computed=(name for name in ("pressure_mean", "")),  # type: ignore[arg-type]
    )
    errors = result.shape_errors()
    assert any("both returned" in error for error in errors)
    assert any("not_computed entry" in error for error in errors)
