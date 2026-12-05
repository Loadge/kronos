"""The range of a task: from its start to its end, and the time that must lie inside it.

A task starts at ``started_at`` and ends when it was submitted, or now while it is open (plus two
minutes of slack every moment gets). Time written on a task, by any writer, must lie inside. The
sentences, the limits and the sums below are worked out by hand: the app's clock says Friday 4
December 2026, 12:00, unless a test moves it, and "task A" began on Wednesday 2 December at 19:07.
"""

from __future__ import annotations

import copy
from datetime import date, datetime

import app.services.clock as clock
import pytest
from app.models import FreelanceBlock, FreelanceTimer, MachineSpan
from sqlalchemy import text

from tests.api.test_task_pay import PER_TASK, _summary, _task_pay
from tests.api.test_tasks_backup import _era, _migrate, _stable

NOW = "2026-12-04T12:00"
START = "2026-12-02T19:07"
BEFORE = "'task A' starts at 2026-12-02 19:07: this is before it"


def at(monkeypatch, moment: str) -> None:
    monkeypatch.setattr(clock, "FIXED_NOW", f"{moment}:00+01:00")


def post(client, path: str, body: dict | None = None, status: int = 200):
    r = client.post(f"/api/freelance{path}", json=body or {})
    assert r.status_code == status, r.text
    return r.json()


def put(client, path: str, body: dict, status: int = 200):
    r = client.put(f"/api/freelance{path}", json=body)
    assert r.status_code == status, r.text
    return r.json()


def get(client, path: str):
    r = client.get(f"/api/freelance{path}")
    assert r.status_code == 200, r.text
    return r.json()


def refused(r, message: str) -> None:
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == message


@pytest.fixture
def desk(client, monkeypatch):
    """Northwind (60 an hour) with the project Reviews and "task A", which began on 2 December at
    19:07; Southbank with its own project and "task X"."""
    at(monkeypatch, NOW)
    n = post(client, "/sources", {"name": "Northwind", "hourly_rate": 60, "currency": "EUR"}, 201)
    s = post(client, "/sources", {"name": "Southbank", "hourly_rate": 60, "currency": "EUR"}, 201)
    rule = {"valid_from": "2026-12-01", "counts_machine": True}
    p = post(client, "/projects", {"source_id": n["id"], "name": "Reviews", "rule": rule}, 201)
    q = post(client, "/projects", {"source_id": s["id"], "name": "Other", "rule": rule}, 201)
    a = post(client, "/tasks", {"project_id": p["id"], "name": "task A", "started_at": START}, 201)
    x = post(client, "/tasks", {"project_id": q["id"], "name": "task X", "started_at": START}, 201)
    return {"n": n["id"], "s": s["id"], "project": p["id"], "a": a["id"], "x": x["id"]}


def make_task(client, desk, name: str, started_at: str | None = None) -> int:
    body = {"project_id": desk["project"], "name": name}
    if started_at:
        body["started_at"] = started_at
    return post(client, "/tasks", body, 201)["id"]


def block_body(desk, day: str, start: str | None, end: str | None, task: int | None, **kw) -> dict:
    body = {"date": day, "source_id": desk["n"], **kw}
    if start:
        body.update(start_time=start, end_time=end)
    if task is not None:
        body["task_id"] = task
    return body


def blocks_of(client) -> list[dict]:
    return get(client, "/blocks")


def spans_of(client, task: int) -> list[dict]:
    return get(client, f"/tasks/{task}")["machine_spans"]


# ---------- the start ------------------------------------------------------------------------


class TestTheStart:
    def test_a_new_task_starts_now(self, client, desk):
        t = post(client, "/tasks", {"project_id": desk["project"], "name": "task B"}, 201)
        assert (t["started_at"], t["submitted_at"]) == ("2026-12-04T12:00:00", None)

    def test_a_given_start_is_kept_and_the_task_says_it(self, client, desk):
        t = get(client, f"/tasks/{desk['a']}")
        assert t["started_at"] == "2026-12-02T19:07:00" and t["submitted_at"] is None

    def test_a_start_in_the_future_is_refused_beyond_two_minutes(self, client, desk):
        body = {"project_id": desk["project"], "name": "task B"}
        r = client.post("/api/freelance/tasks", json={**body, "started_at": "2026-12-04T12:03"})
        refused(r, "2026-12-04T12:03 has not happened yet")
        ok = post(client, "/tasks", {**body, "started_at": "2026-12-04T12:02"}, 201)
        assert ok["started_at"] == "2026-12-04T12:02:00"
        assert len(get(client, "/tasks?state=all")) == 3  # A, X and B: the refused one is not there

    def test_moving_the_start_earlier_is_always_fine(self, client, desk):
        post(client, "/blocks", block_body(desk, "2026-12-02", "19:30", "20:00", desk["a"]), 201)
        t = put(client, f"/tasks/{desk['a']}", {"started_at": "2026-11-20T08:00"})
        assert t["started_at"] == "2026-11-20T08:00:00" and t["name"] == "task A"

    def test_moving_it_later_than_the_first_block_is_refused_and_up_to_it_is_fine(
        self, client, desk
    ):
        post(client, "/blocks", block_body(desk, "2026-12-02", "19:30", "20:00", desk["a"]), 201)
        r = client.put(f"/api/freelance/tasks/{desk['a']}", json={"started_at": "2026-12-02T19:31"})
        refused(r, "'task A' has time from 2026-12-02 19:30: it cannot start after that")
        assert get(client, f"/tasks/{desk['a']}")["started_at"] == "2026-12-02T19:07:00"
        t = put(client, f"/tasks/{desk['a']}", {"started_at": "2026-12-02T19:30"})
        assert t["started_at"] == "2026-12-02T19:30:00"

    def test_a_machine_span_and_my_running_time_hold_the_start_too(self, client, desk):
        post(client, f"/tasks/{desk['a']}/machine/start", {"at": "2026-12-02T20:00"}, 201)
        r = client.put(f"/api/freelance/tasks/{desk['a']}", json={"started_at": "2026-12-02T20:01"})
        refused(r, "'task A' has time from 2026-12-02 20:00: it cannot start after that")
        b = make_task(client, desk, "task B", "2026-12-04T08:00")
        post(client, f"/tasks/{b}/here", {"at": "2026-12-04T09:00"})
        r = client.put(f"/api/freelance/tasks/{b}", json={"started_at": "2026-12-04T09:01"})
        refused(r, "'task B' has time from 2026-12-04 09:00: it cannot start after that")

    def test_hours_without_a_time_hold_the_start_at_midnight_of_their_day(self, client, desk):
        post(client, "/blocks", block_body(desk, "2026-12-03", None, None, desk["a"], hours=2), 201)
        r = client.put(f"/api/freelance/tasks/{desk['a']}", json={"started_at": "2026-12-03T00:01"})
        refused(r, "'task A' has time from 2026-12-03 00:00: it cannot start after that")
        put(client, f"/tasks/{desk['a']}", {"started_at": "2026-12-03T00:00"})

    def test_a_submitted_task_cannot_start_after_it_ended(self, client, desk):
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T10:00"})
        r = client.put(f"/api/freelance/tasks/{desk['a']}", json={"started_at": "2026-12-03T10:01"})
        refused(
            r,
            "'task A' was submitted at 2026-12-03 10:00: it cannot start after that",
        )

    def test_the_start_cannot_be_moved_into_the_future(self, client, desk):
        r = client.put(f"/api/freelance/tasks/{desk['a']}", json={"started_at": "2026-12-04T12:03"})
        refused(r, "2026-12-04T12:03 has not happened yet")

    def test_a_rename_keeps_the_start_and_an_empty_body_is_refused(self, client, desk):
        t = put(client, f"/tasks/{desk['a']}", {"name": "task A2"})
        assert (t["name"], t["started_at"]) == ("task A2", "2026-12-02T19:07:00")
        assert client.put(f"/api/freelance/tasks/{desk['a']}", json={}).status_code == 422


# ---------- a block of mine -------------------------------------------------------------------


class TestABlockOfMine:
    def test_created_before_the_start_it_is_refused_and_nothing_is_written(self, client, desk):
        body = block_body(desk, "2026-12-02", "19:00", "19:06", desk["a"])
        refused(client.post("/api/freelance/blocks", json=body), BEFORE)
        body = block_body(desk, "2026-12-02", "19:00", "19:30", desk["a"])  # crosses the start
        refused(client.post("/api/freelance/blocks", json=body), BEFORE)
        assert blocks_of(client) == []

    def test_created_inside_it_is_accepted_up_to_the_slack_of_now(self, client, desk):
        for start, end in (("19:07", "19:30"), ("12:00", "12:02")):
            day = "2026-12-02" if start == "19:07" else "2026-12-04"
            post(client, "/blocks", block_body(desk, day, start, end, desk["a"]), 201)
        assert len(blocks_of(client)) == 2

    def test_created_after_now_on_an_open_task_is_refused(self, client, desk):
        body = block_body(desk, "2026-12-04", "12:30", "13:00", desk["a"])
        refused(
            client.post("/api/freelance/blocks", json=body),
            "'task A' is still open: 2026-12-04 13:00 has not happened yet",
        )
        body = block_body(desk, "2026-12-04", "12:00", "12:03", desk["a"])
        refused(
            client.post("/api/freelance/blocks", json=body),
            "'task A' is still open: 2026-12-04 12:03 has not happened yet",
        )
        assert blocks_of(client) == []

    def test_created_after_the_submission_it_is_refused(self, client, desk):
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T10:00"})
        sentence = "'task A' was submitted at 2026-12-03 10:00: this is after it"
        body = block_body(desk, "2026-12-03", "10:00", "10:01", desk["a"])
        refused(client.post("/api/freelance/blocks", json=body), sentence)
        body = block_body(desk, "2026-12-03", "09:30", "10:00", desk["a"])  # ends where it ended
        post(client, "/blocks", body, 201)
        assert len(blocks_of(client)) == 1

    def test_hours_without_a_time_are_checked_by_their_day(self, client, desk):
        refused(
            client.post(
                "/api/freelance/blocks",
                json=block_body(desk, "2026-12-01", None, None, desk["a"], hours=1),
            ),
            "'task A' starts at 2026-12-02 19:07: 2026-12-01 is before it",
        )
        refused(
            client.post(
                "/api/freelance/blocks",
                json=block_body(desk, "2026-12-05", None, None, desk["a"], hours=1),
            ),
            "'task A' is still open: 2026-12-05 has not happened yet",
        )
        for day in ("2026-12-02", "2026-12-04"):  # the days of the range, ends included
            post(client, "/blocks", block_body(desk, day, None, None, desk["a"], hours=1), 201)
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-04T09:00"})
        refused(
            client.post(
                "/api/freelance/blocks",
                json=block_body(desk, "2026-12-05", None, None, desk["a"], hours=1),
            ),
            "'task A' was submitted at 2026-12-04 09:00: 2026-12-05 is after it",
        )

    def test_a_block_without_a_task_is_not_checked_anywhere(self, client, desk):
        post(client, "/blocks", block_body(desk, "2020-01-01", "08:00", "09:00", None), 201)
        post(client, "/blocks", block_body(desk, "2030-01-01", "08:00", "09:00", None), 201)
        post(client, "/blocks", block_body(desk, "2020-01-02", None, None, None, hours=3), 201)
        mine = blocks_of(client)[0]
        put(client, f"/blocks/{mine['id']}", block_body(desk, "2019-05-05", "10:00", "11:00", None))
        assert [b["date"] for b in blocks_of(client)] == ["2019-05-05", "2020-01-02", "2030-01-01"]

    def test_moved_out_of_the_range_it_is_refused_and_stays_where_it_was(self, client, desk):
        made = post(
            client, "/blocks", block_body(desk, "2026-12-03", "10:00", "11:00", desk["a"]), 201
        )
        path = f"/blocks/{made['id']}"
        refused(
            client.put(
                f"/api/freelance{path}",
                json=block_body(desk, "2026-12-02", "19:00", "19:50", desk["a"]),
            ),
            BEFORE,
        )
        refused(
            client.put(
                f"/api/freelance{path}",
                json=block_body(desk, "2026-12-04", "12:30", "13:00", desk["a"]),
            ),
            "'task A' is still open: 2026-12-04 13:00 has not happened yet",
        )
        kept = get(client, path)
        assert (kept["date"], kept["start_time"], kept["end_time"]) == (
            "2026-12-03",
            "10:00",
            "11:00",
        )
        moved = put(client, path, block_body(desk, "2026-12-03", "10:30", "11:30", desk["a"]))
        assert moved["start_time"] == "10:30"

    def test_a_note_fixed_on_a_block_already_outside_is_not_checked(self, client, desk, db_session):
        # A block from before ranges existed (or a restored file) lies outside; fixing its note
        # does not move it, so it is not refused.
        legacy = FreelanceBlock(
            date=date(2026, 12, 1),
            source_id=desk["n"],
            minutes=60,
            start_time="09:00",
            end_time="10:00",
            rate=60,
            currency="EUR",
            task_id=desk["a"],
        )
        db_session.add(legacy)
        db_session.commit()
        body = block_body(desk, "2026-12-01", "09:00", "10:00", desk["a"], notes="fixed")
        assert put(client, f"/blocks/{legacy.id}", body)["notes"] == "fixed"
        body["start_time"] = "09:05"  # moving it is checked
        refused(client.put(f"/api/freelance/blocks/{legacy.id}", json=body), BEFORE)

    def test_giving_a_block_a_task_by_put_is_checked(self, client, desk):
        made = post(client, "/blocks", block_body(desk, "2026-12-01", "09:00", "10:00", None), 201)
        r = client.put(
            f"/api/freelance/blocks/{made['id']}",
            json=block_body(desk, "2026-12-01", "09:00", "10:00", desk["a"]),
        )
        refused(r, BEFORE)
        assert get(client, f"/blocks/{made['id']}")["task_id"] is None

    def test_adding_a_task_to_a_block_checks_the_block_against_it(self, client, desk):
        early = post(client, "/blocks", block_body(desk, "2026-12-01", "09:00", "10:00", None), 201)
        refused(client.post(f"/api/freelance/blocks/{early['id']}/tasks/{desk['a']}"), BEFORE)
        assert get(client, f"/blocks/{early['id']}")["task_id"] is None
        hours = post(
            client, "/blocks", block_body(desk, "2026-12-01", None, None, None, hours=2), 201
        )
        refused(
            client.post(f"/api/freelance/blocks/{hours['id']}/tasks/{desk['a']}"),
            "'task A' starts at 2026-12-02 19:07: 2026-12-01 is before it",
        )
        late = post(client, "/blocks", block_body(desk, "2026-12-03", "09:00", "10:00", None), 201)
        out = post(client, f"/blocks/{late['id']}/tasks/{desk['a']}")
        assert out["task_id"] == desk["a"]
        post(client, f"/blocks/{late['id']}/tasks/{desk['a']}")  # already on it: nothing changes

    def test_a_shared_block_must_fit_every_task_it_is_on(self, client, desk):
        b = make_task(client, desk, "task B", "2026-12-03T08:00")
        shared = post(
            client, "/blocks", block_body(desk, "2026-12-03", "09:00", "10:00", desk["a"]), 201
        )
        post(
            client, f"/blocks/{shared['id']}/tasks/{b}"
        )  # inside A (from 2 Dec) and B (from 3 Dec)
        # Moved to 2 December evening it fits A and not B, which is named.
        body = block_body(desk, "2026-12-02", "20:00", "21:00", desk["a"])
        refused(
            client.put(f"/api/freelance/blocks/{shared['id']}", json=body),
            "'task B' starts at 2026-12-03 08:00: this is before it",
        )
        kept = get(client, f"/blocks/{shared['id']}")
        assert (kept["date"], [t["task_name"] for t in kept["also"]]) == ("2026-12-03", ["task B"])
        # A block already on A at 20:00 on the 2nd cannot gain B.
        early = post(
            client, "/blocks", block_body(desk, "2026-12-02", "20:00", "21:00", desk["a"]), 201
        )
        refused(
            client.post(f"/api/freelance/blocks/{early['id']}/tasks/{b}"),
            "'task B' starts at 2026-12-03 08:00: this is before it",
        )
        assert get(client, f"/blocks/{early['id']}")["also"] == []


# ---------- my time written over the past ---------------------------------------------------------


class TestMyTime:
    def test_before_the_start_it_is_refused_and_nothing_is_written(self, client, desk):
        body = {"start": "2026-12-02T18:00", "end": "2026-12-02T19:30"}
        refused(client.post(f"/api/freelance/tasks/{desk['a']}/my-time", json=body), BEFORE)
        assert blocks_of(client) == []

    def test_after_now_on_an_open_task_it_is_refused(self, client, desk):
        body = {"start": "2026-12-04T11:00", "end": "2026-12-04T13:00"}
        refused(
            client.post(f"/api/freelance/tasks/{desk['a']}/my-time", json=body),
            "'task A' is still open: 2026-12-04 13:00 has not happened yet",
        )
        assert blocks_of(client) == []

    def test_after_the_submission_it_is_refused(self, client, desk):
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T10:00"})
        body = {"start": "2026-12-03T09:00", "end": "2026-12-03T10:30"}
        refused(
            client.post(f"/api/freelance/tasks/{desk['a']}/my-time", json=body),
            "'task A' was submitted at 2026-12-03 10:00: this is after it",
        )

    def test_inside_it_is_written(self, client, desk):
        out = post(
            client,
            f"/tasks/{desk['a']}/my-time",
            {"start": "2026-12-02T19:07", "end": "2026-12-02T20:07"},
        )
        assert [(o["start_time"], o["end_time"], o["minutes"]) for o in out] == [
            ("19:07", "20:07", 60)
        ]

    def test_sharing_over_a_block_checks_the_span_for_the_task_that_gains_it(self, client, desk):
        b = make_task(client, desk, "task B", "2026-12-03T00:00")
        post(client, "/blocks", block_body(desk, "2026-12-02", "20:00", "21:00", desk["a"]), 201)
        body = {"start": "2026-12-02T20:00", "end": "2026-12-02T21:00", "share": True}
        refused(
            client.post(f"/api/freelance/tasks/{b}/my-time", json=body),
            "'task B' starts at 2026-12-03 00:00: this is before it",
        )
        assert blocks_of(client)[0]["also"] == []


# ---------- machine spans -----------------------------------------------------------------------


class TestAMachineSpan:
    def test_started_before_the_task_began_it_is_refused(self, client, desk):
        r = client.post(
            f"/api/freelance/tasks/{desk['a']}/machine/start", json={"at": "2026-12-02T19:00"}
        )
        refused(r, BEFORE)
        assert spans_of(client, desk["a"]) == []
        post(client, f"/tasks/{desk['a']}/machine/start", {"at": "2026-12-02T19:07"}, 201)

    def test_written_in_one_call_it_is_checked_at_both_ends(self, client, desk):
        path = f"/api/freelance/tasks/{desk['a']}/machine-spans"
        refused(
            client.post(
                path,
                json={
                    "started_at": "2026-12-02T19:00",
                    "ended_at": "2026-12-02T19:30",
                    "end_source": "typed",
                },
            ),
            BEFORE,
        )
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T10:00"})
        refused(
            client.post(
                path,
                json={
                    "started_at": "2026-12-03T09:00",
                    "ended_at": "2026-12-03T10:01",
                    "end_source": "typed",
                },
            ),
            "'task A' was submitted at 2026-12-03 10:00: this is after it",
        )
        assert spans_of(client, desk["a"]) == []
        ok = post(
            client,
            f"/tasks/{desk['a']}/machine-spans",
            {
                "started_at": "2026-12-03T09:00",
                "ended_at": "2026-12-03T10:00",
                "end_source": "typed",
            },
            201,
        )
        assert ok["minutes"] == 60

    def test_an_open_task_has_no_span_ending_in_the_future(self, client, desk):
        r = client.post(
            f"/api/freelance/tasks/{desk['a']}/machine-spans",
            json={
                "started_at": "2026-12-04T11:00",
                "ended_at": "2026-12-04T12:03",
                "end_source": "typed",
            },
        )
        assert r.status_code == 422 and "has not happened yet" in r.json()["detail"]

    def test_corrected_out_of_the_range_it_is_refused_and_a_label_is_not_checked(
        self, client, desk, db_session
    ):
        span = post(
            client,
            f"/tasks/{desk['a']}/machine-spans",
            {
                "started_at": "2026-12-02T20:00",
                "ended_at": "2026-12-02T21:00",
                "end_source": "typed",
            },
            201,
        )
        body = {
            "started_at": "2026-12-02T19:00",
            "ended_at": "2026-12-02T21:00",
            "end_source": "typed",
        }
        refused(client.put(f"/api/freelance/machine-spans/{span['id']}", json=body), BEFORE)
        assert spans_of(client, desk["a"])[0]["started_at"] == "2026-12-02T20:00:00"
        # A span from before ranges existed: its label is fixed without a check.
        old = MachineSpan(
            task_id=desk["a"],
            started_at=datetime(2026, 12, 1, 9, 0),
            ended_at=datetime(2026, 12, 1, 10, 0),
            end_source="typed",
        )
        db_session.add(old)
        db_session.commit()
        same = {
            "started_at": "2026-12-01T09:00",
            "ended_at": "2026-12-01T10:00",
            "end_source": "typed",
            "label": "old",
        }
        assert put(client, f"/machine-spans/{old.id}", same)["label"] == "old"

    def test_ended_a_span_that_began_before_the_task_is_refused(self, client, desk, db_session):
        old = MachineSpan(task_id=desk["a"], started_at=datetime(2026, 12, 1, 9, 0))
        db_session.add(old)
        db_session.commit()
        r = client.post(f"/api/freelance/tasks/{desk['a']}/machine/end", json={"source": "typed"})
        refused(r, BEFORE)
        assert spans_of(client, desk["a"])[0]["running"] is True


# ---------- my running time -----------------------------------------------------------------------


class TestMyRunningTime:
    def test_starting_before_the_task_began_is_refused(self, client, desk):
        r = client.post(f"/api/freelance/tasks/{desk['a']}/here", json={"at": "2026-12-02T19:00"})
        refused(r, BEFORE)
        assert get(client, "/timer") is None
        post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-02T19:07"})
        assert get(client, "/timer")["started_at"] == "2026-12-02T19:07:00"

    def test_the_stretch_is_checked_on_every_task_it_is_on_when_it_stops(
        self, client, desk, db_session
    ):
        # My running time from before the task began (older data): stopping it is refused and the
        # time keeps running, so nothing is lost and nothing out of range is written.
        db_session.add(FreelanceTimer(task_id=desk["a"], started_at=datetime(2026, 12, 2, 18, 0)))
        db_session.commit()
        r = client.post("/api/freelance/timer/stop", json={"at": "2026-12-02T19:30"})
        refused(r, BEFORE)
        assert blocks_of(client) == []
        assert get(client, "/timer")["started_at"] == "2026-12-02T18:00:00"

    def test_a_stop_inside_the_range_makes_its_blocks(self, client, desk):
        post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-02T23:30"})
        out = post(client, "/timer/stop", {"at": "2026-12-03T00:30"})
        assert [(b["date"], b["start_time"], b["end_time"]) for b in out["blocks"]] == [
            ("2026-12-02", "23:30", "23:59"),
            ("2026-12-03", "00:00", "00:30"),
        ]

    def test_going_also_on_a_task_that_began_later_is_refused(self, client, desk):
        b = make_task(client, desk, "task B", "2026-12-03T08:00")
        post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-02T19:10"})
        r = client.post(
            f"/api/freelance/tasks/{b}/here", json={"also": True, "at": "2026-12-03T07:00"}
        )
        refused(r, "'task B' starts at 2026-12-03 08:00: this is before it")
        assert [t["task_name"] for t in get(client, "/timer")["tasks"]] == ["task A"]


# ---------- submitting ------------------------------------------------------------------------


class TestSubmit:
    def test_at_a_moment(self, client, desk):
        t = post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T17:30"})
        assert (t["submitted_at"], t["submitted_on"], t["state"]) == (
            "2026-12-03T17:30:00",
            "2026-12-03",
            "submitted",
        )

    def test_on_today_is_now(self, client, desk):
        t = post(client, f"/tasks/{desk['a']}/submit", {"on": "2026-12-04"})
        assert (t["submitted_at"], t["submitted_on"]) == ("2026-12-04T12:00:00", "2026-12-04")

    def test_on_another_day_is_the_last_minute_of_that_day(self, client, desk):
        t = post(client, f"/tasks/{desk['a']}/submit", {"on": "2026-12-03"})
        assert (t["submitted_at"], t["submitted_on"]) == ("2026-12-03T23:59:00", "2026-12-03")

    def test_with_nothing_it_is_now(self, client, desk):
        t = post(client, f"/tasks/{desk['a']}/submit")
        assert (t["submitted_at"], t["submitted_on"]) == ("2026-12-04T12:00:00", "2026-12-04")

    @pytest.mark.parametrize(
        "body", [{"at": "2026-12-03T00:00"}, {"at": "2026-12-04T11:59"}, {"on": "2026-12-02"}]
    )
    def test_submitted_on_is_always_the_date_of_submitted_at(self, client, desk, body):
        t = post(client, f"/tasks/{desk['a']}/submit", body)
        assert t["submitted_on"] == t["submitted_at"][:10]

    def test_not_before_the_last_block_ends(self, client, desk):
        post(client, "/blocks", block_body(desk, "2026-12-02", "19:30", "20:00", desk["a"]), 201)
        r = client.post(f"/api/freelance/tasks/{desk['a']}/submit", json={"at": "2026-12-02T19:59"})
        refused(r, "'task A' has time until 2026-12-02 20:00: it cannot be submitted before that")
        assert get(client, f"/tasks/{desk['a']}")["state"] == "open"
        t = post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-02T20:00"})
        assert t["submitted_at"] == "2026-12-02T20:00:00"

    def test_not_before_the_last_machine_span_ends(self, client, desk):
        post(
            client,
            f"/tasks/{desk['a']}/machine-spans",
            {
                "started_at": "2026-12-02T20:00",
                "ended_at": "2026-12-03T01:15",
                "end_source": "file",
            },
            201,
        )
        r = client.post(f"/api/freelance/tasks/{desk['a']}/submit", json={"on": "2026-12-02"})
        refused(r, "'task A' has time until 2026-12-03 01:15: it cannot be submitted before that")

    def test_not_in_the_future(self, client, desk):
        r = client.post(f"/api/freelance/tasks/{desk['a']}/submit", json={"at": "2026-12-04T12:03"})
        refused(r, "2026-12-04T12:03 has not happened yet")
        r = client.post(f"/api/freelance/tasks/{desk['a']}/submit", json={"on": "2026-12-05"})
        refused(r, "2026-12-05T23:59 has not happened yet")
        assert get(client, f"/tasks/{desk['a']}")["submitted_at"] is None

    def test_at_and_on_together_are_refused(self, client, desk):
        r = client.post(
            f"/api/freelance/tasks/{desk['a']}/submit",
            json={"at": "2026-12-03T10:00", "on": "2026-12-03"},
        )
        assert r.status_code == 422

    def test_a_machine_still_running_is_refused_as_before(self, client, desk):
        post(client, f"/tasks/{desk['a']}/machine/start", {"at": "2026-12-03T09:00"}, 201)
        r = client.post(f"/api/freelance/tasks/{desk['a']}/submit", json={})
        assert r.status_code == 409 and "still running" in r.text

    def test_my_running_time_stops_at_the_moment_of_the_submission(self, client, desk):
        post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-04T10:00"})
        r = client.post(f"/api/freelance/tasks/{desk['a']}/submit", json={"at": "2026-12-04T09:00"})
        assert r.status_code == 422  # it cannot stop before it started
        t = post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-04T11:00"})
        assert (t["my_minutes"], t["running_since"]) == (60, None)
        (b,) = blocks_of(client)
        assert (b["start_time"], b["end_time"]) == ("10:00", "11:00")

    def test_reopen_clears_the_moment_with_the_day_and_a_verdict_stays_a_day(self, client, desk):
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T17:30"})
        v = post(client, f"/tasks/{desk['a']}/verdict", {"verdict": "accepted", "on": "2026-12-04"})
        assert (v["verdict_on"], v["submitted_at"]) == ("2026-12-04", "2026-12-03T17:30:00")
        step = post(client, f"/tasks/{desk['a']}/reopen")  # the verdict goes first
        assert (step["state"], step["submitted_at"]) == ("submitted", "2026-12-03T17:30:00")
        back = post(client, f"/tasks/{desk['a']}/reopen")
        assert (back["state"], back["submitted_on"], back["submitted_at"]) == ("open", None, None)
        assert back["started_at"] == "2026-12-02T19:07:00"
        # Open again, its range ends now again: time can be written after the old submission.
        post(client, "/blocks", block_body(desk, "2026-12-03", "18:00", "18:30", desk["a"]), 201)


# ---------- the money does not move -------------------------------------------------------------


class TestTheMoney:
    """The scenario of a project that pays 100 on submit and 400 on acceptance, submitted by day
    and now by moment: the same money, in the same weeks, by the same rule."""

    @pytest.fixture
    def per_task(self, client, monkeypatch):
        at(monkeypatch, "2026-03-12T10:00")
        n = post(
            client, "/sources", {"name": "Northwind", "hourly_rate": 50, "currency": "EUR"}, 201
        )
        body = {
            "source_id": n["id"],
            "name": "Reviews",
            "rule": {"valid_from": "2026-03-01", "counts_machine": True, **PER_TASK},
        }
        project = post(client, "/projects", body, 201)["id"]
        post(
            client,
            f"/projects/{project}/rules",
            {"valid_from": "2026-03-05", "counts_machine": False, **PER_TASK},
        )
        task = post(
            client,
            "/tasks",
            {"project_id": project, "name": "task A", "started_at": "2026-03-02T08:00"},
            201,
        )["id"]
        post(
            client,
            "/blocks",
            {
                "date": "2026-03-02",
                "source_id": n["id"],
                "start_time": "09:00",
                "end_time": "11:00",
                "task_id": task,
            },
            201,
        )
        return {"task": task, "project": project}

    def test_submitted_by_moment_pays_the_same_as_by_day(self, client, per_task):
        t = post(client, f"/tasks/{per_task['task']}/submit", {"at": "2026-03-04T17:30"})
        assert (t["submitted_on"], t["submitted_at"]) == ("2026-03-04", "2026-03-04T17:30:00")
        pay = _task_pay(client, per_task["task"])
        assert (pay["earned"], pay["pending"]) == (100.0, 400.0)
        assert pay["events"] == [
            {"date": "2026-03-04", "kind": "submit", "amount": 100.0, "amount_eur": 100.0}
        ]
        assert _summary(client)["total"]["gross_eur"] == 100.0
        post(
            client,
            f"/tasks/{per_task['task']}/verdict",
            {"verdict": "accepted", "on": "2026-03-10"},
        )
        pay = _task_pay(client, per_task["task"])
        assert (pay["earned"], pay["pending"]) == (500.0, 0.0)
        assert [(e["date"], e["amount"]) for e in pay["events"]] == [
            ("2026-03-04", 100.0),
            ("2026-03-10", 400.0),
        ]

    def test_the_rule_in_force_is_the_one_of_the_day_of_the_submission(self, client, per_task):
        # The first rule counts the machine, the second one (from 5 March) does not. 23:59 on
        # the 4th is still the 4th; one minute later is the 5th.
        post(client, f"/tasks/{per_task['task']}/submit", {"at": "2026-03-04T23:59"})
        assert get(client, f"/tasks/{per_task['task']}")["counts_machine"] is True
        post(client, f"/tasks/{per_task['task']}/reopen")
        post(client, f"/tasks/{per_task['task']}/submit", {"at": "2026-03-05T00:00"})
        assert get(client, f"/tasks/{per_task['task']}")["counts_machine"] is False
        assert get(client, f"/tasks/{per_task['task']}")["submitted_on"] == "2026-03-05"
        pay = _task_pay(client, per_task["task"])
        assert pay["events"][0]["date"] == "2026-03-05"


# ---------- the bench -----------------------------------------------------------------------------


class TestTheBenchRange:
    def test_from_is_the_earliest_start_and_blocks_cover_the_whole_range(self, client, desk):
        b = make_task(client, desk, "task B", "2026-12-03T08:00")
        post(client, "/blocks", block_body(desk, "2026-12-02", "20:00", "21:00", desk["a"]), 201)
        post(client, "/blocks", block_body(desk, "2026-12-03", "09:00", "10:00", b), 201)
        post(client, "/blocks", block_body(desk, "2026-12-03", "11:00", "12:00", None), 201)
        post(client, "/blocks", block_body(desk, "2026-12-01", "11:00", "12:00", None), 201)
        out = get(client, "/bench?day=2026-12-03")
        assert out["from"] == "2026-12-02T19:07:00" and out["day"] == "2026-12-03"
        assert [(x["date"], x["start_time"], x["task_name"]) for x in out["blocks"]] == [
            ("2026-12-02", "20:00", "task A"),
            ("2026-12-03", "09:00", "task B"),
            ("2026-12-03", "11:00", None),
        ]
        by_name = {t["name"]: (t["started_at"], t["submitted_at"]) for t in out["tasks"]}
        assert by_name["task B"] == ("2026-12-03T08:00:00", None)

    def test_a_submitted_task_is_listed_with_its_end(self, client, desk):
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T10:00"})
        out = get(client, "/bench")
        row = next(t for t in out["tasks"] if t["name"] == "task A")
        assert (row["started_at"], row["submitted_at"]) == (
            "2026-12-02T19:07:00",
            "2026-12-03T10:00:00",
        )


# ---------- the backup ------------------------------------------------------------------------


class TestTheBackup:
    def test_a_version_11_file_is_an_identity(self, client, desk):
        post(client, "/blocks", block_body(desk, "2026-12-02", "20:00", "21:00", desk["a"]), 201)
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T17:30"})
        first = client.get("/api/backup").json()
        assert first["version"] == 11
        tasks = {t["name"]: t for t in first["freelance_tasks"]}
        assert tasks["task A"]["started_at"] == "2026-12-02T19:07:00"
        assert tasks["task A"]["submitted_at"] == "2026-12-03T17:30:00"
        assert tasks["task A"]["submitted_on"] == "2026-12-03"
        assert tasks["task X"]["submitted_at"] is None
        assert client.post("/api/restore", json=first).status_code == 200
        assert _stable(client.get("/api/backup").json()) == _stable(first)

    def test_a_version_10_file_gets_its_starts_by_the_rule_of_the_migration(self, client, desk):
        a = desk["a"]
        put(client, f"/tasks/{a}", {"started_at": "2026-12-01T00:00"})
        b = make_task(client, desk, "task B", "2026-12-01T00:00")
        c = make_task(client, desk, "task C", "2026-12-01T00:00")
        d = make_task(client, desk, "task D", "2026-12-01T00:00")
        make_task(client, desk, "task E", "2026-12-01T00:00")
        post(client, "/blocks", block_body(desk, "2026-12-02", "09:00", "10:00", a), 201)
        post(
            client,
            f"/tasks/{a}/machine-spans",
            {
                "started_at": "2026-12-02T08:30",
                "ended_at": "2026-12-02T08:50",
                "end_source": "typed",
            },
            201,
        )
        post(client, "/blocks", block_body(desk, "2026-12-03", None, None, b, hours=2), 201)
        post(client, f"/tasks/{b}/submit", {"at": "2026-12-03T18:00"})
        shared = post(client, "/blocks", block_body(desk, "2026-12-02", "14:00", "15:00", c), 201)
        post(client, f"/blocks/{shared['id']}/tasks/{d}")
        # Task A also has hours on an earlier day than its first timed span.
        post(client, "/blocks", block_body(desk, "2026-12-01", None, None, a, hours=1), 201)
        old = client.get("/api/backup").json()
        old["version"] = 10
        for t in old["freelance_tasks"]:
            del t["started_at"], t["submitted_at"]
        r = client.post("/api/restore", json=old)
        assert r.status_code == 200, r.text
        got = {t["name"]: t for t in client.get("/api/backup").json()["freelance_tasks"]}
        # A: hours on 1 Dec -> 00:00 of that day, earlier than the 08:30 span. B: hours on 3 Dec
        # only. C and D: the shared block's start. E: nothing, so the day of the restore.
        assert got["task A"]["started_at"] == "2026-12-01T00:00:00"
        assert got["task B"]["started_at"] == "2026-12-03T00:00:00"
        assert got["task C"]["started_at"] == "2026-12-02T14:00:00"
        assert got["task D"]["started_at"] == "2026-12-02T14:00:00"
        assert got["task E"]["started_at"] == "2026-12-04T00:00:00"
        # B was submitted on 3 Dec with no time: the last minute of the day.
        assert got["task B"]["submitted_on"] == "2026-12-03"
        assert got["task B"]["submitted_at"] == "2026-12-03T23:59:00"
        assert got["task A"]["submitted_at"] is None

    def test_a_version_10_file_without_the_hours_takes_the_earliest_span(self, client, desk):
        a = desk["a"]
        put(client, f"/tasks/{a}", {"started_at": "2026-12-01T00:00"})
        post(client, "/blocks", block_body(desk, "2026-12-02", "09:00", "10:00", a), 201)
        post(
            client,
            f"/tasks/{a}/machine-spans",
            {
                "started_at": "2026-12-02T08:30",
                "ended_at": "2026-12-02T08:50",
                "end_source": "typed",
            },
            201,
        )
        old = client.get("/api/backup").json()
        old["version"] = 10
        for t in old["freelance_tasks"]:
            del t["started_at"], t["submitted_at"]
        assert client.post("/api/restore", json=old).status_code == 200
        got = {t["name"]: t for t in client.get("/api/backup").json()["freelance_tasks"]}
        assert got["task A"]["started_at"] == "2026-12-02T08:30:00"

    def test_a_moment_that_is_not_on_its_day_is_refused_and_changes_nothing(self, client, desk):
        post(client, f"/tasks/{desk['a']}/submit", {"at": "2026-12-03T17:30"})
        before = _stable(client.get("/api/backup").json())
        bad = copy.deepcopy(client.get("/api/backup").json())
        task = next(t for t in bad["freelance_tasks"] if t["name"] == "task A")
        task["submitted_on"] = "2026-12-04"
        r = client.post("/api/restore", json=bad)
        assert r.status_code == 422, r.text
        assert "not on its day" in r.text
        assert _stable(client.get("/api/backup").json()) == before

    def test_version_12_is_not_supported(self, client):
        r = client.post("/api/restore", json={"version": 12, "entries": []})
        assert r.status_code == 422 and "supported: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11" in r.text


# ---------- the migration -----------------------------------------------------------------------

TASKS = "freelance_tasks"


def _columns(engine) -> dict[str, tuple[int, str | None]]:
    with engine.connect() as conn:
        return {
            r[1]: (r[3], r[4]) for r in conn.execute(text(f"PRAGMA table_info({TASKS})")).fetchall()
        }


def _starts(engine) -> dict[str, tuple[str, str | None]]:
    """name -> (started_at, submitted_at) to the minute, as text."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT name, started_at, submitted_at FROM {TASKS} ORDER BY id")
        ).fetchall()
    return {name: (s[:16], None if e is None else e[:16]) for name, s, e in rows}


@pytest.mark.parametrize("name", ["v56", "v57"])
class TestTheMigrationOnTheEras:
    def test_up_adds_the_two_columns_and_moves_nothing(self, name):
        engine = _era(name, "0018")
        with engine.connect() as conn:
            before = [tuple(r) for r in conn.execute(text("SELECT * FROM freelance_blocks"))]
        assert "started_at" not in _columns(engine)
        _migrate(engine, "upgrade", "0019")
        columns = _columns(engine)
        assert columns["started_at"][0] == 1  # not null
        assert columns["submitted_at"][0] == 0  # null
        with engine.connect() as conn:
            assert [
                tuple(r) for r in conn.execute(text("SELECT * FROM freelance_blocks"))
            ] == before

    def test_down_and_up_again(self, name):
        engine = _era(name, "0019")
        _migrate(engine, "downgrade", "0018")
        assert {"started_at", "submitted_at"}.isdisjoint(_columns(engine))
        _migrate(engine, "upgrade", "0019")
        assert {"started_at", "submitted_at"} <= set(_columns(engine))

    def test_a_run_cut_short_is_finished_by_the_next(self, name):
        engine = _era(name, "0019")
        with engine.begin() as conn:  # the columns were made, the version was not written
            conn.execute(text("UPDATE alembic_version SET version_num = '0018'"))
        _migrate(engine, "upgrade", "0019")
        assert {"started_at", "submitted_at"} <= set(_columns(engine))

    def test_a_downgrade_that_finds_no_columns_is_quiet(self, name):
        engine = _era(name, "0019")
        _migrate(engine, "downgrade", "0018")
        with engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = '0019'"))
        _migrate(engine, "downgrade", "0018")
        assert {"started_at", "submitted_at"}.isdisjoint(_columns(engine))


def _block_sql(block: int, day: str, minutes: int, start: str | None, end: str | None, task: int):
    """The INSERT of a block of source 1 at 60 an hour: timed, or entered as hours."""
    when = f"'{start}', '{end}'" if start else "NULL, NULL"
    return (
        "INSERT INTO freelance_blocks (id, date, source_id, minutes, start_time, end_time,"
        f" rate, currency, task_id)"
        f" VALUES ({block}, '{day}', 1, {minutes}, {when}, 60, 'EUR', {task})"
    )


def _world_at_0018():
    """A database at 0018 with one task of each kind (the dates worked out by hand below)."""
    engine = _era("v57", "0018")
    stmts = [
        "INSERT INTO freelance_projects (id, source_id, name, archived, position)"
        " VALUES (1, 1, 'Reviews', 0, 0)",
        # A: a machine span from 30 Nov 22:15 and a block on 2 Dec 20:00.
        "INSERT INTO freelance_tasks (id, project_id, name, position) VALUES (1, 1, 'task A', 0)",
        # B: only a block entered as hours, on 3 Dec.
        "INSERT INTO freelance_tasks (id, project_id, name, position) VALUES (2, 1, 'task B', 1)",
        # C: first task of a shared block on 1 Dec 18:30 (A is on it too).
        "INSERT INTO freelance_tasks (id, project_id, name, position) VALUES (3, 1, 'task C', 2)",
        # D: my running time since 4 Dec 07:45.
        "INSERT INTO freelance_tasks (id, project_id, name, position) VALUES (4, 1, 'task D', 3)",
        # E: submitted on 5 Dec, a block on 4 Dec 09:00.
        "INSERT INTO freelance_tasks (id, project_id, name, submitted_on, position)"
        " VALUES (5, 1, 'task E', '2026-12-05', 4)",
        # F: nothing at all.
        "INSERT INTO freelance_tasks (id, project_id, name, position) VALUES (6, 1, 'task F', 5)",
        # G: a timed block on 3 Dec 10:00 and hours on 1 Dec (the earlier day wins).
        "INSERT INTO freelance_tasks (id, project_id, name, position) VALUES (7, 1, 'task G', 6)",
        _block_sql(101, "2026-12-02", 60, "20:00", "21:00", 1),
        _block_sql(102, "2026-12-03", 120, None, None, 2),
        _block_sql(103, "2026-12-01", 30, "18:30", "19:00", 3),
        "INSERT INTO freelance_block_tasks (block_id, task_id) VALUES (103, 1)",
        _block_sql(104, "2026-12-04", 60, "09:00", "10:00", 5),
        _block_sql(105, "2026-12-03", 60, "10:00", "11:00", 7),
        _block_sql(106, "2026-12-01", 60, None, None, 7),
        "INSERT INTO freelance_machine_spans (id, task_id, started_at, ended_at, end_source)"
        " VALUES (1, 1, '2026-11-30 22:15:00.000000', '2026-11-30 23:00:00.000000', 'typed')",
        "INSERT INTO freelance_timers (id, task_id, started_at)"
        " VALUES (1, 4, '2026-12-04 07:45:00.000000')",
    ]
    with engine.begin() as conn:
        for stmt in stmts:
            conn.execute(text(stmt))
    return engine


class TestTheMigrationOnATaskOfEachKind:
    def test_every_task_gets_the_start_worked_out_by_hand(self):
        engine = _world_at_0018()
        _migrate(engine, "upgrade", "0019")
        today = f"{date.today().isoformat()} 00:00"
        assert _starts(engine) == {
            "task A": ("2026-11-30 22:15", None),  # the machine span, before its block
            "task B": ("2026-12-03 00:00", None),  # only hours: midnight of the day
            "task C": ("2026-12-01 18:30", None),  # the shared block's start
            "task D": ("2026-12-04 07:45", None),  # my running time
            "task E": ("2026-12-04 09:00", "2026-12-05 23:59"),  # submitted_on at 23:59
            "task F": (today, None),  # nothing: the day the migration runs
            "task G": ("2026-12-01 00:00", None),  # hours on 1 Dec are before the timed block
        }

    def test_submitted_on_is_not_touched_and_no_block_moves(self):
        engine = _world_at_0018()
        with engine.connect() as conn:
            blocks = [tuple(r) for r in conn.execute(text("SELECT * FROM freelance_blocks"))]
        _migrate(engine, "upgrade", "0019")
        with engine.connect() as conn:
            assert (
                conn.execute(
                    text(f"SELECT submitted_on FROM {TASKS} WHERE name = 'task E'")
                ).scalar()
                == "2026-12-05"
            )
            assert [
                tuple(r) for r in conn.execute(text("SELECT * FROM freelance_blocks"))
            ] == blocks

    def test_down_and_up_again_gives_the_same_starts(self):
        engine = _world_at_0018()
        _migrate(engine, "upgrade", "0019")
        first = _starts(engine)
        _migrate(engine, "downgrade", "0018")
        _migrate(engine, "upgrade", "0019")
        assert _starts(engine) == first

    def test_a_run_cut_short_after_the_columns_is_finished_by_the_next(self):
        engine = _world_at_0018()
        _migrate(engine, "upgrade", "0019")
        done = _starts(engine)
        with engine.begin() as conn:  # the columns are there, the rows hold the placeholder
            conn.execute(text(f"UPDATE {TASKS} SET started_at = '1970-01-01 00:00:00'"))
            conn.execute(text(f"UPDATE {TASKS} SET submitted_at = NULL"))
            conn.execute(text("UPDATE alembic_version SET version_num = '0018'"))
        _migrate(engine, "upgrade", "0019")
        assert _starts(engine) == done


class TestASubmittedTaskWithNoTimeKeepsARangeTheRightWayRound:
    """With nothing written on it a task starts on the day of the migration or the restore. One
    submitted before that day would then end before it began, and refuse every time written on
    it: it starts at 00:00 of the day it was submitted instead."""

    def test_the_migration(self):
        engine = _world_at_0018()
        with engine.begin() as conn:
            conn.execute(
                text(
                    f"INSERT INTO {TASKS} (project_id, name, submitted_on, position) "
                    f"SELECT project_id, 'task H', '2026-11-10', 99 FROM {TASKS} LIMIT 1"
                )
            )
        _migrate(engine, "upgrade", "0019")
        assert _starts(engine)["task H"] == ("2026-11-10 00:00", "2026-11-10 23:59")

    def test_the_restore_of_an_older_file(self, client, desk):
        h = make_task(client, desk, "task H", "2026-12-01T00:00")
        post(client, f"/tasks/{h}/submit", {"at": "2026-12-02T10:00"})
        old = client.get("/api/backup").json()
        old["version"] = 10
        for t in old["freelance_tasks"]:
            del t["started_at"], t["submitted_at"]
        assert client.post("/api/restore", json=old).status_code == 200
        got = {t["name"]: t for t in client.get("/api/backup").json()["freelance_tasks"]}
        assert got["task H"]["started_at"] == "2026-12-02T00:00:00"
        assert got["task H"]["submitted_at"] == "2026-12-02T23:59:00"
