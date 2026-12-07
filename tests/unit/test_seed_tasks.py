"""The sample tasks of the seed: whatever day it runs on, they are a page worth looking at and
they obey the rules of the data (closed blocks and spans, nothing overlapping that may not, time
inside the range of its task)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from app.models import (
    FreelanceBlock,
    FreelanceProject,
    FreelanceTask,
    IncomeSource,
    MachineSpan,
)
from app.services import task_range
from seed import build_freelance, build_tasks
from sqlalchemy import select

# Three weeks of "today", so every weekday (and both ends of a weekend) is the day it runs on.
DAYS = [date(2026, 12, 7) + timedelta(days=i) for i in range(21)]


def _seed(session, today):
    build_freelance(session, today=today)
    session.commit()
    return {t.name: t for t in session.scalars(select(FreelanceTask))}


@pytest.mark.parametrize("today", DAYS, ids=lambda d: d.strftime("%a %m-%d"))
class TestSampleTasks:
    def test_my_blocks_never_overlap_and_all_have_a_start_and_an_end(self, db_session, today):
        _seed(db_session, today)
        timed = []
        for b in db_session.scalars(select(FreelanceBlock)):
            assert b.start_time and b.end_time, b.id
            timed.append((f"{b.date} {b.start_time}", f"{b.date} {b.end_time}", b.id))
        timed.sort()
        for before, after in zip(timed, timed[1:], strict=False):
            assert after[0] >= before[1], (before, after)

    def test_every_task_has_its_time_inside_its_range(self, db_session, today):
        tasks = _seed(db_session, today)
        for t in tasks.values():
            moments: list[datetime] = []
            for b in t.all_blocks:
                moments += list(task_range.block_span(b))
            for m in t.machine_spans:
                assert m.ended_at is not None and m.end_source == "typed"
                moments += [m.started_at, m.ended_at]
            assert min(moments) >= t.started_at, t.name
            if t.submitted_at:
                assert max(moments) <= t.submitted_at, t.name

    def test_the_spans_of_one_task_never_overlap(self, db_session, today):
        for t in _seed(db_session, today).values():
            spans = sorted((m.started_at, m.ended_at) for m in t.machine_spans)
            for before, after in zip(spans, spans[1:], strict=False):
                assert after[0] >= before[1], t.name

    def test_the_page_has_what_it_needs(self, db_session, today):
        tasks = _seed(db_session, today)
        assert sorted(tasks) == [f"task {c}" for c in "ABCDE"]
        source = db_session.scalar(select(IncomeSource).where(IncomeSource.name == "Northwind"))
        projects = {p.name: p for p in db_session.scalars(select(FreelanceProject))}
        assert sorted(projects) == ["Audits", "Reviews"]
        assert all(p.source_id == source.id for p in projects.values())
        reviews, audits = (projects[n].rules[0] for n in ("Reviews", "Audits"))
        assert (reviews.counts_machine, reviews.min_hours, reviews.target_hours) == (True, 4, 6)
        assert (audits.counts_machine, audits.target_hours, audits.pay_per_task) == (False, 3, True)
        assert (audits.on_submit, audits.on_accept) == (100, 400)
        done = tasks["task D"]
        assert (done.state, done.verdict_on) == ("accepted", today - timedelta(days=1))
        assert tasks["task A"].started_at.date() <= today - timedelta(days=12)
        assert all(t.state == "open" for n, t in tasks.items() if n != "task D")
        shared = [b for b in db_session.scalars(select(FreelanceBlock)) if len(b.tasks) == 2]
        assert len(shared) == 1
        ahead = [
            b for b in db_session.scalars(select(FreelanceBlock)) if b.date > today and b.task_id
        ]
        assert len(ahead) == 2 and {b.date for b in ahead} == {today + timedelta(days=1)}
        spans = list(db_session.scalars(select(MachineSpan)))
        assert len(spans) >= 5 and any(s.started_at.date() > today for s in spans)


def test_the_tasks_are_not_made_twice(db_session):
    today = date(2026, 12, 7)
    build_freelance(db_session, today=today)
    db_session.commit()
    source = db_session.scalar(select(IncomeSource).where(IncomeSource.name == "Northwind"))
    assert build_tasks(db_session, source, today) == []
    db_session.commit()
    assert len(list(db_session.scalars(select(FreelanceTask)))) == 5
