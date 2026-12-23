# SPDX-License-Identifier: Apache-2.0
"""``POST /rpc/<model>/<method>``: call a public model method.

The body is ``{"ids": [...], "args": [...], "kwargs": {...}, "context": {...}}`` (every key
optional). The method runs on ``env[model].browse(ids)`` as the authenticated user, with the
context merged into the user's. Methods whose name starts with ``_``, methods marked
``@api.private`` and attributes that are not plain methods are never callable
(:func:`modora.orm.api.is_public_method`). Recordsets in the result are sent as their ids.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from typing import Any

import msgspec

from modora.exceptions import AccessError
from modora.http.errors import BadRequest, NotFound
from modora.http.responses import RawJSON
from modora.orm import api

__all__ = ["RpcCall", "call_method", "checked_context", "parse_call"]

_INTERNAL_CONTEXT_KEYS = frozenset({"session_id", "module_loading"})
"""Context keys a client may not set: whose session it is, and that modules are being loaded
(which skips the audit log)."""


class RpcCall(msgspec.Struct, forbid_unknown_fields=True):
    """The body of an RPC call."""

    ids: list[int] | None = None
    args: list[Any] = msgspec.field(default_factory=list)
    kwargs: dict[str, Any] = msgspec.field(default_factory=dict)
    context: dict[str, Any] = msgspec.field(default_factory=dict)


def parse_call(body: bytes) -> RpcCall:
    """Validate an RPC body; raises :class:`BadRequest`."""
    try:
        return msgspec.json.decode(body or b"{}", type=RpcCall)
    except msgspec.DecodeError as exc:
        raise BadRequest(f"invalid RPC body: {exc}") from None


def checked_context(env: Any, context: Mapping[str, Any] | None) -> dict[str, Any]:
    """``env.context`` updated with a client ``context``, after checking that the companies it
    selects are allowed to the user."""
    result = dict(env.context)
    for key, value in (context or {}).items():
        if key in _INTERNAL_CONTEXT_KEYS:
            continue
        result[key] = value
    companies = result.get("allowed_company_ids")
    if companies is not None:
        if not isinstance(companies, list) or not all(type(c) is int for c in companies):
            raise BadRequest("allowed_company_ids must be a list of company ids")
        if not env.su:
            user = env(su=True)["auth.user"].browse(env.uid)
            allowed = set(user.company_ids.ids)
            if not set(companies) <= allowed:
                raise AccessError("You are not allowed to access these companies.")
    return result


def resolve_method(env: Any, model: str, method: str) -> Any:
    """The public method ``method`` of ``model``'s class; raises :class:`NotFound`."""
    if model not in env.registry:
        raise NotFound(f"Unknown model {model!r}")
    if not api.is_public_method(env.registry[model], method):
        raise NotFound(f"{model} has no public method {method!r}")
    return getattr(env.registry[model], method)


def call_method(
    env: Any,
    model: str,
    method: str,
    ids: list[int] | None = None,
    args: list[Any] | None = None,
    kwargs: Mapping[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
) -> Any:
    """Call ``model.method`` on records ``ids`` as RPC does; returns the method's result."""
    function = resolve_method(env, model, method)
    args = list(args or [])
    kwargs = dict(kwargs or {})
    records = env(context=checked_context(env, context))[model]
    if ids:
        records = records.browse(ids)
    try:
        bound = inspect.signature(function).bind(records, *args, **kwargs)
    except TypeError as exc:
        raise BadRequest(f"{model}.{method}: {exc}") from None
    try:
        if method == "search_read":
            from modora.orm.json_read import search_read_json

            arguments = dict(bound.arguments)
            arguments.pop("self", None)
            fast = search_read_json(records, **arguments)
            if fast is not None:
                return RawJSON(fast.data)
        return getattr(records, method)(*args, **kwargs)
    except ValueError as exc:  # invalid client input: unknown field, malformed domain …
        raise BadRequest(str(exc)) from exc
