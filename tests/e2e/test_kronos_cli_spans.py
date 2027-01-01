"""E2E: the commands of bin/kronos.py that rebuild freelance time of the past, on a real server.

The CLI is a subprocess, as an agent runs it. Every moment is on fixed days of the week of
Monday 2026-11-23, long past, so the figures do not depend on when the suite runs.
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.e2e

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI = [sys.executable, "bin/kronos.py"]
TIMEOUT = 120
SOURCE = "CLI Spans Co"
OTHER = "CLI Spans Other"
MON, TUE, WED, THU, FRI, SAT, SUN = (f"2026-11-{d}" for d in range(23, 30))
YESTERDAY = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()


@pytest.fixture(scope="session")
def base_url(real_clock_server):
    """The command line says "today" by its own machine's clock."""
    return real_clock_server


def _wipe(base_url: str) -> None:
    """Tasks, spans and blocks go with the data; the projects and sources are settings, so they
    are deleted by name to leave the shared server as it was found."""
    with httpx.Client(base_url=base_url) as c:
        c.delete("/api/data")
        c.delete("/api/freelance/client-timer")
        for project in c.get("/api/freelance/projects").json():
            if project["source_name"] in (SOURCE, OTHER):
                c.delete(f"/api/freelance/projects/{project['id']}")
        for source in c.get("/api/freelance/sources").json():
            if source["name"] in (SOURCE, OTHER):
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


def _week(run, day: str = THU) -> dict:
    return json.loads(run("--json", "task", "week", day).stdout)


def _add(run, *argv: str) -> list[str]:
    """``task span add`` with --json: the ids it made (b12 for a block, m7 for a machine)."""
    out = json.loads(run("--json", "task", "span", "add", *argv).stdout)
    if "span" in out:
        return [f"m{out['span']['id']}"]
    return [f"b{b['id']}" for b in out["blocks"]]


def _spans(base_url: str, first: str = MON, last: str = SUN) -> list[dict]:
    r = httpx.get(f"{base_url}/api/freelance/spans", params={"from": first, "to": last})
    assert r.status_code == 200, r.text
    return r.json()


def _documents(text: str) -> list[dict]:
    """Every JSON document of a stream, one after the other."""
    decoder, docs, at = json.JSONDecoder(), [], 0
    while at < len(text):
        doc, at = decoder.raw_decode(text, at)
        docs.append(doc)
        while at < len(text) and text[at].isspace():
            at += 1
    return docs


def _source_id(base_url: str, name: str = SOURCE) -> int:
    sources = httpx.get(f"{base_url}/api/freelance/sources").json()
    return next(s["id"] for s in sources if s["name"] == name)


def _timed(base_url: str, day: str, start: str, end: str, **extra) -> int:
    """A block made through the API, with no task unless ``task_id`` is given."""
    r = httpx.post(
        f"{base_url}/api/freelance/blocks",
        json={
            "date": day,
            "source_id": _source_id(base_url),
            "start_time": start,
            "end_time": end,
            **extra,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


class TestAWeekRebuiltFromNothing:
    def test_the_week_adds_up_to_a_hand_count(self, run, desk, base_url):
        """Hand count, in minutes.

        task A, mine: Mon 10:00-11:00 = 60; Mon 23:10 to Tue 00:40 is two blocks, 23:10-23:59 = 49
        and 00:00-00:40 = 40 (the midnight minute is lost): 149 in all.
        task A, machine: Mon 10:30-12:00 = 90, which overlaps 30 of my 60; Tue 20:00 to Wed 01:00
        = 300: 390 in all. The task is 149 + 390 - 30 = 509.
        task B, mine: Wed 09:00-09:30 = 30 and 2 h with no times on Thu = 120: 150. Machine: Thu
        15:00-16:00 = 60. Nothing overlaps: 210.
        My clock of the source: 149 + 150 = 299.
        """
        run("task", "span", "add", "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        run(
            "task", "span", "add", "cli task A",
            "--from", f"{MON}T23:10", "--to", f"{TUE}T00:40", "--note", "late",
        )  # fmt: skip
        run(
            "task", "span", "add", "cli task A", "--machine",
            "--from", f"{MON}T10:30", "--to", f"{MON}T12:00",
        )  # fmt: skip
        run(
            "task", "span", "add", "cli task A", "--machine", "--label", "1A",
            "--from", f"{TUE}T20:00", "--to", f"{WED}T01:00",
        )  # fmt: skip
        run("task", "span", "add", "cli task B", "--from", f"{WED}T09:00", "--to", f"{WED}T09:30")
        run("task", "span", "add", "cli task B", "--hours", "2", "--on", THU)
        run(
            "task", "span", "add", "cli task B", "--machine",
            "--from", f"{THU}T15:00", "--to", f"{THU}T16:00",
        )  # fmt: skip
        run("task", "submit", "cli task A", "--on", FRI)
        run("task", "verdict", "cli task A", "accepted", "--on", SAT)
        run("task", "submit", "cli task B", "--on", FRI)
        run("task", "verdict", "cli task B", "rejected", "--on", SUN)

        week = _week(run)
        assert (week["from"], week["to"]) == (MON, SUN)
        assert len(week["spans"]) == 8  # 3 + 2 blocks, 3 machine spans
        none = {"planned_mine": 0, "planned_machine": 0}
        assert week["totals"] == {
            "clock": {SOURCE: 299},
            "planned": {},
            "tasks": {
                "CLI Reviews / cli task A": {"mine": 149, "machine": 390, **none},
                "CLI Reviews / cli task B": {"mine": 150, "machine": 60, **none},
            },
        }
        assert week["client_timer"] == []
        starts = [s["start"] and s["start"][:16] for s in week["spans"]]
        assert starts == [
            f"{MON}T10:00",
            f"{MON}T10:30",
            f"{MON}T23:10",
            f"{TUE}T00:00",
            f"{TUE}T20:00",
            f"{WED}T09:00",
            None,  # the two hours with no times sort at the start of Thursday
            f"{THU}T15:00",
        ]
        assert [s["kind"] for s in week["spans"]] == [
            "me", "machine", "me", "me", "machine", "me", "me", "machine"
        ]  # fmt: skip

        a = _task(run, "cli task A")
        assert (a["my_minutes"], a["machine_minutes"], a["task_minutes"]) == (149, 390, 509)
        assert (a["state"], a["submitted_on"], a["verdict_on"]) == ("accepted", FRI, SAT)
        b = _task(run, "cli task B")
        assert (b["my_minutes"], b["machine_minutes"], b["task_minutes"]) == (150, 60, 210)
        assert (b["state"], b["submitted_on"], b["verdict_on"]) == ("rejected", FRI, SUN)

        shown = run("task", "show", "cli task A").stdout
        assert "task 8:29 (mine 2:29, machine 6:30)" in shown

    def test_the_text_of_the_week_has_a_clock_per_day_and_the_totals(self, run, desk):
        run("task", "span", "add", "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        run("task", "span", "add", "cli task A", "--from", f"{TUE}T09:00", "--to", f"{TUE}T09:40")
        run(
            "task", "span", "add", "cli task A", "--machine",
            "--from", f"{TUE}T20:00", "--to", f"{WED}T01:00", "--label", "1A",
        )  # fmt: skip
        out = run("task", "week", WED).stdout  # any day of the week gives the same week
        assert out == run("task", "week", MON).stdout == run("task", "week", SUN).stdout
        assert f"{MON}  my clock 1:00" in out
        assert f"{TUE}  my clock 0:40" in out
        assert "my clock   CLI Spans Co  1:40" in out
        assert "task       CLI Reviews / cli task A  mine 1:40, machine 5:00" in out
        assert "20:00-2026-11-25 01:00  machine" in out
        day = run("task", "day", TUE).stdout
        assert f"{TUE}  my clock 0:40" in day and f"{MON}  my clock" not in day
        assert "machine   5:00" in day

    def test_an_empty_week_says_so(self, run, desk):
        out = run("task", "week", MON).stdout
        assert f"no spans from {MON} to {SUN}" in out
        assert _week(run, MON)["totals"] == {"clock": {}, "planned": {}, "tasks": {}}


class TestAWeekRebuiltOverBlocksThatExist:
    def test_an_overlap_is_refused_then_adopted_then_taken_off(self, run, desk, base_url):
        first = _timed(base_url, MON, "10:00", "11:00")
        second = _timed(base_url, MON, "14:00", "15:00")
        _timed(base_url, TUE, "09:00", "10:00")

        refused = run(
            "task", "span", "add", "cli task A", "--from", f"{MON}T10:30", "--to", f"{MON}T11:30",
            check=False,
        )  # fmt: skip
        assert refused.returncode == 1
        assert refused.stderr.strip() == (
            f"kronos: nothing was written: it overlaps the block of 10:00-11:00 on {MON}"
        )
        assert len(_spans(base_url)) == 3  # nothing was added

        out = run("task", "adopt", f"b{first}", "cli task A").stdout
        assert f"adopted   b{first} · {MON} · cli task A" in out
        a = _task(run, "cli task A")
        assert (a["my_minutes"], [b["id"] for b in a["blocks"]]) == (60, [first])
        by_id = {s["id"]: s for s in _spans(base_url)}
        assert by_id[f"b{first}"]["task_name"] == "cli task A"
        assert by_id[f"b{second}"]["task_name"] is None
        assert len(by_id) == 3

        # The block that was adopted is now refused with the task in the sentence.
        again = run(
            "task", "span", "add", "cli task B", "--from", f"{MON}T10:30", "--to", f"{MON}T11:30",
            check=False,
        )  # fmt: skip
        assert again.returncode == 1
        assert f"it overlaps the block of 10:00-11:00 on 'cli task A' on {MON}" in again.stderr

        off = run("task", "adopt", f"b{first}", "--off").stdout
        assert f"adopted   b{first} · {MON} · no task" in off
        assert _task(run, "cli task A")["blocks"] == []
        assert {s["id"]: s["task_name"] for s in _spans(base_url)}[f"b{first}"] is None
        # Taking it off changed nothing else about the block.
        block = httpx.get(f"{base_url}/api/freelance/blocks/{first}").json()
        assert (block["start_time"], block["end_time"], block["minutes"]) == ("10:00", "11:00", 60)

    def test_adopting_what_is_not_a_block_or_with_no_task_is_refused(self, run, desk, base_url):
        block = _timed(base_url, MON, "10:00", "11:00")
        (machine,) = _add(
            run, "cli task A", "--machine", "--from", f"{MON}T12:00", "--to", f"{MON}T13:00"
        )
        on_machine = run("task", "adopt", machine, "cli task B", check=False)
        assert on_machine.returncode == 2 and "only a block of mine is adopted" in on_machine.stderr
        neither = run("task", "adopt", f"b{block}", check=False)
        both = run("task", "adopt", f"b{block}", "cli task B", "--also", "--off", check=False)
        assert (neither.returncode, both.returncode) == (2, 2)
        # --off NAME takes only that task off: a task the block has not is refused
        not_on = run("task", "adopt", f"b{block}", "--off", "cli task B", check=False)
        assert not_on.returncode == 1 and "the block has not that task" in not_on.stderr
        missing = run("task", "adopt", "b99999", "cli task B", check=False)
        assert missing.returncode == 1
        assert _spans(base_url)[0]["task_name"] is None

    def test_a_block_cannot_go_to_a_task_of_another_source(self, run, desk, base_url):
        other = httpx.post(
            f"{base_url}/api/freelance/sources",
            json={"name": OTHER, "hourly_rate": 30, "currency": "EUR"},
        ).json()["id"]
        run("project", "new", "Other Reviews", "--source", OTHER, "--from", "2024-01-01")
        run("task", "new", "other task", "--project", "Other Reviews", "--from", "2024-01-01T00:00")
        assert other
        block = _timed(base_url, MON, "10:00", "11:00")
        r = run("task", "adopt", f"b{block}", "other task", check=False)
        assert r.returncode == 1
        assert "task 'other task' belongs to another income source" in r.stderr
        assert _spans(base_url)[0]["task_name"] is None


class TestRepeatingAWriteDoesNotDouble:
    def test_a_timed_span_twice_is_kept_and_a_machine_span_twice_is_one(self, run, desk, base_url):
        timed = (
            "task",
            "span",
            "add",
            "cli task A",
            "--from",
            f"{MON}T10:00",
            "--to",
            f"{MON}T11:00",
        )
        machine = (
            "task", "span", "add", "cli task A", "--machine",
            "--from", f"{MON}T10:30", "--to", f"{MON}T12:00",
        )  # fmt: skip
        run(*timed)
        first = run(*machine).stdout
        assert "merged" not in first

        def shape() -> list[tuple]:
            return [(s["kind"], s["start"], s["end"], s["minutes"]) for s in _spans(base_url)]

        before = shape()
        assert len(before) == 2

        again = run(*timed)
        assert f"· cli task A · {MON} 10:00-11:00 · already there" in again.stdout
        assert again.stdout.startswith("kept      b") and "added" not in again.stdout
        twice = run(*machine)  # the same span again overlaps the first: they become one
        assert re.search(r"merged    m\d+ into m\d+", twice.stdout)
        assert shape() == before
        a = _task(run, "cli task A")
        assert (a["my_minutes"], a["machine_minutes"], a["task_minutes"]) == (60, 90, 120)

    def test_a_block_given_as_hours_is_added_twice_as_the_guide_says(self, run, desk, base_url):
        hours = ("task", "span", "add", "cli task B", "--hours", "1.5", "--on", MON)
        run(*hours)
        run(*hours)
        assert [s["minutes"] for s in _spans(base_url)] == [90, 90]

    def test_a_cut_across_midnight_repeated_keeps_both_blocks(self, run, desk, base_url):
        cut = (
            "task",
            "span",
            "add",
            "cli task A",
            "--from",
            f"{MON}T23:10",
            "--to",
            f"{TUE}T00:40",
        )
        run(*cut)
        again = run(*cut).stdout
        assert again.count("already there") == 2 and "added" not in again
        assert [s["minutes"] for s in _spans(base_url)] == [49, 40]

    def test_a_cut_whose_second_day_is_taken_writes_nothing_and_can_be_finished(
        self, run, desk, base_url
    ):
        """The first block must not be stored when the second would be refused: a half-written
        span could not be completed by running the command again."""
        in_the_way = _timed(base_url, TUE, "00:30", "01:00")
        cut = (
            "task", "span", "add", "cli task A",
            "--from", f"{MON}T23:10", "--to", f"{TUE}T00:40",
        )  # fmt: skip
        refused = run(*cut, check=False)
        assert refused.returncode == 1
        assert refused.stderr.strip() == (
            f"kronos: nothing was written: it overlaps the block of 00:30-01:00 on {TUE}"
        )
        assert [s["id"] for s in _spans(base_url)] == [f"b{in_the_way}"]
        run("task", "span", "move", f"b{in_the_way}", "--from", "00:40")
        assert run(*cut).stdout.count("added     b") == 2
        assert sorted(s["minutes"] for s in _spans(base_url)) == [20, 40, 49]

    def test_two_machines_of_one_task_over_each_other_become_one_with_the_last_label(
        self, run, desk, base_url
    ):
        def machine(label: str, start: str, end: str):
            return run(
                "task", "span", "add", "cli task A", "--machine", "--label", label,
                "--from", f"{MON}T{start}", "--to", f"{MON}T{end}",
            )  # fmt: skip

        machine("1A", "20:28", "21:00")
        out = machine("1B", "20:40", "21:30").stdout
        assert re.search(r"merged    m\d+ into m\d+", out)
        (only,) = _spans(base_url)
        assert (only["label"], only["start"][11:16], only["end"][11:16]) == ("1B", "20:28", "21:30")
        touching = machine("1C", "21:30", "22:00").stdout  # only touches: stays apart
        assert "merged" not in touching
        assert sorted(s["label"] for s in _spans(base_url)) == ["1B", "1C"]


class TestMovingAndRemoving:
    def test_a_block_moves_one_end_both_ends_and_to_another_day(self, run, desk, base_url):
        (b,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        got = run("task", "span", "move", b, "--to", "11:30").stdout
        assert got.strip() == f"moved     {b} · {MON} 10:00-11:30 · 1:30"
        only_end = _spans(base_url)[0]
        assert (only_end["start"][:16], only_end["end"][:16]) == (f"{MON}T10:00", f"{MON}T11:30")

        run("task", "span", "move", b, "--from", "09:00", "--to", "10:15")
        both = _spans(base_url)[0]
        assert (both["start"][:16], both["end"][:16], both["minutes"]) == (
            f"{MON}T09:00",
            f"{MON}T10:15",
            75,
        )
        run("task", "span", "move", b, "--from", f"{TUE}T09:00", "--to", f"{TUE}T10:00")
        (day,) = _spans(base_url)
        assert (day["date"], day["start"][:16], day["minutes"]) == (TUE, f"{TUE}T09:00", 60)
        # The task, the source and the note stay with the block.
        assert (day["task_name"], day["source_name"]) == ("cli task A", SOURCE)

    def test_a_move_keeps_the_note_and_the_task(self, run, desk, base_url):
        (b,) = _add(
            run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00", "--note", "keep me"
        )
        run("task", "span", "move", b, "--to", "11:10")
        (kept,) = _spans(base_url)
        assert (kept["notes"], kept["task_name"], kept["minutes"]) == ("keep me", "cli task A", 70)

    def test_a_block_cannot_move_onto_another_or_over_a_midnight_or_without_times(
        self, run, desk, base_url
    ):
        (b,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        _add(run, "cli task A", "--from", f"{MON}T12:00", "--to", f"{MON}T13:00")
        (hours,) = _add(run, "cli task A", "--hours", "1", "--on", MON)
        clash = run("task", "span", "move", b, "--to", "12:30", check=False)
        assert clash.returncode == 1 and "it overlaps the block of 12:00-13:00" in clash.stderr
        over = run(
            "task", "span", "move", b, "--from", f"{MON}T22:00", "--to", f"{TUE}T01:00", check=False
        )
        assert over.returncode == 2 and "a block stays within one day" in over.stderr
        no_times = run("task", "span", "move", hours, "--to", "10:00", check=False)
        assert no_times.returncode == 1
        assert f"{hours} was entered as hours and has no times to move" in no_times.stderr
        nothing = run("task", "span", "move", b, check=False)
        assert nothing.returncode == 2
        first = next(s for s in _spans(base_url) if s["id"] == b)
        assert (first["start"][:16], first["end"][:16]) == (f"{MON}T10:00", f"{MON}T11:00")

    def test_a_machine_span_moves_its_end_and_keeps_its_label(self, run, desk, base_url):
        (m,) = _add(
            run, "cli task A", "--machine", "--label", "1A",
            "--from", f"{MON}T10:00", "--to", f"{MON}T12:00",
        )  # fmt: skip
        out = run("task", "span", "move", m, "--to", f"{TUE}T01:00").stdout
        assert out.strip() == f"moved     {m} · from {MON} 10:00 to {TUE} 01:00"
        (moved,) = _spans(base_url)
        assert (moved["start"][:16], moved["end"][:16]) == (f"{MON}T10:00", f"{TUE}T01:00")
        assert (moved["label"], moved["minutes"]) == ("1A", 900)

        run("task", "span", "move", m, "--from", "09:30")  # the day of its start
        (earlier,) = _spans(base_url)
        assert earlier["start"][:16] == f"{MON}T09:30"
        assert (earlier["end"][:16], earlier["label"]) == (f"{TUE}T01:00", "1A")
        assert earlier["minutes"] == 930

        before = run("task", "span", "move", m, "--to", f"{MON}T09:00", check=False)
        assert before.returncode == 1  # an end before the start
        assert _spans(base_url)[0]["end"][:16] == f"{TUE}T01:00"

    def test_a_machine_span_moved_over_another_of_its_task_swallows_it(self, run, desk, base_url):
        (first,) = _add(
            run, "cli task A", "--machine", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00"
        )
        (second,) = _add(
            run, "cli task A", "--machine", "--from", f"{MON}T12:00", "--to", f"{MON}T13:00"
        )
        out = run("task", "span", "move", second, "--from", "10:30").stdout
        assert f"merged    {first} into {second}" in out
        (only,) = _spans(base_url)
        assert (only["id"], only["start"][11:16], only["end"][11:16]) == (second, "10:00", "13:00")

    def test_rm_takes_a_block_and_a_machine_span_and_only_that(self, run, desk, base_url):
        (keep,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        (gone_b,) = _add(run, "cli task A", "--from", f"{MON}T12:00", "--to", f"{MON}T13:00")
        (gone_m,) = _add(
            run, "cli task A", "--machine", "--from", f"{MON}T14:00", "--to", f"{MON}T15:00"
        )
        assert run("task", "span", "rm", gone_b).stdout.strip() == f"removed   {gone_b}"
        assert run("task", "span", "rm", gone_m).stdout.strip() == f"removed   {gone_m}"
        assert [s["id"] for s in _spans(base_url)] == [keep]
        as_json = json.loads(run("--json", "task", "span", "rm", keep).stdout)
        assert as_json == {"action": "task span rm", "id": keep}
        assert _spans(base_url) == []

    @pytest.mark.parametrize("ident", ["b99999", "m99999"])
    def test_rm_of_an_unknown_id_exits_1_and_takes_no_backup(self, run, desk, base_url, ident):
        (keep,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        bad = run("--target", "prod", "task", "span", "rm", ident, check=False)
        assert bad.returncode == 1 and bad.stderr.startswith("kronos: ")
        assert not (run.backups / "prod").exists()
        assert [s["id"] for s in _spans(base_url)] == [keep]
        malformed = run("--target", "prod", "task", "span", "rm", "12", check=False)
        assert malformed.returncode == 2
        assert not (run.backups / "prod").exists()


class TestSplitting:
    def test_a_block_is_cut_in_the_middle_and_keeps_its_task_and_note(self, run, desk, base_url):
        (b,) = _add(
            run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00", "--note", "late"
        )
        out = run("task", "span", "split", b).stdout
        assert out.splitlines() == [
            f"split     {b} · {MON} 10:00-10:30 · 0:30",
            f"split     b{int(b[1:]) + 1} · {MON} 10:30-11:00 · 0:30",
        ]
        spans = _spans(base_url)
        assert [(s["start"][11:16], s["end"][11:16], s["minutes"]) for s in spans] == [
            ("10:00", "10:30", 30),
            ("10:30", "11:00", 30),
        ]
        assert {(s["task_name"], s["notes"]) for s in spans} == {("cli task A", "late")}
        assert _task(run, "cli task A")["my_minutes"] == 60

    def test_a_block_is_cut_at_a_given_time_of_its_own_day(self, run, desk, base_url):
        (b,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        doc = json.loads(run("--json", "task", "span", "split", b, "--at", "10:12").stdout)
        assert doc["action"] == "task span split"
        assert [(x["start_time"], x["end_time"], x["minutes"]) for x in doc["spans"]] == [
            ("10:00", "10:12", 12),
            ("10:12", "11:00", 48),
        ]
        assert doc["spans"][0]["id"] == int(b[1:])

    def test_a_machine_span_is_cut_and_the_halves_keep_the_label_and_the_end(
        self, run, desk, base_url
    ):
        (m,) = _add(
            run, "cli task A", "--machine", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00",
            "--label", "1A",
        )  # fmt: skip
        out = run("task", "span", "split", m, "--at", "10:20").stdout.splitlines()
        assert out[0].startswith(f"split     {m} · from {MON} 10:00 to {MON} 10:20")
        assert out[1].endswith(f"from {MON} 10:20 to {MON} 11:00 · 0:40")
        spans = _spans(base_url)
        assert [(s["start"][11:16], s["end"][11:16]) for s in spans] == [
            ("10:00", "10:20"),
            ("10:20", "11:00"),
        ]
        assert {s["label"] for s in spans} == {"1A"}
        assert _task(run, "cli task A")["machine_minutes"] == 60

    def test_a_machine_span_can_be_named_with_machine_and_its_number(self, run, desk, base_url):
        (m,) = _add(
            run, "cli task A", "--machine", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00"
        )
        run("task", "span", "split", m[1:], "--machine")
        assert [s["start"][11:16] for s in _spans(base_url)] == ["10:00", "10:30"]

    def test_what_cannot_be_cut_exits_1_and_changes_nothing(self, run, desk, base_url):
        (b,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        (hours,) = _add(run, "cli task B", "--hours", "2", "--on", TUE)
        before = _spans(base_url)
        for argv, words in [
            ([b, "--at", "11:00"], "is not inside the block"),
            ([b, "--at", "09:00"], "is not inside the block"),
            ([hours], "has no times to cut"),
        ]:
            r = run("task", "span", "split", *argv, check=False)
            assert r.returncode == 1, (argv, r.stderr)
            assert words in r.stderr, (argv, r.stderr)
        assert _spans(base_url) == before

    @pytest.mark.parametrize(
        ("ident", "words"), [("b99999", "not found"), ("m99999", "no machine")]
    )
    def test_an_unknown_id_exits_1_and_takes_no_backup(self, run, desk, ident, words):
        r = run("--target", "prod", "task", "span", "split", ident, check=False)
        assert r.returncode == 1 and words in r.stderr
        assert not (run.backups / "prod").exists()

    def test_a_cut_on_prod_takes_its_own_backup_each_time(self, run, desk, base_url):
        (b,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        prod = run.backups / "prod"
        run("--target", "prod", "task", "span", "split", b)
        assert len(list(prod.glob("kronos_backup_*.json"))) == 1
        run("--target", "prod", "task", "span", "split", b)
        assert len(list(prod.glob("kronos_backup_*.json"))) == 2
        assert len(_spans(base_url)) == 3

    def test_a_dry_run_sends_nothing(self, run, desk, base_url):
        (b,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        before = _spans(base_url)
        out = run("--dry-run", "task", "span", "split", b, "--at", "10:30").stdout
        assert f"dry-run  POST /api/freelance/blocks/{b[1:]}/split" in out
        assert f'"at": "{MON}T10:30"' in out
        assert _spans(base_url) == before


class TestRemovingATask:
    def _desk_with_time(self, run, base_url) -> dict:
        (own,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        (shared,) = _add(run, "cli task A", "--from", f"{MON}T12:00", "--to", f"{MON}T12:30")
        run("task", "adopt", shared, "cli task B", "--also")
        (machine,) = _add(
            run, "cli task A", "--machine", "--from", f"{MON}T14:00", "--to", f"{MON}T15:00"
        )
        return {"own": own, "shared": shared, "machine": machine}

    def test_it_takes_the_task_its_own_blocks_and_machine_spans_and_says_so(
        self, run, desk, base_url
    ):
        ids = self._desk_with_time(run, base_url)
        out = run("task", "rm", "cli task A").stdout.strip()
        assert out == (
            "removed   task cli task A with 1 block (1:00), 1 machine span; "
            "1 shared block stays on the other tasks"
        )
        assert [t["name"] for t in httpx.get(f"{base_url}/api/freelance/tasks").json()] == [
            "cli task B"
        ]
        assert [s["id"] for s in _spans(base_url)] == [ids["shared"]]
        b = _task(run, "cli task B")
        assert (b["my_minutes"], [x["task_name"] for x in b["blocks"]]) == (30, ["cli task B"])

    def test_json_names_what_went(self, run, desk, base_url):
        self._desk_with_time(run, base_url)
        doc = json.loads(run("--json", "task", "rm", "cli task A").stdout)
        assert doc == {
            "action": "task rm",
            "task": "cli task A",
            "removed": {
                "blocks": 1,
                "block_minutes": 60,
                "machine_spans": 1,
                "shared_blocks_kept": 1,
            },
        }

    def test_a_dry_run_says_what_would_go_and_removes_nothing(self, run, desk, base_url):
        self._desk_with_time(run, base_url)
        before = httpx.get(f"{base_url}/api/freelance/tasks?state=all").json()
        out = run("--dry-run", "task", "rm", "cli task A").stdout
        assert "dry-run  DELETE /api/freelance/tasks/" in out
        assert "would remove  cli task A with 1 block (1:00), 1 machine span; 1 shared block" in out
        doc = json.loads(run("--json", "--dry-run", "task", "rm", "cli task A").stdout)
        assert doc["dry_run"] is True and doc["removes"]["blocks"] == 1
        assert doc["request"]["method"] == "DELETE"
        assert httpx.get(f"{base_url}/api/freelance/tasks?state=all").json() == before

    def test_on_prod_it_takes_its_own_backup_that_still_holds_the_task(self, run, desk, base_url):
        self._desk_with_time(run, base_url)
        run("--target", "prod", "task", "rm", "cli task A")
        (snapshot,) = (run.backups / "prod").glob("kronos_backup_*.json")
        saved = json.loads(snapshot.read_text("utf-8"))
        assert len(saved["freelance_machine_spans"]) == 1  # taken before the delete
        assert len(saved["freelance_blocks"]) == 2

    def test_an_unknown_task_exits_1_and_takes_no_backup(self, run, desk):
        r = run("--target", "prod", "task", "rm", "nope", check=False)
        assert r.returncode == 1 and "no task named 'nope'" in r.stderr
        assert not (run.backups / "prod").exists()


class TestTheClientTimer:
    def test_it_is_set_shows_the_gap_and_is_cleared(self, run, desk, base_url):
        run("task", "span", "add", "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        out = run("task", "client", MON, "1:38").stdout
        assert out.strip() == f"client    {MON} {SOURCE} · typed 1:38, mine 1:00, gap +38 min"
        day = run("task", "day", MON).stdout
        assert f"client timer  {MON}  {SOURCE}  typed 1:38, mine 1:00, gap +38 min" in day
        assert _week(run, MON)["client_timer"][0]["gap"] == 38

        run("task", "client", MON, "0:45")
        assert "gap -15 min" in run("task", "day", MON).stdout

        cleared = run("task", "client", MON, "none").stdout
        assert cleared.strip() == f"client    {MON} {SOURCE} · typed -, mine 1:00"
        assert _week(run, MON)["client_timer"] == []
        assert "client timer" not in run("task", "day", MON).stdout

    def test_with_two_sources_with_projects_it_needs_a_source(self, run, desk, base_url):
        httpx.post(
            f"{base_url}/api/freelance/sources",
            json={"name": OTHER, "hourly_rate": 30, "currency": "EUR"},
        )
        run("project", "new", "Other Reviews", "--source", OTHER, "--from", "2024-01-01")
        bad = run("task", "client", MON, "1:00", check=False)
        assert bad.returncode == 2 and "add --source" in bad.stderr
        assert httpx.get(f"{base_url}/api/freelance/client-timer").json() == []
        ok = run("task", "client", MON, "1:00", "--source", OTHER.lower()).stdout
        assert f"client    {MON} {OTHER} · typed 1:00" in ok
        unknown = run("task", "client", MON, "1:00", "--source", "Nobody", check=False)
        assert unknown.returncode == 1 and "no income source named 'Nobody'" in unknown.stderr

    def test_a_total_that_is_not_h_mm_exits_2(self, run, desk):
        bad = run("task", "client", MON, "98", check=False)
        assert bad.returncode == 2 and "as h:mm or none" in bad.stderr


class TestDryRun:
    def test_no_write_sends_anything(self, run, desk, base_url):
        (b,) = _add(run, "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        (m,) = _add(
            run, "cli task A", "--machine", "--from", f"{MON}T12:00", "--to", f"{MON}T13:00"
        )
        run("task", "client", MON, "2:00")
        before = (
            _spans(base_url),
            httpx.get(f"{base_url}/api/freelance/client-timer").json(),
            httpx.get(f"{base_url}/api/freelance/tasks?state=all").json(),
        )
        writes = [
            ("task", "span", "add", "cli task B", "--from", f"{TUE}T09:00", "--to", f"{TUE}T10:00"),
            ("task", "span", "add", "cli task B", "--from", f"{TUE}T23:00", "--to", f"{WED}T00:30"),
            ("task", "span", "add", "cli task B", "--hours", "2", "--on", TUE),
            (
                "task",
                "span",
                "add",
                "cli task B",
                "--machine",
                "--from",
                f"{TUE}T09:00",
                "--to",
                f"{TUE}T10:00",
            ),  # fmt: skip
            ("task", "span", "move", b, "--to", "11:30"),
            ("task", "span", "move", m, "--to", f"{MON}T14:00"),
            ("task", "span", "kind", b, "machine"),
            ("task", "span", "kind", m, "you"),
            ("task", "span", "rm", b),
            ("task", "span", "rm", m),
            ("task", "adopt", b, "cli task B"),
            ("task", "adopt", b, "--off"),
            ("task", "span", "split", b),
            ("task", "span", "split", m, "--at", "12:30"),
            ("task", "rm", "cli task A"),
            ("task", "client", MON, "none"),
            ("task", "client", TUE, "1:00"),
        ]
        for argv in writes:
            out = run("--dry-run", *argv).stdout
            assert "dry-run  " in out, argv
            assert re.search(r"dry-run  (POST|PUT|DELETE) /api/freelance/", out), argv
            for doc in _documents(run("--json", "--dry-run", *argv).stdout):
                assert doc["dry_run"] is True, argv
                for request in doc.get("requests") or [doc["request"]]:
                    assert request["method"] in ("POST", "PUT", "DELETE"), argv
        after = (
            _spans(base_url),
            httpx.get(f"{base_url}/api/freelance/client-timer").json(),
            httpx.get(f"{base_url}/api/freelance/tasks?state=all").json(),
        )
        assert after == before

    def test_json_dry_run_of_a_cut_across_midnight_is_one_document(self, run, desk):
        out = run(
            "--json", "--dry-run", "task", "span", "add", "cli task A",
            "--from", f"{MON}T23:10", "--to", f"{TUE}T00:40",
        ).stdout  # fmt: skip
        doc = json.loads(out)
        assert doc["dry_run"] is True
        # one request: the server cuts it at midnight, in one transaction
        assert doc["request"]["path"].endswith("/my-time")
        assert doc["request"]["body"] == {
            "start": f"{MON}T23:10",
            "end": f"{TUE}T00:40",
            "share": False,
            "notes": None,
        }

    def test_a_cut_across_midnight_prints_one_request(self, run, desk):
        out = run(
            "--dry-run", "task", "span", "add", "cli task A",
            "--from", f"{MON}T23:10", "--to", f"{TUE}T00:40",
        ).stdout  # fmt: skip
        assert out.count("dry-run  POST /api/freelance/tasks/") == 1 and "/my-time" in out
        assert f'"start": "{MON}T23:10"' in out and f'"end": "{TUE}T00:40"' in out

    def test_a_dry_run_on_prod_takes_no_backup(self, run, desk):
        run(
            "--target", "prod", "--dry-run", "task", "span", "add", "cli task A",
            "--from", f"{MON}T10:00", "--to", f"{MON}T11:00",
        )  # fmt: skip
        run("--target", "prod", "--dry-run", "task", "span", "rm", "b99999", check=False)
        assert not (run.backups / "prod").exists()


class TestTheSafetyBackupOnProd:
    def test_an_addition_reuses_a_fresh_backup_and_a_change_takes_its_own(
        self, run, desk, base_url
    ):
        prod = run.backups / "prod"
        assert not prod.exists()
        first = run(
            "--target", "prod", "task", "span", "add", "cli task A",
            "--from", f"{MON}T10:00", "--to", f"{MON}T11:00",
        )  # fmt: skip
        (snapshot,) = prod.glob("kronos_backup_*.json")
        assert f"backup  {snapshot}" in first.stdout and "less than" not in first.stdout
        before = json.loads(snapshot.read_text("utf-8"))
        assert "freelance_timers" not in before  # taken before the write
        assert all(not b.get("task_id") for b in before.get("freelance_blocks", []))
        taken = snapshot.stat().st_mtime_ns

        second = run(
            "--target", "prod", "task", "span", "add", "cli task A", "--machine",
            "--from", f"{MON}T12:00", "--to", f"{MON}T13:00",
        )  # fmt: skip
        assert f"backup  {snapshot} (taken less than 10 min ago)" in second.stdout
        assert list(prod.glob("kronos_backup_*.json")) == [snapshot]  # still one file
        # A POST that closes or changes something is not an addition: it takes its own.
        run("--target", "prod", "task", "submit", "cli task B", "--on", MON)
        assert len(list(prod.glob("kronos_backup_*.json"))) == 2
        run("--target", "prod", "task", "reopen", "cli task B")
        assert len(list(prod.glob("kronos_backup_*.json"))) == 3
        # A write that changes what is stored must find it in a snapshot of its own.
        moved = run(
            "--target", "prod", "task", "span", "move",
            "b" + _spans(base_url)[0]["id"][1:], "--to", "10:30",
        )  # fmt: skip
        assert "less than" not in moved.stdout
        files = sorted(prod.glob("kronos_backup_*.json"))
        assert len(files) == 4
        newest = json.loads(max(files, key=lambda p: p.stat().st_mtime_ns).read_text("utf-8"))
        assert len(newest["freelance_machine_spans"]) == 1  # it holds the span added before it
        removed = run("--target", "prod", "task", "span", "rm", _spans(base_url)[0]["id"])
        assert "less than" not in removed.stdout
        assert len(list(prod.glob("kronos_backup_*.json"))) == 5
        assert snapshot.stat().st_mtime_ns == taken
        assert len(_spans(base_url)) == 1  # the writes were made: two added, one removed

    def test_a_json_run_names_the_reused_backup(self, run, desk):
        prod = run.backups / "prod"
        run(
            "--target", "prod", "task", "span", "add", "cli task A",
            "--from", f"{MON}T10:00", "--to", f"{MON}T11:00",
        )  # fmt: skip
        (snapshot,) = prod.glob("kronos_backup_*.json")
        out = json.loads(
            run(
                "--target", "prod", "--json", "task", "span", "add", "cli task A", "--machine",
                "--from", f"{MON}T12:00", "--to", f"{MON}T13:00",
            ).stdout
        )  # fmt: skip
        assert out["backup"] == str(snapshot)

    def test_an_old_backup_is_not_reused(self, run, desk):
        prod = run.backups / "prod"
        prod.mkdir(parents=True)
        old = prod / "kronos_backup_2026-11-01T10-00-00Z.json"
        old.write_text("{}")
        run(
            "--target", "prod", "task", "span", "add", "cli task A",
            "--from", f"{MON}T10:00", "--to", f"{MON}T11:00",
        )  # fmt: skip
        assert len(list(prod.glob("kronos_backup_*.json"))) == 2

    def test_int_and_local_take_none(self, run, desk):
        run("--target", "int", "task", "span", "add", "cli task A", "--hours", "1", "--on", MON)
        run("task", "span", "add", "cli task A", "--hours", "1", "--on", TUE)
        assert not run.backups.exists() or not list(run.backups.rglob("*.json"))


class TestWhatTheGuideSaysIsTrue:
    def test_the_refusals_of_its_table(self, run, desk, base_url):
        # a plan after the moment of submission, and a moment to come that cannot be submitted at
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        run(
            "task",
            "span",
            "add",
            "cli task A",
            "--from",
            f"{tomorrow}T10:00",
            "--to",
            f"{tomorrow}T11:00",
        )
        plans = run("task", "submit", "cli task A", check=False)
        assert plans.returncode == 1 and "has planned blocks after it" in plans.stderr
        future = run("task", "submit", "cli task A", "--at", f"{tomorrow}T12:00", check=False)
        assert future.returncode == 1 and "has not happened yet" in future.stderr
        assert _task(run, "cli task A")["state"] == "open"

    def test_a_block_of_mine_dated_ahead_is_a_plan_on_an_open_task_and_refused_on_a_submitted_one(
        self, run, desk, base_url
    ):
        """The guide says so: an open task takes time ahead of now as a plan, once submitted it
        takes nothing after its submission; a block with no task is stored as typed."""
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        r = run(
            "task", "span", "add", "cli task B", "--from", f"{tomorrow}T10:00",
            "--to", f"{tomorrow}T11:00",
        )  # fmt: skip
        assert "· planned" in r.stdout
        run("task", "span", "rm", f"b{_spans(base_url, tomorrow, tomorrow)[0]['id'][1:]}")
        run("task", "submit", "cli task B", "--at", f"{YESTERDAY}T12:00")
        late = run(
            "task", "span", "add", "cli task B", "--from", f"{tomorrow}T10:00",
            "--to", f"{tomorrow}T11:00", check=False,
        )  # fmt: skip
        assert late.returncode == 1
        assert f"was submitted at {YESTERDAY} 12:00: this is after it" in late.stderr
        source = next(
            s["id"]
            for s in httpx.get(f"{base_url}/api/freelance/sources").json()
            if s["name"] == SOURCE
        )
        made = httpx.post(
            f"{base_url}/api/freelance/blocks",
            json={
                "date": tomorrow,
                "source_id": source,
                "start_time": "10:00",
                "end_time": "11:00",
            },
        )
        assert made.status_code == 201, made.text

    def test_a_span_with_no_minute_to_keep_is_a_usage_error(self, run, desk):
        r = run(
            "task", "span", "add", "cli task B", "--from", f"{MON}T23:59",
            "--to", f"{TUE}T00:00", check=False,
        )  # fmt: skip
        assert r.returncode == 2 and "leaves no minute to keep" in r.stderr

    def test_a_task_with_time_is_not_deleted(self, run, desk, base_url):
        run("task", "span", "add", "cli task A", "--from", f"{MON}T10:00", "--to", f"{MON}T11:00")
        tid = _task(run, "cli task A")["id"]
        r = httpx.delete(f"{base_url}/api/freelance/tasks/{tid}")
        assert r.status_code == 409
        assert r.json()["detail"] == "this task has time logged to it; it cannot be deleted"

    def test_guide_prints_the_file(self, run):
        out = run("guide").stdout
        assert out.strip() == (REPO_ROOT / "docs" / "AGENT_GUIDE.md").read_text("utf-8").strip()
        assert out.startswith("# Kronos for agents")
        assert run("--json", "guide").stdout.startswith("# Kronos for agents")

    def test_every_command_line_in_the_guide_parses(self):
        spec = importlib.util.spec_from_file_location(
            "kronos_cli_guide", REPO_ROOT / "bin" / "kronos.py"
        )
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        text = (REPO_ROOT / "docs" / "AGENT_GUIDE.md").read_text("utf-8")
        blocks = re.findall(r"```[a-z]*\n(.*?)```", text, flags=re.S)
        lines = [
            line.strip()
            for block in blocks
            for line in block.splitlines()
            if line.strip().startswith("python bin/kronos.py")
        ]
        # The synopsis line is a template, not a command.
        commands = [x for x in lines if "<command>" not in x]
        assert len(lines) - len(commands) == 1
        assert len(commands) == 36  # counted by hand: a guide that lost a block fails here
        funcs = set()
        for line in commands:
            argv = shlex.split(line, comments=True)[2:]
            args = cli.build_parser().parse_args(argv)  # a flag that does not exist exits 2
            assert callable(args.func), line
            funcs.add(args.func)
        assert {
            cli.cmd_task_list,
            cli.cmd_project_list,
            cli.cmd_task_span,
            cli.cmd_task_adopt,
            cli.cmd_task_day,
            cli.cmd_task_week,
            cli.cmd_task_client,
            cli.cmd_task_new,
            cli.cmd_task_start,
            cli.cmd_task_submit,
            cli.cmd_task_rm,
        } <= funcs
        spans = [
            x
            for x in commands
            if shlex.split(x, comments=True)[3:5] in (["span", "add"], ["span", "move"])
            or shlex.split(x, comments=True)[3:5] in (["span", "rm"], ["adopt", "b5"])
        ]
        assert len(spans) == 13  # six add, two move, one rm, four adopt
        words = [shlex.split(x, comments=True) for x in commands]
        assert len([w for w in words if w[3:5] == ["span", "split"]]) == 3
        assert len([w for w in words if w[3:5] == ["span", "kind"]]) == 2
        assert len([w for w in words if w[3:4] == ["rm"]]) == 2  # `task rm`, plain and --dry-run

    def test_the_guide_check_can_fail(self):
        spec = importlib.util.spec_from_file_location(
            "kronos_cli_guide2", REPO_ROOT / "bin" / "kronos.py"
        )
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        bad = shlex.split("python bin/kronos.py task span add 'task A' --from 10:00 --until 11:00")
        with pytest.raises(SystemExit) as exc:
            cli.build_parser().parse_args(bad[2:])
        assert exc.value.code == 2


class TestPlanningAhead:
    """An agent plans tomorrow: the block says planned, counts nothing, and is a block like any
    other once its time comes."""

    def test_a_plan_is_written_listed_apart_and_counts_nothing(self, run, desk, base_url):
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        out = run(
            "task", "span", "add", "cli task A", "--from", f"{tomorrow}T09:00",
            "--to", f"{tomorrow}T11:00",
        ).stdout  # fmt: skip
        assert re.search(
            rf"added     b\d+ · cli task A · {tomorrow} 09:00-11:00 · 2:00 · planned", out
        )
        run(
            "task", "span", "add", "cli task A", "--machine", "--label", "1A",
            "--from", f"{tomorrow}T10:00", "--to", f"{tomorrow}T12:00",
        )  # fmt: skip
        a = _task(run, "cli task A")
        assert (a["my_minutes"], a["machine_minutes"], a["task_minutes"]) == (0, 0, 0)
        assert (a["planned_my_minutes"], a["planned_machine_minutes"]) == (120, 120)
        line = run("task").stdout
        assert (
            "task 0:00 (mine 0:00, machine 0:00)" in line
            and "planned mine 2:00, machine 2:00" in line
        )
        day = run("task", "day", tomorrow).stdout
        assert f"{tomorrow}  my clock 0:00 · planned 2:00" in day
        assert "planned  " in day and "my clock   CLI Spans Co  0:00, planned 2:00" in day
        assert "mine 0:00, machine 0:00, planned mine 2:00, machine 2:00" in day
        doc = json.loads(run("--json", "task", "day", tomorrow).stdout)
        assert doc["totals"]["clock"] == {SOURCE: 0} and doc["totals"]["planned"] == {SOURCE: 120}
        assert [s["planned"] for s in doc["spans"]] == [True, True]
        shown = run("task", "show", "cli task A").stdout
        assert f"| {tomorrow} | 09:00 | 11:00 | me planned | 120 |  |" in shown

    def test_a_plan_can_be_moved_and_removed_and_blocks_the_submission_until_it_is_gone(
        self, run, desk, base_url
    ):
        tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        (b,) = _add(run, "cli task A", "--from", f"{tomorrow}T09:00", "--to", f"{tomorrow}T10:00")
        moved = run("task", "span", "move", b, "--to", "10:30").stdout
        assert moved.strip().endswith("1:30 · planned")
        refused = run("task", "submit", "cli task A", check=False)
        assert refused.returncode == 1 and "has planned blocks after it" in refused.stderr
        run("task", "span", "rm", b)
        assert "[submitted]" in run("task", "submit", "cli task A").stdout

    def test_a_block_that_straddles_now_says_how_much_of_it_counts(self, run, desk, base_url):
        stamp = httpx.get(f"{base_url}/api/freelance/bench").json()["now"]  # the server's clock
        now = datetime.datetime.fromisoformat(stamp)
        if now.hour in (0, 23):  # a span over a midnight is two blocks: not what this looks at
            pytest.skip("too near midnight for one block to hold the span")
        start = now - datetime.timedelta(hours=1)
        end = now + datetime.timedelta(hours=1)
        run(
            "task", "span", "add", "cli task A", "--from", start.strftime("%Y-%m-%dT%H:%M"),
            "--to", end.strftime("%Y-%m-%dT%H:%M"),
        )  # fmt: skip
        a = _task(run, "cli task A")
        assert 59 <= a["my_minutes"] <= 61 and 59 <= a["planned_my_minutes"] <= 61
        assert "so far" in run("task", "day", now.date().isoformat()).stdout


class TestTheLiveCommandsAreGone:
    @pytest.mark.parametrize("name", ["here", "leave", "machine"])
    def test_they_exit_2_with_one_line_saying_what_to_use(self, run, desk, base_url, name):
        r = run("task", name, "cli task A", "--at", "10:00", check=False)
        assert r.returncode == 2
        assert r.stderr.startswith(f"kronos: `task {name}` is gone: ")
        assert "`task span add" in r.stderr and len(r.stderr.strip().splitlines()) == 1
        assert _spans(base_url) == []
