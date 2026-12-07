"""Screen smoke tests, layer 3 (docs 07 5.4, the "화면 스모크(계층 3)" column of 6.1).

One session container (``e2e/conftest.py``), one fresh browser page per test, tests in
the order of the scenarios and the same profile sequence as the API layer: the
settle wait, ``computational-sim`` for 1 to 5, then a user clone of it and back for
6. Each test takes the captures 10.5 lists for its scenario into
``data/e2e/shots/<id>.png``.

The DOM assertions use the contracts 06 fixes (``div.mermaid-block svg``,
``a.internal-link[data-target]``, ``img.embed-image``, the 2.1 URLs), roles and the
accessible names of the Korean screen text. State a scenario is about is made
through the screen; state that is only a precondition (the API-made run of 4, the
change to the clone's ``profile.yaml`` in 6) is made through the API.
"""

from __future__ import annotations

import json
import re
import time
from typing import Final
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from playwright.sync_api import Locator, Page, expect

from e2e.conftest import (
    BUILTIN_PROFILE,
    CLONE_UNCAPTURED_ENTITY,
    JOB_INTERVAL_S,
    JOB_TIMEOUT_S,
    App,
    Screen,
    customize_clone,
    nfc,
    switch_profile,
    trust_plugins,
    wait_until,
)
from e2e.conftest import expect as expect_status

pytestmark = pytest.mark.ui

PROJECT_TITLE: Final = "apoE2–FH 복합체 안정성"
PROJECT_NOTE: Final = f"70_Projects/{PROJECT_TITLE}.md"
RUN_TARGET: Final = "SIM-261112-01"
RUN_NOTE: Final = f"25_Sim_Runs/{RUN_TARGET}.md"
IMPORT_NOTE: Final = (
    "30_Analysis/PPT_Imports/apoE-FH/SYS-001/LabMeeting-261118.import.md"
)
KNOWLEDGE_NOTE: Final = "30_Analysis/PPT_Knowledge/LabMeeting-261118.knowledge.md"
SEED_CANDIDATE_TARGET: Final = "Isothermal compressibility"
LINEAGE_RUN: Final = RUN_TARGET
LINEAGE_ANCESTORS: Final = ("INP-261110-01", "SYS-001", "CODE-gromacs", "SPR-npt298-v1")
LINEAGE_UNRELATED: Final = ("SYS-002", "INP-261110-02")
CANVAS_FILE: Final = "90_Dashboards/Simulation lineage.canvas"
CANVAS_MOVED_FILE: Final = RUN_NOTE
CANVAS_DRAG_PX: Final = (60, 40)
PRESET_ID: Final = "quality_overview"
RAW_PATH: Final = "apoe-fh/practice.csv"
NEW_RUN_VALUES: Final = {
    "input": "INP-261110-01",
    "kind": "md",
    "data_path": RAW_PATH,
    "observable": "potential_kJmol",
}
RUN_OUTPUTS_SHOWN: Final = ("obs_mean", "rmsd_mean", "rg_mean", "heat_capacity")
ANALYSIS_DEFER_S: Final = (
    10.0  # the scan leaves notes changed in the last 10 s (03 3.2)
)
FORMULA_LEAD: Final = "NPT 런의 엔탈피 요동은 정압 열용량을 준다."
SAVED_LINE: Final = "- UI smoke: this line was typed and saved in the browser."
CAPTURE_SEARCH: Final = "입력"
CAPTURE_SYSTEM: Final = "SYS-002"
CAPTURE_ENSEMBLE: Final = "NPT"
NOTE_SEARCH: Final = "SIM-261112"
NAME_PATTERN: Final = re.compile(r"^INP-\d{6}-\d{2}$")
PATH_PATTERN: Final = re.compile(r"^18_Sim_Inputs/INP-\d{6}-\d{2}\.md$")
TRANSLATE: Final = re.compile(r"translate\(([-\d.]+)px, ([-\d.]+)px\)")

# Korean screen text (frontend/src/i18n) used as accessible names.
KO_PREVIEW: Final = "미리보기"
KO_PROPERTIES: Final = "속성"
KO_SAVE: Final = "저장"
KO_SAVED: Final = "저장됨"
KO_UNSAVED: Final = "저장하지 않은 변경"
KO_LINK_PANEL: Final = "노트의 링크"
KO_PALETTE: Final = "명령 팔레트"
KO_NEW_INPUT: Final = "새 입력"
KO_INPUT_FORM: Final = "입력"
KO_ENSEMBLE: Final = "앙상블"
KO_CREATE: Final = "만들기"
KO_NEW_NOTE: Final = "새 노트(Quick Capture)"
KO_QUICK_CAPTURE: Final = "빠른 생성"
KO_APPROVE: Final = "승인"
KO_RUN_ANALYSIS: Final = "분석 실행"
KO_ROLLBACK_ROW: Final = "롤백…"
KO_ROLLBACK_TITLE: Final = "배치 롤백"
KO_ROLLBACK_CONFIRM: Final = "롤백"
KO_ROLLBACK_DONE: Final = "롤백 완료"
KO_ACTIVATE: Final = "활성화"
KO_CLONE: Final = "복제"
KO_CLONE_ID: Final = "새 id"
KO_CLONE_NAME_KO: Final = "이름(한국어)"
KO_CLONE_NAME_EN: Final = "이름(영어)"
KO_AVAILABLE: Final = "사용 가능"

UI_CLONE: Final = "sim-ui-clone"
UI_CLONE_NAMES: Final = {
    "ko": "계산 시뮬레이션 UI 복제",
    "en": "Computational sim UI clone",
}
PROFILE_CARDS: Final = {
    BUILTIN_PROFILE: "계산 시뮬레이션",
    UI_CLONE: UI_CLONE_NAMES["ko"],
}


# --- helpers --------------------------------------------------------------------------


def workspace_url(path: str) -> str:
    return f"/workspace?path={quote(path)}"


def url_query(page: Page, key: str) -> str | None:
    values = parse_qs(urlsplit(page.url).query).get(key)
    return nfc(values[0]) if values else None


def preview(page: Page) -> Locator:
    return page.get_by_label(KO_PREVIEW, exact=True)


def open_note(screen: Screen, path: str) -> None:
    """Open a note in Workspace and wait until its text and preview are drawn."""
    screen.goto(workspace_url(path))
    expect(screen.page.get_by_role("status").filter(has_text=KO_SAVED)).to_be_visible()
    expect(preview(screen.page).locator("h1").first).to_be_visible()


def collapse_properties(page: Page) -> None:
    toggle = page.get_by_role("button", name=KO_PROPERTIES, exact=True)
    if toggle.get_attribute("aria-expanded") == "true":
        toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "false")


def image_loaded(image: Locator) -> bool:
    return bool(image.evaluate("(img) => img.complete && img.naturalWidth > 0"))


def expect_image_loaded(image: Locator) -> None:
    image.scroll_into_view_if_needed()
    image.wait_for()
    image.page.wait_for_function(
        "(img) => img.complete && img.naturalWidth > 0", arg=image.element_handle()
    )


def ensure_profile(app: App, profile_id: str) -> None:
    """Precondition through the API: switch and wait as 07 5.4 says (no-op if set)."""
    status = expect_status(app.api.get("/api/status"), 200)
    if status["active_profile"] != profile_id:
        switch_profile(app, profile_id)


def node_position(node: Locator) -> tuple[float, float]:
    match = TRANSLATE.search(node.get_attribute("style") or "")
    assert match, node.get_attribute("style")
    return float(match.group(1)), float(match.group(2))


def entity_node(page: Page, name: str) -> Locator:
    """The lineage node whose first text line is exactly ``name``."""
    nodes = page.locator('[data-testid="entity-node"]')
    return nodes.filter(has=page.get_by_text(name, exact=True))


def capture_names(page: Page) -> set[str]:
    """Entity types in the Quick Capture chooser (the mono type label per button)."""
    page.get_by_role("button", name=KO_NEW_NOTE).first.click()
    dialog = page.get_by_role("dialog", name=KO_QUICK_CAPTURE)
    expect(dialog.get_by_role("listitem").first).to_be_visible()
    texts = dialog.get_by_role("listitem").all_inner_texts()
    dialog.get_by_role("button", name="닫기").click()
    expect(dialog).to_be_hidden()
    return {text.split()[-1] for text in texts}


def profile_card(page: Page, profile_id: str) -> Locator:
    return page.get_by_role("listitem", name=PROFILE_CARDS[profile_id], exact=True)


def activate_in_settings(screen: Screen, profile_id: str) -> None:
    """06 6.8: the profile card's 활성화 asks for confirmation, then switches."""
    page = screen.page
    screen.goto("/settings?tab=profiles")
    card = profile_card(page, profile_id)
    card.get_by_role("button", name=KO_ACTIVATE).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name=KO_ACTIVATE).click()
    expect(card.get_by_role("button", name=KO_ACTIVATE)).to_have_count(0)
    screen.app.settle(full=False, profile_id=profile_id)


def clone_in_settings(screen: Screen, source_id: str, new_id: str) -> None:
    """06 6.8: the card's 복제 opens the clone dialog; its 복제 makes the user pack."""
    page = screen.page
    screen.goto("/settings?tab=profiles")
    profile_card(page, source_id).get_by_role("button", name=KO_CLONE).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("textbox", name=KO_CLONE_ID).fill(new_id)
    dialog.get_by_role("textbox", name=KO_CLONE_NAME_KO).fill(UI_CLONE_NAMES["ko"])
    dialog.get_by_role("textbox", name=KO_CLONE_NAME_EN).fill(UI_CLONE_NAMES["en"])
    dialog.get_by_role("button", name=KO_CLONE, exact=True).click()
    expect(dialog).to_be_hidden()
    expect(profile_card(page, new_id)).to_be_visible()


# --- after the first start (captures S-01, S-02) --------------------------------------


def test_first_start_overview_shows_cards_and_snapshots(screen: Screen) -> None:
    """S-01: Overview after the settle wait: KPI cards and the Git snapshot list."""
    page = screen.page
    screen.goto("/")
    expect(page.get_by_role("heading", name="개요", level=1)).to_be_visible()
    cards = page.get_by_role("region", name="볼트 점검 요약").get_by_role("button")
    expect(cards).to_have_count(8)
    expect(page.get_by_role("button", name="승인 대기 1")).to_be_visible()
    snapshots = page.get_by_role("region", name="Git 스냅샷").get_by_role("listitem")
    expect(
        snapshots.filter(has_text="[agent] import ppt LabMeeting-261118")
    ).to_be_visible()
    screen.shot("S-01")
    screen.assert_clean()


def test_first_start_env_tab_shows_tools_and_host_paths(screen: Screen) -> None:
    """S-02: Settings env tab: three tools available and the four host paths."""
    page = screen.page
    screen.goto("/settings?tab=env")
    tools = page.get_by_role("region", name="도구")
    for tool in ("템플릿 엔진(knap)", "웹 클리퍼", "슬라이드 렌더링"):
        term = tools.get_by_role("term").filter(has_text=tool)
        expect(term).to_have_count(1)
        definition = term.locator("xpath=following-sibling::dd[1]")
        expect(definition).to_have_text(KO_AVAILABLE)
    folders = page.get_by_role("region", name="호스트 폴더")
    expect(folders.get_by_role("definition")).to_have_count(4)
    settings = expect_status(screen.app.api.get("/api/settings"), 200)
    for key in ("vault", "raw", "ppt_watch", "user_profiles"):
        expect(folders).to_contain_text(settings["paths"][key])
    screen.shot("S-02")
    screen.assert_clean()


# --- scenario 1: note, Mermaid, wikilinks (S-03, S-04) --------------------------------


def test_scenario1_project_note_preview_draws_mermaid_svg(screen: Screen) -> None:
    """6.1 ①: opening the project note puts an ``svg`` inside the Mermaid block."""
    page = screen.page
    open_note(screen, PROJECT_NOTE)
    block = preview(page).locator("div.mermaid-block")
    expect(block).to_have_count(1)
    expect(block.locator("svg").first).to_be_visible()
    expect(page.locator("[data-mermaid-state]")).to_have_attribute(
        "data-mermaid-state", "ok"
    )
    expect(preview(page).locator(".katex-display")).to_have_count(1)
    collapse_properties(page)
    # S-03: editor and preview side by side, the formula and the diagram in view.
    preview(page).get_by_text(FORMULA_LEAD).evaluate(
        "(el) => el.scrollIntoView({block: 'start'})"
    )
    expect(preview(page).locator(".katex-display")).to_be_in_viewport(ratio=1)
    expect(block.locator("svg").first).to_be_in_viewport()
    expect(page.get_by_label(KO_LINK_PANEL)).to_be_visible()
    screen.shot("S-03")
    screen.assert_clean()


def test_scenario1_wikilink_click_changes_url_and_title(screen: Screen) -> None:
    """6.1 ①: clicking a wikilink changes the URL and the note's title."""
    page = screen.page
    open_note(screen, PROJECT_NOTE)
    expect(preview(page).locator("h1").first).to_have_text(PROJECT_TITLE)
    link = preview(page).locator(f'a.internal-link[data-target="{RUN_TARGET}"]')
    link.first.click()
    page.wait_for_url(re.compile(r"/workspace\?path="))
    expect(preview(page).locator("h1").first).to_have_text(RUN_TARGET)
    assert url_query(page, "path") == RUN_NOTE
    expect(page.locator("main header code").first).to_have_text(RUN_NOTE)
    # S-04: the run note reached by the wikilink, with its backlinks.
    backlinks = page.get_by_role("region", name=re.compile(r"^백링크"))
    expect(backlinks.get_by_role("link", name=PROJECT_TITLE).first).to_be_visible()
    collapse_properties(page)
    screen.shot("S-04")
    screen.assert_clean()


def test_scenario1_typed_line_saved_shows_saved_status(screen: Screen) -> None:
    """6.1 ①: a line typed into the editor and saved shows the saved status."""
    page = screen.page
    open_note(screen, PROJECT_NOTE)
    page.locator(".cm-content").click()
    page.keyboard.press("ControlOrMeta+End")
    page.keyboard.type(SAVED_LINE)
    expect(page.get_by_role("status").filter(has_text=KO_UNSAVED)).to_be_visible()
    page.get_by_role("button", name=KO_SAVE, exact=True).click()
    expect(page.get_by_role("status").filter(has_text=KO_SAVED)).to_be_visible()
    text = screen.app.vault.read_text(PROJECT_NOTE)
    assert text.rstrip("\n").endswith(SAVED_LINE), text[-200:]
    screen.assert_clean()


# --- scenario 2: Quick-Capture (S-17, S-05) -------------------------------------------


def test_scenario2_palette_template_form_creates_and_opens_note(
    screen: Screen,
) -> None:
    """6.1 ②: choose the template in the command palette, fill the form, create:
    the new note opens."""
    page = screen.page
    screen.goto("/workspace")
    page.keyboard.press("ControlOrMeta+k")
    palette = page.get_by_role("dialog", name=KO_PALETTE)
    search = palette.get_by_role("combobox", name=KO_PALETTE)
    search.fill(NOTE_SEARCH)
    notes = palette.get_by_role("group", name="노트").get_by_role("option")
    expect(notes.first).to_be_visible()
    screen.shot("S-17")

    search.fill(CAPTURE_SEARCH)
    palette.get_by_role("option", name=KO_NEW_INPUT, exact=True).click()
    form = page.get_by_role("dialog", name=KO_INPUT_FORM, exact=True)
    # The required marker joins the label's accessible name, so the link field is
    # found by its 06 7.1 ``data-field`` wrapper.
    form.locator('[data-field="system"] select').select_option(CAPTURE_SYSTEM)
    form.get_by_role("textbox", name=KO_ENSEMBLE, exact=True).fill(CAPTURE_ENSEMBLE)
    result = form.get_by_role("region", name=KO_PREVIEW)
    name = result.get_by_role("definition").nth(0)
    path = result.get_by_role("definition").nth(1)
    expect(name).to_have_text(NAME_PATTERN)
    expect(path).to_have_text(PATH_PATTERN)
    expect(form.get_by_role("button", name=KO_CREATE)).to_be_enabled()
    screen.shot("S-05")

    expected_path = nfc(path.inner_text())
    form.get_by_role("button", name=KO_CREATE).click()
    expect(form).to_be_hidden()
    page.wait_for_url(re.compile(r"/workspace\?path="))
    assert url_query(page, "path") == expected_path
    expect(page.locator("main header code").first).to_have_text(expected_path)
    assert screen.app.vault.exists(expected_path)
    data = screen.app.vault.frontmatter(expected_path)
    assert data["system"] == f"[[{CAPTURE_SYSTEM}]]", data
    screen.app.memo.put("ui_captured_note", expected_path)
    screen.assert_clean()


# --- scenario 3: PPT import, candidate, approval (S-06, S-07, S-08) -------------------


def test_scenario3_import_note_shows_rendered_slide_images(screen: Screen) -> None:
    """S-06: the sample deck's import note shows one slide PNG per slide."""
    page = screen.page
    open_note(screen, IMPORT_NOTE)
    images = preview(page).locator("img.embed-image")
    expect(images).to_have_count(6)
    collapse_properties(page)
    first = preview(page).get_by_role("heading", name="Slide 01")
    first.evaluate("(el) => el.scrollIntoView({block: 'start'})")
    expect_image_loaded(images.first)
    expect(page.locator(".cm-content")).to_contain_text("slides_rendered: true")
    screen.shot("S-06")
    screen.assert_clean()


def test_scenario3_candidate_card_shows_slide_and_evidence_then_approve_links(
    screen: Screen,
) -> None:
    """6.1 ③: the candidate shows the slide image and the evidence sentence;
    approving changes the card's state and the knowledge note shows the link."""
    page = screen.page
    listing = expect_status(
        screen.app.api.get("/api/approvals", params={"decision": "pending"}), 200
    )
    assert len(listing["items"]) == 1, listing
    sentence = listing["items"][0]["evidence_sentence"]

    screen.goto("/approvals?decision=pending")
    candidates = page.get_by_role("list", name="후보")
    candidates.get_by_role("button", name=re.compile(SEED_CANDIDATE_TARGET)).click()
    evidence = page.get_by_role("region", name="근거")
    expect_image_loaded(evidence.get_by_role("img", name="Slide 05"))
    expect(evidence.locator("mark")).to_have_text(sentence)
    expect(page.get_by_text("결정: 대기")).to_be_visible()
    screen.shot("S-07")

    page.get_by_role("button", name=KO_APPROVE, exact=True).click()
    tabs = page.get_by_role("tablist", name="결정")
    expect(tabs.get_by_role("tab", name="승인됨 1")).to_be_visible()
    expect(tabs.get_by_role("tab", name="대기 0")).to_be_visible()

    def linked() -> bool | None:
        data = screen.app.vault.frontmatter(KNOWLEDGE_NOTE)
        return True if data.get("link_count") == 3 else None

    wait_until(
        linked,
        timeout_s=JOB_TIMEOUT_S,
        interval_s=JOB_INTERVAL_S,
        what="the knowledge note to have three links after the approval",
    )
    open_note(screen, KNOWLEDGE_NOTE)
    link = preview(page).locator(
        f'a.internal-link[data-target="{SEED_CANDIDATE_TARGET}"]'
    )
    expect(link).to_have_count(1)
    collapse_properties(page)
    link.evaluate("(el) => el.closest('h2').scrollIntoView({block: 'center'})")
    screen.shot("S-08")
    screen.assert_clean()


# --- scenario 4: analysis of a raw simulation run (S-09, S-10) ------------------------


def test_scenario4_tables_row_appears_and_analysis_loads_plot(screen: Screen) -> None:
    """6.1 ④: with Tables open, a run made through the API appears as a row;
    pressing its 분석 실행 within 10 s loads the ResultDrawer plot."""
    page = screen.page
    app = screen.app
    screen.goto("/tables?type=sim_run")
    table = page.get_by_role("table")
    expect(table.get_by_role("row").nth(1)).to_be_visible()

    created = expect_status(
        app.api.post(
            "/api/templates/render",
            json_body={
                "form": {"kind": "entity", "id": "sim_run"},
                "values": NEW_RUN_VALUES,
            },
        ),
        201,
    )
    created_at = time.monotonic()
    path = created["path"]
    name = path.rsplit("/", 1)[-1].removesuffix(".md")
    row = table.get_by_role("row", name=f"{name} 상세")
    run = row.get_by_role("button", name=KO_RUN_ANALYSIS)
    expect(run).to_be_visible(timeout=int(ANALYSIS_DEFER_S * 1000 / 2))
    screen.shot("S-09")
    run.click()
    assert time.monotonic() - created_at < ANALYSIS_DEFER_S

    expect(row.get_by_role("cell", name="processed", exact=True)).to_be_visible(
        timeout=int(JOB_TIMEOUT_S * 1000)
    )
    # A plain-text cell opens the drawer; the name cell is a link to the note.
    row.get_by_role("cell", name="processed", exact=True).click()
    drawer = page.get_by_role("dialog", name=name)
    expect_image_loaded(drawer.get_by_role("figure").get_by_role("img").first)
    for field in RUN_OUTPUTS_SHOWN:
        expect(drawer.get_by_role("cell", name=field, exact=True)).to_be_visible()
    screen.shot("S-10")

    result = expect_status(
        app.api.get("/api/measurements/result", params={"path": path}), 200
    )
    app.memo.put("ui_measurement_path", path)
    app.memo.put("ui_batch_id", result["last_run"]["batch_id"])
    screen.assert_clean()


# --- scenario 5: lineage, canvas, presets on computational-sim (S-11..S-13) -----------


def test_scenario5_lineage_trace_highlights_run_ancestors(screen: Screen) -> None:
    """S-11: clicking a run highlights its ancestors up to the code and the protocol
    and dims the other system's branch."""
    page = screen.page
    ensure_profile(screen.app, BUILTIN_PROFILE)
    screen.goto("/lineage")
    run = entity_node(page, LINEAGE_RUN)
    expect(run).to_have_count(1)
    run.click()
    expect(run).to_have_attribute("data-focused", "true")
    for name in LINEAGE_ANCESTORS:
        expect(entity_node(page, name)).to_have_attribute("data-dimmed", "false")
    for name in LINEAGE_UNRELATED:
        expect(entity_node(page, name)).to_have_attribute("data-dimmed", "true")
    detail = page.get_by_role("complementary", name="상세")
    expect(detail.get_by_role("heading", name=LINEAGE_RUN)).to_be_visible()
    screen.shot("S-11")
    screen.assert_clean()


def test_scenario5_canvas_node_count_and_dragged_position_kept(screen: Screen) -> None:
    """6.1 ⑤: the canvas shows as many nodes as the file has; a dragged node keeps
    its position after saving and opening the canvas again."""
    page = screen.page
    ensure_profile(screen.app, BUILTIN_PROFILE)
    vault = screen.app.vault
    document = json.loads(vault.read_text(CANVAS_FILE))
    moved_id = next(
        n["id"] for n in document["nodes"] if n.get("file") == CANVAS_MOVED_FILE
    )
    url = f"/lineage?canvas={quote(CANVAS_FILE)}"
    screen.goto(url)
    nodes = page.locator(".react-flow__node")
    expect(nodes).to_have_count(len(document["nodes"]))

    node = page.locator(f'.react-flow__node[data-id="{moved_id}"]')
    box = node.bounding_box()
    assert box is not None
    start_x, start_y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 4
    page.mouse.move(start_x, start_y)
    page.mouse.down()
    page.mouse.move(start_x + CANVAS_DRAG_PX[0], start_y + CANVAS_DRAG_PX[1], steps=10)
    page.mouse.up()
    moved = node_position(node)
    page.get_by_role("toolbar", name="캔버스 도구").get_by_role(
        "button", name=KO_SAVE, exact=True
    ).click()

    def saved() -> dict[str, object] | None:
        current = json.loads(vault.read_text(CANVAS_FILE))
        found = next(n for n in current["nodes"] if n["id"] == moved_id)
        return found if (found["x"], found["y"]) == tuple(map(round, moved)) else None

    stored = wait_until(
        saved,
        timeout_s=JOB_TIMEOUT_S,
        interval_s=JOB_INTERVAL_S,
        what="the dragged canvas node to be saved",
    )
    screen.goto(url)
    expect(nodes).to_have_count(len(document["nodes"]))
    assert node_position(node) == (float(stored["x"]), float(stored["y"]))
    node.click()
    expect(node).to_have_class(re.compile(r"\bselected\b"))
    screen.shot("S-12")
    screen.assert_clean()


def test_scenario5_preset_table_rows_match_api_result(screen: Screen) -> None:
    """6.1 ⑤: the preset table has as many rows as the API result (S-13)."""
    page = screen.page
    ensure_profile(screen.app, BUILTIN_PROFILE)
    presets = expect_status(screen.app.api.get("/api/tables/presets"), 200)
    info = next(item for item in presets["items"] if item["id"] == PRESET_ID)
    params = {param["name"]: param["default"] for param in info["params"]}
    result = expect_status(
        screen.app.api.post(
            f"/api/tables/presets/{PRESET_ID}/run", json_body={"params": params}
        ),
        200,
    )
    assert result["rows"], result
    screen.goto(f"/tables?preset={PRESET_ID}")
    body_rows = page.get_by_role("tabpanel").locator("table tbody tr")
    expect(body_rows).to_have_count(len(result["rows"]))
    first = [str(cell) for cell in result["rows"][0]]
    expect(body_rows.first.get_by_role("cell")).to_have_text(first)
    screen.shot("S-13")
    screen.assert_clean()


# --- scenario 6: profile switch in Settings, rollback in Overview (S-14, S-15) --------


def test_scenario6_settings_switch_changes_quick_capture_list(screen: Screen) -> None:
    """6.1 ⑥: cloning ``computational-sim`` in Settings adds a user card; after its
    ``profile.yaml`` takes one entity out of Quick Capture, switching to the clone
    and back changes the Quick Capture list.

    The clone's file change and its plugin trust are preconditions made through the
    API: activating an untrusted pack answers 409 ``plugin_trust_required`` before
    the trust dialog opens, and the browser logs every 4xx response as a console
    error, which 07 5.4 does not allow.
    """
    page = screen.page
    app = screen.app
    ensure_profile(app, BUILTIN_PROFILE)
    screen.goto("/workspace")
    builtin_types = capture_names(page)
    assert CLONE_UNCAPTURED_ENTITY in builtin_types, builtin_types

    clone_in_settings(screen, BUILTIN_PROFILE, UI_CLONE)
    customize_clone(app, UI_CLONE)
    trust_plugins(app, UI_CLONE)
    screen.goto("/settings?tab=profiles")
    for profile_id in PROFILE_CARDS:
        card = profile_card(page, profile_id)
        expect(card.get_by_role("button", name=KO_CLONE)).to_be_visible()
    expect(profile_card(page, UI_CLONE)).to_contain_text(UI_CLONE)
    screen.shot("S-14")

    activate_in_settings(screen, UI_CLONE)
    screen.goto("/workspace")
    clone_types = capture_names(page)
    assert clone_types == builtin_types - {CLONE_UNCAPTURED_ENTITY}, clone_types

    activate_in_settings(screen, BUILTIN_PROFILE)
    screen.goto("/workspace")
    assert capture_names(page) == builtin_types
    assert {"literature", "concept", "project"} <= clone_types
    screen.assert_clean()


def test_scenario6_overview_rollback_preview_then_run_shows_done(
    screen: Screen,
) -> None:
    """6.1 ⑥: pick scenario 4's batch in the snapshot list, see the rollback preview
    (S-15), run it: the dialog reports the rollback as done."""
    page = screen.page
    app = screen.app
    ensure_profile(app, BUILTIN_PROFILE)
    path = app.memo.get("ui_measurement_path", str)
    batch_id = app.memo.get("ui_batch_id", str)
    name = path.rsplit("/", 1)[-1].removesuffix(".md")
    screen.goto("/")
    snapshots = page.get_by_role("region", name="Git 스냅샷").get_by_role("listitem")
    row = snapshots.filter(has_text=f"[agent] analyze {name} (batch")
    expect(row).to_have_count(1)
    row.get_by_role("button", name=KO_ROLLBACK_ROW).click()
    dialog = page.get_by_role("dialog", name=KO_ROLLBACK_TITLE)
    expect(dialog).to_contain_text(batch_id)
    reverted = dialog.get_by_role("region", name="되돌림(1)")
    expect(reverted.get_by_role("listitem")).to_have_text([path])
    screen.shot("S-15")

    dialog.get_by_role("button", name=KO_ROLLBACK_CONFIRM, exact=True).click()
    expect(page.get_by_role("dialog", name=KO_ROLLBACK_DONE)).to_be_visible(
        timeout=int(JOB_TIMEOUT_S * 1000)
    )
    assert app.vault.frontmatter(path)["status"] == "raw"
    screen.assert_clean()
