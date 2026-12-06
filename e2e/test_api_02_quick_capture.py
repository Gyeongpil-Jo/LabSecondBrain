"""Scenario 2: Quick-Capture through the template routes (docs 07 6.1, API column).

The sample form of evidence-lab has one required field, ``date``, which is both a
file-name token and defaulted to today, so it cannot be left empty. The "empty
required field" clause therefore uses the measurement form, whose required ``sample``
link has no default and is not a name token. The technique is ``PL`` (no plugin in
evidence-lab), so the note is never analysed and stays out of scenario 6's hashes.
"""

from __future__ import annotations

import re

import pytest

from e2e.conftest import App, expect, sha256_bytes

pytestmark = pytest.mark.e2e

SAMPLE_FORM = {"kind": "entity", "id": "sample"}
SAMPLE_VALUES = {
    "material": "twisted bilayer graphene",
    "substrate": "hBN/SiO2",
    "projects": ["트위스트 이중층 그래핀"],
}
SAMPLE_PATH_PATTERN = re.compile(r"^10_Samples/(S-[0-9]{6}-[0-9]{2,})\.md$")
QUOTED_PROJECT_LINE = '  - "[[트위스트 이중층 그래핀]]"'
MEASUREMENT_FORM = {"kind": "entity", "id": "measurement"}
UNFILLED_VALUES = {"technique": "PL", "raw_path": "pl/PL-261008-01.csv"}
UNCERTAIN = "⟦?⟧"


def test_scenario2_template_list_offers_sample_quick_capture(settled: App) -> None:
    """Scenario 2: ``GET /api/templates`` lists the sample entity for Quick-Capture."""
    body = expect(settled.api.get("/api/templates"), 200)
    assert body["profile_id"] == "evidence-lab"
    sample = next(item for item in body["entities"] if item["type"] == "sample")
    assert sample["quick_capture"] is True


def test_scenario2_preview_then_render_creates_sample_in_profile_folder(
    settled: App,
) -> None:
    """Scenario 2: preview, then render; the note lands where the folder and
    ``filename_template`` (``S-{date:YYMMDD}-{seq:02d}``) put it."""
    request = {"form": SAMPLE_FORM, "values": SAMPLE_VALUES}
    preview = expect(settled.api.post("/api/templates/preview", json_body=request), 200)
    assert SAMPLE_PATH_PATTERN.match(preview["path"]), preview
    before = set(settled.vault.files((".md",)))
    assert preview["path"] not in before
    result = expect(settled.api.post("/api/templates/render", json_body=request), 201)
    match = SAMPLE_PATH_PATTERN.match(result["path"])
    assert match is not None, result
    assert result["op"] == "create"
    assert result["name"] == match.group(1)
    data = settled.vault.frontmatter(result["path"])
    assert data["type"] == "sample"
    yymmdd = str(data["date"]).replace("-", "")[2:]
    assert result["name"].startswith(f"S-{yymmdd}-")
    assert sha256_bytes(settled.vault.read_bytes(result["path"])) == result["sha256"]
    settled.memo.put("sample_path", result["path"])


def test_scenario2_link_field_is_written_as_quoted_wikilink(settled: App) -> None:
    """Scenario 2: the link field is a quoted ``"[[...]]"`` value in the file."""
    text = settled.vault.read_text(settled.memo.get("sample_path", str))
    assert QUOTED_PROJECT_LINE in text.splitlines()


def test_scenario2_validate_accepts_the_sample_template(settled: App) -> None:
    """Scenario 2: ``POST /api/templates/validate`` passes for the form's template."""
    template = expect(
        settled.api.get(
            "/api/profiles/evidence-lab/file",
            params={"path": "templates/sample.knap.md"},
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
    request = {"form": MEASUREMENT_FORM, "values": UNFILLED_VALUES}
    result = expect(settled.api.post("/api/templates/render", json_body=request), 201)
    assert result["filled_keys"] == ["sample"]
    data = settled.vault.frontmatter(result["path"])
    assert data["sample"] == UNCERTAIN
    settled.memo.put("unfilled_path", result["path"])
