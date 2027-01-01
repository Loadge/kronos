"""Playwright E2E fixtures.

A session-scoped live server is started once for the entire E2E suite.
It uses a temporary SQLite file (not :memory:, because uvicorn runs in a
subprocess) so each test module starts against a real, isolated database.

Usage
-----
Run the suite explicitly (excluded from the default `make test` run):

    pytest tests/e2e -v --headed          # visible browser
    pytest tests/e2e -v                   # headless (CI-friendly)

Prerequisites
-------------
    pip install pytest-playwright
    playwright install chromium            # first time only
"""

from __future__ import annotations

import contextlib
import datetime
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Browser
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from pytest_playwright_visual_snapshot.plugin import SnapshotPaths

from tests.shares import my_share

# The address of each tab id: the page where days are logged is #days (id "log"), the weekly one
# is #weeks (id "days"), the year charts are #year (id "analytics"). Tests looping over ids use it.
HASH_OF = {"log": "days", "days": "weeks", "analytics": "year"}

# Weeks opens only the current week's rows. A test with fixed dates opens them all, so it does not
# depend on which week the suite runs in.
OPEN_ALL_WEEKS = (
    "async () => { const d = Alpine.$data(document.querySelector('main'));"
    " for (let i = 0; i < 50 && !d.entries.length; i++) await new Promise(r => setTimeout(r, 100));"
    " d.daysWeeksSetAll(true); }"
)

# ── waiting ───────────────────────────────────────────────────────────────────
#
# A test waits for a state, never for a fixed time. What can be seen in the page is waited for with
# `expect(...)` or `page.wait_for_function`; these helpers cover the rest. The few fixed times the
# suite does need live here, one marked line each: the tick of a poll, the pace and the hold of a
# gesture, and the time given to something that must NOT happen.

# Ornaments of the app that loop for ever by design: the gear of an open Settings button and the
# bolt of an empty Freelance page. Nothing is measured on them.
ORNAMENTS = ".settings-btn .gear, .fl-empty-bolt"

_MOVING = """([root, ornaments]) => {
  const el = document.querySelector(root);
  if (!el) return ['no ' + root + ' in the page'];
  if (document.fonts.status !== 'loaded') return ['fonts are still loading'];
  return el.getAnimations({ subtree: true })
    .filter(a => a.playState === 'running' || a.pending)
    .filter(a => !(a.effect && a.effect.target && a.effect.target.closest
                   && a.effect.target.closest(ornaments)))
    .map(a => {
      const t = a.effect && a.effect.target;
      const cls = t && t.getAttribute && t.getAttribute('class');
      const dots = cls ? '.' + cls.trim().split(/\\s+/).join('.') : '';
      const who = t ? t.tagName.toLowerCase() + dots : '?';
      return (a.animationName || a.transitionProperty || 'animation') + ' on ' + who;
    });
}"""


def wait_until(page, predicate, what, timeout: float = 8.0):
    """Wait until `predicate()` is truthy and return what it gave. For a state that lives on the
    test's side (a list a route handler fills, what the API answers); a state of the page is waited
    for with `expect` or `page.wait_for_function` instead. Raises with `what` when it never comes
    (a text, or a function that gives it, to say what there was at the end).
    The tick is a Playwright call because route handlers and page events only run inside one."""
    deadline = time.monotonic() + timeout
    while True:
        got = predicate()
        if got:
            return got
        if time.monotonic() >= deadline:
            said = what() if callable(what) else what
            raise AssertionError(f"still not so after {timeout:g}s: {said}")
        page.wait_for_timeout(50)  # espera-fija: the tick of a poll that waits for a state


def pick_day_type(page, kind: str) -> None:
    """Press a kind of day ("vacation") in the form of Days."""
    picks = page.get_by_role("radiogroup", name="Day type")
    picks.locator(f".pick.{kind}").click()
    picks.get_by_role("radio", name=kind.capitalize(), checked=True).wait_for(timeout=5000)


def day_type(page) -> str:
    """The kind of day that is picked in the form of Days."""
    return page.locator("input[name=day_type]:checked").input_value()


def settled(page, root: str = "body", timeout: float = 15.0) -> None:
    """Wait until what is under `root` has stopped moving: the fonts are in, no animation or
    transition is running on it, and two frames have been drawn since. Raises naming what still
    moves; an animation that never ends is a failure, not something to wait out. The limit is long
    because on a busy runner the page starts late, and costs nothing when it does settle."""
    deadline = time.monotonic() + timeout
    arg = [root, ORNAMENTS]
    while True:
        try:
            left = max(1, int((deadline - time.monotonic()) * 1000))
            page.wait_for_function(f"a => ({_MOVING})(a).length === 0", arg=arg, timeout=left)
        except PlaywrightTimeoutError:
            moving = page.evaluate(_MOVING, arg)
            raise AssertionError(
                f"{root} never settled in {timeout:g}s: {', '.join(moving) or 'it moved again'}"
            ) from None
        page.evaluate(
            "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        )
        # an animation that started during those two frames is not settled yet
        if not page.evaluate(_MOVING, arg):
            return
        if time.monotonic() >= deadline:
            moving = page.evaluate(_MOVING, arg)
            raise AssertionError(f"{root} never settled in {timeout:g}s: {', '.join(moving)}")


def steady(page, expression: str, what: str, frames: int = 10, timeout: float = 15.0) -> None:
    """Wait until a value of the page (a JS expression: `window.scrollY`) is the same for
    `frames` frames in a row: a smooth scroll has arrived, a ring has stopped turning. Raises
    with `what` when it never stops changing."""
    page.evaluate("() => { window.__steady = { was: undefined, frames: 0 }; }")
    try:
        page.wait_for_function(
            "(frames) => { const now = JSON.stringify(" + expression + "), s = window.__steady;"
            " if (now !== s.was) { s.was = now; s.frames = 1; return false; }"
            " return ++s.frames >= frames; }",
            arg=frames,
            polling="raf",
            timeout=timeout * 1000,
        )
    except PlaywrightTimeoutError:
        raise AssertionError(f"{what} never stopped changing in {timeout:g}s") from None


def day_opened(page, iso: str, act) -> None:
    """Do `act` (a click on a day of the Days calendar, a call to `openDayInLog`) and wait for what
    the page does with that day: it asks the server for the entry, and opens it for editing when
    there is one. A free day stays a new entry: its answer (a 404) is all there is to wait for."""
    with page.expect_response(
        lambda r: r.request.method == "GET" and r.url.endswith(f"/api/entries/{iso}"),
        timeout=5000,
    ) as probe:
        act()
    if probe.value.status == 200:
        page.wait_for_function(
            "iso => Alpine.$data(document.querySelector('main')).editingDate === iso",
            arg=iso,
            timeout=5000,
        )


def pace(page, ms: float) -> None:
    """The time between two moves of a finger or a wheel: a gesture is not instantaneous."""
    page.wait_for_timeout(ms)  # espera-fija: the pace of a gesture is what the page reads


def hold(page, ms: float) -> None:
    """A finger or a pointer kept down, or still, for `ms`: the duration is what is under test."""
    page.wait_for_timeout(ms)  # espera-fija: the length of a hold is the behaviour under test


def stays(page, ms: float, why: str) -> None:
    """Give the page `ms` to do what it must NOT do; the caller asserts right after that it did
    not. Only for a negative: something that does happen is waited for by its own state."""
    assert why, "say what must not happen"
    page.wait_for_timeout(ms)  # espera-fija: what must not happen can only be given time


# ── helpers ───────────────────────────────────────────────────────────────────

BACKEND_DIR = Path(__file__).parent.parent.parent / "backend"
DEMO_NOW = "2026-11-04T10:12:00+01:00"  # the day docs/demo/seed_demo.py was made for
# The day of the shared server, of every browser and of the tests that talk about "today": a
# Wednesday of December, so there are past days of the year to seed and room for plans after it.
# With the real clock a hundred tests went red every January, when the year has no past yet
# (pipeline 926, 2027-01-01). tests/unit/test_suite_clock.py keeps `date.today()` out of the suite.
SUITE_NOW = "2026-12-16T10:12:00+01:00"


def suite_today() -> datetime.date:
    """Today, for a test of this suite."""
    return datetime.datetime.fromisoformat(SUITE_NOW).date()


# It ticks, unlike the server's: a page that never saw time pass would not end its own waits. A test
# that needs another day sets it with `page.clock`, which is put in later and wins.
BROWSER_CLOCK = """(() => {
  const Real = Date, off = Real.parse('NOW') - Real.now();
  window.Date = class extends Real {
    constructor(...a) { if (a.length) super(...a); else super(Real.now() + off); }
    static now() { return Real.now() + off; }
  };
})()""".replace("NOW", SUITE_NOW)

# A mid-year Wednesday: drafts a week or two ahead still fall in this year.
PLAN_NOW = "2026-06-10T10:00:00+02:00"


# httpx gives a server 5 seconds; a runner with eight workers has taken longer than that to answer a
# fixture. A slow answer is not a failed test, so the clients of this suite wait longer.
_client_init = httpx.Client.__init__


def _patient_client(self, *args, **kwargs):
    kwargs.setdefault("timeout", 30)
    _client_init(self, *args, **kwargs)


httpx.Client.__init__ = _patient_client


def _find_free_port() -> int:
    """Return a free TCP port (best-effort)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_server(port: int, timeout: float = 60.0) -> None:  # a loaded machine starts slowly
    """Block until the server is accepting connections or raise TimeoutError."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.2)
    raise TimeoutError(f"Server on port {port} did not start within {timeout}s")


# ── the snapshot plugin under xdist ───────────────────────────────────────────


def pytest_configure(config):
    """Empty the picture diffs once, before the workers start."""
    if not hasattr(config, "workerinput"):
        shutil.rmtree(config.getini("playwright_visual_snapshot_failures_path"), ignore_errors=True)


def pytest_collection_modifyitems(config, items):
    """Keep the share of this job when the pipeline splits the suite (`parallel: N`)."""
    items[:], left = my_share(items, os.environ)
    if left:
        config.hook.pytest_deselected(items=left)


def _leftovers() -> list[Path]:
    """What Playwright's driver keeps of the traces of this worker: frames and events."""
    folders = Path(tempfile.gettempdir()).glob("playwright-artifacts-*")
    return [f for d in folders for f in d.rglob("*") if f.is_file()]


@pytest.fixture(scope="session", autouse=True)
def _own_tmp():
    """A temporary folder of this worker's own, so its leftovers are told from its neighbours'."""
    before, held = tempfile.tempdir, {k: os.environ.get(k) for k in ("TMPDIR", "TEMP", "TMP")}
    with tempfile.TemporaryDirectory(prefix="kronos-e2e-", ignore_cleanup_errors=True) as own:
        tempfile.tempdir = own
        os.environ.update(dict.fromkeys(held, own))
        yield
        tempfile.tempdir = before
        for name, value in held.items():
            os.environ.pop(name, None) if value is None else os.environ.update({name: value})


@pytest.fixture(autouse=True)
def _no_old_traces(_own_tmp):
    """With `--tracing` the driver keeps every frame of every test until the browser closes: 2 GB in
    a run, and /tmp is in memory on the runner. A test that failed has its zip by now."""
    yield
    for f in _leftovers():
        with contextlib.suppress(OSError):  # one still being written goes after the next test
            f.unlink()


@pytest.fixture(scope="session", autouse=True)
def cleanup_snapshot_failures(pytestconfig):
    """Replaces the plugin's fixture, which empties the folder in every worker: one worker
    deleting it while another creates it fills a run with FileExistsError, and could wipe the
    diffs of a test that has already failed. It only sets the paths here."""
    SnapshotPaths.snapshots_path = Path(pytestconfig.getini("playwright_visual_snapshots_path"))
    SnapshotPaths.failures_path = Path(
        pytestconfig.getini("playwright_visual_snapshot_failures_path")
    )
    SnapshotPaths.failures_path.mkdir(parents=True, exist_ok=True)


# ── the logo's callout ────────────────────────────────────────────────────────

# "New: press the logo to spin through your year" shows once per browser, 1.2 s after a first load.
# Every context of the suite has seen it already, so no test, picture or aria snapshot meets it
# unless it asks: the callout tests remove the key themselves (tests/e2e/test_v51_notes.py).
DIAL_HINT_SEEN = (
    "try { localStorage.setItem('k-dial-hint', '1'); "
    "if (!localStorage.getItem('k-locale-hint-test')) localStorage.setItem('k-locale-hint', '1'); "
    "} catch (e) {}"
)


@pytest.fixture(scope="session", autouse=True)
def _dial_hint_seen():
    """An init script on every context the suite makes, whoever makes it (the `context` fixture or a
    `browser.new_context(...)` in a test): the key is in place before the page's own script runs."""
    new_context = Browser.new_context

    def with_the_key(self, *args, **kwargs):
        context = new_context(self, *args, **kwargs)
        context.add_init_script(DIAL_HINT_SEEN)
        context.add_init_script(BROWSER_CLOCK)
        return context

    Browser.new_context = with_the_key
    try:
        yield
    finally:
        Browser.new_context = new_context


# ── server fixture ────────────────────────────────────────────────────────────


@pytest.fixture(scope="session")
def live_server():
    """The server of the suite, on the suite's day."""
    with _session_server({"KRONOS_NOW": SUITE_NOW}) as url:
        yield url


@pytest.fixture(scope="session")
def real_clock_server():
    """One on the real day, for the tests of the command line: `bin/kronos.py` asks its own machine
    what day it is. A module takes it by naming it `base_url`."""
    with _session_server({}) as url:
        yield url


@contextlib.contextmanager
def _session_server(extra: dict):
    """Start a real uvicorn process for the full E2E session.

    Yields the base URL (e.g. ``http://127.0.0.1:54321``).
    The server is terminated when the session ends. Each test session picks a
    free port so multiple e2e runs (e.g. parallel local + CI, or two agents
    working on different test files) can run at once without colliding.
    """
    port = _find_free_port()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as db_file:
        db_path = db_file.name

    db_url = f"sqlite:///{db_path}"

    env = {
        **os.environ,
        "DATABASE_URL": db_url,
        "PYTHONPATH": str(BACKEND_DIR),
        # never the ECB from a test: GET /api/fx answers "unavailable"
        "KRONOS_FX_URL": "",
        **extra,
    }

    # Run alembic migrations against the temp DB before starting the server
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR.parent),  # project root where alembic.ini lives
        env=env,
        check=True,
        capture_output=True,
    )

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
        ],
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


@pytest.fixture(scope="session")
def base_url(live_server):
    """Alias for live_server — matches the name Playwright's browser fixture expects."""
    return live_server


@pytest.fixture(scope="session")
def demo_url():
    """A Kronos of its own for the tests that need the same page every day: the demo data, with
    "now" frozen on the server (a test freezes the browser's clock with `DEMO_NOW` too)."""
    port = _find_free_port()
    repo_root = BACKEND_DIR.parent
    with tempfile.TemporaryDirectory() as data_dir:
        env = {
            **os.environ,
            "KRONOS_DATA_DIR": data_dir,
            "KRONOS_NOW": DEMO_NOW,
            "KRONOS_FX_URL": "",
            "PYTHONPATH": str(BACKEND_DIR),
            "TZ": "Europe/Madrid",
        }
        env.pop("DATABASE_URL", None)
        run = {"cwd": str(repo_root), "env": env, "check": True, "capture_output": True}
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], **run)
        subprocess.run([sys.executable, "docs/demo/seed_demo.py"], **run)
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


@pytest.fixture(scope="session")
def plan_url():
    """An empty Kronos with "now" frozen on the server at PLAN_NOW, for the tests whose dates
    must stay inside one year whatever the calendar says (the browser's clock is frozen by the
    test). With the real clock, drafts a week ahead fall in January from late December."""
    port = _find_free_port()
    with tempfile.TemporaryDirectory() as data_dir:
        env = {
            **os.environ,
            "KRONOS_DATA_DIR": data_dir,
            "KRONOS_NOW": PLAN_NOW,
            "KRONOS_FX_URL": "",
            "PYTHONPATH": str(BACKEND_DIR),
            "TZ": "Europe/Madrid",
        }
        env.pop("DATABASE_URL", None)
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


# ── the number format of a server, for the length of a test ───────────────────────────────────


def _number_format(url: str, tag: str):
    httpx.put(f"{url}/api/config", json={"number_format": tag}).raise_for_status()
    try:
        yield
    finally:
        httpx.put(f"{url}/api/config", json={"number_format": "en-US"}).raise_for_status()


@pytest.fixture
def es_numbers(base_url):
    """The shared server writes numbers the Spanish way (1.234,56) until the test ends. The
    Calculator's Spanish decimals are tested under it."""
    yield from _number_format(base_url, "es-ES")


@pytest.fixture
def es_numbers_demo(demo_url):
    """The same for the demo server."""
    yield from _number_format(demo_url, "es-ES")


# ── Playwright page fixtures ───────────────────────────────────────────────────


@pytest.fixture(scope="session")
def browser_context_args():
    """Default browser context options shared across all E2E tests."""
    return {
        "viewport": {"width": 1280, "height": 800},
        "locale": "en-GB",
    }
