"""services/secretbox.py: the key (where it comes from, what it looks like, the file it makes) and
the sealed form (round trip, a new nonce each time, tampering and wrong keys refused, said)."""

from __future__ import annotations

import base64
import os

import pytest
from app.services import secretbox
from app.services.secretbox import Key, KeyProblem

SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


@pytest.fixture
def key() -> Key:
    return Key(os.urandom(32), "test")


@pytest.fixture
def key_file(monkeypatch, tmp_path):
    path = tmp_path / "keys" / "kronos.key"
    monkeypatch.setenv("KRONOS_SECRET_KEY_FILE", str(path))
    monkeypatch.delenv("KRONOS_SECRET_KEY", raising=False)
    return path


class TestSealing:
    def test_round_trip(self, key):
        sealed = secretbox.seal(SECRET, key)
        assert sealed.startswith(f"v1:{key.key_id}:")
        assert SECRET not in sealed
        assert secretbox.unseal(sealed, key) == SECRET

    def test_a_new_nonce_every_time(self, key):
        assert secretbox.seal(SECRET, key) != secretbox.seal(SECRET, key)

    def test_it_fits_the_column(self, key):
        assert len(secretbox.seal(SECRET, key)) <= 255

    def test_a_missing_key_is_said(self, key):
        with pytest.raises(KeyProblem, match="missing"):
            secretbox.unseal(secretbox.seal(SECRET, key), None)

    def test_a_wrong_key_is_said_not_misread(self, key):
        other = Key(os.urandom(32), "other")
        with pytest.raises(KeyProblem, match="not the one"):
            secretbox.unseal(secretbox.seal(SECRET, key), other)

    def test_tampering_is_refused(self, key):
        version, kid, nonce, ciphertext = secretbox.seal(SECRET, key).split(":")
        flipped = ciphertext[:-2] + ("A" if ciphertext[-2] != "A" else "B") + ciphertext[-1]
        with pytest.raises(KeyProblem, match="altered"):
            secretbox.unseal(":".join([version, kid, nonce, flipped]), key)

    def test_a_value_of_another_purpose_is_refused(self, key):
        # same key, same format, but sealed without the secret's associated data
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        nonce = os.urandom(12)
        raw = AESGCM(key.raw).encrypt(nonce, SECRET.encode(), b"something else")
        b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
        with pytest.raises(KeyProblem):
            secretbox.unseal(f"v1:{key.key_id}:{b64(nonce)}:{b64(raw)}", key)

    @pytest.mark.parametrize("value", ["", SECRET, "v2:x:y:z", "v1:only:three"])
    def test_what_is_sealed(self, value):
        assert secretbox.is_sealed(value) is value.startswith("v1:")
        if value.startswith("v1:") and value.count(":") != 3:
            with pytest.raises(KeyProblem, match="format"):
                secretbox.unseal(value, Key(os.urandom(32), "k"))

    def test_the_key_id_reveals_nothing_and_is_stable(self):
        raw = bytes(range(32))
        assert Key(raw, "a").key_id == Key(raw, "b").key_id
        assert len(Key(raw, "a").key_id) == 8 and raw.hex()[:8] != Key(raw, "a").key_id


class TestTheKey:
    def test_formats(self):
        raw = os.urandom(32)
        assert secretbox.parse_key(raw.hex(), "x") == raw
        assert secretbox.parse_key(base64.urlsafe_b64encode(raw).decode(), "x") == raw
        assert secretbox.parse_key(base64.urlsafe_b64encode(raw).decode().rstrip("="), "x") == raw
        assert secretbox.parse_key(" " + raw.hex() + "\n", "x") == raw

    @pytest.mark.parametrize("text", ["", "short", "00" * 16, "00" * 33, "not base64 at all !!"])
    def test_not_a_key(self, text):
        with pytest.raises(KeyProblem, match="not a Kronos key"):
            secretbox.parse_key(text, "KRONOS_SECRET_KEY")

    def test_new_key_text(self):
        assert len(secretbox.parse_key(secretbox.new_key_text(), "x")) == 32

    def test_none_anywhere(self, key_file):
        assert secretbox.load_key() is None
        assert secretbox.key_location() == str(key_file)

    def test_env_wins_over_the_file(self, key_file, monkeypatch):
        secretbox.create_key_file()
        text = secretbox.new_key_text()
        monkeypatch.setenv("KRONOS_SECRET_KEY", text)
        key = secretbox.load_key()
        assert key.source == "KRONOS_SECRET_KEY"
        assert key.raw == secretbox.parse_key(text, "x")
        assert secretbox.key_location() == "KRONOS_SECRET_KEY"

    def test_a_bad_env_key_is_said(self, monkeypatch):
        monkeypatch.setenv("KRONOS_SECRET_KEY", "oops")
        with pytest.raises(KeyProblem, match="KRONOS_SECRET_KEY"):
            secretbox.load_key()

    def test_the_file_is_made_private_and_never_overwritten(self, key_file, capsys):
        made = secretbox.create_key_file()
        if os.name == "posix":  # Windows has no mode bits
            assert key_file.stat().st_mode & 0o777 == 0o600
            assert key_file.parent.stat().st_mode & 0o077 == 0
        assert "Back it up apart from the database" in capsys.readouterr().err
        again = secretbox.create_key_file()  # exists: the same key, not a new one
        assert again.raw == made.raw == secretbox.load_key().raw

    @pytest.mark.parametrize("under", ["the-file", "the-file/deeper"])
    def test_a_folder_it_cannot_make_is_said(self, monkeypatch, tmp_path, under):
        """Under a regular file no folder can be made, whoever runs the tests (root included)."""
        (tmp_path / "the-file").write_text("x")
        monkeypatch.setenv("KRONOS_SECRET_KEY_FILE", str(tmp_path / under / "kronos.key"))
        with pytest.raises(KeyProblem, match="cannot write the key file") as exc:
            secretbox.create_key_file()
        assert "KRONOS_SECRET_KEY" in str(exc.value)  # and what to do about it

    def test_a_read_only_folder_is_said(self, monkeypatch, tmp_path):
        """The everyday case, a folder without write permission. Root writes through permission
        bits, so for root it is the test above that covers the refusal."""
        locked = tmp_path / "locked"
        locked.mkdir(mode=0o500)
        monkeypatch.setenv("KRONOS_SECRET_KEY_FILE", str(locked / "kronos.key"))
        if os.access(locked, os.W_OK):
            pytest.skip("this user writes through permission bits (root)")
        with pytest.raises(KeyProblem, match="cannot write the key file"):
            secretbox.create_key_file()

    @pytest.mark.skipif(os.name != "posix", reason="Windows has no mode bits to flag")
    def test_a_readable_by_all_file_is_flagged(self, key_file):
        secretbox.create_key_file()
        assert not secretbox.file_too_open(key_file)
        key_file.chmod(0o644)
        assert secretbox.file_too_open(key_file)
