"""The sign-in on a real server, over real HTTP: uvicorn, a migrated SQLite file, real cookies.

One Kronos is started for the module with ``KRONOS_AUTH=on`` and no fixed setup code, so the
test does what a person does on the first boot: reads the code from the server's log, enrolls
with a real cookie jar, and makes a CLI token. Then the two tools the deploy scripts trust are
run against it as subprocesses: ``bin/smoke.py`` (with a read-only token and ``--expect-auth``:
green; without the token: red) and ``bin/kronos.py`` (with a token: exit 0; without: exit 4; a
write with the read-only token: refused). The database file on disk is read byte by byte: the
authenticator secret is not in it, and its key sits in its own folder, readable by its owner only.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from app.services import auth

REPO = Path(__file__).resolve().parents[2]
USER, PASSWORD = "ana", "a long enough password"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _env(tmp: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("KRONOS_")}
    env.update(
        DATABASE_URL=f"sqlite:///{(tmp / 'data' / 'kronos.db').as_posix()}",
        KRONOS_DATA_DIR=str(tmp / "data"),
        KRONOS_SECRET_KEY_FILE=str(tmp / "keys" / "kronos.key"),
        KRONOS_AUTH="on",
        KRONOS_FX_URL="",  # never reach the internet from a test
        KRONOS_CRYPTO_URL="",
        PYTHONUNBUFFERED="1",
    )
    return env


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("live_auth")
    (tmp / "data").mkdir()
    env = _env(tmp)
    migrated = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
    )
    assert migrated.returncode == 0, migrated.stderr
    port = _free_port()
    log = tmp / "server.log"
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--no-access-log",
            ],  # fmt: skip
            cwd=REPO / "backend",
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 60
        while True:
            assert proc.poll() is None, log.read_text(encoding="utf-8")
            try:
                with urllib.request.urlopen(f"{url}/healthz", timeout=2):
                    break
            except (urllib.error.URLError, OSError):
                if time.time() > deadline:
                    raise AssertionError("server never answered:\n" + log.read_text()) from None
                time.sleep(0.3)
        yield {"url": url, "log": log, "env": env, "tmp": tmp}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


class Browser:
    """urllib with a cookie jar: what a browser keeps, and the CSRF header the page adds."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def cookie(self, name: str) -> str | None:
        return next((c.value for c in self.jar if c.name == name), None)

    def call(self, method: str, path: str, body=None, csrf: bool = True, headers=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if csrf and self.cookie("kronos_csrf"):
            req.add_header("X-CSRF-Token", self.cookie("kronos_csrf"))
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with self.opener.open(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"null")


@pytest.fixture(scope="module")
def enrolled(server):
    """Enroll as a person would: the code from the log, then the QR's secret."""
    deadline = time.time() + 10
    code = None
    while code is None and time.time() < deadline:
        m = re.search(
            r"\b([A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4})\b", server["log"].read_text()
        )
        code = m.group(1) if m else time.sleep(0.2)
    assert code, "the setup code was not printed in the server log at boot"
    browser = Browser(server["url"])
    body = {"setup_code": code, "username": USER, "password": PASSWORD}
    status, out = browser.call("POST", "/api/auth/setup/begin", body)
    assert status == 200, out
    secret = out["secret"]
    status, out = browser.call(
        "POST",
        "/api/auth/setup/complete",
        {**body, "secret": secret, "code": auth.totp_code(secret, auth.totp_step())},
    )
    assert status == 200, out
    # making tokens is a delicate change: confirm it's you (a recovery code: no clock to race)
    status, confirmed = browser.call(
        "POST",
        "/api/auth/confirm",
        {"password": PASSWORD, "recovery_code": out["recovery_codes"][0]},
    )
    assert status == 200, confirmed
    status, made = browser.call(
        "POST", "/api/auth/tokens", {"name": "live test", "scope": "read_write"}
    )
    assert status == 201, made
    status, reader = browser.call("POST", "/api/auth/tokens", {"name": "smoke", "scope": "read"})
    assert status == 201, reader
    return {
        "browser": browser,
        "token": made["token"],
        "read_token": reader["token"],
        "secret": secret,
    }


def _run(script: str, *args: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(REPO / "bin" / script), *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_anonymous_is_refused_over_real_http(server, enrolled):
    status, body = Browser(server["url"]).call("GET", "/api/entries")
    assert status == 401 and body == {"detail": "Sign in first."}


def test_the_browser_session_works_and_csrf_is_enforced(server, enrolled):
    browser = enrolled["browser"]
    assert browser.call("GET", "/api/entries")[0] == 200
    day = {"date": "2026-04-14", "day_type": "work", "start_time": "09:00", "end_time": "17:00"}
    assert browser.call("POST", "/api/entries", day, csrf=False)[0] == 403
    assert browser.call("POST", "/api/entries", day)[0] == 201
    evil = {"Origin": "https://evil.example"}
    assert browser.call("DELETE", "/api/entries/2026-04-14", headers=evil)[0] == 403

    # Then the break-glass command, on the running server's own database, signs the browser
    # out (in this test, so no other test can run after it with a dead session); the CLI
    # token survives, as close-sessions without --tokens promises.
    env = {**server["env"], "PYTHONPATH": str(REPO / "backend")}
    result = subprocess.run(
        [sys.executable, "-m", "app.auth_admin", "close-sessions"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert browser.call("GET", "/api/entries")[0] == 401
    bearer = {"Authorization": f"Bearer {enrolled['token']}"}
    assert Browser(server["url"]).call("GET", "/api/entries", headers=bearer)[0] == 200


def test_smoke_with_a_read_only_token_is_green_and_proves_the_lock(server, enrolled):
    env = {**server["env"], "KRONOS_SMOKE_TOKEN": enrolled["read_token"]}
    result = _run("smoke.py", "--expect-auth", server["url"], env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "/api/entries (no token)" in result.stdout


def test_smoke_without_the_token_is_red(server, enrolled):
    result = _run("smoke.py", server["url"], env=server["env"])
    assert result.returncode == 1


def test_the_cli_with_its_token(server, enrolled):
    env = {
        **server["env"],
        "KRONOS_LOCAL_URL": server["url"],
        "KRONOS_LOCAL_TOKEN": enrolled["token"],
    }
    result = _run("kronos.py", "check", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    result = _run("kronos.py", "--json", "today", env=env)
    assert result.returncode == 0, result.stderr


def test_the_cli_without_a_token_exits_4_with_the_way_out(server, enrolled):
    env = {**server["env"], "KRONOS_LOCAL_URL": server["url"]}
    result = _run("kronos.py", "today", env=env)
    assert result.returncode == 4
    assert "KRONOS_LOCAL_TOKEN" in result.stderr
    assert _run("kronos.py", "check", env=env).returncode == 4


def test_the_database_file_holds_no_readable_secret(server, enrolled):
    """The bytes on disk (main file and write-ahead log), as a stolen copy would have them."""
    data = server["tmp"] / "data"
    blob = b"".join(p.read_bytes() for p in data.iterdir() if p.name.startswith("kronos.db"))
    assert enrolled["secret"].encode() not in blob
    assert b"v1:" in blob  # the sealed form is there instead
    key = server["tmp"] / "keys" / "kronos.key"
    assert key.exists() and key.parent != data
    assert key.read_text().strip().encode() not in blob
    if os.name == "posix":  # Windows has no mode bits
        assert key.stat().st_mode & 0o077 == 0


def test_a_read_only_token_reads_but_cannot_write(server, enrolled):
    env = {
        **server["env"],
        "KRONOS_LOCAL_URL": server["url"],
        "KRONOS_LOCAL_TOKEN": enrolled["read_token"],
    }
    check = _run("kronos.py", "check", env=env)
    assert check.returncode == 0, check.stdout + check.stderr
    assert "access: read only" in check.stdout
    wrote = _run("kronos.py", "log", "2026-04-20", "--type", "vacation", env=env)
    assert wrote.returncode == 1
    assert "read-only" in wrote.stderr
    rw = {**env, "KRONOS_LOCAL_TOKEN": enrolled["token"]}
    assert "access: read and write" in _run("kronos.py", "check", env=rw).stdout


def test_the_cli_history_and_undo(server, enrolled):
    env = {
        **server["env"],
        "KRONOS_LOCAL_URL": server["url"],
        "KRONOS_LOCAL_TOKEN": enrolled["token"],
    }
    logged = _run("kronos.py", "log", "2026-05-04", "--type", "vacation", env=env)
    assert logged.returncode == 0, logged.stderr
    shown = _run("kronos.py", "--json", "history", "--limit", "5", env=env)
    latest = json.loads(shown.stdout)[0]
    assert latest["label"] == "Logged a day" and latest["via"] == "CLI token “live test”"
    dry = _run("kronos.py", "undo", str(latest["id"]), "--dry-run", env=env)
    assert dry.returncode == 0 and "would undo" in dry.stdout
    undone = _run("kronos.py", "undo", str(latest["id"]), env=env)
    assert undone.returncode == 0 and "Undo: Logged a day" in undone.stdout
    days = _run(
        "kronos.py", "--json", "days", "--from", "2026-05-04", "--to", "2026-05-04", env=env
    )
    assert "2026-05-04" not in days.stdout
    again = _run("kronos.py", "undo", str(latest["id"]), env=env)
    assert again.returncode == 1 and "Already undone" in again.stderr
