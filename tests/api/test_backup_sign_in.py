"""Backups and the sign-in: what a backup carries, what a restore refuses, who stays signed in.

* A backup carries no sign-in data: no user, password hash, authenticator secret (sealed or not),
  key, session, CLI token or recovery code.
* A restore refuses a file that carries any — it never brings in who may sign in. On another
  machine, you enroll there yourself.
* A restore signs every browser out and revokes every CLI token (its caller's too), in the same
  transaction as the data; the enrollment stays. A restore that fails signs nobody out.

Before: a restore left every session and token alive on top of the replaced data, and quietly
ignored sign-in keys in a file. The tests marked "Before" fail on that Kronos.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from app.main import app
from app.models import AuthApiToken, AuthRecoveryCode, AuthSession, AuthUser, WorkEntry
from app.schemas import SIGN_IN_KEY
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.api.auth_kit import PASSWORD, SETUP, csrf, enroll, login, make_token


def _count(db_session, model) -> int:
    db_session.expire_all()
    return db_session.scalar(select(func.count()).select_from(model))


def _keys(doc, prefix=""):
    """Every key of a JSON document, with its path."""
    if isinstance(doc, dict):
        for k, v in doc.items():
            yield f"{prefix}{k}", k
            yield from _keys(v, f"{prefix}{k}.")
    elif isinstance(doc, list):
        for item in doc:
            yield from _keys(item, prefix)


def _token(client, clock, kit, scope="read_write") -> dict:
    return make_token(client, clock, kit.secret, name=f"t-{scope}", scope=scope)


def _bearer(token: dict) -> dict:
    return {"Authorization": f"Bearer {token['token']}"}


@pytest.fixture
def seeded(client, db_session):
    """A Kronos with every kind of data a backup holds (the sample data), sign-in off."""
    assert client.post("/api/data/seed").status_code == 200
    return client


# ── what a backup is ─────────────────────────────────────────────────────────────────────────


class TestTheBackupItself:
    def test_no_key_of_a_real_backup_looks_like_sign_in_data(self, seeded):
        """The refusal below must never hit a backup Kronos wrote: every key of a full one."""
        backup = seeded.get("/api/backup").json()
        assert backup["entries"] and backup["freelance_blocks"]
        hits = [path for path, key in _keys(backup) if SIGN_IN_KEY.search(key)]
        assert hits == []
        assert seeded.post("/api/restore", json=backup).status_code == 200

    @pytest.mark.usefixtures("auth_on")
    def test_nothing_of_the_sign_in_is_in_it(self, client, clock, db_session, key_file):
        kit = enroll(client, clock)
        rw, ro = _token(client, clock, kit), _token(client, clock, kit, "read")
        db_session.add(WorkEntry(date=date(2026, 4, 14), day_type="work"))
        db_session.commit()
        text = client.get("/api/backup").text
        user = db_session.scalar(select(AuthUser))
        forbidden = [
            kit.secret,
            user.totp_secret,  # the sealed form too
            user.password_hash,
            key_file.read_text().strip(),
            client.cookies["kronos_session"],
            client.cookies["kronos_csrf"],
            rw["token"],
            ro["token"],
            rw["prefix"],
            *kit.recovery_codes,
            "v1:",
            "scrypt$",
            "kronos_pat_",
        ]
        assert [f for f in forbidden if f in text] == []
        assert [p for p, k in _keys(json.loads(text)) if SIGN_IN_KEY.search(k)] == []


# ── what a restore refuses ───────────────────────────────────────────────────────────────────


FOREIGN = [
    {"auth_users": [{"username": "mallory", "password_hash": "scrypt$..."}]},
    {"users": [{"username": "mallory"}]},
    {"totp_secret": "JBSWY3DPEHPK3PXP"},
    {"sessions": [{"token_hash": "x"}]},
    {"api_tokens": [{"token_hash": "x", "scope": "read_write"}]},
    {"recovery_codes": ["aaaaa-bbbbb"]},
    {"settings_extra_ignored": 1, "settings": {"daily_target_hours": 8, "password": "hunter2"}},
]


class TestAFileWithSignInData:
    @pytest.mark.parametrize("extra", FOREIGN)
    def test_is_refused_whole(self, seeded, db_session, extra):
        """Before: such keys were quietly ignored and the rest restored."""
        backup = seeded.get("/api/backup").json()
        before = _count(db_session, WorkEntry)
        if "settings" in extra:
            backup["settings"] = {**backup["settings"], **extra["settings"]}
        else:
            backup.update(extra)
        r = seeded.post("/api/restore", json={**backup, "entries": []})
        assert r.status_code == 422
        assert "sign-in data" in json.dumps(r.json())
        assert _count(db_session, WorkEntry) == before  # nothing was wiped

    @pytest.mark.usefixtures("auth_on")
    def test_is_refused_with_the_sign_in_on_too_and_nobody_is_signed_out(
        self, client, clock, db_session
    ):
        enroll(client, clock)
        backup = client.get("/api/backup").json()
        r = client.post(
            "/api/restore", json={**backup, "auth_users": [{"username": "mallory"}]},
            headers=csrf(client),
        )  # fmt: skip
        assert r.status_code == 422
        assert client.get("/api/entries").status_code == 200
        assert _count(db_session, AuthUser) == 1


# ── what a restore does to who is signed in ──────────────────────────────────────────────────


@pytest.mark.usefixtures("auth_on")
class TestARestoreSignsEveryoneOut:
    def test_every_browser_and_every_token(self, client, clock, db_session):
        """Before: the other browsers and the tokens stayed signed in on the restored data."""
        kit = enroll(client, clock)
        phone = TestClient(app)
        login(phone, clock, kit.secret)
        rw, ro = _token(client, clock, kit), _token(client, clock, kit, "read")
        backup = client.get("/api/backup").json()

        r = client.post("/api/restore", json=backup, headers=csrf(client))
        assert r.status_code == 200
        assert r.json() == {
            "restored_entries": 0,
            "closed_sessions": 2,  # this browser and the phone
            "revoked_tokens": 2,
            "signed_out": True,
        }
        cleared = [c for c in r.headers.get_list("set-cookie") if "Max-Age=0" in c]
        assert {c.split("=", 1)[0] for c in cleared} == {"kronos_session", "kronos_csrf"}
        for browser in (client, phone):
            assert browser.get("/api/entries").status_code == 401
        for token in (rw, ro):
            assert TestClient(app).get("/api/entries", headers=_bearer(token)).status_code == 401
        assert _count(db_session, AuthSession) == 0 and _count(db_session, AuthApiToken) == 0

    def test_the_enrollment_stays(self, client, clock, db_session):
        kit = enroll(client, clock)
        sealed = db_session.scalar(select(AuthUser.totp_secret))
        backup = client.get("/api/backup").json()
        client.post("/api/restore", json=backup, headers=csrf(client))
        db_session.expire_all()
        assert _count(db_session, AuthUser) == 1
        assert db_session.scalar(select(AuthUser.totp_secret)) == sealed  # same phone, same app
        assert _count(db_session, AuthRecoveryCode) == 10
        assert login(client, clock, kit.secret).status_code == 200  # in again, as before

    def test_a_token_that_restores_revokes_itself(self, client, clock):
        kit = enroll(client, clock)
        rw = _token(client, clock, kit)
        cli = TestClient(app, headers=_bearer(rw))
        backup = cli.get("/api/backup").json()
        r = cli.post("/api/restore", json=backup)
        assert r.status_code == 200 and r.json()["revoked_tokens"] == 1
        assert cli.get("/api/entries").status_code == 401

    def test_a_read_only_token_cannot_restore(self, client, clock, db_session):
        kit = enroll(client, clock)
        ro = _token(client, clock, kit, "read")
        backup = client.get("/api/backup").json()
        r = TestClient(app).post("/api/restore", json=backup, headers=_bearer(ro))
        assert r.status_code == 403
        assert _count(db_session, AuthSession) == 1

    def test_a_failed_restore_signs_nobody_out(self, client, clock, db_session):
        """The data and the sign-out are one transaction: a restore refused halfway (after its
        deletes) rolls back both."""
        enroll(client, clock)
        db_session.add(
            WorkEntry(date=date(2026, 4, 14), day_type="work", start_time="09:00", end_time="17:00")
        )
        db_session.commit()
        backup = client.get("/api/backup").json()
        twins = [
            {"id": 1, "name": "Bank", "currency": "EUR", "kind": "bank"},
            {"id": 2, "name": "bank", "currency": "EUR", "kind": "bank"},
        ]
        r = client.post("/api/restore", json={**backup, "accounts": twins}, headers=csrf(client))
        assert r.status_code == 422 and "share a name" in r.text
        assert client.get("/api/entries").status_code == 200
        assert _count(db_session, AuthSession) == 1
        assert _count(db_session, WorkEntry) == 1


@pytest.mark.usefixtures("auth_on")
class TestAnotherMachine:
    def test_you_enroll_there_before_any_restore(self, client, clock, db_session):
        """A backup from a machine where "ana" signs in, restored on one where nobody does yet:
        the restore is refused until somebody enrolls here, and brings no user with it."""
        ana = TestClient(app)
        enroll(ana, clock)  # the first machine (same database in a test; the file is what counts)
        ana.post("/api/entries", headers=csrf(ana), json={
            "date": "2026-04-14", "day_type": "work", "start_time": "09:00", "end_time": "17:00",
        })  # fmt: skip
        backup = ana.get("/api/backup").json()
        assert backup["entries"]
        # the second machine: nobody enrolled
        db_session.execute(AuthSession.__table__.delete())
        db_session.execute(AuthRecoveryCode.__table__.delete())
        db_session.execute(AuthUser.__table__.delete())
        db_session.commit()
        fresh = TestClient(app)
        assert fresh.post("/api/restore", json=backup).status_code == 401
        body = {"setup_code": SETUP, "username": "bob", "password": PASSWORD}
        secret = fresh.post("/api/auth/setup/begin", json=body).json()["secret"]
        clock.advance(30)
        r = fresh.post(
            "/api/auth/setup/complete", json={**body, "secret": secret, "code": clock.code(secret)}
        )
        assert r.status_code == 200
        assert fresh.post("/api/restore", json=backup, headers=csrf(fresh)).status_code == 200
        db_session.expire_all()
        assert [u.username for u in db_session.scalars(select(AuthUser))] == ["bob"]
        assert _count(db_session, WorkEntry) == 1


class TestWithTheSignInOff:
    def test_leftover_sessions_and_tokens_go_too(self, client, db_session):
        """Rows left from a time the sign-in was on would come back to life when it is turned
        on again: a restore clears them whatever the switch says, and sets no cookie."""
        user = AuthUser(username="ana", password_hash="scrypt$x", totp_secret="v1:x:y:z")
        db_session.add(user)
        db_session.flush()
        from app.services import auth

        auth.create_session(db_session, user, "ua", "1.2.3.4")
        auth.create_api_token(db_session, user, "old", "read_write")
        db_session.commit()
        r = client.post("/api/restore", json=client.get("/api/backup").json())
        assert r.json() == {
            "restored_entries": 0,
            "closed_sessions": 1,
            "revoked_tokens": 1,
            "signed_out": False,
        }
        assert "set-cookie" not in r.headers
        assert _count(db_session, AuthSession) == 0 and _count(db_session, AuthApiToken) == 0
        assert _count(db_session, AuthUser) == 1
