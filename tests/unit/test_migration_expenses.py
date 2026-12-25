"""Migration 0027: the expenses, the tax payments and the day of the alta.

It adds two empty tables and one empty column, and takes them away again. On a database written by
a real past version (``tests/fixtures/eras``) with days, tax years and settings put in, every row
and every value that was there is the same after going up, down and up again.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from alembic import command

REPO = Path(__file__).resolve().parents[2]
ERA = REPO / "tests" / "fixtures" / "eras" / "v57.sql"
NEW_TABLES = {"freelance_expenses", "freelance_tax_payments"}

FILL = (
    "INSERT INTO work_entries (date, day_type, fraction, start_time, end_time, notes)"
    " VALUES ('2026-04-14', 'work', 1.0, '09:00', '17:00', 'a note')",
    "INSERT INTO breaks (entry_date, break_minutes) VALUES ('2026-04-14', 30)",
    "INSERT INTO freelance_tax_years (year, salary_annual, tarifa_plana, inicio_actividad,"
    " set_aside_share, gestoria_annual, other_expenses)"
    " VALUES (2026, 30000.5, 1, 0, 0.35, 600.25, 120.0), (2027, 0, 0, 1, 0.4, 0, 0)",
)


def _move(engine, verb: str, revision: str) -> None:
    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "alembic"))
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        getattr(command, verb)(cfg, revision)
        conn.commit()


def _rows(engine, table: str, columns: list[str]) -> list[tuple]:
    named = ", ".join(columns)
    with engine.connect() as conn:
        rows = conn.execute(text(f"SELECT {named} FROM {table} ORDER BY rowid"))
        return [tuple(r) for r in rows]


def _snapshot(engine) -> dict[str, tuple[list[tuple], list[tuple]]]:
    """Every table: its columns (name, type, null, default) and its rows, whole."""
    insp = inspect(engine)
    out = {}
    for table in insp.get_table_names():
        if table == "alembic_version":
            continue
        columns = [
            (c["name"], str(c["type"]), c["nullable"], str(c["default"]))
            for c in insp.get_columns(table)
        ]
        out[table] = (columns, _rows(engine, table, [c[0] for c in columns]))
    return out


@pytest.fixture
def filled():
    """A database at 0026 with rows in every table the past version filled, and some more."""
    engine = create_engine("sqlite://", poolclass=StaticPool)
    raw = engine.raw_connection()
    raw.executescript(ERA.read_text("utf-8"))
    raw.commit()
    _move(engine, "upgrade", "0026")
    with engine.begin() as conn:
        for sql in FILL:
            conn.execute(text(sql))
    yield engine
    engine.dispose()


def _assert_nothing_moved(engine, before) -> None:
    for table, (columns, rows) in before.items():
        assert _rows(engine, table, [c[0] for c in columns]) == rows, table


def test_the_database_is_not_empty(filled):
    """The control: the tests below compare rows that are there."""
    before = _snapshot(filled)
    for table in ("work_entries", "breaks", "freelance_blocks", "freelance_payouts", "accounts"):
        assert before[table][1], table
    assert len(before["freelance_tax_years"][1]) == 2
    assert not NEW_TABLES & set(before)


def test_up_adds_two_empty_tables_and_an_empty_day(filled):
    before = _snapshot(filled)
    _move(filled, "upgrade", "0027")
    after = _snapshot(filled)
    assert set(after) == set(before) | NEW_TABLES
    assert all(after[t][1] == [] for t in NEW_TABLES)
    _assert_nothing_moved(filled, before)
    # the one column added, last and empty
    added = [c for c in after["freelance_tax_years"][0] if c[0] == "start_date"]
    assert added == [("start_date", "DATE", True, "None")]
    assert _rows(filled, "freelance_tax_years", ["start_date"]) == [(None,), (None,)]
    unchanged = set(before) - {"freelance_tax_years"}
    assert {t: after[t] for t in unchanged} == {t: before[t] for t in unchanged}


def test_down_takes_them_away_and_up_again_starts_empty(filled):
    before = _snapshot(filled)
    _move(filled, "upgrade", "0027")
    with filled.begin() as conn:
        conn.execute(text("UPDATE freelance_tax_years SET start_date = '2026-10-30'"))
        conn.execute(
            text(
                "INSERT INTO freelance_expenses (date, category, what, amount)"
                " VALUES ('2026-11-02', 'equipment', 'Laptop', 1200)"
            )
        )
        conn.execute(
            text("INSERT INTO freelance_tax_payments VALUES (2026, 'Q1', '2026-04-15', 100)")
        )
    # what is left out: all of it for work, not spread, not paid
    assert _rows(filled, "freelance_expenses", ["deductible_share", "spread", "paid_on"]) == [
        (1.0, 0, None)
    ]
    _move(filled, "downgrade", "0026")
    assert _snapshot(filled) == before
    _move(filled, "upgrade", "0027")
    after = _snapshot(filled)
    assert all(after[t][1] == [] for t in NEW_TABLES)
    assert _rows(filled, "freelance_tax_years", ["start_date"]) == [(None,), (None,)]
    _assert_nothing_moved(filled, before)


EXPENSE = "INSERT INTO freelance_expenses (date, category, what, amount, deductible_share) VALUES"
PAYMENT = "INSERT INTO freelance_tax_payments (year, period, paid_on, amount) VALUES"


@pytest.mark.parametrize(
    ("sql", "ok"),
    [
        (f"{EXPENSE} ('2026-11-02', 'other', 'x', 0.01, 0)", True),
        (f"{EXPENSE} ('2026-11-02', 'other', 'x', 0, 1)", False),
        (f"{EXPENSE} ('2026-11-02', 'other', 'x', -5, 1)", False),
        (f"{EXPENSE} ('2026-11-02', 'other', 'x', 5, 1.1)", False),
        (f"{EXPENSE} ('2026-11-02', 'food', 'x', 5, 1)", False),
        (f"{PAYMENT} (2026, 'year', '2027-06-20', -120)", True),
        (f"{PAYMENT} (2026, 'Q4', '2027-01-20', 0)", True),
        (f"{PAYMENT} (2026, 'Q4', '2027-01-20', -1)", False),
        (f"{PAYMENT} (2026, 'Q5', '2027-01-20', 1)", False),
        (f"{PAYMENT} (2026, 'Q1', '2026-04-20', 1), (2026, 'Q1', '2026-04-21', 2)", False),
    ],
)
def test_the_database_itself_refuses_what_makes_no_sense(filled, sql, ok):
    _move(filled, "upgrade", "0027")
    if ok:
        with filled.begin() as conn:
            conn.execute(text(sql))
        return
    with pytest.raises(IntegrityError), filled.begin() as conn:
        conn.execute(text(sql))
