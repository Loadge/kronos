"""E2E: partial-day leave through the browser.

The Log form's "Time off" slider turns a leave day into a partial one, reveals the
time fields for the hours worked, and the saved entry shows up with its hours on the
Days table, the dashboard's week strip, and the calendar cells. Dates use days 20–24 of the current
month so they don't collide with the other e2e modules (see test_log_form.py).
"""

from __future__ import annotations

import datetime

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import OPEN_ALL_WEEKS, day_type, pick_day_type, settled

pytestmark = pytest.mark.e2e


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")


@pytest.fixture(autouse=True)
def _clean(base_url):
    """Fresh entries and an 8h target — the wipe keeps settings, and an earlier module
    (test_happy_paths) leaves the target at 6.5h, which the hour maths below assume away."""
    _wipe(base_url)
    with httpx.Client(base_url=base_url) as c:
        c.put("/api/config", json={"daily_target_hours": 8, "vacation_budget_days": 0})
    yield
    _wipe(base_url)


def _workday_from(day: int) -> str:
    """The first Monday to Friday of this month from `day` on: a weekend has no target to share."""
    d = datetime.date.today().replace(day=day)
    while d.weekday() > 4:
        d += datetime.timedelta(days=1)
    return d.isoformat()


def _open_log_tab(page, base_url):
    page.goto(f"{base_url}/#days")
    page.wait_for_load_state("networkidle")
    page.wait_for_selector("form", timeout=5000)


def _day_in_current_month(day: int) -> str:
    return datetime.date.today().replace(day=day).isoformat()


def _set_slider(page, hours: float) -> None:
    # `fill` sets the value and fires input/change, which x-model.number picks up.
    page.locator("input[type='range']").fill(str(hours))
    page.wait_for_function(
        "h => Alpine.$data(document.querySelector('main')).form.leave_hours === h", arg=hours
    )
    settled(page)


class TestLogFormSlider:
    def test_slider_appears_for_leave_and_defaults_to_full_day(self, page, base_url):
        _open_log_tab(page, base_url)
        assert page.locator("input[type='range']").count() == 0
        pick_day_type(page, "vacation")
        page.wait_for_selector("[data-testid='leave-slider']", timeout=3000)
        assert "Full day" in page.locator(".leave-slider-value").inner_text()
        # Whole day: no time fields.
        assert page.locator("input[type='time']:visible").count() == 0

    def test_moving_the_slider_reveals_time_fields_and_preview(self, page, base_url):
        _open_log_tab(page, base_url)
        pick_day_type(page, "vacation")
        page.wait_for_selector("input[type='range']")
        _set_slider(page, 3)
        assert "3h off" in page.locator(".leave-slider-value").inner_text()
        page.wait_for_selector("input[type='time']", timeout=3000)
        times = page.locator("input[type='time']")
        times.nth(0).fill("09:00")
        times.nth(1).fill("14:00")
        expect(page.locator(".impact-card")).to_contain_text("±0.00h")
        preview = page.locator(".impact-card").inner_text()
        assert "5h" in preview  # net 5h against a 5h target
        assert "±0.00h" in preview

    def test_slider_back_to_the_top_hides_time_fields(self, page, base_url):
        _open_log_tab(page, base_url)
        pick_day_type(page, "sick")
        page.wait_for_selector("input[type='range']")
        _set_slider(page, 2)
        page.wait_for_selector("input[type='time']", timeout=3000)
        _set_slider(page, 8)
        expect(page.locator("input[type='time']:visible")).to_have_count(0)
        assert page.locator("input[type='time']:visible").count() == 0
        assert "Full day" in page.locator(".leave-slider-value").inner_text()


class TestSaveAndDisplay:
    @pytest.mark.parametrize("kind", ["vacation", "sick", "holiday", "flex"])
    @pytest.mark.parametrize("hours", [None, 4])
    def test_the_week_strip_measures_any_day_off_against_the_same_target(
        self, page, base_url, kind, hours
    ):
        """A flex day drew its target at 16h, and the whole strip shrank to make room for it."""
        today = datetime.date.today()
        monday = (today - datetime.timedelta(days=today.weekday())).isoformat()
        body = {"date": monday, "day_type": kind}
        if hours:
            body |= {"leave_hours": hours, "start_time": "09:00", "end_time": "13:00"}
        with httpx.Client(base_url=base_url) as c:
            made = c.post("/api/entries", json=body)
            assert made.status_code in (200, 201), made.text
        page.goto(f"{base_url}/#dashboard")
        day = page.locator(f".wd[aria-label*='{monday}']")
        day.locator(".wd-bar").wait_for(timeout=5000)
        targets = page.evaluate(
            "() => Alpine.$data(document.querySelector('main')).weekDays().map(d => d.target)"
        )
        assert targets == [8] * 7

    @pytest.mark.parametrize(
        ("kind", "hours", "share"),
        [
            ("vacation", 2, 0.25),
            ("vacation", 0.5, 0.14),
            ("sick", 7.5, 0.84),
            ("holiday", 4, 0.5),
            ("flex", 4, 0.5),  # its target stays the whole day, unlike the others'
        ],
    )
    def test_the_medallion_is_filled_up_to_the_share_of_the_day(
        self, page, base_url, kind, hours, share
    ):
        """A sliver and nearly a whole day never look like none and all of it."""
        date_str = _workday_from(12)
        with httpx.Client(base_url=base_url) as c:
            made = c.post(
                "/api/entries",
                json={
                    "date": date_str,
                    "day_type": kind,
                    "leave_hours": hours,
                    "start_time": "09:00",
                    "end_time": "09:30",
                },
            )
            assert made.status_code in (200, 201), made.text
        page.goto(f"{base_url}/#weeks")
        page.evaluate(OPEN_ALL_WEEKS)
        pill = page.locator(f"#day-row-{date_str} .day-pill.{kind}")
        pill.wait_for(timeout=5000)
        fill = pill.locator(".medal").evaluate("e => e.style.getPropertyValue('--fill')")
        assert float(fill) == pytest.approx(share)
        assert "ghost" not in pill.get_attribute("class")

    def test_partial_vacation_round_trip(self, page, base_url):
        date_str = _day_in_current_month(20)
        _open_log_tab(page, base_url)
        page.locator(f"[aria-label='{date_str}']").click()
        pick_day_type(page, "vacation")
        page.wait_for_selector("input[type='range']")
        _set_slider(page, 4)
        times = page.locator("input[type='time']")
        times.nth(0).fill("09:00")
        times.nth(1).fill("13:00")
        page.locator("button.btn-action--block").click()
        page.wait_for_selector(".save-ribbon.ribbon-show", timeout=5000)
        assert page.url.endswith("#days")
        page.get_by_role("tab", name="Weeks").click()
        page.wait_for_url("**/#weeks", timeout=5000)

        # Days table: pill carries the hours, net/target reflect the worked half. The week lines
        # are always there; the day itself shows once the weeks are open. Not through "Expand all":
        # when the 20th falls in this week, its week is the only one and already open, so the
        # button is disabled (one open of one).
        page.evaluate(OPEN_ALL_WEEKS)
        row = page.locator(f"#day-row-{date_str}")
        row.wait_for(timeout=5000)
        page.wait_for_function(
            "sel => !document.querySelector(sel)?.classList.contains('row-saving')",
            arg=f"#day-row-{date_str} tr",
            timeout=5000,
        )
        text = row.inner_text()
        assert "VACATION · 4H" in text.upper()
        assert "4h" in text

        # Server agrees.
        with httpx.Client(base_url=base_url) as c:
            e = c.get(f"/api/entries/{date_str}").json()
        assert e["fraction"] == 0.5
        assert e["net_hours"] == 4.0
        assert e["target_hours"] == 4.0

    def test_edit_reopens_with_slider_position_and_hours(self, page, base_url):
        date_str = _day_in_current_month(21)
        with httpx.Client(base_url=base_url) as c:
            r = c.post(
                "/api/entries",
                json={
                    "date": date_str,
                    "day_type": "sick",
                    "fraction": 0.25,
                    "start_time": "08:30",
                    "end_time": "15:00",
                    "breaks": [{"break_minutes": 30}],
                },
            )
            assert r.status_code == 201, r.text
        _open_log_tab(page, base_url)
        page.locator(f"[aria-label='{date_str}']").click()
        page.wait_for_function(
            "d => Alpine.$data(document.querySelector('main')).editingDate === d",
            arg=date_str,
            timeout=5000,
        )
        assert day_type(page) == "sick"
        assert page.locator("input[type='range']").input_value() == "2"
        assert "2h off" in page.locator(".leave-slider-value").inner_text()
        times = page.locator("input[type='time']")
        assert times.nth(0).input_value() == "08:30"
        assert times.nth(1).input_value() == "15:00"

    def test_calendar_and_week_show_the_split(self, page, base_url):
        date_str = _day_in_current_month(22)
        with httpx.Client(base_url=base_url) as c:
            c.post(
                "/api/entries",
                json={
                    "date": date_str,
                    "day_type": "vacation",
                    "fraction": 0.5,
                    "start_time": "09:00",
                    "end_time": "13:00",
                },
            )
        _open_log_tab(page, base_url)
        cell = page.locator(f"button.log-cal-day[aria-label='{date_str}']")
        cell.wait_for(timeout=5000)
        page.wait_for_function(
            "sel => (document.querySelector(sel)?.getAttribute('style') || '')"
            ".includes('linear-gradient')",
            arg=f"button.log-cal-day[aria-label='{date_str}']",
            timeout=5000,
        )
        assert "hm-partial" in (cell.get_attribute("class") or "")
        assert "50%" in (cell.get_attribute("style") or "")

        # The dashboard's week strip shows only the current week: check it through a
        # second partial day on this week's Monday (a future Monday is fine, the
        # strip shows the whole week).
        monday = datetime.date.today() - datetime.timedelta(days=datetime.date.today().weekday())
        with httpx.Client(base_url=base_url) as c:
            c.delete(f"/api/entries/{monday.isoformat()}")
            c.post(
                "/api/entries",
                json={
                    "date": monday.isoformat(),
                    "day_type": "vacation",
                    "fraction": 0.5,
                    "start_time": "09:00",
                    "end_time": "13:00",
                },
            )
        page.goto(f"{base_url}/#dashboard")
        day = page.locator(f".wd[aria-label*='{monday.isoformat()}']")
        day.wait_for(timeout=5000)
        assert "VACATION · 4H" in day.inner_text().upper()
        assert "4h" in day.inner_text()
        bar = day.locator(".wd-bar")
        assert "hm-partial" in (bar.get_attribute("class") or "")
        with httpx.Client(base_url=base_url) as c:
            c.delete(f"/api/entries/{monday.isoformat()}")

    def test_dashboard_counts_are_fractional(self, page, base_url):
        # vacation_days_used only counts days up to today, so stay on or before it.
        date_str = _day_in_current_month(min(23, datetime.date.today().day))
        with httpx.Client(base_url=base_url) as c:
            c.put("/api/config", json={"vacation_budget_days": 22.5})
            c.post("/api/entries", json={"date": date_str, "day_type": "vacation", "fraction": 0.5})
        page.goto(f"{base_url}/#dashboard")
        page.wait_for_selector(".chip", timeout=5000)
        month = page.locator(".chip", has_text="this month")
        assert "0.5 work days, 0.5 off" in (month.get_attribute("title") or "")
        vac = page.locator(".vac")
        vac.wait_for(timeout=5000)
        assert "0.5 used" in vac.inner_text()
        assert "22 left of 22.5" in vac.inner_text()
        # A half-day budget ends in a half notch; the half day used fills half a notch.
        assert page.locator(".vac-notches i").count() == 23
        assert "--fill:50%" in (page.locator(".vac-notches i").first.get_attribute("style") or "")
