"""The Freelance page's money: ``flow`` in GET /api/freelance/summary, and the 130s next to it.

In, less tax, less spent, is what is left. Every figure is worked out by hand in a comment, never
read off the code. The income is a source of 1000 EUR an hour, so 3 hours are 3,000 EUR; the
tarifa plana is 88.56 a month; a 130 is (income - costs) x 0.95 x 0.2, less the ones before.

``today`` goes in the query; the app's own clock is fixed in 2028, so nothing depends on the day
the tests run and every block has happened.
"""

from __future__ import annotations

import pytest
from app.services import clock

from tests.api import payout_setup

DEC25 = "2026-12-25"


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch):
    monkeypatch.setattr(clock, "FIXED_NOW", "2028-07-03T10:00:00+00:00")
    monkeypatch.setattr(clock, "TIMEZONE", "Europe/Madrid")


def _source(client, name="Northwind", rate=1000.0) -> int:
    r = client.post(
        "/api/freelance/sources", json={"name": name, "hourly_rate": rate, "currency": "EUR"}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _income(client, source: int, *days: tuple[str, float]) -> None:
    for day, hours in days:
        r = client.post(
            "/api/freelance/blocks", json={"date": day, "source_id": source, "hours": hours}
        )
        assert r.status_code == 201, r.text


def _inputs(client, year=2026, **kw) -> None:
    body = {"year": year, "set_aside_share": 0.4, **kw}
    r = client.put(f"/api/freelance/tax-years/{year}", json=body)
    assert r.status_code == 200, r.text


def _spend(client, day: str, amount: float, category="other", **kw) -> int:
    r = client.post(
        "/api/freelance/expenses",
        json={"date": day, "category": category, "amount": amount, **kw},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _pay(client, period: str, paid_on: str, amount: float) -> None:
    r = client.put(
        f"/api/freelance/tax-payments/{period}", json={"paid_on": paid_on, "amount": amount}
    )
    assert r.status_code == 200, r.text


def _summary(client, today: str, year=2026) -> dict:
    r = client.get(f"/api/freelance/summary?year={year}&today={today}")
    assert r.status_code == 200, r.text
    return r.json()


def _flow(client, today: str, year=2026) -> dict:
    return _summary(client, today, year)["flow"]


def _tax(flow: dict) -> list[tuple[str, float, str]]:
    return [(i["period"], i["amount"], i["status"]) for i in flow["tax"]["items"]]


def _spent(flow: dict) -> list[tuple[str, float, bool]]:
    return [(i["what"], i["amount"], i["expected"]) for i in flow["spent"]["items"]]


def _fees(flow: dict) -> list[tuple[str, float, bool]]:
    return [(i["what"], i["amount"], i["expected"]) for i in flow["tax"]["fees"]]


def _payments(client, today: str, year=2026) -> list[float]:
    return [q["payment"] for q in _summary(client, today, year)["quarters"]]


@pytest.fixture
def anchor(client) -> int:
    """3,000 EUR in November and 1,000 in December, the alta on 30 October, the tarifa plana."""
    source = _source(client)
    _income(client, source, ("2026-11-10", 3), ("2026-12-10", 1))
    _inputs(client, tarifa_plana=True, start_date="2026-10-30")
    return source


# ---------- the year of the alta, whole ------------------------------------------------------


class TestTheYearOfTheAlta:
    def test_nothing_written_down(self, client, anchor):
        # RETA: November 88.56 x (1 + 2/30) = 94.464, the two days of October with it; December
        # 88.56: 183.02. The 130: (4000 - 183.02) x 0.95 x 0.2 = 725.2262. Held: 4000 x 0.4 =
        # 1600; the return is the rest, 874.77. Left: 4000 - 1600 - 183.02 = 2216.98
        s = _summary(client, DEC25)
        f = s["flow"]
        assert f["in_eur"] == 4000.0 and f["landed_eur"] == 0.0
        assert _fees(f) == [("November", 94.46, True), ("December", 88.56, True)]
        assert (f["spent"]["total"], f["spent"]["items"]) == (0.0, [])
        assert _tax(f) == [("Q4", 725.23, "running"), ("year", 874.77, "running")]
        # the RETA goes on top of the share held: 1600 + 183.02
        assert (f["tax"]["total"], f["tax"]["paid"]) == (1783.02, 0.0)
        assert f["left_eur"] == 2216.98
        # 2216.98 / 4000 = 0.554245; and over 4 hours, 554.245
        assert f["left_share"] == 0.5542
        assert f["left_per_hour"] in (554.24, 554.25)  # a tie on paper
        q4 = s["quarters"][3]
        # (4000 - 183.02) = 3816.98, 5% = 190.849 -> 3626.131
        assert (q4["costs_ytd"], q4["yield_ytd"], q4["payment"]) == (183.02, 3626.13, 725.23)
        assert [i["deadline"] for i in f["tax"]["items"]] == ["2027-02-01", "2027-06-30"]
        assert [i["opens"] for i in f["tax"]["items"]] == ["2027-01-01", "2027-01-01"]

    def test_a_laptop_is_spent_whole_and_deducted_by_days(self, client, anchor):
        # 60 days (2 November to 31 December) x 0.26 / 365 x 1200 = 51.2877
        # (4000 - 183.02 - 51.2877) x 0.19 = 715.4815; left 4000 - 1783.02 - 1200 = 1016.98
        _spend(client, "2026-11-02", 1200.0, "equipment", what="Laptop")
        s = _summary(client, DEC25)
        f = s["flow"]
        assert s["quarters"][3]["costs_ytd"] == 234.31  # 183.02 + 51.2877 = 234.3077
        assert _tax(f) == [("Q4", 715.48, "running"), ("year", 884.52, "running")]
        assert (f["spent"]["total"], f["left_eur"]) == (1200.0, 1016.98)

    def test_a_130_counts_for_what_was_paid(self, client, anchor):
        _pay(client, "2026/Q4", "2027-01-15", 700.0)
        f = _flow(client, "2027-01-20")
        assert _tax(f) == [("Q4", 700.0, "paid"), ("year", 900.0, "due")]
        assert f["tax"]["items"][0]["estimate"] == 725.23  # what was worked out is still told
        assert (f["tax"]["total"], f["tax"]["paid"]) == (1783.02, 700.0)
        assert f["left_eur"] == 2216.98

    def test_once_the_return_is_paid_the_tax_is_what_was_paid(self, client, anchor):
        _pay(client, "2026/Q4", "2027-01-15", 700.0)
        _pay(client, "2026/year", "2027-06-20", 650.0)
        f = _flow(client, "2027-06-21")
        assert _tax(f) == [("Q4", 700.0, "paid"), ("year", 650.0, "paid")]
        assert (f["tax"]["total"], f["tax"]["paid"]) == (1533.02, 1350.0)
        assert f["left_eur"] == 2466.98  # 4000 - 1350 - 183.02

    def test_a_return_that_gives_money_back(self, client, anchor):
        _pay(client, "2026/Q4", "2027-01-15", 700.0)
        _pay(client, "2026/year", "2027-06-20", -120.0)
        f = _flow(client, "2027-06-21")
        assert (f["tax"]["total"], f["tax"]["paid"]) == (763.02, 580.0)
        assert f["left_eur"] == 3236.98  # 4000 - 580 - 183.02

    def test_the_forecast_of_the_year_has_only_the_months_since_the_alta(self, client, anchor):
        # November and December, and the two days: 88.56 x 2.0667 = 183.024; not 12 months
        figures = _summary(client, DEC25)["projection"]["figures"]
        assert figures["reta_annual"] == 183.02


# ---------- the RETA -------------------------------------------------------------------------


class TestTheReta:
    @pytest.mark.parametrize(
        ("start", "rows"),
        [
            ("2026-11-01", [("November", 88.56, True), ("December", 88.56, True)]),
            # 31 October alone: 88.56 x (1 + 1/30) = 91.512
            ("2026-10-31", [("November", 91.51, True), ("December", 88.56, True)]),
            ("2026-12-01", [("December", 88.56, True)]),
            ("2026-12-10", []),  # charged in January
            ("2027-03-05", []),  # not yet
            (None, []),
        ],
    )
    def test_the_day_of_the_alta(self, client, start, rows):
        _inputs(client, tarifa_plana=True, start_date=start)
        f = _flow(client, DEC25)
        assert _fees(f) == rows
        assert f["tax"]["total"] == pytest.approx(sum(a for _, a, _ in rows))
        assert f["spent"] == {"total": 0.0, "paid": 0.0, "items": [], "carried": []}

    def test_an_alta_in_december_is_charged_in_january(self, client):
        # 10 to 31 December is 22 days: 88.56 x (1 + 22/30) = 153.504. The day is told once, in
        # 2026: the next year inherits it
        _inputs(client, tarifa_plana=True, start_date="2026-12-10")
        f = _flow(client, "2027-01-15", 2027)
        (row,) = f["tax"]["fees"]
        assert (row["what"], row["date"], row["amount"]) == ("January", "2027-01-31", 153.5)
        assert row["id"] is None and row["paid_on"] is None and row["category"] == "reta"
        assert f["tax"]["fees_carried"] == []

    def test_no_day_is_no_surprise(self, client):
        """An income and no alta: no cuota, and the 130 is on the income alone."""
        _income(client, _source(client), ("2026-11-10", 4))
        s = _summary(client, DEC25)
        assert s["tax_inputs"]["start_date"] is None
        assert s["flow"]["tax"]["fees"] == []
        assert _payments(client, DEC25) == [0.0, 0.0, 0.0, 760.0]  # 4000 x 0.19

    def test_after_twelve_full_months_the_tramos_cuota(self, client, anchor):
        # 24000 in 2027: x 0.93 / 12 = 1860 a month, tramo 8: 1209.15 x 0.315 = 380.88. January to
        # October are flat (885.60), November and December are not (761.76): 1647.36
        _income(client, anchor, ("2027-02-10", 12), ("2027-08-10", 12))
        f = _flow(client, "2027-12-20", 2027)
        assert [a for _, a, _ in _fees(f)] == [88.56] * 10 + [380.88] * 2
        assert f["tax"]["total"] == 11247.36  # and 24000 x 0.4

    @pytest.mark.parametrize("order", [("November", "December"), ("December", "November")])
    def test_marking_them_paid_in_any_order(self, client, anchor, order):
        saved = {"November": ("2026-11-30", 94.46), "December": ("2026-12-31", 88.56)}
        for i, what in enumerate(order, start=1):
            day, amount = saved[what]
            _spend(client, day, amount, "reta", what=what, paid_on=day)
            f = _flow(client, DEC25)
            assert sorted(_fees(f)) == sorted((w, saved[w][1], w not in order[:i]) for w in saved)
            assert (f["tax"]["total"], f["spent"]["total"]) == (1783.02, 0.0)
            assert _tax(f)[0] == ("Q4", 725.23, "running")
        assert f["tax"]["paid"] == 183.02

    def test_one_covers_its_month_whatever_it_was(self, client, anchor):
        first = _spend(client, "2026-11-05", 10.0, "reta", what="A part")
        f = _flow(client, DEC25)
        assert _fees(f) == [("A part", 10.0, False), ("December", 88.56, True)]
        assert f["tax"]["total"] == 1698.56
        # a second one in the month adds up, and the cuota comes back when both are gone
        second = _spend(client, "2026-11-30", 84.46, "reta", what="The rest")
        assert _flow(client, DEC25)["tax"]["total"] == 1783.02
        for row in (first, second):
            assert client.delete(f"/api/freelance/expenses/{row}").status_code == 204
        assert _fees(_flow(client, DEC25)) == [
            ("November", 94.46, True),
            ("December", 88.56, True),
        ]

    def test_the_tramo_takes_off_this_years_part_of_an_older_purchase(self, client):
        """10,000 of equipment bought in 2025 and written off in parts: 2026 takes 365 days, 2600.
        (12000 - 2600) x 0.93 / 12 = 728.50 a month: 670 < 728.50 <= 900, tramo 2, 718.95 x 0.315 =
        226.47. The 130 of the same page takes that 2600 off; without it the yield would be 930 a
        month, tramo 3, 267.65."""
        _inputs(client, tarifa_plana=False, start_date="2026-01-01")
        _income(client, _source(client), ("2026-02-10", 12))
        _spend(client, "2025-07-01", 10000.0, "equipment", what="Workshop", paid_on="2025-07-01")
        f = _flow(client, "2026-12-31")
        assert {a for _, a, _ in _fees(f)} == {226.47}


# ---------- which year, and when it is looked at ---------------------------------------------


class TestTheYearAskedFor:
    @pytest.mark.parametrize(
        ("today", "q4", "returned"),
        [
            ("2026-12-31", "running", "running"),
            ("2027-01-01", "due", "due"),
            ("2027-02-01", "due", "due"),  # 30 January is a Saturday: the Monday is in time
            ("2027-02-02", "late", "due"),
            ("2027-06-30", "late", "due"),
            ("2027-07-01", "late", "late"),
        ],
    )
    def test_the_figures_of_a_year_stay_and_its_payments_fall_due(
        self, client, anchor, today, q4, returned
    ):
        f = _flow(client, today)
        assert _tax(f) == [("Q4", 725.23, q4), ("year", 874.77, returned)]
        assert (f["tax"]["total"], f["left_eur"]) == (1783.02, 2216.98)

    def test_early_in_the_year_only_what_has_begun(self, client):
        """The alta in January, looked at in May: two quarters, five cuotas."""
        _inputs(client, tarifa_plana=True, start_date="2026-01-01")
        _income(client, _source(client), ("2026-02-10", 4))
        s = _summary(client, "2026-05-10")
        # Q1: (4000 - 3 x 88.56 = 265.68) = 3734.32 x 0.19 = 709.5208
        # Q2 so far: (4000 - 5 x 88.56 = 442.80) x 0.19 = 675.868, under what Q1 owes: 0
        assert _tax(s["flow"]) == [
            ("Q1", 709.52, "late"),
            ("Q2", 0.0, "running"),
            ("year", 890.48, "running"),  # 1600 - 709.52
        ]
        assert [q["status"] for q in s["quarters"]] == ["late", "running", "future", "future"]
        assert s["flow"]["tax"]["total"] == 2042.8  # 1600 + 442.80

    def test_a_year_to_come_is_empty(self, client, anchor):
        s = _summary(client, DEC25, 2027)
        assert [q["status"] for q in s["quarters"]] == ["future"] * 4
        f = s["flow"]
        assert (f["in_eur"], f["left_eur"], f["left_share"], f["left_per_hour"]) == (0, 0, 0, 0)
        assert f["tax"]["items"] == [] and f["spent"]["items"] == []
        # what 2026 leaves unpaid is not carried before 2027 begins
        assert f["tax"]["carried"] == [] and f["spent"]["carried"] == []
        assert f["tax"]["fees"] == [] and f["tax"]["fees_carried"] == []

    def test_an_expense_of_a_year_to_come_is_already_its_own(self, client, anchor):
        _spend(client, "2027-01-10", 100.0, "software", what="Licence")
        f = _flow(client, DEC25, 2027)
        assert (f["spent"]["total"], f["left_eur"]) == (100.0, -100.0)
        assert _flow(client, DEC25)["spent"]["total"] == 0.0

    def test_an_expense_later_this_year_counts_in_it_now(self, client):
        _income(client, _source(client), ("2026-11-10", 4))
        _spend(client, "2026-12-20", 100.0, "gestoria")
        f = _flow(client, "2026-11-20")
        # spent whole, and off the 130 of its quarter: 3900 x 0.19 = 741
        assert (f["spent"]["total"], f["left_eur"]) == (100.0, 2300.0)
        assert _tax(f) == [("Q4", 741.0, "running"), ("year", 859.0, "running")]


class TestNoIncome:
    def test_expenses_alone_leave_less_than_nothing(self, client):
        _spend(client, "2026-03-02", 60.0, "gestoria")
        _spend(client, "2026-05-02", 40.5, "software")
        s = _summary(client, "2026-07-10")
        f = s["flow"]
        assert (f["in_eur"], f["spent"]["total"], f["left_eur"]) == (0.0, 100.5, -100.5)
        assert (f["left_share"], f["left_per_hour"]) == (0.0, 0.0)
        empty = dict.fromkeys(("items", "carried", "fees", "fees_carried"), [])
        assert f["tax"] == {"total": 0.0, "paid": 0.0, **empty}
        assert [q["payment"] for q in s["quarters"]] == [0.0] * 4
        assert [q["yield_ytd"] for q in s["quarters"]] == [0.0] * 4

    def test_with_an_alta_there_is_a_130_of_nothing_to_declare(self, client):
        _inputs(client, tarifa_plana=True, start_date="2026-10-30")
        f = _flow(client, "2027-01-10")
        assert _tax(f) == [("Q4", 0.0, "due")]  # and no return: nothing is held
        assert f["left_eur"] == -183.02

    def test_an_empty_year_is_all_zeros(self, client):
        f = _flow(client, DEC25)
        assert f["weeks"] == [] and f["in_eur"] == f["landed_eur"] == f["left_eur"] == 0.0


# ---------- the 130s along a year ------------------------------------------------------------


class TestTheQuarters:
    def test_a_loss_between_two_good_quarters(self, client):
        # Q1 4000 x 0.19 = 760. Q2 brings nothing and costs 3000: 1000 x 0.19 = 190, already paid:
        # 0. Q3 5000: (9000 - 3000) x 0.19 = 1140, less 760 = 380. Held 3600, the return 2460
        source = _source(client)
        _income(client, source, ("2026-02-10", 4), ("2026-08-10", 5))
        _spend(client, "2026-05-10", 3000.0)
        assert _payments(client, "2026-09-15") == [760.0, 0.0, 380.0, 0.0]
        f = _flow(client, "2026-09-15")
        # a quarter with nothing in it and no alta has nothing to declare
        assert _tax(f) == [
            ("Q1", 760.0, "late"),
            ("Q3", 380.0, "running"),
            ("year", 2460.0, "running"),
        ]
        assert f["left_eur"] == 2400.0  # 9000 - 3600 - 3000

    @pytest.mark.parametrize(
        ("paid", "second", "rest"),
        [
            # 4000 a quarter: 760 and 760 worked out, 3200 held
            (800.0, 720.0, 1680.0),  # paid 40 more: off the second, the year's 1520 is the same
            (500.0, 1020.0, 1680.0),  # paid 260 less: asked for in the second
            (0.0, 1520.0, 1680.0),
            (2000.0, 0.0, 1200.0),  # more than both owe: the return gets the rest
        ],
    )
    def test_the_next_one_takes_off_what_was_really_paid(self, client, paid, second, rest):
        _income(client, _source(client), ("2026-02-10", 4), ("2026-05-10", 4))
        _pay(client, "2026/Q1", "2026-04-15", paid)
        f = _flow(client, "2026-06-15")
        assert _tax(f) == [
            ("Q1", paid, "paid"),
            ("Q2", second, "running"),
            ("year", rest, "running"),
        ]
        assert f["tax"]["total"] == 3200.0

    def test_more_paid_than_held_is_the_tax_of_the_year(self, client):
        _income(client, _source(client), ("2026-02-10", 4))
        _pay(client, "2026/Q1", "2026-04-15", 1800.0)  # 1600 is held
        f = _flow(client, "2026-04-20")
        assert _tax(f) == [("Q1", 1800.0, "paid")]  # nothing is left for the return
        assert (f["tax"]["total"], f["left_eur"]) == (1800.0, 2200.0)

    @pytest.mark.parametrize(
        ("share", "payment", "returned"),
        [
            (0, 760.0, 840.0),  # 4000 x 0.19: nothing of it counts
            (0.3, 703.0, 897.0),  # (4000 - 300) x 0.19
            (1, 570.0, 1030.0),  # (4000 - 1000) x 0.19
        ],
    )
    def test_the_share_that_is_for_work_moves_the_130_and_not_what_is_left(
        self, client, share, payment, returned
    ):
        _income(client, _source(client), ("2026-11-10", 4))
        _spend(client, "2026-11-12", 1000.0, "internet", deductible_share=share)
        f = _flow(client, DEC25)
        assert _tax(f) == [("Q4", payment, "running"), ("year", returned, "running")]
        assert (f["spent"]["total"], f["left_eur"]) == (1000.0, 1400.0)
        # 1400 of 4000, over 4 hours
        assert (f["left_share"], f["left_per_hour"]) == (0.35, 350.0)

    def test_a_purchase_goes_on_counting_the_year_after(self, client):
        """1200 on 2 November 2026: 0.8547945 a day. The days of 2027 are 90, 181, 273 and 365:
        76.93, 154.72, 233.36, 312.00; the 60 of 2026 are over, and so is the spending."""
        _income(client, _source(client), ("2027-02-10", 4))
        _spend(client, "2026-11-02", 1200.0, "equipment", paid_on="2026-11-02")
        s = _summary(client, "2027-03-20", 2027)
        assert [q["costs_ytd"] for q in s["quarters"]] == [76.93, 154.72, 233.36, 312.0]
        assert s["quarters"][0]["payment"] == 745.38  # (4000 - 76.9315) x 0.19 = 745.3830
        assert (s["flow"]["spent"]["total"], s["flow"]["left_eur"]) == (0.0, 2400.0)

    def test_and_stops_at_its_price(self, client):
        """1000 on 1 January 2023: 0.7123288 a day. 1096 days to the end of 2025 are 780.7123; in
        2026, 90 days are 64.11, 181 are 128.93, 273 are 194.47, and the year reaches the price:
        1000 - 780.7123 = 219.29, not the 260 of 365 days."""
        _spend(client, "2023-01-01", 1000.0, "equipment", paid_on="2023-01-01")
        got = [q["costs_ytd"] for q in _summary(client, DEC25)["quarters"]]
        assert got == [64.11, 128.93, 194.47, 219.29]
        got = [q["costs_ytd"] for q in _summary(client, "2027-05-01", 2027)["quarters"]]
        assert got == [0.0] * 4

    def test_one_not_spread_counts_whole_in_its_year_and_never_again(self, client):
        _spend(client, "2026-11-02", 1200.0, "equipment", spread=False, paid_on="2026-11-02")
        got = [q["costs_ytd"] for q in _summary(client, DEC25)["quarters"]]
        assert got == [0.0, 0.0, 0.0, 1200.0]
        got = [q["costs_ytd"] for q in _summary(client, "2027-05-01", 2027)["quarters"]]
        assert got == [0.0] * 4


# ---------- another country ------------------------------------------------------------------


class TestAnotherCountry:
    @pytest.fixture(autouse=True)
    def _abroad(self, client):
        assert client.put("/api/config", json={"country": "DE"}).status_code == 200

    @pytest.mark.parametrize("spread", [True, False])
    def test_one_payment_the_whole_share_and_no_reta(self, client, spread):
        _income(client, _source(client), ("2026-11-10", 4))
        _inputs(client, tarifa_plana=True, start_date="2026-10-30", set_aside_share=0.3)
        _spend(client, "2026-11-02", 1200.0, "equipment", spread=spread)
        s = _summary(client, DEC25)
        f = s["flow"]
        assert s["quarters"] == []
        assert _tax(f) == [("year", 1200.0, "running")]  # 30% of 4000
        assert f["tax"]["items"][0]["deadline"] is None
        assert _spent(f) == [("Equipment", 1200.0, False)]
        assert f["left_eur"] == 1600.0  # 4000 - 1200 - 1200

    def test_the_social_security_written_down_is_tax_too(self, client):
        _income(client, _source(client), ("2026-11-10", 4))
        _inputs(client, set_aside_share=0.3)
        _spend(client, "2026-11-30", 250.0, "reta", what="November", paid_on="2026-11-30")
        f = _flow(client, DEC25)
        assert _fees(f) == [("November", 250.0, False)]
        # 1200 held and 250 on top; 4000 - 1450
        assert (f["tax"]["total"], f["tax"]["paid"], f["spent"]["total"]) == (1450.0, 250.0, 0.0)
        assert f["left_eur"] == 2550.0

    def test_due_when_the_year_is_over_and_never_late(self, client):
        _income(client, _source(client), ("2026-11-10", 4))
        _inputs(client, set_aside_share=0.3)
        assert _tax(_flow(client, "2027-01-01")) == [("year", 1200.0, "due")]
        assert _tax(_flow(client, "2028-06-01")) == [("year", 1200.0, "due")]
        _pay(client, "2026/year", "2027-05-20", 900.0)
        f = _flow(client, "2027-05-21")
        assert _tax(f) == [("year", 900.0, "paid")]
        assert f["left_eur"] == 3100.0

    def test_the_year_before_is_carried_there_too(self, client):
        _income(client, _source(client), ("2026-11-10", 4))
        _inputs(client, set_aside_share=0.3, start_date="2026-10-30")
        f = _flow(client, "2027-01-10", 2027)
        assert [(i["period"], i["amount"]) for i in f["tax"]["carried"]] == [("year", 1200.0)]
        assert f["tax"]["total"] == 0.0 and f["spent"]["carried"] == []


# ---------- what last year left unpaid -------------------------------------------------------


class TestCarried:
    def test_the_last_130_the_return_and_the_costs_ride_along_and_add_to_nothing(
        self, client, anchor
    ):
        _spend(client, "2026-12-15", 60.0, "gestoria", what="Accounts", deductible_share=0)
        _spend(client, "2026-12-16", 45.0, "software", what="Editor", paid_on="2026-12-16")
        f = _flow(client, "2027-01-20", 2027)
        # Q4: (4000 - 183.02 - 45) x 0.19 = 716.6762; the return 1600 - 716.68
        assert [
            (i["year"], i["period"], i["amount"], i["status"], i["deadline"])
            for i in f["tax"]["carried"]
        ] == [
            (2026, "Q4", 716.68, "due", "2027-02-01"),
            (2026, "year", 883.32, "due", "2027-06-30"),
        ]
        # the two cuotas nobody wrote down, and the bill to pay; not the one that is paid
        fees = {(c["what"], c["amount"]) for c in f["tax"]["fees_carried"]}
        assert fees == {("November", 94.46), ("December", 88.56)}
        assert [(c["what"], c["amount"]) for c in f["spent"]["carried"]] == [("Accounts", 60.0)]
        # 2027 itself: no income, and January's cuota
        assert (f["tax"]["total"], f["tax"]["paid"]) == (88.56, 0.0)
        assert _fees(f) == [("January", 88.56, True)]
        assert (f["spent"]["total"], f["left_eur"]) == (0.0, -88.56)

    def test_paid_it_is_carried_no_more(self, client, anchor):
        for day, amount in (("2026-11-30", 94.46), ("2026-12-31", 88.56)):
            _spend(client, day, amount, "reta", what=day, paid_on=day)
        bill = _spend(client, "2026-12-15", 60.0, "gestoria")
        _pay(client, "2026/Q4", "2027-01-15", 700.0)
        f = _flow(client, "2027-01-20", 2027)
        # what is left of the 1600 held is the return
        assert [(i["period"], i["amount"]) for i in f["tax"]["carried"]] == [("year", 900.0)]
        assert [c["id"] for c in f["spent"]["carried"]] == [bill]
        assert f["tax"]["fees_carried"] == []

        body = {"date": "2026-12-15", "category": "gestoria", "amount": 60.0}
        r = client.put(f"/api/freelance/expenses/{bill}", json={**body, "paid_on": "2027-01-19"})
        assert r.status_code == 200
        _pay(client, "2026/year", "2027-06-20", 650.0)
        f = _flow(client, "2027-06-21", 2027)
        assert f["tax"]["carried"] == [] and f["spent"]["carried"] == []
        # 2027 itself: six cuotas so far, 531.36
        assert (f["tax"]["total"], len(f["tax"]["fees"])) == (531.36, 6)

    def test_not_the_first_three_quarters(self, client):
        source = _source(client)
        days = ("2026-02-10", "2026-05-10", "2026-08-10", "2026-11-10")
        _income(client, source, *[(d, 1) for d in days])
        f = _flow(client, "2027-01-20")
        assert _tax(f) == [
            ("Q1", 190.0, "late"),
            ("Q2", 190.0, "late"),
            ("Q3", 190.0, "late"),
            ("Q4", 190.0, "due"),
            ("year", 840.0, "due"),  # 1600 - 760
        ]
        f = _flow(client, "2027-01-20", 2027)
        assert [i["period"] for i in f["tax"]["carried"]] == ["Q4", "year"]

    def test_a_130_of_nothing_is_not_carried(self, client):
        # all the income in the first quarter: 760 then, and 0 in the fourth
        _income(client, _source(client), ("2026-02-10", 4))
        f = _flow(client, "2027-01-20", 2027)
        assert [(i["period"], i["amount"]) for i in f["tax"]["carried"]] == [("year", 840.0)]

    def test_only_from_the_year_before(self, client, anchor):
        _spend(client, "2026-12-15", 60.0, "gestoria")
        f = _flow(client, "2028-01-20", 2028)
        assert f["tax"]["carried"] == []
        assert "Gestoría" not in {c["what"] for c in f["spent"]["carried"]}

    def test_a_past_year_shows_what_was_left_to_it(self, client):
        _income(client, _source(client), ("2025-11-10", 4))
        _spend(client, "2025-12-15", 60.0, "gestoria", deductible_share=0)
        f = _flow(client, "2027-03-01", 2026)
        assert [(i["year"], i["period"], i["amount"]) for i in f["tax"]["carried"]] == [
            (2025, "Q4", 760.0),
            (2025, "year", 840.0),
        ]
        assert [c["amount"] for c in f["spent"]["carried"]] == [60.0]
        assert (f["tax"]["total"], f["spent"]["total"], f["left_eur"]) == (0.0, 0.0, 0.0)


# ---------- the weeks ------------------------------------------------------------------------


class TestTheWeeks:
    """100 EUR an hour here: the payouts are not what was estimated, on purpose."""

    def test_paid_and_not_paid_the_latest_first(self, client):
        source = _source(client, rate=100.0)
        _income(client, source, ("2026-11-03", 2), ("2026-11-05", 1), ("2026-11-10", 3))
        payout_setup.post(client, source, "2026-11-02", 290.0)
        f = _flow(client, "2026-11-12")
        assert f["weeks"] == [
            {
                "week_start": "2026-11-09",
                "week": 46,
                "source_id": source,
                "source": "Northwind",
                "amount_eur": 300.0,
                "paid": False,
                "over": False,
            },
            {
                "week_start": "2026-11-02",
                "week": 45,
                "source_id": source,
                "source": "Northwind",
                "amount_eur": 290.0,
                "paid": True,
                "over": True,
            },
        ]
        assert (f["in_eur"], f["landed_eur"]) == (590.0, 290.0)

    @pytest.mark.parametrize(("today", "over"), [("2026-11-15", False), ("2026-11-16", True)])
    def test_a_week_is_over_after_its_sunday(self, client, today, over):
        _income(client, _source(client, rate=100.0), ("2026-11-10", 3))
        assert [w["over"] for w in _flow(client, today)["weeks"]] == [over]

    def test_two_sources_in_one_week_are_two_rows(self, client):
        second = _source(client, "Beta", 50.0)
        first = _source(client, "Alpha", 100.0)
        _income(client, second, ("2026-11-10", 2), ("2026-11-11", 2))
        _income(client, first, ("2026-11-10", 1))
        payout_setup.post(client, second, "2026-11-09", 180.0)
        weeks = _flow(client, "2026-11-20")["weeks"]
        assert [(w["source"], w["amount_eur"], w["paid"]) for w in weeks] == [
            ("Alpha", 100.0, False),
            ("Beta", 180.0, True),
        ]
        assert {w["week_start"] for w in weeks} == {"2026-11-09"}

    @pytest.mark.parametrize(
        ("payout", "in_2026", "in_2027"),
        [
            (None, 200.0, 100.0),
            (330.0, 220.0, 110.0),  # two hours before New Year, one after: 2 to 1
        ],
    )
    def test_a_week_across_new_year_gives_each_year_its_days(
        self, client, payout, in_2026, in_2027
    ):
        source = _source(client, rate=100.0)
        _income(client, source, ("2026-12-30", 2), ("2027-01-02", 1))
        if payout:
            payout_setup.post(client, source, "2026-12-28", payout)
        for year, amount in ((2026, in_2026), (2027, in_2027)):
            f = _flow(client, "2027-01-10", year)
            assert [
                (w["week_start"], w["week"], w["amount_eur"], w["paid"]) for w in f["weeks"]
            ] == [("2026-12-28", 53, amount, payout is not None)]
            assert f["in_eur"] == amount

    def test_a_payout_of_a_week_without_hours_is_a_week_too(self, client):
        source = _source(client, rate=100.0)
        payout_setup.post(client, source, "2026-11-09", 75.0)
        f = _flow(client, "2026-11-20")
        assert [(w["week_start"], w["amount_eur"], w["paid"]) for w in f["weeks"]] == [
            ("2026-11-09", 75.0, True)
        ]
        assert f["left_per_hour"] == 0.0  # no hours to share it over
