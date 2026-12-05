"""E2E: shared time through bin/kronos.py, on a real server.

One stretch of my time on two tasks at once: written over what is there (`span add --share`),
lived as it happens (`here --also`, `leave NAME`) and regrouped afterwards (`adopt --also`,
`adopt --off NAME`). The CLI is a subprocess, as an agent runs it. Every moment is on a fixed day
of the week of Monday 2026-11-23, long past, so the figures do not depend on when the suite runs.
The minutes are counted by hand on a clock face.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.e2e

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI = [sys.executable, "bin/kronos.py"]
SOURCE = "CLI Shared Co"
MON = "2026-11-23"
TUE = "2026-11-24"


def _wipe(base_url: str) -> None:
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        c.delete("/api/freelance/client-timer")
        for project in c.get("/api/freelance/projects").json():
            if project["source_name"] == SOURCE:
                c.delete(f"/api/freelance/projects/{project['id']}")
        for source in c.get("/api/freelance/sources").json():
            if source["name"] == SOURCE:
                c.delete(f"/api/freelance/sources/{source['id']}")


@pytest.fixture(autouse=True)
def _clean(base_url):
    _wipe(base_url)
    r = httpx.post(
        f"{base_url}/api/freelance/sources",
        json={"name": SOURCE, "hourly_rate": 60, "currency": "EUR"},
    )
    assert r.status_code == 201, r.text
    yield
    _wipe(base_url)


@pytest.fixture
def run(base_url, tmp_path):
    def _run(*argv: str, check: bool = True):
        env = {k: v for k, v in os.environ.items() if not k.startswith("KRONOS_")}
        env.update(
            {
                "KRONOS_LOCAL_URL": base_url,
                "KRONOS_INT_URL": base_url,
                "KRONOS_PROD_URL": base_url,
                "KRONOS_BACKUP_DIR": str(tmp_path / "backups"),
                "PYTHONIOENCODING": "utf-8",
            }
        )
        result = subprocess.run(
            [*CLI, *argv],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        if check:
            assert result.returncode == 0, (
                f"exit {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )
        return result

    return _run


@pytest.fixture
def desk(run):
    run("project", "new", "CLI Reviews", "--source", SOURCE, "--from", "2024-01-01")
    for name in ("cli task A", "cli task B", "cli task C"):
        run("task", "new", name, "--project", "CLI Reviews", "--from", "2024-01-01T00:00")


def _spans(base_url: str, first: str = MON, last: str = TUE) -> list[dict]:
    r = httpx.get(f"{base_url}/api/freelance/spans", params={"from": first, "to": last})
    assert r.status_code == 200, r.text
    return r.json()


def _day(base_url: str, day: str = MON) -> list[tuple[str, str, str]]:
    """(start, end, "task A + task B") of the blocks of a day, as the server holds them."""
    rows = [s for s in _spans(base_url, day, day) if s["kind"] == "me"]
    return [
        (
            s["start"][11:16],
            s["end"][11:16],
            " + ".join([s["task_name"] or ""] + [a["task_name"] for a in s["also"]]).strip(),
        )
        for s in rows
    ]


def _task(run, name: str) -> dict:
    return json.loads(run("--json", "task", "show", name).stdout)["task"]


class TestWritingOverWhatIsThere:
    def test_a_shared_span_cuts_shares_and_fills_by_hand(self, run, desk, base_url):
        """A has 10:00-11:00 (60). B shares 10:30-11:30 (60). The day becomes 10:00-10:30 A (30),
        10:30-11:00 A + B (30), 11:00-11:30 B (30). My clock is 90, A mine 60, B mine 60."""
        run("task", "span", "add", "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        out = run(
            "task", "span", "add", "cli task B",
            "--from", f"{MON}T10:30", "--to", f"{MON}T11:30", "--share",
        ).stdout  # fmt: skip
        assert re.search(
            r"shared    b\d+ · cli task B · 2026-11-23 10:30-11:00 · 0:30 · with cli task A", out
        )
        assert re.search(r"cut       b\d+ · 10:00-10:30 stays as b\d+", out)
        assert re.search(r"added     b\d+ · cli task B · 2026-11-23 11:00-11:30 · 0:30", out)
        assert _day(base_url) == [
            ("10:00", "10:30", "cli task A"),
            ("10:30", "11:00", "cli task A + cli task B"),
            ("11:00", "11:30", "cli task B"),
        ]
        week = json.loads(run("--json", "task", "day", MON).stdout)
        assert week["totals"]["clock"] == {SOURCE: 90}
        assert week["totals"]["tasks"] == {
            "CLI Reviews / cli task A": {"mine": 60, "machine": 0},
            "CLI Reviews / cli task B": {"mine": 60, "machine": 0},
        }
        text = run("task", "day", MON).stdout
        assert "cli task A + cli task B" in text and f"{MON}  my clock 1:30" in text
        assert (_task(run, "cli task A")["my_minutes"], _task(run, "cli task B")["my_minutes"]) == (
            60,
            60,
        )

    def test_repeating_it_changes_nothing_and_without_share_it_is_refused(
        self, run, desk, base_url
    ):
        run("task", "span", "add", "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        share = (
            "task", "span", "add", "cli task B",
            "--from", f"{MON}T10:30", "--to", f"{MON}T11:30", "--share",
        )  # fmt: skip
        run(*share)
        before = _spans(base_url)
        again = run(*share).stdout
        assert again.count("kept      b") == 2 and "added" not in again and "cut" not in again
        assert _spans(base_url) == before
        plain = run(
            "task", "span", "add", "cli task C", "--from", f"{MON}T10:15", "--to", f"{MON}T10:45",
            check=False,
        )  # fmt: skip
        assert plain.returncode == 1 and plain.stderr.startswith("kronos: nothing was written:")
        assert _spans(base_url) == before

    def test_a_dry_run_sends_nothing(self, run, desk, base_url):
        out = run(
            "--dry-run", "task", "span", "add", "cli task B",
            "--from", f"{MON}T10:30", "--to", f"{MON}T11:30", "--share",
        ).stdout  # fmt: skip
        assert "dry-run  POST /api/freelance/tasks/" in out and '"share": true' in out
        assert _spans(base_url) == []

    def test_share_does_not_go_with_hours_or_a_machine(self, run, desk):
        hours = run(
            "task", "span", "add", "cli task B", "--hours", "1", "--on", MON, "--share", check=False
        )
        machine = run(
            "task", "span", "add", "cli task B", "--machine", "--from", f"{MON}T10:00", "--share",
            check=False,
        )  # fmt: skip
        assert (hours.returncode, machine.returncode) == (2, 2)


class TestAsItHappens:
    def test_here_also_and_leave_by_name_make_three_blocks(self, run, desk, base_url):
        """A from 09:00; B too from 09:20; A leaves at 09:50; both done at 10:10: A alone
        09:00-09:20 (20), A + B 09:20-09:50 (30), B alone 09:50-10:10 (20). A has 50, B has 50."""
        run("task", "here", "cli task A", "--at", f"{MON}T09:00")
        also = run("task", "here", "cli task B", "--also", "--at", f"{MON}T09:20").stdout
        assert "here      cli task B" in also
        listing = run("task").stdout
        assert "on cli task A + cli task B for" in listing
        left = run("task", "leave", "cli task A", "--at", f"{MON}T09:50").stdout
        assert "left      cli task A · 2026-11-23 09:20-09:50 (cli task A + cli task B)" in left
        assert "on cli task B for" in run("task").stdout
        done = run("task", "leave", "--at", f"{MON}T10:10").stdout
        assert "left      cli task B · 2026-11-23 09:50-10:10" in done
        assert _day(base_url) == [
            ("09:00", "09:20", "cli task A"),
            ("09:20", "09:50", "cli task A + cli task B"),
            ("09:50", "10:10", "cli task B"),
        ]
        assert (_task(run, "cli task A")["my_minutes"], _task(run, "cli task B")["my_minutes"]) == (
            50,
            50,
        )
        assert json.loads(run("--json", "task", "day", MON).stdout)["totals"]["clock"] == {
            SOURCE: 70
        }

    def test_here_without_also_stops_both(self, run, desk, base_url):
        run("task", "here", "cli task A", "--at", f"{MON}T09:00")
        run("task", "here", "cli task B", "--also", "--at", f"{MON}T09:00")
        run("task", "here", "cli task C", "--at", f"{MON}T09:40")
        assert _day(base_url) == [("09:00", "09:40", "cli task A + cli task B")]
        assert "on cli task C for" in run("task").stdout
        run("task", "leave", "--at", f"{MON}T09:40")

    def test_leaving_a_task_i_am_not_on_is_refused(self, run, desk):
        run("task", "here", "cli task A", "--at", f"{MON}T09:00")
        r = run("task", "leave", "cli task B", "--at", f"{MON}T09:30", check=False)
        assert r.returncode == 1 and "I am not on that task" in r.stderr
        run("task", "leave", "--at", f"{MON}T09:30")


class TestRegroupingAfterwards:
    def test_adopt_also_and_adopt_off_name(self, run, desk, base_url):
        run("task", "span", "add", "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        (b,) = [s["id"] for s in _spans(base_url)]
        added = run("task", "adopt", b, "cli task B", "--also").stdout
        assert f"adopted   {b} · {MON} · cli task A + cli task B" in added
        run("task", "adopt", b, "cli task C", "--also")
        assert _day(base_url) == [("10:00", "11:00", "cli task A + cli task B + cli task C")]
        # a plain adopt replaces the first task and the others stay
        run("task", "adopt", b, "cli task C")
        assert _day(base_url) == [("10:00", "11:00", "cli task C + cli task B")]
        off = run("task", "adopt", b, "--off", "cli task B").stdout
        assert f"adopted   {b} · {MON} · cli task C" in off
        assert _day(base_url) == [("10:00", "11:00", "cli task C")]
        assert "no task" in run("task", "adopt", b, "--off").stdout
        assert _day(base_url) == [("10:00", "11:00", "")]  # no task now
        assert [s["task_name"] for s in _spans(base_url)] == [None]

    def test_the_log_of_a_task_names_every_task_of_a_shared_block(self, run, desk):
        run("task", "span", "add", "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        run(
            "task", "span", "add", "cli task B", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00",
            "--share",
        )  # fmt: skip
        log = run("task", "log", "cli task B").stdout
        assert "| cli task A + cli task B |" in log
        assert "| 2026-11-23 | 10:00 | 11:00 | me | 60 |" in log
