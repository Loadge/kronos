"""What the freelance activity costs, and the tax payments that were made

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-25

``freelance_expenses`` holds each cost with the day it was paid (none while it is pending), and
``freelance_tax_payments`` the 130s and the year's return once they are paid. A tax year gets
``start_date``, the day of the alta, so the RETA is only counted from there. Nothing existing is
rewritten: the new tables start empty and the date unset. Down drops all three.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("freelance_tax_years", sa.Column("start_date", sa.Date(), nullable=True))
    op.create_table(
        "freelance_expenses",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("what", sa.String(120), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=True),
        sa.Column("deductible_share", sa.Float(), nullable=False, server_default="1"),
        sa.Column("spread", sa.Boolean(), nullable=False, server_default="0"),
        sa.CheckConstraint("amount > 0", name="ck_freelance_expenses_amount"),
        sa.CheckConstraint(
            "deductible_share >= 0 AND deductible_share <= 1", name="ck_freelance_expenses_share"
        ),
        sa.CheckConstraint(
            "category IN ('reta', 'equipment', 'software', 'gestoria', 'internet', 'other')",
            name="ck_freelance_expenses_category",
        ),
    )
    op.create_index("ix_freelance_expenses_date", "freelance_expenses", ["date"])
    op.create_table(
        "freelance_tax_payments",
        sa.Column("year", sa.Integer(), nullable=False, autoincrement=False),
        sa.Column("period", sa.String(4), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("year", "period"),
        sa.CheckConstraint(
            "period IN ('Q1', 'Q2', 'Q3', 'Q4', 'year')", name="ck_freelance_tax_payments_period"
        ),
        sa.CheckConstraint(
            "period = 'year' OR amount >= 0", name="ck_freelance_tax_payments_amount"
        ),
    )


def downgrade() -> None:
    op.drop_table("freelance_tax_payments")
    op.drop_index("ix_freelance_expenses_date", table_name="freelance_expenses")
    op.drop_table("freelance_expenses")
    op.drop_column("freelance_tax_years", "start_date")
