"""The range of a task: from ``started_at`` to its end, and the one rule that keeps time inside it.

The end of a task is the moment it was submitted (``submitted_at``), or the present while it is
open (a phone a couple of minutes fast is tolerated, as everywhere else). Time written on a task
must lie inside the range: every writer of a block with a task, of a machine span and of my
running time calls ``refuse_outside`` (or ``refuse_day_outside`` for hours entered without a time)
before it writes anything. A refusal is a 422 that names the task and the limit it crosses.

A block of mine with no task is never checked: it may be dated anywhere.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from fastapi import HTTPException, status

from app.models import FreelanceBlock, FreelanceTask, FreelanceTimer
from app.services.clock import local_now

# A moment may run a little ahead of the server's clock (a phone a minute fast), not more.
SLACK = timedelta(minutes=2)


def now_minute() -> datetime:
    """Now as Kronos stores it: local wall clock, to the minute, no zone."""
    return local_now().replace(tzinfo=None, second=0, microsecond=0)


def text(moment: datetime) -> str:
    return moment.isoformat(sep=" ", timespec="minutes")


def _refuse(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


def block_span(b: FreelanceBlock) -> tuple[datetime, datetime] | None:
    """A timed block as moments; None for one entered as hours (it has only a day)."""
    if not (b.start_time and b.end_time):
        return None
    day = datetime.combine(b.date, time(0, 0))
    return (
        day + timedelta(hours=int(b.start_time[:2]), minutes=int(b.start_time[3:])),
        day + timedelta(hours=int(b.end_time[:2]), minutes=int(b.end_time[3:])),
    )


def limit_of(task: FreelanceTask, now: datetime) -> datetime:
    """Where the range of ``task`` ends: when it was submitted, or now while it is open."""
    return task.submitted_at if task.submitted_at is not None else now + SLACK


def refuse_outside(
    task: FreelanceTask, start: datetime, end: datetime | None, now: datetime | None = None
) -> None:
    """Refuse (422) time from ``start`` to ``end`` on ``task`` that is not inside its range.
    ``end`` None is a span that is still running: only its start is checked."""
    now = now or now_minute()
    if start < task.started_at:
        raise _refuse(f"{task.name!r} starts at {text(task.started_at)}: this is before it")
    if task.submitted_at is not None:
        if (end or start) > task.submitted_at:
            raise _refuse(
                f"{task.name!r} was submitted at {text(task.submitted_at)}: this is after it"
            )
    elif (end or start) > now + SLACK:
        raise _refuse(f"{task.name!r} is still open: {text(end or start)} has not happened yet")


def refuse_day_outside(task: FreelanceTask, day: date, now: datetime | None = None) -> None:
    """The same for hours entered without a time: their day must be within the days of the
    range."""
    now = now or now_minute()
    if day < task.started_at.date():
        raise _refuse(
            f"{task.name!r} starts at {text(task.started_at)}: {day.isoformat()} is before it"
        )
    end = limit_of(task, now)
    if day > end.date():
        if task.submitted_at is not None:
            raise _refuse(
                f"{task.name!r} was submitted at {text(task.submitted_at)}: "
                f"{day.isoformat()} is after it"
            )
        raise _refuse(f"{task.name!r} is still open: {day.isoformat()} has not happened yet")


def refuse_block_outside(
    task: FreelanceTask, day: date, start: str | None, end: str | None, now: datetime | None = None
) -> None:
    """A block of ``day`` (timed when it has ``start`` and ``end``) on ``task``."""
    if start and end:
        base = datetime.combine(day, time(0, 0))
        lo = base + timedelta(hours=int(start[:2]), minutes=int(start[3:]))
        hi = base + timedelta(hours=int(end[:2]), minutes=int(end[3:]))
        refuse_outside(task, lo, hi, now)
    else:
        refuse_day_outside(task, day, now)


def refuse_block_tasks(
    tasks: list[FreelanceTask],
    day: date,
    start: str | None,
    end: str | None,
    now: datetime | None = None,
) -> None:
    """One block on every one of ``tasks``: it must fit each of them."""
    for task in tasks:
        refuse_block_outside(task, day, start, end, now)


def earliest_span(task: FreelanceTask, timer: FreelanceTimer | None = None) -> datetime | None:
    """The earliest moment written on the task: the start of a timed block, of a machine span, of
    my running time, or 00:00 of the day of a block entered as hours. None when it has nothing."""
    moments: list[datetime] = []
    for b in task.all_blocks:
        span = block_span(b)
        moments.append(span[0] if span else datetime.combine(b.date, time(0, 0)))
    moments += [m.started_at for m in task.machine_spans]
    if timer is not None:
        moments.append(timer.started_at)
    return min(moments) if moments else None


def last_span_end(task: FreelanceTask) -> datetime | None:
    """Where the last of the task's spans ends (an hours-only block counts at 00:00 of its day).
    A running machine span has no end and is refused elsewhere."""
    moments: list[datetime] = []
    for b in task.all_blocks:
        span = block_span(b)
        moments.append(span[1] if span else datetime.combine(b.date, time(0, 0)))
    moments += [m.ended_at for m in task.machine_spans if m.ended_at is not None]
    return max(moments) if moments else None


def refuse_start(
    task: FreelanceTask,
    started_at: datetime,
    timer: FreelanceTimer | None = None,
    now: datetime | None = None,
) -> None:
    """Moving the start of ``task`` to ``started_at``: not into the future, not after what is
    already written on the task, not after its end."""
    now = now or now_minute()
    if started_at > now + SLACK:
        raise _refuse(f"{started_at.isoformat(timespec='minutes')} has not happened yet")
    first = earliest_span(task, timer)
    if first is not None and started_at > first:
        raise _refuse(f"{task.name!r} has time from {text(first)}: it cannot start after that")
    if task.submitted_at is not None and started_at > task.submitted_at:
        raise _refuse(
            f"{task.name!r} was submitted at {text(task.submitted_at)}: it cannot start after that"
        )
