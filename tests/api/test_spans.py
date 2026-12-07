"""Writing a machine span in one call, and reading every span of some days back.

The clock is fixed with ``app.services.clock.FIXED_NOW`` at 19:00 on 2026-12-02; minutes are
counted by hand.
"""

from __future__ import annotations

import app.services.clock as clock
import pytest

DAY = "2026-12-02"
EVE = "2026-12-01"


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
            "rule": {"valid_from": "2026-11-01", "counts_machine": True, "min_hours": 4},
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


def span(client, task: int, **body):
    return client.post(f"/api/freelance/tasks/{task}/machine-spans", json=body)


def block(client, source: int, start: str | None, end: str | None, day: str = DAY, **extra):
    times = {"start_time": start, "end_time": end} if start else {}
    return client.post(
        "/api/freelance/blocks", json={"date": day, "source_id": source, **times, **extra}
    )


class TestCreateSpan:
    def test_a_finished_span_is_written_whole(self, client, desk):
        r = span(
            client,
            desk["a"],
            started_at=f"{DAY}T10:00",
            ended_at=f"{DAY}T11:30",
            label=" 1A ",
        )
        assert r.status_code == 201
        got = r.json()
        assert got["task_id"] == desk["a"]
        assert got["started_at"].startswith(f"{DAY}T10:00")
        assert got["ended_at"].startswith(f"{DAY}T11:30")
        assert got["label"] == "1A"
        assert (got["minutes"], got["counted_minutes"], got["planned"]) == (90, 90, False)
        assert got["merged"] == []
        task = client.get("/api/freelance/tasks?state=all").json()[0]
        assert [m["id"] for m in task["machine_spans"]] == [got["id"]]

    def test_a_span_without_an_end_is_422_because_nothing_runs(self, client, desk):
        r = span(client, desk["a"], started_at=f"{DAY}T17:00")
        assert r.status_code == 422
        assert client.get("/api/freelance/tasks?state=all").json()[0]["machine_spans"] == []

    def test_the_same_span_twice_is_one_span(self, client, desk):
        body = {"started_at": f"{DAY}T10:00", "ended_at": f"{DAY}T11:00"}
        first = span(client, desk["a"], **body)
        assert first.status_code == 201
        again = span(client, desk["a"], **body)
        assert again.status_code == 201
        assert again.json()["merged"] == [first.json()["id"]]  # the one written keeps its id
        task = client.get("/api/freelance/tasks?state=all").json()
        assert [len(t["machine_spans"]) for t in task if t["name"] == "task A"] == [1]

    def test_the_same_start_on_another_task_is_fine(self, client, desk):
        body = {"started_at": f"{DAY}T10:00", "ended_at": f"{DAY}T11:00"}
        assert span(client, desk["a"], **body).status_code == 201
        assert span(client, desk["b"], **body).status_code == 201

    def test_a_moment_in_the_future_is_a_plan(self, client, desk):
        ahead = span(client, desk["a"], started_at=f"{DAY}T19:03", ended_at=f"{DAY}T20:00")
        assert ahead.status_code == 201
        assert (ahead.json()["planned"], ahead.json()["counted_minutes"]) == (True, 0)
        straddling = span(client, desk["b"], started_at=f"{DAY}T18:00", ended_at=f"{DAY}T19:30")
        assert straddling.status_code == 201
        assert (straddling.json()["planned"], straddling.json()["counted_minutes"]) == (False, 60)

    def test_an_end_before_the_start_is_422(self, client, desk):
        r = span(
            client,
            desk["a"],
            started_at=f"{DAY}T11:00",
            ended_at=f"{DAY}T10:00",
        )
        assert r.status_code == 422
        assert client.get("/api/freelance/tasks?state=all").json()[0]["machine_spans"] == []

    def test_an_unknown_task_is_404(self, client, desk):
        r = span(client, 9999, started_at=f"{DAY}T10:00", ended_at=f"{DAY}T11:00")
        assert r.status_code == 404
        assert r.json()["detail"] == "task not found"


class TestListSpans:
    def get(self, client, first: str, last: str | None = None):
        url = f"/api/freelance/spans?from={first}" + (f"&to={last}" if last else "")
        return client.get(url)

    def test_blocks_with_and_without_a_task_and_a_block_in_hours(self, client, desk):
        block(client, desk["north"], "10:00", "11:00", task_id=desk["a"], notes="first")
        block(client, desk["south"], "12:00", "12:30")
        block(client, desk["north"], None, None, hours=2)
        r = self.get(client, DAY)
        assert r.status_code == 200
        rows = r.json()
        assert [(s["id"], s["kind"]) for s in rows] == [
            ("b3", "me"),
            ("b1", "me"),
            ("b2", "me"),
        ]
        hours, with_task, no_task = rows
        assert (hours["start"], hours["end"], hours["minutes"]) == (None, None, 120)
        assert hours["task_id"] is None and hours["task_name"] is None
        assert hours["date"] == DAY and hours["source_name"] == "Northwind"
        assert with_task["start"].startswith(f"{DAY}T10:00")
        assert with_task["end"].startswith(f"{DAY}T11:00")
        assert (with_task["minutes"], with_task["notes"], with_task["planned"]) == (
            60,
            "first",
            False,
        )
        assert (with_task["task_name"], with_task["project_name"]) == ("task A", "Reviews")
        assert with_task["source_id"] == desk["north"]
        assert (no_task["task_id"], no_task["task_name"], no_task["project_name"]) == (
            None,
            None,
            None,
        )
        assert (no_task["source_name"], no_task["minutes"]) == ("Southbank", 30)
        assert with_task["label"] is None

    def test_a_machine_span_has_its_task_and_label(self, client, desk):
        made = span(
            client,
            desk["a"],
            started_at=f"{DAY}T14:00",
            ended_at=f"{DAY}T15:15",
            label="1B",
        ).json()
        (got,) = self.get(client, DAY).json()
        assert got["id"] == f"m{made['id']}"
        assert got["kind"] == "machine"
        assert (got["task_name"], got["project_name"], got["source_name"]) == (
            "task A",
            "Reviews",
            "Northwind",
        )
        assert (got["label"], got["notes"]) == ("1B", None)
        assert (got["minutes"], got["planned"]) == (75, False)

    def test_a_machine_span_that_starts_before_from_and_ends_inside_is_listed(self, client, desk):
        span(
            client,
            desk["a"],
            started_at=f"{EVE}T22:00",
            ended_at=f"{DAY}T01:00",
        )
        (got,) = self.get(client, DAY).json()
        assert got["date"] == EVE  # the day it starts on
        assert got["start"].startswith(f"{EVE}T22:00")
        assert got["minutes"] == 180

    def test_a_machine_span_that_ended_before_from_or_starts_after_to_is_not(self, client, desk):
        span(
            client,
            desk["a"],
            started_at=f"{EVE}T21:00",
            ended_at=f"{EVE}T23:00",
        )
        span(client, desk["b"], started_at=f"{DAY}T17:00", ended_at=f"{DAY}T18:00")
        assert [s["task_name"] for s in self.get(client, DAY).json()] == ["task B"]
        assert [s["task_name"] for s in self.get(client, EVE, EVE).json()] == ["task A"]

    def test_the_span_of_a_closed_task_is_listed(self, client, desk):
        span(client, desk["b"], started_at=f"{DAY}T14:00", ended_at=f"{DAY}T15:00")
        assert client.post(f"/api/freelance/tasks/{desk['b']}/submit", json={}).status_code == 200
        verdict = client.post(
            f"/api/freelance/tasks/{desk['b']}/verdict", json={"verdict": "accepted"}
        )
        assert verdict.json()["state"] == "accepted"
        (got,) = self.get(client, DAY).json()
        assert (got["task_name"], got["minutes"]) == ("task B", 60)

    def test_a_span_ahead_of_now_is_listed_as_planned_and_counts_nothing(self, client, desk):
        span(client, desk["a"], started_at=f"{DAY}T20:00", ended_at=f"{DAY}T21:00")
        block(client, desk["north"], "21:00", "22:00", task_id=desk["a"])
        by_kind = {s["kind"]: s for s in self.get(client, DAY).json()}
        mine, machine = by_kind["me"], by_kind["machine"]
        assert (machine["kind"], machine["planned"], machine["counted_minutes"]) == (
            "machine",
            True,
            0,
        )
        assert (mine["kind"], mine["planned"], mine["counted_minutes"], mine["minutes"]) == (
            "me",
            True,
            0,
            60,
        )

    def test_everything_comes_oldest_first(self, client, desk):
        span(
            client,
            desk["a"],
            started_at=f"{DAY}T17:00",
            ended_at=f"{DAY}T18:00",
        )
        block(client, desk["north"], "12:00", "12:30")
        span(
            client,
            desk["b"],
            started_at=f"{EVE}T22:00",
            ended_at=f"{DAY}T01:00",
        )
        block(client, desk["north"], "09:00", "10:00", task_id=desk["a"])
        block(client, desk["north"], None, None, hours=1)
        got = [
            (s["kind"], s["start"] and s["start"][:16]) for s in self.get(client, EVE, DAY).json()
        ]
        assert got == [
            ("machine", f"{EVE}T22:00"),
            ("me", None),  # hours with no times sort at the start of their day
            ("me", f"{DAY}T09:00"),
            ("me", f"{DAY}T12:00"),
            ("machine", f"{DAY}T17:00"),
        ]

    def test_to_before_from_is_422(self, client, desk):
        r = self.get(client, DAY, EVE)
        assert r.status_code == 422
        assert r.json()["detail"] == "to must not be before from"

    def test_one_day_when_to_is_left_out_and_a_range_when_given(self, client, desk):
        block(client, desk["north"], "10:00", "11:00", day=EVE)
        block(client, desk["north"], "10:00", "11:00", day=DAY)
        assert [s["date"] for s in self.get(client, EVE).json()] == [EVE]
        assert [s["date"] for s in self.get(client, DAY).json()] == [DAY]
        assert [s["date"] for s in self.get(client, EVE, DAY).json()] == [EVE, DAY]
        assert self.get(client, "2026-11-20").json() == []

    def test_from_is_required(self, client, desk):
        assert client.get("/api/freelance/spans").status_code == 422
