"""E2E: the task and project commands of bin/kronos.py against a real server.

The CLI is a subprocess, as the agent of a task's session runs it. Every moment is given with
``--at`` on yesterday's date, so the figures are fixed whatever the time the suite runs at: on
task A, 60 minutes of mine (10:00-11:00) and a machine span of 90 (10:30-12:00) that overlaps
30 of them, so the task is 60 + 90 - 30 = 120 minutes.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.e2e

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI = [sys.executable, "bin/kronos.py"]
TIMEOUT = 120
SOURCE = "CLI Tasks Co"
YESTERDAY = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()


@pytest.fixture(scope="session")
def base_url(real_clock_server):
    """The command line says "today" by its own machine's clock."""
    return real_clock_server


def _wipe(base_url: str) -> None:
    """Tasks and blocks go with the data; the project and the source are settings, so they are
    deleted by name to leave the shared server as it was found."""
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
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
        json={"name": SOURCE, "hourly_rate": 50, "currency": "EUR"},
    )
    assert r.status_code == 201, r.text
    yield
    _wipe(base_url)


@pytest.fixture
def run(base_url, tmp_path):
    backups = tmp_path / "backups"

    def _run(*argv: str, check: bool = True):
        env = {k: v for k, v in os.environ.items() if not k.startswith("KRONOS_")}
        env.update(
            {
                "KRONOS_LOCAL_URL": base_url,
                "KRONOS_INT_URL": base_url,
                "KRONOS_PROD_URL": base_url,
                "KRONOS_BACKUP_DIR": str(backups),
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
            timeout=TIMEOUT,
        )
        if check:
            assert result.returncode == 0, (
                f"exit {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )
        return result

    _run.backups = backups  # type: ignore[attr-defined]
    return _run


@pytest.fixture
def desk(run):
    """A project that counts the machine (minimum 1 h, target 3 h) with two tasks."""
    run(
        "project",
        "new",
        "CLI Reviews",
        "--source",
        SOURCE,
        "--machine",
        "--min-hours",
        "1",
        "--target-hours",
        "3",
        "--from",
        "2024-01-01",
    )
    run("task", "new", "cli task A", "--project", "CLI Reviews", "--from", "2024-01-01T00:00")
    run("task", "new", "cli task B", "--project", "CLI Reviews", "--from", "2024-01-01T00:00")


def _task(run, name: str) -> dict:
    return json.loads(run("--json", "task", "show", name).stdout)["task"]


def _an_hour_and_a_machine(run) -> None:
    """Task A: an hour of mine, 10:00 to 11:00, and its machine's 10:30 to 12:00 (label 1A)."""
    run(
        "task",
        "span",
        "add",
        "cli task A",
        "--from",
        f"{YESTERDAY}T10:00",
        "--to",
        f"{YESTERDAY}T11:00",
    )
    run(
        "task", "span", "add", "cli task A", "--machine", "--label", "1A",
        "--from", f"{YESTERDAY}T10:30", "--to", f"{YESTERDAY}T12:00",
    )  # fmt: skip


class TestADayOfTasks:
    def test_the_hours_of_a_task_counted_by_hand(self, run, desk, base_url):
        _an_hour_and_a_machine(run)
        t = _task(run, "cli task A")
        assert (t["my_minutes"], t["machine_minutes"], t["task_minutes"]) == (60, 90, 120)
        assert (t["left_to_min"], t["left_to_target"]) == (0, 60)
        # My clock of the day is the one block, and it bills at the source's rate.
        (block,) = httpx.get(f"{base_url}/api/freelance/blocks?from={YESTERDAY}").json()
        assert (block["minutes"], block["task_name"], block["amount"]) == (60, "cli task A", 50.0)

        shown = run("task", "show", "cli task A").stdout
        assert (
            "task 2:00 (mine 1:00, machine 1:30) · from 2024-01-01 00:00 · 1:00 to the target"
            in shown
        )
        assert f"| {YESTERDAY} | 10:00 | 11:00 | me | 60 |  |" in shown
        assert f"| {YESTERDAY} | 10:30 | 12:00 | machine | 90 | 1A |" in shown

    @pytest.mark.parametrize(
        ("argv", "use"),
        [
            (
                ("task", "here", "cli task A", "--at", "10:00"),
                "`task span add NAME --from T --to T`",
            ),
            (("task", "leave", "--at", "10:05"), "`task span add NAME --from T --to T`"),
            (
                ("task", "machine", "start", "cli task A", "--label", "1A"),
                "`task span add NAME --machine --from T --to T`",
            ),
            (
                ("task", "machine", "end", "cli task A", "--source", "file", "--at", "1:12"),
                "--machine",
            ),
        ],
    )
    def test_the_live_commands_are_gone_and_say_what_to_use(self, run, desk, base_url, argv, use):
        r = run(*argv, check=False)
        assert r.returncode == 2 and r.stdout == ""
        assert r.stderr.count("\n") == 1  # one line
        assert f"kronos: `task {argv[1]}` is gone: " in r.stderr and use in r.stderr
        assert httpx.get(f"{base_url}/api/freelance/blocks").json() == []
        assert httpx.get(f"{base_url}/api/freelance/timer").status_code == 404

    def test_submit_under_the_minimum_warns_and_goes_ahead(self, run, desk):
        run(
            "task",
            "span",
            "add",
            "cli task B",
            "--from",
            f"{YESTERDAY}T09:00",
            "--to",
            f"{YESTERDAY}T09:10",
        )
        out = run("task", "submit", "cli task B", "--on", YESTERDAY).stdout
        assert "[submitted]" in out and "warning   under the minimum of 1 h" in out
        assert "[accepted]" in run("task", "verdict", "cli task B", "accepted").stdout
        assert "cli task B" not in run("task").stdout  # closed: out of the default list
        assert "cli task B  [accepted]" in run("task", "--all").stdout
        assert "[submitted]" in run("task", "reopen", "cli task B").stdout

    def test_a_new_rule_is_added_and_the_old_one_stays(self, run, desk):
        out = run("project", "rule", "CLI Reviews", "--from", "2030-01-01", "--no-machine").stdout
        assert "from 2024-01-01: machine counts, minimum 1 h, target 3 h" in out
        assert "from 2030-01-01: my time only" in out
        assert "CLI Reviews · 2 tasks" in run("project").stdout


class TestDryRunAndSafety:
    def test_dry_run_prints_the_request_and_writes_nothing(self, run, desk, base_url):
        out = run(
            "task", "span", "add", "cli task A", "--from", f"{YESTERDAY}T10:00",
            "--to", f"{YESTERDAY}T11:00", "--dry-run",
        ).stdout  # fmt: skip
        assert "dry-run  POST /api/freelance/tasks/" in out
        assert f'"start": "{YESTERDAY}T10:00"' in out
        assert httpx.get(f"{base_url}/api/freelance/blocks").json() == []
        as_json = json.loads(
            run("--json", "task", "new", "ghost", "--project", "CLI Reviews", "--dry-run").stdout
        )
        assert as_json["dry_run"] is True and as_json["request"]["body"]["name"] == "ghost"
        assert "ghost" not in run("task", "--all").stdout

    def test_a_write_to_prod_takes_a_backup_first(self, run, desk):
        prod = run.backups / "prod"
        assert not prod.exists()
        span = ("task", "span", "add", "cli task A", "--from", f"{YESTERDAY}T10:00")
        run("--target", "prod", *span, "--to", f"{YESTERDAY}T10:05")
        (snapshot,) = prod.glob("kronos_backup_*.json")
        before = json.loads(snapshot.read_text("utf-8"))
        assert before["version"] == 13 and before["freelance_blocks"] == []  # taken before
        assert "freelance_timers" not in before
        int_span = ("task", "span", "add", "cli task A", "--from", f"{YESTERDAY}T11:00")
        run("--target", "int", *int_span, "--to", f"{YESTERDAY}T11:05")
        assert not (run.backups / "int").exists()


class TestErrors:
    def test_an_unknown_task_and_a_refused_write(self, run, desk):
        missing = run("task", "submit", "no such task", check=False)
        assert missing.returncode == 1 and "no task named 'no such task'" in missing.stderr
        nothing = run("--json", "task", "span", "rm", "b999", check=False)
        assert nothing.returncode == 1
        assert json.loads(nothing.stdout) == {"error": "block not found", "exit": 1, "status": 404}

    def test_usage_errors_exit_2_before_any_request(self, run, desk, base_url):
        no_end = run(
            "task", "span", "add", "cli task A", "--machine", "--from", "10:00", check=False
        )
        assert no_end.returncode == 2 and "a machine span needs --from and --to" in no_end.stderr
        bad = run(
            "task",
            "span",
            "add",
            "cli task A",
            "--from",
            "half past ten",
            "--to",
            "11:00",
            check=False,
        )
        assert bad.returncode == 2
        old_flag = run(
            "task", "span", "add", "cli task A", "--machine", "--from", "10:00", "--to", "11:00",
            "--end-source", "file", check=False,
        )  # fmt: skip
        assert (
            old_flag.returncode == 2 and "unrecognized arguments: --end-source" in old_flag.stderr
        )
        assert httpx.get(f"{base_url}/api/freelance/blocks").json() == []


DAY2 = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
DAY3 = (datetime.date.today() - datetime.timedelta(days=3)).isoformat()


class TestMoney:
    """A project that pays per task: the rule, the line of a task and the money of a week."""

    def _project(self, run, name, *flags):
        return run("project", "new", name, "--source", SOURCE, "--from", "2024-01-01", *flags)

    def test_the_rule_is_said_in_the_words_of_the_page(self, run):
        out = self._project(
            run, "CLI Pay", "--per-task", "--on-submit", "100", "--on-accept", "400"
        ).stdout
        assert "from 2024-01-01: my time only · pays 100 on submit, 400 on acceptance" in out
        again = run(
            "project", "rule", "CLI Pay", "--from", "2025-01-01", "--per-task", "--on-submit",
            "200", "--hourly-rate", "50", "--hourly-from", "6", "--hourly-cap", "8",
        ).stdout  # fmt: skip
        assert "from 2025-01-01: my time only · pays 200 on submit, 50/h from 6 h to 8 h" in again
        assert "from 2024-01-01: my time only · pays 100 on submit, 400 on acceptance" in again
        last = run("project", "rule", "CLI Pay", "--from", "2026-01-01").stdout.splitlines()[-1]
        assert last == "  from 2026-01-01: my time only"

    def test_a_task_shows_what_it_has_earned_as_it_goes(self, run):
        self._project(run, "CLI Pay", "--per-task", "--on-submit", "100", "--on-accept", "400")
        run("task", "new", "pay A", "--project", "CLI Pay", "--from", "2024-01-01T00:00")
        run(
            "task",
            "span",
            "add",
            "pay A",
            "--from",
            f"{YESTERDAY}T10:00",
            "--to",
            f"{YESTERDAY}T11:00",
        )
        assert "earned" not in run("task", "show", "pay A").stdout.splitlines()[0]  # not submitted
        out = run("task", "submit", "pay A", "--on", YESTERDAY).stdout
        assert "[submitted]" in out and out.strip().endswith(
            "· earned 100.00 EUR, 400.00 on acceptance"
        )
        out = run("task", "verdict", "pay A", "accepted", "--on", YESTERDAY).stdout
        assert out.strip().endswith("· earned 500.00 EUR")
        # The week reads back the money of the events dated in it, per task, in text and JSON.
        week = run("task", "week", YESTERDAY).stdout
        assert "task       CLI Pay / pay A  mine 1:00, machine 0:00, earned 500.00 EUR" in week
        totals = json.loads(run("--json", "task", "week", YESTERDAY).stdout)["totals"]["tasks"]
        assert totals["CLI Pay / pay A"] == {
            "mine": 60,
            "machine": 0,
            "planned_mine": 0,
            "planned_machine": 0,
            "earned": 500.0,
            "currency": "EUR",
        }

    def test_the_hourly_part_pays_the_hours_between_from_and_cap(self, run):
        self._project(
            run, "CLI Hourly", "--per-task", "--on-submit", "200", "--hourly-rate", "50",
            "--hourly-from", "6", "--hourly-cap", "8",
        )  # fmt: skip
        run("task", "new", "hour A", "--project", "CLI Hourly", "--from", "2024-01-01T00:00")
        run("task", "span", "add", "hour A", "--from", f"{DAY3}T08:00", "--to", f"{DAY3}T15:00")
        out = run("task", "submit", "hour A", "--on", DAY3).stdout
        # 7 h: 200 on submit + 50 * (7 - 6) = 250
        assert out.strip().endswith("· earned 250.00 EUR")

    def test_a_task_under_the_minimum_is_unpaid(self, run):
        self._project(run, "CLI Min", "--per-task", "--on-submit", "100", "--min-hours", "4")
        run("task", "new", "short A", "--project", "CLI Min", "--from", "2024-01-01T00:00")
        run("task", "span", "add", "short A", "--from", f"{DAY3}T08:00", "--to", f"{DAY3}T11:00")
        out = run("task", "submit", "short A", "--on", DAY3).stdout
        assert out.splitlines()[0].endswith("· 1:00 to the minimum · unpaid: under the minimum")
        assert "warning   under the minimum of 4 h" in out

    def test_a_task_of_a_rule_by_the_hour_says_nothing_of_money(self, run):
        self._project(run, "CLI Hour")
        run("task", "new", "hr A", "--project", "CLI Hour", "--from", "2024-01-01T00:00")
        run("task", "span", "add", "hr A", "--from", f"{DAY3}T08:00", "--to", f"{DAY3}T09:00")
        out = run("task", "submit", "hr A", "--on", DAY3).stdout
        assert "earned" not in out and "unpaid" not in out
        totals = json.loads(run("--json", "task", "week", DAY3).stdout)["totals"]["tasks"]
        assert totals["CLI Hour / hr A"] == {
            "mine": 60,
            "machine": 0,
            "planned_mine": 0,
            "planned_machine": 0,
        }

    @pytest.mark.parametrize(
        "flags",
        [
            ["--on-submit", "100"],
            ["--hourly-rate", "50"],
            ["--per-task", "--hourly-cap", "8"],
        ],
    )
    def test_flags_that_make_no_sense_exit_2_before_anything_is_written(self, run, flags, base_url):
        r = run("project", "new", "CLI Bad", "--source", SOURCE, *flags, check=False)
        assert r.returncode == 2 and ("need" in r.stderr or "only with" in r.stderr)
        assert "CLI Bad" not in run("project").stdout

    def test_dry_run_shows_the_money_and_writes_nothing(self, run):
        out = json.loads(
            run(
                "--json", "project", "new", "CLI Dry", "--source", SOURCE, "--per-task",
                "--on-accept", "400", "--dry-run",
            ).stdout
        )  # fmt: skip
        body = out["request"]["body"]["rule"]
        assert body["pay_per_task"] is True and body["on_accept"] == 400.0
        assert "CLI Dry" not in run("project").stdout


class TestTheRangeOfATask:
    """A task begins at a moment and ends when it was submitted; its time lies in between."""

    @pytest.fixture
    def ranged(self, run, desk):
        run("task", "new", "range A", "--project", "CLI Reviews", "--from", f"{YESTERDAY}T09:00")
        run(
            "task", "span", "add", "range A", "--from", f"{YESTERDAY}T10:00",
            "--to", f"{YESTERDAY}T11:00",
        )  # fmt: skip

    def test_new_from_says_where_it_began(self, run, desk):
        out = run(
            "task", "new", "range A", "--project", "CLI Reviews", "--from", f"{YESTERDAY}T09:00"
        ).stdout
        assert f"new task  CLI Reviews / range A · from {YESTERDAY} 09:00" in out
        shown = run("task", "show", "range A").stdout
        assert f"[open]  task 0:00 (mine 0:00, machine 0:00) · from {YESTERDAY} 09:00" in shown
        assert f" to {YESTERDAY}" not in shown.splitlines()[0]  # an open task has no end

    def test_start_moves_earlier_and_is_refused_later_than_the_first_span(self, run, ranged):
        out = run("task", "start", "range A", "--at", f"{YESTERDAY}T08:15").stdout
        assert "start     range A  [open]" in out and f"from {YESTERDAY} 08:15" in out
        late = run("task", "start", "range A", "--at", f"{YESTERDAY}T10:30", check=False)
        assert late.returncode == 1
        assert (
            f"'range A' has time from {YESTERDAY} 10:00: it cannot start after that" in late.stderr
        )
        assert f"from {YESTERDAY} 08:15" in run("task", "show", "range A").stdout

    def test_submit_at_ends_the_range_and_nothing_can_be_written_after_it(
        self, run, ranged, base_url
    ):
        early = run("task", "submit", "range A", "--at", f"{YESTERDAY}T10:59", check=False)
        assert early.returncode == 1
        assert (
            f"'range A' has time until {YESTERDAY} 11:00: it cannot be submitted before that"
            in early.stderr
        )
        out = run("task", "submit", "range A", "--at", f"{YESTERDAY}T17:30").stdout
        assert f"from {YESTERDAY} 09:00 to {YESTERDAY} 17:30" in out
        t = _task(run, "range A")
        assert (t["submitted_on"], t["submitted_at"]) == (YESTERDAY, f"{YESTERDAY}T17:30:00")
        late = run(
            "task", "span", "add", "range A", "--from", f"{YESTERDAY}T18:00",
            "--to", f"{YESTERDAY}T18:30", check=False,
        )  # fmt: skip
        assert late.returncode == 1
        assert (
            f"nothing was written: 'range A' was submitted at {YESTERDAY} 17:30: this is after it"
            in late.stderr
        )
        before = run("task", "span", "add", "cli task A", "--from", f"{YESTERDAY}T08:00",
                     "--to", f"{YESTERDAY}T08:30")  # fmt: skip
        assert "cli task A" in before.stdout  # another task, begun in 2024, is not in the way

    def test_the_time_before_the_start_is_refused_and_writes_nothing(self, run, ranged, base_url):
        r = run(
            "task", "span", "add", "range A", "--from", f"{YESTERDAY}T08:00",
            "--to", f"{YESTERDAY}T08:30", check=False,
        )  # fmt: skip
        assert r.returncode == 1
        assert (
            f"nothing was written: 'range A' starts at {YESTERDAY} 09:00: this is before it"
            in r.stderr
        )
        blocks = httpx.get(f"{base_url}/api/freelance/blocks?from={YESTERDAY}").json()
        assert [b["start_time"] for b in blocks] == ["10:00"]

    def test_at_and_on_together_exit_2_before_any_request(self, run, ranged):
        r = run(
            "task", "submit", "range A", "--at", f"{YESTERDAY}T12:00", "--on", YESTERDAY,
            check=False,
        )  # fmt: skip
        assert r.returncode == 2 and "give --at or --on, not both" in r.stderr
        assert _task(run, "range A")["state"] == "open"

    def test_submit_on_a_day_is_the_last_minute_of_it(self, run, ranged):
        run("task", "submit", "range A", "--on", YESTERDAY)
        t = _task(run, "range A")
        assert t["submitted_at"] == f"{YESTERDAY}T23:59:00"

    def test_dry_run_prints_the_three_requests_and_changes_nothing(self, run, ranged):
        new = json.loads(
            run(
                "--json", "task", "new", "ghost", "--project", "CLI Reviews",
                "--from", f"{YESTERDAY}T09:30", "--dry-run",
            ).stdout
        )  # fmt: skip
        assert new["request"]["body"]["started_at"] == f"{YESTERDAY}T09:30"
        start = json.loads(
            run(
                "--json", "task", "start", "range A", "--at", f"{YESTERDAY}T08:00", "--dry-run"
            ).stdout
        )
        assert start["request"]["method"] == "PUT"
        assert start["request"]["body"] == {"started_at": f"{YESTERDAY}T08:00"}
        sent = json.loads(
            run(
                "--json", "task", "submit", "range A", "--at", f"{YESTERDAY}T12:00", "--dry-run"
            ).stdout
        )
        assert sent["request"]["body"] == {"at": f"{YESTERDAY}T12:00"}
        t = _task(run, "range A")
        assert (t["started_at"], t["state"]) == (f"{YESTERDAY}T09:00:00", "open")
        assert "ghost" not in run("task", "--all").stdout
