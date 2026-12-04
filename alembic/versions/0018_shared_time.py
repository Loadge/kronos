"""Shared time: one block of mine on several tasks

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-04

Up adds ``freelance_block_tasks``: the tasks a block is shared with besides its own
(``freelance_blocks.task_id``, which stays and is the block's first task). No existing row
changes its meaning and no figure moves: every block keeps the one task it had. Down drops the
table, and what it said with it (each block keeps its first task).

``freelance_timers`` needs no change of shape: it may now hold several rows, all with the same
``started_at``.

The migration imports nothing from the app, and looks before it acts, so a run cut short is
finished by the next one.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "freelance_block_tasks"
INDEX = "ix_freelance_block_tasks_task_id"


def _tables(conn) -> set[str]:
    return set(sa.inspect(conn).get_table_names())


def _indexes(conn) -> set[str]:
    return {i["name"] for i in sa.inspect(conn).get_indexes(TABLE)}


def upgrade() -> None:
    conn = op.get_bind()
    if TABLE not in _tables(conn):
        op.create_table(
            TABLE,
            sa.Column("block_id", sa.Integer(), nullable=False),
            sa.Column("task_id", sa.Integer(), nullable=False),
            sa.ForeignKeyConstraint(
                ["block_id"],
                ["freelance_blocks.id"],
                name="fk_freelance_block_tasks_block_id",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["task_id"],
                ["freelance_tasks.id"],
                name="fk_freelance_block_tasks_task_id",
                ondelete="RESTRICT",
            ),
            sa.PrimaryKeyConstraint("block_id", "task_id", name="pk_freelance_block_tasks"),
        )
    if INDEX not in _indexes(conn):
        op.create_index(INDEX, TABLE, ["task_id"])


def downgrade() -> None:
    conn = op.get_bind()
    if TABLE not in _tables(conn):
        return
    if INDEX in _indexes(conn):
        op.drop_index(INDEX, table_name=TABLE)
    op.drop_table(TABLE)
