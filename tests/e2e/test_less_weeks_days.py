# ruff: noqa: E501
"""E2E: Weeks and Days say less.

Weeks: a payout row with no payout is shut behind one "Pay out" button until it is pressed; only a paid row
carries a badge; a week of the Employee side says its day count only when it is not the work week of Settings;
search is an icon that opens the field. Days: "Payouts waiting" is one chip that opens Weeks (a payout is no
longer confirmed from Days); the legend names only the colours of the month shown; the WORK badge and the
"Breaks" label are gone; the amount of a block is in its button.
"""

from __future__ import annotations

import datetime
import json
import time

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import stays

pytestmark = pytest.mark.e2e

TODAY = datetime.date.today()
MONDAY = TODAY - datetime.timedelta(days=TODAY.weekday())
LAST_MONDAY = MONDAY - datetime.timedelta(days=7)
TWO_AGO = MONDAY - datetime.timedelta(days=14)
THREE_AGO = MONDAY - datetime.timedelta(days=21)
MAIN = "Alpine.$data(document.querySelector('main'))"


def _wk(monday: datetime.date) -> str:
    return f"W{monday.isocalendar()[1]:02d}"


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        for p in c.get("/api/freelance/payouts").json():
            c.delete(f"/api/freelance/payouts/{p['id']}")
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")
        for a in c.get("/api/freelance/accounts").json():
            c.delete(f"/api/freelance/accounts/{a['id']}")


@pytest.fixture(autouse=True)
def _clean(base_url):
    _wipe(base_url)
    with httpx.Client(base_url=base_url) as c:
        c.put("/api/config", json={"daily_target_hours": 8, "work_week_days": [0, 1, 2, 3, 4]})
    yield
    _wipe(base_url)
    with httpx.Client(base_url=base_url) as c:
        c.put("/api/config", json={"work_week_days": [0, 1, 2, 3, 4]})


def _post(base_url: str, path: str, **body) -> dict:
    r = httpx.post(f"{base_url}{path}", json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()


def _account(base_url: str, name: str, currency: str = "EUR") -> int:
    return _post(base_url, "/api/freelance/accounts", name=name, currency=currency)["id"]


def _source(base_url: str, name: str, rate: float = 60, currency: str = "EUR", chain=()) -> int:
    return _post(
        base_url,
        "/api/freelance/sources",
        name=name,
        hourly_rate=rate,
        currency=currency,
        chain=list(chain),
    )["id"]


def _block(base_url: str, source_id: int, day: datetime.date | str, hours: float = 1) -> dict:
    return _post(base_url, "/api/freelance/blocks", source_id=source_id, date=str(day), hours=hours)


def _payout(base_url: str, source_id: int, monday: datetime.date, account: int, amount: float):
    return _post(
        base_url,
        "/api/freelance/payouts",
        source_id=source_id,
        week_start=monday.isoformat(),
        legs=[{"account_id": account, "amount": amount}],
    )


def _payouts(base_url: str) -> list[dict]:
    return httpx.get(f"{base_url}/api/freelance/payouts").json()


def _wait_payouts(base_url: str, n: int, timeout: float = 8.0) -> list[dict]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = _payouts(base_url)
        if len(got) == n:
            return got
        time.sleep(0.1)
    raise AssertionError(f"expected {n} payouts, the API has {_payouts(base_url)}")


def _entry(base_url: str, day: datetime.date | str, **body) -> None:
    body = {"date": str(day), "day_type": "work", **body}
    if body["day_type"] == "work":
        body.setdefault("start_time", "09:00")
        body.setdefault("end_time", "17:00")
    _post(base_url, "/api/entries", **body)


def _weeks_freelance(page, base_url: str) -> None:
    page.goto(f"{base_url}/#weeks")
    page.wait_for_selector(".page-head .hm-switch", timeout=8000)
    page.evaluate(f"() => {{ {MAIN}.daysYear = 'all'; }}")
    page.locator(".page-head .hm-switch button").nth(1).click()
    page.wait_for_selector("[data-testid='days-freelance']", timeout=5000)


def _row(page, monday: datetime.date):
    """The line of a one-source week."""
    return page.locator(f"tr.wk-row#wk-{monday.isoformat()} .wk-line.wk-main")


def _line(page, source: str):
    """The line of a source inside a week with several sources."""
    return page.locator(f"tr.wk-lines .wk-line[data-source='{source}']")


def _focused_testid(page) -> str | None:
    return page.evaluate(
        "() => document.activeElement && document.activeElement.dataset.testid || null"
    )


def _drafts(page) -> dict:
    return json.loads(page.evaluate("() => localStorage.getItem('k-pay-drafts') || '{}'"))


def _elsewhere(page) -> None:
    """A click on the page title: outside every row, on nothing that takes the focus."""
    page.locator(".page-head h2").click()


# ── W1, W2: the payout row is shut until "Pay out" ───────────────────────────────────────────


class TestShutPayoutRow:
    def test_a_row_without_a_payout_is_shut_behind_one_pay_out_button(self, page, base_url):
        acct = _account(base_url, "Bank")
        src = _source(base_url, "Local", chain=[acct])
        _block(base_url, src, LAST_MONDAY + datetime.timedelta(days=1), hours=2)
        _weeks_freelance(page, base_url)
        row = _row(page, LAST_MONDAY)
        pay = row.get_by_test_id("pay-open")
        expect(pay).to_have_count(1)
        expect(pay).to_have_text("Pay out")
        assert pay.get_attribute("aria-label") == f"Pay out Local {_wk(LAST_MONDAY)}"
        expect(row.get_by_test_id("pay-amount")).to_have_count(0)
        expect(row.get_by_test_id("pay-confirm")).to_have_count(0)
        expect(row.get_by_test_id("pay-account")).to_have_count(0)
        text = row.inner_text().lower()
        assert "estimated" not in text and "awaiting payout" not in text
        expect(page.locator(".days-table--fl .wk-tag")).to_have_count(
            0
        )  # no badge on an unpaid row
        # the figures of the row stay
        expect(row.locator(".wk-h")).to_have_text("2h")
        expect(row.locator(".wk-est")).to_have_text("€120")

    def test_only_a_paid_row_carries_a_badge_and_it_is_never_shut(self, page, base_url):
        acct = _account(base_url, "Bank")
        a = _source(base_url, "Alpha", chain=[acct])
        b = _source(base_url, "Beta", chain=[acct])
        day = LAST_MONDAY + datetime.timedelta(days=2)
        _block(base_url, a, day, hours=1)
        _block(base_url, b, day, hours=1)
        _payout(base_url, a, LAST_MONDAY, acct, 70)
        _weeks_freelance(page, base_url)
        week = page.locator(f"tr.wk-row#wk-{LAST_MONDAY.isoformat()} .wk-main")
        expect(week.locator(".wk-tag")).to_have_text("part paid out")
        paid, unpaid = _line(page, "Alpha"), _line(page, "Beta")
        expect(paid.locator(".wk-tag")).to_have_text("paid out")
        expect(paid.get_by_test_id("pay-amount")).to_have_value("70")
        expect(paid.get_by_test_id("pay-open")).to_have_count(0)
        expect(paid.get_by_test_id("pay-delete")).to_have_count(1)
        expect(unpaid.get_by_test_id("pay-open")).to_have_count(1)
        expect(unpaid.locator(".wk-tag")).to_have_count(0)
        # a week with no payout at all has no badge on its line either
        _block(base_url, a, TWO_AGO, hours=1)
        _block(base_url, b, TWO_AGO, hours=1)
        page.reload()
        page.wait_for_selector("[data-testid='days-freelance']")
        page.evaluate(f"() => {{ {MAIN}.daysYear = 'all'; }}")
        two = page.locator(f"tr.wk-row#wk-{TWO_AGO.isoformat()} .wk-main")
        expect(two).to_be_visible()
        expect(two.locator(".wk-tag")).to_have_count(0)
        assert "estimated" not in two.inner_text().lower()

    def test_pay_out_opens_the_fields_and_confirm_with_the_focus_in_the_first(self, page, base_url):
        acct = _account(base_url, "Bank")
        src = _source(base_url, "Local", chain=[acct])
        _block(base_url, src, LAST_MONDAY, hours=2)
        _weeks_freelance(page, base_url)
        row = _row(page, LAST_MONDAY)
        row.get_by_test_id("pay-open").click()
        field = row.get_by_test_id("pay-amount")
        expect(field).to_be_focused()
        expect(field).to_have_value("120")  # the billed amount, suggested
        confirm = row.get_by_role("button", name=f"Confirm the payout of Local {_wk(LAST_MONDAY)}")
        expect(confirm).to_be_enabled()
        assert "calm" in (confirm.get_attribute("class") or "")
        expect(row.get_by_test_id("pay-open")).to_have_count(0)
        assert _payouts(base_url) == []  # opening saves nothing

    def test_a_row_left_without_typing_shuts_again(self, page, base_url):
        acct = _account(base_url, "Bank")
        src = _source(base_url, "Local", chain=[acct])
        _block(base_url, src, LAST_MONDAY, hours=2)
        _weeks_freelance(page, base_url)
        row = _row(page, LAST_MONDAY)
        # Escape: shut, and the focus is back on "Pay out"
        row.get_by_test_id("pay-open").click()
        expect(row.get_by_test_id("pay-amount")).to_be_focused()
        page.keyboard.press("Escape")
        expect(row.get_by_test_id("pay-amount")).to_have_count(0)
        expect(row.get_by_test_id("pay-open")).to_be_focused()
        assert page.url.endswith("#weeks")  # Escape shut the row and did not leave the page
        # a click elsewhere: shut
        row.get_by_test_id("pay-open").click()
        expect(row.get_by_test_id("pay-amount")).to_be_focused()
        _elsewhere(page)
        expect(row.get_by_test_id("pay-open")).to_have_count(1)
        expect(row.get_by_test_id("pay-amount")).to_have_count(0)
        # typed and emptied again is nothing typed: shut on leaving
        row.get_by_test_id("pay-open").click()
        field = row.get_by_test_id("pay-amount")
        field.fill("50")
        field.fill("")
        _elsewhere(page)
        expect(row.get_by_test_id("pay-open")).to_have_count(1)
        # moving inside the row keeps it open: the field, then its account
        row.get_by_test_id("pay-open").click()
        expect(row.get_by_test_id("pay-amount")).to_be_focused()
        row.get_by_test_id("pay-account").focus()
        stays(page, 200, "the row shutting while its select has the focus")
        expect(row.get_by_test_id("pay-account")).to_be_focused()
        assert _payouts(base_url) == [] and _drafts(page) == {}

    def test_a_draft_is_never_lost_by_leaving_and_reopens_the_row_on_load(self, page, base_url):
        acct = _account(base_url, "Bank")
        src = _source(base_url, "Local", chain=[acct])
        _block(base_url, src, LAST_MONDAY, hours=2)
        _weeks_freelance(page, base_url)
        row = _row(page, LAST_MONDAY)
        row.get_by_test_id("pay-open").click()
        row.get_by_test_id("pay-amount").fill("77")
        key = f"{src}|{LAST_MONDAY.isoformat()}"
        page.wait_for_function(
            "k => JSON.parse(localStorage.getItem('k-pay-drafts') || '{}')[k]", arg=key
        )
        _elsewhere(page)  # left with a draft: stays open
        stays(page, 200, "a row with a draft shutting when left")
        expect(row.get_by_test_id("pay-amount")).to_have_value("77")
        row.get_by_test_id("pay-amount").focus()
        page.keyboard.press("Escape")  # Escape leaves the field and keeps the draft
        expect(row.get_by_test_id("pay-amount")).to_have_value("77")
        assert key in _drafts(page)
        page.reload()
        page.wait_for_selector("[data-testid='days-freelance']")
        page.evaluate(f"() => {{ {MAIN}.daysYear = 'all'; }}")
        row = _row(page, LAST_MONDAY)
        expect(row.get_by_test_id("pay-amount")).to_have_value("77")  # open by itself
        expect(row.get_by_test_id("pay-open")).to_have_count(0)
        assert _payouts(base_url) == []
        # the arrow drops the draft; the row stays open until left
        row.get_by_test_id("pay-discard").click()
        expect(row.get_by_test_id("pay-amount")).to_be_focused()
        assert key not in _drafts(page)
        _elsewhere(page)
        expect(row.get_by_test_id("pay-open")).to_have_count(1)

    def test_confirm_of_a_dollar_week_saves_what_was_typed_and_drops_the_seal_and_coins(
        self, page, base_url
    ):
        usd = _account(base_url, "Stripe", "USD")
        src = _source(base_url, "Northwind", rate=95, currency="USD", chain=[usd])
        _block(base_url, src, LAST_MONDAY + datetime.timedelta(days=1), hours=1)
        sent = []
        page.on(
            "request",
            lambda r: (
                sent.append((r.method, json.loads(r.post_data)))
                if r.url.split("?")[0].endswith("/api/freelance/payouts") and r.method == "POST"
                else None
            ),
        )
        _weeks_freelance(page, base_url)
        page.evaluate(
            "() => { window.__coins = 0; window.__seal = 0; new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(n => {"
            " if (!n.classList) return; if (n.classList.contains('coin-fly')) window.__coins++; if (n.classList.contains('seal')) window.__seal++; })))"
            ".observe(document.body, { childList: true, subtree: true }); }"
        )
        row = _row(page, LAST_MONDAY)
        expect(row.locator(".wk-est")).to_have_text("$95")
        row.get_by_test_id("pay-open").click()
        row.get_by_test_id("pay-amount").fill("95")
        confirm = row.get_by_role(
            "button", name=f"Confirm the payout of Northwind {_wk(LAST_MONDAY)}"
        )
        expect(confirm).to_be_enabled()
        confirm.click()
        got = _wait_payouts(base_url, 1)[0]
        assert (got["amount"], got["currency"]) == (95.0, "USD")
        assert sent == [
            (
                "POST",
                {
                    "source_id": src,
                    "week_start": LAST_MONDAY.isoformat(),
                    "note": None,
                    "legs": [{"account_id": usd, "amount": 95, "fixed": True}],
                },
            )
        ]
        expect(row.locator(".wk-tag")).to_have_text("paid out")
        expect(row.get_by_test_id("pay-open")).to_have_count(0)
        page.wait_for_function("() => window.__seal >= 1 && window.__coins >= 1")

    def test_a_row_of_two_accounts_opens_both_lines(self, page, base_url):
        wise = _account(base_url, "Wise")
        bank = _account(base_url, "Bank")
        src = _source(base_url, "Local", chain=[wise, bank])
        _block(base_url, src, LAST_MONDAY, hours=2)
        _weeks_freelance(page, base_url)
        row = _row(page, LAST_MONDAY)
        row.get_by_test_id("pay-open").click()
        amounts = row.get_by_test_id("pay-amount")
        expect(amounts).to_have_count(2)
        expect(amounts.nth(0)).to_be_focused()
        amounts.nth(0).fill("95")
        expect(amounts.nth(1)).to_have_value("95")  # the second follows the first
        row.get_by_role("button", name=f"Confirm the payout of Local {_wk(LAST_MONDAY)}").click()
        got = _wait_payouts(base_url, 1)[0]
        assert [(leg["account_name"], leg["amount"], leg["fixed"]) for leg in got["legs"]] == [
            ("Wise", 95.0, True),
            ("Bank", 95.0, False),
        ]

    def test_delete_shuts_the_row_and_undo_brings_the_payout_back(self, page, base_url):
        acct = _account(base_url, "Bank")
        src = _source(base_url, "Local", chain=[acct])
        _block(base_url, src, LAST_MONDAY, hours=2)
        _payout(base_url, src, LAST_MONDAY, acct, 150)
        _weeks_freelance(page, base_url)
        row = _row(page, LAST_MONDAY)
        expect(row.get_by_test_id("pay-amount")).to_have_value("150")
        expect(row.locator(".wk-tag")).to_have_text("paid out")
        row.get_by_test_id("pay-delete").click()
        _wait_payouts(base_url, 0)
        expect(
            row.get_by_test_id("pay-open")
        ).to_be_focused()  # shut, and Pay out has the focus Delete had
        expect(row.get_by_test_id("pay-amount")).to_have_count(0)
        page.locator(".save-ribbon.ribbon-show .ribbon-action").click()
        assert _wait_payouts(base_url, 1)[0]["amount"] == 150
        expect(row.locator(".wk-tag")).to_have_text("paid out")
        expect(row.get_by_test_id("pay-amount")).to_have_value("150")

    def test_ctrl_z_after_a_confirm_takes_the_payout_back_and_the_row_shuts(self, page, base_url):
        acct = _account(base_url, "Bank")
        src = _source(base_url, "Local", chain=[acct])
        _block(base_url, src, LAST_MONDAY, hours=2)
        _weeks_freelance(page, base_url)
        row = _row(page, LAST_MONDAY)
        row.get_by_test_id("pay-open").click()
        row.get_by_test_id("pay-amount").fill("130")
        row.get_by_role("button", name=f"Confirm the payout of Local {_wk(LAST_MONDAY)}").click()
        _wait_payouts(base_url, 1)
        expect(row.locator(".wk-tag")).to_have_text("paid out")
        page.evaluate("() => document.activeElement && document.activeElement.blur()")
        page.keyboard.press("Control+z")
        _wait_payouts(base_url, 0)
        expect(row.get_by_test_id("pay-open")).to_have_count(1)

    def test_keyboard_alone_opens_confirms_deletes_and_shuts(self, page, base_url):
        acct = _account(base_url, "Bank")
        src = _source(base_url, "Local", chain=[acct])
        _block(base_url, src, LAST_MONDAY, hours=2)
        _weeks_freelance(page, base_url)
        row = _row(page, LAST_MONDAY)
        row.locator(".wk-head").focus()
        page.keyboard.press("Tab")
        assert _focused_testid(page) == "pay-open"
        page.keyboard.press("Enter")
        expect(row.get_by_test_id("pay-amount")).to_be_focused()
        page.keyboard.type("120")
        expect(
            row.get_by_test_id("pay-confirm")
        ).to_be_enabled()  # a disabled button is not a tab stop
        for _ in range(8):
            page.keyboard.press("Tab")
            if _focused_testid(page) == "pay-confirm":
                break
        assert _focused_testid(page) == "pay-confirm"
        expect(row.get_by_test_id("pay-confirm")).to_be_enabled()
        page.keyboard.press("Enter")
        assert _wait_payouts(base_url, 1)[0]["amount"] == 120
        delete = row.get_by_test_id("pay-delete")
        expect(delete).to_be_visible()
        delete.focus()  # the focus was on Confirm, which is gone
        page.keyboard.press("Enter")
        _wait_payouts(base_url, 0)
        expect(row.get_by_test_id("pay-open")).to_be_focused()
        page.keyboard.press("Enter")
        expect(row.get_by_test_id("pay-amount")).to_be_focused()
        page.keyboard.press("Escape")
        expect(row.get_by_test_id("pay-open")).to_be_focused()
        assert page.url.endswith("#weeks")

    def test_on_a_phone_a_shut_row_is_one_line_and_an_open_one_fits(self, page, base_url):
        acct = _account(base_url, "Bank")
        a = _source(base_url, "Alpha", chain=[acct])
        b = _source(base_url, "Local consulting", chain=[acct])
        _block(base_url, a, LAST_MONDAY, hours=14.5)
        _block(base_url, b, LAST_MONDAY, hours=1)
        _block(base_url, a, TWO_AGO, hours=3)
        page.set_viewport_size({"width": 375, "height": 812})
        _weeks_freelance(page, base_url)

        def one_line(line):
            boxes = [
                line.locator(sel).bounding_box()
                for sel in (".wk-src", ".wk-h", ".wk-est", "[data-testid=pay-open]")
            ]
            assert all(boxes), boxes
            top = max(b["y"] for b in boxes)
            bottom = min(b["y"] + b["height"] for b in boxes)
            assert top < bottom, f"not one line: {boxes}"
            assert line.locator(".wk-pay").evaluate("e => getComputedStyle(e).display") == "none"

        for line in (_line(page, "Alpha"), _line(page, "Local consulting")):
            one_line(line)
            name = line.locator(".wk-src > span").last
            lines = name.evaluate(
                "e => { const r = document.createRange(); r.selectNodeContents(e);"
                " return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size; }"
            )
            assert lines == 1, "the name of the source is on one line"
        # a one-source week: the source line holds the figures and the button
        main = _row(page, TWO_AGO)
        boxes = [
            main.locator(s).bounding_box()
            for s in (".wk-name1", ".wk-h", ".wk-est", "[data-testid=pay-open]")
        ]
        assert max(b["y"] for b in boxes) < min(b["y"] + b["height"] for b in boxes), boxes
        overflow = (
            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert page.evaluate(overflow) <= 0
        _line(page, "Alpha").get_by_test_id("pay-open").click()
        expect(_line(page, "Alpha").get_by_test_id("pay-amount")).to_be_focused()
        assert page.evaluate(overflow) <= 0


# ── Y3: "Payouts waiting" is one chip that opens Weeks ────────────────────────────────────────


def _days(page, base_url: str) -> None:
    page.goto(f"{base_url}/#days")
    page.wait_for_selector("[data-testid='freelance-panel']", timeout=8000)


class TestPayoutsWaitingChip:
    def test_the_chip_counts_the_rows_weeks_shows_waiting_and_opens_them(self, page, base_url):
        acct = _account(base_url, "Bank")
        a = _source(base_url, "Alpha", chain=[acct])
        b = _source(base_url, "Beta", chain=[acct])
        _block(base_url, a, LAST_MONDAY, hours=1)  # waiting
        _block(base_url, b, LAST_MONDAY + datetime.timedelta(days=1), hours=1)  # waiting
        _block(base_url, a, TWO_AGO, hours=2)  # waiting
        _block(base_url, b, THREE_AGO, hours=1)
        _payout(base_url, b, THREE_AGO, acct, 60)  # paid: not waiting
        _block(base_url, a, MONDAY, hours=1)  # this week is not over: not waiting
        _days(page, base_url)
        chip = page.get_by_test_id("pay-wait-chip")
        expect(chip).to_have_text("3 payouts waiting · open Weeks")
        # nothing in Days confirms a payout any more
        panel = page.get_by_test_id("freelance-panel")
        expect(panel.get_by_test_id("pay-amount")).to_have_count(0)
        expect(panel.get_by_test_id("pay-confirm")).to_have_count(0)
        expect(panel.get_by_role("button", name="Confirm")).to_have_count(0)
        # the chip makes the waiting rows visible whatever Weeks showed before
        page.evaluate(
            f"() => {{ const d = {MAIN}; d.daysMode = 'employee'; d.daysSources = []; d.daysYear = '2001'; }}"
        )
        chip.click()
        page.wait_for_url("**/#weeks")
        page.wait_for_selector("[data-testid='days-freelance']")
        waiting = page.locator(".days-table--fl .wk-line[data-waiting]")
        expect(waiting).to_have_count(3)
        expect(waiting.get_by_test_id("pay-open")).to_have_count(3)
        assert page.evaluate(f"() => {MAIN}.side") == "freelance"

    def test_the_count_follows_a_payout_confirmed_in_weeks(self, page, base_url):
        acct = _account(base_url, "Bank")
        a = _source(base_url, "Alpha", chain=[acct])
        _block(base_url, a, LAST_MONDAY, hours=1)
        _block(base_url, a, TWO_AGO, hours=1)
        _days(page, base_url)
        expect(page.get_by_test_id("pay-wait-chip")).to_have_text("2 payouts waiting · open Weeks")
        page.get_by_test_id("pay-wait-chip").click()
        page.wait_for_selector("[data-testid='days-freelance']")
        row = _row(page, LAST_MONDAY)
        row.get_by_test_id("pay-open").click()
        row.get_by_role("button", name=f"Confirm the payout of Alpha {_wk(LAST_MONDAY)}").click()
        _wait_payouts(base_url, 1)
        expect(page.locator(".days-table--fl .wk-line[data-waiting]")).to_have_count(1)
        page.evaluate(f"() => {MAIN}.go('log')")
        expect(page.get_by_test_id("pay-wait-chip")).to_have_text("1 payout waiting · open Weeks")

    def test_with_nothing_waiting_there_is_no_chip(self, page, base_url):
        acct = _account(base_url, "Bank")
        a = _source(base_url, "Alpha", chain=[acct])
        _block(base_url, a, MONDAY, hours=1)  # this week: not waiting yet
        _block(base_url, a, LAST_MONDAY, hours=1)
        _payout(base_url, a, LAST_MONDAY, acct, 60)
        _days(page, base_url)
        expect(page.locator(".fl-editor")).to_be_visible()
        stays(page, 200, "a chip showing with nothing waiting")
        expect(page.get_by_test_id("pay-wait")).to_have_count(0)
        expect(page.get_by_test_id("pay-wait-chip")).to_have_count(0)

    def test_on_a_phone_the_chip_is_reachable_above_the_dock(self, page, base_url):
        acct = _account(base_url, "Bank")
        a = _source(base_url, "Alpha", chain=[acct])
        _block(base_url, a, LAST_MONDAY, hours=1)
        page.set_viewport_size({"width": 375, "height": 812})
        _days(page, base_url)
        chip = page.get_by_test_id("pay-wait-chip")
        chip.scroll_into_view_if_needed()
        box = chip.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 375
        # what is under its centre is the chip itself, not the dock or the tab bar
        hit = page.evaluate(
            "([x, y]) => { const e = document.elementFromPoint(x, y); return !!(e && e.closest('[data-testid=pay-wait-chip]')); }",
            [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2],
        )
        assert hit
        chip.click()
        page.wait_for_url("**/#weeks")


# ── Y4: the amount is in the button ───────────────────────────────────────────────────────────


class TestAddBlockButton:
    def test_a_block_in_dollars_says_its_amount_on_the_button(self, page, base_url):
        _source(base_url, "Northwind", rate=95, currency="USD")
        _days(page, base_url)
        add = page.locator("button.fl-submit")
        expect(add).to_have_text("+ Add block · $95.00")
        panel = page.get_by_test_id("freelance-panel")
        expect(panel.locator(".fl-preview")).to_have_count(0)
        assert "/h" not in panel.locator(".fl-editor-foot").inner_text()
        panel.get_by_role("button", name="Quarter hour more").click()
        expect(add).to_have_text("+ Add block · $118.75")
        add.click()
        expect(panel.locator(".fl-block")).to_have_count(1)
        panel.get_by_role("button", name="Edit block Northwind").click()
        expect(add).to_have_text("Save block · $118.75")

    def test_the_amount_follows_the_number_format(self, page, base_url, es_numbers):
        _source(base_url, "Northwind", rate=95, currency="USD")
        _days(page, base_url)
        add = page.locator("button.fl-submit")
        expect(add).to_contain_text("95,00")
        money = page.evaluate(f"() => {MAIN}.fmtMoney(95, 'USD')")
        expect(add).to_have_text("+ Add block · " + money)


# ── Y1: the legend of Days names only the colours of the month ───────────────────────────────


def _legend(page, year: int, month: int) -> list[str] | None:
    page.evaluate(f"() => {{ const d = {MAIN}; d.calYear = {year}; d.calMonth = {month - 1}; }}")
    page.wait_for_function(
        "([y, m]) => document.querySelector('.log-cal')?.getAttribute('aria-label')?.includes(y)",
        arg=[str(year), month],
    )
    if page.locator("[data-testid=log-legend]").count() == 0:
        return None
    return page.locator("[data-testid=log-legend] .legend-item").all_inner_texts()


class TestDaysLegend:
    def test_the_legend_shows_only_the_colours_of_the_month(self, page, base_url):
        # March 2025: surplus days only
        _entry(base_url, "2025-03-03", end_time="18:00")
        _entry(base_url, "2025-03-04", end_time="18:30")
        # April 2025: every colour
        _entry(base_url, "2025-04-01", end_time="18:00")  # surplus
        _entry(base_url, "2025-04-02", end_time="16:00")  # deficit
        _entry(base_url, "2025-04-03")  # on target
        _entry(base_url, "2025-04-07", day_type="vacation")
        _entry(base_url, "2025-04-08", day_type="sick")
        _entry(base_url, "2025-04-09", day_type="holiday")
        _entry(base_url, "2025-04-10", day_type="flex")
        _entry(
            base_url,
            "2025-04-14",
            day_type="vacation",
            leave_hours=4,
            start_time="09:00",
            end_time="13:00",
        )
        _post(base_url, "/api/plans", dates=["2025-04-22"], day_type="vacation")
        src = _source(base_url, "Local")
        _block(base_url, src, "2025-04-15")
        # June 2025: freelance only
        _block(base_url, src, "2025-06-11")
        _days(page, base_url)
        assert _legend(page, 2025, 3) == ["Surplus"]
        assert _legend(page, 2025, 4) == [
            "Surplus",
            "Deficit",
            "On target",
            "Vacation",
            "Sick",
            "Holiday",
            "Flex",
            "Partial",
            "Planned",
            "Freelance",
        ]
        assert _legend(page, 2025, 5) is None  # an empty month: no legend at all
        assert _legend(page, 2025, 6) == ["Freelance"]


# ── Y2: no WORK badge, no "Breaks" label ──────────────────────────────────────────────────────


class TestDayForm:
    def test_no_work_badge_and_breaks_keep_only_an_accessible_name(self, page, base_url):
        page.goto(f"{base_url}/#days")
        page.wait_for_selector(".log-form-grid", timeout=8000)
        expect(page.locator(".day-pill-preview")).to_have_count(0)
        group = page.locator(".log-form-group").first
        assert "work" not in group.locator("span").first.inner_text().lower()
        expect(group.locator(".day-pill")).to_have_count(0)
        breaks = page.get_by_role("group", name="Breaks")
        expect(breaks).to_have_count(1)
        legend = breaks.locator("legend")
        assert legend.evaluate("e => e.getBoundingClientRect().width") <= 1  # not on screen
        expect(page.get_by_role("button", name="+ Add break")).to_be_visible()


# ── W3: a week says its day count only when it is not a full week ────────────────────────────


def _week_days(base_url: str, monday: str, offsets) -> None:
    start = datetime.date.fromisoformat(monday)
    for i in offsets:
        _entry(base_url, start + datetime.timedelta(days=i))


def _weeks_employee(page, base_url: str) -> None:
    page.goto(f"{base_url}/#weeks")
    page.wait_for_selector(".days-table tr.week-sep", timeout=8000)
    page.evaluate(f"() => {{ {MAIN}.daysYear = 'all'; }}")


def _count(page, monday: str) -> str | None:
    loc = page.locator(f"#eweek-{monday} .ws-days")
    return loc.inner_text() if loc.count() else None


class TestDayCount:
    def test_a_week_says_its_day_count_only_when_it_is_not_a_full_week(self, page, base_url):
        _week_days(base_url, "2026-09-07", range(5))  # full
        _week_days(base_url, "2026-09-14", range(3))  # short
        _week_days(base_url, "2026-09-21", range(6))  # six days
        _week_days(base_url, "2026-09-28", range(5))  # Sep 28 - Oct 2: across two months, full
        _week_days(base_url, "2026-10-05", [0, 1, 2, 3, 5])  # five days, one of them a Saturday
        _weeks_employee(page, base_url)
        expect(page.locator("#eweek-2026-09-07 tr.week-sep")).to_be_visible()
        assert _count(page, "2026-09-07") is None
        assert _count(page, "2026-09-14") == "3 days"
        assert _count(page, "2026-09-21") == "6 days"
        assert _count(page, "2026-09-28") is None
        assert _count(page, "2026-10-05") == "5 days"

    def test_a_part_time_work_week_is_full_with_its_own_days(self, page, base_url):
        httpx.put(
            f"{base_url}/api/config", json={"work_week_days": [0, 1, 2, 3]}
        ).raise_for_status()
        _week_days(base_url, "2026-09-07", range(4))  # Mon-Thu: full
        _week_days(base_url, "2026-09-14", range(5))  # Mon-Fri: one more than the work week
        _week_days(base_url, "2026-09-21", [0])
        _weeks_employee(page, base_url)
        expect(page.locator("#eweek-2026-09-07 tr.week-sep")).to_be_visible()
        assert _count(page, "2026-09-07") is None
        assert _count(page, "2026-09-14") == "5 days"
        assert _count(page, "2026-09-21") == "1 day"


# ── W4: search is an icon that opens the field ───────────────────────────────────────────────


class TestSearch:
    def test_the_icon_opens_the_field_which_closes_empty_and_stays_with_text(self, page, base_url):
        _entry(base_url, TODAY, notes="alpha meeting")
        _weeks_employee(page, base_url)
        icon = page.get_by_role("button", name="Search notes")
        expect(icon).to_be_visible()
        expect(page.locator(".notes-search")).to_have_count(0)
        icon.click()
        field = page.locator(".notes-search")
        expect(field).to_be_focused()
        _elsewhere(page)  # left empty: closes
        expect(page.locator(".notes-search")).to_have_count(0)
        expect(icon).to_be_visible()
        # the / key opens it too
        page.keyboard.press("/")
        expect(page.locator(".notes-search")).to_be_focused()
        page.keyboard.type("alpha")
        _elsewhere(page)  # it holds text: stays open, and filters
        stays(page, 200, "the search closing while it holds text")
        expect(page.locator(".notes-search")).to_have_value("alpha")
        expect(page.locator(".days-table mark, .days-table .hl").first).to_be_visible()
        page.get_by_role("button", name="Clear search").click()
        expect(page.locator(".notes-search")).to_be_focused()
        _elsewhere(page)
        expect(page.locator(".notes-search")).to_have_count(0)

    def test_the_icon_fits_the_phone_head(self, page, base_url):
        _entry(base_url, TODAY)
        page.set_viewport_size({"width": 375, "height": 812})
        _weeks_employee(page, base_url)
        icon = page.get_by_role("button", name="Search notes")
        box = icon.bounding_box()
        assert box["width"] >= 24 and box["height"] >= 24
        icon.click()
        expect(page.locator(".notes-search")).to_be_focused()
        assert page.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )
