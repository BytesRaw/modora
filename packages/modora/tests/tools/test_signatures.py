# SPDX-License-Identifier: Apache-2.0
"""Signature checks (ES256, RS256), JWTs, TOTP codes and passkey ceremonies (P11.5)."""

from __future__ import annotations

import json
import time

import pytest

from modora.tests.webauthn import EcSigner, RsaSigner, VirtualAuthenticator
from modora.tools import totp
from modora.tools.signatures import (
    EcKey,
    SignatureError,
    b64url_encode,
    jwk_key,
    jwt_decode,
)
from modora.tools.webauthn import WebAuthnError, verify_assertion, verify_registration


@pytest.fixture(scope="module")
def rsa():
    return RsaSigner()


def test_es256_raw_and_der():
    key = EcSigner()
    public = EcKey(*key.point)
    public.verify(b"hello", key.sign(b"hello"))
    public.verify(b"hello", key.sign(b"hello", der=True), der=True)
    with pytest.raises(SignatureError):
        public.verify(b"hellO", key.sign(b"hello"))
    with pytest.raises(SignatureError):
        EcKey(1, 2)  # not on the curve


def test_rs256(rsa):
    public = jwk_key(rsa.jwk())
    public.verify(b"data", rsa.sign(b"data"))
    with pytest.raises(SignatureError):
        public.verify(b"date", rsa.sign(b"data"))


def _jwt(signer, claims, kid, alg):
    head = b64url_encode(json.dumps({"alg": alg, "kid": kid}).encode())
    body = b64url_encode(json.dumps(claims).encode())
    return f"{head}.{body}.{b64url_encode(signer.sign(f'{head}.{body}'.encode()))}"


def test_jwt(rsa):
    ec = EcSigner()
    keys = [ec.jwk("one"), rsa.jwk("two")]
    now = time.time()
    claims = {"iss": "https://id.example", "aud": "app", "exp": now + 60, "iat": now, "sub": "7"}
    for token in (_jwt(ec, claims, "one", "ES256"), _jwt(rsa, claims, "two", "RS256")):
        assert jwt_decode(token, keys, issuer="https://id.example", audience="app")["sub"] == "7"
    token = _jwt(ec, claims, "one", "ES256")
    with pytest.raises(SignatureError, match="another issuer"):
        jwt_decode(token, keys, issuer="https://other.example", audience="app")
    with pytest.raises(SignatureError, match="another client"):
        jwt_decode(token, keys, issuer="https://id.example", audience="other")
    with pytest.raises(SignatureError, match="expired"):
        jwt_decode(token, keys, issuer="https://id.example", audience="app", now=now + 3600)
    forged = token.rsplit(".", 1)[0] + "." + b64url_encode(EcSigner().sign(b"x"))
    with pytest.raises(SignatureError, match="no key"):
        jwt_decode(forged, keys, issuer="https://id.example", audience="app")


def test_totp_vectors():
    # RFC 6238 appendix B (SHA-1, the 20-byte ASCII key "12345678901234567890"), 6 digits
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert totp.code(secret, 59 // 30) == "287082"
    assert totp.code(secret, 1111111109 // 30) == "081804"
    assert totp.verify(secret, "081804", at=1111111109 + 30) == 1111111109 // 30  # drift
    assert totp.verify(secret, "081804", at=1111111109 + 90) is None
    assert totp.verify(secret, "12a456") is None
    assert totp.provisioning_uri(secret, "ada@example.com").startswith(
        "otpauth://totp/Modora%3Aada%40example.com?secret=GEZDG"
    )


ORIGIN, RP = "https://erp.example.com", "erp.example.com"


def test_passkey_ceremonies():
    device = VirtualAuthenticator("erp.example.com", "https://erp.example.com")
    registration = verify_registration(
        device.create(b"c1", b"7")["response"], challenge=b"c1", origin=ORIGIN, rp_id=RP
    )
    assert registration.credential_id == b64url_encode(device.credential_id)
    count = verify_assertion(device.get(b"c2")["response"], cose_key=registration.public_key,
                             stored_count=0, challenge=b"c2", origin=ORIGIN, rp_id=RP)  # fmt: skip
    assert count == 1
    with pytest.raises(WebAuthnError, match="another challenge"):
        verify_assertion(device.get(b"c3")["response"], cose_key=registration.public_key,
                         stored_count=count, challenge=b"c4", origin=ORIGIN, rp_id=RP)  # fmt: skip
    with pytest.raises(WebAuthnError, match="counter went back"):
        verify_assertion(device.get(b"c5")["response"], cose_key=registration.public_key,
                         stored_count=99, challenge=b"c5", origin=ORIGIN, rp_id=RP)  # fmt: skip
    with pytest.raises(WebAuthnError, match="another origin"):
        verify_assertion(device.get(b"c6")["response"], cose_key=registration.public_key,
                         stored_count=0, challenge=b"c6", origin="https://evil.example",
                         rp_id="erp.example.com")  # fmt: skip
    other = VirtualAuthenticator("evil.example", "https://erp.example.com")
    with pytest.raises(WebAuthnError, match="another site"):
        verify_registration(
            other.create(b"c7")["response"], challenge=b"c7", origin=ORIGIN, rp_id=RP
        )
