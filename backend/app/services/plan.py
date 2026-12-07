"""What counts now, and what is still a plan: the one place that decides it.

Pure: no database, no clock (``now`` is always given). Time on a task is written as closed blocks,
in the past or ahead of now. The part of a block up to ``now`` counts (hours, money, the clock, the
week); the part after it is a plan and counts nothing until the clock passes it. Every reader of
time asks this module, so a block wholly ahead, one that straddles now and one long past are
decided in one place.

Also here, because they are the same kind of rule on the same kind of span: whether two spans
overlap (touching ends do not) and which spans of one task merge into the one that was written.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime, time, timedelta

Span = tuple[datetime, datetime]


def counted_part(start: datetime, end: datetime, now: datetime) -> Span | None:
    """The part of [start, end] that is up to ``now``; None when nothing of it has happened.
    A span that starts at or after ``now`` counts nothing, one that ends by ``now`` counts whole,
    one that straddles it counts from its start to ``now``."""
    stop = min(end, now)
    return (start, stop) if stop > start else None


def planned_part(start: datetime, end: datetime, now: datetime) -> Span | None:
    """The part of [start, end] that is after ``now``; None when none of it is."""
    begin = max(start, now)
    return (begin, end) if end > begin else None


def is_planned(start: datetime, now: datetime) -> bool:
    """A span that starts at or after ``now``: it counts nothing yet."""
    return start >= now


def minutes_of(span: Span | None) -> int:
    return 0 if span is None else int((span[1] - span[0]).total_seconds() // 60)


def counted_minutes(start: datetime, end: datetime, now: datetime) -> int:
    return minutes_of(counted_part(start, end, now))


def block_moments(day: date, start_time: str | None, end_time: str | None) -> Span | None:
    """A timed block as moments; None for one entered as hours (it has only a day)."""
    if not (start_time and end_time):
        return None
    base = datetime.combine(day, time(0, 0))
    return (
        base + timedelta(hours=int(start_time[:2]), minutes=int(start_time[3:5])),
        base + timedelta(hours=int(end_time[:2]), minutes=int(end_time[3:5])),
    )


def block_counted_minutes(
    day: date, start_time: str | None, end_time: str | None, minutes: int, now: datetime
) -> int:
    """The minutes of a block that count at ``now``: all of them once its end has passed, none
    before its start, and from its start to ``now`` in between (never more than ``minutes``). A
    block entered as hours has no times: it counts whole from the day it is on, nothing before."""
    moments = block_moments(day, start_time, end_time)
    if moments is None:
        return minutes if day <= now.date() else 0
    start, end = moments
    if now >= end:
        return minutes
    return min(minutes, counted_minutes(start, end, now))


def block_planned_minutes(
    day: date, start_time: str | None, end_time: str | None, minutes: int, now: datetime
) -> int:
    """What is still ahead of a block at ``now``: the rest of ``minutes``."""
    return minutes - block_counted_minutes(day, start_time, end_time, minutes, now)


def block_is_planned(day: date, start_time: str | None, now: datetime) -> bool:
    """A block that starts at or after ``now`` (a block of hours: on a day after today)."""
    if not start_time:
        return day > now.date()
    return datetime.combine(day, time(int(start_time[:2]), int(start_time[3:5]))) >= now


def overlap(a: Span, b: Span) -> bool:
    """Whether two spans share time. Touching ends (one ends where the next starts) do not."""
    return a[0] < b[1] and b[0] < a[1]


def absorb(written: Span, others: Sequence[tuple[int, Span]]) -> tuple[Span, list[int]]:
    """The span ``written`` with every one of ``others`` that overlaps it, and every one that
    overlaps what that grows into, and so on (a chain of three ends as one): from the earliest
    start to the latest end. Returns it and the ids absorbed, in the order of their starts.
    Spans that only touch are not absorbed."""
    start, end = written
    taken: list[tuple[int, Span]] = []
    left = list(others)
    grew = True
    while grew:
        grew = False
        for item in list(left):
            if overlap((start, end), item[1]):
                start, end = min(start, item[1][0]), max(end, item[1][1])
                taken.append(item)
                left.remove(item)
                grew = True
    taken.sort(key=lambda item: (item[1][0], item[0]))
    return (start, end), [ident for ident, _ in taken]


def free_gaps(start: str, end: str, taken: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """The stretches of ``start``-``end`` ("HH:MM", one day) that no interval of ``taken`` covers,
    in order. What is written already wins: time that overlaps it is cut away, and touching it
    leaves the stretch whole."""
    gaps: list[tuple[str, str]] = []
    cursor = start
    for lo, hi in sorted(taken):
        if hi <= cursor or lo >= end:
            continue
        if lo > cursor:
            gaps.append((cursor, lo))
        cursor = max(cursor, hi)
    if cursor < end:
        gaps.append((cursor, end))
    return gaps


def clip_all(spans: Iterable[Span], now: datetime) -> list[Span]:
    """The counted part of each span."""
    return [part for s in spans if (part := counted_part(s[0], s[1], now)) is not None]


def ahead_all(spans: Iterable[Span], now: datetime) -> list[Span]:
    """The planned part of each span."""
    return [part for s in spans if (part := planned_part(s[0], s[1], now)) is not None]
