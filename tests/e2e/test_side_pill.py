"""E2E: one Employee/Freelance pill for the whole app (UI_GUIDE.md, "Page anatomy").

Weeks and Year both have the pill and it is one choice: what is picked on one is picked on the
other, and it is kept in the browser (`kronos.side`). The pages with one side do not draw it,
and with no income source there is no pill and the employee side is shown whatever is stored.
"""

from __future__ import annotations

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import HASH_OF

pytestmark = pytest.mark.e2e

ONE_SIDE = ["dashboard", "plan", "log", "tasks", "freelance", "settings"]


def _clear(base_url) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")


@pytest.fixture
def with_source(base_url):
    _clear(base_url)
    with httpx.Client(base_url=base_url) as c:
        r = c.post(
            "/api/freelance/sources",
            json={"name": "Northwind", "hourly_rate": 60, "currency": "EUR"},
        )
        assert r.status_code == 201, r.text
    yield
    _clear(base_url)


@pytest.fixture
def no_source(base_url):
    _clear(base_url)
    yield
    _clear(base_url)


def _go(page, base_url, tab: str) -> None:
    page.goto(f"{base_url}/#{HASH_OF.get(tab, tab)}")
    page.wait_for_selector("main .page-head", timeout=5000)


def _radio(page, name: str):
    return page.locator("main .page-head .hm-switch").get_by_role("radio", name=name)


def _stored(page):
    return page.evaluate("localStorage.getItem('kronos.side')")


def _first_visit_is_employee(page) -> None:
    expect(_radio(page, "Employee")).to_have_attribute("aria-checked", "true")
    expect(_radio(page, "Freelance")).to_have_attribute("aria-checked", "false")


def test_freelance_chosen_on_year_is_freelance_on_weeks_and_after_a_reload(
    page, base_url, with_source
):
    _go(page, base_url, "analytics")
    _first_visit_is_employee(page)
    _radio(page, "Freelance").click()
    expect(_radio(page, "Freelance")).to_have_attribute("aria-checked", "true")
    assert _stored(page) == "freelance"

    page.locator("main").evaluate("() => { location.hash = '#weeks'; }")
    page.wait_for_function("document.querySelector('main .page-head h2').innerText === 'Weeks'")
    expect(_radio(page, "Freelance")).to_have_attribute("aria-checked", "true")
    expect(_radio(page, "Employee")).to_have_attribute("aria-checked", "false")
    # the page behind it follows: the PDF button is the freelance one
    expect(page.locator("main .page-head .pdf-btn")).to_have_attribute(
        "title", "Printable freelance timesheet"
    )

    page.reload()
    page.wait_for_selector("main .page-head", timeout=5000)
    expect(_radio(page, "Freelance")).to_have_attribute("aria-checked", "true")
    _go(page, base_url, "analytics")
    expect(_radio(page, "Freelance")).to_have_attribute("aria-checked", "true")


def test_and_the_other_way_round_weeks_to_year(page, base_url, with_source):
    _go(page, base_url, "days")
    _radio(page, "Freelance").click()
    expect(_radio(page, "Freelance")).to_have_attribute("aria-checked", "true")
    _radio(page, "Employee").click()
    expect(_radio(page, "Employee")).to_have_attribute("aria-checked", "true")
    assert _stored(page) == "employee"
    _radio(page, "Freelance").click()

    page.locator("main").evaluate("() => { location.hash = '#year'; }")
    page.wait_for_function("document.querySelector('main .page-head h2').innerText === 'Year'")
    expect(_radio(page, "Freelance")).to_have_attribute("aria-checked", "true")
    # both copies of the pill on Year say the same
    assert [
        t.strip() for t in page.locator("main .hm-switch [aria-checked=true]").all_inner_texts()
    ] == ["Freelance"] * page.locator("main .hm-switch").count()

    page.reload()
    page.wait_for_selector("main .page-head", timeout=5000)
    expect(_radio(page, "Freelance")).to_have_attribute("aria-checked", "true")


@pytest.mark.parametrize("tab", ONE_SIDE)
def test_a_page_with_one_side_has_no_pill(page, base_url, with_source, tab):
    _go(page, base_url, tab)
    page.wait_for_function("Alpine.$data(document.querySelector('main')).sources.length > 0")
    assert page.locator("main .hm-switch").count() == 0, tab


def test_the_knob_slides_to_the_other_half(page, base_url, with_source):
    _go(page, base_url, "days")
    pill = page.locator("main .page-head .hm-switch")
    knob = (
        "p => { const m = getComputedStyle(p, '::before').transform;"
        " return m === 'none' ? 0 : +m.split(',')[4]; }"
    )
    pill.wait_for()
    assert pill.evaluate(knob) == 0
    _radio(page, "Freelance").click()
    half = pill.evaluate("p => p.clientWidth / 2")
    page.wait_for_function(
        "([p, half]) => { const m = getComputedStyle(p, '::before').transform;"
        " return m !== 'none' && Math.abs(+m.split(',')[4] - half) < 1; }",
        arg=[pill.element_handle(), half],
    )
    _radio(page, "Employee").click()
    page.wait_for_function(
        "p => { const m = getComputedStyle(p, '::before').transform;"
        " return m === 'none' || +m.split(',')[4] === 0; }",
        arg=pill.element_handle(),
    )


@pytest.mark.parametrize("tab", ["days", "analytics"])
def test_with_no_income_source_there_is_no_pill_and_employee_is_shown_whatever_is_stored(
    page, base_url, no_source, tab
):
    page.add_init_script("localStorage.setItem('kronos.side', 'freelance')")
    _go(page, base_url, tab)
    page.wait_for_function("Alpine.$data(document.querySelector('main')).entries !== undefined")
    assert page.locator("main .hm-switch").count() == 0
    mode = page.evaluate("Alpine.$data(document.querySelector('main')).daysMode")
    heat = page.evaluate("Alpine.$data(document.querySelector('main')).hmMode")
    assert (mode, heat) == ("employee", "employee")
    if tab == "days":
        assert page.locator("main .pdf-btn").get_attribute("title") == "Printable timesheet"
    # what was stored is left as it was
    assert _stored(page) == "freelance"
