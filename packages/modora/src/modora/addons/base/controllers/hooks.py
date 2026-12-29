# SPDX-License-Identifier: Apache-2.0
"""Inbound webhooks (PLAN P11.11).

``POST /web/hooks/<token>?db=<database>`` with a JSON body and a ``Modora-Signature`` header
(``t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<body>">`` with the hook's secret) calls the
hook's ``@api.automatable`` method with the body, as the hook's user, and answers
``{"result": …}``. The token of an automation rule triggered by a webhook works the same way:
its body ``{"ids": [...]}`` names the records to run the rule on.
"""

from __future__ import annotations

from typing import Any

from modora import _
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
        if not hook and "sys.automation_rule" in root.registry:
            hook = root["sys.automation_rule"].search(
                [("token", "=", token), ("active", "=", True), ("trigger", "=", "webhook")],
                limit=1,
            )
        if not hook:
            raise NotFound("Unknown webhook.")
        body = request.body or b""
        if not check_signature(hook.secret or "", request.headers.get(SIGNATURE_HEADER), body):
            raise Unauthorized("Missing, wrong or expired signature.")
        try:
            payload = fast_json.loads(body) if body else None
        except ValueError:
            raise BadRequest(_("The body must be JSON.")) from None
        if hook._name == "sys.automation_rule":
            return {"result": hook._from_webhook(payload)}
        return {"result": hook._receive(payload)}
