"""The time figures of one freelance task, from plain spans.

Pure: no database, no clock. A span is a pair of naive local datetimes. My spans are the time I
worked; machine spans are time a machine ran for the task. The task's time joins my spans and,
when the task counts the machine, the machine spans, so time covered by both is counted once.
The spans handed in are already the part that counts (``services.plan`` cuts them at now).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.services import currencies

Span = tuple[datetime, datetime]

LAST_MINUTE = 23 * 60 + 59


@dataclass(frozen=True)
class Figures:
    my_minutes: int  # my spans joined, plus untimed_minutes
    machine_minutes: int  # machine spans joined (reported even when they do not count)
    task_minutes: int  # my spans and, if counts_machine, machine spans, joined; plus untimed
    left_to_min: int | None  # minutes missing to min_hours, 0 once reached, None without one
    left_to_target: int | None  # the same against target_hours
    planned_my_minutes: int = 0  # my spans' part that is ahead of now: counts nothing yet
    planned_machine_minutes: int = 0  # the same for the machine's spans


def join_minutes(spans: Iterable[Span]) -> int:
    """Minutes covered by at least one span: overlapping and touching spans count once. Seconds
    are dropped first (each end is floored to the minute); a span whose end is not after its
    start counts nothing."""
    cut = []
    for start, end in spans:
        s = start.replace(second=0, microsecond=0)
        e = end.replace(second=0, microsecond=0)
        if e > s:
            cut.append((s, e))
    cut.sort()
    total = timedelta()
    cur_start: datetime | None = None
    cur_end: datetime | None = None
    for s, e in cut:
        if cur_end is None or s > cur_end:
            if cur_start is not None and cur_end is not None:
                total += cur_end - cur_start
            cur_start, cur_end = s, e
        elif e > cur_end:
            cur_end = e
    if cur_start is not None and cur_end is not None:
        total += cur_end - cur_start
    return int(total.total_seconds() // 60)


def _left(hours: float | None, done: int) -> int | None:
    if hours is None:
        return None
    return max(0, round(hours * 60) - done)


def task_figures(
    *,
    my_spans: Iterable[Span],
    untimed_minutes: int,
    machine_spans: Iterable[Span],
    counts_machine: bool,
    min_hours: float | None,
    target_hours: float | None,
) -> Figures:
    """The figures of one task. The minutes left to the minimum and to the target are measured
    against the task's minutes and never go below zero."""
    mine = list(my_spans)
    machine = list(machine_spans)
    my_minutes = join_minutes(mine) + untimed_minutes
    machine_minutes = join_minutes(machine)
    task_minutes = join_minutes(mine + machine if counts_machine else mine) + untimed_minutes
    return Figures(
        my_minutes=my_minutes,
        machine_minutes=machine_minutes,
        task_minutes=task_minutes,
        left_to_min=_left(min_hours, task_minutes),
        left_to_target=_left(target_hours, task_minutes),
    )


def split_at_midnight(start: datetime, end: datetime) -> list[tuple[date, str, str, int]]:
    """Cut a span into one piece per calendar day: (day, "HH:MM" start, "HH:MM" end, minutes).

    A block ends at 23:59 at the latest, so a piece that reaches midnight ends at "23:59" and
    its minutes are counted to 23:59: the minute of midnight is lost, on purpose. A piece of
    zero minutes is left out, and start >= end gives an empty list."""
    start = start.replace(second=0, microsecond=0)
    end = end.replace(second=0, microsecond=0)
    pieces: list[tuple[date, str, str, int]] = []
    if end <= start:
        return pieces
    day = start.date()
    while day <= end.date():
        midnight = datetime.combine(day, datetime.min.time())
        first = max(start, midnight) - midnight
        first_min = int(first.total_seconds() // 60)
        if end >= midnight + timedelta(days=1):
            last_min = LAST_MINUTE
        else:
            last_min = int((end - midnight).total_seconds() // 60)
        if last_min > first_min:
            pieces.append((day, _hhmm(first_min), _hhmm(last_min), last_min - first_min))
        day += timedelta(days=1)
    return pieces


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


@dataclass(frozen=True)
class PayEvent:
    date: date
    kind: str  # "submit" | "hourly" | "accept"
    amount: float  # in the source's currency, rounded to its decimals


@dataclass(frozen=True)
class TaskPay:
    events: list[PayEvent]
    pending: float  # what acceptance would add: on_accept while submitted with no verdict
    earned: float  # the events added up
    unpaid_reason: str | None
    per_hour_of_mine: float | None  # earned / my hours; None when either is zero


NO_PAY = TaskPay(events=[], pending=0.0, earned=0.0, unpaid_reason=None, per_hour_of_mine=None)


def task_pay(
    *,
    pay_per_task: bool,
    on_submit: float | None,
    on_accept: float | None,
    hourly_rate: float | None,
    hourly_from: float | None,
    hourly_cap: float | None,
    submitted_on: date | None,
    verdict: str | None,
    verdict_on: date | None,
    task_minutes: int,
    my_minutes: int,
    min_hours: float | None,
    currency: str = "EUR",
) -> TaskPay:
    """What a task pays under a per-task rule, from its state alone.

    Pure: no session, no clock. Every amount is in the source's currency, rounded to its
    decimals by ``currencies.quantize``. A task with a rule by the hour has no events here: its
    blocks bill by the hour.

    Worked by hand (a currency with 2 decimals):

    * By the hour (``pay_per_task`` false): events [], pending 0, earned 0.
    * Not submitted: events [], pending 0.
    * 100 on submit + 400 on acceptance, no hourly part. Submitted on 2026-03-02: events
      [(03-02, submit, 100)], earned 100, pending 400. Accepted on 03-09: events
      [(03-02, submit, 100), (03-09, accept, 400)], earned 500, pending 0. Rejected on 03-09:
      the submit event stays, earned 100, pending 0. Given up: no events, earned 0.
    * Fixed 200 on submit + 50 an hour from 6 h to 8 h: a task of 5 h pays 200 (hours above 6:
      clamp(5, 6, 8) - 6 = 0), of 7 h pays 200 + 50 * 1 = 250, of 10 h pays 200 + 50 * 2 = 300
      (the cap stops it at 8). Without ``hourly_from`` the hourly part counts from hour 0, so
      50 an hour on 2.5 h is 125.
    * Under the minimum (min 4 h, a task of 3 h 59 min): no events, pending 0, unpaid_reason
      "under the minimum", whatever the verdict is. At exactly 4 h it pays.
    * Rounding: 33.33 an hour on 1 h 40 min (5/3 h) is 55.55, and 10.005 on submit rounds half
      away from zero to 10.01.
    * An event of 0 is left out.
    """
    if not pay_per_task or submitted_on is None:
        return NO_PAY
    if min_hours is not None and task_minutes < round(min_hours * 60):
        return TaskPay(
            events=[],
            pending=0.0,
            earned=0.0,
            unpaid_reason="under the minimum",
            per_hour_of_mine=None,
        )
    if verdict == "given_up":
        return NO_PAY
    events: list[PayEvent] = []

    def add(day: date, kind: str, amount: float) -> None:
        amount = currencies.quantize(amount, currency)
        if amount:
            events.append(PayEvent(day, kind, amount))

    if on_submit:
        add(submitted_on, "submit", on_submit)
    if hourly_rate:
        start = hourly_from or 0.0
        hours = task_minutes / 60.0
        if hourly_cap is not None:
            hours = min(hours, hourly_cap)
        add(submitted_on, "hourly", hourly_rate * max(0.0, hours - start))
    pending = 0.0
    if on_accept:
        if verdict == "accepted" and verdict_on is not None:
            add(verdict_on, "accept", on_accept)
        elif verdict is None:
            pending = currencies.quantize(on_accept, currency)
    earned = currencies.quantize(sum(e.amount for e in events), currency)
    per_hour = round(earned / (my_minutes / 60.0), 2) if earned and my_minutes else None
    return TaskPay(
        events=events, pending=pending, earned=earned, unpaid_reason=None, per_hour_of_mine=per_hour
    )
