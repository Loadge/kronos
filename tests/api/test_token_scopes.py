"""A scope per CLI token, chosen when it is made: ``read`` or ``read_write``.

Before: every token could write. A token asked for as ``read`` was made anyway (the field was
ignored) and its writes went through; the tests marked "Before" fail on that Kronos.
"""

from __future__ import annotations

from datetime import date

import pytest
from app.main import app
from app.models import WorkEntry
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.api.auth_kit import confirm, csrf, enroll, login

pytestmark = pytest.mark.usefixtures("auth_on")


@pytest.fixture
def browser(client, clock):
    """Enrolled, and confirmed it's you (making a token is a delicate change)."""
    kit = enroll(client, clock)
    assert confirm(client, clock, kit.secret).status_code == 200
    return client, kit


def _make(client, scope, name="agent") -> dict:
    r = client.post("/api/auth/tokens", json={"name": name, "scope": scope}, headers=csrf(client))
    assert r.status_code == 201, r.text
    return r.json()


def _cli(token: dict) -> TestClient:
    return TestClient(app, headers={"Authorization": f"Bearer {token['token']}"})


def _entries(db_session) -> int:
    db_session.expire_all()
    return db_session.scalar(select(func.count()).select_from(WorkEntry))


class TestChoosingTheScope:
    def test_the_scope_must_be_chosen(self, browser):
        client, _ = browser
        r = client.post("/api/auth/tokens", json={"name": "x"}, headers=csrf(client))
        assert r.status_code == 422

    @pytest.mark.parametrize("scope", ["admin", "write", "READ", "", None])
    def test_only_the_two_scopes_exist(self, browser, scope):
        client, _ = browser
        r = client.post(
            "/api/auth/tokens", json={"name": "x", "scope": scope}, headers=csrf(client)
        )
        assert r.status_code == 422

    def test_it_is_shown_in_the_list_and_the_status(self, browser):
        client, _ = browser
        made = _make(client, "read")
        assert made["scope"] == "read"
        assert [t["scope"] for t in client.get("/api/auth/tokens").json()] == ["read"]
        status = _cli(made).get("/api/auth/status").json()
        assert status["via"] == "token" and status["token_scope"] == "read"

    @pytest.mark.parametrize("method", ["PUT", "PATCH"])
    def test_it_cannot_be_changed_afterwards(self, browser, method):
        client, _ = browser
        made = _make(client, "read")
        r = client.request(
            method, f"/api/auth/tokens/{made['id']}", json={"scope": "read_write"},
            headers=csrf(client),
        )  # fmt: skip
        assert r.status_code == 405
        assert client.get("/api/auth/tokens").json()[0]["scope"] == "read"


class TestReadOnly:
    @pytest.mark.parametrize(
        "path", ["/api/entries", "/api/dashboard", "/api/backup", "/api/config", "/api/plans"]
    )
    def test_reads_work(self, browser, path):
        client, _ = browser
        assert _cli(_make(client, "read")).get(path).status_code == 200

    def test_the_page_opens_for_smoke(self, browser):
        client, _ = browser
        r = _cli(_make(client, "read")).get("/", headers={"Accept": "text/html"})
        assert r.status_code == 200

    @pytest.mark.parametrize(
        "method, path, body",
        [
            ("POST", "/api/entries", {"date": "2026-04-15", "day_type": "vacation"}),
            ("PUT", "/api/entries/2026-04-14", {"date": "2026-04-14", "day_type": "sick"}),
            ("DELETE", "/api/entries/2026-04-14", None),
            ("DELETE", "/api/data", None),
            ("POST", "/api/restore", {"version": 6, "entries": []}),
            ("PUT", "/api/config", {"vacation_budget_days": 99}),
            ("POST", "/api/plans", {"dates": ["2026-12-24"], "day_type": "vacation"}),
            ("POST", "/api/clock/in", {"dry_run": True}),  # the gate reads no body
            ("POST", "/api/data/seed", None),
        ],
    )
    def test_every_write_is_a_403_and_nothing_changes(
        self, browser, db_session, method, path, body
    ):
        """Before: these went through with any token."""
        client, _ = browser
        db_session.add(WorkEntry(date=date(2026, 4, 14), day_type="work"))
        db_session.commit()
        made = _make(client, "read", name="reporting bot")
        r = _cli(made).request(method, path, json=body)
        assert r.status_code == 403
        assert "read-only" in r.json()["detail"] and "reporting bot" in r.json()["detail"]
        assert _entries(db_session) == 1
        db_session.expire_all()
        assert db_session.get(WorkEntry, date(2026, 4, 14)).day_type == "work"

    @pytest.mark.parametrize(
        "path, body",
        [
            (
                "/api/entries/preview",
                {
                    "date": "2026-04-15",
                    "day_type": "work",
                    "start_time": "09:00",
                    "end_time": "17:00",
                },
            ),  # fmt: skip
            ("/api/freelance/calc", {"mode": "hourly", "hourly": 60}),
            ("/api/freelance/payouts/preview", {}),
        ],
    )
    def test_the_posts_that_only_compute_are_allowed(self, browser, db_session, path, body):
        client, _ = browser
        r = _cli(_make(client, "read")).post(path, json=body)
        assert r.status_code != 403, r.text
        assert r.status_code != 401
        assert _entries(db_session) == 0

    def test_the_preview_writes_nothing(self, browser, db_session):
        client, _ = browser
        body = {
            "date": "2026-04-15",
            "day_type": "work",
            "start_time": "09:00",
            "end_time": "17:00",
        }
        r = _cli(_make(client, "read")).post("/api/entries/preview", json=body)
        assert r.status_code == 200 and r.json()["net_hours"] > 0
        assert _entries(db_session) == 0


class TestReadWrite:
    def test_writes_work(self, browser, db_session, work_body):
        client, _ = browser
        cli = _cli(_make(client, "read_write"))
        assert cli.post("/api/entries", json=work_body()).status_code == 201
        assert cli.delete("/api/entries/2026-04-14").status_code == 204

    def test_still_no_sign_in_management(self, browser):
        client, _ = browser
        cli = _cli(_make(client, "read_write"))
        r = cli.post("/api/auth/tokens", json={"name": "more", "scope": "read_write"})
        assert r.status_code == 403


class TestTheBrowserIsUnaffected:
    def test_a_session_writes_as_before(self, browser, clock, work_body):
        client, kit = browser
        _make(client, "read")
        other = TestClient(app)
        login(other, clock, kit.secret)
        assert other.post("/api/entries", json=work_body(), headers=csrf(other)).status_code == 201
