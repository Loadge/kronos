"""What a task pays, through the API: the year summary, the blocks list, the task's own answer,
the backup and the migration.

Every figure is worked out by hand beside the assertion. The sources are N (EUR, 50 an hour),
U (USD, 60 an hour). The dates are in March 2026: the week of Monday 2026-03-02 is the "submit
week" and the week of Monday 2026-03-09 the "acceptance week". The ECB is stubbed with a
document whose only publications are 2026-03-06 (USD 1.25) and 2026-03-05 (USD 1.2): a day
before the 5th has no rate.
"""

from __future__ import annotations

import copy

import app.services.clock as clock
import app.services.fx as fx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.api.payout_setup import post as payout
from tests.api.test_tasks_backup import OLD_COLUMNS, _blocks, _era, _migrate

ECB = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
                 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube>
    <Cube time="2026-03-06"><Cube currency="USD" rate="1.2500"/></Cube>
    <Cube time="2026-03-05"><Cube currency="USD" rate="1.2000"/></Cube>
  </Cube>
</gesmes:Envelope>
"""

PER_TASK = {"pay_per_task": True, "on_submit": 100, "on_accept": 400}


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    monkeypatch.setattr(clock, "FIXED_NOW", "2026-03-12T10:00:00+01:00")
    fx._reset()
    monkeypatch.setattr(fx, "_fetch", lambda url, timeout=3: ECB.encode())
    monkeypatch.setenv("KRONOS_FX_URL", "https://fx.example.invalid/daily.xml")
    monkeypatch.setenv("KRONOS_FX_HIST90_URL", "https://fx.example.invalid/90d.xml")
    monkeypatch.setenv("KRONOS_FX_HIST_URL", "https://fx.example.invalid/all.xml")
    yield
    fx._reset()


def _post(client, path, body=None, status=200):
    r = client.post(f"/api/freelance{path}", json=body or {})
    assert r.status_code == status, r.text
    return r.json()


def _source(client, name, rate, currency) -> int:
    return _post(
        client, "/sources", {"name": name, "hourly_rate": rate, "currency": currency}, 201
    )["id"]


def _project(client, source, name="Reviews", valid_from="2026-03-01", **rule) -> int:
    body = {"source_id": source, "name": name, "rule": {"valid_from": valid_from, **rule}}
    return _post(client, "/projects", body, 201)["id"]


def _task(client, project, name="task A") -> int:
    return _post(
        client,
        "/tasks",
        {"project_id": project, "name": name, "started_at": "2026-01-01T00:00"},
        201,
    )["id"]


def _block(client, day, source, start, end, task=None, fx_rate=None) -> dict:
    body = {"date": day, "source_id": source, "start_time": start, "end_time": end}
    if task is not None:
        body["task_id"] = task
    if fx_rate is not None:
        body["fx_rate"] = fx_rate
    return _post(client, "/blocks", body, 201)


def _submit(client, task, on):
    return _post(client, f"/tasks/{task}/submit", {"on": on})


def _verdict(client, task, verdict, on):
    return _post(client, f"/tasks/{task}/verdict", {"verdict": verdict, "on": on})


def _summary(client, today="2026-03-12", year=2026) -> dict:
    r = client.get(f"/api/freelance/summary?year={year}&today={today}")
    assert r.status_code == 200, r.text
    return r.json()


def _task_pay(client, task) -> dict:
    return client.get(f"/api/freelance/tasks/{task}").json()["pay"]


def _blocks_list(client, start="2026-02-01", end="2026-03-31") -> list[dict]:
    return client.get(f"/api/freelance/blocks?from={start}&to={end}").json()


# ---------- (a) a Kronos without per-task rules answers as before -----------------------------


class TestByTheHourIsUnchanged:
    """The same blocks twice: on a source with no project and on one with a task under a rule
    by the hour. Every figure must agree to the cent."""

    @pytest.fixture
    def twins(self, client):
        n = _source(client, "N plain", 50, "EUR")
        t = _source(client, "N tasks", 50, "EUR")
        task = _task(client, _project(client, t))
        # The two sources work at different hours of the day (one block may not overlap another).
        # 80 min = 66.666.. -> 66.67; 2.25 h = 112.50; 1.5 h = 75.00
        for source, tid, at in ((n, None, 9), (t, task, 13)):
            _block(client, "2026-03-02", source, f"{at:02d}:00", f"{at + 1:02d}:20", tid)
            _block(client, "2026-03-03", source, f"{at:02d}:00", f"{at + 2:02d}:15", tid)
            _block(client, "2026-03-04", source, f"{at:02d}:00", f"{at + 1:02d}:30", tid)
        _submit(client, task, "2026-03-04")
        _verdict(client, task, "accepted", "2026-03-10")
        return {"plain": n, "tasks": t, "task": task}

    def test_the_year_summary(self, client, twins):
        s = _summary(client)
        rows = {r["name"]: r for r in s["by_source"]}
        plain, tasks = rows["N plain"], rows["N tasks"]
        strip = lambda r: {k: v for k, v in r.items() if k not in ("id", "name", "source_id")}  # noqa: E731
        assert strip(plain) == strip(tasks)
        # 66.67 + 112.50 + 75.00 = 254.17 each, 305 minutes = 5.08 h
        assert (plain["gross_eur"], plain["hours"]) == (254.17, 5.08)
        assert s["total"]["gross_eur"] == 508.34
        assert s["total"]["blocks"] == 6 and s["total"]["missing_fx"] == 0

    def test_the_blocks_list(self, client, twins):
        rows = _blocks_list(client)
        by_source = {}
        for r in rows:
            by_source.setdefault(r["source_name"], []).append(
                (r["date"], r["amount"], r["amount_eur"], r["effective_eur"])
            )
        assert by_source["N plain"] == by_source["N tasks"]
        assert [x[1] for x in by_source["N tasks"]] == [66.67, 112.5, 75.0]

    def test_the_week_and_month_the_dashboard_reads(self, client, twins):
        s = _summary(client, today="2026-03-04")
        assert s["week"]["gross_eur"] == 508.34 and s["week"]["hours"] == 10.17
        assert s["month"]["gross_eur"] == 508.34

    def test_the_task_says_what_its_blocks_bill(self, client, twins):
        pay = _task_pay(client, twins["task"])
        assert pay["per_task"] is False and pay["currency"] == "EUR"
        assert (pay["earned"], pay["pending"], pay["unpaid_reason"], pay["events"]) == (
            254.17,
            0.0,
            None,
            [],
        )
        assert pay["per_hour_of_mine"] == 50.0  # 254.17 over 305 min (5.0833 h)

    def test_a_usd_source_too(self, client):
        plain = _source(client, "U plain", 60, "USD")
        tasks = _source(client, "U tasks", 60, "USD")
        task = _task(client, _project(client, tasks, name="Other"))
        _block(client, "2026-03-02", plain, "09:00", "11:00", fx_rate=1.2)
        _block(client, "2026-03-02", tasks, "13:00", "15:00", task, fx_rate=1.2)
        by = {r["name"]: r for r in _summary(client)["by_source"]}
        # 2 h * 60 = 120 USD / 1.2 = 100.00 EUR
        assert (by["U plain"]["gross_eur"], by["U plain"]["amount"]) == (100.0, 120.0)
        assert (by["U tasks"]["gross_eur"], by["U tasks"]["amount"]) == (100.0, 120.0)


# ---------- (b) a per-task project across a submit and an acceptance in two weeks -------------


@pytest.fixture
def per_task(client):
    """N pays 100 on submit and 400 on acceptance. Task A: 2 h on Mon 03-02, submitted Wed 03-04,
    accepted Tue 03-10."""
    n = _source(client, "Northwind", 50, "EUR")
    project = _project(client, n, **PER_TASK)
    task = _task(client, project)
    block = _block(client, "2026-03-02", n, "09:00", "11:00", task)
    return {"source": n, "project": project, "task": task, "block": block}


class TestAcrossTwoWeeks:
    def test_open_task_bills_nothing(self, client, per_task):
        assert per_task["block"]["amount"] == 0.0 and per_task["block"]["amount_eur"] == 0.0
        pay = _task_pay(client, per_task["task"])
        assert pay["per_task"] is True
        assert (pay["earned"], pay["pending"], pay["events"]) == (0.0, 0.0, [])
        s = _summary(client)
        assert s["total"]["gross_eur"] == 0.0 and s["total"]["hours"] == 2.0

    def test_submitted_has_earned_the_first_amount_and_awaits_the_second(self, client, per_task):
        _submit(client, per_task["task"], "2026-03-04")
        pay = _task_pay(client, per_task["task"])
        assert pay["earned"] == 100.0 and pay["pending"] == 400.0
        assert pay["events"] == [
            {"date": "2026-03-04", "kind": "submit", "amount": 100.0, "amount_eur": 100.0}
        ]
        s = _summary(client)
        assert s["total"]["gross_eur"] == 100.0  # the 400 is not earned yet
        assert s["total"]["hours"] == 2.0

    def test_accepted_adds_the_second_amount_in_its_own_week(self, client, per_task):
        _submit(client, per_task["task"], "2026-03-04")
        _verdict(client, per_task["task"], "accepted", "2026-03-10")
        pay = _task_pay(client, per_task["task"])
        assert (pay["earned"], pay["pending"]) == (500.0, 0.0)
        assert [(e["date"], e["kind"], e["amount"]) for e in pay["events"]] == [
            ("2026-03-04", "submit", 100.0),
            ("2026-03-10", "accept", 400.0),
        ]
        assert pay["per_hour_of_mine"] == 250.0  # 500 over 2 h of mine
        s = _summary(client)
        # 100 + 400, 2 h: 250 an hour; none of it paid out, all of it still an estimate
        assert s["total"] == {
            "hours": 2.0,
            "gross_eur": 500.0,
            "eur_per_hour": 250.0,
            "blocks": 1,  # the events are not blocks
            "missing_fx": 0,
            "paid_out_eur": 0.0,
            "estimated_eur": 500.0,
        }
        assert s["by_month"][2]["gross_eur"] == 500.0
        assert s["by_source"][0]["gross_eur"] == 500.0 and s["by_source"][0]["amount"] == 500.0
        # the week the dashboard shows: each amount in the week it happened
        assert (s_week := _summary(client, today="2026-03-04")["week"])["gross_eur"] == 100.0
        assert s_week["hours"] == 2.0
        week2 = _summary(client, today="2026-03-10")["week"]
        assert (week2["gross_eur"], week2["hours"]) == (400.0, 0.0)

    def test_the_block_stays_at_nothing_in_the_list(self, client, per_task):
        _submit(client, per_task["task"], "2026-03-04")
        _verdict(client, per_task["task"], "accepted", "2026-03-10")
        (row,) = _blocks_list(client)
        assert (row["hours"], row["amount"], row["amount_eur"], row["effective_eur"]) == (
            2.0,
            0.0,
            0.0,
            0.0,
        )
        assert row["payout_id"] is None

    def test_a_rejection_keeps_the_first_amount_only(self, client, per_task):
        _submit(client, per_task["task"], "2026-03-04")
        _verdict(client, per_task["task"], "rejected", "2026-03-10")
        pay = _task_pay(client, per_task["task"])
        assert (pay["earned"], pay["pending"]) == (100.0, 0.0)
        assert _summary(client)["total"]["gross_eur"] == 100.0

    def test_giving_up_takes_everything_back(self, client, per_task):
        _submit(client, per_task["task"], "2026-03-04")
        _verdict(client, per_task["task"], "given_up", "2026-03-10")
        pay = _task_pay(client, per_task["task"])
        assert (pay["earned"], pay["pending"], pay["events"]) == (0.0, 0.0, [])
        s = _summary(client)
        assert (s["total"]["gross_eur"], s["total"]["hours"]) == (0.0, 2.0)

    def test_reopening_a_verdict_and_a_submission_walks_the_money_back(self, client, per_task):
        _submit(client, per_task["task"], "2026-03-04")
        _verdict(client, per_task["task"], "accepted", "2026-03-10")
        _post(client, f"/tasks/{per_task['task']}/reopen")
        assert _task_pay(client, per_task["task"])["earned"] == 100.0
        _post(client, f"/tasks/{per_task['task']}/reopen")
        assert _task_pay(client, per_task["task"])["earned"] == 0.0
        assert _summary(client)["total"]["gross_eur"] == 0.0


class TestTheHourlyPart:
    """Fixed 200 on submit + 50 an hour from hour 6 to hour 8."""

    @pytest.fixture
    def shape(self, client):
        n = _source(client, "Northwind", 50, "EUR")
        project = _project(
            client,
            n,
            pay_per_task=True,
            on_submit=200,
            hourly_rate=50,
            hourly_from=6,
            hourly_cap=8,
        )
        return {"source": n, "task": _task(client, project)}

    def test_seven_hours_pay_200_and_one_hour_at_50(self, client, shape):
        _block(client, "2026-03-02", shape["source"], "09:00", "16:00", shape["task"])  # 7 h
        _submit(client, shape["task"], "2026-03-04")
        pay = _task_pay(client, shape["task"])
        assert [(e["kind"], e["amount"]) for e in pay["events"]] == [
            ("submit", 200.0),
            ("hourly", 50.0),
        ]
        assert pay["earned"] == 250.0
        assert pay["per_hour_of_mine"] == 35.71  # 250 over 7 h
        assert _summary(client)["total"]["gross_eur"] == 250.0

    def test_five_hours_are_below_the_hourly_part(self, client, shape):
        _block(client, "2026-03-02", shape["source"], "09:00", "14:00", shape["task"])  # 5 h
        _submit(client, shape["task"], "2026-03-04")
        assert _task_pay(client, shape["task"])["earned"] == 200.0

    def test_ten_hours_stop_at_the_cap(self, client, shape):
        _block(client, "2026-03-02", shape["source"], "08:00", "18:00", shape["task"])  # 10 h
        _submit(client, shape["task"], "2026-03-04")
        # 200 + 50 * (8 - 6) = 300
        assert _task_pay(client, shape["task"])["earned"] == 300.0


class TestTheMinimum:
    def test_under_it_the_task_is_unpaid_and_says_why(self, client):
        n = _source(client, "Northwind", 50, "EUR")
        task = _task(client, _project(client, n, min_hours=4, **PER_TASK))
        _block(client, "2026-03-02", n, "09:00", "12:00", task)  # 3 h
        _submit(client, task, "2026-03-04")
        _verdict(client, task, "accepted", "2026-03-10")
        pay = _task_pay(client, task)
        assert (pay["earned"], pay["pending"], pay["events"]) == (0.0, 0.0, [])
        assert pay["unpaid_reason"] == "under the minimum"
        s = _summary(client)
        assert (s["total"]["gross_eur"], s["total"]["hours"]) == (0.0, 3.0)

    def test_at_the_minimum_it_pays(self, client):
        n = _source(client, "Northwind", 50, "EUR")
        task = _task(client, _project(client, n, min_hours=4, **PER_TASK))
        _block(client, "2026-03-02", n, "09:00", "13:00", task)  # exactly 4 h
        _submit(client, task, "2026-03-04")
        pay = _task_pay(client, task)
        assert (pay["earned"], pay["unpaid_reason"]) == (100.0, None)


class TestTheRuleOfTheDayItWasSubmitted:
    def test_a_task_keeps_the_rule_in_force_when_it_was_submitted(self, client):
        n = _source(client, "Northwind", 50, "EUR")
        project = _project(client, n)  # by the hour from 03-01
        _post(client, f"/projects/{project}/rules", {"valid_from": "2026-03-10", **PER_TASK})
        old = _task(client, project, "task A")
        new = _task(client, project, "task B")
        _block(client, "2026-03-03", n, "09:00", "11:00", old)  # 2 h
        _block(client, "2026-03-11", n, "09:00", "10:00", new)  # 1 h
        _submit(client, old, "2026-03-05")  # before the new rule
        # task A: by the hour, 2 h * 50 = 100.00. Task B is open and today (03-12) is under the
        # per-task rule: its block bills nothing, until it is submitted.
        assert _task_pay(client, old) == {
            "per_task": False,
            "currency": "EUR",
            "earned": 100.0,
            "pending": 0.0,
            "unpaid_reason": None,
            "per_hour_of_mine": 50.0,
            "events": [],
        }
        assert _task_pay(client, new)["per_task"] is True
        assert _summary(client)["total"]["gross_eur"] == 100.0
        _submit(client, new, "2026-03-11")
        # 100 (task A's hours) + 100 (task B's submit event on 03-11)
        s = _summary(client)
        assert (s["total"]["gross_eur"], s["total"]["hours"]) == (200.0, 3.0)


# ---------- (c) a payout in a week counts, and the events of that week do not ----------------


class TestAPayoutDecides:
    def test_a_payout_in_the_submit_week_replaces_the_submit_event(self, client, per_task):
        _submit(client, per_task["task"], "2026-03-04")
        _verdict(client, per_task["task"], "accepted", "2026-03-10")
        paid = payout(client, per_task["source"], "2026-03-02", 90.0)
        s = _summary(client)
        # week 03-02: the payout's 90.00 (the block's own estimate is 0, so it is split by
        # minutes: the only block takes it all) and not the 100 event; week 03-09: the 400.
        assert s["total"] == {
            "hours": 2.0,
            "gross_eur": 490.0,
            "eur_per_hour": 245.0,
            "blocks": 1,
            "missing_fx": 0,
            "paid_out_eur": 90.0,
            "estimated_eur": 400.0,
        }
        (row,) = _blocks_list(client)
        assert (row["effective_eur"], row["payout_id"]) == (90.0, paid["id"])
        # the task's own answer still lists what the rule says; the payout is what counted
        assert _task_pay(client, per_task["task"])["earned"] == 500.0

    def test_a_payout_in_a_week_without_blocks_replaces_the_event_by_its_own_line(
        self, client, per_task
    ):
        _submit(client, per_task["task"], "2026-03-04")
        _verdict(client, per_task["task"], "accepted", "2026-03-10")
        payout(client, per_task["source"], "2026-03-09", 60.0)
        s = _summary(client)
        # 100 (submit week, no payout) + 60 (the payout line of the acceptance week); the 400 of
        # that week is not added. The payout line is not a block.
        assert (s["total"]["gross_eur"], s["total"]["blocks"]) == (160.0, 1)
        assert (s["total"]["paid_out_eur"], s["total"]["estimated_eur"]) == (60.0, 100.0)

    def test_another_source_payout_does_not_touch_the_events(self, client, per_task):
        _submit(client, per_task["task"], "2026-03-04")
        other = _source(client, "Contoso", 40, "EUR")
        payout(client, other, "2026-03-02", 90.0)
        assert _summary(client)["total"]["gross_eur"] == 190.0  # 100 + 90


# ---------- (d) a dollar source, on a day with a rate and on a day without --------------------


class TestADollarSource:
    @pytest.fixture
    def dollars(self, client):
        u = _source(client, "Contoso", 60, "USD")
        task = _task(client, _project(client, u, valid_from="2026-02-01", **PER_TASK))
        _block(client, "2026-02-20", u, "09:00", "10:00", task, fx_rate=1.2)
        return {"source": u, "task": task}

    def test_an_event_takes_the_rate_of_its_own_day(self, client, dollars):
        # Submitted on 02-20, before the ECB's first publication: 100 USD with no euros. Accepted
        # on Monday 03-09: the last publication is 03-06, USD 1.25, so 400 USD = 320.00 EUR.
        _submit(client, dollars["task"], "2026-02-20")
        _verdict(client, dollars["task"], "accepted", "2026-03-09")
        pay = _task_pay(client, dollars["task"])
        assert pay["currency"] == "USD" and pay["earned"] == 500.0
        assert [(e["date"], e["amount"], e["amount_eur"]) for e in pay["events"]] == [
            ("2026-02-20", 100.0, None),
            ("2026-03-09", 400.0, 320.0),
        ]
        s = _summary(client)
        assert s["total"]["gross_eur"] == 320.0  # the day without a rate is missing, not 1:1
        assert s["total"]["missing_fx"] == 1
        assert s["by_source"][0]["amount"] == 500.0  # in the source's currency

    def test_on_a_day_with_a_rate_nothing_is_missing(self, client, dollars):
        _submit(client, dollars["task"], "2026-03-09")  # 100 USD / 1.25 = 80.00
        s = _summary(client)
        assert (s["total"]["gross_eur"], s["total"]["missing_fx"]) == (80.0, 0)
        assert _task_pay(client, dollars["task"])["events"][0]["amount_eur"] == 80.0


# ---------- the rule on the wire -------------------------------------------------------------


class TestTheRuleOnTheWire:
    def test_a_rule_is_stored_and_read_back_with_its_six_fields(self, client):
        n = _source(client, "Northwind", 50, "EUR")
        project = _project(
            client,
            n,
            pay_per_task=True,
            on_submit=100,
            on_accept=400,
            hourly_rate=50,
            hourly_from=6,
            hourly_cap=8,
        )
        (p,) = [p for p in client.get("/api/freelance/projects").json() if p["id"] == project]
        rule = p["rules"][0]
        assert {k: rule[k] for k in rule if k != "id"} == {
            "valid_from": "2026-03-01",
            "counts_machine": False,
            "min_hours": None,
            "target_hours": None,
            "pay_per_task": True,
            "on_submit": 100.0,
            "on_accept": 400.0,
            "hourly_rate": 50.0,
            "hourly_from": 6.0,
            "hourly_cap": 8.0,
        }

    def test_a_rule_by_the_hour_has_all_six_at_their_defaults(self, client):
        n = _source(client, "Northwind", 50, "EUR")
        project = _project(client, n)
        (p,) = [p for p in client.get("/api/freelance/projects").json() if p["id"] == project]
        rule = p["rules"][0]
        assert rule["pay_per_task"] is False
        assert [rule[k] for k in ("on_submit", "on_accept", "hourly_rate")] == [None] * 3
        assert [rule[k] for k in ("hourly_from", "hourly_cap")] == [None] * 2

    def test_setting_a_rule_again_rewrites_the_pay_and_back_to_the_hour_clears_it(self, client):
        n = _source(client, "Northwind", 50, "EUR")
        project = _project(client, n, **PER_TASK)
        out = _post(client, f"/projects/{project}/rules", {"valid_from": "2026-03-01"})
        rule = out["rules"][0]
        assert rule["pay_per_task"] is False and rule["on_submit"] is None

    @pytest.mark.parametrize(
        ("rule", "says"),
        [
            ({"on_submit": 10}, "pay_per_task"),
            ({"hourly_rate": 10}, "pay_per_task"),
            ({"pay_per_task": True, "hourly_from": 2}, "hourly_rate"),
            ({"pay_per_task": True, "hourly_cap": 2}, "hourly_rate"),
            ({"pay_per_task": True, "hourly_rate": 10, "hourly_from": 5, "hourly_cap": 5}, "above"),
            ({"pay_per_task": True, "hourly_rate": 10, "hourly_cap": 0}, "greater than 0"),
            ({"pay_per_task": True, "on_submit": -1}, "greater than or equal to 0"),
            ({"pay_per_task": True, "hourly_rate": 0}, "greater than 0"),
            ({"pay_per_task": True, "hourly_rate": 10, "hourly_from": -1}, "greater than or equal"),
        ],
    )
    def test_a_rule_that_does_not_make_sense_is_a_422_in_both_endpoints(self, client, rule, says):
        n = _source(client, "Northwind", 50, "EUR")
        project = _project(client, n)
        body = {"valid_from": "2026-04-01", **rule}
        r = client.post(f"/api/freelance/projects/{project}/rules", json=body)
        assert r.status_code == 422 and says in r.text
        r = client.post(
            "/api/freelance/projects", json={"source_id": n, "name": "Other", "rule": body}
        )
        assert r.status_code == 422 and says in r.text


# ---------- the backup (version 9) ------------------------------------------------------------


class TestTheBackup:
    def test_the_rule_with_its_pay_survives_the_trip(self, client, per_task):
        _post(
            client,
            f"/projects/{per_task['project']}/rules",
            {
                "valid_from": "2026-03-10",
                "pay_per_task": True,
                "on_submit": 10,
                "hourly_rate": 20,
                "hourly_from": 1,
            },
        )
        _submit(client, per_task["task"], "2026-03-04")
        first = client.get("/api/backup").json()
        assert first["version"] == 12
        rules = first["freelance_projects"][0]["rules"]
        assert [r["pay_per_task"] for r in rules] == [True, True]
        assert rules[1]["hourly_cap"] is None and rules[1]["hourly_from"] == 1.0
        assert client.post("/api/restore", json=first).status_code == 200
        second = client.get("/api/backup").json()
        first.pop("exported_at")
        second.pop("exported_at")
        assert second == first
        assert _task_pay(client, per_task["task"])["earned"] == 100.0

    def test_an_older_file_restores_by_the_hour(self, client, per_task):
        backup = client.get("/api/backup").json()
        old = copy.deepcopy(backup)
        old["version"] = 8
        for rule in old["freelance_projects"][0]["rules"]:
            for key in ("pay_per_task", "on_submit", "on_accept", "hourly_rate"):
                del rule[key]
            del rule["hourly_from"], rule["hourly_cap"]
        assert client.post("/api/restore", json=old).status_code == 200
        (rule,) = client.get("/api/backup").json()["freelance_projects"][0]["rules"]
        assert rule["pay_per_task"] is False and rule["on_submit"] is None
        # by the hour again: the block bills 2 h * 50
        (row,) = _blocks_list(client)
        assert row["amount"] == 100.0

    def test_a_file_that_pays_without_saying_per_task_is_refused(self, client, per_task):
        backup = client.get("/api/backup").json()
        backup["freelance_projects"][0]["rules"][0]["pay_per_task"] = False
        r = client.post("/api/restore", json=backup)
        assert r.status_code == 422 and "pay_per_task" in r.text


# ---------- the migration (0017) ----------------------------------------------------------------

NEW_COLUMNS = {"pay_per_task", "on_submit", "on_accept", "hourly_rate", "hourly_from", "hourly_cap"}
RULE_OLD = "id, project_id, valid_from, counts_machine, min_hours, target_hours"


def _rule_columns(engine) -> set[str]:
    with engine.connect() as conn:
        return {r[1] for r in conn.execute(text("PRAGMA table_info(freelance_project_rules)"))}


def _with_a_rule(engine) -> None:
    """A project with two rules by the hour, written as 0015 left the table."""
    with engine.begin() as conn:
        source = conn.execute(text("SELECT id FROM income_sources ORDER BY id")).scalar()
        conn.execute(
            text("INSERT INTO freelance_projects (id, source_id, name) VALUES (1, :s, 'Reviews')"),
            {"s": source},
        )
        conn.execute(
            text(
                "INSERT INTO freelance_project_rules"
                " (project_id, valid_from, counts_machine, min_hours, target_hours)"
                " VALUES (1, '2026-01-01', 0, 1.5, 6), (1, '2026-02-01', 1, NULL, NULL)"
            )
        )


@pytest.mark.parametrize("name", ["v56", "v57"])
class TestTheMigration:
    def test_up_makes_every_rule_by_the_hour_and_moves_nothing(self, name):
        engine = _era(name, "0016")
        _with_a_rule(engine)
        blocks = _blocks(engine, OLD_COLUMNS)
        with engine.connect() as conn:
            rules = [
                tuple(r)
                for r in conn.execute(text(f"SELECT {RULE_OLD} FROM freelance_project_rules"))
            ]
        assert not NEW_COLUMNS & _rule_columns(engine)
        _migrate(engine, "upgrade", "0017")
        assert _rule_columns(engine) >= NEW_COLUMNS
        with engine.connect() as conn:
            now = [
                tuple(r)
                for r in conn.execute(text(f"SELECT {RULE_OLD} FROM freelance_project_rules"))
            ]
            pay = conn.execute(
                text(
                    "SELECT pay_per_task, on_submit, on_accept, hourly_rate, hourly_from,"
                    " hourly_cap FROM freelance_project_rules"
                )
            ).all()
        assert now == rules and len(rules) == 2
        assert {tuple(r) for r in pay} == {(0, None, None, None, None, None)}
        assert _blocks(engine, OLD_COLUMNS) == blocks

    def test_the_database_refuses_a_rule_that_contradicts_itself(self, name):
        engine = _era(name, "0017")
        _with_a_rule(engine)
        insert = (
            "INSERT INTO freelance_project_rules (project_id, valid_from, pay_per_task, {c})"
            " VALUES (1, :d, :p, {v})"
        )
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(insert.format(c="on_submit", v="5")), {"d": "2026-05-01", "p": 0})
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(insert.format(c="hourly_from", v="5")), {"d": "2026-05-01", "p": 1})
        with engine.begin() as conn:  # control: a coherent per-task rule goes in
            conn.execute(text(insert.format(c="on_submit", v="5")), {"d": "2026-05-01", "p": 1})

    def test_down_and_up_again(self, name):
        engine = _era(name, "0017")
        _with_a_rule(engine)
        blocks = _blocks(engine, OLD_COLUMNS)
        _migrate(engine, "downgrade", "0016")
        assert not NEW_COLUMNS & _rule_columns(engine)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM freelance_project_rules")).scalar() == 2
        assert _blocks(engine, OLD_COLUMNS) == blocks
        _migrate(engine, "upgrade", "0017")
        assert _rule_columns(engine) >= NEW_COLUMNS

    def test_a_run_cut_short_is_finished_by_the_next(self, name):
        engine = _era(name, "0017")
        _migrate(engine, "downgrade", "0016")
        with engine.begin() as conn:  # two of the six columns had been added when it stopped
            conn.execute(
                text(
                    "ALTER TABLE freelance_project_rules"
                    " ADD COLUMN pay_per_task BOOLEAN NOT NULL DEFAULT 0"
                )
            )
            conn.execute(text("ALTER TABLE freelance_project_rules ADD COLUMN on_submit FLOAT"))
        _migrate(engine, "upgrade", "0017")
        assert _rule_columns(engine) >= NEW_COLUMNS
        _with_a_rule(engine)  # the table works, and its check is there
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO freelance_project_rules (project_id, valid_from, on_accept)"
                    " VALUES (1, '2026-06-01', 5)"
                )
            )


class TestTheMoneyThePageAdds:
    """GET /api/freelance/task-money: the event lines the page adds to its own sums."""

    def test_events_are_listed_and_a_payout_week_hides_its_own(self, client, per_task):
        assert client.get("/api/freelance/task-money").json() == []  # nothing submitted yet
        _submit(client, per_task["task"], "2026-03-04")
        _verdict(client, per_task["task"], "accepted", "2026-03-10")
        rows = client.get("/api/freelance/task-money").json()
        assert [(r["date"], r["amount"], r["amount_eur"], r["task_id"]) for r in rows] == [
            ("2026-03-04", 100.0, 100.0, per_task["task"]),
            ("2026-03-10", 400.0, 400.0, per_task["task"]),
        ]
        assert {r["source_id"] for r in rows} == {per_task["source"]}
        # With a payout for the submit week the summary counts the payout, and so must the page.
        payout(client, per_task["source"], "2026-03-02", 90.0)
        rows = client.get("/api/freelance/task-money").json()
        assert [(r["date"], r["amount"]) for r in rows] == [("2026-03-10", 400.0)]
        blocks = sum(b["effective_eur"] for b in _blocks_list(client))
        assert blocks + sum(r["amount_eur"] for r in rows) == _summary(client)["total"]["gross_eur"]


class TestWhatAPayoutWeekBilled:
    """A payout is compared with what its week billed. A week of tasks paid per task billed what
    the tasks earned in it, not the hours of its blocks (which bill nothing)."""

    def _paid_in_euros(self, client, source, week, amount):
        account = client.post(
            "/api/freelance/accounts", json={"name": "Deutsche Bank", "currency": "EUR"}
        ).json()
        return payout(client, source, week, amount, account_id=account["id"])

    def test_the_week_billed_the_submit_amount(self, client):
        usd = _source(client, "Northwind", 50, "USD")
        task = _task(client, _project(client, usd, **PER_TASK))
        _block(client, "2026-03-02", usd, "09:00", "11:00", task)
        _submit(client, task, "2026-03-04")
        out = self._paid_in_euros(client, usd, "2026-03-02", 80.0)
        # 100 dollars were billed (the submit amount) and 80 euros arrived: 1.25 dollars a euro.
        assert (out["billed_amount"], out["billed_currency"]) == (100.0, "USD")
        assert out["effective_rate"] == 1.25
        assert out["billed_eur"] is not None and out["billed_eur"] > 0
        assert out["fx_cost_eur"] == round(out["billed_eur"] - 80.0, 2)
        assert _summary(client)["fx_cost_eur"] == out["fx_cost_eur"]

    def test_a_week_of_hours_that_bill_nothing_has_no_rate_and_no_cost(self, client):
        usd = _source(client, "Northwind", 50, "USD")
        task = _task(client, _project(client, usd, **PER_TASK))
        _block(client, "2026-03-02", usd, "09:00", "11:00", task)  # open: nothing earned yet
        out = self._paid_in_euros(client, usd, "2026-03-02", 80.0)
        assert out["billed_amount"] == 0.0
        assert (out["fx_cost_eur"], out["effective_rate"]) == (None, None)
        assert _summary(client)["fx_cost_eur"] == 0

    def test_a_week_with_earnings_and_no_blocks_still_has_its_rate_and_cost(self, client):
        """The hours were the week before; the task was submitted in the payout's week."""
        usd = _source(client, "Northwind", 50, "USD")
        task = _task(client, _project(client, usd, valid_from="2026-02-01", **PER_TASK))
        _block(client, "2026-02-25", usd, "09:00", "11:00", task)
        _submit(client, task, "2026-03-04")
        out = self._paid_in_euros(client, usd, "2026-03-02", 80.0)
        assert (out["billed_amount"], out["effective_rate"]) == (100.0, 1.25)
        assert out["fx_cost_eur"] == round(out["billed_eur"] - 80.0, 2)
        assert _summary(client)["fx_cost_eur"] == out["fx_cost_eur"]

    def test_the_amount_a_new_payout_starts_from_is_what_the_week_earned(self, client):
        usd = _source(client, "Northwind", 50, "USD")
        task = _task(client, _project(client, usd, valid_from="2026-02-01", **PER_TASK))
        _block(client, "2026-02-25", usd, "09:00", "11:00", task)
        _submit(client, task, "2026-03-04")
        from tests.api.payout_setup import account_in

        r = client.post(
            "/api/freelance/payouts/preview",
            json={
                "source_id": usd,
                "week_start": "2026-03-02",
                "legs": [{"account_id": account_in(client, usd)}],
            },
        )
        assert r.status_code == 200, r.text
        first = r.json()["legs"][0]
        assert first["amount"] == 100.0, r.json()
