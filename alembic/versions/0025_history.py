"""The history of changes: the change sets and their rows (what an undo reads)

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-06

Up: two new tables, ``change_sets`` and ``change_rows``. Nothing existing is rewritten; the
history starts empty, with the first change after the upgrade. Down drops them, and the history
is lost.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "change_sets",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("method", sa.String(length=8), nullable=True),
        sa.Column("path", sa.String(length=200), nullable=True),
        sa.Column("who", sa.String(length=64), nullable=True),
        sa.Column("via", sa.String(length=120), nullable=True),
        sa.Column("rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("undoes_id", sa.Integer(), nullable=True),
        sa.Column("undone_by_id", sa.Integer(), nullable=True),
        sa.Column("undoable", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("note", sa.String(length=200), nullable=True),
    )
    op.create_index("ix_change_sets_at", "change_sets", ["at"])
    op.create_table(
        "change_rows",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column(
            "set_id",
            sa.Integer(),
            sa.ForeignKey("change_sets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("table_name", sa.String(length=64), nullable=False),
        sa.Column("pk", sa.String(length=200), nullable=False),
        sa.Column("before", sa.Text(), nullable=True),
        sa.Column("after", sa.Text(), nullable=True),
    )
    op.create_index("ix_change_rows_set_id", "change_rows", ["set_id"])
    op.create_index("ix_change_rows_table_pk", "change_rows", ["table_name", "pk"])


def downgrade() -> None:
    op.drop_index("ix_change_rows_table_pk", table_name="change_rows")
    op.drop_index("ix_change_rows_set_id", table_name="change_rows")
    op.drop_table("change_rows")
    op.drop_index("ix_change_sets_at", table_name="change_sets")
    op.drop_table("change_sets")
