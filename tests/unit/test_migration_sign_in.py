"""The migrations of the sign-in, built and then withdrawn: 0021 to 0024 add its tables and
0026 takes them away again; each touches nothing else, and each comes back down. The data of
the app (the hours) goes through all of it untouched."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool

from alembic import command

REPO = Path(__file__).resolve().parents[2]
AUTH_TABLES = {"auth_users", "auth_sessions", "auth_recovery_codes", "auth_api_tokens"}


def _move(engine, verb: str, revision: str) -> None:
    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "alembic"))
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        getattr(command, verb)(cfg, revision)
        conn.commit()


def _tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def _entries(engine) -> list[tuple]:
    with engine.connect() as conn:
        return conn.execute(text("SELECT date, day_type, start_time FROM work_entries")).all()


def test_up_down_up_keeps_the_hours():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        _move(engine, "upgrade", "0020")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO work_entries (date, day_type, fraction, start_time, end_time)"
                    " VALUES ('2026-04-14', 'work', 1.0, '09:00', '17:00')"
                )
            )
        before = _tables(engine)
        assert not before & AUTH_TABLES

        _move(engine, "upgrade", "0021")
        assert _tables(engine) == before | AUTH_TABLES
        _move(engine, "upgrade", "0022")
        _move(engine, "downgrade", "0021")
        assert _entries(engine) == [("2026-04-14", "work", "09:00")]

        _move(engine, "downgrade", "0020")
        assert _tables(engine) == before
        assert _entries(engine) == [("2026-04-14", "work", "09:00")]

        _move(engine, "upgrade", "head")  # 0021 to 0024 add them, 0026 takes them away
        assert not _tables(engine) & AUTH_TABLES
        assert _entries(engine) == [("2026-04-14", "work", "09:00")]
    finally:
        engine.dispose()


def _one(engine, sql: str):
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar()


def _enrolled_at_0021():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    _move(engine, "upgrade", "0021")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO auth_users (id, username, password_hash, totp_secret, failed_logins,"
                " created_at, password_changed_at) VALUES (1, 'ana', 'scrypt$x', :s, 0,"
                " '2026-12-01', '2026-12-01')"
            ),
            {"s": SECRET},
        )
        conn.execute(
            text(
                "INSERT INTO auth_api_tokens (user_id, name, token_hash, prefix, created_at)"
                " VALUES (1, 'old cli', 'h', 'kronos_pat_abcd', '2026-12-01')"
            )
        )
    return engine


SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


def test_0022_keeps_the_old_tokens_writing():
    engine = _enrolled_at_0021()
    try:
        _move(engine, "upgrade", "0022")
        assert _one(engine, "SELECT scope FROM auth_api_tokens") == "read_write"
        assert _one(engine, "SELECT totp_secret FROM auth_users") == SECRET  # the app seals it
        with pytest.raises(Exception, match="CHECK|constraint"), engine.begin() as conn:
            conn.execute(text("UPDATE auth_api_tokens SET scope = 'admin'"))
    finally:
        engine.dispose()


def test_0024_adds_the_confirmation_and_takes_it_back():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        _move(engine, "upgrade", "0023")
        before = _tables(engine)
        _move(engine, "upgrade", "0024")
        assert _tables(engine) == before
        columns = {c["name"] for c in inspect(engine).get_columns("auth_sessions")}
        assert {"confirmed_at", "confirmed_with"} <= columns
        _move(engine, "downgrade", "0023")
        columns = {c["name"] for c in inspect(engine).get_columns("auth_sessions")}
        assert "confirmed_at" not in columns and "confirmed_with" not in columns
    finally:
        engine.dispose()


def test_0025_adds_the_history_and_takes_it_back():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        _move(engine, "upgrade", "0024")
        before = _tables(engine)
        _move(engine, "upgrade", "0025")
        assert _tables(engine) == before | {"change_sets", "change_rows"}
        _move(engine, "downgrade", "0024")
        assert _tables(engine) == before
    finally:
        engine.dispose()


def _schema(engine, prefix: str) -> dict[str, dict]:
    """The structure of the tables whose name starts with ``prefix``: columns, keys, uniques,
    checks and indexes. Not the SQL text: SQLite keeps it as written, and a table that 0022
    rebuilt lists its UNIQUE and FOREIGN KEY in an order that changes from one run to the next."""
    insp = inspect(engine)
    out: dict[str, dict] = {}
    for table in insp.get_table_names():
        if not table.startswith(prefix):
            continue
        out[table] = {
            "columns": [
                (c["name"], str(c["type"]), c["nullable"], str(c.get("default")))
                for c in insp.get_columns(table)
            ],
            "pk": insp.get_pk_constraint(table)["constrained_columns"],
            "fks": sorted(
                (tuple(f["constrained_columns"]), f["referred_table"], f["options"].get("ondelete"))
                for f in insp.get_foreign_keys(table)
            ),
            "uniques": sorted(tuple(u["column_names"]) for u in insp.get_unique_constraints(table)),
            "checks": sorted(c["sqltext"] for c in insp.get_check_constraints(table)),
            "indexes": sorted(
                (x["name"], tuple(x["column_names"])) for x in insp.get_indexes(table)
            ),
        }
    return out


SIGN_IN_TABLES = AUTH_TABLES | {"auth_passkeys", "auth_challenges", "auth_events"}


def test_0026_drops_the_sign_in_and_down_puts_it_back_as_it_was():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        _move(engine, "upgrade", "0025")
        before, schema = _tables(engine), _schema(engine, "auth_")
        assert before >= SIGN_IN_TABLES and set(schema) == SIGN_IN_TABLES
        assert sum(len(s["indexes"]) for s in schema.values()) == 5
        _move(engine, "upgrade", "0026")
        assert _tables(engine) == before - SIGN_IN_TABLES
        assert _schema(engine, "auth_") == {}
        _move(engine, "downgrade", "0025")
        assert _schema(engine, "auth_") == schema
        _move(engine, "upgrade", "head")
        assert not any(t.startswith("auth_") for t in _tables(engine))
    finally:
        engine.dispose()


def test_0026_drops_an_enrolled_sign_in_and_keeps_the_hours():
    """INT enrolled nobody, but a Kronos might have: its rows go with the tables."""
    engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        _move(engine, "upgrade", "0025")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO work_entries (date, day_type, start_time, end_time) "
                    "VALUES ('2026-04-14', 'work', '09:00', '17:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO auth_users (id, username, password_hash, totp_secret, created_at,"
                    " password_changed_at) VALUES (1, 'ana', 'x', 'y', '2026-01-01', '2026-01-01')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO auth_sessions (user_id, token_hash, csrf_token, created_at,"
                    " last_seen_at, expires_at) VALUES (1, 'h', 'c', '2026-01-01', '2026-01-01',"
                    " '2026-02-01')"
                )
            )
        hours = _entries(engine)
        _move(engine, "upgrade", "0026")
        assert not any(t.startswith("auth_") for t in _tables(engine))
        assert len(hours) == 1 and _entries(engine) == hours
    finally:
        engine.dispose()
