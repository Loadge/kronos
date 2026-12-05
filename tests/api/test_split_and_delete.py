"""Cutting a span in two, and deleting a task with the time that is on it.

The clock says 12:00 on 2 December 2026. Source "Northwind" pays 60 an hour, project "Reviews" has
"task A" and "task B"; every figure is counted by hand on a clock face.
"""

from __future__ import annotations

import app.services.clock as clock
import pytest

DAY = "2026-12-02"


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
    rule = {"valid_from": "2026-12-01", "counts_machine": True}
    p = post(client, "/projects", {"source_id": n["id"], "name": "Reviews", "rule": rule}, 201)
    ids = {}
    for name in ("task A", "task B"):
        ids[name] = post(
            client,
            "/tasks",
            {"project_id": p["id"], "name": name, "started_at": "2026-01-01T00:00"},
            201,
        )["id"]
    return {"n": n["id"], "project": p["id"], "a": ids["task A"], "b": ids["task B"]}


def block(client, desk, start: str, end: str, task: str = "a", **extra) -> dict:
    body = {"date": DAY, "source_id": desk["n"], "start_time": start, "end_time": end, **extra}
    if task:
        body["task_id"] = desk[task]
    return post(client, "/blocks", body, 201)


def span(client, task: int, start: str, end: str | None, label: str | None = None) -> dict:
    body = {"started_at": f"{DAY}T{start}", "label": label}
    if end:
        body.update(ended_at=f"{DAY}T{end}", end_source="file")
    return post(client, f"/tasks/{task}/machine-spans", body, 201)


def split(client, kind: str, ident: int, at_: str | None = None):
    body = {} if at_ is None else {"at": f"{DAY}T{at_}"}
    return client.post(f"/api/freelance/{kind}/{ident}/split", json=body)


def task(client, ident: int) -> dict:
    return client.get(f"/api/freelance/tasks/{ident}").json()


def clock_of_day(client) -> int:
    bench = client.get(f"/api/freelance/bench?day={DAY}").json()
    return sum(c["my_minutes"] for c in bench["client_timer"])


def all_blocks(client) -> list[dict]:
    return client.get("/api/freelance/blocks").json()


class TestSplitBlock:
    def test_without_a_moment_it_is_cut_in_the_middle(self, client, desk):
        b = block(client, desk, "10:00", "11:00")
        r = split(client, "blocks", b["id"])
        assert r.status_code == 200, r.text
        first, second = r.json()
        assert first["id"] == b["id"] and second["id"] != b["id"]
        assert (first["start_time"], first["end_time"], first["minutes"]) == ("10:00", "10:30", 30)
        assert (second["start_time"], second["end_time"], second["minutes"]) == (
            "10:30",
            "11:00",
            30,
        )

    def test_the_middle_is_rounded_to_five_minutes(self, client, desk):
        # 10:00 to 10:35 is 35 minutes: the middle is 10:17.5, which rounds up to 10:20.
        b = block(client, desk, "10:00", "10:35")
        first, second = split(client, "blocks", b["id"]).json()
        assert (first["end_time"], first["minutes"]) == ("10:20", 20)
        assert (second["start_time"], second["minutes"]) == ("10:20", 15)

    def test_a_block_of_three_minutes_is_cut_at_a_whole_minute(self, client, desk):
        # 10:00 to 10:03: the middle 10:01.5 rounds to 10:00, an edge, so the whole minute 10:01.
        b = block(client, desk, "10:00", "10:03")
        first, second = split(client, "blocks", b["id"]).json()
        assert (first["end_time"], second["start_time"]) == ("10:01", "10:01")
        assert (first["minutes"], second["minutes"]) == (1, 2)

    def test_a_given_moment_cuts_there(self, client, desk):
        b = block(client, desk, "10:00", "11:00")
        first, second = split(client, "blocks", b["id"], "10:12").json()
        assert (first["end_time"], first["minutes"]) == ("10:12", 12)
        assert (second["start_time"], second["end_time"], second["minutes"]) == (
            "10:12",
            "11:00",
            48,
        )

    def test_the_second_half_carries_everything_the_block_has(self, client, desk):
        usd = post(
            client, "/sources", {"name": "Southbank", "hourly_rate": 40, "currency": "USD"}, 201
        )
        q = post(client, "/projects", {"source_id": usd["id"], "name": "Other"}, 201)
        t = post(
            client,
            "/tasks",
            {"project_id": q["id"], "name": "task C", "started_at": "2026-01-01T00:00"},
            201,
        )["id"]
        b = post(
            client,
            "/blocks",
            {
                "date": DAY,
                "source_id": usd["id"],
                "start_time": "10:00",
                "end_time": "11:00",
                "notes": "late",
                "rate": 55,
                "fx_rate": 1.25,
                "task_id": t,
            },
            201,
        )
        first, second = split(client, "blocks", b["id"]).json()
        for half in (first, second):
            assert (half["date"], half["source_id"], half["notes"]) == (DAY, usd["id"], "late")
            assert (half["rate"], half["currency"], half["fx_rate"]) == (55, "USD", 1.25)
            assert (half["task_id"], half["task_name"], half["project_name"]) == (
                t,
                "task C",
                "Other",
            )
        # 30 minutes at 55 an hour is 27.50 USD, which is 22.00 EUR at 1.25 USD per EUR.
        assert (second["amount"], second["amount_eur"]) == (27.5, 22.0)

    def test_a_shared_block_keeps_both_tasks_on_both_halves(self, client, desk):
        b = block(client, desk, "10:00", "11:00")
        post(client, f"/blocks/{b['id']}/tasks/{desk['b']}")
        first, second = split(client, "blocks", b["id"]).json()
        for half in (first, second):
            assert half["task_id"] == desk["a"]
            assert [x["task_name"] for x in half["also"]] == ["task B"]
        # task B counts both halves: 30 + 30 minutes.
        assert task(client, desk["b"])["my_minutes"] == 60

    def test_the_totals_of_the_task_and_of_my_clock_do_not_move(self, client, desk):
        b = block(client, desk, "10:00", "11:00")
        block(client, desk, "13:00", "13:20", task="")
        before = (task(client, desk["a"])["my_minutes"], task(client, desk["a"])["task_minutes"])
        clock_before = clock_of_day(client)
        assert (before, clock_before) == ((60, 60), 80)
        assert split(client, "blocks", b["id"], "10:25").status_code == 200
        after = (task(client, desk["a"])["my_minutes"], task(client, desk["a"])["task_minutes"])
        assert (after, clock_of_day(client)) == ((60, 60), 80)
        assert len(all_blocks(client)) == 3

    def test_an_hours_block_has_no_times_to_cut(self, client, desk):
        b = post(client, "/blocks", {"date": DAY, "source_id": desk["n"], "hours": 2}, 201)
        r = split(client, "blocks", b["id"])
        assert r.status_code == 422
        assert r.json()["detail"] == "this block was entered as hours and has no times to cut"
        assert len(all_blocks(client)) == 1

    @pytest.mark.parametrize("moment", ["10:00", "11:00", "09:59", "11:01"])
    def test_a_moment_that_is_not_strictly_inside_is_refused(self, client, desk, moment):
        b = block(client, desk, "10:00", "11:00")
        r = split(client, "blocks", b["id"], moment)
        assert r.status_code == 422, r.text
        assert (
            "is not inside the block (2026-12-02 10:00 to 2026-12-02 11:00)" in r.json()["detail"]
        )
        assert [(x["start_time"], x["end_time"]) for x in all_blocks(client)] == [
            ("10:00", "11:00")
        ]

    def test_another_day_is_not_inside(self, client, desk):
        b = block(client, desk, "10:00", "11:00")
        r = client.post(f"/api/freelance/blocks/{b['id']}/split", json={"at": "2026-12-01T10:30"})
        assert r.status_code == 422
        assert len(all_blocks(client)) == 1

    def test_a_block_of_one_minute_cannot_be_cut(self, client, desk):
        b = block(client, desk, "10:00", "10:01")
        r = split(client, "blocks", b["id"])
        assert r.status_code == 422
        assert (
            r.json()["detail"]
            == "the block is too short to cut: a half would be shorter than a minute"
        )
        assert len(all_blocks(client)) == 1

    def test_an_unknown_block_is_404(self, client, desk):
        assert split(client, "blocks", 999).status_code == 404

    def test_a_cut_beside_my_running_time_is_fine(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T12:00")
        b = block(client, desk, "10:00", "11:00")
        post(client, f"/tasks/{desk['b']}/here", {"at": f"{DAY}T11:30"})
        assert split(client, "blocks", b["id"]).status_code == 200


class TestSplitMachineSpan:
    def test_without_a_moment_it_is_cut_in_the_middle(self, client, desk):
        m = span(client, desk["a"], "10:00", "11:00", "1A")
        r = split(client, "machine-spans", m["id"])
        assert r.status_code == 200, r.text
        first, second = r.json()
        assert first["id"] == m["id"] and second["id"] != m["id"]
        assert first["started_at"].startswith(f"{DAY}T10:00")
        assert first["ended_at"].startswith(f"{DAY}T10:30")
        assert (first["end_source"], first["minutes"]) == ("typed", 30)
        assert second["started_at"].startswith(f"{DAY}T10:30")
        assert second["ended_at"].startswith(f"{DAY}T11:00")
        assert (second["end_source"], second["minutes"]) == ("file", 30)
        for half in (first, second):
            assert (half["task_id"], half["label"], half["running"]) == (desk["a"], "1A", False)

    def test_a_given_moment_cuts_there(self, client, desk):
        m = span(client, desk["a"], "10:00", "11:00")
        first, second = split(client, "machine-spans", m["id"], "10:20").json()
        assert (first["minutes"], second["minutes"]) == (20, 40)

    def test_a_span_across_midnight_is_cut_on_its_second_day(self, client, desk):
        m = post(
            client,
            f"/tasks/{desk['a']}/machine-spans",
            {
                "started_at": "2026-12-01T23:00",
                "ended_at": "2026-12-02T01:00",
                "end_source": "typed",
            },
            201,
        )
        first, second = split(client, "machine-spans", m["id"]).json()
        assert first["ended_at"].startswith("2026-12-02T00:00")
        assert second["started_at"].startswith("2026-12-02T00:00")
        assert (first["minutes"], second["minutes"]) == (60, 60)

    def test_the_task_counts_the_same_minutes(self, client, desk):
        m = span(client, desk["a"], "10:00", "11:00")
        before = task(client, desk["a"])
        assert (before["machine_minutes"], before["task_minutes"]) == (60, 60)
        split(client, "machine-spans", m["id"], "10:20")
        after = task(client, desk["a"])
        assert (after["machine_minutes"], after["task_minutes"]) == (60, 60)
        assert len(after["machine_spans"]) == 2
        assert clock_of_day(client) == 0  # a machine is never my clock

    def test_a_span_that_runs_is_refused_with_409(self, client, desk):
        m = span(client, desk["a"], "11:00", None)
        r = split(client, "machine-spans", m["id"])
        assert r.status_code == 409
        assert r.json()["detail"] == "this machine span is still running on 'task A'; end it first"
        assert len(task(client, desk["a"])["machine_spans"]) == 1

    @pytest.mark.parametrize("moment", ["10:00", "11:00", "09:00", "12:00"])
    def test_a_moment_that_is_not_strictly_inside_is_refused(self, client, desk, moment):
        m = span(client, desk["a"], "10:00", "11:00")
        r = split(client, "machine-spans", m["id"], moment)
        assert r.status_code == 422, r.text
        assert "is not inside the machine span" in r.json()["detail"]
        assert len(task(client, desk["a"])["machine_spans"]) == 1

    def test_the_second_half_starts_where_another_span_of_the_task_and_label_starts(
        self, client, desk
    ):
        span(client, desk["a"], "10:30", "10:40", "1A")
        m = span(client, desk["a"], "10:00", "11:00", "1A")
        r = split(client, "machine-spans", m["id"])
        assert r.status_code == 409
        assert (
            "already has a machine span labelled '1A' that starts at 2026-12-02 10:30"
            in (r.json()["detail"])
        )
        assert len(task(client, desk["a"])["machine_spans"]) == 2

    def test_the_same_start_under_another_label_does_not_collide(self, client, desk):
        span(client, desk["a"], "10:30", "10:40", "1B")
        m = span(client, desk["a"], "10:00", "11:00", "1A")
        assert split(client, "machine-spans", m["id"]).status_code == 200

    def test_an_unknown_span_is_404(self, client, desk):
        assert split(client, "machine-spans", 999).status_code == 404


class TestDeleteTask:
    def test_a_task_with_time_is_refused_and_keeps_all_of_it(self, client, desk):
        block(client, desk, "10:00", "11:00")
        span(client, desk["a"], "08:00", "08:10")
        r = client.delete(f"/api/freelance/tasks/{desk['a']}")
        assert r.status_code == 409
        t = task(client, desk["a"])
        assert (len(t["blocks"]), len(t["machine_spans"])) == (1, 1)

    def test_with_time_its_blocks_and_machine_spans_go_with_it(self, client, desk):
        block(client, desk, "10:00", "11:00")
        block(client, desk, "09:00", "09:30")
        span(client, desk["a"], "08:00", "08:10")
        keep = block(client, desk, "06:00", "06:15", task="b")
        t = task(client, desk["a"])
        assert (len(t["blocks"]), len(t["machine_spans"])) == (2, 1)  # what a client says it takes
        r = client.delete(f"/api/freelance/tasks/{desk['a']}?with_time=true")
        assert r.status_code == 204
        assert client.get(f"/api/freelance/tasks/{desk['a']}").status_code == 404
        assert [b["id"] for b in all_blocks(client)] == [keep["id"]]
        spans = client.get(f"/api/freelance/spans?from={DAY}").json()
        assert [s["id"] for s in spans] == [f"b{keep['id']}"]

    def test_a_shared_block_survives_on_the_other_task(self, client, desk):
        b = block(client, desk, "10:00", "11:00")  # first task A, shared with B
        post(client, f"/blocks/{b['id']}/tasks/{desk['b']}")
        t = task(client, desk["a"])
        assert [x["also"][0]["task_name"] for x in t["blocks"]] == ["task B"]
        assert client.delete(f"/api/freelance/tasks/{desk['a']}?with_time=true").status_code == 204
        (kept,) = all_blocks(client)
        assert kept["id"] == b["id"]
        assert (kept["task_id"], kept["task_name"], kept["also"]) == (desk["b"], "task B", [])
        assert task(client, desk["b"])["my_minutes"] == 60

    def test_a_block_shared_with_it_as_second_task_keeps_its_first(self, client, desk):
        b = block(client, desk, "10:00", "11:00")
        post(client, f"/blocks/{b['id']}/tasks/{desk['b']}")
        assert client.delete(f"/api/freelance/tasks/{desk['b']}?with_time=true").status_code == 204
        (kept,) = all_blocks(client)
        assert (kept["task_id"], kept["also"]) == (desk["a"], [])

    def test_my_running_time_on_it_stops_and_leaves_no_block(self, client, desk, monkeypatch):
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{desk['a']}/here")
        at(monkeypatch, f"{DAY}T12:00")
        assert client.delete(f"/api/freelance/tasks/{desk['a']}").status_code == 204
        assert client.get("/api/freelance/timer").json() is None
        assert all_blocks(client) == []

    def test_a_running_machine_goes_with_the_task_when_asked(self, client, desk):
        span(client, desk["a"], "11:00", None)
        assert client.delete(f"/api/freelance/tasks/{desk['a']}").status_code == 409
        assert client.delete(f"/api/freelance/tasks/{desk['a']}?with_time=true").status_code == 204
        assert client.get(f"/api/freelance/spans?from={DAY}").json() == []

    def test_deleting_it_while_on_it_with_another_goes_on_for_the_other(
        self, client, desk, monkeypatch
    ):
        at(monkeypatch, f"{DAY}T09:00")
        post(client, f"/tasks/{desk['a']}/here")
        post(client, f"/tasks/{desk['b']}/here", {"also": True})
        assert client.delete(f"/api/freelance/tasks/{desk['a']}?with_time=true").status_code == 204
        timer = client.get("/api/freelance/timer").json()
        assert [t["task_name"] for t in timer["tasks"]] == ["task B"]

    def test_an_unknown_task_is_404(self, client, desk):
        assert client.delete("/api/freelance/tasks/999?with_time=true").status_code == 404
