"""What the sign-in tests share: a clock the tests move, the sign-in switched on, an enrollment
and a sign-in done the way the pages do them."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.services import auth

SETUP = "TEST-SETU-PCOD-E234"
USER = "ana"
PASSWORD = "a long enough password"
T0 = 1_900_000_000.0  # 2030-03-17, far from any real "now"


class Clock:
    """Drives both clocks of the sign-in: the authenticator's seconds and the database's UTC."""

    def __init__(self) -> None:
        self.t = T0

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.t, UTC).replace(tzinfo=None)

    def code(self, secret: str, steps: int = 0) -> str:
        return auth.totp_code(secret, auth.totp_step(self.t) + steps)

    def fresh_code(self, secret: str) -> str:
        """The code of the next 30-second step: a code is good once, so each sign-in waits."""
        self.advance(auth.TOTP_PERIOD)
        return self.code(secret)


@pytest.fixture
def clock(monkeypatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(auth, "unix_time", lambda: c.t)
    monkeypatch.setattr(auth, "utcnow", c.now)
    return c


@pytest.fixture
def key_file(monkeypatch, tmp_path) -> Path:
    """Where this test's key file goes (made by the first enrollment), apart from any database."""
    path = tmp_path / "keys" / "kronos.key"
    monkeypatch.setenv("KRONOS_SECRET_KEY_FILE", str(path))
    return path


@pytest.fixture
def auth_on(monkeypatch, clock, key_file):
    monkeypatch.setenv("KRONOS_AUTH", "on")
    monkeypatch.setenv("KRONOS_SETUP_CODE", SETUP)
    monkeypatch.setattr(auth, "SCRYPT_N", 2**10)  # a real scrypt, cheaper: tests sign in a lot
    auth.forget_setup_code()
    auth.forget_strangers()
    yield
    auth.forget_setup_code()
    auth.forget_strangers()


@dataclass
class Enrolled:
    secret: str
    recovery_codes: list[str] = field(default_factory=list)


def csrf(client) -> dict:
    return {"X-CSRF-Token": client.cookies.get("kronos_csrf", "")}


def enroll(client, clock: Clock, username: str = USER, password: str = PASSWORD) -> Enrolled:
    body = {"setup_code": SETUP, "username": username, "password": password}
    r = client.post("/api/auth/setup/begin", json=body)
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = client.post(
        "/api/auth/setup/complete", json={**body, "secret": secret, "code": clock.code(secret)}
    )
    assert r.status_code == 200, r.text
    return Enrolled(secret=secret, recovery_codes=r.json()["recovery_codes"])


def login(client, clock: Clock, secret: str, **overrides):
    body = {"username": USER, "password": PASSWORD, "code": clock.fresh_code(secret)}
    body.update(overrides)
    return client.post("/api/auth/login", json={k: v for k, v in body.items() if v is not None})


def confirm(client, clock: Clock, secret: str, *, key=None, recovery_code: str | None = None):
    """Confirm it's you in this browser, as Settings does before a delicate change: with a passkey
    (``key``, a webauthn_kit.SoftKey), with the password and a recovery code, or else with the
    password and the next authenticator code."""
    if key is not None:
        begun = client.post("/api/auth/confirm/passkey/begin", headers=csrf(client))
        assert begun.status_code == 200, begun.text
        return client.post(
            "/api/auth/confirm/passkey/complete",
            json={"handle": begun.json()["handle"], "credential": key.get(begun.json())},
            headers=csrf(client),
        )
    body = {"password": PASSWORD}
    if recovery_code:
        body["recovery_code"] = recovery_code
    else:
        body["code"] = clock.fresh_code(secret)
    return client.post("/api/auth/confirm", json=body, headers=csrf(client))


def make_token(client, clock: Clock, secret: str, name: str = "cli", scope: str = "read_write"):
    """Confirm, then make a CLI token; the answer (with the token) as JSON."""
    assert confirm(client, clock, secret).status_code == 200
    r = client.post("/api/auth/tokens", json={"name": name, "scope": scope}, headers=csrf(client))
    assert r.status_code == 201, r.text
    return r.json()
