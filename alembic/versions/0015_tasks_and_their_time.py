"""Tasks and their time: projects with dated rules, tasks, my running time and machine spans

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-03

Up only adds, and writes no figure of an existing row:

1. ``freelance_projects`` (a piece of work under an income source) and ``freelance_project_rules``
   (how the time of its tasks counts, from a date on).
2. ``freelance_tasks`` (a task of a project, with the day it was submitted and its verdict).
3. ``freelance_blocks.task_id``, null on every block that exists: a block without a task is what
   every block was until now.
4. ``freelance_timers`` (my time that is running: at most one row) and
   ``freelance_machine_spans`` (the time a machine works on a task).

Down drops the four tables and the column. The hours of a block stay; what it was for is lost,
and so are the machine spans and a running timer.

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
            sa.Column("archived", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            sa.ForeignKeyConstraint(
                ["source_id"],
                ["income_sources.id"],
                name="fk_freelance_projects_source_id",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint("source_id", "name", name="uq_freelance_projects_name"),
        )
        op.create_index("ix_freelance_projects_source_id", "freelance_projects", ["source_id"])
    if "freelance_project_rules" not in tables:
        op.create_table(
            "freelance_project_rules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
            sa.Column("project_id", sa.Integer(), nullable=False),
            sa.Column("valid_from", sa.Date(), nullable=False),
            sa.Column("counts_machine", sa.Boolean(), nullable=False, server_default="0"),
            sa.Column("min_hours", sa.Float(), nullable=True),
            sa.Column("target_hours", sa.Float(), nullable=True),
            sa.ForeignKeyConstraint(
                ["project_id"],
                ["freelance_projects.id"],
                name="fk_freelance_project_rules_project_id",
                ondelete="CASCADE",
            ),
            sa.UniqueConstraint("project_id", "valid_from", name="uq_freelance_project_rules_from"),
            sa.CheckConstraint(
                "(min_hours IS NULL OR min_hours > 0)"
                " AND (target_hours IS NULL OR target_hours > 0)"
                " AND (min_hours IS NULL OR target_hours IS NULL OR min_hours <= target_hours)",
                name="ck_freelance_project_rules_hours",
            ),
        )
        op.create_index(
            "ix_freelance_project_rules_project_id", "freelance_project_rules", ["project_id"]
        )
    if "freelance_tasks" not in tables:
        op.create_table(
            "freelance_tasks",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
            sa.Column("project_id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("submitted_on", sa.Date(), nullable=True),
            sa.Column("verdict", sa.String(length=10), nullable=True),
            sa.Column("verdict_on", sa.Date(), nullable=True),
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
                "(verdict IS NULL) = (verdict_on IS NULL)", name="ck_freelance_tasks_verdict_on"
            ),
        )
        op.create_index("ix_freelance_tasks_project_id", "freelance_tasks", ["project_id"])

    if "task_id" not in _columns(conn, "freelance_blocks"):
        with op.batch_alter_table("freelance_blocks") as batch_op:
            batch_op.add_column(sa.Column("task_id", sa.Integer(), nullable=True))
            batch_op.create_foreign_key(
                "fk_freelance_blocks_task_id",
                "freelance_tasks",
                ["task_id"],
                ["id"],
                ondelete="RESTRICT",
            )
            batch_op.create_index("ix_freelance_blocks_task_id", ["task_id"])

    if "freelance_timers" not in tables:
        op.create_table(
            "freelance_timers",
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
        op.create_index("ix_freelance_timers_task_id", "freelance_timers", ["task_id"])
    if "freelance_machine_spans" not in tables:
        op.create_table(
            "freelance_machine_spans",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
            sa.Column("task_id", sa.Integer(), nullable=False),
            sa.Column("started_at", sa.DateTime(), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(), nullable=True),
            sa.Column("noticed_at", sa.DateTime(), nullable=True),
            sa.Column("ended_at", sa.DateTime(), nullable=True),
            sa.Column("end_source", sa.String(length=8), nullable=True),
            sa.Column("label", sa.String(length=40), nullable=True),
            sa.ForeignKeyConstraint(
                ["task_id"],
                ["freelance_tasks.id"],
                name="fk_freelance_machine_spans_task_id",
                ondelete="RESTRICT",
            ),
            sa.CheckConstraint(
                "end_source IS NULL OR end_source IN ('file', 'seen', 'typed')",
                name="ck_freelance_machine_spans_end_source",
            ),
            sa.CheckConstraint(
                "(ended_at IS NULL) = (end_source IS NULL)",
                name="ck_freelance_machine_spans_ended",
            ),
            sa.CheckConstraint(
                "ended_at IS NULL OR ended_at >= started_at",
                name="ck_freelance_machine_spans_order",
            ),
        )
        op.create_index(
            "ix_freelance_machine_spans_task_id", "freelance_machine_spans", ["task_id"]
        )


def downgrade() -> None:
    conn = op.get_bind()
    tables = _tables(conn)
    if "freelance_machine_spans" in tables:
        op.drop_index("ix_freelance_machine_spans_task_id", table_name="freelance_machine_spans")
        op.drop_table("freelance_machine_spans")
    if "freelance_timers" in tables:
        op.drop_index("ix_freelance_timers_task_id", table_name="freelance_timers")
        op.drop_table("freelance_timers")
    if "task_id" in _columns(conn, "freelance_blocks"):
        with op.batch_alter_table("freelance_blocks") as batch_op:
            batch_op.drop_index("ix_freelance_blocks_task_id")
            batch_op.drop_constraint("fk_freelance_blocks_task_id", type_="foreignkey")
            batch_op.drop_column("task_id")
    if "freelance_tasks" in tables:
        op.drop_index("ix_freelance_tasks_project_id", table_name="freelance_tasks")
        op.drop_table("freelance_tasks")
    if "freelance_project_rules" in tables:
        op.drop_index("ix_freelance_project_rules_project_id", table_name="freelance_project_rules")
        op.drop_table("freelance_project_rules")
    if "freelance_projects" in tables:
        op.drop_index("ix_freelance_projects_source_id", table_name="freelance_projects")
        op.drop_table("freelance_projects")
