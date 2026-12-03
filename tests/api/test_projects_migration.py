"""Migration 0015 adds projects, tasks and money blocks and moves nothing that exists.

The databases are the ones written by the real code of past versions (``tests/fixtures/eras``;
``v56`` holds the payouts v51 wrote beside the later ones, ``v57`` adds the sent side). They are
brought to 0014, read whole, taken to 0015 and read again: every old column of every block and
payout is the same, every block is a time block with no project, task, fixed amount or label,
every payout has no ``arrived_on``. Going down gives the same rows back and no new table.
"""

from __future__ import annotations

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from alembic import command
from tests.api.era_expectations import ERAS, REPO

NEW_TABLES = {"freelance_projects", "freelance_project_shortcuts", "freelance_tasks"}
NEW_BLOCK_COLUMNS = ["project_id", "task_id", "kind", "fixed_amount", "label"]


def _config() -> Config:
    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "alembic"))
    return cfg


def _engine(era: str):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    raw = engine.raw_connection()
    raw.executescript((ERAS / f"{era}.sql").read_text("utf-8"))
    raw.commit()
    return engine


def _go(engine, revision: str, down: bool = False) -> None:
    cfg = _config()
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        (command.downgrade if down else command.upgrade)(cfg, revision)
        conn.commit()


def _columns(engine, table: str) -> list[str]:
    with engine.connect() as conn:
        return [r[1] for r in conn.execute(text(f"PRAGMA table_info({table})"))]


def _tables(engine) -> set[str]:
    with engine.connect() as conn:
        return {
            r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'"))
        }


def _rows(engine, table: str, columns: list[str]) -> list[tuple]:
    with engine.connect() as conn:
        found = conn.execute(text(f"SELECT {', '.join(columns)} FROM {table} ORDER BY id"))
        return [tuple(r) for r in found]


@pytest.fixture(params=["v56", "v57"])
def at_0014(request):
    engine = _engine(request.param)
    _go(engine, "0014")
    return engine


class TestThePastDoesNotMove:
    def test_the_fixtures_hold_blocks_and_payouts(self, at_0014):
        """A control: the proof below is not about empty tables."""
        assert len(_rows(at_0014, "freelance_blocks", ["id"])) > 5
        assert len(_rows(at_0014, "freelance_payouts", ["id"])) > 10

    def test_every_old_column_of_every_row_is_the_same(self, at_0014):
        block_cols = _columns(at_0014, "freelance_blocks")
        payout_cols = _columns(at_0014, "freelance_payouts")
        blocks = _rows(at_0014, "freelance_blocks", block_cols)
        payouts = _rows(at_0014, "freelance_payouts", payout_cols)
        _go(at_0014, "0015")
        assert _rows(at_0014, "freelance_blocks", block_cols) == blocks
        assert _rows(at_0014, "freelance_payouts", payout_cols) == payouts

    def test_the_new_columns_are_empty(self, at_0014):
        count = len(_rows(at_0014, "freelance_blocks", ["id"]))
        _go(at_0014, "0015")
        new = _rows(at_0014, "freelance_blocks", NEW_BLOCK_COLUMNS)
        assert len(new) == count
        assert all(row == (None, None, "time", None, None) for row in new)
        arrived = _rows(at_0014, "freelance_payouts", ["arrived_on"])
        assert arrived and all(row == (None,) for row in arrived)

    def test_going_down_gives_the_rows_back_and_drops_the_tables(self, at_0014):
        block_cols = _columns(at_0014, "freelance_blocks")
        payout_cols = _columns(at_0014, "freelance_payouts")
        blocks = _rows(at_0014, "freelance_blocks", block_cols)
        payouts = _rows(at_0014, "freelance_payouts", payout_cols)
        _go(at_0014, "0015")
        assert _tables(at_0014) >= NEW_TABLES
        _go(at_0014, "0014", down=True)
        assert not NEW_TABLES & _tables(at_0014)
        assert _columns(at_0014, "freelance_blocks") == block_cols
        assert _columns(at_0014, "freelance_payouts") == payout_cols
        assert _rows(at_0014, "freelance_blocks", block_cols) == blocks
        assert _rows(at_0014, "freelance_payouts", payout_cols) == payouts

    def test_up_down_up_is_stable(self, at_0014):
        _go(at_0014, "0015")
        _go(at_0014, "0014", down=True)
        _go(at_0014, "0015")
        assert _tables(at_0014) >= NEW_TABLES


@pytest.fixture
def at_0015():
    engine = _engine("v57")
    _go(engine, "0015")
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys = ON"))
        conn.execute(
            text("INSERT INTO income_sources (name, hourly_rate, currency) VALUES ('S', 10, 'EUR')")
        )
    return engine


def _run(engine, sql: str, **params) -> None:
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys = ON"))
        conn.execute(text(sql), params)


class TestTheShapeOfABlock:
    SOURCE = "(SELECT MAX(id) FROM income_sources)"

    def _block(self, engine, minutes, kind, fixed):
        _run(
            engine,
            "INSERT INTO freelance_blocks (date, source_id, minutes, rate, currency, kind,"
            f" fixed_amount) VALUES ('2026-03-02', {self.SOURCE}, :m, 0, 'EUR', :k, :f)",
            m=minutes,
            k=kind,
            f=fixed,
        )

    def test_the_two_good_shapes_go_in(self, at_0015):
        self._block(at_0015, 60, "time", None)
        self._block(at_0015, 0, "money", 100.0)

    @pytest.mark.parametrize(
        ("minutes", "kind", "fixed"),
        [
            (30, "money", 100.0),  # a money block with minutes
            (0, "money", None),  # a money block with no amount
            (0, "money", 0.0),  # a money block that is worth nothing
            (60, "time", 50.0),  # a time block with an amount
            (0, "time", None),  # a time block with no minutes
            (60, "other", None),  # a kind that does not exist
        ],
    )
    def test_the_bad_shapes_are_refused(self, at_0015, minutes, kind, fixed):
        with pytest.raises(IntegrityError):
            self._block(at_0015, minutes, kind, fixed)


class TestTheDeleteRules:
    def test_a_project_with_a_block_cannot_be_deleted(self, at_0015):
        _run(
            at_0015,
            "INSERT INTO freelance_projects (source_id, name, pay_mode, hourly_rate)"
            " VALUES ((SELECT MAX(id) FROM income_sources), 'P', 'hourly', 10)",
        )
        _run(
            at_0015,
            "INSERT INTO freelance_blocks (date, source_id, minutes, rate, currency, project_id)"
            " VALUES ('2026-03-02', (SELECT MAX(id) FROM income_sources), 60, 10, 'EUR',"
            " (SELECT MAX(id) FROM freelance_projects))",
        )
        with pytest.raises(IntegrityError):
            _run(at_0015, "DELETE FROM freelance_projects")

    def test_deleting_a_project_takes_its_tasks_and_shortcuts(self, at_0015):
        _run(
            at_0015,
            "INSERT INTO freelance_projects (source_id, name, pay_mode)"
            " VALUES ((SELECT MAX(id) FROM income_sources), 'P', 'blocks')",
        )
        _run(at_0015, "INSERT INTO freelance_tasks (project_id, name) VALUES (1, 'T')")
        _run(
            at_0015,
            "INSERT INTO freelance_project_shortcuts (project_id, position, label, amount)"
            " VALUES (1, 0, 'Done', 5)",
        )
        _run(at_0015, "DELETE FROM freelance_projects")
        assert _rows(at_0015, "freelance_tasks", ["id"]) == []
        assert _rows(at_0015, "freelance_project_shortcuts", ["id"]) == []


class TestTheChecksOfProjectsAndTasks:
    def _project(self, engine, mode, rate, lo=None, hi=None):
        _run(
            engine,
            "INSERT INTO freelance_projects (source_id, name, pay_mode, hourly_rate, min_hours,"
            " target_hours) VALUES ((SELECT MAX(id) FROM income_sources), :n, :m, :r, :lo, :hi)",
            n=f"{mode}{rate}{lo}{hi}",
            m=mode,
            r=rate,
            lo=lo,
            hi=hi,
        )

    def test_good_projects_go_in(self, at_0015):
        self._project(at_0015, "hourly", 10.0, 1, 2)
        self._project(at_0015, "blocks", None, 2, 2)

    @pytest.mark.parametrize(
        ("mode", "rate", "lo", "hi"),
        [
            ("hourly", None, None, None),
            ("hourly", 0, None, None),
            ("blocks", 10.0, None, None),
            ("weekly", None, None, None),
            ("blocks", None, 0, None),
            ("blocks", None, 3, 2),
        ],
    )
    def test_bad_projects_are_refused(self, at_0015, mode, rate, lo, hi):
        with pytest.raises(IntegrityError):
            self._project(at_0015, mode, rate, lo, hi)

    def test_a_verdict_needs_a_closed_task(self, at_0015):
        self._project(at_0015, "blocks", None)
        _run(
            at_0015,
            "INSERT INTO freelance_tasks (project_id, name, closed_on, verdict)"
            " VALUES (1, 'a', '2026-03-03', 'accepted')",
        )
        with pytest.raises(IntegrityError):
            _run(
                at_0015,
                "INSERT INTO freelance_tasks (project_id, name, verdict)"
                " VALUES (1, 'b', 'accepted')",
            )
        with pytest.raises(IntegrityError):
            _run(
                at_0015,
                "INSERT INTO freelance_tasks (project_id, name, closed_on, verdict)"
                " VALUES (1, 'c', '2026-03-03', 'won')",
            )


def test_the_money_blocks_go_when_going_down(at_0015):
    _run(
        at_0015,
        "INSERT INTO freelance_blocks (date, source_id, minutes, rate, currency, kind,"
        " fixed_amount)"
        " VALUES ('2026-03-02', (SELECT MAX(id) FROM income_sources), 0, 0, 'EUR', 'money', 9)",
    )
    _run(
        at_0015,
        "INSERT INTO freelance_blocks (date, source_id, minutes, rate, currency)"
        " VALUES ('2026-03-02', (SELECT MAX(id) FROM income_sources), 60, 10, 'EUR')",
    )
    before = len(_rows(at_0015, "freelance_blocks", ["id"]))
    _go(at_0015, "0014", down=True)
    assert len(_rows(at_0015, "freelance_blocks", ["id"])) == before - 1
