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
    run("task", "new", "cli task A", "--project", "CLI Reviews")
    run("task", "new", "cli task B", "--project", "CLI Reviews")


def _task(run, name: str) -> dict:
    return json.loads(run("--json", "task", "show", name).stdout)["task"]


def _an_hour_and_a_machine(run) -> None:
    run("task", "here", "cli task A", "--at", f"{YESTERDAY}T10:00")
    run("task", "machine", "start", "cli task A", "--at", f"{YESTERDAY}T10:30", "--label", "1A")
    run("task", "leave", "--at", f"{YESTERDAY}T11:00")
    run(
        "task",
        "machine",
        "end",
        "cli task A",
        "--source",
        "file",
        "--at",
        f"{YESTERDAY} 12:00",
    )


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
        assert "task 2:00 (mine 1:00, machine 1:30) · 1:00 to the target" in shown
        assert f"| {YESTERDAY} | 10:00 | 11:00 | me | 60 |  |" in shown
        assert f"| {YESTERDAY} | 10:30 | 12:00 | machine | 90 | 1A |" in shown

    def test_here_on_another_task_leaves_the_first(self, run, desk):
        run("task", "here", "cli task A", "--at", f"{YESTERDAY}T09:00")
        out = run("task", "here", "CLI TASK B", "--at", f"{YESTERDAY}T09:20").stdout
        assert "cli task B" in out and "I am here" in out
        assert _task(run, "cli task A")["blocks"][0]["minutes"] == 20
        listing = run("task").stdout
        assert f"{SOURCE} / CLI Reviews" in listing and "on cli task B for" in listing
        left = run("task", "leave", "--at", f"{YESTERDAY}T09:50").stdout
        assert f"left      cli task B · {YESTERDAY} 09:20-09:50" in left

    def test_submit_under_the_minimum_warns_and_goes_ahead(self, run, desk):
        run("task", "here", "cli task B", "--at", f"{YESTERDAY}T09:00")
        run("task", "leave", "--at", f"{YESTERDAY}T09:10")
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
        out = run("task", "here", "cli task A", "--at", f"{YESTERDAY}T10:00", "--dry-run").stdout
        assert "dry-run  POST /api/freelance/tasks/" in out
        assert f'"at": "{YESTERDAY}T10:00"' in out
        assert httpx.get(f"{base_url}/api/freelance/timer").json() is None
        as_json = json.loads(
            run("--json", "task", "new", "ghost", "--project", "CLI Reviews", "--dry-run").stdout
        )
        assert as_json["dry_run"] is True and as_json["request"]["body"]["name"] == "ghost"
        assert "ghost" not in run("task", "--all").stdout

    def test_a_write_to_prod_takes_a_backup_first(self, run, desk):
        prod = run.backups / "prod"
        assert not prod.exists()
        run("--target", "prod", "task", "here", "cli task A", "--at", f"{YESTERDAY}T10:00")
        (snapshot,) = prod.glob("kronos_backup_*.json")
        before = json.loads(snapshot.read_text("utf-8"))
        assert before["version"] == 7 and before["freelance_timer"] is None  # taken before
        run("--target", "int", "task", "leave", "--at", f"{YESTERDAY}T10:05")
        assert not (run.backups / "int").exists()


class TestErrors:
    def test_an_unknown_task_and_a_refused_write(self, run, desk):
        missing = run("task", "here", "no such task", check=False)
        assert missing.returncode == 1 and "no task named 'no such task'" in missing.stderr
        nothing = run("--json", "task", "leave", check=False)
        assert nothing.returncode == 1
        assert json.loads(nothing.stdout) == {
            "error": "no time is running",
            "exit": 1,
            "status": 409,
        }

    def test_usage_errors_exit_2_before_any_request(self, run, desk, base_url):
        seen = run(
            "task", "machine", "end", "cli task A", "--source", "seen", "--at", "10:00", check=False
        )
        assert seen.returncode == 2 and "takes no --at" in seen.stderr
        file = run("task", "machine", "end", "cli task A", "--source", "file", check=False)
        assert file.returncode == 2 and "needs --at" in file.stderr
        bad = run("task", "here", "cli task A", "--at", "half past ten", check=False)
        assert bad.returncode == 2
        assert httpx.get(f"{base_url}/api/freelance/timer").json() is None
