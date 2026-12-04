# SPDX-License-Identifier: Apache-2.0
"""Checking public-key signatures without native code: ECDSA on P-256 with SHA-256 (ES256)
and RSA PKCS #1 v1.5 with SHA-256 (RS256), as passkeys (WebAuthn) and OpenID Connect ID tokens
use them, plus JSON Web Keys and compact JSON Web Tokens.

Only verification lives here: it handles public data, so plain integer arithmetic is fine (no
secret leaks through timing). Signing is left to the parties that hold the keys.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "EcKey",
    "RsaKey",
    "SignatureError",
    "b64url_decode",
    "b64url_encode",
    "jwk_key",
    "jwt_decode",
    "verify",
]


class SignatureError(ValueError):
    """A signature, key or token that does not check out."""


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def b64url_decode(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError) as exc:
        raise SignatureError("invalid base64url data") from exc


# ---------------------------------------------------------------- P-256
P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)

Point = tuple[int, int] | None


def _add(p1: Point, p2: Point) -> Point:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % P == 0:
            return None
        slope = (3 * x1 * x1 + A) * pow(2 * y1, -1, P) % P
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (slope * slope - x1 - x2) % P
    return x3, (slope * (x1 - x3) - y1) % P


def _multiply(k: int, point: Point) -> Point:
    result: Point = None
    addend = point
    while k:
        if k & 1:
            result = _add(result, addend)
        addend = _add(addend, addend)
        k >>= 1
    return result


def on_curve(x: int, y: int) -> bool:
    return 0 <= x < P and 0 <= y < P and (y * y - (x * x * x + A * x + B)) % P == 0


@dataclass(frozen=True)
class EcKey:
    """A P-256 public key."""

    x: int
    y: int

    def __post_init__(self) -> None:
        if not on_curve(self.x, self.y):
            raise SignatureError("the point is not on the P-256 curve")

    def verify(self, message: bytes, signature: bytes, *, der: bool = False) -> None:
        """Check an ES256 signature: raw ``r || s`` (JOSE), or DER encoded (WebAuthn)."""
        r, s = _der_signature(signature) if der else _raw_signature(signature)
        if not (0 < r < N and 0 < s < N):
            raise SignatureError("invalid signature")
        digest = int.from_bytes(hashlib.sha256(message).digest(), "big")
        w = pow(s, -1, N)
        point = _add(_multiply(digest * w % N, G), _multiply(r * w % N, (self.x, self.y)))
        if point is None or point[0] % N != r:
            raise SignatureError("invalid signature")


def _raw_signature(signature: bytes) -> tuple[int, int]:
    if len(signature) != 64:
        raise SignatureError("an ES256 signature has 64 bytes")
    return int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")


def _der_signature(data: bytes) -> tuple[int, int]:
    """``(r, s)`` of a DER ``SEQUENCE { INTEGER r, INTEGER s }``."""

    def integer(at: int) -> tuple[int, int]:
        if data[at] != 0x02:
            raise SignatureError("invalid DER signature")
        length = data[at + 1]
        return int.from_bytes(data[at + 2 : at + 2 + length], "big"), at + 2 + length

    try:
        if data[0] != 0x30 or data[1] != len(data) - 2:
            raise SignatureError("invalid DER signature")
        r, at = integer(2)
        s, at = integer(at)
    except IndexError:
        raise SignatureError("invalid DER signature") from None
    if at != len(data):
        raise SignatureError("invalid DER signature")
    return r, s


# ---------------------------------------------------------------- RSA
_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


@dataclass(frozen=True)
class RsaKey:
    """An RSA public key."""

    n: int
    e: int

    def verify(self, message: bytes, signature: bytes) -> None:
        """Check an RS256 (PKCS #1 v1.5, SHA-256) signature."""
        size = (self.n.bit_length() + 7) // 8
        if size < 256 or len(signature) != size:  # 2048-bit keys at least
            raise SignatureError("invalid RSA signature or key size")
        value = int.from_bytes(signature, "big")
        if value >= self.n:
            raise SignatureError("invalid signature")
        decoded = pow(value, self.e, self.n).to_bytes(size, "big")
        digest = _SHA256_PREFIX + hashlib.sha256(message).digest()
        expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
        if not hmac.compare_digest(decoded, expected):
            raise SignatureError("invalid signature")


Key = EcKey | RsaKey


def verify(key: Key, alg: str, message: bytes, signature: bytes, *, der: bool = False) -> None:
    """Check ``signature`` of ``message`` with ``key`` for algorithm ``alg`` (ES256, RS256)."""
    if alg == "ES256" and isinstance(key, EcKey):
        key.verify(message, signature, der=der)
    elif alg == "RS256" and isinstance(key, RsaKey):
        key.verify(message, signature)
    else:
        raise SignatureError(f"unsupported algorithm {alg!r} for this key")


# ---------------------------------------------------------------- JWK and JWT
def jwk_key(jwk: Mapping[str, Any]) -> Key:
    """The public key of a JSON Web Key (EC P-256 or RSA)."""
    if jwk.get("kty") == "EC" and jwk.get("crv") == "P-256":
        return EcKey(_jwk_int(jwk, "x"), _jwk_int(jwk, "y"))
    if jwk.get("kty") == "RSA":
        return RsaKey(_jwk_int(jwk, "n"), _jwk_int(jwk, "e"))
    raise SignatureError(f"unsupported key type {jwk.get('kty')!r}")


def _jwk_int(jwk: Mapping[str, Any], name: str) -> int:
    value = jwk.get(name)
    if not isinstance(value, str):
        raise SignatureError(f"the key has no {name!r}")
    return int.from_bytes(b64url_decode(value), "big")


def jwt_decode(
    token: str,
    keys: Iterable[Mapping[str, Any]],
    *,
    issuer: str,
    audience: str,
    leeway: int = 60,
    now: float | None = None,
) -> dict[str, Any]:
    """The claims of a signed compact JWT, checked against JWKS ``keys``: signature (ES256 or
    RS256), issuer, audience, expiry and issue time. Raises :class:`SignatureError`."""
    try:
        head_b64, body_b64, sig_b64 = token.split(".")
        header = json.loads(b64url_decode(head_b64))
        claims = json.loads(b64url_decode(body_b64))
    except (ValueError, AttributeError) as exc:
        raise SignatureError("malformed token") from exc
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise SignatureError("malformed token")
    alg = header.get("alg")
    if alg not in ("ES256", "RS256"):
        raise SignatureError(f"unsupported algorithm {alg!r}")
    candidates = [
        k for k in keys
        if (not header.get("kid") or k.get("kid") == header["kid"])
        and k.get("use", "sig") == "sig"
        and (k.get("alg") in (None, alg))
    ]  # fmt: skip
    message = f"{head_b64}.{body_b64}".encode()
    signature = b64url_decode(sig_b64)
    for candidate in candidates:
        try:
            verify(jwk_key(candidate), alg, message, signature)
            break
        except SignatureError:
            continue
    else:
        raise SignatureError("no key verifies the token's signature")
    moment = time.time() if now is None else now
    if claims.get("iss") != issuer:
        raise SignatureError("the token comes from another issuer")
    aud = claims.get("aud")
    if audience not in (aud if isinstance(aud, list) else [aud]):
        raise SignatureError("the token is meant for another client")
    exp = claims.get("exp")
    if not isinstance(exp, int | float) or exp + leeway < moment:
        raise SignatureError("the token has expired")
    iat = claims.get("iat")
    if isinstance(iat, int | float) and iat - leeway > moment:
        raise SignatureError("the token is issued in the future")
    return claims
