"""Projects and tasks under an income source, and blocks that are a fixed amount of money

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-02

Up only adds:

1. ``freelance_projects``: a piece of work of an income source, paid by the hour (with its rate)
   or by blocks (with none), with the hours it is expected to take.
2. ``freelance_project_shortcuts``: the amounts a project offers as buttons for money blocks.
3. ``freelance_tasks``: the tasks of a project; open until closed, and a closed one may carry a
   verdict.
4. On ``freelance_blocks``: ``project_id``, ``task_id`` (both null, both RESTRICT), ``kind`` (every
   block that exists becomes 'time'), ``fixed_amount`` and ``label``; and a CHECK that a time
   block has minutes and no fixed amount and a money block has none and an amount.
5. On ``freelance_payouts``: ``arrived_on``, the day the money arrived as it was typed. It stays
   NULL for every payout that exists.

Nothing that exists is rewritten: no other column of any row of ``freelance_blocks`` or
``freelance_payouts`` changes, so no figure can move. SQLite needs a batch for the foreign keys
and the checks, which copies the rows.

Down drops what was added. What going down cannot put back: money blocks cannot exist before
0015, so they are deleted; a time block loses its project and task (the blocks stay, the link to
the project goes with the project); and the payouts lose ``arrived_on``.

The migration imports nothing from the app, so it keeps working when the app's code has moved on.
Every step looks before it acts, so a run cut short is finished by the next one.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | None = None
depends_on: str | None = None


def _columns(conn, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(conn).get_columns(table)}


def _tables(conn) -> set[str]:
    return set(sa.inspect(conn).get_table_names())


def upgrade() -> None:
    conn = op.get_bind()
    tables = _tables(conn)
    if "freelance_projects" not in tables:
        op.create_table(
            "freelance_projects",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
            sa.Column("source_id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("pay_mode", sa.String(length=8), nullable=False),
            sa.Column("hourly_rate", sa.Float(), nullable=True),
            sa.Column("min_hours", sa.Float(), nullable=True),
            sa.Column("target_hours", sa.Float(), nullable=True),
            sa.Column("archived", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            sa.ForeignKeyConstraint(
                ["source_id"],
                ["income_sources.id"],
                name="fk_freelance_projects_source_id",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint("source_id", "name", name="uq_freelance_projects_name"),
            sa.CheckConstraint(
                "pay_mode IN ('hourly', 'blocks')", name="ck_freelance_projects_pay_mode"
            ),
            sa.CheckConstraint(
                "(pay_mode = 'hourly' AND hourly_rate IS NOT NULL AND hourly_rate > 0)"
                " OR (pay_mode = 'blocks' AND hourly_rate IS NULL)",
                name="ck_freelance_projects_rate",
            ),
            sa.CheckConstraint(
                "(min_hours IS NULL OR min_hours > 0)"
                " AND (target_hours IS NULL OR target_hours > 0)"
                " AND (min_hours IS NULL OR target_hours IS NULL OR min_hours <= target_hours)",
                name="ck_freelance_projects_hours",
            ),
        )
        op.create_index("ix_freelance_projects_source_id", "freelance_projects", ["source_id"])
    if "freelance_project_shortcuts" not in tables:
        op.create_table(
            "freelance_project_shortcuts",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
            sa.Column("project_id", sa.Integer(), nullable=False),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("label", sa.String(length=40), nullable=False),
            sa.Column("amount", sa.Float(), nullable=False),
            sa.ForeignKeyConstraint(
                ["project_id"],
                ["freelance_projects.id"],
                name="fk_freelance_project_shortcuts_project_id",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint(
                "project_id", "position", name="uq_freelance_project_shortcuts_position"
            ),
            sa.CheckConstraint("amount > 0", name="ck_freelance_project_shortcuts_amount"),
        )
        op.create_index(
            "ix_freelance_project_shortcuts_project_id",
            "freelance_project_shortcuts",
            ["project_id"],
        )
    if "freelance_tasks" not in tables:
        op.create_table(
            "freelance_tasks",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
            sa.Column("project_id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("closed_on", sa.Date(), nullable=True),
            sa.Column("verdict", sa.String(length=10), nullable=True),
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            sa.ForeignKeyConstraint(
                ["project_id"],
                ["freelance_projects.id"],
                name="fk_freelance_tasks_project_id",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint("project_id", "name", name="uq_freelance_tasks_name"),
            sa.CheckConstraint(
                "verdict IS NULL OR verdict IN ('accepted', 'rejected', 'given_up')",
                name="ck_freelance_tasks_verdict",
            ),
            sa.CheckConstraint(
                "verdict IS NULL OR closed_on IS NOT NULL",
                name="ck_freelance_tasks_verdict_closed",
            ),
        )
        op.create_index("ix_freelance_tasks_project_id", "freelance_tasks", ["project_id"])

    if "kind" not in _columns(conn, "freelance_blocks"):
        with op.batch_alter_table("freelance_blocks") as batch_op:
            batch_op.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
            batch_op.add_column(sa.Column("task_id", sa.Integer(), nullable=True))
            batch_op.add_column(
                sa.Column("kind", sa.String(length=5), nullable=False, server_default="time")
            )
            batch_op.add_column(sa.Column("fixed_amount", sa.Float(), nullable=True))
            batch_op.add_column(sa.Column("label", sa.String(length=40), nullable=True))
            batch_op.create_foreign_key(
                "fk_freelance_blocks_project_id",
                "freelance_projects",
                ["project_id"],
                ["id"],
                ondelete="RESTRICT",
            )
            batch_op.create_foreign_key(
                "fk_freelance_blocks_task_id",
                "freelance_tasks",
                ["task_id"],
                ["id"],
                ondelete="RESTRICT",
            )
            batch_op.create_index("ix_freelance_blocks_project_id", ["project_id"])
            batch_op.create_index("ix_freelance_blocks_task_id", ["task_id"])
            batch_op.create_check_constraint(
                "ck_freelance_blocks_kind", "kind IN ('time', 'money')"
            )
            batch_op.create_check_constraint(
                "ck_freelance_blocks_kind_shape",
                "(kind = 'time' AND minutes > 0 AND fixed_amount IS NULL)"
                " OR (kind = 'money' AND minutes = 0"
                " AND fixed_amount IS NOT NULL AND fixed_amount > 0)",
            )
    if "arrived_on" not in _columns(conn, "freelance_payouts"):
        with op.batch_alter_table("freelance_payouts") as batch_op:
            batch_op.add_column(sa.Column("arrived_on", sa.Date(), nullable=True))


def downgrade() -> None:
    conn = op.get_bind()
    if "arrived_on" in _columns(conn, "freelance_payouts"):
        with op.batch_alter_table("freelance_payouts") as batch_op:
            batch_op.drop_column("arrived_on")
    if "kind" in _columns(conn, "freelance_blocks"):
        # Money blocks cannot exist before 0015: they go. A time block stays, without its link.
        conn.execute(sa.text("DELETE FROM freelance_blocks WHERE kind = 'money'"))
        with op.batch_alter_table("freelance_blocks") as batch_op:
            batch_op.drop_constraint("ck_freelance_blocks_kind_shape", type_="check")
            batch_op.drop_constraint("ck_freelance_blocks_kind", type_="check")
            batch_op.drop_index("ix_freelance_blocks_task_id")
            batch_op.drop_index("ix_freelance_blocks_project_id")
            batch_op.drop_constraint("fk_freelance_blocks_task_id", type_="foreignkey")
            batch_op.drop_constraint("fk_freelance_blocks_project_id", type_="foreignkey")
            batch_op.drop_column("label")
            batch_op.drop_column("fixed_amount")
            batch_op.drop_column("kind")
            batch_op.drop_column("task_id")
            batch_op.drop_column("project_id")
    tables = _tables(conn)
    if "freelance_tasks" in tables:
        op.drop_index("ix_freelance_tasks_project_id", table_name="freelance_tasks")
        op.drop_table("freelance_tasks")
    if "freelance_project_shortcuts" in tables:
        op.drop_index(
            "ix_freelance_project_shortcuts_project_id", table_name="freelance_project_shortcuts"
        )
        op.drop_table("freelance_project_shortcuts")
    if "freelance_projects" in tables:
        op.drop_index("ix_freelance_projects_source_id", table_name="freelance_projects")
        op.drop_table("freelance_projects")
