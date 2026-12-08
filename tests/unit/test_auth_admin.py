"""``python -m app.auth_admin``: the way back in from the server's shell, and the key's care."""

from __future__ import annotations

import os
from datetime import date

import pytest
from app import auth_admin
from app.models import AuthApiToken, AuthRecoveryCode, AuthSession, AuthUser, WorkEntry
from app.services import auth, secretbox
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


@pytest.fixture
def factory(db_engine):
    return sessionmaker(bind=db_engine, autoflush=False, future=True)


@pytest.fixture
def key_file(monkeypatch, tmp_path):
    path = tmp_path / "keys" / "kronos.key"
    monkeypatch.setenv("KRONOS_SECRET_KEY_FILE", str(path))
    return path


@pytest.fixture
def enrolled(factory, monkeypatch, key_file):
    monkeypatch.setattr(auth, "SCRYPT_N", 2**10)
    db = factory()
    user = AuthUser(
        username="ana",
        password_hash=auth.hash_password("a long password"),
        totp_secret=auth.seal_totp_secret(db, SECRET),
    )
    db.add(user)
    db.flush()
    auth.replace_recovery_codes(db, user)
    auth.create_session(db, user, "ua", "1.2.3.4")
    auth.create_session(db, user, "ua", "1.2.3.5")
    auth.create_api_token(db, user, "cli", "read_write")
    auth.create_api_token(db, user, "agent", "read")
    db.add(WorkEntry(date=date(2026, 4, 14), day_type="work"))
    db.commit()
    db.close()


def _count(factory, model) -> int:
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model))


def _secret(factory) -> str:
    with factory() as db:
        return db.scalar(select(AuthUser.totp_secret))


def test_status_before_enrollment(factory, capsys):
    assert auth_admin.main(["status"], factory) == 0
    assert "nobody yet" in capsys.readouterr().out


def test_status(factory, enrolled, capsys, monkeypatch, key_file):
    monkeypatch.setenv("KRONOS_AUTH", "on")
    assert auth_admin.main(["status"], factory) == 0
    out = capsys.readouterr().out
    assert "ON" in out and "ana" in out
    assert "sessions      2" in out and "cli tokens    2 (1 read-only)" in out
    assert "10 codes left" in out
    assert f"at {key_file}" in out and "secret        sealed" in out


def test_status_says_when_the_key_is_gone(factory, enrolled, capsys, key_file):
    key_file.unlink()
    assert auth_admin.main(["status"], factory) == 1
    assert "the key is missing" in capsys.readouterr().out


def test_close_sessions_keeps_tokens_unless_asked(factory, enrolled, capsys):
    assert auth_admin.main(["close-sessions"], factory) == 0
    assert _count(factory, AuthSession) == 0 and _count(factory, AuthApiToken) == 2
    assert auth_admin.main(["close-sessions", "--tokens"], factory) == 0
    assert _count(factory, AuthApiToken) == 0


def test_reset_needs_yes(factory, enrolled, capsys):
    assert auth_admin.main(["reset"], factory) == 1
    assert _count(factory, AuthUser) == 1
    assert "--yes" in capsys.readouterr().err


def test_reset_forgets_the_enrollment_and_keeps_the_hours(factory, enrolled, capsys):
    assert auth_admin.main(["reset", "--yes"], factory) == 0
    for model in (AuthUser, AuthSession, AuthApiToken, AuthRecoveryCode):
        assert _count(factory, model) == 0, model
    assert _count(factory, WorkEntry) == 1
    assert "setup code" in capsys.readouterr().out


def test_new_key_prints_a_usable_key(capsys):
    assert auth_admin.main(["new-key"]) == 0
    text = capsys.readouterr().out.strip()
    assert len(secretbox.parse_key(text, "printed")) == 32


def test_rotate_a_key_file(factory, enrolled, key_file, capsys):
    before_value = _secret(factory)
    before_key = secretbox.load_key()
    assert auth_admin.main(["rotate-key"], factory) == 0
    after_key = secretbox.load_key()
    assert after_key.key_id != before_key.key_id
    after_value = _secret(factory)
    assert after_value != before_value and secretbox.key_id_of(after_value) == after_key.key_id
    assert secretbox.unseal(after_value, after_key) == SECRET
    olds = list(key_file.parent.glob("kronos.key.old-*"))
    assert len(olds) == 1 and not (key_file.parent / "kronos.key.new").exists()
    if os.name == "posix":  # Windows has no mode bits
        assert oct(key_file.stat().st_mode & 0o777) == "0o600"
    assert "rotated" in capsys.readouterr().out


def test_rotate_an_env_key_needs_the_new_one(factory, enrolled, key_file, monkeypatch, capsys):
    monkeypatch.setenv("KRONOS_SECRET_KEY", key_file.read_text().strip())
    assert auth_admin.main(["rotate-key"], factory) == 1
    assert "KRONOS_NEW_SECRET_KEY" in capsys.readouterr().err
    new = secretbox.new_key_text()
    monkeypatch.setenv("KRONOS_NEW_SECRET_KEY", new)
    assert auth_admin.main(["rotate-key"], factory) == 0
    monkeypatch.setenv("KRONOS_SECRET_KEY", new)
    assert secretbox.unseal(_secret(factory), secretbox.load_key()) == SECRET


def test_rotate_refuses_with_the_wrong_key(factory, enrolled, key_file, capsys):
    key_file.write_text(secretbox.new_key_text())
    before = _secret(factory)
    assert auth_admin.main(["rotate-key"], factory) == 1
    assert "not the one" in capsys.readouterr().err
    assert _secret(factory) == before  # nothing changed


def test_usage(factory):
    with pytest.raises(SystemExit) as exc:
        auth_admin.main(["explode"], factory)
    assert exc.value.code == 2


def test_the_key_file_is_private(factory, enrolled, key_file):
    if os.name == "posix":  # Windows has no mode bits
        assert os.stat(key_file).st_mode & 0o077 == 0
        assert os.stat(key_file.parent).st_mode & 0o077 == 0


def test_the_log_command_and_its_own_lines(factory, enrolled, capsys):
    assert auth_admin.main(["close-sessions"], factory) == 0
    capsys.readouterr()
    assert auth_admin.main(["log"], factory) == 0
    out = capsys.readouterr().out
    assert "Server command" in out and "close-sessions: 2 session(s), 0 token(s)" in out
    assert "server shell" in out


def test_the_log_keeps_the_reset(factory, enrolled, capsys):
    auth_admin.main(["reset", "--yes"], factory)
    capsys.readouterr()
    auth_admin.main(["log", "--limit", "5"], factory)
    assert "reset: the enrollment was forgotten" in capsys.readouterr().out


def test_an_empty_log(factory, capsys):
    assert auth_admin.main(["log"], factory) == 0
    assert "empty" in capsys.readouterr().out
