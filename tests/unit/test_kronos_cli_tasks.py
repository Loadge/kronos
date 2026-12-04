"""Unit tests for the task and project commands of bin/kronos.py: the parts that need no server.

A moment as an argument, minutes as h:mm, the log as a table, the line that sums a task up, the
rule a command builds, and the parser: the rule's hours must not collide with ``--target``.
"""

from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("kronos_cli_tasks", REPO / "bin" / "kronos.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


k = _load()
TODAY = date(2026, 12, 2)


class TestMoment:
    @pytest.mark.parametrize(
        ("raw", "want"),
        [
            ("20:28", "2026-12-02T20:28"),
            ("8:05", "2026-12-02T08:05"),
            ("2026-12-01T23:10", "2026-12-01T23:10"),
            ("2026-12-01 7:30", "2026-12-01T07:30"),
            ("  20:28 ", "2026-12-02T20:28"),
        ],
    )
    def test_reads(self, raw, want):
        assert k.parse_moment(raw, today=TODAY) == want

    @pytest.mark.parametrize("raw", ["25:00", "20.28", "tomorrow", "2026-13-01T10:00", ""])
    def test_refuses(self, raw):
        with pytest.raises(k.Fail) as exc:
            k.parse_moment(raw, today=TODAY)
        assert exc.value.code == k.EXIT_USAGE


class TestFormatting:
    @pytest.mark.parametrize(("minutes", "want"), [(0, "0:00"), (9, "0:09"), (126, "2:06")])
    def test_minutes(self, minutes, want):
        assert k.fmt_minutes(minutes) == want

    def test_no_minutes(self):
        assert k.fmt_minutes(None) == "-"

    def test_the_log_is_a_markdown_table(self):
        rows = [
            {
                "kind": "me",
                "date": "2026-12-02",
                "start": "2026-12-02T19:07:00",
                "end": "2026-12-02T19:16:00",
                "minutes": 9,
                "label": None,
                "running": False,
            },
            {
                "kind": "machine",
                "date": "2026-12-02",
                "start": "2026-12-02T20:28:00",
                "end": "2026-12-03T01:12:00",
                "minutes": 284,
                "label": "1A",
                "running": False,
            },
            {
                "kind": "machine",
                "date": "2026-12-03",
                "start": "2026-12-03T02:30:00",
                "end": None,
                "minutes": 30,
                "label": None,
                "running": True,
            },
            {
                "kind": "me",
                "date": "2026-12-01",
                "start": None,
                "end": None,
                "minutes": 90,
                "label": "typed as hours",
                "running": False,
            },
        ]
        assert k.log_table(rows).splitlines() == [
            "| Day | Start | End | Who | Minutes | Note |",
            "| --- | --- | --- | --- | --- | --- |",
            "| 2026-12-02 | 19:07 | 19:16 | me | 9 |  |",
            "| 2026-12-02 | 20:28 | 2026-12-03 01:12 | machine | 284 | 1A |",
            "| 2026-12-03 | 02:30 | running | machine | 30 |  |",
            "| 2026-12-01 |  |  | me | 90 | typed as hours |",
        ]

    def test_the_line_of_a_task(self):
        task = {
            "name": "task A",
            "state": "given_up",
            "task_minutes": 126,
            "my_minutes": 29,
            "machine_minutes": 97,
            "left_to_min": 114,
            "left_to_target": 234,
            "running_since": "2026-12-02T21:00:00",
            "machine_running": True,
        }
        assert k.task_line(task) == (
            "task A  [given up]  task 2:06 (mine 0:29, machine 1:37)"
            " · 1:54 to the minimum · I am here, machine running"
        )
        done = {**task, "left_to_min": 0, "running_since": None, "machine_running": False}
        assert k.task_line(done).endswith("· 3:54 to the target")
        assert k.task_line({**done, "left_to_target": 0}).endswith("· target reached")
        no_target = {**done, "left_to_target": None}
        assert k.task_line(no_target).endswith("· minimum reached")
        assert k.task_line({**no_target, "left_to_min": None}).endswith("machine 1:37)")

    def test_the_line_of_a_rule(self):
        rule = {
            "valid_from": "2026-12-01",
            "counts_machine": True,
            "min_hours": 4.0,
            "target_hours": 6.0,
        }
        assert k.rule_line(rule) == "from 2026-12-01: machine counts, minimum 4 h, target 6 h"
        plain = {**rule, "counts_machine": False, "min_hours": None, "target_hours": None}
        assert k.rule_line(plain) == "from 2026-12-01: my time only"


class TestParser:
    def test_the_hours_of_a_rule_live_beside_the_target(self):
        args = k.build_parser().parse_args(
            [
                "--target",
                "prod",
                "project",
                "new",
                "Reviews",
                "--source",
                "Northwind",
                "--machine",
                "--min-hours",
                "4",
                "--target-hours",
                "6",
            ]
        )
        assert args.target == "prod"
        assert k._rule_body(args, TODAY) == {
            "valid_from": "2026-12-02",
            "counts_machine": True,
            "min_hours": 4.0,
            "target_hours": 6.0,
        }

    def test_a_rule_without_hours_sends_none(self):
        args = k.build_parser().parse_args(["project", "rule", "Reviews", "--from", "2026-12-10"])
        assert k._rule_body(args, date(2026, 12, 10)) == {
            "valid_from": "2026-12-10",
            "counts_machine": False,
        }

    def test_the_bare_commands_list(self):
        parser = k.build_parser()
        assert parser.parse_args(["task"]).func is k.cmd_task_list
        assert parser.parse_args(["project"]).func is k.cmd_project_list
        assert parser.parse_args(["task", "leave", "--at", "20:28"]).func is k.cmd_task_leave

    def test_the_machine_takes_its_action_before_the_name(self):
        args = k.build_parser().parse_args(
            ["task", "machine", "end", "task A", "--source", "file", "--at", "1:12"]
        )
        assert (args.what, args.name, args.source, args.at) == ("end", "task A", "file", "1:12")
        with pytest.raises(SystemExit):
            k.build_parser().parse_args(["task", "machine", "pause", "task A"])
