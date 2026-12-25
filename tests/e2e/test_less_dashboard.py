"""E2E: the Dashboard, the tab switch and the year dial with less on them.

What went: the "This week" card, the "vs last year" card (now one line under the total), the
balance, "Open dial K" and the date and time chip in the head, "· 8h a day", the streak line and
the milestone toast, the 160 ms fade of a page on a tab switch, the "Sound off" text of the dial
(now a speaker), and a "Paid out" column of the Freelance band while it has nothing in it. What
stays is checked too: the week strip keeps its summary, the K key opens the dial, the brass line
under the tabs slides, other toasts still show, and the API keeps the streak fields.
"""

from __future__ import annotations

import datetime

import httpx
import pytest

from .conftest import settled, stays

pytestmark = pytest.mark.e2e

MAIN = "Alpine.$data(document.querySelector('main'))"
FX_LOG = (
    "window.__fx = []; document.addEventListener('animationstart', "
    "e => window.__fx.push(e.animationName), true)"
)


# ── data ─────────────────────────────────────────────────────────────────────


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        for p in c.get("/api/freelance/payouts").json():
            c.delete(f"/api/freelance/payouts/{p['id']}")
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")
        for a in c.get("/api/freelance/accounts").json():
            c.delete(f"/api/freelance/accounts/{a['id']}")
        # another module of the same worker may have left these moved
        r = c.put(
            "/api/config",
            json={
                "daily_target_hours": 8,
                "work_week_days": [0, 1, 2, 3, 4],
                "reset_annually": False,
            },
        )
        assert r.status_code == 200, r.text


@pytest.fixture(autouse=True)
def _clean(base_url):
    _wipe(base_url)
    yield
    _wipe(base_url)


def _work(date: str, start="08:00", end="18:00", breaks=()):
    return {
        "date": date,
        "day_type": "work",
        "start_time": start,
        "end_time": end,
        "breaks": [{"break_minutes": m} for m in breaks],
    }


def _post_entries(base_url: str, bodies: list[dict]) -> None:
    with httpx.Client(base_url=base_url) as c:
        for body in bodies:
            r = c.post("/api/entries", json=body)
            assert r.status_code == 201, r.text


def _server_year(base_url: str) -> int:
    with httpx.Client(base_url=base_url) as c:
        return int(c.get("/api/dashboard").json()["today"][:4])


def _open_dashboard(page, base_url: str, fixed: str | None = None) -> None:
    if fixed:
        page.clock.set_fixed_time(fixed)
    page.goto(f"{base_url}/#dashboard")
    page.wait_for_selector(".hero-num", timeout=8000)
    page.wait_for_function(f"() => !{MAIN}.loading.dashboard && {MAIN}.dashboard", timeout=8000)


# ── D2: the "This week" card is gone, the strip keeps its summary ───────────────


def test_there_is_no_this_week_card_but_the_strip_keeps_its_summary(page, base_url):
    _open_dashboard(page, base_url)
    labels = [t.strip().lower() for t in page.locator(".chips .chip-label").all_inner_texts()]
    assert labels == ["this month"], labels
    assert page.locator(".chips .chip").count() == 1
    head = page.locator(".wk-head")
    assert "this week" in head.locator("h3").inner_text().lower()
    total = head.locator(".wk-total").inner_text()
    assert " of " in total and "h" in total  # "±0.00h · 0h of 8h"


# ── D1: "vs last year" is one line under the total ──────────────────────────────


def test_with_no_last_year_there_is_no_line_and_no_card(page, base_url):
    _open_dashboard(page, base_url)
    assert page.get_by_test_id("yoy-line").count() == 0
    assert "vs last year" not in page.locator("main").inner_text().lower()
    assert page.locator(".chips .chip--link").count() == 1  # This month only


@pytest.mark.parametrize(
    "start,end,sign", [("08:00", "18:00", "+"), ("09:00", "11:00", "−")], ids=["surplus", "deficit"]
)
def test_a_last_year_with_data_is_one_line_under_the_total(page, base_url, start, end, sign):
    year = _server_year(base_url)
    _post_entries(base_url, [_work(f"{year - 1}-01-01", start, end)])
    with httpx.Client(base_url=base_url) as c:
        last = c.get("/api/analytics/yoy").json()["last_year"]["surplus_hours"]
    assert (last > 0) == (sign == "+") and last != 0
    _open_dashboard(page, base_url)
    line = page.get_by_test_id("yoy-line")
    line.wait_for(timeout=5000)
    assert line.inner_text().strip() == f"{year - 1} to date: {sign}{abs(last):.2f}h"
    # under the total, in the same block, and the old card is gone
    num = page.locator(".hero-num").bounding_box()
    cap = page.locator(".hero-cap").bounding_box()
    box = line.bounding_box()
    assert box["y"] >= cap["y"] + cap["height"] - 1 and box["y"] > num["y"]
    assert page.locator(".hero-text").locator("[data-testid=yoy-line]").count() == 1
    assert "vs last year" not in page.locator("main").inner_text().lower()
    assert page.locator(".chips .chip").count() == 1


def test_a_last_year_that_nets_to_zero_reads_plus_minus_zero(page, base_url):
    year = _server_year(base_url)
    with httpx.Client(base_url=base_url) as c:
        target = c.get("/api/dashboard").json()["daily_target_hours"]
    minutes = 8 * 60 + round(float(target) * 60)
    end = f"{minutes // 60:02d}:{minutes % 60:02d}"
    _post_entries(base_url, [_work(f"{year - 1}-01-01", "08:00", end)])
    _open_dashboard(page, base_url)
    line = page.get_by_test_id("yoy-line")
    line.wait_for(timeout=5000)
    assert line.inner_text().strip() == f"{year - 1} to date: ±0.00h"


# ── D5: no "· 8h a day" under the total ─────────────────────────────────────────


def test_the_total_has_no_hours_a_day(page, base_url):
    _post_entries(base_url, [_work(datetime.date.today().isoformat())])
    _open_dashboard(page, base_url)
    cap = page.locator(".hero-cap").inner_text()
    assert "a day" not in cap and "worked /" in cap and "target" in cap


# ── D3: the head keeps only the dial chip, "Day N · M left" ─────────────────────


@pytest.mark.parametrize(
    "now,text",
    [
        ("2026-12-07T10:00:00", "Day 341 · 24 left"),
        ("2026-01-01T10:00:00", "Day 1 · 364 left"),
        ("2026-12-30T10:00:00", "Day 364 · 1 left"),
        ("2026-12-31T10:00:00", "Day 365 · 0 left"),
        ("2028-12-31T10:00:00", "Day 366 · 0 left"),  # a leap year
        ("2028-02-29T10:00:00", "Day 60 · 306 left"),
    ],
)
def test_the_head_reads_the_day_of_the_year_and_the_days_left(page, base_url, now, text):
    _open_dashboard(page, base_url, fixed=now)
    tile = page.get_by_test_id("dial-tile")
    tile.wait_for(timeout=5000)
    assert " ".join(tile.inner_text().split()) == text


def test_the_head_has_nothing_else_and_k_still_opens_the_dial(page, base_url):
    _post_entries(base_url, [_work(datetime.date.today().isoformat())])
    _open_dashboard(page, base_url, fixed="2026-12-07T10:00:00")
    page.get_by_test_id("dial-tile").wait_for(timeout=5000)
    controls = page.locator("main .page-head .page-head-controls")
    assert page.locator(".today-chip").count() == 0
    assert page.get_by_test_id("dial-tile-balance").count() == 0
    assert page.locator(".dial-tile-go, .dial-tile-key").count() == 0
    text = " ".join(controls.inner_text().split())
    assert text == "Day 341 · 24 left", text
    assert page.get_by_test_id("dial-tile").get_attribute("aria-label") == "Open the year dial"
    # the chip still opens the dial, and so does the K key
    page.get_by_test_id("dial-tile").click()
    page.wait_for_selector("#yd", state="visible")
    page.keyboard.press("Escape")
    page.wait_for_selector("#yd", state="detached")
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.keyboard.press("k")
    page.wait_for_selector("#yd", state="visible")


# ── D4: the Freelance band hides "Paid out" while it is empty ───────────────────


def _source(base_url: str, name="Local", rate=60) -> int:
    with httpx.Client(base_url=base_url) as c:
        r = c.post(
            "/api/freelance/sources", json={"name": name, "hourly_rate": rate, "currency": "EUR"}
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]


def _block(base_url: str, source_id: int, date: str, hours=2) -> None:
    with httpx.Client(base_url=base_url) as c:
        r = c.post(
            "/api/freelance/blocks", json={"date": date, "source_id": source_id, "hours": hours}
        )
        assert r.status_code == 201, r.text


def _payout(base_url: str, source_id: int, week_start: str, amount: float) -> None:
    with httpx.Client(base_url=base_url) as c:
        acc = c.post("/api/freelance/accounts", json={"name": "Bank EUR", "currency": "EUR"})
        assert acc.status_code == 201, acc.text
        r = c.post(
            "/api/freelance/payouts",
            json={
                "source_id": source_id,
                "week_start": week_start,
                "legs": [{"account_id": acc.json()["id"], "amount": amount}],
            },
        )
        assert r.status_code == 201, r.text


NOW = "2026-11-18T10:00:00"  # a Wednesday; its week begins on Monday the 16th


def _band(page, base_url):
    _open_dashboard(page, base_url, fixed=NOW)
    band = page.get_by_test_id("freelance-card")
    band.wait_for(timeout=5000)
    return band


def _paid(band, key: str) -> tuple[str, float]:
    """The figure of a period and how far its medallion is filled."""
    cell = band.get_by_test_id(f"fl-dash-{key}")
    fill = cell.locator(".medal").evaluate("e => e.style.getPropertyValue('--fill')")
    return cell.locator(".fl-dash-num").inner_text(), float(fill)


def test_a_payout_of_another_week_fills_this_month_and_not_this_week(page, base_url):
    src = _source(base_url)
    _block(base_url, src, "2026-11-18")
    _block(base_url, src, "2026-11-10")
    _payout(base_url, src, "2026-11-09", 150)  # a week before: this month has it, this week not
    band = _band(page, base_url)
    page.wait_for_function(
        "() => Alpine.$data(document.querySelector('main')).payouts.length === 1"
    )
    week, month = _paid(band, "week"), _paid(band, "month")
    assert week[1] == 0 and 0.14 <= month[1] <= 0.84, (week, month)
    assert "€150.00 of it paid out" in band.get_by_test_id("fl-dash-month").text_content()
    assert "vs est." not in band.get_by_test_id("fl-dash-week").inner_text()


def test_a_payout_of_this_week_fills_both(page, base_url):
    src = _source(base_url)
    _block(base_url, src, "2026-11-18")
    _payout(base_url, src, "2026-11-16", 130)
    band = _band(page, base_url)
    page.wait_for_function(
        "() => Alpine.$data(document.querySelector('main')).payouts.length === 1"
    )
    assert _paid(band, "week") == ("€130.00", 1)
    assert _paid(band, "month") == ("€130.00", 1)


def test_a_payout_of_another_month_fills_nothing(page, base_url):
    src = _source(base_url)
    _block(base_url, src, "2026-11-18")
    _block(base_url, src, "2026-10-14")
    _payout(base_url, src, "2026-10-12", 90)
    band = _band(page, base_url)
    page.wait_for_function(
        "() => Alpine.$data(document.querySelector('main')).payouts.length === 1"
    )
    assert _paid(band, "week")[1] == 0 and _paid(band, "month")[1] == 0
    assert "of it paid out" not in band.text_content()


def test_without_an_income_source_there_is_no_band(page, base_url):
    _open_dashboard(page, base_url, fixed=NOW)
    assert page.get_by_test_id("freelance-card").count() == 0


# ── D6: no streak line and no milestone toast ───────────────────────────────────


def test_no_streak_line_and_no_milestone_toast_while_other_toasts_still_show(page, base_url):
    today = datetime.date.today()
    days = [(today - datetime.timedelta(days=n)).isoformat() for n in range(1, 41)]
    _post_entries(base_url, [_work(d) for d in days])  # 40 logged days: past the 30 milestone
    with httpx.Client(base_url=base_url) as c:
        assert c.get("/api/streaks").json()["total_logged_days"] >= 40  # the API keeps its fields
    page.add_init_script("try { localStorage.removeItem('k-milestone-seen'); } catch (e) {}")
    _open_dashboard(page, base_url)
    stays(page, 600, "a milestone toast on a first visit with 40 days logged")
    assert page.locator(".streak-line").count() == 0
    assert "logging" not in page.locator("main").inner_text()
    assert "Milestone" not in page.locator(".save-ribbon").inner_text()
    assert page.evaluate("localStorage.getItem('k-milestone-seen')") is None
    # a toast that is not a milestone still shows: quick-log today
    page.get_by_role("button", name="Vacation", exact=True).click()
    page.wait_for_selector(".save-ribbon.ribbon-show", timeout=5000)
    assert page.locator(".save-ribbon .ribbon-msg").inner_text().startswith("Logged")


# ── G1: no fade of the page on a tab switch ─────────────────────────────────────


@pytest.fixture
def fx_page(browser):
    """A page of its own that logs every animation that starts; (width, height, touch, reduced)."""
    contexts = []

    def make(width=1280, height=900, touch=False, reduced=False):
        ctx = browser.new_context(
            viewport={"width": width, "height": height},
            locale="en-GB",
            has_touch=touch,
            reduced_motion="reduce" if reduced else "no-preference",
        )
        ctx.add_init_script(FX_LOG)
        contexts.append(ctx)
        page = ctx.new_page()
        page.clock.set_fixed_time("2026-11-04T10:00:00")
        return page

    yield make
    for ctx in contexts:
        ctx.close()


def _open_tabs(page, base_url: str) -> None:
    page.goto(f"{base_url}/#dashboard")
    page.wait_for_selector("main .page-head", timeout=10000)
    page.wait_for_function(
        "() => document.querySelector('.tabs-ink')?.dataset.placed === '1'", timeout=10000
    )
    page.evaluate(
        "() => { window.__slid = 0; document.querySelector('.tabs-ink')"
        ".addEventListener('transitionrun', () => { window.__slid++; }); }"
    )


def _after_the_switch(page, heading: str) -> None:
    page.wait_for_selector(f"main .page-head h2:has-text('{heading}')", timeout=8000)
    settled(page, "main")
    assert "page-in" not in page.evaluate("window.__fx")
    assert page.evaluate("document.querySelector('main > section').getAnimations().length") == 0
    assert (
        page.evaluate("document.querySelector('main > section').classList.contains('page-in')")
        is False
    )


@pytest.mark.parametrize("how", ["mouse", "key"])
def test_a_tab_switch_does_not_fade_the_page_but_the_line_slides(fx_page, base_url, how):
    page = fx_page()
    _open_tabs(page, base_url)
    if how == "mouse":
        page.get_by_role("tab", name="Weeks", exact=True).click()
    else:
        page.evaluate("document.activeElement && document.activeElement.blur()")
        page.keyboard.press("w")
    page.wait_for_function("() => window.__slid > 0", timeout=6000)  # the line slid
    _after_the_switch(page, "Weeks")


def test_the_phone_bar_does_not_fade_the_page_either_and_its_line_slides(fx_page, base_url):
    page = fx_page(375, 800, touch=True)
    _open_tabs(page, base_url)
    page.get_by_role("tab", name="Year", exact=True).tap()
    page.wait_for_function("() => window.__slid > 0", timeout=6000)
    _after_the_switch(page, "Year")


def test_under_reduced_motion_nothing_fades_and_the_line_does_not_slide(fx_page, base_url):
    page = fx_page(reduced=True)
    _open_tabs(page, base_url)
    assert page.locator(".tabs-ink").evaluate("e => getComputedStyle(e).transitionDuration") == "0s"
    page.get_by_role("tab", name="Weeks", exact=True).click()
    _after_the_switch(page, "Weeks")


def test_nothing_of_the_fade_is_left_in_the_page(page, base_url):
    page.goto(f"{base_url}/#dashboard")
    page.wait_for_selector(".hero-num", timeout=8000)
    left = page.evaluate(
        """() => {
          const out = [];
          for (const sheet of document.styleSheets) {
            let rules; try { rules = sheet.cssRules; } catch (e) { continue; }
            for (const r of rules) {
              const hit = r.name === 'page-in' || (r.selectorText || '').includes('page-in');
              if (hit) out.push(r.cssText);
            }
          }
          return out;
        }"""
    )
    assert left == []
    assert page.evaluate(f"typeof {MAIN}._pageFx") == "undefined"


# ── L1: sound on the dial is a speaker icon ─────────────────────────────────────


def _open_dial(page, base_url: str, size=(1280, 900)) -> None:
    page.emulate_media(reduced_motion="reduce")
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.clock.set_fixed_time("2026-11-04T10:00:00")
    _open_dashboard(page, base_url)
    page.keyboard.press("k")
    page.wait_for_selector("#yd [data-yd=stage][data-day]:not([data-day=''])", timeout=8000)


@pytest.mark.parametrize("size", [(1280, 900), (375, 800)])
def test_sound_is_a_speaker_button_with_its_state_in_its_name(page, base_url, size):
    _open_dial(page, base_url, size)
    btn = page.locator("[data-yd=sound]")
    assert btn.evaluate("e => e.tagName") == "BUTTON"
    assert btn.inner_text().strip() == ""  # no text: an icon
    assert btn.locator("svg").count() == 1
    assert btn.get_attribute("title") == "Sound off"
    assert btn.get_attribute("aria-label") == "Sound"  # the name stays; aria-pressed is the state
    assert btn.get_attribute("aria-pressed") == "false"
    box = btn.bounding_box()
    assert box["width"] >= 32 and box["height"] >= 32
    assert box["x"] >= 0 and box["x"] + box["width"] <= size[0]
    btn.click()
    assert btn.get_attribute("title") == "Sound on"
    assert btn.get_attribute("aria-pressed") == "true"
    assert page.evaluate("localStorage.getItem('k-dial-sound')") == "1"
    btn.click()
    assert btn.get_attribute("title") == "Sound off"
    assert btn.get_attribute("aria-pressed") == "false"
    assert page.evaluate("localStorage.getItem('k-dial-sound')") == "0"


def test_the_speaker_works_from_the_keyboard_and_a_remembered_state_comes_back(page, base_url):
    _open_dial(page, base_url)
    btn = page.locator("[data-yd=sound]")
    btn.focus()
    page.keyboard.press("Enter")
    assert btn.get_attribute("aria-pressed") == "true"
    page.keyboard.press("Escape")
    page.wait_for_selector("#yd", state="detached")
    page.keyboard.press("k")
    page.wait_for_selector("#yd [data-yd=stage][data-day]:not([data-day=''])", timeout=8000)
    assert page.locator("[data-yd=sound]").get_attribute("aria-pressed") == "true"
    assert page.locator("[data-yd=sound]").get_attribute("title") == "Sound on"
    assert "Sound" not in page.locator(".yd-bar").inner_text()  # no word on the bar


def test_the_middle_sub_dial_is_untouched(page, base_url):
    _open_dial(page, base_url)
    # the seconds dial sits between the balance and the week dials: its hand is still there
    assert page.locator("[data-yd=sec]").count() == 1
    assert page.locator("[data-yd=secticks]").count() == 1
    assert (
        page.locator("[data-yd=bal]").count() == 1 and page.locator("[data-yd=week]").count() == 1
    )
