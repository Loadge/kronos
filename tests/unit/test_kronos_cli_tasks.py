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
                "counted_minutes": 9,
                "planned": False,
            },
            {
                "kind": "machine",
                "date": "2026-12-02",
                "start": "2026-12-02T20:28:00",
                "end": "2026-12-03T01:12:00",
                "minutes": 284,
                "label": "1A",
                "counted_minutes": 284,
                "planned": False,
            },
            {
                "kind": "machine",
                "date": "2026-12-03",
                "start": "2026-12-03T02:30:00",
                "end": "2026-12-03T03:00:00",
                "minutes": 30,
                "label": None,
                "counted_minutes": 0,
                "planned": True,
            },
            {
                "kind": "me",
                "date": "2026-12-03",
                "start": "2026-12-03T01:00:00",
                "end": "2026-12-03T02:00:00",
                "minutes": 60,
                "label": None,
                "counted_minutes": 20,
                "planned": False,
            },
            {
                "kind": "me",
                "date": "2026-12-01",
                "start": None,
                "end": None,
                "minutes": 90,
                "label": "typed as hours",
                "counted_minutes": 90,
                "planned": False,
            },
        ]
        assert k.log_table(rows).splitlines() == [
            "| Day | Start | End | Who | Minutes | Note |",
            "| --- | --- | --- | --- | --- | --- |",
            "| 2026-12-02 | 19:07 | 19:16 | me | 9 |  |",
            "| 2026-12-02 | 20:28 | 2026-12-03 01:12 | machine | 284 | 1A |",
            "| 2026-12-03 | 02:30 | 03:00 | machine planned | 30 |  |",
            "| 2026-12-03 | 01:00 | 02:00 | me | 60 (20 so far) |  |",
            "| 2026-12-01 |  |  | me | 90 | typed as hours |",
        ]

    def test_the_line_of_a_task(self):
        task = {
            "name": "task A",
            "state": "given_up",
            "started_at": "2026-12-02T19:07:00",
            "submitted_at": None,
            "task_minutes": 126,
            "my_minutes": 29,
            "machine_minutes": 97,
            "left_to_min": 114,
            "left_to_target": 234,
            "planned_my_minutes": 120,
            "planned_machine_minutes": 0,
        }
        assert k.task_line(task) == (
            "task A  [given up]  task 2:06 (mine 0:29, machine 1:37)"
            " · from 2026-12-02 19:07 · 1:54 to the minimum · planned mine 2:00"
        )
        sent = {**task, "submitted_at": "2026-12-04T17:30:00", "left_to_min": None}
        assert k.task_line({**sent, "left_to_target": None}).endswith(
            "machine 1:37) · from 2026-12-02 19:07 to 2026-12-04 17:30 · planned mine 2:00"
        )
        both = {**task, "planned_machine_minutes": 90}
        assert k.task_line(both).endswith(" · planned mine 2:00, machine 1:30")
        done = {**task, "left_to_min": 0, "planned_my_minutes": 0}
        assert k.task_line(done).endswith("· 3:54 to the target")
        assert k.task_line({**done, "left_to_target": 0}).endswith("· target reached")
        no_target = {**done, "left_to_target": None}
        assert k.task_line(no_target).endswith("· minimum reached")
        assert k.task_line({**no_target, "left_to_min": None}).endswith(
            "machine 1:37) · from 2026-12-02 19:07"
        )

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

    @pytest.mark.parametrize(
        ("argv", "want"),
        [
            ("adopt b1 --off NAME", {"id": "b1", "name": "NAME", "off": True}),
            ("adopt b1 NAME --off", {"id": "b1", "name": "NAME", "off": True}),
            ("adopt --also b1 NAME", {"id": "b1", "name": "NAME", "also": True}),
            ("adopt b1 --project P NAME", {"id": "b1", "name": "NAME", "project": "P"}),
            ("adopt b1 --project P", {"id": "b1", "name": None, "project": "P"}),
            ("adopt b1 --off", {"id": "b1", "name": None, "off": True}),
            ("span kind b12 --task T machine", {"ref": "b12", "becomes": "machine", "task": "T"}),
            ("day --json 2026-12-02", {"date": "2026-12-02", "json": True}),
            ("day --json", {"date": None, "json": True}),
        ],
    )
    def test_a_word_that_may_be_missing_is_read_on_either_side_of_a_flag(self, argv, want):
        """Python 3.12.3 (Ubuntu 24.04) refused it after the flag; the e2e image runs that one."""
        args = k.build_parser().parse_args(["task", *argv.split()])
        assert {name: getattr(args, name) for name in want} == want

    @pytest.mark.parametrize("argv", ["adopt b1 --off NAME TWO", "adopt --off", "day A --json B"])
    def test_a_word_too_many_or_too_few_is_still_refused(self, argv, capsys):
        with pytest.raises(SystemExit) as exc:
            k.build_parser().parse_args(["task", *argv.split()])
        assert exc.value.code == 2

    @pytest.mark.parametrize("name", ["here", "leave", "machine"])
    def test_the_live_commands_stay_as_names_that_answer_with_what_to_use(self, name):
        args, extra = k.build_parser().parse_known_args(
            ["task", name, "end", "task A", "--also", "--at", "1:12"]
        )
        assert (
            args.func is k.cmd_task_gone
            and args.gone is True
            and extra == ["--also", "--at", "1:12"]
        )
        with pytest.raises(k.Fail) as exc:
            k.cmd_task_gone(None, args)
        assert exc.value.code == k.EXIT_USAGE
        assert str(exc.value).startswith(f"`task {name}` is gone: ")
        assert "`task span add" in str(exc.value) and "\n" not in str(exc.value)


def _per_task(*argv: str):
    return k.build_parser().parse_args(
        ["project", "rule", "Reviews", "--from", "2026-12-10", *argv]
    )


class TestMoney:
    """What a rule pays and what a task has earned, as the CLI says it."""

    BASE = {"valid_from": "2026-12-01", "counts_machine": False, "min_hours": None}

    def test_the_line_of_a_rule_that_pays_per_task(self):
        rule = {
            **self.BASE,
            "target_hours": None,
            "pay_per_task": True,
            "on_submit": 100.0,
            "on_accept": 400.0,
            "hourly_rate": 50.0,
            "hourly_from": 6.0,
            "hourly_cap": 8.0,
        }
        assert k.rule_line(rule) == (
            "from 2026-12-01: my time only"
            " · pays 100 on submit, 400 on acceptance, 50/h from 6 h to 8 h"
        )

    @pytest.mark.parametrize(
        ("fields", "says"),
        [
            ({"on_submit": 100.0}, " · pays 100 on submit"),
            ({"on_accept": 12.5}, " · pays 12.5 on acceptance"),
            ({"hourly_rate": 33.33}, " · pays 33.33/h"),
            ({"hourly_rate": 50.0, "hourly_from": 6.0}, " · pays 50/h from 6 h"),
            ({"hourly_rate": 50.0, "hourly_cap": 8.0}, " · pays 50/h up to 8 h"),
            ({}, " · pays per task"),
        ],
    )
    def test_the_pieces_of_a_per_task_rule(self, fields, says):
        rule = {**self.BASE, "target_hours": None, "pay_per_task": True, **fields}
        assert k.rule_line(rule) == "from 2026-12-01: my time only" + says

    def test_a_rule_by_the_hour_says_nothing_about_pay(self):
        rule = {**self.BASE, "target_hours": 6.0, "pay_per_task": False}
        assert k.rule_line(rule) == "from 2026-12-01: my time only, target 6 h"

    def test_the_flags_become_the_body_of_the_rule(self):
        args = _per_task(
            "--per-task",
            "--on-submit",
            "100",
            "--on-accept",
            "400",
            "--hourly-rate",
            "50",
            "--hourly-from",
            "6",
            "--hourly-cap",
            "8",
        )
        assert k._rule_body(args, date(2026, 12, 10)) == {
            "valid_from": "2026-12-10",
            "counts_machine": False,
            "pay_per_task": True,
            "on_submit": 100.0,
            "on_accept": 400.0,
            "hourly_rate": 50.0,
            "hourly_from": 6.0,
            "hourly_cap": 8.0,
        }

    def test_per_task_alone_sends_only_the_switch(self):
        body = k._rule_body(_per_task("--per-task"), date(2026, 12, 10))
        assert body == {"valid_from": "2026-12-10", "counts_machine": False, "pay_per_task": True}

    @pytest.mark.parametrize(
        ("argv", "says"),
        [
            (["--on-submit", "5"], "--on-submit"),
            (["--on-accept", "5", "--hourly-cap", "3"], "--on-accept, --hourly-cap"),
            (["--hourly-rate", "5"], "--hourly-rate"),
            (["--per-task", "--hourly-from", "2"], "--hourly-rate"),
            (["--per-task", "--hourly-cap", "2"], "--hourly-rate"),
        ],
    )
    def test_the_money_flags_that_make_no_sense_are_a_usage_error(self, argv, says):
        with pytest.raises(k.Fail) as exc:
            k._rule_body(_per_task(*argv), date(2026, 12, 10))
        assert exc.value.code == k.EXIT_USAGE and says in str(exc.value)

    def test_the_parser_takes_the_flags_on_both_commands(self):
        new = k.build_parser().parse_args(
            ["project", "new", "Reviews", "--source", "S", "--per-task", "--on-submit", "1.5"]
        )
        assert (new.per_task, new.on_submit, new.hourly_rate) == (True, 1.5, None)

    PAY = {
        "per_task": True,
        "currency": "USD",
        "earned": 100.0,
        "pending": 400.0,
        "unpaid_reason": None,
        "per_hour_of_mine": 50.0,
        "events": [],
    }
    TASK = {
        "name": "task A",
        "state": "submitted",
        "started_at": "2026-12-02T19:07:00",
        "submitted_at": "2026-12-04T17:30:00",
        "task_minutes": 120,
        "my_minutes": 120,
        "machine_minutes": 0,
        "left_to_min": None,
        "left_to_target": None,
        "running_since": None,
        "machine_running": False,
    }

    def line(self, **pay):
        return k.task_line({**self.TASK, "pay": {**self.PAY, **pay}})

    def test_a_task_line_ends_with_what_it_has_earned(self):
        assert self.line().endswith(
            "(mine 2:00, machine 0:00) · from 2026-12-02 19:07 to 2026-12-04 17:30"
            " · earned 100.00 USD, 400.00 on acceptance"
        )
        assert self.line(pending=0.0).endswith(" · earned 100.00 USD")
        assert self.line(earned=500.0, pending=0.0).endswith(" · earned 500.00 USD")

    def test_a_task_under_the_minimum_says_unpaid(self):
        shown = self.line(earned=0.0, pending=0.0, unpaid_reason="under the minimum")
        assert shown.endswith(" · unpaid: under the minimum")

    def test_a_task_with_nothing_earned_or_awaited_says_nothing(self):
        plain = k.task_line(self.TASK)
        assert self.line(earned=0.0, pending=0.0) == plain
        assert self.line(per_task=False) == plain
        assert not plain.endswith("USD")

    def test_amounts_keep_two_decimals_and_a_coin_its_own(self):
        assert [k.fmt_amount(x) for x in (100.0, 0.5, 33.333, 1234.0)] == [
            "100.00",
            "0.50",
            "33.333",
            "1234.00",
        ]
        assert k.fmt_amount(0.00000016) == "0.00000016"


class TestMoneyOfARange:
    def tasks(self):
        pay = {
            "per_task": True,
            "currency": "USD",
            "events": [
                {"date": "2026-12-01", "kind": "submit", "amount": 100.0, "amount_eur": 90.0},
                {"date": "2026-12-08", "kind": "accept", "amount": 400.0, "amount_eur": 360.0},
            ],
        }
        return [
            {"project_name": "Reviews", "name": "task A", "pay": pay},
            {"project_name": "Reviews", "name": "task B", "pay": {**pay, "per_task": False}},
        ]

    def test_only_the_events_dated_in_the_range_count(self):
        week1 = k.events_earned(self.tasks(), date(2026, 11, 30), date(2026, 12, 6))
        assert week1 == {"Reviews / task A": {"earned": 100.0, "currency": "USD"}}
        week2 = k.events_earned(self.tasks(), date(2026, 12, 7), date(2026, 12, 13))
        assert week2 == {"Reviews / task A": {"earned": 400.0, "currency": "USD"}}
        assert k.events_earned(self.tasks(), date(2026, 12, 14), date(2026, 12, 20)) == {}

    def test_the_totals_carry_the_money_and_keep_the_task_without_spans(self):
        spans = [
            {
                "kind": "me",
                "source_name": "S",
                "project_name": "Reviews",
                "task_name": "task A",
                "minutes": 60,
                "counted_minutes": 60,
            }
        ]
        money = {
            "Reviews / task A": {"earned": 100.0, "currency": "USD"},
            "Reviews / task C": {"earned": 7.0, "currency": "USD"},
        }
        none = {"planned_mine": 0, "planned_machine": 0}
        assert k.span_totals(spans, money)["tasks"] == {
            "Reviews / task A": {
                "mine": 60, "machine": 0, **none, "earned": 100.0, "currency": "USD"
            },
            "Reviews / task C": {
                "mine": 0, "machine": 0, **none, "earned": 7.0, "currency": "USD"
            },
        }  # fmt: skip
        assert k.span_totals(spans)["tasks"] == {
            "Reviews / task A": {"mine": 60, "machine": 0, **none}
        }


class TestTheRange:
    TASK = {"started_at": "2026-12-02T19:07:00", "submitted_at": None}

    def test_the_range_of_an_open_task_and_of_a_submitted_one(self):
        assert k.range_text(self.TASK) == "from 2026-12-02 19:07"
        sent = {**self.TASK, "submitted_at": "2026-12-04T17:30:00"}
        assert k.range_text(sent) == "from 2026-12-02 19:07 to 2026-12-04 17:30"

    def test_the_parser_takes_from_start_and_submit_at(self):
        parse = k.build_parser().parse_args
        new = parse(["task", "new", "task A", "--project", "Reviews", "--from", "2026-12-02T19:07"])
        assert (new.func, new.start) == (k.cmd_task_new, "2026-12-02T19:07")
        assert parse(["task", "new", "task A", "--project", "Reviews"]).start is None
        start = parse(["task", "start", "task A", "--at", "19:07"])
        assert (start.func, start.at) == (k.cmd_task_start, "19:07")
        sub = parse(["task", "submit", "task A", "--at", "17:30"])
        assert (sub.func, sub.at, sub.on) == (k.cmd_task_submit, "17:30", None)
        assert parse(["task", "submit", "task A", "--on", "yesterday"]).at is None
        with pytest.raises(SystemExit):  # `task start` needs the moment
            parse(["task", "start", "task A"])

    def test_the_bodies_the_commands_build(self):
        class Ctx:
            dry_run = True
            json = False

            def __init__(self):
                self.sent = []

            def emit(self, data):
                self.sent.append(data)

            def say(self, line=""):
                pass

            class api:
                @staticmethod
                def get(path):
                    return [
                        {"id": 7, "name": "task A", "project_name": "Reviews"},
                    ]

        parse = k.build_parser().parse_args
        ctx = Ctx()
        k.cmd_task_start(ctx, parse(["task", "start", "task A", "--at", "2026-12-02T19:07"]))
        k.cmd_task_submit(ctx, parse(["task", "submit", "task A", "--at", "2026-12-04T17:30"]))
        k.cmd_task_submit(ctx, parse(["task", "submit", "task A", "--on", "2026-12-03"]))
        k.cmd_task_submit(ctx, parse(["task", "submit", "task A"]))
        bodies = [
            (s["request"]["method"], s["request"]["path"], s["request"]["body"]) for s in ctx.sent
        ]
        assert bodies == [
            ("PUT", "/api/freelance/tasks/7", {"started_at": "2026-12-02T19:07"}),
            ("POST", "/api/freelance/tasks/7/submit", {"at": "2026-12-04T17:30"}),
            ("POST", "/api/freelance/tasks/7/submit", {"on": "2026-12-03"}),
            ("POST", "/api/freelance/tasks/7/submit", {}),
        ]

    def test_at_and_on_together_are_a_usage_error_before_any_request(self):
        class NoServer:
            def __getattr__(self, name):
                raise AssertionError(f"the command reached for ctx.{name}")

        args = k.build_parser().parse_args(
            ["task", "submit", "task A", "--at", "17:30", "--on", "2026-12-03"]
        )
        with pytest.raises(k.Fail) as exc:
            k.cmd_task_submit(NoServer(), args)
        assert exc.value.code == k.EXIT_USAGE and "not both" in str(exc.value)
