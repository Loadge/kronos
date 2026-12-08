"""The authenticator secret at rest: sealed in the database, under a key that is not there.

Before: ``auth_users.totp_secret`` held the base32 secret as it is, so a copy of kronos.db was
enough to make every future code. The first two tests fail on that Kronos.
"""

from __future__ import annotations

import os

import pytest
from app.main import app
from app.models import AuthUser
from app.services import auth, secretbox
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.api.auth_kit import PASSWORD, SETUP, USER, csrf, enroll, login

pytestmark = pytest.mark.usefixtures("auth_on")


def _dump(db_engine) -> str:
    """Every row of every table, as SQL text: what a stolen copy of the file would hold."""
    raw = db_engine.raw_connection()
    try:
        return "\n".join(raw.driver_connection.iterdump())
    finally:
        raw.close()


def _stored(db_session) -> str:
    db_session.expire_all()
    return db_session.scalar(select(AuthUser.totp_secret))


class TestSealed:
    def test_the_database_holds_no_readable_secret(self, client, clock, db_engine):
        kit = enroll(client, clock)
        dump = _dump(db_engine)
        assert kit.secret not in dump
        assert kit.secret.lower() not in dump.lower()

    def test_the_stored_value_is_sealed(self, client, clock, db_session):
        enroll(client, clock)
        stored = _stored(db_session)
        assert secretbox.is_sealed(stored), stored

    def test_the_key_is_not_in_the_database_either(self, client, clock, db_engine, key_file):
        enroll(client, clock)
        assert key_file.exists(), "the first enrollment makes the key file"
        assert key_file.read_text().strip() not in _dump(db_engine)
        if os.name == "posix":  # Windows has no mode bits
            assert key_file.stat().st_mode & 0o077 == 0

    def test_sign_in_works_through_the_seal(self, client, clock):
        kit = enroll(TestClient(app), clock)
        assert login(client, clock, kit.secret).status_code == 200

    def test_a_key_from_the_environment_makes_no_file(self, client, clock, db_session, key_file,
                                                       monkeypatch):  # fmt: skip
        text = secretbox.new_key_text()
        monkeypatch.setenv("KRONOS_SECRET_KEY", text)
        kit = enroll(client, clock)
        assert not key_file.exists()
        key = secretbox.load_key()
        assert secretbox.key_id_of(_stored(db_session)) == key.key_id
        assert login(TestClient(app), clock, kit.secret).status_code == 200


class TestWhenTheKeyIsNotThere:
    def test_a_missing_key_is_a_503_that_says_so(self, client, clock, key_file):
        kit = enroll(TestClient(app), clock)
        key_file.unlink()
        r = login(client, clock, kit.secret)
        assert r.status_code == 503
        assert "key" in r.json()["detail"] and "recovery code" in r.json()["detail"]
        assert not key_file.exists(), "a new key would never open the stored secret"

    def test_the_recovery_codes_still_open_the_door(self, client, clock, key_file):
        kit = enroll(TestClient(app), clock)
        key_file.unlink()
        r = login(client, clock, kit.secret, code=None, recovery_code=kit.recovery_codes[0])
        assert r.status_code == 200

    def test_the_503_does_not_tell_a_right_password_from_a_wrong_one(
        self, client, clock, key_file, db_session
    ):
        """With the key gone, every try with a code is the same 503, before the password is
        looked at: a 503 for the right password and a 401 for a wrong one would confirm the
        password without the second factor. Such a try counts as no failure."""
        kit = enroll(TestClient(app), clock)
        key_file.unlink()
        wrong = login(client, clock, kit.secret, password="not it at all")
        right = login(client, clock, kit.secret)
        assert (wrong.status_code, right.status_code) == (503, 503)
        assert wrong.json() == right.json()
        db_session.expire_all()
        assert db_session.scalar(select(AuthUser)).failed_logins == 0
        # without a code (a recovery code needs no key) a wrong password is just wrong
        bad = login(client, clock, kit.secret, code=None, password="not it", recovery_code="x")
        assert bad.status_code == 401

    def test_a_wrong_key_is_a_503_that_says_so(self, client, clock, key_file):
        kit = enroll(TestClient(app), clock)
        key_file.write_text(secretbox.new_key_text() + "\n")
        r = login(client, clock, kit.secret)
        assert r.status_code == 503 and "not the one" in r.json()["detail"]

    def test_confirming_with_a_code_says_so_too(self, client, clock, key_file):
        kit = enroll(client, clock)
        key_file.unlink()
        body = {"password": PASSWORD, "code": clock.fresh_code(kit.secret)}
        r = client.post("/api/auth/confirm", json=body, headers=csrf(client))
        assert r.status_code == 503
        # and a recovery code, which needs no key, still confirms
        body = {"password": PASSWORD, "recovery_code": kit.recovery_codes[0]}
        assert client.post("/api/auth/confirm", json=body, headers=csrf(client)).status_code == 200

    def test_an_enrollment_that_cannot_write_the_key_enrolls_nobody(
        self, client, clock, db_session, monkeypatch, tmp_path
    ):
        # under a regular file: no folder can be made there, not even by root (a path like
        # /nonexistent/... is only unwritable for an ordinary user)
        blocker = tmp_path / "a-file-not-a-folder"
        blocker.write_text("x")
        monkeypatch.setenv("KRONOS_SECRET_KEY_FILE", str(blocker / "keys" / "kronos.key"))
        body = {"setup_code": SETUP, "username": USER, "password": PASSWORD}
        secret = client.post("/api/auth/setup/begin", json=body).json()["secret"]
        r = client.post(
            "/api/auth/setup/complete", json={**body, "secret": secret, "code": clock.code(secret)}
        )
        assert r.status_code == 503 and "KRONOS_SECRET_KEY" in r.json()["detail"]
        db_session.expire_all()
        assert db_session.scalar(select(AuthUser)) is None
        assert not (blocker.parent / "keys").exists()


class TestASecretStoredBeforeTheSeal:
    def test_it_is_sealed_at_the_next_start(self, client, clock, db_session, key_file, capsys):
        """An enrollment made by the Kronos before this change, then a restart with this one."""
        secret = auth.new_totp_secret()
        db_session.add(
            AuthUser(username=USER, password_hash=auth.hash_password(PASSWORD), totp_secret=secret)
        )
        db_session.commit()
        with TestClient(app):  # a start: the lifespan runs
            pass
        stored = _stored(db_session)
        assert secretbox.is_sealed(stored) and secret not in stored
        assert "sealed 1 authenticator secret" in capsys.readouterr().err
        assert login(client, clock, secret).status_code == 200

    def test_it_still_signs_in_before_the_restart(self, client, clock, db_session):
        secret = auth.new_totp_secret()
        db_session.add(
            AuthUser(username=USER, password_hash=auth.hash_password(PASSWORD), totp_secret=secret)
        )
        db_session.commit()
        assert login(client, clock, secret).status_code == 200

    def test_a_start_with_the_key_missing_says_so_in_the_log(self, client, clock, key_file, capsys):
        enroll(TestClient(app), clock)
        key_file.unlink()
        capsys.readouterr()
        with TestClient(app):
            pass
        assert "WARNING" in capsys.readouterr().err
