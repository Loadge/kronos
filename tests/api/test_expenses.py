"""The writes behind the Freelance page: the expenses, the tax payments and the day of the alta.

What is refused and what is written, the undo of each one, the wipe, and the backup. What the
figures do with them is in test_flow.py. "Today" is Tuesday 10 November 2026 unless a test moves
it: the clock is fixed, so nothing depends on the day the tests run.
"""

from __future__ import annotations

import copy

import pytest
from app.services import clock

TODAY = "2026-11-10"
EXPENSES = "/api/freelance/expenses"
PAYMENTS = "/api/freelance/tax-payments"


def _at(monkeypatch, instant: str) -> None:
    monkeypatch.setattr(clock, "FIXED_NOW", instant)


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch):
    monkeypatch.setattr(clock, "TIMEZONE", "Europe/Madrid")
    _at(monkeypatch, "2026-11-10T10:00:00+00:00")


def _body(**kw) -> dict:
    return {"date": "2026-11-02", "category": "software", "what": "Editor", "amount": 45.0, **kw}


def _add(client, **kw) -> dict:
    r = client.post(EXPENSES, json=_body(**kw))
    assert r.status_code == 201, r.text
    return r.json()


def _refused(client, status=422, **kw) -> str:
    """The write is refused and leaves nothing behind."""
    before = client.get(EXPENSES).json()
    r = client.post(EXPENSES, json=_body(**kw))
    assert r.status_code == status, r.text
    assert client.get(EXPENSES).json() == before
    return r.text


def _pay(client, period: str, paid_on: str, amount: float):
    return client.put(f"{PAYMENTS}/{period}", json={"paid_on": paid_on, "amount": amount})


def _data(client) -> dict:
    return {k: v for k, v in client.get("/api/backup").json().items() if k != "exported_at"}


# ---------- an expense -----------------------------------------------------------------------


class TestWritingAnExpense:
    def test_what_is_sent_is_what_is_kept(self, client):
        row = _add(client, what="  Editor  ", paid_on="2026-11-03", deductible_share=0.3)
        assert row == {
            "id": row["id"],
            "date": "2026-11-02",
            "category": "software",
            "what": "Editor",
            "amount": 45.0,
            "paid_on": "2026-11-03",
            "deductible_share": 0.3,
            "spread": False,
        }
        assert client.get(EXPENSES).json() == [row]

    def test_the_list_is_oldest_first_and_by_year(self, client):
        for day in ("2026-11-02", "2026-01-01", "2025-12-31", "2026-12-31", "2027-01-01"):
            _add(client, date=day)

        def days(query=""):
            return [e["date"] for e in client.get(EXPENSES + query).json()]

        assert days() == ["2025-12-31", "2026-01-01", "2026-11-02", "2026-12-31", "2027-01-01"]
        assert days("?year=2026") == ["2026-01-01", "2026-11-02", "2026-12-31"]
        assert days("?year=2024") == []

    @pytest.mark.parametrize(
        ("category", "name"),
        [
            ("reta", "RETA"),
            ("equipment", "Equipment"),
            ("software", "Software"),
            ("gestoria", "Gestoría"),
            ("internet", "Internet"),
            ("other", "Other"),
        ],
    )
    def test_without_a_name_it_is_called_after_its_category(self, client, category, name):
        assert _add(client, category=category, what="   ")["what"] == name
        body = _body(category=category, date="2026-11-03")
        del body["what"]
        assert client.post(EXPENSES, json=body).json()["what"] == name

    @pytest.mark.parametrize(
        ("category", "name"),
        [("reta", "Social security"), ("gestoria", "Accountant"), ("other", "Other")],
    )
    def test_and_in_another_country_not_in_spanish(self, client, category, name):
        assert client.put("/api/config", json={"country": "DE"}).status_code == 200
        assert _add(client, category=category, what="")["what"] == name

    def test_a_name_has_120_characters_at_most(self, client):
        assert _add(client, what=f"  {'x' * 120}  ")["what"] == "x" * 120
        _refused(client, what="x" * 121)

    @pytest.mark.parametrize("amount", [0, 0.004, -0.01, -45, None, "a lot"])
    def test_an_amount_is_at_least_a_cent(self, client, amount):
        _refused(client, amount=amount)

    def test_an_amount_is_kept_in_cents(self, client):
        assert _add(client, amount=0.01)["amount"] == 0.01
        assert _add(client, amount=10.126)["amount"] == 10.13
        assert _add(client, amount=10.124)["amount"] == 10.12

    @pytest.mark.parametrize(
        "bad",
        [
            {"category": "food"},
            {"category": "RETA"},
            {"category": None},
            {"date": "2026-02-30"},
            {"date": "1999-12-31"},
            {"date": "2101-01-01"},
            {"deductible_share": 1.01},
            {"deductible_share": -0.1},
        ],
    )
    def test_what_makes_no_sense_is_refused(self, client, bad):
        _refused(client, **bad)

    @pytest.mark.parametrize("share", [0, 0.3, 1])
    def test_the_share_for_work_goes_from_nothing_to_all(self, client, share):
        assert _add(client, deductible_share=share)["deductible_share"] == share


class TestWhenItWasPaid:
    @pytest.mark.parametrize("paid_on", [None, "2026-11-01", TODAY, "2026-11-11"])
    def test_not_yet_or_up_to_tomorrow(self, client, paid_on):
        """The day after is allowed: the phone may be in a time zone ahead."""
        assert _add(client, paid_on=paid_on)["paid_on"] == paid_on

    def test_not_two_days_ahead(self, client):
        assert "has not come yet" in _refused(client, paid_on="2026-11-12")
        row = _add(client)
        r = client.put(f"{EXPENSES}/{row['id']}", json=_body(paid_on="2026-11-12"))
        assert r.status_code == 422
        assert client.get(EXPENSES).json() == [row]

    def test_today_is_the_one_of_the_configured_zone(self, client, monkeypatch):
        # 23:30 UTC on the 10th is already the 11th in Madrid, so the 12th is tomorrow
        _at(monkeypatch, "2026-11-10T23:30:00+00:00")
        assert _add(client, paid_on="2026-11-12")["paid_on"] == "2026-11-12"
        _refused(client, what="Another", paid_on="2026-11-13")

    def test_an_expense_may_fall_due_ahead(self, client):
        assert _add(client, date="2026-12-20")["date"] == "2026-12-20"

    def test_to_paid_and_back(self, client):
        row = _add(client)
        url = f"{EXPENSES}/{row['id']}"
        paid = client.put(url, json=_body(paid_on=TODAY))
        assert paid.status_code == 200 and paid.json() == {**row, "paid_on": TODAY}
        back = client.put(url, json=_body(paid_on=None))
        assert back.json() == row
        assert client.get(EXPENSES).json() == [row]


class TestWrittenOffInParts:
    @pytest.mark.parametrize(
        ("category", "amount", "spread"),
        [
            ("equipment", 300.0, False),  # up to 300 it goes at once
            ("equipment", 300.004, False),  # 300.00 in cents
            ("equipment", 300.01, True),
            ("software", 900.0, False),  # only equipment
        ],
    )
    def test_the_rule_when_nobody_says(self, client, category, amount, spread):
        assert _add(client, category=category, amount=amount)["spread"] is spread

    def test_said_by_hand_it_is_as_said(self, client):
        assert _add(client, amount=100.0, spread=True)["spread"] is True
        assert _add(client, category="equipment", amount=900.0, spread=False)["spread"] is False

    def test_a_change_applies_the_rule_again(self, client):
        row = _add(client, category="equipment", amount=900.0)
        url = f"{EXPENSES}/{row['id']}"
        cheaper = _body(category="equipment", amount=200.0)
        assert client.put(url, json=cheaper).json()["spread"] is False
        assert client.put(url, json={**cheaper, "spread": True}).json()["spread"] is True


class TestTheSameTwice:
    def test_the_same_one_is_a_conflict(self, client):
        _add(client)
        text = _refused(client, status=409)
        assert "Editor of 2026-11-02 for 45.00 is already there" in text

    @pytest.mark.parametrize(
        "same",
        [
            {"what": "EDITOR"},
            {"what": " editor "},
            {"amount": 45.004},  # 45.00 in cents
            {"paid_on": TODAY, "deductible_share": 0.5, "spread": True},
        ],
    )
    def test_nor_with_other_capitals_or_paid_since(self, client, same):
        _add(client)
        _refused(client, status=409, **same)

    def test_nor_with_other_capitals_on_an_accent(self, client):
        """The name Kronos gives by itself has one: "Gestoría"."""
        _add(client, category="gestoria", what="")
        _refused(client, status=409, category="gestoria", what="GESTORÍA")

    def test_nor_twice_without_a_name(self, client):
        _add(client, category="internet", what="")
        _refused(client, status=409, category="internet", what="internet")

    @pytest.mark.parametrize(
        "other",
        [
            {"date": "2026-11-03"},
            {"amount": 45.01},
            {"category": "other"},
            {"what": "Editor, May"},
        ],
    )
    def test_another_one_is_written(self, client, other):
        _add(client)
        _add(client, **other)
        assert len(client.get(EXPENSES).json()) == 2


class TestChangingAndRemoving:
    def test_a_change_replaces_every_field(self, client):
        row = _add(client, paid_on="2026-11-03", deductible_share=0.3)
        new = {"date": "2026-10-01", "category": "internet", "what": "Fibre", "amount": 30.126}
        r = client.put(f"{EXPENSES}/{row['id']}", json=new)
        assert r.status_code == 200
        assert r.json() == {
            **new,
            "id": row["id"],
            "amount": 30.13,
            "paid_on": None,  # not said: not paid, and all of it for work
            "deductible_share": 1.0,
            "spread": False,
        }

    def test_removed_it_is_gone(self, client):
        gone, kept = _add(client), _add(client, what="Fibre")
        assert client.delete(f"{EXPENSES}/{gone['id']}").status_code == 204
        assert client.get(EXPENSES).json() == [kept]
        assert client.delete(f"{EXPENSES}/{gone['id']}").status_code == 404

    def test_one_that_is_not_there(self, client):
        assert client.put(f"{EXPENSES}/999", json=_body()).status_code == 404
        assert client.delete(f"{EXPENSES}/999").status_code == 404


# ---------- a tax payment --------------------------------------------------------------------


class TestPayingATax:
    @pytest.mark.parametrize(
        ("period", "last_day", "day_after"),
        [
            ("2026/Q1", "2026-03-31", "2026-04-01"),
            ("2026/Q2", "2026-06-30", "2026-07-01"),
            ("2026/Q3", "2026-09-30", "2026-10-01"),
            ("2026/Q4", "2026-12-31", "2027-01-01"),
            ("2026/year", "2026-12-31", "2027-01-01"),
        ],
    )
    def test_only_once_its_time_is_over(self, client, monkeypatch, period, last_day, day_after):
        _at(monkeypatch, "2028-07-03T10:00:00+00:00")
        for day in (last_day, "2026-01-15"):
            r = _pay(client, period, day, 100.0)
            assert r.status_code == 422 and "it is paid after that day" in r.text
        assert client.get(PAYMENTS).json() == []
        r = _pay(client, period, day_after, 100.0)
        year, name = period.split("/")
        paid = {"year": int(year), "period": name, "paid_on": day_after, "amount": 100.0}
        assert r.status_code == 200 and r.json() == paid
        assert client.get(PAYMENTS).json() == [paid]

    def test_not_two_days_ahead(self, client):
        assert _pay(client, "2026/Q3", "2026-11-12", 100.0).status_code == 422
        assert client.get(PAYMENTS).json() == []
        assert _pay(client, "2026/Q3", "2026-11-11", 100.0).status_code == 200

    def test_a_130_is_never_negative_and_a_return_may_be(self, client):
        assert _pay(client, "2026/Q1", "2026-04-15", -0.01).status_code == 422
        assert client.get(PAYMENTS).json() == []
        assert _pay(client, "2026/Q1", "2026-04-15", 0).json()["amount"] == 0
        assert _pay(client, "2025/year", "2026-06-20", -120.5).json()["amount"] == -120.5

    def test_what_makes_no_sense_is_refused(self, client):
        for period in ("2026/Q5", "2026/q1", "2026/annual", "1999/Q1", "2101/Q1"):
            assert _pay(client, period, "2026-04-15", 1.0).status_code == 422, period
        assert client.delete(f"{PAYMENTS}/2026/Q5").status_code == 422
        r = client.put(f"{PAYMENTS}/2026/Q1", json={"paid_on": None, "amount": 1.0})
        assert r.status_code == 422
        assert client.put(f"{PAYMENTS}/2026/Q1", json={"paid_on": TODAY}).status_code == 422
        assert client.get(PAYMENTS).json() == []

    def test_twice_replaces_the_first(self, client):
        assert _pay(client, "2026/Q1", "2026-04-15", 100.0).status_code == 200
        assert _pay(client, "2026/Q1", "2026-04-17", 90.126).status_code == 200
        assert client.get(PAYMENTS).json() == [
            {"year": 2026, "period": "Q1", "paid_on": "2026-04-17", "amount": 90.13}
        ]

    def test_not_paid_after_all(self, client):
        assert client.delete(f"{PAYMENTS}/2026/Q1").status_code == 404
        _pay(client, "2026/Q1", "2026-04-15", 100.0)
        _pay(client, "2026/Q2", "2026-07-15", 50.0)
        assert client.delete(f"{PAYMENTS}/2025/Q1").status_code == 404  # another year's
        assert client.delete(f"{PAYMENTS}/2026/Q1").status_code == 204
        assert [p["period"] for p in client.get(PAYMENTS).json()] == ["Q2"]
        assert client.delete(f"{PAYMENTS}/2026/Q1").status_code == 404

    def test_the_list_is_by_year_and_period(self, client):
        for period, day in (
            ("2026/Q2", "2026-07-15"),
            ("2025/year", "2026-06-20"),
            ("2026/Q1", "2026-04-15"),
            ("2025/Q4", "2026-01-20"),
        ):
            assert _pay(client, period, day, 1.0).status_code == 200
        assert [(p["year"], p["period"]) for p in client.get(PAYMENTS).json()] == [
            (2025, "Q4"),
            (2025, "year"),
            (2026, "Q1"),
            (2026, "Q2"),
        ]


# ---------- the day of the alta --------------------------------------------------------------


class TestTheDayOfTheAlta:
    URL = "/api/freelance/tax-years"

    def test_it_is_kept_inherited_and_taken_away(self, client):
        assert client.get(f"{self.URL}/2026").json()["start_date"] is None
        r = client.put(f"{self.URL}/2026", json={"year": 2026, "start_date": "2026-10-30"})
        assert r.status_code == 200 and r.json()["start_date"] == "2026-10-30"
        assert client.get(f"{self.URL}/2027").json()["start_date"] == "2026-10-30"
        assert client.get(f"{self.URL}/2025").json()["start_date"] is None
        assert client.put(f"{self.URL}/2026", json={"year": 2026}).json()["start_date"] is None

    def test_a_day_that_does_not_exist_is_refused(self, client):
        r = client.put(f"{self.URL}/2026", json={"year": 2026, "start_date": "2026-11-31"})
        assert r.status_code == 422


# ---------- undo -----------------------------------------------------------------------------


class TestUndo:
    def _both_ways(self, client, response, after: dict, before: dict, label: str) -> None:
        """Undo puts the data back as it was, and undoing the undo as it had become."""
        assert response.status_code < 300, response.text
        change = response.headers["x-kronos-change"]
        assert client.get("/api/history").json()[0]["label"] == label
        assert _data(client) == after != before
        undone = client.post(f"/api/history/{change}/undo")
        assert undone.status_code == 200, undone.text
        assert _data(client) == before
        again = client.post(f"/api/history/{undone.json()['change']}/undo")
        assert again.status_code == 200, again.text
        assert _data(client) == after

    def test_an_expense_added(self, client):
        before = _data(client)
        r = client.post(EXPENSES, json=_body())
        self._both_ways(client, r, _data(client), before, "Added an expense")

    def test_an_expense_changed(self, client):
        row = _add(client)
        before = _data(client)
        r = client.put(
            f"{EXPENSES}/{row['id']}", json=_body(paid_on=TODAY, amount=50.0, spread=True)
        )
        self._both_ways(client, r, _data(client), before, "Changed an expense")

    def test_an_expense_removed(self, client):
        row = _add(client, paid_on=TODAY, deductible_share=0.3, spread=True)
        before = _data(client)
        r = client.delete(f"{EXPENSES}/{row['id']}")
        self._both_ways(client, r, _data(client), before, "Removed an expense")

    def test_a_tax_paid(self, client):
        before = _data(client)
        r = _pay(client, "2026/Q1", "2026-04-15", 100.0)
        self._both_ways(client, r, _data(client), before, "Marked a tax as paid")

    def test_a_tax_paid_again(self, client):
        _pay(client, "2026/Q1", "2026-04-15", 100.0)
        before = _data(client)
        r = _pay(client, "2026/Q1", "2026-04-17", 90.0)
        self._both_ways(client, r, _data(client), before, "Marked a tax as paid")

    def test_a_tax_not_paid(self, client):
        _pay(client, "2025/year", "2026-06-20", -120.5)
        before = _data(client)
        r = client.delete(f"{PAYMENTS}/2025/year")
        self._both_ways(client, r, _data(client), before, "Marked a tax as not paid")


# ---------- the wipe and the backup ----------------------------------------------------------


@pytest.fixture
def filled(client) -> dict:
    """Two expenses, two payments and an alta. Returns the backup of it."""
    _add(client, paid_on="2026-11-03", deductible_share=0.3)
    _add(client, date="2026-11-04", category="equipment", what="Laptop", amount=1200.0)
    _pay(client, "2026/Q1", "2026-04-15", 100.0)
    _pay(client, "2025/year", "2026-06-20", -120.5)
    r = client.put("/api/freelance/tax-years/2026", json={"year": 2026, "start_date": "2026-10-30"})
    assert r.status_code == 200
    return client.get("/api/backup").json()


class TestTheWipe:
    def test_it_takes_both_and_keeps_the_alta_and_can_be_undone(self, client, filled):
        before = _data(client)
        r = client.delete("/api/data")
        assert r.status_code == 200
        assert client.get(EXPENSES).json() == [] and client.get(PAYMENTS).json() == []
        # the tax inputs are settings: they stay
        start = client.get("/api/freelance/tax-years/2026").json()["start_date"]
        assert start == "2026-10-30"
        undo = client.post(f"/api/history/{r.headers['x-kronos-change']}/undo")
        assert undo.status_code == 200, undo.text
        assert _data(client) == before


class TestTheBackup:
    def test_the_round_trip_is_identical(self, client, filled):
        assert filled["version"] == 13
        assert [e["what"] for e in filled["freelance_expenses"]] == ["Editor", "Laptop"]
        assert [e["spread"] for e in filled["freelance_expenses"]] == [False, True]
        assert len(filled["freelance_tax_payments"]) == 2
        before = _data(client)
        # over other data: what is in the file is what stays
        _add(client, what="Written since")
        _pay(client, "2026/Q2", "2026-07-15", 1.0)
        client.put("/api/freelance/tax-years/2026", json={"year": 2026})
        assert client.post("/api/restore", json=filled).status_code == 200
        assert _data(client) == before

    def test_a_version_12_file_has_none_of_it_and_restores(self, client, filled):
        old = copy.deepcopy(filled)
        old["version"] = 12
        del old["freelance_expenses"], old["freelance_tax_payments"]
        for year in old["freelance_tax_years"]:
            del year["start_date"]
        r = client.post("/api/restore", json=old)
        assert r.status_code == 200, r.text
        assert client.get(EXPENSES).json() == [] and client.get(PAYMENTS).json() == []
        assert client.get("/api/freelance/tax-years/2026").json()["start_date"] is None
        s = client.get(f"/api/freelance/summary?year=2026&today={TODAY}")
        assert s.status_code == 200 and s.json()["flow"]["spent"]["items"] == []
        again = client.get("/api/backup").json()
        assert (again["version"], again["freelance_expenses"]) == (13, [])

    def test_two_payments_for_one_period_are_refused_and_nothing_changes(self, client, filled):
        before = _data(client)
        bad = copy.deepcopy(filled)
        bad["freelance_expenses"] = []
        first = bad["freelance_tax_payments"][0]
        bad["freelance_tax_payments"].append({**first, "amount": 1.0})
        r = client.post("/api/restore", json=bad)
        assert r.status_code == 422 and "two tax payments" in r.text
        assert _data(client) == before

    @pytest.mark.parametrize(
        ("table", "bad"),
        [
            ("freelance_tax_payments", {"period": "Q1", "amount": -1}),
            ("freelance_tax_payments", {"period": "Q9"}),
            ("freelance_expenses", {"amount": 0}),
            ("freelance_expenses", {"category": "food"}),
            ("freelance_expenses", {"what": ""}),
            ("freelance_expenses", {"deductible_share": 2}),
        ],
    )
    def test_a_file_with_a_wrong_row_is_refused_and_nothing_changes(
        self, client, filled, table, bad
    ):
        before = _data(client)
        file = copy.deepcopy(filled)
        file[table][0].update(bad)
        assert client.post("/api/restore", json=file).status_code == 422
        assert _data(client) == before
