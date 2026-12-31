# SPDX-License-Identifier: Apache-2.0
"""Domains: search conditions as data, compiled to SQLAlchemy Core.

A domain is a list in prefix notation. Terms are ``(path, operator, value)`` triples; ``"&"``,
``"|"`` and ``"!"`` combine the following one or two items; consecutive items are AND-ed::

    ["|", ("state", "=", "draft"), "&", ("amount_total", ">", 100),
     ("customer_id.country_id.code", "=", "SA")]

A datetime compared with a day (``"2026-01-01"`` or a ``date``) is compared with the moment the
day begins in the time zone of the user (``env.zone``).

Domains from clients are data, never code. :func:`parse` turns a domain into a tree of
:class:`Node` objects; :func:`normalize` simplifies it; :class:`Query` compiles it for a
model, joining Many2one paths with LEFT JOINs and turning x2many paths into ``EXISTS``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import aggregate_order_by

from modora.db.functions import in_ids
from modora.orm import search_index
from modora.orm.environment import NewId
from modora.tools import timezones

if TYPE_CHECKING:
    from modora.orm.fields import Field
    from modora.orm.models import BaseModel

__all__ = [
    "FALSE",
    "OPERATORS",
    "TRUE",
    "And",
    "Cond",
    "Matches",
    "Node",
    "Not",
    "Or",
    "Query",
    "RecordsOf",
    "and_domains",
    "normalize",
    "or_domains",
    "parse",
    "to_list",
]

OPERATORS = frozenset(
    {
        "=", "!=", "<", "<=", ">", ">=", "in", "not in",
        "like", "not like", "ilike", "not ilike", "=like", "=ilike",
        "child_of", "parent_of", "any", "not any",
    }
)  # fmt: skip
_NEGATION = {
    "=": "!=",
    "!=": "=",
    "in": "not in",
    "not in": "in",
    "like": "not like",
    "not like": "like",
    "ilike": "not ilike",
    "not ilike": "ilike",
    "any": "not any",
    "not any": "any",
}
_ORDER_TERM = re.compile(
    r"^\s*(?P<path>[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)*)"
    r"(?:\s+(?P<dir>asc|desc))?(?:\s+nulls\s+(?P<nulls>first|last))?\s*$",
    re.IGNORECASE,
)


# ================================================================ tree


class Node:
    """A node of a parsed domain."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class Cond(Node):
    path: str
    operator: str
    value: Any


@dataclass(frozen=True, slots=True)
class And(Node):
    children: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Or(Node):
    children: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Not(Node):
    child: Node


@dataclass(frozen=True, slots=True)
class Matches(Node):
    """The model's ``_search_fields`` hold every word of a text (server code only: the client
    has no way to send it). ``begins``: each is how a word of them begins, which the index also
    finds for one or two letters."""

    words: tuple[str, ...]
    begins: bool = False


TRUE = And(())
FALSE = Or(())


@dataclass(frozen=True, slots=True)
class RecordsOf:
    """The value of an ``in``/``not in`` condition on an integer column: the ids of the
    records of ``model`` that match ``node``, compiled as a subquery (record rules use it to
    follow a ``res_model``/``res_id`` reference, see ``sys.attachment``). ``column`` names an
    integer field of ``model`` to take instead of the id: the other way round, the records
    some activities are about (``("id", "in", RecordsOf("mail.activity", node, "res_id"))``)."""

    model: str
    node: Node
    column: str = "id"


def parse(domain: Any) -> Node:
    """Parse a domain list (or return a :class:`Node` unchanged)."""
    if isinstance(domain, Node):
        return domain
    if domain is None:
        return TRUE
    if not isinstance(domain, list | tuple):
        raise ValueError(f"a domain must be a list, got {domain!r}")
    stack: list[Node] = []
    for item in reversed(domain):
        if item in ("&", "|"):
            if len(stack) < 2:
                raise ValueError(f"domain operator {item!r} needs two operands: {domain!r}")
            first, second = stack.pop(), stack.pop()
            stack.append(And((first, second)) if item == "&" else Or((first, second)))
        elif item == "!":
            if not stack:
                raise ValueError(f"domain operator '!' needs an operand: {domain!r}")
            stack.append(Not(stack.pop()))
        elif isinstance(item, list | tuple) and len(item) == 3:
            path, operator, value = item
            if not isinstance(path, str) or not path:
                raise ValueError(f"invalid domain term {item!r}")
            operator = str(operator).lower()
            if operator not in OPERATORS:
                raise ValueError(f"invalid domain operator {operator!r} in {item!r}")
            if isinstance(value, list):
                value = tuple(value) if operator not in ("any", "not any") else value
            stack.append(Cond(path, operator, value))
        elif item is True:
            stack.append(TRUE)
        elif item is False:
            stack.append(FALSE)
        else:
            raise ValueError(f"invalid domain item {item!r}")
    if not stack:
        return TRUE
    return stack[0] if len(stack) == 1 else And(tuple(reversed(stack)))


def normalize(node: Node) -> Node:
    """Flatten AND/OR, push negations down, drop neutral elements."""
    if isinstance(node, Cond | Matches):
        return node
    if isinstance(node, Not):
        child = node.child
        if isinstance(child, Not):
            return normalize(child.child)
        if isinstance(child, And):
            return normalize(Or(tuple(Not(c) for c in child.children)))
        if isinstance(child, Or):
            return normalize(And(tuple(Not(c) for c in child.children)))
        if isinstance(child, Cond) and child.operator in _NEGATION:
            return Cond(child.path, _NEGATION[child.operator], child.value)
        return Not(normalize(child))
    kind = type(node)
    assert isinstance(node, And | Or)
    children: list[Node] = []
    for child in node.children:
        child = normalize(child)
        if isinstance(child, And | Or) and type(child) is kind:
            children.extend(child.children)
        elif (kind is And and child == FALSE) or (kind is Or and child == TRUE):
            return child
        elif (kind is And and child == TRUE) or (kind is Or and child == FALSE):
            continue
        else:
            children.append(child)
    children = _absorbed(children, Or if kind is And else And)
    if len(children) == 1:
        return children[0]
    return And(tuple(children)) if kind is And else Or(tuple(children))


def _absorbed(children: list[Node], other: type[And | Or]) -> list[Node]:
    """Without the children that another one makes pointless: ``a OR (a AND b)`` is ``a``, and
    so is ``a AND (a OR b)``. Record rules of groups that imply each other combine to this, and
    what is left out saves its joins."""
    if len(children) < 2 or not any(isinstance(child, other) for child in children):
        return children
    parts = [child.children if isinstance(child, other) else (child,) for child in children]  # type: ignore[attr-defined]
    kept: list[int] = []
    for i, mine in enumerate(parts):
        if not any(
            all(part in mine for part in theirs) and (len(theirs) < len(mine) or j < i)
            for j, theirs in enumerate(parts) if j != i
        ):  # fmt: skip
            kept.append(i)
    return [children[i] for i in kept]


def to_list(node: Node) -> list[Any]:
    """Serialize a node back to a domain list."""
    if isinstance(node, Cond):
        value = list(node.value) if isinstance(node.value, tuple) else node.value
        return [(node.path, node.operator, value)]
    if isinstance(node, Not):
        return ["!", *to_list(node.child)]
    assert isinstance(node, And | Or)
    if not node.children:
        return [] if isinstance(node, And) else [("id", "in", [])]
    op = "&" if isinstance(node, And) else "|"
    result: list[Any] = [op] * (len(node.children) - 1)
    for child in node.children:
        result.extend(to_list(child))
    return result


def and_domains(*domains: Any) -> list[Any]:
    """AND several domains into one domain list."""
    return to_list(normalize(And(tuple(parse(d) for d in domains))))


def or_domains(*domains: Any) -> list[Any]:
    """OR several domains into one domain list."""
    return to_list(normalize(Or(tuple(parse(d) for d in domains))))


def paths_in(node: Node) -> Iterable[str]:
    """Every field path mentioned by a domain tree."""
    if isinstance(node, Cond):
        yield node.path
    elif isinstance(node, Not):
        yield from paths_in(node.child)
    elif isinstance(node, And | Or):
        for child in node.children:
            yield from paths_in(child)


# ================================================================ compilation


_TRIGRAM = re.compile(r"[^\W_]{3}")
"""A text the trigram index can look up: three letters or digits in a row."""


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _alias_name(parent: str, field_name: str) -> str:
    name = f"{parent}__{field_name}"
    if len(name) <= 63:
        return name
    digest = hashlib.sha1(name.encode(), usedforsecurity=False).hexdigest()[:10]
    return f"{name[:50]}_{digest}"


def _ids_of(value: Any) -> list[Any]:
    if value is None or value is False:
        return []
    if hasattr(value, "_ids"):
        return list(value._ids)
    if isinstance(value, int) and not isinstance(value, bool):
        return [value]
    if isinstance(value, Iterable) and not isinstance(value, str):
        return [v for v in value if v is not None and v is not False]
    raise ValueError(f"expected ids, got {value!r}")


def _table_alias(model: BaseModel, table: sa.Table, name: str) -> Any:
    """``table AS name``, built once per registry (``Registry.sql_aliases``)."""
    aliases = model.pool.sql_aliases
    key = (table.name, name)
    found = aliases.get(key)
    if found is None:
        found = table.alias(name)
        _ = found.c  # build the column proxies before the alias is shared between threads
        aliases[key] = found
    return found


class Query:
    """SELECT builder for one model: compiles domains and orderings into SQLAlchemy Core.

    ``model`` is an (empty) recordset: its environment supplies the registry and context.
    """

    def __init__(
        self, model: BaseModel, alias: str | None = None, parent: Query | None = None
    ) -> None:
        self.model = model
        self.root: Query = parent.root if parent else self
        if parent is None:
            self._alias_count = 0
        name = alias or model._table
        self.table = _table_alias(model, model._sa_table, name)
        self._joins: dict[tuple[str, str], tuple[sa.FromClause, Any]] = {}

    # ------------------------------------------------------------ helpers
    def _unique_alias(self, prefix: str) -> str:
        root = self.root
        root._alias_count += 1
        return f"{prefix[:40]}_{root._alias_count}"

    def join_many2one(self, alias: Any, field: Field[Any]) -> Any:
        """LEFT JOIN the comodel of a saved Many2one (memoised per alias and field)."""
        key = (alias.name, field.name)
        joined = self._joins.get(key)
        if joined is not None:
            return joined[0]
        comodel = self.model.env[field.comodel_name]
        target = _table_alias(comodel, comodel._sa_table, _alias_name(alias.name, field.name))
        link = _field_sql(comodel, field, alias) if field.keyed else alias.c[field.name]
        self._joins[key] = (target, link == target.c.id)
        return target

    def from_clause(self) -> sa.FromClause:
        clause: sa.FromClause = self.table
        for target, onclause in self._joins.values():
            clause = clause.outerjoin(target, onclause)
        return clause

    def select(
        self,
        columns: Sequence[Any],
        domain: Any = None,
        order: str | bool | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Any:
        """``SELECT columns FROM model WHERE domain ORDER BY order LIMIT … OFFSET …``."""
        where = self.where(domain) if domain is not None else None
        order_by = self.order_by(order) if isinstance(order, str) or order is None else []
        stmt = sa.select(*columns).select_from(self.from_clause())
        if where is not None:
            stmt = stmt.where(where)
        if order_by:
            stmt = stmt.order_by(*order_by)
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset:
            stmt = stmt.offset(offset)
        return stmt

    def select_id_array(self, domain: Any = None, order: str | None = None) -> Any:
        """``SELECT array_agg(id ORDER BY order) FROM model WHERE domain`` (PostgreSQL): the
        ids of every match in one row, so the driver decodes one array instead of a row per
        record."""
        where = self.where(domain) if domain is not None else None
        order_by = self.order_by(order)
        ids = aggregate_order_by(self.table.c.id, *order_by)
        stmt = sa.select(sa.func.array_agg(ids)).select_from(self.from_clause())
        if where is not None:
            stmt = stmt.where(where)
        return stmt

    # ------------------------------------------------------------ where
    def where(self, domain: Any) -> Any:
        node = normalize(parse(domain))
        return self._compile(node, self.model, self.table)

    def _compile(self, node: Node, model: BaseModel, alias: sa.FromClause) -> Any:
        if isinstance(node, And):
            if not node.children:
                return sa.true()
            return sa.and_(*(self._compile(c, model, alias) for c in node.children))
        if isinstance(node, Or):
            if not node.children:
                return sa.false()
            return sa.or_(*(self._compile(c, model, alias) for c in node.children))
        if isinstance(node, Not):
            return sa.not_(sa.func.coalesce(self._compile(node.child, model, alias), sa.false()))
        if isinstance(node, Matches):
            table = model._sa_table
            dialect = model.env.cr.dialect
            return search_index.matches(alias, table, node.words, dialect, node.begins)
        assert isinstance(node, Cond)
        return self._condition(model, alias, node.path, node.operator, node.value)

    def _condition(
        self, model: BaseModel, alias: sa.FromClause, path: str, op: str, value: Any
    ) -> Any:
        name, _, rest = path.partition(".")
        field = model._fields.get(name)
        if field is None:
            raise ValueError(f"invalid field {model._name}.{name} in domain")
        if rest:
            if field.type == "many2one" and field.column and not field.per_company:
                target = self.join_many2one(alias, field)
                return self._condition(model.env[field.comodel_name], target, rest, op, value)
            if field.type == "many2one" and field.keyed:
                return self._many2one(model, alias, field, "any", [(rest, op, value)])
            if field.relational:
                return self._condition(model, alias, name, "any", [(rest, op, value)])
            raise ValueError(f"{field} is not relational, cannot follow {path!r}")

        # a record being made is linked to nothing yet
        if isinstance(value, list | tuple | set) and NewId in set(map(type, value)):
            value = [v for v in value if type(v) is not NewId]
        elif type(value) is NewId and op in ("=", "!="):
            op, value = ("in" if op == "=" else "not in"), []

        if name == "id":
            return self._id_condition(model, alias, alias.c.id, op, value)
        if field.keyed:  # a key of the custom JSON column
            if field.type == "many2one":
                return self._many2one(model, alias, field, op, value)
            if field.type == "many2many":
                return self._x2many(model, alias, field, op, value)
            return self._column(model, field, _field_sql(model, field, alias), op, value)
        if not field.store:
            domain = field.determine_domain(model, op, value)
            return self._compile(normalize(parse(domain)), model, alias)
        if field.type == "many2one":
            return self._many2one(model, alias, field, op, value)
        if field.type in ("one2many", "many2many"):
            return self._x2many(model, alias, field, op, value)
        return self._column(model, field, _value_column(model, field, alias.c[name]), op, value)

    def _convert(self, model: BaseModel, field: Field[Any], value: Any) -> Any:
        if field.type == "datetime" and timezones.is_day(value):
            value = timezones.day_start(value, model.env.zone)  # a day begins where the user is
        if field.translate:  # compared with the text of the language
            return value if isinstance(value, str) else str(value)
        if field.per_company or field.keyed:  # compared with a JSON value
            cached = type(field).convert_to_cache(field, value, model, validate=False)
            return field.value_to_column(cached)
        return field.convert_to_column(field.convert_to_cache(value, model, validate=False))

    def _column(self, model: BaseModel, field: Field[Any], column: Any, op: str, value: Any) -> Any:
        if field.type == "boolean" and op in ("=", "!="):
            truth = bool(value) == (op == "=")
            return column.is_(True) if truth else sa.not_(sa.func.coalesce(column, sa.false()))
        if op in ("=", "!="):
            if value is None or value is False:
                return column.is_(None) if op == "=" else column.is_not(None)
            converted = self._convert(model, field, value)
            if op == "=":
                return column == converted
            return sa.or_(column != converted, column.is_(None))
        if op in ("in", "not in") and isinstance(value, RecordsOf):
            return self._records_of(model, column, op, value)
        if op in ("in", "not in"):
            values = (
                list(value)
                if isinstance(value, Iterable) and not isinstance(value, str)
                else [value]
            )
            with_null = any(v is None or (v is False and field.type != "boolean") for v in values)
            converted = [
                self._convert(model, field, v)
                for v in values
                if not (v is None or (v is False and field.type != "boolean"))
            ]
            expr = column.in_(converted) if converted else sa.false()
            if with_null:
                expr = sa.or_(expr, column.is_(None))
            return expr if op == "in" else sa.not_(sa.func.coalesce(expr, sa.false()))
        if op in ("<", "<=", ">", ">="):
            if value is None or value is False:
                return sa.false()
            converted = self._convert(model, field, value)
            return {"<": column < converted, "<=": column <= converted,
                    ">": column > converted, ">=": column >= converted}[op]  # fmt: skip
        if op in ("like", "ilike", "not like", "not ilike", "=like", "=ilike"):
            text = "" if value is None or value is False else str(value)
            if op.startswith("="):
                pattern = text
                return column.like(pattern) if op == "=like" else column.ilike(pattern)
            pattern = f"%{_escape_like(text)}%"
            positive = op in ("like", "ilike")
            matcher = column.like if op.endswith(" like") or op == "like" else column.ilike
            expr = matcher(pattern, escape="\\")
            if not positive:
                return sa.or_(sa.not_(expr), column.is_(None))
            indexed = self._through_index(model, field, column, text)
            return expr if indexed is None else sa.and_(expr, indexed)
        raise ValueError(f"operator {op!r} is not supported on {field}")

    def _through_index(
        self, model: BaseModel, field: Field[Any], column: Any, text: str
    ) -> Any | None:
        """For "``field`` contains ``text``" on one of the model's ``_search_fields``: the same
        asked of all of them joined. It is true whenever the first is, so it changes no result,
        but the trigram index serves it, where a text column alone is read row by row. None
        where it would not help: on SQLite, and for a text without three letters in a row."""
        table = model._sa_table
        if (
            model.env.cr.dialect != "postgresql"
            or field.name not in table.info.get(search_index.INFO, ())
            or not _TRIGRAM.search(text)
        ):
            return None
        return search_index.matches(column.table, table, (text,), "postgresql")

    def _records_of(self, model: BaseModel, column: Any, op: str, value: RecordsOf) -> Any:
        target = model.env[value.model]
        sub = Query(target, self._unique_alias(target._table), self)
        subquery = sub.select([sub.table.c[value.column]], value.node, order=False)
        return column.in_(subquery) if op == "in" else column.not_in(subquery)

    def _id_condition(
        self, model: BaseModel, alias: sa.FromClause, column: Any, op: str, value: Any
    ) -> Any:
        if op in ("in", "not in") and isinstance(value, RecordsOf):
            return self._records_of(model, column, op, value)
        if op in ("child_of", "parent_of"):
            return column.in_(self._hierarchy(model, _ids_of(value), op))
        if op in ("any", "not any"):
            sub = Query(model, self._unique_alias(model._table), self)
            subquery = sub.select([sub.table.c.id], value, order=False)
            return column.in_(subquery) if op == "any" else column.not_in(subquery)
        if op in ("=", "!=", "in", "not in") and hasattr(value, "_ids"):
            value = list(value._ids)
        if op in ("=", "!=") and isinstance(value, list | tuple):
            op = "in" if op == "=" else "not in"
        id_field = model._fields["id"]
        if op in ("in", "not in"):
            ids = [v for v in _ids_of(value) if type(v) is int]
            expr = in_ids(column, ids)
            return expr if op == "in" else sa.not_(expr)
        return self._column(model, id_field, column, op, value)

    def _hierarchy(self, model: BaseModel, ids: list[Any], op: str) -> Any:
        parent_name = model._parent_name
        parent = model._fields.get(parent_name)
        if parent is None or parent.type != "many2one" or parent.comodel_name != model._name:
            raise ValueError(f"{op} needs {model._name}.{parent_name} (a Many2one to itself)")
        table = model._sa_table
        ids = [i for i in ids if type(i) is int]
        base = sa.select(table.c.id.label("id")).where(in_ids(table.c.id, ids))
        tree = base.cte(self._unique_alias("tree"), recursive=True)
        step = table.alias(self._unique_alias("step"))
        if op == "child_of":
            recursive = sa.select(step.c.id).where(step.c[parent_name] == tree.c.id)
        else:
            recursive = sa.select(step.c[parent_name]).where(
                step.c.id == tree.c.id, step.c[parent_name].is_not(None)
            )
        tree = tree.union(recursive)
        return sa.select(tree.c.id)

    def _many2one(
        self, model: BaseModel, alias: sa.FromClause, field: Field[Any], op: str, value: Any
    ) -> Any:
        column = _field_sql(model, field, alias)
        comodel = model.env[field.comodel_name]
        if op in ("any", "not any"):
            sub = Query(comodel, self._unique_alias(comodel._table), self)
            subquery = sub.select([sub.table.c.id], value, order=False)
            if op == "any":
                return column.in_(subquery)
            return sa.or_(column.is_(None), column.not_in(subquery))
        if op in ("child_of", "parent_of"):
            if field.comodel_name != model._name and not comodel._parent_name:
                raise ValueError(f"{op} on {field} needs a hierarchy on {field.comodel_name}")
            return column.in_(self._hierarchy(comodel, _ids_of(value), op))
        if op in ("like", "ilike", "not like", "not ilike", "=like", "=ilike") or (
            isinstance(value, str) and op in ("=", "!=")
        ):
            rec_name = comodel._rec_name
            if not rec_name:
                raise ValueError(f"cannot search {field} by name: {comodel._name} has no _rec_name")
            positive = not op.startswith("not") and op != "!="
            name_op = {"!=": "=", "not like": "like", "not ilike": "ilike"}.get(op, op)
            match = self._many2one(model, alias, field, "any", [(rec_name, name_op, value)])
            return match if positive else sa.not_(sa.func.coalesce(match, sa.false()))
        records: Any = value
        if hasattr(records, "_ids"):
            value = (
                list(records._ids)
                if op in ("in", "not in") or len(records._ids) != 1
                else records._ids[0]
            )
            if isinstance(value, list) and op in ("=", "!="):
                op = "in" if op == "=" else "not in"
        return self._column(model, field, column, op, value)

    def _x2many(
        self, model: BaseModel, alias: sa.FromClause, field: Field[Any], op: str, value: Any
    ) -> Any:
        if op in ("any", "not any"):
            exists = self._x2many_exists(model, alias, field, value)
            return exists if op == "any" else sa.not_(exists)
        if op in ("=", "!=") and (value is None or value is False or value == ()):
            exists = self._x2many_exists(model, alias, field, None)
            return sa.not_(exists) if op == "=" else exists
        if op in ("=", "!=", "in", "not in") and not isinstance(value, str):
            ids = _ids_of(value)
            exists = self._x2many_exists(model, alias, field, [("id", "in", ids)])
            return exists if op in ("=", "in") else sa.not_(exists)
        comodel = model.env[field.comodel_name]
        if not comodel._rec_name:
            raise ValueError(f"cannot search {field} with {op!r}")
        positive = not op.startswith("not") and op != "!="
        name_op = {"!=": "=", "not like": "like", "not ilike": "ilike", "not in": "in"}.get(op, op)
        exists = self._x2many_exists(model, alias, field, [(comodel._rec_name, name_op, value)])
        return exists if positive else sa.not_(exists)

    def _x2many_exists(
        self, model: BaseModel, alias: sa.FromClause, field: Field[Any], domain: Any
    ) -> Any:
        comodel = model.env[field.comodel_name]
        sub = Query(comodel, self._unique_alias(comodel._table), self)
        conditions: list[Any] = []
        if field.domain:
            conditions.append(sub.where(field.domain))
        if field.type == "one2many":
            inverse = comodel._fields[field.inverse_name]
            conditions.append(_field_sql(comodel, inverse, sub.table) == alias.c.id)
            if domain is not None:
                conditions.append(sub.where(domain))
            stmt = sa.select(sa.literal(1)).select_from(sub.from_clause()).where(*conditions)
            return sa.exists(stmt)
        if field.keyed:  # a list of ids in the custom JSON column
            from modora.orm.custom_fields import linked_ids

            if domain is not None:
                conditions.append(sub.where(domain))
            targets = sa.select(sub.table.c.id).select_from(sub.from_clause()).where(*conditions)
            name = self._unique_alias("links")
            return linked_ids(field, alias, name, model.env.cr.dialect, targets)
        rel = model.pool.relation_tables[field.relation].alias(self._unique_alias(field.relation))
        link = rel.c[field.column1] == alias.c.id
        if domain is None and not conditions:
            return sa.exists(sa.select(sa.literal(1)).select_from(rel).where(link))
        if domain is not None:
            conditions.append(sub.where(domain))
        targets = sa.select(sub.table.c.id).select_from(sub.from_clause()).where(*conditions)
        return sa.exists(
            sa.select(sa.literal(1)).select_from(rel).where(link, rel.c[field.column2].in_(targets))
        )

    # ------------------------------------------------------------ order
    def order_by(self, order: str | None) -> list[Any]:
        spec = order or self.model._order or "id"
        terms: list[Any] = []
        has_id = False
        for part in spec.split(","):
            if not part.strip():
                continue
            match = _ORDER_TERM.match(part)
            if not match:
                raise ValueError(f"invalid order term {part!r}")
            path = match["path"]
            has_id = has_id or path == "id"
            if order and not self.model.env.su:
                self._check_order_access(path)
            descending = (match["dir"] or "asc").lower() == "desc"
            terms.extend(
                self._order_terms(self.model, self.table, path, descending, match["nulls"], 0)
            )
        if not has_id:
            terms.append(self.table.c.id)
        return terms

    def _check_order_access(self, path: str) -> None:
        """Refuse an order on a field the user may not read (``private`` or ``groups=``), so
        the order of the results cannot reveal its values."""
        model: Any = self.model
        for part in path.split("."):
            field = model._fields.get(part)
            if field is None:
                return
            if field.private or field.groups:
                model._check_field_access([part], "sort by")
            if not field.relational:
                return
            model = model.env[field.comodel_name]

    def _order_terms(
        self,
        model: BaseModel,
        alias: sa.FromClause,
        path: str,
        descending: bool,
        nulls: str | None,
        depth: int,
    ) -> list[Any]:
        name, _, rest = path.partition(".")
        field = model._fields.get(name)
        if field is None:
            raise ValueError(f"invalid field {model._name}.{name} in order")
        if field.type == "many2one" and field.saved and not field.per_company:
            target = self.join_many2one(alias, field)
            comodel = model.env[field.comodel_name]
            if rest:
                return self._order_terms(comodel, target, rest, descending, nulls, depth + 1)
            if depth >= 2:  # bound the recursion through comodel orders
                return [self._direction(target.c.id, descending, nulls)]
            terms: list[Any] = []
            for part in (comodel._order or "id").split(","):
                match = _ORDER_TERM.match(part)
                if not match:
                    continue
                sub_desc = (match["dir"] or "asc").lower() == "desc"
                terms.extend(
                    self._order_terms(
                        comodel, target, match["path"], sub_desc != descending, nulls, depth + 1
                    )
                )
            return terms
        if rest:
            raise ValueError(f"cannot order by {path!r}: {field} is not a stored Many2one")
        if name == "id":
            return [self._direction(alias.c.id, descending, nulls)]
        if field.keyed and field.type != "many2many":
            return [self._direction(_field_sql(model, field, alias), descending, nulls)]
        if not field.column:
            raise ValueError(f"cannot order by {field}: it is not stored in a column")
        return [self._direction(_value_column(model, field, alias.c[name]), descending, nulls)]

    @staticmethod
    def _direction(column: Any, descending: bool, nulls: str | None) -> Any:
        term = column.desc() if descending else column.asc()
        # Same NULL placement on every database: NULLs last ascending, first descending.
        nulls = (nulls or ("first" if descending else "last")).lower()
        return term.nulls_first() if nulls == "first" else term.nulls_last()


def _field_sql(model: BaseModel, field: Field[Any], alias: sa.FromClause) -> Any:
    """The SQL value of a stored or custom field of ``model`` in table or alias ``alias``."""
    if field.keyed:
        from modora.orm.custom_fields import COLUMN, sql_value

        return sql_value(field, alias.c[COLUMN])
    return _value_column(model, field, alias.c[field.name])


def _value_column(model: BaseModel, field: Field[Any], column: Any) -> Any:
    """The SQL value of a field: for translated fields, the text of the environment's
    language, else the source text; for ``per_company`` fields, the current company's value."""
    if field.per_company:
        from modora.orm.fields import company_key

        item = column[company_key(model.env)]
        if field.type in ("integer", "many2one"):
            return item.as_integer()
        if field.type in ("float", "monetary"):
            return item.as_float()
        if field.type == "boolean":
            return item.as_boolean()
        return item.as_string()
    if not field.translate:
        return column
    from modora.tools.i18n import SOURCE_LANG

    lang = model.env.lang or SOURCE_LANG
    source = column[SOURCE_LANG].as_string()
    if lang == SOURCE_LANG:
        return source
    return sa.func.coalesce(column[lang].as_string(), source)
