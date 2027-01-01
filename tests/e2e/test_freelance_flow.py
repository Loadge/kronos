# ruff: noqa: E501
"""E2E: the Freelance page, where what came in splits into tax, spending and what is yours.

Every action of the page, in every order that can go wrong: paying and taking it back, the form and
its refusals, a server that fails half-way, the year on its arrows, another country, a phone. It
runs against servers of its own whose clock is frozen, so what is due, late, running or carried
from last year is known: one in October (the third 130 is due, the fourth is running) and one in
January (last year's fourth 130 and return ride along). All the data is written through the API.

The figures are worked out by hand. The base is EUR 1,000 in the third quarter of 2026, with the
40 % that Spain holds until told otherwise (400): its 130 is 20 % of 1,000 less the 5 % that is hard
to justify (190), the return is the rest (210), and 600 are left.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import pace, settled, stays, wait_until
from .test_tasks_tape import api, serve

pytestmark = pytest.mark.e2e

NOW = "2026-10-10T10:00:00+02:00"  # a Saturday: Q3 is due until Oct 20, Q4 has begun
TODAY = "2026-10-10"
JANUARY = "2027-01-05T10:00:00+01:00"  # Q4 of 2026 is due until Feb 1, its return until Jun 30
DESKTOP = (1280, 900)
PHONE = (375, 812)

EXPENSES = "/api/freelance/expenses"
PAYMENTS = "/api/freelance/tax-payments"


@pytest.fixture(scope="module")
def flow_url():
    """A Kronos in October 2026."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    try:
        with serve(NOW, path) as url:
            yield url
    finally:
        Path(path).unlink(missing_ok=True)


@pytest.fixture(scope="module")
def january_url():
    """A Kronos on the fifth of January 2027."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    try:
        with serve(JANUARY, path) as url:
            yield url
    finally:
        Path(path).unlink(missing_ok=True)


def wipe_flow(url: str) -> None:
    with httpx.Client(base_url=url, timeout=30) as c:
        c.delete("/api/data").raise_for_status()
        for what in ("sources", "accounts"):
            for row in c.get(f"/api/freelance/{what}").json():
                c.delete(f"/api/freelance/{what}/{row['id']}")
        for t in c.get("/api/freelance/tax-years").json():
            c.delete(f"/api/freelance/tax-years/{t['year']}")
        c.put("/api/config", json={"country": "ES", "number_format": "en-US"}).raise_for_status()


@pytest.fixture
def url(flow_url):
    wipe_flow(flow_url)
    yield flow_url
    wipe_flow(flow_url)


@pytest.fixture
def jan(january_url):
    wipe_flow(january_url)
    yield january_url
    wipe_flow(january_url)


# The browser's day, and nothing else: page.clock also puts its own timers in, which run two
# timeouts of 0 in another order than the browser does, and the focus that the app gives to
# something it has just shown is lost.
DAY_ONLY = """(() => {
  const Real = Date, at = Real.parse('%s');
  window.Date = class extends Real {
    constructor(...a) { if (a.length) super(...a); else super(at); }
    static now() { return at; }
  };
})()"""


@pytest.fixture
def make_page(browser):
    """A page on the Freelance tab of a server, with the browser's clock where the server's is. A
    script error or an Alpine expression that failed is a failure of the test that met it."""
    contexts, faults = [], []

    def make(
        url: str, size=DESKTOP, *, now=NOW, year: int | None = None, reduced=False, touch=False
    ):
        context = browser.new_context(
            viewport={"width": size[0], "height": size[1]},
            locale="en-GB",
            timezone_id="Europe/Madrid",
            color_scheme="dark",
            reduced_motion="reduce" if reduced else "no-preference",
            has_touch=touch,
            is_mobile=touch,
        )
        contexts.append(context)
        page = context.new_page()
        page.on("pageerror", lambda e: faults.append(str(e)))
        page.on("console", lambda m: faults.append(m.text) if "Alpine" in m.text else None)
        page.add_init_script(DAY_ONLY % now)
        page.goto(f"{url}/#freelance")
        page.get_by_test_id("fw").wait_for(timeout=10000)
        if year is not None:
            go_to_year(page, year)
        return page

    yield make
    for context in contexts:
        context.close()
    assert not faults, faults


# ── the data ──────────────────────────────────────────────────────────────────


def a_source(url: str, name="Northwind", rate=100) -> int:
    body = {"name": name, "hourly_rate": rate, "currency": "EUR"}
    return api(url, "POST", "/api/freelance/sources", body)["id"]


def earn(url: str, *days: str, source: int | None = None, hours: float = 10) -> int:
    """`hours` of the source (made when there is none) on each day: EUR 1,000 a day as it comes."""
    if source is None:
        have = api(url, "GET", "/api/freelance/sources")
        source = have[0]["id"] if have else a_source(url)
    for day in days:
        api(
            url,
            "POST",
            "/api/freelance/blocks",
            {"date": day, "source_id": source, "hours": hours},
        )
    return source


def pay_out(url: str, source: int, monday: str, amount: float) -> None:
    have = api(url, "GET", "/api/freelance/accounts")
    bank = have or [
        api(url, "POST", "/api/freelance/accounts", {"name": "Bank", "currency": "EUR"})
    ]
    legs = [{"account_id": bank[0]["id"], "amount": amount}]
    body = {"source_id": source, "week_start": monday, "legs": legs}
    api(url, "POST", "/api/freelance/payouts", body)


def tax_year(url: str, year: int = 2026, **values) -> None:
    api(url, "PUT", f"/api/freelance/tax-years/{year}", {"year": year, **values})


def spend(url: str, day: str, amount: float, category="software", what="Editor", **more) -> int:
    body = {"date": day, "category": category, "what": what, "amount": amount, **more}
    return api(url, "POST", EXPENSES, body)["id"]


def pay_tax(url: str, period: str, amount: float, day: str, year: int = 2026) -> None:
    api(url, "PUT", f"{PAYMENTS}/{year}/{period}", {"paid_on": day, "amount": amount})


def expenses(url: str) -> list[dict]:
    return api(url, "GET", EXPENSES)


def payments(url: str) -> list[dict]:
    return api(url, "GET", PAYMENTS)


def flow(url: str, year: int = 2026) -> dict:
    return api(url, "GET", f"/api/freelance/summary?year={year}")["flow"]


@pytest.fixture
def flow_full(flow_url):
    """A year with one of each: a 130 paid, one late, one due, one running, the return; an expense
    paid, two to pay, one of them of last year; RETA without its start date; two weeks not paid out."""
    wipe_flow(flow_url)
    earn(flow_url, "2025-11-04", "2026-02-10", "2026-05-12", "2026-08-04", "2026-10-06")
    pay_tax(flow_url, "Q1", 190, "2026-04-10")
    spend(flow_url, "2025-12-20", 60, "gestoria", "December")
    spend(flow_url, "2026-09-20", 219.5, "equipment", "Monitor of the desk at home")
    spend(flow_url, "2026-09-02", 1234.56, paid_on="2026-09-02")
    yield flow_url
    wipe_flow(flow_url)


# ── the page ──────────────────────────────────────────────────────────────────


def row(page, key: str):
    return page.locator(f'.fw [data-fw="{key}"]')


def total(page, mouth: str):
    """The figure of a mouth (`in`, `tax`, `spent`, `yours`), as a screen reader gets it."""
    return page.locator(f"[data-testid=fw-{mouth}] .odo-sr")


def pay(page, key: str) -> None:
    row(page, key).get_by_role("button", name=re.compile("^Mark paid")).click()


def form(page):
    return page.locator(".fw-form")


def field(page, name: str):
    return page.locator(f".fw-form [name={name}]")


def error(page):
    return page.locator(".fw-form .fw-err")


def save(page) -> None:
    """The form's button, from the middle of the window: at its foot there is another story on a phone
    (test_a_press_on_add_at_the_foot_of_the_screen_is_not_lost)."""
    button = page.locator(".fw-form button[type=submit]")
    button.evaluate("e => e.scrollIntoView({ block: 'center', behavior: 'instant' })")
    button.click()


def said(page, text: str) -> None:
    expect(page.locator(".save-ribbon.ribbon-show .ribbon-msg")).to_have_text(text)


def undo(page) -> None:
    page.locator(".save-ribbon.ribbon-show .ribbon-action", has_text="Undo").click()


def fill_of(locator) -> float:
    """How far a medallion is filled, 0 (to pay) to 1 (paid)."""
    return float(locator.evaluate("e => getComputedStyle(e).getPropertyValue('--fill')"))


def go_to_year(page, year: int) -> None:
    """With the head's own arrows."""
    shown = int(page.locator(".year-step-v").inner_text())
    name = "Next year" if year > shown else "Previous year"
    for _ in range(abs(year - shown)):
        page.get_by_role("button", name=name).click()
    expect(page.get_by_test_id("fw")).to_have_attribute("data-year", str(year))


def add_form(page, *, amount: str, what: str = "", category: str | None = None, **values) -> None:
    """The form of a new expense, filled in; not sent."""
    page.get_by_role("button", name="+ Add expense").click()
    form(page).wait_for()
    if category:
        page.locator(".fw-cats").get_by_role("radio", name=category).click()
    field(page, "what").fill(what)
    field(page, "amount").fill(amount)
    if "date" in values:
        field(page, "date").fill(values["date"])


def open_group(page, category: str) -> None:
    head = row(page, f"{'tax' if category == 'reta' else 'spent'}:{category}").locator(".fw-gh")
    if head.get_attribute("aria-expanded") != "true":
        head.click()
    expect(head).to_have_attribute("aria-expanded", "true")


def open_expense(page, key: str, category: str) -> None:
    """The form of an expense already paid: its group, then its line."""
    open_group(page, category)
    page.locator(f'.fw-line[data-fw="{key}"]').click()
    form(page).wait_for()


# ── paid, and not paid ────────────────────────────────────────────────────────


class TestPaying:
    def test_an_expected_cuota_becomes_a_saved_paid_expense_and_the_total_stays(
        self, url, make_page
    ):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-07-01", tarifa_plana=True)
        page = make_page(url)
        # four cuotas of the tarifa plana, July to October, 88.56 each
        # on top of the 400 that are held of 1,000: the RETA is tax, not spending
        expect(total(page, "tax")).to_have_text("€754.24")
        expect(total(page, "spent")).to_have_text("€0.00")
        rows = page.locator("#fw-tax [data-fw^='exp:reta'] .fw-t > span")
        expect(rows).to_have_text(
            ["RETA, July", "RETA, August", "RETA, September", "RETA, October"]
        )
        # what has passed says its day; what has not, by when
        expect(row(page, "exp:reta-2026-09-30").locator("small")).to_have_text("Sep 30")
        expect(row(page, "exp:reta-2026-10-31").locator("small")).to_have_text("by Oct 31")
        assert expenses(url) == []
        pay(page, "exp:reta-2026-07-31")
        said(page, "RETA, July paid")
        expect(row(page, "exp:reta-2026-07-31")).to_have_count(0)
        expect(rows).to_have_count(3)
        expect(row(page, "tax:reta").locator(".metric").first).to_have_text("€88.56")
        assert fill_of(row(page, "tax:reta").locator(".medal").first) == 1
        expect(total(page, "tax")).to_have_text("€754.24")
        expect(total(page, "yours")).to_have_text("€245.76")
        (saved,) = expenses(url)
        # it was charged on its own day, which is behind us
        assert (saved["category"], saved["date"], saved["paid_on"], saved["amount"]) == (
            "reta",
            "2026-07-31",
            "2026-07-31",
            88.56,
        )
        got = flow(url)["tax"]
        assert (got["total"], got["paid"]) == (754.24, 88.56)

    def test_a_cuota_of_this_month_is_paid_today_not_on_the_day_that_has_not_come(
        self, url, make_page
    ):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-07-01", tarifa_plana=True)
        page = make_page(url)
        pay(page, "exp:reta-2026-10-31")
        said(page, "RETA, October paid")
        (saved,) = expenses(url)
        assert (saved["date"], saved["paid_on"]) == ("2026-10-31", TODAY)

    def test_every_cuota_one_after_the_other(self, url, make_page):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-07-01", tarifa_plana=True)
        page = make_page(url)
        for n, day in enumerate(("2026-10-31", "2026-08-31", "2026-07-31", "2026-09-30"), 1):
            pay(page, f"exp:reta-{day}")
            expect(page.locator("#fw-tax [data-fw^='exp:reta'] .fw-pay")).to_have_count(4 - n)
            pace(page, 600)  # the next one may be on the same spot: sooner, it is a double tap
        expect(row(page, "tax:reta").locator(".metric").first).to_have_text("€354.24")
        expect(page.locator("[data-testid=fw-tax] .fw-left")).to_have_text("€400.00 to pay")
        assert [e["date"][5:7] for e in expenses(url)] == ["07", "08", "09", "10"]

    def test_a_saved_unpaid_expense_is_paid_the_day_it_is_marked(self, url, make_page):
        earn(url, "2026-08-04")
        monitor = spend(url, "2026-09-20", 219, "equipment", "Monitor")
        page = make_page(url)
        item = row(page, f"exp:{monitor}")
        expect(item).to_contain_text("Equipment, Monitor")
        expect(item).to_contain_text("Sep 20")
        assert fill_of(item.locator(".medal").first) == 0
        assert fill_of(page.locator("[data-testid=fw-spent] .medal")) == 0
        pay(page, f"exp:{monitor}")
        said(page, "Equipment, Monitor paid")
        # it left the rows to pay, and it is in its group
        expect(page.locator("#fw-spent .fw-pay[aria-label*=Monitor]")).to_have_count(0)
        open_group(page, "equipment")
        line = page.locator(f'.fw-line[data-fw="exp:{monitor}"]')
        expect(line).to_contain_text("Monitor")
        expect(line).to_contain_text("Oct 10")
        (saved,) = expenses(url)
        assert (saved["id"], saved["date"], saved["paid_on"]) == (monitor, "2026-09-20", TODAY)
        expect(total(page, "spent")).to_have_text("€219.00")

    def test_a_late_130_and_one_that_is_due(self, url, make_page):
        earn(url, "2026-02-10", "2026-08-04")  # the first quarter and the third
        page = make_page(url)
        late, due = row(page, "tax:2026-Q1"), row(page, "tax:2026-Q3")
        expect(late.locator(".fw-row")).to_have_class(re.compile(r"\bis-late\b"))
        expect(due.locator(".fw-row")).not_to_have_class(re.compile(r"\bis-late\b"))
        expect(late).to_contain_text("by Apr 20")
        expect(due).to_contain_text("by Oct 20")
        assert fill_of(late.locator(".medal")) == 0
        pay(page, "tax:2026-Q1")
        said(page, "Q1 · form 130 paid")
        expect(late).to_contain_text("paid Oct 10")
        expect(late.locator(".fw-pay")).to_have_count(0)
        assert payments(url) == [{"year": 2026, "period": "Q1", "paid_on": TODAY, "amount": 190.0}]
        # as it was worked out: the totals do not move, and the other one is still to pay
        expect(total(page, "tax")).to_have_text("€800.00")
        expect(page.locator("[data-testid=fw-tax] .fw-left")).to_have_text("€610.00 to pay")
        expect(due.locator(".fw-pay")).to_have_count(1)
        # the mouth is filled by what is paid of it: 190 of 800
        wait_until(
            page,
            lambda: abs(fill_of(page.locator("[data-testid=fw-tax] .medal")) - 190 / 800) < 0.001,
            "the medallion of Tax is not filled to 190 of 800",
        )

    @pytest.mark.parametrize("size", [DESKTOP, PHONE], ids=["1280", "375"])
    def test_tax_is_in_two_parts_to_pay_and_paid(self, url, make_page, size):
        """Miguel, 2027-01-01: one RETA at the top and another at the foot, and nothing said why."""
        earn(url, "2026-02-10", "2026-08-04")
        tax_year(url, start_date="2026-08-01", tarifa_plana=True)
        page = make_page(url, size)

        def parts():
            return page.locator("#fw-tax").evaluate(
                "e => [...e.children].filter(c => c.matches('.fw-eng, [data-fw]'))"
                ".map(c => c.dataset.fw || c.textContent)"
            )

        def shows(*want):
            wait_until(page, lambda: parts() == list(want), f"Tax is {parts()}, not {want}")

        aug, sep = "exp:reta-2026-08-31", "exp:reta-2026-09-30"
        oct_, q1, q3, year = "exp:reta-2026-10-31", "tax:2026-Q1", "tax:2026-Q3", "tax:2026-year"
        rest = [k for k in parts() if k.startswith("tax:") and k not in (q1, q3, year)]
        shows("To pay", aug, sep, oct_, q1, q3, *rest, year)  # nothing paid: no second heading
        pay(page, aug)
        said(page, "RETA, August paid")
        shows("To pay", sep, oct_, q1, q3, *rest, year, "Paid", "tax:reta")
        pace(page, 600)  # sooner, it is a double tap
        pay(page, q1)
        said(page, "Q1 · form 130 paid")
        shows("To pay", sep, oct_, q3, *rest, year, "Paid", q1, "tax:reta")
        expect(row(page, q1).locator(".medal-btn")).to_be_focused()  # it went down, and so did it
        # taken back, it goes up again
        row(page, q1).locator(".medal-btn").click()
        said(page, "Q1 · form 130 not paid")
        shows("To pay", sep, oct_, q1, q3, *rest, year, "Paid", "tax:reta")
        expect(row(page, q1).locator(".fw-pay")).to_be_focused()
        # left out is not paid: it stays in its part
        row(page, q1).locator(".fw-eye").click()
        shows("To pay", sep, oct_, q1, q3, *rest, year, "Paid", "tax:reta")

    @pytest.mark.parametrize("size", [DESKTOP, PHONE], ids=["1280", "375"])
    def test_a_form_closed_after_its_row_changed_parts_gives_the_focus_to_the_row(
        self, url, make_page, size
    ):
        earn(url, "2026-02-10", "2026-08-04")
        pay_tax(url, "Q1", 190, "2026-04-10")
        page = make_page(url, size)
        q1 = row(page, "tax:2026-Q1")
        q1.locator("button.fw-t").click()
        expect(form(page)).to_be_visible()
        q1.locator(".medal-btn").first.click()
        said(page, "Q1 · form 130 not paid")
        form(page).get_by_role("button", name="Cancel").click()
        expect(form(page)).to_have_count(0)
        expect(q1.locator("button.fw-t")).to_be_focused()

    def test_the_reta_without_a_start_date_is_to_pay(self, url, make_page):
        earn(url, "2026-08-04")
        pay_tax(url, "Q3", 190, "2026-10-05")
        page = make_page(url)
        ask = page.get_by_test_id("fw-ask-start")
        expect(ask).to_be_visible()
        assert (
            ask.evaluate(
                "e => { let p = e; while ((p = p.previousElementSibling))"
                " if (p.matches('.fw-eng')) return p.textContent; return null; }"
            )
            == "To pay"
        )

    def test_the_parts_of_a_year_that_has_something_carried(self, url, make_page):
        earn(url, "2025-11-04", "2026-02-10", "2026-08-04")
        pay_tax(url, "Q1", 190, "2026-04-10")
        page = make_page(url)
        expect(page.locator("#fw-tax .fw-eng")).to_have_text(["From 2025", "2026", "Paid"])

    def test_a_year_that_is_all_paid_has_only_the_second_part(self, url, make_page):
        earn(url, "2025-11-04")
        pay_tax(url, "Q4", 190, "2026-01-20", year=2025)
        pay_tax(url, "year", 210, "2026-06-20", year=2025)
        # with no start date the RETA would ask for it, under "To pay"
        tax_year(url, year=2025, start_date="2026-08-01")
        page = make_page(url)
        go_to_year(page, 2025)
        expect(row(page, "tax:2025-Q4")).to_contain_text("paid Jan 20, 2026")
        expect(page.locator("#fw-tax .fw-eng")).to_have_text(["Paid"])

    def test_a_130_of_last_year_is_carried_and_counts_in_no_total_of_this_one(self, url, make_page):
        earn(url, "2025-11-04", "2026-08-04")
        page = make_page(url)
        tax = page.locator("#fw-tax")
        expect(tax.locator(".fw-eng")).to_have_text(["From 2025", "2026"])
        expect(row(page, "tax:2025-Q4")).to_contain_text("by Jan 30")
        expect(row(page, "tax:2025-year")).to_contain_text("Renta 2025")
        expect(total(page, "tax")).to_have_text("€400.00")
        pay(page, "tax:2025-Q4")
        said(page, "Q4 · form 130 paid")
        expect(row(page, "tax:2025-Q4")).to_have_count(0)  # paid: it is last year's again
        expect(
            page.get_by_test_id("fw-in")
        ).to_be_focused()  # its row has gone: the focus is not lost
        expect(total(page, "tax")).to_have_text("€400.00")
        pace(page, 600)  # it is where the first one was: sooner, it is a double tap
        pay(page, "tax:2025-year")
        said(page, "Renta 2025 paid")
        expect(tax.locator(".fw-eng")).to_have_text(["To pay"])
        assert [(p["year"], p["period"], p["amount"]) for p in payments(url)] == [
            (2025, "Q4", 190.0),
            (2025, "year", 210.0),
        ]
        go_to_year(page, 2025)
        expect(row(page, "tax:2025-Q4")).to_contain_text("paid Oct 10, 2026")

    def test_an_expense_carried_from_last_year(self, url, make_page):
        earn(url, "2026-08-04")
        old = spend(url, "2025-12-20", 60, "gestoria", "December")
        page = make_page(url)
        expect(page.locator("#fw-spent .fw-eng").first).to_have_text("From 2025")
        expect(row(page, f"exp:{old}")).to_contain_text("Gestoría, December")
        expect(row(page, f"exp:{old}")).to_contain_text("Dec 20, 2025")
        expect(total(page, "spent")).to_have_text("€0.00")
        pay(page, f"exp:{old}")
        said(page, "Gestoría, December paid")
        expect(row(page, f"exp:{old}")).to_have_count(0)
        expect(total(page, "spent")).to_have_text("€0.00")
        assert expenses(url)[0]["paid_on"] == TODAY

    def test_a_quarter_that_is_running_cannot_be_paid_and_says_when_it_falls(self, url, make_page):
        earn(url, "2026-10-05")
        page = make_page(url)
        for key, by in (("tax:2026-Q4", "by Feb 1, 2027"), ("tax:2026-year", "by Jun 30, 2027")):
            item = row(page, key)
            expect(item).to_contain_text(by)
            expect(item.locator(".fw-pay")).to_have_count(0)
            expect(item.locator("button.fw-t")).to_have_count(0)  # nothing to edit either
            expect(item.locator(".medal-btn")).to_be_disabled()
            item.locator(".medal-btn").click(force=True)
            item.locator(".fw-t").click()
        stays(page, 200, "a press on a quarter that is running does nothing")
        expect(form(page)).to_have_count(0)
        assert payments(url) == []

    def test_a_filled_medallion_turns_it_back_to_not_paid(self, url, make_page):
        earn(url, "2026-08-04")
        pay_tax(url, "Q3", 190, "2026-10-05")
        page = make_page(url)
        item = row(page, "tax:2026-Q3")
        expect(item).to_contain_text("paid Oct 5")
        assert fill_of(item.locator(".medal")) == 1
        item.get_by_role("button", name="Mark as not paid: Q3 · form 130").click()
        said(page, "Q3 · form 130 not paid")
        expect(item).to_contain_text("by Oct 20")
        expect(item.locator(".fw-pay")).to_be_focused()
        wait_until(page, lambda: fill_of(item.locator(".medal")) == 0, "it is still filled")
        assert payments(url) == []
        expect(total(page, "tax")).to_have_text("€400.00")
        # and forward again, from the keyboard this time: the focus is on the button
        page.keyboard.press("Enter")
        expect(item).to_contain_text("paid Oct 10")
        expect(item.locator(".medal-btn")).to_be_focused()

    def test_the_real_amount_and_day_of_a_130_and_the_return_gives_the_difference(
        self, url, make_page
    ):
        earn(url, "2026-08-04")
        page = make_page(url)
        expect(row(page, "tax:2026-year").locator(".metric")).to_have_text("€210.00")
        row(page, "tax:2026-Q3").locator(".fw-t").click()
        expect(field(page, "amount")).to_be_focused()
        assert field(page, "amount").input_value() == "190"
        field(page, "amount").fill("205.5")
        field(page, "paid_on").fill("2026-10-06")
        save(page)
        said(page, "Q3 · form 130 saved")
        expect(form(page)).to_have_count(0)
        expect(row(page, "tax:2026-Q3")).to_contain_text("paid Oct 6")
        expect(row(page, "tax:2026-Q3").locator(".metric")).to_have_text("€205.50")
        expect(row(page, "tax:2026-year").locator(".metric")).to_have_text("€194.50")
        expect(total(page, "tax")).to_have_text("€400.00")
        expect(total(page, "yours")).to_have_text("€600.00")
        assert payments(url) == [
            {"year": 2026, "period": "Q3", "paid_on": "2026-10-06", "amount": 205.5}
        ]
        # changed again once paid: the same row, not a second one
        row(page, "tax:2026-Q3").locator(".fw-t").click()
        assert field(page, "paid_on").input_value() == "2026-10-06"
        field(page, "amount").fill("180")
        save(page)
        expect(row(page, "tax:2026-year").locator(".metric")).to_have_text("€220.00")
        assert [p["amount"] for p in payments(url)] == [180.0]

    def test_a_130_above_everything_held_takes_the_rest_from_what_is_yours(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        row(page, "tax:2026-Q3").locator(".fw-t").click()
        field(page, "amount").fill("450")
        field(page, "paid_on").fill(TODAY)
        save(page)
        expect(total(page, "tax")).to_have_text("€450.00")
        expect(total(page, "yours")).to_have_text("€550.00")
        expect(row(page, "tax:2026-year")).to_have_count(0)  # nothing left for the return

    @pytest.mark.parametrize(
        "amount,day,says,focus",
        [
            ("", TODAY, "Type the amount", "amount"),
            ("ninety", TODAY, "Type the amount", "amount"),
            ("190", "", "Pick the day", "paid_on"),
            ("190", "2026-09-15", "Q3 2026 ends on 2026-09-30: it is paid after that day", None),
            ("190", "2026-11-20", "paid_on 2026-11-20 has not come yet", None),
            ("-5", TODAY, "a 130 is never negative", None),
        ],
        ids=["empty", "words", "no-day", "before-it-ends", "ahead", "negative"],
    )
    def test_a_payment_that_cannot_be_says_why_in_its_form(
        self, url, make_page, amount, day, says, focus
    ):
        earn(url, "2026-08-04")
        page = make_page(url)
        row(page, "tax:2026-Q3").locator(".fw-t").click()
        field(page, "amount").fill(amount)
        field(page, "paid_on").fill(day)
        save(page)
        expect(error(page)).to_have_text(says)
        if focus:
            expect(field(page, focus)).to_be_focused()
            expect(page.locator(".fw-form [aria-invalid=true]")).to_have_attribute("name", focus)
        assert field(page, "amount").input_value() == amount
        assert payments(url) == []

    def test_a_return_that_gave_money_back_is_negative(self, url, make_page):
        earn(url, "2025-11-04", "2026-08-04")
        page = make_page(url, year=2025)
        expect(total(page, "tax")).to_have_text("€400.00")
        row(page, "tax:2025-year").locator(".fw-t").click()
        field(page, "amount").fill("-40")
        field(page, "paid_on").fill("2026-07-01")
        save(page)
        said(page, "Renta 2025 saved")
        expect(form(page)).to_have_count(0)
        expect(row(page, "tax:2025-year").locator(".metric")).to_have_text("-€40.00")
        expect(total(page, "tax")).to_have_text("€150.00")  # 190 of the fourth 130, less 40
        expect(total(page, "yours")).to_have_text("€850.00")


class TestUndoFromTheToast:
    def test_a_paid_expense(self, url, make_page):
        earn(url, "2026-08-04")
        monitor = spend(url, "2026-09-20", 219, "equipment", "Monitor")
        page = make_page(url)
        pay(page, f"exp:{monitor}")
        said(page, "Equipment, Monitor paid")
        undo(page)
        expect(row(page, f"exp:{monitor}").locator(".fw-pay")).to_have_count(1)
        assert expenses(url)[0]["paid_on"] is None

    def test_a_paid_cuota_goes_back_to_expected(self, url, make_page):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-07-01", tarifa_plana=True)
        page = make_page(url)
        pay(page, "exp:reta-2026-08-31")
        said(page, "RETA, August paid")
        undo(page)
        expect(row(page, "exp:reta-2026-08-31").locator(".fw-pay")).to_have_count(1)
        assert expenses(url) == []
        expect(total(page, "tax")).to_have_text("€754.24")

    def test_a_paid_tax(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        pay(page, "tax:2026-Q3")
        said(page, "Q3 · form 130 paid")
        undo(page)
        expect(row(page, "tax:2026-Q3").locator(".fw-pay")).to_have_count(1)
        assert payments(url) == []

    def test_a_tax_turned_back(self, url, make_page):
        earn(url, "2026-08-04")
        pay_tax(url, "Q3", 187.25, "2026-10-05")
        page = make_page(url)
        row(page, "tax:2026-Q3").locator(".medal-btn").click()
        said(page, "Q3 · form 130 not paid")
        undo(page)
        # the real amount and the real day come back, not the estimate
        expect(row(page, "tax:2026-Q3")).to_contain_text("paid Oct 5")
        assert payments(url) == [
            {"year": 2026, "period": "Q3", "paid_on": "2026-10-05", "amount": 187.25}
        ]

    def test_an_added_expense(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Desk lamp", amount="49.95")
        save(page)
        said(page, "Expense added")
        expect(total(page, "spent")).to_have_text("€49.95")
        undo(page)
        expect(total(page, "spent")).to_have_text("€0.00")
        expect(page.locator(".fw-line")).to_have_count(0)
        assert expenses(url) == []

    def test_an_edited_expense(self, url, make_page):
        earn(url, "2026-08-04")
        lamp = spend(url, "2026-09-20", 49.95, "other", "Lamp", paid_on="2026-09-20")
        page = make_page(url)
        before = expenses(url)
        open_expense(page, f"exp:{lamp}", "other")
        field(page, "what").fill("Desk lamp")
        field(page, "amount").fill("55")
        save(page)
        said(page, "Expense saved")
        expect(total(page, "spent")).to_have_text("€55.00")
        undo(page)
        expect(total(page, "spent")).to_have_text("€49.95")
        assert expenses(url) == before

    def test_a_deleted_expense(self, url, make_page):
        earn(url, "2026-08-04")
        lamp = spend(url, "2026-09-20", 49.95, "other", "Lamp", paid_on="2026-09-20")
        page = make_page(url)
        before = expenses(url)
        open_expense(page, f"exp:{lamp}", "other")
        page.locator(".fw-del").click()
        said(page, "Expense deleted")
        expect(total(page, "spent")).to_have_text("€0.00")
        assert expenses(url) == []
        undo(page)
        expect(total(page, "spent")).to_have_text("€49.95")
        assert expenses(url) == before


class TestTwoQuickClicks:
    @pytest.mark.parametrize("what", ["cuota", "tax"])
    def test_a_double_click_on_mark_paid_writes_once(self, url, make_page, what):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-09-01", tarifa_plana=True)
        page = make_page(url)
        writes = []
        page.on(
            "request",
            lambda r: writes.append((r.method, r.url)) if r.method != "GET" else None,
        )
        key = "exp:reta-2026-09-30" if what == "cuota" else "tax:2026-Q3"
        button = row(page, key).locator(".fw-pay")
        button.dblclick()
        said(page, "RETA, September paid" if what == "cuota" else "Q3 · form 130 paid")
        expect(row(page, key).locator(".fw-pay")).to_have_count(0)
        assert len(writes) == 1, writes
        assert len(expenses(url)) + len(payments(url)) == 1
        # the other row, which is next to it, was not paid by the second click
        expect(page.locator("#fw-tax .fw-pay, #fw-spent .fw-pay")).to_have_count(2)

    @pytest.mark.parametrize("size", [DESKTOP, PHONE], ids=["1280", "375"])
    def test_a_persons_double_click_pays_one_cuota_not_the_next_one_too(self, url, make_page, size):
        """The two presses of a hand are some 300 ms apart, and by the second one the row may have
        gone and the next one be under the finger."""
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-07-01", tarifa_plana=True)
        page = make_page(
            url, size, touch=size == PHONE
        )  # a finger on the phone, a mouse at the desk
        settled(page)
        button = row(page, "exp:reta-2026-07-31").locator(".fw-pay")
        button.scroll_into_view_if_needed()
        box = button.bounding_box()
        at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        if size == PHONE:
            page.touchscreen.tap(*at)
            pace(page, 300)
            page.touchscreen.tap(*at)
        else:
            page.mouse.click(*at)
            pace(page, 300)
            page.mouse.click(*at, click_count=2)
        expect(row(page, "exp:reta-2026-07-31")).to_have_count(0)
        stays(page, 500, "the next cuota is not paid")
        assert [e["date"] for e in expenses(url)] == ["2026-07-31"]

    def test_the_second_click_while_the_first_is_still_on_its_way(self, url, make_page):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-09-01", tarifa_plana=True)
        page = make_page(url)
        held = []
        page.route(f"**{EXPENSES}", lambda r: held.append(r))
        button = row(page, "exp:reta-2026-09-30").locator(".fw-pay")
        button.click()
        wait_until(page, lambda: held, "the write was never sent")
        expect(button).to_be_disabled()
        button.click(force=True)
        # and past the disabled button, straight at its handler
        page.evaluate(
            "() => { const d = Alpine.$data(document.querySelector('main')); return d.fwPay(d.fwV.fees.find(e => e.date === '2026-09-30')); }"
        )
        stays(page, 200, "a second write is not sent")
        assert len(held) == 1
        held[0].continue_()
        said(page, "RETA, September paid")
        assert len(expenses(url)) == 1

    def test_another_row_pressed_meanwhile_is_paid_after_it(self, url, make_page):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-08-01", tarifa_plana=True)
        page = make_page(url)
        held, sent = [], []

        def first_waits(route):
            sent.append(route.request.post_data_json["date"])
            held.append(route) if len(sent) == 1 else route.continue_()

        page.route(f"**{EXPENSES}", first_waits)
        row(page, "exp:reta-2026-08-31").locator(".fw-pay").click()
        wait_until(page, lambda: held, "the first write was never sent")
        row(page, "exp:reta-2026-09-30").locator(".fw-pay").click()
        stays(page, 200, "the second goes out before the first is back")
        assert sent == ["2026-08-31"]
        held[0].continue_()
        said(page, "RETA, September paid")
        assert [e["date"] for e in expenses(url)] == ["2026-08-31", "2026-09-30"]

    def test_a_double_tap_on_a_carried_tax_pays_one(self, url, make_page):
        """Paid, a tax of last year leaves the list and the return comes up in its place."""
        earn(url, "2025-11-04", "2026-08-04")
        page = make_page(url, PHONE, touch=True)
        settled(page)
        button = row(page, "tax:2025-Q4").locator(".fw-pay")
        button.scroll_into_view_if_needed()
        box = button.bounding_box()
        at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.touchscreen.tap(*at)
        pace(page, 300)
        page.touchscreen.tap(*at)
        expect(row(page, "tax:2025-Q4")).to_have_count(0)
        stays(page, 500, "the return is paid by the second tap")
        assert [p["period"] for p in payments(url)] == ["Q4"]

    def test_two_quick_submits_of_the_form_add_one(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Desk lamp", amount="49.95")
        page.evaluate(
            "() => { const b = document.querySelector('.fw-form button[type=submit]'); b.click(); b.click(); }"
        )
        said(page, "Expense added")
        expect(form(page)).to_have_count(0)
        assert len(expenses(url)) == 1


# ── the expenses and their form ───────────────────────────────────────────────


class TestAddingAnExpense:
    def test_with_the_keyboard_only(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        keys = page.keyboard

        def on() -> str:
            return page.evaluate(
                "() => { const e = document.activeElement; return e.name || e.textContent.trim(); }"
            )

        def tab_to(name: str) -> None:
            for _ in range(40):
                if on() == name:
                    return
                keys.press("Tab")
            raise AssertionError(f"Tab never reached {name!r}, it is on {on()!r}")

        tab_to("+ Add expense")
        keys.press("Enter")
        expect(page.locator(".fw-cats [aria-checked=true]")).to_be_focused()
        assert on() == "Equipment"
        tab_to("Software")
        keys.press("Space")
        expect(page.locator(".fw-cats [aria-checked=true]")).to_have_text("Software")
        tab_to("what")
        keys.type("Editor")
        keys.press("Tab")
        assert on() == "amount"
        keys.type("19")
        keys.press("Enter")
        said(page, "Expense added")
        expect(form(page)).to_have_count(0)
        expect(page.get_by_role("button", name="+ Add expense")).to_be_focused()
        (saved,) = expenses(url)
        assert (saved["category"], saved["what"], saved["amount"]) == ("software", "Editor", 19.0)
        assert (saved["date"], saved["paid_on"]) == (TODAY, TODAY)
        # its group is open and the line is there
        expect(page.locator(f'.fw-line[data-fw="exp:{saved["id"]}"]')).to_be_visible()

    @pytest.mark.parametrize("typed", ["", "0", "0,00", "0.001", "abc", "-5", "12 euros"])
    def test_an_amount_that_is_none_is_refused_in_the_form(self, url, make_page, typed):
        earn(url, "2026-08-04")
        page = make_page(url)
        writes = []
        page.on("request", lambda r: writes.append(r.url) if r.method != "GET" else None)
        add_form(page, what="Desk lamp", amount=typed)
        save(page)
        expect(error(page)).to_have_text("Type an amount above zero")
        expect(field(page, "amount")).to_be_focused()
        expect(page.locator(".fw-form [aria-invalid=true]")).to_have_attribute("name", "amount")
        assert field(page, "what").input_value() == "Desk lamp"
        assert writes == [] and expenses(url) == []
        # corrected, it goes in, and the message goes with it
        field(page, "amount").fill("5")
        save(page)
        said(page, "Expense added")
        assert [e["amount"] for e in expenses(url)] == [5.0]

    def test_the_picked_category_is_marked_and_its_medallion_is_not_filled(self, url, make_page):
        """Filled means paid everywhere on the page, so the form never fills one."""
        earn(url, "2026-08-04")
        page = make_page(url)
        page.get_by_role("button", name="+ Add expense").click()
        for name in ("Equipment", "Internet"):
            page.locator(".fw-cats").get_by_role("radio", name=name).click()
            expect(page.locator(".fw-cats [aria-checked=true]")).to_have_text(name)
            medals = page.locator(".fw-cats .medal")
            assert [fill_of(medals.nth(i)) for i in range(medals.count())] == [0] * 6
            ring = [
                medals.nth(i).evaluate("e => getComputedStyle(e).boxShadow") != "none"
                for i in range(6)
            ]
            assert sum(ring) == 1, ring

    def test_the_same_one_twice_with_an_accent_in_capitals(self, url, make_page):
        earn(url, "2026-08-04")
        spend(url, TODAY, 60, "gestoria", "Gestoría de octubre", paid_on=TODAY)
        page = make_page(url)
        add_form(page, category="Gestoría", what="GESTORÍA DE OCTUBRE", amount="60")
        save(page)
        expect(error(page)).to_have_text(
            "GESTORÍA DE OCTUBRE of 2026-10-10 for 60.00 is already there"
        )
        assert len(expenses(url)) == 1

    def test_without_a_day(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Desk lamp", amount="5", date="")
        save(page)
        expect(error(page)).to_have_text("Pick the day")
        expect(field(page, "date")).to_be_focused()
        assert expenses(url) == []

    def test_the_same_one_twice(self, url, make_page):
        earn(url, "2026-08-04")
        spend(url, TODAY, 49.95, "equipment", "Desk lamp", paid_on=TODAY)
        page = make_page(url)
        add_form(page, what="desk LAMP", amount="49.95")
        save(page)
        expect(error(page)).to_have_text("desk LAMP of 2026-10-10 for 49.95 is already there")
        # the form stays with what was typed, ready to be changed
        assert field(page, "what").input_value() == "desk LAMP"
        assert field(page, "amount").input_value() == "49.95"
        expect(page.locator(".fw-form button[type=submit]")).to_be_enabled()
        assert len(expenses(url)) == 1
        field(page, "what").fill("The other lamp")
        save(page)
        said(page, "Expense added")
        assert len(expenses(url)) == 2

    @pytest.mark.parametrize(
        "typed,amount,shown",
        [
            ("49,95", 49.95, "€49,95"),
            ("1.234,56", 1234.56, "€1.234,56"),
            ("1.200", 1200.0, "€1.200,00"),
        ],
    )
    def test_a_decimal_comma(self, url, make_page, typed, amount, shown):
        earn(url, "2026-08-04")
        api(url, "PUT", "/api/config", {"number_format": "es-ES"})
        page = make_page(url)
        expect(total(page, "in")).to_have_text("€1.000,00")
        add_form(page, category="Other", what="Lamp", amount=typed)
        save(page)
        said(page, "Expense added")
        expect(total(page, "spent")).to_have_text(shown)
        (saved,) = expenses(url)
        assert saved["amount"] == amount
        # and the form gives it back the same way
        page.locator(".fw-line").click()
        assert field(page, "amount").input_value() == shown.lstrip("€").replace(".", "").replace(
            ",00", ""
        )

    @pytest.mark.parametrize(
        "category,name",
        [("Internet", "Internet"), ("Gestoría", "Gestoría"), ("RETA", "RETA"), ("Other", "Other")],
    )
    def test_without_a_name_it_is_called_after_its_category(self, url, make_page, category, name):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, category=category, amount="30")
        save(page)
        said(page, "Expense added")
        assert [e["what"] for e in expenses(url)] == [name]
        expect(page.locator(".fw-line > span > span").first).to_have_text(name)
        # not paid, it is said once: "Internet", not "Internet, Internet"
        page.locator(".fw-line").click()
        field(page, "paid").uncheck()
        save(page)
        expect(page.locator(".fw-row.is-due .fw-t > span", has_text=name)).to_have_text(
            re.compile(rf"^{name}$")
        )

    def test_a_day_that_has_not_come_turns_up_unpaid(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Insurance", amount="120", date="2026-11-20")
        save(page)
        said(page, "Expense added")
        (saved,) = expenses(url)
        assert (saved["date"], saved["paid_on"]) == ("2026-11-20", None)
        item = row(page, f"exp:{saved['id']}")
        expect(item).to_contain_text("Nov 20")
        expect(item.locator(".fw-pay")).to_have_count(1)

    def test_a_day_to_come_that_is_put_right_was_paid_that_day(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Insurance", amount="120", date="2026-11-20")
        expect(field(page, "paid")).not_to_be_checked()
        field(page, "date").fill("2026-05-20")
        expect(field(page, "paid")).to_be_checked()
        save(page)
        said(page, "Expense added")
        (saved,) = expenses(url)
        assert (saved["date"], saved["paid_on"]) == ("2026-05-20", "2026-05-20")

    def test_paid_ahead_of_its_day_was_paid_today(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Insurance", amount="120", date="2026-11-20")
        field(page, "paid").check()
        save(page)
        said(page, "Expense added")
        (saved,) = expenses(url)
        assert (saved["date"], saved["paid_on"]) == ("2026-11-20", TODAY)

    def test_not_paid_stays_so_when_the_day_changes(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Insurance", amount="120")
        field(page, "paid").uncheck()
        field(page, "date").fill("2026-05-20")
        expect(field(page, "paid")).not_to_be_checked()
        save(page)
        said(page, "Expense added")
        assert expenses(url)[0]["paid_on"] is None

    def test_a_day_of_the_past_was_paid_that_day(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Insurance", amount="120", date="2026-05-20")
        save(page)
        said(page, "Expense added")
        (saved,) = expenses(url)
        assert (saved["date"], saved["paid_on"]) == ("2026-05-20", "2026-05-20")

    def test_not_paid_from_the_start(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Insurance", amount="120")
        field(page, "paid").uncheck()
        save(page)
        said(page, "Expense added")
        (saved,) = expenses(url)
        assert (saved["date"], saved["paid_on"]) == (TODAY, None)
        expect(row(page, f"exp:{saved['id']}").locator(".fw-pay")).to_have_count(1)

    def test_one_dated_in_another_year_takes_the_page_there(self, url, make_page):
        earn(url, "2025-03-04", "2026-08-04")
        page = make_page(url)
        add_form(page, what="Desk", amount="150", date="2025-03-12")
        save(page)
        said(page, "Expense added")
        expect(page.get_by_test_id("fw")).to_have_attribute("data-year", "2025")
        expect(page.locator(".year-step-v")).to_have_text("2025")
        expect(total(page, "spent")).to_have_text("€150.00")
        expect(page.locator(".fw-line", has_text="Desk")).to_be_visible()
        assert flow(url, 2026)["spent"]["total"] == 0

    @pytest.mark.parametrize(
        "year,day,paid",
        [(2025, "2025-12-31", True), (2026, TODAY, True), (2027, "2027-01-01", False)],
    )
    def test_the_form_proposes_a_day_of_the_year_shown(self, url, make_page, year, day, paid):
        earn(url, "2026-08-04")
        page = make_page(url, year=year)
        add_form(page, what="x", amount="1")
        assert field(page, "date").input_value() == day
        assert field(page, "paid").is_checked() is paid

    def test_equipment_above_300_is_written_off_by_itself_and_300_is_not(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        for what, amount in (("Laptop", "300.01"), ("Phone", "300")):
            add_form(page, what=what, amount=amount)
            save(page)
            expect(page.locator(".fw-line", has_text=what)).to_be_visible()
        assert {e["what"]: e["spread"] for e in expenses(url)} == {"Laptop": True, "Phone": False}


class TestEditingAnExpense:
    def test_every_field(self, url, make_page):
        earn(url, "2026-08-04")
        lamp = spend(url, "2026-09-20", 49.95, "other", "Lamp", paid_on="2026-09-21")
        page = make_page(url)
        open_expense(page, f"exp:{lamp}", "other")
        # it comes with what is saved
        got = {n: field(page, n).input_value() for n in ("what", "amount", "date", "paid_on")}
        assert got == {
            "what": "Lamp",
            "amount": "49.95",
            "date": "2026-09-20",
            "paid_on": "2026-09-21",
        }
        assert field(page, "paid").is_checked()
        page.locator(".fw-cats").get_by_role("radio", name="Software").click()
        field(page, "what").fill("Lamp app")
        field(page, "amount").fill("12.5")
        field(page, "date").fill("2026-09-10")
        field(page, "paid_on").fill("2026-09-15")
        page.get_by_role("button", name="+ Deductible").click()
        field(page, "ded").fill("40")
        save(page)
        said(page, "Expense saved")
        assert expenses(url) == [
            {
                "id": lamp,
                "date": "2026-09-10",
                "category": "software",
                "what": "Lamp app",
                "amount": 12.5,
                "paid_on": "2026-09-15",
                "deductible_share": 0.4,
                "spread": False,
            }
        ]
        # it moved to its new group, which is open
        expect(row(page, "spent:other")).to_have_count(0)
        line = page.locator(f'.fw-line[data-fw="exp:{lamp}"]')
        expect(line).to_be_visible()
        expect(line).to_contain_text("Lamp app")
        expect(line).to_contain_text("Sep 15")

    def test_not_paid_after_all_and_paid_again(self, url, make_page):
        earn(url, "2026-08-04")
        lamp = spend(url, "2026-09-20", 49.95, "other", "Lamp", paid_on="2026-09-21")
        page = make_page(url)
        open_expense(page, f"exp:{lamp}", "other")
        field(page, "paid").uncheck()
        expect(field(page, "paid_on")).to_have_count(0)
        save(page)
        expect(row(page, f"exp:{lamp}").locator(".fw-pay")).to_have_count(1)
        assert expenses(url)[0]["paid_on"] is None
        # from its row, with a day of its own
        row(page, f"exp:{lamp}").locator(".fw-t").click()
        field(page, "paid").check()
        field(page, "paid_on").fill("2026-10-02")
        save(page)
        expect(page.locator("#fw-spent .fw-pay[aria-label*=Lamp]")).to_have_count(0)
        assert expenses(url)[0]["paid_on"] == "2026-10-02"

    def test_an_expected_cuota_changed_before_it_is_saved(self, url, make_page):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-09-01", tarifa_plana=True)
        page = make_page(url)
        row(page, "exp:reta-2026-09-30").locator(".fw-t").click()
        assert field(page, "amount").input_value() == "88.56"
        expect(page.locator(".fw-del")).to_have_count(0)  # nothing saved yet, nothing to delete
        field(page, "amount").fill("91.2")
        save(page)
        expect(row(page, "exp:reta-2026-09-30")).to_have_count(0)
        (saved,) = expenses(url)
        assert (saved["amount"], saved["date"], saved["paid_on"]) == (91.2, "2026-09-30", None)
        expect(row(page, f"exp:{saved['id']}").locator(".fw-pay")).to_have_count(1)
        expect(total(page, "tax")).to_have_text("€579.76")  # 400, 91.20 and October's 88.56

    def test_the_write_off_switch_of_saved_equipment(self, url, make_page):
        earn(url, "2026-08-04")
        laptop = spend(url, "2026-07-01", 1000, "equipment", "Laptop", paid_on="2026-07-01")
        page = make_page(url)
        # 260 a year by days: 92 of 365 up to Sep 30 is 65.53, so the 130 is 20 % of 95 % of 934.47
        expect(row(page, "tax:2026-Q3").locator(".metric")).to_have_text("€177.55")
        open_expense(page, f"exp:{laptop}", "equipment")
        switch = page.get_by_role("switch", name="Write off over 4 years")
        expect(switch).to_be_checked()
        switch.uncheck()
        save(page)
        said(page, "Expense saved")
        assert expenses(url)[0]["spread"] is False
        # all of it at once: nothing is left to tax in that quarter
        expect(row(page, "tax:2026-Q3").locator(".metric")).to_have_text("€0.00")
        open_expense(page, f"exp:{laptop}", "equipment")
        page.locator(".fw-more").click() if page.locator(".fw-more").count() else None
        switch = page.get_by_role("switch", name="Write off over 4 years")
        expect(switch).not_to_be_checked()
        switch.check()
        save(page)
        expect(row(page, "tax:2026-Q3").locator(".metric")).to_have_text("€177.55")
        assert expenses(url)[0]["spread"] is True

    def test_the_switch_is_of_equipment_only_and_a_new_category_takes_its_rule(
        self, url, make_page
    ):
        earn(url, "2026-08-04")
        chair = spend(url, "2026-09-20", 450, "other", "Chair", paid_on="2026-09-20")
        page = make_page(url)
        open_expense(page, f"exp:{chair}", "other")
        page.get_by_role("button", name="+ Deductible").click()
        switch = page.get_by_role("switch", name="Write off over 4 years")
        expect(switch).to_have_count(0)
        page.locator(".fw-cats").get_by_role("radio", name="Equipment").click()
        save(page)
        said(page, "Expense saved")
        assert (expenses(url)[0]["category"], expenses(url)[0]["spread"]) == ("equipment", True)
        # and back: what is not equipment is never spread
        open_expense(page, f"exp:{chair}", "equipment")
        page.locator(".fw-cats").get_by_role("radio", name="Other").click()
        expect(switch).to_have_count(0)
        save(page)
        expect(row(page, "spent:other")).to_have_count(1)
        assert expenses(url)[0]["spread"] is False

    @pytest.mark.parametrize("typed,share", [("0", 0.0), ("30", 0.3), ("33.3", 0.333)])
    def test_the_deductible_part(self, url, make_page, typed, share):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, category="Internet", what="Fibre", amount="100", date="2026-09-01")
        page.get_by_role("button", name="+ Deductible").click()
        assert field(page, "ded").input_value() == "100"
        field(page, "ded").fill(typed)
        save(page)
        said(page, "Expense added")
        assert expenses(url)[0]["deductible_share"] == share
        # it is spent whole, and only its part counts for the 130: 20 % of 95 % of what is left
        expect(total(page, "spent")).to_have_text("€100.00")
        want = round((1000 - 100 * share) * 0.95 * 0.2, 2)
        expect(row(page, "tax:2026-Q3").locator(".metric")).to_have_text(f"€{want:.2f}")
        # the form comes back with it open
        page.locator(".fw-line").click()
        assert field(page, "ded").input_value() == typed

    @pytest.mark.parametrize("typed", ["101", "-1", "", "half"])
    def test_a_deductible_part_that_cannot_be(self, url, make_page, typed):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, category="Internet", what="Fibre", amount="100")
        page.get_by_role("button", name="+ Deductible").click()
        field(page, "ded").fill(typed)
        save(page)
        expect(error(page)).to_have_text("Between 0 and 100%")
        expect(field(page, "ded")).to_be_focused()
        expect(page.locator(".fw-form [aria-invalid=true]")).to_have_attribute("name", "ded")
        assert expenses(url) == []

    def test_deleting_one_leaves_the_rest(self, url, make_page):
        earn(url, "2026-08-04")
        lamp = spend(url, "2026-09-20", 49.95, "other", "Lamp", paid_on="2026-09-20")
        spend(url, "2026-09-21", 20, "other", "Bulb", paid_on="2026-09-21")
        page = make_page(url)
        open_expense(page, f"exp:{lamp}", "other")
        page.locator(".fw-del").click()
        said(page, "Expense deleted")
        expect(form(page)).to_have_count(0)
        expect(page.locator(".fw-line")).to_have_count(1)
        expect(total(page, "spent")).to_have_text("€20.00")
        assert [e["what"] for e in expenses(url)] == ["Bulb"]


class TestTheFormOpensAndCloses:
    def test_escape_closes_it_and_gives_the_focus_back(self, url, make_page):
        earn(url, "2026-08-04")
        due = spend(url, "2026-09-20", 60, "gestoria", "September")
        paid = spend(url, "2026-09-02", 19, paid_on="2026-09-02")
        page = make_page(url)
        open_group(page, "software")
        for opener in (
            page.get_by_role("button", name="+ Add expense"),
            row(page, f"exp:{due}").locator(".fw-t"),
            page.locator(f'.fw-line[data-fw="exp:{paid}"]'),
            row(page, "tax:2026-Q3").locator(".fw-t"),
        ):
            opener.focus()
            page.keyboard.press("Enter")
            form(page).wait_for()
            field(page, "amount").fill("999")
            page.keyboard.press("Escape")
            expect(form(page)).to_have_count(0)
            expect(opener).to_be_focused()
        assert page.url.endswith("#freelance")  # Escape did not leave the page
        assert sorted(e["amount"] for e in expenses(url)) == [19.0, 60.0]
        assert payments(url) == []

    def test_cancel_forgets_what_was_typed(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        add_form(page, what="Desk lamp", amount="49.95")
        page.locator(".fw-form").get_by_role("button", name="Cancel").click()
        expect(form(page)).to_have_count(0)
        page.get_by_role("button", name="+ Add expense").click()
        assert field(page, "what").input_value() == "" and field(page, "amount").input_value() == ""
        assert expenses(url) == []

    def test_there_is_one_form_at_a_time_and_its_row_closes_it(self, url, make_page):
        earn(url, "2026-08-04")
        due = spend(url, "2026-09-20", 60, "gestoria", "September")
        page = make_page(url)
        page.get_by_role("button", name="+ Add expense").click()
        name = row(page, f"exp:{due}").locator(".fw-t")
        name.click()
        expect(form(page)).to_have_count(1)
        expect(name).to_have_attribute("aria-expanded", "true")
        expect(page.get_by_role("button", name="+ Add expense")).to_be_visible()
        name.click()
        expect(form(page)).to_have_count(0)
        expect(name).to_have_attribute("aria-expanded", "false")

    def test_a_step_of_the_year_closes_it(self, url, make_page):
        earn(url, "2025-03-04", "2026-08-04")
        page = make_page(url)
        add_form(page, what="Desk lamp", amount="49.95")
        go_to_year(page, 2025)
        expect(form(page)).to_have_count(0)
        go_to_year(page, 2026)
        expect(form(page)).to_have_count(0)


class TestAServerThatFails:
    @pytest.mark.parametrize("how", ["gone", "500"])
    def test_the_form_stays_as_typed_and_says_so(self, url, make_page, how):
        earn(url, "2026-08-04")
        page = make_page(url)
        page.route(
            f"**{EXPENSES}",
            lambda r: r.abort() if how == "gone" else r.fulfill(status=500, body="boom"),
        )
        add_form(page, category="Internet", what="Fibre", amount="39.9", date="2026-09-03")
        page.get_by_role("button", name="+ Deductible").click()
        field(page, "ded").fill("30")
        save(page)
        expect(error(page)).to_be_visible()
        if how == "500":
            expect(error(page)).to_have_text("500 Internal Server Error")
        else:
            expect(error(page)).to_have_text(re.compile(r"\w{4}"))
        got = {n: field(page, n).input_value() for n in ("what", "amount", "date", "ded")}
        assert got == {"what": "Fibre", "amount": "39.9", "date": "2026-09-03", "ded": "30"}
        expect(page.locator(".fw-cats [aria-checked=true]")).to_have_text("Internet")
        expect(total(page, "spent")).to_have_text("€0.00")
        # the server is back: the same press goes through, and the message goes
        page.unroute(f"**{EXPENSES}")
        save(page)
        said(page, "Expense added")
        assert [(e["what"], e["deductible_share"]) for e in expenses(url)] == [("Fibre", 0.3)]

    @pytest.mark.parametrize("how", ["gone", "500"])
    @pytest.mark.parametrize("what", ["expense", "tax"])
    def test_a_mark_paid_that_fails_leaves_it_unpaid_and_says_so(self, url, make_page, what, how):
        earn(url, "2026-08-04")
        monitor = spend(url, "2026-09-20", 219, "equipment", "Monitor")
        page = make_page(url)
        key = f"exp:{monitor}" if what == "expense" else "tax:2026-Q3"

        def fail(route):
            if route.request.method == "GET":
                route.continue_()
            elif how == "gone":
                route.abort()
            else:
                route.fulfill(status=500, body="boom")

        page.route("**/api/freelance/**", fail)
        pay(page, key)
        expect(page.locator(".error-banner")).to_be_visible()
        assert page.locator(".error-banner").inner_text().strip()
        button = row(page, key).locator(".fw-pay")
        expect(button).to_be_enabled()
        assert fill_of(row(page, key).locator(".medal").first) == 0
        expect(page.locator(".save-ribbon.ribbon-show")).to_have_count(0)  # no "paid" said
        assert expenses(url)[0]["paid_on"] is None and payments(url) == []
        page.unroute("**/api/freelance/**")
        button.click()
        expect(row(page, key).locator(".fw-pay")).to_have_count(0)

    def test_saved_but_the_page_could_not_read_it_again(self, url, make_page):
        """The write lands and the reading after it fails: the page says so, and a second press on the
        button that is still there does not write it twice."""
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-09-01", tarifa_plana=True)
        page = make_page(url)
        page.route("**/api/freelance/summary*", lambda r: r.abort())
        pay(page, "exp:reta-2026-09-30")
        expect(page.locator(".error-banner")).to_be_visible()
        assert len(expenses(url)) == 1
        page.unroute("**/api/freelance/summary*")
        button = row(page, "exp:reta-2026-09-30").locator(".fw-pay")
        expect(button).to_be_enabled()
        button.click()
        expect(page.locator(".error-banner")).to_contain_text("already there")
        assert len(expenses(url)) == 1


# ── what came in ──────────────────────────────────────────────────────────────

# Mondays of 2026, the latest first: four in September, then August
MONDAYS = ["2026-09-28", "2026-09-21", "2026-09-14", "2026-09-07", "2026-08-31", "2026-08-24", "2026-08-17"]  # fmt: skip


class TestTheWeeks:
    @pytest.mark.parametrize("n", [0, 1, 6, 7])
    def test_they_are_rows_up_to_six_and_months_from_seven(self, url, make_page, n):
        earn(url, *MONDAYS[:n]) if n else a_source(url)
        page = make_page(url)
        weeks = page.locator("#fw-weeks")
        expect(total(page, "in")).to_have_text(f"€{1000 * n:,}.00")
        assert weeks.evaluate("e => e.inert") is True
        page.get_by_test_id("fw-in").click()
        expect(page.get_by_test_id("fw-in")).to_have_attribute("aria-expanded", "true")
        settled(page, "#fw-weeks")
        shown = weeks.locator(".fw-row:not(.fw-gh)")
        heads = weeks.locator(".fw-gh")
        if n == 0:
            expect(weeks.locator(".fw-none")).to_have_text("Nothing in yet")
            expect(weeks.locator(".fw-row")).to_have_count(0)
        elif n <= 6:
            expect(heads).to_have_count(0)
            # the latest first
            expect(shown.locator(".fw-t > span")).to_have_text([f"Week {40 - i}" for i in range(n)])
            expect(shown.first).to_contain_text("€1,000.00")
        else:
            expect(heads.locator(".fw-t")).to_have_text(["September", "August"])
            expect(heads.locator(".metric")).to_have_text(["€4,000.00", "€3,000.00"])
            sub = weeks.locator(".fw-item .fw-fold").nth(1)
            assert sub.evaluate("e => e.inert") is True
            heads.nth(1).click()
            expect(heads.nth(1)).to_have_attribute("aria-expanded", "true")
            settled(page, "#fw-weeks")
            expect(sub.locator(".fw-t > span")).to_have_text(["Week 36", "Week 35", "Week 34"])
            expect(sub.locator(".fw-row").first).to_be_in_viewport()

    def test_a_week_that_is_over_and_not_paid_out_goes_to_weeks_on_the_freelance_side(
        self, url, make_page
    ):
        src = earn(url, "2026-10-06", "2026-09-29", "2026-09-22")
        pay_out(url, src, "2026-09-21", 990)
        page = make_page(url)
        expect(total(page, "in")).to_have_text("€2,990.00")
        page.get_by_test_id("fw-in").click()
        this, last, paid = (row(page, f"in:{d}-{src}") for d in (*("2026-10-05",), *MONDAYS[:2]))
        expect(this.locator(".fw-pay")).to_have_count(0)  # it is not over yet
        expect(paid.locator(".fw-pay")).to_have_count(0)
        expect(paid).to_contain_text("€990.00")
        # euros into a euro account lose nothing in the exchange
        expect(page.get_by_test_id("fl-fxlost")).to_be_hidden()
        assert [fill_of(r.locator(".medal")) for r in (this, last, paid)] == [0, 0, 1]
        last.get_by_role("button", name="Pay out: Week 40").click()
        page.wait_for_url("**/#weeks")
        expect(page.get_by_test_id("days-freelance")).to_be_visible()
        expect(page.locator(".page-head").get_by_role("radio", name="Freelance")).to_have_attribute(
            "aria-checked", "true"
        )
        expect(page.locator("#wk-2026-09-28")).to_be_visible()

    def test_two_sources_in_a_week_are_two_rows_with_their_names(self, url, make_page):
        one, two = a_source(url, "Northwind"), a_source(url, "Fabrikam", 50)
        earn(url, "2026-09-29", source=one)
        earn(url, "2026-09-30", source=two)
        page = make_page(url)
        page.get_by_test_id("fw-in").click()
        rows = page.locator("#fw-weeks .fw-row")
        expect(rows).to_have_count(2)
        expect(rows.nth(0)).to_contain_text("Fabrikam")
        expect(rows.nth(0)).to_contain_text("€500.00")
        expect(rows.nth(1)).to_contain_text("Northwind")
        expect(rows.nth(1)).to_contain_text("€1,000.00")
        for r in (rows.nth(0), rows.nth(1)):
            expect(r).to_contain_text("Week 40")

    def test_with_one_source_its_name_is_not_said(self, url, make_page):
        earn(url, "2026-09-29")
        page = make_page(url)
        page.get_by_test_id("fw-in").click()
        assert "Northwind" not in page.locator("#fw-weeks").inner_text()


# ── what is left, and the empty cases ─────────────────────────────────────────


def paths(page) -> list[str]:
    return page.locator(".fw-stream > path").evaluate_all("l => l.map(p => p.getAttribute('d'))")


class TestWhatIsLeft:
    def test_the_three_mouths_the_coins_and_the_hour(self, url, make_page):
        earn(url, "2026-08-04")
        spend(url, "2026-07-02", 100, paid_on="2026-07-02")
        page = make_page(url)
        # 1,000 in; 400 held; 100 spent; 500 left, in 10 hours
        for mouth, text in (("in", "€1,000.00"), ("tax", "€400.00"), ("spent", "€100.00"), ("yours", "€500.00")):  # fmt: skip
            expect(total(page, mouth)).to_have_text(text)
        expect(page.locator(".fw-pile i")).to_have_count(5)  # a coin for each hundred
        expect(page.get_by_test_id("fw-per-hour")).to_have_text(re.compile(r"€50\.00\s+per hour"))
        expect(page.locator(".fw-each > span").first).to_be_hidden()  # 100 a coin is not said
        # three branches: what is spent is paid, and solid; the tax is not, and is striped; and what
        # is yours is striped too, since no week was paid out
        expect(page.locator(".fw-stream > path")).to_have_count(3)
        assert page.locator(".fw-stream > path[mask]").count() == 2
        # nothing or all of it paid is what the medallion says: no "to pay" under the figure
        expect(page.locator(".fw-mouth .fw-left:visible")).to_have_count(0)

    @pytest.mark.parametrize("landed", [0, 1, 2])
    def test_yours_is_in_hand_as_far_as_the_weeks_were_paid_out(self, url, make_page, landed):
        src = earn(url, "2026-09-22", "2026-09-29")
        for monday in MONDAYS[:landed]:
            pay_out(url, src, monday, 1000)
        page = make_page(url)
        expect(total(page, "yours")).to_have_text("€1,200.00")
        for mouth in ("in", "yours"):
            assert fill_of(page.locator(f"[data-testid=fw-{mouth}] .medal")) == landed / 2
        settled(page)
        # yours: all striped, half and half, or solid; the tax is one striped branch
        assert len(paths(page)) == (3 if landed == 1 else 2)
        assert page.locator(".fw-stream > path[mask]").count() == (1 if landed == 2 else 2)

    def test_to_pay_is_said_under_a_total_that_is_paid_in_part(self, url, make_page):
        earn(url, "2026-08-04")
        spend(url, "2026-07-02", 100, paid_on="2026-07-02")
        lamp = spend(url, "2026-07-03", 49.95, "other", "Lamp")
        page = make_page(url)
        left = page.locator("[data-testid=fw-spent] .fw-left")
        expect(left).to_have_text("€49.95 to pay")
        expect(page.locator("[data-testid=fw-tax] .fw-left")).to_be_hidden()  # none of it is paid
        pay(page, f"exp:{lamp}")
        said(page, "Other, Lamp paid")
        expect(left).to_be_hidden()  # all of it is
        pay(page, "tax:2026-Q3")
        # the 130 is 20 % of 95 % of 850.05: 161.51 of the 400
        expect(page.locator("[data-testid=fw-tax] .fw-left")).to_have_text("€238.49 to pay")

    def test_many_thousands_are_worth_more_a_coin(self, url, make_page):
        src = a_source(url, rate=1000)
        earn(url, "2026-08-04", source=src)
        page = make_page(url)
        expect(total(page, "yours")).to_have_text("€6,000.00")
        # 60 coins of 100 are too many: 12 of 500
        expect(page.locator(".fw-pile i")).to_have_count(12)
        expect(page.locator(".fw-each > span").first).to_have_text("€500.00 a coin")

    def test_more_spent_than_earned(self, url, make_page):
        earn(url, "2026-08-04")
        spend(url, "2026-07-02", 900, paid_on="2026-07-02")
        page = make_page(url)
        expect(total(page, "yours")).to_have_text("-€300.00")
        yours = page.locator("#fw-yours")
        expect(yours.locator(".fw-none")).to_have_text("More out than in")
        expect(page.locator(".fw-pile i")).to_have_count(0)
        expect(page.get_by_test_id("fw-per-hour")).to_be_hidden()
        assert fill_of(page.locator("[data-testid=fw-yours] .medal")) == 0
        # the stream still stands inside its box
        settled(page)
        assert len(paths(page)) == 2 and not any("NaN" in d for d in paths(page))

    def test_a_year_with_nothing(self, url, make_page):
        a_source(url)
        page = make_page(url)
        for mouth in ("in", "tax", "spent", "yours"):
            expect(total(page, mouth)).to_have_text("€0.00")
        expect(page.locator(".fw-stream")).to_be_hidden()
        expect(page.locator("#fw-tax .fw-none")).to_have_text("Nothing to hold")
        expect(page.locator("#fw-yours .fw-none")).to_have_text("Nothing left yet")
        expect(page.get_by_test_id("fw-ask-start")).to_have_count(0)  # nothing earned: not asked
        expect(page.get_by_role("button", name="+ Add expense")).to_be_visible()
        assert page.locator(".fw .fw-row").count() == 0

    def test_expenses_without_income(self, url, make_page):
        a_source(url)
        spend(url, "2026-07-02", 80, paid_on="2026-07-02")
        spend(url, "2026-07-03", 20, "other", "Bulb")
        page = make_page(url)
        expect(total(page, "spent")).to_have_text("€100.00")
        expect(total(page, "yours")).to_have_text("-€100.00")
        expect(page.locator("#fw-tax .fw-none")).to_have_text("Nothing to hold")
        assert abs(fill_of(page.locator("[data-testid=fw-spent] .medal")) - 0.8) < 0.001
        settled(page)
        assert len(paths(page)) == 2 and not any("NaN" in d for d in paths(page))

    def test_without_a_source_the_page_says_where_to_make_one(self, url, browser):
        page = browser.new_page()
        try:
            page.goto(f"{url}/#freelance")
            page.locator(".fl-empty a").click()
            page.wait_for_selector("#settings-sources")
        finally:
            page.close()


# ── the year on its arrows ────────────────────────────────────────────────────


class TestSteppingTheYear:
    def test_only_the_last_year_shows_even_when_its_answer_came_first(self, url, make_page):
        earn(url, "2024-05-07", hours=1)
        earn(url, "2025-05-06", hours=2)
        earn(url, "2026-05-05", hours=3)
        page = make_page(url)
        held = []

        def handler(route):
            if "year=2025" in route.request.url:
                held.append(route)
            else:
                route.continue_()

        page.route("**/api/freelance/summary*", handler)
        back = page.get_by_role("button", name="Previous year")
        back.click()
        back.click()
        expect(page.get_by_test_id("fw")).to_have_attribute("data-year", "2024")
        expect(total(page, "in")).to_have_text("€100.00")
        assert len(held) == 1
        with page.expect_response("**/api/freelance/summary?year=2025") as late:
            held[0].continue_()
        late.value.finished()
        stays(page, 200, "the late answer does not replace the page")
        expect(page.get_by_test_id("fw")).to_have_attribute("data-year", "2024")
        expect(page.locator(".year-step-v")).to_have_text("2024")
        expect(total(page, "in")).to_have_text("€100.00")

    def test_while_a_year_is_on_its_way_the_old_one_is_faded(self, url, make_page):
        earn(url, "2025-05-06", "2026-05-05")
        page = make_page(url)
        held = []
        page.route("**/api/freelance/summary*", lambda r: held.append(r))
        page.get_by_role("button", name="Previous year").click()
        expect(page.get_by_test_id("fw")).to_have_class(re.compile(r"\bis-loading\b"))
        wait_until(page, lambda: held, "the year was never asked for")
        held[0].continue_()
        expect(page.get_by_test_id("fw")).not_to_have_class(re.compile(r"\bis-loading\b"))
        expect(page.get_by_test_id("fw")).to_have_attribute("data-year", "2025")

    def test_five_quick_presses(self, url, make_page):
        earn(url, "2023-05-09", hours=4)
        earn(url, "2026-05-05")
        page = make_page(url)
        page.evaluate(
            "() => { const [back, next] = document.querySelectorAll('.year-step button'); for (const b of [back, back, back, back, next]) b.click(); }"
        )
        expect(page.get_by_test_id("fw")).to_have_attribute("data-year", "2023")
        expect(total(page, "in")).to_have_text("€400.00")
        expect(page.locator(".year-step-v")).to_have_text("2023")


# ── the start date ────────────────────────────────────────────────────────────


class TestTheStartDate:
    def test_without_one_the_row_goes_to_the_field_and_the_cuotas_appear(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        ask = page.get_by_test_id("fw-ask-start")
        expect(ask).to_contain_text("RETA")
        ask.get_by_role("button", name="Set start date").click()
        page.wait_for_url("**/#settings")
        expect(page.locator("#tax-start")).to_be_focused()
        page.locator("#tax-start").fill("2026-07-15")
        page.locator("#tax-plana").check()
        page.locator("a.tab-freelance").click()
        # by days: 16 thirtieths of July go with August's (88.56 * 46 / 30 = 135.79... with 17 days, 138.74)
        expect(page.locator("#fw-tax [data-fw^='exp:reta'] .fw-t > span")).to_have_text(
            ["RETA, August", "RETA, September", "RETA, October"]
        )
        expect(row(page, "exp:reta-2026-08-31").locator(".metric").first).to_have_text("€138.74")
        expect(ask).to_have_count(0)
        saved = api(url, "GET", "/api/freelance/tax-years/2026")
        assert (saved["start_date"], saved["tarifa_plana"]) == ("2026-07-15", True)

    def test_taken_away_again_the_cuotas_go(self, url, make_page):
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-07-01", tarifa_plana=True)
        page = make_page(url)
        expect(page.locator("#fw-tax [data-fw^='exp:reta'] .fw-pay")).to_have_count(4)
        page.get_by_role("button", name="Freelance options").click()
        expect(page.locator("#tax-start")).to_have_value("2026-07-01")
        page.locator("#tax-start").fill("")
        page.locator("a.tab-freelance").click()
        expect(page.locator("#fw-tax").get_by_test_id("fw-ask-start")).to_have_count(1)
        expect(total(page, "tax")).to_have_text("€400.00")
        assert api(url, "GET", "/api/freelance/tax-years/2026")["start_date"] is None

    def test_the_yearly_costs_of_settings_are_the_calculators_only(self, url, make_page):
        """The real ones are the expenses of the page: these two move nothing on it."""
        earn(url, "2026-08-04")
        before = flow(url)
        tax_year(url, gestoria_annual=600, other_expenses=1200)
        assert flow(url) == before
        page = make_page(url)
        expect(total(page, "spent")).to_have_text("€0.00")
        page.get_by_role("button", name="Freelance options").click()
        page.locator("#tax-gestoria").wait_for()
        for box in ("#tax-gestoria", "#tax-other"):
            tip = page.locator(".srow", has=page.locator(box)).locator(".q-host")
            assert "Only the calculator uses it. Real ones go on Freelance." in (tip.inner_html())

    def test_from_last_years_page_the_cuotas_of_that_year_appear(self, url, make_page):
        earn(url, "2025-11-04", "2026-08-04")
        page = make_page(url, year=2025)
        page.get_by_test_id("fw-ask-start").get_by_role("button", name="Set start date").click()
        expect(page.locator("#tax-start")).to_be_focused()
        page.locator("#tax-start").fill("2025-11-01")
        page.locator("a.tab-freelance").click()
        page.get_by_test_id("fw").wait_for()
        go_to_year(page, 2025)
        expect(page.locator("#fw-tax [data-fw^='exp:reta'] .fw-t > span")).to_have_text(
            ["RETA, November", "RETA, December"]
        )


# ── another country ───────────────────────────────────────────────────────────


class TestAnotherCountry:
    def test_no_130_no_reta_no_deductible(self, url, make_page):
        earn(url, "2025-11-04", "2026-08-04")
        api(url, "PUT", "/api/config", {"country": "DE"})
        page = make_page(url)
        expect(total(page, "tax")).to_have_text("€300.00")
        # one tax of the year, carried and running
        expect(page.locator("#fw-tax .fw-t > span")).to_have_text(["Tax 2025", "Tax 2026"])
        now = row(page, "tax:2026-year")
        expect(now).to_contain_text("30% of what came in")
        expect(now.locator(".fw-pay")).to_have_count(0)
        expect(page.get_by_test_id("fw-ask-start")).to_have_count(0)
        page.get_by_role("button", name="+ Add expense").click()
        expect(page.locator(".fw-cats button")).to_have_text(
            ["Social security", "Equipment", "Software", "Accountant", "Internet", "Other"]
        )
        expect(page.get_by_role("button", name="+ Deductible")).to_have_count(0)
        body = page.locator("section[aria-label=Freelance]").inner_text()
        for word in ("130", "RETA", "Renta", "Gestoría", "Tarifa", "IRPF"):
            assert word not in body, word

    def test_its_tax_is_paid_once_the_year_is_over(self, url, make_page):
        earn(url, "2025-11-04")
        api(url, "PUT", "/api/config", {"country": "DE"})
        page = make_page(url, year=2025)
        pay(page, "tax:2025-year")
        said(page, "Tax 2025 paid")
        assert payments(url) == [
            {"year": 2025, "period": "year", "paid_on": TODAY, "amount": 300.0}
        ]

    @pytest.mark.parametrize("category", ["Social security", "Accountant"])
    def test_an_expense_without_a_name_has_no_spanish_one(self, url, make_page, category):
        earn(url, "2026-08-04")
        api(url, "PUT", "/api/config", {"country": "DE"})
        page = make_page(url)
        add_form(page, category=category, amount="300")
        save(page)
        said(page, "Expense added")
        expect(page.locator(".fw-line")).to_be_visible()
        text = page.locator(".fw-cols").inner_text()
        assert "Gestoría" not in text and "RETA" not in text, text

    def test_equipment_edits_without_the_deductible_fields(self, url, make_page):
        earn(url, "2026-08-04")
        laptop = spend(url, "2026-07-01", 1000, "equipment", "Laptop", paid_on="2026-07-01")
        api(url, "PUT", "/api/config", {"country": "DE"})
        page = make_page(url)
        open_expense(page, f"exp:{laptop}", "equipment")
        expect(field(page, "ded")).to_have_count(0)
        expect(field(page, "spread")).to_have_count(0)
        field(page, "amount").fill("900")
        save(page)
        said(page, "Expense saved")
        assert expenses(url)[0]["amount"] == 900

    def test_settings_has_no_start_date_row(self, url, make_page):
        earn(url, "2026-08-04")
        api(url, "PUT", "/api/config", {"country": "DE"})
        page = make_page(url)
        page.get_by_role("button", name="Freelance options").click()
        page.wait_for_selector("#tax-aside")
        expect(page.locator("#tax-start")).to_have_count(0)


# ── the calculator behind its button ──────────────────────────────────────────


class TestTheCalculator:
    def test_it_is_shut_and_opens_and_closes(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        button = page.get_by_test_id("fw-calc-btn")
        expect(button).to_have_attribute("aria-expanded", "false")
        expect(page.get_by_test_id("fl-calc")).to_have_count(0)
        button.click()
        expect(button).to_have_attribute("aria-expanded", "true")
        expect(page.get_by_test_id("calc-net")).to_be_visible()  # it has worked the year out
        expect(page.locator("input[aria-label='Hourly rate']")).to_have_value("100")
        expect(page.locator("#fl-calc")).to_be_in_viewport()
        button.click()
        expect(page.get_by_test_id("fl-calc")).to_have_count(0)
        expect(button).to_have_attribute("aria-expanded", "false")

    def test_it_keeps_what_was_typed_when_closed_and_opened(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        button = page.get_by_test_id("fw-calc-btn")
        button.click()
        page.locator("input[aria-label='Hourly rate']").fill("123")
        page.get_by_test_id("calc-assumptions").locator("summary").click()
        page.locator("input[aria-label='Hours per day']").fill("3")
        idle = "() => !Alpine.$data(document.querySelector('main')).calc.busy"
        page.wait_for_function(idle)
        expect(page.locator("input[aria-label='Daily rate']")).to_have_value("369")
        net = page.get_by_test_id("calc-net").inner_text()
        button.click()
        expect(page.get_by_test_id("fl-calc")).to_have_count(0)
        button.click()
        expect(page.locator("input[aria-label='Hourly rate']")).to_have_value("123")
        expect(page.locator("input[aria-label='Hours per day']")).to_have_value("3")
        expect(page.get_by_test_id("calc-net")).to_have_text(net)

    def test_from_settings_it_is_already_open(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        page.get_by_role("button", name="Freelance options").click()
        page.locator("#tax-gestoria").fill("600")
        page.locator(".settings-head .head-btn", has_text="calculator").click()
        page.wait_for_url("**/#freelance")
        expect(page.get_by_test_id("fw-calc-btn")).to_have_attribute("aria-expanded", "true")
        page.get_by_test_id("calc-assumptions").locator("summary").click()
        expect(page.locator("input[aria-label='Gestoría']")).to_have_value("600")
        expect(page.locator("#fl-calc")).to_be_in_viewport()


# ── motion ────────────────────────────────────────────────────────────────────

# Every frame from now on: the animations that run under the page, and the stream as it is drawn.
WATCH = """() => {
  const seen = window.__seen = { moving: new Set(), streams: new Set(), frames: 0, on: true };
  const look = () => {
    if (!seen.on) return;
    seen.frames++;
    const fw = document.querySelector('.fw');
    if (fw) {
      for (const a of fw.getAnimations({ subtree: true })) {
        if (a.playState === 'running' && a.effect.getComputedTiming().duration > 0) seen.moving.add((a.animationName || a.transitionProperty) + ' ' + a.effect.target.className);
      }
      seen.streams.add([...fw.querySelectorAll('.fw-stream > path')].map(p => p.getAttribute('d')).join('|'));
    }
    requestAnimationFrame(look);
  };
  look();
}"""
SEEN = "() => { const s = window.__seen; s.on = false; return { moving: [...s.moving], streams: s.streams.size, frames: s.frames }; }"


class TestMotion:
    @pytest.mark.parametrize("reduced", [True, False], ids=["reduced", "normal"])
    def test_with_reduced_motion_nothing_moves_and_the_stream_is_drawn_at_once(
        self, url, make_page, reduced
    ):
        """The normal case is the control: the same watch does see the page move."""
        earn(url, "2026-08-04", "2026-09-29")
        spend(url, "2026-09-20", 219, "equipment", "Monitor")
        page = make_page(url, reduced=reduced)
        expect(page.locator(".fw-stream > path")).to_have_count(3)
        settled(page)
        page.evaluate(WATCH)
        page.locator("#fw-spent .fw-pay[aria-label*=Monitor]").click()
        said(page, "Equipment, Monitor paid")
        open_group(page, "equipment")
        page.get_by_test_id("fw-in").click()
        add_form(page, what="Desk lamp", amount="80")
        save(page)
        expect(total(page, "spent")).to_have_text("€299.00")
        settled(page)
        got = page.evaluate(SEEN)
        assert got["frames"] > 5, got
        if reduced:
            assert got["moving"] == [], got
            # before, the monitor paid, and the lamp: three pictures and none in between
            assert got["streams"] <= 3, got
        else:
            assert got["moving"] and got["streams"] > 5, got


# ── the keyboard ──────────────────────────────────────────────────────────────

ON = """() => { const e = document.activeElement, r = e.closest('[data-fw]');
  return [r ? r.dataset.fw : '', (e.getAttribute('aria-label') || e.textContent).trim().replace(/\\s+/g, ' ')].filter(Boolean).join(' > '); }"""


def _tab_stops(page) -> list[str]:
    """What Tab stops at from the title of the page to its end."""
    page.evaluate(
        "() => { const h = document.querySelector('.page-head h2'); h.tabIndex = -1; h.focus(); }"
    )
    stops = []
    for _ in range(80):
        page.keyboard.press("Tab")
        inside = page.evaluate(
            "() => !!document.activeElement.closest('section[aria-label=Freelance]')"
        )
        if not inside:
            return stops
        stops.append(page.evaluate(ON))
    raise AssertionError(f"Tab never left the page: {stops}")


class TestTheKeyboard:
    def _data(self, url) -> dict[str, int]:
        src = earn(url, "2026-02-10", "2026-08-04")
        pay_tax(url, "Q1", 190, "2026-04-10")
        return {
            "src": src,
            "due": spend(url, "2026-09-20", 60, "gestoria", "September"),
            "paid": spend(url, "2026-09-02", 19, paid_on="2026-09-02"),
        }

    def test_tab_reaches_every_action_and_nothing_that_is_folded(self, url, make_page):
        ids = self._data(url)
        page = make_page(url)
        shut = [
            "Freelance options",
            "Export",
            "Previous year",
            "Next year",
            "In €2,000.00",
            "Set start date",
            "tax:2026-Q3 > Q3 · form 130by Oct 20",
            "tax:2026-Q3 > Mark paid: Q3 · form 130",
            "tax:2026-Q3 > Count Q3 · form 130",
            "tax:2026-year > Count Renta 2026",
            "tax:2026-Q1 > Mark as not paid: Q1 · form 130",
            "tax:2026-Q1 > Q1 · form 130paid Apr 10",
            "tax:2026-Q1 > Count Q1 · form 130",
            f"exp:{ids['due']} > Gestoría, SeptemberSep 20",
            f"exp:{ids['due']} > Mark paid: Gestoría, September",
            f"exp:{ids['due']} > Count Gestoría, September, Sep 20",
            "spent:software > Software€19.00",
            "spent:software > Count Software",
            "+ Add expense",
            "Calculator",
        ]
        stops = _tab_stops(page)
        assert [re.sub("Set start date$", "Set start date", s) for s in stops] == [
            *shut[:4],
            stops[4],
            *shut[5:],
        ], stops
        assert stops[4].startswith("In")
        # opened, what they hold is reached too
        open_group(page, "software")
        page.get_by_test_id("fw-in").click()
        settled(page)
        more = [s for s in _tab_stops(page) if s not in stops]
        assert more == [
            f"in:2026-08-03-{ids['src']} > Pay out: Week 32",
            f"in:2026-02-09-{ids['src']} > Pay out: Week 7",
            f"exp:{ids['paid']} > Editor Sep 2€19.00",
            "spent:software > Count Software, Editor, Sep 2",
        ], more

    @pytest.mark.parametrize("key", ["Enter", "Space"])
    def test_every_action_answers_to_the_key(self, url, make_page, key):
        ids = self._data(url)
        page = make_page(url)

        def press(locator) -> None:
            locator.focus()
            expect(locator).to_be_focused()
            page.keyboard.press(key)

        press(page.get_by_test_id("fw-in"))
        expect(page.get_by_test_id("fw-in")).to_have_attribute("aria-expanded", "true")
        press(row(page, "tax:2026-Q1").locator(".medal-btn"))
        expect(row(page, "tax:2026-Q1").locator(".fw-pay")).to_have_count(1)
        press(row(page, "tax:2026-Q3").locator(".fw-pay"))
        expect(row(page, "tax:2026-Q3")).to_contain_text("paid Oct 10")
        press(row(page, "tax:2026-Q3").locator(".fw-t"))
        expect(page.get_by_test_id("fw-tax-form")).to_be_visible()
        press(page.locator(".fw-form").get_by_role("button", name="Cancel"))
        expect(form(page)).to_have_count(0)
        expect(
            row(page, "tax:2026-Q3").locator(".fw-t")
        ).to_be_focused()  # it comes back to its row
        press(row(page, f"exp:{ids['due']}").locator(".fw-pay"))
        # what was paid went to its group: the focus goes there, not to the top of the page
        expect(row(page, "spent:gestoria").locator(".fw-gh")).to_be_focused()
        press(row(page, "spent:gestoria").locator(".fw-gh"))
        line = page.locator(f'.fw-line[data-fw="exp:{ids["due"]}"]')
        expect(line).to_be_visible()
        press(line)
        expect(form(page)).to_be_visible()
        press(page.locator(".fw-form .fw-more"))
        expect(field(page, "ded")).to_be_visible()
        press(page.locator(".fw-form .fw-del"))
        said(page, "Expense deleted")
        press(page.get_by_test_id("fw-calc-btn"))
        expect(page.get_by_test_id("fl-calc")).to_be_visible()
        press(page.get_by_role("button", name="Previous year"))
        expect(page.get_by_test_id("fw")).to_have_attribute("data-year", "2025")
        press(page.get_by_role("button", name="Next year"))
        expect(page.get_by_test_id("fw")).to_have_attribute("data-year", "2026")
        press(page.get_by_test_id("fw-ask-start").get_by_role("button"))
        expect(page.locator("#tax-start")).to_be_focused()


# ── the head ──────────────────────────────────────────────────────────────────


class TestTheHead:
    def test_export_is_the_menu_of_year_with_the_two_freelance_files(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        button = page.locator(".page-head").get_by_role("button", name="Export")
        menu = page.locator("#fl-export-menu")
        expect(menu).to_be_hidden()
        button.click()
        items = menu.get_by_role("menuitem")
        expect(items).to_have_text(["Freelance CSV", "Payouts CSV"])  # it is drawn a moment after
        with page.expect_download() as dl:
            items.first.click()
        assert dl.value.suggested_filename == "kronos_freelance.csv"
        expect(menu).to_be_hidden()
        # by the keyboard: down opens it, up from the first goes to the last, Escape gives the focus back
        button.focus()
        page.keyboard.press("ArrowDown")
        expect(items.first).to_be_focused()
        page.keyboard.press("ArrowUp")
        expect(items.last).to_be_focused()
        page.keyboard.press("Escape")
        expect(menu).to_be_hidden()
        expect(button).to_be_focused()

    def test_the_two_icon_buttons_have_a_name_and_a_tooltip(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url)
        for name in ("Freelance options", "Export"):
            button = page.locator(".page-head").get_by_role("button", name=name, exact=True)
            expect(button).to_have_attribute("title", name)
            assert button.inner_text().strip() == ""


# ── history ───────────────────────────────────────────────────────────────────


class TestHistory:
    def test_each_write_is_one_entry_and_can_be_undone_there(self, url, make_page):
        earn(url, "2026-08-04")
        monitor = spend(url, "2026-09-20", 219, "equipment", "Monitor")
        page = make_page(url)
        newest = lambda: api(url, "GET", "/api/history?limit=1")[0]["id"]  # noqa: E731
        first = newest()

        def wrote(label: str) -> None:
            nonlocal first
            sets = api(url, "GET", "/api/history?limit=10")
            assert [s["label"] for s in sets if s["id"] > first] == [label]
            first = newest()

        pay(page, "tax:2026-Q3")
        said(page, "Q3 · form 130 paid")
        wrote("Marked a tax as paid")
        row(page, "tax:2026-Q3").locator(".medal-btn").click()
        said(page, "Q3 · form 130 not paid")
        wrote("Marked a tax as not paid")
        pay(page, f"exp:{monitor}")
        said(page, "Equipment, Monitor paid")
        wrote("Changed an expense")
        open_expense(page, f"exp:{monitor}", "equipment")
        page.locator(".fw-del").click()
        said(page, "Expense deleted")
        wrote("Removed an expense")
        add_form(page, what="Desk lamp", amount="80")
        save(page)
        said(page, "Expense added")
        wrote("Added an expense")
        # and there it is in Settings > History, with its Undo
        page.evaluate("() => Alpine.$data(document.querySelector('main')).go('settings')")
        page.locator(".settings-group-btn", has_text="General").click()
        top = page.get_by_test_id("history").locator(".led-plate").first
        expect(top.locator("b")).to_have_text("Added an expense")
        top.get_by_role("button", name="Undo").click()
        expect(
            page.get_by_test_id("history").locator(".led-plate").first.locator("b")
        ).to_have_text("Undo: Added an expense")
        assert expenses(url) == []


# ── at every width ────────────────────────────────────────────────────────────

WIDTHS = [320, 375, 768, 1024, 1279, 1280]

# What sticks out: the page itself, a text past the edge of the window or of the box it is in.
OUTSIDE = """() => {
  const bad = [], w = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth > w) bad.push(['h-scroll', document.documentElement.scrollWidth]);
  const seen = e => e.checkVisibility({ visibilityProperty: true, opacityProperty: true }) && !e.closest('[inert]');
  for (const e of document.querySelectorAll('.fw *')) {
    if (!seen(e) || e.closest('svg, .odo')) continue;
    const own = [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (!own && !e.matches('.fw-sum')) continue;
    const r = document.createRange(); r.selectNodeContents(e);
    const t = e.matches('.fw-sum') ? e.querySelector('.odo').getBoundingClientRect() : r.getBoundingClientRect();
    const home = e.closest('.fw-mouth, .fw-row, .fw-line, .fw-form, .fw-panel, .fw') .getBoundingClientRect();
    const slack = e.matches('.fw-mouth .fw-sum') ? 2.5 : 1;  // of the 6px between two mouths
    if (t.width && (t.left < Math.max(0, home.left - slack) || t.right > Math.min(w, home.right + slack))) {
      bad.push([e.className || e.tagName, e.textContent.trim().slice(0, 40), Math.round(t.left), Math.round(t.right), 'in', Math.round(home.left), Math.round(home.right)]);
    }
  }
  return bad;
}"""


# The words drawn on more than one line: "RE/TA". A name of 120 letters may break; these have room.
BROKEN = """() => {
  const bad = [];
  for (const e of document.querySelectorAll('.fw *')) {
    if (!e.checkVisibility({ visibilityProperty: true }) || e.closest('svg, .odo, [inert]')) continue;
    for (const n of e.childNodes) {
      if (n.nodeType !== 3) continue;
      for (const m of n.textContent.matchAll(/\\S+/g)) {
        const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
        const tops = new Set([...r.getClientRects()].filter(x => x.width > 0).map(x => Math.round(x.top)));
        if (tops.size > 1) bad.push(m[0]);
      }
    }
  }
  return bad;
}"""


def every_list(page) -> list[str]:
    """The lists to look at: the three at once from 1280px, one after the other below it."""
    return [""] if page.viewport_size["width"] >= 1280 else ["tax", "spent", "yours"]


class TestAtEveryWidth:
    @pytest.mark.parametrize("width", WIDTHS)
    def test_hundreds_of_thousands_of_euros_fit(self, url, make_page, width):
        src = a_source(url, rate=4321.5)
        earn(url, *MONDAYS, source=src, hours=20)  # 605,010.00
        earn(url, "2026-02-10", source=src, hours=20)  # and 86,430.00 in the first quarter
        spend(url, "2026-09-20", 123456.78, "equipment", "Machine")
        spend(url, "2026-09-21", 111111.11, "software", "Licences", paid_on="2026-09-21")
        page = make_page(url, (width, 900), reduced=True)
        expect(total(page, "in")).to_have_text("€691,440.00")
        page.get_by_test_id("fw-in").click()
        for mouth in every_list(page):
            if mouth:
                page.get_by_test_id(f"fw-{mouth}").click()
            if mouth in ("", "spent"):
                open_group(page, "software")
            settled(page)
            assert not (bad := page.evaluate(OUTSIDE)), (mouth, bad)

    @pytest.mark.parametrize("width", WIDTHS)
    def test_a_name_of_120_letters_without_a_space_fits(self, url, make_page, width):
        earn(url, "2026-08-04")
        due = spend(url, "2026-09-20", 60, "gestoria", "W" * 120)
        paid = spend(url, "2026-09-21", 1234.56, "software", "M" * 120, paid_on="2026-09-21")
        page = make_page(url, (width, 900), reduced=True)
        if width < 1280:
            page.get_by_test_id("fw-spent").click()
        open_group(page, "software")
        settled(page)
        assert not (bad := page.evaluate(OUTSIDE)), bad
        for opener in (row(page, f"exp:{due}").locator(".fw-t"), page.locator(f'.fw-line[data-fw="exp:{paid}"]')):  # fmt: skip
            opener.click()
            form(page).wait_for()
            settled(page)
            assert not (bad := page.evaluate(OUTSIDE)), bad
        # and in the toast
        save(page)
        page.locator(".save-ribbon.ribbon-show").wait_for()
        assert not (bad := page.evaluate(OUTSIDE)), bad

    @pytest.mark.parametrize("width", [*WIDTHS, 820, 960])
    def test_no_word_of_an_ordinary_year_is_broken(self, url, make_page, width):
        earn(url, "2026-02-10", "2026-05-12", "2026-08-04")
        spend(url, "2026-09-20", 219.5, "equipment", "Monitor")
        spend(url, "2026-09-02", 1234.56, paid_on="2026-09-02")
        page = make_page(url, (width, 900), reduced=True)
        for mouth in every_list(page):
            if mouth:
                page.get_by_test_id(f"fw-{mouth}").click()
            if mouth in ("", "spent"):
                open_group(page, "software")
            settled(page)
            assert not (bad := page.evaluate(BROKEN)), (mouth, bad)

    def test_the_check_can_fail(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url, PHONE, reduced=True)
        settled(page)
        assert not page.evaluate(OUTSIDE) and not page.evaluate(BROKEN)
        page.add_style_tag(content=".fw-mouth .fw-sum { font-size: 3rem !important; }")
        assert page.evaluate(OUTSIDE)
        page.add_style_tag(content=".fw-t { flex: none !important; width: 1.2rem; }")
        assert "Renta" in page.evaluate(BROKEN)


class TestOnAPhone:
    def test_an_expense_that_becomes_reta_takes_the_page_to_tax_and_back(self, url, make_page):
        """One list at a time: the page follows the row to the list it went to."""
        earn(url, "2026-08-04")
        page = make_page(url, PHONE)
        page.get_by_test_id("fw-spent").click()
        add_form(page, category="RETA", what="September", amount="88.56")
        save(page)
        said(page, "Expense added")
        expect(page.locator("#fw-tax")).to_be_visible()
        expect(page.locator("#fw-spent")).to_be_hidden()
        expect(row(page, "tax:reta").locator(".fw-gh")).to_be_focused()
        expect(total(page, "tax")).to_have_text("€488.56")
        page.locator("#fw-tax .fw-line", has_text="September").click()
        page.locator(".fw-cats").get_by_role("radio", name="Software").click()
        save(page)
        said(page, "Expense saved")
        expect(page.locator("#fw-spent .fw-line", has_text="September")).to_be_visible()
        expect(total(page, "spent")).to_have_text("€88.56")
        expect(total(page, "tax")).to_have_text("€400.00")

    @pytest.mark.parametrize("width", [320, 375, 1279])
    def test_one_list_at_a_time_and_tax_first(self, url, make_page, width):
        earn(url, "2026-08-04")
        page = make_page(url, (width, 812))
        lists = {m: page.locator(f"#fw-{m}") for m in ("tax", "spent", "yours")}
        shown = "tax"
        for mouth in ("tax", "spent", "yours", "tax"):
            if mouth != shown:
                page.get_by_test_id(f"fw-{mouth}").click()
                shown = mouth
            for name, box in lists.items():
                expect(box).to_be_visible(visible=name == mouth)
                expect(page.get_by_test_id(f"fw-{name}")).to_have_attribute(
                    "aria-expanded", str(name == mouth).lower()
                )
            expect(page.get_by_test_id(f"fw-{mouth}")).to_be_enabled()

    def test_from_1280_the_three_show_and_the_mouths_are_not_buttons_to_press(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url, (1280, 900))
        for mouth in ("tax", "spent", "yours"):
            expect(page.locator(f"#fw-{mouth}")).to_be_visible()
            expect(page.get_by_test_id(f"fw-{mouth}")).to_be_disabled()
            assert page.get_by_test_id(f"fw-{mouth}").get_attribute("aria-expanded") is None
        # turned: the page goes from one to the other without a reload, the stream with it
        settled(page)
        wide = paths(page)
        page.set_viewport_size({"width": 1279, "height": 900})
        expect(page.locator("#fw-spent")).to_be_hidden()
        expect(page.get_by_test_id("fw-spent")).to_be_enabled()
        wait_until(page, lambda: paths(page) != wide, "the stream was not drawn again")
        page.set_viewport_size({"width": 1280, "height": 900})
        expect(page.locator("#fw-spent")).to_be_visible()
        expect(page.get_by_test_id("fw-spent")).to_be_disabled()

    @pytest.mark.parametrize("reduced", [False, True], ids=["motion", "reduced"])
    @pytest.mark.parametrize("how", ["finger", "mouse"])
    def test_a_press_on_add_at_the_foot_of_the_screen_is_not_lost(
        self, url, make_page, how, reduced
    ):
        """The tab bar steps aside while a field has the focus. The press takes the focus away, the bar
        comes back under the finger, and the press must still be the button's."""
        earn(url, "2026-08-04")
        page = make_page(url, PHONE, reduced=reduced, touch=how == "finger")
        page.get_by_test_id("fw-spent").click()
        add_form(page, what="Desk lamp", amount="80")
        expect(field(page, "amount")).to_be_focused()
        settled(page)  # the form has finished opening: until then the button is on the move
        button = page.locator(".fw-form button[type=submit]")
        button.evaluate("e => scrollBy(0, e.getBoundingClientRect().bottom - innerHeight + 8)")
        settled(page)
        box = button.bounding_box()
        assert PHONE[1] - 60 < box["y"] < PHONE[1] - 20, box  # where the bar will be
        at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        if how == "finger":
            page.touchscreen.tap(*at)
        else:
            page.mouse.click(*at, delay=90)  # as long as a hand keeps the button down
        said(page, "Expense added")
        assert len(expenses(url)) == 1

    def test_paying_adding_and_undoing_there(self, url, make_page):
        earn(url, "2026-08-04")
        page = make_page(url, PHONE)
        pay(page, "tax:2026-Q3")
        expect(row(page, "tax:2026-Q3")).to_contain_text("paid Oct 10")
        page.get_by_test_id("fw-spent").click()
        add_form(page, what="Desk lamp", amount="80")
        save(page)
        said(page, "Expense added")
        expect(page.locator(".fw-line", has_text="Desk lamp")).to_be_visible()
        undo(page)
        expect(total(page, "spent")).to_have_text("€0.00")
        # the list that was open stays open
        expect(page.locator("#fw-spent")).to_be_visible()
        assert expenses(url) == [] and len(payments(url)) == 1


# ── over the end of the year ──────────────────────────────────────────────────


class TestInJanuary:
    def test_what_last_year_left_is_on_the_page_of_this_one(self, jan, make_page):
        earn(jan, "2026-08-04", "2026-11-03")
        pay_tax(jan, "Q3", 190, "2026-10-10")
        tax_year(jan, start_date="2026-12-01", tarifa_plana=True)
        page = make_page(jan, now=JANUARY)
        expect(page.locator(".year-step-v")).to_have_text("2027")
        expect(page.locator("#fw-tax .fw-eng")).to_have_text(["From 2026", "2027"])
        # January's cuota is a cost of the first quarter, so it has a 130, of nothing so far
        expect(row(page, "tax:2027-Q1").locator(".metric")).to_have_text("€0.00")
        # 2,000 in the year: the fourth 130 is 20 % of 95 % of it, December's cuota off, less the 190 paid
        q4 = round((2000 - 88.56) * 0.95 * 0.2 - 190, 2)
        expect(row(page, "tax:2026-Q4")).to_contain_text("by Feb 1")
        expect(row(page, "tax:2026-Q4").locator(".metric")).to_have_text(f"€{q4:.2f}")
        expect(row(page, "tax:2026-year")).to_contain_text("by Jun 30")
        expect(row(page, "exp:reta-2026-12-31")).to_contain_text("Dec 31, 2026")
        # the figures are this year's alone: nothing in, and January's cuota
        for mouth, text in (("in", "€0.00"), ("tax", "€88.56"), ("spent", "€0.00"), ("yours", "-€88.56")):  # fmt: skip
            expect(total(page, mouth)).to_have_text(text)
        # neither is late: their days have not passed
        assert page.locator(".fw .is-late").count() == 0
        pay(page, "exp:reta-2026-12-31")
        said(page, "RETA, December paid")
        (saved,) = expenses(jan)
        assert (saved["date"], saved["paid_on"]) == ("2026-12-31", "2026-12-31")
        pace(page, 600)  # it comes up to where the RETA was: sooner, it is a double tap
        pay(page, "tax:2026-Q4")
        said(page, "Q4 · form 130 paid")
        expect(row(page, "tax:2026-Q4")).to_have_count(0)
        # with nothing carried any more, the year needs no name
        pace(page, 600)
        pay(page, "tax:2026-year")
        said(page, "Renta 2026 paid")
        expect(page.locator("#fw-tax .fw-eng")).to_have_text(["To pay"])
        go_to_year(page, 2026)
        expect(row(page, "tax:2026-Q4")).to_contain_text("paid Jan 5, 2027")
        expect(row(page, "tax:reta").locator(".metric").first).to_have_text("€88.56")

    def test_an_expense_of_december_added_in_january_takes_the_page_back(self, jan, make_page):
        earn(jan, "2026-11-03")
        page = make_page(jan, now=JANUARY)
        add_form(page, what="Desk lamp", amount="80", date="2026-12-30")
        save(page)
        said(page, "Expense added")
        expect(page.get_by_test_id("fw")).to_have_attribute("data-year", "2026")
        expect(total(page, "spent")).to_have_text("€80.00")

    def test_a_week_across_the_two_years_is_a_part_in_each(self, jan, make_page):
        earn(jan, "2026-12-29", hours=3)
        earn(jan, "2027-01-02", hours=2)
        page = make_page(jan, now=JANUARY)
        for year, amount in ((2027, "€200.00"), (2026, "€300.00")):
            go_to_year(page, year)
            expect(total(page, "in")).to_have_text(amount)
            if page.get_by_test_id("fw-in").get_attribute("aria-expanded") == "false":
                page.get_by_test_id("fw-in").click()
            rows = page.locator("#fw-weeks .fw-row")
            expect(rows).to_have_count(1)
            expect(rows).to_contain_text("Week 53")
            expect(rows).to_contain_text(amount)
