# SPDX-License-Identifier: Apache-2.0
"""Formulas of custom fields (ARCHITECTURE §6.7): a value computed from a record, its links
and its lines, written by an administrator.

::

    sum(line.quantity * line.price for line in line_ids if line.quantity > 0)
    'late' if date_end and date_end < today else 'in time'

A formula is an expression of the views (:mod:`modora.views.expressions`, whose parser reads
it) with paths through links, one ``for`` over lines, dates and functions. :func:`compile_formula`
checks it against the models, types included, and turns it into Python closures; nothing is
ever passed to ``eval``, and the only names are fields, functions and the names of ``for``.

Values: a missing number is 0 and a missing text is ``""``, as records give them; an empty date
or link is ``None``. An operation on an empty value (a day after no date) or a division by zero
has no result: the formula is then empty, and such a line is left out of a ``sum``.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from modora.tools.i18n import _, _lt
from modora.tools.rounding import round_half_up
from modora.views.expressions import ExpressionError, _Null, _Parser

if TYPE_CHECKING:
    from modora.orm.fields import Field
    from modora.orm.models import BaseModel

__all__ = ["Formula", "FormulaError", "Kind", "compile_formula", "field_kind", "suggest"]

MAX_LENGTH = 4000
"""Characters a formula may have."""


class FormulaError(ValueError):
    """The formula cannot be used; the message says why, for its author."""


@dataclass(frozen=True)
class Kind:
    """What a part of a formula gives: ``number``, ``text``, ``boolean``, ``date``,
    ``datetime``, ``record`` (of ``model``), ``list`` (of ``item``) or ``empty``."""

    name: str
    model: str | None = None
    item: Kind | None = None

    def __str__(self) -> str:
        labels = {
            "number": _("a number"),
            "text": _("a text"),
            "boolean": _("yes or no"),
            "date": _("a date"),
            "datetime": _("a date and time"),
            "record": _("a record"),
            "list": _("a list"),
            "empty": _("nothing"),
        }
        return labels[self.name]


NUMBER, TEXT, BOOLEAN = Kind("number"), Kind("text"), Kind("boolean")
DATE, DATETIME, EMPTY = Kind("date"), Kind("datetime"), Kind("empty")

FIELD_KINDS = {
    "integer": NUMBER,
    "float": NUMBER,
    "monetary": NUMBER,
    "char": TEXT,
    "text": TEXT,
    "html": TEXT,
    "selection": TEXT,
    "boolean": BOOLEAN,
    "date": DATE,
    "datetime": DATETIME,
}

_NO_RESULT = (_Null, OverflowError, ValueError)
"""What a calculation without a result raises: an empty value, or a number no number can hold."""

Value = Callable[[Any, Mapping[str, Any]], Any]
"""``value(record, names)``: ``names`` holds the records of the ``for`` around the part."""


def field_kind(field: Field[Any]) -> Kind | None:
    """What a formula gets from ``field`` (``None``: it cannot be used in one)."""
    if field.private:
        return None
    if field.type == "many2one":
        return Kind("record", field.comodel_name)
    if field.type in ("one2many", "many2many"):
        return Kind("list", item=Kind("record", field.comodel_name))
    return FIELD_KINDS.get(field.type)


@dataclass(frozen=True)
class Formula:
    """A checked formula: what it gives, what it depends on and how to compute it."""

    source: str
    kind: Kind
    depends: tuple[str, ...]
    """The paths it reads, for the triggers of the registry."""
    today: bool
    """It reads the current day or time, so its result changes without any record changing."""
    value: Value
    path: tuple[str, ...] | None
    """The names of the path, when the formula is only that."""

    def evaluate(self, records: BaseModel) -> list[Any]:
        """The result for each of ``records`` (``None``: none)."""
        return [self.result(record) for record in records]

    def result(self, record: BaseModel) -> Any:
        """The result for ``record``; one compiled ``alone`` takes any records, also none."""
        try:
            result = self.value(record, {})
        except _NO_RESULT:
            return None
        if isinstance(result, float):
            return round(result, 9) if math.isfinite(result) else None
        return result


def compile_formula(
    source: str,
    model: str,
    fields_of: Callable[[str], Mapping[str, Field[Any]]],
    *,
    alone: bool = False,
) -> Formula:
    """Check ``source`` on ``model`` and compile it. ``fields_of(model)`` gives the fields of a
    model. ``alone``: there is no record to read, as for a default value. Raises
    :class:`FormulaError`."""
    text = " ".join((source or "").split())
    if not text:
        raise FormulaError(_("The formula is empty."))
    if len(text) > MAX_LENGTH:
        raise FormulaError(_("The formula is too long."))
    try:
        tree = _FormulaParser(text).node(ast.parse(text, mode="eval").body)
        compiler = _Compiler(model, fields_of, alone)
        kind, value = compiler.compile(tree, {})
    except SyntaxError as error:
        raise FormulaError(
            _("The formula cannot be read near character {place}.", place=error.offset or 1)
        ) from None
    except ExpressionError as error:
        raise FormulaError(str(error)) from None
    except (RecursionError, MemoryError):
        raise FormulaError(_("The formula is too long.")) from None
    path = tuple(tree["path"]) if "path" in tree else None
    return Formula(text, kind, tuple(compiler.depends), compiler.today, value, path)


# ---------------------------------------------------------------- syntax
class _FormulaParser(_Parser):
    """The parser of the views, with paths, functions and ``for``."""

    def fail(self, node: ast.expr, message: str) -> ExpressionError:
        return ExpressionError(
            _("{message} (at character {place})", message=message, place=node.col_offset + 1)
        )

    def node(self, node: ast.expr) -> dict[str, Any]:
        match node:
            case ast.Name(id=name):
                return {"path": [name]}
            case ast.Attribute():
                parts: list[str] = []
                inner: ast.expr = node
                while isinstance(inner, ast.Attribute):
                    parts.append(inner.attr)
                    inner = inner.value
                if not isinstance(inner, ast.Name):
                    raise self.fail(node, _("a dot follows the name of a field"))
                return {"path": [inner.id, *reversed(parts)]}
            case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if not any(
                isinstance(arg, ast.Starred) for arg in args
            ):
                return {"call": name, "args": [self.node(arg) for arg in args]}
            case ast.Call():
                raise self.fail(node, _("only the functions of formulas can be called"))
            case (
                ast.GeneratorExp(elt=elt, generators=[one])
                | ast.ListComp(elt=elt, generators=[one])
            ) if isinstance(one.target, ast.Name) and not one.is_async:
                return {
                    "for": one.target.id,
                    "in": self.node(one.iter),
                    "item": self.node(elt),
                    "if": [self.node(test) for test in one.ifs],
                }
            case ast.Subscript() | ast.Dict():
                raise self.fail(node, _("brackets only hold lists of values"))
            case (
                ast.Constant()
                | ast.UnaryOp()
                | ast.BoolOp()
                | ast.BinOp(op=ast.Add() | ast.Sub() | ast.Mult() | ast.Div())
                | ast.BinOp(op=ast.FloorDiv() | ast.Mod())
                | ast.Compare()
                | ast.IfExp()
                | ast.List()
                | ast.Tuple()
            ):
                return super().node(node)
            case _:
                raise self.fail(node, _("this cannot be used in a formula"))


# ---------------------------------------------------------------- helpers of values
def _true(value: Any) -> bool:
    return bool(value)


def _numbers(a: Any, b: Any) -> None:
    if a is None or b is None:
        raise _Null


def _moment(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime(value.year, value.month, value.day)


def _day(value: Any) -> date:
    return value.date() if isinstance(value, datetime) else value


def _is_empty(value: Any) -> bool:
    """Whether there is no value: numbers and yes/no always have one."""
    return value is None or (not isinstance(value, bool | int | float) and not value)


def _plain(number: float) -> str:
    """A number as people write it: no ``.0``, no noise of floating point."""
    number = round(number, 9)
    return str(int(number)) if number == int(number) else repr(number)


# ---------------------------------------------------------------- compiler
class _Compiler:
    """Turns a tree into closures, checking names and kinds against the models."""

    def __init__(
        self,
        model: str,
        fields_of: Callable[[str], Mapping[str, Field[Any]]],
        alone: bool = False,
    ) -> None:
        self.model = model
        self.fields_of = fields_of
        self.alone = alone
        self.depends: dict[str, None] = {}
        self.today = False

    def compile(
        self, tree: Mapping[str, Any], names: Mapping[str, tuple[str, str]]
    ) -> tuple[Kind, Value]:
        """The kind and the closure of ``tree``; ``names``: the names of ``for`` as
        ``{name: (model, path from the record)}``."""
        if "lit" in tree:
            return self._literal(tree["lit"])
        if "path" in tree:
            return self._path(tree["path"], names)
        if "call" in tree:
            return self._call(tree["call"], tree["args"], names)
        if "for" in tree:
            return self._for(tree, names)
        op, args = tree["op"], tree["args"]
        if op == "list":
            return self._list(args, names)
        parts = [self.compile(arg, names) for arg in args]
        if op == "not":
            value = parts[0][1]
            return BOOLEAN, lambda r, n: not _true(value(r, n))
        if op in ("neg", "pos"):
            value = self._expect(parts[0], NUMBER, _("A sign"))
            if op == "pos":
                return NUMBER, value

            def negate(r: Any, n: Mapping[str, Any]) -> Any:
                found = value(r, n)
                _numbers(found, 0)
                return -found

            return NUMBER, negate
        if op in ("and", "or"):
            return self._logic(op, parts)
        if op == "if":
            return self._if(parts)
        if op in ("==", "!=", "<", "<=", ">", ">="):
            return self._compare(op, parts, args)
        if op in ("in", "not_in"):
            return self._contains(op, parts)
        return self._arithmetic(op, parts)

    # ------------------------------------------------------------ parts
    @staticmethod
    def _literal(value: Any) -> tuple[Kind, Value]:
        if value is None:
            return EMPTY, lambda r, n: None
        kind = BOOLEAN if isinstance(value, bool) else TEXT if isinstance(value, str) else NUMBER
        return kind, lambda r, n: value

    def _list(self, args: Any, names: Any) -> tuple[Kind, Value]:
        parts = [self.compile(arg, names) for arg in args]
        item = EMPTY
        for kind, _value in parts:
            item = self._same(item, kind, _("The values of a list"))
        values = [value for _kind, value in parts]
        return Kind("list", item=item), lambda r, n: [value(r, n) for value in values]

    def _field(self, model: str, name: str) -> Kind:
        field = self.fields_of(model).get(name)
        kind = field_kind(field) if field is not None else None
        if field is None:
            raise FormulaError(_("There is no field “{name}” here.", name=name))
        if kind is None:
            raise FormulaError(_("The field “{name}” cannot be used in a formula.", name=name))
        return kind

    def _path(self, parts: list[str], names: Mapping[str, tuple[str, str]]) -> tuple[Kind, Value]:
        first, rest = parts[0], list(parts)
        start: Value
        if first in names:
            model, prefix = names[first]
            rest = rest[1:]
            start = lambda r, n: n[first]  # noqa: E731
            if not rest:
                return Kind("record", model), start
        elif first in _MOMENTS and (self.alone or first not in self.fields_of(self.model)):
            if len(parts) > 1:
                raise FormulaError(_("“{name}” has no fields.", name=first))
            return self._moment_of(first)
        elif self.alone:
            raise FormulaError(
                _("it cannot read “{name}”, as a new record is empty at first.", name=first)
            )
        else:
            model, prefix = self.model, ""
            start = lambda r, n: r  # noqa: E731
        links: list[str] = []
        kind = Kind("record", model)
        several = False
        for index, name in enumerate(rest):
            target = kind.item if kind.name == "list" else kind
            if target is None or target.name != "record":
                raise FormulaError(_("“{name}” has no fields.", name=rest[index - 1]))
            kind = self._field(target.model or "", name)
            several = several or kind.name == "list"
            links.append(name)
        self.depends[".".join([*([prefix] if prefix else []), *rest])] = None
        read = _reader(links, several, kind)
        if several:
            return Kind("list", item=kind.item or kind), lambda r, n: read(start(r, n))
        return kind, lambda r, n: read(start(r, n))

    def _moment_of(self, name: str) -> tuple[Kind, Value]:
        """``today`` (where the user is) or ``now`` (in UTC, as times are kept)."""
        from modora.orm.fields import Date, Datetime

        self.today = True
        if name == "today":
            return DATE, lambda r, n: Date.today(r)
        return DATETIME, lambda r, n: Datetime.now(r)

    def _for(self, tree: Mapping[str, Any], names: Mapping[str, Any]) -> tuple[Kind, Value]:
        if names:
            raise FormulaError(_("A formula goes through one list at a time."))
        name, source = tree["for"], tree["in"]
        kind, records = self.compile(source, names)
        if "path" not in source or kind.item is None or kind.item.name != "record":
            raise FormulaError(_("“for … in” needs a list of records of this one."))
        inside = {name: (kind.item.model or "", ".".join(source["path"]))}
        item, value = self.compile(tree["item"], inside)
        tests = [self.compile(test, inside)[1] for test in tree["if"]]

        def values(r: Any, n: Mapping[str, Any]) -> list[Any]:
            found = []
            for record in records(r, n):
                scope = {name: record}
                try:
                    if all(_true(test(r, scope)) for test in tests):
                        found.append(value(r, scope))
                except _NO_RESULT:
                    continue  # a line without a result
            return found

        return Kind("list", item=item), values

    # ------------------------------------------------------------ operators
    def _same(self, a: Kind, b: Kind, what: str) -> Kind:
        """The kind two values that may stand for each other have."""
        if a.name == "empty" or a == b:
            return b
        if b.name == "empty":
            return a
        if {a.name, b.name} == {"date", "datetime"}:
            return DATETIME
        raise FormulaError(_("{what} must be alike: {a} and {b}.", what=what, a=str(a), b=str(b)))

    def _expect(self, part: tuple[Kind, Value], kind: Kind, what: str) -> Value:
        if part[0] != kind:
            raise FormulaError(
                _(
                    "{what} needs {kind}, not {found}.",
                    what=what,
                    kind=str(kind),
                    found=str(part[0]),
                )
            )
        return part[1]

    @staticmethod
    def _logic(op: str, parts: list[tuple[Kind, Value]]) -> tuple[Kind, Value]:
        kinds = {kind for kind, _value in parts if kind.name != "empty"}
        values = [value for _kind, value in parts]
        stop = op == "or"

        def choose(r: Any, n: Mapping[str, Any]) -> Any:
            found = None
            for value in values:
                found = value(r, n)
                if _true(found) is stop:
                    break
            return found

        if len(kinds) == 1:
            return kinds.pop(), choose
        return BOOLEAN, lambda r, n: _true(choose(r, n))

    def _if(self, parts: list[tuple[Kind, Value]]) -> tuple[Kind, Value]:
        (_kind, test), (a, then), (b, otherwise) = parts
        kind = self._same(a, b, _("Both results of “if … else”"))
        return kind, lambda r, n: then(r, n) if _true(test(r, n)) else otherwise(r, n)

    def _compare(self, op: str, parts: Any, trees: Any) -> tuple[Kind, Value]:
        (a, left), (b, right) = parts
        if "empty" in (a.name, b.name):  # == None, != None
            if op not in ("==", "!="):
                raise FormulaError(_("Only == and != compare with None."))
            value = left if b.name == "empty" else right
            if op == "==":
                return BOOLEAN, lambda r, n: _is_empty(value(r, n))
            return BOOLEAN, lambda r, n: not _is_empty(value(r, n))
        for kind, index in ((a, 1), (b, 0)):  # a date and a day in quotes
            other = parts[index]
            if kind.name in ("date", "datetime") and other[0] == TEXT and "lit" in trees[index]:
                day = self._literal(self._day(trees[index]["lit"]))[1]
                if index:
                    b, right = DATE, day
                else:
                    a, left = DATE, day
        kind = self._same(a, b, _("What is compared"))
        if kind.name == "list":
            raise FormulaError(_("Lists cannot be compared; use sum, count, any or all."))
        if op not in ("==", "!=") and kind.name in ("record", "boolean"):
            raise FormulaError(_("{kind} has no order.", kind=str(kind).capitalize()))
        test = _TESTS[op]
        both = kind == DATETIME and a != b

        def compare(r: Any, n: Mapping[str, Any]) -> bool:
            x, y = left(r, n), right(r, n)
            if x is None or y is None:
                return op == "!=" if (x is None) != (y is None) else op == "=="
            return test(_moment(x), _moment(y)) if both else test(x, y)

        return BOOLEAN, compare

    @staticmethod
    def _day(text: str) -> date:
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise FormulaError(
                _("“{text}” is not a date: write it as '2026-12-31'.", text=text)
            ) from None

    def _contains(self, op: str, parts: Any) -> tuple[Kind, Value]:
        (a, item), (b, container) = parts
        if b == TEXT:
            self._expect(parts[0], TEXT, "in")
        elif b.item is not None:
            self._same(a, b.item, _("What is compared"))
        else:
            raise FormulaError(_("“in” needs a list or a text on its right."))
        wanted = op == "in"
        return BOOLEAN, lambda r, n: (item(r, n) in container(r, n)) is wanted

    def _arithmetic(self, op: str, parts: Any) -> tuple[Kind, Value]:
        (a, left), (b, right) = parts
        days = ("date", "datetime")
        if op == "+" and a == b == TEXT:
            return TEXT, lambda r, n: (left(r, n) or "") + (right(r, n) or "")
        if op in "+-" and a.name in days and b == NUMBER:
            sign = 1 if op == "+" else -1
            return a, lambda r, n: _shift(left(r, n), right(r, n), sign)
        if op == "+" and a == NUMBER and b.name in days:
            return b, lambda r, n: _shift(right(r, n), left(r, n), 1)
        if op == "-" and a.name in days and b.name in days:
            return NUMBER, lambda r, n: _between(left(r, n), right(r, n))
        if a != NUMBER or b != NUMBER:
            hint = ""
            if op == "+" and TEXT in (a, b):
                hint = " " + _("text(…) makes a text of a number or a date.")
            raise FormulaError(
                _("“{op}” does not go with {a} and {b}.", op=op, a=str(a), b=str(b)) + hint
            )
        calculate = _NUMERIC[op]

        def arithmetic(r: Any, n: Mapping[str, Any]) -> Any:
            x, y = left(r, n), right(r, n)
            _numbers(x, y)
            return calculate(x, y)

        return NUMBER, arithmetic

    # ------------------------------------------------------------ functions
    def _call(self, name: str, args: Any, names: Any) -> tuple[Kind, Value]:
        if name in _MOMENTS:  # today() is today
            if args:
                raise FormulaError(_("{name}(…) is written {usage}.", name=name, usage=name))
            return self._moment_of(name)
        maker = _FUNCTIONS.get(name)
        if maker is None:
            raise FormulaError(_("There is no function “{name}”.", name=name))
        parts = [self.compile(arg, names) for arg in args]
        least, most, make = maker
        if not least <= len(parts) <= most:
            raise FormulaError(
                _("{name}(…) is written {usage}.", name=name, usage=FUNCTIONS[name][0])
            )
        return make(self, name, parts)


_MOMENTS = {"today": _lt("the current day"), "now": _lt("the current date and time (UTC)")}


def _reader(links: list[str], several: bool, kind: Kind) -> Callable[[Any], Any]:
    """Reads a path from a record: one value, or the list of all values."""
    last = links[-1]
    before = links[:-1]
    if not several:
        empty_text = kind == TEXT
        single = kind.name == "record"

        def read_one(record: Any) -> Any:
            for link in before:
                record = record[link]
            value = record[last]
            if single:
                return value or None
            return (value or "") if empty_text else value

        if before or single or empty_text:
            return read_one
        return lambda record: record[last]

    def read_all(record: Any) -> list[Any]:
        found = [record]
        for link in before:
            found = [one for each in found for one in each[link]]
        if kind.name in ("record", "list"):
            return [one for each in found for one in each[last]]
        values = [value for each in found for value in each._fields[last].values_of(each)]
        return [value or "" for value in values] if kind == TEXT else values

    return read_all


def _shift(moment: Any, days: Any, sign: int) -> Any:
    _numbers(moment, days)
    if type(moment) is date:
        days = math.floor(days)
    try:
        return moment + sign * timedelta(days=days)
    except OverflowError:
        raise _Null from None


def _between(a: Any, b: Any) -> Any:
    """The days from ``b`` to ``a``: with a part of a day between two moments, whole ones when
    either is a day (which has no hour to count from)."""
    _numbers(a, b)
    if isinstance(a, datetime) and isinstance(b, datetime):
        return (a - b).total_seconds() / 86400
    return (_day(a) - _day(b)).days


def _divide(a: float, b: float) -> float:
    if b == 0:
        raise _Null
    return a / b


def _floor_divide(a: float, b: float) -> float:
    if b == 0:
        raise _Null
    return math.floor(a / b) if isinstance(a, float) or isinstance(b, float) else a // b


def _modulo(a: float, b: float) -> float:
    if b == 0:
        raise _Null
    return a - b * math.floor(a / b)


_NUMERIC: dict[str, Callable[[Any, Any], Any]] = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "/": _divide,
    "//": _floor_divide,
    "%": _modulo,
}
_TESTS: dict[str, Callable[[Any, Any], bool]] = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


# ---------------------------------------------------------------- functions
Part = tuple[Kind, Value]


def _items(compiler: _Compiler, name: str, part: Part) -> tuple[Kind, Value]:
    kind, value = part
    if kind.item is None:
        raise FormulaError(
            _(
                "{name}(…) needs a list, such as line_ids.quantity, not {found}.",
                name=name,
                found=str(kind),
            )
        )
    return kind.item, value


def _known(values: list[Any]) -> list[Any]:
    return [value for value in values if value is not None]


def _make_total(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    item, values = _items(compiler, name, parts[0])
    if item not in (NUMBER, EMPTY):
        raise FormulaError(
            _(
                "{what} needs {kind}, not {found}.",
                what=f"{name}(…)",
                kind=str(NUMBER),
                found=str(item),
            )
        )
    if name == "sum":
        return NUMBER, lambda r, n: sum(_known(values(r, n)))

    def average(r: Any, n: Mapping[str, Any]) -> Any:
        found = _known(values(r, n))
        return _divide(sum(found), len(found))

    return NUMBER, average


def _make_extreme(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    pick = min if name == "min" else max
    values: Any
    if len(parts) == 1:
        kind, values = _items(compiler, name, parts[0])
    else:
        kind = EMPTY
        for other, _value in parts:
            kind = compiler._same(kind, other, f"{name}(…)")
        each: list[Any] = [value for _kind, value in parts]
        mixed = kind == DATETIME

        def several(r: Any, n: Mapping[str, Any]) -> list[Any]:
            found = [value(r, n) for value in each]
            return [_moment(one) for one in found if one is not None] if mixed else found

        values = several

    if kind.name in ("record", "list", "boolean"):
        raise FormulaError(_("{kind} has no order.", kind=str(kind).capitalize()))
    return kind, lambda r, n: pick(_known(values(r, n)), default=None)


def _make_count(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    kind, value = parts[0]
    if name == "len" and kind == TEXT:
        return NUMBER, lambda r, n: len(value(r, n) or "")
    _item, values = _items(compiler, name, parts[0])
    return NUMBER, lambda r, n: len(values(r, n))


def _make_any(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    _item, values = _items(compiler, name, parts[0])
    if name == "any":
        return BOOLEAN, lambda r, n: any(_true(value) for value in values(r, n))
    return BOOLEAN, lambda r, n: all(_true(value) for value in values(r, n))


def _make_round(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    number = compiler._expect(parts[0], NUMBER, f"{name}(…)")
    places = compiler._expect(parts[1], NUMBER, f"{name}(…)") if len(parts) > 1 else None

    def rounded(r: Any, n: Mapping[str, Any]) -> Any:
        value, to = number(r, n), places(r, n) if places else 0
        _numbers(value, to)
        return round_half_up(value, max(-9, min(9, int(to))))

    return NUMBER, rounded


def _make_number(calculate: Callable[[Any], Any]) -> Any:
    def make(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
        number = compiler._expect(parts[0], NUMBER, f"{name}(…)")

        def value(r: Any, n: Mapping[str, Any]) -> Any:
            found = number(r, n)
            _numbers(found, 0)
            return calculate(found)

        return NUMBER, value

    return make


def _make_text(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    kind, value = parts[0]
    places = compiler._expect(parts[1], NUMBER, "text(…)") if len(parts) > 1 else None
    if kind.name not in ("number", "text", "date", "datetime") or (places and kind != NUMBER):
        raise FormulaError(
            _("text(…) takes a number, a date or a text, not {found}.", found=str(kind))
        )

    def text(r: Any, n: Mapping[str, Any]) -> str:
        found = value(r, n)
        if found is None:
            return ""
        if kind == NUMBER:
            if places is None:
                return _plain(found)
            to = max(0, min(9, int(places(r, n) or 0)))
            return f"{round_half_up(found, to):.{to}f}"
        if kind == DATETIME:
            return _moment(found).isoformat(sep=" ", timespec="minutes")
        return found if kind == TEXT else found.isoformat()

    return TEXT, text


def _make_case(change: Callable[[str], str]) -> Any:
    def make(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
        text = compiler._expect(parts[0], TEXT, f"{name}(…)")
        return TEXT, lambda r, n: change(text(r, n) or "")

    return make


def _make_join(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    item, values = _items(compiler, name, parts[0])
    if item not in (TEXT, EMPTY):
        raise FormulaError(
            _("{what} needs {kind}, not {found}.", what="join(…)", kind=str(TEXT), found=str(item))
        )
    between = compiler._expect(parts[1], TEXT, "join(…)") if len(parts) > 1 else None
    return TEXT, lambda r, n: (between(r, n) if between else ", ").join(
        value for value in values(r, n) if value
    )


def _make_date(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    if len(parts) == 2:
        raise FormulaError(_("{name}(…) is written {usage}.", name=name, usage=FUNCTIONS[name][0]))
    if len(parts) == 1:
        kind, value = parts[0]
        if kind.name not in ("date", "datetime"):
            raise FormulaError(
                _(
                    "{what} needs {kind}, not {found}.",
                    what="date(…)",
                    kind=str(DATETIME),
                    found=str(kind),
                )
            )

        def day(r: Any, n: Mapping[str, Any]) -> Any:
            return _day(value(r, n))

        return DATE, day
    numbers = [compiler._expect(part, NUMBER, "date(…)") for part in parts]

    def made(r: Any, n: Mapping[str, Any]) -> Any:
        try:
            return date(*(int(number(r, n)) for number in numbers))
        except (TypeError, ValueError):
            raise _Null from None

    return DATE, made


def _make_part(read: Callable[[Any], int]) -> Any:
    def make(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
        kind, value = parts[0]
        if kind.name not in ("date", "datetime"):
            raise FormulaError(
                _(
                    "{what} needs {kind}, not {found}.",
                    what=f"{name}(…)",
                    kind=str(DATE),
                    found=str(kind),
                )
            )

        def part(r: Any, n: Mapping[str, Any]) -> Any:
            found = value(r, n)
            _numbers(found, 0)
            return read(found)

        return NUMBER, part

    return make


def _make_months(compiler: _Compiler, name: str, parts: list[Part]) -> Part:
    kind, value = parts[0]
    if kind.name not in ("date", "datetime"):
        raise FormulaError(
            _(
                "{what} needs {kind}, not {found}.",
                what="add_months(…)",
                kind=str(DATE),
                found=str(kind),
            )
        )
    months = compiler._expect(parts[1], NUMBER, "add_months(…)")

    def shifted(r: Any, n: Mapping[str, Any]) -> Any:
        found, count = value(r, n), months(r, n)
        _numbers(found, count)
        month = found.month - 1 + int(count)
        year, month = found.year + month // 12, month % 12 + 1
        if not 1 <= year <= 9999:
            raise _Null
        last = (
            (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
            if ((year, month) != (9999, 12))
            else 31
        )
        return found.replace(year=year, month=month, day=min(found.day, last))

    return kind, shifted


_FUNCTIONS: dict[str, tuple[int, int, Any]] = {
    "sum": (1, 1, _make_total),
    "avg": (1, 1, _make_total),
    "min": (1, 9, _make_extreme),
    "max": (1, 9, _make_extreme),
    "count": (1, 1, _make_count),
    "len": (1, 1, _make_count),
    "any": (1, 1, _make_any),
    "all": (1, 1, _make_any),
    "round": (1, 2, _make_round),
    "abs": (1, 1, _make_number(abs)),
    "floor": (1, 1, _make_number(math.floor)),
    "ceil": (1, 1, _make_number(math.ceil)),
    "text": (1, 2, _make_text),
    "upper": (1, 1, _make_case(str.upper)),
    "lower": (1, 1, _make_case(str.lower)),
    "join": (1, 2, _make_join),
    "date": (1, 3, _make_date),
    "year": (1, 1, _make_part(lambda moment: moment.year)),
    "month": (1, 1, _make_part(lambda moment: moment.month)),
    "day": (1, 1, _make_part(lambda moment: moment.day)),
    "weekday": (1, 1, _make_part(lambda moment: moment.isoweekday())),
    "add_months": (2, 2, _make_months),
}

FUNCTIONS: dict[str, tuple[str, str]] = {
    "sum": ("sum(line_ids.quantity)", _lt("adds up a list")),
    "avg": ("avg(line_ids.price)", _lt("the average of a list")),
    "min": ("min(line_ids.date)", _lt("the smallest, of a list or of several values")),
    "max": ("max(amount, 0)", _lt("the largest, of a list or of several values")),
    "count": ("count(line_ids)", _lt("how many there are")),
    "len": ("len(name)", _lt("the length of a text")),
    "any": ("any(line_ids.done)", _lt("whether one of a list is true")),
    "all": ("all(line_ids.done)", _lt("whether all of a list are true")),
    "round": ("round(amount, 2)", _lt("rounds, half away from zero")),
    "abs": ("abs(amount)", _lt("without its sign")),
    "floor": ("floor(amount)", _lt("the whole number below")),
    "ceil": ("ceil(amount)", _lt("the whole number above")),
    "text": ("text(amount, 2)", _lt("a number or a date as text")),
    "upper": ("upper(name)", _lt("in capital letters")),
    "lower": ("lower(name)", _lt("in small letters")),
    "join": ("join(tag_ids.name, ', ')", _lt("the texts of a list in one")),
    "date": ("date(2026, 12, 31)", _lt("a day, or the day of a date and time (UTC)")),
    "year": ("year(date)", _lt("the year of a date")),
    "month": ("month(date)", _lt("the month of a date, 1 to 12")),
    "day": ("day(date)", _lt("the day of the month")),
    "weekday": ("weekday(date)", _lt("the day of the week, Monday is 1")),
    "add_months": ("add_months(date, 3)", _lt("a date some months later")),
}
"""How each function is written, and what it does."""

ALONE: dict[str, str] = {
    "round": "round(10 / 3, 2)",
    "floor": "floor(10 / 3)",
    "ceil": "ceil(10 / 3)",
    "min": "min(day(today), 28)",
    "max": "max(day(today), 5)",
    "text": "text(year(today))",
    "date": "date(year(today), 12, 31)",
    "year": "year(today)",
    "month": "month(today)",
    "day": "day(today)",
    "weekday": "weekday(today)",
    "add_months": "add_months(today, 1)",
}
"""The functions that are of use without a record, as in a default value, written for that."""

SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (_lt("Numbers"), ("round", "floor", "ceil", "abs", "min", "max")),
    (_lt("Texts"), ("text", "upper", "lower", "len", "join")),
    (_lt("Dates"), ("date", "year", "month", "day", "weekday", "add_months")),
    (_lt("Lists"), ("sum", "avg", "count", "any", "all")),
)
"""The functions by what they work on, for the help."""

_EXAMPLES: tuple[tuple[str, str], ...] = (
    ("amount * 2 + 1", _lt("calculates, with + - * / // and %")),
    ("customer_id.email", _lt("a field of the linked record")),
    ("line_ids.quantity", _lt("the values of all lines, for the functions of lists")),
    ("'high' if amount > 100 else 'low'", _lt("one or the other, by a condition")),
    ("date + 14", _lt("so many days later")),
)
_EXAMPLES_ALONE: tuple[tuple[str, str], ...] = (
    ("today + 30", _lt("so many days later")),
    ("now() + 1/24", _lt("an hour later")),
    ("1 if month(today) < 7 else 2", _lt("one or the other, by a condition")),
)


# ---------------------------------------------------------------- completion
_TOKEN = re.compile(r"[^\W\d]\w*(?:\.\w*)*$")
_LOOP = re.compile(r"\bfor\s+(\w+)\s+in\s+([\w.]+)")
_UNLISTED = frozenset({"display_name", "create_uid", "write_uid", "write_date"})


def _model_at(path: list[str], model: str, fields_of: Any) -> str | None:
    for name in path:
        field = fields_of(model).get(name)
        if field is None or not field.relational or field.private:
            return None
        model = field.comodel_name
    return model


def suggest(
    source: str,
    cursor: int,
    model: str,
    fields_of: Callable[[str], Mapping[str, Field[Any]]],
    terms: Mapping[str, str],
    limit: int = 40,
    *,
    alone: bool = False,
) -> dict[str, Any]:
    """What may be written at ``cursor``: ``{"start": where the typed name begins, "items":
    [{"insert", "label", "detail", "kind"}]}``. A field is found by its name or its label
    (translated by ``terms``). ``alone``: there is no record to read."""
    before = source[:cursor]
    quoted = before.count("'") % 2 or before.count('"') % 2
    match = _TOKEN.search(before)
    token = match.group(0) if match else ""
    if quoted:
        return {"start": cursor, "items": []}
    loops = {name: path.split(".") for name, path in _LOOP.findall(source)}
    *path, typed = token.split(".")
    if path and path[0] in loops:
        path = [*loops[path[0]], *path[1:]]
    target = None if alone else _model_at(path, model, fields_of) if path else model
    typed_lower = typed.lower()
    items: list[tuple[int, dict[str, Any]]] = []

    def rank(*texts: str) -> int | None:
        if not typed_lower:
            return 1
        if any(text.lower().startswith(typed_lower) for text in texts):
            return 0
        return 1 if any(typed_lower in text.lower() for text in texts) else None

    for name, field in fields_of(target).items() if target else ():
        kind = field_kind(field)
        if kind is None or name in _UNLISTED:
            continue
        label = terms.get(field.string, field.string)
        found = rank(name, label)
        if found is not None:
            items.append(
                (found, {"insert": name, "label": label, "detail": str(kind), "kind": "field"})
            )
    if not path:
        items += [
            (found, {"insert": name, "label": name, "detail": _("a line"), "kind": "name"})
            for name in loops
            if (found := rank(name)) is not None
        ]
        items += [
            (found + 2, {"insert": name, "label": name, "detail": str(what), "kind": "name"})
            for name, what in _MOMENTS.items()
            if (found := rank(name)) is not None
        ]
        for name, (usage, what) in FUNCTIONS.items():
            if alone and name not in ALONE:
                continue
            if (found := rank(name)) is not None:
                items.append(
                    (
                        found + 2,
                        {
                            "insert": f"{name}(",
                            "label": ALONE[name] if alone else usage,
                            "detail": str(what),
                            "kind": "function",
                        },
                    )
                )
    items.sort(key=lambda item: item[0])
    return {"start": cursor - len(typed), "items": [item for _rank, item in items[:limit]]}


# ---------------------------------------------------------------- the help
def field_rows(
    model: str,
    fields_of: Callable[[str], Mapping[str, Field[Any]]],
    terms: Mapping[str, str],
) -> list[dict[str, str]]:
    """The fields of ``model`` a formula may read, by label: ``[{"code", "text"}]``."""
    rows = []
    for name, field in fields_of(model).items():
        kind = field_kind(field)
        if kind is not None and name not in _UNLISTED:
            label = terms.get(field.string, field.string)
            rows.append({"code": name, "text": f"{label} ({kind})"})
    return sorted(rows, key=lambda row: row["text"].casefold())


def guide(*, alone: bool = False) -> list[dict[str, Any]]:
    """What a formula may be made of: ``[{"title", "rows": [{"code", "text"}]}]``. ``alone``:
    only what works without a record, as in a default value."""

    def section(title: str, rows: Iterable[tuple[str, str]]) -> dict[str, Any]:
        return {"title": title, "rows": [{"code": code, "text": str(text)} for code, text in rows]}

    examples = _EXAMPLES_ALONE if alone else _EXAMPLES
    found = [section(_("Examples"), examples), section(_("The moment"), _MOMENTS.items())]
    for title, names in SECTIONS:
        rows = [
            (ALONE[name] if alone else FUNCTIONS[name][0], FUNCTIONS[name][1])
            for name in names
            if not alone or name in ALONE
        ]
        if rows:
            found.append(section(str(title), rows))
    return found
