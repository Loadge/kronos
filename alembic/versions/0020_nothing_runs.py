"""Nothing runs: no running time, no running machine

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-07

Time on a task is written by hand as closed blocks and spans, so nothing may be left running. Up
closes what is running at the moment the migration runs (``now``: the wall clock of ``TZ`` to the
minute, as the app reads it; ``KRONOS_NOW`` pins it), case by case:

* **Nothing running** (no timer rows, no machine span without an end): nothing changes but the
  table that held the timers, which goes.
* **A machine span running** (``ended_at`` null): it ends at ``now`` and its ``end_source`` becomes
  'typed', the value of an end typed by hand. One that began after ``now`` (a clock that was ahead)
  ends where it began, a span of no length. A span that ran for days ends at ``now`` all the same.
  A span that already ended is not touched, whatever its ``end_source``.
* **My running time on one task** (a row of ``freelance_timers``): it becomes blocks from its
  ``started_at`` to ``now``, on that task, at its source's rate and currency, one block per
  calendar day, as stopping it used to do: a block ends at 23:59 at the latest, so the minute of
  each midnight is lost. A timer that started at or after ``now`` makes no block.
* **My running time on several tasks** (rows that share a ``started_at``): the same blocks, each on
  the task of the lowest timer id and shared (``freelance_block_tasks``) with the others.
* **Running time over a block written by hand**: the existing blocks win. A timed block of mine
  already on a day (any source, any task) is cut out of the new blocks, which keep only the
  stretches it leaves free; touching it is not overlapping it. A block entered as hours has no
  times and crosses nothing. A stretch fully covered makes no block.
* **Both a timer and a running machine span**: each follows its own case above.
* The exchange rate of a block in a currency other than EUR is not asked for (the migration has no
  network): the new block takes the rate of another block of the same source on the same day when
  there is one, else it has none and the summaries count it as missing, as for any block with
  no rate.

Then ``freelance_timers`` is dropped. Down makes the table again, empty: what was running is gone,
and the blocks and closed spans it became stay as they are. ``last_seen_at``, ``noticed_at`` and
the 'file' and 'seen' end sources stay in ``freelance_machine_spans``; dropping them costs more
than it gives and nothing reads them.

The migration imports nothing from the app. It looks before it acts and writes each timer's
blocks and deletes the timer in one step, so a run cut short is finished by the next one without
doubling a block.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import sqlalchemy as sa

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | None = None
depends_on: str | None = None

TIMERS = "freelance_timers"
SPANS = "freelance_machine_spans"
LAST_MINUTE = 23 * 60 + 59

_timers = sa.table(
    TIMERS,
    sa.column("id", sa.Integer),
    sa.column("task_id", sa.Integer),
    sa.column("started_at", sa.DateTime),
)
_spans = sa.table(
    SPANS,
    sa.column("id", sa.Integer),
    sa.column("started_at", sa.DateTime),
    sa.column("ended_at", sa.DateTime),
    sa.column("end_source", sa.String),
)
_blocks = sa.table(
    "freelance_blocks",
    sa.column("id", sa.Integer),
    sa.column("date", sa.Date),
    sa.column("source_id", sa.Integer),
    sa.column("minutes", sa.Integer),
    sa.column("start_time", sa.String),
    sa.column("end_time", sa.String),
    sa.column("notes", sa.Text),
    sa.column("rate", sa.Float),
    sa.column("currency", sa.String),
    sa.column("fx_rate", sa.Float),
    sa.column("task_id", sa.Integer),
)
_links = sa.table(
    "freelance_block_tasks", sa.column("block_id", sa.Integer), sa.column("task_id", sa.Integer)
)
_tasks = sa.table(
    "freelance_tasks", sa.column("id", sa.Integer), sa.column("project_id", sa.Integer)
)
_projects = sa.table(
    "freelance_projects", sa.column("id", sa.Integer), sa.column("source_id", sa.Integer)
)
_sources = sa.table(
    "income_sources",
    sa.column("id", sa.Integer),
    sa.column("hourly_rate", sa.Float),
    sa.column("currency", sa.String),
)


def _now() -> datetime:
    """The moment the migration runs, as the app reads its clock: the wall clock of ``TZ``
    (Europe/Madrid by default) to the minute, no zone. ``KRONOS_NOW`` pins it, as it pins the
    app's."""
    zone = ZoneInfo(os.getenv("TZ", "Europe/Madrid"))
    pinned = os.getenv("KRONOS_NOW", "")
    moment = datetime.fromisoformat(pinned).astimezone(zone) if pinned else datetime.now(zone)
    return moment.replace(tzinfo=None, second=0, microsecond=0)


def _tables(conn) -> set[str]:
    return set(sa.inspect(conn).get_table_names())


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _minute(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


def _split_at_midnight(start: datetime, end: datetime) -> list[tuple[date, str, str]]:
    """One piece per calendar day, (day, "HH:MM", "HH:MM"); a piece that reaches midnight ends at
    23:59 and the minute of midnight is lost; a piece of no minutes is left out."""
    start, end = start.replace(second=0, microsecond=0), end.replace(second=0, microsecond=0)
    pieces: list[tuple[date, str, str]] = []
    day = start.date()
    while day <= end.date() and end > start:
        midnight = datetime.combine(day, time(0, 0))
        first = int((max(start, midnight) - midnight).total_seconds() // 60)
        if end >= midnight + timedelta(days=1):
            last = LAST_MINUTE
        else:
            last = int((end - midnight).total_seconds() // 60)
        if last > first:
            pieces.append((day, _hhmm(first), _hhmm(last)))
        day += timedelta(days=1)
    return pieces


def _free_gaps(start: str, end: str, taken: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The stretches of start-end that no interval of ``taken`` covers: what is there wins."""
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


def _close_running_spans(conn, now: datetime) -> None:
    for span_id, started in list(
        conn.execute(sa.select(_spans.c.id, _spans.c.started_at).where(_spans.c.ended_at.is_(None)))
    ):
        conn.execute(
            sa.update(_spans)
            .where(_spans.c.id == span_id)
            .values(ended_at=max(now, started), end_source="typed")
        )


def _timed_blocks_of(conn, day: date) -> list[tuple[str, str]]:
    return [
        (start, end)
        for start, end in conn.execute(
            sa.select(_blocks.c.start_time, _blocks.c.end_time).where(_blocks.c.date == day)
        )
        if start and end
    ]


def _fx_of(conn, source_id: int, day: date) -> float | None:
    return conn.execute(
        sa.select(_blocks.c.fx_rate)
        .where(
            _blocks.c.source_id == source_id,
            _blocks.c.date == day,
            _blocks.c.fx_rate.is_not(None),
        )
        .order_by(_blocks.c.id)
        .limit(1)
    ).scalar()


def _timers_to_blocks(conn, now: datetime) -> None:
    rows = list(
        conn.execute(
            sa.select(_timers.c.id, _timers.c.task_id, _timers.c.started_at).order_by(_timers.c.id)
        )
    )
    groups: dict[datetime, list[tuple[int, int]]] = {}
    for timer_id, task_id, started in rows:
        groups.setdefault(started, []).append((timer_id, task_id))
    for started, members in groups.items():
        first_task = members[0][1]
        source = conn.execute(
            sa.select(_sources.c.id, _sources.c.hourly_rate, _sources.c.currency)
            .select_from(
                _tasks.join(_projects, _tasks.c.project_id == _projects.c.id).join(
                    _sources, _projects.c.source_id == _sources.c.id
                )
            )
            .where(_tasks.c.id == first_task)
        ).first()
        if source is not None and started < now:
            source_id, rate, currency = source
            for day, start, end in _split_at_midnight(started, now):
                for lo, hi in _free_gaps(start, end, _timed_blocks_of(conn, day)):
                    result = conn.execute(
                        sa.insert(_blocks).values(
                            date=day,
                            source_id=source_id,
                            minutes=_minute(hi) - _minute(lo),
                            start_time=lo,
                            end_time=hi,
                            rate=rate,
                            currency=currency,
                            fx_rate=None if currency == "EUR" else _fx_of(conn, source_id, day),
                            task_id=first_task,
                        )
                    )
                    block_id = result.lastrowid  # the table above declares no primary key
                    for _, other in members[1:]:
                        conn.execute(sa.insert(_links).values(block_id=block_id, task_id=other))
        conn.execute(sa.delete(_timers).where(_timers.c.id.in_([m[0] for m in members])))


def upgrade() -> None:
    conn = op.get_bind()
    tables = _tables(conn)
    now = _now()
    if SPANS in tables:
        _close_running_spans(conn, now)
    if TIMERS in tables:
        _timers_to_blocks(conn, now)
        if "ix_freelance_timers_task_id" in {
            i["name"] for i in sa.inspect(conn).get_indexes(TIMERS)
        }:
            op.drop_index("ix_freelance_timers_task_id", table_name=TIMERS)
        op.drop_table(TIMERS)


def downgrade() -> None:
    conn = op.get_bind()
    if TIMERS in _tables(conn):
        return
    op.create_table(
        TIMERS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["freelance_tasks.id"],
            name="fk_freelance_timers_task_id",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_freelance_timers_task_id", TIMERS, ["task_id"])
