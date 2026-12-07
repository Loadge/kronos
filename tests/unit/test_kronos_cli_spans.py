"""Unit tests for the commands of bin/kronos.py that write and read back time of the past: the
parts that need no server.

A span cut at midnight, a span id, a span as a line, what a list of spans adds up to, the safety
backup that a run reuses, and the parser of each command. Every expected value is counted by hand.
"""

from __future__ import annotations

import argparse
import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("kronos_cli_spans", REPO / "bin" / "kronos.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


k = _load()


class TestSplitDays:
    def test_a_span_inside_one_day_is_one_block(self):
        assert k.split_days("2026-11-24T19:07", "2026-11-24T19:16") == [
            ("2026-11-24", "19:07", "19:16")
        ]

    def test_across_one_midnight_it_is_two_and_the_first_ends_at_2359(self):
        assert k.split_days("2026-11-24T23:10", "2026-11-25T00:40") == [
            ("2026-11-24", "23:10", "23:59"),
            ("2026-11-25", "00:00", "00:40"),
        ]

    def test_across_two_midnights_the_day_between_is_whole(self):
        assert k.split_days("2026-11-24T22:00", "2026-11-26T01:30") == [
            ("2026-11-24", "22:00", "23:59"),
            ("2026-11-25", "00:00", "23:59"),
            ("2026-11-26", "00:00", "01:30"),
        ]

    def test_ending_at_midnight_sharp_leaves_no_empty_block(self):
        assert k.split_days("2026-11-24T22:00", "2026-11-25T00:00") == [
            ("2026-11-24", "22:00", "23:59")
        ]

    def test_across_a_month_end(self):
        assert k.split_days("2026-11-30T23:00", "2026-12-01T00:10") == [
            ("2026-11-30", "23:00", "23:59"),
            ("2026-12-01", "00:00", "00:10"),
        ]

    @pytest.mark.parametrize(
        ("start", "end"),
        [
            ("2026-11-24T10:00", "2026-11-24T10:00"),
            ("2026-11-24T10:00", "2026-11-24T09:59"),
            ("2026-11-25T00:30", "2026-11-24T23:10"),
        ],
    )
    def test_an_end_not_after_the_start_exits_2(self, start, end):
        with pytest.raises(k.Fail) as exc:
            k.split_days(start, end)
        assert exc.value.code == k.EXIT_USAGE
        assert f"--to ({end}) must be after --from ({start})" in str(exc.value)


class TestSpanRef:
    @pytest.mark.parametrize(
        ("raw", "want"),
        [("b12", ("b", 12)), ("m7", ("m", 7)), (" B3 ", ("b", 3)), ("M100", ("m", 100))],
    )
    def test_reads(self, raw, want):
        assert k.span_ref(raw) == want

    @pytest.mark.parametrize("raw", ["", "12", "b", "x1", "b1x", "b-1", "b 1", "bm1"])
    def test_refuses(self, raw):
        with pytest.raises(k.Fail) as exc:
            k.span_ref(raw)
        assert exc.value.code == k.EXIT_USAGE
        assert "expected a span id like b12 or m7" in str(exc.value)


def _span(**over) -> dict:
    base = {
        "id": "b12",
        "kind": "me",
        "date": "2026-11-24",
        "start": "2026-11-24T19:07:00",
        "end": "2026-11-24T19:16:00",
        "minutes": 9,
        "counted_minutes": 9,
        "planned": False,
        "source_id": 1,
        "source_name": "Northwind",
        "project_name": "Reviews",
        "task_id": 1,
        "task_name": "task A",
        "label": None,
        "notes": None,
    }
    if "minutes" in over:  # what has been counted is all of it, unless the test says otherwise
        base["counted_minutes"] = over["minutes"]
    return {**base, **over}


class TestSpanLine:
    def test_a_block_of_mine(self):
        assert k.span_line(_span()) == "  b12  19:07-19:16  me        0:09  Northwind / task A"

    def test_a_block_with_a_note(self):
        assert k.span_line(_span(notes="late")) == (
            "  b12  19:07-19:16  me        0:09  Northwind / task A  · late"
        )

    def test_a_block_without_a_task(self):
        line = k.span_line(_span(id="b3", task_id=None, task_name=None, project_name=None))
        assert line == "   b3  19:07-19:16  me        0:09  Northwind / (no task)"

    def test_a_block_entered_as_hours_has_no_times(self):
        line = k.span_line(_span(id="b4", start=None, end=None, minutes=120))
        assert line == "   b4       -       me        2:00  Northwind / task A"

    def test_a_machine_span_across_midnight_shows_its_end_day(self):
        line = k.span_line(
            _span(
                id="m7",
                kind="machine",
                start="2026-11-24T20:28:00",
                end="2026-11-25T01:12:00",
                minutes=284,
                label="1A",
            )
        )
        assert line == "   m7  20:28-2026-11-25 01:12  machine   4:44  Northwind / task A  · 1A"

    def test_a_span_ahead_of_now_says_planned(self):
        line = k.span_line(
            _span(id="b9", date="2026-11-25", start="2026-11-25T10:00:00",
                  end="2026-11-25T11:00:00", minutes=60, counted_minutes=0, planned=True)
        )  # fmt: skip
        assert line == "   b9  10:00-11:00  me        1:00  planned  Northwind / task A"

    def test_a_span_that_straddles_now_says_how_much_has_come(self):
        line = k.span_line(
            _span(id="m3", kind="machine", start="2026-11-24T11:00:00", end="2026-11-24T14:00:00",
                  minutes=180, counted_minutes=60)
        )  # fmt: skip
        assert line == "   m3  11:00-14:00  machine   3:00  1:00 so far  Northwind / task A"

    def test_a_span_that_starts_on_another_day_than_its_date_says_so(self):
        line = k.span_line(
            _span(id="m9", kind="machine", date="2026-11-24", start="2026-11-23T22:00:00")
        )
        assert line.startswith("   m9  2026-11-23 22:00-2026-11-24 19:16  machine")

    def test_the_label_wins_over_a_note(self):
        assert k.span_line(_span(label="1B", notes="n")).endswith("  · 1B")


class TestSpanTotals:
    def test_my_clock_per_source_and_the_minutes_per_task(self):
        spans = [
            _span(id="b1", minutes=60),  # Northwind, task A: mine 60
            _span(id="b2", minutes=30, task_id=None, task_name=None, project_name=None),
            _span(id="b3", minutes=45, source_name="Southbank", task_name=None, project_name=None),
            _span(id="b4", minutes=15, task_name="task B"),
            _span(id="m1", kind="machine", minutes=284),  # machine of task A
            _span(id="m2", kind="machine", minutes=10, task_name="task B"),
            _span(id="m3", kind="machine", minutes=6),  # a second machine span of task A
        ]
        # my clock counts every block of mine, with or without a task, and no machine minute.
        none = {"planned_mine": 0, "planned_machine": 0}
        assert k.span_totals(spans) == {
            "clock": {"Northwind": 105, "Southbank": 45},
            "planned": {},
            "tasks": {
                "Reviews / task A": {"mine": 60, "machine": 290, **none},
                "Reviews / task B": {"mine": 15, "machine": 10, **none},
            },
        }

    def test_only_what_has_come_counts_and_what_is_ahead_is_added_apart(self):
        spans = [
            _span(id="b1", minutes=60),  # behind: 60
            _span(id="b2", minutes=120, counted_minutes=30),  # straddles now: 30 behind, 90 ahead
            _span(id="b3", minutes=60, counted_minutes=0, planned=True),  # ahead: 60
            _span(id="m1", kind="machine", minutes=100, counted_minutes=0, planned=True),
        ]
        assert k.span_totals(spans) == {
            "clock": {"Northwind": 90},
            "planned": {"Northwind": 150},
            "tasks": {
                "Reviews / task A": {
                    "mine": 90,
                    "machine": 0,
                    "planned_mine": 150,
                    "planned_machine": 100,
                }
            },
        }

    def test_nothing_adds_up_to_nothing(self):
        assert k.span_totals([]) == {"clock": {}, "planned": {}, "tasks": {}}


def _name(stamp: str, suffix: str = "") -> str:
    return f"kronos_backup_{stamp}Z{suffix}.json"


NOW = datetime(2026, 12, 2, 10, 5, 0, tzinfo=UTC)


class TestRecentBackup:
    def test_a_folder_that_does_not_exist_has_none(self, tmp_path):
        assert k.recent_backup(tmp_path / "nowhere", now=NOW) is None

    def test_an_empty_folder_has_none(self, tmp_path):
        assert k.recent_backup(tmp_path, now=NOW) is None

    def test_a_fresh_one_is_returned(self, tmp_path):
        fresh = tmp_path / _name("2026-12-02T10-00-00")  # five minutes before now
        fresh.write_text("{}")
        assert k.recent_backup(tmp_path, now=NOW) == fresh

    def test_an_old_one_is_not(self, tmp_path):
        (tmp_path / _name("2026-12-02T09-00-00")).write_text("{}")  # an hour before
        assert k.recent_backup(tmp_path, now=NOW) is None

    def test_the_limit_is_ten_minutes_exclusive(self, tmp_path):
        edge = tmp_path / _name("2026-12-02T09-55-01")  # 599 s before now
        edge.write_text("{}")
        assert k.recent_backup(tmp_path, now=NOW) == edge
        edge.rename(tmp_path / _name("2026-12-02T09-55-00"))  # exactly 600 s
        assert k.recent_backup(tmp_path, now=NOW) is None

    def test_a_backup_dated_after_now_is_not_reused(self, tmp_path):
        (tmp_path / _name("2026-12-02T10-30-00")).write_text("{}")
        assert k.recent_backup(tmp_path, now=NOW) is None

    def test_the_newest_one_decides_and_the_counter_suffix_is_read(self, tmp_path):
        (tmp_path / _name("2026-12-02T09-00-00")).write_text("{}")
        (tmp_path / _name("2026-12-02T10-01-00")).write_text("{}")
        newest = tmp_path / _name("2026-12-02T10-03-00", "-2")
        newest.write_text("{}")
        assert k.recent_backup(tmp_path, now=NOW) == newest

    def test_files_of_another_shape_are_ignored_even_when_newer(self, tmp_path):
        old = tmp_path / _name("2026-12-02T09-00-00")
        old.write_text("{}")
        (tmp_path / "kronos_backup_prod_2026-12-02.json").write_text("{}")
        (tmp_path / "notes.json").write_text("{}")
        (tmp_path / (_name("2026-12-02T10-04-00") + ".part")).write_text("{}")
        (tmp_path / "kronos_backup_2026-12-02T10-04-00.json").write_text("{}")  # no Z
        (tmp_path / _name("2026-12-02T10-04-30")[:-5]).mkdir()  # a folder, not a file
        (tmp_path / _name("2026-12-02T10-04-40")).mkdir()
        assert k.recent_backup(tmp_path, now=NOW) is None
        fresh = tmp_path / _name("2026-12-02T10-02-00")
        fresh.write_text("{}")
        assert k.recent_backup(tmp_path, now=NOW) == fresh

    def test_without_now_it_reads_the_clock(self, tmp_path):
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%S")
        made = tmp_path / _name(stamp)
        made.write_text("{}")
        assert k.recent_backup(tmp_path) == made


def parse(*argv: str) -> argparse.Namespace:
    return k.build_parser().parse_args(list(argv))


class TestParser:
    def test_span_add_a_timed_block(self):
        a = parse(
            "task", "span", "add", "task A", "--from", "2026-11-24T23:10", "--to", "00:40",
            "--note", "late",
        )  # fmt: skip
        assert a.func is k.cmd_task_span
        assert (a.what, a.ref, a.start, a.end, a.note) == (
            "add", "task A", "2026-11-24T23:10", "00:40", "late"
        )  # fmt: skip
        assert (a.machine, a.hours, a.on, a.label) == (False, None, None, None)

    def test_span_add_a_machine_span(self):
        a = parse(
            "task", "span", "add", "task A", "--machine", "--from", "20:28", "--to", "01:12",
            "--label", "1A", "--project", "Reviews",
        )  # fmt: skip
        assert a.machine is True
        assert (a.label, a.project) == ("1A", "Reviews")

    def test_span_add_hours_on_a_day(self):
        a = parse("task", "span", "add", "task B", "--hours", "2", "--on", "2026-11-26")
        assert (a.hours, a.on, a.start, a.end) == (2.0, "2026-11-26", None, None)

    def test_span_move_and_rm(self):
        m = parse("task", "span", "move", "b1", "--to", "19:20")
        assert (m.func, m.what, m.ref, m.start, m.end) == (
            k.cmd_task_span,
            "move",
            "b1",
            None,
            "19:20",
        )
        assert parse("task", "span", "move", "m1", "--from", "20:00").start == "20:00"
        r = parse("task", "span", "rm", "b4")
        assert (r.what, r.ref) == ("rm", "b4")

    def test_span_takes_flags_before_or_after(self):
        a = parse("--target", "prod", "--dry-run", "task", "span", "rm", "b4", "--json")
        assert (a.target, a.dry_run, a.json) == ("prod", True, True)
        b = parse("task", "span", "rm", "b4", "--target", "int", "--dry-run")
        assert (b.target, b.dry_run) == ("int", True)

    @pytest.mark.parametrize(
        "argv",
        [
            ["task", "span", "swap", "b1"],
            ["task", "span", "add", "task A", "--end-source", "file"],  # no end has a source
            ["task", "span", "add"],
            ["task", "span"],
        ],
    )
    def test_span_refuses_a_bad_call(self, argv):
        with pytest.raises(SystemExit) as exc:
            parse(*argv)
        assert exc.value.code == 2

    def test_span_kind(self):
        a = parse("task", "span", "kind", "b12", "machine", "--task", "task B")
        assert (a.func, a.what, a.ref, a.becomes, a.task) == (
            k.cmd_task_span, "kind", "b12", "machine", "task B"
        )  # fmt: skip
        assert parse("task", "span", "kind", "m7", "you").becomes == "you"
        assert parse("--target", "int", "task", "span", "kind", "m7", "you").target == "int"

    def test_adopt(self):
        a = parse("task", "adopt", "b5", "task B")
        assert (a.func, a.id, a.name, a.off) == (k.cmd_task_adopt, "b5", "task B", False)
        o = parse("task", "adopt", "b5", "--off")
        assert (o.id, o.name, o.off) == ("b5", None, True)
        assert parse("task", "adopt", "b5", "task B", "--project", "Reviews").project == "Reviews"

    def test_day_and_week_take_an_optional_date(self):
        d = parse("task", "day", "2026-12-02")
        assert (d.func, d.date) == (k.cmd_task_day, "2026-12-02")
        assert parse("task", "day").date is None
        w = parse("--json", "task", "week", "2026-12-02")
        assert (w.func, w.date, w.json) == (k.cmd_task_week, "2026-12-02", True)
        assert parse("task", "week").date is None

    def test_client(self):
        c = parse("task", "client", "2026-11-24", "1:38", "--source", "Northwind")
        assert (c.func, c.date, c.total, c.source) == (
            k.cmd_task_client, "2026-11-24", "1:38", "Northwind"
        )  # fmt: skip
        assert parse("task", "client", "2026-11-24", "none").source is None
        with pytest.raises(SystemExit):
            parse("task", "client", "2026-11-24")

    def test_guide(self):
        assert parse("guide").func is k.cmd_guide

    def test_span_split(self):
        s = parse("task", "span", "split", "b12", "--at", "10:30")
        assert (s.func, s.what, s.ref, s.at, s.machine) == (
            k.cmd_task_span, "split", "b12", "10:30", False
        )  # fmt: skip
        assert parse("task", "span", "split", "m7").at is None
        assert parse("task", "span", "split", "7", "--machine").machine is True

    def test_rm_takes_a_name_and_flags_before_or_after(self):
        r = parse("task", "rm", "task A", "--project", "Reviews", "--dry-run", "--json")
        assert (r.func, r.name, r.project, r.dry_run, r.json) == (
            k.cmd_task_rm, "task A", "Reviews", True, True
        )  # fmt: skip
        assert parse("--target", "prod", "task", "rm", "task A").target == "prod"
        with pytest.raises(SystemExit) as exc:
            parse("task", "rm")
        assert exc.value.code == 2


class TestWhatDeletingATaskTakes:
    def _task(self, **extra) -> dict:
        own = {"id": 1, "minutes": 60, "task_name": "task A", "also": []}
        shared = {
            "id": 2,
            "minutes": 30,
            "task_name": "task A",
            "also": [{"task_id": 9, "task_name": "task B"}],
        }
        second_of = {"id": 3, "minutes": 15, "task_name": "task B", "also": []}
        return {
            "name": "task A",
            "blocks": [own, shared, second_of],
            "machine_spans": [{"id": 4}, {"id": 5}],
            **extra,
        }

    def test_blocks_of_its_own_machine_spans_and_the_shared_ones_that_stay(self):
        assert k._what_goes_with(self._task()) == {
            "blocks": 1,
            "block_minutes": 60,
            "machine_spans": 2,
            "shared_blocks_kept": 2,
        }

    def test_the_sentence(self):
        what = k._what_goes_with(self._task())
        assert k._goes_text(what) == (
            "1 block (1:00), 2 machine spans; 2 shared blocks stay on the other tasks"
        )

    def test_a_task_with_nothing(self):
        what = k._what_goes_with({"name": "task A", "blocks": [], "machine_spans": []})
        assert k._goes_text(what) == "0 blocks (0:00), 0 machine spans"


class _NoServer:
    """A context that must not be touched: these refusals come before any request."""

    def __getattr__(self, name):
        raise AssertionError(f"the command reached for ctx.{name}")


class TestRefusalsBeforeAnyRequest:
    def test_adopt_a_machine_span(self):
        with pytest.raises(k.Fail) as exc:
            k.cmd_task_adopt(_NoServer(), parse("task", "adopt", "m1", "task A"))
        assert exc.value.code == k.EXIT_USAGE
        assert "only a block of mine is adopted" in str(exc.value)

    @pytest.mark.parametrize(
        ("argv", "words"),
        [
            (["b1"], "or --off"),
            (["b1", "--also"], "--also goes with the task"),
            (["b1", "task A", "--off", "--also"], "--also goes with the task"),
        ],
    )
    def test_adopt_needs_a_task_or_off_and_also_only_with_a_task(self, argv, words):
        with pytest.raises(k.Fail) as exc:
            k.cmd_task_adopt(_NoServer(), parse("task", "adopt", *argv))
        assert exc.value.code == k.EXIT_USAGE
        assert words in str(exc.value)

    def test_move_needs_an_end_to_move(self):
        with pytest.raises(k.Fail) as exc:
            k.cmd_task_span(_NoServer(), parse("task", "span", "move", "b1"))
        assert exc.value.code == k.EXIT_USAGE
        assert "give --from, --to or both" in str(exc.value)

    def test_move_with_a_bad_id(self):
        with pytest.raises(k.Fail) as exc:
            k.cmd_task_span(_NoServer(), parse("task", "span", "move", "7", "--to", "10:00"))
        assert exc.value.code == k.EXIT_USAGE

    @pytest.mark.parametrize(
        ("argv", "words"),
        [
            (["7"], "expected a span id like b12 or m7"),
            (["b7", "--machine"], "--machine goes with a machine span"),
            (["b7", "--to", "10:00"], "split takes --at"),
        ],
    )
    def test_split_refusals_come_before_any_request(self, argv, words):
        with pytest.raises(k.Fail) as exc:
            k.cmd_task_span(_NoServer(), parse("task", "span", "split", *argv))
        assert exc.value.code == k.EXIT_USAGE
        assert words in str(exc.value)

    @pytest.mark.parametrize("total", ["98", "1.38", "1:7", "abc", "1:60", ""])
    def test_client_total_must_be_h_mm_or_none(self, total):
        with pytest.raises(k.Fail) as exc:
            k.cmd_task_client(_NoServer(), parse("task", "client", "2026-11-24", total))
        assert exc.value.code == k.EXIT_USAGE
        assert "as h:mm or none" in str(exc.value)


class TestTheGuideCommand:
    def test_it_prints_the_guide_file(self, capsys):
        assert k.cmd_guide(_NoServer(), None) == k.EXIT_OK
        out = capsys.readouterr().out
        assert out.strip() == (REPO / "docs" / "AGENT_GUIDE.md").read_text("utf-8").strip()
        assert out.startswith("# Kronos for agents")
