# ruff: noqa: E501, F811
"""E2E: projects and the day a payout arrived, in Weeks and on the Dashboard.

Weeks shows which task a block belongs to (a "Task" column that exists only once a project does), draws a money
block and a block that bills nothing as such, and lets a payout say the day it arrived (part of the row's draft,
saved only by Confirm). The Dashboard's Freelance card lists the open tasks. The server is the one of
test_payout_chain_cell.py: it has an ECB, so a payout has a rate, and its "now" is Tue 10 Nov 2026 (W45).
"""

from __future__ import annotations

import json

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import OPEN_ALL_WEEKS, wait_until
from .test_money_accounts import _app
from .test_payout_chain_cell import (  # noqa: F401  (the fixtures: a server with an ECB, a clean slate, a page that records the wire)
    W44,
    W45,
    _amounts,
    _clean,
    _confirm,
    _open_weeks,
    _payouts,
    _post,
    _row,
    _save,
    _token,
    _wait_for,
    _world,
    chain_url,
    page,
)

pytestmark = pytest.mark.e2e

CUTS = [
    {"label": "Finished", "amount": 100},
    {"label": "Accepted", "amount": 400},
]
DAY = "2026-10-30"  # a Friday of W44: the ECB says 1.1172 there, 1.1165 in W45


def _projects(base: str, w: dict) -> dict:
    """Acme gets a project paid by blocks (one task) and one paid by the hour, and a block of each kind in W45:
    a time block of the task, a money block of the task, a block of the hourly project with no task, and (from
    `_world`) a plain block with no project at all."""
    cr = _post(
        base,
        "/api/freelance/projects",
        source_id=w["src"],
        name="Code reviews",
        pay_mode="blocks",
        shortcuts=CUTS,
        min_hours=4,
        target_hours=6,
    )
    adv = _post(
        base,
        "/api/freelance/projects",
        source_id=w["src"],
        name="Advisory",
        pay_mode="hourly",
        hourly_rate=95,
    )
    atlas = _post(base, f"/api/freelance/projects/{cr['id']}/tasks", name="atlas-api")
    blocks = {
        "task": _post(base, "/api/freelance/blocks", source_id=w["src"], date="2026-11-04", hours=1.5, project_id=cr["id"], task_id=atlas["id"]),
        "money": _post(base, "/api/freelance/blocks", source_id=w["src"], date="2026-11-05", kind="money", amount=100, label="Finished", project_id=cr["id"], task_id=atlas["id"]),
        "hourly": _post(base, "/api/freelance/blocks", source_id=w["src"], date="2026-11-06", hours=1, project_id=adv["id"]),
    }  # fmt: skip
    return {"cr": cr["id"], "adv": adv["id"], "atlas": atlas["id"], "blocks": blocks}


def _open_blocks(page, base: str) -> None:
    _open_weeks(page, base)
    page.evaluate(OPEN_ALL_WEEKS)
    page.wait_for_selector("tr.blk", state="attached")


def _cells(row) -> list[str]:
    """The text of each cell of a block row, as shown (hidden ones included: textContent)."""
    return [" ".join((c.text_content() or "").split()) for c in row.locator("> td").all()]


def _block_row(page, text: str):
    return page.locator("tr.blk", has_text=text).first


# ── the Task column ─────────────────────────────────────────────────────────────────────────────────────


def test_with_no_project_there_is_no_task_column(page, chain_url):
    _world(chain_url)
    _open_blocks(page, chain_url)
    expect(page.locator("tr.blk-head th")).to_have_count(11)
    expect(page.locator(".blk-task")).to_have_count(0)
    assert (
        page.locator("tr.blk").first.locator("> td").count() == 12
    )  # the 11 columns and the phone's second line
    assert page.locator("th.wk-colhead").get_attribute("colspan") == "11"


def test_a_project_adds_a_task_column_with_the_task_or_the_project(page, chain_url):
    w = _world(chain_url)
    _projects(chain_url, w)
    _open_blocks(page, chain_url)
    head = page.locator("tr.blk-head th")
    expect(head).to_have_count(12)
    assert [t.strip() for t in head.all_inner_texts()][:4] == [
        "Date",
        "",
        "Source",
        "Task",
    ] or head.nth(3).text_content() == "Task"
    assert page.locator("th.wk-colhead").get_attribute("colspan") == "12"
    # a task: its name, in figures, with its project as the title
    task = _block_row(page, "2026-11-04").locator("td.blk-task")
    assert task.text_content().strip() == "atlas-api"
    assert task.get_attribute("title") == "Code reviews"
    assert "metric" in task.locator(".blk-task-t").get_attribute("class")
    # a project and no task: the project's name, muted, no title
    proj = _block_row(page, "2026-11-06").locator("td.blk-task")
    assert proj.text_content().strip() == "Advisory"
    assert "muted" in proj.locator(".blk-task-t").get_attribute("class")
    assert proj.get_attribute("title") is None
    # neither: nothing
    plain = _block_row(page, "2026-11-03").locator("td.blk-task")
    assert (plain.text_content() or "").strip() == ""


def test_a_money_row_and_a_row_that_bills_nothing_are_drawn_as_such(page, chain_url):
    w = _world(chain_url)
    _projects(chain_url, w)
    _open_blocks(page, chain_url)
    money = _block_row(page, "2026-11-05")
    # date, day, source, task, start, end, hours, rate (a coin and its label), amount, euros
    cells = _cells(money)
    assert cells[3] == "atlas-api"
    assert cells[4:7] == ["", "", ""], cells  # no start, end or hours
    assert cells[7] == "Finished" and cells[8] == "$100.00", cells
    expect(money.locator("td.blk-rate .fl-coin-kind")).to_have_count(1)
    assert cells[9].startswith("€"), cells
    # a time block of a project paid by blocks bills nothing: Rate and Amount are empty, not "$0.00"
    zero = _block_row(page, "2026-11-04")
    cells = _cells(zero)
    assert cells[6] == "1.5h" and cells[7] == "" and cells[8] == "", cells
    assert "$0.00" not in " ".join(cells[:9])
    # a block of the hourly project and a plain block still show their rate and amount
    assert _cells(_block_row(page, "2026-11-06"))[7:9] == ["$95.00", "$95.00"]
    assert _cells(_block_row(page, "2026-11-03"))[7] == "$90.00"


def test_the_pencil_of_a_money_row_opens_the_block_in_days(page, chain_url):
    w = _world(chain_url)
    made = _projects(chain_url, w)["blocks"]["money"]
    _open_blocks(page, chain_url)
    _block_row(page, "2026-11-05").get_by_role("button", name="Edit").click()
    page.wait_for_function(
        "(id) => { const d = Alpine.$data(document.querySelector('main')); return d.tab === 'log' && d.flForm.id === id && d.flForm.kind === 'money'; }",
        arg=made["id"],
    )
    assert _app(page, "return [d.flForm.project_id, d.flForm.label, d.flForm.amount];") == [
        made["project_id"],
        "Finished",
        100,
    ]


def test_on_a_phone_the_second_line_starts_with_the_task_or_the_project(page, chain_url):
    w = _world(chain_url)
    _projects(chain_url, w)
    page.set_viewport_size({"width": 375, "height": 900})
    _open_blocks(page, chain_url)

    def sub(day: str) -> str:
        return " ".join(
            _block_row(page, day).locator("td.day-sub .day-sub-meta").text_content().split()
        )

    assert sub("2026-11-04") == "atlas-api · 1.5h" or sub("2026-11-04").startswith("atlas-api"), (
        sub("2026-11-04")
    )
    assert "$0.00" not in sub("2026-11-04")
    assert sub("2026-11-05") == "atlas-api · Finished $100.00"
    assert sub("2026-11-06").startswith("Advisory · $95.00/h")
    assert sub("2026-11-03").startswith(
        "$90.00/h"
    )  # a plain block starts with its rate, as it always did
    expect(page.locator("td.blk-task").first).to_be_hidden()


# ── the day a payout arrived ────────────────────────────────────────────────────────────────────────────


def _arrived(row):
    return row.get_by_test_id("pay-arrived")


def _stored_drafts(page) -> dict:
    return json.loads(page.evaluate("localStorage.getItem('k-pay-drafts') || '{}'"))


def _never_both(page) -> None:
    for body in page.wire.bodies():
        assert not ("arrived_on" in body and "paid_on" in body), body


def test_a_picked_day_is_a_draft_that_asks_a_preview_and_saves_only_on_confirm(page, chain_url):
    w = _world(chain_url)
    _open_weeks(page, chain_url)
    row = _row(page)
    expect(_arrived(row)).to_have_value("")
    expect(_amounts(row).nth(1)).to_have_value("1817.73")  # 2029.50 / 1.1165, the week's rate
    _arrived(row).fill(DAY)
    # the preview carries the day, and the amounts that follow the first one move to that day's rate
    wait_until(
        page,
        lambda: any(p.get("arrived_on") == DAY for p in page.wire.previews),
        "a preview with arrived_on",
    )
    expect(_amounts(row).nth(1)).to_have_value("1816.6")  # 2029.50 / 1.1172 = 1816.60
    expect(row.get_by_test_id("pay-arrived-rate")).to_have_text("ECB Oct 30")
    assert all("paid_on" not in p for p in page.wire.previews)
    # a draft: kept in the browser, nothing saved, Confirm is solid
    assert _stored_drafts(page)[f"{w['src']}|{W45}"]["arrived"] == DAY
    assert page.wire.saves == [] and _payouts(chain_url) == []
    expect(_confirm(row)).not_to_have_class("calm")
    # it survives a reload (the browser keeps it)
    page.reload()
    _open_weeks(page, chain_url)
    expect(_arrived(_row(page))).to_have_value(DAY)
    # Confirm saves it, and the API says so
    _confirm(_row(page)).click()
    got = _wait_for(chain_url, lambda p: len(p) == 1, "the payout is saved")[0]
    assert got["arrived_on"] == DAY and got["rate_date"] == DAY
    assert got["legs"][1]["amount"] == 1816.6  # at that day's rate
    method, body = page.wire.saves[0]
    assert method == "POST" and body["arrived_on"] == DAY and "paid_on" not in body
    expect(_arrived(_row(page))).to_have_value(DAY)
    assert f"{w['src']}|{W45}" not in _stored_drafts(page)
    _never_both(page)


def test_the_round_arrow_throws_the_picked_day_away(page, chain_url):
    w = _world(chain_url)
    _open_weeks(page, chain_url)
    row = _row(page)
    _arrived(row).fill(DAY)
    expect(row.get_by_test_id("pay-discard")).to_have_count(1)
    row.get_by_test_id("pay-discard").click()
    expect(_arrived(row)).to_have_value("")
    expect(row.get_by_test_id("pay-discard")).to_have_count(0)
    assert f"{w['src']}|{W45}" not in _stored_drafts(page)
    expect(_amounts(row).nth(1)).to_have_value("1817.73")
    assert page.wire.saves == [] and _payouts(chain_url) == []


def test_a_row_whose_day_was_never_touched_sends_no_arrival(page, chain_url):
    _world(chain_url)
    _open_weeks(page, chain_url)
    row = _row(page)
    _amounts(row).nth(0).fill("999")
    wait_until(page, lambda: page.wire.previews, "a preview")
    _confirm(row).click()
    _wait_for(chain_url, lambda p: len(p) == 1, "the payout is saved")
    for body in page.wire.bodies():
        assert "arrived_on" not in body and "paid_on" not in body, body
    assert _payouts(chain_url)[0]["arrived_on"] is None


def test_a_saved_payout_shows_its_day_and_changing_or_clearing_it_makes_a_draft(page, chain_url):
    w = _world(chain_url)
    saved = _save(
        chain_url,
        w,
        [{"account_id": w["Stripe"], "amount": 999}, {"account_id": w["Deutsche Bank"]}],
        arrived_on=DAY,
    )
    assert saved["arrived_on"] == DAY
    _open_weeks(page, chain_url)
    row = _row(page)
    expect(_arrived(row)).to_have_value(DAY)
    expect(row.get_by_test_id("pay-discard")).to_have_count(
        0
    )  # a saved row nobody touched has no draft
    expect(_confirm(row)).to_have_count(0)
    expect(row.get_by_test_id("pay-arrived-rate")).to_have_text("ECB Oct 30")
    # cleared: a draft again, Confirm solid, and the save sends null
    _arrived(row).fill("")
    expect(_confirm(row)).to_have_count(1)
    expect(_confirm(row)).not_to_have_class("calm")
    assert _payouts(chain_url)[0]["arrived_on"] == DAY  # nothing saved yet
    _confirm(row).click()
    wait_until(page, lambda: _payouts(chain_url)[0]["arrived_on"] is None, "the day to be cleared")
    method, body = page.wire.saves[-1]
    assert (
        method == "PUT"
        and "arrived_on" in body
        and body["arrived_on"] is None
        and "paid_on" not in body
    )
    # changed to another day: the same road, once the save has landed on the page (the seal has left, the
    # row is the saved one again); a day typed before that is thrown away by the reload
    expect(_row(page).locator(".seal")).to_have_count(0)
    expect(_confirm(_row(page))).to_have_count(0)
    expect(_arrived(_row(page))).to_have_value("")
    _arrived(_row(page)).fill("2026-11-03")
    expect(_confirm(_row(page))).to_have_count(1)
    expect(_confirm(_row(page))).not_to_have_class("calm")
    _confirm(_row(page)).click()
    wait_until(page, lambda: _payouts(chain_url)[0]["arrived_on"] == "2026-11-03", "the new day")
    _never_both(page)


def test_undoing_a_delete_sends_the_day_and_no_paid_on(page, chain_url):
    w = _world(chain_url)
    _save(
        chain_url,
        w,
        [{"account_id": w["Stripe"], "amount": 999}, {"account_id": w["Deutsche Bank"]}],
        arrived_on=DAY,
    )
    _open_weeks(page, chain_url)
    _row(page).get_by_test_id("pay-delete").click()
    wait_until(page, lambda: _payouts(chain_url) == [], "the payout to go")
    page.get_by_role("button", name="Undo").click()
    got = _wait_for(chain_url, lambda p: len(p) == 1, "the payout to come back")[0]
    assert got["arrived_on"] == DAY and got["rate_date"] == DAY
    method, body = page.wire.saves[-1]
    assert method == "POST" and body["arrived_on"] == DAY and "paid_on" not in body


def test_the_day_is_also_in_the_waiting_row_of_days(page, chain_url):
    w = _world(chain_url, days=("2026-11-03",))
    page.goto(f"{chain_url}/#days")
    page.wait_for_selector(".fl-wait-cell .payc")
    cell = page.locator(".fl-wait-cell .payc").first
    cell.get_by_test_id("pay-arrived").fill(DAY)
    wait_until(
        page,
        lambda: any(p.get("arrived_on") == DAY for p in page.wire.previews),
        "a preview with arrived_on",
    )
    assert page.wire.saves == [] and _payouts(chain_url) == []
    assert w["src"] in [int(k.split("|")[0]) for k in _stored_drafts(page)]
    _never_both(page)


# ── the Dashboard: open tasks ───────────────────────────────────────────────────────────────────────────


def _open_dashboard(page, base: str) -> None:
    page.goto(f"{base}/#dashboard")
    page.wait_for_selector("[data-testid='freelance-card']")


def test_with_no_open_task_the_card_is_what_it_was(page, chain_url):
    _world(chain_url)
    _open_dashboard(page, chain_url)
    expect(page.locator(".fl-open")).to_have_count(0)
    expect(page.locator(".fl-dash-wrap > .fl-dash")).to_have_count(1)
    # a closed task is not an open one
    w = _world_projects_only(chain_url)
    _post(chain_url, f"/api/freelance/projects/{w['cr']}/tasks", name="done-one")
    done = httpx.get(f"{chain_url}/api/freelance/projects").json()[0]["tasks"][0]
    httpx.put(
        f"{chain_url}/api/freelance/tasks/{done['id']}",
        json={"closed_on": "2026-11-09", "verdict": "accepted"},
    )
    page.reload()
    page.wait_for_selector("[data-testid='freelance-card']")
    expect(page.locator(".fl-open")).to_have_count(0)


def _world_projects_only(base: str) -> dict:
    src = httpx.get(f"{base}/api/freelance/sources").json()[0]["id"]
    cr = _post(
        base,
        "/api/freelance/projects",
        source_id=src,
        name="Code reviews",
        pay_mode="blocks",
        shortcuts=CUTS,
        min_hours=4,
        target_hours=6,
    )
    return {"src": src, "cr": cr["id"]}


def _task_with_hours(base, w, project_id, name, hours, day="2026-11-03"):
    t = _post(base, f"/api/freelance/projects/{project_id}/tasks", name=name)
    if hours:
        _post(
            base,
            "/api/freelance/blocks",
            source_id=w["src"],
            date=day,
            hours=hours,
            project_id=project_id,
            task_id=t["id"],
        )
    return t


def test_open_tasks_are_chips_beside_the_card_with_a_bar_against_the_target(page, chain_url):
    w = _world(chain_url)
    p = _projects(chain_url, w)  # atlas-api: 1.5 h of a target of 6, under the minimum of 4
    _task_with_hours(
        chain_url, w, p["cr"], "ledger-cli", 5.25
    )  # past the minimum, under the target
    free = _post(
        chain_url,
        "/api/freelance/projects",
        source_id=w["src"],
        name="Open ended",
        pay_mode="blocks",
    )
    _task_with_hours(chain_url, w, free["id"], "no-target", 2)
    closed = _task_with_hours(chain_url, w, p["cr"], "shipped", 3)
    httpx.put(
        f"{chain_url}/api/freelance/tasks/{closed['id']}",
        json={"closed_on": "2026-11-09", "verdict": "accepted"},
    )
    _open_dashboard(page, chain_url)
    chips = page.locator(".fl-open .task-chip")
    expect(chips).to_have_count(3)  # the closed task has no chip
    names = [c.locator(".task-chip-n").text_content() for c in chips.all()]
    assert names == ["atlas-api", "ledger-cli", "no-target"], names
    says = [" ".join(c.locator(".task-chip-h").text_content().split()) for c in chips.all()]
    assert says == ["1.5h of 6h", "5.25h of 6h", "2h"], says
    # the bar: its width is the share of the target; the colour is the deficit under the minimum, brass from there
    widths = [
        c.locator(".task-bar i").evaluate("e => e.style.width")
        if c.locator(".task-bar").count()
        else None
        for c in chips.all()
    ]
    assert widths == ["25%", "88%", None], widths
    under = chips.nth(0).locator(".task-bar i").evaluate("e => getComputedStyle(e).backgroundColor")
    past = chips.nth(1).locator(".task-bar i").evaluate("e => getComputedStyle(e).backgroundColor")
    assert under == _token(page, "--k-deficit") and past == _token(page, "--k-brass")
    # not buttons inside a button: the chips and the card are siblings
    assert chips.first.evaluate("e => !e.closest('button.fl-dash')")
    assert page.locator("[data-testid='freelance-card'] button").count() == 0
    expect(page.locator("[data-testid='freelance-card']")).not_to_contain_text("atlas-api")
    # the card itself still goes to the Freelance tab
    page.locator("[data-testid='freelance-card']").click()
    page.wait_for_function("() => Alpine.$data(document.querySelector('main')).tab === 'freelance'")


def test_an_archived_project_has_no_chips_and_more_than_six_end_in_a_count(page, chain_url):
    w = _world(chain_url)
    p = _projects(chain_url, w)
    for i in range(7):
        _task_with_hours(chain_url, w, p["cr"], f"t{i}", 1)
    old = _post(
        chain_url, "/api/freelance/projects", source_id=w["src"], name="Old", pay_mode="blocks"
    )
    _task_with_hours(chain_url, w, old["id"], "archived-task", 1)
    httpx.put(f"{chain_url}/api/freelance/projects/{old['id']}", json={"archived": True})
    _open_dashboard(page, chain_url)
    expect(page.locator(".fl-open .task-chip")).to_have_count(6)
    expect(page.locator(".fl-open-more")).to_have_text(
        "+2"
    )  # atlas-api, t0..t6 are eight; six shown
    assert "archived-task" not in page.locator(".fl-open").inner_text()


def test_a_chip_opens_days_with_the_for_picker_on_its_task(page, chain_url):
    w = _world(chain_url)
    p = _projects(chain_url, w)
    other = _task_with_hours(chain_url, w, p["cr"], "ledger-cli", 1)
    _open_dashboard(page, chain_url)
    page.locator(".fl-open .task-chip", has_text="ledger-cli").click()
    page.wait_for_function(
        "() => { const d = Alpine.$data(document.querySelector('main')); return d.tab === 'log'; }"
    )
    page.wait_for_selector(".fl-card select[aria-label='Source, project and task']")
    assert _app(page, "return [d.flForm.task_id, d.flForm.project_id, d.flForm.source_id];") == [
        other["id"],
        p["cr"],
        w["src"],
    ]
    picked = page.locator(".fl-card select[aria-label='Source, project and task']").evaluate(
        "s => s.selectedOptions[0].textContent"
    )
    assert picked == "Code reviews › ledger-cli"
