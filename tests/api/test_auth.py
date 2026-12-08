"""The sign-in, through the HTTP API: off by default, then on.

With ``KRONOS_AUTH`` unset, Kronos must behave exactly as it always did: no login, no cookie,
every endpoint open. With it on: the gate, the enrollment (setup code, password, authenticator,
recovery codes), the sign-in with its lockout, CSRF and cross-site refusal, the sessions (one,
all), the CLI tokens, the password and recovery-code changes, and the promise that who may sign
in is never part of a backup, a restore or a wipe.

Several of these fail on the Kronos before the sign-in existed — the point of the change — and
say so in their docstring ("Before: ...").
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from app.main import app
from app.models import AuthApiToken, AuthRecoveryCode, AuthSession, AuthUser, WorkEntry
from app.services import auth
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.api.auth_kit import PASSWORD, SETUP, USER, confirm, csrf, enroll, login, make_token

HTML = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


def _count(db_session, model) -> int:
    db_session.expire_all()
    return db_session.scalar(select(func.count()).select_from(model))


# ── off by default ───────────────────────────────────────────────────────────────────────────


class TestOffByDefault:
    def test_everything_is_open_and_no_cookie_is_ever_set(self, client, work_body):
        for path, headers in [("/", HTML), ("/api/entries", {}), ("/api/config", {})]:
            r = client.get(path, headers=headers)
            assert r.status_code == 200, path
            assert "set-cookie" not in r.headers, path
        r = client.post("/api/entries", json=work_body())  # no CSRF token needed
        assert r.status_code == 201
        assert "set-cookie" not in r.headers
        assert not client.cookies

    def test_status_says_off(self, client):
        assert client.get("/api/auth/status").json() == {
            "enabled": False,
            "enrolled": False,
            "signed_in": False,
        }

    @pytest.mark.parametrize(
        "method, path",
        [
            ("POST", "/api/auth/login"),
            ("POST", "/api/auth/setup/begin"),
            ("GET", "/api/auth/sessions"),
            ("POST", "/api/auth/sessions/close-all"),
            ("GET", "/api/auth/tokens"),
        ],
    )
    def test_the_sign_in_endpoints_do_not_exist(self, client, method, path):
        r = client.request(method, path, json={})
        assert r.status_code == 404
        assert "KRONOS_AUTH" in r.json()["detail"]

    def test_the_pages_send_you_home(self, client):
        for page in ("/login", "/setup"):
            r = client.get(page, headers=HTML, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == "/"

    def test_the_page_has_no_security_card_until_the_status_says_so(self, client):
        # the card is in the template, behind x-if="auth.enabled", which stays false when off
        assert 'x-if="auth.enabled"' in client.get("/", headers=HTML).text


# ── the gate ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("auth_on")
class TestGate:
    @pytest.mark.parametrize(
        "method, path",
        [
            ("GET", "/api/entries"),
            ("GET", "/api/backup"),
            ("GET", "/api/config"),
            ("GET", "/api/dashboard"),
            ("GET", "/api/version"),
            ("GET", "/api/freelance/summary"),
            ("GET", "/api/export/csv"),
            ("GET", "/openapi.json"),
            ("POST", "/api/entries"),
            ("POST", "/api/restore"),
            ("DELETE", "/api/data"),
            ("PUT", "/api/config"),
        ],
    )
    def test_nobody_signed_in_gets_a_401(self, client, method, path):
        """Before: every one of these answered anybody who could reach the port."""
        r = client.request(method, path, json={})
        assert r.status_code == 401, path
        assert r.json() == {"detail": "Sign in first."}
        assert r.headers["www-authenticate"].startswith("Bearer")
        assert r.headers["cache-control"] == "no-store"

    def test_an_anonymous_wipe_wipes_nothing(self, client, db_session, work_body):
        """Before: ``DELETE /api/data`` from anyone on the network erased every logged day."""
        db_session.add(WorkEntry(date=__import__("datetime").date(2026, 4, 14), day_type="work"))
        db_session.commit()
        assert client.delete("/api/data").status_code == 401
        assert _count(db_session, WorkEntry) == 1

    def test_a_page_before_enrollment_goes_to_setup(self, client):
        r = client.get("/", headers=HTML, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/setup"
        assert (
            client.get("/login", headers=HTML, follow_redirects=False).headers["location"]
            == "/setup"
        )

    def test_a_page_after_enrollment_goes_to_login_and_remembers_where(self, client, clock):
        enroll(client, clock)
        fresh = TestClient(app)
        r = fresh.get("/timesheet?from=2026-01-01", headers=HTML, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/login?next=%2Ftimesheet%3Ffrom%3D2026-01-01"
        r = fresh.get("/", headers=HTML, follow_redirects=False)
        assert r.headers["location"] == "/login"
        # a wrong address is not revealed either: the gate answers before the 404
        r = fresh.get("/nope", headers=HTML, follow_redirects=False)
        assert r.status_code == 303

    @pytest.mark.parametrize(
        "path",
        [
            "/healthz",
            "/static/app.js",
            "/static/auth.js",
            "/static/styles.css",
            "/manifest.json",
            "/sw.js",
            "/robots.txt",
            "/api/auth/status",
            "/setup",
        ],
    )
    def test_what_stays_public(self, client, path):
        assert client.get(path, headers=HTML).status_code == 200, path

    def test_the_gate_keeps_the_security_headers(self, client):
        r = client.get("/api/entries")
        assert r.status_code == 401
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-frame-options"] == "DENY"

    def test_a_made_up_session_cookie_is_nobody(self, client, clock):
        enroll(TestClient(app), clock)
        client.cookies.set("kronos_session", "not-a-real-token")
        assert client.get("/api/entries").status_code == 401


# ── enrollment ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("auth_on")
class TestEnrollment:
    BODY = {"setup_code": SETUP, "username": USER, "password": PASSWORD}

    def test_the_setup_code_is_required(self, client):
        """Whoever reaches a fresh Kronos first must not be able to claim it."""
        r = client.post("/api/auth/setup/begin", json={**self.BODY, "setup_code": "WRONG"})
        assert r.status_code == 403
        assert "log" in r.json()["detail"]

    def test_the_setup_code_is_read_leniently(self, client):
        body = {**self.BODY, "setup_code": SETUP.lower().replace("-", " ")}
        assert client.post("/api/auth/setup/begin", json=body).status_code == 200

    @pytest.mark.parametrize(
        "field, value",
        [
            ("password", "short"),
            ("password", USER * 3),
            ("username", "has space"),
            ("username", ""),
        ],
    )
    def test_weak_or_bad_values_are_refused(self, client, field, value):
        if field == "password" and value == USER * 3:
            body = {**self.BODY, "username": value, "password": value}
        else:
            body = {**self.BODY, field: value}
        assert client.post("/api/auth/setup/begin", json=body).status_code == 422

    def test_begin_hands_out_a_secret_and_its_qr(self, client):
        out = client.post("/api/auth/setup/begin", json=self.BODY).json()
        assert len(auth._secret_bytes(out["secret"])) == 20
        assert out["otpauth_uri"].startswith(f"otpauth://totp/Kronos:{USER}?secret={out['secret']}")
        assert out["qr"].startswith("data:image/svg+xml")

    def test_begin_stores_nothing(self, client, db_session):
        client.post("/api/auth/setup/begin", json=self.BODY)
        assert _count(db_session, AuthUser) == 0

    def test_complete_needs_the_phone_to_have_the_secret(self, client, clock, db_session):
        secret = client.post("/api/auth/setup/begin", json=self.BODY).json()["secret"]
        body = {**self.BODY, "secret": secret, "code": "000000"}
        if clock.code(secret) == "000000":  # one chance in a million
            clock.advance(30)
        r = client.post("/api/auth/setup/complete", json=body)
        assert r.status_code == 422
        assert _count(db_session, AuthUser) == 0

    def test_complete_refuses_a_secret_that_is_not_one(self, client, clock):
        body = {**self.BODY, "secret": "!!!", "code": "123456"}
        assert client.post("/api/auth/setup/complete", json=body).status_code == 422

    def test_complete_enrolls_signs_in_and_shows_ten_codes_once(self, client, clock, db_session):
        kit = enroll(client, clock)
        assert len(kit.recovery_codes) == 10 == len(set(kit.recovery_codes))
        status = client.get("/api/auth/status").json()
        assert status["signed_in"] and status["username"] == USER
        assert status["recovery_codes_left"] == 10
        assert client.get("/api/entries").status_code == 200
        # what is kept: hashes, never the password or the codes as they are
        db_session.expire_all()
        user = db_session.scalar(select(AuthUser))
        assert user.password_hash.startswith("scrypt$") and PASSWORD not in user.password_hash
        stored = {c.code_hash for c in db_session.scalars(select(AuthRecoveryCode))}
        assert stored == {auth.sha256_hex(c) for c in kit.recovery_codes}
        status_text = client.get("/api/auth/status").text
        assert not any(code in status_text for code in kit.recovery_codes)

    def test_the_enrollment_cookies(self, client, clock):
        body = {**self.BODY}
        secret = client.post("/api/auth/setup/begin", json=body).json()["secret"]
        r = client.post(
            "/api/auth/setup/complete", json={**body, "secret": secret, "code": clock.code(secret)}
        )
        cookies = {c.split("=", 1)[0]: c.lower() for c in r.headers.get_list("set-cookie")}
        assert "httponly" in cookies["kronos_session"]
        assert "samesite=lax" in cookies["kronos_session"]
        assert "httponly" not in cookies["kronos_csrf"]  # the page reads it to echo it
        assert "secure" not in cookies["kronos_session"]  # plain http here (see TestCookies)

    def test_only_once(self, client, clock):
        enroll(client, clock)
        r = client.post("/api/auth/setup/begin", json=self.BODY)
        assert r.status_code == 409
        r = TestClient(app).get("/setup", headers=HTML, follow_redirects=False)
        assert r.headers["location"] == "/login"

    def test_the_setup_page(self, client):
        r = client.get("/setup", headers=HTML)
        assert r.status_code == 200
        assert "Setup code" in r.text and "/static/auth.js" in r.text
        assert r.headers["cache-control"] == "no-store"


# ── sign-in ──────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def enrolled(client, clock, auth_on):
    """Enrolled in one browser; ``client`` itself is left signed out."""
    kit = enroll(TestClient(app), clock)
    return kit


@pytest.mark.usefixtures("auth_on")
class TestLogin:
    def test_the_login_page(self, client, enrolled):
        r = client.get("/login?next=/timesheet", headers=HTML)
        assert r.status_code == 200
        assert 'data-next="/timesheet"' in r.text
        assert 'autocomplete="one-time-code"' in r.text

    @pytest.mark.parametrize(
        "bad",
        ["//evil.example", "https://evil.example", "/\\evil", "x", "/%09/evil.example",
         "/%0a/evil.example", "javascript:alert(1)"],
    )  # fmt: skip
    def test_next_never_leaves_the_site(self, client, enrolled, bad):
        assert 'data-next="/"' in client.get(f"/login?next={bad}", headers=HTML).text

    def test_a_good_sign_in(self, client, clock, enrolled):
        r = login(client, clock, enrolled.secret)
        assert r.status_code == 200
        assert r.json() == {
            "username": USER,
            "used_recovery_code": False,
            "recovery_codes_left": 10,
            "failures_since_last_sign_in": 0,
        }
        assert client.get("/api/entries").status_code == 200
        # signed in, the login page sends you on
        r = client.get("/login?next=/timesheet", headers=HTML, follow_redirects=False)
        assert r.headers["location"] == "/timesheet"

    def test_the_user_name_ignores_case_and_spaces(self, client, clock, enrolled):
        assert login(client, clock, enrolled.secret, username=" ANA ").status_code == 200

    @pytest.mark.parametrize(
        "override",
        [{"password": "wrong password!"}, {"username": "bob"}, {"code": "000000"}, {"code": None}],
    )
    def test_every_wrong_answer_looks_the_same(self, client, clock, enrolled, override):
        r = login(client, clock, enrolled.secret, **override)
        if override.get("code") == "000000" and clock.code(enrolled.secret) == "000000":
            pytest.skip("the real code is 000000 this step")
        assert r.status_code == 401
        assert r.json()["detail"] == "Wrong user name, password or code."
        assert "set-cookie" not in r.headers

    def test_a_code_is_good_once(self, client, clock, enrolled):
        """An overheard code cannot be replayed inside its 30 seconds."""
        code = clock.fresh_code(enrolled.secret)
        body = {"username": USER, "password": PASSWORD, "code": code}
        assert client.post("/api/auth/login", json=body).status_code == 200
        assert TestClient(app).post("/api/auth/login", json=body).status_code == 401

    def test_a_slow_phone_is_forgiven_one_step(self, client, clock, enrolled):
        clock.advance(300)
        late = clock.code(enrolled.secret, steps=-1)
        r = client.post(
            "/api/auth/login", json={"username": USER, "password": PASSWORD, "code": late}
        )
        assert r.status_code == 200
        very_late = clock.code(enrolled.secret, steps=-3)
        clock.advance(0)
        r = TestClient(app).post(
            "/api/auth/login", json={"username": USER, "password": PASSWORD, "code": very_late}
        )
        assert r.status_code == 401

    def test_a_recovery_code_works_once(self, client, clock, enrolled):
        code = enrolled.recovery_codes[3]
        r = login(client, clock, enrolled.secret, code=None, recovery_code=code.upper())
        assert r.status_code == 200
        assert r.json()["used_recovery_code"] is True
        assert r.json()["recovery_codes_left"] == 9
        r = login(TestClient(app), clock, enrolled.secret, code=None, recovery_code=code)
        assert r.status_code == 401

    def test_a_new_sign_in_never_reuses_the_old_cookie(self, client, clock, enrolled):
        login(client, clock, enrolled.secret)
        first = client.cookies["kronos_session"]
        login(client, clock, enrolled.secret)
        assert client.cookies["kronos_session"] != first

    def test_before_enrollment_login_says_where_to_go(self, client):
        r = client.post("/api/auth/login", json={"username": "a", "password": "b", "code": "1"})
        assert r.status_code == 409 and "/setup" in r.json()["detail"]


@pytest.mark.usefixtures("auth_on")
class TestLockout:
    # The clock stands still between tries here (the helper's login() moves it 30 s, the
    # length of the first pause); the next step's code is accepted (one step of drift).
    def _try(self, client, clock, enrolled, password=PASSWORD):
        body = {"username": USER, "password": password, "code": clock.code(enrolled.secret, 1)}
        return client.post("/api/auth/login", json=body)

    def _fail(self, client, clock, enrolled):
        return self._try(client, clock, enrolled, password="not the password")

    def test_five_free_tries_then_a_pause_that_doubles(self, client, clock, enrolled, db_session):
        for _ in range(4):
            assert self._fail(client, clock, enrolled).status_code == 401
        r = self._fail(client, clock, enrolled)
        assert r.status_code == 401 and "paused for 30 s" in r.json()["detail"]
        # locked: even the right password is not looked at
        r = self._try(client, clock, enrolled)
        assert r.status_code == 429
        assert 0 < int(r.headers["retry-after"]) <= 30
        clock.advance(29)
        assert self._try(client, clock, enrolled).status_code == 429
        clock.advance(2)
        r = self._fail(client, clock, enrolled)  # the 6th wrong try: 60 s
        assert "paused for 60 s" in r.json()["detail"]
        clock.advance(61)
        assert self._try(client, clock, enrolled).status_code == 200
        db_session.expire_all()
        user = db_session.scalar(select(AuthUser))
        assert user.failed_logins == 0 and user.locked_until is None

    def test_the_lock_survives_a_restart(self, client, clock, enrolled, db_session):
        for _ in range(5):
            self._fail(client, clock, enrolled)
        db_session.expire_all()
        assert db_session.scalar(select(AuthUser)).locked_until is not None  # in the database

    def test_a_stranger_cannot_pause_the_owner(self, client, clock, enrolled):
        """Wrong tries under a name that is not the owner's pause only those tries: someone who
        does not know the name cannot lock the owner out."""
        stranger = {"username": "mallory", "password": "guess guess", "code": "123456"}
        answers = [client.post("/api/auth/login", json=stranger).status_code for _ in range(12)]
        assert answers[:5] == [401] * 5 and set(answers[5:]) == {429}
        assert self._try(client, clock, enrolled).status_code == 200

    def test_the_owner_pause_does_not_open_for_another_name(self, client, clock, enrolled):
        for _ in range(5):
            self._fail(client, clock, enrolled)
        assert self._try(client, clock, enrolled).status_code == 429
        stranger = {"username": "mallory", "password": PASSWORD, "code": "123456"}
        assert client.post("/api/auth/login", json=stranger).status_code == 401
        assert self._try(client, clock, enrolled).status_code == 429


# ── CSRF and cross-site writes ───────────────────────────────────────────────────────────────


@pytest.fixture
def signed_in(client, clock, enrolled):
    assert login(client, clock, enrolled.secret).status_code == 200
    return enrolled


@pytest.mark.usefixtures("auth_on")
class TestCsrf:
    def test_a_write_without_the_token_is_refused(self, client, signed_in, work_body):
        r = client.post("/api/entries", json=work_body())
        assert r.status_code == 403 and "CSRF" in r.json()["detail"]
        r = client.post("/api/entries", json=work_body(), headers={"X-CSRF-Token": "guess"})
        assert r.status_code == 403

    def test_a_write_with_the_token_goes_through(self, client, signed_in, work_body):
        assert (
            client.post("/api/entries", json=work_body(), headers=csrf(client)).status_code == 201
        )
        r = client.delete("/api/entries/2026-04-14", headers=csrf(client))
        assert r.status_code == 204

    def test_reads_need_no_token(self, client, signed_in):
        assert client.get("/api/dashboard").status_code == 200

    def test_the_token_belongs_to_its_session(self, client, clock, signed_in, work_body):
        other = TestClient(app)
        login(other, clock, signed_in.secret)
        r = client.post("/api/entries", json=work_body(), headers=csrf(other))
        assert r.status_code == 403

    @pytest.mark.parametrize(
        "headers",
        [
            {"Origin": "https://evil.example"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
        ],
    )
    def test_cross_site_writes_are_refused_even_with_the_token(
        self, client, signed_in, work_body, headers
    ):
        r = client.post("/api/entries", json=work_body(), headers={**csrf(client), **headers})
        assert r.status_code == 403 and "Cross-site" in r.json()["detail"]

    def test_same_origin_writes_are_fine(self, client, signed_in, work_body):
        headers = {**csrf(client), "Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}
        assert client.post("/api/entries", json=work_body(), headers=headers).status_code == 201

    def test_a_trusted_origin_for_a_proxy_that_rewrites_host(
        self, client, signed_in, work_body, monkeypatch
    ):
        headers = {**csrf(client), "Origin": "https://kronos.example"}
        assert client.post("/api/entries", json=work_body(), headers=headers).status_code == 403
        monkeypatch.setenv("KRONOS_TRUSTED_ORIGINS", "https://kronos.example, https://b.example")
        assert client.post("/api/entries", json=work_body(), headers=headers).status_code == 201

    def test_login_csrf_another_site_cannot_sign_you_in(self, client, clock, enrolled):
        body = {"username": USER, "password": PASSWORD, "code": clock.fresh_code(enrolled.secret)}
        r = client.post("/api/auth/login", json=body, headers={"Origin": "https://evil.example"})
        assert r.status_code == 403

    def test_a_form_post_is_not_json(self, client, clock, enrolled):
        # what a cross-site <form> could send (no custom header, no JSON content type)
        r = client.post(
            "/api/auth/login",
            content=f"username={USER}&password=x&code=1",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert r.status_code == 422


# ── sessions ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("auth_on")
class TestSessions:
    def test_the_list_marks_this_device(self, client, clock, signed_in):
        other = TestClient(app, headers={"User-Agent": "Firefox/1 (Android)"})
        login(other, clock, signed_in.secret)
        rows = client.get("/api/auth/sessions").json()
        # the enrollment's browser, the other one, this one
        assert len(rows) == 3
        assert [r["current"] for r in rows].count(True) == 1
        assert any(r["user_agent"] == "Firefox/1 (Android)" for r in rows)
        assert all(r["expires_at"].endswith("Z") for r in rows)
        assert "token_hash" not in str(rows)

    def test_sign_out_kills_the_session_on_the_server(self, client, signed_in):
        stolen = client.cookies["kronos_session"]
        r = client.post("/api/auth/logout", headers=csrf(client))
        assert r.status_code == 200
        assert any(
            "kronos_session=" in c and "Max-Age=0" in c for c in r.headers.get_list("set-cookie")
        )
        thief = TestClient(app)
        thief.cookies.set("kronos_session", stolen)
        assert thief.get("/api/entries").status_code == 401

    def test_sign_out_one_other_device(self, client, clock, signed_in):
        other = TestClient(app)
        login(other, clock, signed_in.secret)
        theirs = other.get("/api/auth/status").json()["session_id"]
        r = client.delete(f"/api/auth/sessions/{theirs}", headers=csrf(client))
        assert r.json() == {"closed": 1, "signed_out": False}
        assert other.get("/api/entries").status_code == 401
        assert client.get("/api/entries").status_code == 200

    def test_close_all_sessions(self, client, clock, signed_in, db_session):
        """The panic button: every browser, this one too, and (asked for) the CLI tokens stay."""
        phone, laptop = TestClient(app), TestClient(app)
        login(phone, clock, signed_in.secret)
        login(laptop, clock, signed_in.secret)
        token = make_token(client, clock, signed_in.secret)
        r = client.post("/api/auth/sessions/close-all", json={}, headers=csrf(client))
        assert r.status_code == 200
        assert r.json() == {"closed_sessions": 4, "revoked_tokens": 0, "signed_out": True}
        for browser in (client, phone, laptop):
            assert browser.get("/api/entries").status_code == 401
        assert _count(db_session, AuthSession) == 0
        # the token was not asked to go
        bearer = {"Authorization": f"Bearer {token['token']}"}
        assert TestClient(app).get("/api/entries", headers=bearer).status_code == 200

    def test_close_all_with_the_tokens(self, client, clock, signed_in):
        token = make_token(client, clock, signed_in.secret)
        r = client.post(
            "/api/auth/sessions/close-all", json={"include_tokens": True}, headers=csrf(client)
        )
        assert r.json()["revoked_tokens"] == 1
        bearer = {"Authorization": f"Bearer {token['token']}"}
        assert TestClient(app).get("/api/entries", headers=bearer).status_code == 401

    def test_close_all_needs_the_csrf_token(self, client, signed_in):
        assert client.post("/api/auth/sessions/close-all", json={}).status_code == 403
        assert client.get("/api/entries").status_code == 200

    def test_an_idle_session_ends(self, client, clock, signed_in, db_session):
        clock.advance(timedelta(days=7, minutes=1).total_seconds())
        assert client.get("/api/entries").status_code == 401
        db_session.expire_all()
        assert client.cookies["kronos_session"] not in {
            s.token_hash for s in db_session.scalars(select(AuthSession))
        }

    def test_a_used_session_still_ends_after_thirty_days(self, client, clock, signed_in):
        for _ in range(29):
            clock.advance(timedelta(days=1).total_seconds())
            assert client.get("/api/entries").status_code == 200
        clock.advance(timedelta(days=1, minutes=1).total_seconds())
        assert client.get("/api/entries").status_code == 401

    def test_the_lengths_come_from_the_environment(self, client, clock, signed_in, monkeypatch):
        monkeypatch.setenv("KRONOS_SESSION_IDLE_DAYS", "0.5")
        clock.advance(timedelta(hours=13).total_seconds())
        assert client.get("/api/entries").status_code == 401


# ── cookies over HTTPS ───────────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("auth_on")
class TestCookies:
    def _set_cookie(self, client, clock, enrolled):
        r = login(client, clock, enrolled.secret)
        assert r.status_code == 200
        return [c.lower() for c in r.headers.get_list("set-cookie")]

    def test_secure_over_https(self, clock, enrolled):
        https = TestClient(app, base_url="https://testserver")
        assert all("; secure" in c for c in self._set_cookie(https, clock, enrolled))
        assert https.get("/api/entries").status_code == 200

    def test_secure_behind_a_proxy_that_says_https(self, clock, enrolled, monkeypatch):
        monkeypatch.setenv("KRONOS_COOKIE_SECURE", "true")
        cookies = self._set_cookie(TestClient(app), clock, enrolled)
        assert all("; secure" in c for c in cookies)

    def test_never_secure_when_told(self, clock, enrolled, monkeypatch):
        monkeypatch.setenv("KRONOS_COOKIE_SECURE", "false")
        https = TestClient(app, base_url="https://testserver")
        assert not any("; secure" in c for c in self._set_cookie(https, clock, enrolled))


# ── CLI tokens ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("auth_on")
class TestTokens:
    @pytest.fixture(autouse=True)
    def _confirmed(self, client, clock, signed_in):
        """Making a token is a delicate change: this browser confirmed it's you, once."""
        assert confirm(client, clock, signed_in.secret).status_code == 200

    def test_a_token_needs_a_confirmation(self, clock, signed_in):
        other = TestClient(app)
        login(other, clock, signed_in.secret)
        r = other.post("/api/auth/tokens", json={"name": "x", "scope": "read"}, headers=csrf(other))
        assert r.status_code == 403 and r.headers["x-kronos-confirm"] == "required"

    def _make(self, client, name="laptop CLI", scope="read_write") -> dict:
        r = client.post(
            "/api/auth/tokens", json={"name": name, "scope": scope}, headers=csrf(client)
        )
        assert r.status_code == 201
        return r.json()

    def test_shown_once_kept_as_a_hash(self, client, signed_in, db_session):
        made = self._make(client)
        assert made["token"].startswith("kronos_pat_") and made["prefix"] in made["token"]
        listed = client.get("/api/auth/tokens").json()
        assert listed == [{k: v for k, v in made.items() if k != "token"}]
        db_session.expire_all()
        row = db_session.scalar(select(AuthApiToken))
        assert row.token_hash == auth.sha256_hex(made["token"])

    def test_a_token_reads_and_writes_without_csrf(self, client, signed_in, work_body):
        bearer = {"Authorization": f"Bearer {self._make(client)['token']}"}
        cli = TestClient(app)
        assert cli.get("/api/entries", headers=bearer).status_code == 200
        assert cli.post("/api/entries", json=work_body(), headers=bearer).status_code == 201
        assert cli.get("/api/backup", headers=bearer).status_code == 200
        assert cli.get("/", headers={**bearer, **HTML}).status_code == 200  # smoke.py's page check
        status = cli.get("/api/auth/status", headers=bearer).json()
        assert status["via"] == "token" and status["token_name"] == "laptop CLI"
        assert client.get("/api/auth/tokens").json()[0]["last_used_at"] is not None

    @pytest.mark.parametrize(
        "method, path",
        [
            ("GET", "/api/auth/tokens"),
            ("POST", "/api/auth/tokens"),
            ("GET", "/api/auth/sessions"),
            ("POST", "/api/auth/sessions/close-all"),
            ("POST", "/api/auth/password"),
            ("POST", "/api/auth/recovery-codes"),
            ("POST", "/api/auth/logout"),
        ],
    )
    def test_a_token_cannot_manage_the_sign_in(self, client, signed_in, method, path):
        """A leaked agent token must not be able to mint more tokens or lock the owner out."""
        bearer = {"Authorization": f"Bearer {self._make(client)['token']}"}
        r = TestClient(app).request(
            method, path, json={"name": "more", "scope": "read_write"}, headers=bearer
        )
        assert r.status_code == 403

    def test_a_revoked_token_is_nobody(self, client, signed_in):
        made = self._make(client)
        assert (
            client.delete(f"/api/auth/tokens/{made['id']}", headers=csrf(client)).status_code == 204
        )
        bearer = {"Authorization": f"Bearer {made['token']}"}
        assert TestClient(app).get("/api/entries", headers=bearer).status_code == 401
        assert (
            client.delete(f"/api/auth/tokens/{made['id']}", headers=csrf(client)).status_code == 404
        )

    @pytest.mark.parametrize(
        "value", ["Bearer ", "Bearer kronos_pat_nope", "Bearer abc", "Basic x"]
    )
    def test_a_bad_authorization_is_nobody(self, client, signed_in, value):
        assert (
            TestClient(app).get("/api/entries", headers={"Authorization": value}).status_code == 401
        )

    def test_a_name_is_needed(self, client, signed_in):
        r = client.post(
            "/api/auth/tokens", json={"name": "   ", "scope": "read"}, headers=csrf(client)
        )
        assert r.status_code == 422


# ── recovery codes and password ──────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("auth_on")
class TestReauth:
    """The delicate changes ask to confirm it's you (tests/api/test_confirm.py has the rules)."""

    def test_new_recovery_codes_replace_the_old(self, client, clock, signed_in):
        assert client.post("/api/auth/recovery-codes", headers=csrf(client)).status_code == 403
        assert confirm(client, clock, signed_in.secret).status_code == 200
        r = client.post("/api/auth/recovery-codes", headers=csrf(client))
        assert r.status_code == 200
        new = r.json()["recovery_codes"]
        assert len(new) == 10 and not set(new) & set(signed_in.recovery_codes)
        old = login(TestClient(app), clock, signed_in.secret, code=None,
                    recovery_code=signed_in.recovery_codes[0])  # fmt: skip
        assert old.status_code == 401
        fresh = login(TestClient(app), clock, signed_in.secret, code=None, recovery_code=new[0])
        assert fresh.status_code == 200

    def test_change_password(self, client, clock, signed_in):
        phone = TestClient(app)
        login(phone, clock, signed_in.secret)
        body = {"new_password": "a brand new passphrase"}
        assert client.post("/api/auth/password", json=body, headers=csrf(client)).status_code == 403
        assert confirm(client, clock, signed_in.secret).status_code == 200
        r = client.post("/api/auth/password", json=body, headers=csrf(client))
        assert r.status_code == 200
        assert r.json()["closed_sessions"] == 2  # the enrollment browser and the phone
        assert client.get("/api/entries").status_code == 200  # this one stays
        assert phone.get("/api/entries").status_code == 401
        assert login(TestClient(app), clock, signed_in.secret).status_code == 401
        r = login(TestClient(app), clock, signed_in.secret, password="a brand new passphrase")
        assert r.status_code == 200

    def test_change_password_checks(self, client, clock, signed_in):
        assert confirm(client, clock, signed_in.secret).status_code == 200
        body = {"new_password": "short"}
        assert client.post("/api/auth/password", json=body, headers=csrf(client)).status_code == 422
        body = {"new_password": USER}
        assert client.post("/api/auth/password", json=body, headers=csrf(client)).status_code == 422


# ── who may sign in is not data ──────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("auth_on")
class TestNotInTheData:
    def test_the_backup_carries_no_secret(self, client, clock, signed_in, db_session):
        make_token(client, clock, signed_in.secret)
        text = client.get("/api/backup").text
        db_session.expire_all()
        user = db_session.scalar(select(AuthUser))
        for secret in (user.totp_secret, user.password_hash, "scrypt$", "kronos_pat_", "auth_"):
            assert secret not in text
        assert signed_in.recovery_codes[0] not in text

    def test_a_wipe_keeps_you_signed_in(self, client, signed_in, db_session):
        """A wipe brings nothing in from elsewhere, so it leaves the sessions alone (a restore
        does not: tests/api/test_backup_sign_in.py)."""
        assert client.delete("/api/data", headers=csrf(client)).status_code == 200
        assert client.get("/api/entries").status_code == 200
        assert _count(db_session, AuthUser) == 1
        assert _count(db_session, AuthRecoveryCode) == 10


# ── single use under two requests at once ────────────────────────────────────────────────────


class TestSpentOnceUnderRaces:
    """Two requests that read the same unspent code: only the first spends it. The second is
    played by a session that read the user (or the code) before the first committed."""

    def test_a_code_spent_by_another_request_is_refused(self, client, clock, enrolled, db_session):
        stale = db_session.scalar(select(AuthUser))  # read before the other request spends it
        seen = stale.totp_last_step
        code = clock.fresh_code(enrolled.secret)  # the enrollment spent the current step
        body = {"username": USER, "password": PASSWORD, "code": code}
        assert TestClient(app).post("/api/auth/login", json=body).status_code == 200
        assert stale.totp_last_step == seen  # this session still thinks the step unspent
        assert auth.check_second_factor(db_session, stale, code, None) is False

    def test_a_recovery_code_spent_meanwhile_is_refused(
        self, client, clock, enrolled, db_session, monkeypatch
    ):
        code = enrolled.recovery_codes[0]
        user = db_session.scalar(select(AuthUser))
        real_scalar = db_session.scalar

        def scalar_then_the_other_request(*args, **kwargs):
            row = real_scalar(*args, **kwargs)
            if isinstance(row, AuthRecoveryCode):  # it read the code unspent; now the other wins
                body = {"username": USER, "password": PASSWORD, "recovery_code": code}
                assert TestClient(app).post("/api/auth/login", json=body).status_code == 200
            return row

        monkeypatch.setattr(db_session, "scalar", scalar_then_the_other_request)
        assert auth.use_recovery_code(db_session, user, code) is False
