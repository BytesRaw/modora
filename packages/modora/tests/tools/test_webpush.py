# SPDX-License-Identifier: Apache-2.0
"""P21.6: Web Push: what is encrypted for a browser, who signs it, and where it may go."""

from __future__ import annotations

import json
import time

import httpx2 as httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.hashes import SHA256

from modora.tools import webpush
from modora.tools.signatures import b64url_decode, b64url_encode

# the example of RFC 8291, section 5
BROWSER = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
SECRET = "BTBZMqHH6r4Tts7J_aSIgg"
SENDER = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
SEALED = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS"
    "6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qu"
    "lcy4a-fN"
)
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc"


def test_encrypts_as_the_standard_does():
    body = webpush.encrypt(b"When I grow up, I want to be a watermelon", BROWSER, SECRET,
                           _key=SENDER, _salt=b64url_decode(SALT))  # fmt: skip
    assert b64url_encode(body) == SEALED
    # each message has a key and a salt of its own
    assert webpush.encrypt(b"x", BROWSER, SECRET) != webpush.encrypt(b"x", BROWSER, SECRET)


@pytest.mark.parametrize(
    ("message", "key", "secret"),
    [(b"x" * 3_001, BROWSER, SECRET), (b"", BROWSER, "AAAA"), (b"", "BAAA", SECRET),
     (b"", b64url_encode(b"\x04" + b"\x01" * 64), SECRET), (b"", "é", SECRET)],
)  # fmt: skip
def test_unusable_keys_and_long_messages(message, key, secret):
    with pytest.raises(ValueError):
        webpush.encrypt(message, key, secret)


def test_the_sender_signs():
    private = webpush.new_key()
    header = webpush.vapid_header(ENDPOINT, private, "https://modora.example")
    token, key = header.removeprefix("vapid t=").split(", k=")
    assert key == webpush.public_key(private) and len(b64url_decode(key)) == 65
    signed, _, signature = token.rpartition(".")
    raw, point = b64url_decode(signature), b64url_decode(key)
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point).verify(
        encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
        signed.encode(),
        ec.ECDSA(SHA256()),
    )
    claims = json.loads(b64url_decode(signed.split(".")[1]))
    assert claims["aud"] == "https://fcm.googleapis.com"
    assert claims["sub"] == "https://modora.example"
    assert time.time() < claims["exp"] <= time.time() + 24 * 3600


@pytest.mark.parametrize(
    "address",
    [ENDPOINT, "https://updates.push.services.mozilla.com/wpush/v2/x",
     "https://web.push.apple.com/x", "https://db5p.notify.windows.com/w/?token=x"],
)  # fmt: skip
def test_addresses_of_push_services(address):
    assert webpush.check_endpoint(address) == address


@pytest.mark.parametrize(
    "address",
    ["http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://localhost/x", "",
     "https://fcm.googleapis.com.example.org/x", "https://evilfcm.googleapis.com.org/",
     "https://xfcm.googleapis.com/x", "https://user@fcm.googleapis.com/x", "file:///etc/passwd",
     "https://fcm.googleapis.com:8069/x", "https://fcm.googleapis.com:x/", ENDPOINT + "x" * 2_000,
     "https://169.254.169.254#.push.apple.com/x", "https://example.org\\.push.apple.com/x",
     "https://example.org%2f.push.apple.com/x", "https://exa mple.push.apple.com/x",
     "https://\uff41.push.apple.com/x"],
)  # fmt: skip
def test_no_other_address(address):
    with pytest.raises(ValueError):
        webpush.check_endpoint(address)
    assert webpush.check_endpoint("https://push.example.org/x", ["push.example.org"])


@pytest.mark.parametrize(
    ("status", "error", "retry"),
    [(201, None, False), (410, webpush.Gone, False), (404, webpush.Gone, False),
     (400, webpush.PushError, False), (302, webpush.PushError, False),
     (429, webpush.PushError, True), (503, webpush.PushError, True)],
)  # fmt: skip
def test_what_the_push_service_answers(monkeypatch, status, error, retry):
    asked = []

    def post(url, **options):
        asked.append((url, options))
        return httpx.Response(status, text="why")

    monkeypatch.setattr(httpx, "post", post)
    subscription = webpush.Subscription(ENDPOINT, BROWSER, SECRET)
    message = json.dumps({"body": "hello"}).encode()

    def send():
        webpush.send(subscription, message, private=SENDER, subject="mailto:a@example.org")

    if error is None:
        send()
    else:
        with pytest.raises(error) as caught:
            send()
        assert type(caught.value) is error and caught.value.retry is retry
    [(url, options)] = asked
    assert url == ENDPOINT and options["follow_redirects"] is False
    assert options["headers"]["TTL"] == "86400" and b"hello" not in options["content"]


def test_a_service_out_of_reach_is_tried_again(monkeypatch):
    def post(url, **options):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(webpush.PushError) as caught:
        webpush.send(webpush.Subscription(ENDPOINT, BROWSER, SECRET), b"x", private=SENDER,
                     subject="mailto:a@example.org")  # fmt: skip
    assert caught.value.retry
