"""Projects, tasks and money blocks through the API.

A source in USD at $95/h, every block given its own `fx_rate` (1.25) so that no rate is ever asked
for; the one lookup that still happens (a euro payout turned back into dollars) is stubbed. Anchors
A to D are worked by hand in the contract of the unit: the figures here are the hand's, not the
code's.
"""

from __future__ import annotations

import app.services.currencies as currencies
import pytest

from tests.api.payout_setup import post as post_payout

MON = "2026-03-02"  # the week of every anchor
FX = 1.25


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def rate_for(currency, on):
        per_eur = 1.0 if currency == "EUR" else FX
        return {
            "available": True,
            "per_eur": per_eur,
            "source": "ECB",
            "date": on.isoformat(),
            "stale": False,
            "error": None,
        }

    monkeypatch.setattr(currencies, "rate_for", rate_for)


def _ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def _source(client, name="Studio", rate=95.0, currency="USD") -> int:
    r = client.post(
        "/api/freelance/sources", json={"name": name, "hourly_rate": rate, "currency": currency}
    )
    return _ok(r, 201)["id"]


def _project(client, source_id, name="P", pay_mode="blocks", **extra) -> dict:
    body = {"source_id": source_id, "name": name, "pay_mode": pay_mode, **extra}
    return _ok(client.post("/api/freelance/projects", json=body), 201)


def _task(client, project_id, name="T") -> dict:
    r = client.post(f"/api/freelance/projects/{project_id}/tasks", json={"name": name})
    return _ok(r, 201)


def _block(client, source_id, day=MON, hours=None, expect=201, **extra):
    body = {"date": day, "source_id": source_id, "fx_rate": FX, **extra}
    if hours is not None:
        body["hours"] = hours
    r = client.post("/api/freelance/blocks", json=body)
    return _ok(r, expect) if expect else r


def _money(client, source_id, amount, **extra):
    return _block(client, source_id, kind="money", amount=amount, **extra)


def _projects(client, **params) -> dict[str, dict]:
    rows = _ok(client.get("/api/freelance/projects", params=params))
    return {p["name"]: p for p in rows}


@pytest.fixture
def anchors(client):
    """The set-up of the contract and the five blocks of anchor A."""
    src = _source(client)
    p1 = _project(
        client,
        src,
        "P1",
        min_hours=4,
        target_hours=6,
        shortcuts=[{"label": "Finished", "amount": 100}, {"label": "Accepted", "amount": 400}],
    )
    t1 = _task(client, p1["id"], "T1")
    p2 = _project(client, src, "P2", pay_mode="hourly", hourly_rate=100)
    blocks = {
        "time_t1": _block(client, src, hours=2, task_id=t1["id"]),
        "finished": _money(client, src, 100, task_id=t1["id"], label="Finished"),
        "time_p2": _block(client, src, hours=1.5, project_id=p2["id"]),
        "accepted": _money(client, src, 400, task_id=t1["id"], label="Accepted"),
        "plain": _block(client, src, hours=1),
    }
    return dict(src=src, p1=p1, t1=t1, p2=p2, blocks=blocks)


class TestAnchorA:
    def test_a_time_block_on_a_task_of_a_blocks_project_bills_nothing(self, anchors):
        b = anchors["blocks"]["time_t1"]
        assert (b["rate"], b["amount"], b["amount_eur"]) == (0.0, 0.0, 0.0)
        assert (b["project_id"], b["task_id"], b["kind"]) == (
            anchors["p1"]["id"],
            anchors["t1"]["id"],
            "time",
        )
        assert (b["project_name"], b["task_name"]) == ("P1", "T1")

    def test_a_money_block_is_its_amount_and_no_time(self, anchors):
        b = anchors["blocks"]["finished"]
        assert (b["minutes"], b["hours"], b["rate"]) == (0, 0.0, 0.0)
        assert (b["amount"], b["amount_eur"], b["fx_rate"]) == (100.0, 80.0, FX)
        assert (b["kind"], b["label"], b["currency"]) == ("money", "Finished", "USD")
        assert anchors["blocks"]["accepted"]["amount_eur"] == 320.0

    def test_an_hourly_project_bills_its_own_rate(self, anchors):
        b = anchors["blocks"]["time_p2"]
        assert (b["rate"], b["amount"], b["amount_eur"]) == (100.0, 150.0, 120.0)

    def test_a_block_with_no_project_bills_the_sources_rate(self, anchors):
        b = anchors["blocks"]["plain"]
        assert (b["rate"], b["amount_eur"], b["project_id"], b["kind"]) == (
            95.0,
            76.0,
            None,
            "time",
        )


class TestAnchorB:
    def test_totals_of_projects_and_tasks(self, client, anchors):
        by_name = _projects(client)
        p1, p2 = by_name["P1"], by_name["P2"]
        t1 = p1["tasks"][0]
        for row in (t1, p1):
            assert row["minutes"] == 120 and row["hours"] == 2.0
            assert (row["amount"], row["amount_eur"]) == (500.0, 400.0)
            assert (row["effective_eur"], row["eur_per_hour"], row["blocks"]) == (400.0, 200.0, 3)
        assert (p2["hours"], p2["amount"], p2["amount_eur"]) == (1.5, 150.0, 120.0)
        assert (p2["effective_eur"], p2["eur_per_hour"], p2["blocks"]) == (120.0, 80.0, 1)
        assert p1["currency"] == "USD" and p1["source_name"] == "Studio"

    def test_a_project_answers_what_it_was_made_with(self, client, anchors):
        p1 = _projects(client)["P1"]
        assert (p1["pay_mode"], p1["hourly_rate"]) == ("blocks", None)
        assert (p1["min_hours"], p1["target_hours"], p1["archived"]) == (4.0, 6.0, False)
        assert p1["shortcuts"] == [
            {"label": "Finished", "amount": 100.0},
            {"label": "Accepted", "amount": 400.0},
        ]

    def test_a_task_nothing_bills_to_has_zero_money_and_no_rate_per_hour(self, client, anchors):
        t = _task(client, anchors["p1"]["id"], "Empty")
        assert (t["blocks"], t["minutes"], t["hours"], t["amount"]) == (0, 0, 0.0, 0.0)
        assert (t["amount_eur"], t["effective_eur"], t["eur_per_hour"]) == (0.0, 0.0, None)

    def test_a_block_without_a_rate_makes_the_euros_missing_not_zero(self, client, monkeypatch):
        src = _source(client)
        p = _project(client, src, "No rate")
        unavailable = {"available": False, "per_eur": None, "error": "none"}
        monkeypatch.setattr(currencies, "rate_for", lambda currency, on: unavailable)
        _block(client, src, hours=1, project_id=p["id"], fx_rate=None)
        row = _projects(client)["No rate"]
        assert (row["amount_eur"], row["effective_eur"], row["eur_per_hour"]) == (None, None, None)
        assert row["amount"] == 0.0 and row["hours"] == 1.0  # paid by blocks: no rate


class TestAnchorC:
    def test_a_paid_week_counts_each_blocks_share_of_the_payout(self, client, anchors):
        src = anchors["src"]
        euro = _ok(
            client.post("/api/freelance/accounts", json={"name": "Bank", "currency": "EUR"}), 201
        )["id"]
        post_payout(client, src, MON, 500.0, account_id=euro)
        by_name = _projects(client)
        p1, p2 = by_name["P1"], by_name["P2"]
        t1 = p1["tasks"][0]
        assert (t1["effective_eur"], t1["amount_eur"]) == (335.57, 400.0)
        assert t1["eur_per_hour"] == 167.79  # 335.57 / 2 = 167.785, a half goes up
        assert (p1["effective_eur"], p1["eur_per_hour"]) == (335.57, 167.79)
        assert p2["effective_eur"] == 100.67
        blocks = {b["id"]: b for b in _ok(client.get("/api/freelance/blocks"))}
        shares = [blocks[b["id"]]["effective_eur"] for b in anchors["blocks"].values()]
        assert shares == [0.0, 67.11, 100.67, 268.46, 63.76]  # the five add up to 500.00


class TestAnchorD:
    def test_a_new_rate_never_rewrites_a_block_that_exists(self, client, anchors):
        p2, src = anchors["p2"], anchors["src"]
        _ok(client.put(f"/api/freelance/projects/{p2['id']}", json={"hourly_rate": 120}))
        old = _ok(client.get(f"/api/freelance/blocks/{anchors['blocks']['time_p2']['id']}"))
        assert (old["rate"], old["amount"]) == (100.0, 150.0)
        new = _block(client, src, hours=1, project_id=p2["id"])
        assert new["rate"] == 120.0

    def test_changing_the_pay_mode_does_not_either(self, client, anchors):
        p2 = anchors["p2"]
        _ok(client.put(f"/api/freelance/projects/{p2['id']}", json={"pay_mode": "blocks"}))
        row = _projects(client)["P2"]
        assert (row["pay_mode"], row["hourly_rate"], row["amount"]) == ("blocks", None, 150.0)
        old = _ok(client.get(f"/api/freelance/blocks/{anchors['blocks']['time_p2']['id']}"))
        assert old["rate"] == 100.0


class TestProjects:
    def test_listed_by_source_position_then_own_position(self, client):
        a, b = _source(client, "A"), _source(client, "B")
        _project(client, b, "B1")
        _project(client, a, "A1")
        _project(client, a, "A2")
        rows = _ok(client.get("/api/freelance/projects"))
        assert [(r["source_name"], r["name"], r["position"]) for r in rows] == [
            ("A", "A1", 0),
            ("A", "A2", 1),
            ("B", "B1", 0),
        ]
        only = _ok(client.get("/api/freelance/projects", params={"source_id": b}))
        assert [r["name"] for r in only] == ["B1"]

    def test_the_source_must_exist_and_the_name_is_free_in_it(self, client):
        src = _source(client)
        body = {"source_id": 999, "name": "X", "pay_mode": "blocks"}
        assert client.post("/api/freelance/projects", json=body).status_code == 422
        _project(client, src, "Same")
        again = {"source_id": src, "name": " same ", "pay_mode": "blocks"}
        assert client.post("/api/freelance/projects", json=again).status_code == 409
        other = _source(client, "Other")
        _project(client, other, "Same")  # another source may use it

    @pytest.mark.parametrize(
        "extra",
        [
            {"pay_mode": "hourly"},
            {"pay_mode": "hourly", "hourly_rate": 0},
            {"pay_mode": "blocks", "hourly_rate": 50},
            {"pay_mode": "weekly"},
            {"min_hours": 0},
            {"target_hours": 1001},
            {"min_hours": 5, "target_hours": 4},
            {"shortcuts": [{"label": "x", "amount": 0}]},
            {"shortcuts": [{"label": "", "amount": 5}]},
            {"shortcuts": [{"label": "x" * 41, "amount": 5}]},
            {"shortcuts": [{"label": str(i), "amount": 5} for i in range(9)]},
            {"name": ""},
            {"name": "n" * 101},
        ],
    )
    def test_bad_bodies_are_refused(self, client, extra):
        src = _source(client)
        body = {"source_id": src, "name": "P", "pay_mode": "blocks", **extra}
        assert client.post("/api/freelance/projects", json=body).status_code == 422

    def test_eight_shortcuts_and_the_edge_hours_are_accepted(self, client):
        src = _source(client)
        shortcuts = [{"label": str(i), "amount": 1} for i in range(8)]
        p = _project(client, src, shortcuts=shortcuts, min_hours=1000, target_hours=1000)
        assert len(p["shortcuts"]) == 8 and p["min_hours"] == 1000

    def test_put_keeps_what_is_left_out_and_clears_what_is_null(self, client):
        src = _source(client)
        p = _project(
            client, src, min_hours=2, target_hours=5, shortcuts=[{"label": "a", "amount": 9}]
        )
        url = f"/api/freelance/projects/{p['id']}"
        kept = _ok(client.put(url, json={"name": "Renamed"}))
        assert (kept["name"], kept["min_hours"], kept["target_hours"]) == ("Renamed", 2.0, 5.0)
        assert kept["shortcuts"] == [{"label": "a", "amount": 9.0}]
        cleared = _ok(client.put(url, json={"min_hours": None}))
        assert (cleared["min_hours"], cleared["target_hours"]) == (None, 5.0)
        swapped = _ok(
            client.put(url, json={"shortcuts": [{"label": "b", "amount": 1}], "archived": True})
        )
        assert swapped["shortcuts"] == [{"label": "b", "amount": 1.0}] and swapped["archived"]
        assert _ok(client.put(url, json={"shortcuts": []}))["shortcuts"] == []

    def test_put_checks_the_whole_project_not_the_body(self, client):
        src = _source(client)
        p = _project(client, src, min_hours=2, target_hours=5)
        url = f"/api/freelance/projects/{p['id']}"
        assert client.put(url, json={"pay_mode": "hourly"}).status_code == 422  # no rate
        assert client.put(url, json={"hourly_rate": 10}).status_code == 422  # blocks: no rate
        assert client.put(url, json={"min_hours": 9}).status_code == 422  # above the stored target
        hourly = _ok(client.put(url, json={"pay_mode": "hourly", "hourly_rate": 10}))
        assert hourly["hourly_rate"] == 10.0
        back = _ok(client.put(url, json={"pay_mode": "blocks"}))
        assert back["hourly_rate"] is None
        assert client.put("/api/freelance/projects/999", json={}).status_code == 404

    def test_put_refuses_a_name_the_source_has_and_cannot_move_the_source(self, client):
        src, other = _source(client), _source(client, "Other")
        _project(client, src, "Taken")
        p = _project(client, src, "Mine")
        url = f"/api/freelance/projects/{p['id']}"
        assert client.put(url, json={"name": "taken"}).status_code == 409
        assert _ok(client.put(url, json={"name": "Mine"}))["name"] == "Mine"  # its own name
        moved = _ok(client.put(url, json={"source_id": other, "name": "Mine"}))
        assert moved["source_id"] == src  # the source is not a field of the update

    def test_a_project_with_blocks_is_archived_not_deleted(self, client, anchors):
        p1, p2 = anchors["p1"], anchors["p2"]
        assert client.delete(f"/api/freelance/projects/{p2['id']}").status_code == 409
        assert client.delete(f"/api/freelance/projects/{p1['id']}").status_code == 409
        assert p1["id"] in {p["id"] for p in _ok(client.get("/api/freelance/projects"))}

    def test_a_project_blocks_reach_only_through_its_task_still_count(self, client):
        src = _source(client)
        p = _project(client, src)
        t = _task(client, p["id"])
        _money(client, src, 10, task_id=t["id"])
        assert client.delete(f"/api/freelance/projects/{p['id']}").status_code == 409

    def test_a_project_with_no_blocks_goes_with_its_tasks_and_shortcuts(self, client):
        src = _source(client)
        p = _project(client, src, shortcuts=[{"label": "a", "amount": 1}])
        _task(client, p["id"])
        assert client.delete(f"/api/freelance/projects/{p['id']}").status_code == 204
        assert _ok(client.get("/api/freelance/projects")) == []
        assert client.delete(f"/api/freelance/projects/{p['id']}").status_code == 404


class TestTasks:
    def test_listed_in_their_project_by_position_then_id(self, client):
        src = _source(client)
        p = _project(client, src)
        for name in ("b", "a", "c"):
            _task(client, p["id"], name)
        names = [t["name"] for t in _projects(client)["P"]["tasks"]]
        assert names == ["b", "a", "c"]
        first = _projects(client)["P"]["tasks"][0]
        assert (first["is_open"], first["closed_on"], first["verdict"]) == (True, None, None)

    def test_names_are_free_per_project_and_the_project_must_exist(self, client):
        src = _source(client)
        p, q = _project(client, src, "P"), _project(client, src, "Q")
        _task(client, p["id"], "Same")
        url = f"/api/freelance/projects/{p['id']}/tasks"
        assert client.post(url, json={"name": "SAME"}).status_code == 409
        _task(client, q["id"], "Same")
        assert (
            client.post("/api/freelance/projects/999/tasks", json={"name": "x"}).status_code == 404
        )
        assert client.post(url, json={"name": ""}).status_code == 422
        assert client.post(url, json={"name": "n" * 101}).status_code == 422

    def test_closing_reopening_and_the_verdict(self, client):
        src = _source(client)
        t = _task(client, _project(client, src)["id"])
        url = f"/api/freelance/tasks/{t['id']}"
        assert client.put(url, json={"verdict": "accepted"}).status_code == 422  # still open
        closed = _ok(client.put(url, json={"closed_on": "2026-03-10", "verdict": "accepted"}))
        assert (closed["closed_on"], closed["verdict"], closed["is_open"]) == (
            "2026-03-10",
            "accepted",
            False,
        )
        assert _ok(client.put(url, json={"name": "Renamed"}))["verdict"] == "accepted"  # kept
        assert _ok(client.put(url, json={"verdict": None}))["verdict"] is None
        _ok(client.put(url, json={"verdict": "rejected"}))
        reopened = _ok(client.put(url, json={"closed_on": None}))
        assert (reopened["closed_on"], reopened["verdict"], reopened["is_open"]) == (
            None,
            None,
            True,
        )
        both = {"closed_on": None, "verdict": "given_up"}
        assert client.put(url, json=both).status_code == 422
        assert (
            client.put(url, json={"closed_on": "2026-03-10", "verdict": "later"}).status_code == 422
        )
        assert client.put("/api/freelance/tasks/999", json={}).status_code == 404

    def test_a_task_may_be_renamed_to_nothing_a_sibling_has(self, client):
        src = _source(client)
        p = _project(client, src)
        _task(client, p["id"], "A")
        b = _task(client, p["id"], "B")
        assert client.put(f"/api/freelance/tasks/{b['id']}", json={"name": "a"}).status_code == 409

    def test_a_closed_task_and_an_archived_project_still_take_blocks(self, client):
        src = _source(client)
        p = _project(client, src)
        t = _task(client, p["id"])
        _ok(client.put(f"/api/freelance/tasks/{t['id']}", json={"closed_on": "2026-03-01"}))
        _ok(client.put(f"/api/freelance/projects/{p['id']}", json={"archived": True}))
        assert _money(client, src, 50, task_id=t["id"])["task_id"] == t["id"]

    def test_a_task_with_blocks_cannot_be_deleted_one_without_can(self, client):
        src = _source(client)
        p = _project(client, src)
        used, free = _task(client, p["id"], "used"), _task(client, p["id"], "free")
        _money(client, src, 5, task_id=used["id"])
        assert client.delete(f"/api/freelance/tasks/{used['id']}").status_code == 409
        assert client.delete(f"/api/freelance/tasks/{free['id']}").status_code == 204
        assert client.delete(f"/api/freelance/tasks/{free['id']}").status_code == 404


class TestBlocks:
    def test_a_block_the_old_way_is_a_time_block_at_the_sources_rate(self, client):
        src = _source(client)
        b = _block(client, src, hours=2)
        assert (b["kind"], b["rate"], b["amount"], b["minutes"]) == ("time", 95.0, 190.0, 120)
        assert (b["project_id"], b["task_id"], b["label"]) == (None, None, None)

    @pytest.mark.parametrize(
        "extra",
        [
            {"hours": 1},
            {"start_time": "09:00", "end_time": "10:00"},
            {"rate": 5},
            {"amount": 0},
            {"amount": 10_000_001},
        ],
    )
    def test_a_money_block_is_an_amount_and_nothing_of_time(self, client, extra):
        src = _source(client)
        body = {"date": MON, "source_id": src, "kind": "money", "amount": 10, **extra}
        r = client.post("/api/freelance/blocks", json=body)
        assert r.status_code == 422
        if "amount" not in extra:
            assert "no hours, start, end or rate" in r.text

    def test_a_money_block_needs_an_amount_and_a_time_block_refuses_one(self, client):
        src = _source(client)
        bare = {"date": MON, "source_id": src, "kind": "money"}
        assert "needs an amount" in client.post("/api/freelance/blocks", json=bare).text
        time = {"date": MON, "source_id": src, "hours": 1, "amount": 10}
        assert client.post("/api/freelance/blocks", json=time).status_code == 422
        assert _money(client, src, 10_000_000)["amount"] == 10_000_000.0
        assert _block(client, src, hours=1, label="x" * 40)["label"] == "x" * 40
        assert _block(client, src, hours=1, label="x" * 41, expect=None).status_code == 422

    def test_a_money_block_takes_the_rate_of_its_date_unless_given(self, client):
        src = _source(client)
        stored = _money(client, src, 125, fx_rate=None)
        assert (stored["fx_rate"], stored["amount_eur"]) == (FX, 100.0)  # the stub's rate
        assert _money(client, src, 125, fx_rate=2)["amount_eur"] == 62.5
        eur = _source(client, "Euros", 50, "EUR")
        block = _money(client, eur, 70)
        assert (block["fx_rate"], block["currency"], block["amount_eur"]) == (None, "EUR", 70.0)

    def test_a_task_alone_says_its_project(self, client):
        src = _source(client)
        p = _project(client, src)
        t = _task(client, p["id"])
        b = _money(client, src, 10, task_id=t["id"])
        assert (b["project_id"], b["task_id"]) == (p["id"], t["id"])

    def test_what_does_not_belong_together_is_refused(self, client):
        a, b = _source(client, "A"), _source(client, "B")
        pa, pb = _project(client, a, "PA"), _project(client, b, "PB")
        ta = _task(client, pa["id"])
        refused = [
            dict(project_id=pb["id"]),  # a project of another source
            dict(task_id=ta["id"], project_id=pb["id"]),  # not together
            dict(task_id=ta["id"], source_id=b),  # the task's project is another source's
            dict(project_id=999),
            dict(task_id=999),
        ]
        for extra in refused:
            body = {"date": MON, "source_id": a, "hours": 1, "fx_rate": FX, **extra}
            assert client.post("/api/freelance/blocks", json=body).status_code == 422, extra

    def test_the_rate_of_a_new_time_block(self, client):
        src = _source(client)
        hourly = _project(client, src, "H", pay_mode="hourly", hourly_rate=70)
        blocks = _project(client, src, "B")
        assert _block(client, src, hours=1, project_id=hourly["id"])["rate"] == 70.0
        assert _block(client, src, hours=1, project_id=hourly["id"], rate=60)["rate"] == 60.0
        assert _block(client, src, hours=1, project_id=blocks["id"])["rate"] == 0.0
        assert _block(client, src, hours=1, project_id=blocks["id"], rate=33)["rate"] == 33.0
        assert _block(client, src, hours=1)["rate"] == 95.0

    def _update(self, client, block, **change):
        body = {"date": block["date"], "source_id": block["source_id"], **change}
        if block["kind"] == "time" and "hours" not in change:
            body["hours"] = block["hours"]
        return client.put(f"/api/freelance/blocks/{block['id']}", json=body)

    def test_an_update_keeps_the_stored_rate_unless_the_owner_changes(self, client):
        src = _source(client)
        hourly = _project(client, src, "H", pay_mode="hourly", hourly_rate=70)
        other = _project(client, src, "O", pay_mode="hourly", hourly_rate=80)
        blocks = _project(client, src, "B")
        b = _block(client, src, hours=1, project_id=hourly["id"], rate=60)
        same = _ok(self._update(client, b, notes="n", fx_rate=FX))
        assert (same["rate"], same["project_id"]) == (60.0, hourly["id"])  # left out: kept
        moved = _ok(self._update(client, b, project_id=other["id"], fx_rate=FX))
        assert moved["rate"] == 80.0
        paid_by_blocks = _ok(self._update(client, b, project_id=blocks["id"], fx_rate=FX))
        assert paid_by_blocks["rate"] == 0.0
        loose = _ok(self._update(client, b, project_id=None, fx_rate=FX))
        assert (loose["rate"], loose["project_id"]) == (95.0, None)
        typed = _ok(self._update(client, b, project_id=other["id"], rate=12, fx_rate=FX))
        assert typed["rate"] == 12.0
        again = _ok(self._update(client, b, hours=2, fx_rate=FX))
        assert (again["rate"], again["minutes"]) == (12.0, 120)

    def test_an_old_style_update_of_a_block_without_a_project_changes_no_rate(self, client):
        src = _source(client)
        b = _block(client, src, hours=1, rate=50)
        assert _ok(self._update(client, b, hours=3, fx_rate=FX))["rate"] == 50.0

    def test_the_task_goes_when_the_project_moves_and_stays_otherwise(self, client):
        src = _source(client)
        p, q = _project(client, src, "P"), _project(client, src, "Q")
        t = _task(client, p["id"])
        b = _money(client, src, 10, task_id=t["id"])
        kept = _ok(self._update(client, b, amount=20, fx_rate=FX))
        assert (kept["task_id"], kept["project_id"], kept["amount"]) == (t["id"], p["id"], 20.0)
        moved = _ok(self._update(client, b, amount=20, project_id=q["id"], fx_rate=FX))
        assert (moved["task_id"], moved["project_id"]) == (None, q["id"])

    def test_the_kind_cannot_change_and_a_money_update_is_an_amount(self, client):
        src = _source(client)
        t, m = _block(client, src, hours=1), _money(client, src, 10, label="L")
        assert self._update(client, t, kind="money", amount=5).status_code == 422
        assert self._update(client, t, amount=5).status_code == 422
        assert self._update(client, m, kind="time", hours=1).status_code == 422
        assert self._update(client, m, hours=1).status_code == 422
        assert self._update(client, m).status_code == 422
        r = _ok(self._update(client, m, amount=30, fx_rate=FX))
        assert (r["amount"], r["minutes"], r["rate"], r["label"]) == (30.0, 0, 0.0, "L")
        cleared = _ok(self._update(client, m, amount=30, label=None, fx_rate=FX))
        assert cleared["label"] is None

    def test_blocks_can_be_filtered_by_project_and_task(self, client, anchors):
        by_task = _ok(client.get("/api/freelance/blocks", params={"task_id": anchors["t1"]["id"]}))
        assert len(by_task) == 3
        by_project = _ok(
            client.get("/api/freelance/blocks", params={"project_id": anchors["p1"]["id"]})
        )
        assert [b["id"] for b in by_project] == [b["id"] for b in by_task]
        p2 = _ok(client.get("/api/freelance/blocks", params={"project_id": anchors["p2"]["id"]}))
        assert len(p2) == 1
        assert len(_ok(client.get("/api/freelance/blocks"))) == 5


class TestWipe:
    def test_the_blocks_and_tasks_go_the_projects_and_shortcuts_stay(self, client, anchors):
        wiped = _ok(client.delete("/api/data"))
        assert wiped["deleted_blocks"] == 5
        rows = _projects(client)
        assert set(rows) == {"P1", "P2"}
        assert rows["P1"]["tasks"] == []
        assert [s["label"] for s in rows["P1"]["shortcuts"]] == ["Finished", "Accepted"]
        assert (rows["P1"]["blocks"], rows["P1"]["minutes"], rows["P1"]["eur_per_hour"]) == (
            0,
            0,
            None,
        )
        assert len(_ok(client.get("/api/freelance/sources"))) == 1
