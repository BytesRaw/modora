# SPDX-License-Identifier: Apache-2.0
"""``POST /mail/inbound``: one raw email (MIME) per request, for providers that forward
incoming email over HTTP. The body is signed with the database's ``mail.inbound_secret``::

    X-Modora-Signature: sha256=<hex HMAC-SHA256 of the body>

Unsigned or wrongly signed requests are refused; receiving the same email twice is harmless
(it is recognised by its ``Message-ID``).
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from modora import _
from modora.http import BadRequest, Controller, Forbidden, request, route

SIGNATURE_HEADER = "X-Modora-Signature"


def sign(secret: str, body: bytes) -> str:
    """The signature header value of ``body``."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class Inbound(Controller):
    @route("/mail/inbound", type="http", auth="public", methods=["POST"], csrf=False)
    def inbound(self) -> dict[str, Any]:
        """Receive one email; returns what was done with it (``action``: ``reply``, ``new``,
        ``bounce``, ``duplicate`` or ``dropped``)."""
        env = request.env
        secret = env["sys.config"].sudo().get_param("mail.inbound_secret")
        sent = request.headers.get(SIGNATURE_HEADER, "")
        if not secret or not hmac.compare_digest(sent, sign(secret, request.body)):
            raise Forbidden(_("Missing or invalid signature"))
        if not request.body:
            raise BadRequest(_("Send the email as the request body (message/rfc822)"))
        result = env["mail.route"].sudo()._receive(request.body, source="http")
        return {key: value for key, value in result.items() if key in ("action", "model", "res_id")}
