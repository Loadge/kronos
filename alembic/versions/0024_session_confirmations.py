"""Confirming it's you (a passkey, or the password) before a delicate change

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-06

Up: two nullable columns on ``auth_sessions`` (``confirmed_at``, ``confirmed_with``). Nothing
existing is rewritten. Down drops them, and every session has to confirm again.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.add_column(sa.Column("confirmed_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("confirmed_with", sa.String(length=40), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.drop_column("confirmed_with")
        batch_op.drop_column("confirmed_at")
