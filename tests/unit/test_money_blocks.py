"""Money blocks and projects: the one rule counts them to the cent, and the past does not move.

The anchors were worked out by hand and are literal: if the code says another figure, the code is
wrong. One source in USD at $95 an hour, every block given its exchange rate (1.25 USD per EUR)
by hand, so no rate is asked of anyone; the ECB is stubbed anyway for the payouts, which turn
their euros back into dollars.

Week of Mon 2026-03-02, project P1 paid by blocks (task T1), project P2 hourly at $100:

    B1 Mon  time   120 min  T1   rate 0    ->   $0.00 ->   0.00 EUR
    B2 Tue  money  $100 "Finished"  T1     ->  $100.00 ->  80.00 EUR
    B3 Wed  time    90 min  P2   rate 100  ->  $150.00 -> 120.00 EUR
    B4 Thu  money  $400 "Accepted"  T1     ->  $400.00 -> 320.00 EUR
    B5 Fri  time    60 min  none rate 95   ->   $95.00 ->  76.00 EUR
"""

from __future__ import annotations

from datetime import date

import app.services.fx as fx
import pytest
from app.models import (
    FreelanceBlock,
    FreelancePayout,
    FreelanceProject,
    FreelanceTask,
    IncomeSource,
    ProjectShortcut,
)
from app.services.freelance import money_lines, sum_lines, year_summary
from sqlalchemy.exc import IntegrityError

FX = 1.25
MON = date(2026, 3, 2)
SUN = date(2026, 3, 8)

_DAYS = [d for d in range(2, 32) if date(2026, 3, d).weekday() < 5]
_CUBES = "".join(
    f'<Cube time="2026-03-{d:02d}"><Cube currency="USD" rate="{FX}"/></Cube>'
    for d in reversed(_DAYS)
)
ECB = f"""<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
                 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube>{_CUBES}</Cube>
</gesmes:Envelope>
"""


@pytest.fixture(autouse=True)
def _ecb(monkeypatch):
    fx._reset()
    monkeypatch.setattr(fx, "_fetch", lambda url, timeout=3: ECB.encode())
    monkeypatch.setenv("KRONOS_FX_URL", "https://fx.example.invalid/daily.xml")
    monkeypatch.setenv("KRONOS_FX_HIST90_URL", "https://fx.example.invalid/90d.xml")
    monkeypatch.setenv("KRONOS_FX_HIST_URL", "https://fx.example.invalid/all.xml")
    yield
    fx._reset()


def _source(session, currency="USD", rate=95.0, default=True, name="Source") -> IncomeSource:
    src = IncomeSource(name=name, hourly_rate=rate, currency=currency, is_default=default)
    session.add(src)
    session.flush()
    return src


def _time(session, src, day, minutes, rate, fx_rate=FX, **kw) -> FreelanceBlock:
    b = FreelanceBlock(
        date=day,
        source_id=src.id,
        minutes=minutes,
        rate=rate,
        currency=src.currency,
        fx_rate=None if src.currency == "EUR" else fx_rate,
        **kw,
    )
    session.add(b)
    session.flush()
    return b


def _money(session, src, day, amount, label=None, fx_rate=FX, **kw) -> FreelanceBlock:
    b = FreelanceBlock(
        date=day,
        source_id=src.id,
        minutes=0,
        rate=0.0,
        currency=src.currency,
        fx_rate=None if src.currency == "EUR" else fx_rate,
        kind="money",
        fixed_amount=amount,
        label=label,
        **kw,
    )
    session.add(b)
    session.flush()
    return b


def _anchor_week(session):
    """The five blocks of the anchors; returns the source."""
    src = _source(session)
    p1 = FreelanceProject(source_id=src.id, name="P1", pay_mode="blocks")
    p2 = FreelanceProject(source_id=src.id, name="P2", pay_mode="hourly", hourly_rate=100.0)
    session.add_all([p1, p2])
    session.flush()
    t1 = FreelanceTask(project_id=p1.id, name="T1")
    session.add(t1)
    session.flush()
    _time(session, src, date(2026, 3, 2), 120, 0.0, task_id=t1.id, project_id=p1.id)
    _money(session, src, date(2026, 3, 3), 100.0, "Finished", task_id=t1.id, project_id=p1.id)
    _time(session, src, date(2026, 3, 4), 90, 100.0, project_id=p2.id)
    _money(session, src, date(2026, 3, 5), 400.0, "Accepted", task_id=t1.id, project_id=p1.id)
    _time(session, src, date(2026, 3, 6), 60, 95.0)
    session.commit()
    return src


class TestAnchorA:
    """No payout: every line counts its own estimate."""

    def test_five_lines_in_order(self, db_session):
        _anchor_week(db_session)
        lines = money_lines(db_session, MON, SUN)
        assert [ln.eur for ln in lines] == [0.00, 80.00, 120.00, 320.00, 76.00]
        assert [ln.paid for ln in lines] == [False] * 5
        assert [ln.minutes for ln in lines] == [120, 0, 90, 0, 60]

    def test_the_sum(self, db_session):
        _anchor_week(db_session)
        s = sum_lines(money_lines(db_session, MON, SUN))
        assert (s.minutes, s.hours) == (270, 4.5)
        assert s.gross_eur == pytest.approx(596.00)
        assert s.out()["gross_eur"] == 596.00
        assert s.missing == 0

    def test_a_money_block_is_its_fixed_amount_and_a_time_block_its_hours(self, db_session):
        _anchor_week(db_session)
        amounts = [b.amount for b in db_session.query(FreelanceBlock).order_by(FreelanceBlock.id)]
        assert amounts == [0.0, 100.0, 150.0, 400.0, 95.0]


class TestAnchorB:
    """A payout of EUR 500: split over the estimates 0 : 80 : 120 : 320 : 76."""

    def test_the_payout_is_split_to_the_cent(self, db_session):
        src = _anchor_week(db_session)
        db_session.add(
            FreelancePayout(source_id=src.id, week_start=MON, amount=500.0, currency="EUR")
        )
        db_session.commit()
        lines = money_lines(db_session, MON, SUN)
        assert [ln.eur for ln in lines] == [0.00, 67.11, 100.67, 268.46, 63.76]
        assert all(ln.paid for ln in lines)
        assert round(sum(ln.eur for ln in lines) * 100) == 50000
        s = sum_lines(lines)
        assert s.minutes == 270
        assert s.gross_eur == pytest.approx(500.00)
        assert s.paid_out_eur == pytest.approx(500.00)


class TestAnchorC:
    """Hours that bill nothing: the payout is split by minutes."""

    def test_a_payout_over_time_blocks_at_rate_zero(self, db_session):
        src = _source(db_session)
        _time(db_session, src, date(2026, 3, 3), 60, 0.0)
        _time(db_session, src, date(2026, 3, 4), 120, 0.0)
        db_session.add(
            FreelancePayout(source_id=src.id, week_start=MON, amount=90.0, currency="EUR")
        )
        db_session.commit()
        lines = money_lines(db_session, MON, SUN)
        assert [ln.eur for ln in lines] == [30.00, 60.00]
        assert [ln.est_eur for ln in lines] == [0.0, 0.0]


def _summary(session, year, today):
    return year_summary(
        session,
        year,
        today,
        hours_per_week=10,
        days_off=0,
        latest_usd_per_eur=FX,
    )


class TestAnchorD:
    """A week awaits a payout only when it holds money."""

    def test_two_weeks_await(self, db_session):
        src = _anchor_week(db_session)  # the paid week below
        db_session.add(
            FreelancePayout(source_id=src.id, week_start=MON, amount=500.0, currency="EUR")
        )
        _time(db_session, src, date(2026, 2, 2), 60, 0.0)  # hours that bill nothing
        _money(db_session, src, date(2026, 2, 10), 50.0, "Done")  # money
        _time(db_session, src, date(2026, 2, 17), 60, 95.0, fx_rate=None)  # no rate: unknown
        db_session.commit()
        summary = _summary(db_session, 2026, date(2026, 6, 1))
        assert summary["awaiting_payout"] == 2

    def test_a_week_of_hours_that_bill_nothing_awaits_nothing(self, db_session):
        src = _source(db_session)
        _time(db_session, src, date(2026, 2, 2), 60, 0.0)
        db_session.commit()
        assert _summary(db_session, 2026, date(2026, 6, 1))["awaiting_payout"] == 0

    def test_a_week_that_is_not_over_awaits_nothing_yet(self, db_session):
        src = _source(db_session)
        _money(db_session, src, date(2026, 3, 3), 50.0)
        db_session.commit()
        assert _summary(db_session, 2026, date(2026, 3, 5))["awaiting_payout"] == 0
        assert _summary(db_session, 2026, date(2026, 3, 9))["awaiting_payout"] == 1


class TestAnchorE:
    """The first days of a year project at last year's rate, then at the default source's."""

    def _last_year(self, session):
        src = _source(session, currency="EUR", rate=75.0)
        _time(session, src, date(2026, 5, 4), 600, 90.0)  # 10 h, EUR 900.00
        session.commit()

    def test_last_year_when_the_year_has_nothing(self, db_session):
        self._last_year(db_session)
        proj = _summary(db_session, 2027, date(2027, 1, 5))["projection"]
        assert proj["rate_eur"] == 90.0
        assert proj["rate_basis"] == "last_year"

    def test_the_default_source_when_last_year_is_empty_too(self, db_session):
        _source(db_session, currency="EUR", rate=75.0)
        db_session.commit()
        proj = _summary(db_session, 2027, date(2027, 1, 5))["projection"]
        assert proj["rate_eur"] == 75.0
        assert proj["rate_basis"] == "default_source"

    def test_this_year_wins_once_it_has_billed(self, db_session):
        self._last_year(db_session)
        src = db_session.query(IncomeSource).one()
        _time(db_session, src, date(2027, 1, 4), 60, 60.0)
        db_session.commit()
        proj = _summary(db_session, 2027, date(2027, 1, 5))["projection"]
        assert (proj["rate_eur"], proj["rate_basis"]) == (60.0, "realised")


class TestTheNewTablesInTheModels:
    def test_a_project_keeps_its_shortcuts_in_order_and_its_tasks(self, db_session):
        src = _source(db_session)
        p = FreelanceProject(source_id=src.id, name="P", pay_mode="blocks")
        p.shortcuts = [
            ProjectShortcut(position=1, label="b", amount=2.0),
            ProjectShortcut(position=0, label="a", amount=1.0),
        ]
        p.tasks = [FreelanceTask(name="T")]
        db_session.add(p)
        db_session.commit()
        db_session.expire_all()
        got = db_session.query(FreelanceProject).one()
        assert [s.label for s in got.shortcuts] == ["a", "b"]
        assert got.tasks[0].is_open
        got.tasks[0].closed_on = date(2026, 3, 9)
        assert not got.tasks[0].is_open

    def test_a_block_knows_its_project_and_task(self, db_session):
        _anchor_week(db_session)
        b = db_session.query(FreelanceBlock).filter_by(label="Finished").one()
        assert (b.project.name, b.task.name, b.kind) == ("P1", "T1", "money")
        assert db_session.query(FreelanceBlock).filter_by(kind="time").count() == 3

    def test_the_database_refuses_a_money_block_with_minutes(self, db_session):
        src = _source(db_session)
        with pytest.raises(IntegrityError):
            db_session.add(
                FreelanceBlock(
                    date=MON,
                    source_id=src.id,
                    minutes=30,
                    rate=0.0,
                    currency="USD",
                    kind="money",
                    fixed_amount=10.0,
                )
            )
            db_session.flush()
        db_session.rollback()
