"""Regression: "Kronos trusts the network".

Before the sign-in existed, anyone who could reach the port could read every logged day, download
the full backup and wipe the database, and there was no switch to stop it. These tests use only
what the old Kronos already had (the ``client`` fixture and an environment variable), so they run
— and fail — against it, and pass now: with ``KRONOS_AUTH=on`` an anonymous request is refused,
and with it unset nothing changes.
"""

from __future__ import annotations

from datetime import date

import pytest
from app.models import WorkEntry
from sqlalchemy import func, select


@pytest.fixture
def locked(monkeypatch):
    monkeypatch.setenv("KRONOS_AUTH", "on")
    monkeypatch.setenv("KRONOS_SETUP_CODE", "REGR-ESSI-ONCO-DE23")


@pytest.mark.parametrize(
    "path", ["/api/entries", "/api/backup", "/api/dashboard", "/api/config", "/api/export/csv"]
)
def test_an_anonymous_read_is_refused(client, locked, path):
    assert client.get(path).status_code == 401


def test_an_anonymous_wipe_is_refused_and_wipes_nothing(client, locked, db_session):
    db_session.add(WorkEntry(date=date(2026, 4, 14), day_type="work"))
    db_session.commit()
    assert client.delete("/api/data").status_code == 401
    db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(WorkEntry)) == 1


def test_an_anonymous_restore_is_refused(client, locked):
    assert client.post("/api/restore", json={"version": 6, "entries": []}).status_code == 401


def test_a_browser_is_sent_to_enroll(client, locked):
    r = client.get("/", headers={"Accept": "text/html"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/setup"


def test_off_by_default_nothing_changes(client, work_body):
    assert client.get("/api/entries").status_code == 200
    assert client.post("/api/entries", json=work_body()).status_code == 201
    assert "set-cookie" not in client.get("/").headers
