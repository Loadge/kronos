"""A software authenticator for the passkey tests: what a YubiKey (or a phone) answers a browser,
byte for byte, with knobs to misbehave.

It makes a real P-256 key pair, answers ``navigator.credentials.create`` with a "none" attestation
and ``navigator.credentials.get`` with a real ECDSA signature over the authenticator data and the
hash of the client data — the JSON a browser's ``PublicKeyCredential.toJSON()`` gives. What a
real key would refuse to do (sign without its PIN, sign for another site, go back in its counter)
it does on demand, so the server's refusals can be checked.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fido2 import cbor
from fido2.cose import ES256
from fido2.utils import websafe_decode, websafe_encode

UP, UV, BE, BS, AT = 0x01, 0x04, 0x08, 0x10, 0x40


class SoftKey:
    def __init__(
        self,
        origin: str = "http://testserver",
        *,
        uv: bool = True,
        counter: int = 0,
        step: int = 1,
        synced: bool = False,
    ) -> None:
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(32)
        self.origin = origin
        self.uv = uv  # the PIN / fingerprint was checked
        self.counter = counter
        self.step = step  # 0: a key that keeps no counter (many passkeys)
        self.synced = synced
        self.user_handle: bytes | None = None

    def _flags(self, attested: bool = False) -> int:
        return (
            UP
            | (UV if self.uv else 0)
            | ((BE | BS) if self.synced else 0)
            | (AT if attested else 0)
        )

    def _client_data(self, kind: str, challenge: str, origin: str | None) -> bytes:
        return json.dumps(
            {
                "type": kind,
                "challenge": challenge,
                "origin": origin or self.origin,
                "crossOrigin": False,
            }  # fmt: skip
        ).encode()

    def create(self, answer: dict, *, origin: str | None = None) -> dict:
        """The answer to ``register/begin``'s options, as the browser would post it."""
        pk = answer["options"]["publicKey"]
        self.user_handle = websafe_decode(pk["user"]["id"])
        cose = ES256.from_cryptography_key(self.private.public_key())
        credential = (
            b"\0" * 16 + struct.pack(">H", len(self.cred_id)) + self.cred_id + cbor.encode(cose)
        )
        auth_data = (
            hashlib.sha256(pk["rp"]["id"].encode()).digest()
            + bytes([self._flags(attested=True)])
            + struct.pack(">I", self.counter)
            + credential
        )
        attestation = cbor.encode({"fmt": "none", "attStmt": {}, "authData": auth_data})
        client_data = self._client_data("webauthn.create", pk["challenge"], origin)
        return {
            "id": websafe_encode(self.cred_id),
            "rawId": websafe_encode(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": websafe_encode(client_data),
                "attestationObject": websafe_encode(attestation),
            },
            "clientExtensionResults": {},
        }

    def get(
        self,
        answer: dict,
        *,
        origin: str | None = None,
        rp_id: str | None = None,
        counter: int | None = None,
        tamper: bool = False,
        user_handle: bytes | None = None,
    ) -> dict:
        """The answer to ``login/begin``'s options: a signature by this key."""
        pk = answer["options"]["publicKey"]
        if counter is None:
            self.counter += self.step
            counter = self.counter
        auth_data = (
            hashlib.sha256((rp_id or pk["rpId"]).encode()).digest()
            + bytes([self._flags()])
            + struct.pack(">I", counter)
        )
        client_data = self._client_data("webauthn.get", pk["challenge"], origin)
        signature = self.private.sign(
            auth_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256())
        )
        if tamper:
            signature = signature[:-1] + bytes([signature[-1] ^ 0x01])
        handle = user_handle if user_handle is not None else self.user_handle
        return {
            "id": websafe_encode(self.cred_id),
            "rawId": websafe_encode(self.cred_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": websafe_encode(client_data),
                "authenticatorData": websafe_encode(auth_data),
                "signature": websafe_encode(signature),
                "userHandle": websafe_encode(handle) if handle else None,
            },
            "clientExtensionResults": {},
        }
