"""Populate the DB with ~3 months of realistic sample data.

Usage:
    python backend/seed.py             # from repo root
    python -m seed                      # from inside backend/
    make seed                           # Makefile wrapper

Drops existing work_entries + breaks rows, freelance blocks, machine spans and tasks first, so
it's idempotent (the projects and their rules stay and are found again).
Preserves the `settings` table; creates two sample income sources only when there are none, and
with them two accounts (only when there are none), the chains of the sources and payouts saved as
chains of legs, and what the freelance work costs: an alta, some expenses and a paid 130.
"""

from __future__ import annotations

import random
import sys
import threading
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path

# Make `app.*` importable whether run as a script or module.
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models import (  # noqa: E402
    Account,
    Break,
    DayType,
    FreelanceBlock,
    FreelanceExpense,
    FreelancePayout,
    FreelanceProject,
    FreelanceProjectRule,
    FreelanceTask,
    FreelanceTaxPayment,
    FreelanceTaxYear,
    IncomeSource,
    MachineSpan,
    Plan,
    WorkEntry,
)
from app.routers.freelance import _settle_chain  # noqa: E402
from app.schemas import FreelancePayoutIn, PayoutLegIn  # noqa: E402
from app.services import chains, currencies, flow, fx, tax  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

# Reproducible "realistic" seed — fixed seed so every fresh seed run looks the same.
RNG = random.Random(42)


def _is_in_any_range(d: date, ranges: list[tuple[date, date]]) -> bool:
    return any(a <= d <= b for a, b in ranges)


def _weekday_on_or_before(d: date) -> date:
    """Pull a Saturday/Sunday back to the Friday so anchored days are never skipped."""
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _workday_times(d: date) -> tuple[str, str, list[int]]:
    """Return (start, end, breaks) for a work day, with natural variation."""
    # Start between 08:00 and 09:30
    start_min = RNG.randrange(8 * 60, 9 * 60 + 30 + 1, 15)
    # Work length between 7.5h and 9.5h
    work_min = RNG.randrange(int(7.5 * 60), int(9.5 * 60) + 1, 15)
    # 1–2 breaks totaling 30–90 minutes
    breaks = [RNG.choice([30, 45, 60])]
    if RNG.random() < 0.25:
        breaks.append(RNG.choice([10, 15, 20]))
    total_breaks = sum(breaks)
    # End = start + work_min + total_breaks (breaks are time OFF inside the span)
    end_min = start_min + work_min + total_breaks
    # Clamp so we don't spill past 22:00
    if end_min >= 22 * 60:
        end_min = 22 * 60 - 15
    return _fmt(start_min), _fmt(end_min), breaks


def _fmt(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}"


def build_entries(today: date | None = None) -> list[WorkEntry]:
    """Build ~3 months of realistic sample entries ending on *today*.

    Passing an explicit *today* makes the output deterministic for tests and
    avoids stale data when the endpoint is called long after server start-up.
    """
    today = today or date.today()
    start = today - timedelta(days=90)

    # Anchors for non-work days — spread across the window so the dashboard
    # math is interesting.
    vacation_ranges: list[tuple[date, date]] = [
        (today - timedelta(days=70), today - timedelta(days=66)),  # 5-day block
        (today - timedelta(days=25), today - timedelta(days=23)),  # 3-day block
    ]
    sick_days: list[date] = [today - timedelta(days=50), today - timedelta(days=14)]
    holidays: list[date] = [today - timedelta(days=78), today - timedelta(days=40)]
    # Partial leave: the day's fraction that was leave, and the hours worked
    # in the rest of it. Tuned for an 8h target: half a vacation day with its 4h
    # worked, and a 2h sick leave (left at 15:00 after a 6h shift).
    partial_days: dict[date, tuple[DayType, float, str, str, list[int]]] = {
        _weekday_on_or_before(today - timedelta(days=33)): (
            DayType.VACATION,
            0.5,
            "09:00",
            "13:00",
            [],
        ),
        _weekday_on_or_before(today - timedelta(days=9)): (
            DayType.SICK,
            0.25,
            "08:30",
            "15:00",
            [30],
        ),
    }

    # Reset the RNG so every seed run produces identical data regardless of
    # how many times the function has been called in this process.
    RNG.seed(42)

    entries: list[WorkEntry] = []
    d = start
    while d <= today:
        # Skip weekends by default (Saturday = 5, Sunday = 6)
        if d.weekday() >= 5:
            d += timedelta(days=1)
            continue

        if d in partial_days:
            day_type, fraction, start, end, breaks_min = partial_days[d]
            entry = WorkEntry(
                date=d, day_type=day_type.value, fraction=fraction, start_time=start, end_time=end
            )
            entry.breaks = [Break(break_minutes=m) for m in breaks_min]
            entries.append(entry)
            d += timedelta(days=1)
            continue

        if _is_in_any_range(d, vacation_ranges):
            day_type = DayType.VACATION
        elif d in sick_days:
            day_type = DayType.SICK
        elif d in holidays:
            day_type = DayType.HOLIDAY
        else:
            day_type = DayType.WORK

        if day_type is DayType.WORK:
            start, end, breaks_min = _workday_times(d)
            entry = WorkEntry(
                date=d,
                day_type=day_type.value,
                start_time=start,
                end_time=end,
            )
            entry.breaks = [Break(break_minutes=m) for m in breaks_min]
        else:
            entry = WorkEntry(date=d, day_type=day_type.value)

        entries.append(entry)
        d += timedelta(days=1)

    return entries


def build_plans(today: date | None = None) -> list[Plan]:
    """A few drafted days ahead of *today* so the planner has something to show:
    a long weekend of vacation in three weeks and a flex Friday in two."""
    today = today or date.today()
    plans: list[Plan] = []
    monday = _weekday_on_or_before(today + timedelta(days=21))
    monday -= timedelta(days=monday.weekday())  # back to that week's Monday
    for i in range(3):
        plans.append(
            Plan(
                date=monday + timedelta(days=i),
                day_type=DayType.VACATION.value,
                notes="long weekend",
            )
        )
    friday = today + timedelta(days=14)
    friday += timedelta(days=(4 - friday.weekday()) % 7)  # next Friday on/after
    plans.append(Plan(date=friday, day_type=DayType.FLEX.value))
    return plans


# Sample income sources: a client paying in dollars and a local one in euros. The USD
# blocks carry a fixed exchange rate so the seed never touches the network.
SAMPLE_SOURCES = (
    ("Northwind", 95.0, "USD", True),
    ("Local consulting", 60.0, "EUR", False),
)
SAMPLE_FX = 1.1172  # USD per EUR (ECB, 2026-10-30)
# The accounts that come with them: (name, currency, kind, default). Made only when there are none.
SAMPLE_ACCOUNTS = (
    ("Stripe", "USD", "wallet", False),
    ("Deutsche Bank", "EUR", "bank", True),
)
# Where each sample source is usually paid through, by account name, in order.
SAMPLE_CHAINS = {
    "Northwind": ("Stripe", "Deutsche Bank"),
    "Local consulting": ("Deutsche Bank",),
}


def make_sample_accounts(session: Session) -> dict[str, Account] | None:
    """The sample accounts by name: made when the table is empty, else found as they are.

    None when they are not there (someone else's accounts): the sample then has no chains and no
    payouts. Flushes, does not commit.
    """
    if not session.scalar(select(Account.id).limit(1)):
        for name, currency, kind, is_default in SAMPLE_ACCOUNTS:
            session.add(
                Account(
                    name=name,
                    currency=currency,
                    kind=kind,
                    is_default=is_default,
                    position=chains.next_position(session, Account),
                )
            )
            session.flush()
    live = {a.name: a for a in session.scalars(select(Account).where(Account.archived.is_(False)))}
    found: dict[str, Account] = {}
    for name, currency, _kind, _default in SAMPLE_ACCOUNTS:
        account = live.get(name)
        if account is None or account.currency != currency:
            return None
        found[name] = account
    return found


def give_chains(
    session: Session,
    sources: dict[str, IncomeSource],
    wanted: dict[str, tuple[str, ...]],
    accounts: dict[str, Account],
) -> None:
    """Set the usual chain (account names, in order) of each source in `wanted`, only when the
    source has none yet: a chain someone set is left as it is."""
    for name, account_names in wanted.items():
        source = sources.get(name)
        if source is not None and not source.chain:
            chains.set_chain(session, source, [accounts[n].id for n in account_names])
    session.flush()


@contextmanager
def sample_rates():
    """For the span of the block the rate of the dollar is `SAMPLE_FX` on every day, so that the
    app's own rules can work a leg out without asking the ECB. Anything but USD and EUR is still
    refused: the seed never reaches the network.

    One seed at a time holds the swap (a lock, with the function to put back read inside it), so
    whatever the order of two seeds the original is back when both are done. Still true: a request
    the server answers during that instant sees the sample rate; accepted, the seed has just
    wiped every payout."""
    with _SWAP:
        real = currencies.rate_for
        currencies.rate_for = _sample_rate_for(real)
        try:
            yield
        finally:
            currencies.rate_for = real


_SWAP = threading.Lock()


def _sample_rate_for(real):
    def rate_for(currency: str, on: date) -> dict:
        if currency == "USD":
            return {
                "available": True,
                "per_eur": SAMPLE_FX,
                "source": fx.SOURCE,
                "date": on.isoformat(),
                "stale": False,
                "error": None,
            }
        if currency == "EUR":
            return real(currency, on)
        raise AssertionError(f"the seed has no rate for {currency}")

    return rate_for


def add_chain_payout(
    session: Session,
    source: IncomeSource,
    week_start: date,
    legs: list[tuple[Account, float | None]],
    note: str | None = None,
) -> FreelancePayout:
    """A payout saved the way ``POST /api/freelance/payouts`` saves one: the same function settles
    its legs (an amount is typed and fixed; none is worked out from the leg before it, at
    `SAMPLE_FX`) and gives it the last leg's figures. Added to ``session`` and flushed."""
    body = FreelancePayoutIn(
        source_id=source.id,
        week_start=week_start,
        note=note,
        legs=[PayoutLegIn(account_id=account.id, amount=amount) for account, amount in legs],
    )
    payout = FreelancePayout(
        source_id=source.id,
        week_start=week_start,
        amount=0.0,
        currency=source.currency,
        fx_rate=None,
        note=note,
    )
    with sample_rates():
        _settle_chain(session, payout, source, body)
    session.add(payout)
    session.flush()
    return payout


def build_freelance(session: Session, today: date | None = None) -> list[FreelanceBlock]:
    """Two or three evenings a week of freelance work over the same ~3 months, billed to the
    sample sources (created when the table is empty; existing sources are used as they are).

    Adds the blocks to ``session`` (flushed, not committed) and returns them.
    """
    today = today or date.today()
    sources = list(session.scalars(select(IncomeSource).order_by(IncomeSource.id)))
    if not sources:
        for name, rate, currency, is_default in SAMPLE_SOURCES:
            sources.append(
                IncomeSource(name=name, hourly_rate=rate, currency=currency, is_default=is_default)
            )
        session.add_all(sources)
        session.flush()
    rng = random.Random(7)
    notes = ["API review", "data pipeline", "client call + fixes", "report", None, None]
    blocks: list[FreelanceBlock] = []
    d = today - timedelta(days=90)
    while d <= today:
        # Tuesdays and Thursdays, most Saturdays: the evenings and a weekend morning.
        if d.weekday() in (1, 3) or (d.weekday() == 5 and rng.random() < 0.6):
            src = sources[0] if rng.random() < 0.7 or len(sources) == 1 else sources[1]
            minutes = rng.choice([60, 90, 120, 150, 180])
            if d.weekday() == 5:
                start_min, minutes = 9 * 60 + 30, rng.choice([180, 240])
            else:
                start_min = rng.choice([18 * 60, 18 * 60 + 30, 19 * 60])
            blocks.append(
                FreelanceBlock(
                    date=d,
                    source_id=src.id,
                    minutes=minutes,
                    start_time=_fmt(start_min),
                    end_time=_fmt(start_min + minutes),
                    notes=rng.choice(notes),
                    rate=src.hourly_rate,
                    currency=src.currency,
                    fx_rate=SAMPLE_FX if src.currency == "USD" else None,
                )
            )
        d += timedelta(days=1)
    session.add_all(blocks)
    session.flush()
    by_name = {s.name: s for s in sources}
    blocks += build_tasks(session, by_name.get(TASK_SOURCE), today)
    # Accounts, chains and payouts go with the sample sources only (just created, or still there
    # from an earlier seed: the wipe takes the payouts and their legs with the blocks, so a
    # re-seed puts them back, and the accounts and chains are still there). Anyone else's
    # sources get blocks and nothing more.
    if set(by_name) == {name for name, *_ in SAMPLE_SOURCES}:
        accounts = make_sample_accounts(session)
        if accounts is not None:
            give_chains(session, by_name, SAMPLE_CHAINS, accounts)
            _add_sample_payouts(
                session, [by_name[name] for name, *_ in SAMPLE_SOURCES], blocks, today
            )
        _add_sample_costs(session, blocks, today)
    return blocks


# The source of the sample tasks, and the sample tasks themselves. Blocks and spans are closed,
# written by hand, and placed by days back from "today" so the page always has a past, a plan for
# tomorrow and a task that is done.
TASK_SOURCE = "Northwind"
REVIEWS_RULE = {"counts_machine": True, "min_hours": 4.0, "target_hours": 6.0}
AUDITS_RULE = {
    "counts_machine": False,
    "target_hours": 3.0,
    "pay_per_task": True,
    "on_submit": 100.0,
    "on_accept": 400.0,
}


def _workday(today: date, back: int, evening: bool = False) -> date:
    """The day ``back`` days before ``today``, pulled further back onto a weekday (an evening
    onto a Monday, Wednesday or Friday: the sample evenings of Tuesday and Thursday and the
    Saturday mornings belong to the plain blocks)."""
    d = today - timedelta(days=back)
    while d.weekday() >= 5 or (evening and d.weekday() not in (0, 2, 4)):
        d -= timedelta(days=1)
    return d


def _at(day: date, hhmm: str) -> datetime:
    return datetime.combine(day, time(int(hhmm[:2]), int(hhmm[3:])))


def _get_or_make_project(
    session: Session, source: IncomeSource, name: str, rule: dict, since: date
) -> FreelanceProject:
    project = session.scalar(
        select(FreelanceProject).where(
            FreelanceProject.source_id == source.id, FreelanceProject.name == name
        )
    )
    if project is None:
        project = FreelanceProject(source_id=source.id, name=name)
        project.rules.append(FreelanceProjectRule(valid_from=since, **rule))
        session.add(project)
        session.flush()
    return project


def build_tasks(session: Session, source: IncomeSource | None, today: date) -> list[FreelanceBlock]:
    """Tasks written by hand on the source "Northwind" (made when it is not there): the project
    Reviews (the machine counts, at least 4 h, aiming for 6 h) with the tasks A, B and C, and the
    project Audits (my time only, aiming for 3 h, 100 on submit and 400 on acceptance) with D, done
    and accepted, and E. Nothing runs: every block has its start and end, every machine span is
    closed, and tomorrow holds a plan (blocks of mine and a machine span) that counts nothing yet.
    Task A has been open for twelve days, with blocks over the two weeks. Blocks of mine never
    overlap: each sits in its own hours of the day, and the days are weekdays (evenings on
    Monday, Wednesday and Friday), clear of the plain sample blocks. Does nothing when the tasks
    are there already. Adds to ``session`` (flushed, not committed) and returns the blocks."""
    if source is None:
        source = IncomeSource(name=TASK_SOURCE, hourly_rate=95.0, currency="USD")
        session.add(source)
        session.flush()
    if session.scalar(select(FreelanceTask.id).limit(1)):
        return []
    since = today - timedelta(days=30)
    reviews = _get_or_make_project(session, source, "Reviews", REVIEWS_RULE, since)
    audits = _get_or_make_project(session, source, "Audits", AUDITS_RULE, since)

    def wd(back: int, evening: bool = False) -> date:
        return _workday(today, back, evening)

    tomorrow = today + timedelta(days=1)
    # name -> (project, the day it began, the hour)
    begins = {
        "task A": (reviews, wd(12), "08:30"),
        "task B": (reviews, wd(9), "08:30"),
        "task C": (reviews, wd(6), "08:30"),
        "task D": (audits, wd(8), "08:30"),
        "task E": (audits, wd(3), "08:30"),
    }
    tasks: dict[str, FreelanceTask] = {}
    for position, (name, (project, day, hhmm)) in enumerate(begins.items()):
        task = FreelanceTask(
            project_id=project.id, name=name, started_at=_at(day, hhmm), position=position
        )
        session.add(task)
        tasks[name] = task
    session.flush()

    # (day, start, end, first task, shared with, note)
    mine: list[tuple[date, str, str, str, str | None, str | None]] = [
        (wd(12), "09:00", "11:00", "task A", None, "first pass"),
        (wd(10), "11:30", "13:00", "task A", None, None),
        (wd(8), "09:00", "11:00", "task D", None, None),
        (wd(7), "14:00", "16:00", "task A", "task B", "one session for two tasks"),
        (wd(6), "16:00", "17:30", "task D", None, None),
        (wd(5), "11:30", "13:30", "task B", None, None),
        (wd(4, True), "19:00", "20:30", "task A", None, "evening"),
        (wd(4), "09:00", "10:00", "task D", None, None),
        (wd(3, True), "20:30", "22:00", "task C", None, None),
        (wd(2), "10:30", "12:00", "task C", None, None),
        (wd(1), "14:00", "16:00", "task E", None, None),
        (tomorrow, "10:00", "12:00", "task A", None, "plan"),
        (tomorrow, "14:00", "15:30", "task E", None, "plan"),
    ]
    blocks: list[FreelanceBlock] = []
    for day, start, end, first, also, note in mine:
        minutes = int((_at(day, end) - _at(day, start)).total_seconds() // 60)
        block = FreelanceBlock(
            date=day,
            source_id=source.id,
            minutes=minutes,
            start_time=start,
            end_time=end,
            notes=note,
            rate=source.hourly_rate,
            currency=source.currency,
            fx_rate=SAMPLE_FX if source.currency == "USD" else None,
        )
        block.add_task(tasks[first])
        if also:
            block.add_task(tasks[also])
        blocks.append(block)
    session.add_all(blocks)

    # (task, day, start, end, label); the end may fall on the next day
    spans = [
        ("task A", wd(12), "09:30", "12:30", "pass 1"),
        ("task A", wd(7), "15:00", "18:00", "pass 2"),
        ("task B", wd(5), "12:00", "14:30", "run"),
        ("task B", wd(3), "22:00", "+01:30", "overnight"),
        ("task C", wd(6), "11:45", "13:30", None),
        ("task D", wd(8), "10:00", "12:00", None),
        ("task D", wd(4), "09:00", "10:30", None),
        ("task E", wd(1), "15:00", "17:00", None),
        ("task B", tomorrow, "10:30", "13:00", "plan"),
    ]
    for name, day, start, end, label in spans:
        stop = _at(day + timedelta(days=1), end[1:]) if end.startswith("+") else _at(day, end)
        session.add(
            MachineSpan(
                task_id=tasks[name].id,
                started_at=_at(day, start),
                ended_at=stop,
                end_source="typed",
                label=label,
            )
        )

    # Task D is done: submitted after its last block and span, accepted the day after.
    done = tasks["task D"]
    done.submitted_at = _at(today - timedelta(days=3), "12:00")
    done.submitted_on = done.submitted_at.date()
    done.verdict = "accepted"
    done.verdict_on = today - timedelta(days=1)
    session.flush()
    return blocks


def _month_back(d: date, back: int) -> date:
    """The first of the month ``back`` months before the one of ``d``."""
    month = d.year * 12 + d.month - 1 - back
    return date(month // 12, month % 12 + 1, 1)


def _add_sample_costs(session: Session, blocks: list[FreelanceBlock], today: date) -> None:
    """What the sample work costs, over the same months: an alta on the first of the month the
    blocks begin in, its RETA (this month's cuota is left for the page to expect), a laptop written
    off over the years, a monitor, a tool and a gestoría every month (the last bill unpaid), a
    third of the connection, and the 130 of the last quarter that is over, if there was one.
    Invented amounts. Someone's own tax years and expenses are left alone."""
    if session.scalar(select(func.count()).select_from(FreelanceExpense)):
        return
    start = _month_back(min((b.date for b in blocks), default=today), 0)
    if session.scalar(select(func.count()).select_from(FreelanceTaxYear)) == 0:
        session.add(FreelanceTaxYear(year=start.year, start_date=start, tarifa_plana=True))
    flat = tax.rules_for(start.year).tarifa_plana_monthly
    months = [m for m in (_month_back(today, n) for n in (4, 3, 2, 1, 0)) if m >= start]

    def cost(on: date, category: str, what: str, amount: float, paid: bool = True, **more) -> None:
        if start <= on <= today:
            session.add(
                FreelanceExpense(
                    date=on,
                    category=category,
                    what=what,
                    amount=amount,
                    paid_on=on if paid else None,
                    **more,
                )
            )

    cost(start + timedelta(days=9), "equipment", "Laptop", 1099.0, spread=True)
    cost(start + timedelta(days=33), "equipment", "Monitor", 219.0)
    for first in months:
        name = first.strftime("%B")
        cost(first + timedelta(days=2), "internet", name, 39.9, deductible_share=0.3)
        cost(first + timedelta(days=4), "software", f"Editor, {name}", 19.0)
        cost(first + timedelta(days=8), "gestoria", name, 55.0, paid=first != months[-1])
        cost(_month_back(first, -1) - timedelta(days=1), "reta", name, flat)
    over = [e for e in flow.quarter_ends(today.year - 1) + flow.quarter_ends(today.year)]
    end = max((e for e in over if start <= e < today - timedelta(days=12)), default=None)
    if end is not None:
        begins = _month_back(end, 2)
        gross = sum(b.amount / (b.fx_rate or 1) for b in blocks if begins <= b.date <= end)
        session.add(
            FreelanceTaxPayment(
                year=end.year,
                period=f"Q{end.month // 3}",
                paid_on=end + timedelta(days=12),
                amount=round(gross * 0.18, 2),
            )
        )
    session.flush()


def _add_sample_payouts(
    session: Session, sources: list[IncomeSource], blocks: list[FreelanceBlock], today: date
) -> None:
    """A few payouts over the sample weeks, each saved as a chain of legs through its source's
    chain: the dollar client pays one week above its estimate and one exactly, the euro one pays
    a week below. The first leg is the estimate plus the difference, typed; the next ones are
    worked out from the leg before. The latest finished week stays unpaid, so "payouts waiting"
    has something to show. Invented amounts. A source whose chain is not the sample one (someone
    changed it) gets no payouts."""
    usd, eur = sources[0], sources[1]
    if any(tuple(c.account.name for c in s.chain) != SAMPLE_CHAINS[s.name] for s in (usd, eur)):
        return
    weeks: dict[tuple[int, date], float] = {}
    for b in blocks:
        monday = b.date - timedelta(days=b.date.weekday())
        if monday + timedelta(days=6) < today:  # finished weeks only
            weeks[(b.source_id, monday)] = weeks.get((b.source_id, monday), 0.0) + b.amount
    latest = max((monday for _, monday in weeks), default=None)
    paid: list[tuple[IncomeSource, int, float]] = [  # (source, how many paid weeks back, delta)
        (usd, 1, 150.0),
        (usd, 3, 0.0),
        (eur, 2, -40.0),
    ]
    for src, nth, delta in paid:
        candidates = sorted((m for sid, m in weeks if sid == src.id and m != latest), reverse=True)
        if len(candidates) <= nth:
            continue
        monday = candidates[nth]
        amount = round(weeks[(src.id, monday)] + delta, 2)
        first, *rest = (c.account for c in src.chain)
        add_chain_payout(
            session,
            src,
            monday,
            [(first, amount), *((account, None) for account in rest)],
            note="sample payout" if delta else None,
        )
    session.flush()


def main() -> None:
    # Ensure tables exist (in case the user runs seed on a fresh volume before migrations).
    Base.metadata.create_all(engine)

    with SessionLocal() as session:
        # Wipe existing entries + breaks (cascade handles breaks).
        existing = session.query(WorkEntry).all()
        for e in existing:
            session.delete(e)
        session.flush()

        for p in session.query(Plan).all():
            session.delete(p)
        for p in session.query(FreelancePayout).all():
            session.delete(p)
        for row in [*session.query(FreelanceExpense), *session.query(FreelanceTaxPayment)]:
            session.delete(row)
        for s in session.query(MachineSpan).all():
            session.delete(s)
        for b in session.query(FreelanceBlock).all():
            session.delete(b)
        session.flush()
        for t in session.query(FreelanceTask).all():
            session.delete(t)
        session.flush()
        entries = build_entries()
        plans = build_plans()
        session.add_all(entries)
        session.add_all(plans)
        blocks = build_freelance(session)
        session.commit()

        work = sum(1 for e in entries if e.day_type == DayType.WORK.value)
        vac = sum(1 for e in entries if e.day_type == DayType.VACATION.value)
        sick = sum(1 for e in entries if e.day_type == DayType.SICK.value)
        hol = sum(1 for e in entries if e.day_type == DayType.HOLIDAY.value)

    date_range = (
        f"{entries[0].date.isoformat()} → {entries[-1].date.isoformat()}"
        if entries
        else "no entries"
    )
    print(
        f"seeded {len(entries)} entries: "
        f"{work} work, {vac} vacation, {sick} sick, {hol} holiday "
        f"({date_range}); {len(plans)} planner drafts; {len(blocks)} freelance blocks"
    )


if __name__ == "__main__":
    main()
