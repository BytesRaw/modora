# SPDX-License-Identifier: Apache-2.0
"""Test keys and a virtual passkey authenticator, to drive sign-ins without a browser::

    device = VirtualAuthenticator("localhost", "http://localhost")
    response = device.create(challenge, user_handle=b"7")     # registration response
    response = device.get(challenge)                           # sign-in response

Signing here is for tests only (plain integer arithmetic, not constant time).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import struct
from dataclasses import dataclass, field
from typing import Any

from modora.tools.signatures import G, N, _multiply, b64url_encode

__all__ = ["EcSigner", "RsaSigner", "VirtualAuthenticator", "cbor_encode"]


# ---------------------------------------------------------------- keys
@dataclass
class EcSigner:
    """A P-256 key pair."""

    secret: int = field(default_factory=lambda: secrets.randbelow(N - 1) + 1)

    @property
    def point(self) -> tuple[int, int]:
        point = _multiply(self.secret, G)
        assert point is not None
        return point

    def sign(self, message: bytes, *, der: bool = False) -> bytes:
        digest = int.from_bytes(hashlib.sha256(message).digest(), "big")
        while True:
            k = secrets.randbelow(N - 1) + 1
            point = _multiply(k, G)
            assert point is not None
            r = point[0] % N
            s = pow(k, -1, N) * (digest + r * self.secret) % N
            if r and s:
                break
        if not der:
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")

        def integer(value: int) -> bytes:
            raw = value.to_bytes((value.bit_length() + 8) // 8, "big")
            return b"\x02" + bytes([len(raw)]) + raw

        body = integer(r) + integer(s)
        return b"\x30" + bytes([len(body)]) + body

    def jwk(self, kid: str = "ec") -> dict[str, str]:
        x, y = self.point
        return {"kty": "EC", "crv": "P-256", "kid": kid, "use": "sig", "alg": "ES256",
                "x": b64url_encode(x.to_bytes(32, "big")),
                "y": b64url_encode(y.to_bytes(32, "big"))}  # fmt: skip

    def cose(self) -> bytes:
        x, y = self.point
        return cbor_encode({1: 2, 3: -7, -1: 1, -2: x.to_bytes(32, "big"),
                            -3: y.to_bytes(32, "big")})  # fmt: skip


def _probable_prime(bits: int) -> int:
    small = [p for p in range(3, 2000, 2) if all(p % d for d in range(3, int(p**0.5) + 1, 2))]
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if any(candidate % p == 0 for p in small):
            continue
        d, r = candidate - 1, 0
        while d % 2 == 0:
            d, r = d // 2, r + 1
        for _ in range(24):
            x = pow(secrets.randbelow(candidate - 3) + 2, d, candidate)
            if x in (1, candidate - 1):
                continue
            for _ in range(r - 1):
                x = pow(x, 2, candidate)
                if x == candidate - 1:
                    break
            else:
                break
        else:
            return candidate


_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


@dataclass
class RsaSigner:
    """A 2048-bit RSA key pair (generated in about a second)."""

    n: int = 0
    e: int = 65537
    d: int = 0

    def __post_init__(self) -> None:
        if not self.n:
            while True:
                p, q = _probable_prime(1024), _probable_prime(1024)
                phi = (p - 1) * (q - 1)
                if p != q and phi % self.e:
                    break
            self.n, self.d = p * q, pow(self.e, -1, phi)

    def sign(self, message: bytes) -> bytes:
        size = (self.n.bit_length() + 7) // 8
        digest = _SHA256_PREFIX + hashlib.sha256(message).digest()
        padded = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
        return pow(int.from_bytes(padded, "big"), self.d, self.n).to_bytes(size, "big")

    def jwk(self, kid: str = "rsa") -> dict[str, str]:
        size = (self.n.bit_length() + 7) // 8
        return {"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256",
                "n": b64url_encode(self.n.to_bytes(size, "big")),
                "e": b64url_encode(self.e.to_bytes(3, "big"))}  # fmt: skip


# ---------------------------------------------------------------- CBOR
def cbor_encode(value: Any) -> bytes:
    """Encode ints, bytes, text, lists and dicts as CBOR."""

    def head(major: int, length: int) -> bytes:
        if length < 24:
            return bytes([major << 5 | length])
        if length < 256:
            return bytes([major << 5 | 24, length])
        if length < 65536:
            return bytes([major << 5 | 25]) + struct.pack(">H", length)
        return bytes([major << 5 | 26]) + struct.pack(">I", length)

    if isinstance(value, bool) or value is None:
        return bytes([0xF5 if value is True else 0xF4 if value is False else 0xF6])
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode()
        return head(3, len(raw)) + raw
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(cbor_encode(v) for v in value)
    if isinstance(value, dict):
        return head(5, len(value)) + b"".join(
            cbor_encode(k) + cbor_encode(v) for k, v in value.items()
        )
    raise TypeError(f"cannot encode {type(value).__name__}")


# ---------------------------------------------------------------- authenticator
@dataclass
class VirtualAuthenticator:
    """One passkey for ``rp_id``, used from ``origin``."""

    rp_id: str
    origin: str
    key: EcSigner = field(default_factory=EcSigner)
    credential_id: bytes = field(default_factory=lambda: secrets.token_bytes(16))
    user_handle: bytes = b""
    count: int = 0

    def _client_data(self, kind: str, challenge: bytes) -> bytes:
        return json.dumps({"type": kind, "challenge": b64url_encode(challenge),
                           "origin": self.origin, "crossOrigin": False}).encode()  # fmt: skip

    def _auth_data(self, flags: int, attested: bytes = b"") -> bytes:
        rp_hash = hashlib.sha256(self.rp_id.encode()).digest()
        return rp_hash + bytes([flags]) + struct.pack(">I", self.count) + attested

    def create(self, challenge: bytes, user_handle: bytes = b"") -> dict[str, Any]:
        """The response of ``navigator.credentials.create()`` (fields base64url)."""
        self.user_handle = user_handle
        attested = (b"\x00" * 16 + struct.pack(">H", len(self.credential_id))
                    + self.credential_id + self.key.cose())  # fmt: skip
        auth_data = self._auth_data(0x01 | 0x04 | 0x40, attested)
        attestation = cbor_encode({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": b64url_encode(self.credential_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url_encode(self._client_data("webauthn.create", challenge)),
                "attestationObject": b64url_encode(attestation),
            },
        }

    def get(self, challenge: bytes) -> dict[str, Any]:
        """The response of ``navigator.credentials.get()`` (fields base64url)."""
        self.count += 1
        client_data = self._client_data("webauthn.get", challenge)
        auth_data = self._auth_data(0x01 | 0x04)
        signature = self.key.sign(auth_data + hashlib.sha256(client_data).digest(), der=True)
        return {
            "id": b64url_encode(self.credential_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url_encode(client_data),
                "authenticatorData": b64url_encode(auth_data),
                "signature": b64url_encode(signature),
                "userHandle": b64url_encode(self.user_handle),
            },
        }
