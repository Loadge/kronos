"""Sign-in administration from the server's shell — the way back in when the browser cannot help.

Whoever can run a command on the host already holds the database file, so this asks for no
password. It works on the same database as the app (``KRONOS_DATA_DIR`` / ``DATABASE_URL``)::

    docker exec kronos python -m app.auth_admin status
    docker exec kronos python -m app.auth_admin close-sessions [--tokens]
    docker exec kronos python -m app.auth_admin reset --yes
    docker exec kronos python -m app.auth_admin new-key
    docker exec kronos python -m app.auth_admin rotate-key

    # outside Docker, from the repository root:
    PYTHONPATH=backend python -m app.auth_admin status

* ``status`` — is the sign-in on, who is enrolled, how many sessions, tokens and recovery codes.
* ``close-sessions`` — signs every browser out (``--tokens``: revokes the CLI tokens too). The
  same as "Close all sessions" in Settings, for when you cannot sign in to press it.
* ``reset --yes`` — forgets the enrollment (user, password, authenticator, recovery codes,
  sessions, tokens). The next visit to Kronos goes to /setup, with a new one-time setup code in
  the server's log. For a lost phone *and* lost recovery codes. Your hours are not touched.
* ``new-key`` — prints a new random key, for ``KRONOS_SECRET_KEY`` or a Docker secret.
* ``log [--limit N] [--failures]`` — the access log, for when you cannot open Settings. These
  commands write their own line into it ("Server command").
* ``rotate-key`` — seals the authenticator secret with a new key. With a key file: the new key is
  written beside it (``kronos.key.new``), the secret is re-sealed and committed, then the old file
  becomes ``kronos.key.old-<time>`` and the new one takes its place (the running server reads the
  key on each sign-in, so it follows at once). With ``KRONOS_SECRET_KEY``: give the new key in
  ``KRONOS_NEW_SECRET_KEY``; the secret is re-sealed, and you then set ``KRONOS_SECRET_KEY`` to it
  and restart.

Exit codes: 0 done · 1 refused (``reset`` without ``--yes``, a key problem) · 2 usage.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, func, select

from app import config
from app.database import SessionLocal
from app.models import AuthApiToken, AuthPasskey, AuthRecoveryCode, AuthSession, AuthUser
from app.services import access_log, auth, secretbox


def _count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


def _log(db, command: str, detail: str) -> None:
    """The admin's commands go into the access log too: the owner sees what the server did."""
    access_log.record(db, "server_command", username="server shell", detail=f"{command}: {detail}")


def cmd_log(db, limit: int, failures: bool) -> int:
    rows = access_log.page(db, limit=limit, failures_only=failures)
    for e in reversed(rows):
        times = f" ×{e.count}" if e.count > 1 else ""
        mark = " " if e.ok else "!"
        print(
            f"{mark} {e.at:%Y-%m-%d %H:%M:%S}  {access_log.LABELS.get(e.kind, e.kind):<28}"
            f"{times:<5} {e.username or '-':<14} {e.ip or '-':<16} {e.detail or ''}"
        )
    if not rows:
        print("the access log is empty")
    return 0


def cmd_status(db) -> int:
    user = auth.get_user(db)
    print(f"sign-in       {'ON' if config.auth_enabled() else 'off'} (KRONOS_AUTH)")
    if user is None:
        print("enrolled      nobody yet")
        return 0
    print(f"enrolled      {user.username} (since {user.created_at:%Y-%m-%d})")
    print(f"sessions      {_count(db, AuthSession)}")
    read_only = _count(db, AuthApiToken, AuthApiToken.scope == "read")
    print(f"cli tokens    {_count(db, AuthApiToken)} ({read_only} read-only)")
    left = _count(db, AuthRecoveryCode, AuthRecoveryCode.used_at.is_(None))
    print(f"recovery      {left} codes left")
    wait = auth.locked_for(user)
    if wait:
        print(f"locked        {wait} s more ({user.failed_logins} wrong tries in a row)")
    report = auth.key_report(db)
    key = f"id {report['key_id']}" if report["key_id"] else "none yet"
    print(f"key           {key} at {report['location']}")
    state = (
        "sealed" if report["sealed"] and not report["plain"] else "IN CLEAR (sealed at next start)"
    )
    print(f"secret        {state}")
    for word in ("problem", "warning"):
        if report.get(word):
            print(f"{word:<13} {report[word]}")
    return 1 if report.get("problem") else 0


def cmd_close_sessions(db, tokens: bool) -> int:
    closed = db.execute(delete(AuthSession)).rowcount or 0
    revoked = 0
    if tokens:
        revoked = db.execute(delete(AuthApiToken)).rowcount or 0
    _log(
        db,
        "close-sessions" + (" --tokens" if tokens else ""),
        f"{closed} session(s), {revoked} token(s)",
    )
    db.commit()
    print(f"closed {closed} session(s)" + (f", revoked {revoked} CLI token(s)" if tokens else ""))
    return 0


def cmd_reset(db, yes: bool) -> int:
    if not yes:
        print(
            "reset forgets the enrollment: password, authenticator, recovery codes, sessions "
            "and tokens. Your hours are kept. Run again with --yes to do it.",
            file=sys.stderr,
        )
        return 1
    # children first: never rely on the database's cascade
    for model in (AuthSession, AuthApiToken, AuthRecoveryCode, AuthPasskey, AuthUser):
        db.execute(delete(model))
    _log(db, "reset", "the enrollment was forgotten; the log is kept")
    db.commit()
    print("enrollment forgotten. Open Kronos: it asks for the setup code printed in the log.")
    if not config.auth_enabled():
        print("note: the sign-in is off (KRONOS_AUTH), so Kronos is open to the network as is.")
    return 0


def cmd_new_key() -> int:
    print(secretbox.new_key_text())
    return 0


def _write_new(path: Path, text: str) -> None:
    path.unlink(missing_ok=True)  # a leftover of a run cut short
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(text + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def cmd_rotate_key(db) -> int:
    try:
        key = secretbox.load_key()
        if key is None:
            print("no key to rotate: it is made with the first enrollment", file=sys.stderr)
            return 1
        users = list(db.scalars(select(AuthUser)).all())
        plain = {u.id: auth.totp_secret_of(u) for u in users}  # proves the key opens them
        new_env = os.getenv("KRONOS_NEW_SECRET_KEY", "").strip()
        if key.source == "KRONOS_SECRET_KEY":
            if not new_env:
                print(
                    "the key comes from KRONOS_SECRET_KEY. Make one with `new-key`, run "
                    "rotate-key with KRONOS_NEW_SECRET_KEY=<it>, then set KRONOS_SECRET_KEY to it "
                    "and restart.",
                    file=sys.stderr,
                )
                return 1
            new = secretbox.Key(secretbox.parse_key(new_env, "KRONOS_NEW_SECRET_KEY"), "new")
            for u in users:
                u.totp_secret = secretbox.seal(plain[u.id], new)
            _log(db, "rotate-key", f"new key id {new.key_id} (KRONOS_SECRET_KEY)")
            db.commit()
            print(
                f"sealed with the new key (id {new.key_id}). Now set KRONOS_SECRET_KEY to it and "
                "restart: until then the running server cannot open the secret."
            )
            return 0
        path = Path(key.source)
        new_key_text = secretbox.new_key_text()
        new = secretbox.Key(secretbox.parse_key(new_key_text, "the new key"), str(path))
        staged = path.with_name(path.name + ".new")
        _write_new(staged, new_key_text)
        for u in users:
            u.totp_secret = secretbox.seal(plain[u.id], new)
        _log(db, "rotate-key", f"new key id {new.key_id}")
        db.commit()
        old = path.with_name(f"{path.name}.old-{datetime.now(UTC):%Y%m%dT%H%M%SZ}")
        os.replace(path, old)
        os.replace(staged, path)
    except secretbox.KeyProblem as exc:
        print(f"rotate-key: {exc}", file=sys.stderr)
        return 1
    print(f"rotated: the key at {path} is new (id {new.key_id}); the old one is kept as {old}.")
    print("Back up the new key apart from the database, then delete the old file.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m app.auth_admin", description="Kronos sign-in administration."
    )
    sub = p.add_subparsers(dest="command", required=True, metavar="command")
    sub.add_parser("status", help="the sign-in at a glance")
    cs = sub.add_parser("close-sessions", help="sign every browser out")
    cs.add_argument("--tokens", action="store_true", help="revoke the CLI tokens too")
    rs = sub.add_parser("reset", help="forget the enrollment (lost phone and codes)")
    rs.add_argument("--yes", action="store_true", help="confirm")
    sub.add_parser("new-key", help="print a new random key (for KRONOS_SECRET_KEY)")
    lg = sub.add_parser("log", help="the access log, oldest first ('!' marks a refusal)")
    lg.add_argument("--limit", type=int, default=50)
    lg.add_argument("--failures", action="store_true", help="only the refusals")
    sub.add_parser("rotate-key", help="seal the authenticator secret with a new key")
    return p


def main(argv: list[str] | None = None, session_factory=SessionLocal) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "new-key":
        return cmd_new_key()
    db = session_factory()
    try:
        if args.command == "status":
            return cmd_status(db)
        if args.command == "close-sessions":
            return cmd_close_sessions(db, args.tokens)
        if args.command == "rotate-key":
            return cmd_rotate_key(db)
        if args.command == "log":
            return cmd_log(db, args.limit, args.failures)
        return cmd_reset(db, args.yes)
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
