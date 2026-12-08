"""The sign-in's building blocks, with no server: TOTP against the RFC's own vectors, the password
hash, the recovery codes, the lockout schedule and the config switches."""

from __future__ import annotations

import base64
import re

import pytest
from app import config
from app.services import auth

# RFC 6238, appendix B: the SHA-1 key is the ASCII "12345678901234567890"
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()


class TestTotp:
    @pytest.mark.parametrize(
        "unix, expected",
        [
            (59, "94287082"),
            (1111111109, "07081804"),
            (1111111111, "14050471"),
            (1234567890, "89005924"),
            (2000000000, "69279037"),
            (20000000000, "65353130"),
        ],
    )
    def test_rfc6238_vectors(self, unix, expected):
        assert auth.totp_code(RFC_SECRET, unix // 30, digits=8) == expected

    def test_six_digits_is_the_tail_of_the_eight(self):
        assert auth.totp_code(RFC_SECRET, 59 // 30) == "287082"

    def test_now_and_one_step_either_side_match(self):
        t = 1_900_000_000.0
        step = auth.totp_step(t)
        for delta in (-1, 0, 1):
            code = auth.totp_code(RFC_SECRET, step + delta)
            assert auth.match_totp(RFC_SECRET, code, None, at=t) == step + delta

    def test_two_steps_away_does_not_match(self):
        t = 1_900_000_000.0
        step = auth.totp_step(t)
        for delta in (-2, 2):
            assert (
                auth.match_totp(RFC_SECRET, auth.totp_code(RFC_SECRET, step + delta), None, t)
                is None
            )

    def test_a_used_step_never_matches_again(self):
        t = 1_900_000_000.0
        step = auth.totp_step(t)
        code = auth.totp_code(RFC_SECRET, step)
        assert auth.match_totp(RFC_SECRET, code, step, at=t) is None
        assert auth.match_totp(RFC_SECRET, code, step - 1, at=t) == step

    @pytest.mark.parametrize("junk", ["", "12345", "1234567", "abcdef", None, "12 34 5x"])
    def test_junk_never_matches(self, junk):
        assert auth.match_totp(RFC_SECRET, junk, None, at=59) is None

    def test_spaces_inside_a_code_are_fine(self):
        t = 1_900_000_000.0
        code = auth.totp_code(RFC_SECRET, auth.totp_step(t))
        assert auth.match_totp(RFC_SECRET, f"{code[:3]} {code[3:]}", None, at=t) is not None

    def test_new_secret_is_160_bits_of_base32(self):
        secret = auth.new_totp_secret()
        assert re.fullmatch(r"[A-Z2-7]{32}", secret)
        assert len(auth._secret_bytes(secret)) == 20
        assert secret != auth.new_totp_secret()

    def test_otpauth_uri(self):
        uri = auth.otpauth_uri("ABC", "me@home")
        assert uri.startswith("otpauth://totp/Kronos:me@home?secret=ABC&issuer=Kronos")
        assert "digits=6" in uri and "period=30" in uri

    def test_qr_is_an_svg_data_uri(self):
        assert auth.qr_data_uri("otpauth://totp/x").startswith("data:image/svg+xml")


class TestPasswords:
    @pytest.fixture(autouse=True)
    def _fast(self, monkeypatch):
        monkeypatch.setattr(auth, "SCRYPT_N", 2**10)

    def test_round_trip(self):
        stored = auth.hash_password("correct horse battery")
        assert stored.startswith("scrypt$1024$8$1$")
        assert "correct horse" not in stored
        assert auth.verify_password("correct horse battery", stored)
        assert not auth.verify_password("correct horse batterY", stored)

    def test_salted(self):
        assert auth.hash_password("same password") != auth.hash_password("same password")

    def test_the_cost_travels_with_the_hash(self, monkeypatch):
        stored = auth.hash_password("a long password")
        monkeypatch.setattr(auth, "SCRYPT_N", 2**11)  # raising the cost later keeps old hashes good
        assert auth.verify_password("a long password", stored)

    @pytest.mark.parametrize("stored", ["", "plain", "bcrypt$x$y$z$a$b", "scrypt$x$8$1$AA==$AA=="])
    def test_malformed_hashes_are_false_not_errors(self, stored):
        assert auth.verify_password("whatever", stored) is False

    def test_policy(self):
        assert auth.password_problem("short") is not None
        assert auth.password_problem("x" * 257) is not None
        assert auth.password_problem("alice12345", "Alice12345") is not None
        assert auth.password_problem("ten chars!") is None

    @pytest.mark.parametrize("name", ["me", "a.b-c_d@e", "x" * 64])
    def test_good_usernames(self, name):
        assert auth.username_problem(name) is None

    @pytest.mark.parametrize("name", ["", "has space", "x" * 65, "<script>", "ñ"])
    def test_bad_usernames(self, name):
        assert auth.username_problem(name) is not None


class TestCodesAndTokens:
    def test_recovery_code_shape(self):
        codes = {auth.new_recovery_code() for _ in range(50)}
        assert len(codes) == 50
        for code in codes:
            assert re.fullmatch(r"[a-z2-9]{5}-[a-z2-9]{5}", code)
            assert not set(code) & set("01ilo")  # nothing that reads twice ways off paper

    @pytest.mark.parametrize("typed", ["ABCDE-FGHJK", "abcdefghjk", " abcde fghjk ", "abcde-fghjk"])
    def test_recovery_code_normalizes(self, typed):
        assert auth.normalize_recovery_code(typed) == "abcde-fghjk"

    def test_api_token_shape(self):
        token = auth.new_api_token()
        assert token.startswith("kronos_pat_") and len(token) > 40

    def test_hash_is_sha256_hex(self):
        assert auth.sha256_hex("x") == (
            "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"
        )


class TestLockout:
    @pytest.mark.parametrize(
        "failures, seconds",
        [(0, 0), (4, 0), (5, 30), (6, 60), (7, 120), (9, 480), (10, 900), (50, 900)],
    )
    def test_schedule(self, failures, seconds):
        assert auth.lock_seconds(failures) == seconds


class TestSetupCode:
    def test_random_code_is_made_once_and_printed(self, monkeypatch, capsys):
        monkeypatch.delenv("KRONOS_SETUP_CODE", raising=False)
        auth.forget_setup_code()
        try:
            code = auth.setup_code()
            assert re.fullmatch(r"[A-Z2-9]{4}(-[A-Z2-9]{4}){3}", code)
            assert auth.setup_code() == code
            err = capsys.readouterr().err
            assert code in err and "/setup" in err
            assert err.count(code) == 1  # printed once, not on every call
            assert auth.setup_code_matches(code.lower().replace("-", " "))
            assert not auth.setup_code_matches("")
            assert not auth.setup_code_matches("AAAA-AAAA-AAAA-AAAA")
        finally:
            auth.forget_setup_code()

    def test_a_short_fixed_code_is_ignored(self, monkeypatch, capsys):
        monkeypatch.setenv("KRONOS_SETUP_CODE", "1234")
        monkeypatch.setattr(auth, "_weak_code_warned", False)
        auth.forget_setup_code()
        try:
            code = auth.setup_code()
            assert code != "1234" and len(code) == 19
            assert not auth.setup_code_matches("1234")
            assert "ignored" in capsys.readouterr().err
        finally:
            auth.forget_setup_code()

    def test_env_fixes_the_code(self, monkeypatch):
        monkeypatch.setenv("KRONOS_SETUP_CODE", "my-own-code-123")
        assert auth.setup_code() == "my-own-code-123"
        assert auth.setup_code_matches("MY OWN CODE 123")


class TestConfig:
    @pytest.mark.parametrize("value", ["on", "ON", "true", "1", "yes", " on "])
    def test_on(self, monkeypatch, value):
        monkeypatch.setenv("KRONOS_AUTH", value)
        assert config.auth_enabled()

    @pytest.mark.parametrize("value", ["", "off", "0", "false", "no", "maybe"])
    def test_off(self, monkeypatch, value):
        monkeypatch.setenv("KRONOS_AUTH", value)
        assert not config.auth_enabled()

    def test_off_when_unset(self, monkeypatch):
        monkeypatch.delenv("KRONOS_AUTH", raising=False)
        assert not config.auth_enabled()

    def test_cookie_secure_modes(self, monkeypatch):
        for raw, mode in [("", "auto"), ("auto", "auto"), ("true", "true"), ("1", "true"),
                          ("false", "false"), ("off", "false"), ("bogus", "auto")]:  # fmt: skip
            monkeypatch.setenv("KRONOS_COOKIE_SECURE", raw)
            assert config.auth_cookie_secure_mode() == mode, raw

    def test_session_lengths(self, monkeypatch):
        monkeypatch.delenv("KRONOS_SESSION_DAYS", raising=False)
        assert config.auth_session_days() == 30
        monkeypatch.setenv("KRONOS_SESSION_DAYS", "2.5")
        assert config.auth_session_days() == 2.5
        monkeypatch.setenv("KRONOS_SESSION_DAYS", "-1")
        assert config.auth_session_days() == 30
        monkeypatch.setenv("KRONOS_SESSION_IDLE_DAYS", "nonsense")
        assert config.auth_session_idle_days() == 7
