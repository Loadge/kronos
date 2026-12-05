"""Projects, tasks and their time, through the API.

The spans of ``TestTwoTasksInParallel`` are counted by hand in the comments (minutes on a clock
face, no formula of the app). The clock is fixed with ``app.services.clock.FIXED_NOW``, the same
switch the browser tests use, so "now" is whatever each step says it is.
"""

from __future__ import annotations

import csv
import io

import app.services.clock as clock
import pytest


def at(monkeypatch, moment: str) -> None:
    """Fix the app's clock: ``moment`` is local wall time (Europe/Madrid, UTC+1 in December)."""
    monkeypatch.setattr(clock, "FIXED_NOW", f"{moment}:00+01:00")


@pytest.fixture
def desk(client, monkeypatch):
    """A source in euros, a project that counts the machine (minimum 4 h, target 6 h) and two
    open tasks. The clock starts on the evening of 2 December."""
    at(monkeypatch, "2026-12-02T19:00")
    source = client.post(
        "/api/freelance/sources", json={"name": "Northwind", "hourly_rate": 50, "currency": "EUR"}
    ).json()["id"]
    project = client.post(
        "/api/freelance/projects",
        json={
            "source_id": source,
            "name": "Reviews",
            "rule": {
                "valid_from": "2026-12-01",
                "counts_machine": True,
                "min_hours": 4,
                "target_hours": 6,
            },
        },
    )
    assert project.status_code == 201, project.text
    pid = project.json()["id"]
    a = client.post(
        "/api/freelance/tasks",
        json={"project_id": pid, "name": "task A", "started_at": "2026-01-01T00:00"},
    )
    b = client.post(
        "/api/freelance/tasks",
        json={"project_id": pid, "name": "task B", "started_at": "2026-01-01T00:00"},
    )
    assert a.status_code == 201 and b.status_code == 201
    return {"source": source, "project": pid, "a": a.json()["id"], "b": b.json()["id"]}


def post(client, path: str, body: dict | None = None, status: int = 200) -> dict:
    r = client.post(f"/api/freelance{path}", json=body or {})
    assert r.status_code == status, r.text
    return r.json()


def task(client, task_id: int) -> dict:
    r = client.get(f"/api/freelance/tasks/{task_id}")
    assert r.status_code == 200, r.text
    return r.json()


def figures(t: dict) -> tuple[int, int, int]:
    return t["my_minutes"], t["machine_minutes"], t["task_minutes"]


def work(client, task_id: int, start: str, end: str) -> None:
    """I am on the task from ``start`` to ``end`` (both on 2 December)."""
    post(client, f"/tasks/{task_id}/here", {"at": f"2026-12-02T{start}"})
    post(client, "/timer/stop", {"at": f"2026-12-02T{end}"})


class TestTwoTasksInParallel:
    def test_the_evening_counted_by_hand(self, client, desk, monkeypatch):
        a, b = desk["a"], desk["b"]
        at(monkeypatch, "2026-12-02T22:05")
        # Four stretches of mine on task A: 9 + 4 + 14 + 2 = 29 minutes.
        work(client, a, "19:07", "19:16")
        work(client, a, "19:39", "19:43")
        work(client, a, "19:48", "20:02")
        work(client, a, "20:13", "20:15")
        # Its machine starts at 20:28 and is still running at 22:05: 32 + 60 + 5 = 97 minutes.
        post(client, f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:28"}, status=201)
        # Meanwhile I work on task B from 21:25 to 22:05 (40 minutes), and its machine starts.
        work(client, b, "21:25", "22:05")
        post(client, f"/tasks/{b}/machine/start", {"at": "2026-12-02T22:05"}, status=201)

        ta, tb = task(client, a), task(client, b)
        assert figures(ta) == (29, 97, 126)
        assert (ta["left_to_min"], ta["left_to_target"]) == (240 - 126, 360 - 126)
        assert ta["under_minimum"] is True and ta["machine_running"] is True
        assert figures(tb) == (40, 0, 40)

        # My clock of the day is my blocks and nothing else: 29 + 40 = 69 minutes, less than the
        # 126 + 40 = 166 the two tasks add up to.
        blocks = client.get("/api/freelance/blocks?from=2026-12-02&to=2026-12-02").json()
        assert sum(x["minutes"] for x in blocks) == 69
        assert {x["task_name"] for x in blocks} == {"task A", "task B"}
        assert all(
            x["rate"] == 50 and x["amount"] == round(50 * x["minutes"] / 60, 2) for x in blocks
        )

    def test_midnight_overlaps_and_the_end_of_a_machine(self, client, desk, monkeypatch):
        a, b = desk["a"], desk["b"]
        at(monkeypatch, "2026-12-02T22:05")
        work(client, a, "19:07", "19:16")
        work(client, a, "19:39", "19:43")
        work(client, a, "19:48", "20:02")
        work(client, a, "20:13", "20:15")
        post(client, f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:28"}, status=201)
        work(client, b, "21:25", "22:05")
        post(client, f"/tasks/{b}/machine/start", {"at": "2026-12-02T22:05"}, status=201)

        # I go back to A at 23:10 and move to B at 00:40: A's time becomes two blocks, cut at
        # midnight (23:10-23:59 is 49 minutes, 00:00-00:40 is 40).
        at(monkeypatch, "2026-12-03T00:40")
        post(client, f"/tasks/{a}/here", {"at": "2026-12-02T23:10"})
        post(client, f"/tasks/{b}/here")
        cut = [
            (x["date"], x["start_time"], x["end_time"], x["minutes"])
            for x in task(client, a)["blocks"][-2:]
        ]
        assert cut == [("2026-12-02", "23:10", "23:59", 49), ("2026-12-03", "00:00", "00:40", 40)]

        # At 03:00 the download of A's turn says its last file was written at 01:12.
        at(monkeypatch, "2026-12-03T03:00")
        ended = post(
            client, f"/tasks/{a}/machine/end", {"source": "file", "at": "2026-12-03T01:12"}
        )
        assert (ended["end_source"], ended["running"]) == ("file", False)
        assert ended["noticed_at"] == "2026-12-03T03:00:00"
        # A's machine: 20:28 to midnight is 212 minutes, midnight to 01:12 is 72: 284.
        # Mine on A: 29 + 49 + 40 = 118, and the last 89 fall inside the machine's span.
        # The task: 29 before the machine started, plus its 284 = 313. Over 4 h, 47 short of 6 h.
        ta = task(client, a)
        assert figures(ta) == (118, 284, 313)
        assert (ta["left_to_min"], ta["left_to_target"], ta["under_minimum"]) == (0, 47, False)

        # B at 03:00: my block of 40 plus my running time since 00:40 (140) = 180. Its machine
        # has run from 22:05 (295 minutes) and covers my running time, so the task is 40 + 295.
        tb = task(client, b)
        assert figures(tb) == (180, 295, 335)
        assert tb["running_since"] == "2026-12-03T00:40:00"

        # Nobody saw B's machine running, so it cannot end "where it was last seen".
        r = client.post(f"/api/freelance/tasks/{b}/machine/end", json={"source": "seen"})
        assert r.status_code == 422
        post(client, f"/tasks/{b}/machine/seen", {"at": "2026-12-03T02:00"})
        post(client, f"/tasks/{b}/machine/end", {"source": "seen"})
        # I notice I left B at 01:00: my time on it is 40 + 20 = 60. Its machine now ends at
        # 02:00 (235 minutes from 22:05), and my 20 minutes fall inside: 40 + 235 = 275.
        stopped = post(client, "/timer/stop", {"at": "2026-12-03T01:00"})
        assert [(x["start_time"], x["end_time"], x["minutes"]) for x in stopped["blocks"]] == [
            ("00:40", "01:00", 20)
        ]
        assert figures(task(client, b)) == (60, 235, 275)
        assert client.get("/api/freelance/timer").json() is None

    def test_the_log_lists_every_span_in_order(self, client, desk, monkeypatch):
        a = desk["a"]
        at(monkeypatch, "2026-12-02T22:05")
        work(client, a, "19:07", "19:16")
        post(client, f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:28", "label": "1A"}, 201)
        post(client, f"/tasks/{a}/here", {"at": "2026-12-02T21:00"})
        rows = client.get(f"/api/freelance/tasks/{a}/log").json()
        assert [(r["kind"], r["start"][11:16], r["minutes"], r["running"]) for r in rows] == [
            ("me", "19:07", 9, False),
            ("machine", "20:28", 97, True),
            ("me", "21:00", 65, True),
        ]
        assert rows[1]["label"] == "1A" and rows[1]["end"] is None


class TestMyRunningTime:
    def test_here_on_another_task_leaves_the_first(self, client, desk, monkeypatch):
        at(monkeypatch, "2026-12-02T19:30")
        post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-02T19:00"})
        timer = client.get("/api/freelance/timer").json()
        assert (timer["task_name"], timer["minutes"]) == ("task A", 30)
        post(client, f"/tasks/{desk['b']}/here")
        assert task(client, desk["a"])["blocks"][0]["minutes"] == 30
        assert client.get("/api/freelance/timer").json()["task_name"] == "task B"

    def test_here_twice_changes_nothing(self, client, desk, monkeypatch):
        at(monkeypatch, "2026-12-02T19:30")
        post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-02T19:00"})
        again = post(client, f"/tasks/{desk['a']}/here")
        assert again["running_since"] == "2026-12-02T19:00:00" and again["blocks"] == []

    def test_running_time_is_no_block_until_it_stops(self, client, desk, monkeypatch):
        at(monkeypatch, "2026-12-02T21:00")
        post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-02T19:00"})
        assert client.get("/api/freelance/blocks").json() == []
        assert task(client, desk["a"])["my_minutes"] == 120

    def test_stopping_in_the_same_minute_makes_no_block(self, client, desk):
        post(client, f"/tasks/{desk['a']}/here")
        assert post(client, "/timer/stop")["blocks"] == []
        assert client.get("/api/freelance/blocks").json() == []

    def test_refusals(self, client, desk, monkeypatch):
        at(monkeypatch, "2026-12-02T19:30")
        assert client.post("/api/freelance/timer/stop", json={}).status_code == 409
        future = client.post(
            f"/api/freelance/tasks/{desk['a']}/here", json={"at": "2026-12-02T19:40"}
        )
        assert future.status_code == 422 and "not happened yet" in future.text
        post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-02T19:10"})
        early = client.post("/api/freelance/timer/stop", json={"at": "2026-12-02T19:05"})
        assert early.status_code == 422 and "cannot stop before" in early.text
        assert client.post("/api/freelance/tasks/999/here", json={}).status_code == 404

    def test_a_moment_with_a_zone_is_moved_to_the_app_clock(self, client, desk, monkeypatch):
        at(monkeypatch, "2026-12-02T19:30")
        # 18:10 UTC is 19:10 in Madrid.
        t = post(client, f"/tasks/{desk['a']}/here", {"at": "2026-12-02T18:10:45Z"})
        assert t["running_since"] == "2026-12-02T19:10:00"


class TestTheMachine:
    def test_two_machines_need_their_labels(self, client, desk, monkeypatch):
        a = desk["a"]
        at(monkeypatch, "2026-12-02T22:00")
        post(client, f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:00", "label": "A"}, 201)
        post(client, f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:30", "label": "B"}, 201)
        twice = client.post(f"/api/freelance/tasks/{a}/machine/start", json={"label": "A"})
        assert twice.status_code == 409
        unnamed = client.post(f"/api/freelance/tasks/{a}/machine/end", json={})
        assert unnamed.status_code == 409 and "say which" in unnamed.text
        post(client, f"/tasks/{a}/machine/end?label=A", {"at": "2026-12-02T21:00"})
        # A ran 20:00-21:00 and B still runs from 20:30: joined, 20:00 to 22:00 is 120 minutes.
        assert task(client, a)["machine_minutes"] == 120

    def test_a_span_is_corrected_and_deleted_afterwards(self, client, desk, monkeypatch):
        a = desk["a"]
        at(monkeypatch, "2026-12-02T22:00")
        span = post(client, f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:00"}, 201)
        fixed = client.put(
            f"/api/freelance/machine-spans/{span['id']}",
            json={
                "started_at": "2026-12-02T20:10",
                "ended_at": "2026-12-02T21:40",
                "end_source": "typed",
            },
        )
        assert fixed.status_code == 200 and fixed.json()["minutes"] == 90
        half = client.put(
            f"/api/freelance/machine-spans/{span['id']}",
            json={"started_at": "2026-12-02T20:10", "ended_at": "2026-12-02T21:40"},
        )
        assert half.status_code == 422
        assert client.delete(f"/api/freelance/machine-spans/{span['id']}").status_code == 204
        assert task(client, a)["machine_spans"] == []

    def test_a_machine_that_does_not_count_is_still_reported(self, client, desk, monkeypatch):
        a = desk["a"]
        at(monkeypatch, "2026-12-02T22:00")
        work(client, a, "19:00", "19:30")
        post(client, f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:00"}, 201)
        post(
            client,
            f"/projects/{desk['project']}/rules",
            {"valid_from": "2026-12-02", "counts_machine": False, "min_hours": 1},
        )
        t = task(client, a)
        assert figures(t) == (30, 120, 30)
        assert (t["counts_machine"], t["left_to_min"], t["target_hours"]) == (False, 30, None)

    def test_seen_and_end_refuse_what_cannot_be(self, client, desk, monkeypatch):
        a = desk["a"]
        at(monkeypatch, "2026-12-02T22:00")
        assert client.post(f"/api/freelance/tasks/{a}/machine/seen", json={}).status_code == 409
        post(client, f"/tasks/{a}/machine/start", {"at": "2026-12-02T20:00"}, 201)
        before = client.post(
            f"/api/freelance/tasks/{a}/machine/seen", json={"at": "2026-12-02T19:00"}
        )
        assert before.status_code == 422
        no_time = client.post(f"/api/freelance/tasks/{a}/machine/end", json={"source": "file"})
        assert no_time.status_code == 422
        early = client.post(
            f"/api/freelance/tasks/{a}/machine/end", json={"at": "2026-12-02T19:59"}
        )
        assert early.status_code == 422


class TestWhatHappensToATask:
    def test_submit_stops_my_time_and_warns_under_the_minimum(self, client, desk, monkeypatch):
        a = desk["a"]
        at(monkeypatch, "2026-12-02T19:30")
        post(client, f"/tasks/{a}/here", {"at": "2026-12-02T19:00"})
        t = post(client, f"/tasks/{a}/submit")
        assert (t["state"], t["submitted_on"]) == ("submitted", "2026-12-02")
        assert t["under_minimum"] is True and t["running_since"] is None
        assert [x["minutes"] for x in t["blocks"]] == [30]
        assert client.post(f"/api/freelance/tasks/{a}/submit", json={}).status_code == 409
        assert client.post(f"/api/freelance/tasks/{a}/here", json={}).status_code == 409

    def test_a_running_machine_blocks_the_submit(self, client, desk):
        a = desk["a"]
        post(client, f"/tasks/{a}/machine/start", status=201)
        r = client.post(f"/api/freelance/tasks/{a}/submit", json={})
        assert r.status_code == 409 and "end it first" in r.text

    def test_verdicts_and_one_step_back(self, client, desk, monkeypatch):
        a, b = desk["a"], desk["b"]
        at(monkeypatch, "2026-12-08T12:00")
        r = client.post(f"/api/freelance/tasks/{a}/verdict", json={"verdict": "accepted"})
        assert r.status_code == 409 and "not been submitted" in r.text
        post(client, f"/tasks/{a}/submit", {"on": "2026-12-04"})
        t = post(client, f"/tasks/{a}/verdict", {"verdict": "rejected", "on": "2026-12-06"})
        assert (t["state"], t["verdict_on"]) == ("rejected", "2026-12-06")
        assert post(client, f"/tasks/{a}/reopen")["state"] == "submitted"
        assert post(client, f"/tasks/{a}/reopen")["state"] == "open"
        assert client.post(f"/api/freelance/tasks/{a}/reopen", json={}).status_code == 409
        assert post(client, f"/tasks/{b}/verdict", {"verdict": "given_up"})["state"] == "given_up"

    def test_a_task_keeps_the_rule_of_the_day_it_was_submitted(self, client, desk, monkeypatch):
        a, b = desk["a"], desk["b"]
        at(monkeypatch, "2026-12-02T22:00")
        for t in (a, b):
            work(client, t, "19:00" if t == a else "20:00", "19:30" if t == a else "20:30")
            post(client, f"/tasks/{t}/machine/start", {"at": "2026-12-02T21:00"}, 201)
            post(client, f"/tasks/{t}/machine/end", {"at": "2026-12-02T22:00"})
        # From 10 December the client stops counting the machine.
        post(
            client,
            f"/projects/{desk['project']}/rules",
            {"valid_from": "2026-12-10", "counts_machine": False, "min_hours": 1},
        )
        at(monkeypatch, "2026-12-12T12:00")
        post(client, f"/tasks/{a}/submit", {"on": "2026-12-05"})
        post(client, f"/tasks/{b}/submit", {"on": "2026-12-11"})
        assert figures(task(client, a)) == (30, 60, 90)  # the old rule: mine plus the machine
        assert figures(task(client, b)) == (30, 60, 30)  # the new one: mine only
        assert task(client, b)["min_hours"] == 1

    def test_the_list_filters_by_state(self, client, desk):
        post(client, f"/tasks/{desk['a']}/submit")
        post(client, f"/tasks/{desk['a']}/verdict", {"verdict": "accepted"})

        def names(state: str) -> list[str]:
            got = client.get(f"/api/freelance/tasks?state={state}").json()
            return [t["name"] for t in got]

        assert names("active") == ["task B"]
        assert names("closed") == ["task A"]
        assert names("all") == ["task A", "task B"]
        assert client.get("/api/freelance/tasks?state=nonsense").status_code == 422


class TestProjectsAndRules:
    def test_a_project_starts_with_a_plain_rule(self, client, desk, monkeypatch):
        at(monkeypatch, "2026-12-02T19:00")
        p = post(client, "/projects", {"source_id": desk["source"], "name": "Audits"}, 201)
        (rule,) = p["rules"]
        assert (rule["valid_from"], rule["counts_machine"], rule["min_hours"]) == (
            "2026-12-02",
            False,
            None,
        )
        assert p["source_name"] == "Northwind" and p["tasks"] == 0

    def test_a_rule_of_the_same_day_is_rewritten_and_another_day_is_added(self, client, desk):
        pid = desk["project"]
        p = post(client, f"/projects/{pid}/rules", {"valid_from": "2026-12-01", "min_hours": 2})
        assert [(r["valid_from"], r["min_hours"]) for r in p["rules"]] == [("2026-12-01", 2)]
        p = post(client, f"/projects/{pid}/rules", {"valid_from": "2026-12-15", "min_hours": 3})
        assert [r["valid_from"] for r in p["rules"]] == ["2026-12-01", "2026-12-15"]
        first = p["rules"][0]["id"]
        assert client.delete(f"/api/freelance/projects/{pid}/rules/{first}").status_code == 200
        last = client.get("/api/freelance/projects").json()[0]["rules"][0]["id"]
        only = client.delete(f"/api/freelance/projects/{pid}/rules/{last}")
        assert only.status_code == 409

    def test_names_do_not_repeat_and_hours_make_sense(self, client, desk):
        twin = client.post(
            "/api/freelance/projects", json={"source_id": desk["source"], "name": "reviews"}
        )
        assert twin.status_code == 409
        twin = client.post(
            "/api/freelance/tasks", json={"project_id": desk["project"], "name": "TASK A"}
        )
        assert twin.status_code == 409
        upside_down = client.post(
            f"/api/freelance/projects/{desk['project']}/rules",
            json={"valid_from": "2026-12-20", "min_hours": 6, "target_hours": 4},
        )
        assert upside_down.status_code == 422
        unknown = client.post("/api/freelance/projects", json={"source_id": 999, "name": "X"})
        assert unknown.status_code == 422

    def test_what_holds_time_is_not_deleted(self, client, desk, monkeypatch):
        a, b = desk["a"], desk["b"]
        at(monkeypatch, "2026-12-02T22:00")
        work(client, a, "19:00", "19:30")
        post(client, f"/tasks/{b}/machine/start", {"at": "2026-12-02T20:00"}, 201)
        assert client.delete(f"/api/freelance/tasks/{a}").status_code == 409
        assert client.delete(f"/api/freelance/tasks/{b}").status_code == 409
        assert client.delete(f"/api/freelance/projects/{desk['project']}").status_code == 409
        assert client.delete(f"/api/freelance/sources/{desk['source']}").status_code == 409
        archived = client.put(f"/api/freelance/projects/{desk['project']}", json={"archived": True})
        assert archived.status_code == 200 and archived.json()["archived"] is True

    def test_a_source_with_only_machine_time_is_not_deleted(self, client, desk):
        post(client, f"/tasks/{desk['a']}/machine/start", status=201)
        r = client.delete(f"/api/freelance/sources/{desk['source']}")
        assert r.status_code == 409 and "machine time" in r.text

    def test_empty_ones_go_with_my_running_time(self, client, desk):
        post(client, f"/tasks/{desk['a']}/here")
        assert client.delete(f"/api/freelance/tasks/{desk['a']}").status_code == 204
        assert client.get("/api/freelance/timer").json() is None
        post(client, f"/tasks/{desk['b']}/here")
        assert client.delete(f"/api/freelance/sources/{desk['source']}").status_code == 204
        assert client.get("/api/freelance/projects").json() == []
        assert client.get("/api/freelance/tasks?state=all").json() == []
        assert client.get("/api/freelance/timer").json() is None


class TestBlocksCarryTheirTask:
    def test_a_block_typed_by_hand_takes_a_task_of_its_source(self, client, desk):
        other = client.post(
            "/api/freelance/sources", json={"name": "Other", "hourly_rate": 10, "currency": "EUR"}
        ).json()["id"]
        body = {"date": "2026-12-02", "source_id": desk["source"], "hours": 1.5}
        made = client.post("/api/freelance/blocks", json={**body, "task_id": desk["a"]})
        assert made.status_code == 201
        assert (made.json()["task_name"], made.json()["project_name"]) == ("task A", "Reviews")
        # A block entered as hours has no place on the clock: its minutes are added as they are.
        assert figures(task(client, desk["a"])) == (90, 0, 90)
        wrong = client.post(
            "/api/freelance/blocks", json={**body, "source_id": other, "task_id": desk["a"]}
        )
        assert wrong.status_code == 422 and "another income source" in wrong.text
        ghost = client.post("/api/freelance/blocks", json={**body, "task_id": 999})
        assert ghost.status_code == 422

    def test_editing_a_block_keeps_its_task_unless_the_body_names_one(self, client, desk):
        other = client.post(
            "/api/freelance/sources", json={"name": "Other", "hourly_rate": 10, "currency": "EUR"}
        ).json()["id"]
        body = {"date": "2026-12-02", "source_id": desk["source"], "hours": 1.5}
        block = client.post("/api/freelance/blocks", json={**body, "task_id": desk["a"]}).json()
        url = f"/api/freelance/blocks/{block['id']}"
        # The form of today sends no task_id: the block stays on its task, with its new hours.
        kept = client.put(url, json={**body, "hours": 2})
        assert kept.status_code == 200 and kept.json()["task_id"] == desk["a"]
        assert task(client, desk["a"])["my_minutes"] == 120
        # The same form cannot carry it to another source in silence.
        moved = client.put(url, json={**body, "source_id": other})
        assert moved.status_code == 422 and "take it off the task" in moved.text
        assert client.get(url).json()["source_id"] == desk["source"]
        # Naming the task moves it; null takes it off, and then the source can change.
        to_b = client.put(url, json={**body, "task_id": desk["b"]})
        assert to_b.status_code == 200 and to_b.json()["task_name"] == "task B"
        off = client.put(url, json={**body, "source_id": other, "task_id": None})
        assert off.status_code == 200 and off.json()["task_id"] is None
        assert task(client, desk["b"])["my_minutes"] == 0

    def test_a_block_without_a_task_is_what_it_always_was(self, client, desk):
        made = client.post(
            "/api/freelance/blocks",
            json={"date": "2026-12-02", "source_id": desk["source"], "hours": 2},
        ).json()
        assert (made["task_id"], made["task_name"], made["project_name"]) == (None, None, None)
        assert made["amount"] == 100.0

    def test_the_csv_names_project_and_task(self, client, desk, monkeypatch):
        at(monkeypatch, "2026-12-02T22:00")
        work(client, desk["a"], "19:00", "19:30")
        client.post(
            "/api/freelance/blocks",
            json={"date": "2026-12-02", "source_id": desk["source"], "hours": 1},
        )
        rows = list(csv.DictReader(io.StringIO(client.get("/api/freelance/export.csv").text)))
        assert [(r["hours"], r["project"], r["task"]) for r in rows] == [
            ("0.50", "Reviews", "task A"),
            ("1.00", "", ""),
        ]


class TestTheDataWipe:
    def _with_everything(self, client, desk, monkeypatch) -> None:
        at(monkeypatch, "2026-12-02T22:00")
        work(client, desk["a"], "19:00", "19:30")
        post(client, f"/tasks/{desk['a']}/machine/start", {"at": "2026-12-02T20:00"}, 201)
        post(client, f"/tasks/{desk['b']}/here", {"at": "2026-12-02T21:00"})

    def test_wiping_the_data_takes_the_tasks_and_keeps_the_projects(
        self, client, desk, monkeypatch
    ):
        self._with_everything(client, desk, monkeypatch)
        r = client.delete("/api/data")
        assert r.status_code == 200 and r.json()["deleted_blocks"] == 1
        assert client.get("/api/freelance/tasks?state=all").json() == []
        assert client.get("/api/freelance/timer").json() is None
        assert client.get("/api/freelance/blocks").json() == []
        backup = client.get("/api/backup").json()
        assert backup["freelance_machine_spans"] == [] and backup["freelance_tasks"] == []
        assert [p["name"] for p in client.get("/api/freelance/projects").json()] == ["Reviews"]

    def test_seeding_over_tasks_leaves_none_behind(self, client, desk, monkeypatch):
        self._with_everything(client, desk, monkeypatch)
        assert client.post("/api/data/seed").status_code == 200
        assert client.get("/api/freelance/tasks?state=all").json() == []
        assert client.get("/api/freelance/timer").json() is None
        assert all(b["task_id"] is None for b in client.get("/api/freelance/blocks").json())
