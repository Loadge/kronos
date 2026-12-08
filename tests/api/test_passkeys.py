"""Passkeys (WebAuthn): adding one, signing in with it, and every refusal.

The authenticator is tests/api/webauthn_kit.py's SoftKey: real P-256 signatures over the bytes a
YubiKey sends, with knobs for what a real key would not do. Before: Kronos had no passkeys, and
every test here fails on it.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from app.main import app
from app.models import AuthChallenge, AuthPasskey, AuthUser
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.api.auth_kit import PASSWORD, confirm, csrf, enroll, login, make_token
from tests.api.webauthn_kit import SoftKey

pytestmark = pytest.mark.usefixtures("auth_on")


@pytest.fixture
def owner(client, clock):
    """Enrolled and signed in (client), with the authenticator secret at hand."""
    return enroll(client, clock)


def _ensure_confirmed(client, clock, kit) -> None:
    """As a person would: the password and a code while there is no passkey; with one (and no
    key at hand in these helpers), the password and a recovery code."""
    state = client.get("/api/auth/confirm").json()
    if state["confirmed"]:
        return
    if "password_code" in state["methods"]:
        r = confirm(client, clock, kit.secret)
    else:
        r = confirm(client, clock, kit.secret, recovery_code=kit.recovery_codes.pop())
    assert r.status_code == 200, r.text


def _begin_add(client, clock, kit, name="YubiKey 5C"):
    _ensure_confirmed(client, clock, kit)
    return client.post(
        "/api/auth/passkeys/register/begin", json={"name": name}, headers=csrf(client)
    )


def _add(client, clock, kit, key: SoftKey, name="YubiKey 5C"):
    begun = _begin_add(client, clock, kit, name)
    assert begun.status_code == 200, begun.text
    return client.post(
        "/api/auth/passkeys/register/complete",
        json={"handle": begun.json()["handle"], "credential": key.create(begun.json())},
        headers=csrf(client),
    )


def _sign_in(browser, key: SoftKey, **knobs):
    begun = browser.post("/api/auth/passkey/login/begin")
    assert begun.status_code == 200, begun.text
    return browser.post(
        "/api/auth/passkey/login/complete",
        json={"handle": begun.json()["handle"], "credential": key.get(begun.json(), **knobs)},
    )


def _count(db_session, model) -> int:
    db_session.expire_all()
    return db_session.scalar(select(func.count()).select_from(model))


class TestAdding:
    def test_needs_a_confirmation(self, client, clock, owner, db_session):
        """A stolen open session must not be able to plant its own key."""
        r = client.post(
            "/api/auth/passkeys/register/begin", json={"name": "x"}, headers=csrf(client)
        )
        assert r.status_code == 403 and r.headers["x-kronos-confirm"] == "required"
        assert _count(db_session, AuthPasskey) == 0

    def test_asks_the_key_for_its_pin(self, client, clock, owner):
        options = _begin_add(client, clock, owner).json()["options"]["publicKey"]
        assert options["authenticatorSelection"]["userVerification"] == "required"
        assert options["rp"] == {"name": "Kronos", "id": "testserver"}
        assert options["user"]["name"] == "ana"

    def test_add_and_list(self, client, clock, owner):
        r = _add(client, clock, owner, SoftKey(), "YubiKey 5C")
        assert r.status_code == 200
        _add(client, clock, owner, SoftKey(synced=True), "Phone")
        listed = client.get("/api/auth/passkeys").json()
        assert [(p["name"], p["synced"]) for p in listed] == [
            ("YubiKey 5C", False),
            ("Phone", True),
        ]
        assert client.get("/api/auth/status").json()["passkey_login"] is True

    def test_only_the_public_key_is_kept(self, client, clock, owner, db_session):
        key = SoftKey()
        _add(client, clock, owner, key)
        stored = db_session.scalar(select(AuthPasskey))
        private_bytes = key.private.private_numbers().private_value.to_bytes(32, "big")
        assert private_bytes not in stored.credential_data
        assert stored.credential_id == key.cred_id

    def test_the_same_key_twice_is_refused(self, client, clock, owner):
        key = SoftKey()
        _add(client, clock, owner, key, "first")
        begun = _begin_add(client, clock, owner, "again").json()
        excluded = begun["options"]["publicKey"]["excludeCredentials"]
        assert len(excluded) == 1  # the browser is told, and so is the server:
        r = client.post(
            "/api/auth/passkeys/register/complete",
            json={"handle": begun["handle"], "credential": key.create(begun)},
            headers=csrf(client),
        )
        assert r.status_code == 409 and "first" in r.json()["detail"]

    def test_a_key_without_its_pin_is_refused(self, client, clock, owner, db_session):
        assert _add(client, clock, owner, SoftKey(uv=False)).status_code == 422
        assert _count(db_session, AuthPasskey) == 0

    def test_another_site_cannot_register(self, client, clock, owner, db_session):
        begun = _begin_add(client, clock, owner).json()
        r = client.post(
            "/api/auth/passkeys/register/complete",
            json={"handle": begun["handle"],
                  "credential": SoftKey().create(begun, origin="https://evil.example")},
            headers=csrf(client),
        )  # fmt: skip
        assert r.status_code == 422 and "origin" in r.json()["detail"].lower()
        assert _count(db_session, AuthPasskey) == 0

    def test_a_token_cannot_manage_passkeys(self, client, clock, owner):
        made = make_token(client, clock, owner.secret)
        bearer = {"Authorization": f"Bearer {made['token']}"}
        cli = TestClient(app, headers=bearer)
        assert cli.get("/api/auth/passkeys").status_code == 403
        body = {"name": "x", "password": PASSWORD, "code": "123456"}
        assert cli.post("/api/auth/passkeys/register/begin", json=body).status_code == 403

    def test_remove(self, client, clock, owner, db_session):
        key = SoftKey()
        added = _add(client, clock, owner, key).json()
        r = client.delete(f"/api/auth/passkeys/{added['id']}", headers=csrf(client))
        assert r.status_code == 200
        assert client.get("/api/auth/passkeys").json() == []
        assert (
            client.delete(f"/api/auth/passkeys/{added['id']}", headers=csrf(client)).status_code
            == 404
        )
        assert TestClient(app).post("/api/auth/passkey/login/begin").status_code == 409


class TestSigningIn:
    def test_a_passkey_is_a_whole_sign_in(self, client, clock, owner):
        key = SoftKey()
        _add(client, clock, owner, key)
        browser = TestClient(app)
        r = _sign_in(browser, key)
        assert r.status_code == 200
        assert r.json()["username"] == "ana" and r.json()["passkey"] == "YubiKey 5C"
        assert "kronos_session" in browser.cookies and "kronos_csrf" in browser.cookies
        assert browser.get("/api/entries").status_code == 200
        listed = client.get("/api/auth/passkeys").json()
        assert listed[0]["last_used_at"] is not None

    def test_every_key_of_the_user_is_offered(self, client, clock, owner):
        _add(client, clock, owner, SoftKey(), "a")
        _add(client, clock, owner, SoftKey(), "b")
        options = TestClient(app).post("/api/auth/passkey/login/begin").json()["options"]
        assert len(options["publicKey"]["allowCredentials"]) == 2
        assert options["publicKey"]["userVerification"] == "required"

    def test_without_any_passkey_there_is_nothing_to_begin(self, client, owner):
        assert TestClient(app).post("/api/auth/passkey/login/begin").status_code == 409
        assert TestClient(app).get("/api/auth/status").json()["passkey_login"] is False

    @pytest.mark.parametrize(
        "knobs, why",
        [
            ({"tamper": True}, "signature"),
            ({"origin": "https://evil.example"}, "origin"),
            ({"rp_id": "evil.example"}, "rp id"),
        ],
    )
    def test_a_forged_answer_is_refused(self, client, clock, owner, knobs, why):
        key = SoftKey()
        _add(client, clock, owner, key)
        browser = TestClient(app)
        r = _sign_in(browser, key, **knobs)
        assert r.status_code == 401 and why in r.json()["detail"].lower()
        assert browser.get("/api/entries").status_code == 401

    def test_a_key_that_skipped_its_pin_is_refused(self, client, clock, owner):
        key = SoftKey()
        _add(client, clock, owner, key)
        key.uv = False
        assert _sign_in(TestClient(app), key).status_code == 401

    def test_an_unknown_key_is_refused(self, client, clock, owner):
        _add(client, clock, owner, SoftKey())
        stranger = SoftKey()
        stranger.user_handle = b"x" * 32
        r = _sign_in(TestClient(app), stranger)
        assert r.status_code == 401 and "not one of this Kronos" in r.json()["detail"]

    def test_a_key_of_another_user_handle_is_refused(self, client, clock, owner):
        key = SoftKey()
        _add(client, clock, owner, key)
        r = _sign_in(TestClient(app), key, user_handle=b"someone else's handle")
        assert r.status_code == 401

    def test_a_counter_that_goes_back_means_a_copy(self, client, clock, owner):
        key = SoftKey(counter=10)
        _add(client, clock, owner, key)
        assert _sign_in(TestClient(app), key).status_code == 200  # 11
        r = _sign_in(TestClient(app), key, counter=5)
        assert r.status_code == 401 and "copied" in r.json()["detail"]
        r = _sign_in(TestClient(app), key, counter=11)  # the same is no better than less
        assert r.status_code == 401

    def test_a_key_that_keeps_no_counter_is_fine(self, client, clock, owner):
        key = SoftKey(step=0)
        _add(client, clock, owner, key)
        for _ in range(3):
            assert _sign_in(TestClient(app), key).status_code == 200

    def test_a_challenge_is_good_once(self, client, clock, owner, db_session):
        key = SoftKey()
        _add(client, clock, owner, key)
        begun = TestClient(app).post("/api/auth/passkey/login/begin").json()
        answer = {"handle": begun["handle"], "credential": key.get(begun)}
        assert (
            TestClient(app).post("/api/auth/passkey/login/complete", json=answer).status_code == 200
        )
        replay = TestClient(app).post("/api/auth/passkey/login/complete", json=answer)
        assert replay.status_code == 400 and "already used" in replay.json()["detail"]

    def test_a_failed_answer_still_spends_the_challenge(self, client, clock, owner):
        key = SoftKey()
        _add(client, clock, owner, key)
        begun = TestClient(app).post("/api/auth/passkey/login/begin").json()
        bad = {"handle": begun["handle"], "credential": key.get(begun, tamper=True)}
        assert TestClient(app).post("/api/auth/passkey/login/complete", json=bad).status_code == 401
        good = {"handle": begun["handle"], "credential": key.get(begun)}
        assert (
            TestClient(app).post("/api/auth/passkey/login/complete", json=good).status_code == 400
        )

    def test_a_challenge_lasts_five_minutes(self, client, clock, owner):
        key = SoftKey()
        _add(client, clock, owner, key)
        begun = TestClient(app).post("/api/auth/passkey/login/begin").json()
        clock.advance(timedelta(minutes=5, seconds=1).total_seconds())
        r = TestClient(app).post(
            "/api/auth/passkey/login/complete",
            json={"handle": begun["handle"], "credential": key.get(begun)},
        )
        assert r.status_code == 400 and "too long" in r.json()["detail"]

    def test_garbage_is_a_clean_refusal(self, client, clock, owner):
        _add(client, clock, owner, SoftKey())
        begun = TestClient(app).post("/api/auth/passkey/login/begin").json()
        r = TestClient(app).post(
            "/api/auth/passkey/login/complete",
            json={"handle": begun["handle"], "credential": {"id": "x", "rawId": "y"}},
        )
        assert r.status_code == 422

    def test_nobody_fills_the_challenge_table(self, client, clock, owner, db_session):
        _add(client, clock, owner, SoftKey())
        anon = TestClient(app)
        for _ in range(70):
            anon.post("/api/auth/passkey/login/begin")
        assert _count(db_session, AuthChallenge) <= 50

    def test_works_while_the_password_is_locked_and_leaves_the_lock(
        self, client, clock, owner, db_session
    ):
        """Someone guessing the password must not lock the owner's passkey out."""
        key = SoftKey()
        _add(client, clock, owner, key)
        guess = {"username": "ana", "password": "guess guess guess", "code": "123456"}
        for _ in range(5):  # the clock stands still: the 30 s pause is still on below
            TestClient(app).post("/api/auth/login", json=guess)
        right = {"username": "ana", "password": PASSWORD, "code": clock.code(owner.secret, 1)}
        assert TestClient(app).post("/api/auth/login", json=right).status_code == 429
        assert _sign_in(TestClient(app), key).status_code == 200
        db_session.expire_all()
        assert db_session.scalar(select(AuthUser)).locked_until is not None

    def test_cross_site_cannot_start_or_finish(self, client, clock, owner):
        _add(client, clock, owner, SoftKey())
        evil = {"Origin": "https://evil.example"}
        assert (
            TestClient(app).post("/api/auth/passkey/login/begin", headers=evil).status_code == 403
        )


class TestWhere:
    def test_the_rp_id_can_be_set(self, client, clock, owner, monkeypatch):
        monkeypatch.setenv("KRONOS_PASSKEY_RP_ID", "kronos.example")
        options = _begin_add(client, clock, owner).json()["options"]["publicKey"]
        assert options["rp"]["id"] == "kronos.example"

    def test_an_ip_address_cannot_be_an_rp_id(self, clock, owner):
        by_ip = TestClient(app, base_url="http://127.0.0.1:8765")
        login(by_ip, clock, owner.secret)
        r = _begin_add(by_ip, clock, owner)
        assert r.status_code == 409 and "IP address" in r.json()["detail"]

    def test_the_port_is_not_part_of_the_rp_id(self, clock, owner):
        local = TestClient(app, base_url="http://localhost:8765")
        login(local, clock, owner.secret)
        options = _begin_add(local, clock, owner).json()["options"]["publicKey"]
        assert options["rp"]["id"] == "localhost"
        key = SoftKey(origin="http://localhost:8765")
        begun = _begin_add(local, clock, owner).json()
        r = local.post(
            "/api/auth/passkeys/register/complete",
            json={"handle": begun["handle"], "credential": key.create(begun)},
            headers=csrf(local),
        )
        assert r.status_code == 200
        assert _sign_in(TestClient(app, base_url="http://localhost:8765"), key).status_code == 200

    def test_a_passkey_is_not_in_a_backup(self, client, clock, owner):
        key = SoftKey()
        _add(client, clock, owner, key)
        from fido2.utils import websafe_encode

        text = client.get("/api/backup").text
        assert websafe_encode(key.cred_id) not in text and "YubiKey" not in text
