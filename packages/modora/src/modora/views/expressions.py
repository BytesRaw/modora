# SPDX-License-Identifier: Apache-2.0
"""The view expression language (ARCHITECTURE §6.5).

Attributes such as ``invisible="state != 'draft'"`` or
``domain="[('country_id', '=', country_id)]"`` hold small expressions over the record shown.
The server parses them once, when views are stored, into a JSON tree that the web client
evaluates without parsing (``frontend/packages/expr``)::

    parse("state != 'draft'")
    # {"op": "!=", "args": [{"var": "state"}, {"lit": "draft"}]}

The syntax is a subset of Python expressions: literals (strings, numbers, ``True``,
``False``, ``None``, lists, tuples, objects with string keys), names, ``parent.<field>``,
``not``/``and``/``or``, comparisons (chains included), ``in``/``not in``, ``+ - * / // %``,
unary ``-``/``+``, ``a if test else b``, ``len(x)``, ``context.get(key[, default])`` and
``context[key]``. Nothing is ever executed by Python.

Tree nodes:

* ``{"lit": value}``: a JSON value;
* ``{"var": "name"}`` / ``{"var": "parent.name"}``: a value of the record (or of the parent
  record of a subview), or ``id``, ``uid``, ``today`` (``YYYY-MM-DD``), and in search views
  ``self`` (the text searched for, in a field's ``filter_domain``);
* ``{"ctx": key, "default": node}``: a context value (``default`` is optional);
* ``{"op": operator, "args": [...]}``: ``not and or == != < <= > >= in not_in + - * / // %
  neg pos if len list``, and ``{"op": "dict", "keys": [...], "args": [...]}``.

:func:`evaluate` is the reference evaluator; the client's must give the same results, which
the shared vectors in ``tests/views/expression_vectors.json`` check on both sides. Values are
JSON values as the client holds them: a Many2one is its id (or ``false``), an x2many a list
of ids. The rules differ from Python's where JavaScript would disagree: booleans equal only
booleans, ordering compares two numbers or two strings (anything else is false), and an
operation on unsuitable values (``1 + "a"``, ``1 / 0``) gives ``null`` instead of an error.
"""

from __future__ import annotations

import ast
import math
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from modora.ui import Node

__all__ = ["EXPRESSION_ATTRS", "RESERVED", "ExpressionError", "compile_arch", "evaluate",
           "parse", "variables"]  # fmt: skip

RESERVED = frozenset({"id", "parent", "context", "uid", "today", "self"})
"""Names that are not fields of the record (``id`` is both)."""


EXPRESSION_ATTRS = frozenset(
    {"invisible", "readonly", "required", "column_invisible", "domain", "filter_domain", "context"}
)
"""Attributes that may hold an expression (a string) instead of a value."""


class ExpressionError(ValueError):
    """An expression is not valid view expression syntax."""


_COMPARE = {
    ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=",
    ast.In: "in", ast.NotIn: "not_in",
}  # fmt: skip
_BINARY = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%",
}  # fmt: skip


def parse(source: str) -> dict[str, Any]:
    """The JSON tree of ``source``; raises :class:`ExpressionError` for unsupported syntax."""
    if not isinstance(source, str) or not source.strip():
        raise ExpressionError("an expression must be a non-empty string")
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except SyntaxError as error:
        raise ExpressionError(f"invalid expression {source!r}: {error.msg}") from None
    return _Parser(source).node(tree.body)


class _Parser:
    def __init__(self, source: str) -> None:
        self.source = source

    def fail(self, node: ast.expr, message: str) -> ExpressionError:
        return ExpressionError(f"{self.source!r}: {message} (column {node.col_offset + 1})")

    def node(self, node: ast.expr) -> dict[str, Any]:
        match node:
            case ast.Constant(value=value):
                if value is None or isinstance(value, str | bool | int | float):
                    if isinstance(value, float) and not math.isfinite(value):
                        raise self.fail(node, "numbers must be finite")
                    return {"lit": value}
                raise self.fail(node, f"unsupported literal {value!r}")
            case ast.Name(id=name):
                if name == "context":
                    raise self.fail(node, "use context.get(key) or context[key]")
                if name == "parent":
                    raise self.fail(node, "use parent.<field>")
                return {"var": name}
            case ast.Attribute(value=ast.Name(id="parent"), attr=attr):
                return {"var": f"parent.{attr}"}
            case ast.Attribute():
                raise self.fail(node, "only parent.<field> may use a dot")
            case ast.Subscript(value=ast.Name(id="context"), slice=ast.Constant(value=str(key))):
                return {"ctx": key}
            case ast.Subscript():
                raise self.fail(node, "only context[key] may be subscripted, with a string key")
            case ast.Call(func=ast.Name(id="len"), args=[arg], keywords=[]):
                return {"op": "len", "args": [self.node(arg)]}
            case ast.Call(
                func=ast.Attribute(value=ast.Name(id="context"), attr="get"),
                args=[ast.Constant(value=str(key)), *rest],
                keywords=[],
            ) if len(rest) <= 1:
                result: dict[str, Any] = {"ctx": key}
                if rest:
                    result["default"] = self.node(rest[0])
                return result
            case ast.Call():
                raise self.fail(node, "the only calls are len(x) and context.get(key[, default])")
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return {"op": "not", "args": [self.node(operand)]}
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float() as n)) if (
                not isinstance(n, bool)
            ):
                return {"lit": -n}
            case ast.UnaryOp(op=ast.USub() | ast.UAdd() as op, operand=operand):
                name = "neg" if isinstance(op, ast.USub) else "pos"
                return {"op": name, "args": [self.node(operand)]}
            case ast.BoolOp(op=op, values=values):
                name = "and" if isinstance(op, ast.And) else "or"
                return {"op": name, "args": [self.node(v) for v in values]}
            case ast.BinOp(op=op, left=left, right=right) if type(op) in _BINARY:
                return {"op": _BINARY[type(op)], "args": [self.node(left), self.node(right)]}
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                operands = [left, *comparators]
                pairs = []
                for i, op in enumerate(ops):
                    if type(op) not in _COMPARE:
                        raise self.fail(node, "use ==, !=, <, <=, >, >=, in or not in")
                    args = [self.node(operands[i]), self.node(operands[i + 1])]
                    pairs.append({"op": _COMPARE[type(op)], "args": args})
                return pairs[0] if len(pairs) == 1 else {"op": "and", "args": pairs}
            case ast.IfExp(test=test, body=body, orelse=orelse):
                return {"op": "if", "args": [self.node(test), self.node(body), self.node(orelse)]}
            case ast.List(elts=elts) | ast.Tuple(elts=elts):
                if any(isinstance(e, ast.Starred) for e in elts):
                    raise self.fail(node, "unpacking is not supported")
                return {"op": "list", "args": [self.node(e) for e in elts]}
            case ast.Dict(keys=keys, values=values):
                names = []
                for key in keys:
                    if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                        raise self.fail(node, "object keys must be strings")
                    names.append(key.value)
                return {"op": "dict", "keys": names, "args": [self.node(v) for v in values]}
            case _:
                raise self.fail(node, f"unsupported syntax: {type(node).__name__}")


def compile_arch(arch: Node) -> dict[str, Any]:
    """The JSON form of a view architecture for the client, with every expression attribute
    parsed into its tree. A static ``context`` object becomes ``{"lit": object}``, so an
    object-valued attribute is always a tree; booleans and domain lists stay as they are."""
    attrs: dict[str, Any] = {}
    for name, value in arch.attrs.items():
        if name in EXPRESSION_ATTRS and isinstance(value, str):
            value = parse(value)
        elif name == "context" and isinstance(value, Mapping):
            value = {"lit": value}
        attrs[name] = value
    return {"tag": arch.tag, "attrs": attrs, "children": [compile_arch(c) for c in arch.children]}


def variables(tree: Mapping[str, Any]) -> Iterator[str]:
    """The ``var`` names the tree reads (``parent.x`` included), in order, with repeats."""
    if "var" in tree:
        yield tree["var"]
        return
    if "default" in tree:
        yield from variables(tree["default"])
    for arg in tree.get("args", ()):
        yield from variables(arg)


# ---------------------------------------------------------------- reference evaluator
class _Null(Exception):
    """An operation on unsuitable values: the whole expression is null."""


def _truthy(value: Any) -> bool:
    return not (value is None or value is False or value == 0 or value in ("", [], {}))


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if _number(a) and _number(b):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    if type(a) is not type(b):
        return False
    return a == b


def _order(op: str, a: Any, b: Any) -> bool:
    if not ((_number(a) and _number(b)) or (isinstance(a, str) and isinstance(b, str))):
        return False
    return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


def _contains(container: Any, item: Any) -> bool:
    if isinstance(container, list):
        return any(_equal(item, x) for x in container)
    if isinstance(container, str) and isinstance(item, str):
        return item in container
    if isinstance(container, dict) and isinstance(item, str):
        return item in container
    return False


def _arith(op: str, a: Any, b: Any) -> Any:
    if op == "+":
        if isinstance(a, str) and isinstance(b, str):
            return a + b
        if isinstance(a, list) and isinstance(b, list):
            return a + b
    if not (_number(a) and _number(b)):
        raise _Null
    return _numeric(op, cast(float, a), cast(float, b))


def _numeric(op: str, a: float, b: float) -> float:
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if b == 0:
        raise _Null
    if op == "/":
        return a / b
    if op == "//":
        return a // b if isinstance(a, int) and isinstance(b, int) else math.floor(a / b)
    return a - b * math.floor(a / b)  # "%": the sign of the divisor, as in Python


class _Evaluator:
    def __init__(self, scope: Mapping[str, Any]) -> None:
        self.scope = scope

    def eval(self, tree: Mapping[str, Any]) -> Any:
        if "lit" in tree:
            return tree["lit"]
        if "var" in tree:
            name: str = tree["var"]
            if name.startswith("parent."):
                return (self.scope.get("parent") or {}).get(name[7:])
            if name in ("uid", "today", "self"):
                return self.scope.get(name)
            return (self.scope.get("values") or {}).get(name)
        if "ctx" in tree:
            context = self.scope.get("context") or {}
            if tree["ctx"] in context:
                return context[tree["ctx"]]
            return self.eval(tree["default"]) if "default" in tree else None
        op, args = tree["op"], tree["args"]
        if op == "and":
            value = None
            for arg in args:
                value = self.eval(arg)
                if not _truthy(value):
                    return value
            return value
        if op == "or":
            value = None
            for arg in args:
                value = self.eval(arg)
                if _truthy(value):
                    return value
            return value
        if op == "if":
            return self.eval(args[1]) if _truthy(self.eval(args[0])) else self.eval(args[2])
        values = [self.eval(arg) for arg in args]
        if op == "not":
            return not _truthy(values[0])
        if op == "list":
            return values
        if op == "dict":
            return dict(zip(tree["keys"], values, strict=True))
        if op == "len":
            value = values[0]
            if value is None or value is False:
                return 0
            if isinstance(value, str | list | dict):
                return len(value)
            raise _Null
        if op in ("neg", "pos"):
            if not _number(values[0]):
                raise _Null
            return -values[0] if op == "neg" else values[0]
        a, b = values
        if op == "==":
            return _equal(a, b)
        if op == "!=":
            return not _equal(a, b)
        if op in ("<", "<=", ">", ">="):
            return _order(op, a, b)
        if op == "in":
            return _contains(b, a)
        if op == "not_in":
            return not _contains(b, a)
        return _arith(op, a, b)


def evaluate(
    tree: Mapping[str, Any],
    values: Mapping[str, Any] | None = None,
    *,
    parent: Mapping[str, Any] | None = None,
    context: Mapping[str, Any] | None = None,
    uid: int | None = None,
    today: str | None = None,
    self: Any = None,
) -> Any:
    """Evaluate a tree of :func:`parse` (the reference for the web client's evaluator)."""
    scope = {"values": values, "parent": parent, "context": context, "uid": uid, "today": today,
             "self": self}  # fmt: skip
    try:
        return _Evaluator(scope).eval(tree)
    except _Null:
        return None
