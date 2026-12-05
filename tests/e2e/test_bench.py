"""E2E: the Tasks tab, where tasks that run in parallel are seen and driven.

It runs against a server of its own whose clock is frozen at 10:00 on 2026-11-10, so the minutes a
block gets are known. Every test waits for what the page shows, never for a time.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import BACKEND_DIR, _find_free_port, _wait_for_server

pytestmark = pytest.mark.e2e

NOW = "2026-11-10T10:00:00+01:00"
DAY = "2026-11-10"


@pytest.fixture(scope="module")
def bench_url():
    port = _find_free_port()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as db_file:
        db_path = db_file.name
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{db_path}",
        "PYTHONPATH": str(BACKEND_DIR),
        "KRONOS_NOW": NOW,
        "TZ": "Europe/Madrid",
        "KRONOS_FX_URL": "",
    }
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR.parent),
        env=env,
        check=True,
        capture_output=True,
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1"]
        + ["--port", str(port), "--no-access-log"],
        cwd=str(BACKEND_DIR),
        env=env,
    )
    try:
        _wait_for_server(port)
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        Path(db_path).unlink(missing_ok=True)


def reset(url: str) -> int:
    """No data, no project, one income source; returns the source's id."""
    with httpx.Client(base_url=url, timeout=30) as c:
        c.delete("/api/data").raise_for_status()
        for p in c.get("/api/freelance/projects").json():
            c.delete(f"/api/freelance/projects/{p['id']}").raise_for_status()
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")
        r = c.post(
            "/api/freelance/sources",
            json={"name": "Northwind", "hourly_rate": 60, "currency": "EUR"},
        )
        r.raise_for_status()
        return r.json()["id"]


@pytest.fixture(autouse=True)
def _clean(bench_url):
    reset(bench_url)
    yield
    with httpx.Client(base_url=bench_url, timeout=30) as c:
        c.delete("/api/data")
        for p in c.get("/api/freelance/projects").json():
            c.delete(f"/api/freelance/projects/{p['id']}")
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")


def api(url: str, method: str, path: str, body: dict | None = None):
    with httpx.Client(base_url=url, timeout=30) as c:
        r = c.request(method, path, json=body)
        assert r.status_code < 300, (method, path, r.status_code, r.text)
        return r.json() if r.content else None


def make_tasks(url: str, rule: dict | None = None, names=("task A", "task B")) -> list[int]:
    """The source's project "Reviews" (machine counts, minimum 4 h, target 6 h unless `rule`) and
    one task per name. Returns the task ids."""
    source = api(url, "GET", "/api/freelance/sources")[0]["id"]
    rule = rule or {
        "valid_from": "2026-11-01",
        "counts_machine": True,
        "min_hours": 4,
        "target_hours": 6,
    }
    project = api(
        url,
        "POST",
        "/api/freelance/projects",
        {"source_id": source, "name": "Reviews", "rule": rule},
    )
    return [
        api(
            url,
            "POST",
            "/api/freelance/tasks",
            {"project_id": project["id"], "name": n, "started_at": "2026-11-01T00:00"},
        )["id"]
        for n in names
    ]


def at(hhmm: str) -> str:
    return f"{DAY}T{hhmm}"


def task_of(url: str, task_id: int) -> dict:
    return api(url, "GET", f"/api/freelance/tasks/{task_id}")


def open_bench(page, url: str):
    page.goto(f"{url}/#tasks")
    expect(page.get_by_test_id("bench")).to_be_visible()


def card(page, task_id: int):
    return page.locator(f"[data-testid=bn-task][data-task='{task_id}']")


def toast(page):
    return page.locator(".ribbon-msg")


# ── the empty bench, and making a project and tasks from it ───────────────────────────────────


def test_empty_then_a_project_and_tasks_are_made_from_the_bench(page, bench_url):
    open_bench(page, bench_url)
    expect(page.get_by_test_id("bn-empty")).to_have_text("No tasks yet.")
    expect(page.get_by_test_id("bn-task")).to_have_count(0)

    button = page.get_by_role("button", name="+ New task")
    button.click()
    form = page.get_by_test_id("bn-new")
    expect(form.get_by_label("Task name")).to_be_focused()
    # with no project yet the choice is already "New project..."
    expect(form.locator("select").first).to_have_value("new")
    form.get_by_label("Task name").fill("task A")
    form.get_by_label("Project name").fill("Reviews")
    form.get_by_label("Minimum hours").fill("4")
    form.get_by_label("Target hours").fill("6")
    form.get_by_role("button", name="Create task").click()

    expect(page.get_by_test_id("bn-task")).to_have_count(1)
    expect(page.get_by_test_id("bn-group").locator(".bn-gname")).to_have_text("Northwind / Reviews")
    expect(page.get_by_test_id("bn-rule")).to_have_text("my time only · minimum 4 h · target 6 h")
    expect(page.get_by_test_id("bn-empty")).to_have_count(0)
    expect(button).to_be_focused()  # focus came back to the button

    # a second task goes into the project that is there; Enter creates it
    button.click()
    form = page.get_by_test_id("bn-new")
    expect(form.locator("select").first.locator("option:checked")).to_have_text(
        "Northwind / Reviews"
    )
    form.get_by_label("Task name").fill("task B")
    form.get_by_label("Task name").press("Enter")
    expect(page.get_by_test_id("bn-task")).to_have_count(2)

    # Escape closes the card and gives the focus back
    button.click()
    expect(page.get_by_test_id("bn-new")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("bn-new")).to_have_count(0)
    expect(button).to_be_focused()


# ── I'm here ──────────────────────────────────────────────────────────────────────────────────


def test_im_here_on_a_then_on_b_makes_a_block_and_the_chip_names_b(page, bench_url):
    a, b = make_tasks(bench_url)
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/here", {"at": at("09:00")})
    open_bench(page, bench_url)
    expect(page.get_by_test_id("bn-chip")).to_contain_text("On task A")
    here_a = card(page, a).get_by_test_id("bn-here")
    expect(here_a).to_have_attribute("aria-pressed", "true")
    expect(card(page, a).get_by_test_id("bn-state")).to_have_text("you")

    card(page, b).get_by_test_id("bn-here").click()
    expect(page.get_by_test_id("bn-chip")).to_contain_text("On task B")
    expect(here_a).to_have_attribute("aria-pressed", "false")
    expect(card(page, a).get_by_test_id("bn-state")).to_have_text("paused")
    # the fixed clock gives A its hour, and its block is drawn with its id
    blocks = task_of(bench_url, a)["blocks"]
    assert [(x["start_time"], x["end_time"], x["minutes"]) for x in blocks] == [
        ("09:00", "10:00", 60)
    ]
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:00")
    expect(
        card(page, a).locator(f".bn-sp[data-kind=me][data-id='{blocks[0]['id']}']")
    ).to_have_count(1)
    expect(
        page.get_by_test_id("bn-you").locator(f".bn-sp[data-id='{blocks[0]['id']}']")
    ).to_have_count(1)

    # pressing it again leaves the task
    card(page, b).get_by_test_id("bn-here").click()
    expect(page.get_by_test_id("bn-chip")).to_have_text("On no task")
    assert api(bench_url, "GET", "/api/freelance/timer") is None


# ── Run and Done, and the chip of a bench where every machine runs ─────────────────────────────


def test_run_then_done_with_each_of_the_three_ends(page, bench_url):
    a, b, c = make_tasks(bench_url, names=("task A", "task B", "task C"))
    # B was seen running at 09:20, C started at 08:00
    api(bench_url, "POST", f"/api/freelance/tasks/{b}/machine/start", {"at": at("09:00")})
    api(bench_url, "POST", f"/api/freelance/tasks/{b}/machine/seen", {"at": at("09:20")})
    api(bench_url, "POST", f"/api/freelance/tasks/{c}/machine/start", {"at": at("08:00")})
    open_bench(page, bench_url)

    # Run starts A's machine now; the button then says Done
    run_a = card(page, a).get_by_test_id("bn-machine")
    expect(run_a).to_have_text("Run")
    run_a.click()
    expect(run_a).to_have_text("Done")
    expect(card(page, a).get_by_test_id("bn-state")).to_have_text("machine")
    assert task_of(bench_url, a)["machine_running"]

    # "Just now"
    run_a.click()
    ends = card(page, a).get_by_test_id("bn-ends")
    expect(ends.get_by_role("button", name="Last seen")).to_have_count(0)  # never seen
    ends.get_by_role("button", name="Just now").click()
    expect(run_a).to_have_text("Run")
    span = task_of(bench_url, a)["machine_spans"][0]
    assert (span["end_source"], span["ended_at"][:16]) == ("typed", at("10:00"))

    # "Last seen 09:20"
    card(page, b).get_by_test_id("bn-machine").click()
    page.get_by_role("button", name="Last seen 09:20").click()
    expect(card(page, b).get_by_test_id("bn-machine")).to_have_text("Run")
    span = task_of(bench_url, b)["machine_spans"][0]
    assert (span["end_source"], span["ended_at"][:16]) == ("seen", at("09:20"))

    # a typed time; a time after now is refused and shown as the page's toast
    card(page, c).get_by_test_id("bn-machine").click()
    ends = card(page, c).get_by_test_id("bn-ends")
    ends.get_by_label("Time it ended").fill("11:00")
    ends.get_by_role("button", name="Ended then").click()
    expect(toast(page)).to_contain_text("has not happened yet")
    assert task_of(bench_url, c)["machine_running"]
    ends.get_by_label("Time it ended").fill("08:45")
    ends.get_by_role("button", name="Ended then").click()
    expect(card(page, c).get_by_test_id("bn-machine")).to_have_text("Run")
    span = task_of(bench_url, c)["machine_spans"][0]
    assert (span["end_source"], span["ended_at"][:16]) == ("typed", at("08:45"))


def test_the_chip_says_every_machine_is_running(page, bench_url):
    a, b = make_tasks(bench_url)
    open_bench(page, bench_url)
    expect(page.get_by_test_id("bn-chip")).to_have_text("On no task")
    card(page, a).get_by_test_id("bn-machine").click()
    expect(card(page, a).get_by_test_id("bn-machine")).to_have_text("Done")
    expect(page.get_by_test_id("bn-chip")).to_have_text("On no task")  # B's machine is not running
    card(page, b).get_by_test_id("bn-machine").click()
    chip = page.get_by_test_id("bn-chip")
    expect(chip).to_have_text("Every machine running: stop the client timer")
    expect(chip).to_have_class("bn-chip is-wait")
    # my time on a task takes the warning away
    card(page, a).get_by_test_id("bn-here").click()
    expect(chip).to_contain_text("On task A")


# ── Submit, a verdict, Reopen ─────────────────────────────────────────────────────────────────


def _block(url: str, task_id: int, start: str, end: str) -> None:
    api(url, "POST", f"/api/freelance/tasks/{task_id}/here", {"at": at(start)})
    api(url, "POST", "/api/freelance/timer/stop", {"at": at(end)})


def test_submit_under_the_minimum_warns_then_goes_ahead_and_a_verdict_folds_it_away(
    page, bench_url
):
    a, b = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    _block(bench_url, b, "03:00", "08:00")  # five hours: over the minimum
    open_bench(page, bench_url)

    card(page, a).get_by_test_id("bn-submit").click()
    warn = card(page, a).get_by_test_id("bn-warn")
    expect(warn).to_contain_text("Under the 4 h minimum: unpaid. Submit anyway?")
    assert task_of(bench_url, a)["state"] == "open"
    warn.get_by_role("button", name="Cancel").click()
    expect(warn).to_have_count(0)
    card(page, a).get_by_test_id("bn-submit").click()
    warn.get_by_role("button", name="Submit anyway").click()
    expect(card(page, a)).to_have_count(0)
    row = page.get_by_test_id("bn-submitted")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("task A · 1:00 · submitted Tue 10 10:00")
    assert task_of(bench_url, a)["state"] == "submitted"

    # Accepted folds it away; Reopen of the other brings it back
    row.get_by_role("button", name="Accepted").click()
    expect(row).to_have_count(0)
    assert task_of(bench_url, a)["verdict"] == "accepted"

    # over the minimum it is submitted at once, with no question
    card(page, b).get_by_test_id("bn-submit").click()
    expect(card(page, b)).to_have_count(0)
    row = page.get_by_test_id("bn-submitted")
    expect(row).to_contain_text("task B · 5:00")
    row.get_by_role("button", name="Reopen").click()
    expect(page.get_by_test_id("bn-submitted")).to_have_count(0)
    expect(card(page, b)).to_have_count(1)
    assert task_of(bench_url, b)["state"] == "open"


def test_a_refusal_of_the_api_is_the_pages_toast(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "05:00", "10:00")
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/start", {"at": at("09:00")})
    open_bench(page, bench_url)
    card(page, a).get_by_test_id("bn-submit").click()
    expect(toast(page)).to_contain_text("still running")
    expect(card(page, a)).to_have_count(1)


# ── the client timer ──────────────────────────────────────────────────────────────────────────


def test_the_client_timer_is_typed_compared_and_cleared(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    row = page.get_by_test_id("bn-ct")
    expect(row).to_contain_text("Your clock 1:00")
    expect(row.locator(".bn-ctname")).to_be_hidden()  # one source: no name
    box = row.get_by_label("Client timer")
    gap = page.get_by_test_id("bn-gap")
    expect(gap).to_be_hidden()

    box.fill("1:08")
    box.press("Tab")
    expect(gap).to_have_text("0:08 more on the client timer")
    assert api(bench_url, "GET", f"/api/freelance/client-timer?from={DAY}")[0]["minutes"] == 68
    box.fill("0:52")
    box.press("Tab")
    expect(gap).to_have_text("0:08 less on the client timer")
    box.fill("1:00")
    box.press("Tab")
    expect(gap).to_have_text("They match")
    box.fill("")
    box.press("Tab")
    expect(gap).to_be_hidden()
    assert api(bench_url, "GET", f"/api/freelance/client-timer?from={DAY}") == []

    # what is not h:mm is not saved
    box.fill("soon")
    box.press("Tab")
    expect(toast(page)).to_contain_text("h:mm")
    expect(box).to_have_value("")


# ── Still here? ───────────────────────────────────────────────────────────────────────────────


def test_still_here_appears_past_two_hours_and_one_answer_hides_it(page, bench_url):
    a, _ = make_tasks(bench_url)
    open_bench(page, bench_url)
    expect(page.get_by_test_id("bn-still")).to_have_count(0)
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/here", {"at": at("09:00")})  # one hour
    page.reload()
    expect(page.get_by_test_id("bench")).to_be_visible()
    expect(page.get_by_test_id("bn-still")).to_have_count(0)

    api(bench_url, "POST", "/api/freelance/timer/stop", {"at": at("09:30")})
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/here", {"at": at("07:00")})  # three hours
    page.reload()
    still = page.get_by_test_id("bn-still")
    expect(still).to_contain_text("Here since 07:00, 3:0")
    expect(still).to_contain_text("so far. Still?")
    still.get_by_role("button", name="Still here").click()
    expect(still).to_have_count(0)
    # remembered for this running time, even after a reload
    page.reload()
    expect(page.get_by_test_id("bench")).to_be_visible()
    expect(page.get_by_test_id("bn-chip")).to_contain_text("On task A")
    expect(page.get_by_test_id("bn-still")).to_have_count(0)


def test_i_left_then_stops_my_time_at_that_time(page, bench_url):
    a, _ = make_tasks(bench_url)
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/here", {"at": at("07:00")})
    open_bench(page, bench_url)
    still = page.get_by_test_id("bn-still")
    still.get_by_label("Time you left").fill("08:30")
    still.get_by_role("button", name="I left then").click()
    expect(page.get_by_test_id("bn-chip")).to_have_text("On no task")
    expect(still).to_have_count(0)
    blocks = task_of(bench_url, a)["blocks"]
    assert [(x["start_time"], x["end_time"]) for x in blocks] == [("07:00", "08:30")]


# ── the rule card ─────────────────────────────────────────────────────────────────────────────


def test_the_rule_card_adds_a_rule_from_today_and_the_line_changes(page, bench_url):
    make_tasks(
        bench_url,
        rule={
            "valid_from": "2026-11-01",
            "counts_machine": False,
            "min_hours": None,
            "target_hours": None,
        },
    )
    open_bench(page, bench_url)
    rule = page.get_by_test_id("bn-rule")
    expect(rule).to_have_text("my time only")
    page.get_by_role("button", name="Change the rule of Northwind / Reviews").click()
    cardf = page.get_by_test_id("bn-rule-card")
    expect(cardf.get_by_label("From")).to_have_value(DAY)
    cardf.get_by_label("Machine time counts").check()
    cardf.get_by_label("Minimum hours").fill("3")
    cardf.get_by_label("Target hours").fill("5")
    cardf.get_by_role("button", name="Save").click()
    expect(rule).to_have_text("machine counts · minimum 3 h · target 5 h")
    expect(cardf).to_have_count(0)
    rules = api(bench_url, "GET", "/api/freelance/projects")[0]["rules"]
    assert sorted(r["valid_from"] for r in rules) == ["2026-11-01", DAY]


# ── the gauge, the client timer's day and the lanes ───────────────────────────────────────────


def test_the_gauge_and_the_client_timers_own_day_stepper(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "05:00", "09:00")  # four hours: the minimum, not the target
    open_bench(page, bench_url)
    c = card(page, a)
    expect(c.get_by_test_id("bn-hours")).to_have_text("4:00")
    expect(c.get_by_test_id("bn-left")).to_have_text("2:00 to the target")
    expect(c.locator(".bn-notch")).to_have_class("bn-notch is-met")

    # the head has no day stepper: the day belongs to the client timer line, a lane has no day
    expect(
        page.locator("main .page-head").get_by_role("button", name="Previous day")
    ).to_have_count(0)
    nxt = page.get_by_role("button", name="Next day")
    expect(page.get_by_test_id("bn-day")).to_have_text("Tue, Nov 10")  # today by default
    expect(nxt).to_be_disabled()  # never past today
    row = page.get_by_test_id("bn-ct")
    expect(row).to_contain_text("Your clock 4:00")
    page.get_by_role("button", name="Previous day").click()
    expect(page.get_by_test_id("bn-day")).to_have_text("Mon, Nov 9")
    expect(nxt).to_be_enabled()
    expect(row).to_contain_text("Your clock 0:00")  # nothing of mine on that day
    expect(c.locator(".bn-sp[data-kind=me]")).to_have_count(1)  # the lanes did not move
    box = row.get_by_label("Client timer")
    box.fill("0:30")
    box.press("Tab")
    expect(page.get_by_test_id("bn-gap")).to_have_text("0:30 more on the client timer")
    assert [
        (r["date"], r["minutes"]) for r in api(bench_url, "GET", "/api/freelance/client-timer")
    ] == [("2026-11-09", 30)]
    nxt.click()
    expect(page.get_by_test_id("bn-day")).to_have_text("Tue, Nov 10")
    expect(row).to_contain_text("Your clock 4:00")
    expect(box).to_have_value("")


def test_the_lanes_have_a_label_and_every_span_says_what_it_is(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/start", {"at": at("08:30")})
    open_bench(page, bench_url)
    lane = card(page, a).get_by_test_id("bn-lane")
    expect(lane).to_have_attribute("role", "group")
    expect(lane).to_have_attribute(
        "aria-label", "task A, 2:00 of 6:00"
    )  # hour of mine + 1:30 of machine, overlapping
    spans = lane.locator(".bn-sp")
    expect(spans).to_have_count(2)
    kinds = spans.evaluate_all(
        "els => els.map(e => [e.dataset.kind, e.dataset.id, !!e.dataset.running])"
    )
    by_kind = {k[0]: k for k in kinds}
    assert set(by_kind) == {"me", "machine"}
    assert by_kind["me"][1] and by_kind["machine"][1]  # a block id and a machine span id
    assert [by_kind["me"][2], by_kind["machine"][2]] == [False, True]  # only the machine still runs


# ── the phone ─────────────────────────────────────────────────────────────────────────────────


def test_on_a_phone_the_three_buttons_share_a_row_and_nothing_scrolls_sideways(page, bench_url):
    a, _ = make_tasks(bench_url)
    page.set_viewport_size({"width": 375, "height": 800})
    open_bench(page, bench_url)
    expect(card(page, a)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    boxes = (
        card(page, a)
        .locator(".bn-actions .bn-btn")
        .evaluate_all(
            "els => els.map(e => { const r = e.getBoundingClientRect();"
            " return [r.top, r.height, r.width]; })"
        )
    )
    assert len(boxes) == 3
    assert max(b[0] for b in boxes) - min(b[0] for b in boxes) < 2, boxes
    assert all(b[1] >= 40 for b in boxes), boxes


# ── correcting a span: select, drag, type, delete, undo ───────────────────────────────────────


def _mine(page, task_id: int):
    """The button of the first block of mine on a task's lane."""
    return card(page, task_id).locator(".bn-sp[data-kind=me] .bn-sp-b").first


def _machine(page, task_id: int):
    return card(page, task_id).locator(".bn-sp[data-kind=machine] .bn-sp-b").first


def _edit(page, task_id: int):
    return card(page, task_id).get_by_test_id("bn-edit")


def _grip(page, task_id: int, which: str, kind: str = "me"):
    """The handle of the start or the end of a span of a task."""
    return card(page, task_id).locator(f".bn-sp[data-kind={kind}] .bn-h--{which}").first


def _px_per_minute(page, task_id: int, minutes: int) -> float:
    """Pixels a minute is wide, read from the first block of mine, which lasts `minutes`."""
    # the layout width: the span grows in when it appears, and a bounding box is scaled by that
    span = card(page, task_id).locator(".bn-sp[data-kind=me]").first
    return span.evaluate("e => e.offsetWidth") / minutes


def _settle(page, handle) -> None:
    """Wait until the span of ``handle`` has stopped moving: after a correction the lane takes a
    new time window and its spans ease into place, and a span that was just drawn grows in. A
    box read before that is where it was, or smaller than it will be."""
    # After a correction the lane takes a new time window and its spans ease into place: wait for
    # the page to have drawn and for that easing to end, or the box read here is where it was.
    page.evaluate(
        """async h => {
          const sp = h.closest('.bn-sp');
          for (;;) {
            await new Promise(r => Alpine.nextTick(r));
            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
            const running = sp.getAnimations().filter(a => a.playState === 'running' || a.pending);
            if (!running.length) return;
            await Promise.all(running.map(a => a.finished.catch(() => {})));
          }
        }""",
        handle.element_handle(),
    )


def _drag(page, handle, px: float) -> None:
    _settle(page, handle)
    box = handle.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + px, y, steps=10)
    page.mouse.up()


def _blocks(url: str, task_id: int) -> list[dict]:
    return [b for b in api(url, "GET", "/api/freelance/blocks") if b["task_id"] == task_id]


def _wait_saved(page) -> None:
    """The bench has nothing waiting to be saved."""
    expect(page.get_by_test_id("bench")).not_to_have_attribute("data-pending", "1")


def test_a_span_of_a_task_is_a_button_and_the_you_lane_stays_a_picture(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "07:07", "07:16")
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/start", {"at": at("08:28")})
    api(
        bench_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine/end",
        {"source": "typed", "at": at("09:30")},
    )
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/here", {"at": at("09:40")})
    open_bench(page, bench_url)
    lane = card(page, a).get_by_test_id("bn-lane")
    expect(lane).to_have_attribute("role", "group")
    expect(lane.get_by_role("button", name="Mine, 07:07 to 07:16, 0:09")).to_have_count(1)
    expect(lane.get_by_role("button", name="Machine, 08:28 to 09:30, 1:02")).to_have_count(1)
    # my running time has no id yet: nothing to select
    expect(lane.locator(".bn-sp[data-running='1'][data-kind=me]")).to_have_count(1)
    expect(lane.locator(".bn-sp[data-running='1'][data-kind=me] button")).to_have_count(0)
    you = page.get_by_test_id("bn-you")
    expect(you).to_have_attribute("role", "img")
    expect(you.locator("button, [role=slider]")).to_have_count(0)
    # selecting opens one row; the same span again closes it
    mine = lane.get_by_role("button", name="Mine, 07:07 to 07:16, 0:09")
    expect(_edit(page, a)).to_have_count(0)
    mine.click()
    edit = _edit(page, a)
    expect(edit).to_have_count(1)
    expect(edit.get_by_test_id("bn-kind-me")).to_have_attribute("aria-pressed", "true")
    expect(edit.get_by_test_id("bn-kind-machine")).to_have_attribute("aria-pressed", "false")
    expect(edit.get_by_label("Start time")).to_have_value("07:07")
    expect(edit.get_by_label("End time")).to_have_value("07:16")
    expect(mine).to_have_attribute("aria-pressed", "true")
    # another span moves the row
    lane.get_by_role("button", name="Machine, 08:28 to 09:30, 1:02").click()
    expect(edit).to_have_count(1)
    expect(edit.get_by_test_id("bn-kind-machine")).to_have_attribute("aria-pressed", "true")
    expect(edit.get_by_label("Start time")).to_have_value("08:28")
    expect(mine).to_have_attribute("aria-pressed", "false")
    lane.get_by_role("button", name="Machine, 08:28 to 09:30, 1:02").click()
    expect(edit).to_have_count(0)


def test_a_span_off_today_is_typed_with_its_date_and_one_that_runs_has_only_a_start(
    page, bench_url
):
    a, b = make_tasks(bench_url)
    api(
        bench_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine/start",
        {"at": "2026-11-09T20:28"},
    )
    api(
        bench_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine/end",
        {"source": "typed", "at": at("01:12")},
    )
    api(bench_url, "POST", f"/api/freelance/tasks/{b}/machine/start", {"at": at("09:00")})
    open_bench(page, bench_url)
    card(page, a).get_by_role("button", name="Machine, Mon 9 20:28 to Tue 10 01:12, 4:44").click()
    edit = _edit(page, a)
    expect(edit.get_by_label("Start time")).to_have_attribute("type", "datetime-local")
    expect(edit.get_by_label("Start time")).to_have_value("2026-11-09T20:28")
    expect(edit.get_by_label("End time")).to_have_value("2026-11-10T01:12")
    expect(_grip(page, a, "s", "machine")).to_have_attribute("aria-valuetext", "Mon 9 20:28")
    expect(_grip(page, a, "e", "machine")).to_have_attribute("aria-valuetext", "01:12")
    # a date and a time typed in one field move the start to another day
    edit.get_by_label("Start time").fill("2026-11-09T19:45")
    expect(toast(page)).to_have_text("task A · Mon 9 19:45 to Tue 10 01:12")
    span = task_of(bench_url, a)["machine_spans"][0]
    assert (span["started_at"][:16], span["ended_at"][:16]) == ("2026-11-09T19:45", at("01:12"))

    # a machine that runs has only its start
    _machine(page, b).click()
    edit = _edit(page, b)
    expect(edit.get_by_label("Start time")).to_have_attribute("type", "time")
    expect(edit.get_by_label("Start time")).to_have_value("09:00")
    expect(edit.get_by_label("End time")).to_have_count(0)
    expect(edit).to_contain_text("running")
    expect(_grip(page, b, "s", "machine")).to_have_count(1)
    expect(_grip(page, b, "e", "machine")).to_have_count(0)


def test_dragging_the_end_of_a_block_moves_it_in_steps_of_five_minutes_and_stops_at_now(
    page, bench_url
):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    ppm = _px_per_minute(page, a, 60)
    _mine(page, a).click()
    end = _grip(page, a, "e")
    expect(end).to_have_attribute("aria-valuetext", "09:00")

    _drag(page, end, 27 * ppm)  # 27 minutes snap to 25
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:25")
    assert [(x["start_time"], x["end_time"]) for x in _blocks(bench_url, a)] == [("08:00", "09:25")]
    expect(toast(page)).to_have_text("task A · 08:00 to 09:25")
    expect(end).to_have_attribute("aria-valuetext", "09:25")
    expect(_edit(page, a)).to_have_count(1)  # the drag did not close the row

    # the start moves the same way, and is not taken past the end
    _drag(page, _grip(page, a, "s"), 3 * ppm)
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:20")
    assert [(x["start_time"], x["end_time"]) for x in _blocks(bench_url, a)] == [("08:05", "09:25")]
    _drag(page, _grip(page, a, "s"), 600 * ppm)
    expect(_grip(page, a, "s")).to_have_attribute("aria-valuetext", "09:20")
    _wait_saved(page)  # a handle is not taken while the last move is still being saved

    # never past now (10:00), however far the pointer goes
    _drag(page, end, 120 * ppm)
    expect(end).to_have_attribute("aria-valuetext", "10:00")
    _wait_saved(page)
    assert _blocks(bench_url, a)[0]["end_time"] == "10:00"


def test_the_same_end_moves_with_the_keyboard_one_request_per_burst(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    puts = []
    page.on("request", lambda r: puts.append(r.url) if r.method == "PUT" else None)
    _mine(page, a).click()
    end = _grip(page, a, "e")
    end.focus()
    for _ in range(3):
        end.press("ArrowRight")
    expect(end).to_have_attribute("aria-valuetext", "09:15")
    _wait_saved(page)
    assert _blocks(bench_url, a)[0]["end_time"] == "09:15"
    assert len(puts) == 1, puts
    expect(end).to_be_focused()  # the redraw did not take the focus away

    end.press("Shift+ArrowLeft")
    expect(end).to_have_attribute("aria-valuetext", "09:00")
    _wait_saved(page)
    assert _blocks(bench_url, a)[0]["end_time"] == "09:00"

    end.press("Shift+ArrowRight")
    expect(end).to_have_attribute("aria-valuetext", "09:15")
    _wait_saved(page)
    end.press("End")  # the limit is now, 10:00
    expect(end).to_have_attribute("aria-valuetext", "10:00")
    _wait_saved(page)
    assert _blocks(bench_url, a)[0]["end_time"] == "10:00"
    end.press("ArrowRight")  # there is nowhere further
    end.press("Shift+ArrowRight")
    expect(end).to_have_attribute("aria-valuetext", "10:00")
    end.press("Home")  # a step after the start
    expect(end).to_have_attribute("aria-valuetext", "08:05")
    _wait_saved(page)
    assert _blocks(bench_url, a)[0]["end_time"] == "08:05"
    assert end.get_attribute("role") == "slider"
    assert end.get_attribute("aria-label").startswith("End of my span")


def test_a_drag_stops_at_the_next_block_and_a_typed_time_that_overlaps_is_refused(page, bench_url):
    a, b = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    _block(bench_url, b, "09:30", "10:00")
    open_bench(page, bench_url)
    ppm = _px_per_minute(page, a, 60)
    _mine(page, a).click()
    _drag(page, _grip(page, a, "e"), 90 * ppm)
    expect(_grip(page, a, "e")).to_have_attribute("aria-valuetext", "09:30")
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:30")
    assert _blocks(bench_url, a)[0]["end_time"] == "09:30"

    # typed: the API refuses, its sentence is the toast and the span stays where it was
    box = _edit(page, a).get_by_label("End time")
    box.fill("09:45")
    expect(toast(page)).to_contain_text("overlaps the block of 09:30-10:00 on 'task B'")
    expect(box).to_have_value("09:30")
    assert _blocks(bench_url, a)[0]["end_time"] == "09:30"
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:30")


def test_a_drag_the_api_refuses_puts_the_span_back_and_says_why(page, bench_url):
    a, b = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    _block(bench_url, b, "09:30", "10:00")
    open_bench(page, bench_url)
    ppm = _px_per_minute(page, a, 60)
    # the block of B moves on the server behind the page's back: the page still thinks 09:30 is free
    other = _blocks(bench_url, b)[0]
    api(
        bench_url,
        "PUT",
        f"/api/freelance/blocks/{other['id']}",
        {"date": DAY, "source_id": other["source_id"], "start_time": "09:15", "end_time": "10:00"},
    )
    _mine(page, a).click()
    _drag(page, _grip(page, a, "e"), 30 * ppm)
    expect(toast(page)).to_contain_text("overlaps the block of 09:15-10:00")
    expect(_grip(page, a, "e")).to_have_attribute("aria-valuetext", "09:00")
    assert _blocks(bench_url, a)[0]["end_time"] == "09:00"
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:00")


def test_typed_times_on_a_block_and_on_a_machine_span_keep_what_they_do_not_change(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    api(
        bench_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine/start",
        {"at": at("05:00"), "label": "gpu"},
    )
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/seen?label=gpu", {"at": at("06:00")})
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/end?label=gpu", {"source": "seen"})
    open_bench(page, bench_url)

    _mine(page, a).click()
    edit = _edit(page, a)
    edit.get_by_label("Start time").fill("08:10")
    expect(toast(page)).to_have_text("task A · 08:10 to 09:00")
    assert [(x["start_time"], x["end_time"]) for x in _blocks(bench_url, a)] == [("08:10", "09:00")]
    edit.get_by_label("End time").fill("09:20")
    expect(toast(page)).to_have_text("task A · 08:10 to 09:20")
    assert [(x["start_time"], x["end_time"]) for x in _blocks(bench_url, a)] == [("08:10", "09:20")]
    expect(card(page, a).get_by_test_id("bn-hours")).to_contain_text(
        "2:10"
    )  # 1:10 and the machine's hour

    # the machine span keeps its label and its last sighting; a moved end that was "seen" is typed
    _machine(page, a).click()
    edit = _edit(page, a)
    expect(edit.get_by_test_id("bn-kind-machine")).to_have_attribute("aria-pressed", "true")
    edit.get_by_label("Start time").fill("04:30")
    expect(toast(page)).to_have_text("task A · 04:30 to 06:00")
    span = task_of(bench_url, a)["machine_spans"][0]
    assert (span["started_at"][:16], span["ended_at"][:16]) == (at("04:30"), at("06:00"))
    assert (span["end_source"], span["label"]) == ("seen", "gpu")  # the end did not move
    edit.get_by_label("End time").fill("06:30")
    expect(toast(page)).to_have_text("task A · 04:30 to 06:30")
    span = task_of(bench_url, a)["machine_spans"][0]
    assert (span["started_at"][:16], span["ended_at"][:16]) == (at("04:30"), at("06:30"))
    assert (span["end_source"], span["label"], span["last_seen_at"][:16]) == (
        "typed",
        "gpu",
        at("06:00"),
    )


def test_undo_after_a_move_and_after_a_typed_time_restores_the_previous_times(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/start", {"at": at("05:00")})
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/seen", {"at": at("06:00")})
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/end", {"source": "seen"})
    open_bench(page, bench_url)
    ppm = _px_per_minute(page, a, 60)
    _mine(page, a).click()
    _drag(page, _grip(page, a, "e"), 20 * ppm)
    expect(toast(page)).to_have_text("task A · 08:00 to 09:20")
    page.locator(".ribbon-action").click()
    expect(_grip(page, a, "e")).to_have_attribute("aria-valuetext", "09:00")
    assert [(x["start_time"], x["end_time"]) for x in _blocks(bench_url, a)] == [("08:00", "09:00")]

    # a machine span that was seen gets back its source, not only its time
    _machine(page, a).click()
    _edit(page, a).get_by_label("End time").fill("06:20")
    expect(toast(page)).to_have_text("task A · 05:00 to 06:20")
    assert task_of(bench_url, a)["machine_spans"][0]["end_source"] == "typed"
    page.locator(".ribbon-action").click()
    expect(_edit(page, a).get_by_label("End time")).to_have_value("06:00")
    span = task_of(bench_url, a)["machine_spans"][0]
    assert (span["ended_at"][:16], span["end_source"]) == (at("06:00"), "seen")


def test_delete_a_block_and_undo_brings_it_back_with_its_task_and_rate(page, bench_url):
    a, b = make_tasks(bench_url)
    source = api(bench_url, "GET", "/api/freelance/sources")[0]["id"]
    api(
        bench_url,
        "POST",
        "/api/freelance/blocks",
        {
            "date": DAY,
            "source_id": source,
            "start_time": "08:00",
            "end_time": "08:09",
            "notes": "first pass",
            "task_id": a,
            "rate": 75,
        },
    )
    open_bench(page, bench_url)
    _mine(page, a).click()
    _edit(page, a).get_by_role("button", name="Delete").click()
    expect(toast(page)).to_have_text("Removed 0:09 of task A")
    expect(_edit(page, a)).to_have_count(0)
    expect(card(page, a).locator(".bn-sp")).to_have_count(0)
    assert _blocks(bench_url, a) == []

    page.locator(".ribbon-action").click()
    expect(card(page, a).locator(".bn-sp[data-kind=me]")).to_have_count(1)
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("0:09")
    (back,) = _blocks(bench_url, a)
    assert (back["start_time"], back["end_time"], back["notes"], back["rate"]) == (
        "08:00",
        "08:09",
        "first pass",
        75,
    )
    assert _blocks(bench_url, b) == []


def test_delete_a_machine_span_and_undo_starts_one_with_every_old_field(page, bench_url):
    a, _ = make_tasks(bench_url)
    api(
        bench_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine/start",
        {"at": at("07:00"), "label": "gpu"},
    )
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/seen?label=gpu", {"at": at("08:00")})
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/end?label=gpu", {"source": "seen"})
    before = task_of(bench_url, a)["machine_spans"][0]
    open_bench(page, bench_url)
    _machine(page, a).click()
    _edit(page, a).get_by_role("button", name="Delete").click()
    expect(toast(page)).to_have_text("Removed 1:00 of task A")
    assert task_of(bench_url, a)["machine_spans"] == []
    expect(card(page, a).locator(".bn-sp")).to_have_count(0)

    page.locator(".ribbon-action").click()
    expect(card(page, a).locator(".bn-sp[data-kind=machine]")).to_have_count(1)
    (after,) = task_of(bench_url, a)["machine_spans"]
    keys = ("started_at", "ended_at", "end_source", "last_seen_at", "noticed_at", "label")
    assert {k: after[k] for k in keys} == {k: before[k] for k in keys}


def test_a_drag_neither_opens_nor_closes_the_row_and_escape_closes_it_on_tasks(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    ppm = _px_per_minute(page, a, 60)
    # the handle of a span that is not selected shows on hover; dragging it opens nothing
    card(page, a).locator(".bn-sp[data-kind=me]").hover()
    _drag(page, _grip(page, a, "e"), 10 * ppm)
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:10")
    expect(_edit(page, a)).to_have_count(0)

    _mine(page, a).click()
    expect(_edit(page, a)).to_have_count(1)
    _drag(page, _grip(page, a, "e"), 10 * ppm)
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:20")
    expect(_edit(page, a)).to_have_count(1)  # and it does not close an open row either
    expect(_mine(page, a)).to_have_attribute("aria-pressed", "true")

    page.keyboard.press("Escape")
    expect(_edit(page, a)).to_have_count(0)
    assert page.evaluate("location.hash") == "#tasks"
    expect(page.get_by_test_id("bench")).to_be_visible()
    # from a handle too: the row closes first
    _mine(page, a).click()
    _grip(page, a, "e").focus()
    _grip(page, a, "e").press("Escape")
    expect(_edit(page, a)).to_have_count(0)
    assert page.evaluate("location.hash") == "#tasks"


def test_a_redraw_in_the_middle_of_a_drag_does_not_undo_it(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    ppm = _px_per_minute(page, a, 60)
    _mine(page, a).click()
    box = _grip(page, a, "e").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 15 * ppm, y, steps=5)
    expect(_grip(page, a, "e")).to_have_attribute("aria-valuetext", "09:15")
    # the tick that redraws the bench, and a read of the server's answer
    page.evaluate(
        "() => { const el = document.querySelector('[data-testid=bench]');"
        " const d = Alpine.$data(el.closest('[x-data]'));"
        " d._benchBuild(); return d.benchLoad(); }"
    )
    expect(_grip(page, a, "e")).to_have_attribute("aria-valuetext", "09:15")
    page.mouse.move(x + 20 * ppm, y, steps=5)
    expect(_grip(page, a, "e")).to_have_attribute("aria-valuetext", "09:20")
    page.mouse.up()
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:20")
    assert _blocks(bench_url, a)[0]["end_time"] == "09:20"


# ── the log of a task, copied ─────────────────────────────────────────────────────────────────

CLIP_STUB = """
window.__clip = [];
window.__clipFail = false;
Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
  writeText: t => window.__clipFail ? Promise.reject(new Error('no'))
    : (window.__clip.push(t), Promise.resolve()),
} });
"""


def test_copy_the_log_writes_the_table_the_cli_prints(page, bench_url, tmp_path):
    a, b = make_tasks(bench_url)
    source = api(bench_url, "GET", "/api/freelance/sources")[0]["id"]
    api(
        bench_url,
        "POST",
        "/api/freelance/blocks",
        {
            "date": DAY,
            "source_id": source,
            "start_time": "08:00",
            "end_time": "09:00",
            "notes": "first pass",
            "task_id": a,
        },
    )
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/start", {"at": "2026-11-09T20:28"})
    api(
        bench_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine/end",
        {"source": "typed", "at": at("01:12")},
    )
    api(
        bench_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine/start",
        {"at": at("09:00"), "label": "gpu"},
    )
    api(bench_url, "POST", f"/api/freelance/tasks/{b}/submit", {})
    env = {k: v for k, v in os.environ.items() if not k.startswith("KRONOS_")}
    env.update(
        {
            "KRONOS_LOCAL_URL": bench_url,
            "KRONOS_INT_URL": bench_url,
            "KRONOS_PROD_URL": bench_url,
            "KRONOS_BACKUP_DIR": str(tmp_path),
            "PYTHONIOENCODING": "utf-8",
        }
    )
    cli = subprocess.run(
        [sys.executable, "bin/kronos.py", "task", "log", "task A"],
        cwd=str(BACKEND_DIR.parent),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert cli.returncode == 0, cli.stderr
    expected = cli.stdout.strip()
    assert expected.count("\n") == 4 and "2026-11-10 01:12" in expected and "running" in expected

    page.add_init_script(CLIP_STUB)
    open_bench(page, bench_url)
    card(page, a).get_by_role("button", name="Copy the log of task A").click()
    expect(toast(page)).to_have_text("Log copied")
    assert page.evaluate("window.__clip") == [expected]

    # the submitted line has the same button
    page.get_by_test_id("bn-submitted").get_by_role("button", name="Copy the log of task B").click()
    # the first copy's toast says the same: wait for the second text itself
    page.wait_for_function("() => window.__clip.length === 2")

    # a clipboard that refuses is said, not hidden
    page.evaluate("window.__clipFail = true")
    card(page, a).get_by_title("Copy the log").click()
    expect(toast(page)).to_have_text("Could not copy the log")


# ── the phone ─────────────────────────────────────────────────────────────────────────────────


def test_on_a_phone_the_handles_are_big_enough_and_the_edit_row_stays_inside(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    page.set_viewport_size({"width": 375, "height": 800})
    open_bench(page, bench_url)
    _mine(page, a).click()
    edit = _edit(page, a)
    expect(edit).to_be_visible()
    lane = card(page, a).get_by_test_id("bn-lane").bounding_box()
    assert lane["height"] >= 36, lane
    for which in ("s", "e"):
        _settle(page, _grip(page, a, which))
        box = _grip(page, a, which).bounding_box()
        assert box["width"] >= 24 and box["height"] >= 30, box
    box = edit.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 375, box
    for child in edit.locator("input, button").all():
        cb = child.bounding_box()
        assert cb["x"] >= 0 and cb["x"] + cb["width"] <= 375, cb
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


# ── what a task pays ──────────────────────────────────────────────────────────────────────────

PER_TASK_RULE = {
    "valid_from": "2026-11-01",
    "counts_machine": False,
    "pay_per_task": True,
    "on_submit": 100,
    "on_accept": 400,
}


def test_the_rule_card_saves_a_per_task_rule_and_the_header_says_it(page, bench_url):
    make_tasks(
        bench_url,
        rule={"valid_from": "2026-11-01", "counts_machine": False},
    )
    open_bench(page, bench_url)
    rule = page.get_by_test_id("bn-rule")
    expect(rule).to_have_text("my time only")
    page.get_by_role("button", name="Change the rule of Northwind / Reviews").click()
    cardf = page.get_by_test_id("bn-rule-card")
    # the pay fields are hidden until the box is ticked, and the hourly part until its button
    expect(cardf.get_by_label("On submit")).to_have_count(0)
    cardf.get_by_label("Pays per task").check()
    expect(cardf.get_by_label("Rate per hour")).to_have_count(0)
    cardf.get_by_label("On submit").fill("100")
    cardf.get_by_label("On acceptance").fill("400")
    cardf.get_by_role("button", name="+ Add hourly part").click()
    expect(cardf.get_by_role("button", name="+ Add hourly part")).to_have_count(0)
    cardf.get_by_label("Rate per hour").fill("50")
    cardf.get_by_label("From hour").fill("6")
    cardf.get_by_label("Up to hour").fill("8")
    cardf.get_by_role("button", name="Save").click()
    expect(cardf).to_have_count(0)
    expect(rule).to_have_text(
        "my time only · pays 100 on submit, 400 on acceptance, 50/h from 6 h to 8 h"
    )
    saved = api(bench_url, "GET", "/api/freelance/projects")[0]["rules"][-1]
    assert (saved["valid_from"], saved["pay_per_task"]) == (DAY, True)
    assert [saved[k] for k in ("on_submit", "on_accept", "hourly_rate")] == [100, 400, 50]
    assert [saved["hourly_from"], saved["hourly_cap"]] == [6, 8]

    # the card opens with what the rule says, and a rule by the hour clears all of it
    page.get_by_role("button", name="Change the rule of Northwind / Reviews").click()
    cardf = page.get_by_test_id("bn-rule-card")
    expect(cardf.get_by_label("Pays per task")).to_be_checked()
    expect(cardf.get_by_label("On acceptance")).to_have_value("400")
    expect(cardf.get_by_label("Up to hour")).to_have_value("8")
    cardf.get_by_label("Pays per task").uncheck()
    expect(cardf.get_by_label("On submit")).to_have_count(0)
    cardf.get_by_role("button", name="Save").click()
    expect(cardf).to_have_count(0)
    expect(rule).to_have_text("my time only")
    last = api(bench_url, "GET", "/api/freelance/projects")[0]["rules"][-1]
    assert (
        last["pay_per_task"] is False and last["on_submit"] is None and last["hourly_cap"] is None
    )


def test_a_new_project_can_pay_per_task_from_the_new_task_form(page, bench_url):
    open_bench(page, bench_url)
    page.get_by_role("button", name="+ New task").click()
    form = page.get_by_test_id("bn-new")
    form.get_by_label("Task name").fill("task A")
    form.get_by_label("Project name").fill("Reviews")
    form.get_by_label("Pays per task").check()
    form.get_by_label("On acceptance").fill("12.5")
    form.get_by_role("button", name="Create task").click()
    expect(page.get_by_test_id("bn-task")).to_have_count(1)
    expect(page.get_by_test_id("bn-rule")).to_have_text("my time only · pays 12.5 on acceptance")
    rule = api(bench_url, "GET", "/api/freelance/projects")[0]["rules"][0]
    assert (rule["pay_per_task"], rule["on_submit"], rule["on_accept"]) == (True, None, 12.5)


def test_a_wrong_amount_is_the_toast_and_saves_nothing(page, bench_url):
    make_tasks(bench_url, rule={"valid_from": "2026-11-01", "counts_machine": False})
    open_bench(page, bench_url)
    page.get_by_role("button", name="Change the rule of Northwind / Reviews").click()
    cardf = page.get_by_test_id("bn-rule-card")
    cardf.get_by_label("Pays per task").check()
    cardf.get_by_label("On submit").fill("abc")
    cardf.get_by_role("button", name="Save").click()
    expect(toast(page)).to_contain_text("On submit must be a number")
    assert len(api(bench_url, "GET", "/api/freelance/projects")[0]["rules"]) == 1


def test_a_task_submitted_then_accepted_shows_its_money_and_leaves(page, bench_url):
    (a,) = make_tasks(bench_url, rule=PER_TASK_RULE, names=("task A",))
    _block(bench_url, a, "08:00", "10:00")
    open_bench(page, bench_url)
    # open: nothing earned, so no money on the card
    expect(card(page, a)).not_to_contain_text("earned")
    card(page, a).get_by_test_id("bn-submit").click()
    row = page.get_by_test_id("bn-submitted")
    # 100 earned on submit, 400 waiting for the acceptance; the euro as the page writes money
    expect(row).to_contain_text(
        "task A · 2:00 · €100.00 earned · €400.00 on acceptance · submitted Tue 10 10:00"
    )
    pay = task_of(bench_url, a)["pay"]
    assert (pay["earned"], pay["pending"]) == (100, 400)
    row.get_by_role("button", name="Accepted").click()
    expect(page.get_by_test_id("bn-submitted")).to_have_count(0)
    pay = task_of(bench_url, a)["pay"]
    assert (pay["earned"], pay["pending"]) == (500, 0)
    assert [(e["kind"], e["date"]) for e in pay["events"]] == [("submit", DAY), ("accept", DAY)]


def test_a_task_under_the_minimum_says_unpaid_on_its_folded_line(page, bench_url):
    rule = {**PER_TASK_RULE, "min_hours": 4}
    (a,) = make_tasks(bench_url, rule=rule, names=("task A",))
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    card(page, a).get_by_test_id("bn-submit").click()
    card(page, a).get_by_role("button", name="Submit anyway").click()
    row = page.get_by_test_id("bn-submitted")
    expect(row).to_contain_text(
        "task A · 1:00 · Unpaid: under the minimum · submitted Tue 10 10:00"
    )
    assert task_of(bench_url, a)["pay"]["unpaid_reason"] == "under the minimum"


def test_a_rule_by_the_hour_writes_nothing_about_money_on_the_folded_line(page, bench_url):
    (a,) = make_tasks(bench_url, names=("task A",))
    _block(bench_url, a, "03:00", "08:00")
    open_bench(page, bench_url)
    card(page, a).get_by_test_id("bn-submit").click()
    row = page.get_by_test_id("bn-submitted")
    expect(row.locator(".bn-subtext")).to_have_text("task A · 5:00 · submitted Tue 10 10:00")


def test_the_pages_own_sums_count_what_a_task_earned(page, bench_url):
    """Weeks and Year add money up in the page, from the blocks. A task paid per task earns on
    the day it is submitted, with no block to carry it: the page reads those lines too."""
    a, _ = make_tasks(bench_url, PER_TASK_RULE)
    _block(bench_url, a, "08:00", "09:00")
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/submit", {"on": DAY})
    open_bench(page, bench_url)
    expect(page.get_by_test_id("bn-submitted")).to_have_count(1)
    page.wait_for_function(
        "() => Alpine.$data(document.querySelector('[x-data]')).taskMoney.length === 1"
    )
    total, lines = page.evaluate(
        """day => {
          const app = Alpine.$data(document.querySelector('[x-data]'));
          const all = app.flLines(app.blocks, { sources: null, from: day, to: day });
          return [app.lineEur(all), all.map(l => [l.minutes, l.eur, l.paid, !!l.block])];
        }""",
        DAY,
    )
    earned = task_of(bench_url, a)["pay"]["earned"]
    assert earned > 0
    # the block: an hour of mine that bills nothing by itself; the event: no minutes, the money
    assert lines == [[60, 0, False, True], [0, earned, False, False]]
    assert total == earned
    summary = api(bench_url, "GET", "/api/freelance/summary?year=2026")
    assert summary["total"]["gross_eur"] == earned


# ── shared time: one block of mine on two tasks, two tasks at once ────────────────────────────


def _share(url: str, task_id: int, start: str, end: str, others=()) -> int:
    """A block of mine on `task_id` from `start` to `end`, shared with the tasks `others`."""
    source = api(url, "GET", "/api/freelance/sources")[0]["id"]
    made = api(
        url,
        "POST",
        "/api/freelance/blocks",
        {
            "date": DAY,
            "source_id": source,
            "start_time": start,
            "end_time": end,
            "task_id": task_id,
        },
    )
    for other in others:
        api(url, "POST", f"/api/freelance/blocks/{made['id']}/tasks/{other}")
    return made["id"]


def _also(page, task_id: int):
    return card(page, task_id).get_by_test_id("bn-also")


def test_also_shows_only_while_i_am_on_a_task_and_the_chip_names_both(page, bench_url):
    a, b, c = make_tasks(bench_url, names=("task A", "task B", "task C"))
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/here", {"at": at("09:00")})
    open_bench(page, bench_url)
    # on A: the cards I am not on offer "Also", the one I am on does not
    expect(_also(page, a)).to_have_count(0)
    expect(_also(page, b)).to_have_count(1)
    expect(_also(page, c)).to_have_count(1)
    expect(_also(page, b)).to_have_attribute("title", "On this one too, at the same time")
    expect(_also(page, b)).to_have_text("Also")

    _also(page, b).click()
    expect(page.get_by_test_id("bn-chip")).to_have_text("On task A + task B · 0:00")
    for t in (a, b):
        expect(card(page, t).get_by_test_id("bn-here")).to_have_attribute("aria-pressed", "true")
        expect(card(page, t).get_by_test_id("bn-state")).to_have_text("you")
        expect(_also(page, t)).to_have_count(0)
    expect(_also(page, c)).to_have_count(1)
    # the stretch up to now is one block, shared (09:00-10:00 is zero long when both start together)
    timer = api(bench_url, "GET", "/api/freelance/timer")
    assert [t["task_name"] for t in timer["tasks"]] == ["task A", "task B"]

    # I am on A and B; "I'm here" on A leaves A only, B goes on
    card(page, a).get_by_test_id("bn-here").click()
    expect(page.get_by_test_id("bn-chip")).to_contain_text("On task B")
    expect(page.get_by_test_id("bn-chip")).not_to_contain_text("task A")
    expect(card(page, a).get_by_test_id("bn-here")).to_have_attribute("aria-pressed", "false")
    expect(card(page, b).get_by_test_id("bn-here")).to_have_attribute("aria-pressed", "true")
    expect(_also(page, a)).to_have_count(1)
    # and when I am on no task there is no "Also" anywhere
    card(page, b).get_by_test_id("bn-here").click()
    expect(page.get_by_test_id("bn-chip")).to_have_text("On no task")
    expect(page.get_by_test_id("bn-also")).to_have_count(0)


def test_im_here_on_a_third_task_stops_both_and_leaves_one_block_of_the_two(page, bench_url):
    a, b, c = make_tasks(bench_url, names=("task A", "task B", "task C"))
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/here", {"at": at("08:00")})
    api(bench_url, "POST", f"/api/freelance/tasks/{b}/here", {"at": at("08:30"), "also": True})
    open_bench(page, bench_url)
    expect(page.get_by_test_id("bn-chip")).to_contain_text("On task A + task B")
    card(page, c).get_by_test_id("bn-here").click()
    expect(page.get_by_test_id("bn-chip")).to_contain_text("On task C")
    expect(page.get_by_test_id("bn-chip")).not_to_contain_text("task A")
    # 08:00-08:30 A alone, then 08:30-10:00 A + B (the fixed clock says 10:00)
    blocks = sorted(api(bench_url, "GET", "/api/freelance/blocks"), key=lambda x: x["start_time"])
    assert [
        (x["start_time"], x["end_time"], [t["task_name"] for t in x["also"]]) for x in blocks
    ] == [("08:00", "08:30", []), ("08:30", "10:00", ["task B"])]
    expect(card(page, b).locator(".bn-sp[data-kind=me]")).to_have_count(1)
    expect(card(page, a).locator(".bn-sp[data-kind=me]")).to_have_count(2)


def test_a_shared_block_is_in_both_lanes_and_once_in_the_you_lane(page, bench_url):
    a, b = make_tasks(bench_url)
    blk = _share(bench_url, a, "08:00", "09:00", others=[b])
    _block(bench_url, a, "07:00", "07:30")
    open_bench(page, bench_url)
    for t in (a, b):
        expect(card(page, t).locator(f".bn-sp[data-kind=me][data-id='{blk}']")).to_have_count(1)
    # the small mark is on the shared block, in each lane that draws it, and not on the other
    expect(card(page, a).get_by_test_id("bn-shared")).to_have_count(1)
    expect(card(page, b).get_by_test_id("bn-shared")).to_have_count(1)
    expect(
        card(page, a).get_by_role("button", name="Mine, 08:00 to 09:00, 1:00, shared with task B")
    ).to_have_count(1)
    expect(
        card(page, b).get_by_role("button", name="Mine, 08:00 to 09:00, 1:00, shared with task A")
    ).to_have_count(1)
    expect(card(page, a).get_by_role("button", name="Mine, 07:00 to 07:30, 0:30")).to_have_count(1)
    you = page.get_by_test_id("bn-you")
    expect(you.locator(f".bn-sp[data-id='{blk}']")).to_have_count(1)
    # it takes the first task's colour in the you lane
    colour = card(page, a).evaluate("e => getComputedStyle(e).getPropertyValue('--bn-c')")
    assert (
        you.locator(f".bn-sp[data-id='{blk}']").evaluate(
            "e => getComputedStyle(e).getPropertyValue('--bn-c')"
        )
        == colour
    )
    # each task counts the block whole, my clock counts it once: 0:30 + 1:00
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:30")
    expect(card(page, b).get_by_test_id("bn-hours")).to_have_text("1:00")
    expect(you).to_have_attribute("aria-label", "You, 1:30 since Sun 1 00:00")


def test_correcting_a_shared_block_from_either_lane_moves_the_one_block(page, bench_url):
    a, b = make_tasks(bench_url)
    blk = _share(bench_url, a, "08:00", "09:00", others=[b])
    open_bench(page, bench_url)
    card(page, b).get_by_role(
        "button", name="Mine, 08:00 to 09:00, 1:00, shared with task A"
    ).click()
    # the edit row opens in the lane that was picked, and only there
    expect(_edit(page, b)).to_have_count(1)
    expect(_edit(page, a)).to_have_count(0)
    _edit(page, b).get_by_label("End time").fill("09:20")
    expect(toast(page)).to_have_text("task A + task B · 08:00 to 09:20")
    row = api(bench_url, "GET", f"/api/freelance/blocks/{blk}")
    assert (row["start_time"], row["end_time"]) == ("08:00", "09:20")
    assert (row["task_name"], [t["task_name"] for t in row["also"]]) == ("task A", ["task B"])
    _wait_saved(page)
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:20")
    expect(card(page, b).get_by_test_id("bn-hours")).to_have_text("1:20")


def test_delete_on_a_shared_block_takes_one_task_off_and_undo_puts_it_back(page, bench_url):
    a, b = make_tasks(bench_url)
    blk = _share(bench_url, a, "08:00", "09:00", others=[b])
    open_bench(page, bench_url)
    # from B's lane: B comes off, the block stays on A
    card(page, b).get_by_role(
        "button", name="Mine, 08:00 to 09:00, 1:00, shared with task A"
    ).click()
    _edit(page, b).get_by_role("button", name="Delete").click()
    expect(toast(page)).to_have_text("task B off 08:00 to 09:00")
    expect(card(page, b).locator(".bn-sp[data-kind=me]")).to_have_count(0)
    expect(card(page, a).locator(f".bn-sp[data-kind=me][data-id='{blk}']")).to_have_count(1)
    row = api(bench_url, "GET", f"/api/freelance/blocks/{blk}")
    assert (row["task_name"], row["also"]) == ("task A", [])
    page.locator(".ribbon-action").click()
    expect(card(page, b).locator(f".bn-sp[data-kind=me][data-id='{blk}']")).to_have_count(1)
    row = api(bench_url, "GET", f"/api/freelance/blocks/{blk}")
    assert (row["task_name"], [t["task_name"] for t in row["also"]]) == ("task A", ["task B"])

    # from A's lane, the first task: B becomes the first, and Undo gives A back as the first
    card(page, a).get_by_role(
        "button", name="Mine, 08:00 to 09:00, 1:00, shared with task B"
    ).click()
    _edit(page, a).get_by_role("button", name="Delete").click()
    expect(toast(page)).to_have_text("task A off 08:00 to 09:00")
    row = api(bench_url, "GET", f"/api/freelance/blocks/{blk}")
    assert (row["task_name"], row["also"]) == ("task B", [])
    page.locator(".ribbon-action").click()
    expect(card(page, a).locator(f".bn-sp[data-kind=me][data-id='{blk}']")).to_have_count(1)
    row = api(bench_url, "GET", f"/api/freelance/blocks/{blk}")
    assert (row["task_name"], [t["task_name"] for t in row["also"]]) == ("task A", ["task B"])


# ── the tab, the whole timeline of a task and what it is made of ──────────────────────────────


def lane_of(page, task_id: int):
    return card(page, task_id).get_by_test_id("bn-lane")


def _x(page, task_id: int, moment: str) -> float:
    """Where `moment` ("2026-11-10T08:06") is on a task's lane, in pixels from the left of its
    padding box (where a click's position counts from): the page's own axis says it, so a click
    lands on a time and not on a guessed pixel."""
    return page.evaluate(
        """([id, moment]) => {
          const app = Alpine.$data(document.querySelector('main'));
          const x = benchX(app.benchV.axis.map, benchMin(moment));
          const lane = document.querySelector(
            `[data-testid=bn-task][data-task='${id}'] [data-testid=bn-lane]`);
          return (x / 100) * lane.clientWidth;
        }""",
        [task_id, moment],
    )


def _begin_at(url: str, hhmm: str, *task_ids: int) -> None:
    """The tasks began today at `hhmm`: a short range, with no fold in it when there is time all
    along it, so a click lands in real time."""
    for t in task_ids:
        api(url, "PUT", f"/api/freelance/tasks/{t}", {"started_at": at(hhmm)})


def _dblclick_at(page, task_id: int, moment: str) -> None:
    lane_of(page, task_id).dblclick(position={"x": _x(page, task_id, moment), "y": 15})


def _write_mine(url: str, task_id: int, start: str, end: str) -> list[dict]:
    return api(url, "POST", f"/api/freelance/tasks/{task_id}/my-time", {"start": start, "end": end})


def _write_machine(url: str, task_id: int, start: str, end: str) -> dict:
    return api(
        url,
        "POST",
        f"/api/freelance/tasks/{task_id}/machine-spans",
        {"started_at": start, "ended_at": end, "end_source": "typed"},
    )


def _span_times(blocks: list[dict]) -> list[tuple[str, str]]:
    return sorted((b["start_time"], b["end_time"]) for b in blocks)


def _three_day_task(url: str) -> int:
    """A task that began on Sun 8 at 19:00, with time on the three days up to the frozen now
    (Tue 10, 10:00): the quiet stretches between are 3:20, 13:00 and 16:20 long."""
    (a,) = make_tasks(url, names=("task A",))
    api(url, "PUT", f"/api/freelance/tasks/{a}", {"started_at": "2026-11-08T19:00"})
    _write_mine(url, a, "2026-11-08T19:10", "2026-11-08T19:40")
    _write_mine(url, a, "2026-11-08T23:40", "2026-11-09T00:20")  # across midnight: two blocks
    _write_machine(url, a, "2026-11-09T14:00", "2026-11-09T15:00")
    _write_mine(url, a, "2026-11-10T08:00", "2026-11-10T08:50")
    return a


def test_tasks_is_a_tab_of_its_own_and_the_freelance_page_has_no_bench(page, bench_url):
    make_tasks(bench_url)
    page.goto(f"{bench_url}/#freelance")
    expect(page.locator("main .page-head h2")).to_contain_text("Freelance")
    expect(page.get_by_test_id("bench")).to_have_count(0)
    names = page.locator(".tabs [role=tab] .tab-label").all_inner_texts()
    assert names == ["Dashboard", "Plan", "Days", "Weeks", "Year", "Tasks", "Freelance"], names

    page.get_by_role("tab", name="Tasks").click()
    expect(page.get_by_role("tab", name="Tasks")).to_have_attribute("aria-selected", "true")
    expect(page.locator("main .page-head h2")).to_have_text("Tasks")
    expect(page.get_by_test_id("bench")).to_be_visible()
    assert page.evaluate("location.hash") == "#tasks"
    # the head has the one primary button
    expect(page.locator("main .page-head").get_by_role("button", name="+ New task")).to_have_count(
        1
    )
    page.goto(f"{bench_url}/#dashboard")
    page.keyboard.press("t")
    expect(page.get_by_test_id("bench")).to_be_visible()


def test_tasks_shows_without_an_income_source_and_points_to_the_options(page, bench_url):
    for s in api(bench_url, "GET", "/api/freelance/sources"):
        api(bench_url, "DELETE", f"/api/freelance/sources/{s['id']}")
    page.goto(f"{bench_url}/#tasks")
    expect(page.get_by_test_id("bn-empty")).to_have_text("No tasks yet.")
    names = page.locator(".tabs [role=tab] .tab-label").all_inner_texts()
    assert names == ["Dashboard", "Plan", "Days", "Weeks", "Year", "Tasks"], names
    page.get_by_role("button", name="+ New task").click()
    expect(
        page.get_by_test_id("bn-new").get_by_role("link", name="Add an income source")
    ).to_be_visible()


def test_a_task_of_three_days_has_its_midnights_and_its_folds_with_their_lengths(page, bench_url):
    a = _three_day_task(bench_url)
    open_bench(page, bench_url)
    lane = lane_of(page, a)
    expect(card(page, a).get_by_test_id("bn-from")).to_have_text("from Sun 8 19:00")
    folds = lane.get_by_test_id("bn-fold")
    expect(folds.locator("b")).to_have_text(["3:20", "13:00", "16:20"])
    mids = lane.get_by_test_id("bn-mid")
    expect(mids.locator("b")).to_have_text(["Mon 9", "Tue 10"])

    # Mon 9 falls in real time, between the two halves of the block cut at midnight; Tue 10 in the
    # last fold, which is where the page draws it
    first_mid = mids.nth(0).bounding_box()["x"]
    cut = lane.locator(".bn-sp[data-kind=me]")
    expect(cut).to_have_count(4)
    after = cut.nth(2)
    _settle(page, after.locator(".bn-sp-b"))
    assert abs(first_mid - after.bounding_box()["x"]) < 2, (first_mid, after.bounding_box())
    fold = folds.nth(2).bounding_box()
    second_mid = mids.nth(1).bounding_box()["x"]
    assert fold["x"] <= second_mid <= fold["x"] + fold["width"], (second_mid, fold)
    # every fold has the same fixed width, and real time is wider than a fold
    widths = [folds.nth(i).bounding_box()["width"] for i in range(3)]
    assert max(widths) - min(widths) < 1, widths
    # the days alternate as bands
    shaded = [d for d in (8, 9, 10) if (date(2026, 11, d) - date(1970, 1, 1)).days % 2 == 0]
    expect(lane.locator(".bn-band")).to_have_count(len(shaded))
    # the "you" lane and the other lanes share the axis
    you = page.get_by_test_id("bn-you")
    expect(you.get_by_test_id("bn-fold").locator("b")).to_have_text(["3:20", "13:00", "16:20"])
    expect(you.get_by_test_id("bn-mid").locator("b")).to_have_text(["Mon 9", "Tue 10"])
    mine = sum(b["minutes"] for b in _blocks(bench_url, a))
    label = f"You, {mine // 60}:{mine % 60:02d} since Sun 8 19:00"
    expect(you).to_have_attribute("aria-label", label)


def test_two_tasks_share_one_axis_and_a_lane_is_plain_before_its_task_began(page, bench_url):
    a = _three_day_task(bench_url)
    project = api(bench_url, "GET", "/api/freelance/projects")[0]["id"]
    b = api(
        bench_url,
        "POST",
        "/api/freelance/tasks",
        {"project_id": project, "name": "task B", "started_at": "2026-11-10T07:00"},
    )["id"]
    _write_mine(bench_url, b, "2026-11-10T09:00", "2026-11-10T09:30")
    open_bench(page, bench_url)
    # the same folds in the same places on both lanes; the later task's lane has its start marked
    page.wait_for_function("() => document.querySelectorAll('[data-testid=bn-fold]').length >= 6")
    xs = [
        lane_of(page, t)
        .get_by_test_id("bn-fold")
        .evaluate_all("els => els.map(e => Math.round(e.getBoundingClientRect().left))")
        for t in (a, b)
    ]
    assert xs[0] == xs[1], xs
    expect(lane_of(page, a).get_by_test_id("bn-pre")).to_have_count(
        0
    )  # it began at the axis' start
    pre = lane_of(page, b).get_by_test_id("bn-pre")
    expect(pre).to_have_count(1)
    lane_box = lane_of(page, b).bounding_box()
    # where B began: the 07:00 of Tue 10, a little before its first real time (08:00 is A's)
    start_x = lane_box["x"] + _x(page, b, "2026-11-10T07:00")
    assert abs(pre.bounding_box()["x"] + pre.bounding_box()["width"] - start_x) < 3
    expect(card(page, b).get_by_test_id("bn-from")).to_have_text("from Tue 10 07:00")


def test_a_double_click_on_an_empty_part_of_a_lane_makes_a_block_of_thirty_minutes_there(
    page, bench_url
):
    a, _ = make_tasks(bench_url)
    _begin_at(bench_url, "04:00", a)
    _block(bench_url, a, "07:00", "08:00")
    open_bench(page, bench_url)
    _dblclick_at(page, a, at("09:06"))  # the middle snaps to 09:05
    expect(toast(page)).to_have_text("task A · 08:50 to 09:20")
    assert _span_times(_blocks(bench_url, a)) == [("07:00", "08:00"), ("08:50", "09:20")]
    # it comes selected: its row and its handles
    expect(_edit(page, a).get_by_label("Start time")).to_have_value("08:50")
    expect(_edit(page, a).get_by_label("End time")).to_have_value("09:20")
    handle = lane_of(page, a).locator(".bn-sp.is-sel .bn-h--e")
    expect(handle).to_have_count(1)
    expect(handle).to_have_css("opacity", "1")
    # and Undo takes it away again
    page.locator(".ribbon-action").click()
    expect(lane_of(page, a).locator(".bn-sp[data-kind=me]")).to_have_count(1)
    assert _span_times(_blocks(bench_url, a)) == [("07:00", "08:00")]


def test_a_double_tap_makes_the_block_on_a_touch_screen(browser, bench_url):
    a, _ = make_tasks(bench_url)
    _begin_at(bench_url, "04:00", a)
    _block(bench_url, a, "07:00", "08:00")
    context = browser.new_context(viewport={"width": 375, "height": 800}, has_touch=True)
    try:
        page = context.new_page()
        open_bench(page, bench_url)
        lane = lane_of(page, a)
        lane.scroll_into_view_if_needed()
        box = lane.bounding_box()
        x, y = box["x"] + _x(page, a, at("09:06")), box["y"] + 15
        page.touchscreen.tap(x, y)
        page.touchscreen.tap(x, y)  # the second one, close to the first in time and in place
        expect(toast(page)).to_have_text("task A · 08:50 to 09:20")
        assert _span_times(_blocks(bench_url, a)) == [("07:00", "08:00"), ("08:50", "09:20")]
        expect(_edit(page, a)).to_have_count(1)
    finally:
        context.close()


def test_a_double_click_does_not_make_a_block_on_a_span(page, bench_url):
    a, _ = make_tasks(bench_url)
    _begin_at(bench_url, "04:00", a)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    _dblclick_at(page, a, at("08:30"))  # on the block: nothing
    _dblclick_at(page, a, at("09:36"))  # on an empty part: this one does, and it is the only one
    expect(toast(page)).to_have_text("task A · 09:20 to 09:50")
    assert _span_times(_blocks(bench_url, a)) == [("08:00", "09:00"), ("09:20", "09:50")]


def test_a_double_click_near_now_is_cut_at_now_and_before_the_task_began_at_its_start(
    page, bench_url
):
    a, b = make_tasks(bench_url)
    _begin_at(bench_url, "04:00", a)
    _begin_at(bench_url, "06:00", b)
    _block(bench_url, a, "07:00", "08:00")  # time all along the range: no fold to click in
    open_bench(page, bench_url)
    # the lane before its task began is plain: a click there still lands inside the task's range
    expect(lane_of(page, b).get_by_test_id("bn-pre")).to_have_count(1)
    _dblclick_at(page, b, at("05:00"))
    expect(toast(page)).to_have_text("task B · 06:00 to 06:30")
    assert _span_times(_blocks(bench_url, b)) == [("06:00", "06:30")]
    expect(_edit(page, b).get_by_label("Start time")).to_have_value("06:00")
    # and one at now ends at now
    _dblclick_at(page, a, at("09:59"))
    expect(toast(page)).to_have_text("task A · 09:30 to 10:00")
    assert _span_times(_blocks(bench_url, a)) == [("07:00", "08:00"), ("09:30", "10:00")]


def test_a_refused_double_click_is_the_toast_and_draws_nothing(page, bench_url):
    a, b = make_tasks(bench_url)
    _begin_at(bench_url, "04:00", a, b)
    # mine, on the other task: the API does not allow two of mine at once
    _block(bench_url, b, "08:00", "09:00")
    open_bench(page, bench_url)
    _dblclick_at(page, a, at("08:30"))
    expect(toast(page)).to_contain_text("overlaps the block of 08:00-09:00 on 'task B'")
    assert _blocks(bench_url, a) == []
    expect(lane_of(page, a).locator(".bn-sp")).to_have_count(0)
    expect(_edit(page, a)).to_have_count(0)


def test_enter_or_plus_on_a_focused_lane_adds_a_block_that_ends_now(page, bench_url):
    a, b = make_tasks(bench_url)
    _block(bench_url, a, "09:00", "09:40")
    open_bench(page, bench_url)
    # from the end of the last span of mine, which is closer than half an hour
    lane_of(page, a).focus()
    lane_of(page, a).press("Enter")
    expect(_edit(page, a)).to_have_count(1)
    assert _span_times(_blocks(bench_url, a)) == [("09:00", "09:40"), ("09:40", "10:00")]
    # with nowhere left before now it says so, and writes nothing
    lane_of(page, a).focus()
    lane_of(page, a).press("+")
    expect(toast(page)).to_have_text("No room before now")
    assert len(_blocks(bench_url, a)) == 2
    # a keypress inside a handle or a button is not the lane's
    _mine(page, a).click()
    _grip(page, a, "e").press("Enter")
    assert len(_blocks(bench_url, a)) == 2
    assert _blocks(bench_url, b) == []


def test_plus_adds_thirty_minutes_ending_now_when_nothing_is_closer(page, bench_url):
    a, _ = make_tasks(bench_url)
    open_bench(page, bench_url)
    lane_of(page, a).focus()
    lane_of(page, a).press("+")
    expect(_edit(page, a)).to_have_count(1)
    assert _span_times(_blocks(bench_url, a)) == [("09:30", "10:00")]


def test_the_kind_switch_turns_a_span_into_the_other_kind_and_undo_turns_it_back(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    _mine(page, a).click()
    edit = _edit(page, a)
    edit.get_by_test_id("bn-kind-machine").click()
    expect(toast(page)).to_have_text("task A · 08:00 to 09:00 is the machine's")
    expect(edit.get_by_test_id("bn-kind-machine")).to_have_attribute("aria-pressed", "true")
    expect(edit.get_by_test_id("bn-kind-me")).to_have_attribute("aria-pressed", "false")
    (span,) = task_of(bench_url, a)["machine_spans"]
    assert (span["started_at"][:16], span["ended_at"][:16], span["end_source"]) == (
        at("08:00"),
        at("09:00"),
        "typed",
    )
    assert _blocks(bench_url, a) == []
    expect(lane_of(page, a).locator(".bn-sp[data-kind=me]")).to_have_count(0)
    expect(lane_of(page, a).locator(".bn-sp[data-kind=machine]")).to_have_count(1)

    page.locator(".ribbon-action").click()  # Undo
    expect(lane_of(page, a).locator(".bn-sp[data-kind=me]")).to_have_count(1)
    assert task_of(bench_url, a)["machine_spans"] == []
    assert _span_times(_blocks(bench_url, a)) == [("08:00", "09:00")]

    # and the other way, from a machine span that was seen: Undo gives back its source
    _write_machine(bench_url, a, at("05:00"), at("06:00"))
    page.reload()
    expect(page.get_by_test_id("bench")).to_be_visible()
    _machine(page, a).click()
    _edit(page, a).get_by_test_id("bn-kind-me").click()
    expect(toast(page)).to_have_text("task A · 05:00 to 06:00 is yours")
    assert task_of(bench_url, a)["machine_spans"] == []
    assert _span_times(_blocks(bench_url, a)) == [("05:00", "06:00"), ("08:00", "09:00")]
    expect(_edit(page, a).get_by_test_id("bn-kind-me")).to_have_attribute("aria-pressed", "true")
    page.locator(".ribbon-action").click()
    expect(lane_of(page, a).locator(".bn-sp[data-kind=machine]")).to_have_count(1)
    assert _span_times(_blocks(bench_url, a)) == [("08:00", "09:00")]
    (span,) = task_of(bench_url, a)["machine_spans"]
    assert (span["started_at"][:16], span["ended_at"][:16], span["end_source"]) == (
        at("05:00"),
        at("06:00"),
        "typed",
    )


def test_a_refused_switch_loses_nothing(page, bench_url):
    a, _ = make_tasks(bench_url)
    _write_machine(bench_url, a, at("08:00"), at("09:00"))
    open_bench(page, bench_url)
    # a block of mine sits there on the server behind the page's back: the new block is refused
    _block(bench_url, a, "08:30", "08:45")
    _machine(page, a).click()
    _edit(page, a).get_by_test_id("bn-kind-me").click()
    expect(toast(page)).to_contain_text("overlaps")
    assert len(task_of(bench_url, a)["machine_spans"]) == 1
    assert _span_times(_blocks(bench_url, a)) == [("08:30", "08:45")]


def test_the_switch_is_off_on_a_shared_block_and_on_a_machine_that_runs(page, bench_url):
    a, b = make_tasks(bench_url)
    _share(bench_url, a, "08:00", "09:00", others=[b])
    api(bench_url, "POST", f"/api/freelance/tasks/{b}/machine/start", {"at": at("09:30")})
    open_bench(page, bench_url)
    card(page, a).get_by_role(
        "button", name="Mine, 08:00 to 09:00, 1:00, shared with task B"
    ).click()
    machine = _edit(page, a).get_by_test_id("bn-kind-machine")
    expect(machine).to_be_disabled()
    expect(machine).to_have_attribute("title", "Shared blocks stay yours")
    expect(_edit(page, a).get_by_test_id("bn-kind-me")).to_have_attribute("aria-pressed", "true")
    _machine(page, b).click()
    expect(_edit(page, b).get_by_test_id("bn-kind-me")).to_be_disabled()
    expect(_edit(page, b).get_by_test_id("bn-kind-me")).to_have_attribute("title", "Still running")


def test_the_start_of_a_task_is_moved_from_its_card_and_a_refusal_is_the_toast(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    head = card(page, a).get_by_test_id("bn-from")
    expect(head).to_have_text("from Sun 1 00:00")
    expect(card(page, a).get_by_test_id("bn-start")).to_have_count(0)
    head.click()
    field = card(page, a).get_by_label("Start of the task")
    expect(field).to_have_value("2026-11-01T00:00")
    field.fill("2026-11-05T10:00")
    expect(head).to_have_text("from Thu 5 10:00")
    assert task_of(bench_url, a)["started_at"][:16] == "2026-11-05T10:00"
    expect(card(page, a).get_by_test_id("bn-start")).to_have_count(
        0
    )  # the row closes when it is saved
    expect(toast(page)).to_have_text("task A · from Thu 5 10:00")
    page.locator(".ribbon-action").click()  # Undo
    expect(head).to_have_text("from Sun 1 00:00")
    assert task_of(bench_url, a)["started_at"][:16] == "2026-11-01T00:00"

    # a start after what is written on the task is refused with the API's sentence and stays
    head.click()
    field = card(page, a).get_by_label("Start of the task")
    field.fill("2026-11-10T09:30")
    expect(toast(page)).to_contain_text("has time from 2026-11-10 08:00")
    expect(field).to_have_value("2026-11-01T00:00")
    assert task_of(bench_url, a)["started_at"][:16] == "2026-11-01T00:00"
    # Escape closes the row before it does anything else
    field.press("Escape")
    expect(card(page, a).get_by_test_id("bn-start")).to_have_count(0)
    assert page.evaluate("location.hash") == "#tasks"


def test_a_drag_keeps_the_axis_it_began_with_and_the_folds_are_drawn_again_when_it_ends(
    page, bench_url
):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "05:00", "06:00")
    open_bench(page, bench_url)
    lane = lane_of(page, a)
    folds_before = lane.get_by_test_id("bn-fold").evaluate_all(
        "els => els.map(e => e.style.left + '/' + e.style.width)"
    )
    assert len(folds_before) == 2  # the days before the block, and the hours after it
    ppm = _px_per_minute(page, a, 60)
    _mine(page, a).click()
    handle = _grip(page, a, "e")
    _settle(page, handle)
    box = handle.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 15 * ppm, y, steps=5)
    expect(handle).to_have_attribute("aria-valuetext", "06:15")
    # a redraw in the middle of it keeps the folds where they are, though the quiet stretch after
    # the block is now shorter, which would move them if the axis were worked out again
    page.evaluate(
        "() => { const d = Alpine.$data(document.querySelector('main')); d._benchBuild(); }"
    )
    assert (
        lane.get_by_test_id("bn-fold").evaluate_all(
            "els => els.map(e => e.style.left + '/' + e.style.width)"
        )
        == folds_before
    )
    page.mouse.up()
    expect(card(page, a).get_by_test_id("bn-hours")).to_have_text("1:15")
    _wait_saved(page)
    assert _span_times(_blocks(bench_url, a)) == [("05:00", "06:15")]
    # drawn again from the new data, the second fold begins later and is shorter
    folds_after = lane.get_by_test_id("bn-fold").evaluate_all(
        "els => els.map(e => e.style.left + '/' + e.style.width)"
    )
    assert folds_after != folds_before


# ── Split, and deleting a task ────────────────────────────────────────────────────────────────


def _split_button(page, task_id: int):
    return _edit(page, task_id).get_by_test_id("bn-split")


def _ids(rows: list[dict]) -> list[int]:
    return sorted(r["id"] for r in rows)


def test_split_cuts_a_block_of_mine_on_a_five_minute_mark_and_undo_makes_it_one_again(
    page, bench_url
):
    a, _ = make_tasks(bench_url)
    source = api(bench_url, "GET", "/api/freelance/sources")[0]["id"]
    whole = api(
        bench_url,
        "POST",
        "/api/freelance/blocks",
        {
            "date": DAY,
            "source_id": source,
            "start_time": "08:00",
            "end_time": "08:50",
            "notes": "first pass",
            "task_id": a,
            "rate": 75,
        },
    )
    open_bench(page, bench_url)
    _mine(page, a).click()
    _split_button(page, a).click()
    expect(toast(page)).to_have_text("Split")

    halves = sorted(_blocks(bench_url, a), key=lambda b: b["start_time"])
    assert [(h["start_time"], h["end_time"]) for h in halves] == [
        ("08:00", "08:25"),
        ("08:25", "08:50"),
    ]
    assert all(int(h["start_time"][3:]) % 5 == 0 for h in halves)
    assert sum(h["minutes"] for h in halves) == 50  # the same time as before
    assert halves[0]["id"] == whole["id"]
    assert [(h["notes"], h["rate"]) for h in halves] == [("first pass", 75)] * 2
    # the second half is the selected one
    expect(card(page, a).locator(".bn-sp.is-sel")).to_have_attribute(
        "data-id", str(halves[1]["id"])
    )
    expect(_edit(page, a).get_by_label("Start time")).to_have_value("08:25")

    page.locator(".ribbon-action").click()  # Undo
    expect(card(page, a).locator(".bn-sp[data-kind=me]")).to_have_count(1)
    (back,) = _blocks(bench_url, a)
    assert (back["id"], back["start_time"], back["end_time"], back["minutes"]) == (
        whole["id"],
        "08:00",
        "08:50",
        50,
    )
    assert (back["notes"], back["rate"]) == ("first pass", 75)
    expect(card(page, a).locator(".bn-sp.is-sel")).to_have_attribute("data-id", str(whole["id"]))


def test_split_cuts_a_machine_span_and_undo_gives_back_every_old_field(page, bench_url):
    a, _ = make_tasks(bench_url)
    api(
        bench_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine/start",
        {"at": at("07:00"), "label": "gpu"},
    )
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/seen?label=gpu", {"at": at("08:00")})
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/machine/end?label=gpu", {"source": "seen"})
    before = task_of(bench_url, a)["machine_spans"][0]
    open_bench(page, bench_url)
    _machine(page, a).click()
    _split_button(page, a).click()
    expect(toast(page)).to_have_text("Split")

    spans = sorted(task_of(bench_url, a)["machine_spans"], key=lambda s: s["started_at"])
    assert [(s["started_at"][:16], s["ended_at"][:16]) for s in spans] == [
        (at("07:00"), at("07:30")),
        (at("07:30"), at("08:00")),
    ]
    assert sum(s["minutes"] for s in spans) == before["minutes"] == 60
    assert spans[0]["id"] == before["id"]
    expect(card(page, a).locator(".bn-sp.is-sel[data-kind=machine]")).to_have_attribute(
        "data-id", str(spans[1]["id"])
    )

    page.locator(".ribbon-action").click()  # Undo
    expect(card(page, a).locator(".bn-sp[data-kind=machine]")).to_have_count(1)
    (after,) = task_of(bench_url, a)["machine_spans"]
    keys = ("id", "started_at", "ended_at", "end_source", "last_seen_at", "noticed_at", "label")
    assert {k: after[k] for k in keys} == {k: before[k] for k in keys}


def test_split_is_off_on_a_short_span_and_on_a_machine_that_runs(page, bench_url):
    a, b = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "08:09")
    _block(bench_url, b, "08:20", "08:30")
    api(bench_url, "POST", f"/api/freelance/tasks/{b}/machine/start", {"at": at("09:30")})
    open_bench(page, bench_url)
    _mine(page, a).click()
    expect(_split_button(page, a)).to_be_disabled()
    expect(_split_button(page, a)).to_have_attribute("title", "Under 10 minutes")
    _mine(page, b).click()
    expect(_split_button(page, b)).to_be_enabled()
    _machine(page, b).click()
    expect(_split_button(page, b)).to_be_disabled()
    expect(_split_button(page, b)).to_have_attribute("title", "Still running")
    # a disabled button writes nothing
    _mine(page, a).click()
    _split_button(page, a).click(force=True)
    assert len(_blocks(bench_url, a)) == 1


def test_the_s_key_cuts_the_selected_span_and_is_the_pages_own_when_none_is(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    _mine(page, a).click()
    page.keyboard.press("s")
    expect(toast(page)).to_have_text("Split")
    assert _span_times(_blocks(bench_url, a)) == [("08:00", "08:30"), ("08:30", "09:00")]
    # nothing selected: S is Settings, as everywhere
    page.keyboard.press("Escape")
    expect(_edit(page, a)).to_have_count(0)
    page.keyboard.press("s")
    page.wait_for_function("location.hash === '#settings'")
    assert len(_blocks(bench_url, a)) == 2


def test_there_is_no_third_kind_and_no_empty_button(page, bench_url):
    a, _ = make_tasks(bench_url)
    _block(bench_url, a, "08:00", "09:00")
    open_bench(page, bench_url)
    _mine(page, a).click()
    edit = _edit(page, a)
    expect(edit).to_be_visible()
    assert edit.get_by_role("group", name="Whose time").get_by_role("button").all_inner_texts() == [
        "You",
        "Machine",
    ]
    expect(page.get_by_role("button", name="Empty")).to_have_count(0)
    assert "Empty" not in edit.inner_text()


def _own_and_shared(url: str, a: int, b: int) -> int:
    """Task A: two blocks of its own, a machine span, and a block it shares with task B."""
    _block(url, a, "08:00", "08:20")
    _block(url, a, "08:30", "08:50")
    _write_machine(url, a, at("07:00"), at("07:30"))
    return _share(url, a, "09:00", "09:30", others=[b])


def test_delete_task_asks_with_the_count_of_what_goes_and_cancel_and_escape_leave_everything(
    page, bench_url
):
    a, b = make_tasks(bench_url)
    _own_and_shared(bench_url, a, b)
    open_bench(page, bench_url)
    opener = card(page, a).get_by_test_id("bn-del-open")
    expect(opener).to_have_accessible_name("Delete task")
    opener.click()
    ask = card(page, a).get_by_test_id("bn-del")
    # the shared block stays on task B, so it is not in the count
    expect(ask).to_contain_text("Delete task A, its 2 blocks and 1 machine span?")
    expect(ask.get_by_test_id("bn-del-cancel")).to_be_focused()
    ask.get_by_test_id("bn-del-cancel").click()
    expect(ask).to_have_count(0)
    expect(opener).to_be_focused()
    assert len(_blocks(bench_url, a)) == 3
    assert len(task_of(bench_url, a)["machine_spans"]) == 1

    opener.click()
    expect(ask).to_have_count(1)
    page.keyboard.press("Escape")
    expect(ask).to_have_count(0)
    expect(opener).to_be_focused()
    assert task_of(bench_url, a)["name"] == "task A"
    assert len(_blocks(bench_url, a)) == 3
    # the other task has no question of its own open
    expect(card(page, b).get_by_test_id("bn-del")).to_have_count(0)


def test_delete_task_removes_it_with_its_own_time_and_a_shared_block_stays_on_the_other(
    page, bench_url
):
    a, b = make_tasks(bench_url)
    shared = _own_and_shared(bench_url, a, b)
    open_bench(page, bench_url)
    card(page, a).get_by_test_id("bn-del-open").click()
    card(page, a).get_by_test_id("bn-del").get_by_test_id("bn-del-go").click()
    expect(toast(page)).to_have_text("Deleted task A")
    expect(card(page, a)).to_have_count(0)
    expect(card(page, b)).to_have_count(1)
    assert httpx.get(f"{bench_url}/api/freelance/tasks/{a}").status_code == 404
    left = api(bench_url, "GET", "/api/freelance/blocks")
    assert [(x["id"], x["task_id"], x["start_time"]) for x in left] == [(shared, b, "09:00")]
    assert task_of(bench_url, b)["machine_spans"] == []
    assert not page.locator(".ribbon-action").is_visible()  # no Undo to offer


def test_delete_task_names_the_time_running_on_it_and_makes_no_block_of_it(page, bench_url):
    a, _ = make_tasks(bench_url)
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/here", {"at": at("09:00")})
    open_bench(page, bench_url)
    card(page, a).get_by_test_id("bn-del-open").click()
    ask = card(page, a).get_by_test_id("bn-del")
    expect(ask).to_contain_text("Delete task A and the time running on it?")
    ask.get_by_test_id("bn-del-go").click()
    expect(card(page, a)).to_have_count(0)
    assert api(bench_url, "GET", "/api/freelance/timer") is None
    assert api(bench_url, "GET", "/api/freelance/blocks") == []


def test_a_submitted_line_is_deleted_with_the_same_question(page, bench_url):
    (a,) = make_tasks(
        bench_url,
        rule={"valid_from": "2026-11-01", "counts_machine": True},
        names=("task A",),
    )
    _block(bench_url, a, "08:00", "09:00")
    api(bench_url, "POST", f"/api/freelance/tasks/{a}/submit", {})
    open_bench(page, bench_url)
    row = page.get_by_test_id("bn-submitted")
    row.get_by_test_id("bn-del-open").click()
    expect(row.get_by_test_id("bn-del")).to_contain_text("Delete task A and its 1 block?")
    row.get_by_test_id("bn-del-go").click()
    expect(page.get_by_test_id("bn-submitted")).to_have_count(0)
    assert httpx.get(f"{bench_url}/api/freelance/tasks/{a}").status_code == 404
    assert api(bench_url, "GET", "/api/freelance/blocks") == []
