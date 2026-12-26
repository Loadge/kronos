# ruff: noqa: E501
"""E2E: the ledger (DESIGN.md) on Weeks, in both modes, and on the freelance blocks of Days.

A group is engraved once and a row is a plate with a spine: its colour says whose it is (surplus or
deficit, the day type, the income source) and its pattern how real it is (solid counted or paid out,
striped an estimate, dashed a plan). The server has its clock frozen at 10:00 on Tuesday 2026-11-10.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .conftest import day_opened
from .test_tasks_tape import DAY, NOW, api, serve

pytestmark = pytest.mark.e2e

MAIN = "Alpine.$data(document.querySelector('main'))"

# what a row looks like, read from the page: the spine's colour and pattern, the plate, the gap under it
ROWS = """(sel) => [...document.querySelectorAll(sel)].map(tr => {
  const first = tr.querySelector('td'), phone = getComputedStyle(tr).display !== 'table-row';
  const el = phone ? tr : first, s = getComputedStyle(el);
  return { text: tr.innerText.replace(/\\s+/g, ' ').trim(), spine: getComputedStyle(tr).getPropertyValue('--spine').trim(),
    drawn: s.backgroundImage, plate: s.backgroundColor, width: s.backgroundSize,
    gap: phone ? getComputedStyle(tr).marginBottom : getComputedStyle(first).borderBottomWidth,
    cells: phone ? [...tr.querySelectorAll('td')].filter(td => td.offsetParent).map(td => getComputedStyle(td).backgroundImage) : [] };
})"""
TOKEN = "(name) => { const i = document.createElement('i'); i.style.color = `var(${name})`; document.body.append(i); const c = getComputedStyle(i).color; i.remove(); return c; }"


@pytest.fixture(scope="module")
def ledger_url():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as db_file:
        db_path = db_file.name
    try:
        with serve(NOW, db_path) as url:
            for body in (
                {
                    "date": "2026-11-02",
                    "day_type": "work",
                    "start_time": "09:00",
                    "end_time": "18:00",
                },
                {
                    "date": "2026-11-03",
                    "day_type": "work",
                    "start_time": "09:00",
                    "end_time": "15:00",
                },
                {
                    "date": "2026-11-04",
                    "day_type": "work",
                    "start_time": "09:00",
                    "end_time": "17:00",
                },
                {"date": "2026-11-05", "day_type": "vacation"},
                {"date": "2026-11-06", "day_type": "sick"},
                {"date": "2026-11-09", "day_type": "flex"},
            ):
                api(url, "POST", "/api/entries", body)
            bank = api(url, "POST", "/api/freelance/accounts", {"name": "Bank", "currency": "EUR"})
            north = api(
                url,
                "POST",
                "/api/freelance/sources",
                {"name": "Northwind", "hourly_rate": 60, "currency": "EUR", "chain": [bank["id"]]},
            )
            reviews = api(
                url,
                "POST",
                "/api/freelance/sources",
                {"name": "Reviews", "hourly_rate": 50, "currency": "EUR", "chain": [bank["id"]]},
            )
            blocks = (
                (north, {"date": "2026-11-03", "hours": 2}),  # a week that is paid out below
                (north, {"date": "2026-11-09", "start_time": "08:00", "end_time": "09:00"}),
                (
                    north,
                    {"date": "2026-11-10", "start_time": "11:00", "end_time": "12:00"},
                ),  # a plan
                (reviews, {"date": "2026-11-10", "hours": 1}),
            )
            for source, body in blocks:
                api(url, "POST", "/api/freelance/blocks", {"source_id": source["id"], **body})
            api(
                url,
                "POST",
                "/api/freelance/payouts",
                {
                    "source_id": north["id"],
                    "week_start": "2026-11-02",
                    "legs": [{"account_id": bank["id"], "amount": 120}],
                },
            )
            yield url
    finally:
        Path(db_path).unlink(missing_ok=True)


def open_weeks(page, url, mode: str, width: int = 1280):
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto(f"{url}/#weeks")
    page.wait_for_selector("main .page-head")
    page.get_by_role("radio", name=mode).click()
    page.wait_for_selector(
        ".days-table--fl .wk-main" if mode == "Freelance" else ".days-table tr.week-sep"
    )
    page.evaluate(f"{MAIN}.daysWeeksSetAll(true)")
    page.wait_for_selector(
        ".days-table--fl tr.blk" if mode == "Freelance" else ".days-table tr.day-row"
    )


def colour(page, token: str) -> str:
    return page.evaluate(TOKEN, token)


def as_rgb(page, value: str) -> str:
    """A colour as the browser says it, whatever way the style sheet wrote it."""
    return page.evaluate(
        "(v) => { const i = document.createElement('i'); i.style.color = v; document.body.append(i); const c = getComputedStyle(i).color; i.remove(); return c; }",
        value,
    )


def row_of(rows, text):
    hits = [r for r in rows if text in r["text"]]
    assert len(hits) == 1, (text, [r["text"] for r in rows])
    return hits[0]


def test_a_day_is_a_plate_with_a_spine_of_its_balance_or_of_its_day_type(page, ledger_url):
    open_weeks(page, ledger_url, "Employee")
    rows = page.evaluate(ROWS, ".days-table tr.day-row")
    assert len(rows) == 6, [r["text"] for r in rows]
    want = {
        "2026-11-02": "--k-surplus",
        "2026-11-03": "--k-deficit",
        "2026-11-04": "--k-muted",  # on target
        "2026-11-05": "--k-vacation",
        "2026-11-06": "--k-sick",
        "2026-11-09": "--k-flex",
    }
    surface, bg = colour(page, "--k-surface"), colour(page, "--k-bg")
    for day, token in want.items():
        r = row_of(rows, day)
        assert as_rgb(page, r["spine"]) == colour(page, token), (day, r["spine"])
        assert r["drawn"].startswith("linear-gradient") and colour(page, token) in r["drawn"], (
            day,
            r["drawn"],
        )
        assert r["width"].startswith("3px"), r
        assert r["plate"] == surface != bg, r
        assert r["gap"] == "3px", r


def test_a_month_is_engraved_once_a_label_a_hairline_and_its_sum(page, ledger_url):
    open_weeks(page, ledger_url, "Employee")
    month = page.locator(".days-table tr.month-sep")
    expect(month).to_have_count(1)
    expect(month.locator(".month-sep-name")).to_have_text("November 2026")
    got = month.evaluate(
        """tr => { const name = tr.querySelector('.month-sep-name').getBoundingClientRect(), line = tr.querySelector('.eng-line').getBoundingClientRect(),
          sum = tr.querySelector('.month-sep-sum').getBoundingClientRect(), td = getComputedStyle(tr.querySelector('td'));
          return { order: name.right <= line.left && line.right <= sum.left, line: Math.round(line.width), thick: Math.round(line.height),
            mid: Math.abs((line.top + line.bottom) / 2 - (name.top + name.bottom) / 2), bg: td.backgroundColor, top: td.borderTopWidth,
            lineColour: getComputedStyle(tr.querySelector('.eng-line')).backgroundColor, nameColour: getComputedStyle(tr.querySelector('.month-sep-name')).color }; }"""
    )
    assert got["order"] and got["line"] > 200 and got["thick"] == 1 and got["mid"] <= 4, got
    assert got["bg"] == "rgba(0, 0, 0, 0)" and got["top"] == "0px", got  # no band behind it
    assert got["lineColour"] == colour(page, "--k-metal-line"), got
    assert got["nameColour"] == colour(page, "--k-brass"), got
    expect(month.locator(".month-sep-sum")).to_contain_text("6 days")


def test_a_week_of_payouts_is_teal_and_solid_once_paid_and_brass_and_striped_while_estimated(
    page, ledger_url
):
    open_weeks(page, ledger_url, "Freelance")
    lines = page.evaluate(
        """() => [...document.querySelectorAll('.days-table--fl tr.wk-row')].map(tr => { const l = tr.querySelector('.wk-main'), s = getComputedStyle(l);
          return { text: tr.innerText.replace(/\\s+/g, ' ').trim(), drawn: s.backgroundImage, width: s.backgroundSize }; })"""
    )
    paid, estimated = row_of(lines, "W45"), row_of(lines, "W46")
    assert (
        paid["drawn"].startswith("linear-gradient") and colour(page, "--paid") in paid["drawn"]
    ), paid
    assert estimated["drawn"].startswith("repeating-linear-gradient"), estimated
    assert colour(page, "--k-coin") in estimated["drawn"], estimated
    assert paid["width"].startswith("3px") and estimated["width"].startswith("3px")


@pytest.mark.parametrize("mode", ["Freelance", "Employee"])
@pytest.mark.parametrize("width", [1280, 375])
def test_the_spine_of_a_row_is_the_same_under_the_pointer(page, ledger_url, mode, width):
    """A hover that wrote the whole `background` took the width of the spine with it: a paid week
    went teal from side to side, and on a phone the spine of a day was gone."""
    open_weeks(page, ledger_url, mode, width)
    rows = page.locator(".days-table--fl .wk-main" if mode == "Freelance" else "tr.day-row")
    look = """tr => [tr, tr.querySelector('td')].filter(Boolean).map(e => { const s = getComputedStyle(e);
      return s.backgroundImage === 'none' ? null : [s.backgroundImage, s.backgroundSize, s.backgroundRepeat]; })"""
    assert rows.count() >= 2
    for i in range(rows.count()):
        page.mouse.move(0, 0)
        before = rows.nth(i).evaluate(look)
        assert any(before), "no spine to look at"
        rows.nth(i).hover()
        assert rows.nth(i).evaluate("e => e.matches(':hover')")
        assert rows.nth(i).evaluate(look) == before


def test_a_block_has_the_spine_of_its_source_dashed_while_it_is_a_plan(page, ledger_url):
    open_weeks(page, ledger_url, "Freelance")
    rows = page.evaluate(ROWS, ".days-table--fl tr.blk")
    assert len(rows) == 4, [r["text"] for r in rows]
    sources = {
        r["name"]: as_rgb(page, r["colour"])
        for r in page.evaluate(
            f"() => {MAIN}.sources.map(s => ({{ name: s.name, colour: {MAIN}.sourceColor(s.id) }}))"
        )
    }
    assert sources["Northwind"] != sources["Reviews"], sources
    real, plan, other = row_of(rows, "2026-11-09"), row_of(rows, "11:00"), row_of(rows, "Reviews")
    for r, name in ((real, "Northwind"), (plan, "Northwind"), (other, "Reviews")):
        assert as_rgb(page, r["spine"]) == sources[name], (name, r["spine"])
        assert r["plate"] == colour(page, "--k-surface") and r["gap"] == "3px", r
    assert real["drawn"].startswith("linear-gradient") and other["drawn"].startswith(
        "linear-gradient"
    )
    assert plan["drawn"].startswith("repeating-linear-gradient"), plan
    # a plan's money does not count yet: it is not in the coin's colour
    money = page.evaluate(
        "() => [...document.querySelectorAll('.days-table--fl tr.blk:not(:has(td.fl-est))')].map(tr => [tr.classList.contains('is-plan'), getComputedStyle(tr.querySelector('td.fl-money, td.deficit')).color])"
    )
    assert len(money) == 3, money  # the block of the week already paid out is an estimate: not here
    assert {c for p, c in money if p} == {colour(page, "--k-muted")}, money
    assert colour(page, "--k-muted") not in {c for p, c in money if not p}, money


def test_the_freelance_blocks_of_a_day_are_plates_with_the_same_spines(page, ledger_url):
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.goto(f"{ledger_url}/#days")
    page.wait_for_selector("main .page-head")
    # the browser's own today is not the server's: open the day the data is on
    day_opened(page, DAY, lambda: page.evaluate(f"{MAIN}.openDayInLog('{DAY}')"))
    expect(page.locator(".fl-block")).to_have_count(2)  # today: the plan and the hours of Reviews
    got = page.evaluate(
        """() => [...document.querySelectorAll('.fl-block')].map(li => { const s = getComputedStyle(li); return { text: li.innerText.replace(/\\s+/g, ' ').trim(),
          style: s.borderLeftStyle, width: s.borderLeftWidth, colour: s.borderLeftColor, plate: s.backgroundColor, gap: s.marginBottom, bottom: s.borderBottomWidth,
          amount: getComputedStyle(li.querySelector('.fl-amt')).color }; })"""
    )
    plan, real = row_of(got, "Northwind"), row_of(got, "Reviews")
    assert (plan["style"], real["style"]) == ("dashed", "solid"), got
    assert plan["width"] == real["width"] == "3px" and plan["colour"] != real["colour"], got
    for r in got:
        assert (
            r["plate"] == colour(page, "--k-surface") and r["gap"] == "3px" and r["bottom"] == "0px"
        ), r
    assert plan["amount"] == colour(page, "--k-muted") != real["amount"], got


@pytest.mark.parametrize("mode", ["Employee", "Freelance"])
def test_on_a_phone_the_plate_and_the_spine_are_the_rows_and_nothing_scrolls_sideways(
    page, ledger_url, mode
):
    open_weeks(page, ledger_url, mode, width=375)
    rows = page.evaluate(ROWS, ".days-table tr.day-row")
    assert rows, mode
    for r in rows:
        assert "gradient" in r["drawn"] and r["width"].startswith("3px"), r
        assert r["plate"] == colour(page, "--k-surface") and r["gap"] == "3px", r
        assert set(r["cells"]) == {"none"}, r  # the cells draw no spine of their own
    if mode == "Freelance":
        assert row_of(rows, "11:00")["drawn"].startswith("repeating-linear-gradient")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    expect(page.locator(".days-table tr.month-sep .eng-line")).to_be_visible()
