"""Passkeys, their ceremonies in progress, and the access log

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-05

Three new tables (``auth_passkeys``, ``auth_challenges``, ``auth_events``) and one new nullable
column (``auth_users.passkey_user_handle``, made with the first passkey). Nothing existing is
rewritten, so up changes no behaviour until a passkey is added or an event is logged. Down drops
them: the passkeys and the log are lost, the password and authenticator keep working.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("auth_users") as batch_op:
        batch_op.add_column(sa.Column("passkey_user_handle", sa.LargeBinary(64), nullable=True))
    op.create_table(
        "auth_passkeys",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("auth_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("credential_id", sa.LargeBinary(1024), nullable=False),
        sa.Column("credential_data", sa.LargeBinary(4096), nullable=False),
        sa.Column("sign_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("synced", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("credential_id"),
    )
    op.create_index("ix_auth_passkeys_user_id", "auth_passkeys", ["user_id"])
    op.create_table(
        "auth_challenges",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("handle_hash", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=16), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("rp_id", sa.String(length=255), nullable=False),
        sa.Column("origin", sa.String(length=255), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("handle_hash"),
    )
    op.create_table(
        "auth_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=200), nullable=True),
        sa.Column("detail", sa.String(length=200), nullable=True),
        sa.Column("session_id", sa.Integer(), nullable=True),
        sa.Column("count", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index("ix_auth_events_at", "auth_events", ["at"])


def downgrade() -> None:
    op.drop_index("ix_auth_events_at", table_name="auth_events")
    op.drop_table("auth_events")
    op.drop_table("auth_challenges")
    op.drop_index("ix_auth_passkeys_user_id", table_name="auth_passkeys")
    op.drop_table("auth_passkeys")
    with op.batch_alter_table("auth_users") as batch_op:
        batch_op.drop_column("passkey_user_handle")
