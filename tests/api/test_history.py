"""The history of changes and undo (services/history.py, routers/history.py).

What is recorded (one change set per writing request, every row before and after, nothing of a
refused request, nothing of the sign-in), and undo with its edge cases: out of order, changed
back, already undone, redo, rows still in use, rows whose parent is gone, ids taken since, bulk
wipes and restores, a database with foreign keys enforced (as in production), too-large sets,
the dry run, and who may undo. Before: there was no history, and every test here fails.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import date, timedelta

import pytest
from app.database import Base, get_session
from app.main import app
from app.models import (
    Break,
    ChangeRow,
    ChangeSet,
    FreelanceBlock,
    IncomeSource,
    Plan,
    Setting,
    WorkEntry,
)
from app.services import history
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from tests.api import payout_setup
from tests.api.auth_kit import csrf, enroll, make_token

DAY = "2026-04-14"


def _day(d=DAY, start="09:00", end="17:00", breaks=(30,), notes=None) -> dict:
    body = {
        "date": d,
        "day_type": "work",
        "start_time": start,
        "end_time": end,
        "breaks": [{"break_minutes": m} for m in breaks],
    }
    if notes:
        body["notes"] = notes
    return body


def _change(r) -> int:
    assert r.status_code < 400, r.text
    return int(r.headers["x-kronos-change"])


def _sets(client) -> list[dict]:
    return client.get("/api/history").json()


def _undo(client, set_id, **params):
    return client.post(f"/api/history/{set_id}/undo", params=params)


def _entry(client, d=DAY):
    r = client.get(f"/api/entries/{d}")
    return r.json() if r.status_code == 200 else None


def _source(client, name="ACME", rate=92.5) -> int:
    r = client.post(
        "/api/freelance/sources", json={"name": name, "hourly_rate": rate, "currency": "EUR"}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _count(db_session, model) -> int:
    db_session.expire_all()
    return db_session.scalar(select(func.count()).select_from(model))


# ── what is recorded ─────────────────────────────────────────────────────────────────────────


class TestRecording:
    def test_a_write_is_one_change_set(self, client):
        r = client.post("/api/entries", json=_day())
        cid = _change(r)
        [cs] = _sets(client)
        assert cs["id"] == cid and cs["label"] == "Logged a day" and cs["rows"] == 2
        assert cs["via"] == "browser" and cs["who"] is None and cs["can_undo"] is True
        whats = {(c["what"], c["op"]) for c in cs["changes"]}
        assert whats == {("day 2026-04-14", "added"), ("break of 2026-04-14", "added")}

    def test_an_edit_says_what_changed(self, client):
        client.post("/api/entries", json=_day())
        client.put(f"/api/entries/{DAY}", json=_day(end="18:30", breaks=(30,)))
        cs = _sets(client)[0]
        assert cs["label"] == f"Changed {DAY}"
        day = next(c for c in cs["changes"] if c["what"] == f"day {DAY}")
        assert day["op"] == "changed"
        assert day["fields"] == [{"field": "end_time", "before": "17:00", "after": "18:30"}]

    def test_reads_record_nothing(self, client):
        client.post("/api/entries", json=_day())
        for path in ("/api/entries", "/api/dashboard", "/api/backup", "/api/history"):
            assert "x-kronos-change" not in client.get(path).headers
        assert len(_sets(client)) == 1

    @pytest.mark.parametrize(
        "method, path, body",
        [
            ("POST", "/api/entries", {"date": DAY, "day_type": "work"}),  # 422: no times
            ("PUT", "/api/entries/2026-01-01", _day("2026-01-01")),  # 404
            ("DELETE", "/api/entries/2031-01-01", None),  # 404
        ],
    )
    def test_a_refused_write_records_nothing(self, client, method, path, body):
        r = client.request(method, path, json=body)
        assert r.status_code >= 400
        assert "x-kronos-change" not in r.headers
        assert _sets(client) == []

    def test_a_write_that_changes_nothing_records_nothing(self, client):
        # the first save writes the setting's row (the default lived in the code): a change
        _change(client.put("/api/config", json={"vacation_budget_days": 22}))
        r = client.put("/api/config", json={"vacation_budget_days": 22})  # the same again
        assert r.status_code == 200
        assert "x-kronos-change" not in r.headers and len(_sets(client)) == 1

    def test_a_conflicting_write_records_nothing(self, client):
        client.post("/api/entries", json=_day())
        assert client.post("/api/entries", json=_day()).status_code == 409
        assert len(_sets(client)) == 1

    def test_settings_are_recorded(self, client):
        _change(client.put("/api/config", json={"vacation_budget_days": 23}))
        cs = _sets(client)[0]
        assert cs["label"] == "Changed the settings"
        assert cs["changes"][0]["what"] == "setting vacation_budget_days"

    def test_several_commits_of_one_request_are_one_set(self, db_session):
        token = history.current.set(history.RequestContext(label="Two commits"))
        try:
            db_session.add(WorkEntry(date=date(2026, 4, 14), day_type="vacation"))
            db_session.commit()
            db_session.add(WorkEntry(date=date(2026, 4, 15), day_type="vacation"))
            db_session.commit()
        finally:
            history.current.reset(token)
        sets = db_session.scalars(select(ChangeSet)).all()
        assert [(s.label, s.rows) for s in sets] == [("Two commits", 2)]

    def test_a_rollback_records_nothing(self, db_session):
        db_session.add(WorkEntry(date=date(2026, 4, 14), day_type="vacation"))
        db_session.flush()
        db_session.rollback()
        db_session.add(Setting(key="k", value="v"))
        db_session.commit()
        rows = db_session.scalars(select(ChangeRow)).all()
        assert [r.table_name for r in rows] == ["settings"]

    def test_bulk_wipe_is_recorded_row_by_row(self, client, db_session):
        client.post("/api/entries", json=_day(breaks=(30, 15)))
        client.post("/api/plans", json={"dates": ["2026-12-24"], "day_type": "vacation"})
        cid = _change(client.delete("/api/data"))
        cs = client.get(f"/api/history/{cid}").json()
        assert cs["label"] == "Wiped all data" and cs["rows"] == 4
        assert {c["op"] for c in cs["changes"]} == {"removed"}

    def test_the_history_is_not_in_a_backup(self, client):
        client.post("/api/entries", json=_day(notes="unique-note-xyz"))
        client.delete(f"/api/entries/{DAY}")
        text = client.get("/api/backup").text
        assert "unique-note-xyz" not in text and "change_sets" not in text


# ── undo and redo ────────────────────────────────────────────────────────────────────────────


class TestUndo:
    def test_undo_a_new_day_and_redo_it(self, client):
        cid = _change(client.post("/api/entries", json=_day(breaks=(30, 15), notes="lab")))
        before = _entry(client)
        r = _undo(client, cid)
        assert r.status_code == 200
        assert r.json()["label"] == "Undo: Logged a day" and r.json()["removed"] == 3
        assert _entry(client) is None
        redo = _undo(client, r.json()["change"])
        assert redo.status_code == 200 and redo.json()["label"] == "Redo: Logged a day"
        assert _entry(client) == before

    def test_undo_an_edit_puts_the_old_breaks_back(self, client):
        client.post("/api/entries", json=_day(breaks=(30,)))
        before = _entry(client)
        cid = _change(client.put(f"/api/entries/{DAY}", json=_day(end="19:00", breaks=(45, 10))))
        assert _undo(client, cid).status_code == 200
        after = _entry(client)
        assert after["end_time"] == "17:00"
        assert [b["break_minutes"] for b in after["breaks"]] == [30]
        assert after["net_hours"] == before["net_hours"]

    def test_undo_a_delete(self, client):
        client.post("/api/entries", json=_day(breaks=(30, 20), notes="kept"))
        before = _entry(client)
        cid = _change(client.delete(f"/api/entries/{DAY}"))
        assert _undo(client, cid).status_code == 200
        assert _entry(client) == before

    def test_the_undo_is_a_change_too(self, client):
        cid = _change(client.post("/api/entries", json=_day()))
        r = _undo(client, cid)
        assert r.headers["x-kronos-change"] == str(r.json()["change"])
        sets = _sets(client)
        assert sets[0]["undoes_id"] == cid and sets[1]["undone_by_id"] == sets[0]["id"]
        assert sets[1]["can_undo"] is False

    def test_already_undone(self, client):
        cid = _change(client.post("/api/entries", json=_day()))
        _undo(client, cid)
        r = _undo(client, cid)
        assert r.status_code == 409 and "Already undone" in r.json()["detail"]

    def test_a_chain_has_one_live_end(self, client):
        """Undo, redo, undo: each step is marked undone by the next; only the newest offers to go
        on, so there is never a second button for the same day."""
        cid = _change(client.post("/api/entries", json=_day()))
        undo_id = _undo(client, cid).json()["change"]
        redo_id = _undo(client, undo_id).json()["change"]
        live = [s for s in _sets(client) if s["can_undo"]]
        assert [(s["id"], s["action"]) for s in live] == [(redo_id, "Undo")]
        assert _undo(client, cid).status_code == 409  # the original is "undone by" its undo
        assert _undo(client, redo_id).status_code == 200  # the live end goes on
        assert _entry(client) is None

    def test_an_unknown_change(self, client):
        assert _undo(client, 999).status_code == 404

    def test_the_dry_run_changes_nothing(self, client):
        cid = _change(client.post("/api/entries", json=_day()))
        r = _undo(client, cid, dry_run="true")
        assert r.json() == {"dry_run": True, "undoes": cid, "label": "Logged a day",
                            "removed": 2, "put_back": 0, "changed_back": 0}  # fmt: skip
        assert _entry(client) is not None and len(_sets(client)) == 1

    def test_undoing_one_day_leaves_the_others(self, client):
        cid = _change(client.post("/api/entries", json=_day()))
        client.post("/api/entries", json=_day("2026-04-15"))
        assert _undo(client, cid).status_code == 200
        assert _entry(client) is None and _entry(client, "2026-04-15") is not None

    def test_settings_back_and_a_new_setting_gone(self, client, db_session):
        old = client.get("/api/config").json()["vacation_budget_days"]
        cid = _change(client.put("/api/config", json={"vacation_budget_days": 30}))
        assert _undo(client, cid).status_code == 200
        assert client.get("/api/config").json()["vacation_budget_days"] == old
        db_session.expire_all()
        assert db_session.get(Setting, "vacation_budget_days") is None  # back to the default

    def test_money_comes_back_to_the_cent(self, client):
        sid = _source(client, rate=92.37)
        cid = _change(client.delete(f"/api/freelance/sources/{sid}"))
        assert _undo(client, cid).status_code == 200
        [src] = client.get("/api/freelance/sources").json()
        assert src["hourly_rate"] == 92.37 and src["id"] == sid


# ── when undo must say no ────────────────────────────────────────────────────────────────────


class TestConflicts:
    def test_a_later_change_must_be_undone_first(self, client):
        first = _change(client.post("/api/entries", json=_day()))
        second = _change(client.put(f"/api/entries/{DAY}", json=_day(end="18:00")))
        r = _undo(client, first)
        assert r.status_code == 409
        body = r.json()
        assert "cannot be undone" in body["detail"]
        day = next(c for c in body["conflicts"] if c["what"] == f"day {DAY}")
        assert day["reason"] == "it was changed since"
        assert day["later"] == [{"id": second, "label": f"Changed {DAY}"}]
        assert _entry(client)["end_time"] == "18:00"  # nothing moved
        assert _undo(client, second).status_code == 200
        assert _undo(client, first).status_code == 200
        assert _entry(client) is None

    def test_changed_and_changed_back_is_no_conflict(self, client):
        client.post("/api/entries", json=_day())
        edit = _change(client.put(f"/api/entries/{DAY}", json=_day(end="18:00", breaks=())))
        client.put(f"/api/entries/{DAY}", json=_day(end="19:00", breaks=()))
        client.put(f"/api/entries/{DAY}", json=_day(end="18:00", breaks=()))
        # the day is as `edit` left it again: the undo may go on (it looks at the state)
        assert _undo(client, edit).status_code == 200
        assert _entry(client)["end_time"] == "17:00"

    def test_a_row_still_in_use_is_not_removed(self, client):
        added = _change(
            client.post(
                "/api/freelance/sources",
                json={"name": "ACME", "hourly_rate": 50, "currency": "EUR"},
            )
        )
        sid = _sets(client)[0]["changes"][0]
        sid = client.get("/api/freelance/sources").json()[0]["id"]
        block = _change(
            client.post("/api/freelance/blocks", json={"source_id": sid, "date": DAY, "hours": 2})
        )
        r = _undo(client, added)
        assert r.status_code == 409
        assert any("still uses it" in c["reason"] for c in r.json()["conflicts"])
        in_use = next(c for c in r.json()["conflicts"] if "still uses it" in c["reason"])
        assert in_use["later"] == [{"id": block, "label": "Added a freelance block"}]
        assert _undo(client, block).status_code == 200
        assert _undo(client, added).status_code == 200
        assert client.get("/api/freelance/sources").json() == []

    def test_a_row_whose_parent_is_gone_is_not_put_back(self, client, db_session):
        sid = _source(client)
        r = client.post("/api/freelance/blocks", json={"source_id": sid, "date": DAY, "hours": 2})
        bid = r.json()["id"]
        block_gone = _change(client.delete(f"/api/freelance/blocks/{bid}"))
        source_gone = _change(client.delete(f"/api/freelance/sources/{sid}"))  # no block: deleted
        assert client.get("/api/freelance/sources").json() == []
        r = _undo(client, block_gone)
        assert r.status_code == 409
        assert any("it belongs to is gone" in c["reason"] for c in r.json()["conflicts"])
        assert _undo(client, source_gone).status_code == 200
        assert _undo(client, block_gone).status_code == 200
        assert _count(db_session, FreelanceBlock) == 1

    def test_an_id_taken_since_blocks_a_row_others_point_at(self, client, db_session):
        """An income source's id is pointed at (blocks, payouts, chains): a source put back must
        have its own. A new source took it: the undo is refused."""
        sid = _source(client, "Old")
        gone = _change(client.delete(f"/api/freelance/sources/{sid}"))
        assert _source(client, "New") == sid  # SQLite gave the id again
        r = _undo(client, gone)
        assert r.status_code == 409
        assert r.json()["conflicts"][0]["reason"] == "it was put back since"

    def test_an_id_taken_since_is_fine_for_a_break(self, client, db_session):
        """Nothing points at a break's id: it comes back under a new one."""
        client.post("/api/entries", json=_day(breaks=(30,)))
        gone = _change(client.delete(f"/api/entries/{DAY}"))
        client.post("/api/entries", json=_day("2026-04-15", breaks=(45,)))  # takes break id 1
        assert _undo(client, gone).status_code == 200
        assert [b["break_minutes"] for b in _entry(client)["breaks"]] == [30]
        assert [b["break_minutes"] for b in _entry(client, "2026-04-15")["breaks"]] == [45]
        assert _count(db_session, Break) == 2

    def test_too_large_to_keep(self, client, monkeypatch):
        monkeypatch.setattr(history, "MAX_ROWS", 1)
        cid = _change(client.post("/api/entries", json=_day()))  # a day and a break: 2 rows
        cs = _sets(client)[0]
        assert cs["undoable"] is False and cs["note"] == "too large to keep"
        r = _undo(client, cid)
        assert r.status_code == 409 and "cannot be undone" in r.json()["detail"]

    def test_a_column_added_since_is_no_conflict(self, client, db_session):
        """A migration that adds a column must not make every older change un-undoable."""
        cid = _change(client.post("/api/entries", json=_day(breaks=())))
        row = db_session.scalars(
            select(ChangeRow).where(ChangeRow.table_name == "work_entries")
        ).one()
        after = json.loads(row.after)
        del after["notes"]  # as if the column came after this change
        row.after = json.dumps(after)
        db_session.commit()
        assert _undo(client, cid).status_code == 200


# ── the big ones ─────────────────────────────────────────────────────────────────────────────


class TestBulk:
    def _fill(self, client):
        client.post("/api/entries", json=_day(breaks=(30, 15), notes="a"))
        client.post("/api/entries", json=_day("2026-04-15", breaks=(60,)))
        client.post("/api/plans", json={"dates": ["2026-12-24"], "day_type": "vacation"})
        sid = _source(client)
        client.post("/api/freelance/blocks", json={"source_id": sid, "date": DAY, "hours": 3})
        payout_setup.post(client, sid, "2026-04-13", 277.5)
        return client.get("/api/backup").json()

    @staticmethod
    def _data(snapshot: dict) -> dict:
        return {k: v for k, v in snapshot.items() if k != "exported_at"}

    def test_undo_a_wipe(self, client):
        before = self._fill(client)
        cid = _change(client.delete("/api/data"))
        assert client.get("/api/entries").json() == []
        assert _undo(client, cid).status_code == 200
        assert self._data(client.get("/api/backup").json()) == self._data(before)

    def test_undo_a_restore(self, client):
        before = self._fill(client)
        other = {
            **before,
            "entries": [],
            "plans": [],
            "freelance_blocks": [],
            "freelance_payouts": [],
        }
        cid = _change(client.post("/api/restore", json=other))
        assert client.get("/api/entries").json() == []
        r = _undo(client, cid)
        assert r.status_code == 200, r.text
        assert self._data(client.get("/api/backup").json()) == self._data(before)

    def test_undo_the_sample_data(self, client):
        client.post("/api/entries", json=_day("2020-01-06"))
        before = client.get("/api/backup").json()
        cid = _change(client.post("/api/data/seed"))
        assert len(client.get("/api/entries").json()) > 20
        assert _undo(client, cid).status_code == 200
        assert self._data(client.get("/api/backup").json()) == self._data(before)

    def test_undo_a_payout_with_its_legs(self, client):
        sid = _source(client)
        cid = _change(
            client.post(
                "/api/freelance/payouts", json=payout_setup.body(client, sid, "2026-04-13", 100)
            )
        )
        undo = _undo(client, cid)
        # the payout, its leg, and the chain link the payout gave its source (the account)
        assert undo.status_code == 200 and undo.json()["removed"] == 3
        assert client.get("/api/freelance/payouts").json() == []
        assert _undo(client, undo.json()["change"]).status_code == 200
        [payout] = client.get("/api/freelance/payouts").json()
        assert payout["amount"] == 100

    def test_undo_a_commit_of_drafts(self, client, db_session):
        client.post(
            "/api/plans", json={"dates": ["2026-12-21", "2026-12-22"], "day_type": "vacation"}
        )
        cid = _change(
            client.post("/api/plans/commit", json={"dates": ["2026-12-21", "2026-12-22"]})
        )
        assert _count(db_session, Plan) == 0
        assert _undo(client, cid).status_code == 200
        assert _count(db_session, Plan) == 2 and _count(db_session, WorkEntry) == 0


# ── a database that enforces its foreign keys, as production does ────────────────────────────


@pytest.fixture
def fk_client() -> Iterator[tuple[TestClient, sessionmaker]]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def _fks(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, future=True)

    def override() -> Iterator[Session]:
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = override
    try:
        yield TestClient(app), factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


class TestForeignKeysEnforced:
    def test_a_cascade_the_database_does_is_recorded_and_undone(self, fk_client):
        """A bulk delete of the days alone: the database takes the breaks along, unasked."""
        client, factory = fk_client
        client.post("/api/entries", json=_day(breaks=(30, 15)))
        with factory() as db:
            db.execute(delete(WorkEntry))  # no explicit delete of the breaks
            db.commit()
            assert db.scalar(select(func.count()).select_from(Break)) == 0
            cs = db.scalars(select(ChangeSet).order_by(ChangeSet.id.desc())).first()
            tables = sorted(
                r.table_name for r in db.scalars(select(ChangeRow).where(ChangeRow.set_id == cs.id))
            )
        assert tables == ["breaks", "breaks", "work_entries"]
        assert _undo(client, cs.id).status_code == 200
        assert [b["break_minutes"] for b in _entry(client)["breaks"]] == [30, 15]

    def test_undo_of_a_wipe_in_order(self, fk_client):
        client, _ = fk_client
        sid = _source(client)
        client.post("/api/freelance/blocks", json={"source_id": sid, "date": DAY, "hours": 1})
        payout_setup.post(client, sid, "2026-04-13", 50)
        client.post("/api/entries", json=_day(breaks=(30,)))
        before = client.get("/api/backup").json()
        cid = _change(client.delete("/api/data"))
        assert _undo(client, cid).status_code == 200  # parents first, or the keys would refuse
        after = client.get("/api/backup").json()
        assert {k: v for k, v in after.items() if k != "exported_at"} == {
            k: v for k, v in before.items() if k != "exported_at"
        }


# ── who ──────────────────────────────────────────────────────────────────────────────────────


class TestWho:
    def test_the_cli_is_told_apart_with_the_sign_in_off(self, client):
        client.post("/api/entries", json=_day(), headers={"User-Agent": "kronos-cli"})
        assert _sets(client)[0]["via"] == "CLI"

    @pytest.mark.usefixtures("auth_on")
    def test_signed_in_and_by_token(self, client, clock):
        kit = enroll(client, clock)
        client.post("/api/entries", json=_day(), headers=csrf(client))
        rw = make_token(client, clock, kit.secret, name="bot", scope="read_write")
        cli = TestClient(app, headers={"Authorization": f"Bearer {rw['token']}"})
        cli.post("/api/entries", json=_day("2026-04-15"))
        sets = _sets(client)
        assert (sets[0]["who"], sets[0]["via"]) == ("ana", "CLI token “bot”")
        assert (sets[1]["who"], sets[1]["via"]) == ("ana", "browser")

    @pytest.mark.usefixtures("auth_on")
    def test_the_sign_in_is_never_in_the_history(self, client, clock, db_session):
        kit = enroll(client, clock)
        make_token(client, clock, kit.secret)
        client.post("/api/auth/logout", headers=csrf(client))
        db_session.expire_all()
        tables = {r.table_name for r in db_session.scalars(select(ChangeRow))}
        assert tables <= set(history.TRACKED)
        assert not any(t.startswith("auth") for t in tables)

    @pytest.mark.usefixtures("auth_on")
    def test_a_read_only_token_reads_but_cannot_undo(self, client, clock):
        kit = enroll(client, clock)
        cid = _change(client.post("/api/entries", json=_day(), headers=csrf(client)))
        ro = make_token(client, clock, kit.secret, name="r", scope="read")
        cli = TestClient(app, headers={"Authorization": f"Bearer {ro['token']}"})
        assert cli.get("/api/history").status_code == 200
        assert cli.post(f"/api/history/{cid}/undo").status_code == 403
        assert client.post(f"/api/history/{cid}/undo", headers=csrf(client)).status_code == 200


# ── keeping it small ─────────────────────────────────────────────────────────────────────────


class TestPruning:
    def test_old_change_sets_go(self, client, clock, db_session, monkeypatch):
        monkeypatch.setenv("KRONOS_HISTORY_DAYS", "30")
        client.post("/api/entries", json=_day())
        clock.advance(timedelta(days=31).total_seconds())
        history.reset_prune_clock()
        client.post("/api/entries", json=_day("2026-04-15"))
        db_session.expire_all()
        assert [s.label for s in db_session.scalars(select(ChangeSet))] == ["Logged a day"]
        assert _count(db_session, ChangeRow) == 2

    def test_an_old_change_can_still_be_undone_when_the_prune_is_due(
        self, client, clock, db_session, monkeypatch
    ):
        """The undo of a set past the retention records a new set, which runs the prune: the
        set being undone stays until it is marked undone, and the undo is not a 500."""
        monkeypatch.setenv("KRONOS_HISTORY_DAYS", "30")
        cid = _change(client.post("/api/entries", json=_day()))
        clock.advance(timedelta(days=31).total_seconds())
        history.reset_prune_clock()
        r = _undo(client, cid)
        assert r.status_code == 200, r.text
        assert client.get("/api/entries").json() == []
        db_session.expire_all()
        undone = db_session.get(ChangeSet, cid)
        assert undone is not None and undone.undone_by_id == r.json()["change"]

    def test_pages(self, client):
        for i in range(5):
            client.post("/api/entries", json=_day(f"2026-04-1{i}"))
        everything = _sets(client)
        first = client.get("/api/history", params={"limit": 2}).json()
        rest = client.get("/api/history", params={"limit": 2, "before": first[-1]["id"]}).json()
        assert [s["id"] for s in first + rest] == [s["id"] for s in everything[:4]]
        assert IncomeSource  # (imported for the schema; keeps the import list honest)


class TestReusedIdsWithForeignKeys:
    def test_the_sample_data_over_a_day_with_a_break(self, fk_client):
        """The seed deletes the old break #1 and makes a new break #1 for another day: one id,
        two rows. The undo must see through it, with the keys enforced."""
        client, _ = fk_client
        client.post("/api/entries", json=_day("2020-01-06", breaks=(30,)))
        before = client.get("/api/backup").json()
        cid = _change(client.post("/api/data/seed"))
        r = _undo(client, cid)
        assert r.status_code == 200, r.text
        after = client.get("/api/backup").json()
        assert after["entries"] == before["entries"]

    def test_a_chain_reordered_and_undone(self, fk_client):
        """Positions swap under UNIQUE(source, position): the links go out and come back whole."""
        client, _ = fk_client
        sid = _source(client)
        a = client.post("/api/freelance/accounts", json={"name": "Bank", "currency": "EUR"}).json()
        b = client.post(
            "/api/freelance/accounts", json={"name": "Wallet", "currency": "EUR"}
        ).json()
        client.put(f"/api/freelance/sources/{sid}", json={"chain": [a["id"], b["id"]]})
        cid = _change(
            client.put(f"/api/freelance/sources/{sid}", json={"chain": [b["id"], a["id"]]})
        )
        assert _undo(client, cid).status_code == 200
        [src] = client.get("/api/freelance/sources").json()
        assert src["chain"] == [a["id"], b["id"]]


class TestWords:
    def test_undo_redo_undo_says_what_it_does(self, client):
        cid = _change(client.post("/api/entries", json=_day()))
        u1 = _undo(client, cid).json()
        assert u1["label"] == "Undo: Logged a day"
        r1 = _undo(client, u1["change"]).json()
        assert r1["label"] == "Redo: Logged a day"
        u2 = _undo(client, r1["change"]).json()
        assert u2["label"] == "Undo: Logged a day"  # not "Redo: Undo: …"
        actions = {s["id"]: s["action"] for s in _sets(client)}
        assert actions[cid] == "Undo" and actions[u2["change"]] == "Redo"
        assert _entry(client) is None


# ── the tasks ────────────────────────────────────────────────────────────────────────────────

TASK_DAY = "2026-11-10"


def _ok(r):
    assert r.status_code < 300, r.text
    return r.json() if r.content else None


def _bench(client) -> tuple[int, int, int]:
    """Two tasks of one project. Task A: a block of its own, a machine span, and a block it
    shares with task B. Returns (a, b, the shared block)."""
    source = _source(client)
    project = _ok(
        client.post(
            "/api/freelance/projects",
            json={
                "source_id": source,
                "name": "Reviews",
                "rule": {"valid_from": "2026-11-01", "counts_machine": True, "min_hours": 4},
            },
        )
    )["id"]
    a, b = (
        _ok(
            client.post(
                "/api/freelance/tasks",
                json={"project_id": project, "name": n, "started_at": "2026-11-01T00:00"},
            )
        )["id"]
        for n in ("task A", "task B")
    )
    _ok(
        client.post(
            f"/api/freelance/tasks/{a}/my-time",
            json={"start": f"{TASK_DAY}T08:00", "end": f"{TASK_DAY}T08:20"},
        )
    )
    _ok(
        client.post(
            f"/api/freelance/tasks/{a}/machine-spans",
            json={
                "started_at": f"{TASK_DAY}T07:00",
                "ended_at": f"{TASK_DAY}T07:30",
                "end_source": "typed",
            },
        )
    )
    shared = _ok(
        client.post(
            "/api/freelance/blocks",
            json={
                "date": TASK_DAY,
                "source_id": source,
                "start_time": "09:00",
                "end_time": "09:30",
                "task_id": a,
            },
        )
    )["id"]
    _ok(client.post(f"/api/freelance/blocks/{shared}/tasks/{b}"))
    return a, b, shared


def _snapshot(client, *tasks: int) -> dict:
    blocks = sorted(client.get("/api/freelance/blocks").json(), key=lambda x: x["id"])
    return {
        "tasks": [client.get(f"/api/freelance/tasks/{t}").json() for t in tasks],
        "blocks": blocks,
    }


class TestTasks:
    """The task tables came after the history was first written: a change to them is recorded
    and undone like any other, with foreign keys enforced as in production."""

    def test_undo_a_task_delete_brings_back_its_time_and_the_shared_block(self, fk_client):
        client, _ = fk_client
        a, b, shared = _bench(client)
        before = _snapshot(client, a, b)
        cid = _change(client.delete(f"/api/freelance/tasks/{a}", params={"with_time": True}))
        assert client.get(f"/api/freelance/tasks/{a}").status_code == 404
        left = client.get("/api/freelance/blocks").json()
        assert [(x["id"], x["task_id"]) for x in left] == [(shared, b)]

        r = _undo(client, cid)
        assert r.status_code == 200, r.text
        assert _snapshot(client, a, b) == before

        redo = _undo(client, r.json()["change"])
        assert redo.status_code == 200, redo.text
        assert client.get(f"/api/freelance/tasks/{a}").status_code == 404
        assert [(x["id"], x["task_id"]) for x in client.get("/api/freelance/blocks").json()] == [
            (shared, b)
        ]

    def test_undo_a_new_task_and_a_span(self, fk_client):
        client, _ = fk_client
        a, b, _shared = _bench(client)
        before = _snapshot(client, a, b)
        span = client.post(
            f"/api/freelance/tasks/{b}/machine-spans",
            json={
                "started_at": f"{TASK_DAY}T10:00",
                "ended_at": f"{TASK_DAY}T11:00",
                "end_source": "typed",
            },
        )
        assert _undo(client, _change(span)).status_code == 200
        assert _snapshot(client, a, b) == before


def test_every_data_table_is_tracked():
    """A table added later is in the history, or named here as never in it. Without this, a
    delete that also takes rows of an untracked table offers an Undo that cannot put them back."""
    never = {"change_sets", "change_rows"} | {
        t for t in Base.metadata.tables if t.startswith("auth_")
    }
    assert set(Base.metadata.tables) - never == set(history.TRACKED)


# writes that change no data the history keeps: the sign-in, the undo itself, the dry runs
UNLABELLED = (
    r"/api/auth/.*",
    r"/api/history/.*",
    r"/api/entries/preview",
    r"/api/freelance/payouts/preview",
    r"/api/freelance/calc",
)


def test_every_write_has_a_name_in_the_history():
    """A route added later says what it did ("Deleted a task"), not "DELETE /api/…"."""
    unnamed = []
    for path, ops in app.openapi()["paths"].items():
        if any(re.fullmatch(p, path) for p in UNLABELLED):
            continue
        for method in ops:
            method = method.upper()
            if method not in {"POST", "PUT", "PATCH", "DELETE"}:
                continue
            sample = re.sub(r"\{[^}]+\}", "1", path)
            if history.label_for(method, sample).startswith(method):
                unnamed.append(f"{method} {path}")
    assert unnamed == [], "add them to history._LABELS"
