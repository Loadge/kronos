"""Shared time through the API: one block of mine on several tasks.

A block shared by two tasks is still ONE block: my clock and every sum of hours count it once, each
of its tasks counts it whole, and by the hour it bills once. Every figure below is counted by hand
on a clock face (minutes), beside the assertion. The source N pays 60 an hour (so a minute is a
euro), the tasks are "task A", "task B" and "task C" of one project, the day is 2 December 2026
and the app's clock says 12:00 unless a test moves it.
"""

from __future__ import annotations

import copy
import csv
import io

import app.services.clock as clock
import pytest
from sqlalchemy import text

from tests.api.test_tasks_backup import _era, _migrate

DAY = "2026-12-02"
NEXT = "2026-12-03"


def at(monkeypatch, moment: str) -> None:
    monkeypatch.setattr(clock, "FIXED_NOW", f"{moment}:00+01:00")


def post(client, path: str, body: dict | None = None, status: int = 200):
    r = client.post(f"/api/freelance{path}", json=body or {})
    assert r.status_code == status, r.text
    return r.json()


@pytest.fixture
def desk(client, monkeypatch):
    at(monkeypatch, f"{DAY}T12:00")
    n = post(client, "/sources", {"name": "Northwind", "hourly_rate": 60, "currency": "EUR"}, 201)
    s = post(client, "/sources", {"name": "Southbank", "hourly_rate": 60, "currency": "EUR"}, 201)
    rule = {"valid_from": "2026-12-01", "counts_machine": True}
    p = post(client, "/projects", {"source_id": n["id"], "name": "Reviews", "rule": rule}, 201)
    q = post(client, "/projects", {"source_id": s["id"], "name": "Other", "rule": rule}, 201)
    ids = {}
    for name in ("task A", "task B", "task C"):
        ids[name] = post(
            client,
            "/tasks",
            {"project_id": p["id"], "name": name, "started_at": "2026-01-01T00:00"},
            201,
        )["id"]
    ids["task X"] = post(
        client,
        "/tasks",
        {"project_id": q["id"], "name": "task X", "started_at": "2026-01-01T00:00"},
        201,
    )["id"]
    return {"n": n["id"], "s": s["id"], "project": p["id"], **ids}


def block(client, source: int, start: str, end: str, task: int | None = None, day: str = DAY):
    body = {"date": day, "source_id": source, "start_time": start, "end_time": end}
    if task is not None:
        body["task_id"] = task
    return post(client, "/blocks", body, 201)


def my_time(client, task: int, start: str, end: str, share: bool = False, status: int = 200, **kw):
    body = {"start": f"{DAY}T{start}", "end": f"{DAY}T{end}", "share": share, **kw}
    return post(client, f"/tasks/{task}/my-time", body, status)


def day_blocks(client, day: str = DAY) -> list[tuple[str, str, str]]:
    """(start, end, "task A + task B") of the blocks of a day, oldest first."""
    rows = client.get(f"/api/freelance/blocks?from={day}&to={day}").json()
    rows.sort(key=lambda b: b["start_time"] or "")
    return [
        (
            b["start_time"],
            b["end_time"],
            " + ".join(
                ([b["task_name"]] if b["task_name"] else []) + [a["task_name"] for a in b["also"]]
            ),
        )
        for b in rows
    ]


def task(client, task_id: int) -> dict:
    return client.get(f"/api/freelance/tasks/{task_id}").json()


def clock_minutes(client, source: int, day: str = DAY) -> int:
    """My clock of the day for a source, read through the client timer's gap."""
    r = client.put(
        "/api/freelance/client-timer", json={"source_id": source, "date": day, "minutes": 0}
    )
    return r.json()["my_minutes"]


class TestTheOverlay:
    def test_sharing_over_the_end_of_a_block_cuts_it_and_counts_by_hand(self, client, desk):
        """A has 10:00-11:00 (60). B shares 10:30-11:30 (60): 10:00-10:30 stays A (30),
        10:30-11:00 becomes A + B (30), 11:00-11:30 is B alone (30). My clock is 90 (10:00 to
        11:30), A is 30 + 30 = 60, B is 30 + 30 = 60, and by the hour 90 minutes at 60 an hour bill
        90.00 (not 120.00: the shared half hour bills once)."""
        a, b = desk["task A"], desk["task B"]
        first = block(client, desk["n"], "10:00", "11:00", a)
        out = my_time(client, b, "10:30", "11:30", share=True)
        assert [(o["start_time"], o["end_time"], o["action"]) for o in out] == [
            ("10:30", "11:00", "shared"),
            ("11:00", "11:30", "added"),
        ]
        assert out[0]["id"] == first["id"]
        assert [(c["start_time"], c["end_time"]) for c in out[0]["cut"]] == [("10:00", "10:30")]
        assert [a["task_name"] for a in out[0]["also"]] == ["task B"]
        assert day_blocks(client) == [
            ("10:00", "10:30", "task A"),
            ("10:30", "11:00", "task A + task B"),
            ("11:00", "11:30", "task B"),
        ]
        assert clock_minutes(client, desk["n"]) == 90
        assert task(client, a)["my_minutes"] == 60
        assert task(client, b)["my_minutes"] == 60
        amounts = [x["amount"] for x in client.get(f"/api/freelance/blocks?from={DAY}").json()]
        assert sum(amounts) == 90.0

    def test_repeating_the_call_changes_nothing(self, client, desk):
        """The same 10:30-11:30 again: every block it meets already holds B, so the day is the
        three blocks of before, with the same ids, and the answer says 'kept'."""
        a, b = desk["task A"], desk["task B"]
        block(client, desk["n"], "10:00", "11:00", a)
        my_time(client, b, "10:30", "11:30", share=True)
        before = client.get(f"/api/freelance/blocks?from={DAY}").json()
        again = my_time(client, b, "10:30", "11:30", share=True)
        assert [o["action"] for o in again] == ["kept", "kept"]
        assert client.get(f"/api/freelance/blocks?from={DAY}").json() == before
        assert len(before) == 3

    def test_sharing_over_a_block_without_a_task_gives_it_the_task(self, client, desk, monkeypatch):
        """A block with no task, 14:00-15:00 (60), and B over 14:00-15:00: the block is B's, as
        its first task. B has 60."""
        block(client, desk["n"], "14:00", "15:00")
        at(monkeypatch, f"{DAY}T16:00")
        out = my_time(client, desk["task B"], "14:00", "15:00", share=True)
        assert [o["action"] for o in out] == ["shared"] and out[0]["task_name"] == "task B"
        assert out[0]["also"] == [] and out[0]["cut"] == []
        assert day_blocks(client) == [("14:00", "15:00", "task B")]
        assert task(client, desk["task B"])["my_minutes"] == 60

    def test_sharing_over_two_blocks_with_a_gap(self, client, desk):
        """A has 09:00-09:30 and 10:00-10:30 (60 in all). B shares 09:15-10:15 (60): the day
        becomes 09:00-09:15 A (15), 09:15-09:30 A + B (15), 09:30-10:00 B (30, the gap),
        10:00-10:15 A + B (15), 10:15-10:30 A (15). My clock is 90 (09:00 to 10:30), A 60, B
        15 + 30 + 15 = 60."""
        a, b = desk["task A"], desk["task B"]
        block(client, desk["n"], "09:00", "09:30", a)
        block(client, desk["n"], "10:00", "10:30", a)
        out = my_time(client, b, "09:15", "10:15", share=True)
        assert [(o["start_time"], o["end_time"], o["action"]) for o in out] == [
            ("09:15", "09:30", "shared"),
            ("09:30", "10:00", "added"),
            ("10:00", "10:15", "shared"),
        ]
        assert day_blocks(client) == [
            ("09:00", "09:15", "task A"),
            ("09:15", "09:30", "task A + task B"),
            ("09:30", "10:00", "task B"),
            ("10:00", "10:15", "task A + task B"),
            ("10:15", "10:30", "task A"),
        ]
        assert clock_minutes(client, desk["n"]) == 90
        assert (task(client, a)["my_minutes"], task(client, b)["my_minutes"]) == (60, 60)

    def test_sharing_across_midnight_is_cut_at_midnight(self, client, desk, monkeypatch):
        """A has 23:00-23:45 on the 2nd. B shares from 23:30 to 00:30 the next day: the 2nd gets
        23:00-23:30 A (30), 23:30-23:45 A + B (15) and 23:45-23:59 B (14: a block ends at 23:59 at
        the latest); the 3rd gets 00:00-00:30 B (30). B is 15 + 14 + 30 = 59."""
        a, b = desk["task A"], desk["task B"]
        at(monkeypatch, f"{NEXT}T12:00")
        block(client, desk["n"], "23:00", "23:45", a)
        out = post(
            client,
            f"/tasks/{b}/my-time",
            {"start": f"{DAY}T23:30", "end": f"{NEXT}T00:30", "share": True},
        )
        assert [(o["date"], o["start_time"], o["end_time"]) for o in out] == [
            (DAY, "23:30", "23:45"),
            (DAY, "23:45", "23:59"),
            (NEXT, "00:00", "00:30"),
        ]
        assert day_blocks(client) == [
            ("23:00", "23:30", "task A"),
            ("23:30", "23:45", "task A + task B"),
            ("23:45", "23:59", "task B"),
        ]
        assert day_blocks(client, NEXT) == [("00:00", "00:30", "task B")]
        assert task(client, b)["my_minutes"] == 59

    def test_a_block_of_another_source_in_the_way_refuses_and_writes_nothing(self, client, desk):
        """A has 10:00-11:00 and a block of another source 11:00-12:00 sits in B's 10:30-11:30
        (30 + 30): the whole call is a 422 and A's block is not cut."""
        block(client, desk["n"], "10:00", "11:00", desk["task A"])
        block(client, desk["s"], "11:00", "12:00", desk["task X"])
        before = client.get(f"/api/freelance/blocks?from={DAY}").json()
        r = client.post(
            f"/api/freelance/tasks/{desk['task B']}/my-time",
            json={"start": f"{DAY}T10:30", "end": f"{DAY}T11:30", "share": True},
        )
        assert r.status_code == 422 and "another income source" in r.text
        assert client.get(f"/api/freelance/blocks?from={DAY}").json() == before
        assert task(client, desk["task B"])["my_minutes"] == 0

    def test_without_share_an_overlap_is_refused_and_nothing_is_written(self, client, desk):
        block(client, desk["n"], "10:00", "11:00", desk["task A"])
        before = client.get(f"/api/freelance/blocks?from={DAY}").json()
        r = client.post(
            f"/api/freelance/tasks/{desk['task B']}/my-time",
            json={"start": f"{DAY}T10:30", "end": f"{DAY}T11:30"},
        )
        assert r.status_code == 422 and "it overlaps the block of 10:00-11:00" in r.text
        assert client.get(f"/api/freelance/blocks?from={DAY}").json() == before

    def test_without_share_the_same_times_on_the_same_task_are_already_there(self, client, desk):
        """The exact 10:00-11:00 on A, twice: the first adds one block (60), the second keeps it.
        The same times on B are an overlap."""
        a = desk["task A"]
        first = my_time(client, a, "10:00", "11:00")
        assert [o["action"] for o in first] == ["added"]
        again = my_time(client, a, "10:00", "11:00")
        assert [o["action"] for o in again] == ["kept"] and again[0]["id"] == first[0]["id"]
        assert len(client.get(f"/api/freelance/blocks?from={DAY}").json()) == 1
        assert task(client, a)["my_minutes"] == 60
        my_time(client, desk["task B"], "10:00", "11:00", status=422)

    def test_a_span_across_midnight_without_share_writes_both_days_or_none(
        self, client, desk, monkeypatch
    ):
        """The second day is refused (a block of 00:10-00:20 is there): the first day, which
        would have been fine, is not written either."""
        at(monkeypatch, f"{NEXT}T12:00")
        block(client, desk["n"], "00:10", "00:20", desk["task A"], day=NEXT)
        r = client.post(
            f"/api/freelance/tasks/{desk['task B']}/my-time",
            json={"start": f"{DAY}T23:00", "end": f"{NEXT}T00:30"},
        )
        assert r.status_code == 422
        assert day_blocks(client) == []

    def test_my_running_time_stays_in_the_way(self, client, desk, monkeypatch):
        """I am on A since 09:00 (now 09:30). 08:00-09:30 for B reaches into the running time:
        422. 08:00-09:00 ends where it started: fine (60)."""
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{desk['task A']}/here")
        at(monkeypatch, f"{DAY}T09:30")
        my_time(client, desk["task B"], "08:00", "09:30", share=True, status=422)
        my_time(client, desk["task B"], "08:00", "09:00", share=True)
        assert task(client, desk["task B"])["my_minutes"] == 60

    def test_a_task_of_another_source_cannot_be_written_over_mine(self, client, desk):
        r = client.post(
            "/api/freelance/tasks/999/my-time",
            json={"start": f"{DAY}T10:00", "end": f"{DAY}T11:00"},
        )
        assert r.status_code == 404
        r = client.post(
            f"/api/freelance/tasks/{desk['task A']}/my-time",
            json={"start": f"{DAY}T11:00", "end": f"{DAY}T10:00"},
        )
        assert r.status_code == 422


class TestTheBlocksTasks:
    def test_a_task_is_added_and_taken_off_one_at_a_time(self, client, desk):
        a, b, c = desk["task A"], desk["task B"], desk["task C"]
        blk = block(client, desk["n"], "10:00", "11:00", a)["id"]
        one = post(client, f"/blocks/{blk}/tasks/{b}")
        assert [t["task_name"] for t in one["also"]] == ["task B"]
        post(client, f"/blocks/{blk}/tasks/{b}")  # idempotent
        two = post(client, f"/blocks/{blk}/tasks/{c}")
        assert [t["task_name"] for t in two["also"]] == ["task B", "task C"]
        # the first one leaves: the next becomes first
        r = client.delete(f"/api/freelance/blocks/{blk}/tasks/{a}")
        assert r.status_code == 200
        assert r.json()["task_name"] == "task B"
        assert [t["task_name"] for t in r.json()["also"]] == ["task C"]
        assert client.delete(f"/api/freelance/blocks/{blk}/tasks/{a}").status_code == 404
        client.delete(f"/api/freelance/blocks/{blk}/tasks/{b}")
        last = client.delete(f"/api/freelance/blocks/{blk}/tasks/{c}").json()
        assert last["task_id"] is None and last["also"] == []

    def test_a_block_without_a_task_takes_the_first_as_its_first(self, client, desk):
        blk = block(client, desk["n"], "10:00", "11:00")["id"]
        out = post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        assert out["task_name"] == "task B" and out["also"] == []

    def test_a_task_of_another_source_or_unknown_is_a_422(self, client, desk):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task X']}", status=422)
        post(client, f"/blocks/{blk}/tasks/999", status=422)
        assert client.post("/api/freelance/blocks/999/tasks/1").status_code == 404

    def test_put_sets_the_first_task_and_keeps_the_others(self, client, desk):
        a, b, c = desk["task A"], desk["task B"], desk["task C"]
        blk = block(client, desk["n"], "10:00", "11:00", a)
        post(client, f"/blocks/{blk['id']}/tasks/{b}")
        body = {
            "date": DAY,
            "source_id": desk["n"],
            "start_time": "10:00",
            "end_time": "11:00",
            "task_id": c,
        }
        out = client.put(f"/api/freelance/blocks/{blk['id']}", json=body).json()
        assert out["task_name"] == "task C" and [t["task_name"] for t in out["also"]] == ["task B"]
        # B as the first leaves the others, and drops itself from them
        out = client.put(f"/api/freelance/blocks/{blk['id']}", json={**body, "task_id": b}).json()
        assert out["task_name"] == "task B" and out["also"] == []
        post(client, f"/blocks/{blk['id']}/tasks/{a}")
        out = client.put(f"/api/freelance/blocks/{blk['id']}", json={**body, "task_id": None})
        assert out.json()["task_id"] is None and out.json()["also"] == []
        # a body without task_id leaves every task where it was
        post(client, f"/blocks/{blk['id']}/tasks/{a}")
        post(client, f"/blocks/{blk['id']}/tasks/{b}")
        body.pop("task_id")
        out = client.put(f"/api/freelance/blocks/{blk['id']}", json=body).json()
        assert out["task_name"] == "task A" and [t["task_name"] for t in out["also"]] == ["task B"]

    def test_moving_a_shared_block_to_another_source_is_refused(self, client, desk):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])
        post(client, f"/blocks/{blk['id']}/tasks/{desk['task B']}")
        body = {"date": DAY, "source_id": desk["s"], "start_time": "10:00", "end_time": "11:00"}
        assert client.put(f"/api/freelance/blocks/{blk['id']}", json=body).status_code == 422
        body["task_id"] = desk["task X"]  # a first task of the new source, the others still not
        assert client.put(f"/api/freelance/blocks/{blk['id']}", json=body).status_code == 422

    def test_every_block_answer_says_its_also(self, client, desk):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])
        post(client, f"/blocks/{blk['id']}/tasks/{desk['task B']}")
        expected = [{"task_id": desk["task B"], "task_name": "task B"}]
        assert client.get(f"/api/freelance/blocks/{blk['id']}").json()["also"] == expected
        assert client.get(f"/api/freelance/blocks?from={DAY}").json()[0]["also"] == expected
        bench = client.get(f"/api/freelance/bench?day={DAY}").json()
        assert bench["blocks"][0]["also"] == expected
        spans = client.get(f"/api/freelance/spans?from={DAY}").json()
        assert spans[0]["id"] == f"b{blk['id']}" and spans[0]["also"] == expected
        mine = task(client, desk["task B"])
        # the block's own tasks, whichever task page it is read on: first "task A", also B
        assert [(x["id"], x["task_name"], x["also"]) for x in mine["blocks"]] == [
            (blk["id"], "task A", expected)
        ]
        log = client.get(f"/api/freelance/tasks/{desk['task B']}/log").json()
        assert [(r["minutes"], r["task_name"]) for r in log] == [(60, "task A")]


class TestTheTimerWithSeveralTasks:
    def test_two_tasks_with_overlap_become_three_blocks(self, client, desk, monkeypatch):
        """here A 09:00; here B also 09:20; leave A 09:50; leave 10:10: A alone 09:00-09:20 (20),
        A + B 09:20-09:50 (30), B alone 09:50-10:10 (20). A has 50, B has 50, my clock is 70."""
        a, b = desk["task A"], desk["task B"]
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{a}/here")
        at(monkeypatch, f"{DAY}T09:20")
        post(client, f"/tasks/{b}/here", {"also": True})
        timer = client.get("/api/freelance/timer").json()
        assert [t["task_name"] for t in timer["tasks"]] == ["task A", "task B"]
        assert timer["task_name"] == "task A"
        at(monkeypatch, f"{DAY}T09:50")
        out = post(client, "/timer/stop", {"task_id": a})
        assert out["task"]["name"] == "task A" and len(out["blocks"]) == 1
        timer = client.get("/api/freelance/timer").json()
        assert [t["task_name"] for t in timer["tasks"]] == ["task B"]
        assert timer["started_at"] == f"{DAY}T09:50:00"
        at(monkeypatch, f"{DAY}T10:10")
        post(client, "/timer/stop")
        assert client.get("/api/freelance/timer").json() is None
        assert day_blocks(client) == [
            ("09:00", "09:20", "task A"),
            ("09:20", "09:50", "task A + task B"),
            ("09:50", "10:10", "task B"),
        ]
        assert (task(client, a)["my_minutes"], task(client, b)["my_minutes"]) == (50, 50)
        assert clock_minutes(client, desk["n"]) == 70

    def test_here_on_another_task_stops_both(self, client, desk, monkeypatch):
        """On A + B since 09:00; at 09:40 I am on C only: A + B gets 09:00-09:40 (40 each)."""
        a, b, c = desk["task A"], desk["task B"], desk["task C"]
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{a}/here")
        post(client, f"/tasks/{b}/here", {"also": True})
        at(monkeypatch, f"{DAY}T09:40")
        post(client, f"/tasks/{c}/here")
        assert [t["task_name"] for t in client.get("/api/freelance/timer").json()["tasks"]] == [
            "task C"
        ]
        assert day_blocks(client) == [("09:00", "09:40", "task A + task B")]
        assert (task(client, a)["my_minutes"], task(client, b)["my_minutes"]) == (40, 40)
        assert task(client, a)["running_since"] is None

    def test_here_on_one_of_the_tasks_leaves_the_others(self, client, desk, monkeypatch):
        a, b = desk["task A"], desk["task B"]
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{a}/here")
        post(client, f"/tasks/{b}/here", {"also": True})
        at(monkeypatch, f"{DAY}T09:30")
        post(client, f"/tasks/{a}/here")
        timer = client.get("/api/freelance/timer").json()
        assert [t["task_name"] for t in timer["tasks"]] == ["task A"]
        assert timer["started_at"] == f"{DAY}T09:30:00"
        assert day_blocks(client) == [("09:00", "09:30", "task A + task B")]

    def test_leaving_a_task_i_am_not_on_is_a_409(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{desk['task A']}/here")
        post(client, "/timer/stop", {"task_id": desk["task B"]}, status=409)
        assert client.get("/api/freelance/timer").json()["task_name"] == "task A"
        post(client, "/timer/stop")
        post(client, "/timer/stop", {"task_id": desk["task A"]}, status=409)  # on none at all

    def test_a_task_of_another_source_cannot_be_on_too(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{desk['task A']}/here")
        post(client, f"/tasks/{desk['task X']}/here", {"also": True}, status=409)
        assert [t["task_name"] for t in client.get("/api/freelance/timer").json()["tasks"]] == [
            "task A"
        ]
        # without also it is the plain move to the other source
        at(monkeypatch, f"{DAY}T09:30")
        post(client, f"/tasks/{desk['task X']}/here")
        assert day_blocks(client) == [("09:00", "09:30", "task A")]

    def test_every_task_i_am_on_shows_running_and_counts_live(self, client, desk, monkeypatch):
        """On A since 09:00 and on B too since 09:20; at 09:50 A has run 50 and B 30 (they count
        live, the clock of the source is 50: 09:00 to 09:50, once)."""
        a, b = desk["task A"], desk["task B"]
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{a}/here")
        at(monkeypatch, f"{DAY}T09:20")
        post(client, f"/tasks/{b}/here", {"also": True})
        at(monkeypatch, f"{DAY}T09:50")
        ta, tb = task(client, a), task(client, b)
        assert ta["running_since"] == f"{DAY}T09:20:00" and tb["running_since"] == f"{DAY}T09:20:00"
        assert (ta["my_minutes"], tb["my_minutes"]) == (50, 30)
        bench = client.get(f"/api/freelance/bench?day={DAY}").json()
        assert [t["task_name"] for t in bench["timer"]["tasks"]] == ["task A", "task B"]
        assert clock_minutes(client, desk["n"]) == 50

    def test_stopping_in_the_minute_it_started_makes_no_block(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{desk['task A']}/here")
        post(client, f"/tasks/{desk['task B']}/here", {"also": True})
        post(client, "/timer/stop")
        assert day_blocks(client) == []

    def test_submitting_a_task_i_am_on_leaves_it_and_the_other_goes_on(
        self, client, desk, monkeypatch
    ):
        a, b = desk["task A"], desk["task B"]
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{a}/here")
        post(client, f"/tasks/{b}/here", {"also": True})
        at(monkeypatch, f"{DAY}T09:30")
        post(client, f"/tasks/{a}/submit")
        assert day_blocks(client) == [("09:00", "09:30", "task A + task B")]
        assert [t["task_name"] for t in client.get("/api/freelance/timer").json()["tasks"]] == [
            "task B"
        ]

    def test_the_running_time_counts_in_the_overlap_refusal_of_a_block(
        self, client, desk, monkeypatch
    ):
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{desk['task A']}/here")
        post(client, f"/tasks/{desk['task B']}/here", {"also": True})
        at(monkeypatch, f"{DAY}T09:30")
        r = client.post(
            "/api/freelance/blocks",
            json={"date": DAY, "source_id": desk["n"], "start_time": "08:30", "end_time": "09:15"},
        )
        assert r.status_code == 422 and "'task A' + 'task B'" in r.text


class TestTheFigures:
    def test_a_machine_span_over_a_shared_block_overlaps_once_per_task(self, client, desk):
        """A + B share 10:00-11:00 (60). A's machine ran 10:30-11:30. A counts the machine: its
        time is the join, 10:00 to 11:30 = 90. B has no machine: 60."""
        a, b = desk["task A"], desk["task B"]
        blk = block(client, desk["n"], "10:00", "11:00", a)["id"]
        post(client, f"/blocks/{blk}/tasks/{b}")
        post(
            client,
            f"/tasks/{a}/machine-spans",
            {
                "started_at": f"{DAY}T10:30",
                "ended_at": f"{DAY}T11:30",
                "end_source": "typed",
            },
            201,
        )
        ta, tb = task(client, a), task(client, b)
        assert (ta["my_minutes"], ta["machine_minutes"], ta["task_minutes"]) == (60, 60, 90)
        assert (tb["my_minutes"], tb["machine_minutes"], tb["task_minutes"]) == (60, 0, 60)

    def test_pay_per_task_is_decided_by_the_first_task(self, client, desk):
        """Project P2 pays per task (100 on submit), P1 by the hour at 60. The block 10:00-11:00
        (60) with first task A (by the hour) and shared with Q (per task) bills 60.00; the same
        block with first task Q bills nothing by itself (the task's money is the task's)."""
        per = post(
            client,
            "/projects",
            {
                "source_id": desk["n"],
                "name": "Fixed",
                "rule": {"valid_from": "2026-12-01", "pay_per_task": True, "on_submit": 100},
            },
            201,
        )
        q = post(
            client,
            "/tasks",
            {"project_id": per["id"], "name": "task Q", "started_at": "2026-01-01T00:00"},
            201,
        )["id"]
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        out = post(client, f"/blocks/{blk}/tasks/{q}")
        assert out["amount"] == 60.0
        swapped = client.put(
            f"/api/freelance/blocks/{blk}",
            json={
                "date": DAY,
                "source_id": desk["n"],
                "start_time": "10:00",
                "end_time": "11:00",
                "task_id": q,
            },
        ).json()
        assert swapped["task_name"] == "task Q" and swapped["amount"] == 0.0
        # the first task was replaced (A left), the block's hours are Q's; with A back as the
        # second, both tasks count the 60 minutes whole
        assert (
            task(client, q)["my_minutes"] == 60 and task(client, desk["task A"])["my_minutes"] == 0
        )
        post(client, f"/blocks/{blk}/tasks/{desk['task A']}")
        assert (
            task(client, q)["my_minutes"] == 60 and task(client, desk["task A"])["my_minutes"] == 60
        )

    def test_the_year_summary_counts_a_shared_block_once(self, client, desk):
        """One block 10:00-11:00 on A + B + C is 1 block, 1 hour, 60.00 in the year."""
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        post(client, f"/blocks/{blk}/tasks/{desk['task C']}")
        total = client.get("/api/freelance/summary?year=2026&today=2026-12-02").json()["total"]
        assert (total["blocks"], total["hours"], total["gross_eur"]) == (1, 1.0, 60.0)

    def test_the_client_timer_gap_counts_it_once(self, client, desk):
        """A + B share 10:00-11:00 (60) and the client's timer says 60: no gap."""
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        r = client.put(
            "/api/freelance/client-timer",
            json={"source_id": desk["n"], "date": DAY, "minutes": 60},
        ).json()
        assert (r["my_minutes"], r["gap"]) == (60, 0)

    def test_the_bench_counts_the_clock_of_the_day(self, client, desk):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        bench = client.get(f"/api/freelance/bench?day={DAY}").json()
        assert len(bench["blocks"]) == 1 and bench["blocks"][0]["minutes"] == 60


class TestWhatGuardsTheTasks:
    def test_a_task_that_is_only_shared_cannot_be_deleted_nor_its_project(self, client, desk):
        """B has no block of its own, only a share in A's: it holds time, so it cannot go."""
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        assert client.delete(f"/api/freelance/tasks/{desk['task B']}").status_code == 409
        assert client.delete(f"/api/freelance/projects/{desk['project']}").status_code == 409
        client.delete(f"/api/freelance/blocks/{blk}/tasks/{desk['task B']}")
        assert client.delete(f"/api/freelance/tasks/{desk['task B']}").status_code == 204

    def test_deleting_a_shared_block_leaves_the_tasks_free(self, client, desk):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        assert client.delete(f"/api/freelance/blocks/{blk}").status_code == 204
        assert client.delete(f"/api/freelance/tasks/{desk['task B']}").status_code == 204

    def test_the_data_wipe_takes_the_shares_with_it(self, client, desk, db_engine):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        assert client.delete("/api/data").status_code == 200
        with db_engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM freelance_block_tasks")).scalar() == 0
            assert conn.execute(text("SELECT count(*) FROM freelance_blocks")).scalar() == 0

    def test_a_source_with_a_shared_block_cannot_be_deleted(self, client, desk):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        assert client.delete(f"/api/freelance/sources/{desk['n']}").status_code == 409

    def test_deleting_a_task_i_am_on_with_another_goes_on_for_the_other(
        self, client, desk, monkeypatch
    ):
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{desk['task A']}/here")
        post(client, f"/tasks/{desk['task B']}/here", {"also": True})
        assert client.delete(f"/api/freelance/tasks/{desk['task A']}").status_code == 204
        timer = client.get("/api/freelance/timer").json()
        assert [t["task_name"] for t in timer["tasks"]] == ["task B"]


class TestTheCsv:
    def test_the_task_column_joins_the_names(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T16:00")
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        block(client, desk["n"], "12:00", "13:00", desk["task C"])
        block(client, desk["n"], "14:00", "15:00")
        rows = list(csv.reader(io.StringIO(client.get("/api/freelance/export.csv").text)))
        header = rows[0]
        project, name = header.index("project"), header.index("task")
        assert [(r[project], r[name]) for r in rows[1:]] == [
            ("Reviews", "task A + task B"),
            ("Reviews", "task C"),
            ("", ""),
        ]


class TestTheBackup:
    def test_the_round_trip_is_identical_and_says_version_10(self, client, desk, monkeypatch):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        post(client, f"/blocks/{blk}/tasks/{desk['task C']}")
        at(monkeypatch, f"{DAY}T11:30")
        post(client, f"/tasks/{desk['task A']}/here")
        post(client, f"/tasks/{desk['task B']}/here", {"also": True})
        first = client.get("/api/backup").json()
        assert first["version"] == 11
        assert first["freelance_blocks"][0]["also_task_ids"] == [desk["task B"], desk["task C"]]
        assert [t["task_id"] for t in first["freelance_timers"]] == [desk["task A"], desk["task B"]]
        assert "freelance_timer" not in first
        assert client.post("/api/restore", json=first).status_code == 200
        second = client.get("/api/backup").json()
        first.pop("exported_at")
        second.pop("exported_at")
        assert second == first
        assert [t["task_name"] for t in client.get("/api/freelance/timer").json()["tasks"]] == [
            "task A",
            "task B",
        ]

    def test_a_version_9_file_with_its_one_timer_still_restores(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T11:30")
        post(client, f"/tasks/{desk['task A']}/here")
        backup = client.get("/api/backup").json()
        old = copy.deepcopy(backup)
        old["version"] = 9
        old["freelance_timer"] = old.pop("freelance_timers")[0]
        for b in old["freelance_blocks"]:
            b.pop("also_task_ids", None)
        assert client.post("/api/restore", json=old).status_code == 200
        timer = client.get("/api/freelance/timer").json()
        assert [t["task_name"] for t in timer["tasks"]] == ["task A"]

    @pytest.mark.parametrize(
        ("edit", "words"),
        [
            (lambda b, d: b["freelance_blocks"][0].update(also_task_ids=[999]), "unknown task 999"),
            (
                lambda b, d: b["freelance_blocks"][0].update(also_task_ids=[d["task X"]]),
                "does not belong to",
            ),
            (
                lambda b, d: b["freelance_blocks"][0].update(also_task_ids=[d["task A"]]),
                "has a task twice",
            ),
            (
                lambda b, d: b["freelance_blocks"][0].update(
                    also_task_ids=[d["task B"], d["task B"]]
                ),
                "has a task twice",
            ),
            (
                lambda b, d: b["freelance_blocks"][0].update(task_id=None),
                "no first task",
            ),
        ],
    )
    def test_a_file_that_points_nowhere_is_refused_and_changes_nothing(
        self, client, desk, edit, words
    ):
        blk = block(client, desk["n"], "10:00", "11:00", desk["task A"])["id"]
        post(client, f"/blocks/{blk}/tasks/{desk['task B']}")
        good = client.get("/api/backup").json()
        bad = copy.deepcopy(good)
        edit(bad, desk)
        r = client.post("/api/restore", json=bad)
        assert r.status_code == 422 and words in r.text
        again = client.get("/api/backup").json()
        good.pop("exported_at")
        again.pop("exported_at")
        assert again == good


TABLE = "freelance_block_tasks"


def _tables(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).scalars()
        )


def _indexes(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = :t"),
                {"t": TABLE},
            ).scalars()
        )


@pytest.mark.parametrize("name", ["v56", "v57"])
class TestTheMigration:
    """0018 only adds a table: the blocks, the timers and the tasks are what they were."""

    def test_up_adds_the_table_and_moves_nothing(self, name):
        engine = _era(name, "0017")
        with engine.connect() as conn:
            before = [tuple(r) for r in conn.execute(text("SELECT * FROM freelance_blocks"))]
        assert TABLE not in _tables(engine)
        _migrate(engine, "upgrade", "0018")
        assert TABLE in _tables(engine)
        with engine.connect() as conn:
            assert [
                tuple(r) for r in conn.execute(text("SELECT * FROM freelance_blocks"))
            ] == before
            assert conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar() == 0

    def test_down_and_up_again(self, name):
        engine = _era(name, "0018")
        with engine.connect() as conn:
            before = [tuple(r) for r in conn.execute(text("SELECT * FROM freelance_blocks"))]
        _migrate(engine, "downgrade", "0017")
        assert TABLE not in _tables(engine)
        with engine.connect() as conn:
            assert [
                tuple(r) for r in conn.execute(text("SELECT * FROM freelance_blocks"))
            ] == before
        _migrate(engine, "upgrade", "0018")
        assert TABLE in _tables(engine)

    def test_a_run_cut_short_is_finished_by_the_next(self, name):
        engine = _era(name, "0018")
        with engine.begin() as conn:  # the table was made, the index was not, the version is old
            conn.execute(text(f"DROP INDEX ix_{TABLE}_task_id"))
            conn.execute(text("UPDATE alembic_version SET version_num = '0017'"))
        assert f"ix_{TABLE}_task_id" not in _indexes(engine)
        _migrate(engine, "upgrade", "0018")
        assert f"ix_{TABLE}_task_id" in _indexes(engine)

    def test_a_downgrade_that_finds_no_table_is_quiet(self, name):
        engine = _era(name, "0018")
        with engine.begin() as conn:
            conn.execute(text(f"DROP TABLE {TABLE}"))
        _migrate(engine, "downgrade", "0017")
        assert TABLE not in _tables(engine)
