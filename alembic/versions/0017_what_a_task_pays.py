"""What a task pays: six fields on a project's rule

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-04

Up adds to ``freelance_project_rules``: ``pay_per_task`` (false on every rule that exists, so
every project keeps billing by the hour exactly as before), ``on_submit``, ``on_accept``,
``hourly_rate``, ``hourly_from`` and ``hourly_cap`` (all null). No existing row changes its
meaning and no figure moves. Down drops the six columns, and what they said with them.

The migration imports nothing from the app, and looks before it acts, so a run cut short is
finished by the next one.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "freelance_project_rules"
CHECK = "ck_freelance_project_rules_pay"
PAY_CHECK = (
    "(on_submit IS NULL OR on_submit >= 0) AND (on_accept IS NULL OR on_accept >= 0)"
    " AND (hourly_rate IS NULL OR hourly_rate > 0)"
    " AND (hourly_from IS NULL OR hourly_from >= 0)"
    " AND (hourly_cap IS NULL OR hourly_from IS NULL OR hourly_cap > hourly_from)"
    " AND (hourly_cap IS NULL OR hourly_cap > 0)"
    " AND ((hourly_from IS NULL AND hourly_cap IS NULL) OR hourly_rate IS NOT NULL)"
    " AND (pay_per_task = 1 OR (on_submit IS NULL AND on_accept IS NULL AND hourly_rate IS NULL"
    " AND hourly_from IS NULL AND hourly_cap IS NULL))"
)
NEW_COLUMNS = ("pay_per_task", "on_submit", "on_accept", "hourly_rate", "hourly_from", "hourly_cap")


def _columns(conn) -> set[str]:
    return {c["name"] for c in sa.inspect(conn).get_columns(TABLE)}


def _checks(conn) -> set[str]:
    return {c["name"] for c in sa.inspect(conn).get_check_constraints(TABLE)}


def upgrade() -> None:
    conn = op.get_bind()
    have = _columns(conn)
    todo = [n for n in NEW_COLUMNS if n not in have]
    if todo or CHECK not in _checks(conn):
        with op.batch_alter_table(TABLE) as batch_op:
            if "pay_per_task" not in have:
                batch_op.add_column(
                    sa.Column("pay_per_task", sa.Boolean(), nullable=False, server_default="0")
                )
            for name in ("on_submit", "on_accept", "hourly_rate", "hourly_from", "hourly_cap"):
                if name not in have:
                    batch_op.add_column(sa.Column(name, sa.Float(), nullable=True))
            if CHECK not in _checks(conn):
                batch_op.create_check_constraint(CHECK, PAY_CHECK)


def downgrade() -> None:
    conn = op.get_bind()
    have = _columns(conn)
    if not any(n in have for n in NEW_COLUMNS) and CHECK not in _checks(conn):
        return
    with op.batch_alter_table(TABLE) as batch_op:
        if CHECK in _checks(conn):
            batch_op.drop_constraint(CHECK, type_="check")
        for name in NEW_COLUMNS:
            if name in have:
                batch_op.drop_column(name)
