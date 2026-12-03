"""The sample projects of the seed: what they hold, that they are what the API stores, and that
a second seed over the same database makes none of them twice."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from app.models import (
    FreelanceBlock,
    FreelancePayout,
    FreelanceProject,
    FreelanceTask,
    PayoutLeg,
)
from seed import SAMPLE_PROJECT, build_freelance
from sqlalchemy import delete, func, select

TODAY = date(2026, 11, 11)  # a Wednesday


def _hours(session, task_name: str) -> float:
    minutes = session.scalar(
        select(func.sum(FreelanceBlock.minutes))
        .join(FreelanceTask, FreelanceBlock.task_id == FreelanceTask.id)
        .where(FreelanceTask.name == task_name)
    )
    return minutes / 60


@pytest.fixture
def seeded(db_session):
    build_freelance(db_session, today=TODAY)
    db_session.commit()
    return db_session


def test_the_first_source_gets_a_project_paid_by_blocks_and_one_paid_by_the_hour(seeded):
    code, advisory = seeded.scalars(
        select(FreelanceProject).order_by(FreelanceProject.position)
    ).all()[:2]
    assert (code.name, code.pay_mode, code.hourly_rate, code.min_hours, code.target_hours) == (
        SAMPLE_PROJECT,
        "blocks",
        None,
        4.0,
        6.0,
    )
    assert [(s.label, s.amount) for s in code.shortcuts] == [
        ("Finished", 100.0),
        ("Accepted", 400.0),
        ("Bonus", 1000.0),
    ]
    assert (advisory.name, advisory.pay_mode, advisory.hourly_rate) == ("Advisory", "hourly", 95.0)
    assert code.source.name == advisory.source.name == "Northwind Labs"


def test_the_tasks_have_the_hours_and_the_verdicts_of_the_sample(seeded):
    tasks = {t.name: t for t in seeded.scalars(select(FreelanceTask))}
    assert {n: (t.verdict, t.closed_on is None) for n, t in tasks.items()} == {
        "atlas-api": (None, True),
        "ledger-cli": (None, True),
        "harbor-ui": ("accepted", False),
        "quill-docs": ("rejected", False),
        "tide-sync": ("given_up", False),
    }
    assert {n: _hours(seeded, n) for n in tasks} == {
        "atlas-api": 3.5,
        "ledger-cli": 6.25,
        "harbor-ui": 6.0,
        "quill-docs": 5.0,
        "tide-sync": 1.25,
    }
    assert all(t.closed_on <= TODAY for t in tasks.values() if t.closed_on)


def test_every_row_is_what_the_api_would_store(seeded):
    rows = seeded.scalars(
        select(FreelanceBlock).where(FreelanceBlock.project_id.is_not(None))
    ).all()
    assert len(rows) == 16
    for b in rows:
        assert b.date <= TODAY
        if b.kind == "money":
            assert (b.minutes, b.start_time, b.end_time, b.rate) == (0, None, None, 0.0)
            assert b.fixed_amount and b.fixed_amount > 0 and b.label
            assert b.task_id is not None
        else:
            assert b.minutes > 0 and b.fixed_amount is None and b.label is None
            blocks_project = b.project.pay_mode == "blocks"
            assert b.rate == (0.0 if blocks_project else b.project.hourly_rate)
        assert b.fx_rate == 1.1172 and b.currency == "USD"
    assert sorted(b.label for b in rows if b.kind == "money") == [
        "Accepted",
        "Finished",
        "Finished",
        "Finished",
    ]


def test_the_open_tasks_are_this_week_and_last_and_the_closed_ones_the_weeks_before(seeded):
    monday = TODAY - timedelta(days=TODAY.weekday())
    first = {}
    for b in seeded.scalars(select(FreelanceBlock).where(FreelanceBlock.task_id.is_not(None))):
        first[b.task.name] = min(first.get(b.task.name, b.date), b.date)
    assert first["atlas-api"] >= monday - timedelta(weeks=1) and first[
        "ledger-cli"
    ] >= monday - timedelta(weeks=1)
    for name in ("harbor-ui", "quill-docs", "tide-sync"):
        assert monday - timedelta(weeks=4) <= first[name] < monday - timedelta(weeks=1)


def test_a_sample_payout_keeps_its_week_and_its_gap(seeded):
    """The new blocks keep out of the weeks the source was paid, so each payout keeps its gap."""
    paid = {(p.source_id, p.week_start) for p in seeded.scalars(select(FreelancePayout))}
    assert len({week for _, week in paid}) == 3
    rows = seeded.scalars(select(FreelanceBlock).where(FreelanceBlock.project_id.is_not(None)))
    assert not any((b.source_id, b.date - timedelta(days=b.date.weekday())) in paid for b in rows)


def test_a_second_seed_over_the_same_database_makes_no_project_or_task_twice(seeded):
    seeded.execute(delete(PayoutLeg))  # what the reseed endpoint does: legs, payouts and blocks go
    seeded.execute(delete(FreelancePayout))
    seeded.execute(delete(FreelanceBlock))
    seeded.flush()
    build_freelance(seeded, today=TODAY)
    seeded.commit()
    assert seeded.scalar(select(func.count()).select_from(FreelanceProject)) == 2
    assert seeded.scalar(select(func.count()).select_from(FreelanceTask)) == 5
    assert (
        seeded.scalar(
            select(func.count())
            .select_from(FreelanceBlock)
            .where(FreelanceBlock.project_id.is_not(None))
        )
        == 16
    )
