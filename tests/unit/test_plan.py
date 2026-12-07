"""What counts now and what is a plan, and how spans overlap and merge: the pure rules.

Every figure is worked out by hand on a clock face. "Now" is Friday 4 December 2026, 12:00, and a
block says its minutes the way the app stores them.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from app.services import plan

NOW = datetime(2026, 12, 4, 12, 0)


def planned_minutes(start: datetime, end: datetime, now: datetime) -> int:
    return plan.minutes_of(plan.planned_part(start, end, now))


def at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, day, hh, mm)


class TestWhatCounts:
    def test_a_span_wholly_behind_counts_whole(self):
        assert plan.counted_part(at(4, 9), at(4, 11), NOW) == (at(4, 9), at(4, 11))
        assert plan.counted_minutes(at(4, 9), at(4, 11), NOW) == 120
        assert plan.planned_part(at(4, 9), at(4, 11), NOW) is None

    def test_a_span_that_ends_exactly_now_counts_whole(self):
        assert plan.counted_minutes(at(4, 11), at(4, 12), NOW) == 60
        assert planned_minutes(at(4, 11), at(4, 12), NOW) == 0

    def test_a_span_wholly_ahead_counts_nothing(self):
        assert plan.counted_part(at(4, 13), at(4, 14), NOW) is None
        assert plan.counted_minutes(at(5, 9), at(5, 17), NOW) == 0
        assert planned_minutes(at(4, 13), at(4, 14), NOW) == 60

    def test_a_span_that_starts_exactly_now_counts_nothing_and_is_planned(self):
        assert plan.counted_minutes(at(4, 12), at(4, 13), NOW) == 0
        assert plan.is_planned(at(4, 12), NOW) is True
        assert plan.is_planned(at(4, 11, 59), NOW) is False

    def test_a_span_that_straddles_now_counts_up_to_it(self):
        # 11:00 to 14:00: 60 minutes behind, 120 ahead.
        assert plan.counted_part(at(4, 11), at(4, 14), NOW) == (at(4, 11), NOW)
        assert plan.counted_minutes(at(4, 11), at(4, 14), NOW) == 60
        assert plan.planned_part(at(4, 11), at(4, 14), NOW) == (NOW, at(4, 14))
        assert planned_minutes(at(4, 11), at(4, 14), NOW) == 120
        assert plan.is_planned(at(4, 11), NOW) is False

    def test_a_span_over_midnight_counts_its_part_behind(self):
        # 3 Dec 23:00 to 5 Dec 01:00 is 26 h; 13 h are behind 4 Dec 12:00.
        assert plan.counted_minutes(at(3, 23), at(5, 1), NOW) == 13 * 60

    def test_the_counted_and_the_planned_add_up_to_the_span(self):
        for start, end in ((at(4, 9), at(4, 15)), (at(4, 12), at(4, 13)), (at(3, 8), at(4, 11))):
            whole = int((end - start).total_seconds() // 60)
            assert plan.counted_minutes(start, end, NOW) + planned_minutes(start, end, NOW) == whole


class TestWhatCountsOfABlock:
    """A block is a day and two "HH:MM": 10:00 to 11:00 on a day is 60 minutes."""

    def counted(self, day: date, start: str | None, end: str | None, minutes: int) -> int:
        return plan.block_counted_minutes(day, start, end, minutes, NOW)

    def test_a_block_of_yesterday_counts_whole(self):
        assert self.counted(date(2026, 12, 3), "10:00", "11:00", 60) == 60

    def test_a_block_of_today_before_now_counts_whole(self):
        assert self.counted(date(2026, 12, 4), "10:00", "11:00", 60) == 60

    def test_a_block_of_today_after_now_counts_nothing(self):
        assert self.counted(date(2026, 12, 4), "13:00", "14:00", 60) == 0
        assert plan.block_is_planned(date(2026, 12, 4), "13:00", NOW) is True

    def test_a_block_that_straddles_now_counts_up_to_it(self):
        # 11:30 to 12:30: 30 behind, 30 ahead.
        assert self.counted(date(2026, 12, 4), "11:30", "12:30", 60) == 30
        assert plan.block_planned_minutes(date(2026, 12, 4), "11:30", "12:30", 60, NOW) == 30
        assert plan.block_is_planned(date(2026, 12, 4), "11:30", NOW) is False

    def test_a_block_of_tomorrow_counts_nothing(self):
        assert self.counted(date(2026, 12, 5), "00:00", "08:00", 480) == 0

    def test_a_block_never_counts_more_than_its_minutes(self):
        # A block that ends at 23:59 keeps the minutes it was stored with.
        assert self.counted(date(2026, 12, 3), "23:00", "23:59", 59) == 59

    def test_hours_without_times_count_from_their_day(self):
        assert self.counted(date(2026, 12, 3), None, None, 120) == 120
        assert self.counted(date(2026, 12, 4), None, None, 120) == 120  # today: whole
        assert self.counted(date(2026, 12, 5), None, None, 120) == 0
        assert plan.block_is_planned(date(2026, 12, 4), None, NOW) is False
        assert plan.block_is_planned(date(2026, 12, 5), None, NOW) is True

    def test_the_clock_passing_a_block_makes_it_real(self):
        day = date(2026, 12, 4)
        counted = [
            plan.block_counted_minutes(day, "13:00", "14:00", 60, at(4, h, m))
            for h, m in ((12, 59), (13, 0), (13, 20), (14, 0), (18, 0))
        ]
        assert counted == [0, 0, 20, 60, 60]


class TestOverlap:
    def test_a_span_inside_another_overlaps(self):
        assert plan.overlap((at(4, 10), at(4, 12)), (at(4, 10, 30), at(4, 11))) is True

    def test_partial_overlap_in_both_directions(self):
        a, b = (at(4, 10), at(4, 11)), (at(4, 10, 30), at(4, 11, 30))
        assert plan.overlap(a, b) is True and plan.overlap(b, a) is True

    def test_touching_ends_do_not_overlap(self):
        a, b = (at(4, 10), at(4, 11)), (at(4, 11), at(4, 12))
        assert plan.overlap(a, b) is False and plan.overlap(b, a) is False

    def test_apart_do_not_overlap(self):
        assert plan.overlap((at(4, 9), at(4, 10)), (at(4, 11), at(4, 12))) is False

    def test_across_midnight(self):
        assert plan.overlap((at(4, 23), at(5, 1)), (at(5, 0, 30), at(5, 2))) is True
        assert plan.overlap((at(4, 23), at(5, 0)), (at(5, 0), at(5, 2))) is False


class TestMerge:
    def test_a_partial_overlap_becomes_one_span_from_the_earlier_start_to_the_later_end(self):
        got = plan.absorb((at(4, 10, 30), at(4, 11, 30)), [(7, (at(4, 10), at(4, 11)))])
        assert got == ((at(4, 10), at(4, 11, 30)), [7])

    def test_a_span_inside_the_written_one_is_swallowed(self):
        got = plan.absorb((at(4, 10), at(4, 13)), [(7, (at(4, 11), at(4, 12)))])
        assert got == ((at(4, 10), at(4, 13)), [7])

    def test_a_span_that_holds_the_written_one_grows_nothing(self):
        got = plan.absorb((at(4, 11), at(4, 12)), [(7, (at(4, 10), at(4, 13)))])
        assert got == ((at(4, 10), at(4, 13)), [7])

    def test_a_chain_of_three_ends_as_one(self):
        # Written 10:30-12:00 meets 10:00-11:00 and 11:30-12:30, and 12:15-13:00 only overlaps what
        # the second one grows into: all four are one span, 10:00-13:00.
        others = [
            (1, (at(4, 10), at(4, 11))),
            (2, (at(4, 11, 30), at(4, 12, 30))),
            (3, (at(4, 12, 15), at(4, 13))),
        ]
        got = plan.absorb((at(4, 10, 30), at(4, 12)), others)
        assert got == ((at(4, 10), at(4, 13)), [1, 2, 3])

    def test_a_chain_is_found_whatever_the_order_of_the_others(self):
        others = [
            (3, (at(4, 12, 15), at(4, 13))),
            (2, (at(4, 11, 30), at(4, 12, 30))),
            (1, (at(4, 10), at(4, 11))),
        ]
        got = plan.absorb((at(4, 10, 30), at(4, 12)), others)
        assert got == ((at(4, 10), at(4, 13)), [1, 2, 3])

    def test_touching_ends_are_not_merged(self):
        others = [(1, (at(4, 9), at(4, 10))), (2, (at(4, 11), at(4, 12)))]
        got = plan.absorb((at(4, 10), at(4, 11)), others)
        assert got == ((at(4, 10), at(4, 11)), [])

    def test_a_span_that_does_not_reach_the_written_one_stays(self):
        others = [(1, (at(4, 8), at(4, 9))), (2, (at(4, 10, 30), at(4, 11)))]
        got = plan.absorb((at(4, 10), at(4, 10, 15)), others)
        assert got == ((at(4, 10), at(4, 10, 15)), [])

    def test_nothing_to_merge_with_nothing(self):
        assert plan.absorb((at(4, 10), at(4, 11)), []) == ((at(4, 10), at(4, 11)), [])

    def test_the_absorbed_come_in_the_order_of_their_starts(self):
        others = [(9, (at(4, 12), at(4, 13))), (4, (at(4, 10), at(4, 11)))]
        got = plan.absorb((at(4, 10, 30), at(4, 12, 30)), others)
        assert got[1] == [4, 9]


class TestFreeGaps:
    @pytest.mark.parametrize(
        ("taken", "gaps"),
        [
            ([], [("10:00", "12:00")]),
            ([("09:00", "10:00")], [("10:00", "12:00")]),  # touching leaves it whole
            ([("10:30", "11:00")], [("10:00", "10:30"), ("11:00", "12:00")]),
            ([("09:00", "10:30")], [("10:30", "12:00")]),
            ([("11:30", "13:00")], [("10:00", "11:30")]),
            ([("09:00", "13:00")], []),
            ([("10:00", "12:00")], []),
            (
                [("11:00", "11:30"), ("10:15", "10:30")],
                [("10:00", "10:15"), ("10:30", "11:00"), ("11:30", "12:00")],
            ),
            ([("10:00", "11:00"), ("10:30", "11:30")], [("11:30", "12:00")]),
        ],
    )
    def test_what_is_there_wins(self, taken, gaps):
        assert plan.free_gaps("10:00", "12:00", taken) == gaps
