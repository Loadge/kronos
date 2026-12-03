"""The client timer's total of a day, typed by hand

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-03

Up adds ``freelance_client_timer_days``: one row per income source and day with the minutes the
client's own timer showed. It is a figure to compare my clock with, so no existing row changes
and no total reads it. Down drops the table, and the typed totals with it.

The migration imports nothing from the app, and looks before it acts.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "freelance_client_timer_days"


def _tables(conn) -> set[str]:
    return set(sa.inspect(conn).get_table_names())


def upgrade() -> None:
    if TABLE in _tables(op.get_bind()):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["income_sources.id"],
            name="fk_freelance_client_timer_days_source_id",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("source_id", "date", name="uq_freelance_client_timer_days_source_date"),
        sa.CheckConstraint("minutes >= 0", name="ck_freelance_client_timer_days_minutes"),
    )
    op.create_index("ix_freelance_client_timer_days_source_id", TABLE, ["source_id"])


def downgrade() -> None:
    if TABLE not in _tables(op.get_bind()):
        return
    op.drop_index("ix_freelance_client_timer_days_source_id", table_name=TABLE)
    op.drop_table(TABLE)
