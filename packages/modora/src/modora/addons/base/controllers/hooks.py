# SPDX-License-Identifier: Apache-2.0
"""Inbound webhooks (PLAN P11.11).

``POST /web/hooks/<token>?db=<database>`` with a JSON body and a ``Modora-Signature`` header
(``t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<body>">`` with the hook's secret) calls the
hook's ``@api.automatable`` method with the body, as the hook's user, and answers
``{"result": …}``.
"""

from __future__ import annotations

from typing import Any

from modora.addons.base.controllers.session import root_env
from modora.addons.base.models.sys_event import SIGNATURE_HEADER, check_signature
from modora.http import BadRequest, Controller, NotFound, Unauthorized, request, route
from modora.tools import json as fast_json


class Hooks(Controller):
    @route("/web/hooks/{token}", type="http", auth="public", methods=["POST"], csrf=False)
    def receive(self, token: str) -> dict[str, Any]:
        root = root_env()
        hook = root["sys.webhook.inbound"].search(
            [("token", "=", token), ("active", "=", True)], limit=1
        )
        if not hook:
            raise NotFound("Unknown webhook.")
        body = request.body or b""
        if not check_signature(hook.secret or "", request.headers.get(SIGNATURE_HEADER), body):
            raise Unauthorized("Missing, wrong or expired signature.")
        try:
            payload = fast_json.loads(body) if body else None
        except ValueError:
            raise BadRequest("The body must be JSON.") from None
        return {"result": hook._receive(payload)}
