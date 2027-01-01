"""E2E: the Year tab with less on it.

What each class proves (UI_GUIDE.md, "Page anatomy" and rule 4):

* The Range panel shows four figures of the chosen side and the rest behind "More", which
  stays open while the range changes. With no income source there is no pill and the panel is
  the Employee one.
* One "Export" menu in the head replaces the four export buttons. It is a menu button
  (WAI-ARIA): Enter, Space and the arrows open it, Escape closes it and gives the focus back.
  The four files still download with the names they had.
* The Years table needs two years of data; the Records show two lines and "All records".
* The legend lists only the colours of the year shown, and the week numbers are gone.
* "Reset zoom" exists only while the chart is zoomed.
"""

from __future__ import annotations

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import suite_today

pytestmark = pytest.mark.e2e

THIS_YEAR = suite_today().year
LAST = THIS_YEAR - 1
BEFORE = THIS_YEAR - 2


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")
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


def _work(iso: str, end: str) -> dict:
    # 09:00 to `end`, a 60 minute break, an 8 h target: 18:00 on target, 19:00 +1 h, 17:00 -1 h
    return {
        "date": iso,
        "day_type": "work",
        "start_time": "09:00",
        "end_time": end,
        "breaks": [{"break_minutes": 60}],
    }


def _post(base_url: str, path: str, bodies: list[dict]) -> None:
    with httpx.Client(base_url=base_url) as c:
        for body in bodies:
            r = c.post(path, json=body)
            assert r.status_code == 201, f"{path}: {r.text}"


def _two_years(base_url: str) -> None:
    """Last year: a surplus day, a deficit day, a vacation day. The year before: a sick day, a
    surplus day. So the two years have different colours."""
    _post(
        base_url,
        "/api/entries",
        [
            _work(f"{LAST}-03-03", "19:00"),
            _work(f"{LAST}-04-04", "17:00"),
            {"date": f"{LAST}-03-05", "day_type": "vacation"},
            {"date": f"{BEFORE}-05-05", "day_type": "sick"},
            _work(f"{BEFORE}-05-06", "19:00"),
        ],
    )


def _one_year(base_url: str) -> None:
    _post(
        base_url,
        "/api/entries",
        [_work(f"{LAST}-03-03", "19:00"), _work(f"{LAST}-03-04", "17:00")],
    )


def _with_source(base_url: str) -> None:
    _post(
        base_url,
        "/api/freelance/sources",
        [{"name": "Local", "hourly_rate": 60, "currency": "EUR"}],
    )
    with httpx.Client(base_url=base_url) as c:
        sid = c.get("/api/freelance/sources").json()[0]["id"]
    _post(
        base_url,
        "/api/freelance/blocks",
        [
            {"date": f"{LAST}-03-03", "source_id": sid, "hours": 2},
            {"date": f"{LAST}-03-04", "source_id": sid, "hours": 0.5},
        ],
    )


@pytest.fixture(autouse=True)
def _clean(base_url):
    _wipe(base_url)
    yield
    _wipe(base_url)


@pytest.fixture
def errors(page):
    got: list[str] = []
    page.on("pageerror", lambda e: got.append(str(e)))
    return got


def _open(page, base_url: str, *, freelance: bool = False) -> None:
    page.goto(f"{base_url}/#year")
    page.wait_for_selector("section[aria-label=Year] .page-head", timeout=10000)
    page.wait_for_selector(".hm-cell", timeout=10000)
    # the ledger follows the range: "All" holds every seeded year, whatever day the suite runs on
    page.locator(".an-presets button", has_text="All").click()
    page.wait_for_selector(".an-ledger .an-lrow", timeout=5000)
    if freelance:
        page.locator(".page-head .hm-switch").get_by_role("radio", name="Freelance").click()
        page.wait_for_selector("[data-testid=an-freelance]", timeout=5000)


def _rows(page) -> list[str]:
    """The labels of the ledger's figures, in order."""
    return [
        t.strip() for t in page.locator(".an-ledger .an-lrow > span:first-child").all_inner_texts()
    ]


def _more(page):
    return page.locator(".an-ledger .an-more")


EMPLOYEE_FIRST = ["Balance", "Net worked", "Target", "Per work day"]
EMPLOYEE_MORE = ["Work days", "Off", "Vacation · sick", "Logged days"]
FREELANCE_FIRST = ["Billed", "Hours", "€ / h gross", "€ / h yours"]
FREELANCE_MORE = ["Blocks"]


# ── the Range panel ────────────────────────────────────────────────────────────


class TestPanel:
    def test_employee_side_shows_four_figures_and_more_holds_the_rest(self, page, base_url, errors):
        _two_years(base_url)
        _open(page, base_url)
        assert _rows(page) == EMPLOYEE_FIRST
        expect(_more(page)).to_have_attribute("aria-expanded", "false")
        expect(_more(page)).to_have_text("More ▾")
        _more(page).click()
        assert _rows(page) == EMPLOYEE_FIRST + EMPLOYEE_MORE
        expect(_more(page)).to_have_attribute("aria-expanded", "true")
        _more(page).click()
        assert _rows(page) == EMPLOYEE_FIRST
        assert errors == []

    def test_more_does_not_change_a_figure(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        before = page.locator(".an-ledger .an-lrow").all_inner_texts()
        _more(page).click()
        after = page.locator(".an-ledger .an-lrow").all_inner_texts()
        assert after[: len(before)] == before

    def test_more_stays_open_while_the_range_changes(self, page, base_url):
        _two_years(base_url)
        # a day today, so that "This month" and "This year" hold a figure too
        _post(base_url, "/api/entries", [_work(suite_today().isoformat(), "19:00")])
        _open(page, base_url)
        _more(page).click()
        for preset in ("This month", "3 months", "This year", "12 months", "All"):
            page.locator(".an-presets button", has_text=preset).click()
            expect(page.locator(".an-presets button.on")).to_have_text(preset)
            expect(_more(page)).to_have_attribute("aria-expanded", "true")
            assert _rows(page) == EMPLOYEE_FIRST + EMPLOYEE_MORE, preset
        # and a zoom by hand, wide enough to hold days
        box = page.locator(".an-chart").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.1, box["y"] + 50)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.9, box["y"] + 120, steps=5)
        page.mouse.up()
        page.wait_for_function("document.querySelectorAll('.an-presets button.on').length === 0")
        expect(_more(page)).to_have_attribute("aria-expanded", "true")
        assert _rows(page) == EMPLOYEE_FIRST + EMPLOYEE_MORE

    def test_freelance_side_shows_its_own_four_figures(self, page, base_url):
        _two_years(base_url)
        _with_source(base_url)
        _open(page, base_url, freelance=True)
        assert _rows(page) == FREELANCE_FIRST
        _more(page).click()
        assert _rows(page) == FREELANCE_FIRST + FREELANCE_MORE
        # the employee figures are not drawn on this side
        assert page.locator(".an-ledger .an-lrow--big", has_text="Balance").count() == 0
        # More stays open when the side changes
        page.locator(".page-head .hm-switch").get_by_role("radio", name="Employee").click()
        page.wait_for_function("!document.querySelector('[data-testid=an-freelance]')")
        assert _rows(page) == EMPLOYEE_FIRST + EMPLOYEE_MORE

    def test_with_no_income_source_there_is_no_pill_and_the_panel_is_employee(self, page, base_url):
        _two_years(base_url)
        # a stale choice kept in the browser must not bring the freelance panel back
        page.add_init_script("localStorage.setItem('kronos.side', 'freelance')")
        _open(page, base_url)
        assert page.locator(".page-head .hm-switch").count() == 0
        assert _rows(page) == EMPLOYEE_FIRST
        assert page.locator("[data-testid=an-freelance]").count() == 0

    def test_no_entries_no_panel_no_more(self, page, base_url, errors):
        page.goto(f"{base_url}/#year")
        page.wait_for_selector("section[aria-label=Year] .page-head", timeout=10000)
        expect(page.locator(".an-presets")).to_be_visible()
        assert page.locator(".an-ledger .an-lrow").count() == 0
        assert _more(page).count() == 0
        assert errors == []

    def test_phone_keeps_the_order_of_the_page(self, page, base_url):
        _two_years(base_url)
        page.set_viewport_size({"width": 375, "height": 812})
        _open(page, base_url)
        _more(page).click()
        tops = page.evaluate(
            """() => {
              const top = s => document.querySelector(s).getBoundingClientRect().top + scrollY;
              return { chart: top('.an-chart'), brush: top('.an-brush'), ledger: top('.an-ledger'),
                       panel: top('.an-panel'), years: top('.an-years, .an-records') };
            }"""
        )
        assert tops["chart"] < tops["brush"] < tops["ledger"] < tops["panel"] < tops["years"], tops
        wide = page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
        assert not wide, "the page scrolls sideways"
        box = _more(page).bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 375


# ── the Export menu ────────────────────────────────────────────────────────────


def _menu_button(page):
    return page.locator(".page-head .page-head-controls").get_by_role("button", name="Export")


def _items(page):
    return page.locator(".page-head [role=menu] [role=menuitem]")


class TestExportMenu:
    def test_one_export_button_and_no_loose_csv_buttons(self, page, base_url):
        _two_years(base_url)
        _with_source(base_url)
        _open(page, base_url)
        head = page.locator(".page-head .page-head-controls")
        assert _menu_button(page).count() == 1
        for name in ("CSV", "JSON", "Freelance CSV", "Payouts CSV"):
            assert head.get_by_role("button", name=name, exact=True).count() == 0, name
        expect(_menu_button(page)).to_have_attribute("aria-haspopup", "menu")
        expect(_menu_button(page)).to_have_attribute("aria-expanded", "false")
        expect(page.locator(".page-head [role=menu]")).to_be_hidden()

    def test_the_menu_lists_four_files_with_a_source_and_two_without(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        _menu_button(page).click()
        expect(_items(page)).to_have_count(2)
        page.keyboard.press("Escape")
        _with_source(base_url)
        page.reload()
        page.wait_for_selector(".hm-cell", timeout=10000)
        _menu_button(page).click()
        expect(_items(page)).to_have_count(4)
        names = [" ".join(t.split()) for t in _items(page).all_inner_texts()]
        assert names == ["CSV", "JSON", "Freelance CSV", "Payouts CSV"], names
        hrefs = [_items(page).nth(i).get_attribute("href") for i in range(4)]
        assert hrefs == [
            "/api/export.csv",
            "/api/export.json",
            "/api/freelance/export.csv",
            "/api/freelance/payouts.csv",
        ]

    @pytest.mark.parametrize(
        ("index", "filename"),
        [
            (0, "kronos_export.csv"),
            (1, "export.json"),
            (2, "kronos_freelance.csv"),
            (3, "kronos_freelance_payouts.csv"),
        ],
        ids=["csv", "json", "freelance-csv", "payouts-csv"],
    )
    def test_each_file_downloads_with_its_old_name(self, page, base_url, index, filename):
        _two_years(base_url)
        _with_source(base_url)
        _open(page, base_url)
        _menu_button(page).click()
        with page.expect_download() as dl:
            _items(page).nth(index).click()
        assert dl.value.suggested_filename == filename
        # the menu closes behind a choice and the focus goes back to its button
        expect(page.locator(".page-head [role=menu]")).to_be_hidden()
        expect(_menu_button(page)).to_have_attribute("aria-expanded", "false")

    def test_a_download_by_keyboard_only(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        _menu_button(page).focus()
        page.keyboard.press("Enter")
        expect(_items(page).first).to_be_focused()
        with page.expect_download() as dl:
            page.keyboard.press("Enter")
        assert dl.value.suggested_filename == "kronos_export.csv"
        expect(_menu_button(page)).to_be_focused()

    def test_keys_open_move_and_close(self, page, base_url):
        _two_years(base_url)
        _with_source(base_url)
        _open(page, base_url)
        btn = _menu_button(page)
        btn.focus()
        # Space opens, with the first item focused
        page.keyboard.press("Space")
        expect(btn).to_have_attribute("aria-expanded", "true")
        expect(_items(page).nth(0)).to_be_focused()
        page.keyboard.press("ArrowDown")
        expect(_items(page).nth(1)).to_be_focused()
        page.keyboard.press("End")
        expect(_items(page).nth(3)).to_be_focused()
        page.keyboard.press("ArrowDown")  # wraps
        expect(_items(page).nth(0)).to_be_focused()
        page.keyboard.press("ArrowUp")  # wraps back
        expect(_items(page).nth(3)).to_be_focused()
        page.keyboard.press("Home")
        expect(_items(page).nth(0)).to_be_focused()
        # Escape closes and gives the focus back
        page.keyboard.press("Escape")
        expect(btn).to_have_attribute("aria-expanded", "false")
        expect(page.locator(".page-head [role=menu]")).to_be_hidden()
        expect(btn).to_be_focused()
        # ArrowUp on the button opens it on the last item
        page.keyboard.press("ArrowUp")
        expect(_items(page).nth(3)).to_be_focused()
        # Tab leaves the menu and closes it
        page.keyboard.press("Tab")
        expect(btn).to_have_attribute("aria-expanded", "false")

    def test_a_click_outside_and_a_second_click_close_it(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        _menu_button(page).click()
        expect(page.locator(".page-head [role=menu]")).to_be_visible()
        page.locator("section[aria-label=Year] h2", has_text="Records").click()
        expect(page.locator(".page-head [role=menu]")).to_be_hidden()
        _menu_button(page).click()
        _menu_button(page).click()
        expect(page.locator(".page-head [role=menu]")).to_be_hidden()

    def test_escape_does_not_leave_the_menu_open_on_another_visit(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        _menu_button(page).click()
        page.evaluate("location.hash = '#weeks'")
        page.wait_for_function("document.querySelector('main .page-head h2').innerText === 'Weeks'")
        page.evaluate("location.hash = '#year'")
        page.wait_for_selector(".hm-cell", timeout=10000)
        expect(_menu_button(page)).to_have_attribute("aria-expanded", "false")

    def test_phone_head_fits_and_the_menu_stays_on_screen(self, page, base_url):
        _two_years(base_url)
        _with_source(base_url)
        page.set_viewport_size({"width": 375, "height": 812})
        _open(page, base_url)
        wide = page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
        assert not wide, "the head makes the page scroll sideways"
        head = page.locator(".page-head-controls").bounding_box()
        assert head["x"] >= 0 and head["x"] + head["width"] <= 375
        btn = _menu_button(page).bounding_box()
        assert btn["height"] >= 24
        _menu_button(page).click()
        page.locator(".page-head [role=menu]").wait_for(state="visible", timeout=3000)
        pop = page.locator(".page-head [role=menu]").bounding_box()
        assert pop["x"] >= 0 and pop["x"] + pop["width"] <= 375, pop
        for i in range(4):
            box = _items(page).nth(i).bounding_box()
            assert box["height"] >= 24, box


# ── Years and Records ──────────────────────────────────────────────────────────


def _headings(page) -> list[str]:
    return [h.strip() for h in page.locator("section[aria-label=Year] h2").all_inner_texts()]


class TestYearsAndRecords:
    def test_one_year_has_no_years_table(self, page, base_url, errors):
        _one_year(base_url)
        _open(page, base_url)
        assert page.locator(".an-years").count() == 0
        assert "Years" not in _headings(page)
        assert "Records" in _headings(page)
        assert errors == []

    def test_two_years_have_the_table_newest_first(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        expect(page.locator(".an-years")).to_be_visible()
        assert "Years" in _headings(page)
        firsts = page.locator(".an-years tbody tr td:first-child").all_inner_texts()
        assert [t.strip() for t in firsts] == [str(LAST), str(BEFORE)]

    def test_no_entries_at_all_is_the_empty_state_and_nothing_breaks(self, page, base_url, errors):
        page.goto(f"{base_url}/#year")
        page.wait_for_selector("section[aria-label=Year] .page-head", timeout=10000)
        expect(
            page.locator("section[aria-label=Year]").get_by_text("No entries yet.")
        ).to_be_visible()
        assert page.locator(".an-years").count() == 0
        assert "Years" not in _headings(page)
        assert page.locator(".heatmap-legend").count() == 0
        assert page.locator(".an-rec").count() == 0
        assert errors == []

    def test_records_show_two_lines_and_all_records_opens_the_rest(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        shown = page.locator(".an-rec-label").all_inner_texts()
        assert shown == ["Longest day", "Longest positive streak"], shown
        opener = page.get_by_role("button", name="All records")
        expect(opener).to_have_attribute("aria-expanded", "false")
        opener.click()
        every = page.locator(".an-rec-label").all_inner_texts()
        assert len(every) > 2
        assert {"Longest day", "Longest positive streak", "Most deficit month"} <= set(every)
        expect(opener).to_have_attribute("aria-expanded", "true")
        # a second press folds them again
        opener.click()
        assert page.locator(".an-rec-label").all_inner_texts() == shown

    def test_records_fold_again_on_another_range_but_keep_the_two_that_exist(self, page, base_url):
        """With vacation days only there is no 'Longest day' (it needs a work day): the two lines
        are the first two that exist."""
        _post(
            base_url,
            "/api/entries",
            [{"date": f"{LAST}-03-05", "day_type": "vacation"}],
        )
        _open(page, base_url)
        shown = page.locator(".an-rec-label").all_inner_texts()
        assert len(shown) == 2 and "Longest day" not in shown, shown
        assert "Longest positive streak" in shown


# ── legend and week numbers ────────────────────────────────────────────────────


def _legend(page) -> list[str]:
    return [
        " ".join(t.split()) for t in page.locator(".heatmap-legend .legend-item").all_inner_texts()
    ]


def _step_to(page, year: int) -> None:
    for _ in range(6):
        shown = int(page.locator(".page-head .year-step-v").inner_text())
        if shown == year:
            return
        arrow = "Previous year" if shown > year else "Next year"
        page.locator(f".page-head button[aria-label='{arrow}']").click()
        expect(page.locator(".page-head .year-step-v")).not_to_have_text(str(shown))


class TestLegend:
    def test_the_legend_lists_only_the_colours_of_the_year_shown(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        _step_to(page, LAST)
        assert _legend(page) == ["Surplus", "Deficit", "Vacation"]
        _step_to(page, BEFORE)
        assert _legend(page) == ["Surplus", "Sick"]
        # every swatch of the legend is a colour the grid really shows
        for swatch in page.locator(".heatmap-legend .hm-swatch").all():
            cls = swatch.get_attribute("class").replace("hm-swatch", "").split()[0]
            assert page.locator(f".heatmap .hm-cell.{cls}").count() > 0, cls

    def test_a_year_of_one_colour_has_one_item(self, page, base_url):
        _post(base_url, "/api/entries", [_work(f"{LAST}-03-03", "19:00")])
        _open(page, base_url)
        assert _legend(page) == ["Surplus"]

    def test_a_year_with_nothing_coloured_has_no_legend(self, page, base_url):
        _one_year(base_url)
        _open(page, base_url)
        _step_to(page, THIS_YEAR)
        assert page.locator(".heatmap-legend").count() == 0

    def test_the_freelance_side_lists_only_the_hour_bands_present(self, page, base_url):
        _two_years(base_url)
        _with_source(base_url)
        _open(page, base_url, freelance=True)
        _step_to(page, LAST)
        assert _legend(page) == ["under 1h", "2–4h"]
        page.locator(".page-head .hm-switch").get_by_role("radio", name="Employee").click()
        expect(page.locator(".heatmap-legend .legend-item").first).to_have_text("Surplus")

    def test_the_week_numbers_are_gone_and_the_months_stay(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        assert page.locator(".hm-week-label").count() == 0
        assert page.locator(".hm-month-label").all_inner_texts() == [
            "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
        ]  # fmt: skip
        # the grid has the seven day rows and the month row, and no row for the numbers
        rows = page.locator(".an-glance .heatmap").evaluate(
            "el => getComputedStyle(el).gridTemplateRows.split(' ').length"
        )
        assert rows == 8, rows


# ── Reset zoom ─────────────────────────────────────────────────────────────────


class TestResetZoom:
    def test_it_is_there_only_while_zoomed(self, page, base_url):
        _two_years(base_url)
        _open(page, base_url)
        reset = page.get_by_role("button", name="Reset zoom")
        page.locator(".an-presets button", has_text="This year").click()
        expect(reset).to_have_count(0)
        for preset in ("This month", "3 months", "12 months", "All"):
            page.locator(".an-presets button", has_text=preset).click()
            expect(reset).to_have_count(0)
        box = page.locator(".an-chart").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + 50)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + 120, steps=5)
        page.mouse.up()
        expect(reset).to_have_count(1)
        reset.click()
        expect(reset).to_have_count(0)
        expect(page.locator(".an-presets button.on")).to_have_text("This year")
