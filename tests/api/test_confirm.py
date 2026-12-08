"""Confirming it's you before a delicate change, with the strongest way you have.

The delicate changes — new recovery codes, a new password, adding or removing a passkey, making a
CLI token — answer 403 (``X-Kronos-Confirm: required``) unless this browser confirmed in the last
few minutes. With a passkey, only a passkey confirms (or, for a lost key, the password and a
recovery code); without one, the password and an authenticator code do.

Before: the password and a code confirmed everything, passkeys or not, so someone who phished
them could lock the owner out. The tests marked "Before" fail on that Kronos.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from app.main import app
from fastapi.testclient import TestClient

from tests.api.auth_kit import PASSWORD, confirm, csrf, enroll, login
from tests.api.webauthn_kit import SoftKey

pytestmark = pytest.mark.usefixtures("auth_on")

DELICATE = [
    ("POST", "/api/auth/recovery-codes", None),
    ("POST", "/api/auth/password", {"new_password": "a brand new passphrase"}),
    ("POST", "/api/auth/passkeys/register/begin", {"name": "key"}),
    ("POST", "/api/auth/tokens", {"name": "bot", "scope": "read"}),
]


@pytest.fixture
def owner(client, clock):
    return enroll(client, clock)


def _state(client) -> dict:
    r = client.get("/api/auth/confirm")
    assert r.status_code == 200
    return r.json()


def _add_passkey(client, clock, owner) -> SoftKey:
    """Confirm (password and code: no passkey yet), add a key, and let the window lapse."""
    assert confirm(client, clock, owner.secret).status_code == 200
    key = SoftKey()
    begun = client.post(
        "/api/auth/passkeys/register/begin", json={"name": "YubiKey"}, headers=csrf(client)
    ).json()
    r = client.post(
        "/api/auth/passkeys/register/complete",
        json={"handle": begun["handle"], "credential": key.create(begun)},
        headers=csrf(client),
    )
    assert r.status_code == 200
    clock.advance(timedelta(minutes=6).total_seconds())
    return key


class TestTheGate:
    @pytest.mark.parametrize("method, path, body", DELICATE)
    def test_each_delicate_change_asks_first(self, client, owner, method, path, body):
        r = client.request(method, path, json=body, headers=csrf(client))
        assert r.status_code == 403
        assert r.headers["x-kronos-confirm"] == "required"
        assert "Confirm it's you" in r.json()["detail"]

    @pytest.mark.parametrize("method, path, body", DELICATE)
    def test_then_goes_through(self, client, clock, owner, method, path, body):
        assert confirm(client, clock, owner.secret).status_code == 200
        r = client.request(method, path, json=body, headers=csrf(client))
        assert r.status_code in (200, 201), r.text

    def test_removing_a_passkey_asks_too(self, client, clock, owner):
        _add_passkey(client, clock, owner)
        pid = client.get("/api/auth/passkeys").json()[0]["id"]
        r = client.delete(f"/api/auth/passkeys/{pid}", headers=csrf(client))
        assert r.status_code == 403 and r.headers["x-kronos-confirm"] == "required"

    def test_signing_in_is_not_confirming(self, client, clock, owner):
        other = TestClient(app)
        login(other, clock, owner.secret)
        assert _state(other)["confirmed"] is False

    def test_the_window_is_a_few_minutes(self, client, clock, owner):
        assert confirm(client, clock, owner.secret).status_code == 200
        state = _state(client)
        assert state["confirmed"] is True and state["with"] == "password and code"
        clock.advance(timedelta(minutes=4, seconds=50).total_seconds())
        assert _state(client)["confirmed"] is True
        clock.advance(20)
        assert _state(client)["confirmed"] is False
        r = client.post("/api/auth/recovery-codes", headers=csrf(client))
        assert r.status_code == 403

    def test_the_window_can_be_set(self, client, clock, owner, monkeypatch):
        monkeypatch.setenv("KRONOS_CONFIRM_MINUTES", "1")
        confirm(client, clock, owner.secret)
        clock.advance(61)
        assert _state(client)["confirmed"] is False

    def test_it_belongs_to_this_browser(self, client, clock, owner):
        other = TestClient(app)
        login(other, clock, owner.secret)
        confirm(other, clock, owner.secret)
        assert _state(other)["confirmed"] is True
        assert _state(client)["confirmed"] is False

    def test_a_cli_token_cannot_confirm(self, client, clock, owner):
        confirm(client, clock, owner.secret)
        made = client.post(
            "/api/auth/tokens", json={"name": "t", "scope": "read_write"}, headers=csrf(client)
        ).json()
        cli = TestClient(app, headers={"Authorization": f"Bearer {made['token']}"})
        body = {"password": PASSWORD, "code": clock.fresh_code(owner.secret)}
        assert cli.post("/api/auth/confirm", json=body).status_code == 403


class TestWithoutAPasskey:
    def test_the_password_and_a_code(self, client, clock, owner):
        assert _state(client)["methods"] == ["password_code", "password_recovery"]
        assert confirm(client, clock, owner.secret).status_code == 200

    def test_wrong_answers(self, client, clock, owner):
        body = {"password": "not it at all", "code": clock.fresh_code(owner.secret)}
        assert client.post("/api/auth/confirm", json=body, headers=csrf(client)).status_code == 403
        body = {"password": PASSWORD, "code": "12"}
        assert client.post("/api/auth/confirm", json=body, headers=csrf(client)).status_code == 403
        body = {"password": PASSWORD}
        assert client.post("/api/auth/confirm", json=body, headers=csrf(client)).status_code == 403
        assert _state(client)["confirmed"] is False

    def test_wrong_answers_count_toward_the_pause(self, client, clock, owner):
        for _ in range(5):
            body = {"password": "wrong password", "code": "123456"}
            client.post("/api/auth/confirm", json=body, headers=csrf(client))
        body = {"password": PASSWORD, "code": clock.code(owner.secret, 1)}
        assert client.post("/api/auth/confirm", json=body, headers=csrf(client)).status_code == 429

    def test_a_recovery_code_is_spent(self, client, clock, owner):
        code = owner.recovery_codes[0]
        assert confirm(client, clock, owner.secret, recovery_code=code).status_code == 200
        assert _state(client)["with"] == "password and recovery code"
        clock.advance(400)
        assert confirm(client, clock, owner.secret, recovery_code=code).status_code == 403

    def test_an_authenticator_code_is_spent_too(self, client, clock, owner):
        code = clock.fresh_code(owner.secret)
        body = {"password": PASSWORD, "code": code}
        assert client.post("/api/auth/confirm", json=body, headers=csrf(client)).status_code == 200
        other = TestClient(app)
        login(other, clock, owner.secret)
        assert other.post("/api/auth/confirm", json=body, headers=csrf(other)).status_code == 403


class TestWithAPasskey:
    def test_only_the_passkey_or_a_recovery_code(self, client, clock, owner):
        """Before: a phished password and code could still renew the codes and lock you out."""
        _add_passkey(client, clock, owner)
        assert _state(client)["methods"] == ["passkey", "password_recovery"]
        r = confirm(client, clock, owner.secret)  # the password and an authenticator code
        assert r.status_code == 403 and "passkey" in r.json()["detail"]
        assert _state(client)["confirmed"] is False
        assert client.post("/api/auth/recovery-codes", headers=csrf(client)).status_code == 403

    def test_the_passkey_confirms(self, client, clock, owner):
        key = _add_passkey(client, clock, owner)
        r = confirm(client, clock, owner.secret, key=key)
        assert r.status_code == 200
        assert r.json()["with"] == "passkey “YubiKey”"
        assert client.post("/api/auth/recovery-codes", headers=csrf(client)).status_code == 200

    def test_a_lost_passkey_is_replaced_with_a_recovery_code(self, client, clock, owner):
        """The way back: the password and a recovery code, then remove the lost key."""
        _add_passkey(client, clock, owner)  # and then it is lost
        r = confirm(client, clock, owner.secret, recovery_code=owner.recovery_codes[1])
        assert r.status_code == 200
        pid = client.get("/api/auth/passkeys").json()[0]["id"]
        assert client.delete(f"/api/auth/passkeys/{pid}", headers=csrf(client)).status_code == 200
        clock.advance(400)
        assert _state(client)["methods"] == ["password_code", "password_recovery"]
        assert confirm(client, clock, owner.secret).status_code == 200

    def test_a_forged_passkey_answer_confirms_nothing(self, client, clock, owner):
        key = _add_passkey(client, clock, owner)
        begun = client.post("/api/auth/confirm/passkey/begin", headers=csrf(client)).json()
        r = client.post(
            "/api/auth/confirm/passkey/complete",
            json={"handle": begun["handle"], "credential": key.get(begun, tamper=True)},
            headers=csrf(client),
        )
        assert r.status_code == 401
        assert _state(client)["confirmed"] is False
        latest = client.get("/api/auth/events").json()[0]
        assert latest["kind"] == "reauth_failed" and "passkey" in latest["detail"]

    def test_a_confirm_challenge_is_not_a_sign_in(self, client, clock, owner):
        """The two ceremonies are kept apart: a confirmation's challenge cannot sign anyone in."""
        key = _add_passkey(client, clock, owner)
        begun = client.post("/api/auth/confirm/passkey/begin", headers=csrf(client)).json()
        stranger = TestClient(app)
        r = stranger.post(
            "/api/auth/passkey/login/complete",
            json={"handle": begun["handle"], "credential": key.get(begun)},
        )
        assert r.status_code == 400
        assert stranger.get("/api/entries").status_code == 401

    def test_a_sign_in_challenge_confirms_nothing(self, client, clock, owner):
        key = _add_passkey(client, clock, owner)
        begun = TestClient(app).post("/api/auth/passkey/login/begin").json()
        r = client.post(
            "/api/auth/confirm/passkey/complete",
            json={"handle": begun["handle"], "credential": key.get(begun)},
            headers=csrf(client),
        )
        assert r.status_code == 400
        assert _state(client)["confirmed"] is False

    def test_the_passkey_still_signs_in(self, client, clock, owner):
        key = _add_passkey(client, clock, owner)
        browser = TestClient(app)
        begun = browser.post("/api/auth/passkey/login/begin").json()
        r = browser.post(
            "/api/auth/passkey/login/complete",
            json={"handle": begun["handle"], "credential": key.get(begun)},
        )
        assert r.status_code == 200
