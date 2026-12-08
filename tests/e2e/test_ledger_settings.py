# ruff: noqa: E501
"""E2E: the History and the Access log are ledgers (DESIGN.md), with the sign-in on.

Each day is engraved once over its rows; a row is a plate whose spine says who did it: solid for a
person in a browser, striped for the machine (a CLI token). In the History an undone change has a
dashed spine; in the Access log the spine's colour says how it went (in, refused, out). The time
ends the row. The server runs with ``KRONOS_AUTH=on`` and is enrolled over HTTP, as a person would.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx
import pytest
from app.services import auth

from .conftest import BACKEND_DIR, _find_free_port, _wait_for_server

pytestmark = pytest.mark.e2e

MAIN = "Alpine.$data(document.querySelector('main'))"
USER, PASSWORD, SETUP_CODE = "ana", "a long enough password", "LEDGER-SETUP-CODE-0001"

# every plate of a list, as the page draws it
PLATES = """(sel) => [...document.querySelectorAll(sel + ' .led-plate')].map(p => {
  const s = getComputedStyle(p), r = p.getBoundingClientRect(), t = p.querySelector('.led-time').getBoundingClientRect();
  const k = p.querySelector('.led-kind').getBoundingClientRect(), w = p.querySelector('.led-what').getBoundingClientRect();
  return { text: p.innerText.replace(/\\s+/g, ' ').trim(), kind: p.querySelector('.led-kind').innerText.trim(),
    cls: p.className, style: s.borderLeftStyle, width: s.borderLeftWidth, colour: s.borderLeftColor,
    image: s.borderImageSource, plate: s.backgroundColor, gap: s.marginBottom,
    right: r.right, timeRight: t.right, timeLeft: t.left, timeTop: t.top, kindTop: k.top, whatRight: w.right,
    overflow: p.scrollWidth - p.clientWidth };
})"""
TOKEN = "(name) => { const i = document.createElement('i'); i.style.color = `var(${name})`; document.body.append(i); const c = getComputedStyle(i).color; i.remove(); return c; }"
SURFACE = "() => { const i = document.createElement('i'); i.style.background = 'var(--k-surface)'; document.body.append(i); const c = getComputedStyle(i).backgroundColor; i.remove(); return c; }"


@contextlib.contextmanager
def _serve(tmp: Path):
    port = _find_free_port()
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{tmp / 'kronos.db'}",
        "PYTHONPATH": str(BACKEND_DIR),
        "TZ": "Europe/Madrid",
        "KRONOS_FX_URL": "",
        "KRONOS_CRYPTO_URL": "",
        "KRONOS_AUTH": "on",
        "KRONOS_SETUP_CODE": SETUP_CODE,
        "KRONOS_COOKIE_SECURE": "false",
        "KRONOS_SECRET_KEY_FILE": str(tmp / "kronos.key"),
    }
    env.pop("KRONOS_SECRET_KEY", None)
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


def _ok(r: httpx.Response):
    assert r.status_code < 300, (r.request.method, r.request.url.path, r.status_code, r.text)
    return r.json() if r.content else None


def _write(c: httpx.Client, method: str, path: str, body=None):
    return _ok(
        c.request(
            method, path, json=body, headers={"X-CSRF-Token": c.cookies.get("kronos_csrf") or ""}
        )
    )


@pytest.fixture(scope="module")
def signed_in():
    """An enrolled Kronos with: a change from the browser, one undone, one from the CLI token
    "laptop", and a failed sign-in under a name that does not exist."""
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp,
        _serve(Path(tmp)) as url,
        httpx.Client(base_url=url, timeout=30) as me,
    ):
        body = {"setup_code": SETUP_CODE, "username": USER, "password": PASSWORD}
        secret = _write(me, "POST", "/api/auth/setup/begin", body)["secret"]
        done = _write(
            me,
            "POST",
            "/api/auth/setup/complete",
            {**body, "secret": secret, "code": auth.totp_code(secret, auth.totp_step())},
        )
        _write(
            me,
            "POST",
            "/api/auth/confirm",
            {"password": PASSWORD, "recovery_code": done["recovery_codes"][0]},
        )
        token = _write(me, "POST", "/api/auth/tokens", {"name": "laptop", "scope": "read_write"})[
            "token"
        ]
        _write(
            me,
            "POST",
            "/api/templates",
            {"name": "Short day", "start_time": "09:00", "end_time": "13:00"},
        )
        _write(
            me,
            "POST",
            "/api/templates",
            {"name": "Long day", "start_time": "08:00", "end_time": "18:00"},
        )
        last = _ok(me.get("/api/history?limit=1"))[0]["id"]
        _write(me, "POST", f"/api/history/{last}/undo")
        with httpx.Client(
            base_url=url, timeout=30, headers={"Authorization": f"Bearer {token}"}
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
        with httpx.Client(base_url=url, timeout=30) as stranger:
            r = stranger.post("/api/auth/login", json={"username": "admin", "password": "guess"})
            assert r.status_code == 401, r.text
        cookies = [{"name": c.name, "value": c.value, "url": url} for c in me.cookies.jar]
        yield url, cookies


def _settings(page, url: str, cookies: list, width: int):
    page.context.add_cookies(cookies)
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto(f"{url}/#settings")
    page.wait_for_selector(".settings-content", state="attached", timeout=10000)
    page.evaluate(f"() => {MAIN}.setSettingsGroup('general')")
    page.wait_for_selector("[data-testid=history] .led-plate", timeout=10000)
    page.wait_for_selector("[data-testid=access-log] .led-plate", timeout=10000)


def _by(rows: list[dict], text: str) -> dict:
    hits = [r for r in rows if text in r["text"]]
    assert len(hits) == 1, (text, [r["text"] for r in rows])
    return hits[0]


@pytest.mark.parametrize("width", [1280, 375])
def test_the_history_is_a_ledger(page, signed_in, width):
    url, cookies = signed_in
    _settings(page, url, cookies, width)
    days = page.locator("[data-testid=history] .led-day")
    assert days.count() == 1  # everything happened today: one engraved heading, not one per row
    rows = page.evaluate(PLATES, "[data-testid=history]")
    assert len(rows) >= 4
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
    assert cli["kind"] == "laptop"
    mine = _by(rows, "template Short day")
    assert (
        "is-machine" not in mine["cls"] and mine["image"] == "none" and mine["style"] == "solid"
    ), mine
    assert mine["kind"] == USER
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


@pytest.mark.parametrize("width", [1280, 375])
def test_the_access_log_is_a_ledger(page, signed_in, width):
    url, cookies = signed_in
    _settings(page, url, cookies, width)
    assert page.locator("[data-testid=access-log] table").count() == 0
    assert page.locator("[data-testid=access-log] .led-day").count() == 1
    rows = page.evaluate(PLATES, "[data-testid=access-log]")
    surplus, deficit = page.evaluate(TOKEN, "--k-surplus"), page.evaluate(TOKEN, "--k-deficit")
    surface = page.evaluate(SURFACE)
    for r in rows:
        assert r["width"] == "3px" and r["gap"] == "3px" and r["plate"] == surface, r
        assert r["overflow"] <= 0, r
    refused = _by(rows, "Failed sign-in")
    assert "is-refused" in refused["cls"] and refused["colour"] == deficit, refused
    assert refused["kind"] == "admin"
    came_in = _by(rows, "Enrolled")
    assert (
        "is-in" in came_in["cls"] and came_in["colour"] == surplus and came_in["style"] == "solid"
    ), came_in
    token = _by(rows, "CLI token used")
    assert "is-machine" in token["cls"] and "repeating-linear-gradient" in token["image"], token
    assert token["kind"] == "laptop"
    page.locator("#settings-access").screenshot(
        path=str(Path(__file__).parents[2] / ".artifacts" / f"ledger-access-{width}.png")
    )
