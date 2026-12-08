"""The access log (Settings → Access log, ``GET /api/auth/events``): who came in, when, from
where, with which browser — and every refusal with its reason. Before: there was none, and every
test here fails on that Kronos."""

from __future__ import annotations

from datetime import timedelta

import pytest
from app.main import app
from app.models import AuthEvent
from app.services import access_log
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.api.auth_kit import SETUP, USER, confirm, csrf, enroll, login, make_token

pytestmark = pytest.mark.usefixtures("auth_on")
FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"


@pytest.fixture
def owner(client, clock):
    return enroll(client, clock)


def _events(client, **params) -> list[dict]:
    r = client.get("/api/auth/events", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _kinds(client) -> list[str]:
    return [e["kind"] for e in _events(client)]


class TestWhoCameIn:
    def test_the_enrollment_and_its_sign_in(self, client, owner):
        events = _events(client)
        assert [e["kind"] for e in events] == ["sign_in", "enrolled"]
        assert events[0]["detail"] == "enrollment" and events[0]["this_session"] is True
        assert events[0]["ip"] == "testclient" and events[0]["label"] == "Signed in"
        assert events[0]["at"].endswith("Z") and events[0]["ok"] is True

    def test_a_sign_in_with_its_browser_and_address(self, client, clock, owner):
        firefox = TestClient(app, headers={"User-Agent": FIREFOX})
        login(firefox, clock, owner.secret)
        latest = _events(client)[0]
        assert latest["kind"] == "sign_in" and latest["detail"] == "password and code"
        assert latest["user_agent"] == FIREFOX and latest["username"] == USER
        assert latest["this_session"] is False  # another device's

    def test_a_recovery_code_sign_in_says_how_many_are_left(self, client, clock, owner):
        login(
            TestClient(app), clock, owner.secret, code=None, recovery_code=owner.recovery_codes[0]
        )
        assert _events(client)[0]["detail"] == "recovery code (9 left)"


class TestRefusalsAreExplained:
    @pytest.mark.parametrize(
        "override, why",
        [
            ({"username": "mallory"}, "unknown user name"),
            ({"password": "not it at all"}, "wrong password"),
            ({"code": "000000"}, "right password, wrong code"),
            ({"code": None, "recovery_code": "aaaaa-bbbbb"}, "right password, wrong recovery code"),
            ({"code": None}, "right password, no code"),
        ],
    )
    def test_each_refusal_says_why(self, client, clock, owner, override, why):
        if override.get("code") == "000000" and clock.code(owner.secret, 1) == "000000":
            pytest.skip("the real code is 000000 this step")
        login(TestClient(app), clock, owner.secret, **override)
        latest = _events(client)[0]
        assert latest["kind"] == "sign_in_failed" and latest["ok"] is False
        assert latest["detail"] == why
        assert latest["username"] == override.get("username", USER)

    def test_the_pause_is_noted_and_tries_while_paused_are_one_line(self, client, clock, owner):
        guess = {"username": USER, "password": "guess guess guess", "code": "123456"}
        for _ in range(5):
            TestClient(app).post("/api/auth/login", json=guess)
        assert _events(client)[0]["detail"] == "wrong password · paused 30 s"
        for _ in range(4):  # the clock stands still: still paused
            assert TestClient(app).post("/api/auth/login", json=guess).status_code == 429
        blocked = [e for e in _events(client) if e["kind"] == "sign_in_blocked"]
        assert len(blocked) == 1 and blocked[0]["count"] == 4

    def test_wrong_setup_codes_are_noted_as_one_line(self, client, clock):
        body = {"setup_code": "WRONG-CODE", "username": "x", "password": "a long password"}
        for _ in range(3):
            assert client.post("/api/auth/setup/begin", json=body).status_code == 403
        kit = enroll(client, clock)
        refused = [e for e in _events(client) if e["kind"] == "setup_refused"]
        assert len(refused) == 1 and refused[0]["count"] == 3
        assert kit.secret

    def test_a_failed_confirmation_is_noted(self, client, clock, owner):
        body = {"password": "wrong password", "code": "123456"}
        client.post("/api/auth/confirm", json=body, headers=csrf(client))
        latest = _events(client)[0]
        assert latest["kind"] == "reauth_failed"
        assert latest["detail"] == "confirming with the password"

    def test_a_confirmation_is_noted_with_how(self, client, clock, owner):
        confirm(client, clock, owner.secret)
        latest = _events(client)[0]
        assert latest["kind"] == "confirmed" and latest["detail"] == "password and code"


class TestThePasswordIsKnown:
    def test_a_right_password_with_a_wrong_code_raises_the_flag(self, client, clock, owner):
        assert client.get("/api/auth/status").json()["password_known"] == 0
        login(TestClient(app), clock, owner.secret, code="000000")
        login(TestClient(app), clock, owner.secret, code="111111")
        assert client.get("/api/auth/status").json()["password_known"] == 2

    def test_a_new_password_lowers_it(self, client, clock, owner):
        login(TestClient(app), clock, owner.secret, code="000000")
        clock.advance(1)
        assert confirm(client, clock, owner.secret).status_code == 200
        body = {"new_password": "a brand new passphrase"}
        assert client.post("/api/auth/password", json=body, headers=csrf(client)).status_code == 200
        assert client.get("/api/auth/status").json()["password_known"] == 0

    def test_failures_since_the_last_visit(self, client, clock, owner):
        for _ in range(2):
            login(TestClient(app), clock, owner.secret, password="nope nope nope")
        r = login(TestClient(app), clock, owner.secret)
        assert r.json()["failures_since_last_sign_in"] == 2
        assert (
            login(TestClient(app), clock, owner.secret).json()["failures_since_last_sign_in"] == 0
        )


class TestEverythingThatOpensOrCloses:
    def test_the_lifecycle(self, client, clock, owner):
        phone = TestClient(app)
        login(phone, clock, owner.secret)
        theirs = phone.get("/api/auth/status").json()["session_id"]
        client.delete(f"/api/auth/sessions/{theirs}", headers=csrf(client))
        made = make_token(client, clock, owner.secret, name="bot", scope="read")
        client.delete(f"/api/auth/tokens/{made['id']}", headers=csrf(client))
        client.post("/api/auth/recovery-codes", headers=csrf(client))  # still confirmed
        client.post("/api/auth/logout", headers=csrf(client))
        login(client, clock, owner.secret)
        client.post("/api/auth/sessions/close-all", json={}, headers=csrf(client))
        login(client, clock, owner.secret)
        assert _kinds(client)[:10] == [
            "sign_in",
            "sessions_closed_all",
            "sign_in",
            "sign_out",
            "recovery_codes_renewed",
            "token_revoked",
            "token_created",
            "confirmed",
            "session_closed",
            "sign_in",
        ]
        details = {e["kind"]: e["detail"] for e in _events(client)}
        assert details["token_created"] == "bot (read only)"
        assert details["token_revoked"] == "bot"

    def test_a_token_s_use_once_an_hour(self, client, clock, owner):
        made = make_token(client, clock, owner.secret, name="bot", scope="read")
        cli = TestClient(app, headers={"Authorization": f"Bearer {made['token']}"})
        for _ in range(5):
            cli.get("/api/entries")
        used = [e for e in _events(client) if e["kind"] == "token_used"]
        assert len(used) == 1 and used[0]["detail"] == "bot (read only)"
        clock.advance(timedelta(minutes=61).total_seconds())
        cli.get("/api/entries")
        assert len([e for e in _events(client) if e["kind"] == "token_used"]) == 2

    def test_a_restore_is_noted(self, client, clock, owner):
        backup = client.get("/api/backup").json()
        client.post("/api/restore", json=backup, headers=csrf(client))
        login(client, clock, owner.secret)
        restore = next(e for e in _events(client) if e["kind"] == "restore_signed_out")
        assert "1 session(s) closed" in restore["detail"]


class TestReadingTheLog:
    def test_pages_newest_first(self, client, clock, owner):
        for _ in range(4):
            login(TestClient(app), clock, owner.secret)
        everything = _events(client)
        first = _events(client, limit=3)
        assert first == everything[:3]
        rest = _events(client, limit=3, before=first[-1]["id"])
        assert rest == everything[3:6]

    def test_failures_only(self, client, clock, owner):
        login(TestClient(app), clock, owner.secret, password="no no no no no")
        failures = _events(client, failures=True)
        assert [e["kind"] for e in failures] == ["sign_in_failed"]

    def test_only_a_signed_in_browser_reads_it(self, client, clock, owner):
        assert TestClient(app).get("/api/auth/events").status_code == 401
        made = make_token(client, clock, owner.secret)
        bearer = {"Authorization": f"Bearer {made['token']}"}
        assert TestClient(app).get("/api/auth/events", headers=bearer).status_code == 403

    def test_what_a_stranger_typed_is_kept_short(self, client, clock, owner):
        TestClient(app, headers={"User-Agent": "x" * 900}).post(
            "/api/auth/login", json={"username": "m" * 64, "password": "p", "code": "1"}
        )
        latest = _events(client)[0]
        assert len(latest["user_agent"]) == 200 and len(latest["username"]) == 64

    def test_it_is_not_in_a_backup(self, client, clock, owner):
        login(TestClient(app), clock, owner.secret, password="a very wrong one")
        text = client.get("/api/backup").text
        assert "sign_in_failed" not in text and "testclient" not in text


class TestKeepingItSmall:
    def test_old_lines_go(self, client, clock, owner, db_session, monkeypatch):
        monkeypatch.setenv("KRONOS_ACCESS_LOG_DAYS", "30")
        clock.advance(timedelta(days=31).total_seconds())
        access_log.reset_prune_clock()
        login(TestClient(app), clock, owner.secret)  # the next line prunes
        db_session.expire_all()
        kinds = [e.kind for e in db_session.scalars(select(AuthEvent))]
        assert kinds == ["sign_in"]

    def test_the_row_cap(self, client, clock, owner, db_session, monkeypatch):
        monkeypatch.setattr(access_log, "MAX_ROWS", 3)
        for _ in range(5):
            login(TestClient(app), clock, owner.secret, password="nope nope nope")
            clock.advance(31)
        access_log.reset_prune_clock()
        login(TestClient(app), clock, owner.secret)
        db_session.expire_all()
        assert db_session.scalar(select(func.count()).select_from(AuthEvent)) <= 4

    def test_setup_noise_from_one_place_is_one_line(self, client, clock):
        body = {"setup_code": "NOPE", "username": "x", "password": "a long password"}
        for _ in range(30):
            client.post("/api/auth/setup/begin", json=body)
        assert enroll(client, clock).secret
        assert sum(1 for e in _events(client) if e["kind"] == "setup_refused") == 1
        assert SETUP  # the right code still worked


class TestThisDevice:
    def test_a_reused_session_id_is_not_this_device(self, client, clock, owner):
        """SQLite may hand a new session the id of a deleted one: the old lines stay another's."""
        client.post("/api/auth/logout", headers=csrf(client))  # session 1 goes
        login(client, clock, owner.secret)  # and its id may come back
        events = _events(client)
        assert events[0]["kind"] == "sign_in" and events[0]["this_session"] is True
        assert [e["this_session"] for e in events[1:]] == [False] * (len(events) - 1)
