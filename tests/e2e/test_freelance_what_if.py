# ruff: noqa: E501
"""E2E: the eye of every row of Tax and Spent, that leaves it out to see what would be yours.

It is a question, not a change: the figures of the page move and nothing is written. The data and the
clock are those of test_freelance_flow.py (10 October 2026): EUR 1,000 in the third quarter, of which
400 are held (a 130 of 190 less what the expenses take off it, the return is the rest) and 600 are left.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from .conftest import settled, stays, wait_until
from .test_freelance_flow import (  # noqa: F401  (fixtures)
    BROKEN,
    MONDAYS,
    OUTSIDE,
    PHONE,
    a_source,
    api,
    earn,
    every_list,
    expenses,
    field,
    fill_of,
    flow,
    flow_url,
    form,
    go_to_year,
    jan,
    january_url,
    make_page,
    open_expense,
    open_group,
    paths,
    pay_tax,
    row,
    said,
    save,
    spend,
    tax_year,
    total,
    undo,
    url,
)

pytestmark = pytest.mark.e2e


def eye(page, key: str):
    """The eye of a row, of a group (`spent:software`) or of a line inside a group."""
    line = page.locator(f'.fw-line-box:has(> .fw-line[data-fw="{key}"]) > .fw-eye')
    return line if line.count() else row(page, key).locator(".fw-eye").first


def figures(page, *, tax: str, spent: str, yours: str, gain: str = "") -> None:
    expect(total(page, "tax")).to_have_text(tax)
    expect(total(page, "spent")).to_have_text(spent)
    expect(total(page, "yours")).to_have_text(yours)
    expect(page.get_by_test_id("fw-gain")).to_have_text(gain)
    expect(page.get_by_test_id("fw-all")).to_be_visible(visible=gain != "")


def pressed(page, key: str, state: str) -> None:
    expect(eye(page, key)).to_have_attribute("aria-pressed", state)


@pytest.fixture
def desk(url):  # noqa: F811
    """1,000 in, 400 held; a laptop, a RAM and a licence paid, a lamp to pay: 380 spent, 220 left."""
    earn(url, "2026-08-04")
    return {
        "url": url,
        "laptop": spend(url, "2026-07-02", 199.99, "equipment", "Laptop", paid_on="2026-07-02"),
        "ram": spend(url, "2026-07-03", 100.01, "equipment", "RAM", paid_on="2026-07-03"),
        "app": spend(url, "2026-07-04", 50, "software", "Editor", paid_on="2026-07-04"),
        "lamp": spend(url, "2026-07-05", 30, "other", "Lamp"),
    }


ALL = {"tax": "€400.00", "spent": "€380.00", "yours": "€220.00"}


class TestLeavingOut:
    def test_the_laptop_goes_to_what_is_yours_and_comes_back(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        laptop = f"exp:{desk['laptop']}"
        open_group(page, "equipment")
        figures(page, **ALL)
        pressed(page, laptop, "true")
        eye(page, laptop).click()
        figures(page, tax="€400.00", spent="€180.01", yours="€419.99", gain="+€199.99")
        pressed(page, laptop, "false")
        line = page.locator(f'.fw-line[data-fw="{laptop}"]')
        expect(line).to_have_class(re.compile("is-off"))
        expect(line.locator(".metric")).to_have_text("€199.99")  # still said, struck through
        eye(page, laptop).click()
        figures(page, **ALL)
        pressed(page, laptop, "true")
        expect(line).not_to_have_class(re.compile("is-off"))

    def test_nothing_is_written_or_asked(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        before = flow(desk["url"]), expenses(desk["url"])
        settled(page)
        asked = []
        page.on("request", lambda r: asked.append(f"{r.method} {r.url}"))
        for key in ("spent:equipment", f"exp:{desk['lamp']}", "tax:2026-Q3", "tax:2026-year"):
            eye(page, key).click()
        page.get_by_test_id("fw-all").click()
        stays(page, 300, "an eye asks the server for nothing")
        assert asked == []
        assert (flow(desk["url"]), expenses(desk["url"])) == before

    def test_tax_and_spent_together_and_count_all(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        # the 130: 20 % of 95 % of what is left of 1,000 after the four expenses (117.80)
        eye(page, "tax:2026-Q3").click()
        figures(page, tax="€282.20", spent="€380.00", yours="€337.80", gain="+€117.80")
        eye(page, "tax:2026-year").click()
        figures(page, tax="€0.00", spent="€380.00", yours="€620.00", gain="+€400.00")
        eye(page, "spent:software").click()
        figures(page, tax="€0.00", spent="€330.00", yours="€670.00", gain="+€450.00")
        page.get_by_test_id("fw-all").click()
        figures(page, **ALL)
        expect(page.locator(".fw .is-off")).to_have_count(0)
        expect(page.get_by_test_id("fw-calc-btn")).to_be_focused()  # its own button has gone

    def test_everything_out_leaves_what_came_in(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        for e in page.locator(
            ".fw-item > .fw-row > .fw-eye, .fw-item > .fw-line-box > .fw-eye"
        ).all():
            e.click()
        figures(page, tax="€0.00", spent="€0.00", yours="€1,000.00", gain="+€780.00")
        # one branch: all that came in is yours
        wait_until(page, lambda: len(paths(page)) == 1, lambda: f"{len(paths(page))} branches")

    def test_a_group_goes_whole_in_part_and_whole_again(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        head = row(page, "spent:equipment").locator(".fw-gh")
        open_group(page, "equipment")
        eye(page, "spent:equipment").click()
        figures(page, tax="€400.00", spent="€80.00", yours="€520.00", gain="+€300.00")
        for key in ("spent:equipment", f"exp:{desk['laptop']}", f"exp:{desk['ram']}"):
            pressed(page, key, "false")
        expect(head.locator(".metric")).to_have_text("€300.00")  # what was left out, struck through
        expect(head).to_have_class(re.compile("is-off"))
        # one of them back: the group is in part, and says what counts of it
        eye(page, f"exp:{desk['ram']}").click()
        pressed(page, "spent:equipment", "mixed")
        expect(head.locator(".metric")).to_have_text("€100.01")
        expect(head).not_to_have_class(re.compile("is-off"))
        figures(page, tax="€400.00", spent="€180.01", yours="€419.99", gain="+€199.99")
        # and the eye of a group in part brings all of it back
        eye(page, "spent:equipment").click()
        pressed(page, "spent:equipment", "true")
        figures(page, **ALL)

    def test_the_groups_keep_their_place(self, desk, make_page):  # noqa: F811
        """They go by amount: one that is left out does not run from under the finger."""
        spend(desk["url"], "2026-07-06", 75, "software", "Font", paid_on="2026-07-06")
        page = make_page(desk["url"])
        order = page.locator("#fw-spent .fw-gh > .fw-t")
        expect(order).to_have_text(["Equipment", "Software"])
        open_group(page, "equipment")
        for key in ("laptop", "ram"):
            eye(page, f"exp:{desk[key]}").click()
            expect(order).to_have_text(["Equipment", "Software"])

    def test_no_row_moves_under_the_finger(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"], PHONE)
        page.get_by_test_id("fw-spent").click()
        settled(page)
        rows = "() => [...document.querySelectorAll('.fw-panel.on .fw-row')].map(r => { const b = r.getBoundingClientRect(); return [b.top + scrollY, b.height].map(Math.round); })"
        before = page.evaluate(rows)
        for key in (f"exp:{desk['lamp']}", "spent:equipment"):
            eye(page, key).click()
            expect(page.locator(".fw .is-off").first).to_be_visible()
            settled(page)
            assert page.evaluate(rows) == before, key

    def test_what_is_to_pay_and_the_medallion_follow(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        left = page.locator("[data-testid=fw-spent] .fw-left")
        expect(left).to_have_text("€30.00 to pay")
        eye(page, f"exp:{desk['lamp']}").click()
        expect(left).to_be_hidden()
        assert fill_of(page.locator("[data-testid=fw-spent] .medal")) == 1

    def test_the_coins_and_the_hour_follow(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        hour = page.get_by_test_id("fw-per-hour")
        expect(page.locator(".fw-pile i")).to_have_count(2)
        expect(hour).to_have_text(re.compile(r"€22\.00\s+per hour"))
        eye(page, "spent:equipment").click()  # 520 left, in 10 hours
        expect(page.locator(".fw-pile i")).to_have_count(5)
        expect(hour).to_have_text(re.compile(r"€52\.00\s+per hour"))


class TestARowThatIsOut:
    def test_it_cannot_be_paid(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        for key in (f"exp:{desk['lamp']}", "tax:2026-Q3"):
            item = row(page, key)
            expect(item.locator(".fw-pay")).to_be_enabled()
            eye(page, key).click()
            expect(item.locator(".fw-pay")).to_be_hidden()
            expect(item.locator(".medal-btn")).to_be_disabled()
            eye(page, key).click()
            expect(item.locator(".fw-pay")).to_be_visible()
            expect(item.locator(".fw-pay")).to_be_enabled()

    def test_a_paid_130_cannot_be_turned_back(self, url, make_page):  # noqa: F811
        earn(url, "2026-08-04")
        pay_tax(url, "Q3", 190, "2026-10-05")
        page = make_page(url)
        eye(page, "tax:2026-Q3").click()
        figures(page, tax="€210.00", spent="€0.00", yours="€790.00", gain="+€190.00")
        assert (
            fill_of(page.locator("[data-testid=fw-tax] .medal")) == 0
        )  # what is left of it is to pay
        expect(row(page, "tax:2026-Q3").locator(".medal-btn")).to_be_disabled()

    def test_edited_it_stays_out_with_its_new_amount(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        key = f"exp:{desk['laptop']}"
        open_expense(page, key, "equipment")
        eye(page, key).click()
        field(page, "amount").fill("250")
        save(page)
        said(page, "Expense saved")
        figures(page, tax="€400.00", spent="€180.01", yours="€419.99", gain="+€250.00")
        pressed(page, key, "false")

    def test_deleted_it_is_out_no_more_even_if_it_comes_back(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        key = f"exp:{desk['laptop']}"
        open_expense(page, key, "equipment")
        eye(page, key).click()
        page.locator(".fw-form .fw-del").click()
        said(page, "Expense deleted")
        figures(page, tax="€400.00", spent="€180.01", yours="€419.99")
        undo(page)
        figures(page, **ALL)

    def test_a_cuota_that_gets_saved_stays_out(self, url, make_page):  # noqa: F811
        """It had no number of its own until then: the row is another one, and the same to a person."""
        earn(url, "2026-08-04")
        tax_year(url, start_date="2026-09-01", tarifa_plana=True)
        page = make_page(url)
        cuotas = [e for e in flow(url)["tax"]["fees"] if e["expected"]]
        assert len(cuotas) == 2, cuotas
        key, amount = f"exp:reta-{cuotas[0]['date']}", cuotas[0]["amount"]
        eye(page, key).click()
        gain = f"+€{amount:.2f}"
        expect(page.get_by_test_id("fw-gain")).to_have_text(gain)
        row(page, key).locator(".fw-t").click()
        field(page, "what").fill("The first one")
        save(page)
        said(page, "Expense added")
        saved = expenses(url)
        assert [e["what"] for e in saved] == ["The first one"]
        pressed(page, f"exp:{saved[0]['id']}", "false")
        expect(page.get_by_test_id("fw-gain")).to_have_text(gain)

    def test_another_row_paid_meanwhile_leaves_it_out(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        eye(page, "spent:equipment").click()
        row(page, f"exp:{desk['lamp']}").locator(".fw-pay").click()
        said(page, "Other, Lamp paid")
        figures(page, tax="€400.00", spent="€80.00", yours="€520.00", gain="+€300.00")


class TestWhereItEnds:
    def test_another_year_and_back_counts_everything(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        eye(page, "spent:equipment").click()
        go_to_year(page, 2025)
        expect(page.get_by_test_id("fw-all")).to_be_hidden()
        go_to_year(page, 2026)
        figures(page, **ALL)

    def test_there_and_back_before_the_answer_counts_everything(self, desk, make_page):  # noqa: F811
        """The answer of the year in between is never shown, so it cannot be what counts them again."""
        page = make_page(desk["url"])
        eye(page, "spent:equipment").click()
        expect(page.get_by_test_id("fw-gain")).to_have_text("+€300.00")
        page.evaluate(
            "() => { for (const n of ['Previous', 'Next']) document.querySelector(`[aria-label='${n} year']`).click(); }"
        )
        expect(page.locator(".year-step-v")).to_have_text("2026")
        figures(page, **ALL)

    def test_another_page_and_back_counts_everything(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        eye(page, "spent:equipment").click()
        expect(page.get_by_test_id("fw-gain")).to_have_text("+€300.00")
        page.evaluate("location.hash = '#year'")
        expect(page.get_by_test_id("fw")).to_have_count(0)
        page.evaluate("location.hash = '#freelance'")
        figures(page, **ALL)


class TestTheEdges:
    def test_what_last_year_left_has_no_eye(self, jan, make_page):  # noqa: F811
        """It counts in no figure of this year: there is nothing to leave out."""
        earn(jan, "2026-10-06")
        due = spend(jan, "2026-12-20", 60, "gestoria", "December")
        page = make_page(jan, now="2027-01-05T10:00:00+01:00")
        for key in ("tax:2026-Q4", "tax:2026-year", f"exp:{due}"):
            expect(row(page, key)).to_be_visible()
            expect(row(page, key).locator(".fw-eye")).to_have_count(0)

    def test_from_less_than_nothing_to_something(self, url, make_page):  # noqa: F811
        earn(url, "2026-08-04")
        spend(url, "2026-07-02", 900, "software", paid_on="2026-07-02")
        page = make_page(url)
        expect(page.locator("#fw-yours .fw-none")).to_have_text("More out than in")
        expect(page.locator(".fw-pile i")).to_have_count(0)
        eye(page, "spent:software").click()
        figures(page, tax="€400.00", spent="€0.00", yours="€600.00", gain="+€900.00")
        expect(page.locator("#fw-yours .fw-none")).to_be_hidden()
        expect(page.locator(".fw-pile i")).to_have_count(6)

    def test_a_return_that_gave_money_back_is_missed(self, url, make_page):  # noqa: F811
        earn(url, "2025-11-04")
        pay_tax(url, "Q4", 190, "2026-01-20", 2025)
        pay_tax(url, "year", -40, "2026-07-01", 2025)
        page = make_page(url, year=2025)
        figures(page, tax="€150.00", spent="€0.00", yours="€850.00")
        eye(page, "tax:2025-year").click()
        figures(page, tax="€190.00", spent="€0.00", yours="€810.00", gain="−€40.00")

    def test_without_income(self, url, make_page):  # noqa: F811
        a_source(url)
        spend(url, "2026-07-02", 100.5, "software", paid_on="2026-07-02")
        page = make_page(url)
        figures(page, tax="€0.00", spent="€100.50", yours="-€100.50")
        eye(page, "spent:software").click()
        figures(page, tax="€0.00", spent="€0.00", yours="€0.00", gain="+€100.50")
        expect(page.get_by_test_id("fw-per-hour")).to_be_hidden()

    def test_abroad_the_tax_of_the_year_and_the_social_security(self, url, make_page):  # noqa: F811
        earn(url, "2026-08-04")
        spend(url, "2026-07-02", 80, "reta", "July", paid_on="2026-07-02")
        api(url, "PUT", "/api/config", {"country": "DE"})
        page = make_page(url)
        figures(page, tax="€380.00", spent="€0.00", yours="€620.00")
        eye(page, "tax:2026-year").click()
        figures(page, tax="€80.00", spent="€0.00", yours="€920.00", gain="+€300.00")
        eye(page, "tax:reta").click()
        figures(page, tax="€0.00", spent="€0.00", yours="€1,000.00", gain="+€380.00")

    def test_cents_that_a_float_cannot_hold(self, url, make_page):  # noqa: F811
        earn(url, "2026-08-04")
        for day in range(1, 8):
            spend(url, f"2026-07-0{day}", 0.1 + day / 100, "software", f"App {day}", paid_on=f"2026-07-0{day}")  # fmt: skip
        page = make_page(url)
        figures(page, tax="€400.00", spent="€0.98", yours="€599.02")
        open_group(page, "software")
        for e in page.locator("#fw-spent .fw-sub .fw-eye").all():
            e.click()
        figures(page, tax="€400.00", spent="€0.00", yours="€600.00", gain="+€0.98")
        pressed(page, "spent:software", "false")


class TestInTheHand:
    @pytest.mark.parametrize("key", ["Enter", "Space"])
    def test_from_the_keyboard(self, desk, make_page, key):  # noqa: F811
        page = make_page(desk["url"])
        it = page.get_by_role("button", name="Count Equipment", exact=True)
        it.focus()
        page.keyboard.press(key)
        expect(page.get_by_test_id("fw-gain")).to_have_text("+€300.00")
        expect(it).to_be_focused()
        expect(it).to_have_attribute("title", "Count again")
        page.keyboard.press(key)
        figures(page, **ALL)
        expect(it).to_have_attribute("title", "Leave out")

    def test_two_of_the_same_name_are_told_apart(self, url, make_page):  # noqa: F811
        earn(url, "2026-08-04")
        for day in ("2026-07-02", "2026-07-20"):
            spend(url, day, 20, "software", "Editor", paid_on=day)
        page = make_page(url)
        open_group(page, "software")
        page.get_by_role("button", name="Count Software, Editor, Jul 20").click()
        expect(page.get_by_test_id("fw-gain")).to_have_text("+€20.00")

    def test_on_a_phone_the_gain_is_in_view_from_any_list(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"], PHONE, touch=True)
        page.get_by_test_id("fw-spent").click()
        open_group(page, "equipment")
        eye(page, f"exp:{desk['laptop']}").tap()
        expect(page.get_by_test_id("fw-gain")).to_have_text("+€199.99")
        expect(page.get_by_test_id("fw-gain")).to_be_in_viewport()
        # and the list on the screen is still the one that was open
        expect(page.locator("#fw-spent")).to_be_visible()

    @pytest.mark.parametrize("size", [PHONE, (1280, 900)], ids=["375", "1280"])
    def test_an_eye_is_wide_enough_and_the_amounts_end_on_one_edge(self, desk, make_page, size):  # noqa: F811
        page = make_page(desk["url"], size)
        for mouth in every_list(page)[:2]:
            if mouth:
                page.get_by_test_id(f"fw-{mouth}").click()
            if mouth in ("", "spent"):
                open_group(page, "equipment")
            settled(page)
            boxes = [e.bounding_box() for e in page.locator(".fw-panel .fw-eye:visible").all()]
            assert boxes
            least = 44 if size == PHONE else 36
            assert all(b["width"] >= least and b["height"] >= 36 for b in boxes), boxes
            for box in ["#fw-tax", "#fw-spent"]:
                ends = page.locator(f"{box} .metric:visible").evaluate_all("l => [...new Set(l.map(e => Math.round(e.getBoundingClientRect().right)))]")  # fmt: skip
                assert len(ends) <= 1, (box, ends)

    @pytest.mark.parametrize("width", [320, 375, 768, 1279, 1280, 1440])
    def test_long_names_and_big_amounts_fit_when_out(self, url, make_page, width):  # noqa: F811
        src = a_source(url, rate=4321.5)
        earn(url, *MONDAYS, source=src, hours=20)
        spend(url, "2026-09-20", 123456.78, "equipment", "Refurbished workstation")
        spend(url, "2026-09-21", 111111.11, "software", "Licences of the workstation", paid_on="2026-09-21")  # fmt: skip
        page = make_page(url, (width, 900), reduced=True)
        for mouth in every_list(page):
            if mouth:
                page.get_by_test_id(f"fw-{mouth}").click()
            if mouth in ("", "spent"):
                open_group(page, "software")
                eye(page, "spent:software").click()
            settled(page)
            assert not (bad := page.evaluate(OUTSIDE)), (mouth, bad)
            if width > 320:  # six figures and a long name leave no room for a word there
                assert not (bad := page.evaluate(BROKEN)), (mouth, bad)

    def test_reduced_motion_strikes_at_once(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"], reduced=True)
        eye(page, "spent:equipment").click()
        moving = page.evaluate(
            "() => document.querySelector('.fw').getAnimations({ subtree: true }).filter(a => a.playState === 'running').length"
        )
        assert moving == 0
        figures(page, tax="€400.00", spent="€80.00", yours="€520.00", gain="+€300.00")

    def test_a_form_left_open_keeps_what_was_typed(self, desk, make_page):  # noqa: F811
        page = make_page(desk["url"])
        open_expense(page, f"exp:{desk['laptop']}", "equipment")
        field(page, "what").fill("Half a na")
        eye(page, "spent:software").click()
        expect(page.get_by_test_id("fw-gain")).to_have_text("+€50.00")
        expect(form(page)).to_be_visible()
        expect(field(page, "what")).to_have_value("Half a na")
