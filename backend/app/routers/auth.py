"""The sign-in: the two pages (/login, /setup) and the /api/auth endpoints.

Off by default. With ``KRONOS_AUTH`` unset or ``off`` the pages send you to ``/``, every endpoint
but ``GET /api/auth/status`` answers 404, and no cookie is ever set.

Enrollment (first visit, nobody enrolled):
    POST /api/auth/setup/begin      {setup_code, username, password}        -> the QR code
    POST /api/auth/setup/complete   {setup_code, username, password, secret, code}
                                    -> the ten recovery codes, and you are signed in
Every day:
    POST /api/auth/login            {username, password, code | recovery_code}
    POST /api/auth/logout
    GET  /api/auth/status           {enabled, enrolled, signed_in, via, username, ...}
Confirming it's you (the delicate changes below ask for it, within the last 5 minutes):
    GET  /api/auth/confirm                     {confirmed, until, with, methods}
    POST /api/auth/confirm                     {password, code | recovery_code}
    POST /api/auth/confirm/passkey/begin · /complete {handle, credential}
    The strongest way you have is the one asked: with a passkey, a passkey (or, having lost
    it, the password and a recovery code); without one, the password and a code.
    A delicate change without it answers 403 with ``X-Kronos-Confirm: required``.
Security (Settings → General → Security):
    GET    /api/auth/sessions                   the signed-in browsers
    DELETE /api/auth/sessions/{id}              sign one out
    POST   /api/auth/sessions/close-all         {include_tokens}: every browser, this one too
    POST   /api/auth/recovery-codes             {password, code}: ten new codes
    POST   /api/auth/password                   {current_password, code, new_password}
    GET · POST /api/auth/tokens, DELETE /api/auth/tokens/{id}   the CLI tokens; a new one says
                                 its scope, "read" or "read_write", and keeps it for good
    GET    /api/auth/passkeys ·  DELETE /api/auth/passkeys/{id}   the passkeys
    POST   /api/auth/passkeys/register/begin   {name, password, code}  -> the browser's options
    POST   /api/auth/passkeys/register/complete {handle, credential}
    GET    /api/auth/events?limit&before&failures   the access log, newest first
Passkey sign-in (public, like the login):
    POST /api/auth/passkey/login/begin · /complete {handle, credential}

Everything that opens, closes or fails to open a door goes into the access log
(services/access_log.py), with the address and the browser.

The authenticator secret is stored sealed (services/secretbox.py). When its key is missing or
wrong, what needs it answers 503 with what to do; the recovery codes, which need no key, still
sign you in.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import config
from app.auth_gate import CSRF_COOKIE, SESSION_COOKIE, safe_next
from app.config import TEMPLATES_DIR
from app.database import get_session
from app.models import AuthApiToken, AuthPasskey, AuthSession, AuthUser
from app.services import access_log, auth, passkeys

router = APIRouter(tags=["auth"])
templates = Jinja2Templates(directory=TEMPLATES_DIR)

NO_STORE = {"Cache-Control": "no-store"}
WRONG = "Wrong user name, password or code."


# ── bodies ───────────────────────────────────────────────────────────────────────────────────


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=auth.PASSWORD_MAX)
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=32)


class SetupBeginIn(BaseModel):
    setup_code: str = Field(max_length=64)
    username: str = Field(max_length=64)
    password: str = Field(max_length=auth.PASSWORD_MAX)


class SetupCompleteIn(SetupBeginIn):
    secret: str = Field(max_length=64)
    code: str = Field(max_length=16)


class CloseAllIn(BaseModel):
    include_tokens: bool = False


class ConfirmIn(BaseModel):
    password: str = Field(max_length=auth.PASSWORD_MAX)
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=32)


class PasswordIn(BaseModel):
    new_password: str = Field(max_length=auth.PASSWORD_MAX)


class PasskeyBeginIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class PasskeyCompleteIn(BaseModel):
    handle: str = Field(max_length=100)
    credential: dict  # the browser's PublicKeyCredential, as JSON; fido2 reads and checks it


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    # no default: whoever makes a token decides, there and then, what it may do
    scope: Literal["read", "read_write"]


# ── helpers ──────────────────────────────────────────────────────────────────────────────────


def require_auth_on() -> None:
    if not config.auth_enabled():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The sign-in is off (KRONOS_AUTH).")


def identity(request: Request) -> auth.Identity:
    who = getattr(request.state, "auth", None)
    if who is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in first.", headers=NO_STORE)
    return who


def browser_identity(who: auth.Identity = Depends(identity)) -> auth.Identity:
    if who.kind != "session":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "A CLI token cannot manage the sign-in; use the browser."
        )
    return who


def _user(db: Session, who: auth.Identity) -> AuthUser:
    user = db.get(AuthUser, who.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in first.")
    return user


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.replace(microsecond=0).isoformat() + "Z"


def cookie_secure(request: Request) -> bool:
    mode = config.auth_cookie_secure_mode()
    return mode == "true" or (mode == "auto" and request.url.scheme == "https")


def set_session_cookies(response: Response, request: Request, token: str, csrf: str) -> None:
    """The session (HttpOnly: no script can read it) and its CSRF token (readable by the page,
    which echoes it in ``X-CSRF-Token``). SameSite=Lax keeps both off cross-site writes."""
    max_age = int(config.auth_session_days() * 86400)
    secure = cookie_secure(request)
    response.set_cookie(
        SESSION_COOKIE, token, max_age=max_age, path="/", httponly=True, samesite="lax",
        secure=secure,
    )  # fmt: skip
    response.set_cookie(
        CSRF_COOKIE, csrf, max_age=max_age, path="/", httponly=False, samesite="lax",
        secure=secure,
    )  # fmt: skip


def clear_session_cookies(response: Response, request: Request) -> None:
    secure = cookie_secure(request)
    for name, http_only in ((SESSION_COOKIE, True), (CSRF_COOKIE, False)):
        response.delete_cookie(name, path="/", httponly=http_only, samesite="lax", secure=secure)


def _client(request: Request) -> tuple[str | None, str | None]:
    ip = request.client.host if request.client else None
    return request.headers.get("user-agent"), ip


def _device(who: auth.Identity | None) -> int | None:
    return who.session_id if who is not None else None


def _sign_in(db: Session, request: Request, response: Response, user: AuthUser, how: str) -> dict:
    """A session, its cookies and its line in the log; the answer of every way in."""
    auth.purge_expired_sessions(db)
    ua, ip = _client(request)
    token, row = auth.create_session(db, user, ua, ip)
    event = access_log.record(
        db, "sign_in", request=request, username=user.username, detail=how, session_id=row.id
    )
    db.flush()
    failures = access_log.failures_since_last_sign_in(db, event.id)
    db.commit()
    set_session_cookies(response, request, token, row.csrf_token)
    return {"username": user.username, "failures_since_last_sign_in": failures}


def _too_many(seconds: int) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        f"Too many wrong tries. Try again in {seconds} s.",
        headers={"Retry-After": str(seconds), **NO_STORE},
    )


CONFIRM_NEEDED = "Confirm it's you first (a passkey, or your password): this change is delicate."


def confirm_methods(db: Session, user_id: int) -> list[str]:
    """The ways to confirm it's you, strongest first. With a passkey the password and an
    authenticator code are not enough: a phished password and code must not let anyone lock you
    out. The password and a recovery code always are: the way back when the key is lost."""
    if passkeys.passkeys_of(db, user_id):
        return ["passkey", "password_recovery"]
    return ["password_code", "password_recovery"]


def confirmed_identity(
    who: auth.Identity = Depends(browser_identity), db: Session = Depends(get_session)
) -> auth.Identity:
    """For the delicate changes: this browser confirmed it's you in the last few minutes."""
    if not auth.is_confirmed(db.get(AuthSession, who.session_id)):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            CONFIRM_NEEDED,
            headers={"X-Kronos-Confirm": "required", **NO_STORE},
        )
    return who


def _confirm_state(db: Session, who: auth.Identity) -> dict:
    row = db.get(AuthSession, who.session_id)
    on = auth.is_confirmed(row)
    until = None
    if on:
        until = _iso(row.confirmed_at + timedelta(minutes=auth.confirm_minutes()))
    return {
        "confirmed": on,
        "until": until,
        "with": row.confirmed_with if on else None,
        "methods": confirm_methods(db, who.user_id),
    }


def _passkey_problem(db: Session, exc: passkeys.PasskeyProblem) -> HTTPException:
    """The ceremony's challenge stays spent (and a log line kept) whatever went wrong."""
    db.commit()
    return HTTPException(exc.status, str(exc), headers=NO_STORE)


def _page(request: Request, name: str, context: dict | None = None) -> HTMLResponse:
    response = templates.TemplateResponse(
        request,
        name,
        {
            "vendor_v": request.app.state.vendor_v,
            "build": request.app.state.build_id,
            **(context or {}),
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# ── pages ────────────────────────────────────────────────────────────────────────────────────


@router.get("/login", response_class=HTMLResponse, include_in_schema=False)
def login_page(request: Request, next: str | None = None, db: Session = Depends(get_session)):
    target = safe_next(next)
    if not config.auth_enabled():
        return RedirectResponse("/", status_code=303)
    if not auth.is_enrolled(db):
        return RedirectResponse("/setup", status_code=303)
    if getattr(request.state, "auth", None) is not None:
        return RedirectResponse(target, status_code=303)
    return _page(request, "login.html", {"next": target})


@router.get("/setup", response_class=HTMLResponse, include_in_schema=False)
def setup_page(request: Request, db: Session = Depends(get_session)):
    if not config.auth_enabled():
        return RedirectResponse("/", status_code=303)
    if auth.is_enrolled(db):
        return RedirectResponse("/login", status_code=303)
    auth.setup_code()  # made and printed now if it was not yet
    return _page(request, "setup.html")


# ── status ───────────────────────────────────────────────────────────────────────────────────


@router.get("/api/auth/status")
def auth_status(request: Request, response: Response, db: Session = Depends(get_session)) -> dict:
    """What the page needs to know: is the sign-in on, is somebody enrolled, who is this."""
    response.headers.update(NO_STORE)
    if not config.auth_enabled():
        return {"enabled": False, "enrolled": False, "signed_in": False}
    who: auth.Identity | None = getattr(request.state, "auth", None)
    out: dict = {
        "enabled": True,
        "enrolled": auth.is_enrolled(db),
        "signed_in": who is not None,
        # whether the sign-in page offers "Sign in with a passkey"
        "passkey_login": passkeys.any_passkey(db),
    }
    if who is not None:
        user = db.get(AuthUser, who.user_id)
        out.update(
            via=who.kind,
            username=who.username,
            session_id=who.session_id,
            token_name=who.token_name,
            token_scope=who.token_scope,
            recovery_codes_left=auth.recovery_codes_left(db, user) if user else 0,
        )
        if who.kind == "session" and user is not None:
            out["password_known"] = access_log.password_known(db, user.password_changed_at)
    return out


# ── enrollment ───────────────────────────────────────────────────────────────────────────────


def _check_setup(db: Session, body: SetupBeginIn, request: Request) -> None:
    if auth.is_enrolled(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "Already enrolled: sign in instead.")
    if not auth.setup_code_matches(body.setup_code):
        access_log.record(
            db, "setup_refused", request=request, username=body.username,
            detail="wrong setup code", aggregate=True,
        )  # fmt: skip
        db.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "That is not the setup code printed in the server's log.",
            headers=NO_STORE,
        )
    problem = auth.username_problem(body.username.strip()) or auth.password_problem(
        body.password, body.username
    )
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)


@router.post("/api/auth/setup/begin", dependencies=[Depends(require_auth_on)])
def setup_begin(
    body: SetupBeginIn, request: Request, response: Response, db: Session = Depends(get_session)
):
    """Checks the setup code, the name and the password, and hands out a new authenticator
    secret with its QR code. Nothing is stored yet: ``complete`` brings the secret back."""
    response.headers.update(NO_STORE)
    _check_setup(db, body, request)
    secret = auth.new_totp_secret()
    uri = auth.otpauth_uri(secret, body.username.strip())
    return {"secret": secret, "otpauth_uri": uri, "qr": auth.qr_data_uri(uri)}


@router.post("/api/auth/setup/complete", dependencies=[Depends(require_auth_on)])
def setup_complete(
    body: SetupCompleteIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
):
    """Proves the phone has the secret (its current code), then creates the user, the ten
    recovery codes and a session. The recovery codes are in this answer and never again."""
    response.headers.update(NO_STORE)
    _check_setup(db, body, request)
    secret = body.secret.strip().replace(" ", "").upper()
    try:
        if len(auth._secret_bytes(secret)) < 16:
            raise ValueError
    except ValueError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "That secret is not one Kronos made."
        ) from None
    step = auth.match_totp(secret, body.code, None)
    if step is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "That code does not match. Check that the phone's clock is right and type the "
            "code the app shows now.",
        )
    user = AuthUser(
        username=body.username.strip(),
        password_hash=auth.hash_password(body.password),
        totp_secret=auth.seal_totp_secret(db, secret),  # never stored in clear
        totp_last_step=step,
    )
    db.add(user)
    db.flush()
    codes = auth.replace_recovery_codes(db, user)
    access_log.record(db, "enrolled", request=request, username=user.username)
    answer = _sign_in(db, request, response, user, "enrollment")
    auth.forget_setup_code()
    return {"username": answer["username"], "recovery_codes": codes}


# ── sign in / out ────────────────────────────────────────────────────────────────────────────


@router.post("/api/auth/login", dependencies=[Depends(require_auth_on)])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_session)):
    response.headers.update(NO_STORE)
    user = auth.get_user(db)
    if user is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Nobody is enrolled yet: open /setup.")
    name_ok = body.username.strip().lower() == user.username.lower()
    # the owner's pause for the owner's name; strangers' tries pause only strangers
    wait = auth.locked_for(user) if name_ok else auth.stranger_locked_for()
    if wait:
        access_log.record(
            db, "sign_in_blocked", request=request, username=body.username.strip(),
            detail="sign-in paused after wrong tries", aggregate=True,
        )  # fmt: skip
        db.commit()
        raise _too_many(wait)
    if body.code:
        # Open the authenticator secret before the password is looked at: with its key
        # missing, every try with a code is the same 503, right password or not.
        auth.totp_secret_of(user)
    if name_ok:
        password_ok = auth.verify_password(body.password, user.password_hash)
    else:
        auth.burn_password_check(body.password)
        password_ok = False
    used_recovery = not body.code and bool(body.recovery_code)
    ok = (
        name_ok
        and password_ok
        and auth.check_second_factor(db, user, body.code, body.recovery_code)
    )
    if not ok:
        paused = auth.record_failure(user) if name_ok else auth.record_stranger_failure()
        # the owner's own log says what was wrong (the answer to the caller never does)
        if not name_ok:
            why = "unknown user name"
        elif not password_ok:
            why = "wrong password"
        elif body.code:
            why = access_log.WRONG_CODE
        elif body.recovery_code:
            why = access_log.PASSWORD_RIGHT + ", wrong recovery code"
        else:
            why = access_log.PASSWORD_RIGHT + ", no code"
        access_log.record(
            db, "sign_in_failed", request=request, username=body.username.strip(),
            detail=why + (f" · paused {paused} s" if paused else ""),
        )  # fmt: skip
        db.commit()
        detail = WRONG + (f" Sign-in paused for {paused} s." if paused else "")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail, headers=NO_STORE)
    auth.record_success(user)
    db.flush()  # the spent recovery code counts as spent in the count below
    left = auth.recovery_codes_left(db, user)
    how = f"recovery code ({left} left)" if used_recovery else "password and code"
    answer = _sign_in(db, request, response, user, how)
    return {**answer, "used_recovery_code": used_recovery, "recovery_codes_left": left}


@router.post("/api/auth/logout", dependencies=[Depends(require_auth_on)])
def logout(
    request: Request,
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    db.execute(delete(AuthSession).where(AuthSession.id == who.session_id))
    access_log.record(
        db, "sign_out", request=request, username=who.username, session_id=who.session_id
    )
    db.commit()
    clear_session_cookies(response, request)
    response.headers.update(NO_STORE)
    return {"signed_out": True}


# ── sessions ─────────────────────────────────────────────────────────────────────────────────


@router.get("/api/auth/sessions", dependencies=[Depends(require_auth_on)])
def list_sessions(
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    response.headers.update(NO_STORE)
    rows = db.scalars(
        select(AuthSession)
        .where(AuthSession.user_id == who.user_id)
        .order_by(AuthSession.last_seen_at.desc(), AuthSession.id.desc())
    ).all()
    return [
        {
            "id": r.id,
            "current": r.id == who.session_id,
            "created_at": _iso(r.created_at),
            "last_seen_at": _iso(r.last_seen_at),
            "expires_at": _iso(r.expires_at),
            "user_agent": r.user_agent,
            "ip": r.ip,
        }
        for r in rows
        if not auth.session_expired(r)
    ]


@router.delete("/api/auth/sessions/{session_id}", dependencies=[Depends(require_auth_on)])
def close_session(
    session_id: int,
    request: Request,
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    row = db.get(AuthSession, session_id)
    if row is None or row.user_id != who.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such session.")
    db.delete(row)
    access_log.record(
        db, "session_closed", request=request, username=who.username, session_id=who.session_id,
        detail=f"session {row.id} ({(row.user_agent or 'unknown browser')[:80]}, {row.ip or '?'})",
    )  # fmt: skip
    db.commit()
    current = session_id == who.session_id
    if current:
        clear_session_cookies(response, request)
    response.headers.update(NO_STORE)
    return {"closed": 1, "signed_out": current}


@router.post("/api/auth/sessions/close-all", dependencies=[Depends(require_auth_on)])
def close_all_sessions(
    request: Request,
    response: Response,
    body: CloseAllIn | None = None,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    """Every signed-in browser, this one included, has to sign in again. With
    ``include_tokens`` the CLI tokens are revoked too."""
    include_tokens = bool(body and body.include_tokens)
    closed = auth.close_sessions(db, who.user_id)
    revoked = 0
    if include_tokens:
        revoked = (
            db.execute(delete(AuthApiToken).where(AuthApiToken.user_id == who.user_id)).rowcount
            or 0
        )
    access_log.record(
        db, "sessions_closed_all", request=request, username=who.username,
        session_id=who.session_id,
        detail=f"{closed} session(s)" + (f", {revoked} CLI token(s)" if include_tokens else ""),
    )  # fmt: skip
    db.commit()
    clear_session_cookies(response, request)
    response.headers.update(NO_STORE)
    return {"closed_sessions": closed, "revoked_tokens": revoked, "signed_out": True}


# ── recovery codes and password ──────────────────────────────────────────────────────────────


@router.post("/api/auth/recovery-codes", dependencies=[Depends(require_auth_on)])
def new_recovery_codes(
    request: Request,
    response: Response,
    who: auth.Identity = Depends(confirmed_identity),
    db: Session = Depends(get_session),
):
    response.headers.update(NO_STORE)
    user = _user(db, who)
    codes = auth.replace_recovery_codes(db, user)
    access_log.record(
        db, "recovery_codes_renewed", request=request, username=user.username,
        session_id=who.session_id,
    )  # fmt: skip
    db.commit()
    return {"recovery_codes": codes}


@router.post("/api/auth/password", dependencies=[Depends(require_auth_on)])
def change_password(
    body: PasswordIn,
    request: Request,
    response: Response,
    who: auth.Identity = Depends(confirmed_identity),
    db: Session = Depends(get_session),
):
    """A new password; every other browser is signed out, this one stays."""
    response.headers.update(NO_STORE)
    user = _user(db, who)
    problem = auth.password_problem(body.new_password, user.username)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    user.password_hash = auth.hash_password(body.new_password)
    user.password_changed_at = auth.utcnow()
    closed = auth.close_sessions(db, user.id, keep_id=who.session_id)
    access_log.record(
        db, "password_changed", request=request, username=user.username,
        session_id=who.session_id, detail=f"{closed} other session(s) signed out",
    )  # fmt: skip
    db.commit()
    return {"changed": True, "closed_sessions": closed}


# ── CLI tokens ───────────────────────────────────────────────────────────────────────────────


def _token_out(row: AuthApiToken) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "scope": row.scope,
        "prefix": row.prefix,
        "created_at": _iso(row.created_at),
        "last_used_at": _iso(row.last_used_at),
    }


@router.get("/api/auth/tokens", dependencies=[Depends(require_auth_on)])
def list_tokens(
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    response.headers.update(NO_STORE)
    rows = db.scalars(
        select(AuthApiToken).where(AuthApiToken.user_id == who.user_id).order_by(AuthApiToken.id)
    ).all()
    return [_token_out(r) for r in rows]


@router.post("/api/auth/tokens", status_code=201, dependencies=[Depends(require_auth_on)])
def create_token(
    body: TokenIn,
    request: Request,
    response: Response,
    who: auth.Identity = Depends(confirmed_identity),
    db: Session = Depends(get_session),
):
    """The token is in this answer and never again: only its hash is kept."""
    response.headers.update(NO_STORE)
    name = body.name.strip()
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Give the token a name.")
    token, row = auth.create_api_token(db, _user(db, who), name, body.scope)
    access_log.record(
        db, "token_created", request=request, username=who.username, session_id=who.session_id,
        detail=f"{name} ({'read only' if body.scope == 'read' else 'read & write'})",
    )  # fmt: skip
    db.commit()
    return {**_token_out(row), "token": token}


@router.delete(
    "/api/auth/tokens/{token_id}", status_code=204, dependencies=[Depends(require_auth_on)]
)
def revoke_token(
    token_id: int,
    request: Request,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    row = db.get(AuthApiToken, token_id)
    if row is None or row.user_id != who.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such token.")
    db.delete(row)
    access_log.record(
        db, "token_revoked", request=request, username=who.username, session_id=who.session_id,
        detail=row.name,
    )  # fmt: skip
    db.commit()
    return Response(status_code=204, headers=NO_STORE)


# ── passkeys ─────────────────────────────────────────────────────────────────────────────────


@router.get("/api/auth/passkeys", dependencies=[Depends(require_auth_on)])
def list_passkeys(
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    response.headers.update(NO_STORE)
    return [passkeys.to_dict(p) for p in passkeys.passkeys_of(db, who.user_id)]


@router.post("/api/auth/passkeys/register/begin", dependencies=[Depends(require_auth_on)])
def passkey_register_begin(
    body: PasskeyBeginIn,
    request: Request,
    response: Response,
    who: auth.Identity = Depends(confirmed_identity),
    db: Session = Depends(get_session),
):
    """Adding a way in asks to confirm it's you first: a stolen open session must not be able
    to plant its own key. Answers the options for ``navigator.credentials.create``."""
    response.headers.update(NO_STORE)
    user = _user(db, who)
    try:
        out = passkeys.register_begin(db, user, body.name.strip(), request)
    except passkeys.PasskeyProblem as exc:
        raise _passkey_problem(db, exc) from exc
    db.commit()
    return out


@router.post("/api/auth/passkeys/register/complete", dependencies=[Depends(require_auth_on)])
def passkey_register_complete(
    body: PasskeyCompleteIn,
    request: Request,
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    response.headers.update(NO_STORE)
    user = _user(db, who)
    try:
        passkey = passkeys.register_complete(db, user, body.handle, body.credential)
    except passkeys.PasskeyProblem as exc:
        raise _passkey_problem(db, exc) from exc
    access_log.record(
        db, "passkey_added", request=request, username=user.username, session_id=who.session_id,
        detail=passkey.name + (" (synced)" if passkey.synced else " (this device only)"),
    )  # fmt: skip
    db.commit()
    return passkeys.to_dict(passkey)


@router.delete("/api/auth/passkeys/{passkey_id}", dependencies=[Depends(require_auth_on)])
def passkey_remove(
    passkey_id: int,
    request: Request,
    response: Response,
    who: auth.Identity = Depends(confirmed_identity),
    db: Session = Depends(get_session),
):
    row = db.get(AuthPasskey, passkey_id)
    if row is None or row.user_id != who.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such passkey.")
    db.delete(row)
    access_log.record(
        db, "passkey_removed", request=request, username=who.username,
        session_id=who.session_id, detail=row.name,
    )  # fmt: skip
    db.commit()
    response.headers.update(NO_STORE)
    return {"removed": True}


@router.post("/api/auth/passkey/login/begin", dependencies=[Depends(require_auth_on)])
def passkey_login_begin(request: Request, response: Response, db: Session = Depends(get_session)):
    """The options for ``navigator.credentials.get``. Public, like the password sign-in."""
    response.headers.update(NO_STORE)
    if not auth.is_enrolled(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "Nobody is enrolled yet: open /setup.")
    try:
        out = passkeys.login_begin(db, request)
    except passkeys.PasskeyProblem as exc:
        raise _passkey_problem(db, exc) from exc
    db.commit()
    return out


@router.post("/api/auth/passkey/login/complete", dependencies=[Depends(require_auth_on)])
def passkey_login_complete(
    body: PasskeyCompleteIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
):
    """A passkey with user verification is a whole sign-in. It works while the password's
    sign-in is paused after wrong tries (the lock is about guessing, and nobody guesses a
    signature), and leaves that pause as it is."""
    response.headers.update(NO_STORE)
    try:
        user, passkey = passkeys.login_complete(db, body.handle, body.credential)
    except passkeys.PasskeyProblem as exc:
        access_log.record(
            db, "passkey_failed", request=request, detail=str(exc)[:200], aggregate=True
        )
        raise _passkey_problem(db, exc) from exc
    answer = _sign_in(db, request, response, user, f"passkey “{passkey.name}”")
    return {**answer, "passkey": passkey.name}


# ── the access log ───────────────────────────────────────────────────────────────────────────


@router.get("/api/auth/events", dependencies=[Depends(require_auth_on)])
def list_events(
    response: Response,
    limit: int = Query(50, ge=1, le=500),
    before: int | None = Query(None, ge=1),
    failures: bool = False,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    """The access log, newest first; ``before`` (an event id) pages back, ``failures`` keeps the
    refusals only. A page shorter than ``limit`` is the last."""
    response.headers.update(NO_STORE)
    rows = access_log.page(db, limit=limit, before_id=before, failures_only=failures)
    current = db.get(AuthSession, who.session_id)
    since = current.created_at if current is not None else None
    return [access_log.to_dict(e, who.session_id, since) for e in rows]


# ── confirming it's you ──────────────────────────────────────────────────────────────────────


@router.get("/api/auth/confirm", dependencies=[Depends(require_auth_on)])
def confirm_state(
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    response.headers.update(NO_STORE)
    return _confirm_state(db, who)


@router.post("/api/auth/confirm", dependencies=[Depends(require_auth_on)])
def confirm_with_password(
    body: ConfirmIn,
    request: Request,
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    """The password and an authenticator code (only while there is no passkey), or the password
    and a recovery code (always; it is spent). Wrong tries count toward the sign-in's pause."""
    response.headers.update(NO_STORE)
    user = _user(db, who)
    methods = confirm_methods(db, user.id)
    if body.code and "password_code" not in methods:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "This Kronos has a passkey: confirm with it (or, if it is lost, with your password "
            "and a recovery code).",
            headers=NO_STORE,
        )
    wait = auth.locked_for(user)
    if wait:
        raise _too_many(wait)
    if auth.verify_password(body.password, user.password_hash) and auth.check_second_factor(
        db, user, body.code, None if body.code else body.recovery_code
    ):
        auth.record_success(user)
        how = "password and code" if body.code else "password and recovery code"
        auth.mark_confirmed(db.get(AuthSession, who.session_id), how)
        access_log.record(
            db, "confirmed", request=request, username=user.username, detail=how,
            session_id=who.session_id,
        )  # fmt: skip
        db.commit()
        return _confirm_state(db, who)
    auth.record_failure(user)
    access_log.record(
        db, "reauth_failed", request=request, username=user.username,
        detail="confirming with the password", session_id=who.session_id,
    )  # fmt: skip
    db.commit()
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Wrong password or code.", headers=NO_STORE)


@router.post("/api/auth/confirm/passkey/begin", dependencies=[Depends(require_auth_on)])
def confirm_passkey_begin(
    request: Request,
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    response.headers.update(NO_STORE)
    try:
        out = passkeys.login_begin(db, request, purpose="confirm", user_id=who.user_id)
    except passkeys.PasskeyProblem as exc:
        raise _passkey_problem(db, exc) from exc
    db.commit()
    return out


@router.post("/api/auth/confirm/passkey/complete", dependencies=[Depends(require_auth_on)])
def confirm_passkey_complete(
    body: PasskeyCompleteIn,
    request: Request,
    response: Response,
    who: auth.Identity = Depends(browser_identity),
    db: Session = Depends(get_session),
):
    response.headers.update(NO_STORE)
    try:
        user, passkey = passkeys.login_complete(db, body.handle, body.credential, purpose="confirm")
        if user.id != who.user_id:
            raise passkeys.PasskeyProblem(401, "That passkey belongs to another user.")
    except passkeys.PasskeyProblem as exc:
        access_log.record(
            db, "reauth_failed", request=request, username=who.username,
            detail=f"confirming with a passkey: {exc}"[:200], session_id=who.session_id,
        )  # fmt: skip
        raise _passkey_problem(db, exc) from exc
    how = f"passkey “{passkey.name}”"
    auth.mark_confirmed(db.get(AuthSession, who.session_id), how)
    access_log.record(
        db, "confirmed", request=request, username=user.username, detail=how,
        session_id=who.session_id,
    )  # fmt: skip
    db.commit()
    return _confirm_state(db, who)
