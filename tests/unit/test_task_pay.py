"""The money of one task, from its state alone (``services.tasks.task_pay``).

Every figure is worked out by hand in the test that uses it. Three shapes of rule:

* by the hour: the function pays nothing, the task's blocks bill by the hour;
* ``A``: 100 on submit and 400 on acceptance;
* ``B``: 200 on submit and 50 an hour from hour 6 up to hour 8.
"""

from __future__ import annotations

from datetime import date

import pytest
from app.services.tasks import task_pay

SUBMITTED = date(2026, 3, 2)
ACCEPTED = date(2026, 3, 9)

BY_THE_HOUR = {
    "pay_per_task": False,
    "on_submit": None,
    "on_accept": None,
    "hourly_rate": None,
    "hourly_from": None,
    "hourly_cap": None,
}
A = {**BY_THE_HOUR, "pay_per_task": True, "on_submit": 100.0, "on_accept": 400.0}
B = {
    **BY_THE_HOUR,
    "pay_per_task": True,
    "on_submit": 200.0,
    "hourly_rate": 50.0,
    "hourly_from": 6.0,
    "hourly_cap": 8.0,
}


def pay(rule, *, minutes=300, mine=None, submitted=SUBMITTED, verdict=None, on=None, **more):
    return task_pay(
        **rule,
        submitted_on=submitted,
        verdict=verdict,
        verdict_on=on,
        task_minutes=minutes,
        my_minutes=minutes if mine is None else mine,
        min_hours=more.pop("min_hours", None),
        **more,
    )


def shape(p):
    return [(e.date, e.kind, e.amount) for e in p.events]


class TestWhatPaysNothing:
    def test_by_the_hour_has_no_events(self):
        p = pay(BY_THE_HOUR, verdict="accepted", on=ACCEPTED)
        assert (p.events, p.pending, p.earned, p.unpaid_reason) == ([], 0.0, 0.0, None)

    def test_not_submitted_has_no_events_and_nothing_pending(self):
        p = pay(A, submitted=None)
        assert (p.events, p.pending, p.earned) == ([], 0.0, 0.0)


class TestShapeA:
    """100 on submit + 400 on acceptance."""

    def test_submitted_earns_100_and_awaits_400(self):
        p = pay(A)
        assert shape(p) == [(SUBMITTED, "submit", 100.0)]
        assert (p.earned, p.pending) == (100.0, 400.0)

    def test_accepted_adds_400_on_the_day_of_the_verdict(self):
        p = pay(A, verdict="accepted", on=ACCEPTED)
        assert shape(p) == [(SUBMITTED, "submit", 100.0), (ACCEPTED, "accept", 400.0)]
        assert (p.earned, p.pending) == (500.0, 0.0)

    def test_rejected_keeps_the_submit_event_only(self):
        p = pay(A, verdict="rejected", on=ACCEPTED)
        assert shape(p) == [(SUBMITTED, "submit", 100.0)]
        assert (p.earned, p.pending) == (100.0, 0.0)

    def test_given_up_has_no_events_at_all(self):
        p = pay(A, verdict="given_up", on=ACCEPTED)
        assert (p.events, p.earned, p.pending) == ([], 0.0, 0.0)

    def test_per_hour_of_mine_is_earned_over_my_hours(self):
        # 500 over 4 h of mine = 125 an hour
        p = pay(A, verdict="accepted", on=ACCEPTED, minutes=300, mine=240)
        assert p.per_hour_of_mine == 125.0

    def test_per_hour_of_mine_is_none_without_hours_or_money(self):
        assert pay(A, mine=0).per_hour_of_mine is None
        assert pay(B, minutes=0, mine=0, **{}).per_hour_of_mine is None


class TestShapeB:
    """200 on submit + 50 an hour from hour 6 to hour 8."""

    @pytest.mark.parametrize(
        ("minutes", "hourly"),
        [
            (300, None),  # 5 h: clamp(5, 6, 8) - 6 = 0 -> no hourly event
            (360, None),  # exactly 6 h: 0
            (420, 50.0),  # 7 h: 50 * 1
            (480, 100.0),  # 8 h: 50 * 2
            (600, 100.0),  # 10 h: the cap stops it at 8 -> 50 * 2
            (390, 25.0),  # 6 h 30: 50 * 0.5
        ],
    )
    def test_hourly_part_pays_the_hours_between_from_and_cap(self, minutes, hourly):
        p = pay(B, minutes=minutes)
        expected = [(SUBMITTED, "submit", 200.0)]
        if hourly:
            expected.append((SUBMITTED, "hourly", hourly))
        assert shape(p) == expected
        assert p.earned == 200.0 + (hourly or 0.0)
        assert p.pending == 0.0  # no on_accept

    def test_accepting_adds_nothing_without_an_amount_on_acceptance(self):
        p = pay(B, minutes=420, verdict="accepted", on=ACCEPTED)
        assert shape(p) == [(SUBMITTED, "submit", 200.0), (SUBMITTED, "hourly", 50.0)]

    def test_without_from_the_hourly_part_counts_from_the_first_hour(self):
        rule = {**B, "on_submit": None, "hourly_from": None, "hourly_cap": None}
        # 2 h 30 at 50 an hour = 125
        assert shape(pay(rule, minutes=150)) == [(SUBMITTED, "hourly", 125.0)]

    def test_without_a_cap_every_hour_above_from_pays(self):
        rule = {**B, "hourly_cap": None}
        # 10 h: (10 - 6) * 50 = 200
        assert shape(pay(rule, minutes=600))[1] == (SUBMITTED, "hourly", 200.0)

    def test_the_hourly_part_follows_the_hours_of_the_task_not_mine(self):
        # the task has 7 h counting the machine, I worked 3: pays on 7
        assert pay(B, minutes=420, mine=180).earned == 250.0


class TestTheMinimum:
    def test_one_minute_under_pays_nothing_and_says_why(self):
        p = pay(A, minutes=239, min_hours=4.0)
        assert (p.events, p.pending, p.earned) == ([], 0.0, 0.0)
        assert p.unpaid_reason == "under the minimum"

    def test_exactly_the_minimum_pays(self):
        p = pay(A, minutes=240, min_hours=4.0)
        assert p.unpaid_reason is None
        assert p.earned == 100.0

    @pytest.mark.parametrize("verdict", [None, "accepted", "rejected", "given_up"])
    def test_a_verdict_changes_nothing_under_the_minimum(self, verdict):
        p = pay(A, minutes=100, min_hours=4.0, verdict=verdict, on=ACCEPTED if verdict else None)
        assert (p.events, p.pending, p.unpaid_reason) == ([], 0.0, "under the minimum")

    def test_an_open_task_is_not_unpaid_for_being_short(self):
        assert pay(A, minutes=10, min_hours=4.0, submitted=None).unpaid_reason is None

    def test_a_rule_by_the_hour_is_never_unpaid(self):
        assert pay(BY_THE_HOUR, minutes=10, min_hours=4.0).unpaid_reason is None


class TestRounding:
    def test_hourly_rounds_to_the_cent(self):
        # 33.33 an hour on 1 h 40 (5/3 h): 33.33 * 5 / 3 = 55.55
        rule = {**BY_THE_HOUR, "pay_per_task": True, "hourly_rate": 33.33}
        assert shape(pay(rule, minutes=100)) == [(SUBMITTED, "hourly", 55.55)]

    def test_a_half_cent_goes_away_from_zero(self):
        rule = {**A, "on_submit": 10.005, "on_accept": None}
        assert shape(pay(rule)) == [(SUBMITTED, "submit", 10.01)]

    def test_hourly_third_of_a_cent_goes_down(self):
        # 10 an hour on 1 h 1 min = 10 * 61 / 60 = 10.1666... -> 10.17
        rule = {**BY_THE_HOUR, "pay_per_task": True, "hourly_rate": 10.0}
        assert shape(pay(rule, minutes=61)) == [(SUBMITTED, "hourly", 10.17)]

    def test_a_coin_keeps_eight_decimals(self):
        # BTC keeps 8: 0.000000016 on submit -> 0.00000002 (a euro would drop it to 0), and
        # 0.0000001 an hour on 1 h 30 = 0.00000015
        rule = {
            **BY_THE_HOUR,
            "pay_per_task": True,
            "on_submit": 0.000000016,
            "hourly_rate": 0.0000001,
        }
        p = pay(rule, minutes=90, currency="BTC")
        assert shape(p) == [(SUBMITTED, "submit", 0.00000002), (SUBMITTED, "hourly", 0.00000015)]
        assert p.earned == 0.00000017
        assert pay(rule, minutes=90, currency="EUR").events == []

    def test_earned_is_the_sum_of_the_rounded_events(self):
        # 0.004 on submit rounds to 0 and is left out; 0.006 an hour on 1 h -> 0.01
        rule = {**BY_THE_HOUR, "pay_per_task": True, "on_submit": 0.004, "hourly_rate": 0.006}
        p = pay(rule, minutes=60)
        assert shape(p) == [(SUBMITTED, "hourly", 0.01)]
        assert p.earned == 0.01


class TestZeroEvents:
    def test_an_amount_of_zero_leaves_no_event(self):
        rule = {**A, "on_submit": 0.0}
        p = pay(rule, verdict="accepted", on=ACCEPTED)
        assert shape(p) == [(ACCEPTED, "accept", 400.0)]

    def test_zero_hours_above_from_leaves_no_hourly_event(self):
        assert [e.kind for e in pay(B, minutes=0).events] == ["submit"]

    def test_pending_is_zero_when_on_acceptance_is_zero(self):
        assert pay({**A, "on_accept": 0.0}).pending == 0.0
