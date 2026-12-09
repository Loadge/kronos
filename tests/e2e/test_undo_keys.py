"""E2E: Ctrl+Z walks back through the changes made from this tab, newest first.

An undo is itself a change, but it is not one of "my changes": the next Ctrl+Z goes on to the
change before, instead of redoing the one just undone.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect

from .conftest import wait_until
from .test_tasks_tape import NOW, serve

pytestmark = pytest.mark.e2e

MAIN = "Alpine.$data(document.querySelector('main'))"
# the answer of an undo is read slowly: a key pressed meanwhile meets the page half-way
SLOW_UNDO = """(() => { const f = window.fetch.bind(window);
  window.fetch = (u, o) => f(u, o).then(r => {
    if (!/\\/api\\/history\\/\\d+\\/undo/.test(String(u))) return r;
    const json = r.json.bind(r);
    r.json = () => new Promise(done => setTimeout(done, 1500)).then(json);
    return r;
  }); })();"""


@pytest.fixture
def fresh_url():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as db_file:
        db_path = db_file.name
    try:
        with serve(NOW, db_path) as url:
            yield url
    finally:
        Path(db_path).unlink(missing_ok=True)


def _templates(url: str) -> list[str]:
    return sorted(t["name"] for t in httpx.get(url + "/api/templates", timeout=30).json())


def test_ctrl_z_goes_back_one_change_at_a_time(page, fresh_url):
    page.add_init_script(SLOW_UNDO)
    page.goto(fresh_url + "/#dashboard")
    page.wait_for_selector("main .page-head", timeout=10000)
    for name, start in (("First", "08:00"), ("Second", "09:00")):
        page.evaluate(
            f"([n, s]) => {MAIN}.api('POST', '/api/templates',"
            " { name: n, start_time: s, end_time: '13:00' })",
            [name, start],
        )
    assert _templates(fresh_url) == ["First", "Second"]
    page.locator("body").click(position={"x": 5, "y": 5})  # outside any field

    page.keyboard.press("Control+z")
    wait_until(page, lambda: _templates(fresh_url) == ["First"], lambda: _templates(fresh_url))
    page.keyboard.press("Control+z")
    wait_until(page, lambda: _templates(fresh_url) == [], lambda: _templates(fresh_url))
    page.keyboard.press("Control+z")  # nothing left from this tab: nothing comes back
    page.wait_for_function(
        "() => document.body.innerText.includes('Nothing to undo from this tab')", timeout=5000
    )
    assert _templates(fresh_url) == []


DAY = {"date": "2026-11-02", "day_type": "work", "start_time": "09:00", "end_time": "17:00"}


def _end(url: str) -> str | None:
    days = httpx.get(url + "/api/entries", timeout=30).json()
    return days[0]["end_time"][:5] if days else None


def test_an_undo_refused_names_the_later_change_and_offers_to_undo_it_first(page, fresh_url):
    """Change #1 logs a day, #2 changes its end: undoing #1 first is refused, and the page says
    why, with a button that undoes #2; after it, #1 goes."""
    with httpx.Client(base_url=fresh_url, timeout=30) as c:
        assert c.post("/api/entries", json=DAY).status_code == 201
        r = c.put(f"/api/entries/{DAY['date']}", json={**DAY, "end_time": "18:00"})
        assert r.status_code == 200, r.text
    page.goto(fresh_url + "/#settings")
    page.wait_for_selector(".settings-content", state="attached", timeout=10000)
    page.evaluate("() => Alpine.$data(document.querySelector('main')).setSettingsGroup('general')")
    first = page.locator("[data-testid=history] .led-plate", has_text="#1 ·")
    first.get_by_role("button", name="Undo").click()
    box = page.get_by_test_id("undo-conflict")
    expect(box).to_contain_text("Change #1 cannot be undone")
    expect(box.locator("li")).to_have_count(1)  # the reason, not an empty list
    box.get_by_role("button", name=re.compile(r"^Undo #2 first")).click()
    wait_until(page, lambda: _end(fresh_url) == "17:00", lambda: _end(fresh_url))
    first.get_by_role("button", name="Undo").click()
    wait_until(page, lambda: _end(fresh_url) is None, lambda: _end(fresh_url))
