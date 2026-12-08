"""bin/kronos.py against a Kronos with its sign-in on: where the token comes from, that it is sent
and never printed, and what a 401 turns into (exit 4 with the way out, not a vague API error)."""

from __future__ import annotations

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("kronos_cli_auth", REPO / "bin" / "kronos.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


k = _load()
TOKEN = "kronos_pat_" + "x" * 43


class TestTokenResolution:
    def test_env_wins_over_file(self, tmp_path):
        env_file = tmp_path / "kronos.env"
        env_file.write_text("KRONOS_PROD_TOKEN=from-file\n", encoding="utf-8")
        assert k.resolve_token("prod", {"KRONOS_PROD_TOKEN": " from-env "}, env_file) == (
            "from-env",
            "env",
        )
        assert k.resolve_token("prod", {}, env_file) == ("from-file", "file")
        assert k.resolve_token("int", {}, env_file) == (None, "unset")

    def test_blank_is_unset(self, tmp_path):
        assert k.resolve_token("local", {"KRONOS_LOCAL_TOKEN": "  "}, tmp_path / "x.env") == (
            None,
            "unset",
        )


class TestTheTokenIsSent:
    def test_bearer_header(self):
        api = k.Api("https://kronos.example", "prod", TOKEN)
        assert ("Authorization", f"Bearer {TOKEN}") in api.opener.addheaders

    def test_no_token_no_header(self):
        api = k.Api("https://kronos.example", "prod")
        assert not any(name == "Authorization" for name, _ in api.opener.addheaders)

    def test_plain_http_to_another_host_warns(self, capsys):
        k.Api("http://kronos.example", "prod", TOKEN)
        assert "plain http" in capsys.readouterr().err

    @pytest.mark.parametrize("url", ["http://localhost:8765", "http://127.0.0.1:9", "https://x.io"])
    def test_no_warning_where_it_is_safe(self, capsys, url):
        k.Api(url, "local", TOKEN)
        assert capsys.readouterr().err == ""


class _FakeApi(k.Api):
    def __init__(self, status: int, body: bytes = b'{"detail": "Sign in first."}') -> None:
        super().__init__("https://kronos.example", "prod")
        self._answer = (status, body)

    def raw(self, method, path, body=None):
        return self._answer


class TestA401:
    def test_a_call_exits_4_and_says_what_to_do(self, monkeypatch):
        monkeypatch.delenv("KRONOS_PROD_TOKEN", raising=False)
        monkeypatch.setattr(k, "ENV_FILE", Path("/nonexistent/kronos.env"))
        with pytest.raises(k.Fail) as exc:
            _FakeApi(401).get("/api/entries")
        assert exc.value.code == k.EXIT_AUTH == 4
        assert "KRONOS_PROD_TOKEN" in str(exc.value) and "no token is set" in str(exc.value)

    def test_a_refused_token_is_told_apart(self, monkeypatch):
        monkeypatch.setenv("KRONOS_PROD_TOKEN", TOKEN)
        with pytest.raises(k.Fail) as exc:
            _FakeApi(401).get("/api/entries")
        assert "refused the token" in str(exc.value)
        assert TOKEN not in str(exc.value)

    def test_the_safety_backup_fails_closed_with_exit_4(self, tmp_path):
        with pytest.raises(k.Fail) as exc:
            k.take_backup(_FakeApi(401), tmp_path / "prod")
        assert exc.value.code == k.EXIT_AUTH
        assert "nothing was written" in str(exc.value)
        assert not (tmp_path / "prod").exists()

    def test_other_errors_are_unchanged(self):
        with pytest.raises(k.ApiError) as exc:
            _FakeApi(409, b'{"detail": "taken"}').get("/api/entries")
        assert exc.value.status == 409


class _Server:
    """A local HTTP server on a free port; ``seen`` holds the Authorization of every request."""

    def __init__(self, answer):
        seen = self.seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                seen.append(self.headers.get("Authorization"))
                answer(self)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestARedirect:
    """urllib follows a redirect with every header of the opener, the token included, to any host.
    The CLI does not follow it: the token goes only to the address it was given."""

    @pytest.fixture
    def elsewhere(self):
        def ok(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.end_headers()
            handler.wfile.write(b"[]")

        server = _Server(ok)
        yield server
        server.close()

    @pytest.mark.parametrize("code", [301, 302, 307, 308])
    def test_the_token_does_not_follow_it(self, elsewhere, code):
        def moved(handler):
            handler.send_response(code)
            handler.send_header("Location", elsewhere.url + "/api/entries")
            handler.end_headers()

        here = _Server(moved)
        try:
            with pytest.raises(k.Fail) as exc:
                k.Api(here.url, "local", TOKEN).get("/api/entries")
        finally:
            here.close()
        assert here.seen == [f"Bearer {TOKEN}"]
        assert elsewhere.seen == []
        assert exc.value.code == k.EXIT_UNREACHABLE
        assert elsewhere.url in str(exc.value) and "KRONOS_LOCAL_URL" in str(exc.value)
        assert TOKEN not in str(exc.value)

    def test_without_a_redirect_the_token_arrives(self, elsewhere):
        assert k.Api(elsewhere.url, "local", TOKEN).get("/api/entries") == []
        assert elsewhere.seen == [f"Bearer {TOKEN}"]


class TestTargets:
    def test_says_where_the_token_comes_from_never_what_it_is(self, monkeypatch, capsys, tmp_path):
        env_file = tmp_path / "kronos.env"
        env_file.write_text("KRONOS_INT_TOKEN=kronos_pat_file\n", encoding="utf-8")
        monkeypatch.setattr(k, "ENV_FILE", env_file)
        monkeypatch.setenv("KRONOS_PROD_URL", "https://prod.example")
        monkeypatch.setenv("KRONOS_PROD_TOKEN", TOKEN)
        monkeypatch.delenv("KRONOS_LOCAL_TOKEN", raising=False)
        assert k.main(["--json", "targets"]) == 0
        out = capsys.readouterr().out
        assert TOKEN not in out and "kronos_pat_file" not in out
        doc = json.loads(out)
        assert doc["prod"]["token"] == "env"
        assert doc["int"]["token"] == "file"
        assert doc["local"]["token"] == "unset"


class _RestoreApi(k.Api):
    """A server that takes a restore and answers what the real one does with the sign-in on."""

    def __init__(self) -> None:
        super().__init__("https://kronos.example", "prod", TOKEN)
        self.calls: list[tuple[str, str]] = []

    def raw(self, method, path, body=None):
        self.calls.append((method, path))
        if path == "/api/backup":
            return 200, json.dumps({"version": 6, "entries": []}).encode()
        answer = {"restored_entries": 1, "closed_sessions": 2, "revoked_tokens": 3,
                  "signed_out": True}  # fmt: skip
        return 200, json.dumps(answer).encode()


class TestRestore:
    def test_says_that_its_own_token_is_gone(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("KRONOS_BACKUP_DIR", str(tmp_path / "backups"))
        snapshot = tmp_path / "snap.json"
        snapshot.write_text(json.dumps({"version": 6, "entries": [{}]}), encoding="utf-8")
        api = _RestoreApi()
        ctx = k.Ctx("prod", api, as_json=False)
        args = k.build_parser().parse_args(["restore", str(snapshot), "--yes"])
        assert k.cmd_restore(ctx, args) == k.EXIT_OK
        out = capsys.readouterr().out
        assert "revoked 3 CLI token(s), KRONOS_PROD_TOKEN included" in out
        assert "make a new token" in out
        assert api.calls == [("GET", "/api/backup"), ("POST", "/api/restore")]
