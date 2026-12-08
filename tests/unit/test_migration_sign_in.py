"""Migration 0021 adds the sign-in's four tables and touches nothing else; down removes them."""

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

        _move(engine, "upgrade", "head")
        assert _tables(engine) >= AUTH_TABLES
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


def test_0022_down_opens_the_seal_with_the_key(monkeypatch, tmp_path):
    from app.services import secretbox

    monkeypatch.setenv("KRONOS_SECRET_KEY_FILE", str(tmp_path / "kronos.key"))
    key = secretbox.create_key_file()
    engine = _enrolled_at_0021()
    try:
        _move(engine, "upgrade", "0022")
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE auth_users SET totp_secret = :v"),
                {"v": secretbox.seal(SECRET, key)},
            )
        _move(engine, "downgrade", "0021")
        assert _one(engine, "SELECT totp_secret FROM auth_users") == SECRET
        assert "scope" not in {c["name"] for c in inspect(engine).get_columns("auth_api_tokens")}
    finally:
        engine.dispose()


def test_0022_down_without_the_key_changes_nothing(monkeypatch, tmp_path):
    from app.services import secretbox

    monkeypatch.setenv("KRONOS_SECRET_KEY_FILE", str(tmp_path / "kronos.key"))
    key = secretbox.create_key_file()
    engine = _enrolled_at_0021()
    try:
        _move(engine, "upgrade", "0022")
        sealed = secretbox.seal(SECRET, key)
        with engine.begin() as conn:
            conn.execute(text("UPDATE auth_users SET totp_secret = :v"), {"v": sealed})
        (tmp_path / "kronos.key").unlink()
        with pytest.raises(RuntimeError, match="needs the key"):
            _move(engine, "downgrade", "0021")
        assert _one(engine, "SELECT version_num FROM alembic_version") == "0022"
        assert _one(engine, "SELECT totp_secret FROM auth_users") == sealed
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
