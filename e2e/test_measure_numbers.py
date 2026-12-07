"""Pure helpers of ``e2e/measure_numbers.py`` (no container, no marker).

``pytest e2e -m e2e`` and ``-m ui`` deselect these; run them with
``.venv/bin/pytest e2e/test_measure_numbers.py``.
"""

from __future__ import annotations

from e2e.measure_numbers import filled_fields, smoke_env_text, summarize


def test_summarize_three_values_gives_median_min_max_rounded() -> None:
    result = summarize([3.04, 1.26, 2.0])
    assert result == {
        "median": 2.0,
        "min": 1.3,
        "max": 3.0,
        "values": [3.0, 1.3, 2.0],
    }


def test_summarize_no_values_gives_none() -> None:
    assert summarize([])["median"] is None


def test_filled_fields_skips_null_values() -> None:
    fields = [
        {"key": "peak_position", "value": 2680.1, "unit": "cm^-1"},
        {"key": "peak_width", "value": None, "unit": "cm^-1"},
        {"key": "intensity_ratio", "value": 0.0, "unit": None},
    ]
    assert filled_fields(fields) == ["peak_position", "intensity_ratio"]


def test_smoke_env_text_replaces_known_keys_and_appends_missing_ones() -> None:
    template = "# APP_PORT=1\nAPP_PORT=8080\nPUID=1000\n"
    text = smoke_env_text(template, {"APP_PORT": "18081", "LSB_CONTAINER_NAME": "x"})
    assert text == "# APP_PORT=1\nAPP_PORT=18081\nPUID=1000\nLSB_CONTAINER_NAME=x\n"
