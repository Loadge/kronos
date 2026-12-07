"""Correcting when a submitted task was submitted: ``PUT /tasks/{id}`` with ``submitted_at``.

The clock says Friday 4 December 2026, 12:00. Task A began on 1 December and has one block of
mine, 09:00 to 11:00 on 2 December, and a machine span that ends at 11:30 the same day; it was
submitted on 3 December at 18:00. So it cannot be moved to before 11:30 on 2 December.
"""

from __future__ import annotations

import app.services.clock as clock
import pytest

from tests.api.test_task_pay import PER_TASK

NOW = "2026-12-04T12:00"


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(clock, "FIXED_NOW", f"{NOW}:00+01:00")


def _post(client, path, body, status=200):
    r = client.post(f"/api/freelance{path}", json=body)
    assert r.status_code == status, r.text
    return r.json()


def _put(client, task, body):
    return client.put(f"/api/freelance/tasks/{task}", json=body)


def _get(client, task):
    return client.get(f"/api/freelance/tasks/{task}").json()


def _desk(client, **rule):
    n = _post(client, "/sources", {"name": "Northwind", "hourly_rate": 60, "currency": "EUR"}, 201)
    rule = {"valid_from": "2026-12-01", **rule}
    p = _post(client, "/projects", {"source_id": n["id"], "name": "Reviews", "rule": rule}, 201)
    t = _post(
        client,
        "/tasks",
        {"project_id": p["id"], "name": "task A", "started_at": "2026-12-01T00:00"},
        201,
    )["id"]
    block = {
        "date": "2026-12-02",
        "source_id": n["id"],
        "start_time": "09:00",
        "end_time": "11:00",
        "task_id": t,
    }
    _post(client, "/blocks", block, 201)
    span = {"started_at": "2026-12-02T10:30", "ended_at": "2026-12-02T11:30"}
    _post(client, f"/tasks/{t}/machine-spans", span, 201)
    return t


@pytest.fixture
def submitted(client):
    t = _desk(client)
    _post(client, f"/tasks/{t}/submit", {"at": "2026-12-03T18:00"})
    return t


def _refused(r, words, status=422):
    assert r.status_code == status, r.text
    assert words in r.json()["detail"], r.json()["detail"]


class TestMovingTheSubmission:
    def test_later(self, client, submitted):
        r = _put(client, submitted, {"submitted_at": "2026-12-04T09:15"})
        assert r.status_code == 200, r.text
        assert r.json()["submitted_at"] == "2026-12-04T09:15:00"
        assert r.json()["submitted_on"] == "2026-12-04"

    def test_earlier_down_to_the_end_of_the_last_span(self, client, submitted):
        r = _put(client, submitted, {"submitted_at": "2026-12-02T11:30"})
        assert r.status_code == 200, r.text
        got = _get(client, submitted)
        assert got["submitted_at"] == "2026-12-02T11:30:00"
        assert got["submitted_on"] == "2026-12-02"

    def test_before_the_last_span_ends_is_refused(self, client, submitted):
        r = _put(client, submitted, {"submitted_at": "2026-12-02T11:29"})
        _refused(r, "'task A' has time until 2026-12-02 11:30: it cannot be submitted before that")
        assert _get(client, submitted)["submitted_at"] == "2026-12-03T18:00:00"

    def test_before_the_start_is_refused(self, client):
        _desk(client)
        t = _post(
            client,
            "/tasks",
            {
                "project_id": _desk_project(client),
                "name": "task B",
                "started_at": "2026-12-03T00:00",
            },
            201,
        )["id"]
        _post(client, f"/tasks/{t}/submit", {"at": "2026-12-03T08:00"})
        r = _put(client, t, {"submitted_at": "2026-12-02T23:00"})
        _refused(r, "'task B' starts at 2026-12-03 00:00: it cannot be submitted before that")

    def test_in_the_future_is_refused(self, client, submitted):
        r = _put(client, submitted, {"submitted_at": "2026-12-04T12:03"})
        _refused(r, "2026-12-04T12:03 has not happened yet")
        assert _get(client, submitted)["submitted_at"] == "2026-12-03T18:00:00"

    def test_a_little_ahead_of_the_clock_is_allowed(self, client, submitted):
        assert _put(client, submitted, {"submitted_at": "2026-12-04T12:02"}).status_code == 200

    def test_an_open_task_is_a_409(self, client):
        t = _desk(client)
        r = _put(client, t, {"submitted_at": "2026-12-03T18:00"})
        _refused(r, "'task A' has not been submitted", status=409)
        assert _get(client, t)["submitted_at"] is None

    def test_with_a_verdict_it_moves_and_the_verdict_stays(self, client, submitted):
        _post(client, f"/tasks/{submitted}/verdict", {"verdict": "accepted", "on": "2026-12-04"})
        r = _put(client, submitted, {"submitted_at": "2026-12-03T20:00"})
        assert r.status_code == 200, r.text
        got = _get(client, submitted)
        assert got["submitted_at"] == "2026-12-03T20:00:00"
        assert (got["verdict"], got["verdict_on"]) == ("accepted", "2026-12-04")

    def test_the_same_moment_changes_nothing(self, client, submitted):
        assert _put(client, submitted, {"submitted_at": "2026-12-03T18:00"}).status_code == 200

    def test_nothing_to_change_is_still_refused(self, client, submitted):
        r = _put(client, submitted, {})
        assert r.status_code == 422
        assert "a submitted_at" in r.text


def _desk_project(client) -> int:
    return client.get("/api/freelance/projects").json()[0]["id"]


class TestStartAndSubmissionTogether:
    def test_a_start_past_what_is_written_is_refused_even_with_a_new_submission(
        self, client, submitted
    ):
        r = _put(
            client,
            submitted,
            {"started_at": "2026-12-02T11:30", "submitted_at": "2026-12-04T10:00"},
        )
        # the block begins 09:00 on 2 December: the start cannot pass it
        _refused(r, "has time from 2026-12-02 09:00: it cannot start after that")

    def test_both_move_earlier_in_one_call(self, client, submitted):
        r = _put(
            client,
            submitted,
            {"started_at": "2026-11-30T08:00", "submitted_at": "2026-12-02T12:00"},
        )
        assert r.status_code == 200, r.text
        got = _get(client, submitted)
        assert got["started_at"] == "2026-11-30T08:00:00"
        assert got["submitted_at"] == "2026-12-02T12:00:00"

    def test_a_start_after_the_new_submission_is_refused(self, client):
        t = _desk(client)
        # an open task here: no blocks in the way of a late start
        p = _desk_project(client)
        free = _post(
            client,
            "/tasks",
            {"project_id": p, "name": "task C", "started_at": "2026-12-01T00:00"},
            201,
        )["id"]
        _post(client, f"/tasks/{free}/submit", {"at": "2026-12-03T10:00"})
        r = _put(
            client, free, {"started_at": "2026-12-03T09:00", "submitted_at": "2026-12-03T08:00"}
        )
        _refused(r, "'task C' starts at 2026-12-03 09:00: it cannot be submitted before that")
        got = _get(client, free)
        assert got["started_at"] == "2026-12-01T00:00:00"
        assert got["submitted_at"] == "2026-12-03T10:00:00"
        assert t  # the desk's own task is untouched

    def test_a_start_after_the_old_submission_with_a_later_one(self, client):
        _desk(client)
        p = _desk_project(client)
        free = _post(
            client,
            "/tasks",
            {"project_id": p, "name": "task C", "started_at": "2026-12-01T00:00"},
            201,
        )["id"]
        _post(client, f"/tasks/{free}/submit", {"at": "2026-12-03T10:00"})
        r = _put(
            client, free, {"started_at": "2026-12-03T11:00", "submitted_at": "2026-12-03T12:00"}
        )
        assert r.status_code == 200, r.text
        got = _get(client, free)
        assert got["started_at"] == "2026-12-03T11:00:00"
        assert got["submitted_at"] == "2026-12-03T12:00:00"


class TestPayPerTask:
    def test_the_submit_event_follows_the_new_day(self, client):
        t = _desk(client, **PER_TASK)
        _post(client, f"/tasks/{t}/submit", {"at": "2026-12-03T18:00"})
        events = _get(client, t)["pay"]["events"]
        assert [(e["date"], e["kind"], e["amount"]) for e in events] == [
            ("2026-12-03", "submit", 100.0)
        ]
        assert _put(client, t, {"submitted_at": "2026-12-04T09:00"}).status_code == 200
        events = _get(client, t)["pay"]["events"]
        assert [(e["date"], e["kind"], e["amount"]) for e in events] == [
            ("2026-12-04", "submit", 100.0)
        ]
