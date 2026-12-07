"""Tasks by hand: time is written as closed blocks and spans, in the past or ahead of now.

Nothing runs. Time ahead of now is a plan: it counts nothing (hours, money, my clock, the week, the
minimum) until the clock passes it, and a block that straddles now counts up to now. My blocks
never overlap, whatever their task. The machine's spans may overlap anything but another span of
their own task: two of those become one. Every figure is counted by hand on a clock face; the
clock says Friday 4 December 2026, 12:00 unless a test moves it, and Northwind pays 60 an hour, so
a minute of mine is a euro.
"""

from __future__ import annotations

import app.services.clock as clock
import app.services.currencies as currencies
import pytest

from tests.api.payout_setup import post as payout
from tests.api.test_task_pay import PER_TASK

NOW = "2026-12-04T12:00"
DAY = "2026-12-04"
EVE = "2026-12-03"
NEXT = "2026-12-05"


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


def refused(r, words: str, status: int = 422) -> None:
    assert r.status_code == status, r.text
    assert words in r.json()["detail"], r.json()["detail"]


@pytest.fixture
def desk(client, monkeypatch):
    """Northwind (60 an hour) with the project Reviews (the machine counts, minimum 4 h, target
    6 h) and tasks A, B, C that began on 1 December; Southbank with its own task X."""
    at(monkeypatch, NOW)
    n = post(client, "/sources", {"name": "Northwind", "hourly_rate": 60, "currency": "EUR"}, 201)
    s = post(client, "/sources", {"name": "Southbank", "hourly_rate": 60, "currency": "EUR"}, 201)
    rule = {"valid_from": "2026-12-01", "counts_machine": True, "min_hours": 4, "target_hours": 6}
    p = post(client, "/projects", {"source_id": n["id"], "name": "Reviews", "rule": rule}, 201)
    q = post(client, "/projects", {"source_id": s["id"], "name": "Other"}, 201)
    out = {"n": n["id"], "s": s["id"], "project": p["id"]}
    for name, project in (("A", p), ("B", p), ("C", p), ("X", q)):
        body = {
            "project_id": project["id"],
            "name": f"task {name}",
            "started_at": "2026-12-01T00:00",
        }
        out[name] = post(client, "/tasks", body, 201)["id"]
    return out


def mine(client, task: int, start: str, end: str, day: str = DAY, share: bool = False, status=200):
    """My time on a task, from ``start`` to ``end`` of ``day`` (``end`` may be ``D+1 HH:MM``)."""
    stop = f"{NEXT}T{end[2:]}" if end.startswith("+1") else f"{day}T{end}"
    body = {"start": f"{day}T{start}", "end": stop, "share": share}
    return post(client, f"/tasks/{task}/my-time", body, status)


def block(client, desk, task: int | None, start: str, end: str, day: str = DAY):
    body = {"date": day, "source_id": desk["n"], "start_time": start, "end_time": end}
    if task is not None:
        body["task_id"] = task
    return client.post("/api/freelance/blocks", json=body)


def span(client, task: int, start: str, end: str, label: str | None = None, day: str = DAY):
    body = {"started_at": f"{day}T{start}", "ended_at": f"{day}T{end}", "label": label}
    return client.post(f"/api/freelance/tasks/{task}/machine-spans", json=body)


def spans_of(client, task: int) -> list[tuple[str, str, str | None]]:
    rows = get(client, f"/tasks/{task}")["machine_spans"]
    return [(m["started_at"][11:16], m["ended_at"][11:16], m["label"]) for m in rows]


def blocks_of_day(client, day: str = DAY) -> list[tuple[str, str, list[str]]]:
    rows = get(client, f"/blocks?from={day}&to={day}")
    rows.sort(key=lambda b: b["start_time"] or "")
    return [
        (
            b["start_time"],
            b["end_time"],
            ([b["task_name"]] if b["task_name"] else []) + [a["task_name"] for a in b["also"]],
        )
        for b in rows
    ]


def task(client, ident: int) -> dict:
    return get(client, f"/tasks/{ident}")


# ---------- my blocks never overlap ---------------------------------------------------------------


class TestOverlapOfMine:
    def test_on_the_same_task(self, client, desk):
        assert block(client, desk, desk["A"], "10:00", "11:00").status_code == 201
        r = block(client, desk, desk["A"], "10:30", "11:30")
        refused(r, "it overlaps the block of 10:00-11:00 on 'task A' on 2026-12-04")
        refused(
            client.post(
                f"/api/freelance/tasks/{desk['A']}/my-time",
                json={"start": f"{DAY}T10:30", "end": f"{DAY}T11:30"},
            ),
            "it overlaps the block of 10:00-11:00",
        )
        assert blocks_of_day(client) == [("10:00", "11:00", ["task A"])]

    def test_on_another_task(self, client, desk):
        block(client, desk, desk["A"], "10:00", "11:00")
        refused(block(client, desk, desk["B"], "10:30", "11:30"), "it overlaps the block of")
        refused(block(client, desk, None, "09:00", "12:00"), "it overlaps the block of")
        assert blocks_of_day(client) == [("10:00", "11:00", ["task A"])]

    def test_on_a_task_of_another_source(self, client, desk):
        block(client, desk, desk["A"], "10:00", "11:00")
        r = client.post(
            "/api/freelance/blocks",
            json={
                "date": DAY,
                "source_id": desk["s"],
                "start_time": "10:30",
                "end_time": "11:30",
                "task_id": desk["X"],
            },
        )
        refused(r, "it overlaps the block of 10:00-11:00 on 'task A'")

    def test_touching_ends_are_fine(self, client, desk):
        assert block(client, desk, desk["A"], "10:00", "11:00").status_code == 201
        assert block(client, desk, desk["B"], "11:00", "12:00").status_code == 201
        assert block(client, desk, desk["C"], "09:00", "10:00").status_code == 201
        assert blocks_of_day(client) == [
            ("09:00", "10:00", ["task C"]),
            ("10:00", "11:00", ["task A"]),
            ("11:00", "12:00", ["task B"]),
        ]

    def test_across_midnight_writes_both_days_or_none(self, client, desk):
        block(client, desk, desk["A"], "00:10", "00:20", day=NEXT)
        r = client.post(
            f"/api/freelance/tasks/{desk['B']}/my-time",
            json={"start": f"{DAY}T23:00", "end": f"{NEXT}T00:30"},
        )
        refused(r, "it overlaps the block of 00:10-00:20 on 'task A' on 2026-12-05")
        assert blocks_of_day(client) == [] and len(blocks_of_day(client, NEXT)) == 1

    def test_a_shared_block_against_a_block_of_one_of_its_tasks(self, client, desk):
        block(client, desk, desk["A"], "13:00", "14:00")
        shared = block(client, desk, desk["B"], "09:00", "10:00").json()
        post(client, f"/blocks/{shared['id']}/tasks/{desk['A']}")  # now on B and A
        body = {"date": DAY, "source_id": desk["n"], "start_time": "13:30", "end_time": "14:30"}
        r = client.put(f"/api/freelance/blocks/{shared['id']}", json=body)
        refused(r, "it overlaps the block of 13:00-14:00 on 'task A'")
        assert blocks_of_day(client)[0] == ("09:00", "10:00", ["task B", "task A"])

    def test_moving_a_block_onto_another(self, client, desk):
        block(client, desk, desk["A"], "10:00", "11:00")
        later = block(client, desk, desk["B"], "12:00", "13:00").json()
        body = {"date": DAY, "source_id": desk["n"], "start_time": "10:30", "end_time": "11:30"}
        refused(client.put(f"/api/freelance/blocks/{later['id']}", json=body), "it overlaps")
        assert put(
            client, f"/blocks/{later['id']}", {**body, "start_time": "11:00", "end_time": "12:00"}
        )

    def test_resizing_a_block_onto_a_neighbour(self, client, desk):
        first = block(client, desk, desk["A"], "10:00", "11:00").json()
        block(client, desk, desk["B"], "11:00", "12:00")
        body = {"date": DAY, "source_id": desk["n"], "start_time": "10:00", "end_time": "11:30"}
        refused(client.put(f"/api/freelance/blocks/{first['id']}", json=body), "it overlaps")
        shorter = {**body, "end_time": "10:45"}
        assert put(client, f"/blocks/{first['id']}", shorter)["minutes"] == 45

    def test_a_machine_span_turned_mine_onto_a_block_of_mine_is_refused_and_stays(
        self, client, desk
    ):
        made = span(client, desk["A"], "10:00", "11:00").json()
        block(client, desk, desk["B"], "10:30", "11:30")
        r = client.post(f"/api/freelance/machine-spans/{made['id']}/to-mine")
        refused(r, "it overlaps the block of 10:30-11:30 on 'task B'")
        assert spans_of(client, desk["A"]) == [("10:00", "11:00", None)]
        assert blocks_of_day(client) == [("10:30", "11:30", ["task B"])]


# ---------- two machine spans of one task become one ----------------------------------------------


class TestMachineMerge:
    def test_a_partial_overlap_becomes_one_and_the_written_span_keeps_its_id(self, client, desk):
        first = span(client, desk["A"], "10:00", "11:00").json()
        second = span(client, desk["A"], "10:30", "11:30")
        assert second.status_code == 201
        got = second.json()
        assert (got["started_at"][11:16], got["ended_at"][11:16]) == ("10:00", "11:30")
        assert got["merged"] == [first["id"]] and got["id"] != first["id"]
        assert got["minutes"] == 90
        assert spans_of(client, desk["A"]) == [("10:00", "11:30", None)]

    def test_one_inside_the_other(self, client, desk):
        big = span(client, desk["A"], "10:00", "13:00").json()
        inside = span(client, desk["A"], "11:00", "12:00").json()
        assert inside["merged"] == [big["id"]]
        assert spans_of(client, desk["A"]) == [("10:00", "13:00", None)]
        wrap = span(client, desk["B"], "11:00", "12:00").json()
        around = span(client, desk["B"], "10:00", "13:00").json()
        assert around["merged"] == [wrap["id"]]
        assert spans_of(client, desk["B"]) == [("10:00", "13:00", None)]

    def test_a_chain_of_three_ends_as_one(self, client, desk):
        one = span(client, desk["A"], "10:00", "11:00").json()
        three = span(client, desk["A"], "11:30", "12:30").json()
        assert spans_of(client, desk["A"]) == [("10:00", "11:00", None), ("11:30", "12:30", None)]
        bridge = span(client, desk["A"], "10:45", "11:45").json()
        assert bridge["merged"] == [one["id"], three["id"]]
        assert spans_of(client, desk["A"]) == [("10:00", "12:30", None)]
        # 10:00 to 12:30 is 150 minutes, 120 of them behind 12:00.
        assert task(client, desk["A"])["machine_minutes"] == 120

    def test_touching_ends_are_not_merged(self, client, desk):
        span(client, desk["A"], "10:00", "11:00")
        touching = span(client, desk["A"], "11:00", "12:00").json()
        assert touching["merged"] == []
        assert span(client, desk["A"], "09:00", "10:00").json()["merged"] == []
        assert spans_of(client, desk["A"]) == [
            ("09:00", "10:00", None),
            ("10:00", "11:00", None),
            ("11:00", "12:00", None),
        ]

    def test_another_task_is_not_merged(self, client, desk):
        span(client, desk["A"], "10:00", "11:00")
        other = span(client, desk["B"], "10:30", "11:30").json()
        assert other["merged"] == []
        assert spans_of(client, desk["A"]) == [("10:00", "11:00", None)]
        assert spans_of(client, desk["B"]) == [("10:30", "11:30", None)]

    def test_the_machine_may_overlap_my_blocks(self, client, desk):
        block(client, desk, desk["A"], "10:00", "11:00")
        assert span(client, desk["A"], "09:30", "11:30").status_code == 201
        assert task(client, desk["A"])["blocks"][0]["minutes"] == 60

    def test_moving_a_span_onto_another_merges(self, client, desk):
        first = span(client, desk["A"], "10:00", "11:00").json()
        later = span(client, desk["A"], "12:00", "13:00").json()
        body = {"started_at": f"{DAY}T10:30", "ended_at": f"{DAY}T11:30"}
        got = put(client, f"/machine-spans/{later['id']}", body)
        assert got["id"] == later["id"] and got["merged"] == [first["id"]]
        assert spans_of(client, desk["A"]) == [("10:00", "11:30", None)]

    def test_resizing_a_span_over_the_next_merges(self, client, desk):
        first = span(client, desk["A"], "10:00", "11:00").json()
        next_ = span(client, desk["A"], "11:30", "12:00").json()
        body = {"started_at": f"{DAY}T10:00", "ended_at": f"{DAY}T11:30"}  # only touches: apart
        assert put(client, f"/machine-spans/{first['id']}", body)["merged"] == []
        longer = {"started_at": f"{DAY}T10:00", "ended_at": f"{DAY}T11:45"}
        got = put(client, f"/machine-spans/{first['id']}", longer)
        assert got["merged"] == [next_["id"]]
        assert spans_of(client, desk["A"]) == [("10:00", "12:00", None)]

    def test_a_block_of_mine_turned_machine_over_a_span_merges(self, client, desk):
        existing = span(client, desk["A"], "10:00", "11:00").json()
        mine_ = block(client, desk, desk["A"], "10:30", "11:30").json()
        got = post(client, f"/blocks/{mine_['id']}/to-machine", {})
        assert got["span"]["merged"] == [existing["id"]]
        assert got["block"] is None  # it was only on A: nothing of it is left
        assert spans_of(client, desk["A"]) == [("10:00", "11:30", None)]
        assert blocks_of_day(client) == []

    def test_a_shared_block_turned_machine_goes_to_one_task_and_stays_on_the_others(
        self, client, desk
    ):
        shared = block(client, desk, desk["A"], "10:00", "11:00").json()
        post(client, f"/blocks/{shared['id']}/tasks/{desk['B']}")
        got = post(client, f"/blocks/{shared['id']}/to-machine", {"task_id": desk["B"]})
        assert spans_of(client, desk["B"]) == [("10:00", "11:00", None)]
        assert spans_of(client, desk["A"]) == []
        assert got["block"]["task_id"] == desk["A"] and got["block"]["also"] == []
        assert blocks_of_day(client) == [("10:00", "11:00", ["task A"])]

    def test_a_shared_block_turned_machine_by_default_takes_its_first_task(self, client, desk):
        shared = block(client, desk, desk["A"], "10:00", "11:00").json()
        post(client, f"/blocks/{shared['id']}/tasks/{desk['B']}")
        post(client, f"/blocks/{shared['id']}/to-machine", {})
        assert spans_of(client, desk["A"]) == [("10:00", "11:00", None)]
        assert blocks_of_day(client) == [("10:00", "11:00", ["task B"])]

    def test_the_label_of_the_written_span_wins(self, client, desk):
        span(client, desk["A"], "10:00", "11:00", "1A")
        got = span(client, desk["A"], "10:30", "11:30", "1B").json()
        assert got["label"] == "1B" and spans_of(client, desk["A"]) == [("10:00", "11:30", "1B")]

    def test_without_a_label_the_written_span_takes_the_one_that_exists(self, client, desk):
        span(client, desk["A"], "10:00", "11:00", "1A")
        got = span(client, desk["A"], "10:30", "11:30").json()
        assert got["label"] == "1A"
        assert spans_of(client, desk["A"]) == [("10:00", "11:30", "1A")]

    def test_of_several_labels_the_first_by_start_is_kept_when_the_written_has_none(
        self, client, desk
    ):
        span(client, desk["A"], "12:00", "13:00", "late")
        span(client, desk["A"], "10:00", "11:00", "early")
        got = span(client, desk["A"], "10:30", "12:30").json()
        assert got["label"] == "early" and len(got["merged"]) == 2

    def test_no_label_anywhere_stays_none(self, client, desk):
        span(client, desk["A"], "10:00", "11:00")
        assert span(client, desk["A"], "10:30", "11:30").json()["label"] is None

    def test_a_relabel_of_a_span_that_moves_nowhere_is_just_a_relabel(self, client, desk):
        made = span(client, desk["A"], "10:00", "11:00").json()
        body = {"started_at": f"{DAY}T10:00", "ended_at": f"{DAY}T11:00", "label": "1A"}
        assert put(client, f"/machine-spans/{made['id']}", body)["merged"] == []
        assert spans_of(client, desk["A"]) == [("10:00", "11:00", "1A")]


class TestToMachineAndToMine:
    def test_a_block_becomes_a_machine_span_with_its_times(self, client, desk):
        made = block(client, desk, desk["A"], "10:00", "11:00").json()
        got = post(client, f"/blocks/{made['id']}/to-machine", {})
        assert got["span"]["task_id"] == desk["A"] and got["span"]["minutes"] == 60
        assert blocks_of_day(client) == []
        assert (
            task(client, desk["A"])["my_minutes"],
            task(client, desk["A"])["machine_minutes"],
        ) == (0, 60)

    def test_the_note_of_a_block_goes_along_as_the_label_and_comes_back_as_the_note(
        self, client, desk
    ):
        body = {"date": DAY, "source_id": desk["n"], "start_time": "10:00", "end_time": "11:00"}
        made = client.post(
            "/api/freelance/blocks", json={**body, "task_id": desk["A"], "notes": "first pass"}
        ).json()
        got = post(client, f"/blocks/{made['id']}/to-machine", {})
        assert got["span"]["label"] == "first pass"
        back = post(client, f"/machine-spans/{got['span']['id']}/to-mine", {})
        assert [b["notes"] for b in back] == ["first pass"]

    def test_it_refuses_an_hours_block_a_task_it_is_not_on_and_a_block_with_no_task(
        self, client, desk
    ):
        hours = client.post(
            "/api/freelance/blocks",
            json={"date": DAY, "source_id": desk["n"], "hours": 2, "task_id": desk["A"]},
        ).json()
        refused(client.post(f"/api/freelance/blocks/{hours['id']}/to-machine", json={}), "no times")
        timed = block(client, desk, desk["A"], "10:00", "11:00").json()
        r = client.post(
            f"/api/freelance/blocks/{timed['id']}/to-machine", json={"task_id": desk["B"]}
        )
        refused(r, "the block is not on that task")
        loose = block(client, desk, None, "12:00", "13:00").json()
        refused(client.post(f"/api/freelance/blocks/{loose['id']}/to-machine", json={}), "no task")
        assert client.post("/api/freelance/blocks/999/to-machine", json={}).status_code == 404
        assert len([b for b in blocks_of_day(client) if b[0]]) == 2  # the hours block has no times
        assert spans_of(client, desk["A"]) == []

    def test_a_block_of_no_task_can_become_a_span_of_a_task_of_its_source(self, client, desk):
        loose = block(client, desk, None, "12:00", "13:00").json()
        got = post(client, f"/blocks/{loose['id']}/to-machine", {"task_id": desk["B"]})
        assert got["block"] is None and spans_of(client, desk["B"]) == [("12:00", "13:00", None)]
        other = block(client, desk, None, "14:00", "15:00").json()
        r = client.post(
            f"/api/freelance/blocks/{other['id']}/to-machine", json={"task_id": desk["X"]}
        )
        refused(r, "another income source")
        assert blocks_of_day(client) == [("14:00", "15:00", [])]

    def test_a_refused_conversion_leaves_the_block_and_the_spans_as_they_were(self, client, desk):
        post(client, f"/tasks/{desk['A']}/submit", {"at": "2026-12-04T09:00"})
        made = block(client, desk, None, "10:00", "11:00").json()
        r = client.post(
            f"/api/freelance/blocks/{made['id']}/to-machine", json={"task_id": desk["A"]}
        )
        refused(r, "was submitted at 2026-12-04 09:00")
        assert blocks_of_day(client) == [("10:00", "11:00", [])]
        assert spans_of(client, desk["A"]) == []

    def test_a_span_becomes_a_block_of_mine_with_its_label_as_the_note(self, client, desk):
        made = span(client, desk["A"], "10:00", "11:00", "1A").json()
        (got,) = post(client, f"/machine-spans/{made['id']}/to-mine")
        assert (got["start_time"], got["end_time"], got["minutes"]) == ("10:00", "11:00", 60)
        assert (got["notes"], got["task_name"]) == ("1A", "task A")
        assert spans_of(client, desk["A"]) == []
        assert (
            task(client, desk["A"])["my_minutes"],
            task(client, desk["A"])["machine_minutes"],
        ) == (60, 0)

    def test_a_span_across_midnight_becomes_one_block_per_day(self, client, desk):
        body = {"started_at": f"{DAY}T23:10", "ended_at": f"{NEXT}T00:40"}
        made = post(client, f"/tasks/{desk['A']}/machine-spans", body, 201)
        got = post(client, f"/machine-spans/{made['id']}/to-mine")
        assert [(b["date"], b["start_time"], b["end_time"], b["minutes"]) for b in got] == [
            (DAY, "23:10", "23:59", 49),
            (NEXT, "00:00", "00:40", 40),
        ]

    def test_it_is_refused_when_any_day_of_it_would_overlap_and_nothing_changes(self, client, desk):
        body = {"started_at": f"{DAY}T23:10", "ended_at": f"{NEXT}T00:40"}
        made = post(client, f"/tasks/{desk['A']}/machine-spans", body, 201)
        block(client, desk, desk["B"], "00:20", "00:30", day=NEXT)
        r = client.post(f"/api/freelance/machine-spans/{made['id']}/to-mine")
        refused(r, "it overlaps the block of 00:20-00:30 on 'task B' on 2026-12-05")
        assert blocks_of_day(client) == []  # not the first day either
        assert len(task(client, desk["A"])["machine_spans"]) == 1

    def test_a_span_of_no_length_cannot_become_a_block(self, client, desk):
        made = span(client, desk["A"], "10:00", "10:00").json()
        r = client.post(f"/api/freelance/machine-spans/{made['id']}/to-mine")
        refused(r, "too short")
        assert client.post("/api/freelance/machine-spans/999/to-mine").status_code == 404


# ---------- the future is a plan ------------------------------------------------------------------


@pytest.fixture
def evening(client, desk):
    """Task A at 12:00: 09:00-10:00 behind (60), 11:00-13:00 straddling now (60 behind, 60
    ahead) and 14:00-16:00 ahead (120). Reviews asks 4 h at least and aims for 6 h."""
    mine(client, desk["A"], "09:00", "10:00")
    mine(client, desk["A"], "11:00", "13:00")
    mine(client, desk["A"], "14:00", "16:00")
    return desk


class TestPlans:
    def test_wholly_ahead_straddling_and_behind(self, client, evening):
        by_start = {b["start_time"]: b for b in task(client, evening["A"])["blocks"]}
        assert [(b["planned"], b["counted_minutes"], b["minutes"]) for b in by_start.values()] == [
            (False, 60, 60),  # 09:00-10:00
            (False, 60, 120),  # 11:00-13:00 straddles: counted up to 12:00
            (True, 0, 120),  # 14:00-16:00
        ]

    def test_the_hours_of_the_task(self, client, evening):
        t = task(client, evening["A"])
        assert (t["my_minutes"], t["task_minutes"]) == (120, 120)
        assert t["planned_my_minutes"] == 60 + 120 and t["planned_machine_minutes"] == 0

    def test_the_minimum_and_the_target(self, client, evening):
        t = task(client, evening["A"])
        assert (t["left_to_min"], t["left_to_target"], t["under_minimum"]) == (120, 240, True)

    def test_the_money_by_the_hour_in_the_blocks_the_task_and_the_year(self, client, evening):
        # 120 counted minutes at a euro a minute: 120.00, not the 300 the three blocks hold.
        rows = {b["start_time"]: b for b in get(client, f"/blocks?from={DAY}&to={DAY}")}
        assert [rows[s]["amount"] for s in ("09:00", "11:00", "14:00")] == [60.0, 60.0, 0.0]
        assert [rows[s]["counted_minutes"] for s in ("09:00", "11:00", "14:00")] == [60, 60, 0]
        assert task(client, evening["A"])["pay"]["earned"] == 120.0
        total = get(client, f"/summary?year=2026&today={DAY}")["total"]
        assert (total["hours"], total["gross_eur"], total["blocks"]) == (2.0, 120.0, 2)

    def test_the_week_and_the_month(self, client, evening):
        s = get(client, f"/summary?year=2026&today={DAY}")
        assert (s["week"]["hours"], s["week"]["gross_eur"]) == (2.0, 120.0)
        assert (s["month"]["hours"], s["month"]["gross_eur"]) == (2.0, 120.0)
        december = s["by_month"][11]
        assert (december["hours"], december["gross_eur"]) == (2.0, 120.0)

    def test_my_clock_of_the_day_and_the_client_timer(self, client, evening):
        body = {"source_id": evening["n"], "date": DAY, "minutes": 150}
        got = client.put("/api/freelance/client-timer", json=body).json()
        assert (got["my_minutes"], got["gap"]) == (120, 30)

    def test_the_csv_leaves_a_plan_out_and_cuts_the_straddling_block(self, client, evening):
        import csv
        import io

        rows = list(csv.DictReader(io.StringIO(client.get("/api/freelance/export.csv").text)))
        assert [(r["start_time"], r["hours"], r["amount"]) for r in rows] == [
            ("09:00", "1.00", "60.00"),
            ("11:00", "1.00", "60.00"),
        ]

    def test_the_printed_timesheet_leaves_a_plan_out(self, client, evening):
        page = client.get(f"/timesheet/freelance?from=2026-12-01&to=2026-12-31&today={DAY}")
        assert page.status_code == 200
        assert "09:00" in page.text and "11:00" in page.text and "14:00" not in page.text

    def test_the_clock_passing_a_plan_makes_it_real_without_touching_anything(
        self, client, monkeypatch, evening
    ):
        def figure() -> tuple[int, int, float, int]:
            t = task(client, evening["A"])
            return t["my_minutes"], t["planned_my_minutes"], t["pay"]["earned"], t["left_to_min"]

        assert figure() == (120, 180, 120.0, 120)
        at(monkeypatch, "2026-12-04T13:00")  # the straddling block is behind now
        assert figure() == (180, 120, 180.0, 60)
        at(monkeypatch, "2026-12-04T15:00")  # half the last one
        assert figure() == (240, 60, 240.0, 0)
        at(monkeypatch, "2026-12-04T17:00")
        assert figure() == (300, 0, 300.0, 0)
        total = get(client, f"/summary?year=2026&today={DAY}")["total"]
        assert (total["hours"], total["gross_eur"]) == (5.0, 300.0)

    def test_a_machine_span_ahead_counts_nothing_until_its_time(self, client, monkeypatch, evening):
        span(client, evening["B"], "11:00", "15:00")  # straddles 12:00: 60 behind, 180 ahead
        t = task(client, evening["B"])
        assert (t["machine_minutes"], t["task_minutes"], t["planned_machine_minutes"]) == (
            60,
            60,
            180,
        )
        span(client, evening["C"], "13:00", "14:00")
        assert task(client, evening["C"])["machine_minutes"] == 0
        at(monkeypatch, "2026-12-04T13:30")
        assert task(client, evening["C"])["machine_minutes"] == 30

    def test_a_plan_is_listed_as_planned_everywhere_blocks_are_listed(self, client, evening):
        spans = get(client, f"/spans?from={DAY}")
        assert [(s["planned"], s["counted_minutes"]) for s in spans] == [
            (False, 60),
            (False, 60),
            (True, 0),
        ]
        log = get(client, f"/tasks/{evening['A']}/log")
        assert [r["planned"] for r in log] == [False, False, True]
        assert get(client, f"/blocks?from={DAY}")[2]["planned"] is True
        bench = get(client, f"/bench?from={DAY}&to={DAY}")
        lane = next(t for t in bench["tasks"] if t["name"] == "task A")
        assert [b["planned"] for b in lane["blocks"]] == [False, False, True]

    def test_hours_without_times_on_a_day_ahead_are_a_plan_too(self, client, evening):
        body = {"date": NEXT, "source_id": evening["n"], "hours": 2, "task_id": evening["A"]}
        made = client.post("/api/freelance/blocks", json=body).json()
        assert (made["planned"], made["counted_minutes"], made["amount"]) == (True, 0, 0.0)
        assert task(client, evening["A"])["my_minutes"] == 120

    def test_a_submitted_task_takes_no_plan_after_its_submission(self, client, desk):
        post(client, f"/tasks/{desk['A']}/submit", {"at": "2026-12-04T11:00"})
        r = client.post(
            f"/api/freelance/tasks/{desk['A']}/my-time",
            json={"start": f"{DAY}T14:00", "end": f"{DAY}T15:00"},
        )
        refused(r, "was submitted at 2026-12-04 11:00: this is after it")
        refused(span(client, desk["A"], "14:00", "15:00"), "was submitted at 2026-12-04 11:00")

    def test_submit_is_refused_while_any_block_or_span_ends_after_the_moment_of_submission(
        self, client, evening
    ):
        r = client.post(f"/api/freelance/tasks/{evening['A']}/submit", json={})
        refused(r, "'task A' has planned blocks after it: time until 2026-12-04 16:00")
        span(client, evening["B"], "11:00", "13:00")  # a span does the same
        r = client.post(f"/api/freelance/tasks/{evening['B']}/submit", json={})
        refused(r, "'task B' has planned blocks after it: time until 2026-12-04 13:00")
        assert task(client, evening["A"])["state"] == task(client, evening["B"])["state"] == "open"

    def test_submit_goes_through_once_the_plans_are_behind(self, client, monkeypatch, evening):
        at(monkeypatch, "2026-12-04T16:00")
        got = post(client, f"/tasks/{evening['A']}/submit")
        assert (got["state"], got["my_minutes"], got["planned_my_minutes"]) == ("submitted", 300, 0)

    def test_submit_before_the_last_block_ended_in_the_past_says_the_old_sentence(
        self, client, desk
    ):
        mine(client, desk["A"], "09:00", "10:00")
        r = client.post(f"/api/freelance/tasks/{desk['A']}/submit", json={"at": "2026-12-04T09:30"})
        refused(r, "has time until 2026-12-04 10:00: it cannot be submitted before that")

    def test_an_open_task_has_no_upper_bound_in_its_range(self, client, desk):
        far = "2027-06-01T09:00"
        post(client, f"/tasks/{desk['A']}/my-time", {"start": far, "end": "2027-06-01T10:00"})
        assert task(client, desk["A"])["planned_my_minutes"] == 60


class TestAPayoutWeekAndAPlan:
    def test_the_week_billed_is_what_has_come_and_the_payout_is_split_over_it(
        self, client, monkeypatch, desk
    ):
        """The week of Mon 30 Nov: Wed 09:00-10:00 (60), Fri 11:00-13:00 straddles 12:00 (60 of
        120) and Sat 09:00-10:00 is ahead (0): two blocks, 120 minutes, 120.00 billed. A payout
        of 150 is split over the two blocks that count, by their estimates: 75 each."""
        mine(client, desk["A"], "09:00", "10:00", day="2026-12-02")
        mine(client, desk["A"], "11:00", "13:00")
        mine(client, desk["A"], "09:00", "10:00", day=NEXT)
        made = payout(client, desk["n"], "2026-11-30", 150.0)
        assert (made["blocks"], made["minutes"], made["billed_amount"]) == (2, 120, 120.0)
        assert made["gap"] == 30.0  # 150 paid against 120 billed
        by_date = {b["date"]: b for b in get(client, "/blocks?from=2026-11-30&to=2026-12-06")}
        shares = [by_date[d]["effective_eur"] for d in ("2026-12-02", DAY, NEXT)]
        assert shares == [75.0, 75.0, None]  # the plan has no share of the payout
        at(monkeypatch, "2026-12-05T10:00")  # the Saturday block has come
        later = get(client, "/payouts")[0]
        assert (later["blocks"], later["minutes"], later["billed_amount"]) == (3, 240, 240.0)


class TestMoneyOfAPlan:
    """The scenarios of ``test_task_pay`` with a plan added: the same money, until the clock
    passes the plan."""

    def source_and_project(self, client, **rule):
        n = post(client, "/sources", {"name": "Pays", "hourly_rate": 50, "currency": "EUR"}, 201)
        body = {"source_id": n["id"], "name": "Piece", "rule": {"valid_from": "2026-12-01", **rule}}
        return n["id"], post(client, "/projects", body, 201)["id"]

    def new_task(self, client, project: int, name: str) -> int:
        body = {"project_id": project, "name": name, "started_at": "2026-12-01T00:00"}
        return post(client, "/tasks", body, 201)["id"]

    def test_the_minimum_is_reached_when_the_plan_comes_true(self, client, monkeypatch, desk):
        # 4 h at least: 3 h behind, 1 h ahead. Without the plan the task is under the minimum.
        n, project = self.source_and_project(client, min_hours=4, **PER_TASK)
        plain, planned = (
            self.new_task(client, project, "plain"),
            self.new_task(client, project, "ahead"),
        )
        # My blocks never overlap, so the two tasks work on different days.
        post(client, f"/tasks/{plain}/my-time", {"start": f"{EVE}T09:00", "end": f"{EVE}T12:00"})
        post(client, f"/tasks/{planned}/my-time", {"start": f"{EVE}T13:00", "end": f"{EVE}T16:00"})
        post(client, f"/tasks/{planned}/my-time", {"start": f"{DAY}T14:00", "end": f"{DAY}T15:00"})
        post(client, f"/tasks/{plain}/submit", {"at": f"{EVE}T12:00"})
        assert task(client, plain)["pay"]["unpaid_reason"] == "under the minimum"
        assert task(client, plain)["pay"]["earned"] == 0.0
        # The planned one answers the same: 3 h of 4 h counted, nothing earned, no submit yet.
        t = task(client, planned)
        assert (t["left_to_min"], t["pay"]["earned"], t["pay"]["events"]) == (60, 0.0, [])
        refused(client.post(f"/api/freelance/tasks/{planned}/submit", json={}), "planned blocks")
        at(monkeypatch, "2026-12-04T15:00")
        got = post(client, f"/tasks/{planned}/submit")
        assert (got["left_to_min"], got["pay"]["earned"], got["pay"]["unpaid_reason"]) == (
            0,
            100.0,
            None,
        )

    def test_the_hourly_part_counts_the_hours_that_have_come(self, client, monkeypatch, desk):
        # 200 on submit and 50 an hour from hour 6 to hour 8; 7 h behind, 2 h on Monday.
        n, project = self.source_and_project(
            client,
            pay_per_task=True,
            on_submit=200,
            hourly_rate=50,
            hourly_from=6,
            hourly_cap=8,
        )
        t = self.new_task(client, project, "week")
        post(client, f"/tasks/{t}/my-time", {"start": f"{EVE}T09:00", "end": f"{EVE}T16:00"})
        post(
            client, f"/tasks/{t}/my-time", {"start": "2026-12-07T09:00", "end": "2026-12-07T11:00"}
        )
        assert task(client, t)["my_minutes"] == 7 * 60  # the plan counts nothing
        assert task(client, t)["pay"]["earned"] == 0.0  # open: nothing earned yet
        at(monkeypatch, "2026-12-07T12:00")
        got = post(client, f"/tasks/{t}/submit")
        # 9 h in all, the hourly part stops at 8: 200 + 50 * (8 - 6) = 300.
        assert (got["my_minutes"], got["pay"]["earned"]) == (9 * 60, 300.0)
        assert get(client, "/summary?year=2026&today=2026-12-07")["total"]["gross_eur"] == 300.0

    def test_a_plan_is_in_no_week_of_the_money_until_it_has_come(self, client, monkeypatch, desk):
        n, project = self.source_and_project(client)
        t = self.new_task(client, project, "hours")
        post(client, f"/tasks/{t}/my-time", {"start": f"{EVE}T09:00", "end": f"{EVE}T11:00"})
        post(client, f"/tasks/{t}/my-time", {"start": f"{NEXT}T09:00", "end": f"{NEXT}T10:00"})
        s = get(client, f"/summary?year=2026&today={DAY}")
        assert (s["total"]["gross_eur"], s["week"]["gross_eur"]) == (100.0, 100.0)
        at(monkeypatch, "2026-12-05T10:00")
        s = get(client, f"/summary?year=2026&today={NEXT}")
        assert (s["total"]["gross_eur"], s["week"]["gross_eur"]) == (150.0, 150.0)


# ---------- nothing runs -------------------------------------------------------------------------


class TestTheLiveClocksAreGone:
    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("post", "/tasks/{a}/here"),
            ("post", "/timer/stop"),
            ("get", "/timer"),
            ("post", "/tasks/{a}/machine/start"),
            ("post", "/tasks/{a}/machine/seen"),
            ("post", "/tasks/{a}/machine/end"),
        ],
    )
    def test_the_endpoints_answer_404_like_any_unknown_path(self, client, desk, method, path):
        r = getattr(client, method)(
            f"/api/freelance{path.format(a=desk['A'])}",
            **({"json": {}} if method == "post" else {}),
        )
        unknown = client.get("/api/freelance/nothing-here")
        assert r.status_code == unknown.status_code == 404
        assert r.json() == unknown.json()

    def test_a_task_has_no_running_state_and_the_bench_has_no_timer(self, client, desk):
        t = task(client, desk["A"])
        assert "running_since" not in t and "machine_running" not in t
        assert all("running" not in m and "end_source" not in m for m in t["machine_spans"])
        bench = get(client, "/bench")
        assert not {"timer", "client_timer", "all_waiting", "day"} & set(bench)

    def test_a_span_has_no_running_state_in_the_lists(self, client, desk):
        span(client, desk["A"], "10:00", "11:00")
        (row,) = get(client, f"/spans?from={DAY}")
        assert "running" not in row and "end_source" not in row
        (log,) = get(client, f"/tasks/{desk['A']}/log")
        assert "running" not in log

    def test_the_client_timer_stays(self, client, desk):
        body = {"source_id": desk["n"], "date": DAY, "minutes": 30}
        assert client.put("/api/freelance/client-timer", json=body).status_code == 200
        assert [x["minutes"] for x in get(client, "/client-timer")] == [30]


class TestTheRateOfAPlan:
    """A block in another currency takes the exchange rate of its day. A plan's day has not come:
    it is saved without a rate and gets its own day's rate once the clock is there."""

    @pytest.fixture
    def dollars(self, client, monkeypatch):
        at(monkeypatch, NOW)
        rates = {DAY: 1.10, NEXT: 1.20}
        asked: list[str] = []

        def rate_for(currency, on):
            asked.append(on.isoformat())
            per_eur = rates.get(on.isoformat())
            return {"available": per_eur is not None, "per_eur": per_eur}

        monkeypatch.setattr(currencies, "rate_for", rate_for)
        source = post(
            client, "/sources", {"name": "Northwind", "hourly_rate": 60, "currency": "USD"}, 201
        )
        return {"source": source["id"], "asked": asked}

    def _block(self, client, dollars, day):
        body = {"date": day, "source_id": dollars["source"], "start_time": "09:00"}
        return post(client, "/blocks", {**body, "end_time": "10:00"}, 201)

    def test_a_block_of_today_takes_the_rate_at_once(self, client, dollars):
        assert self._block(client, dollars, DAY)["fx_rate"] == 1.10

    def test_a_plan_has_no_rate_until_its_day_and_then_that_days_rate(
        self, client, dollars, monkeypatch
    ):
        made = self._block(client, dollars, NEXT)
        assert made["fx_rate"] is None and NEXT not in dollars["asked"]
        assert get(client, f"/blocks?from={NEXT}&to={NEXT}")[0]["fx_rate"] is None
        at(monkeypatch, f"{NEXT}T12:00")
        assert get(client, f"/blocks?from={NEXT}&to={NEXT}")[0]["fx_rate"] == 1.20

    @pytest.mark.parametrize(
        "read",
        ["/api/freelance/summary?year=2026", "/api/freelance/export.csv", "/timesheet/freelance"],
    )
    def test_whichever_read_comes_first_on_its_day_gives_it_the_rate(
        self, client, dollars, monkeypatch, read
    ):
        self._block(client, dollars, NEXT)
        at(monkeypatch, f"{NEXT}T12:00")
        assert client.get(read).status_code == 200
        monkeypatch.setattr(currencies, "rate_for", lambda *a: pytest.fail("asked again"))
        assert get(client, f"/blocks?from={NEXT}&to={NEXT}")[0]["fx_rate"] == 1.20
