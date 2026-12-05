"""What the bench reads and what it leans on: two blocks of mine never overlap, the client
timer's total of a day is typed and compared with my clock, and one call gives the whole bench.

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

    def test_my_running_time_cannot_stop_over_a_block(self, client, desk, monkeypatch):
        assert block(client, desk["north"], "17:00", "18:00").status_code == 201
        client.post(f"/api/freelance/tasks/{desk['a']}/here", json={"at": f"{DAY}T16:30"})
        r = client.post("/api/freelance/timer/stop", json={})
        assert r.status_code == 409
        assert r.json()["detail"] == (
            "the time on 'task A' cannot stop there: "
            "it overlaps the block of 17:00-18:00 on 2026-12-02"
        )
        assert client.get("/api/freelance/timer").json()["task_id"] == desk["a"]  # still running
        ok = client.post("/api/freelance/timer/stop", json={"at": f"{DAY}T17:00"})
        assert ok.status_code == 200 and ok.json()["blocks"][0]["minutes"] == 30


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

    def test_my_running_time_counts_up_to_now_on_its_day(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T23:30")
        assert client.post(f"/api/freelance/tasks/{desk['a']}/here", json={}).status_code == 200
        at(monkeypatch, "2026-12-03T00:20")
        # 30 minutes fall on the 2nd and 20 on the 3rd.
        assert self.put(client, desk["north"], 30).json()["my_minutes"] == 30
        tomorrow = self.put(client, desk["north"], 30, day="2026-12-03").json()
        assert (tomorrow["my_minutes"], tomorrow["gap"]) == (20, 10)
        assert self.put(client, desk["south"], 0).json()["my_minutes"] == 0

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
    def test_one_call_gives_the_day(self, client, desk, monkeypatch):
        block(client, desk["north"], "10:00", "11:00", task_id=desk["a"])
        block(client, desk["south"], "12:00", "12:30")
        block(client, desk["north"], "10:00", "11:00", day="2026-12-01")
        client.put(
            "/api/freelance/client-timer",
            json={"source_id": desk["north"], "date": DAY, "minutes": 70},
        )
        client.post(f"/api/freelance/tasks/{desk['b']}/here", json={"at": f"{DAY}T18:40"})
        out = client.get("/api/freelance/bench").json()
        assert (out["now"], out["day"]) == ("2026-12-02T19:00:00", DAY)
        assert (out["timer"]["task_id"], out["timer"]["minutes"]) == (desk["b"], 20)
        assert [t["name"] for t in out["tasks"]] == ["task A", "task B"]
        # "you" lane of the whole range: from the day the earliest task began (1 January) to
        # today, every block, with a task or without one, oldest first.
        assert out["from"] == "2026-01-01T00:00:00"
        assert [(b["date"], b["start_time"], b["task_name"]) for b in out["blocks"]] == [
            ("2026-12-01", "10:00", None),
            (DAY, "10:00", "task A"),
            (DAY, "12:00", None),
        ]
        assert [(t["started_at"], t["submitted_at"]) for t in out["tasks"]] == [
            ("2026-01-01T00:00:00", None),
            ("2026-01-01T00:00:00", None),
        ]
        assert [p["name"] for p in out["projects"]] == ["Reviews"]
        # Only a source with a project has a timer to compare with: 60 of blocks and 20 running.
        assert out["client_timer"] == [
            {
                "source_id": desk["north"],
                "source_name": "Northwind",
                "date": DAY,
                "minutes": 70,
                "my_minutes": 80,
                "gap": -10,
            }
        ]
        assert out["all_waiting"] is False
        before = client.get("/api/freelance/bench?day=2026-12-01").json()
        # ``day`` only picks the day of the client timer: the blocks are the same range.
        assert before["day"] == "2026-12-01" and before["blocks"] == out["blocks"]
        assert before["client_timer"][0]["minutes"] is None

    def test_all_waiting_is_no_task_of_mine_and_every_machine_running(
        self, client, desk, monkeypatch
    ):
        def waiting() -> bool:
            return client.get("/api/freelance/bench").json()["all_waiting"]

        assert waiting() is False  # nothing runs
        client.post(f"/api/freelance/tasks/{desk['a']}/machine/start", json={})
        assert waiting() is False  # B's machine does not run: B is waiting for me
        client.post(f"/api/freelance/tasks/{desk['b']}/machine/start", json={})
        assert waiting() is True
        client.post(f"/api/freelance/tasks/{desk['a']}/here", json={})
        assert waiting() is False  # I am on a task
        client.post("/api/freelance/timer/stop", json={})
        assert waiting() is True
        # A submitted task is out of my hands: it does not hold the chip back.
        end = client.post(f"/api/freelance/tasks/{desk['b']}/machine/end", json={"source": "typed"})
        assert end.status_code == 200, end.text
        sent = client.post(f"/api/freelance/tasks/{desk['b']}/submit", json={})
        assert sent.status_code == 200, sent.text
        out = client.get("/api/freelance/bench").json()
        assert out["all_waiting"] is True
        assert [(t["name"], t["state"]) for t in out["tasks"]] == [
            ("task A", "open"),
            ("task B", "submitted"),
        ]

    def test_an_empty_kronos_has_an_empty_bench(self, client, monkeypatch):
        at(monkeypatch, f"{DAY}T19:00")
        out = client.get("/api/freelance/bench").json()
        assert out == {
            "now": "2026-12-02T19:00:00",
            "day": DAY,
            "from": None,
            "timer": None,
            "tasks": [],
            "blocks": [],
            "projects": [],
            "client_timer": [],
            "all_waiting": False,
        }


class TestTheBackup:
    def test_the_typed_totals_ride_along(self, client, desk):
        client.put(
            "/api/freelance/client-timer",
            json={"source_id": desk["north"], "date": DAY, "minutes": 98},
        )
        backup = client.get("/api/backup").json()
        assert backup["version"] == 11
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


class TestABlockOverMyRunningTime:
    """A block typed over my running time would keep it from stopping at now."""

    def test_it_is_refused_and_the_time_still_stops(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T09:00")
        client.post(f"/api/freelance/tasks/{desk['a']}/here", json={})
        at(monkeypatch, f"{DAY}T12:00")
        over = block(client, desk["north"], "10:00", "11:00")
        assert over.status_code == 422
        assert over.json()["detail"] == (
            "it overlaps my running time on 'task A', since 2026-12-02 09:00"
        )
        assert block(client, desk["south"], "08:30", "09:10").status_code == 422
        assert block(client, desk["north"], "08:00", "09:00").status_code == 201  # it only touches
        earlier = block(client, desk["north"], "07:00", "07:30").json()
        moved = client.put(
            f"/api/freelance/blocks/{earlier['id']}",
            json={
                "date": DAY,
                "source_id": desk["north"],
                "start_time": "07:00",
                "end_time": "09:30",
            },
        )
        assert moved.status_code == 422
        assert block(client, desk["north"], "10:00", "11:00", day="2026-12-01").status_code == 201
        stop = client.post("/api/freelance/timer/stop", json={})
        assert stop.status_code == 200 and stop.json()["blocks"][0]["minutes"] == 180

    def test_time_running_since_yesterday_covers_today_up_to_now(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T23:00")
        client.post(f"/api/freelance/tasks/{desk['a']}/here", json={})
        at(monkeypatch, "2026-12-03T02:00")
        assert block(client, desk["north"], "01:00", "01:30", day="2026-12-03").status_code == 422
        assert block(client, desk["north"], "23:30", "23:50").status_code == 422
        assert block(client, desk["north"], "22:00", "23:00").status_code == 201

    def test_a_block_ahead_of_now_is_in_its_way_too(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T09:00")
        client.post(f"/api/freelance/tasks/{desk['a']}/here", json={})
        at(monkeypatch, f"{DAY}T12:00")
        assert block(client, desk["north"], "14:00", "15:00").status_code == 422
        assert block(client, desk["north"], "08:00", "08:30", day="2026-12-03").status_code == 422
        at(monkeypatch, f"{DAY}T16:00")
        stop = client.post("/api/freelance/timer/stop", json={})
        assert stop.status_code == 200 and stop.json()["blocks"][0]["minutes"] == 420
        assert block(client, desk["north"], "17:00", "18:00").status_code == 201  # nothing runs
