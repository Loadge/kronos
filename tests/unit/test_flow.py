"""The rules behind the Freelance page's money, without a database: the RETA since the day of the
alta, what a purchase counts a year, the deadlines, and a 130 after what was really paid.

Every figure is worked out by hand in a comment, with the 2026 block of app/data/fiscal_es.json:
tarifa plana 88.56 a month for 12 full months; then 31.5% of the minimum base of the tramo of the
monthly yield, ((income - costs) x 0.93) / months; purchases at 26% a year, by days of 365.
"""

from __future__ import annotations

from datetime import date

import pytest
from app.services import flow, tax

R = tax.rules_for(2026)
FLAT = 88.56


def charges(start: date | None, year: int) -> dict[int, tuple[float, bool]]:
    return tax.reta_charges(start, year, R)


def cost(day: date, amount: float, category="other", share=1.0, spread=False) -> flow.Cost:
    return flow.Cost(1, day, category, "x", amount, None, share, spread)


# ---------- the months with a RETA charge ----------------------------------------------------


class TestTheDayOfTheAlta:
    def test_without_a_day_there_is_no_charge(self):
        assert charges(None, 2026) == {}

    def test_the_first_of_a_month_is_a_whole_month_charged_in_it(self):
        got = charges(date(2026, 3, 1), 2026)
        assert got == {m: (1.0, True) for m in range(3, 13)}

    @pytest.mark.parametrize(
        ("start", "month", "cuotas"),
        [
            # the days left of the month, that day included, a thirtieth each, on top of the next
            (date(2026, 10, 30), 11, 1 + 2 / 30),  # 30 and 31 October
            (date(2026, 10, 31), 11, 1 + 1 / 30),  # one day
            (date(2026, 9, 30), 10, 1 + 1 / 30),  # one day of a month of 30
            (date(2026, 7, 2), 8, 2.0),  # 30 days left: a whole month more, and no more
            (date(2026, 2, 10), 3, 1 + 19 / 30),  # 10 to 28 February
            (date(2028, 2, 29), 3, 1 + 1 / 30),  # the last day of a leap February
        ],
    )
    def test_a_part_of_a_month_goes_with_the_next_one(self, start, month, cuotas):
        got = charges(start, start.year)
        assert min(got) == month and list(got) == list(range(month, 13))
        assert got[month] == (pytest.approx(cuotas), True)
        assert {got[m] for m in got if m > month} == {(1.0, True)}

    def test_december_is_charged_in_january_of_the_next_year(self):
        assert charges(date(2026, 12, 10), 2026) == {}
        # 10 to 31 December: 22 days
        assert charges(date(2026, 12, 10), 2027)[1] == (pytest.approx(1 + 22 / 30), True)

    def test_an_alta_in_a_later_year_charges_nothing_before(self):
        assert charges(date(2027, 5, 4), 2026) == {}


class TestTheEndOfTheTarifaPlana:
    """The part of the first month, and the 12 full months after it."""

    @staticmethod
    def flat(start: date, year: int) -> list[int]:
        return [m for m, (_, first_year) in charges(start, year).items() if first_year]

    def test_twelve_full_months_after_a_part_of_one(self):
        # 30 October 2026: November 2026 to October 2027
        assert self.flat(date(2026, 10, 30), 2026) == [11, 12]
        assert self.flat(date(2026, 10, 30), 2027) == list(range(1, 11))
        assert self.flat(date(2026, 10, 30), 2028) == []
        assert list(charges(date(2026, 10, 30), 2027)) == list(range(1, 13))

    def test_from_the_first_of_a_month_that_month_is_one_of_the_twelve(self):
        # 1 December 2026: December 2026 to November 2027
        assert self.flat(date(2026, 12, 1), 2026) == [12]
        assert self.flat(date(2026, 12, 1), 2027) == list(range(1, 12))

    def test_from_december_it_is_the_whole_next_year(self):
        assert self.flat(date(2026, 12, 10), 2027) == list(range(1, 13))
        assert self.flat(date(2026, 12, 10), 2028) == []


def test_a_cuota_is_the_flat_one_or_the_tramos():
    assert tax.reta_cuota(9999, True, R) == FLAT
    # 930 a month: 900 < 930 <= 1166.7, tramo 3: 849.67 x 0.315 = 267.64605
    assert tax.reta_cuota(930, False, R) == pytest.approx(267.64605)
    # no yield, or a loss: the first tramo, 653.59 x 0.315 = 205.88085
    assert tax.reta_cuota(0, False, R) == pytest.approx(205.88085)
    assert tax.reta_cuota(-500, False, R) == pytest.approx(205.88085)


# ---------- the cuotas nobody wrote down -----------------------------------------------------


def expected(recorded=(), **kw) -> list[tuple[str, date, float]]:
    args = {"start": date(2026, 10, 30), "flat": True, "gross": 0.0, "year": 2026, "r": R}
    rows = flow.expected_reta(list(recorded), **{**args, "today": date(2026, 12, 25), **kw})
    assert all(c.id is None and c.category == "reta" and c.paid_on is None for c in rows)
    return [(c.what, c.date, c.amount) for c in rows]


class TestTheCuotasExpected:
    def test_up_to_this_month_dated_on_its_last_day(self):
        # November: 88.56 x (1 + 2/30) = 94.464
        assert expected(today=date(2026, 11, 1)) == [("November", date(2026, 11, 30), 94.46)]
        assert expected() == [
            ("November", date(2026, 11, 30), 94.46),
            ("December", date(2026, 12, 31), 88.56),
        ]

    def test_before_the_first_charge_nothing_is_due(self):
        assert expected(today=date(2026, 10, 31)) == []

    def test_a_year_that_is_over_has_them_all_and_one_ahead_none(self):
        assert len(expected(today=date(2028, 3, 1), year=2027)) == 12
        assert expected(today=date(2026, 12, 31), year=2027) == []

    def test_an_expense_of_the_reta_covers_its_month_and_only_its_month(self):
        october = cost(date(2026, 10, 31), 5.9, "reta")  # before the first charge: covers none
        december = cost(date(2026, 12, 1), 3.0, "reta")
        gestoria = cost(date(2026, 11, 30), 94.46, "gestoria")
        assert expected([october, december, gestoria]) == [("November", date(2026, 11, 30), 94.46)]

    def test_past_the_tarifa_plana_the_tramo_is_the_yields(self):
        # 2027: 24000 x 0.93 / 12 = 1860 a month: 1850 < 1860 <= 2030, 1209.15 x 0.315 = 380.88225
        got = expected(year=2027, today=date(2027, 12, 31), gross=24000.0)
        assert [a for _, _, a in got] == [FLAT] * 10 + [380.88] * 2

    def test_the_tramo_is_the_one_of_the_months_so_far(self):
        # three months in: 3600 x 0.93 / 3 = 1116, tramo 3: 267.65; a twelfth would say tramo 1
        got = expected(
            start=date(2026, 1, 1), year=2027, today=date(2027, 3, 15), gross=3600.0, flat=False
        )
        assert [a for _, _, a in got] == [267.65] * 3

    def test_the_costs_so_far_lower_the_tramo_and_the_ones_to_come_do_not(self):
        """12000 over twelve months is 930 a month, tramo 3 (267.65). With 600 of costs,
        11400 x 0.93 / 12 = 883.50, tramo 2: 718.95 x 0.315 = 226.46925."""
        year = {"start": date(2026, 1, 1), "flat": False, "gross": 12000.0}
        assert {a for _, _, a in expected(**year, today=date(2026, 12, 25))} == {267.65}
        before = cost(date(2026, 12, 25), 600.0, "gestoria")
        after = cost(date(2026, 12, 26), 600.0, "gestoria")
        assert {a for _, _, a in expected([before], **year)} == {226.47}
        assert {a for _, _, a in expected([after], **year)} == {267.65}
        # the RETA itself is not a cost of its own yield
        reta = cost(date(2026, 12, 25), 600.0, "reta")
        assert {a for _, _, a in expected([reta], **year)} == {267.65}


# ---------- a purchase written off in parts --------------------------------------------------


class TestWrittenOff:
    LAPTOP = (1200.0, date(2026, 11, 2))

    @pytest.mark.parametrize(
        ("until", "counts"),
        [
            (date(2026, 11, 1), 0.0),  # the day before
            (date(2026, 11, 2), 0.8547945),  # its first day: 1200 x 0.26 / 365
            (date(2026, 12, 31), 51.2876712),  # 29 + 31 = 60 days
            (date(2027, 11, 1), 312.0),  # 365 days: 26%
        ],
    )
    def test_by_days_from_the_day_it_was_bought(self, until, counts):
        assert tax.written_off(*self.LAPTOP, until, 0.26) == pytest.approx(counts)

    def test_never_more_than_its_price(self):
        # 1000 at 26%: 365 / 0.26 = 1403.8 days. From 1 January 2023, 1403 days end on
        # 3 November 2026 (365 + 366 + 365 = 1096, and 307 of 2026)
        bought = date(2023, 1, 1)
        assert tax.written_off(1000, bought, date(2026, 11, 3), 0.26) == pytest.approx(999.39726)
        assert tax.written_off(1000, bought, date(2026, 11, 4), 0.26) == 1000
        assert tax.written_off(1000, bought, date(2040, 1, 1), 0.26) == 1000


class TestWhatCountsAgainstAYear:
    def test_the_share_that_is_for_work(self):
        day = date(2026, 5, 4)
        rows = [cost(day, 100.0, share=s) for s in (0, 0.3, 1)]
        got = [flow.deductible_by([c], 2026, date(2026, 6, 30), R) for c in rows]
        assert got == [0, pytest.approx(30), 100]
        assert flow.deductible_by(rows, 2026, date(2026, 6, 30), R) == pytest.approx(130)

    def test_a_cost_counts_from_its_day(self):
        c = cost(date(2026, 6, 30), 100.0)
        assert flow.deductible_by([c], 2026, date(2026, 6, 29), R) == 0
        assert flow.deductible_by([c], 2026, date(2026, 6, 30), R) == 100

    def test_the_share_of_a_purchase_in_parts(self):
        # half of 1200 for work: 600 x 0.26 x 60 / 365 = 25.6438
        c = cost(date(2026, 11, 2), 1200.0, "equipment", share=0.5, spread=True)
        assert flow.deductible_by([c], 2026, date(2026, 12, 31), R) == pytest.approx(25.6438356)

    def test_the_next_year_counts_its_own_days_only(self):
        c = cost(date(2026, 11, 2), 1200.0, "equipment", spread=True)
        # 1200 x 0.26 / 365 = 0.8547945 a day: 90 days to 31 March, 365 to 31 December
        assert flow.deductible_by([c], 2027, date(2027, 3, 31), R) == pytest.approx(76.9315068)
        assert flow.deductible_by([c], 2027, date(2027, 12, 31), R) == pytest.approx(312.0)

    def test_a_cost_of_an_earlier_year_paid_at_once_is_over(self):
        c = cost(date(2026, 12, 31), 100.0)
        assert flow.deductible_by([c], 2027, date(2027, 12, 31), R) == 0


# ---------- the deadlines --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "due"),
    [
        (date(2027, 1, 29), date(2027, 1, 29)),  # a Friday
        (date(2027, 1, 30), date(2027, 2, 1)),  # a Saturday, into the next month
        (date(2028, 1, 30), date(2028, 1, 31)),  # a Sunday
        (date(2027, 2, 1), date(2027, 2, 1)),  # a Monday
    ],
)
def test_a_deadline_on_a_weekend_is_the_monday(day, due):
    assert tax.working_day(day) == due


def test_the_quarters_end_where_they_end():
    assert flow.quarter_ends(2028) == (
        date(2028, 3, 31),
        date(2028, 6, 30),
        date(2028, 9, 30),
        date(2028, 12, 31),
    )


# ---------- a 130 after what was really paid -------------------------------------------------


class TestThe130AfterAPayment:
    """4000 in each of the first two quarters, no costs: 4000 x 0.95 x 0.2 = 760 owed by March
    and 1520 by June."""

    @pytest.mark.parametrize(
        ("paid", "second"),
        [
            (None, 760.0),  # not paid: what was worked out stands
            (760.0, 760.0),
            (800.0, 720.0),  # 40 too much comes off the second
            (500.0, 1020.0),  # and 260 too little is asked for in it
            (0.0, 1520.0),  # paid nothing is not "not paid"
            (2000.0, 0.0),  # more than the half year owes: nothing, never a refund
        ],
    )
    def test_the_second_takes_off_what_the_first_paid(self, paid, second):
        got = tax.quarter_payments((4000, 4000, 0, 0), (0, 0, 0, 0), 2026, (paid, None, None, None))
        assert got[0].payment == pytest.approx(760)  # its own estimate does not move
        assert got[1].payment == pytest.approx(second)

    def test_what_is_still_too_much_goes_on_to_the_third(self):
        # 2000 paid against 1520 by June; 4000 more by September owes 2280: 280
        got = tax.quarter_payments(
            (4000, 4000, 4000, 0), (0, 0, 0, 0), 2026, (2000.0, None, None, None)
        )
        assert [q.payment for q in got] == [pytest.approx(x) for x in (760, 0, 280, 0)]


@pytest.mark.parametrize(
    ("today", "status"),
    [
        (date(2026, 12, 31), "running"),
        (date(2027, 1, 1), "due"),
        (date(2027, 2, 1), "due"),  # the last day is still in time
        (date(2027, 2, 2), "late"),
    ],
)
def test_where_a_payment_stands(today, status):
    opens, deadline = date(2027, 1, 1), date(2027, 2, 1)
    assert flow._tax_status(None, opens, deadline, today) == status
    assert flow._tax_status(date(2027, 1, 15), opens, deadline, today) == "paid"
    # without a deadline (another country's return) it is never late
    assert flow._tax_status(None, opens, None, today) == ("running" if today < opens else "due")
