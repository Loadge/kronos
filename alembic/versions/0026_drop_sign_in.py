"""The sign-in is withdrawn: its tables go

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-09

The sign-in of 0021 to 0024 was built and then taken out of Kronos (it was a hurdle for its one
user, on a trusted network). Up drops its seven tables, children first; nothing else refers to
them. Down puts them back empty, as 0025 left them: the sign-in's code is gone, so there is
nothing to put in them.
"""

from __future__ import annotations

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | None = None
depends_on: str | None = None

TABLES = (
    "auth_events",
    "auth_challenges",
    "auth_passkeys",
    "auth_api_tokens",
    "auth_recovery_codes",
    "auth_sessions",
    "auth_users",
)  # children first

# the schema 0025 leaves, as SQLite holds it
CREATE = (
    """CREATE TABLE auth_users (
        id INTEGER NOT NULL,
        username VARCHAR(64) NOT NULL,
        password_hash VARCHAR(255) NOT NULL,
        totp_secret VARCHAR(255) NOT NULL,
        totp_last_step INTEGER,
        failed_logins INTEGER DEFAULT '0' NOT NULL,
        locked_until DATETIME,
        created_at DATETIME NOT NULL,
        password_changed_at DATETIME NOT NULL, passkey_user_handle BLOB,
        PRIMARY KEY (id),
        UNIQUE (username)
        )""",
    """CREATE TABLE auth_sessions (
        id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        token_hash VARCHAR(64) NOT NULL,
        csrf_token VARCHAR(64) NOT NULL,
        created_at DATETIME NOT NULL,
        last_seen_at DATETIME NOT NULL,
        expires_at DATETIME NOT NULL,
        user_agent VARCHAR(200),
        ip VARCHAR(64), confirmed_at DATETIME, confirmed_with VARCHAR(40),
        PRIMARY KEY (id),
        UNIQUE (token_hash),
        FOREIGN KEY(user_id) REFERENCES auth_users (id) ON DELETE CASCADE
        )""",
    """CREATE TABLE auth_recovery_codes (
        id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        code_hash VARCHAR(64) NOT NULL,
        used_at DATETIME,
        PRIMARY KEY (id),
        FOREIGN KEY(user_id) REFERENCES auth_users (id) ON DELETE CASCADE
        )""",
    """CREATE TABLE auth_api_tokens (
        id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        name VARCHAR(80) NOT NULL,
        token_hash VARCHAR(64) NOT NULL,
        prefix VARCHAR(24) NOT NULL,
        created_at DATETIME NOT NULL,
        last_used_at DATETIME,
        scope VARCHAR(16) DEFAULT 'read_write' NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_auth_api_tokens_scope CHECK (scope IN ('read', 'read_write')),
        FOREIGN KEY(user_id) REFERENCES auth_users (id) ON DELETE CASCADE,
        UNIQUE (token_hash)
        )""",
    """CREATE TABLE auth_passkeys (
        id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        name VARCHAR(80) NOT NULL,
        credential_id BLOB NOT NULL,
        credential_data BLOB NOT NULL,
        sign_count INTEGER DEFAULT '0' NOT NULL,
        synced BOOLEAN DEFAULT '0' NOT NULL,
        created_at DATETIME NOT NULL,
        last_used_at DATETIME,
        PRIMARY KEY (id),
        UNIQUE (credential_id),
        FOREIGN KEY(user_id) REFERENCES auth_users (id) ON DELETE CASCADE
        )""",
    """CREATE TABLE auth_challenges (
        id INTEGER NOT NULL,
        handle_hash VARCHAR(64) NOT NULL,
        purpose VARCHAR(16) NOT NULL,
        state TEXT NOT NULL,
        rp_id VARCHAR(255) NOT NULL,
        origin VARCHAR(255) NOT NULL,
        user_id INTEGER,
        created_at DATETIME NOT NULL,
        expires_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        UNIQUE (handle_hash)
        )""",
    """CREATE TABLE auth_events (
        id INTEGER NOT NULL,
        at DATETIME NOT NULL,
        kind VARCHAR(32) NOT NULL,
        ok BOOLEAN DEFAULT '1' NOT NULL,
        username VARCHAR(64),
        ip VARCHAR(64),
        user_agent VARCHAR(200),
        detail VARCHAR(200),
        session_id INTEGER,
        count INTEGER DEFAULT '1' NOT NULL,
        PRIMARY KEY (id)
        )""",
    """CREATE INDEX ix_auth_api_tokens_user_id ON auth_api_tokens (user_id)""",
    """CREATE INDEX ix_auth_events_at ON auth_events (at)""",
    """CREATE INDEX ix_auth_passkeys_user_id ON auth_passkeys (user_id)""",
    """CREATE INDEX ix_auth_recovery_codes_user_id ON auth_recovery_codes (user_id)""",
    """CREATE INDEX ix_auth_sessions_user_id ON auth_sessions (user_id)""",
)


def upgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")


def downgrade() -> None:
    for statement in CREATE:
        op.execute(statement)
