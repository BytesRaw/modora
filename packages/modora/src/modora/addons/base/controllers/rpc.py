# SPDX-License-Identifier: Apache-2.0
"""``POST /rpc/<model>/<method>`` and ``POST /rpc`` (see :mod:`modora.http.rpc`)."""

from __future__ import annotations

from typing import Any

from modora.http import Controller, api_scoped, check_api_scope, request, route
from modora.http.rpc import call_many, call_method, parse_call, parse_calls, resolve_method


class Rpc(Controller):
    @route("/rpc/{model}/{method}", type="json", auth="user", methods=["POST"])
    @api_scoped
    def call(self, model: str, method: str) -> Any:
        if request.api_key_auth:
            check_api_scope(model, method, function=resolve_method(request.env, model, method))
        payload = parse_call(request.body)
        return call_method(
            request.env, model, method, payload.ids, payload.args, payload.kwargs, payload.context
        )

    @route("/rpc", type="json", auth="user", methods=["POST"])
    @api_scoped
    def call_together(self) -> Any:
        """Several calls that only read, answered together."""

        def check(model: str, method: str, function: Any) -> None:
            check_api_scope(model, method, function=function)

        return call_many(request.env, parse_calls(request.body), check)
