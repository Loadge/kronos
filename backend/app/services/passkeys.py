"""Passkeys (WebAuthn / FIDO2): a YubiKey, a phone, a password manager — signing in with no
password and no code to type.

The checking is Yubico's ``fido2`` library (``Fido2Server``): the signature, the challenge, the
origin the browser saw, the site's id (the RP ID) and the flags. Around it, Kronos adds:

* **User verification is required** — the key's PIN, a fingerprint, a face. A passkey is then two
  factors in one (something you hold, something you know or are), which is why it replaces the
  password *and* the code. Phishing-proof besides: the browser only offers it to this site.
* **Each ceremony's challenge is good once, for five minutes** (``auth_challenges``; the browser
  holds a random handle, the row its hash). At most 50 wait at once, so nobody fills the table.
* **The signature counter must go up** when the key keeps one: a counter that goes back means a
  copied key, and the sign-in is refused.
* **The RP ID** is ``KRONOS_PASSKEY_RP_ID`` or else the host name the browser used. A passkey
  belongs to its RP ID: one made on ``localhost`` does not work on ``kronos.example``. An IP
  address cannot be an RP ID (the browsers refuse), so passkeys need Kronos opened by its name.
* The origin must be the one the ceremony began on (or one of ``KRONOS_TRUSTED_ORIGINS``).

Only public keys are stored: a copy of the database signs nobody in.
"""

from __future__ import annotations

import ipaddress
import json
import os
import secrets
from datetime import timedelta
from typing import Any

from fido2.server import Fido2Server
from fido2.webauthn import (
    AttestedCredentialData,
    AuthenticationResponse,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialUserEntity,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app import config
from app.models import AuthChallenge, AuthPasskey, AuthUser
from app.services import auth

CHALLENGE_TTL = timedelta(minutes=5)
MAX_OPEN_CHALLENGES = 50
RP_NAME = "Kronos"


class PasskeyProblem(Exception):
    """A ceremony that cannot go on, with the HTTP status and a message that says why."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


# ── where we are ─────────────────────────────────────────────────────────────────────────────


def request_origin(request: Request) -> str:
    """``scheme://host[:port]`` as the browser sent it (the proxy's X-Forwarded-Proto counts)."""
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    scheme = forwarded if forwarded in ("http", "https") else request.url.scheme
    host = (request.headers.get("host") or request.url.netloc).strip().lower()
    return f"{scheme}://{host}"


def relying_party(request: Request) -> tuple[str, str]:
    """(RP ID, origin) of a ceremony that begins with this request."""
    origin = request_origin(request)
    rp_id = os.getenv("KRONOS_PASSKEY_RP_ID", "").strip().lower()
    if not rp_id:
        host = origin.split("://", 1)[1]
        rp_id = host[1 : host.index("]")] if host.startswith("[") else host.rsplit(":", 1)[0]
    try:
        ipaddress.ip_address(rp_id)
    except ValueError:
        return rp_id, origin
    raise PasskeyProblem(
        409,
        f"Passkeys need Kronos opened by its name, not an IP address ({rp_id}): browsers do not "
        "allow them there. Use the host name (or localhost on this machine).",
    )


def _server(rp_id: str, origin: str) -> Fido2Server:
    allowed = {origin, *config.auth_trusted_origins()}
    return Fido2Server(
        PublicKeyCredentialRpEntity(name=RP_NAME, id=rp_id),
        verify_origin=lambda o: o.rstrip("/").lower() in allowed,
    )


# ── challenges ───────────────────────────────────────────────────────────────────────────────


def _open(
    db: Session, purpose: str, state: dict, rp_id: str, origin: str, user_id: int | None
) -> str:
    now = auth.utcnow()
    db.execute(delete(AuthChallenge).where(AuthChallenge.expires_at <= now))
    waiting = db.scalar(select(func.count()).select_from(AuthChallenge)) or 0
    if waiting >= MAX_OPEN_CHALLENGES:
        oldest = db.scalars(
            select(AuthChallenge.id)
            .order_by(AuthChallenge.id)
            .limit(waiting - MAX_OPEN_CHALLENGES + 1)
        ).all()
        db.execute(delete(AuthChallenge).where(AuthChallenge.id.in_(oldest)))
    handle = secrets.token_urlsafe(32)
    db.add(
        AuthChallenge(
            handle_hash=auth.sha256_hex(handle),
            purpose=purpose,
            state=json.dumps(state),
            rp_id=rp_id,
            origin=origin,
            user_id=user_id,
            created_at=now,
            expires_at=now + CHALLENGE_TTL,
        )
    )
    return handle


def _take(db: Session, handle: str | None, purpose: str) -> AuthChallenge:
    """The ceremony's challenge, removed as it is read: good once, whatever comes next."""
    row = db.scalar(
        select(AuthChallenge).where(
            AuthChallenge.handle_hash == auth.sha256_hex(handle or ""),
            AuthChallenge.purpose == purpose,
        )
    )
    if row is None:
        raise PasskeyProblem(400, "That passkey request is unknown or was already used: try again.")
    db.delete(row)
    if row.expires_at <= auth.utcnow():
        raise PasskeyProblem(400, "That passkey request took too long: try again.")
    return row


# ── the passkeys ─────────────────────────────────────────────────────────────────────────────


def passkeys_of(db: Session, user_id: int) -> list[AuthPasskey]:
    return list(
        db.scalars(
            select(AuthPasskey).where(AuthPasskey.user_id == user_id).order_by(AuthPasskey.id)
        )
    )


def any_passkey(db: Session) -> bool:
    return (db.scalar(select(func.count()).select_from(AuthPasskey)) or 0) > 0


def _credentials(rows: list[AuthPasskey]) -> list[AttestedCredentialData]:
    return [AttestedCredentialData(r.credential_data) for r in rows]


def register_begin(db: Session, user: AuthUser, name: str, request: Request) -> dict:
    rp_id, origin = relying_party(request)
    if user.passkey_user_handle is None:
        user.passkey_user_handle = secrets.token_bytes(32)
    options, state = _server(rp_id, origin).register_begin(
        PublicKeyCredentialUserEntity(
            id=user.passkey_user_handle, name=user.username, display_name=user.username
        ),
        credentials=_credentials(passkeys_of(db, user.id)),  # the same key twice is refused
        user_verification=UserVerificationRequirement.REQUIRED,
        resident_key_requirement=ResidentKeyRequirement.PREFERRED,
    )
    handle = _open(db, "register", {**state, "name": name}, rp_id, origin, user.id)
    return {"handle": handle, "options": dict(options)}


def register_complete(db: Session, user: AuthUser, handle: str, credential: Any) -> AuthPasskey:
    row = _take(db, handle, "register")
    if row.user_id != user.id:
        raise PasskeyProblem(400, "That passkey request belongs to someone else.")
    state = json.loads(row.state)
    name = state.pop("name")
    try:
        auth_data = _server(row.rp_id, row.origin).register_complete(state, credential)
    except Exception as exc:  # noqa: BLE001 — fido2 raises ValueError and friends; all refusals
        raise PasskeyProblem(422, f"The passkey was not accepted: {exc}") from exc
    data = auth_data.credential_data
    if data is None:
        raise PasskeyProblem(422, "The passkey sent no public key.")
    taken = db.scalar(select(AuthPasskey).where(AuthPasskey.credential_id == data.credential_id))
    if taken is not None:
        raise PasskeyProblem(409, f"That passkey is already added, as “{taken.name}”.")
    passkey = AuthPasskey(
        user_id=user.id,
        name=name,
        credential_id=data.credential_id,
        credential_data=bytes(data),
        sign_count=auth_data.counter,
        synced=auth_data.is_backup_eligible(),
        created_at=auth.utcnow(),
    )
    db.add(passkey)
    db.flush()
    return passkey


def login_begin(
    db: Session, request: Request, *, purpose: str = "login", user_id: int | None = None
) -> dict:
    """Options for ``navigator.credentials.get``: to sign in (anyone's key of this Kronos), or to
    confirm it's you (``purpose="confirm"``: only that user's keys, bound to them)."""
    stmt = select(AuthPasskey).order_by(AuthPasskey.id)
    if user_id is not None:
        stmt = stmt.where(AuthPasskey.user_id == user_id)
    rows = list(db.scalars(stmt))
    if not rows:
        raise PasskeyProblem(409, "No passkey has been added to this Kronos yet.")
    rp_id, origin = relying_party(request)
    options, state = _server(rp_id, origin).authenticate_begin(
        # every key of the one user: keys that keep no passkey inside (older YubiKeys, or slots
        # full) find theirs by its id
        credentials=_credentials(rows),
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    handle = _open(db, purpose, dict(state), rp_id, origin, user_id)
    return {"handle": handle, "options": dict(options)}


def login_complete(
    db: Session, handle: str, credential: Any, *, purpose: str = "login"
) -> tuple[AuthUser, AuthPasskey]:
    """The user and the passkey a signed answer proves, or a PasskeyProblem."""
    row = _take(db, handle, purpose)
    try:
        answer = AuthenticationResponse.from_dict(credential)
    except Exception as exc:  # noqa: BLE001
        raise PasskeyProblem(422, f"That passkey answer could not be read: {exc}") from exc
    passkey = db.scalar(select(AuthPasskey).where(AuthPasskey.credential_id == answer.raw_id))
    if passkey is None:
        raise PasskeyProblem(401, "That passkey is not one of this Kronos (was it removed?).")
    try:
        _server(row.rp_id, row.origin).authenticate_complete(
            json.loads(row.state), [AttestedCredentialData(passkey.credential_data)], credential
        )
    except Exception as exc:  # noqa: BLE001
        raise PasskeyProblem(401, f"The passkey's answer was refused: {exc}") from exc
    user = db.get(AuthUser, passkey.user_id)
    handle_sent = answer.response.user_handle
    if user is None or (handle_sent and handle_sent != user.passkey_user_handle):
        raise PasskeyProblem(401, "That passkey belongs to another user.")
    if row.user_id is not None and row.user_id != user.id:
        raise PasskeyProblem(401, "That passkey belongs to another user.")
    counter = answer.response.authenticator_data.counter
    if (counter or passkey.sign_count) and counter <= passkey.sign_count:
        raise PasskeyProblem(
            401,
            f"The passkey “{passkey.name}” answered with an old counter ({counter}, last "
            f"{passkey.sign_count}): it may have been copied. Remove it and add it again.",
        )
    passkey.sign_count = counter
    passkey.last_used_at = auth.utcnow()
    return user, passkey


def to_dict(p: AuthPasskey) -> dict:
    def iso(v):
        return None if v is None else v.replace(microsecond=0).isoformat() + "Z"

    return {
        "id": p.id,
        "name": p.name,
        "synced": p.synced,
        "created_at": iso(p.created_at),
        "last_used_at": iso(p.last_used_at),
    }
