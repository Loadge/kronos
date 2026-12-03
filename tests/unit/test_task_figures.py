"""The pure time figures of a freelance task and the midnight split."""

from __future__ import annotations

from datetime import date, datetime

from app.services.tasks import Figures, join_minutes, split_at_midnight, task_figures


def at(hhmm: str, day: int = 2) -> datetime:
    h, m = hhmm.split(":")
    return datetime(2026, 12, day, int(h), int(m))


def sp(a: str, b: str, day: int = 2) -> tuple[datetime, datetime]:
    return (at(a, day), at(b, day))


MINE = [sp("19:07", "19:16"), sp("19:39", "19:43"), sp("19:48", "20:02"), sp("20:13", "20:15")]
MACHINE = [sp("20:28", "22:05")]


def figs(**kw) -> Figures:
    args = {
        "my_spans": MINE,
        "untimed_minutes": 0,
        "machine_spans": MACHINE,
        "counts_machine": True,
        "min_hours": 4,
        "target_hours": 6,
    }
    args.update(kw)
    return task_figures(**args)


class TestJoin:
    def test_touching_spans_count_once(self):
        assert join_minutes([sp("10:00", "10:30"), sp("10:30", "11:00")]) == 60

    def test_seconds_are_dropped(self):
        assert (
            join_minutes([(datetime(2026, 12, 2, 10, 0, 40), datetime(2026, 12, 2, 10, 1, 10))])
            == 1
        )

    def test_empty_is_zero(self):
        assert join_minutes([]) == 0

    def test_reversed_span_is_zero(self):
        assert join_minutes([sp("11:00", "10:00")]) == 0

    def test_overlap_counts_once(self):
        assert join_minutes([sp("10:00", "11:00"), sp("10:30", "10:45")]) == 60


class TestFigures:
    def test_a_plain_task(self):
        f = figs()
        assert (f.my_minutes, f.machine_minutes, f.task_minutes) == (29, 97, 126)
        assert (f.left_to_min, f.left_to_target) == (114, 234)

    def test_my_span_inside_the_machine_span_counts_once(self):
        f = figs(my_spans=MINE + [sp("21:00", "22:00")])
        assert (f.my_minutes, f.machine_minutes, f.task_minutes) == (89, 97, 126)

    def test_two_machine_spans_are_joined(self):
        f = figs(machine_spans=MACHINE + [sp("21:00", "23:00")])
        assert (f.machine_minutes, f.task_minutes) == (152, 181)

    def test_machine_not_counted(self):
        f = figs(counts_machine=False)
        assert (f.my_minutes, f.machine_minutes, f.task_minutes) == (29, 97, 29)
        assert f.left_to_min == 211

    def test_machine_across_midnight(self):
        f = figs(
            machine_spans=[(at("20:28"), datetime(2026, 12, 3, 3, 0))],
            my_spans=MINE + [sp("00:40", "00:55", day=3)],
        )
        assert (f.my_minutes, f.machine_minutes, f.task_minutes) == (44, 392, 421)
        assert (f.left_to_min, f.left_to_target) == (0, 0)

    def test_untimed_minutes_are_added(self):
        f = figs(untimed_minutes=30)
        assert (f.my_minutes, f.task_minutes) == (59, 156)

    def test_no_limits_leave_nothing_to_reach(self):
        f = figs(min_hours=None, target_hours=None)
        assert (f.left_to_min, f.left_to_target) == (None, None)

    def test_exactly_at_the_minimum(self):
        f = figs(my_spans=[sp("10:00", "14:00")], machine_spans=[])
        assert (f.left_to_min, f.left_to_target) == (0, 120)


class TestSplit:
    def test_inside_one_day(self):
        assert split_at_midnight(at("21:25"), at("22:05")) == [
            (date(2026, 12, 2), "21:25", "22:05", 40)
        ]

    def test_across_midnight(self):
        got = split_at_midnight(at("23:10"), datetime(2026, 12, 3, 0, 40))
        assert got == [
            (date(2026, 12, 2), "23:10", "23:59", 49),
            (date(2026, 12, 3), "00:00", "00:40", 40),
        ]

    def test_ending_at_midnight_loses_its_empty_second_piece(self):
        got = split_at_midnight(at("23:00"), datetime(2026, 12, 3, 0, 0))
        assert got == [(date(2026, 12, 2), "23:00", "23:59", 59)]

    def test_over_a_whole_day(self):
        got = split_at_midnight(at("23:30"), datetime(2026, 12, 4, 0, 10))
        assert got == [
            (date(2026, 12, 2), "23:30", "23:59", 29),
            (date(2026, 12, 3), "00:00", "23:59", 1439),
            (date(2026, 12, 4), "00:00", "00:10", 10),
        ]

    def test_empty_or_reversed_gives_nothing(self):
        assert split_at_midnight(at("10:00"), at("10:00")) == []
        assert split_at_midnight(at("10:00"), at("09:00")) == []

    def test_a_zero_minute_first_piece_is_left_out(self):
        got = split_at_midnight(at("23:59"), datetime(2026, 12, 3, 0, 10))
        assert got == [(date(2026, 12, 3), "00:00", "00:10", 10)]
