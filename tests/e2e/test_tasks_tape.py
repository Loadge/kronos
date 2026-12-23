# ruff: noqa: E501
"""E2E: the Tasks page, a tape on which time is written by hand.

It runs against a server of its own whose clock is frozen at 10:00 on Tuesday 2026-11-10, so what is
past and what is a plan is known. Every test waits for what the page shows, never for a time; data
is written through the API.
"""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import BACKEND_DIR, _find_free_port, _wait_for_server, wait_until

pytestmark = pytest.mark.e2e

NOW = "2026-11-10T10:00:00+01:00"
DAY = "2026-11-10"
RULE = {"valid_from": "2026-10-01", "counts_machine": True, "min_hours": 4, "target_hours": 6}


@contextlib.contextmanager
def serve(now: str, db_path: str):
    """A Kronos on `db_path` whose clock is `now`."""
    port = _find_free_port()
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{db_path}",
        "PYTHONPATH": str(BACKEND_DIR),
        "KRONOS_NOW": now,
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


@pytest.fixture(scope="module")
def tape_url():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as db_file:
        db_path = db_file.name
    try:
        with serve(NOW, db_path) as url:
            yield url
    finally:
        Path(db_path).unlink(missing_ok=True)


def api(url: str, method: str, path: str, body: dict | None = None):
    with httpx.Client(base_url=url, timeout=30) as c:
        r = c.request(method, path, json=body)
        assert r.status_code < 300, (method, path, r.status_code, r.text)
        return r.json() if r.content else None


def wipe(url: str, with_source: bool = True) -> int | None:
    """No data, no project, and one income source "Northwind" unless asked not to."""
    with httpx.Client(base_url=url, timeout=30) as c:
        c.delete("/api/data").raise_for_status()
        for p in c.get("/api/freelance/projects").json():
            c.delete(f"/api/freelance/projects/{p['id']}").raise_for_status()
        for s in c.get("/api/freelance/sources").json():
            c.delete(f"/api/freelance/sources/{s['id']}")
        if not with_source:
            return None
        r = c.post(
            "/api/freelance/sources",
            json={"name": "Northwind", "hourly_rate": 60, "currency": "EUR"},
        )
        r.raise_for_status()
        return r.json()["id"]


@pytest.fixture(autouse=True)
def _clean(tape_url):
    wipe(tape_url)
    yield
    wipe(tape_url, with_source=False)


def make_project(url: str, rule: dict | None = RULE, name: str = "Reviews") -> int:
    source = api(url, "GET", "/api/freelance/sources")[0]["id"]
    body = {"source_id": source, "name": name}
    if rule:
        body["rule"] = rule
    return api(url, "POST", "/api/freelance/projects", body)["id"]


def make_tasks(
    url: str,
    names=("task A", "task B"),
    started: str = "2026-11-01T00:00",
    rule: dict | None = RULE,
) -> list[int]:
    project = make_project(url, rule)
    return [
        api(
            url,
            "POST",
            "/api/freelance/tasks",
            {"project_id": project, "name": n, "started_at": started},
        )["id"]
        for n in names
    ]


def mine(url: str, task: int, start: str, end: str, day: str = DAY, also=()) -> int:
    source = api(url, "GET", "/api/freelance/sources")[0]["id"]
    made = api(
        url,
        "POST",
        "/api/freelance/blocks",
        {"date": day, "source_id": source, "task_id": task, "start_time": start, "end_time": end},
    )
    for other in also:
        api(url, "POST", f"/api/freelance/blocks/{made['id']}/tasks/{other}")
    return made["id"]


def machine(url: str, task: int, start: str, end: str, day: str = DAY) -> int:
    body = {"started_at": f"{day}T{start}", "ended_at": f"{day}T{end}"}
    return api(url, "POST", f"/api/freelance/tasks/{task}/machine-spans", body)["id"]


def task_of(url: str, task: int) -> dict:
    return api(url, "GET", f"/api/freelance/tasks/{task}")


def times(url: str, task: int) -> list[tuple[str, str]]:
    return [(b["start_time"], b["end_time"]) for b in task_of(url, task)["blocks"]]


def spans(url: str, task: int) -> list[tuple[str, str]]:
    return [
        (m["started_at"][11:16], m["ended_at"][11:16]) for m in task_of(url, task)["machine_spans"]
    ]


def open_tape(page, url: str, width: int = 1280, height: int = 900):
    page.set_viewport_size({"width": width, "height": height})
    page.goto(f"{url}/#tasks")
    expect(page.get_by_test_id("tp-scroll")).to_be_visible()


def lane(page, task: int):
    return page.locator(f".tp-lane[data-task='{task}']")


def mine_blocks(page, task: int):
    return lane(page, task).locator(".tp-bl[data-kind=me]")


def machine_blocks(page, task: int):
    return lane(page, task).locator(".tp-bl[data-kind=machine]")


def row(page):
    """The fields of the picked line of the list."""
    return page.locator(".tp-line.is-on [data-testid=tp-row]")


def rows(page):
    return page.get_by_test_id("tp-row")


def msg(page):
    return page.get_by_test_id("tp-msg")


def figure(page):
    return page.get_by_test_id("tp-figure")


def drag(page, el, dx: float, at: str = "middle", steps: int = 8):
    """Press on a block (its middle, its left or its right edge), move by `dx` pixels, release."""
    box = el.bounding_box()
    x = {
        "middle": box["x"] + box["width"] / 2,
        "left": box["x"] + 2,
        "right": box["x"] + box["width"] - 2,
    }[at]
    y = box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y, steps=steps)
    page.mouse.up()


def empty_tape_at(page, task: int, dx: float, dy: float = 10) -> tuple[float, float]:
    """A point of the task's lane, `dx` pixels from the left edge of what is in view."""
    view = page.get_by_test_id("tp-scroll").bounding_box()
    row = lane(page, task).bounding_box()
    return view["x"] + dx, row["y"] + dy


def label_of(el, start: str, end: str):
    return re.compile(rf"{start} to {end}")


# ── empty states ──────────────────────────────────────────────────────────────────────────────


def test_without_an_income_source_it_says_where_to_make_one(page, tape_url):
    wipe(tape_url, with_source=False)
    open_tape(page, tape_url)
    note = page.get_by_test_id("tp-nosource")
    expect(note).to_have_text("No income source yet. Add one.")
    expect(note.get_by_role("link", name="Add one")).to_be_visible()
    expect(page.get_by_role("button", name="New task")).to_be_disabled()
    note.get_by_role("link", name="Add one").click()
    expect(page).to_have_url(re.compile(r"#settings"))


def test_without_a_project_the_link_opens_a_new_project_and_task(page, tape_url):
    open_tape(page, tape_url)
    expect(page.get_by_test_id("tp-noproject")).to_have_text("No project yet. Make one.")
    page.get_by_test_id("tp-noproject").get_by_role("link", name="Make one").click()
    form = page.get_by_test_id("tp-new")
    expect(form.get_by_role("combobox", name="Project")).to_have_value("new")
    form.get_by_label("Project name").fill("Reviews")
    form.get_by_label("Task name").fill("task A")
    form.get_by_role("button", name="Create").click()
    expect(page.get_by_test_id("tp-lab")).to_have_count(1)
    expect(page.get_by_test_id("tp-noproject")).to_have_count(0)
    projects = api(tape_url, "GET", "/api/freelance/projects")
    assert [p["name"] for p in projects] == ["Reviews"]


def test_with_no_task_yet_the_tape_is_there_and_a_new_task_starts_now(page, tape_url):
    project = make_project(tape_url)
    open_tape(page, tape_url)
    expect(page.get_by_test_id("tp-notask")).to_have_text("No task yet.")
    expect(page.get_by_test_id("tp-scroll")).to_be_visible()
    expect(page.get_by_test_id("tp-lane")).to_have_count(0)
    button = page.get_by_role("button", name="New task")
    button.click()
    form = page.get_by_test_id("tp-new")
    expect(form.get_by_label("Task name")).to_be_focused()
    form.get_by_label("Task name").fill("task A")
    form.get_by_label("Task name").press("Enter")
    expect(page.get_by_test_id("tp-lane")).to_have_count(1)
    expect(page.get_by_test_id("tp-notask")).to_have_count(0)
    task = api(tape_url, "GET", "/api/freelance/tasks")[0]
    assert task["project_id"] == project
    assert task["started_at"].startswith(f"{DAY}T10:00")
    expect(page.get_by_test_id("tp-lab")).to_be_focused()
    expect(page.get_by_label("Task start day")).to_have_value(DAY)
    expect(page.get_by_label("Task start time")).to_have_value("10:00")
    expect(page.get_by_test_id("tp-open")).to_have_text("open")
    # Escape closes the form and gives the focus back
    button.click()
    expect(page.get_by_test_id("tp-new")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("tp-new")).to_have_count(0)
    expect(button).to_be_focused()


# ── one task and five tasks ───────────────────────────────────────────────────────────────────


def test_one_task_shows_its_figure_range_and_a_line_of_fields_for_each_block_oldest_first(
    page, tape_url
):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    mine(tape_url, a, "08:00", "08:40")
    machine(tape_url, a, "08:30", "09:30")
    open_tape(page, tape_url)
    expect(page.get_by_test_id("tp-title")).to_have_text("task A")
    # 08:00-08:40 and 09:00-10:00 of mine, and the machine 08:30-09:30 counts too: 08:00-10:00
    expect(figure(page)).to_have_text("2:00 / 6:00")
    expect(page.get_by_label("Task start day")).to_have_value("2026-11-01")
    expect(page.get_by_label("Task start day").locator("option:checked")).to_have_text("Sun 1 Nov")
    expect(page.get_by_label("Task start time")).to_have_value("00:00")
    # every block has its line, with its fields in view and nothing picked
    expect(rows(page)).to_have_count(3)
    expect(row(page)).to_have_count(0)
    expect(page.get_by_test_id("tp-day")).to_have_text(["Tue 10 Nov"])  # said once, over them
    seen = [
        (
            r.get_by_label("Start", exact=True).input_value(),
            r.get_by_label("End", exact=True).input_value(),
            r.get_by_test_id("tp-kind").inner_text().strip(),
            r.get_by_test_id("tp-dur").inner_text(),
        )
        for r in rows(page).all()
    ]
    assert seen == [
        ("08:00", "08:40", "You", "0:40"),
        ("08:30", "09:30", "Machine", "1:00"),
        ("09:00", "10:00", "You", "1:00"),
    ]
    expect(page.get_by_test_id("tp-now")).to_be_visible()
    # nothing of a stopwatch is on the page
    for word in ("I'm here", "Done", "Still here", "Run", "Also"):
        expect(page.get_by_text(word, exact=True)).to_have_count(0)
    expect(page.locator("[data-testid=bn-chip]")).to_have_count(0)


def test_five_tasks_have_a_lane_each_aligned_with_its_name(page, tape_url):
    ids = make_tasks(tape_url, ("task A", "task B", "task C", "task D", "task E"))
    mine(tape_url, ids[2], "09:00", "10:00")
    open_tape(page, tape_url)
    expect(page.get_by_test_id("tp-lane")).to_have_count(5)
    expect(page.get_by_test_id("tp-lab")).to_have_count(5)
    for t in ids:
        lab = page.locator(f".tp-lab[data-task='{t}']").bounding_box()
        ln = lane(page, t).bounding_box()
        assert abs(lab["y"] - ln["y"]) <= 1 and abs(lab["height"] - ln["height"]) <= 1, (lab, ln)
    # a name picks its task; so does a click on an empty part of its lane
    page.locator(f".tp-lab[data-task='{ids[3]}']").click()
    expect(page.get_by_test_id("tp-title")).to_have_text("task D")
    page.mouse.click(*empty_tape_at(page, ids[1], 200))
    expect(page.get_by_test_id("tp-title")).to_have_text("task B")
    # picking a block picks it and its task
    mine_blocks(page, ids[2]).click()
    expect(page.get_by_test_id("tp-title")).to_have_text("task C")
    expect(mine_blocks(page, ids[2])).to_have_attribute("aria-pressed", "true")


def test_the_lane_is_hatched_before_the_start_and_after_the_submission(page, tape_url):
    a, b = make_tasks(tape_url, started=f"{DAY}T08:00")
    mine(tape_url, a, "08:30", "09:30")
    api(tape_url, "POST", f"/api/freelance/tasks/{a}/submit", {"at": f"{DAY}T09:45"})
    open_tape(page, tape_url)
    expect(lane(page, a).locator(".tp-pre")).to_be_visible()
    expect(lane(page, a).locator(".tp-post")).to_be_visible()
    expect(lane(page, b).locator(".tp-post")).to_have_count(0)
    pre = lane(page, a).locator(".tp-pre").bounding_box()
    block = mine_blocks(page, a).bounding_box()
    assert (
        pre["x"] + pre["width"] <= block["x"] + 1
    )  # the block starts where the hatching ends or later


# ── writing on the tape ───────────────────────────────────────────────────────────────────────


def test_double_click_adds_a_block_snapped_to_five_minutes_mine_above_machine_below(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    open_tape(page, tape_url)
    page.mouse.dblclick(*empty_tape_at(page, a, 310, 8))
    expect(mine_blocks(page, a)).to_have_count(1)
    got = times(tape_url, a)
    assert len(got) == 1
    start, end = got[0]
    assert int(start[3:]) % 5 == 0 and int(end[3:]) % 5 == 0
    assert (int(end[:2]) * 60 + int(end[3:])) - (int(start[:2]) * 60 + int(start[3:])) == 30
    expect(mine_blocks(page, a)).to_have_attribute("aria-pressed", "true")
    page.mouse.dblclick(*empty_tape_at(page, a, 600, 40))
    expect(machine_blocks(page, a)).to_have_count(1)
    wait_until(page, lambda: len(spans(tape_url, a)) == 1, "what the API has after the save")
    expect(rows(page)).to_have_count(2)
    expect(row(page)).to_have_count(1)  # the new one is the picked line
    expect(row(page).get_by_test_id("tp-kind")).to_have_text("Machine")


def test_double_click_on_a_taken_time_is_refused_with_the_reason(page, tape_url):
    a, b = make_tasks(tape_url)
    mine(tape_url, b, "09:00", "11:00")
    open_tape(page, tape_url)
    block = mine_blocks(page, b).bounding_box()
    box = lane(page, a).bounding_box()
    page.mouse.dblclick(block["x"] + block["width"] / 2, box["y"] + 8)
    expect(msg(page)).to_contain_text("it overlaps the block of 09:00-11:00")
    wait_until(page, lambda: times(tape_url, a) == [], "what the API has after the save")
    expect(mine_blocks(page, a)).to_have_count(0)


def test_dragging_moves_a_block_and_snaps_to_five_minutes(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    block = mine_blocks(page, a)
    # at 0.5 px a minute 9 px are 18 minutes: the block lands on the 20 minute step
    drag(page, block, 9)
    expect(block).to_have_attribute("aria-label", label_of(block, "09:20", "10:20"))
    wait_until(
        page, lambda: times(tape_url, a) == [("09:20", "10:20")], "what the API has after the save"
    )
    drag(page, block, -20)
    expect(block).to_have_attribute("aria-label", label_of(block, "08:40", "09:40"))
    wait_until(
        page, lambda: times(tape_url, a) == [("08:40", "09:40")], "what the API has after the save"
    )


def test_a_second_drag_before_the_first_is_saved_goes_on_from_where_it_left_the_block(
    page, tape_url
):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    block = mine_blocks(page, a)
    held = []

    def hold(route):
        if route.request.method == "PUT" and not held:
            held.append(route)  # the first save waits on the wire
        else:
            route.continue_()

    page.route("**/api/freelance/blocks/*", hold)
    drag(page, block, 15, at="right")
    wait_until(page, lambda: held, "the first save is on its way")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:00", "10:30"))
    drag(page, block, 20, at="left")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:40", "10:30"))
    held[0].continue_()
    wait_until(
        page, lambda: times(tape_url, a) == [("09:40", "10:30")], "what the API has after both"
    )
    expect(block).to_have_attribute("aria-label", label_of(block, "09:40", "10:30"))


def test_dragging_an_end_resizes_a_block(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    block = mine_blocks(page, a)
    drag(page, block, 15, at="right")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:00", "10:30"))
    drag(page, block, 20, at="left")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:40", "10:30"))
    wait_until(
        page, lambda: times(tape_url, a) == [("09:40", "10:30")], "what the API has after the save"
    )


def test_a_refused_move_puts_the_block_back_and_says_why(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    mine(tape_url, a, "11:00", "12:00")
    open_tape(page, tape_url)
    second = mine_blocks(page, a).nth(1)
    where = second.bounding_box()["x"]
    drag(page, second, -45)  # 90 minutes earlier: onto the first
    expect(msg(page)).to_contain_text("it overlaps the block of 09:00-10:00")
    expect(second).to_have_attribute("aria-label", label_of(second, "11:00", "12:00"))
    assert abs(second.bounding_box()["x"] - where) <= 1
    wait_until(
        page,
        lambda: times(tape_url, a) == [("09:00", "10:00"), ("11:00", "12:00")],
        "what the API has after the save",
    )


def test_a_block_before_the_start_of_its_task_is_refused(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",), started=f"{DAY}T08:30")
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    block = mine_blocks(page, a)
    drag(page, block, -60)
    expect(msg(page)).to_contain_text("starts at 2026-11-10 08:30")
    wait_until(
        page, lambda: times(tape_url, a) == [("09:00", "10:00")], "what the API has after the save"
    )


def test_a_shared_block_is_one_block_on_both_lanes_and_moves_on_both(page, tape_url):
    a, b = make_tasks(tape_url)
    mine(tape_url, a, "09:00", "10:00", also=[b])
    open_tape(page, tape_url)
    on_a, on_b = mine_blocks(page, a), mine_blocks(page, b)
    expect(on_a).to_have_count(1)
    expect(on_b).to_have_count(1)
    assert on_a.bounding_box()["x"] == on_b.bounding_box()["x"]
    drag(page, on_b, 30)
    expect(on_a).to_have_attribute("aria-label", label_of(on_a, "10:00", "11:00"))
    expect(on_b).to_have_attribute("aria-label", re.compile("10:00 to 11:00.*shared with task A"))
    assert on_a.bounding_box()["x"] == on_b.bounding_box()["x"]
    wait_until(
        page,
        lambda: times(tape_url, a) == times(tape_url, b) == [("10:00", "11:00")],
        "what the API has after the save",
    )
    wait_until(
        page,
        lambda: len(api(tape_url, "GET", "/api/freelance/blocks")) == 1,
        "what the API has after the save",
    )


def test_a_block_of_five_minutes_is_pickable_and_edited_by_keys_or_fields(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "09:05")
    open_tape(page, tape_url)
    block = mine_blocks(page, a)
    assert block.bounding_box()["width"] >= 10
    block.click()
    expect(block).to_have_attribute("aria-pressed", "true")
    expect(row(page)).to_have_count(1)
    # its end grows by the key, 5 minutes a press
    block.press("Shift+ArrowRight")
    block.press("Shift+ArrowRight")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:00", "09:15"))
    wait_until(page, lambda: times(tape_url, a) == [("09:00", "09:15")], "the end saved")
    # and by the field
    row(page).get_by_label("End", exact=True).fill("09:40")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:00", "09:40"))
    # with the tape zoomed in its ends can be grabbed with the pointer
    page.get_by_role("button", name="Zoom in").click()
    page.get_by_role("button", name="Zoom in").click()
    expect(page.get_by_role("button", name="Zoom in")).to_be_disabled()
    drag(
        page, block, -80, at="right"
    )  # 80 px at 2 px a minute: 40 minutes, but the start is the limit
    expect(block).to_have_attribute("aria-label", label_of(block, "09:00", "09:05"))


def test_zoom_changes_the_width_and_the_range_keeps_the_middle(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    block = mine_blocks(page, a)
    narrow = block.bounding_box()["width"]
    page.get_by_role("button", name="Zoom in").click()
    wait_until(page, lambda: block.bounding_box()["width"] > narrow * 1.9, "the tape settles")
    page.get_by_role("button", name="Zoom out").click()
    page.get_by_role("button", name="Zoom out").click()
    wait_until(page, lambda: block.bounding_box()["width"] < narrow * 0.6, "the tape settles")
    page.get_by_role("button", name="Zoom in").click()
    page.get_by_role("button", name="Now").click()
    line = page.get_by_test_id("tp-now").bounding_box()
    scroll = page.get_by_test_id("tp-scroll").bounding_box()
    assert scroll["x"] < line["x"] < scroll["x"] + scroll["width"]


# ── the picked block: kind, chips, split, delete ──────────────────────────────────────────────


def test_changing_the_kind_to_machine_merges_and_says_so(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    machine(tape_url, a, "09:00", "10:30")
    mine(tape_url, a, "10:00", "11:00")
    open_tape(page, tape_url)
    mine_blocks(page, a).click()
    row(page).get_by_test_id("tp-kind").click()
    expect(msg(page)).to_have_text("Merged with the machine block 09:00-10:30")
    expect(machine_blocks(page, a)).to_have_count(1)
    expect(mine_blocks(page, a)).to_have_count(0)
    wait_until(
        page, lambda: spans(tape_url, a) == [("09:00", "11:00")], "what the API has after the save"
    )
    wait_until(page, lambda: times(tape_url, a) == [], "what the API has after the save")
    # and back: the machine block becomes mine
    row(page).get_by_test_id("tp-kind").click()
    expect(mine_blocks(page, a)).to_have_count(1)
    wait_until(
        page, lambda: times(tape_url, a) == [("09:00", "11:00")], "what the API has after the save"
    )


def test_a_refused_kind_change_says_why_and_keeps_the_block(page, tape_url):
    a, b = make_tasks(tape_url)
    mine(tape_url, b, "09:30", "10:30")
    machine(tape_url, a, "09:00", "11:00")
    open_tape(page, tape_url)
    machine_blocks(page, a).click()
    row(page).get_by_test_id("tp-kind").click()
    expect(msg(page)).to_contain_text("it overlaps the block of 09:30-10:30")
    expect(machine_blocks(page, a)).to_have_count(1)
    expect(row(page).get_by_test_id("tp-kind")).to_have_text("Machine")


def test_chips_add_and_remove_tasks_and_the_last_one_stays(page, tape_url):
    a, b, c = make_tasks(tape_url, ("task A", "task B", "task C"))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    mine_blocks(page, a).click()
    chips = row(page).get_by_role("group", name="Tasks")
    expect(chips.get_by_role("button")).to_have_count(3)
    chips.get_by_role("button", name="task B").click()
    expect(mine_blocks(page, b)).to_have_count(1)
    chips.get_by_role("button", name="task C").click()
    expect(mine_blocks(page, c)).to_have_count(1)
    wait_until(
        page,
        lambda: api(tape_url, "GET", "/api/freelance/blocks")[0]["also"] != [],
        "what the API has after the save",
    )
    chips.get_by_role("button", name="task B").click()
    expect(mine_blocks(page, b)).to_have_count(0)
    chips.get_by_role(
        "button", name="task A"
    ).click()  # A is the picked task: the block leaves its lane
    expect(mine_blocks(page, a)).to_have_count(0)
    # the block is on C only now; its last task cannot be taken off
    page.locator(f".tp-lab[data-task='{c}']").click()
    mine_blocks(page, c).click()
    row(page).get_by_role("group", name="Tasks").get_by_role("button", name="task C").click(
        force=True
    )
    expect(msg(page)).to_have_text("A block needs a task")
    expect(mine_blocks(page, c)).to_have_count(1)


def test_split_cuts_a_block_and_a_machine_block_in_two(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    machine(tape_url, a, "08:00", "09:00")
    open_tape(page, tape_url)
    mine_blocks(page, a).click()
    row(page).get_by_role("button", name="Split").click()
    expect(mine_blocks(page, a)).to_have_count(2)
    wait_until(
        page,
        lambda: times(tape_url, a) == [("09:00", "09:30"), ("09:30", "10:00")],
        "what the API has after the save",
    )
    machine_blocks(page, a).click()
    row(page).get_by_role("button", name="Split").click()
    expect(machine_blocks(page, a)).to_have_count(2)
    wait_until(
        page,
        lambda: spans(tape_url, a) == [("08:00", "08:30"), ("08:30", "09:00")],
        "what the API has after the save",
    )


def test_delete_removes_the_picked_block_and_the_focus_stays_on_the_page(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    machine(tape_url, a, "08:00", "09:00")
    open_tape(page, tape_url)
    mine_blocks(page, a).click()
    row(page).get_by_role("button", name="Delete", exact=True).click()
    expect(mine_blocks(page, a)).to_have_count(0)
    wait_until(page, lambda: times(tape_url, a) == [], "what the API has after the save")
    expect(page.locator(".tp-lab")).to_be_focused()
    machine_blocks(page, a).click()
    row(page).get_by_role("button", name="Delete", exact=True).click()
    expect(machine_blocks(page, a)).to_have_count(0)
    wait_until(page, lambda: spans(tape_url, a) == [], "what the API has after the save")


def test_the_fields_edit_a_block_and_a_bad_value_goes_back(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    mine_blocks(page, a).click()
    row(page).get_by_label("Start", exact=True).fill("09:30")
    expect(mine_blocks(page, a)).to_have_attribute("aria-label", re.compile("09:30 to 10:00"))
    row(page).get_by_label("End", exact=True).fill("09:10")
    expect(msg(page)).to_have_text("The end must be after the start")
    expect(row(page).get_by_label("End", exact=True)).to_have_value("10:00")
    row(page).get_by_label("Note").fill("first pass")
    row(page).get_by_label("Note").press("Tab")
    wait_until(page, lambda: task_of(tape_url, a)["blocks"][0]["notes"] == "first pass", "the note")
    row(page).get_by_label("Day", exact=True).select_option("2026-11-09")
    expect(mine_blocks(page, a)).to_have_attribute("aria-label", re.compile("Mon 9 09:30 to 10:00"))
    wait_until(
        page,
        lambda: api(tape_url, "GET", "/api/freelance/blocks")[0]["date"] == "2026-11-09",
        "what the API has after the save",
    )


def test_a_plan_is_dashed_and_does_not_change_the_figure(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "08:00", "09:00")
    open_tape(page, tape_url)
    expect(figure(page)).to_have_text("1:00 / 6:00")
    mine(tape_url, a, "11:00", "13:00")
    page.reload()
    expect(mine_blocks(page, a)).to_have_count(2)
    assert "is-plan" in (mine_blocks(page, a).nth(1).get_attribute("class") or "")
    assert "is-plan" not in (mine_blocks(page, a).nth(0).get_attribute("class") or "")
    style = (
        mine_blocks(page, a).nth(1).evaluate("e => getComputedStyle(e, '::before').borderTopStyle")
    )
    assert style == "dashed"
    expect(figure(page)).to_have_text("1:00 / 6:00")
    expect(rows(page).nth(1).get_by_test_id("tp-dur")).to_have_text("2:00")
    expect(rows(page).nth(1).get_by_test_id("tp-plan")).to_have_text("plan")
    expect(rows(page).nth(0).get_by_test_id("tp-plan")).to_have_count(0)


def test_the_figure_counts_a_plan_once_the_clock_has_passed_it(page):
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as db_file:
        db_path = db_file.name
    try:
        with serve(NOW, db_path) as early:
            wipe(early)
            (a,) = make_tasks(early, ("task A",))
            mine(early, a, "08:00", "09:00")
            mine(early, a, "11:00", "12:00")
            open_tape(page, early)
            expect(figure(page)).to_have_text("1:00 / 6:00")
        with serve("2026-11-10T13:00:00+01:00", db_path) as late:
            open_tape(page, late)
            expect(figure(page)).to_have_text("2:00 / 6:00")
            expect(mine_blocks(page, a).nth(1)).not_to_have_class(re.compile("is-plan"))
    finally:
        Path(db_path).unlink(missing_ok=True)


# ── the range, submit, verdict, delete ────────────────────────────────────────────────────────


def test_the_start_of_a_task_is_typed_in_its_fields_and_is_refused_after_a_block(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    form = page.get_by_test_id("tp-rangeform")
    form.get_by_label("Task start day").select_option(DAY)
    form.get_by_label("Task start time").fill("09:30")  # after the block that starts at 09:00
    expect(msg(page)).to_contain_text("has time from 2026-11-10 09:00: it cannot start after that")
    expect(form.get_by_label("Task start time")).to_have_value("00:00")
    form.get_by_label("Task start time").fill("08:00")
    expect(msg(page)).to_have_text("")
    assert task_of(tape_url, a)["started_at"].startswith(f"{DAY}T08:00")
    expect(form.get_by_label("Task start day")).to_have_value(DAY)
    expect(form.get_by_label("Task start time")).to_have_value("08:00")


def test_submit_is_refused_with_plans_then_the_verdict_and_the_money_show_and_reopen(
    page, tape_url
):
    pays = {"valid_from": "2026-10-01", "pay_per_task": True, "on_submit": 25, "on_accept": 75}
    (a,) = make_tasks(tape_url, ("task A",), rule=pays)
    mine(tape_url, a, "08:00", "09:00")
    mine(tape_url, a, "11:00", "12:00")
    open_tape(page, tape_url)
    page.get_by_role("button", name="Submit").click()
    expect(msg(page)).to_contain_text("has planned blocks")
    assert task_of(tape_url, a)["state"] == "open"
    mine_blocks(page, a).nth(1).click()
    row(page).get_by_role("button", name="Delete", exact=True).click()
    page.get_by_role("button", name="Submit").click()
    expect(page.get_by_role("button", name="Accepted")).to_be_visible()
    expect(page.get_by_role("button", name="Rejected")).to_be_visible()
    assert task_of(tape_url, a)["state"] == "submitted"
    page.get_by_role("button", name="Accepted").click()
    expect(page.get_by_role("button", name="Accepted")).to_have_attribute("aria-pressed", "true")
    assert task_of(tape_url, a)["verdict"] == "accepted"
    expect(page.get_by_test_id("tp-pays")).to_have_text(re.compile(r"100\.00"))
    page.get_by_role("button", name="Rejected").click()
    expect(page.get_by_role("button", name="Rejected")).to_have_attribute("aria-pressed", "true")
    assert task_of(tape_url, a)["verdict"] == "rejected"
    expect(page.get_by_label("Submitted day")).to_have_value(DAY)
    expect(page.get_by_label("Submitted time")).to_have_value("10:00")
    expect(lane(page, a).locator(".tp-post")).to_be_visible()
    page.get_by_role("button", name="Reopen").click()
    expect(page.get_by_role("button", name="Submit")).to_be_visible()
    assert task_of(tape_url, a)["state"] == "open"
    expect(page.get_by_test_id("tp-pays")).to_have_count(0)


def test_submit_pressed_right_after_a_delete_waits_for_it(page, tape_url):
    """The delete of the only plan is still on its way when Submit is pressed: Submit goes after it."""
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "08:00", "09:00")
    mine(tape_url, a, "11:00", "12:00")
    open_tape(page, tape_url)
    held = []
    page.route(
        "**/api/freelance/blocks/*",
        lambda r: held.append(r) if r.request.method == "DELETE" else r.continue_(),
    )
    mine_blocks(page, a).nth(1).click()
    row(page).get_by_role("button", name="Delete", exact=True).click()
    page.get_by_role("button", name="Submit").click()
    page.wait_for_function("() => true")  # one turn of the page: a Submit that did not wait is out
    assert len(held) == 1
    assert task_of(tape_url, a)["state"] == "open"
    held[0].continue_()
    expect(page.get_by_role("button", name="Accepted")).to_be_visible()
    assert task_of(tape_url, a)["state"] == "submitted"
    expect(msg(page)).to_have_text("")


def test_the_submission_time_is_corrected_in_the_range(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "08:00", "09:00")
    api(tape_url, "POST", f"/api/freelance/tasks/{a}/submit", {"at": f"{DAY}T09:30"})
    open_tape(page, tape_url)
    form = page.get_by_test_id("tp-rangeform")
    form.get_by_label("Submitted time").fill("08:30")
    expect(msg(page)).to_contain_text("has time until 2026-11-10 09:00")
    form.get_by_label("Submitted time").fill("09:45")
    expect(msg(page)).to_have_text("")
    assert task_of(tape_url, a)["submitted_at"].startswith(f"{DAY}T09:45")


def test_delete_task_asks_once_naming_what_goes_and_takes_its_blocks(page, tape_url):
    a, b = make_tasks(tape_url)
    mine(tape_url, a, "08:00", "09:00")
    mine(tape_url, a, "09:30", "10:00", also=[b])
    machine(tape_url, a, "08:00", "09:30")
    mine(tape_url, b, "07:00", "07:30")
    open_tape(page, tape_url)
    page.get_by_role("button", name="Delete task").click()
    # one block of its own, one machine block; the shared block stays on the other task
    expect(page.get_by_test_id("tp-delq")).to_have_text("Delete task A and its 2 blocks?")
    expect(page.get_by_role("button", name="Cancel")).to_be_focused()
    page.get_by_role("button", name="Cancel").click()
    expect(page.get_by_test_id("tp-delq")).to_have_count(0)
    wait_until(page, lambda: len(times(tape_url, a)) == 2, "what the API has after the save")
    page.get_by_role("button", name="Delete task").click()
    page.get_by_test_id("tp-delq").locator("xpath=..").get_by_role(
        "button", name="Delete", exact=True
    ).click()
    expect(page.get_by_test_id("tp-lane")).to_have_count(1)
    expect(page.get_by_test_id("tp-title")).to_have_text("task B")
    with httpx.Client(base_url=tape_url) as c:
        assert c.get(f"/api/freelance/tasks/{a}").status_code == 404
    wait_until(
        page,
        lambda: sorted(times(tape_url, b)) == [("07:00", "07:30"), ("09:30", "10:00")],
        "what the API has after the save",
    )
    wait_until(page, lambda: spans(tape_url, b) == [], "what the API has after the save")


# ── scrolling, loading, phone ─────────────────────────────────────────────────────────────────


def test_a_task_of_two_weeks_scrolls_loads_more_days_and_stays_light(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",), started="2026-10-27T08:00")
    for n in range(14):
        day = f"2026-10-{27 + n}" if n < 5 else f"2026-11-{n - 4:02d}"
        mine(tape_url, a, "09:00", "10:00", day=day)
        machine(tape_url, a, "13:00", "14:30", day=day)
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if "/api/freelance/bench" in r.url else None)
    open_tape(page, tape_url)
    expect(mine_blocks(page, a).last).to_be_visible()
    first = mine_blocks(page, a).count()
    assert first == 7  # the week before today
    scroll = page.get_by_test_id("tp-scroll")
    # a block that is in view stays where it is when days are added in front of it
    item = mine_blocks(page, a).nth(1).get_attribute("data-item")
    probe = lane(page, a).locator(f".tp-bl[data-item='{item}']")
    x0 = scroll.evaluate(
        "(e, item) => { e.scrollLeft = 300;"
        " return document.querySelector(`.tp-bl[data-item='${item}']`).getBoundingClientRect().x; }",
        item,
    )
    wait_until(
        page, lambda: mine_blocks(page, a).count() > first, "mine_blocks(page, a).count() > first"
    )
    assert any("from=2026-10-20" in u for u in asked), asked
    wait_until(page, lambda: scroll.evaluate("e => e.scrollLeft") > 5000, "the tape scrolls")
    wait_until(page, lambda: abs(probe.bounding_box()["x"] - x0) < 2, "the tape settles")
    # all of it is drawn with a bounded number of elements
    assert page.locator(".tp-in *").count() < 600
    # the right end asks for more days too
    scroll.evaluate("e => { e.scrollLeft = e.scrollWidth; }")
    wait_until(
        page, lambda: any("to=2026-12-01" in u for u in asked), "the right end asks for days"
    )


def test_the_tape_scrolls_by_wheel_keys_and_dragging_the_empty_tape(page, tape_url):
    make_tasks(tape_url, ("task A",))
    open_tape(page, tape_url)
    scroll = page.get_by_test_id("tp-scroll")
    start = scroll.evaluate("e => e.scrollLeft")
    box = scroll.bounding_box()
    page.mouse.move(box["x"] + 300, box["y"] + 60)
    page.mouse.wheel(0, 200)
    wait_until(page, lambda: scroll.evaluate("e => e.scrollLeft") > start + 100, "the tape scrolls")
    here = scroll.evaluate("e => e.scrollLeft")
    scroll.focus()
    page.keyboard.press("ArrowLeft")
    wait_until(page, lambda: scroll.evaluate("e => e.scrollLeft") < here, "the tape scrolls")
    here = scroll.evaluate("e => e.scrollLeft")
    page.mouse.move(box["x"] + 300, box["y"] + 60)
    page.mouse.down()
    page.mouse.move(box["x"] + 200, box["y"] + 60, steps=5)
    page.mouse.up()
    wait_until(page, lambda: scroll.evaluate("e => e.scrollLeft") > here + 50, "the tape scrolls")
    scroll.press("n")
    line = page.get_by_test_id("tp-now").bounding_box()
    assert box["x"] < line["x"] < box["x"] + box["width"]


def test_at_phone_width_the_page_does_not_scroll_sideways_and_names_are_chips(page, tape_url):
    a, b = make_tasks(tape_url, ("task A", "task B"))
    mine(tape_url, a, "09:00", "10:00", also=[b])
    open_tape(page, tape_url, width=375, height=800)
    expect(page.get_by_test_id("tp-lab")).to_have_count(2)
    expect(page.locator(".tp-name").first).to_be_hidden()
    expect(page.locator(".tp-lab .tp-ltr").first).to_have_text("A")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    # a phone has no room for a table: a block is a line of text until it is picked
    expect(page.get_by_test_id("tp-line")).to_have_text(
        ["Tue 10 09:00 to 10:00 · you · A B · 1:00"]
    )
    expect(rows(page)).to_have_count(0)
    expect(page.get_by_test_id("tp-range")).to_have_text("Sun 1 Nov 00:00 - open")
    page.get_by_test_id("tp-range").click()
    expect(page.get_by_test_id("tp-rangeform").get_by_label("Task start time")).to_have_value(
        "00:00"
    )
    page.get_by_test_id("tp-rangeform").get_by_role("button", name="Close").click()
    expect(page.get_by_test_id("tp-rangeform")).to_have_count(0)
    mine_blocks(page, a).click()
    expect(rows(page)).to_have_count(1)
    row(page).get_by_label("Start", exact=True).fill("09:30")
    expect(mine_blocks(page, a)).to_have_attribute("aria-label", re.compile("09:30 to 10:00"))
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("button", name="New task").click()
    expect(page.get_by_test_id("tp-new").get_by_label("Task name")).to_be_visible()


# ── the keyboard ──────────────────────────────────────────────────────────────────────────────


def test_a_block_is_written_moved_turned_machine_and_deleted_with_the_keyboard_only(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    open_tape(page, tape_url)
    page.get_by_role("button", name="New task").focus()
    page.keyboard.press("Tab")  # the first lane's name
    expect(page.locator(".tp-lab")).to_be_focused()
    page.keyboard.press("b")  # the first free half hour before now: 09:30 to 10:00
    expect(mine_blocks(page, a)).to_have_count(1)
    wait_until(
        page, lambda: times(tape_url, a) == [("09:30", "10:00")], "what the API has after the save"
    )
    block = mine_blocks(page, a)
    expect(block).to_be_focused()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:20", "09:50"))
    wait_until(page, lambda: times(tape_url, a) == [("09:20", "09:50")], "the move saved")
    page.keyboard.press("Shift+ArrowRight")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:20", "09:55"))
    page.keyboard.press("Alt+ArrowRight")
    expect(block).to_have_attribute("aria-label", label_of(block, "09:25", "09:55"))
    page.keyboard.press("s")
    expect(mine_blocks(page, a)).to_have_count(2)
    page.keyboard.press("m")
    expect(machine_blocks(page, a)).to_have_count(1)
    expect(machine_blocks(page, a)).to_be_focused()
    wait_until(
        page,
        lambda: len(spans(tape_url, a)) == 1 and len(times(tape_url, a)) == 1,
        "what the API has after the save",
    )
    page.keyboard.press("Delete")
    expect(machine_blocks(page, a)).to_have_count(0)
    wait_until(page, lambda: spans(tape_url, a) == [], "what the API has after the save")
    expect(page.locator(".tp-lab")).to_be_focused()
    page.keyboard.press("Shift+B")  # a machine block
    expect(machine_blocks(page, a)).to_have_count(1)


def test_a_split_and_a_turn_pressed_before_a_key_move_is_saved_act_on_the_moved_block(
    page, tape_url
):
    # Pipelines 563, 567 and 570: the move waits TAPE_KEY_MS for more keys, so S and M reached the
    # server first; S cut the block where it was saved and the late move got a 404 for a block that
    # had turned into the machine's
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    mine_blocks(page, a).focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("s")  # at once: the move has not left yet
    expect(mine_blocks(page, a)).to_have_count(2)
    wait_until(
        page,
        lambda: times(tape_url, a) == [("08:55", "09:25"), ("09:25", "09:55")],
        lambda: f"the split of the moved block, the API has {times(tape_url, a)}",
    )
    expect(mine_blocks(page, a).first).to_be_focused()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("m")
    expect(machine_blocks(page, a)).to_have_count(1)
    expect(machine_blocks(page, a)).to_be_focused()
    wait_until(
        page,
        lambda: (
            spans(tape_url, a) == [("08:50", "09:20")]
            and times(tape_url, a) == [("09:25", "09:55")]
        ),
        lambda: (
            f"the turn of the moved block, the API has {spans(tape_url, a)} {times(tape_url, a)}"
        ),
    )
    expect(msg(page)).to_have_text("")


def test_a_delete_pressed_before_a_key_move_is_saved_sends_the_move_first(page, tape_url):
    # without it the move left after the block was gone, and the page said "block not found"
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    sent = []

    def note(route):
        sent.append(route.request.method)
        route.continue_()

    page.route("**/api/freelance/blocks/*", note)
    mine_blocks(page, a).focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Delete")  # at once: the move has not left yet
    expect(mine_blocks(page, a)).to_have_count(0)
    wait_until(page, lambda: "DELETE" in sent, "the delete is on its way")
    assert sent == ["PUT", "DELETE"], sent
    wait_until(page, lambda: times(tape_url, a) == [], "what the API has after the delete")
    expect(page.locator(".tp-lab")).to_be_focused()
    expect(msg(page)).to_have_text("")


@pytest.mark.parametrize(
    "key, write, mine_first, drawn",
    [
        ("m", "**/api/freelance/blocks/*/to-machine", True, ".tp-bl[data-kind=machine]"),
        ("b", "**/api/freelance/blocks", False, ".tp-bl[data-kind=me]"),
        # not S: the first half keeps the block's id, so it is on the page before any read
    ],
)
def test_a_key_gives_the_focus_to_its_block_when_a_newer_read_overtakes_its_own(
    page, tape_url, key, write, mine_first, drawn
):
    # pipeline 570: the read after M was dropped for a newer one still on its way, so the block was
    # not drawn yet when the focus went to it, and the focus fell to the lane's name
    (a,) = make_tasks(tape_url, ("task A",))
    if mine_first:
        mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    written, held = [], []

    def note(route):
        if route.request.method == "POST":
            written.append(route.request.url)
        route.continue_()

    def hold(route):
        if written and len(held) < 2:
            held.append(route)  # the read after the write, and the newer one
        else:
            route.continue_()

    page.route(write, note)
    page.route("**/api/freelance/bench*", hold)
    if mine_first:
        mine_blocks(page, a).focus()
    else:
        page.locator(".tp-lab").focus()
    page.keyboard.press(key)
    wait_until(page, lambda: len(held) == 1, "the read after the write is on its way")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # a newer read
    wait_until(page, lambda: len(held) == 2, "the newer read is on its way")
    held[0].continue_()
    page.wait_for_function(
        "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
    )
    held[1].continue_()
    expect(lane(page, a).locator(drawn)).to_be_focused()


def test_a_key_on_a_lane_with_no_room_says_so(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",), started=f"{DAY}T09:00")
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    page.locator(".tp-lab").focus()
    page.keyboard.press("b")
    expect(msg(page)).to_have_text("No free half hour before now")


def test_every_field_has_an_accessible_name_and_the_blocks_are_buttons_in_time_order(
    page, tape_url
):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "10:00", "11:00")
    mine(tape_url, a, "08:00", "09:00")
    open_tape(page, tape_url)
    labels = [e.get_attribute("aria-label") for e in mine_blocks(page, a).all()]
    assert [re.search(r"\d\d:\d\d", s).group(0) for s in labels] == ["08:00", "10:00"]
    assert all(e.evaluate("e => e.tagName") == "BUTTON" for e in mine_blocks(page, a).all())
    mine_blocks(page, a).first.click()
    unnamed = page.evaluate(
        """() => [...document.querySelectorAll('[data-testid=tp-row] input, [data-testid=tp-row] select, [data-testid=tp-row] button')]
            .filter(e => !(e.getAttribute('aria-label') || e.innerText.trim())).length"""
    )
    assert unnamed == 0


# ── motion ────────────────────────────────────────────────────────────────────────────────────

SPY = "window.__anims = []; document.addEventListener('animationstart', e => window.__anims.push(e.animationName), true);"


def _three_moments(page, url, a, b):
    """A merge, a submit and a deleted task, in this order."""
    mine_blocks(page, a).first.click()
    row(page).get_by_test_id("tp-kind").click()  # merges with the machine block
    expect(msg(page)).to_contain_text("Merged with")
    page.get_by_role("button", name="Submit").click()
    expect(page.get_by_role("button", name="Reopen")).to_be_visible()
    page.locator(f".tp-lab[data-task='{b}']").click()
    page.get_by_role("button", name="Delete task").click()
    page.get_by_test_id("tp-delq").locator("xpath=..").get_by_role(
        "button", name="Delete", exact=True
    ).click()
    expect(page.get_by_test_id("tp-lane")).to_have_count(1)


def _prepared(tape_url):
    a, b = make_tasks(tape_url)
    machine(tape_url, a, "08:00", "09:30")
    mine(tape_url, a, "09:00", "09:45")
    return a, b


def test_a_merge_a_submit_and_a_deleted_task_are_the_only_motion(page, tape_url):
    a, b = _prepared(tape_url)
    page.add_init_script(SPY)
    open_tape(page, tape_url)
    # picking, dragging and scrolling make no animation
    block = mine_blocks(page, a)
    block.click()
    drag(page, block, -5)
    expect(block).to_have_attribute("aria-label", re.compile("08:50 to 09:35"))
    page.get_by_test_id("tp-scroll").evaluate("e => { e.scrollLeft += 200; }")
    page.get_by_role("button", name="Zoom in").click()
    assert [n for n in page.evaluate("window.__anims") if n.startswith("tp-")] == []
    assert (
        page.evaluate("document.querySelector('.tp-body').getAnimations({ subtree: true }).length")
        == 0
    )
    _three_moments(page, tape_url, a, b)
    names = [n for n in page.evaluate("window.__anims") if n.startswith("tp-")]
    assert {"tp-merge", "tp-pulse", "tp-fold"} <= set(names), names


def test_under_reduced_motion_nothing_animates(page, tape_url):
    a, b = _prepared(tape_url)
    page.emulate_media(reduced_motion="reduce")
    page.add_init_script(SPY)
    open_tape(page, tape_url)
    _three_moments(page, tape_url, a, b)
    assert [n for n in page.evaluate("window.__anims") if n.startswith("tp-")] == []
    assert (
        page.evaluate("document.querySelector('.tp-body').getAnimations({ subtree: true }).length")
        == 0
    )


# ── the grips, the throw and the list ─────────────────────────────────────────────────────────


def _cursor(page, el) -> str:
    return el.evaluate("e => getComputedStyle(e).cursor")


def test_the_cursor_says_where_an_end_is_grabbed_inside_the_block_and_just_outside_it(
    page, tape_url
):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "08:00", "09:00")
    open_tape(page, tape_url)
    block = mine_blocks(page, a)
    box = block.bounding_box()
    y = box["y"] + box["height"] / 2
    inner = page.locator(".tp-in")
    page.mouse.move(box["x"] + box["width"] / 2, y)
    assert _cursor(page, block) == "grab"
    for x in (box["x"] + 8, box["x"] + box["width"] - 8):  # inside, near an end
        page.mouse.move(x, y)
        assert _cursor(page, block) == "ew-resize", x
    for x in (box["x"] - 3, box["x"] + box["width"] + 3):  # just outside
        page.mouse.move(x, y)
        assert _cursor(page, inner) == "ew-resize", x
    page.mouse.move(box["x"] + box["width"] + 30, y)  # away from it: the tape again
    assert _cursor(page, inner) != "ew-resize"
    page.mouse.move(
        box["x"] + box["width"] + 3, y + 26
    )  # the machine's row under it is not its end
    assert _cursor(page, inner) != "ew-resize"


def test_an_end_is_dragged_from_well_inside_the_block_and_from_just_outside_it(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "08:00", "09:00")
    open_tape(page, tape_url)
    block = mine_blocks(page, a)
    scroll = page.get_by_test_id("tp-scroll")
    at = scroll.evaluate("e => e.scrollLeft")
    box = block.bounding_box()
    y = box["y"] + box["height"] / 2
    page.mouse.move(box["x"] + box["width"] - 8, y)  # 8 px inside its right end; 1 px is 2 minutes
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] - 8 + 15, y, steps=6)
    page.mouse.up()
    expect(block).to_have_attribute("aria-label", label_of(block, "08:00", "09:30"))
    wait_until(page, lambda: times(tape_url, a) == [("08:00", "09:30")], "the end saved")
    box = block.bounding_box()
    page.mouse.move(box["x"] - 3, y)  # 3 px before its left end
    page.mouse.down()
    page.mouse.move(box["x"] - 3 - 20, y, steps=6)
    page.mouse.up()
    expect(block).to_have_attribute("aria-label", label_of(block, "07:20", "09:30"))
    wait_until(page, lambda: times(tape_url, a) == [("07:20", "09:30")], "the start saved")
    assert scroll.evaluate("e => e.scrollLeft") == at  # the tape itself never moved


def _throw(page, scroll, dx: int, hold_ms: int = 0) -> float:
    """Drag the empty tape by `dx` pixels in one quick stroke and let go; the scroll at that moment.

    The stroke's events carry their own times, 8 ms apart: on a busy machine the real gaps between
    two calls are long enough to make it a hand that stopped before letting go, which throws nothing.
    The scroll is read inside the release, before the glide can move it. `hold_ms` is how long the
    pointer rests before letting go."""
    box = scroll.bounding_box()
    x, y = box["x"] + 500, box["y"] + 60
    scroll.evaluate(
        "e => window.addEventListener('pointerup', () => { window.__released = e.scrollLeft; },"
        " { capture: true, once: true })"
    )
    cdp = page.context.new_cdp_session(page)
    t0 = time.time()  # never earlier: a stamp from before the page was loaded reads as 0

    def mouse(kind: str, at_x: float, ms: int, held: int) -> None:
        event = {"type": kind, "x": at_x, "y": y, "timestamp": t0 + ms / 1000}
        event |= {"button": "left", "buttons": held, "clickCount": 1}
        cdp.send("Input.dispatchMouseEvent", event)

    page.mouse.move(x, y)
    mouse("mousePressed", x, 0, 1)
    for i in range(1, 9):
        mouse("mouseMoved", x + dx * i / 8, 8 * i, 1)
    mouse("mouseReleased", x + dx, 72 + hold_ms, 0)
    cdp.detach()
    page.mouse.move(x + dx, y)  # the next press is where this stroke ended
    return page.evaluate("window.__released")


# The page's animation frames wait to be run by hand, 16 ms apart: a glide moves only when the
# test says so, however busy the machine is.
HOLD_FRAMES = """() => {
  const waiting = new Map();
  let id = 0, t = 0;
  window.requestAnimationFrame = f => { waiting.set(++id, f); return id; };
  window.cancelAnimationFrame = i => { waiting.delete(i); };
  window.__frames = n => {
    for (let k = 0; k < n; k++) {
      t = Math.max(t, performance.now()) + 16;
      const due = [...waiting.values()];
      waiting.clear();
      due.forEach(f => f(t));
    }
  };
}"""


def test_a_thrown_tape_goes_on_by_itself_and_stops_at_a_touch(page, tape_url):
    make_tasks(tape_url, ("task A",))
    open_tape(page, tape_url)
    scroll = page.get_by_test_id("tp-scroll")

    def at() -> float:
        return scroll.evaluate("e => e.scrollLeft")

    page.evaluate(HOLD_FRAMES)

    def frames(n: int) -> None:
        page.evaluate("n => window.__frames(n)", n)

    released = _throw(page, scroll, -240)
    frames(18)
    assert at() > released + 60, "the tape went on after it was let go"
    # and the other way, stopped by pressing on it
    released = _throw(page, scroll, 240)
    frames(18)
    assert at() < released - 20, "it goes on to the left"
    page.mouse.down()
    held = at()
    frames(30)
    assert at() == held, "a press stops it"
    page.mouse.up()
    # dragged and then held still before letting go: it stays where it is put
    released = _throw(page, scroll, -100, hold_ms=200)
    frames(30)
    assert at() == released, "held still, it is not thrown"


def test_under_reduced_motion_a_thrown_tape_stays_where_it_is_let_go(page, tape_url):
    make_tasks(tape_url, ("task A",))
    page.emulate_media(reduced_motion="reduce")
    open_tape(page, tape_url)
    scroll = page.get_by_test_id("tp-scroll")
    released = _throw(page, scroll, -240)
    page.wait_for_function(
        "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
    )
    assert scroll.evaluate("e => e.scrollLeft") == released


def test_a_line_is_edited_without_picking_it_first_and_the_focus_stays_in_it(page, tape_url):
    a, b = make_tasks(tape_url)
    mine(tape_url, a, "08:00", "08:30")
    mine(tape_url, a, "09:00", "09:30")
    open_tape(page, tape_url)
    expect(rows(page)).to_have_count(2)
    expect(row(page)).to_have_count(0)
    end = rows(page).nth(1).get_by_label("End", exact=True)
    end.fill("09:45")
    wait_until(
        page,
        lambda: times(tape_url, a) == [("08:00", "08:30"), ("09:00", "09:45")],
        "the end of the second line saved",
    )
    # its block is the picked one, on the tape and in the list
    expect(mine_blocks(page, a).nth(1)).to_have_attribute("aria-pressed", "true")
    expect(row(page).get_by_label("End", exact=True)).to_have_value("09:45")
    expect(rows(page).nth(1).get_by_test_id("tp-dur")).to_have_text("0:45")
    # the focus is still in the field, not on the tape: the next field is a Tab away
    expect(end).to_be_focused()
    # a chip of a line that is not the picked one shares its block
    rows(page).nth(0).get_by_role("group", name="Tasks").get_by_role(
        "button", name="task B"
    ).click()
    expect(mine_blocks(page, b)).to_have_count(1)
    expect(mine_blocks(page, b)).to_have_attribute("aria-label", re.compile("08:00 to 08:30"))
    # and its cross deletes it
    rows(page).nth(0).get_by_role("button", name="Delete", exact=True).click()
    expect(rows(page)).to_have_count(1)
    wait_until(page, lambda: times(tape_url, a) == [("09:00", "09:45")], "the first line deleted")


def test_a_day_field_offers_the_days_loaded_and_the_day_of_its_block_when_it_is_older(
    page, tape_url
):
    (a,) = make_tasks(tape_url, ("task A",), started="2026-10-01T00:00")
    mine(tape_url, a, "09:00", "10:00")
    open_tape(page, tape_url)
    mine_blocks(page, a).click()  # the day of a block is a field of its picked line
    day = row(page).get_by_label("Day", exact=True)
    texts = day.locator("option").all_inner_texts()
    assert texts[0] == "Tue 3 Nov" and texts[-1] == "Tue 17 Nov" and len(texts) == 15, texts
    start = page.get_by_label("Task start day")
    assert start.locator("option").all_inner_texts()[0] == "Thu 1 Oct"
    expect(start).to_have_value("2026-10-01")
    day.select_option("2026-11-06")
    expect(mine_blocks(page, a)).to_have_attribute("aria-label", re.compile("Fri 6 09:00 to 10:00"))
    wait_until(
        page,
        lambda: api(tape_url, "GET", "/api/freelance/blocks")[0]["date"] == "2026-11-06",
        "the day saved",
    )


def test_the_list_is_a_table_every_field_starts_where_the_one_above_it_does(page, tape_url):
    a, b, c = make_tasks(tape_url, ("task A", "task B", "task C"))
    mine(tape_url, a, "08:00", "08:05")
    mine(tape_url, a, "09:00", "09:30", also=[b, c])
    api(
        tape_url,
        "POST",
        f"/api/freelance/tasks/{a}/machine-spans",
        {"started_at": "2026-11-08T14:05", "ended_at": "2026-11-09T02:15"},
    )
    mine(tape_url, a, "12:00", "13:00")  # ahead of now: a plan
    open_tape(page, tape_url)
    expect(rows(page)).to_have_count(4)
    expect(rows(page).get_by_label("End day")).to_have_count(1)
    expect(rows(page).get_by_test_id("tp-plan")).to_have_count(1)
    cols = page.evaluate(
        """() => {
          const out = {};
          const put = (k, el) => { const b = el.getBoundingClientRect(); (out[k] = out[k] || []).push([Math.round(b.left), Math.round(b.width)]); };
          for (const r of document.querySelectorAll('[data-testid=tp-row]')) {
            for (const el of r.querySelectorAll('input[aria-label], select[aria-label], [data-testid=tp-dur]')) {
              const k = el.dataset.testid || el.getAttribute('aria-label');
              put(k === 'Label' ? 'Note' : k, el);
            }
            for (const el of r.querySelectorAll('button.tp-btn')) put(el.getAttribute('aria-label') || el.innerText.trim(), el);
            put('Kind', r.querySelector('.tp-kind'));
            const chip = r.querySelector('.tp-chip');
            if (chip) put('first chip', chip);
          }
          return out;
        }"""
    )
    assert len(cols["Start"]) == 4 and len(cols["Kind"]) == 4 and len(cols["Note"]) == 4, cols
    assert len(cols["Delete"]) == 4 and "Day" not in cols, cols
    assert len(cols["first chip"]) == 4 and len(cols["End day"]) == 1, cols  # a blank counts
    uneven = {k: v for k, v in cols.items() if len(set(map(tuple, v))) > 1}
    assert not uneven, uneven
    # and nothing went to a second line to get there
    tops = page.evaluate(
        """() => [...document.querySelectorAll('[data-testid=tp-row]')].map(r => new Set([...r.children].filter(e => e.offsetParent).map(e => Math.round(e.getBoundingClientRect().top + e.getBoundingClientRect().height / 2))).size)"""
    )
    assert tops == [1, 1, 1, 1], tops


def test_the_list_is_a_ledger_a_heading_per_day_and_a_spine_that_says_whose_and_how_real(
    page, tape_url
):
    a, b = make_tasks(tape_url)
    mine(tape_url, a, "09:00", "09:30", day="2026-11-09")
    mine(tape_url, a, "08:00", "08:30")
    machine(tape_url, a, "08:15", "09:15")
    mine(tape_url, a, "12:00", "13:00")  # ahead of now: a plan
    open_tape(page, tape_url)
    expect(page.get_by_test_id("tp-day")).to_have_text(["Mon 9 Nov", "Tue 10 Nov"])
    # each heading sits over the first line of its day
    where = page.evaluate(
        "() => [...document.querySelectorAll('.tp-list > li')].map(li => !!li.querySelector('.tp-day'))"
    )
    assert where == [True, True, False, False], where
    plates = page.evaluate(
        """() => [...document.querySelectorAll('.tp-plate')].map(p => { const s = getComputedStyle(p); return {
            width: s.borderLeftWidth, style: s.borderLeftStyle, colour: s.borderLeftColor, striped: s.borderImageSource !== 'none',
            dur: getComputedStyle(p.querySelector('.tp-dur')).color, bg: s.backgroundColor }; })"""
    )
    lane_colour = page.locator(".tp-lab .tp-ltr").first.evaluate(
        "e => getComputedStyle(e).backgroundColor"
    )
    assert [p["width"] for p in plates] == ["3px"] * 4, plates
    assert [p["colour"] for p in plates] == [lane_colour] * 4, plates  # the colour of its task
    assert [(p["style"], p["striped"]) for p in plates] == [
        ("solid", False),  # mine
        ("solid", False),
        ("solid", True),  # the machine's
        ("dashed", False),  # a plan
    ], plates
    assert plates[0]["dur"] == plates[1]["dur"] == plates[2]["dur"] != plates[3]["dur"], plates
    page_bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert all(p["bg"] not in (page_bg, "rgba(0, 0, 0, 0)") for p in plates), plates  # a plate
    # the kind is a word with a mark that turns it over, and the head is one line with one solid button
    kinds = page.get_by_test_id("tp-kind")
    expect(kinds).to_have_text(["You", "You", "Machine", "You"])
    assert kinds.locator("svg").count() == 4
    tops = page.evaluate(
        "() => new Set([...document.querySelector('.tp-head').children].filter(e => e.offsetParent).map(e => { const b = e.getBoundingClientRect(); return Math.round(b.top + b.height / 2); })).size"
    )
    assert tops == 1, tops
    assert page.locator(".tp-head").count() == 1
    solid = page.evaluate(
        """() => { const brass = getComputedStyle(document.querySelector('.tp-new')).backgroundColor;
          return [...document.querySelectorAll('.tp-panel button')].filter(b => getComputedStyle(b).backgroundColor === brass).map(b => b.innerText.trim()); }"""
    )
    assert solid == ["Submit"], solid
    # the kind turns over at a click and the line follows
    kinds.nth(1).click()
    expect(machine_blocks(page, a)).to_have_count(1)  # merged with the machine block it touched
    expect(msg(page)).to_contain_text("Merged with")


def test_a_save_that_ends_late_does_not_take_the_focus_from_where_the_user_has_gone(page, tape_url):
    (a,) = make_tasks(tape_url, ("task A",))
    mine(tape_url, a, "08:00", "08:30")
    mine(tape_url, a, "09:00", "09:30")
    open_tape(page, tape_url)
    first, second = mine_blocks(page, a).nth(0), mine_blocks(page, a).nth(1)
    held = []

    def hold(route):
        if route.request.method == "PUT" and not held:
            held.append(route)  # the save of the first block waits on the wire
        else:
            route.continue_()

    released, turned = [], []

    def note(route):
        turned.append(bool(released))  # was the save before it let go when the turn left?
        route.continue_()

    page.route("**/api/freelance/blocks/*", hold)
    page.route("**/api/freelance/blocks/*/to-machine", note)
    first.focus()
    page.keyboard.press("ArrowLeft")
    wait_until(page, lambda: held, "the save of the first block is on its way")
    # meanwhile the user goes to the second block and turns it into the machine's: the turn waits
    # for the save made before it, and the focus goes to the machine block once it is drawn
    second.focus()
    page.keyboard.press("m")
    page.wait_for_function(  # long enough for a turn that does not wait to reach the route
        "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
    )
    released.append(True)
    held[0].continue_()
    expect(machine_blocks(page, a)).to_have_count(1)
    expect(machine_blocks(page, a)).to_be_focused()
    assert turned == [True], turned
    wait_until(
        page, lambda: times(tape_url, a) == [("07:55", "08:25")], "the first block's move saved"
    )
    expect(mine_blocks(page, a)).to_have_attribute("aria-label", re.compile("07:55 to 08:25"))
    page.wait_for_function(
        "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
    )
    expect(machine_blocks(page, a)).to_be_focused()  # the focus is still where the user left it
