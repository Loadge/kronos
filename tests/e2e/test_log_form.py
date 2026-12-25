"""E2E: Log form — creating entries and optimistic UI navigation.

Tests in this module create real entries via the browser form, using
distinct days-of-month so tests within this file don't collide with each
other. An autouse fixture wipes the DB before/after every test here too:
"unique dates" only guards against collisions *within* this file — the full
suite shares one live server/DB across all e2e modules, and another file
picking the same day-of-month (as tests/e2e/test_happy_paths.py's fixed
dates once did) would otherwise collide silently depending on file run
order.
"""

from __future__ import annotations

import datetime

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import OPEN_ALL_WEEKS, day_type, pick_day_type

pytestmark = pytest.mark.e2e


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")


@pytest.fixture(autouse=True)
def _clean(base_url):
    _wipe(base_url)
    yield
    _wipe(base_url)


def _open_log_tab(page, base_url):
    page.goto(f"{base_url}/#days")
    page.wait_for_load_state("networkidle")
    page.wait_for_selector("form", timeout=5000)


def _day_in_current_month(day: int) -> str:
    """ISO date for `day` of the real current month/year.

    The Log tab's calendar (app.js: `calYear`/`calMonth`) always initializes
    from `new Date()`, so a date within the currently-running month/year is
    visible without clicking the `.log-cal-nav` prev/next buttons.
    """
    return datetime.date.today().replace(day=day).isoformat()


def _select_calendar_date(page, date_str: str) -> None:
    """Click the calendar-day cell for `date_str` (must be in the displayed month).

    Each unpadded day cell in `_tab_log.html` carries `aria-label="<iso-date>"`
    (see `calDays()` in app.js), so this is a direct, unambiguous locator —
    no native `input[type=date]` exists anymore.
    """
    page.locator(f"[aria-label='{date_str}']").click()


class TestLogFormRendering:
    def test_form_has_date_field(self, page, base_url):
        _open_log_tab(page, base_url)
        # No native date input anymore — dates are picked via calendar-day cells.
        assert page.locator("button.log-cal-day").count() >= 1

    def test_the_kinds_of_day_are_five_radios_that_the_arrows_move(self, page, base_url):
        _open_log_tab(page, base_url)
        picks = page.get_by_role("radiogroup", name="Day type")
        names = [t.strip() for t in picks.locator(".pick").all_inner_texts()]
        assert names == ["Work", "Vacation", "Sick", "Holiday", "Flex"]
        assert day_type(page) == "work"
        picks.get_by_role("radio", name="Work").focus()
        page.keyboard.press("ArrowRight")
        expect(picks.get_by_role("radio", name="Vacation")).to_be_checked()
        # the form follows the arrows, and a choice is a ring: no medallion is ever filled by it
        expect(page.get_by_test_id("leave-slider")).to_be_visible()
        fills = picks.locator(".medal").evaluate_all(
            "els => els.map(e => e.style.getPropertyValue('--fill').trim())"
        )
        assert fills == ["0"] * 5
        page.keyboard.press("ArrowLeft")
        expect(page.get_by_test_id("leave-slider")).to_have_count(0)

    def test_work_day_shows_time_fields(self, page, base_url):
        _open_log_tab(page, base_url)
        # Default should be "work" day type — time inputs must be visible
        page.wait_for_selector("input[name='start_time'], input[type='time']", timeout=3000)
        assert page.locator("input[type='time']").count() >= 2

    def test_selecting_vacation_hides_time_fields(self, page, base_url):
        _open_log_tab(page, base_url)
        pick_day_type(page, "vacation")
        # Time fields should disappear (x-show / x-if)
        expect(page.locator("input[type='time']:visible")).to_have_count(0)
        time_inputs = page.locator("input[type='time']:visible")
        assert time_inputs.count() == 0


class TestLogFormSubmission:
    def test_submit_work_day_stays_in_the_log_tab(self, page, base_url):
        _open_log_tab(page, base_url)

        _select_calendar_date(page, _day_in_current_month(3))

        pick_day_type(page, "work")
        time_inputs = page.locator("input[type='time']")
        time_inputs.nth(0).fill("09:00")
        time_inputs.nth(1).fill("17:00")

        # Submit
        page.locator("button.btn-action--block").click()

        # Saving keeps the user where they are: the confirmation is the toast.
        page.wait_for_selector(".save-ribbon.ribbon-show", timeout=5000)
        assert page.locator(".ribbon-msg").inner_text().startswith("Saved")
        assert page.url.endswith("#days")

    def test_submit_vacation_day_appears_in_days_list(self, page, base_url):
        date_str = _day_in_current_month(4)
        _open_log_tab(page, base_url)

        _select_calendar_date(page, date_str)
        pick_day_type(page, "vacation")

        page.locator("button.btn-action--block").click()
        page.wait_for_selector(".save-ribbon.ribbon-show", timeout=5000)
        assert page.url.endswith("#days")

        # Open the Days tab: the entry is in the table
        page.goto(f"{base_url}/#weeks")
        page.evaluate(OPEN_ALL_WEEKS)
        pill = page.locator(f"#day-row-{date_str} .day-pill.vacation")
        pill.wait_for(timeout=5000)
        assert pill.locator(".medal").evaluate("e => e.style.getPropertyValue('--fill')") == "1"

    def test_duplicate_date_shows_error(self, page, base_url):
        """Selecting a date that's already logged must load it for editing —
        not silently create a duplicate or crash.

        The old native `input[type=date]` flow let you type an arbitrary date
        and submit it twice, which the backend rejected with a 409 shown in
        the `.error-banner`. The calendar-day picker replaced that entirely:
        `calSelectDay` (app.js) always calls `probeDate` first, which finds
        the existing entry and calls `editEntry()` — so picking an
        already-logged date now loads it for editing *before* a duplicate
        POST could ever be attempted. A genuine duplicate-POST error can no
        longer be reached through this UI, so this test instead asserts the
        replacement guarantee: no crash, and the form switches into edit mode
        for that date.
        """
        date_str = _day_in_current_month(5)
        with httpx.Client(base_url=base_url) as c:
            r = c.post("/api/entries", json={"date": date_str, "day_type": "vacation"})
            assert r.status_code == 201, f"seed failed: {r.text}"

        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        _open_log_tab(page, base_url)
        _select_calendar_date(page, date_str)

        page.wait_for_function(
            "d => Alpine.$data(document.querySelector('main')).editingDate === d",
            arg=date_str,
            timeout=5000,
        )
        assert errors == [], f"JS errors selecting an already-logged date: {errors}"
