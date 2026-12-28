# SPDX-License-Identifier: Apache-2.0
"""Web Push: messages to a browser that has the page closed, through the push service of its
maker (RFC 8030), encrypted for the browser (RFC 8291) and signed by the sender (RFC 8292).

The push service sees where a message goes and how long it is, never what it says. It is an
address a browser gave, so :func:`check_endpoint` only takes those of the known services: the
server never calls an address a user made up.
"""

from __future__ import annotations

import json
import os
import re
import struct
import time
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

from modora.tools.signatures import b64url_decode, b64url_encode

__all__ = [
    "HOSTS",
    "MAX_PAYLOAD",
    "Gone",
    "PushError",
    "Subscription",
    "check_endpoint",
    "encrypt",
    "new_key",
    "public_key",
    "send",
    "vapid_header",
]

HOSTS = (
    "fcm.googleapis.com",
    "push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)
"""The push services of the browsers (and the hosts under them)."""
MAX_PAYLOAD = 3_000
"""Bytes of a message before encryption; every service takes 4,096 after it."""
SIGNED_FOR = 12 * 3600
TTL = 24 * 3600
"""Seconds a push service keeps a message for a device it cannot reach."""
TIMEOUT = 10.0
_HOST = re.compile(r"[a-z0-9.-]+")


class PushError(Exception):
    """The push service did not take a message; ``retry`` says whether to try again."""

    def __init__(self, message: str, *, retry: bool = False) -> None:
        super().__init__(message)
        self.retry = retry


class Gone(PushError):
    """The browser no longer has the subscription."""


@dataclass(frozen=True, slots=True)
class Subscription:
    """What a browser gives: where to send, its public key and its shared secret (base64url)."""

    endpoint: str
    p256dh: str
    auth: str


def check_endpoint(endpoint: str, more_hosts: Iterable[str] = ()) -> str:
    """``endpoint`` when it is an https address of a push service, else a ``ValueError``."""
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError as exc:
        raise ValueError("not an address") from exc
    host = (url.hostname or "").lower()
    hosts = (*HOSTS, *more_hosts)
    if (
        url.scheme != "https"
        or port not in (None, 443)
        or url.username is not None
        or len(endpoint) > 2_000
        or not _HOST.fullmatch(host)
        or not any(host == known or host.endswith("." + known) for known in hosts)
    ):
        raise ValueError("not the address of a push service")
    return endpoint


# ---------------------------------------------------------------- keys
def new_key() -> str:
    """A new private key of a sender (base64url)."""
    from cryptography.hazmat.primitives.asymmetric import ec

    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return b64url_encode(number.to_bytes(32, "big"))


def _private(key: str):
    from cryptography.hazmat.primitives.asymmetric import ec

    return ec.derive_private_key(int.from_bytes(b64url_decode(key), "big"), ec.SECP256R1())


def _point(key) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def public_key(private: str) -> str:
    """The public key of ``private``, as browsers take it (``applicationServerKey``)."""
    return b64url_encode(_point(_private(private)))


# ---------------------------------------------------------------- a message
def _derive(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    from cryptography.hazmat.primitives.hashes import SHA256
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=SHA256(), length=length, salt=salt, info=info).derive(secret)


def encrypt(
    message: bytes, p256dh: str, auth: str, *, _key: str | None = None, _salt: bytes | None = None
) -> bytes:
    """``message`` for the browser with these keys, as an ``aes128gcm`` body (RFC 8188, one
    record). ``ValueError`` when the keys are not valid. ``_key`` and ``_salt`` are for tests."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if len(message) > MAX_PAYLOAD:
        raise ValueError(f"a push message has at most {MAX_PAYLOAD} bytes")
    theirs, secret = b64url_decode(p256dh), b64url_decode(auth)
    if len(secret) != 16:
        raise ValueError("the shared secret of a subscription has 16 bytes")
    browser = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs)
    own = _private(_key or new_key())
    ours, salt = _point(own), _salt or os.urandom(16)
    shared = own.exchange(ec.ECDH(), browser)
    root = _derive(secret, shared, b"WebPush: info\0" + theirs + ours, 32)
    content_key = _derive(salt, root, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _derive(salt, root, b"Content-Encoding: nonce\0", 12)
    sealed = AESGCM(content_key).encrypt(nonce, message + b"\x02", None)
    return salt + struct.pack(">IB", 4096, len(ours)) + ours + sealed


def vapid_header(endpoint: str, private: str, subject: str, now: float | None = None) -> str:
    """The ``Authorization`` header that says who sends to ``endpoint``; ``subject`` is how the
    push service reaches them (``mailto:`` or an https address)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    from cryptography.hazmat.primitives.hashes import SHA256

    url = urlsplit(endpoint)
    claims = {
        "aud": f"{url.scheme}://{url.netloc}",
        "exp": int((now or time.time()) + SIGNED_FOR),
        "sub": subject,
    }
    signed = ".".join(
        b64url_encode(json.dumps(part, separators=(",", ":")).encode())
        for part in ({"typ": "JWT", "alg": "ES256"}, claims)
    )
    r, s = decode_dss_signature(_private(private).sign(signed.encode(), ec.ECDSA(SHA256())))
    token = f"{signed}.{b64url_encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    return f"vapid t={token}, k={public_key(private)}"


def send(
    subscription: Subscription,
    message: bytes,
    *,
    private: str,
    subject: str,
    ttl: int = TTL,
    urgent: bool = True,
    more_hosts: Iterable[str] = (),
) -> None:
    """Hand ``message`` to the push service, which keeps it for ``ttl`` seconds while the device
    cannot be reached. Raises :class:`Gone` when there is no such subscription any more, another
    :class:`PushError` when it was not taken."""
    import httpx2 as httpx

    try:
        check_endpoint(subscription.endpoint, more_hosts)
        body = encrypt(message, subscription.p256dh, subscription.auth)
    except ValueError as exc:
        raise Gone(f"unusable subscription: {exc}") from exc
    headers = {
        "Authorization": vapid_header(subscription.endpoint, private, subject),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(ttl),
        "Urgency": "high" if urgent else "normal",
    }
    try:
        answer = httpx.post(
            subscription.endpoint, content=body, headers=headers, timeout=TIMEOUT,
            follow_redirects=False,
        )  # fmt: skip
    except httpx.HTTPError as exc:
        raise PushError(f"{type(exc).__name__}: {exc}", retry=True) from exc
    if answer.status_code in (404, 410):
        raise Gone(f"the push service answered {answer.status_code}")
    if not 200 <= answer.status_code < 300:
        raise PushError(
            f"the push service answered {answer.status_code}: {answer.text[:200]}",
            retry=answer.status_code == 429 or answer.status_code >= 500,
        )
