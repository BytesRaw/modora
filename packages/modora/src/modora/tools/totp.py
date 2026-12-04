# SPDX-License-Identifier: Apache-2.0
"""Time-based one-time passwords (RFC 6238, HMAC-SHA1, 30 seconds, 6 digits), as
authenticator apps compute them::

    secret = new_secret()
    uri = provisioning_uri(secret, "ada@example.com", issuer="Modora")   # for the app
    step = verify(secret, "123456")    # the time step it matched, or None
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

__all__ = ["code", "new_secret", "provisioning_uri", "verify"]

PERIOD = 30
DIGITS = 6


def new_secret() -> str:
    """A random 160-bit secret, base32 without padding (what apps accept)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    clean = secret.replace(" ", "").upper()
    return base64.b32decode(clean + "=" * (-len(clean) % 8))


def code(secret: str, step: int) -> str:
    """The code of time step ``step`` (seconds since the epoch // 30)."""
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def verify(secret: str, given: str, at: float | None = None, window: int = 1) -> int | None:
    """The time step whose code is ``given`` (the current one, or ``window`` steps around it,
    for clocks that drift), or ``None``."""
    given = (given or "").replace(" ", "")
    if len(given) != DIGITS or not given.isdigit():
        return None
    current = int((time.time() if at is None else at) // PERIOD)
    for step in range(current - window, current + window + 1):
        if hmac.compare_digest(code(secret, step), given):
            return step
    return None


def provisioning_uri(secret: str, account: str, issuer: str = "Modora") -> str:
    """The ``otpauth://`` address an authenticator app reads (as a QR code or a link)."""
    label = quote(f"{issuer}:{account}")
    query = urlencode({"secret": secret, "issuer": issuer, "period": PERIOD, "digits": DIGITS})
    return f"otpauth://totp/{label}?{query}"
