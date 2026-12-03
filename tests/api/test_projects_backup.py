"""Projects, tasks and money blocks wherever the data leaves Kronos: the backup (version 7), the
two freelance CSV files and the printable freelance timesheet.

A file of an older version restores to what it restored to before (the era files and
`test_chain_backup.py` pin that); here are the new keys, what a restore refuses, what it replaces,
the CSV columns that were added at the end and the timesheet rows of a money block and a task.
"""

from __future__ import annotations

import copy
import csv
import io
import re
from contextlib import contextmanager

import app.services.currencies as currencies
import pytest
from app.database import Base, get_session
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tests.api.payout_setup import post as post_payout

MON = "2026-03-02"
FX = 1.25
SHEET = "/timesheet/freelance?from=2026-03-01&to=2026-03-31&notes=1&today=2026-03-31"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setenv("KRONOS_FX_URL", "")
    monkeypatch.setenv("KRONOS_CRYPTO_URL", "")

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


@contextmanager
def fresh_client():
    """A second Kronos on its own empty database, for a restore into a fresh install."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def _session():
        session = maker()
        try:
            yield session
        finally:
            session.close()

    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_session] = _session
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
        engine.dispose()


def _ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def _source(client, name, rate=95.0, currency="USD") -> int:
    r = client.post(
        "/api/freelance/sources", json={"name": name, "hourly_rate": rate, "currency": currency}
    )
    return _ok(r, 201)["id"]


def _project(client, source_id, name, pay_mode="blocks", **extra) -> dict:
    body = {"source_id": source_id, "name": name, "pay_mode": pay_mode, **extra}
    return _ok(client.post("/api/freelance/projects", json=body), 201)


def _task(client, project_id, name) -> dict:
    r = client.post(f"/api/freelance/projects/{project_id}/tasks", json={"name": name})
    return _ok(r, 201)


def _block(client, source_id, day=MON, **extra) -> dict:
    r = client.post(
        "/api/freelance/blocks", json={"date": day, "source_id": source_id, "fx_rate": FX, **extra}
    )
    return _ok(r, 201)


def _populate(client) -> dict:
    """Everything the file can hold: two sources, a project of each pay mode with shortcuts and
    min/target, open and closed tasks with and without a verdict, time blocks with and without a
    project, money blocks, a payout with an arrival day and one without."""
    usd = _source(client, "Northwind")
    eur = _source(client, "Old client", 60, "EUR")
    atlas = _project(
        client,
        usd,
        "atlas-api",
        min_hours=4,
        target_hours=6,
        shortcuts=[{"label": "Finished", "amount": 100}, {"label": "Accepted", "amount": 400}],
    )
    hourly = _project(client, usd, "retainer", pay_mode="hourly", hourly_rate=100, min_hours=2)
    other = _project(client, eur, "docs", pay_mode="hourly", hourly_rate=55, archived=False)
    first = _task(client, atlas["id"], "first pass")
    second = _task(client, atlas["id"], "second pass")
    third = _task(client, atlas["id"], "third pass")
    done = _task(client, other["id"], "handbook")
    for task, verdict in ((second, "accepted"), (third, None)):
        r = client.put(
            f"/api/freelance/tasks/{task['id']}",
            json={"closed_on": "2026-03-12", "verdict": verdict},
        )
        _ok(r)
    _ok(client.put(f"/api/freelance/tasks/{done['id']}", json={"closed_on": "2026-03-14"}))
    _block(client, usd, hours=2, task_id=first["id"], notes="first pass notes")
    _block(client, usd, kind="money", amount=100, task_id=first["id"], label="Finished")
    _block(client, usd, kind="money", amount=400, project_id=atlas["id"])
    _block(client, usd, "2026-03-03", hours=1.5, project_id=hourly["id"])
    _block(client, usd, "2026-03-04", hours=1)
    _block(client, eur, "2026-03-05", hours=3, project_id=other["id"])
    post_payout(client, usd, MON, 550.0, arrived_on="2026-03-10")
    post_payout(client, eur, "2026-03-09", 200.0)
    _ok(client.put(f"/api/freelance/projects/{other['id']}", json={"archived": True}))
    return {"usd": usd, "eur": eur, "atlas": atlas, "first": first, "other": other}


def _answers(client) -> dict:
    return {
        "projects": _ok(client.get("/api/freelance/projects")),
        "blocks": _ok(client.get("/api/freelance/blocks")),
        "payouts": _ok(client.get("/api/freelance/payouts")),
        "summary": _ok(client.get("/api/freelance/summary?year=2026&today=2026-03-20")),
    }


def _strip(backup):
    return {k: v for k, v in backup.items() if k != "exported_at"}


@pytest.fixture
def world(client):
    ids = _populate(client)
    return ids, _ok(client.get("/api/backup"))


class TestTheFileCarriesEverything:
    def test_the_keys_of_version_7(self, world):
        _, backup = world
        assert backup["version"] == 7
        assert len(backup["freelance_projects"]) == 3 and len(backup["freelance_tasks"]) == 4
        atlas = next(p for p in backup["freelance_projects"] if p["name"] == "atlas-api")
        assert set(atlas) == {
            "id",
            "source_id",
            "name",
            "pay_mode",
            "hourly_rate",
            "min_hours",
            "target_hours",
            "archived",
            "position",
            "shortcuts",
        }
        assert atlas["shortcuts"] == [
            {"label": "Finished", "amount": 100.0},
            {"label": "Accepted", "amount": 400.0},
        ]
        assert set(backup["freelance_tasks"][0]) == {
            "id",
            "project_id",
            "name",
            "closed_on",
            "verdict",
            "position",
        }
        kinds = [(b["kind"], b["fixed_amount"], b["label"]) for b in backup["freelance_blocks"]]
        assert ("money", 100.0, "Finished") in kinds and ("time", None, None) in kinds
        assert [p["arrived_on"] for p in backup["freelance_payouts"]] == ["2026-03-10", None]

    def test_a_restore_into_a_fresh_database_answers_the_same(self, client, world):
        _, backup = world
        before = _answers(client)
        assert any(b["kind"] == "money" for b in before["blocks"])  # the control: it is not empty
        with fresh_client() as other:
            assert other.get("/api/freelance/projects").json() == []
            _ok(other.post("/api/restore", json=backup))
            assert _answers(other) == before
            assert _strip(_ok(other.get("/api/backup"))) == _strip(backup)

    def test_a_restore_over_the_same_database_is_a_fixed_point(self, client, world):
        _, backup = world
        _ok(client.post("/api/restore", json=backup))
        assert _strip(_ok(client.get("/api/backup"))) == _strip(backup)

    def test_the_arrival_day_of_a_payout_is_restored(self, client, world):
        _, backup = world
        with fresh_client() as other:
            _ok(other.post("/api/restore", json=backup))
            days = {
                p["week_start"]: p["arrived_on"] for p in other.get("/api/freelance/payouts").json()
            }
        assert days == {MON: "2026-03-10", "2026-03-09": None}


def _refused(client, backup, sentence):
    """The restore says 422 with `sentence` and the database is what it was."""
    before = _strip(_ok(client.get("/api/backup")))
    r = client.post("/api/restore", json=backup)
    assert r.status_code == 422, r.text
    assert sentence in r.text, r.text
    assert _strip(_ok(client.get("/api/backup"))) == before


def _mutated(backup, edit):
    copy_ = copy.deepcopy(backup)
    edit(copy_)
    return copy_


def _block_of(b, **match):
    return next(x for x in b["freelance_blocks"] if all(x[k] == v for k, v in match.items()))


class TestWhatARestoreRefuses:
    def test_a_block_of_an_unknown_project(self, client, world):
        def edit(b):
            _block_of(b, kind="time", project_id=None)["project_id"] = 999

        _refused(client, _mutated(world[1], edit), "references unknown project 999")

    def test_a_block_of_an_unknown_task(self, client, world):
        def edit(b):
            _block_of(b, kind="time", project_id=None)["task_id"] = 999

        _refused(client, _mutated(world[1], edit), "references unknown task 999")

    def test_a_task_that_is_of_another_project(self, client, world):
        ids, backup = world

        def edit(b):
            blk = _block_of(b, task_id=ids["first"]["id"], kind="time")
            blk["project_id"] = ids["other"]["id"]

        # the project is also of another source, so the first sentence is the task's
        _refused(client, _mutated(backup, edit), "is not of the block's project")

    def test_a_project_that_is_of_another_source(self, client, world):
        ids, backup = world

        def edit(b):
            blk = _block_of(b, kind="time", project_id=ids["other"]["id"])
            blk["source_id"] = ids["usd"]

        _refused(client, _mutated(backup, edit), "is not of the block's source")

    def test_a_task_of_an_unknown_project(self, client, world):
        def edit(b):
            b["freelance_tasks"][0]["project_id"] = 999

        _refused(client, _mutated(world[1], edit), "references unknown project 999")

    def test_a_project_of_an_unknown_source(self, client, world):
        def edit(b):
            b["freelance_projects"][0]["source_id"] = 999

        _refused(client, _mutated(world[1], edit), "references unknown source 999")

    def test_a_verdict_on_an_open_task(self, client, world):
        def edit(b):
            task = next(t for t in b["freelance_tasks"] if t["closed_on"] is None)
            task["verdict"] = "accepted"

        _refused(client, _mutated(world[1], edit), "has a verdict but is still open")

    def test_a_name_used_twice(self, client, world):
        def edit(b):
            b["freelance_projects"][1]["name"] = b["freelance_projects"][0]["name"]
            b["freelance_projects"][1]["source_id"] = b["freelance_projects"][0]["source_id"]

        _refused(client, _mutated(world[1], edit), "two projects named")

    def test_nothing_is_written_when_the_file_is_refused(self, client, world):
        """The restore deletes before it checks: a refusal must leave every block in place."""

        def edit(b):
            b["freelance_tasks"][0]["project_id"] = 999

        before = _answers(client)
        assert len(before["blocks"]) == 6
        assert client.post("/api/restore", json=_mutated(world[1], edit)).status_code == 422
        assert _answers(client) == before

    @pytest.mark.parametrize(
        "fields, sentence",
        [
            ({"minutes": 0}, "is a time block with no minutes"),
            ({"fixed_amount": 5}, "is a time block with a fixed amount"),
            ({"kind": "money", "fixed_amount": 5}, "is a money block with minutes"),
            ({"kind": "money", "minutes": 0}, "money block without a fixed amount"),
            ({"kind": "money", "minutes": 0, "fixed_amount": 0}, "money block without a fixed"),
            ({"kind": "other"}, "kind"),
            ({"rate": -1}, "rate"),
        ],
    )
    def test_a_block_of_the_wrong_shape_names_its_date(self, client, world, fields, sentence):
        def edit(b):
            _block_of(b, kind="time", project_id=None).update(fields)

        backup = _mutated(world[1], edit)
        before = _strip(_ok(client.get("/api/backup")))
        r = client.post("/api/restore", json=backup)
        assert r.status_code == 422
        assert sentence in r.text
        if fields.keys() != {"kind"} and "rate" not in fields:
            assert "2026-03-04" in r.text  # the sentence names the block's date
        assert _strip(_ok(client.get("/api/backup"))) == before

    def test_a_time_block_of_rate_zero_is_taken(self, client, world):
        """0 is the snapshot of a project paid by blocks, so a file may carry it."""
        _, backup = world
        assert any(b["kind"] == "time" and b["rate"] == 0 for b in backup["freelance_blocks"])
        with fresh_client() as other:
            _ok(other.post("/api/restore", json=backup))


def _version_6(backup):
    """The same file as an older Kronos wrote it: no project keys at all, no arrival day."""
    old = copy.deepcopy(backup)
    old["version"] = 6
    del old["freelance_projects"], old["freelance_tasks"]
    keep = [b for b in old["freelance_blocks"] if b["kind"] == "time" and b["rate"] > 0]
    for b in keep:
        for key in ("project_id", "task_id", "kind", "fixed_amount", "label"):
            del b[key]
    old["freelance_blocks"] = keep
    for p in old["freelance_payouts"]:
        del p["arrived_on"]
    return old


class TestWhatARestoreReplaces:
    def test_an_older_file_replaces_the_projects_with_none(self, client, world):
        _, backup = world
        assert _ok(client.get("/api/freelance/projects"))  # the control: there are some
        _ok(client.post("/api/restore", json=_version_6(backup)))
        assert _ok(client.get("/api/freelance/projects")) == []
        assert client.get("/api/backup").json()["freelance_tasks"] == []
        blocks = _ok(client.get("/api/freelance/blocks"))
        assert len(blocks) == 3
        assert {(b["kind"], b["project_id"], b["task_id"]) for b in blocks} == {
            ("time", None, None)
        }
        assert [p["arrived_on"] for p in _ok(client.get("/api/freelance/payouts"))] == [None, None]

    def test_an_older_file_restores_to_the_same_in_a_fresh_database(self, client, world):
        old = _version_6(world[1])
        _ok(client.post("/api/restore", json=old))
        with fresh_client() as other:
            _ok(other.post("/api/restore", json=old))
            assert _answers(other) == _answers(client)

    def test_a_file_with_no_freelance_section_keeps_sources_and_projects_and_wipes_tasks(
        self, client, world
    ):
        _, backup = world
        bare = {"version": 2, "entries": []}
        _ok(client.post("/api/restore", json=bare))
        assert len(_ok(client.get("/api/freelance/sources"))) == 2
        projects = _ok(client.get("/api/freelance/projects"))
        assert len(projects) == 3 and all(p["tasks"] == [] for p in projects)
        assert _ok(client.get("/api/freelance/blocks")) == []
        assert [p["shortcuts"] for p in projects if p["name"] == "atlas-api"][0]

    def test_a_file_with_its_own_projects_replaces_the_ones_there(self, client, world):
        _, backup = world
        small = _mutated(
            backup,
            lambda b: (
                b.update(freelance_projects=b["freelance_projects"][:1], freelance_tasks=[]),
                b.update(
                    freelance_blocks=[
                        x
                        for x in b["freelance_blocks"]
                        if x["kind"] == "time" and x["project_id"] is None
                    ]
                ),
            ),
        )
        _ok(client.post("/api/restore", json=small))
        assert [p["name"] for p in _ok(client.get("/api/freelance/projects"))] == ["atlas-api"]


def _rows(text):
    return list(csv.reader(io.StringIO(text)))


OLD_BLOCK_HEADER = [
    "date",
    "source",
    "hours",
    "start_time",
    "end_time",
    "rate",
    "currency",
    "fx_rate",
    "amount",
    "amount_eur",
    "notes",
    "account",
]


class TestTheCsvFiles:
    def test_the_four_columns_come_after_account(self, client, world):
        rows = _rows(client.get("/api/freelance/export.csv").text)
        assert rows[0] == OLD_BLOCK_HEADER + ["project", "task", "kind", "label"]
        assert {len(r) for r in rows} == {16}

    def test_a_money_block_is_a_row_with_no_hours_and_its_amount(self, client, world):
        rows = _rows(client.get("/api/freelance/export.csv").text)
        (row,) = [r for r in rows[1:] if r[15] == "Finished"]
        got = dict(zip(rows[0], row, strict=True))
        assert (got["hours"], got["start_time"], got["end_time"], got["rate"]) == (
            "0.00",
            "",
            "",
            "0.0",
        )
        assert (got["amount"], got["amount_eur"], got["kind"]) == ("100.00", "80.00", "money")
        assert (got["project"], got["task"]) == ("atlas-api", "first pass")

    def test_a_row_that_existed_before_keeps_its_old_columns(self, client, world):
        rows = _rows(client.get("/api/freelance/export.csv").text)
        (row,) = [r for r in rows[1:] if r[0] == "2026-03-04"]
        assert row[:12] == [
            "2026-03-04",
            "Northwind",
            "1.00",
            "",
            "",
            "95.0",
            "USD",
            "1.25",
            "95.00",
            "76.00",
            "",
            row[11],
        ]
        assert row[12:] == ["", "", "time", ""]

    def test_the_payouts_csv_gains_arrived_on_at_the_end(self, client, world):
        rows = _rows(client.get("/api/freelance/payouts.csv").text)
        assert rows[0][-1] == "arrived_on" and rows[0][-2] == "currency_4"
        assert [r[0] for r in rows[1:]] == [MON, "2026-03-09"]
        assert [r[-1] for r in rows[1:]] == ["2026-03-10", ""]


def _sheet_rows(html):
    return re.findall(r'<tr class="row-block[^"]*" data-date="([^"]+)">(.*?)</tr>', html, re.S)


def _cells(row_html):
    return [
        re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>.*?</td>", row_html, re.S)
    ]


class TestTheFreelanceTimesheet:
    def _money_task_plain(self, client):
        usd = _source(client, "Northwind")
        proj = _project(client, usd, "atlas-api", shortcuts=[{"label": "Done", "amount": 100}])
        task = _task(client, proj["id"], "first pass")
        _block(
            client, usd, "2026-03-02", kind="money", amount=100, task_id=task["id"], label="Done"
        )
        _block(client, usd, "2026-03-03", kind="money", amount=50)
        _block(client, usd, "2026-03-04", hours=2, task_id=task["id"], notes="first notes")
        _block(client, usd, "2026-03-05", hours=1, task_id=task["id"])
        _block(client, usd, "2026-03-06", hours=1, project_id=proj["id"], notes="loose")
        _block(client, usd, "2026-03-09", hours=1, notes="plain")
        return usd

    def test_a_money_block_has_no_hours_and_its_label_where_the_times_are(self, client):
        self._money_task_plain(client)
        html = client.get(SHEET).text
        rows = {d: _cells(r) for d, r in _sheet_rows(html)}
        # day, weekday, source, label (two columns wide), hours, rate, amount, eur, notes
        assert rows["2026-03-02"] == [
            "02",
            "Mon",
            "Northwind",
            "Done",
            "",
            "",
            "$100.00",
            "€80.00",
            "first pass",
        ]
        assert rows["2026-03-03"][3:8] == ["Money", "", "", "$50.00", "€40.00"]
        assert 'colspan="2">Money</td>' in html

    def test_a_task_or_a_project_goes_before_the_note(self, client):
        self._money_task_plain(client)
        rows = {d: _cells(r) for d, r in _sheet_rows(client.get(SHEET).text)}
        assert rows["2026-03-04"][-1] == "first pass · first notes"
        assert rows["2026-03-05"][-1] == "first pass"  # the task's name alone, no note
        assert rows["2026-03-06"][-1] == "atlas-api · loose"  # a project and no task
        assert rows["2026-03-09"][-1] == "plain"  # nothing before a block with neither

    def test_the_hours_do_not_count_a_money_block_and_the_money_does(self, client):
        self._money_task_plain(client)
        html = client.get(SHEET).text
        # 2 + 1 + 1 + 1 hours of time; $100 + $50 of money on top of $0 + the hourly blocks
        assert '<div class="k">Hours</div><div class="v">5.00</div>' in html
        total = re.search(r'<tr class="sub">.*?</tr>', html, re.S).group(0)
        assert "5.00" in total and "$245.00" in total

    def test_a_sheet_of_plain_blocks_has_no_new_cells(self, client):
        usd = _source(client, "Northwind")
        _block(client, usd, "2026-03-04", hours=1)
        html = client.get(SHEET).text
        assert 'colspan="2"' not in html and "Money" not in html
        assert _cells(_sheet_rows(html)[0][1])[3:] == [
            "",
            "",
            "1.00",
            "$95.00",
            "$95.00",
            "€76.00",
            "",
        ]
