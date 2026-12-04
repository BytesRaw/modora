# SPDX-License-Identifier: Apache-2.0
"""Passkeys (Web Authentication): checking what a browser returns when a passkey is created
(:func:`verify_registration`) and when it signs in (:func:`verify_assertion`).

Attestation statements are not checked (any ``fmt``): the server trusts the user who adds the
passkey, not the authenticator's maker. Keys are ES256 or RS256 (COSE algorithms -7, -257).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import struct
from dataclasses import dataclass
from typing import Any

from modora.tools.signatures import (
    EcKey,
    RsaKey,
    SignatureError,
    b64url_decode,
    b64url_encode,
)

__all__ = [
    "Registration",
    "WebAuthnError",
    "cbor_decode",
    "public_key",
    "verify_assertion",
    "verify_registration",
]

FLAG_UP, FLAG_UV, FLAG_AT, FLAG_ED = 0x01, 0x04, 0x40, 0x80


class WebAuthnError(ValueError):
    """A registration or sign-in response that does not check out."""


# ---------------------------------------------------------------- CBOR (RFC 8949, the subset used)
def cbor_decode(data: bytes, at: int = 0) -> tuple[Any, int]:
    """Decode one CBOR item at ``at``; returns ``(value, offset after it)``."""
    try:
        return _item(data, at)
    except (IndexError, struct.error) as exc:
        raise WebAuthnError("truncated CBOR data") from exc


def _item(data: bytes, at: int) -> tuple[Any, int]:
    initial = data[at]
    major, info = initial >> 5, initial & 0x1F
    at += 1
    if info < 24:
        value = info
    elif info == 24:
        value, at = data[at], at + 1
    elif info == 25:
        value, at = struct.unpack_from(">H", data, at)[0], at + 2
    elif info == 26:
        value, at = struct.unpack_from(">I", data, at)[0], at + 4
    elif info == 27:
        value, at = struct.unpack_from(">Q", data, at)[0], at + 8
    else:
        raise WebAuthnError("indefinite-length CBOR is not supported")
    if major == 0:
        return value, at
    if major == 1:
        return -1 - value, at
    if major in (2, 3):
        chunk = data[at : at + value]
        if len(chunk) != value:
            raise WebAuthnError("truncated CBOR data")
        return (chunk if major == 2 else chunk.decode()), at + value
    if major == 4:
        items = []
        for _ in range(value):
            item, at = _item(data, at)
            items.append(item)
        return items, at
    if major == 5:
        mapping = {}
        for _ in range(value):
            key, at = _item(data, at)
            mapping[key], at = _item(data, at)
        return mapping, at
    if major == 7:
        simple = {20: False, 21: True, 22: None}
        if info in simple:
            return simple[info], at
    raise WebAuthnError("unsupported CBOR item")


# ---------------------------------------------------------------- keys
def public_key(cose: bytes) -> tuple[str, EcKey | RsaKey]:
    """``(algorithm, key)`` of a COSE public key."""
    key, _end = cbor_decode(cose)
    if not isinstance(key, dict):
        raise WebAuthnError("invalid public key")
    try:
        if key.get(1) == 2 and key.get(3) == -7 and key.get(-1) == 1:  # EC2, ES256, P-256
            return "ES256", EcKey(int.from_bytes(key[-2], "big"), int.from_bytes(key[-3], "big"))
        if key.get(1) == 3 and key.get(3) == -257:  # RSA, RS256
            return "RS256", RsaKey(int.from_bytes(key[-1], "big"), int.from_bytes(key[-2], "big"))
    except (KeyError, TypeError, SignatureError) as exc:
        raise WebAuthnError("invalid public key") from exc
    raise WebAuthnError("unsupported key algorithm (ES256 and RS256 are)")


# ---------------------------------------------------------------- client data and authenticator data
def _client_data(raw: bytes, kind: str, challenge: bytes, origin: str) -> None:
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise WebAuthnError("invalid client data") from exc
    if not isinstance(data, dict) or data.get("type") != kind:
        raise WebAuthnError(f"the response is not a {kind}")
    sent = data.get("challenge")
    if not isinstance(sent, str) or not hmac.compare_digest(sent, b64url_encode(challenge)):
        raise WebAuthnError("the response answers another challenge")
    if data.get("origin") != origin:
        raise WebAuthnError(f"the response comes from another origin ({data.get('origin')})")
    if data.get("crossOrigin") is True:
        raise WebAuthnError("cross-origin responses are not accepted")


@dataclass(frozen=True)
class _AuthData:
    flags: int
    sign_count: int
    credential_id: bytes | None = None
    cose_key: bytes | None = None


def _auth_data(data: bytes, rp_id: str, *, user_verification: bool) -> _AuthData:
    if len(data) < 37:
        raise WebAuthnError("invalid authenticator data")
    if not hmac.compare_digest(data[:32], hashlib.sha256(rp_id.encode()).digest()):
        raise WebAuthnError("the passkey belongs to another site")
    flags = data[32]
    if not flags & FLAG_UP:
        raise WebAuthnError("the user was not present")
    if user_verification and not flags & FLAG_UV:
        raise WebAuthnError("the user was not verified")
    (sign_count,) = struct.unpack_from(">I", data, 33)
    if not flags & FLAG_AT:
        return _AuthData(flags, sign_count)
    at = 37 + 16  # AAGUID
    (length,) = struct.unpack_from(">H", data, at)
    credential_id = data[at + 2 : at + 2 + length]
    _key, end = cbor_decode(data, at + 2 + length)
    return _AuthData(flags, sign_count, credential_id, data[at + 2 + length : end])


# ---------------------------------------------------------------- ceremonies
@dataclass(frozen=True)
class Registration:
    """A passkey to store: its id, COSE public key and signature counter."""

    credential_id: str
    public_key: bytes
    sign_count: int


def verify_registration(
    response: dict[str, Any],
    *,
    challenge: bytes,
    origin: str,
    rp_id: str,
    user_verification: bool = False,
) -> Registration:
    """Check a ``navigator.credentials.create()`` response (``clientDataJSON`` and
    ``attestationObject``, base64url) for ``challenge``; returns the passkey to store."""
    try:
        client_data = b64url_decode(response["clientDataJSON"])
        attestation = b64url_decode(response["attestationObject"])
    except (KeyError, TypeError, SignatureError) as exc:
        raise WebAuthnError("incomplete registration response") from exc
    _client_data(client_data, "webauthn.create", challenge, origin)
    obj, _end = cbor_decode(attestation)
    if not isinstance(obj, dict) or not isinstance(obj.get("authData"), bytes):
        raise WebAuthnError("invalid attestation")
    auth = _auth_data(obj["authData"], rp_id, user_verification=user_verification)
    if auth.credential_id is None or auth.cose_key is None:
        raise WebAuthnError("the response holds no passkey")
    public_key(auth.cose_key)  # a key we can use
    return Registration(b64url_encode(auth.credential_id), auth.cose_key, auth.sign_count)


def verify_assertion(
    response: dict[str, Any],
    *,
    cose_key: bytes,
    stored_count: int,
    challenge: bytes,
    origin: str,
    rp_id: str,
    user_verification: bool = False,
) -> int:
    """Check a ``navigator.credentials.get()`` response (``clientDataJSON``,
    ``authenticatorData``, ``signature``, base64url) signed by the passkey ``cose_key``;
    returns the new signature counter."""
    try:
        client_data = b64url_decode(response["clientDataJSON"])
        auth_data = b64url_decode(response["authenticatorData"])
        signature = b64url_decode(response["signature"])
    except (KeyError, TypeError, SignatureError) as exc:
        raise WebAuthnError("incomplete sign-in response") from exc
    _client_data(client_data, "webauthn.get", challenge, origin)
    auth = _auth_data(auth_data, rp_id, user_verification=user_verification)
    alg, key = public_key(cose_key)
    message = auth_data + hashlib.sha256(client_data).digest()
    try:
        if isinstance(key, EcKey):
            key.verify(message, signature, der=True)
        else:
            key.verify(message, signature)
    except SignatureError as exc:
        raise WebAuthnError(f"invalid {alg} signature") from exc
    if (auth.sign_count or stored_count) and auth.sign_count <= stored_count:
        raise WebAuthnError("the passkey's counter went back (a cloned authenticator?)")
    return auth.sign_count
