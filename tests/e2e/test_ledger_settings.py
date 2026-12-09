# ruff: noqa: E501
"""E2E: the History in Settings is a ledger (DESIGN.md).

Each day is engraved once over its rows; a row is a plate whose spine says who made the change:
solid for you in a browser, striped for the machine (the CLI), dashed for a change that was undone.
The time ends the row, and the times line up.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import httpx
import pytest

from .test_tasks_tape import NOW, serve

pytestmark = pytest.mark.e2e

MAIN = "Alpine.$data(document.querySelector('main'))"

# every plate of a list, as the page draws it
PLATES = """(sel) => [...document.querySelectorAll(sel + ' .led-plate')].map(p => {
  const s = getComputedStyle(p), r = p.getBoundingClientRect(), t = p.querySelector('.led-time').getBoundingClientRect();
  const k = p.querySelector('.led-kind').getBoundingClientRect(), w = p.querySelector('.led-what').getBoundingClientRect();
  return { text: p.innerText.replace(/\\s+/g, ' ').trim(), kind: p.querySelector('.led-kind').innerText.trim(),
    cls: p.className, style: s.borderLeftStyle, width: s.borderLeftWidth,
    image: s.borderImageSource, plate: s.backgroundColor, gap: s.marginBottom,
    right: r.right, timeRight: t.right, timeLeft: t.left, timeTop: t.top, kindTop: k.top, whatRight: w.right,
    overflow: p.scrollWidth - p.clientWidth };
})"""
SURFACE = "() => { const i = document.createElement('i'); i.style.background = 'var(--k-surface)'; document.body.append(i); const c = getComputedStyle(i).backgroundColor; i.remove(); return c; }"


def _ok(r: httpx.Response):
    assert r.status_code < 300, (r.request.method, r.request.url.path, r.status_code, r.text)
    return r.json() if r.content else None


@pytest.fixture(scope="module")
def history_url():
    """A Kronos with two changes from a browser (one of them undone, so there is an undo too) and
    one from the CLI."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as db_file:
        db_path = db_file.name
    try:
        with serve(NOW, db_path) as url, httpx.Client(base_url=url, timeout=30) as me:
            for name, start in (("Short day", "09:00"), ("Long day", "08:00")):
                _ok(
                    me.post(
                        "/api/templates",
                        json={"name": name, "start_time": start, "end_time": "13:00"},
                    )
                )
            last = _ok(me.get("/api/history?limit=1"))[0]["id"]
            _ok(me.post(f"/api/history/{last}/undo"))
            with httpx.Client(
                base_url=url, timeout=30, headers={"User-Agent": "kronos-cli"}
            ) as cli:
                _ok(
                    cli.post(
                        "/api/entries",
                        json={
                            "date": "2026-11-02",
                            "day_type": "work",
                            "start_time": "09:00",
                            "end_time": "17:00",
                        },
                    )
                )
            yield url
    finally:
        Path(db_path).unlink(missing_ok=True)


def _settings(page, url: str, width: int):
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto(f"{url}/#settings")
    page.wait_for_selector(".settings-content", state="attached", timeout=10000)
    page.evaluate(f"() => {MAIN}.setSettingsGroup('general')")
    page.wait_for_selector("[data-testid=history] .led-plate", timeout=10000)


def _by(rows: list[dict], text: str) -> dict:
    hits = [r for r in rows if text in r["text"]]
    assert len(hits) == 1, (text, [r["text"] for r in rows])
    return hits[0]


@pytest.mark.parametrize("width", [1280, 375])
def test_the_history_is_a_ledger(page, history_url, width):
    _settings(page, history_url, width)
    days = page.locator("[data-testid=history] .led-day")
    assert days.count() == 1  # everything happened today: one engraved heading, not one per row
    rows = page.evaluate(PLATES, "[data-testid=history]")
    assert len(rows) == 4
    surface = page.evaluate(SURFACE)
    for r in rows:
        assert r["width"] == "3px" and r["gap"] == "3px" and r["plate"] == surface, r
        assert r["overflow"] <= 0, r  # nothing sticks out of its plate
        assert r["timeRight"] <= r["right"] + 0.5
        assert days.first.inner_text().strip() not in r["text"]  # the day is not repeated
    assert (
        max(r["timeRight"] for r in rows) - min(r["timeRight"] for r in rows) < 1
    )  # the times line up
    cli = _by(rows, "Logged a day")
    assert "is-machine" in cli["cls"] and "repeating-linear-gradient" in cli["image"], cli
    assert cli["kind"] == "CLI"
    mine = _by(rows, "template Short day")
    assert (
        "is-machine" not in mine["cls"] and mine["image"] == "none" and mine["style"] == "solid"
    ), mine
    assert mine["kind"] == "you"
    undone = [r for r in rows if "undone by" in r["text"]]
    assert len(undone) == 1 and undone[0]["style"] == "dashed", undone
    if width >= 641:  # the time ends the line, after what it says
        for r in rows:
            assert r["timeLeft"] >= r["whatRight"] - 0.5, r
    else:  # on a phone the time sits on the first line, with who did it
        for r in rows:
            assert abs(r["timeTop"] - r["kindTop"]) < 6, r
    page.locator("#settings-history").screenshot(
        path=str(Path(__file__).parents[2] / ".artifacts" / f"ledger-history-{width}.png")
    )


def test_no_sign_in_lists_in_settings(page, history_url):
    """The sign-in was withdrawn: no Security or Access log card, even asked for by name."""
    _settings(page, history_url, 1280)
    sections = page.locator(".settings-group.open .settings-group-sections a").all_inner_texts()
    assert sections == ["Country", "History", "Data"]
    assert (
        page.locator("#settings-security, #settings-access, [data-testid=access-log]").count() == 0
    )
