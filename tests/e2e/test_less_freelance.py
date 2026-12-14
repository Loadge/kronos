"""E2E: the Freelance page with less on it.

The Calculator folds its assumptions into one opener ("Assumptions · USD · 220 days · 2.25 h") and
shows three results, with "Show breakdown" for the rest. The hero has one legend and no line of
hours, rates and blocks; the year card has no Gross and no "Keeps of each €"; in Modelo 130 the
quarters with nothing are one chip and the rule is a "?"; "check with an adviser" is said once, at
the foot. Spain's tax module and the simple one (any other country) are both held to it.

Figures: the literals below were read from the page before the change (the calculator's API did not
move): EUR 100/h, 2 h a day, 220 days, nothing else, is 30,225.48 a year in Spain and 30,800.00
under the simple share set aside of 30 %.
"""

from __future__ import annotations

import datetime
import re

import httpx
import pytest

pytestmark = pytest.mark.e2e

TODAY = datetime.date.today()
YEAR = TODAY.year
PAST = 2024  # a year with no clock in it: every quarter is closed, whatever day the suite runs on

ES_ANCHOR = ("€30,225.48", "€2,518.79", "€68.69/h")
SIMPLE_ANCHOR = ("€30,800.00", "€2,566.67", "€70.00/h")
ES_ANCHOR_COMMA = ("€30.225,48", "€2.518,79", "€68,69/h")


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        for p in c.get("/api/freelance/payouts").json():
            c.delete(f"/api/freelance/payouts/{p['id']}")
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")
        for a in c.get("/api/freelance/accounts").json():
            c.delete(f"/api/freelance/accounts/{a['id']}")
        for t in c.get("/api/freelance/tax-years").json():
            c.delete(f"/api/freelance/tax-years/{t['year']}")
        c.put(
            "/api/config",
            json={
                "daily_target_hours": 8,
                "vacation_budget_days": 0,
                "freelance_hours_per_week": 0,
                "freelance_days_off": 0,
                "country": "ES",
                "number_format": "en-US",
            },
        )


@pytest.fixture(autouse=True)
def _clean(base_url):
    _wipe(base_url)
    yield
    _wipe(base_url)


def _source(base_url: str, name="Local", rate=100, currency="EUR") -> int:
    with httpx.Client(base_url=base_url) as c:
        r = c.post(
            "/api/freelance/sources",
            json={"name": name, "hourly_rate": rate, "currency": currency},
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]


def _block(base_url: str, **body) -> dict:
    with httpx.Client(base_url=base_url) as c:
        r = c.post("/api/freelance/blocks", json=body)
        assert r.status_code == 201, r.text
        return r.json()


def _country(base_url: str, code: str) -> None:
    httpx.put(f"{base_url}/api/config", json={"country": code}).raise_for_status()


def _app(page, js: str):
    return page.evaluate(
        f"() => {{ const d = Alpine.$data(document.querySelector('main')); {js} }}"
    )


def _open(page, base_url: str, year: int | None = None) -> None:
    """The Freelance tab, with the summary and the first calculation in. `year`: another year."""
    page.goto(f"{base_url}/#freelance")
    page.wait_for_selector("[data-testid='fl-calc']", timeout=8000)
    page.wait_for_function(
        "() => { const d = Alpine.$data(document.querySelector('main'));"
        " return !!d.calc.result && !!d.flSummary; }",
        timeout=8000,
    )
    if year is not None:
        _app(page, f"d.setFlYear({year});")
        page.wait_for_function(
            f"() => Alpine.$data(document.querySelector('main')).flSummary?.year === {year}",
            timeout=8000,
        )
        page.wait_for_selector(
            "[data-testid='fl-quarters'], [data-testid='fl-aside']", timeout=5000
        )


def _results(page) -> tuple[str, str, str]:
    return (
        page.locator("[data-testid='calc-net']").inner_text().strip(),
        page.locator("[data-testid='calc-month']").inner_text().strip(),
        page.locator("[data-testid='calc-hour']").inner_text().strip(),
    )


def _assumptions(page):
    return page.locator("[data-testid='calc-assumptions']")


def _breakdown(page):
    return page.locator("[data-testid='calc-breakdown']")


def _label(page) -> str:
    return " ".join(_assumptions(page).locator("summary").inner_text().split())


def _settled_calc(page) -> None:
    page.wait_for_function(
        "() => !Alpine.$data(document.querySelector('main')).calc.busy", timeout=10000
    )


def _anchor_inputs(page) -> None:
    """EUR 100/h at 2 hours a day: the figures of the module docstring."""
    _assumptions(page).locator("summary").click()
    page.locator("[data-testid='fl-calc'] input[aria-label='Hours per day']").fill("2")
    _assumptions(page).locator("summary").click()
    assert not _assumptions(page).evaluate("e => e.open")


def _wait_results(page, want: tuple[str, str, str]) -> None:
    page.wait_for_function(
        """(want) => ['calc-net', 'calc-month', 'calc-hour'].every(
             (id, i) => document.querySelector('[data-testid=' + id + ']')
               ?.innerText.trim() === want[i])""",
        arg=list(want),
        timeout=10000,
    )


# ── F4 · the Calculator folds ─────────────────────────────────────────────────


class TestCalculatorFolded:
    def test_it_opens_on_three_results_and_two_shut_openers(self, page, base_url):
        _source(base_url)
        _open(page, base_url)
        assert _label(page) == "Assumptions · EUR · 220 days · 8 h"
        assert not _assumptions(page).evaluate("e => e.open")
        assert not _breakdown(page).evaluate("e => e.open")
        labels = [
            " ".join(t.split())
            for t in page.locator(
                "[data-testid='fl-calc'] .calc-results .an-lrow"
            ).all_inner_texts()
        ]
        assert [re.sub(r"[€\d.,/h−-]+$", "", x).strip() for x in labels] == [
            "Net a year",
            "Net a month",
            "Net per hour",
        ]
        assert (
            " ".join(_breakdown(page).locator("summary").inner_text().split()) == "Show breakdown"
        )
        # the assumptions are all still in the page, and none shows
        for name in ("Hours per day", "Billable days", "Salary", "Gestoría", "Other expenses"):
            box = page.locator(f"[data-testid='fl-calc'] input[aria-label='{name}']")
            assert box.count() == 1 and not box.is_visible(), name
        for name in ("Currency", "Billable days"):
            tog = page.locator(f"[data-testid='fl-calc'] .seg-toggle[aria-label='{name}']")
            assert tog.count() == 1 and not tog.is_visible(), name
        # and neither does the rest of the breakdown
        assert not page.locator("[data-testid='fl-calc'] .calc-fall").is_visible()
        assert not page.get_by_text("Hard-to-justify").is_visible()
        # the three fields stay on top, linked
        for name in ("Hourly rate", "Daily rate", "Net yearly"):
            assert page.locator(f"[data-testid='fl-calc'] input[aria-label='{name}']").is_visible()

    def test_the_three_results_are_the_figures_the_breakdown_showed(self, page, base_url):
        _source(base_url)
        _open(page, base_url)
        _anchor_inputs(page)
        _wait_results(page, ES_ANCHOR)
        # the same two ways the old page showed them: shut, and with the breakdown open (once)
        _breakdown(page).locator("summary").click()
        assert _breakdown(page).evaluate("e => e.open")
        assert _results(page) == ES_ANCHOR
        out = page.locator("[data-testid='fl-calc'] .calc-out").inner_text()
        assert out.count("€30,225.48") == 1  # said once, not in the opener and again below

    def test_the_breakdown_opens_and_closes_and_keeps_the_rest(self, page, base_url):
        _source(base_url)
        _open(page, base_url)
        summary = _breakdown(page).locator("summary")
        summary.click()
        assert " ".join(summary.inner_text().split()) == "Hide breakdown"
        for text in ("Gross", "Expenses", "RETA", "Hard-to-justify", "Net yield", "IRPF"):
            row = page.locator("[data-testid='calc-breakdown'] .an-lrow", has_text=text).first
            assert row.is_visible(), text
        assert page.locator("[data-testid='fl-calc'] .calc-fall").is_visible()
        # the net rows are not repeated inside it
        assert _breakdown(page).get_by_text("Net a year").count() == 0
        summary.click()
        assert " ".join(summary.inner_text().split()) == "Show breakdown"
        assert not page.locator("[data-testid='fl-calc'] .calc-fall").is_visible()

    def test_both_openers_work_from_the_keyboard(self, page, base_url):
        _source(base_url)
        _open(page, base_url)
        for box in (_assumptions(page), _breakdown(page)):
            box.locator("summary").focus()
            page.keyboard.press("Enter")
            assert box.evaluate("e => e.open")
            page.keyboard.press("Enter")
            assert not box.evaluate("e => e.open")
            box.locator("summary").focus()
            page.keyboard.press("Space")
            assert box.evaluate("e => e.open")
            page.keyboard.press("Space")
            assert not box.evaluate("e => e.open")

    def test_the_openers_stay_open_while_the_numbers_change(self, page, base_url):
        _source(base_url)
        _open(page, base_url)
        _assumptions(page).locator("summary").click()
        _breakdown(page).locator("summary").click()
        page.locator("[data-testid='fl-calc'] input[aria-label='Hourly rate']").fill("120")
        _settled_calc(page)
        page.locator("[data-testid='fl-calc'] input[aria-label='Hours per day']").fill("3")
        _settled_calc(page)
        assert _assumptions(page).evaluate("e => e.open")
        assert _breakdown(page).evaluate("e => e.open")
        # leaving the tab and coming back: the shut state of a fresh visit
        _app(page, "d.go('plan');")
        page.wait_for_url("**/#plan", timeout=3000)
        _app(page, "d.go('freelance');")
        page.wait_for_selector("[data-testid='calc-assumptions']", timeout=5000)
        assert not _assumptions(page).evaluate("e => e.open")


# Each assumption: opened, edited with the fold open, and what it changed.
ASSUMPTIONS = [
    # (what, how to edit it, state key, wanted state, the opener now says)
    ("hours", "Hours per day", "hours_per_day", "4", "4 h"),
    ("days", "Billable days", "billable_days", "180", "180 days"),
    ("salary", "Salary", "salary_annual", 20000, None),
    ("gestoria", "Gestoría", "gestoria_annual", 3000, None),
    ("other", "Other expenses", "other_expenses", 5000, None),
]


class TestEveryAssumptionIsStillThereOnceOpened:
    @pytest.mark.parametrize(
        "what,aria,key,want,says", ASSUMPTIONS, ids=[a[0] for a in ASSUMPTIONS]
    )
    def test_a_field_edits_through_the_fold(self, page, base_url, what, aria, key, want, says):
        _source(base_url)
        _open(page, base_url)
        was = _results(page)
        assert not page.locator(f"[data-testid='fl-calc'] input[aria-label='{aria}']").is_visible()
        _assumptions(page).locator("summary").click()
        box = page.locator(f"[data-testid='fl-calc'] input[aria-label='{aria}']")
        assert box.is_visible()
        box.fill(str(want))
        page.wait_for_function(
            f"() => Number(Alpine.$data(document.querySelector('main')).calc.{key}) === {want}",
            timeout=5000,
        )
        _settled_calc(page)
        page.wait_for_function(
            "(was) => document.querySelector('[data-testid=calc-net]').innerText.trim() !== was",
            arg=was[0],
            timeout=10000,
        )
        if says:
            assert says in _label(page)
        # shut again: the edit is kept, and the label is the live one
        _assumptions(page).locator("summary").click()
        assert not box.is_visible()
        assert _results(page)[0] != was[0]
        if says:
            assert says in _label(page)

    def test_currency_days_and_the_switches(self, page, base_url):
        _source(base_url)
        _open(page, base_url)
        _assumptions(page).locator("summary").click()
        calc = page.locator("[data-testid='fl-calc']")
        calc.locator(".seg-toggle[aria-label='Currency'] button", has_text="USD").click()
        assert "USD" in _label(page)
        calc.locator("input[aria-label='Exchange rate']").fill("1.25")
        page.wait_for_function(
            "() => Number(Alpine.$data(document.querySelector('main')).calc.fx_rate) === 1.25",
            timeout=5000,
        )
        _settled_calc(page)
        calc.locator(".seg-toggle[aria-label='Currency'] button", has_text="EUR").click()
        assert "EUR" in _label(page) and "USD" not in _label(page)
        _settled_calc(page)
        before = _results(page)[0]
        calc.locator(".seg-toggle[aria-label='Billable days'] button", has_text="calendar").click()
        _settled_calc(page)
        days = _app(page, "return d.calc.billable_days;")
        assert f"{days} days" in _label(page)
        for text, key in (
            ("Tarifa plana", "tarifa_plana"),
            ("Start-up reduction", "inicio_actividad"),
        ):
            switch = calc.locator(".calc-toggles label", has_text=text).locator("input")
            assert switch.is_visible()
            switch.check()
            page.wait_for_function(
                f"() => Alpine.$data(document.querySelector('main')).calc.{key} === true",
                timeout=5000,
            )
            _settled_calc(page)
        page.wait_for_function(
            "(was) => document.querySelector('[data-testid=calc-net]').innerText.trim() !== was",
            arg=before,
            timeout=10000,
        )

    def test_a_value_typed_after_the_fold_is_saved_as_before(self, page, base_url):
        """Opened, typed, shut, Start from this year, opened again: the tax inputs that Start brings
        back replace the typed one, and a typed one is kept while nothing starts over."""
        _source(base_url)
        httpx.put(
            f"{base_url}/api/freelance/tax-years/{YEAR}",
            json={"year": YEAR, "salary_annual": 55000, "gestoria_annual": 600},
        ).raise_for_status()
        _open(page, base_url)
        assert _app(page, "return d.calc.salary_annual;") == 55000
        _assumptions(page).locator("summary").click()
        salary = page.locator("[data-testid='fl-calc'] input[aria-label='Salary']")
        assert salary.input_value() == "55,000"
        salary.fill("12345")
        page.wait_for_function(
            "() => Alpine.$data(document.querySelector('main')).calc.salary_annual === 12345",
            timeout=5000,
        )
        _assumptions(page).locator("summary").click()
        assert _app(page, "return d.calc.salary_annual;") == 12345
        # nothing was written to the server by typing: the tax year still holds 55,000
        assert (
            httpx.get(f"{base_url}/api/freelance/tax-years/{YEAR}").json()["salary_annual"] == 55000
        )


class TestStartFromThisYearWithTheFoldShut:
    def test_it_resets_the_assumptions_and_the_label_and_leaves_the_fold_shut(self, page, base_url):
        src = _source(base_url, "Local", 75)
        # 2 h on one day this year: the year's own way is 2 hours a day at 75 an hour
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)
        httpx.put(
            f"{base_url}/api/freelance/tax-years/{YEAR}",
            json={"year": YEAR, "salary_annual": 55000},
        ).raise_for_status()
        _open(page, base_url)
        assert _label(page) == "Assumptions · EUR · 220 days · 2 h"
        _assumptions(page).locator("summary").click()
        calc = page.locator("[data-testid='fl-calc']")
        calc.locator("input[aria-label='Hours per day']").fill("5")
        calc.locator("input[aria-label='Salary']").fill("1")
        page.wait_for_function(
            "() => Alpine.$data(document.querySelector('main')).calc.salary_annual === 1",
            timeout=5000,
        )
        _assumptions(page).locator("summary").click()
        calc.locator("input[aria-label='Hourly rate']").fill("10")
        _settled_calc(page)
        assert "5 h" in _label(page)
        # now, with the fold shut
        assert not _assumptions(page).evaluate("e => e.open")
        page.get_by_role("button", name="Start from this year").click()
        page.wait_for_function(
            """() => { const c = Alpine.$data(document.querySelector('main')).calc;
                       return c.hourly === 75 && c.hours_per_day === 2
                         && c.salary_annual === 55000; }""",
            timeout=5000,
        )
        _settled_calc(page)
        assert _label(page) == "Assumptions · EUR · 220 days · 2 h"
        assert not _assumptions(page).evaluate("e => e.open")
        assert calc.locator("input[aria-label='Hourly rate']").input_value() == "75"


class TestADecimalCommaReadsAndWritesRight:
    @pytest.mark.usefixtures("es_numbers")
    def test_the_label_the_results_and_the_money_fields(self, page, base_url):
        _source(base_url)
        _open(page, base_url)
        assert _label(page) == "Assumptions · EUR · 220 days · 8 h"
        _anchor_inputs(page)
        _wait_results(page, ES_ANCHOR_COMMA)
        _assumptions(page).locator("summary").click()
        calc = page.locator("[data-testid='fl-calc']")
        calc.locator("input[aria-label='Hours per day']").fill("2.25")
        assert _label(page) == "Assumptions · EUR · 220 days · 2,25 h"
        gest = calc.locator("input[aria-label='Gestoría']")
        gest.fill("2.000,75")  # read in the chosen format: two thousand and 75 cents
        page.wait_for_function(
            "() => Alpine.$data(document.querySelector('main')).calc.gestoria_annual === 2000.75",
            timeout=5000,
        )
        gest.blur()
        assert gest.input_value() == "2.000,75"  # and written back the same way
        other = calc.locator("input[aria-label='Other expenses']")
        other.fill("1234,5")
        page.wait_for_function(
            "() => Alpine.$data(document.querySelector('main')).calc.other_expenses === 1234.5",
            timeout=5000,
        )
        _settled_calc(page)
        _assumptions(page).locator("summary").click()
        net = page.locator("[data-testid='calc-net']").inner_text()
        assert re.fullmatch(r"€[\d.]+,\d{2}", net) and "," in net, net  # one style, the Spanish one


class TestTheSimpleModeToo:
    def test_three_results_the_opener_and_the_set_aside_field(self, page, base_url):
        _source(base_url)
        _country(base_url, "DE")
        _open(page, base_url)
        assert _label(page) == "Assumptions · EUR · 220 days · 8 h"
        calc = page.locator("[data-testid='fl-calc']")
        assert calc.locator("input[aria-label='Set aside']").count() == 1
        assert not calc.locator("input[aria-label='Set aside']").is_visible()
        assert calc.locator("input[aria-label='Gestoría']").count() == 0
        _anchor_inputs(page)
        _wait_results(page, SIMPLE_ANCHOR)
        _assumptions(page).locator("summary").click()
        aside = calc.locator("input[aria-label='Set aside']")
        assert aside.is_visible()
        aside.fill("20")
        page.wait_for_function(
            "() => Alpine.$data(document.querySelector('main')).calc.set_aside_pct === 20",
            timeout=5000,
        )
        _settled_calc(page)
        _wait_results(page, ("€35,200.00", "€2,933.33", "€80.00/h"))
        _breakdown(page).locator("summary").click()
        text = _breakdown(page).inner_text()
        assert "Set aside · 20%" in text and "RETA" not in text and "IRPF" not in text
        assert "check with an adviser" not in page.locator(".calc-out").inner_text()


# ── F1 · the hero ─────────────────────────────────────────────────────────────


def _paid_fixture(base_url: str) -> int:
    with httpx.Client(base_url=base_url) as c:
        acc = c.post("/api/freelance/accounts", json={"name": "Bank EUR", "currency": "EUR"}).json()
    src = _source(base_url, "Local", 60)
    monday = TODAY - datetime.timedelta(days=TODAY.weekday() + 7)
    _block(base_url, date=(monday + datetime.timedelta(days=2)).isoformat(), source_id=src, hours=2)
    # this week's block has no payout yet: that part is "estimated"
    _block(base_url, date=TODAY.isoformat(), source_id=src, hours=1)
    r = httpx.post(
        f"{base_url}/api/freelance/payouts",
        json={
            "source_id": src,
            "week_start": monday.isoformat(),
            "legs": [{"account_id": acc["id"], "amount": 100}],
        },
    )
    assert r.status_code == 201, r.text
    return src


class TestTheHero:
    def test_one_legend_and_no_line_of_hours_rates_and_blocks(self, page, base_url):
        _paid_fixture(base_url)
        _open(page, base_url)
        hero = page.locator(".fl-hero")
        # the legend under the number stays, the second one under the chart is gone
        split = hero.locator("[data-testid='fl-split']")
        assert "paid out" in split.inner_text() and "estimated" in split.inner_text()
        assert page.locator(".fl-legend").count() == 0
        text = " ".join(hero.inner_text().split())
        assert text.count("paid out") == 1 and text.count("estimated") == 1
        # no hours, no gross rate, no net rate, no count of blocks
        assert page.locator(".fl-hero .hero-cap").count() == 0
        assert not re.search(r"\bblocks?\b", text), text
        assert "gross" not in text.replace("set aside", "")
        assert not re.search(r"/h", text), text

    def test_without_a_payout_there_is_no_legend_at_all(self, page, base_url):
        src = _source(base_url, "Local", 60)
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)
        _open(page, base_url)
        assert page.locator(".fl-legend").count() == 0
        assert page.locator("[data-testid='fl-split']").count() == 0
        assert page.locator(".fl-hero .hero-cap").count() == 0
        page.wait_for_function(
            "() => document.querySelector('[data-testid=fl-gross]').innerText === '€120.00'",
            timeout=5000,
        )

    def test_a_block_without_a_rate_still_says_so(self, page, base_url):
        """The one warning of that line is a warning, and stays."""
        src = _source(base_url, "Local", 60)
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)

        def answer(route):
            body = route.fetch().json()
            body["total"]["missing_fx"] = 2
            route.fulfill(json=body)

        page.route("**/api/freelance/summary*", answer)
        _open(page, base_url)
        cap = page.locator(".fl-hero .hero-cap")
        cap.wait_for(timeout=5000)
        assert " ".join(cap.inner_text().split()) == "2 without an exchange rate"

    def test_the_hero_is_one_column_of_text_on_a_phone(self, browser, base_url):
        _paid_fixture(base_url)
        ctx = browser.new_context(viewport={"width": 375, "height": 812})
        page = ctx.new_page()
        try:
            _open(page, base_url)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.locator(".fl-legend").count() == 0
        finally:
            ctx.close()


# ── F2 · the year card ────────────────────────────────────────────────────────


def _tile_names(page) -> list[str]:
    return [
        t.split("·")[0].split("\n")[0].strip()
        for t in page.locator(".fl-tile > span").all_inner_texts()
    ]


class TestTheYearCard:
    def test_spain_loses_gross_and_keeps_of_each_euro(self, page, base_url):
        src = _source(base_url, "Local", 60)
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)
        _open(page, base_url)
        names = _tile_names(page)
        assert names == ["Expenses", "RETA", "IRPF", "Refund", "Net", "Net per hour"], names
        card = page.locator("[data-testid='fl-projection']").inner_text()
        assert "Keeps of each" not in card and "Gross" not in card
        # the total and the bar still say it
        assert page.locator("[data-testid='fl-gross']").inner_text() == "€120.00"
        assert page.locator("[data-testid='fl-projection'] .fl-fall .calc-seg").count() >= 2

    def test_the_simple_mode_too(self, page, base_url):
        src = _source(base_url, "Local", 60)
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)
        _country(base_url, "DE")
        _open(page, base_url)
        names = _tile_names(page)
        assert names == ["Expenses", "Set aside", "Net", "Net per hour"], names
        assert "Keeps of each" not in page.locator("[data-testid='fl-projection']").inner_text()
        assert page.locator(".fl-tiles--simple .fl-tile").count() == 4

    def test_the_tiles_fit_on_a_phone(self, browser, base_url):
        src = _source(base_url, "Local", 60)
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)
        ctx = browser.new_context(viewport={"width": 375, "height": 812})
        page = ctx.new_page()
        try:
            _open(page, base_url)
            got = page.evaluate(
                """() => ({ sideways: document.documentElement.scrollWidth - innerWidth,
                  clipped: [...document.querySelectorAll('.fl-tile')]
                    .filter(e => e.scrollWidth > e.clientWidth + 1).length })"""
            )
            assert got["sideways"] <= 0 and got["clipped"] == 0, got
        finally:
            ctx.close()


# ── F3 · Modelo 130 ───────────────────────────────────────────────────────────

QUARTER_DATES = {1: f"{PAST}-02-05", 2: f"{PAST}-05-06", 3: f"{PAST}-08-05", 4: f"{PAST}-11-05"}


def _quarters_with_money(base_url: str, *quarters: int) -> None:
    src = _source(base_url, "Local", 60)
    for q in quarters:
        _block(base_url, date=QUARTER_DATES[q], source_id=src, hours=3)


def _rail(page) -> list[str]:
    """What the rail says, left to right: "Q3" for a card, the chip's own text for the chip."""
    return page.evaluate(
        """() => [...document.querySelectorAll('[data-testid=fl-quarters] > li')].map(li =>
             li.classList.contains('fl-q-none') ? li.innerText.trim().replace(/\\s+/g, ' ')
                                                : li.querySelector('.fl-q-head b').innerText)"""
    )


class TestModelo130:
    def test_no_empty_quarter_no_chip(self, page, base_url):
        _quarters_with_money(base_url, 1, 2, 3, 4)
        _open(page, base_url, PAST)
        assert _rail(page) == ["Q1", "Q2", "Q3", "Q4"]
        assert page.locator(".fl-q-none").count() == 0

    def test_the_first_two_empty_are_one_chip(self, page, base_url):
        _quarters_with_money(base_url, 3, 4)
        _open(page, base_url, PAST)
        assert _rail(page) == ["Q1 · Q2 nothing", "Q3", "Q4"]

    def test_an_empty_quarter_between_two_with_money(self, page, base_url):
        _quarters_with_money(base_url, 1, 3, 4)
        _open(page, base_url, PAST)
        assert _rail(page) == ["Q1", "Q2 nothing", "Q3", "Q4"]

    def test_two_apart_are_still_one_chip(self, page, base_url):
        _quarters_with_money(base_url, 1, 3)
        _open(page, base_url, PAST)
        assert _rail(page) == ["Q1", "Q2 · Q4 nothing", "Q3"]
        assert page.locator(".fl-q-none").count() == 1

    def test_all_four_empty(self, page, base_url):
        _source(base_url)
        _open(page, base_url, PAST)
        assert _rail(page) == ["Q1 · Q2 · Q3 · Q4 nothing"]
        assert page.locator(".fl-q").count() == 0
        # the page is whole: the "?" is there, the foot of the 130 is not
        assert page.locator("[data-testid='fl-130-help']").is_visible()

    def test_the_cards_keep_what_they_said(self, page, base_url):
        _quarters_with_money(base_url, 3, 4)
        _open(page, base_url, PAST)
        card = page.locator(".fl-q", has_text="Q3")
        text = " ".join(card.inner_text().split())
        assert "filed" in text.lower() and "3h" in text and "€180.00" in text and "to pay" in text
        assert "by " in text  # the deadline
        # the fourth 130 falls in January of the next year
        assert "Jan 30, 2025" in " ".join(page.locator(".fl-q", has_text="Q4").inner_text().split())

    def test_both_sentences_are_gone_and_the_rule_is_a_question_mark(self, page, base_url):
        _quarters_with_money(base_url, 1, 2, 3, 4)
        _open(page, base_url, PAST)
        body = page.locator("section[aria-label='Freelance']").inner_text()
        assert "of the net yield since" not in body
        assert "through the 130" not in body and "in the Renta" not in body
        help_ = page.locator("[data-testid='fl-130-help']")
        assert help_.inner_text().strip() == "?"
        tip = help_.get_attribute("data-tip")
        assert "\n" not in tip and len(tip) <= 90, tip
        assert "20 %" in tip and "earlier quarters" in tip
        assert help_.get_attribute("title") == tip
        assert help_.get_attribute("aria-label")
        # it opens by a click and closes by Escape, like the "?" of the Year page
        help_.click()
        assert "open" in help_.get_attribute("class")
        page.keyboard.press("Escape")
        assert "open" not in help_.get_attribute("class")

    def test_the_simple_mode_has_no_rail_no_chip_no_question_mark(self, page, base_url):
        _quarters_with_money(base_url, 3)
        _country(base_url, "DE")
        _open(page, base_url, PAST)
        assert page.locator("[data-testid='fl-quarters']").count() == 0
        assert page.locator(".fl-q-none").count() == 0
        assert page.locator("[data-testid='fl-130-help']").count() == 0
        assert page.locator("[data-testid='fl-aside'] .fl-aside-line").is_visible()

    def test_on_a_phone_the_chip_is_whole_and_nothing_scrolls_sideways(self, browser, base_url):
        _quarters_with_money(base_url, 3, 4)
        ctx = browser.new_context(viewport={"width": 375, "height": 812})
        page = ctx.new_page()
        try:
            _open(page, base_url, PAST)
            chip = page.locator(".fl-q-none")
            box = chip.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= 375, box
            lines = chip.evaluate(
                "e => e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight)"
            )
            assert lines <= 1.6, lines  # one line of text
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            cards = page.locator(".fl-q").evaluate_all(
                "els => els.map(e => e.getBoundingClientRect().right)"
            )
            assert all(r <= 375 for r in cards), cards
        finally:
            ctx.close()


# ── F5 · the adviser, once ────────────────────────────────────────────────────

ADVISER = "check with an adviser"


class TestTheAdviserIsSaidOnce:
    def _page_text(self, page) -> str:
        return page.locator("section[aria-label='Freelance']").inner_text()

    def test_spain_once_and_at_the_foot(self, page, base_url):
        src = _source(base_url, "Local", 60)
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)
        _open(page, base_url)
        assert self._page_text(page).count(ADVISER) == 1
        foot = page.locator("[data-testid='fl-foot']")
        assert ADVISER in foot.inner_text()
        assert re.search(r"\d{4} rules, ", foot.inner_text())
        # below the calculator, the last thing on the page
        calc_bottom = page.locator("[data-testid='fl-calc']").bounding_box()
        foot_box = foot.bounding_box()
        assert foot_box["y"] >= calc_bottom["y"] + calc_bottom["height"] - 1
        last = page.evaluate(
            """() => { const s = document.querySelector('section[aria-label=Freelance] > div');
                       return s.lastElementChild.getAttribute('data-testid'); }"""
        )
        assert last == "fl-foot"

    def test_it_does_not_come_back_with_the_openers_open_or_a_salary(self, page, base_url):
        src = _source(base_url, "Local", 60)
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)
        httpx.put(
            f"{base_url}/api/freelance/tax-years/{YEAR}",
            json={"year": YEAR, "salary_annual": 55000},
        ).raise_for_status()
        _open(page, base_url)
        _assumptions(page).locator("summary").click()
        _breakdown(page).locator("summary").click()
        assert self._page_text(page).count(ADVISER) == 1
        assert "taxed at the marginal rate" not in self._page_text(page)
        assert "How the IRPF is paid" not in self._page_text(page)

    def test_the_simple_mode_once_with_its_own_words(self, page, base_url):
        src = _source(base_url, "Local", 60)
        _block(base_url, date=f"{YEAR}-01-05", source_id=src, hours=2)
        _country(base_url, "DE")
        _open(page, base_url)
        _breakdown(page).locator("summary").click()
        text = self._page_text(page)
        assert text.count(ADVISER) == 1
        foot = page.locator("[data-testid='fl-foot']").inner_text()
        assert "a share of every payment set aside" in foot and ADVISER in foot
        assert "Net = gross" not in text

    def test_the_year_card_keeps_its_inputs_link_without_the_rules_line(self, page, base_url):
        _source(base_url, "Local", 60)
        _open(page, base_url)
        card = page.locator("[data-testid='fl-projection']")
        assert "default inputs" in card.inner_text()
        assert "rules," not in card.inner_text()
        card.get_by_role("link", name="set this year's").click()
        page.wait_for_url("**/#settings", timeout=3000)
        page.wait_for_selector("#settings-taxes", timeout=3000)

    def test_a_phone_reads_it_once_at_the_foot(self, browser, base_url):
        _source(base_url, "Local", 60)
        ctx = browser.new_context(viewport={"width": 375, "height": 812})
        page = ctx.new_page()
        try:
            _open(page, base_url)
            assert page.locator("section[aria-label='Freelance']").inner_text().count(ADVISER) == 1
            box = page.locator("[data-testid='fl-foot']").bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= 375
        finally:
            ctx.close()
