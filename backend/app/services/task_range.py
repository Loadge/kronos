"""The range of a task: from ``started_at`` to its end, and the one rule that keeps time inside it.

A task begins at ``started_at``. Time written on it, by any writer, must lie at or after that. A
task that was submitted ends at ``submitted_at``: time must lie at or before it. An open task has no
end: time may be written ahead of now, as a plan (``services.plan``). Every writer of a block with a
task and of a machine span calls ``refuse_outside`` (or ``refuse_day_outside`` for hours entered
without a time) before it writes anything. A refusal is a 422 that names the task and the limit it
crosses.

A block of mine with no task is never checked: it may be dated anywhere.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from fastapi import HTTPException, status

from app.models import FreelanceBlock, FreelanceTask
from app.services import plan
from app.services.clock import local_now

# A moment may run a little ahead of the server's clock (a phone a minute fast), not more. It
# bounds the moment a task is submitted at; time written on a task may be as far ahead as it likes.
SLACK = timedelta(minutes=2)


def now_minute() -> datetime:
    """Now as Kronos stores it: local wall clock to the minute, no zone."""
    return local_now().replace(tzinfo=None, second=0, microsecond=0)


def text(moment: datetime) -> str:
    return moment.isoformat(sep=" ", timespec="minutes")


def _refuse(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


def block_span(b: FreelanceBlock) -> tuple[datetime, datetime] | None:
    """A timed block as moments; None for one entered as hours (it has only a day)."""
    return plan.block_moments(b.date, b.start_time, b.end_time)


def refuse_outside(task: FreelanceTask, start: datetime, end: datetime | None = None) -> None:
    """Refuse (422) time from ``start`` to ``end`` on ``task`` that is not inside its range."""
    if start < task.started_at:
        raise _refuse(f"{task.name!r} starts at {text(task.started_at)}: this is before it")
    if task.submitted_at is not None and (end or start) > task.submitted_at:
        raise _refuse(f"{task.name!r} was submitted at {text(task.submitted_at)}: this is after it")


def refuse_day_outside(task: FreelanceTask, day: date) -> None:
    """The same for hours entered without a time: their day must be within the days of the
    range."""
    if day < task.started_at.date():
        raise _refuse(
            f"{task.name!r} starts at {text(task.started_at)}: {day.isoformat()} is before it"
        )
    if task.submitted_at is not None and day > task.submitted_at.date():
        raise _refuse(
            f"{task.name!r} was submitted at {text(task.submitted_at)}: "
            f"{day.isoformat()} is after it"
        )


def refuse_block_outside(
    task: FreelanceTask, day: date, start: str | None, end: str | None
) -> None:
    """A block of ``day`` (timed when it has ``start`` and ``end``) on ``task``."""
    if start and end:
        base = datetime.combine(day, time(0, 0))
        lo = base + timedelta(hours=int(start[:2]), minutes=int(start[3:]))
        hi = base + timedelta(hours=int(end[:2]), minutes=int(end[3:]))
        refuse_outside(task, lo, hi)
    else:
        refuse_day_outside(task, day)


def refuse_block_tasks(
    tasks: list[FreelanceTask], day: date, start: str | None, end: str | None
) -> None:
    """One block on every one of ``tasks``: it must fit each of them."""
    for task in tasks:
        refuse_block_outside(task, day, start, end)


def earliest_span(task: FreelanceTask) -> datetime | None:
    """The earliest moment written on the task: the start of a timed block, of a machine span, or
    00:00 of the day of a block entered as hours. None when it has nothing."""
    moments: list[datetime] = []
    for b in task.all_blocks:
        span = block_span(b)
        moments.append(span[0] if span else datetime.combine(b.date, time(0, 0)))
    moments += [m.started_at for m in task.machine_spans]
    return min(moments) if moments else None


def last_span_end(task: FreelanceTask) -> datetime | None:
    """Where the last of the task's spans ends (an hours-only block counts at 00:00 of its day)."""
    moments: list[datetime] = []
    for b in task.all_blocks:
        span = block_span(b)
        moments.append(span[1] if span else datetime.combine(b.date, time(0, 0)))
    moments += [m.ended_at for m in task.machine_spans if m.ended_at is not None]
    return max(moments) if moments else None


def refuse_start(task: FreelanceTask, started_at: datetime, now: datetime | None = None) -> None:
    """Moving the start of ``task`` to ``started_at``: not into the future, not after what is
    already written on the task, not after its end."""
    now = now or now_minute()
    if started_at > now + SLACK:
        raise _refuse(f"{started_at.isoformat(timespec='minutes')} has not happened yet")
    first = earliest_span(task)
    if first is not None and started_at > first:
        raise _refuse(f"{task.name!r} has time from {text(first)}: it cannot start after that")
    if task.submitted_at is not None and started_at > task.submitted_at:
        raise _refuse(
            f"{task.name!r} was submitted at {text(task.submitted_at)}: it cannot start after that"
        )
