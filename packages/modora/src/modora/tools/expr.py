# SPDX-License-Identifier: Apache-2.0
"""Safe evaluation of literal expressions stored as text (record-rule domains).

Only literals (numbers, strings, booleans, ``None``), lists, tuples, dicts, unary minus and
``not``, names from an explicit mapping, and attribute access on those names (never names
starting with ``_``) are allowed. The expression is parsed with :mod:`ast` and interpreted
node by node; nothing is ever passed to ``eval``.

>>> safe_eval("[('create_uid', '=', user.id)]", {"user": user})
"""

from __future__ import annotations

import ast
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

__all__ = ["ExpressionError", "safe_eval"]


class ExpressionError(ValueError):
    """The expression uses something that is not allowed."""


@lru_cache(maxsize=512)
def _parse(source: str) -> ast.expr:
    try:
        return ast.parse(source.strip(), mode="eval").body
    except SyntaxError as exc:
        raise ExpressionError(f"invalid expression {source!r}: {exc.msg}") from None


def safe_eval(source: str, names: Mapping[str, Any] | None = None) -> Any:
    """Evaluate ``source`` with ``names`` available as variables."""
    return _eval(_parse(source), names or {})


def _eval(node: ast.expr, names: Mapping[str, Any]) -> Any:
    match node:
        case ast.Constant(value=value):
            return value
        case ast.List(elts=items):
            return [_eval(item, names) for item in items]
        case ast.Tuple(elts=items):
            return tuple(_eval(item, names) for item in items)
        case ast.Dict(keys=keys, values=values):
            if any(key is None for key in keys):
                raise ExpressionError("dict unpacking is not allowed")
            return {_eval(k, names): _eval(v, names) for k, v in zip(keys, values, strict=True)}  # type: ignore[arg-type]
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return -_eval(operand, names)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return not _eval(operand, names)
        case ast.Name(id=name):
            if name in ("True", "False", "None"):
                return {"True": True, "False": False, "None": None}[name]
            if name not in names:
                raise ExpressionError(f"unknown name {name!r}")
            return names[name]
        case ast.Attribute(value=value, attr=attr):
            if attr.startswith("_"):
                raise ExpressionError(f"private attribute {attr!r} is not allowed")
            return getattr(_eval(value, names), attr)
        case _:
            raise ExpressionError(f"{type(node).__name__} is not allowed in expressions")
