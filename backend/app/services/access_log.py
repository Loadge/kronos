"""The access log: who came in, when, from where, with which browser — and every refusal, with why.

Written by the sign-in (routers/auth.py), the restore and the server's admin command; read by
Settings → Access log (``GET /api/auth/events``) and ``python -m app.auth_admin log``. Never in
a backup.

It is the owner's own log, so a refusal says what was wrong: an unknown user name, a wrong
password, or the right password with a wrong code — which means the password is known to
someone, and the log says so (``password_known``).

Bounded whatever happens: the repeated anonymous noise (tries while the sign-in is locked, wrong
setup codes, failed passkeys) is one row per source with a ``count`` for 15 minutes, failed
passwords are bounded by the lockout, and rows older than ``KRONOS_ACCESS_LOG_DAYS`` (180) or
beyond the newest 20,000 are dropped.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.models import AuthEvent
from app.services import auth

# kind -> what the log says
LABELS = {
    "enrolled": "Enrolled",
    "setup_refused": "Enrollment refused",
    "sign_in": "Signed in",
    "sign_in_failed": "Failed sign-in",
    "sign_in_blocked": "Sign-in while locked",
    "sign_out": "Signed out",
    "session_closed": "Device signed out",
    "sessions_closed_all": "All sessions closed",
    "restore_signed_out": "Restore signed everyone out",
    "password_changed": "Password changed",
    "recovery_codes_renewed": "New recovery codes",
    "reauth_failed": "Confirmation failed",
    "confirmed": "Confirmed it's you",
    "token_created": "CLI token made",
    "token_revoked": "CLI token revoked",
    "token_used": "CLI token used",
    "passkey_added": "Passkey added",
    "passkey_removed": "Passkey removed",
    "passkey_failed": "Failed passkey",
    "server_command": "Server command",
}
# the kinds that are a door someone failed to open
FAILURES = ("setup_refused", "sign_in_failed", "sign_in_blocked", "passkey_failed", "reauth_failed")
AGGREGATE_WINDOW = timedelta(minutes=15)
MAX_ROWS = 20_000
# the refusals that say the password is known: they all begin with these words
PASSWORD_RIGHT = "right password"
WRONG_CODE = PASSWORD_RIGHT + ", wrong code"
_last_prune: datetime | None = None


def retention_days() -> int:
    try:
        days = int(os.getenv("KRONOS_ACCESS_LOG_DAYS", "") or 180)
    except ValueError:
        return 180
    return days if days > 0 else 180


def client(request: Request | None) -> tuple[str | None, str | None]:
    """(ip, user agent) of a request, trimmed to their columns."""
    if request is None:
        return None, None
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    return (ip or "")[:64] or None, (ua or "")[:200] or None


def record(
    db: Session,
    kind: str,
    *,
    request: Request | None = None,
    ok: bool | None = None,
    username: str | None = None,
    detail: str | None = None,
    session_id: int | None = None,
    aggregate: bool = False,
) -> AuthEvent:
    """Add one line (the caller commits). ``aggregate``: the same kind, source and detail within
    15 minutes adds to the last line's count instead of a new line."""
    ip, ua = client(request)
    now = auth.utcnow()
    ok = kind not in FAILURES if ok is None else ok
    username = (username or "")[:64] or None
    detail = (detail or "")[:200] or None
    if aggregate:
        last = db.scalar(
            select(AuthEvent)
            .where(
                AuthEvent.kind == kind,
                AuthEvent.ip.is_(None) if ip is None else AuthEvent.ip == ip,
                AuthEvent.detail.is_(None) if detail is None else AuthEvent.detail == detail,
                AuthEvent.at >= now - AGGREGATE_WINDOW,
            )
            .order_by(AuthEvent.id.desc())
            .limit(1)
        )
        if last is not None:
            last.count += 1
            last.at = now
            return last
    event = AuthEvent(
        at=now,
        kind=kind,
        ok=ok,
        username=username,
        ip=ip,
        user_agent=ua,
        detail=detail,
        session_id=session_id,
    )
    db.add(event)
    _prune(db, now)
    return event


def _prune(db: Session, now: datetime) -> None:
    """At most once an hour: drop what is older than the retention, and beyond the newest rows."""
    global _last_prune
    # (a clock that went back counts as time passed: pruning never stops for it)
    if _last_prune is not None and timedelta(0) <= now - _last_prune < timedelta(hours=1):
        return
    _last_prune = now
    db.execute(delete(AuthEvent).where(AuthEvent.at < now - timedelta(days=retention_days())))
    cutoff = db.scalar(select(AuthEvent.id).order_by(AuthEvent.id.desc()).offset(MAX_ROWS).limit(1))
    if cutoff is not None:
        db.execute(delete(AuthEvent).where(AuthEvent.id <= cutoff))


def reset_prune_clock() -> None:
    global _last_prune
    _last_prune = None


def to_dict(
    event: AuthEvent, current_session: int | None = None, since: datetime | None = None
) -> dict:
    """``since``: when the current session began. SQLite may give a new session the id of a
    deleted one, so a line is "this device" only if it is also no older than the session."""
    return {
        "id": event.id,
        "at": event.at.replace(microsecond=0).isoformat() + "Z",
        "kind": event.kind,
        "label": LABELS.get(event.kind, event.kind),
        "ok": event.ok,
        "username": event.username,
        "ip": event.ip,
        "user_agent": event.user_agent,
        "detail": event.detail,
        "count": event.count,
        "this_session": current_session is not None
        and event.session_id == current_session
        and (since is None or event.at >= since),
    }


def page(
    db: Session, *, limit: int = 50, before_id: int | None = None, failures_only: bool = False
) -> list[AuthEvent]:
    stmt = select(AuthEvent).order_by(AuthEvent.id.desc()).limit(limit)
    if before_id is not None:
        stmt = stmt.where(AuthEvent.id < before_id)
    if failures_only:
        stmt = stmt.where(AuthEvent.kind.in_(FAILURES))
    return list(db.scalars(stmt))


def failures_since_last_sign_in(db: Session, before_id: int) -> int:
    """How many refusals (counting the merged ones) came since the sign-in before ``before_id``:
    what the page says right after a sign-in ("3 failed attempts since your last visit")."""
    previous = db.scalar(
        select(func.max(AuthEvent.id)).where(AuthEvent.kind == "sign_in", AuthEvent.id < before_id)
    )
    stmt = select(func.coalesce(func.sum(AuthEvent.count), 0)).where(
        AuthEvent.kind.in_(FAILURES), AuthEvent.id < before_id
    )
    if previous is not None:
        stmt = stmt.where(AuthEvent.id > previous)
    return int(db.scalar(stmt) or 0)


def password_known(db: Session, changed_at: datetime | None = None, days: int = 30) -> int:
    """Refusals where the password was right and the code was not, in the last ``days`` and
    since the password last changed (a new password ends the warning)."""
    since = auth.utcnow() - timedelta(days=days)
    if changed_at is not None and changed_at > since:
        since = changed_at
    return int(
        db.scalar(
            select(func.coalesce(func.sum(AuthEvent.count), 0)).where(
                AuthEvent.kind == "sign_in_failed",
                AuthEvent.detail.like(PASSWORD_RIGHT + "%"),
                AuthEvent.at >= since,
            )
        )
        or 0
    )
