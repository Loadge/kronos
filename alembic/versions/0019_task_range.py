"""A task gets a range: when it started and the moment it was submitted

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-04

Up adds two columns to ``freelance_tasks``:

* ``started_at`` (not null): when the task began, local wall clock to the minute. An existing task
  takes the earliest of: the start of a timed block of mine on it (as first task or shared), the
  start of one of its machine spans, the start of my running time on it, and 00:00 of the day of
  its blocks entered as hours (they have no time). So the start of the range never lies after
  anything already written on the task. A task with none of these takes 00:00 of the day the
  migration runs.
* ``submitted_at`` (null): the moment it was submitted. ``submitted_on`` stays and always equals
  its date, so every reader of the day keeps working. An existing submitted task takes its
  ``submitted_on`` at 23:59, the last minute of that day.

No existing figure moves. The column is added with a placeholder default (SQLite adds a not null
column only with one) and every row is then given its real value; nothing but the migration ever
sees the placeholder. Down drops the two columns, and what they said with them.

The migration imports nothing from the app, and looks before it acts, so a run cut short is
finished by the next one: a row still holding the placeholder is the only one it fills.
"""

from __future__ import annotations

from datetime import date, datetime, time

import sqlalchemy as sa

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "freelance_tasks"
PLACEHOLDER = "1970-01-01 00:00:00"
PLACEHOLDER_AT = datetime(1970, 1, 1)

_tasks = sa.table(
    TABLE,
    sa.column("id", sa.Integer),
    sa.column("started_at", sa.DateTime),
    sa.column("submitted_on", sa.Date),
    sa.column("submitted_at", sa.DateTime),
)
_blocks = sa.table(
    "freelance_blocks",
    sa.column("id", sa.Integer),
    sa.column("date", sa.Date),
    sa.column("start_time", sa.String),
    sa.column("task_id", sa.Integer),
)
_links = sa.table(
    "freelance_block_tasks", sa.column("block_id", sa.Integer), sa.column("task_id", sa.Integer)
)
_spans = sa.table(
    "freelance_machine_spans",
    sa.column("task_id", sa.Integer),
    sa.column("started_at", sa.DateTime),
)
_timers = sa.table(
    "freelance_timers", sa.column("task_id", sa.Integer), sa.column("started_at", sa.DateTime)
)


def _columns(conn) -> set[str]:
    return {c["name"] for c in sa.inspect(conn).get_columns(TABLE)}


def _tables(conn) -> set[str]:
    return set(sa.inspect(conn).get_table_names())


def _earliest(conn) -> dict[int, datetime]:
    """The earliest moment written on each task: a timed block's start, a machine span's start,
    my running time's start, or 00:00 of an hours-only block's day."""
    found: dict[int, datetime] = {}

    def note(task_id: int, moment: datetime) -> None:
        if task_id not in found or moment < found[task_id]:
            found[task_id] = moment

    tables = _tables(conn)
    rows = list(conn.execute(sa.select(_blocks.c.id, _blocks.c.date, _blocks.c.start_time)))
    task_of: dict[int, list[int]] = {}
    for block_id, task_id in conn.execute(sa.select(_blocks.c.id, _blocks.c.task_id)):
        if task_id is not None:
            task_of.setdefault(block_id, []).append(task_id)
    if "freelance_block_tasks" in tables:
        for block_id, task_id in conn.execute(sa.select(_links.c.block_id, _links.c.task_id)):
            task_of.setdefault(block_id, []).append(task_id)
    for block_id, day, start in rows:
        if isinstance(day, str):
            day = date.fromisoformat(day)
        moment = datetime.combine(day, time(int(start[:2]), int(start[3:5]))) if start else None
        for task_id in task_of.get(block_id, []):
            note(task_id, moment or datetime.combine(day, time(0, 0)))
    if "freelance_machine_spans" in tables:
        for task_id, started in conn.execute(sa.select(_spans.c.task_id, _spans.c.started_at)):
            note(task_id, started)
    if "freelance_timers" in tables:
        for task_id, started in conn.execute(sa.select(_timers.c.task_id, _timers.c.started_at)):
            note(task_id, started)
    return found


def upgrade() -> None:
    conn = op.get_bind()
    have = _columns(conn)
    if "started_at" not in have:
        op.add_column(
            TABLE,
            sa.Column("started_at", sa.DateTime(), nullable=False, server_default=PLACEHOLDER),
        )
    if "submitted_at" not in have:
        op.add_column(TABLE, sa.Column("submitted_at", sa.DateTime(), nullable=True))

    earliest = _earliest(conn)
    today = datetime.combine(date.today(), time(0, 0))
    for task_id, started, on in list(
        conn.execute(sa.select(_tasks.c.id, _tasks.c.started_at, _tasks.c.submitted_on))
    ):
        if started != PLACEHOLDER_AT:
            continue
        # A task with no time written on it starts today, unless it was submitted before today:
        # then it starts at 00:00 of that day, or its range would end before it begins.
        fallback = today
        if on is not None:
            if isinstance(on, str):
                on = date.fromisoformat(on)
            fallback = min(today, datetime.combine(on, time(0, 0)))
        conn.execute(
            sa.update(_tasks)
            .where(_tasks.c.id == task_id)
            .values(started_at=earliest.get(task_id, fallback))
        )
    for task_id, on in list(
        conn.execute(
            sa.select(_tasks.c.id, _tasks.c.submitted_on).where(
                _tasks.c.submitted_on.is_not(None), _tasks.c.submitted_at.is_(None)
            )
        )
    ):
        if isinstance(on, str):
            on = date.fromisoformat(on)
        conn.execute(
            sa.update(_tasks)
            .where(_tasks.c.id == task_id)
            .values(submitted_at=datetime.combine(on, time(23, 59)))
        )


def downgrade() -> None:
    conn = op.get_bind()
    have = _columns(conn)
    for name in ("submitted_at", "started_at"):
        if name in have:
            op.drop_column(TABLE, name)
