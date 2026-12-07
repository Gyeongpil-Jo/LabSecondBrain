"""Scenario 2: Quick-Capture through the template routes (docs 07 6.1, API column).

The note is a computational-sim input (``sim_input``): its file name
``INP-{date:YYMMDD}-{seq:02d}`` comes from the folder rule and the sequence, and its
``system`` field is a link. The same form serves the "empty required field" clause:
``date`` is required but a file-name token defaulted to today, so it cannot be left
empty, while the required link ``system`` has no default and is not a name token.
Inputs are not analysed, so neither note enters scenario 6's hashes.
"""

from __future__ import annotations

import re

import pytest

from e2e.conftest import App, expect, sha256_bytes

pytestmark = pytest.mark.e2e

PROFILE = "computational-sim"
INPUT_FORM = {"kind": "entity", "id": "sim_input"}
INPUT_VALUES = {
    "system": "SYS-002",
    "ensemble": "NPT",
    "temperature_K": 310,
    "pressure_bar": 1,
    "timestep_fs": 2,
}
INPUT_PATH_PATTERN = re.compile(r"^18_Sim_Inputs/(INP-[0-9]{6}-[0-9]{2,})\.md$")
QUOTED_SYSTEM_LINE = 'system: "[[SYS-002]]"'
UNFILLED_VALUES = {"ensemble": "NVT", "temperature_K": 298}
UNCERTAIN = "⟦?⟧"


def test_scenario2_template_list_offers_input_quick_capture(settled: App) -> None:
    """Scenario 2: ``GET /api/templates`` lists the input entity for Quick-Capture."""
    body = expect(settled.api.get("/api/templates"), 200)
    assert body["profile_id"] == PROFILE
    item = next(item for item in body["entities"] if item["type"] == "sim_input")
    assert item["quick_capture"] is True


def test_scenario2_preview_then_render_creates_input_in_profile_folder(
    settled: App,
) -> None:
    """Scenario 2: preview, then render; the note lands where the folder and
    ``filename_template`` (``INP-{date:YYMMDD}-{seq:02d}``) put it."""
    request = {"form": INPUT_FORM, "values": INPUT_VALUES}
    preview = expect(settled.api.post("/api/templates/preview", json_body=request), 200)
    assert INPUT_PATH_PATTERN.match(preview["path"]), preview
    before = set(settled.vault.files((".md",)))
    assert preview["path"] not in before
    result = expect(settled.api.post("/api/templates/render", json_body=request), 201)
    match = INPUT_PATH_PATTERN.match(result["path"])
    assert match is not None, result
    assert result["path"] == preview["path"]
    assert result["op"] == "create"
    assert result["name"] == match.group(1)
    data = settled.vault.frontmatter(result["path"])
    assert data["type"] == "sim_input"
    yymmdd = str(data["date"]).replace("-", "")[2:]
    assert result["name"].startswith(f"INP-{yymmdd}-")
    assert sha256_bytes(settled.vault.read_bytes(result["path"])) == result["sha256"]
    settled.memo.put("capture_path", result["path"])


def test_scenario2_link_field_is_written_as_quoted_wikilink(settled: App) -> None:
    """Scenario 2: the link field is a quoted ``"[[...]]"`` value in the file."""
    text = settled.vault.read_text(settled.memo.get("capture_path", str))
    assert QUOTED_SYSTEM_LINE in text.splitlines()


def test_scenario2_validate_accepts_the_input_template(settled: App) -> None:
    """Scenario 2: ``POST /api/templates/validate`` passes for the form's template."""
    template = expect(
        settled.api.get(
            f"/api/profiles/{PROFILE}/file",
            params={"path": "templates/sim_input.knap.md"},
        ),
        200,
    )
    body = expect(
        settled.api.post(
            "/api/templates/validate", json_body={"text": template["text"]}
        ),
        200,
    )
    assert body["valid"] is True, body["diagnostics"]


def test_scenario2_empty_required_field_is_saved_as_marker_and_reported(
    settled: App,
) -> None:
    """Scenario 2: a required field left empty is not refused; the key is stored as
    ``⟦?⟧`` and named in ``filled_keys`` (D-05, 02 10.2)."""
    request = {"form": INPUT_FORM, "values": UNFILLED_VALUES}
    result = expect(settled.api.post("/api/templates/render", json_body=request), 201)
    assert result["filled_keys"] == ["system"]
    data = settled.vault.frontmatter(result["path"])
    assert data["system"] == UNCERTAIN
    settled.memo.put("unfilled_path", result["path"])
