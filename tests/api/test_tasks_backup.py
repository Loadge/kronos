"""Tasks in the backup (version 7) and in the migration that adds them.

The round trip must be an identity with every new thing in it: a project with two rules, a task
of each state, blocks with and without a task, a machine span of each kind of end, one still
running, and my running time. A restore refuses what points nowhere, naming it.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import app.services.clock as clock
import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from alembic import command

REPO = Path(__file__).resolve().parents[2]
ERAS = REPO / "tests" / "fixtures" / "eras"


def _stable(backup: dict) -> dict:
    out = copy.deepcopy(backup)
    out.pop("exported_at")
    return out


@pytest.fixture
def full(client, monkeypatch):
    """A Kronos with one of everything the version 7 file can carry."""
    monkeypatch.setattr(clock, "FIXED_NOW", "2026-12-03T03:00:00+01:00")

    def post(path, body=None, status=200):
        r = client.post(f"/api/freelance{path}", json=body or {})
        assert r.status_code == status, r.text
        return r.json()

    source = post("/sources", {"name": "Northwind", "hourly_rate": 50, "currency": "EUR"}, 201)
    project = post(
        "/projects",
        {
            "source_id": source["id"],
            "name": "Reviews",
            "rule": {"valid_from": "2026-11-01", "min_hours": 1.5, "target_hours": 6},
        },
        201,
    )
    pid = project["id"]
    post(
        f"/projects/{pid}/rules",
        {"valid_from": "2026-12-02", "counts_machine": True, "min_hours": 4, "target_hours": 6},
    )
    ids = {}
    for name in ("task A", "task B", "task C", "task D"):
        ids[name] = post(
            "/tasks", {"project_id": pid, "name": name, "started_at": "2026-12-01T00:00"}, 201
        )["id"]
    a, b, c, d = ids.values()
    post(f"/tasks/{a}/here", {"at": "2026-12-02T23:10"})
    post("/timer/stop", {"at": "2026-12-03T00:40"})  # two blocks, cut at midnight
    post(f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:28", "label": "1A"}, 201)
    post(f"/tasks/{a}/machine/end", {"source": "file", "at": "2026-12-03T01:12"})
    post(f"/tasks/{b}/machine/start", {"at": "2026-12-02T22:05"}, 201)
    post(f"/tasks/{b}/machine/seen", {"at": "2026-12-03T02:00"})
    post(f"/tasks/{b}/machine/end", {"source": "seen"})
    post(f"/tasks/{b}/submit", {"on": "2026-12-03"})
    post(f"/tasks/{b}/verdict", {"verdict": "accepted", "on": "2026-12-03"})
    post(f"/tasks/{c}/machine/start", {"at": "2026-12-03T02:30"}, 201)  # still running
    post(f"/tasks/{d}/here", {"at": "2026-12-03T02:45"})  # my running time
    post("/blocks", {"date": "2026-12-01", "source_id": source["id"], "hours": 2}, 201)
    return {"source": source["id"], "project": pid, **ids}


class TestTheRoundTrip:
    def test_backup_restore_backup_is_identical(self, client, full):
        first = client.get("/api/backup").json()
        assert first["version"] == 11
        assert len(first["freelance_projects"]) == 1 and len(first["freelance_tasks"]) == 4
        assert len(first["freelance_projects"][0]["rules"]) == 2
        assert len(first["freelance_machine_spans"]) == 3
        assert first["freelance_timers"] == [
            {"task_id": full["task D"], "started_at": "2026-12-03T02:45:00"}
        ]
        assert [b["task_id"] for b in first["freelance_blocks"]] == [
            None,
            full["task A"],
            full["task A"],
        ]
        assert client.post("/api/restore", json=first).status_code == 200
        second = client.get("/api/backup").json()
        assert _stable(second) == _stable(first)

    def test_the_figures_of_a_task_survive_the_trip(self, client, full):
        before = client.get(f"/api/freelance/tasks/{full['task A']}").json()
        # 23:10-23:59 and 00:00-00:40 of mine (89) inside a machine span of 284 minutes.
        assert (before["my_minutes"], before["machine_minutes"], before["task_minutes"]) == (
            89,
            284,
            284,
        )
        backup = client.get("/api/backup").json()
        assert client.post("/api/restore", json=backup).status_code == 200
        after = client.get(f"/api/freelance/tasks/{full['task A']}").json()

        def without_row_ids(t: dict) -> dict:
            # Blocks and spans get new row ids on a restore; projects and tasks keep theirs.
            out = copy.deepcopy(t)
            for row in out["blocks"] + out["machine_spans"]:
                del row["id"]
            return out

        assert without_row_ids(after) == without_row_ids(before)

    def test_the_new_keys_are_what_the_file_documents(self, client, full):
        backup = client.get("/api/backup").json()
        assert set(backup["freelance_projects"][0]) == {
            "id",
            "source_id",
            "name",
            "archived",
            "position",
            "rules",
        }
        assert set(backup["freelance_projects"][0]["rules"][0]) == {
            "valid_from",
            "counts_machine",
            "min_hours",
            "target_hours",
            "pay_per_task",
            "on_submit",
            "on_accept",
            "hourly_rate",
            "hourly_from",
            "hourly_cap",
        }
        assert set(backup["freelance_tasks"][0]) == {
            "id",
            "project_id",
            "name",
            "started_at",
            "submitted_on",
            "submitted_at",
            "verdict",
            "verdict_on",
            "position",
        }
        assert set(backup["freelance_machine_spans"][0]) == {
            "task_id",
            "started_at",
            "last_seen_at",
            "noticed_at",
            "ended_at",
            "end_source",
            "label",
        }


class TestARestoreRefusesWhatPointsNowhere:
    def _refused(self, client, backup: dict, words: str) -> None:
        before = _stable(client.get("/api/backup").json())
        r = client.post("/api/restore", json=backup)
        assert r.status_code == 422, r.text
        assert words in r.text
        # A refused file changes nothing.
        assert _stable(client.get("/api/backup").json()) == before

    def test_a_project_of_an_unknown_source(self, client, full):
        backup = client.get("/api/backup").json()
        backup["freelance_projects"][0]["source_id"] = 999
        self._refused(client, backup, "project 'Reviews' references unknown source 999")

    def test_a_task_of_an_unknown_project(self, client, full):
        backup = client.get("/api/backup").json()
        backup["freelance_tasks"][0]["project_id"] = 999
        self._refused(client, backup, "task 'task A' references unknown project 999")

    def test_a_block_of_an_unknown_task(self, client, full):
        backup = client.get("/api/backup").json()
        backup["freelance_blocks"][1]["task_id"] = 999
        self._refused(client, backup, "references unknown task 999")

    def test_a_block_billed_to_a_source_its_task_is_not_of(self, client, full):
        backup = client.get("/api/backup").json()
        backup["income_sources"].append(
            {**backup["income_sources"][0], "id": 77, "name": "Other", "is_default": False}
        )
        backup["freelance_blocks"][1]["source_id"] = 77
        self._refused(client, backup, "is billed to a source its task")

    def test_a_span_and_a_timer_of_an_unknown_task(self, client, full):
        backup = client.get("/api/backup").json()
        spans = copy.deepcopy(backup)
        spans["freelance_machine_spans"][0]["task_id"] = 999
        self._refused(client, spans, "references unknown task 999")
        backup["freelance_timers"][0]["task_id"] = 999
        self._refused(client, backup, "the running time references unknown task 999")

    def test_a_span_that_ends_before_it_starts(self, client, full):
        backup = client.get("/api/backup").json()
        backup["freelance_machine_spans"][0]["ended_at"] = "2026-12-01T00:00:00"
        r = client.post("/api/restore", json=backup)
        assert r.status_code == 422


class TestOlderFiles:
    def test_a_version_6_file_restores_and_leaves_no_task(self, client, full):
        backup = client.get("/api/backup").json()
        old = copy.deepcopy(backup)
        old["version"] = 6
        for key in (
            "freelance_projects",
            "freelance_tasks",
            "freelance_machine_spans",
            "freelance_timers",
        ):
            del old[key]
        for block in old["freelance_blocks"]:
            del block["task_id"]
        assert client.post("/api/restore", json=old).status_code == 200
        now = client.get("/api/backup").json()
        assert now["freelance_projects"] == [] and now["freelance_tasks"] == []
        assert now["freelance_machine_spans"] == [] and now["freelance_timers"] == []
        assert [b["task_id"] for b in now["freelance_blocks"]] == [None, None, None]
        # The hours and the money of the blocks are what they were.
        strip = lambda blocks: [{k: v for k, v in b.items() if k != "task_id"} for b in blocks]  # noqa: E731
        assert strip(now["freelance_blocks"]) == strip(backup["freelance_blocks"])

    def test_a_file_without_freelance_keeps_the_projects_and_wipes_the_tasks(self, client, full):
        r = client.post("/api/restore", json={"version": 2, "entries": []})
        assert r.status_code == 200
        now = client.get("/api/backup").json()
        assert [p["name"] for p in now["freelance_projects"]] == ["Reviews"]
        assert now["freelance_tasks"] == [] and now["freelance_blocks"] == []
        assert now["freelance_machine_spans"] == [] and now["freelance_timers"] == []


# ---------- the migration ---------------------------------------------------------------


def _config() -> Config:
    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "alembic"))
    return cfg


def _migrate(engine, how: str, revision: str) -> None:
    cfg = _config()
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        getattr(command, how)(cfg, revision)
        conn.commit()


def _era(name: str, upto: str):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    raw = engine.raw_connection()
    raw.executescript((ERAS / f"{name}.sql").read_text("utf-8"))
    raw.commit()
    _migrate(engine, "upgrade", upto)
    return engine


def _blocks(engine, columns: str) -> list[tuple]:
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(text(f"SELECT {columns} FROM freelance_blocks ORDER BY id"))
        ]


OLD_COLUMNS = "id, date, source_id, minutes, start_time, end_time, notes, rate, currency, fx_rate"
NEW_TABLES = {
    "freelance_projects",
    "freelance_project_rules",
    "freelance_tasks",
    "freelance_timers",
    "freelance_machine_spans",
}


def _tables(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).scalars()
        )


@pytest.mark.parametrize("name", ["v56", "v57"])
class TestTheMigration:
    def test_up_adds_and_moves_no_block(self, name):
        engine = _era(name, "0014")
        before = _blocks(engine, OLD_COLUMNS)
        assert before, "the fixture has blocks"
        assert not NEW_TABLES & _tables(engine)
        _migrate(engine, "upgrade", "0015")
        assert _tables(engine) >= NEW_TABLES
        assert _blocks(engine, OLD_COLUMNS) == before
        assert {row[0] for row in _blocks(engine, "task_id")} == {None}

    def test_down_and_up_again(self, name):
        engine = _era(name, "0015")
        before = _blocks(engine, OLD_COLUMNS)
        _migrate(engine, "downgrade", "0014")
        assert not NEW_TABLES & _tables(engine)
        with engine.connect() as conn:
            columns = [r[1] for r in conn.execute(text("PRAGMA table_info(freelance_blocks)"))]
        assert "task_id" not in columns
        assert _blocks(engine, OLD_COLUMNS) == before
        _migrate(engine, "upgrade", "0015")
        assert _blocks(engine, OLD_COLUMNS) == before

    def test_a_run_cut_short_is_finished_by_the_next(self, name):
        engine = _era(name, "0015")
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE freelance_machine_spans"))
            conn.execute(text("UPDATE alembic_version SET version_num = '0014'"))
        _migrate(engine, "upgrade", "0015")
        assert _tables(engine) >= NEW_TABLES


def test_the_era_answers_are_json():
    """The control of the fixtures this file leans on: they exist and parse."""
    for name in ("v56", "v57"):
        assert json.loads((ERAS / f"{name}.json").read_text("utf-8"))
