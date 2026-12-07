"""Nothing runs: the migration that closes what was running, and the backups that say so.

Each case of the migration is a database built by hand at 0019 (the era fixtures, plus the rows
below), migrated with the clock pinned, and read back row by row. Every figure is counted on a clock
face. The tasks: "task A" and "task B" of the project Reviews (source 2, 60 an hour in euros) and
"task C" of the project Other (source 1, 90 an hour in dollars).
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.api.test_tasks_backup import _era, _migrate, _tables

NOW = "2026-12-04T12:00:00+01:00"
TIMERS = "freelance_timers"
BLOCKS = "id, date, start_time, end_time, minutes, task_id, source_id, rate, currency, fx_rate"


@pytest.fixture(autouse=True)
def _pinned(monkeypatch):
    monkeypatch.setenv("KRONOS_NOW", NOW)
    monkeypatch.setenv("TZ", "Europe/Madrid")


def world(*rows: str):
    """A database at 0019 with the tasks above and ``rows`` (INSERT statements) on top."""
    engine = _era("v57", "0019")
    stmts = [
        "INSERT INTO freelance_projects (id, source_id, name, archived, position)"
        " VALUES (1, 2, 'Reviews', 0, 0)",
        "INSERT INTO freelance_projects (id, source_id, name, archived, position)"
        " VALUES (2, 1, 'Other', 0, 1)",
        "INSERT INTO freelance_tasks (id, project_id, name, position, started_at)"
        " VALUES (1, 1, 'task A', 0, '2026-01-01 00:00:00')",
        "INSERT INTO freelance_tasks (id, project_id, name, position, started_at)"
        " VALUES (2, 1, 'task B', 1, '2026-01-01 00:00:00')",
        "INSERT INTO freelance_tasks (id, project_id, name, position, started_at)"
        " VALUES (3, 2, 'task C', 0, '2026-01-01 00:00:00')",
        *rows,
    ]
    with engine.begin() as conn:
        for stmt in stmts:
            conn.execute(text(stmt))
    return engine


def timer(row: int, task: int, started: str) -> str:
    return (
        f"INSERT INTO freelance_timers (id, task_id, started_at) VALUES"
        f" ({row}, {task}, '{started}:00.000000')"
    )


def running_span(row: int, task: int, started: str, label: str | None = None) -> str:
    tag = "NULL" if label is None else f"'{label}'"
    return (
        "INSERT INTO freelance_machine_spans (id, task_id, started_at, last_seen_at, label)"
        f" VALUES ({row}, {task}, '{started}:00.000000', '{started}:00.000000', {tag})"
    )


def closed_span(row: int, task: int, started: str, ended: str, source: str = "file") -> str:
    return (
        "INSERT INTO freelance_machine_spans (id, task_id, started_at, ended_at, end_source)"
        f" VALUES ({row}, {task}, '{started}:00.000000', '{ended}:00.000000', '{source}')"
    )


def my_block(row: int, day: str, start: str | None, end: str | None, source: int = 2) -> str:
    when = f"'{start}', '{end}'" if start else "NULL, NULL"
    minutes = 60
    if start:
        minutes = (int(end[:2]) * 60 + int(end[3:])) - (int(start[:2]) * 60 + int(start[3:]))
    return (
        "INSERT INTO freelance_blocks (id, date, source_id, minutes, start_time, end_time,"
        " rate, currency, notes)"
        f" VALUES ({row}, '{day}', {source}, {minutes}, {when}, 60, 'EUR', 'by hand')"
    )


def made(engine) -> list[tuple]:
    """The timed blocks the migration wrote: the ones written by hand carry a note."""
    with engine.connect() as conn:
        return [
            tuple(r)[1:]
            for r in conn.execute(
                text(
                    f"SELECT {BLOCKS} FROM freelance_blocks"
                    " WHERE start_time IS NOT NULL AND notes IS NULL ORDER BY date, start_time, id"
                )
            )
        ]


def links(engine) -> list[tuple[int, int]]:
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                text(
                    "SELECT b.start_time, l.task_id FROM freelance_block_tasks l"
                    " JOIN freelance_blocks b ON b.id = l.block_id ORDER BY b.date, b.start_time"
                )
            )
        ]


def spans(engine) -> list[tuple]:
    with engine.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                text(
                    "SELECT id, task_id, substr(started_at, 1, 16), substr(ended_at, 1, 16),"
                    " end_source, label FROM freelance_machine_spans ORDER BY id"
                )
            )
        ]


def rows_of(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar()


class TestUp:
    def test_nothing_running_changes_nothing_but_the_table(self):
        engine = world(closed_span(1, 1, "2026-12-03 09:00", "2026-12-03 10:00"))
        before = spans(engine)
        blocks = rows_of(engine, "freelance_blocks")
        assert TIMERS in _tables(engine)
        _migrate(engine, "upgrade", "0020")
        assert TIMERS not in _tables(engine)
        assert spans(engine) == before and rows_of(engine, "freelance_blocks") == blocks

    def test_my_time_running_on_one_task_becomes_blocks_split_at_midnight(self):
        # Since 3 Dec 22:30 to 4 Dec 12:00: 22:30-23:59 (89), 00:00-12:00 (720).
        engine = world(timer(1, 1, "2026-12-03 22:30"))
        _migrate(engine, "upgrade", "0020")
        assert made(engine) == [
            ("2026-12-03", "22:30", "23:59", 89, 1, 2, 60.0, "EUR", None),
            ("2026-12-04", "00:00", "12:00", 720, 1, 2, 60.0, "EUR", None),
        ]
        assert links(engine) == [] and TIMERS not in _tables(engine)

    def test_running_for_days_makes_a_block_for_each_day(self):
        # Since 1 Dec 20:00: 20:00-23:59 (239), two whole days (1439 each, 00:00-23:59), then
        # 00:00-12:00 on the 4th (720).
        engine = world(timer(1, 1, "2026-12-01 20:00"))
        _migrate(engine, "upgrade", "0020")
        assert [(d, s, e, m) for d, s, e, m, *_ in made(engine)] == [
            ("2026-12-01", "20:00", "23:59", 239),
            ("2026-12-02", "00:00", "23:59", 1439),
            ("2026-12-03", "00:00", "23:59", 1439),
            ("2026-12-04", "00:00", "12:00", 720),
        ]

    def test_my_time_running_on_two_tasks_becomes_one_shared_block(self):
        engine = world(timer(1, 1, "2026-12-04 09:00"), timer(2, 2, "2026-12-04 09:00"))
        _migrate(engine, "upgrade", "0020")
        assert made(engine) == [("2026-12-04", "09:00", "12:00", 180, 1, 2, 60.0, "EUR", None)]
        assert links(engine) == [("09:00", 2)]  # first task: the lowest timer id; B rides along

    def test_a_machine_running_ends_now_as_typed_and_a_closed_one_is_left_alone(self):
        engine = world(
            running_span(1, 1, "2026-12-04 08:00", "1A"),
            closed_span(2, 2, "2026-12-03 09:00", "2026-12-03 10:00", "file"),
        )
        _migrate(engine, "upgrade", "0020")
        assert spans(engine) == [
            (1, 1, "2026-12-04 08:00", "2026-12-04 12:00", "typed", "1A"),
            (2, 2, "2026-12-03 09:00", "2026-12-03 10:00", "file", None),
        ]

    def test_a_machine_that_ran_for_days_ends_now_whatever_its_length(self):
        engine = world(running_span(1, 1, "2026-11-28 08:00"))
        _migrate(engine, "upgrade", "0020")
        assert spans(engine) == [(1, 1, "2026-11-28 08:00", "2026-12-04 12:00", "typed", None)]

    def test_a_machine_that_began_after_now_ends_where_it_began(self):
        engine = world(running_span(1, 1, "2026-12-04 13:00"))
        _migrate(engine, "upgrade", "0020")
        assert spans(engine) == [(1, 1, "2026-12-04 13:00", "2026-12-04 13:00", "typed", None)]

    def test_my_time_and_a_machine_both_running(self):
        engine = world(timer(1, 1, "2026-12-04 10:00"), running_span(1, 1, "2026-12-04 09:00"))
        _migrate(engine, "upgrade", "0020")
        assert made(engine) == [("2026-12-04", "10:00", "12:00", 120, 1, 2, 60.0, "EUR", None)]
        assert spans(engine) == [(1, 1, "2026-12-04 09:00", "2026-12-04 12:00", "typed", None)]

    def test_running_time_over_blocks_written_by_hand_is_cut_around_them(self):
        # 09:00 to 12:00 with my blocks 10:00-10:30 (task B) and 11:30-12:30 (another source):
        # what is there wins, so what is left is 09:00-10:00 and 10:30-11:30.
        engine = world(
            timer(1, 1, "2026-12-04 09:00"),
            my_block(901, "2026-12-04", "10:00", "10:30"),
            my_block(902, "2026-12-04", "11:30", "12:30", source=1),
        )
        _migrate(engine, "upgrade", "0020")
        assert [(s, e, m) for _d, s, e, m, *_ in made(engine)] == [
            ("09:00", "10:00", 60),
            ("10:30", "11:30", 60),
        ]
        with engine.connect() as conn:  # the two written by hand are as they were
            kept = conn.execute(
                text(
                    "SELECT id, start_time, end_time FROM freelance_blocks"
                    " WHERE notes = 'by hand' ORDER BY id"
                )
            ).fetchall()
        assert [tuple(r) for r in kept] == [(901, "10:00", "10:30"), (902, "11:30", "12:30")]

    def test_running_time_that_a_block_covers_whole_makes_no_block(self):
        engine = world(
            timer(1, 1, "2026-12-04 10:00"), my_block(901, "2026-12-04", "09:00", "13:00")
        )
        _migrate(engine, "upgrade", "0020")
        assert made(engine) == []
        assert TIMERS not in _tables(engine)

    def test_a_block_that_only_touches_does_not_cut(self):
        engine = world(
            timer(1, 1, "2026-12-04 09:00"),
            my_block(901, "2026-12-04", "08:00", "09:00"),
            my_block(902, "2026-12-04", "12:00", "13:00"),
        )
        _migrate(engine, "upgrade", "0020")
        assert [(s, e) for _d, s, e, *_ in made(engine)] == [("09:00", "12:00")]

    def test_a_block_entered_as_hours_cuts_nothing(self):
        engine = world(timer(1, 1, "2026-12-04 09:00"), my_block(901, "2026-12-04", None, None))
        _migrate(engine, "upgrade", "0020")
        assert [(s, e) for _d, s, e, *_ in made(engine)] == [("09:00", "12:00")]

    def test_a_timer_that_starts_at_or_after_now_makes_no_block(self):
        engine = world(timer(1, 1, "2026-12-04 12:00"), timer(2, 3, "2026-12-04 13:00"))
        _migrate(engine, "upgrade", "0020")
        assert made(engine) == [] and TIMERS not in _tables(engine)

    def test_a_dollar_block_takes_the_rate_of_its_source_and_day_or_none(self, monkeypatch):
        # Task C is of source 1 (90 a dollar-hour). On 3 Mar the source has a block with a rate of
        # 1.085 (era block 2): the new block takes it; on 4 Mar none has one.
        engine = world(timer(1, 3, "2026-03-03 10:00"))
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE freelance_tasks SET started_at = '2026-03-01 00:00:00' WHERE id = 3")
            )
        monkeypatch.setenv("KRONOS_NOW", "2026-03-04T11:00:00+01:00")
        _migrate(engine, "upgrade", "0020")
        got = made(engine)
        assert [(d, s, e, m, c, r, cur, fx) for d, s, e, m, c, _s, r, cur, fx in got] == [
            ("2026-03-03", "10:00", "23:59", 839, 3, 90.0, "USD", 1.085),
            ("2026-03-04", "00:00", "11:00", 660, 3, 90.0, "USD", None),
        ]


class TestDownAndUp:
    def test_down_makes_the_empty_table_and_up_again_moves_nothing(self):
        engine = world(timer(1, 1, "2026-12-04 09:00"), running_span(1, 2, "2026-12-04 08:00"))
        _migrate(engine, "upgrade", "0020")
        first = (made(engine), spans(engine), rows_of(engine, "freelance_blocks"))
        _migrate(engine, "downgrade", "0019")
        assert TIMERS in _tables(engine) and rows_of(engine, TIMERS) == 0
        assert (made(engine), spans(engine)) == first[:2]  # what was running stays what it became
        _migrate(engine, "upgrade", "0020")
        assert TIMERS not in _tables(engine)
        assert (made(engine), spans(engine), rows_of(engine, "freelance_blocks")) == first

    def test_a_downgrade_that_finds_the_table_is_quiet(self):
        engine = world()
        _migrate(engine, "upgrade", "0020")
        _migrate(engine, "downgrade", "0019")
        with engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = '0020'"))
        _migrate(engine, "downgrade", "0019")
        assert TIMERS in _tables(engine)

    def test_a_run_cut_short_is_finished_by_the_next_without_doubling_a_block(self):
        # The state a run leaves when it dies between two timers: the first one's blocks are
        # written and its row is gone, the table and the second timer are still there, the
        # version is still 0019. The second one is 07:00 to now, around the block that is there.
        engine = world(timer(1, 1, "2026-12-04 09:00"))
        _migrate(engine, "upgrade", "0020")
        assert [(s, e) for _d, s, e, *_ in made(engine)] == [("09:00", "12:00")]
        _migrate(engine, "downgrade", "0019")
        with engine.begin() as conn:
            conn.execute(text(timer(2, 1, "2026-12-04 07:00")))
        _migrate(engine, "upgrade", "0020")
        assert [(s, e) for _d, s, e, *_ in made(engine)] == [("07:00", "09:00"), ("09:00", "12:00")]

    def test_the_head_is_the_models(self):
        engine = world()
        _migrate(engine, "upgrade", "head")
        assert TIMERS not in _tables(engine)


# ---------- a backup that still has live clocks ---------------------------------------------------


def post(client, path: str, body: dict | None = None, status: int = 200):
    r = client.post(f"/api/freelance{path}", json=body or {})
    assert r.status_code == status, r.text
    return r.json()


@pytest.fixture
def desk(client):
    n = post(client, "/sources", {"name": "Northwind", "hourly_rate": 60, "currency": "EUR"}, 201)
    p = post(client, "/projects", {"source_id": n["id"], "name": "Reviews"}, 201)
    ids = {}
    for name in ("task A", "task B"):
        body = {"project_id": p["id"], "name": name, "started_at": "2026-12-01T00:00"}
        ids[name] = post(client, "/tasks", body, 201)["id"]
    return {"n": n["id"], **ids}


def old_file(client, desk, **extra) -> dict:
    """The backup of the day, said as a version 11 file with what ran then."""
    file = client.get("/api/backup").json()
    file["version"] = 11
    file.update(extra)
    return file


def timed(client) -> list[tuple]:
    rows = client.get("/api/freelance/blocks?from=2026-12-01&to=2026-12-31").json()
    rows.sort(key=lambda b: (b["date"], b["start_time"] or ""))
    return [
        (
            b["date"],
            b["start_time"],
            b["end_time"],
            b["minutes"],
            b["task_name"],
            [a["task_name"] for a in b["also"]],
        )
        for b in rows
    ]


class TestARestoreOfAnOldFile:
    def test_my_running_time_becomes_blocks_up_to_the_moment_of_the_restore(
        self, client, desk, monkeypatch
    ):
        monkeypatch.setattr("app.services.clock.FIXED_NOW", NOW)
        file = old_file(
            client,
            desk,
            freelance_timers=[
                {"task_id": desk["task A"], "started_at": "2026-12-04T09:00"},
                {"task_id": desk["task B"], "started_at": "2026-12-04T09:00"},
            ],
        )
        assert client.post("/api/restore", json=file).status_code == 200
        assert timed(client) == [("2026-12-04", "09:00", "12:00", 180, "task A", ["task B"])]
        assert "freelance_timers" not in client.get("/api/backup").json()

    def test_the_blocks_of_the_file_win_over_the_running_time(self, client, desk, monkeypatch):
        monkeypatch.setattr("app.services.clock.FIXED_NOW", NOW)
        mine = {
            "date": "2026-12-04",
            "source_id": desk["n"],
            "minutes": 30,
            "start_time": "10:00",
            "end_time": "10:30",
            "rate": 60.0,
            "currency": "EUR",
        }
        file = old_file(
            client,
            desk,
            freelance_blocks=[mine],
            freelance_timers=[{"task_id": desk["task A"], "started_at": "2026-12-04T09:00"}],
        )
        assert client.post("/api/restore", json=file).status_code == 200
        assert [(s, e) for _d, s, e, *_ in timed(client)] == [
            ("09:00", "10:00"),
            ("10:00", "10:30"),
            ("10:30", "12:00"),
        ]
        assert [t for *_, t, _also in timed(client)] == ["task A", None, "task A"]

    def test_a_running_machine_ends_at_the_moment_of_the_restore(self, client, desk, monkeypatch):
        monkeypatch.setattr("app.services.clock.FIXED_NOW", NOW)
        file = old_file(
            client,
            desk,
            freelance_machine_spans=[
                {"task_id": desk["task A"], "started_at": "2026-12-04T08:00", "label": "1A"},
                {
                    "task_id": desk["task B"],
                    "started_at": "2026-12-03T08:00",
                    "ended_at": "2026-12-03T09:00",
                    "end_source": "file",
                },
            ],
        )
        assert client.post("/api/restore", json=file).status_code == 200
        got = client.get("/api/backup").json()["freelance_machine_spans"]
        assert [(m["started_at"][:16], m["ended_at"][:16], m["label"]) for m in got] == [
            ("2026-12-03T08:00", "2026-12-03T09:00", None),
            ("2026-12-04T08:00", "2026-12-04T12:00", "1A"),
        ]

    def test_a_timer_that_starts_after_the_restore_makes_no_block(self, client, desk, monkeypatch):
        monkeypatch.setattr("app.services.clock.FIXED_NOW", NOW)
        file = old_file(
            client,
            desk,
            freelance_timers=[{"task_id": desk["task A"], "started_at": "2026-12-04T13:00"}],
        )
        assert client.post("/api/restore", json=file).status_code == 200
        assert timed(client) == []

    def test_a_file_with_nothing_running_is_what_it_was(self, client, desk, monkeypatch):
        monkeypatch.setattr("app.services.clock.FIXED_NOW", NOW)
        body = {"started_at": "2026-12-03T08:00", "ended_at": "2026-12-03T09:00"}
        post(client, f"/tasks/{desk['task A']}/machine-spans", body, 201)
        first = client.get("/api/backup").json()
        old = {**first, "version": 11}
        old["freelance_machine_spans"] = [
            {**m, "end_source": "typed", "last_seen_at": None, "noticed_at": None}
            for m in first["freelance_machine_spans"]
        ]
        assert client.post("/api/restore", json=old).status_code == 200
        again = client.get("/api/backup").json()
        first.pop("exported_at")
        again.pop("exported_at")
        assert again == first
