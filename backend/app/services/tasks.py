"""The time figures of one freelance task, from plain spans.

Pure: no database, no clock. A span is a pair of naive local datetimes. My spans are the time I
worked; machine spans are time a machine ran for the task. The task's time joins my spans and,
when the task counts the machine, the machine spans, so time covered by both is counted once.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

Span = tuple[datetime, datetime]

LAST_MINUTE = 23 * 60 + 59


@dataclass(frozen=True)
class Figures:
    my_minutes: int  # my spans joined, plus untimed_minutes
    machine_minutes: int  # machine spans joined (reported even when they do not count)
    task_minutes: int  # my spans and, if counts_machine, machine spans, joined; plus untimed
    left_to_min: int | None  # minutes missing to min_hours, 0 once reached, None without one
    left_to_target: int | None  # the same against target_hours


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
