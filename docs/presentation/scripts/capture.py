"""Capture demo screens from the scratch app container (port 18090), one story.

Order: compare table (2 seeded runs) -> SAN preview -> SYS-001 related slides ->
run form -> create run -> table before analysis -> drawer after analysis.
Same viewport as the e2e smoke (1600x900, x2, ko-KR). The app must run on port 18090
with ACTIVE_PROFILE=computational-sim, SEED_SAMPLE_VAULT=true and a fresh vault.
Run from the repository root:
    PLAYWRIGHT_BROWSERS_PATH=.cache/ms-playwright \\
        .venv/bin/python -I docs/presentation/scripts/capture.py compare san sys run
Full screenshots go to .cache/presentation-shots/; the deck uses crops of them
(docs/presentation/figma.md, "캡처 프레임").
"""

import re
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

BASE = "http://localhost:18090"
OUT = Path(__file__).resolve().parents[3] / ".cache" / "presentation-shots"
OUT.mkdir(parents=True, exist_ok=True)

ALL_COLS = [
    "입력",
    "실행일",
    "종류",
    "계산 호스트",
    "작업 ID",
    "실행 시간",
    "데이터 경로",
    "요약할 관측량",
    "관측량 평균",
    "관측량 표준편차",
    "관측량 드리프트",
    "블록 표준오차",
    "평형 시점",
    "평균 온도",
    "평균 압력",
    "평균 밀도",
    "보존 에너지 드리프트",
    "평균 골격 RMSD",
    "평균 회전 반경",
    "정압 열용량",
    "등온 압축률",
    "분석 상태",
    "품질",
]
COMPARE = [
    "입력",
    "평균 밀도",
    "평균 골격 RMSD",
    "평균 회전 반경",
    "정압 열용량",
    "등온 압축률",
    "품질",
]
BEFORE = [
    "입력",
    "데이터 경로",
    "평균 온도",
    "평균 밀도",
    "평균 골격 RMSD",
    "정압 열용량",
    "분석 상태",
]


def quiet(page: Page) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1200)


def shot(page: Page, name: str) -> None:
    quiet(page)
    page.screenshot(path=str(OUT / f"{name}.png"), animations="disabled", caret="hide")
    print("shot", name, flush=True)


def open_tables(page: Page) -> None:
    page.goto(f"{BASE}/tables?type=sim_run")
    page.get_by_role("table").wait_for()
    quiet(page)


def keep_columns(page: Page, keep: list[str]) -> None:
    page.get_by_text("열 (", exact=False).first.click()
    page.wait_for_timeout(300)
    for col in ALL_COLS:
        box = page.get_by_role("checkbox", name=col, exact=True)
        want = col in keep
        if box.is_checked() != want:
            box.click()
    page.get_by_text("열 (", exact=False).first.click()
    page.wait_for_timeout(300)


def compare(page: Page) -> None:
    open_tables(page)
    keep_columns(page, COMPARE)
    shot(page, "c05-compare")


def san(page: Page) -> None:
    page.goto(f"{BASE}/workspace?path=35_Sim_Analysis/SAN-261115-01.md")
    page.get_by_role("navigation").first.wait_for()
    quiet(page)
    names = [
        b.get_attribute("aria-label") or b.inner_text()
        for b in page.locator("main header button").all()
    ]
    print("header buttons", names, flush=True)
    btn = page.locator("main header").get_by_role(
        "button", name=re.compile("^미리보기$")
    )
    if btn.count():
        btn.first.click()
    else:
        page.locator("main header").get_by_role(
            "radio", name=re.compile("미리보기")
        ).first.click()
    quiet(page)
    page.get_by_text("해석", exact=False).last.scroll_into_view_if_needed()
    page.mouse.wheel(0, 250)
    shot(page, "c07-san")


def system_slides(page: Page) -> None:
    page.goto(f"{BASE}/workspace?path=17_Systems/SYS-001.md")
    page.get_by_role("navigation").first.wait_for()
    shot(page, "c08b-sys001-slides")


def run_form_and_analysis(page: Page) -> None:
    page.goto(f"{BASE}/workspace")
    page.get_by_role("navigation").first.wait_for()
    quiet(page)
    page.keyboard.press("ControlOrMeta+k")
    palette = page.get_by_role("dialog", name="명령 팔레트")
    palette.get_by_role("combobox", name="명령 팔레트").fill("런")
    palette.get_by_role("option", name="새 시뮬레이션 런", exact=True).click()
    form = page.get_by_role("dialog").last
    form.locator('[data-field="input"] select').select_option("INP-261110-02")
    kind = form.locator('[data-field="kind"] select')
    if kind.count():
        kind.select_option("md")
    form.locator('[data-field="data_path"] input').fill("apoe-fh/practice.csv")
    form.locator('[data-field="observable"] input').fill("potential_kJmol")
    page.wait_for_timeout(800)
    shot(page, "c03-run-form")
    form.get_by_role("button", name="만들기").click()
    expect(form).to_be_hidden()
    page.wait_for_url(re.compile(r"/workspace\?path="))
    created = page.url.split("path=")[-1]
    print("created", created, flush=True)
    shot(page, "c03b-run-created")
    open_tables(page)
    keep_columns(page, BEFORE)
    shot(page, "c04a-before")
    name = re.sub(r"\.md$", "", created.split("%2F")[-1].split("/")[-1])
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        row = page.get_by_role("row", name=re.compile(name))
        if row.get_by_role("cell", name="processed", exact=True).count():
            break
        page.wait_for_timeout(5000)
        open_tables(page)
        keep_columns(page, BEFORE)
    row = page.get_by_role("row", name=re.compile(name))
    shot(page, "c04b-after-table")
    row.get_by_role("cell", name="processed", exact=True).click()
    drawer = page.get_by_role("dialog", name=name)
    drawer.get_by_role("figure").get_by_role("img").first.wait_for()
    shot(page, "c04c-drawer")


STEPS = {
    "compare": compare,
    "san": san,
    "sys": system_slides,
    "run": run_form_and_analysis,
}


def main() -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": 1600, "height": 900},
            device_scale_factor=2,
            locale="ko-KR",
            color_scheme="light",
        )
        page = ctx.new_page()
        for step in sys.argv[1:]:
            STEPS[step](page)
        browser.close()


if __name__ == "__main__":
    main()
