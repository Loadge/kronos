"""Encryption of the one secret the server has to read back: the authenticator's.

Passwords, recovery codes, session cookies and CLI tokens are only ever *recognised*, so the
database keeps their hashes. The authenticator secret is different: the server computes the
expected 6-digit code from it, so it must be recoverable. It is stored sealed with AES-256-GCM
(``cryptography``'s AESGCM: authenticated, so an altered value is refused, never misread) under a
key that is **not in the database**:

* ``KRONOS_SECRET_KEY`` — the key itself (a Docker secret, the host's environment), or else
* the key file at ``KRONOS_SECRET_KEY_FILE`` (default ``<repo>/keys/kronos.key``: in the container
  ``/app/keys``, its own volume). Made on the first enrollment when there is none, mode 0600.

A key is 32 random bytes written as URL-safe base64 (44 characters) or hex (64).

A sealed value reads ``v1:<key id>:<nonce>:<ciphertext>``. The key id is the first 8 hex digits of
a hash of the key (it reveals nothing of it), so a missing or a wrong key is *said* ("the key is
not the one this secret was sealed with") instead of failing as a wrong code.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import config

VERSION = "v1"
AAD = b"kronos/totp-secret/v1"  # binds a ciphertext to its purpose
KEY_BYTES = 32


class KeyProblem(Exception):
    """The key cannot be used: missing, malformed, unreadable, or not the one a secret needs.
    The message says what to do; the app answers it as a 503 (a server problem, not yours)."""


@dataclass(frozen=True)
class Key:
    raw: bytes
    source: str  # "KRONOS_SECRET_KEY" or the file's path

    @property
    def key_id(self) -> str:
        return hashlib.sha256(b"kronos-key-id\0" + self.raw).hexdigest()[:8]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def parse_key(text: str, where: str) -> bytes:
    """32 bytes from URL-safe base64 (padded or not) or hex; anything else is a KeyProblem."""
    text = text.strip()
    for decode in (bytes.fromhex, _unb64):
        try:
            raw = decode(text)
        except (ValueError, binascii.Error):
            continue
        if len(raw) == KEY_BYTES:
            return raw
    raise KeyProblem(
        f"{where} is not a Kronos key (32 random bytes as base64 or hex). Make one with "
        "`python -m app.auth_admin new-key`."
    )


def new_key_text() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(KEY_BYTES)).decode("ascii")


def key_location() -> str:
    """Where the key comes from, for the messages: the variable, or the file's path."""
    return (
        "KRONOS_SECRET_KEY" if config.auth_secret_key_env() else str(config.auth_secret_key_file())
    )


def load_key() -> Key | None:
    """The key from the environment, else from the key file; None when neither exists."""
    env = config.auth_secret_key_env()
    if env:
        return Key(parse_key(env, "KRONOS_SECRET_KEY"), "KRONOS_SECRET_KEY")
    path = config.auth_secret_key_file()
    try:
        text = path.read_text(encoding="ascii")
    except (FileNotFoundError, NotADirectoryError):  # no such file: no key (yet)
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise KeyProblem(f"cannot read the key file {path}: {exc}") from exc
    return Key(parse_key(text, f"the key file {path}"), str(path))


def create_key_file() -> Key:
    """A new random key in the key file, readable by this user only. Never overwrites one."""
    path = config.auth_secret_key_file()

    def cannot_write(exc: OSError) -> KeyProblem:
        return KeyProblem(
            f"cannot write the key file {path} ({exc}). Set KRONOS_SECRET_KEY, or point "
            "KRONOS_SECRET_KEY_FILE at a folder Kronos may write to."
        )

    # Two steps, two meanings of "exists": a *folder* that cannot be made (its name is taken by
    # a file, say) is a plain failure; only the key file existing means another request won.
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise cannot_write(exc) from exc
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = load_key()  # another request made it a moment ago
        if existing is None:
            raise KeyProblem(f"the key file {path} vanished while being made") from None
        return existing
    except OSError as exc:
        raise cannot_write(exc) from exc
    text = new_key_text()
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(text + "\n")
    print(
        f"Kronos: made the key that encrypts the authenticator secret: {path}\n"
        "        Back it up apart from the database; without it the authenticator codes stop "
        "working (recovery codes still do).",
        file=sys.stderr,
        flush=True,
    )
    return Key(parse_key(text, str(path)), str(path))


def is_sealed(value: str | None) -> bool:
    return bool(value) and value.startswith(VERSION + ":")


def key_id_of(value: str) -> str | None:
    return value.split(":")[1] if is_sealed(value) and value.count(":") == 3 else None


def seal(plain: str, key: Key) -> str:
    nonce = os.urandom(12)
    ciphertext = AESGCM(key.raw).encrypt(nonce, plain.encode("utf-8"), AAD)
    return f"{VERSION}:{key.key_id}:{_b64(nonce)}:{_b64(ciphertext)}"


def unseal(value: str, key: Key | None) -> str:
    """The plain secret of a sealed value, or a KeyProblem that says why not."""
    kid = key_id_of(value)
    if kid is None:
        raise KeyProblem("the stored authenticator secret is not in a format Kronos knows")
    if key is None:
        raise KeyProblem(
            f"the key that encrypts the authenticator secret is missing ({key_location()}). "
            "Put the key back, or sign in with a recovery code."
        )
    if kid != key.key_id:
        raise KeyProblem(
            f"the key at {key.source} (id {key.key_id}) is not the one the authenticator secret "
            f"was sealed with (id {kid}). Put the right key back, or sign in with a recovery code."
        )
    _, _, nonce, ciphertext = value.split(":")
    try:
        return AESGCM(key.raw).decrypt(_unb64(nonce), _unb64(ciphertext), AAD).decode("utf-8")
    except (InvalidTag, ValueError, binascii.Error) as exc:
        raise KeyProblem("the stored authenticator secret was altered and cannot be read") from exc


def file_too_open(path: Path) -> bool:
    """True when a key file can be read by other users of the host (POSIX only)."""
    try:
        return os.name == "posix" and bool(path.stat().st_mode & 0o077)
    except OSError:
        return False
