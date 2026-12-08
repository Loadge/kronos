"""The authenticator secret sealed outside the database's reach, and a scope per CLI token

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-04

Up:

1. ``auth_users.totp_secret`` grows from 64 to 255 characters, to hold the sealed form
   (``v1:<key id>:<nonce>:<ciphertext>``). The sealing itself is done by the app at its next
   start with the sign-in on, because it needs the key, which is not the database's business.
2. ``auth_api_tokens.scope``: ``read`` or ``read_write``. The tokens made before it existed could
   write, so they get ``read_write``: nothing that worked stops working.

Down drops the scope (every token can write again, as in 0021) and gives the secret back in clear,
as 0021 stored it. That needs the key (``KRONOS_SECRET_KEY`` or the key file, as the app finds it);
without it down stops before changing anything, rather than leave a secret nobody can read.

The migration imports nothing from the app, so it keeps working when the app's code has moved on.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | None = None
depends_on: str | None = None

_users = sa.table("auth_users", sa.column("id", sa.Integer), sa.column("totp_secret", sa.String))


def upgrade() -> None:
    with op.batch_alter_table("auth_users") as batch_op:
        batch_op.alter_column(
            "totp_secret", existing_type=sa.String(length=64), type_=sa.String(length=255)
        )
    with op.batch_alter_table("auth_api_tokens") as batch_op:
        batch_op.add_column(
            sa.Column("scope", sa.String(length=16), nullable=False, server_default="read_write")
        )
        batch_op.create_check_constraint(
            "ck_auth_api_tokens_scope", "scope IN ('read', 'read_write')"
        )


def _key() -> bytes | None:
    """The app's key, found the way the app finds it (env, then the key file)."""
    text = os.getenv("KRONOS_SECRET_KEY", "").strip()
    if not text:
        path = os.getenv("KRONOS_SECRET_KEY_FILE", "").strip()
        file = Path(path) if path else Path(__file__).resolve().parents[2] / "keys" / "kronos.key"
        try:
            text = file.read_text(encoding="ascii").strip()
        except OSError:
            return None
    for decode in (bytes.fromhex, lambda t: base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))):
        try:
            raw = decode(text)
        except (ValueError, binascii.Error):
            continue
        if len(raw) == 32:
            return raw
    return None


def _unseal(value: str, key: bytes) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    _, kid, nonce, ciphertext = value.split(":")
    if hashlib.sha256(b"kronos-key-id\0" + key).hexdigest()[:8] != kid:
        raise RuntimeError(f"the key found is not the one the secret was sealed with (id {kid})")
    pad = lambda t: base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))  # noqa: E731
    return AESGCM(key).decrypt(pad(nonce), pad(ciphertext), b"kronos/totp-secret/v1").decode()


def downgrade() -> None:
    conn = op.get_bind()
    sealed = [
        (uid, value)
        for uid, value in conn.execute(sa.select(_users.c.id, _users.c.totp_secret))
        if value.startswith("v1:")
    ]
    if sealed:
        key = _key()
        if key is None:
            raise RuntimeError(
                "0022 down needs the key that sealed the authenticator secret "
                "(KRONOS_SECRET_KEY or the key file); nothing was changed."
            )
        for uid, value in sealed:
            conn.execute(
                _users.update().where(_users.c.id == uid).values(totp_secret=_unseal(value, key))
            )
    with op.batch_alter_table("auth_api_tokens") as batch_op:
        batch_op.drop_constraint("ck_auth_api_tokens_scope", type_="check")
        batch_op.drop_column("scope")
    with op.batch_alter_table("auth_users") as batch_op:
        batch_op.alter_column(
            "totp_secret", existing_type=sa.String(length=255), type_=sa.String(length=64)
        )
