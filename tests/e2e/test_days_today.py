"""Days works on today: arriving there opens today's entry, without a click on its cell.

The real "today" is used: the page and the server both read the machine's clock. The one test about
midnight installs a clock of its own.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import settled, suite_today

DATA = "Alpine.$data(document.querySelector('main'))"
TODAY = suite_today()
# another day of the month on screen, whatever day of the month today is
OTHER = TODAY - timedelta(days=1) if TODAY.day > 1 else TODAY + timedelta(days=1)


def _post(base_url, day, start="07:45", end="12:30", notes=""):
    with httpx.Client(base_url=base_url) as c:
        body = {"date": day.isoformat(), "day_type": "work", "start_time": start}
        r = c.post("/api/entries", json={**body, "end_time": end, "breaks": [], "notes": notes})
        assert r.status_code == 201, r.text


def _draft(base_url, day, notes="drafted"):
    with httpx.Client(base_url=base_url) as c:
        body = {"dates": [day.isoformat()], "day_type": "vacation", "notes": notes}
        r = c.post("/api/plans", json=body)
        assert r.status_code == 200, r.text


@pytest.fixture(autouse=True)
def _clean(base_url):
    def wipe():
        with httpx.Client(base_url=base_url) as c:
            c.delete("/api/data")
            c.put("/api/config", json={"daily_target_hours": 8, "vacation_budget_days": 20})

    wipe()
    yield
    wipe()


def _form(page):
    return page.evaluate(
        f"() => {{ const a = {DATA}; return {{ editing: a.editingDate, date: a.form.date,"
        " start: a.form.start_time, end: a.form.end_time, type: a.form.day_type,"
        " notes: a.form.notes, year: a.calYear, month: a.calMonth + 1 }; }"
    )


def _wait_editing(page, day):
    page.wait_for_function(f"() => {DATA}.editingDate === '{day.isoformat()}'", timeout=5000)


def _cell(page, day):
    return page.locator(f".log-cal-day[aria-label='{day.isoformat()}']")


def _open(page, base_url, address="#days"):
    page.goto(f"{base_url}/{address}")
    page.wait_for_load_state("networkidle")


def _button(page):
    return page.locator(".form-footer .btn-action")


class TestArriving:
    def test_opening_days_opens_todays_entry(self, page, base_url):
        _post(base_url, TODAY, notes="in since early")
        _open(page, base_url)
        _wait_editing(page, TODAY)
        st = _form(page)
        assert (st["date"], st["start"], st["end"]) == (TODAY.isoformat(), "07:45", "12:30")
        expect(_button(page)).to_have_text("Save changes")
        expect(_cell(page, TODAY)).to_have_attribute("aria-pressed", "true")

    def test_an_edit_made_straight_away_is_saved_on_today(self, page, base_url):
        _post(base_url, TODAY)
        _open(page, base_url)
        _wait_editing(page, TODAY)
        page.locator(".log-times input[type=time]").nth(1).fill("17:15")
        _button(page).click()
        page.wait_for_function(f"() => !{DATA}.saving && {DATA}.formUntouched()", timeout=5000)
        _wait_editing(page, TODAY)
        with httpx.Client(base_url=base_url) as c:
            assert c.get(f"/api/entries/{TODAY}").json()["end_time"] == "17:15"
        assert _form(page)["end"] == "17:15"

    def test_a_free_today_stays_a_new_entry(self, page, base_url):
        _open(page, base_url)
        st = _form(page)
        assert (st["editing"], st["date"]) == (None, TODAY.isoformat())
        expect(_button(page)).to_have_text("Create entry")

    def test_a_drafted_today_starts_from_its_draft(self, page, base_url):
        _draft(base_url, TODAY, "bridge day")
        _open(page, base_url)
        page.wait_for_function(f"() => {DATA}.form.notes === 'bridge day'", timeout=5000)
        assert (_form(page)["type"], _form(page)["editing"]) == ("vacation", None)

    @pytest.mark.parametrize("how", ["tab", "key"])
    def test_arriving_from_another_tab_after_another_day(self, page, base_url, how):
        _post(base_url, TODAY)
        _post(base_url, OTHER, "10:00", "18:00")
        _open(page, base_url)
        _wait_editing(page, TODAY)
        _cell(page, OTHER).click()
        _wait_editing(page, OTHER)
        page.evaluate(f"() => {{ {DATA}.calMonth = ({DATA}.calMonth + 6) % 12; }}")
        page.evaluate(f"() => {DATA}.go('dashboard')")
        if how == "tab":
            page.locator(".tabs [role=tab]", has_text="ays").click()
        else:
            page.keyboard.press("d")
        _wait_editing(page, TODAY)
        st = _form(page)
        assert (st["year"], st["month"]) == (TODAY.year, TODAY.month)

    def test_a_day_only_looked_at_does_not_stick(self, page, base_url):
        _post(base_url, TODAY)
        _open(page, base_url)
        _wait_editing(page, TODAY)
        _cell(page, OTHER).click()  # free: a new, untouched form on that day
        page.wait_for_function(f"() => {DATA}.form.date === '{OTHER}'", timeout=5000)
        page.evaluate(f"() => {DATA}.go('dashboard')")
        page.evaluate(f"() => {DATA}.go('log')")
        _wait_editing(page, TODAY)

    def test_unsaved_changes_survive_a_look_at_another_tab(self, page, base_url):
        _post(base_url, TODAY)
        _post(base_url, OTHER, "10:00", "18:00")
        _open(page, base_url)
        _wait_editing(page, TODAY)
        _cell(page, OTHER).click()
        _wait_editing(page, OTHER)
        page.locator(".log-times input[type=time]").nth(1).fill("19:30")
        page.evaluate(f"() => {DATA}.go('dashboard')")
        page.evaluate(f"() => {DATA}.go('log')")
        st = _form(page)
        assert (st["editing"], st["end"]) == (OTHER.isoformat(), "19:30")

    def test_a_day_asked_for_from_elsewhere_wins_over_today(self, page, base_url):
        _post(base_url, TODAY)
        _draft(base_url, TODAY, "not for other days")
        _open(page, base_url, "#dashboard")
        with page.expect_response(lambda r: r.url.endswith(f"/api/entries/{OTHER}")):
            page.evaluate(f"() => {{ {DATA}.openDayInLog('{OTHER}'); }}")
        page.wait_for_load_state("networkidle")
        st = _form(page)
        assert (st["editing"], st["date"]) == (None, OTHER.isoformat())
        assert (st["type"], st["notes"]) == ("work", "")

    def test_what_is_typed_before_the_entry_arrives_wins(self, page, base_url):
        _post(base_url, TODAY)
        _open(page, base_url, "#dashboard")
        held = []
        page.route(f"**/api/entries/{TODAY}", lambda route: held.append(route))
        with page.expect_request(f"**/api/entries/{TODAY}"):
            page.evaluate(f"() => {DATA}.go('log')")
        page.locator(".log-times input[type=time]").nth(1).fill("21:00")
        with page.expect_response(f"**/api/entries/{TODAY}"):
            held[0].continue_()
        _wait_editing(page, TODAY)
        st = _form(page)
        # today's entry is open under what was typed, so Save updates it instead of failing
        assert (st["start"], st["end"]) == ("07:45", "21:00")
        expect(_button(page)).to_have_text("Save changes")


class TestOnDays:
    def test_a_click_on_today_keeps_it_open(self, page, base_url):
        _post(base_url, TODAY)
        _open(page, base_url)
        _wait_editing(page, TODAY)
        _cell(page, TODAY).click()
        st = _form(page)
        assert (st["editing"], st["start"]) == (TODAY.isoformat(), "07:45")

    def test_a_click_on_today_keeps_what_is_not_saved(self, page, base_url):
        _post(base_url, TODAY)
        _open(page, base_url)
        _wait_editing(page, TODAY)
        page.locator(".log-times input[type=time]").nth(1).fill("19:00")
        _cell(page, TODAY).click()
        page.wait_for_load_state("networkidle")
        assert (_form(page)["editing"], _form(page)["end"]) == (TODAY.isoformat(), "19:00")

    def test_coming_back_to_a_drafted_today_brings_its_draft(self, page, base_url):
        _draft(base_url, TODAY, "bridge day")
        _post(base_url, OTHER, "10:00", "18:00")
        _open(page, base_url)
        page.wait_for_function(f"() => {DATA}.form.notes === 'bridge day'", timeout=5000)
        _cell(page, OTHER).click()
        _wait_editing(page, OTHER)
        _cell(page, OTHER).click()
        page.wait_for_function(f"() => {DATA}.form.date === '{TODAY}'", timeout=5000)
        assert (_form(page)["type"], _form(page)["notes"]) == ("vacation", "bridge day")

    def test_leaving_another_day_goes_back_to_todays_entry(self, page, base_url):
        _post(base_url, TODAY)
        _post(base_url, OTHER, "10:00", "18:00")
        _open(page, base_url)
        _wait_editing(page, TODAY)
        _cell(page, OTHER).click()
        _wait_editing(page, OTHER)
        _cell(page, OTHER).click()
        _wait_editing(page, TODAY)
        assert _form(page)["start"] == "07:45"

    def test_a_drafted_today_does_not_leak_into_another_day(self, page, base_url):
        _draft(base_url, TODAY, "bridge day")
        _open(page, base_url)
        page.wait_for_function(f"() => {DATA}.form.notes === 'bridge day'", timeout=5000)
        _cell(page, OTHER).click()
        page.wait_for_function(f"() => {DATA}.form.date === '{OTHER}'", timeout=5000)
        assert (_form(page)["type"], _form(page)["notes"]) == ("work", "")

    def test_escape_drops_changes_on_today_then_leaves_days(self, page, base_url):
        _post(base_url, TODAY)
        _open(page, base_url)
        _wait_editing(page, TODAY)
        end = page.locator(".log-times input[type=time]").nth(1)
        end.fill("20:00")
        end.blur()
        page.keyboard.press("Escape")
        page.wait_for_function(f"() => {DATA}.form.end_time === '12:30'", timeout=5000)
        assert page.url.endswith("#days")
        _wait_editing(page, TODAY)
        page.keyboard.press("Escape")
        page.wait_for_function("location.hash === '#dashboard'", timeout=5000)

    def test_deleting_today_leaves_a_new_entry(self, page, base_url):
        _post(base_url, TODAY)
        _open(page, base_url)
        _wait_editing(page, TODAY)
        page.once("dialog", lambda d: d.accept())
        page.locator(".log-delete button").click()
        page.wait_for_function(f"() => {DATA}.editingDate === null", timeout=5000)
        expect(_button(page)).to_have_text("Create entry")

    def test_the_app_left_open_past_midnight_moves_to_the_new_day(self, page, base_url):
        late = datetime.combine(TODAY, datetime.min.time()).replace(hour=23, minute=58)
        page.clock.install(time=late)
        _post(base_url, TODAY)
        _post(base_url, TODAY + timedelta(days=1), "06:30", "14:00")
        _open(page, base_url)
        _wait_editing(page, TODAY)
        page.clock.set_system_time(late + timedelta(minutes=5))
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        _wait_editing(page, TODAY + timedelta(days=1))
        assert _form(page)["start"] == "06:30"


def _end(page):
    return page.locator(".log-times input[type=time]").nth(1)


class TestNothingIsLostOrMisfiled:
    def test_a_freelance_block_being_edited_keeps_its_day(self, page, base_url):
        _open(page, base_url)
        _cell(page, OTHER).click()
        page.wait_for_function(f"() => {DATA}.form.date === '{OTHER}'", timeout=5000)
        page.evaluate(f"() => {{ {DATA}.flForm.notes = 'half typed'; }}")
        page.evaluate(f"() => {DATA}.go('dashboard')")
        page.evaluate(f"() => {DATA}.go('log')")
        assert _form(page)["date"] == OTHER.isoformat()

    def test_undo_brings_the_form_back_too(self, page, base_url):
        _post(base_url, TODAY)
        _open(page, base_url)
        _wait_editing(page, TODAY)
        _end(page).fill("17:15")
        _button(page).click()
        page.wait_for_function(f"() => !{DATA}.saving && {DATA}.formUntouched()", timeout=5000)
        _wait_editing(page, TODAY)
        _end(page).blur()
        page.keyboard.press("Control+z")
        page.wait_for_function(f"() => {DATA}.form.end_time === '12:30'", timeout=5000)
        _wait_editing(page, TODAY)

    def test_a_late_answer_does_not_replace_the_day_picked_since(self, page, base_url):
        _post(base_url, TODAY)
        _post(base_url, OTHER, "10:00", "18:00")
        _open(page, base_url, "#dashboard")
        held = []
        page.route(f"**/api/entries/{TODAY}", lambda route: held.append(route))
        with page.expect_request(f"**/api/entries/{TODAY}"):
            page.evaluate(f"() => {DATA}.go('log')")
        other = f"{{date: '{OTHER}', day_type: 'work', start_time: '10:00', end_time: '18:00'}}"
        page.evaluate(f"() => {DATA}.editEntry({other})")
        with page.expect_response(f"**/api/entries/{TODAY}"):
            held[0].continue_()
        settled(page, ".log-form-card")
        assert (_form(page)["editing"], _form(page)["start"]) == (OTHER.isoformat(), "10:00")

    def test_typing_before_a_draft_arrives_stays_unsaved_work(self, page, base_url):
        _draft(base_url, OTHER, "half day")
        _post(base_url, TODAY)
        _open(page, base_url)
        _wait_editing(page, TODAY)
        held = []
        page.route(f"**/api/entries/{OTHER}", lambda route: held.append(route))
        with page.expect_request(f"**/api/entries/{OTHER}"):
            _cell(page, OTHER).click()
        _end(page).fill("16:40")
        with page.expect_response(f"**/api/entries/{OTHER}"):
            held[0].continue_()
        page.wait_for_function(f"() => {DATA}.form.notes === 'half day'", timeout=5000)
        assert page.evaluate(f"() => {DATA}.formUntouched()") is False

    def test_a_second_click_on_a_drafted_day_keeps_what_was_typed(self, page, base_url):
        _draft(base_url, TODAY, "bridge day")
        _open(page, base_url)
        page.wait_for_function(f"() => {DATA}.form.notes === 'bridge day'", timeout=5000)
        page.locator("textarea[aria-label='Notes']").fill("changed my mind")
        _cell(page, TODAY).click()
        page.wait_for_load_state("networkidle")
        assert _form(page)["notes"] == "changed my mind"

    @pytest.mark.parametrize("how", ["openDayInLog", "editEntry"])
    def test_todays_draft_never_lands_on_another_day(self, page, base_url, how):
        _draft(base_url, TODAY, "only for today")
        _open(page, base_url, "#plan")
        page.wait_for_function(f"() => {DATA}.plans.length === 1", timeout=5000)
        held = []
        page.route(f"**/api/entries/{TODAY}", lambda route: held.append(route))
        with page.expect_request(f"**/api/entries/{TODAY}"):
            page.evaluate(f"() => {DATA}.go('log')")
        if how == "openDayInLog":
            with page.expect_response(f"**/api/entries/{OTHER}"):
                page.evaluate(f"() => {{ {DATA}.openDayInLog('{OTHER}'); }}")
        else:
            entry = f"{{date: '{OTHER}', day_type: 'work', start_time: '10:00', notes: ''}}"
            page.evaluate(f"() => {DATA}.editEntry({entry})")
        with page.expect_response(f"**/api/entries/{TODAY}"):
            held[0].continue_()
        settled(page, ".log-form-card")
        st = _form(page)
        assert (st["date"], st["type"], st["notes"]) == (OTHER.isoformat(), "work", "")

    def test_undo_of_a_draft_clears_it_from_the_form(self, page, base_url):
        _open(page, base_url, "#plan")
        page.evaluate(
            f"async () => {{ await {DATA}.api('POST', '/api/plans', {{dates: ['{TODAY}'],"
            f" day_type: 'vacation', notes: 'soon undone'}}); await {DATA}.loadPlan(); }}"
        )
        page.evaluate(f"() => {DATA}.go('log')")
        page.wait_for_function(f"() => {DATA}.form.notes === 'soon undone'", timeout=5000)
        page.keyboard.press("Control+z")
        page.wait_for_function(f"() => {DATA}.form.notes === ''", timeout=5000)
        assert _form(page)["type"] == "work"

    def test_a_break_added_early_joins_the_saved_ones(self, page, base_url):
        with httpx.Client(base_url=base_url) as c:
            body = {"date": TODAY.isoformat(), "day_type": "work", "start_time": "07:45"}
            body |= {"end_time": "17:00", "breaks": [{"break_minutes": 45}]}
            assert c.post("/api/entries", json=body).status_code == 201
        _open(page, base_url, "#dashboard")
        held = []
        page.route(f"**/api/entries/{TODAY}", lambda route: held.append(route))
        with page.expect_request(f"**/api/entries/{TODAY}"):
            page.evaluate(f"() => {DATA}.go('log')")
        page.get_by_role("button", name="+ Add break").click()
        with page.expect_response(f"**/api/entries/{TODAY}"):
            held[0].continue_()
        _wait_editing(page, TODAY)
        assert page.evaluate(f"() => {DATA}.form.breaks.length") == 2

    @pytest.mark.parametrize("breaks", [[30], []], ids=["with-a-break", "without-breaks"])
    def test_a_template_picked_early_is_the_working_day(self, page, base_url, breaks):
        # its hours are those of the blank form: it must still win over what is saved
        with httpx.Client(base_url=base_url) as c:
            body = {"date": TODAY.isoformat(), "day_type": "work", "start_time": "07:45"}
            body |= {"end_time": "12:30", "breaks": [{"break_minutes": 45}], "notes": "kept"}
            assert c.post("/api/entries", json=body).status_code == 201
            template = {"name": "Early pick", "start_time": "09:00", "end_time": "17:00"}
            template |= {"breaks": [{"break_minutes": m} for m in breaks]}
            made = c.post("/api/templates", json=template).json()
        try:
            _open(page, base_url, "#dashboard")
            held = []
            page.route(f"**/api/entries/{TODAY}", lambda route: held.append(route))
            with page.expect_request(f"**/api/entries/{TODAY}"):
                page.evaluate(f"() => {DATA}.go('log')")
            page.get_by_role("button", name="Templates").click()
            page.locator(".template-pill", has_text="Early pick").click()
            with page.expect_response(f"**/api/entries/{TODAY}"):
                held[0].continue_()
            _wait_editing(page, TODAY)
            form = _form(page)
            assert (form["start"], form["end"], form["notes"]) == ("09:00", "17:00", "kept")
            assert page.evaluate(f"() => {DATA}.form.breaks.map(b => b.break_minutes)") == breaks
            assert not page.evaluate(f"() => {DATA}.formUntouched()")
        finally:
            with httpx.Client(base_url=base_url) as c:
                c.delete(f"/api/templates/{made['id']}")

    def test_a_template_picked_early_wins_over_todays_draft(self, page, base_url):
        _draft(base_url, TODAY, "planned away")
        with httpx.Client(base_url=base_url) as c:
            template = {"name": "Early pick", "start_time": "09:00", "end_time": "17:00"}
            made = c.post("/api/templates", json={**template, "breaks": []}).json()
        try:
            held = []  # the drafts and today's entry, both held back
            page.route("**/api/plans", lambda route: held.append(route))
            page.route(f"**/api/entries/{TODAY}", lambda route: held.append(route))
            page.goto(f"{base_url}/#days")
            page.get_by_role("button", name="Templates").click()
            page.locator(".template-pill", has_text="Early pick").click()
            for route in held:
                route.continue_()
            page.wait_for_function(f"() => {DATA}.plans.length === 1 && !{DATA}.loading.days")
            assert (_form(page)["type"], _form(page)["notes"]) == ("work", "")
        finally:
            with httpx.Client(base_url=base_url) as c:
                c.delete(f"/api/templates/{made['id']}")

    def test_a_template_does_not_hide_the_draft_of_the_day_picked_next(self, page, base_url):
        _draft(base_url, OTHER, "planned away")
        with httpx.Client(base_url=base_url) as c:
            template = {"name": "Early pick", "start_time": "09:00", "end_time": "17:00"}
            made = c.post("/api/templates", json={**template, "breaks": []}).json()
        try:
            _open(page, base_url)
            page.get_by_role("button", name="Templates").click()
            page.locator(".template-pill", has_text="Early pick").click()
            _cell(page, OTHER).click()
            page.wait_for_function(f"() => {DATA}.form.notes === 'planned away'", timeout=5000)
        finally:
            with httpx.Client(base_url=base_url) as c:
                c.delete(f"/api/templates/{made['id']}")

    def test_a_slow_click_does_not_undo_the_row_opened_since(self, page, base_url):
        _post(base_url, TODAY)
        _post(base_url, OTHER, "10:00", "18:00")
        _open(page, base_url)
        _wait_editing(page, TODAY)
        held = []
        page.route(f"**/api/entries/{OTHER}", lambda route: held.append(route))
        with page.expect_request(f"**/api/entries/{OTHER}"):
            _cell(page, OTHER).click()
        row = f"{{date: '{TODAY}', day_type: 'work', start_time: '07:45', notes: ''}}"
        page.evaluate(f"() => {DATA}.editEntry({row})")
        with page.expect_response(f"**/api/entries/{OTHER}"):
            held[0].continue_()
        settled(page, ".log-form-card")
        assert _form(page)["editing"] == TODAY.isoformat()


def _block_on(base_url, day) -> int:
    with httpx.Client(base_url=base_url) as c:
        src = {"name": "Local", "hourly_rate": 60, "currency": "EUR"}
        r = c.post("/api/freelance/sources", json=src)
        assert r.status_code == 201, r.text
        body = {"date": day.isoformat(), "source_id": r.json()["id"], "hours": 2}
        r = c.post("/api/freelance/blocks", json=body)
        assert r.status_code == 201, r.text
        return r.json()["id"]


def _blocks(base_url):
    with httpx.Client(base_url=base_url) as c:
        return [(b["date"], b["hours"]) for b in c.get("/api/freelance/blocks").json()]


class TestAHalfEditedBlockStaysOnItsDay:
    """The freelance card saves on the day of the form: the form must not leave that day by itself
    while a block is being written."""

    @pytest.fixture(autouse=True)
    def _no_sources(self, base_url):
        def wipe():
            with httpx.Client(base_url=base_url) as c:
                c.delete("/api/data")
                for src in c.get("/api/freelance/sources").json():
                    c.delete(f"/api/freelance/sources/{src['id']}")

        wipe()
        yield
        wipe()

    def _editing_block_of_the_other_day(self, page, base_url):
        _post(base_url, OTHER, "10:00", "18:00")
        _block_on(base_url, OTHER)
        _open(page, base_url)
        _cell(page, OTHER).click()
        _wait_editing(page, OTHER)
        page.get_by_role("button", name="Edit block Local").click()
        page.locator(".fl-editor input[aria-label='Block note']").fill("half typed")

    def _save_block(self, page):
        with page.expect_response(
            lambda r: (
                "/api/freelance/blocks" in r.url and r.ok and r.request.method in ("POST", "PUT")
            )
        ):
            page.locator(".fl-submit").click()

    def test_after_saving_the_day(self, page, base_url):
        self._editing_block_of_the_other_day(page, base_url)
        _end(page).fill("19:00")
        _button(page).click()
        page.wait_for_function(f"() => !{DATA}.saving && {DATA}.formUntouched()", timeout=5000)
        _wait_editing(page, OTHER)
        self._save_block(page)
        assert _blocks(base_url) == [(OTHER.isoformat(), 2.0)]
        # the app waking up later the same day is no reason to move either
        page.wait_for_function(f"() => !{DATA}.flForm.id", timeout=5000)
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        assert _form(page)["date"] == OTHER.isoformat()

    def test_after_escape_on_the_day(self, page, base_url):
        self._editing_block_of_the_other_day(page, base_url)
        page.evaluate(f"() => {DATA}.openNewEntry({{ keepMonth: true }})")
        _wait_editing(page, OTHER)
        self._save_block(page)
        assert _blocks(base_url) == [(OTHER.isoformat(), 2.0)]

    def test_the_escape_key_still_leaves_days(self, page, base_url):
        _block_on(base_url, TODAY - timedelta(days=40))  # a source for the card
        _post(base_url, OTHER, "10:00", "18:00")
        _open(page, base_url)
        _cell(page, OTHER).click()
        _wait_editing(page, OTHER)
        note = page.locator(".fl-editor input[aria-label='Block note']")
        note.fill("new one")
        note.blur()
        page.keyboard.press("Escape")
        page.wait_for_function("location.hash === '#dashboard'", timeout=5000)
        page.keyboard.press("d")  # and the block is still waiting on its day
        assert _form(page)["date"] == OTHER.isoformat()

    def test_after_deleting_the_day(self, page, base_url):
        self._editing_block_of_the_other_day(page, base_url)
        page.once("dialog", lambda d: d.accept())
        page.locator(".log-delete button").click()
        page.wait_for_function(f"() => {DATA}.editingDate === null", timeout=5000)
        self._save_block(page)
        assert _blocks(base_url) == [(OTHER.isoformat(), 2.0)]

    def test_a_new_block_half_written(self, page, base_url):
        _block_on(base_url, TODAY - timedelta(days=40))  # a source for the card
        _post(base_url, OTHER, "10:00", "18:00")
        _open(page, base_url)
        _cell(page, OTHER).click()
        _wait_editing(page, OTHER)
        page.locator(".fl-editor input[aria-label='Block note']").fill("new one")
        _end(page).fill("19:00")
        _button(page).click()
        page.wait_for_function(f"() => !{DATA}.saving && {DATA}.formUntouched()", timeout=5000)
        self._save_block(page)
        assert (OTHER.isoformat(), 1.0) in _blocks(base_url)

    def test_once_the_block_is_saved_days_goes_back_to_today(self, page, base_url):
        self._editing_block_of_the_other_day(page, base_url)
        self._save_block(page)
        page.wait_for_function(f"() => !{DATA}.flForm.id", timeout=5000)
        _end(page).fill("19:00")
        _button(page).click()
        page.wait_for_function(f"() => {DATA}.form.date === '{TODAY}'", timeout=5000)

    def _past_midnight(self, page, base_url, *, editing: bool):
        """Today's form with a block in hand, two minutes before midnight and then three after."""
        late = datetime.combine(TODAY, datetime.min.time()).replace(hour=23, minute=58)
        page.clock.install(time=late)
        _post(base_url, TODAY)
        _block_on(base_url, TODAY if editing else TODAY - timedelta(days=40))
        _open(page, base_url)
        _wait_editing(page, TODAY)
        if editing:
            page.get_by_role("button", name="Edit block Local").click()
        page.locator(".fl-editor input[aria-label='Block note']").fill("half typed")
        page.clock.set_system_time(late + timedelta(minutes=5))
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        assert _form(page)["date"] == TODAY.isoformat()  # the block keeps it

    def _moves_on(self, page):
        tomorrow = (TODAY + timedelta(days=1)).isoformat()
        page.wait_for_function(f"() => {DATA}.form.date === '{tomorrow}'", timeout=5000)

    @pytest.mark.parametrize("day_first", [False, True], ids=["block-only", "day-then-block"])
    def test_past_midnight_saving_the_block_moves_on(self, page, base_url, day_first):
        self._past_midnight(page, base_url, editing=False)
        if day_first:
            _end(page).fill("19:00")
            _button(page).click()
            page.wait_for_function(f"() => !{DATA}.saving && {DATA}.formUntouched()", timeout=5000)
            assert _form(page)["date"] == TODAY.isoformat()
        self._save_block(page)
        self._moves_on(page)
        assert (TODAY.isoformat(), 1.0) in _blocks(base_url)

    def test_past_midnight_cancelling_the_block_moves_on(self, page, base_url):
        self._past_midnight(page, base_url, editing=True)
        page.get_by_role("button", name="Cancel").click()
        self._moves_on(page)

    def test_past_midnight_removing_the_block_moves_on(self, page, base_url):
        self._past_midnight(page, base_url, editing=True)
        page.get_by_role("button", name="Remove block Local").click()
        self._moves_on(page)

    def test_past_midnight_a_day_picked_by_hand_stays(self, page, base_url):
        self._past_midnight(page, base_url, editing=False)
        _cell(page, OTHER).click()
        page.wait_for_function(f"() => {DATA}.form.date === '{OTHER}'", timeout=5000)
        _cell(page, TODAY).click()  # yesterday by now, and asked for
        _wait_editing(page, TODAY)
        self._save_block(page)
        page.wait_for_function(f"() => !{DATA}.flForm.notes && !{DATA}.flBusy", timeout=5000)
        assert _form(page)["date"] == TODAY.isoformat()

    @pytest.mark.parametrize("how", ["calendar", "from-elsewhere"])
    def test_past_midnight_a_free_day_picked_by_hand_stays(self, page, base_url, how):
        # the old today has no entry: only the pick itself says it was asked for
        late = datetime.combine(TODAY, datetime.min.time()).replace(hour=23, minute=58)
        page.clock.install(time=late)
        _block_on(base_url, TODAY - timedelta(days=40))
        _open(page, base_url)
        page.locator(".fl-editor input[aria-label='Block note']").fill("half typed")
        page.clock.set_system_time(late + timedelta(minutes=5))
        if how == "calendar":
            _cell(page, OTHER).click()
            page.wait_for_function(f"() => {DATA}.form.date === '{OTHER}'", timeout=5000)
            _cell(page, TODAY).click()
        else:
            page.evaluate(f"() => {DATA}.openDayInLog('{TODAY}')")
        page.wait_for_function(f"() => {DATA}.form.date === '{TODAY}'", timeout=5000)
        self._save_block(page)
        page.wait_for_function(f"() => !{DATA}.flForm.notes && !{DATA}.flBusy", timeout=5000)
        assert _form(page)["date"] == TODAY.isoformat()
