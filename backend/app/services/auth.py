"""The sign-in: passwords, authenticator codes, recovery codes, sessions and CLI tokens.

Everything here uses the standard library only (``hashlib.scrypt``, ``hmac``, ``secrets``):

* **Password** — scrypt (N=2^15, r=8, p=1: about 32 MiB and a fifth of a second per try), salted,
  stored as ``scrypt$N$r$p$salt$hash`` so the cost can be raised later without breaking old hashes.
* **Authenticator code** — TOTP as in RFC 6238 (SHA-1, 6 digits, 30 s), what every authenticator
  app speaks. A code one step early or late is accepted (clocks drift), and a step that was used
  once is never accepted again, so an overheard code cannot be replayed. Its secret is stored
  encrypted with a key kept outside the database (``secretbox``).
* **Recovery codes** — ten random codes shown once at enrollment, each good once, in place of the
  authenticator code. Stored as SHA-256 (they carry 50 bits of randomness: no slow hash needed).
* **Sessions** — a random token in an HttpOnly cookie, its SHA-256 in ``auth_sessions``; it ends
  after ``KRONOS_SESSION_DAYS`` or ``KRONOS_SESSION_IDLE_DAYS`` unused. Each has its own CSRF token.
* **CLI tokens** — ``kronos_pat_…``, stored as SHA-256, for the CLI and agents. Each is
  ``read`` (GETs, and the three POSTs that only compute) or ``read_write``, fixed when it is made.
* **Lockout** — five wrong sign-ins in a row are free; then each one locks the sign-in for 30 s,
  doubling up to 15 minutes. Kept on the user row, so a restart does not reset it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import sys
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app import config
from app.models import AuthApiToken, AuthRecoveryCode, AuthSession, AuthUser
from app.services import secretbox
from app.services.secretbox import KeyProblem

__all__ = ["KeyProblem"]  # the app maps it to a 503

# ── time ─────────────────────────────────────────────────────────────────────────────────────


def utcnow() -> datetime:
    """Naive UTC, like every other timestamp in the database. Tests move it with monkeypatch."""
    return datetime.now(UTC).replace(tzinfo=None)


def unix_time() -> float:
    """Seconds since the epoch, for the authenticator codes. Tests move it with monkeypatch."""
    return time.time()


# ── passwords ────────────────────────────────────────────────────────────────────────────────

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
_SCRYPT_MAXMEM = 128 * 1024 * 1024
PASSWORD_MIN = 10
PASSWORD_MAX = 256


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=_SCRYPT_MAXMEM,
        dklen=32,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time check of ``password`` against a ``hash_password`` string; False if bad."""
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=_SCRYPT_MAXMEM,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


_dummy_hash: str | None = None


def burn_password_check(password: str) -> None:
    """Spend the time of a real check: a wrong user name answers as slowly as a wrong password."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("kronos-dummy-password")
    verify_password(password, _dummy_hash)


def password_problem(password: str, username: str = "") -> str | None:
    """Why a new password is refused, or None. Length is what matters (NIST SP 800-63B)."""
    if len(password) < PASSWORD_MIN:
        return f"The password needs at least {PASSWORD_MIN} characters."
    if len(password) > PASSWORD_MAX:
        return f"The password can have at most {PASSWORD_MAX} characters."
    if username and password.strip().lower() == username.strip().lower():
        return "The password cannot be the user name."
    return None


USERNAME_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")


def username_problem(username: str) -> str | None:
    if not USERNAME_RE.match(username or ""):
        return "The user name takes 1 to 64 letters, digits, dots, dashes, underscores or @."
    return None


# ── authenticator codes (TOTP, RFC 6238) ─────────────────────────────────────────────────────

TOTP_PERIOD = 30
TOTP_DIGITS = 6
TOTP_WINDOW = 1  # steps accepted either side of now
ISSUER = "Kronos"


def new_totp_secret() -> str:
    """160 random bits in base32 without padding, as authenticator apps expect."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _secret_bytes(secret_b32: str) -> bytes:
    cleaned = secret_b32.strip().replace(" ", "").upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))


def totp_code(secret_b32: str, step: int, digits: int = TOTP_DIGITS) -> str:
    """The code of one 30-second step (RFC 4226 truncation over HMAC-SHA1)."""
    mac = hmac.new(_secret_bytes(secret_b32), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**digits).zfill(digits)


def totp_step(at: float | None = None) -> int:
    return int((unix_time() if at is None else at) // TOTP_PERIOD)


def match_totp(
    secret_b32: str, code: str, last_step: int | None, at: float | None = None
) -> int | None:
    """The step ``code`` belongs to (now ± one), or None. A step at or before ``last_step`` —
    one already used — never matches, so each code is good once."""
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(rf"\d{{{TOTP_DIGITS}}}", code):
        return None
    now_step = totp_step(at)
    found = None
    for step in range(now_step - TOTP_WINDOW, now_step + TOTP_WINDOW + 1):
        # every candidate is computed and compared, so the time taken says nothing
        if hmac.compare_digest(totp_code(secret_b32, step), code) and (
            last_step is None or step > last_step
        ):
            found = step
    return found


# ── the authenticator secret at rest ─────────────────────────────────────────────────────────


def ensure_key(db: Session) -> secretbox.Key:
    """The key to seal with: the configured one, or a new key file — but only while no secret is
    sealed yet. With sealed secrets and no key, making a new one would lock them away for good,
    so that is a KeyProblem instead."""
    key = secretbox.load_key()
    if key is not None:
        return key
    sealed = db.scalars(select(AuthUser.totp_secret)).all()
    if any(secretbox.is_sealed(v) for v in sealed):
        raise KeyProblem(
            "the key that encrypts the authenticator secret is missing "
            f"({secretbox.key_location()}); a new one would not open the stored secret."
        )
    return secretbox.create_key_file()


def seal_totp_secret(db: Session, secret_b32: str) -> str:
    return secretbox.seal(secret_b32, ensure_key(db))


def totp_secret_of(user: AuthUser) -> str:
    """The plain base32 secret. A value stored before the encryption existed is plain already
    (``seal_plaintext_secrets`` seals it at the next start)."""
    if not secretbox.is_sealed(user.totp_secret):
        return user.totp_secret
    return secretbox.unseal(user.totp_secret, secretbox.load_key())


def seal_plaintext_secrets(db: Session) -> int:
    """Seal every secret still stored in clear (enrolled before the encryption). Commits."""
    users = [
        u for u in db.scalars(select(AuthUser)).all() if not secretbox.is_sealed(u.totp_secret)
    ]
    if not users:
        return 0
    key = ensure_key(db)
    for user in users:
        user.totp_secret = secretbox.seal(user.totp_secret, key)
    db.commit()
    return len(users)


def key_report(db: Session) -> dict:
    """The state of the key against the stored secrets, for the log and ``auth_admin status``."""
    out: dict = {"location": secretbox.key_location(), "key_id": None, "problem": None}
    try:
        key = secretbox.load_key()
    except KeyProblem as exc:
        out["problem"] = str(exc)
        key = None
    if key is not None:
        out["key_id"] = key.key_id
        if key.source != "KRONOS_SECRET_KEY" and secretbox.file_too_open(Path(key.source)):
            out["warning"] = f"{key.source} can be read by other users: chmod 600 it"
    stored = db.scalars(select(AuthUser.totp_secret)).all()
    out["plain"] = sum(1 for v in stored if not secretbox.is_sealed(v))
    sealed_ids = {secretbox.key_id_of(v) for v in stored if secretbox.is_sealed(v)}
    out["sealed"] = len(stored) - out["plain"]
    if sealed_ids and out["problem"] is None:
        if key is None:
            out["problem"] = f"the key is missing ({out['location']})"
        elif sealed_ids != {key.key_id}:
            out["problem"] = (
                f"the key (id {key.key_id}) is not the one the secret was sealed with "
                f"(id {', '.join(sorted(i for i in sealed_ids if i))})"
            )
    return out


def otpauth_uri(secret_b32: str, username: str) -> str:
    label = quote(f"{ISSUER}:{username}", safe=":@")
    return (
        f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(ISSUER)}"
        f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD}"
    )


def qr_data_uri(text: str) -> str:
    """The QR code of ``text`` as an SVG ``data:`` URI (the page's CSP allows data: images)."""
    import segno  # noqa: PLC0415 — only the enrollment needs it

    return segno.make(text, error="m").svg_data_uri(scale=5, border=2, dark="#17140f", light="#fff")


# ── random secrets ───────────────────────────────────────────────────────────────────────────

RECOVERY_CODES = 10
_CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: read off paper without doubt
TOKEN_PREFIX = "kronos_pat_"


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_recovery_code() -> str:
    """``xxxxx-xxxxx``: ten characters of 31, about 50 bits."""
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
    return f"{raw[:5]}-{raw[5:]}"


def normalize_recovery_code(code: str) -> str:
    cleaned = re.sub(r"[\s-]", "", (code or "").lower())
    return f"{cleaned[:5]}-{cleaned[5:]}" if len(cleaned) == 10 else cleaned


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_api_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


# ── the one-time setup code ──────────────────────────────────────────────────────────────────
# Until somebody is enrolled, whoever opens Kronos first could enroll. The setup code closes that
# window: it is printed in the server's log (or fixed with KRONOS_SETUP_CODE), and /setup asks
# for it. It lives in this process only; a restart prints a new one.

_setup_lock = threading.Lock()
_setup_code: str | None = None
_SETUP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _normalize_setup_code(code: str) -> str:
    return re.sub(r"[\s-]", "", (code or "").upper())


SETUP_CODE_MIN = 12
_weak_code_warned = False


def setup_code(announce: bool = True) -> str:
    """The code /setup asks for: ``KRONOS_SETUP_CODE`` or a random ``XXXX-XXXX-XXXX-XXXX``
    (80 bits) made once per process and printed to the log the first time it is made.

    A fixed code shorter than 12 characters (dashes and spaces not counted) could be guessed:
    it is ignored, with a warning in the log, and a random one is used instead."""
    global _setup_code, _weak_code_warned
    fixed = config.auth_setup_code_override()
    if len(_normalize_setup_code(fixed)) >= SETUP_CODE_MIN:
        return fixed
    if fixed and not _weak_code_warned:
        _weak_code_warned = True
        print(
            f"Kronos: KRONOS_SETUP_CODE is shorter than {SETUP_CODE_MIN} characters and is "
            "ignored; a random setup code is used instead.",
            file=sys.stderr,
            flush=True,
        )
    with _setup_lock:
        if _setup_code is None:
            raw = "".join(secrets.choice(_SETUP_ALPHABET) for _ in range(16))
            _setup_code = "-".join(raw[i : i + 4] for i in range(0, 16, 4))
            if announce:
                announce_setup_code(_setup_code)
        return _setup_code


def forget_setup_code() -> None:
    """After an enrollment: the code is spent; a later reset makes (and prints) a new one."""
    global _setup_code
    with _setup_lock:
        _setup_code = None


def setup_code_matches(candidate: str) -> bool:
    expected = _normalize_setup_code(setup_code())
    given = _normalize_setup_code(candidate)
    return bool(given) and hmac.compare_digest(given.encode(), expected.encode())


def announce_setup_code(code: str) -> None:
    line = "=" * 66
    print(
        f"\n{line}\n"
        " Kronos: the sign-in is ON and nobody is enrolled yet.\n"
        " Open /setup in your browser and type this one-time setup code:\n\n"
        f"     {code}\n\n"
        " It is only valid until the first enrollment, and a restart prints a new one.\n"
        f"{line}\n",
        file=sys.stderr,
        flush=True,
    )


# ── the user ─────────────────────────────────────────────────────────────────────────────────


def get_user(db: Session) -> AuthUser | None:
    return db.scalar(select(AuthUser).order_by(AuthUser.id).limit(1))


def is_enrolled(db: Session) -> bool:
    return (db.scalar(select(func.count()).select_from(AuthUser)) or 0) > 0


def replace_recovery_codes(db: Session, user: AuthUser) -> list[str]:
    """Ten new codes; the old ones (used or not) stop working. Returns them in clear, once."""
    db.execute(delete(AuthRecoveryCode).where(AuthRecoveryCode.user_id == user.id))
    codes = [new_recovery_code() for _ in range(RECOVERY_CODES)]
    db.add_all(AuthRecoveryCode(user_id=user.id, code_hash=sha256_hex(c)) for c in codes)
    return codes


def recovery_codes_left(db: Session, user: AuthUser) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(AuthRecoveryCode)
            .where(AuthRecoveryCode.user_id == user.id, AuthRecoveryCode.used_at.is_(None))
        )
        or 0
    )


def use_recovery_code(db: Session, user: AuthUser, code: str) -> bool:
    """Spend one unused code that matches; False when none does."""
    wanted = sha256_hex(normalize_recovery_code(code))
    row = db.scalar(
        select(AuthRecoveryCode).where(
            AuthRecoveryCode.user_id == user.id,
            AuthRecoveryCode.code_hash == wanted,
            AuthRecoveryCode.used_at.is_(None),
        )
    )
    if row is None:
        return False
    # Spent only if still unspent in the database: of two requests that read the same
    # unused code, the second finds no row to update.
    now = utcnow()
    spent = db.execute(
        update(AuthRecoveryCode)
        .where(AuthRecoveryCode.id == row.id, AuthRecoveryCode.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    ).rowcount
    if not spent:
        return False
    row.used_at = now
    return True


def check_second_factor(
    db: Session, user: AuthUser, code: str | None, recovery_code: str | None
) -> bool:
    """The authenticator code (spending its step) or else a recovery code (spending it)."""
    if code:
        step = match_totp(totp_secret_of(user), code, user.totp_last_step)
        if step is None:
            return False
        # The step is spent only if no other request spent it (or a later one) since this
        # one read the user: a code is good once, even for two requests at the same time.
        spent = db.execute(
            update(AuthUser)
            .where(
                AuthUser.id == user.id,
                or_(AuthUser.totp_last_step.is_(None), AuthUser.totp_last_step < step),
            )
            .values(totp_last_step=step)
            .execution_options(synchronize_session=False)
        ).rowcount
        if not spent:
            return False
        user.totp_last_step = step
        return True
    if recovery_code:
        return use_recovery_code(db, user, recovery_code)
    return False


# ── lockout ──────────────────────────────────────────────────────────────────────────────────

FREE_FAILURES = 5
LOCK_BASE_SECONDS = 30
LOCK_MAX_SECONDS = 15 * 60


def lock_seconds(failures: int) -> int:
    """How long the sign-in stays closed after ``failures`` wrong tries in a row."""
    if failures < FREE_FAILURES:
        return 0
    return min(LOCK_BASE_SECONDS * 2 ** (failures - FREE_FAILURES), LOCK_MAX_SECONDS)


def locked_for(user: AuthUser) -> int:
    """Seconds left on the lock (0 when open)."""
    if user.locked_until is None:
        return 0
    left = (user.locked_until - utcnow()).total_seconds()
    return max(int(left + 0.999), 0)


def record_failure(user: AuthUser) -> int:
    user.failed_logins = (user.failed_logins or 0) + 1
    seconds = lock_seconds(user.failed_logins)
    user.locked_until = utcnow() + timedelta(seconds=seconds) if seconds else None
    return seconds


def record_success(user: AuthUser) -> None:
    user.failed_logins = 0
    user.locked_until = None


# Wrong tries under a user name that is not the owner's have a pause of their own: someone
# who does not know the name can slow themselves down, never pause the owner's sign-in.
# Kept in memory (Kronos runs one process); a restart opens it.
_strangers = {"failures": 0, "until": None}
_strangers_lock = threading.Lock()


def stranger_locked_for() -> int:
    until = _strangers["until"]
    if until is None:
        return 0
    return max(int((until - utcnow()).total_seconds() + 0.999), 0)


def record_stranger_failure() -> int:
    with _strangers_lock:
        _strangers["failures"] += 1
        seconds = lock_seconds(_strangers["failures"])
        _strangers["until"] = utcnow() + timedelta(seconds=seconds) if seconds else None
    return seconds


def forget_strangers() -> None:
    with _strangers_lock:
        _strangers.update(failures=0, until=None)


# ── sessions ─────────────────────────────────────────────────────────────────────────────────

TOUCH_EVERY = timedelta(seconds=60)  # last_seen_at is written at most once a minute


def create_session(
    db: Session, user: AuthUser, user_agent: str | None, ip: str | None
) -> tuple[str, AuthSession]:
    """A new session (a new token every time: a sign-in never reuses an old cookie)."""
    token = new_session_token()
    now = utcnow()
    row = AuthSession(
        user_id=user.id,
        token_hash=sha256_hex(token),
        csrf_token=secrets.token_urlsafe(24),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=config.auth_session_days()),
        user_agent=(user_agent or "")[:200] or None,
        ip=(ip or "")[:64] or None,
    )
    db.add(row)
    db.flush()
    return token, row


def session_expired(row: AuthSession, now: datetime | None = None) -> bool:
    now = now or utcnow()
    idle = timedelta(days=config.auth_session_idle_days())
    return row.expires_at <= now or now - row.last_seen_at > idle


def find_session(db: Session, token: str | None) -> AuthSession | None:
    """The live session of a cookie's token; an expired one is deleted on the way."""
    if not token:
        return None
    row = db.scalar(select(AuthSession).where(AuthSession.token_hash == sha256_hex(token)))
    if row is None:
        return None
    now = utcnow()
    if session_expired(row, now):
        db.delete(row)
        db.commit()
        return None
    if now - row.last_seen_at >= TOUCH_EVERY:
        row.last_seen_at = now
        db.commit()
    return row


def close_sessions(db: Session, user_id: int, keep_id: int | None = None) -> int:
    stmt = delete(AuthSession).where(AuthSession.user_id == user_id)
    if keep_id is not None:
        stmt = stmt.where(AuthSession.id != keep_id)
    return db.execute(stmt).rowcount or 0


def purge_expired_sessions(db: Session) -> int:
    """Drop the sessions that ended (called on sign-in, so the table never grows unbounded)."""
    now = utcnow()
    idle_cut = now - timedelta(days=config.auth_session_idle_days())
    stmt = delete(AuthSession).where(
        (AuthSession.expires_at <= now) | (AuthSession.last_seen_at < idle_cut)
    )
    return db.execute(stmt).rowcount or 0


# ── "it's me": confirming for the delicate changes ─────────────────────────────────────────


def confirm_minutes() -> float:
    try:
        minutes = float(os.getenv("KRONOS_CONFIRM_MINUTES", "") or 5)
    except ValueError:
        return 5.0
    return minutes if minutes > 0 else 5.0


def is_confirmed(row: AuthSession | None) -> bool:
    """Whether this browser confirmed it's you in the last few minutes."""
    if row is None or row.confirmed_at is None:
        return False
    return utcnow() - row.confirmed_at < timedelta(minutes=confirm_minutes())


def mark_confirmed(row: AuthSession, how: str) -> None:
    row.confirmed_at = utcnow()
    row.confirmed_with = how[:40]


# ── CLI tokens ───────────────────────────────────────────────────────────────────────────────


TOKEN_SCOPES = ("read", "read_write")


def create_api_token(
    db: Session, user: AuthUser, name: str, scope: str
) -> tuple[str, AuthApiToken]:
    if scope not in TOKEN_SCOPES:
        raise ValueError(f"scope must be one of {TOKEN_SCOPES}")
    token = new_api_token()
    row = AuthApiToken(
        user_id=user.id,
        name=name,
        scope=scope,
        token_hash=sha256_hex(token),
        prefix=token[: len(TOKEN_PREFIX) + 4],
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    return token, row


TOKEN_LOG_EVERY = timedelta(hours=1)  # the access log notes a token's use at most once an hour


def use_api_token(db: Session, token: str | None) -> tuple[AuthApiToken | None, bool]:
    """The token's row (None if unknown), and whether this use is the first in an hour (the one
    the access log notes). Commits the new ``last_used_at`` at most once a minute."""
    if not token or not token.startswith(TOKEN_PREFIX):
        return None, False
    row = db.scalar(select(AuthApiToken).where(AuthApiToken.token_hash == sha256_hex(token)))
    if row is None:
        return None, False
    now = utcnow()
    first_in_hour = row.last_used_at is None or now - row.last_used_at >= TOKEN_LOG_EVERY
    if row.last_used_at is None or now - row.last_used_at >= TOUCH_EVERY:
        row.last_used_at = now
        db.commit()
    return row, first_in_hour


def find_api_token(db: Session, token: str | None) -> AuthApiToken | None:
    return use_api_token(db, token)[0]


# ── who is asking ────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Identity:
    """Who a request comes from, as the gate found out. ``kind`` is ``session`` or ``token``."""

    kind: str
    user_id: int
    username: str
    session_id: int | None = None
    csrf_token: str | None = None
    token_id: int | None = None
    token_name: str | None = None
    token_scope: str | None = None  # "read" or "read_write", for a token

    @property
    def read_only(self) -> bool:
        return self.kind == "token" and self.token_scope != "read_write"
