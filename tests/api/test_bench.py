"""What the bench reads and what it leans on: two blocks of mine never overlap, the client
timer's total of a day is typed and compared with my clock, and one call gives the whole bench:
every open task and every task submitted in the range, with its figure, its pay, its blocks and
its machine spans, and what is a plan.

The clock is fixed with ``app.services.clock.FIXED_NOW``; minutes are counted by hand.
"""

from __future__ import annotations

import app.services.clock as clock
import pytest

DAY = "2026-12-02"


def at(monkeypatch, moment: str) -> None:
    monkeypatch.setattr(clock, "FIXED_NOW", f"{moment}:00+01:00")


@pytest.fixture
def desk(client, monkeypatch):
    """Two sources; the first has a project that counts the machine, with tasks A and B."""
    at(monkeypatch, f"{DAY}T19:00")
    north = client.post(
        "/api/freelance/sources", json={"name": "Northwind", "hourly_rate": 50, "currency": "EUR"}
    ).json()["id"]
    south = client.post(
        "/api/freelance/sources", json={"name": "Southbank", "hourly_rate": 40, "currency": "EUR"}
    ).json()["id"]
    pid = client.post(
        "/api/freelance/projects",
        json={
            "source_id": north,
            "name": "Reviews",
            "rule": {"valid_from": "2026-12-01", "counts_machine": True, "min_hours": 4},
        },
    ).json()["id"]
    a = client.post(
        "/api/freelance/tasks",
        json={"project_id": pid, "name": "task A", "started_at": "2026-01-01T00:00"},
    ).json()["id"]
    b = client.post(
        "/api/freelance/tasks",
        json={"project_id": pid, "name": "task B", "started_at": "2026-01-01T00:00"},
    ).json()["id"]
    return {"north": north, "south": south, "project": pid, "a": a, "b": b}


def block(client, source: int, start: str, end: str, day: str = DAY, **extra):
    return client.post(
        "/api/freelance/blocks",
        json={"date": day, "source_id": source, "start_time": start, "end_time": end, **extra},
    )


class TestBlocksNeverOverlap:
    def test_a_block_over_another_is_refused_whatever_the_source(self, client, desk):
        assert block(client, desk["north"], "10:00", "11:00", task_id=desk["a"]).status_code == 201
        r = block(client, desk["south"], "10:30", "11:30")
        assert r.status_code == 422
        assert r.json()["detail"] == (
            "it overlaps the block of 10:00-11:00 on 'task A' on 2026-12-02"
        )
        inside = block(client, desk["north"], "10:15", "10:45")
        around = block(client, desk["north"], "09:00", "12:00")
        assert (inside.status_code, around.status_code) == (422, 422)
        assert len(client.get(f"/api/freelance/blocks?from={DAY}&to={DAY}").json()) == 1

    def test_blocks_that_touch_or_have_no_times_or_are_on_another_day_are_fine(self, client, desk):
        assert block(client, desk["north"], "10:00", "11:00").status_code == 201
        assert block(client, desk["north"], "11:00", "12:00").status_code == 201
        assert block(client, desk["north"], "09:00", "10:00").status_code == 201
        assert block(client, desk["north"], "10:00", "11:00", day="2026-12-03").status_code == 201
        hours = client.post(
            "/api/freelance/blocks", json={"date": DAY, "source_id": desk["north"], "hours": 5}
        )
        assert hours.status_code == 201

    def test_moving_a_block_onto_another_is_refused_and_onto_itself_is_not(self, client, desk):
        first = block(client, desk["north"], "10:00", "11:00").json()
        second = block(client, desk["north"], "11:00", "12:00").json()
        body = {"date": DAY, "source_id": desk["north"]}
        url = f"/api/freelance/blocks/{second['id']}"
        clash = client.put(url, json={**body, "start_time": "10:55", "end_time": "12:00"})
        assert clash.status_code == 422 and "10:00-11:00" in clash.json()["detail"]
        longer = client.put(url, json={**body, "start_time": "11:00", "end_time": "12:30"})
        assert longer.status_code == 200 and longer.json()["minutes"] == 90
        other_day = client.put(
            f"/api/freelance/blocks/{first['id']}",
            json={**body, "date": "2026-12-03", "start_time": "10:00", "end_time": "11:00"},
        )
        assert other_day.status_code == 200

    def test_a_note_can_be_fixed_on_blocks_that_already_overlap(self, client, desk):
        """A restore stores a file as it is, so overlapping blocks can exist."""
        backup = client.get("/api/backup").json()
        row = {"date": DAY, "source_id": desk["north"], "minutes": 60, "rate": 50}
        backup["freelance_blocks"] = [
            {**row, "start_time": "10:00", "end_time": "11:00"},
            {**row, "start_time": "10:30", "end_time": "11:30"},
        ]
        assert client.post("/api/restore", json=backup).status_code == 200
        late = client.get(f"/api/freelance/blocks?from={DAY}").json()[1]
        same = {
            "date": DAY,
            "source_id": desk["north"],
            "start_time": late["start_time"],
            "end_time": late["end_time"],
        }
        url = f"/api/freelance/blocks/{late['id']}"
        assert client.put(url, json={**same, "notes": "fixed"}).status_code == 200
        assert client.put(url, json={**same, "end_time": "11:35"}).status_code == 422


class TestTheClientTimer:
    def put(self, client, source: int, minutes, day: str = DAY):
        return client.put(
            "/api/freelance/client-timer",
            json={"source_id": source, "date": day, "minutes": minutes},
        )

    def test_the_gap_is_typed_minus_my_clock_of_that_source(self, client, desk):
        block(client, desk["north"], "10:00", "11:00", task_id=desk["a"])  # 60
        block(client, desk["north"], "12:00", "12:30")  # 30, no task: still my clock
        block(client, desk["south"], "13:00", "15:00")  # another source's clock
        r = self.put(client, desk["north"], 98)
        assert r.status_code == 200
        assert r.json() == {
            "source_id": desk["north"],
            "source_name": "Northwind",
            "date": DAY,
            "minutes": 98,
            "my_minutes": 90,
            "gap": 8,
        }
        assert self.put(client, desk["north"], 85).json()["gap"] == -5  # typed again: replaced
        rows = client.get(f"/api/freelance/client-timer?from={DAY}&to={DAY}").json()
        assert [(x["source_id"], x["minutes"]) for x in rows] == [(desk["north"], 85)]

    def test_a_plan_counts_nothing_and_a_straddling_block_counts_up_to_now(
        self, client, desk, monkeypatch
    ):
        # Now is 19:00. 17:00-18:00 is over (60), 18:30-19:30 straddles now (30 of 60), 20:00-21:00
        # is ahead (0).
        block(client, desk["north"], "17:00", "18:00")
        block(client, desk["north"], "18:30", "19:30", task_id=desk["a"])
        block(client, desk["north"], "20:00", "21:00", task_id=desk["a"])
        assert self.put(client, desk["north"], 90).json()["my_minutes"] == 90
        # An hour later the straddling block is whole and the plan has started.
        at(monkeypatch, f"{DAY}T20:30")
        later = self.put(client, desk["north"], 90).json()
        assert (later["my_minutes"], later["gap"]) == (60 + 60 + 30, -60)

    def test_null_takes_it_away_and_bad_bodies_are_refused(self, client, desk):
        self.put(client, desk["north"], 98)
        gone = self.put(client, desk["north"], None)
        assert gone.status_code == 200 and gone.json()["minutes"] is None
        assert gone.json()["gap"] is None
        assert client.get("/api/freelance/client-timer").json() == []
        assert self.put(client, 999, 10).status_code == 422
        assert self.put(client, desk["north"], -1).status_code == 422
        assert self.put(client, desk["north"], 1441).status_code == 422

    def test_it_goes_with_its_source_and_with_the_data(self, client, desk):
        self.put(client, desk["south"], 15)
        self.put(client, desk["north"], 98)
        assert client.delete(f"/api/freelance/sources/{desk['south']}").status_code == 204
        assert [x["source_id"] for x in client.get("/api/freelance/client-timer").json()] == [
            desk["north"]
        ]
        assert client.delete("/api/data").status_code == 200
        assert client.get("/api/freelance/client-timer").json() == []


class TestTheBench:
    def test_one_call_gives_the_range(self, client, desk):
        block(client, desk["north"], "10:00", "11:00", task_id=desk["a"])
        block(client, desk["south"], "12:00", "12:30")
        block(client, desk["north"], "10:00", "11:00", day="2026-12-01")
        client.post(
            f"/api/freelance/tasks/{desk['b']}/machine-spans",
            json={"started_at": f"{DAY}T18:00", "ended_at": f"{DAY}T18:40", "label": "1A"},
        )
        out = client.get("/api/freelance/bench?from=2026-12-01&to=2026-12-03").json()
        assert (out["now"], out["from"], out["to"]) == (
            "2026-12-02T19:00:00",
            "2026-12-01",
            "2026-12-03",
        )
        assert set(out) == {"now", "from", "to", "tasks", "loose_blocks", "projects"}
        assert [t["name"] for t in out["tasks"]] == ["task A", "task B"]
        a, b = out["tasks"]
        assert [(x["date"], x["start_time"], x["task_ids"]) for x in a["blocks"]] == [
            (DAY, "10:00", [desk["a"]])
        ]
        assert (a["counted_minutes"], a["my_minutes"], a["minimum_minutes"]) == (60, 60, 240)
        assert a["target_minutes"] is None and a["position"] == 0 and b["position"] == 1
        assert [(m["label"], m["minutes"], m["planned"]) for m in b["machine_spans"]] == [
            ("1A", 40, False)
        ]
        assert (b["counted_minutes"], b["machine_minutes"]) == (40, 40)
        # What is of no task is listed apart, from the days asked for.
        assert [(x["date"], x["start_time"], x["task_ids"]) for x in out["loose_blocks"]] == [
            ("2026-12-01", "10:00", []),
            (DAY, "12:00", []),
        ]
        assert [p["name"] for p in out["projects"]] == ["Reviews"]
        assert "client_timer" not in out and "timer" not in out

    def test_the_default_range_starts_at_the_earliest_open_task_and_runs_a_week_ahead(
        self, client, desk
    ):
        out = client.get("/api/freelance/bench").json()
        assert (out["from"], out["to"]) == ("2026-01-01", "2026-12-09")
        client.post(f"/api/freelance/tasks/{desk['a']}/submit", json={})
        client.post(f"/api/freelance/tasks/{desk['b']}/submit", json={})
        quiet = client.get("/api/freelance/bench").json()  # no task is open: 14 days back
        assert (quiet["from"], quiet["to"]) == ("2026-11-18", "2026-12-09")

    def test_open_tasks_always_and_submitted_ones_only_when_submitted_in_the_range(
        self, client, desk
    ):
        client.post(f"/api/freelance/tasks/{desk['a']}/submit", json={"at": "2026-12-01T10:00"})
        listed = lambda q: [  # noqa: E731
            (t["name"], t["state"]) for t in client.get(f"/api/freelance/bench?{q}").json()["tasks"]
        ]
        assert listed("from=2026-12-01&to=2026-12-01") == [
            ("task B", "open"),
            ("task A", "submitted"),
        ]
        assert listed("from=2026-12-02&to=2026-12-03") == [("task B", "open")]

    def test_a_plan_is_marked_and_a_straddling_block_is_not(self, client, desk):
        block(client, desk["north"], "18:30", "19:30", task_id=desk["a"])
        block(client, desk["north"], "20:00", "21:00", task_id=desk["a"])
        block(client, desk["north"], "19:30", "19:45", task_id=desk["a"])
        a = client.get(f"/api/freelance/bench?from={DAY}&to={DAY}").json()["tasks"][0]
        assert [
            (b["start_time"], b["planned"], b["counted_minutes"], b["minutes"]) for b in a["blocks"]
        ] == [
            ("18:30", False, 30, 60),
            ("19:30", True, 0, 15),
            ("20:00", True, 0, 60),
        ]
        assert (a["counted_minutes"], a["planned_my_minutes"]) == (30, 30 + 15 + 60)

    def test_it_pays_what_task_money_gives(self, client, desk):
        post = client.post
        post(
            f"/api/freelance/projects/{desk['project']}/rules",
            json={
                "valid_from": "2026-12-01",
                "counts_machine": True,
                "pay_per_task": True,
                "on_submit": 100,
                "on_accept": 400,
            },
        )
        block(client, desk["north"], "10:00", "11:00", task_id=desk["a"])
        post(f"/api/freelance/tasks/{desk['a']}/submit", json={})
        out = client.get("/api/freelance/bench").json()
        by_name = {t["name"]: t for t in out["tasks"]}
        a, b = by_name["task A"], by_name["task B"]
        money = [
            m for m in client.get("/api/freelance/task-money").json() if m["task_id"] == desk["a"]
        ]
        assert sum(m["amount"] for m in money) == 100.0 == a["pays"]
        assert (b["pays"], a["currency"]) == (0.0, "EUR")
        assert a["pay"]["pending"] == 400.0

    def test_a_block_that_starts_exactly_now_is_a_plan_that_counts_nothing(self, client, desk):
        block(client, desk["north"], "19:00", "19:15", task_id=desk["a"])
        a = client.get(f"/api/freelance/bench?from={DAY}&to={DAY}").json()["tasks"][0]
        (only,) = a["blocks"]
        assert (only["planned"], only["counted_minutes"], only["minutes"]) == (True, 0, 15)

    def test_an_empty_kronos_has_an_empty_bench(self, client, monkeypatch):
        at(monkeypatch, f"{DAY}T19:00")
        out = client.get("/api/freelance/bench").json()
        assert out == {
            "now": "2026-12-02T19:00:00",
            "from": "2026-11-18",
            "to": "2026-12-09",
            "tasks": [],
            "loose_blocks": [],
            "projects": [],
        }

    def test_to_before_from_is_refused(self, client, desk):
        r = client.get("/api/freelance/bench?from=2026-12-03&to=2026-12-01")
        assert r.status_code == 422


class TestTheBackup:
    def test_the_typed_totals_ride_along(self, client, desk):
        client.put(
            "/api/freelance/client-timer",
            json={"source_id": desk["north"], "date": DAY, "minutes": 98},
        )
        backup = client.get("/api/backup").json()
        assert backup["version"] == 12
        assert backup["freelance_client_timer"] == [
            {"source_id": desk["north"], "date": DAY, "minutes": 98}
        ]
        client.put(
            "/api/freelance/client-timer",
            json={"source_id": desk["north"], "date": DAY, "minutes": 5},
        )
        assert client.post("/api/restore", json=backup).status_code == 200
        again = client.get("/api/backup").json()
        assert again["freelance_client_timer"] == backup["freelance_client_timer"]

    def test_a_version_7_file_restores_and_wipes_them(self, client, desk):
        client.put(
            "/api/freelance/client-timer",
            json={"source_id": desk["north"], "date": DAY, "minutes": 98},
        )
        old = client.get("/api/backup").json()
        old["version"] = 7
        del old["freelance_client_timer"]
        assert client.post("/api/restore", json=old).status_code == 200
        assert client.get("/api/freelance/client-timer").json() == []

    def test_bad_rows_are_refused_and_nothing_changes(self, client, desk):
        backup = client.get("/api/backup").json()
        row = {"source_id": desk["north"], "date": DAY, "minutes": 98}
        unknown = {**backup, "freelance_client_timer": [{**row, "source_id": 999}]}
        r = client.post("/api/restore", json=unknown)
        assert r.status_code == 422 and "unknown income source 999" in r.json()["detail"]
        twice = {**backup, "freelance_client_timer": [row, {**row, "minutes": 1}]}
        r = client.post("/api/restore", json=twice)
        assert r.status_code == 422 and "two client timer totals" in r.json()["detail"]
        assert [t["name"] for t in client.get("/api/freelance/tasks").json()] == [
            "task A",
            "task B",
        ]


class TestTheMigration:
    """0016 only adds a table; the helpers and the era fixtures are those of the tasks' file."""

    TABLE = "freelance_client_timer_days"

    @pytest.mark.parametrize("name", ["v56", "v57"])
    def test_up_down_and_up_again_move_no_block(self, name):
        from tests.api.test_tasks_backup import OLD_COLUMNS, _blocks, _era, _migrate, _tables

        engine = _era(name, "0015")
        before = _blocks(engine, OLD_COLUMNS)
        assert before and self.TABLE not in _tables(engine)
        _migrate(engine, "upgrade", "0016")
        assert self.TABLE in _tables(engine)
        _migrate(engine, "upgrade", "0016")  # a second run finds it there
        _migrate(engine, "downgrade", "0015")
        assert self.TABLE not in _tables(engine)
        _migrate(engine, "upgrade", "head")
        assert self.TABLE in _tables(engine) and _blocks(engine, OLD_COLUMNS) == before
