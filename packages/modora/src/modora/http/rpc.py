# SPDX-License-Identifier: Apache-2.0
"""``POST /rpc/<model>/<method>``: call a public model method.

The body is ``{"ids": [...], "args": [...], "kwargs": {...}, "context": {...}}`` (every key
optional). The method runs on ``env[model].browse(ids)`` as the authenticated user, with the
context merged into the user's. Methods whose name starts with ``_``, methods marked
``@api.private`` and attributes that are not plain methods are never callable
(:func:`modora.orm.api.is_public_method`). Recordsets in the result are sent as their ids.

``POST /rpc``: several calls that only read, in one request and one transaction. The body is
``{"calls": [{"model": ..., "method": ..., "ids": ..., "args": ..., "kwargs": ..., "context":
...}, ...]}``, the answer a list with ``{"result": ...}`` or ``{"error": {"type", "message",
"status"}}`` for each call, in order: a refused call leaves the others alone.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Mapping
from typing import Any

import msgspec

from modora.db.errors import DatabaseError
from modora.exceptions import AccessError
from modora.http.errors import BadRequest, NotFound, describe
from modora.http.responses import RawJSON, dumps
from modora.orm import api
from modora.tools.i18n import _

__all__ = ["RpcCall", "call_many", "call_method", "checked_context", "parse_call", "parse_calls"]

_logger = logging.getLogger("modora.http")

MAX_CALLS = 50
"""The calls one ``POST /rpc`` may hold."""

READ_METHODS = frozenset({"fields_get", "name_search", "default_get", "get_views", "onchange"})
"""Public methods that only read, besides those marked ``@api.readonly``."""

_INTERNAL_CONTEXT_KEYS = frozenset({"session_id", "module_loading"})
"""Context keys a client may not set: whose session it is, and that modules are being loaded
(which skips the audit log)."""


class RpcCall(msgspec.Struct, forbid_unknown_fields=True):
    """The body of an RPC call."""

    ids: list[int] | None = None
    args: list[Any] = msgspec.field(default_factory=list)
    kwargs: dict[str, Any] = msgspec.field(default_factory=dict)
    context: dict[str, Any] = msgspec.field(default_factory=dict)


class NamedCall(RpcCall, forbid_unknown_fields=True, kw_only=True):
    """One of several RPC calls."""

    model: str
    method: str


class RpcCalls(msgspec.Struct, forbid_unknown_fields=True):
    """The body of a request with several calls."""

    calls: list[NamedCall]


def _decode(body: bytes, type_: Any) -> Any:
    try:
        return msgspec.json.decode(body or b"{}", type=type_)
    except msgspec.DecodeError as exc:
        raise BadRequest(_("invalid RPC body: {exc}", exc=exc)) from None


def parse_call(body: bytes) -> RpcCall:
    """Validate an RPC body; raises :class:`BadRequest`."""
    return _decode(body, RpcCall)


def parse_calls(body: bytes) -> list[NamedCall]:
    """Validate the body of several calls; raises :class:`BadRequest`."""
    calls = _decode(body, RpcCalls).calls
    if len(calls) > MAX_CALLS:
        raise BadRequest(_("at most {MAX_CALLS} calls in one request", MAX_CALLS=MAX_CALLS))
    return calls


def only_reads(function: Any, method: str) -> bool:
    """Whether a public method changes nothing: marked ``@api.readonly`` or one of
    :data:`READ_METHODS`."""
    return bool(getattr(function, "_api_readonly", False)) or method in READ_METHODS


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
            raise BadRequest(_("allowed_company_ids must be a list of company ids"))
        if not env.su and not env["auth.user"]._companies_of(env.uid).issuperset(companies):
            raise AccessError(_("You are not allowed to access these companies."))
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
        raise BadRequest(
            _("{model}.{method}: {exc}", model=model, method=method, exc=exc)
        ) from None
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


def call_many(
    env: Any, calls: list[NamedCall], check: Callable[[str, str, Any], None] | None = None
) -> RawJSON:
    """The answers of ``calls``, which must only read, as a JSON list. ``check`` is called with
    the model, method name and function of each first. They share the transaction, and so what
    was read before; an error of the database ends them all (its transaction is of no use any
    more), any other is the answer of its call."""
    answers = []
    for call in calls:
        try:
            function = resolve_method(env, call.model, call.method)
            if not only_reads(function, call.method):
                raise BadRequest(
                    _(
                        "{model}.{method} may write: call it on its own",
                        model=call.model,
                        method=call.method,
                    )
                )
            if check is not None:
                check(call.model, call.method, function)
            result = call_method(
                env, call.model, call.method, call.ids, call.args, call.kwargs, call.context
            )
            answers.append(b'{"result":' + dumps(result) + b"}")
        except DatabaseError:
            raise
        except Exception as exc:
            answers.append(dumps({"error": _refused(call, exc)}))
    return RawJSON(b"[" + b",".join(answers) + b"]")


def _refused(call: NamedCall, exc: Exception) -> dict[str, Any]:
    """What the client is told about a call that failed; logged as a request of its own is."""
    info = describe(exc)
    path = f"/rpc/{call.model}/{call.method}"
    if info.expected:
        _logger.info("POST %s: %s %s: %s", path, info.status, info.type, info.message)
    else:
        _logger.error("POST %s failed", path, exc_info=(type(exc), exc, exc.__traceback__))
    error = {"type": info.type, "message": info.message, "status": info.status}
    return error if info.data is None else {**error, "data": info.data}
