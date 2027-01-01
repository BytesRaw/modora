# SPDX-License-Identifier: Apache-2.0
"""Changes the database itself refuses, whoever asks for them (P31).

A model declares them beside its constraints::

    _final = models.Guard("update delete", "OLD.state = 'posted'", "A posted entry is final.")

A guard is a trigger on PostgreSQL and on SQLite. It refuses a row for which its condition
holds, so it also stops SQL that goes around the ORM: scripts, merges of records, somebody with
a database client. :class:`~modora.orm.models.Guard` has the rules for conditions.

:func:`sync_guards` makes the triggers match the declarations. What changes tables or fills
columns first calls :func:`lift_guards`, and the schema sync puts them back at its end.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from modora.db import Cursor
from modora.db.errors import GUARD

__all__ = ["INFO", "OPERATIONS", "Spec", "expand", "lift_guards", "sync_guards"]

INFO = "guards"
"""Key of ``Table.info`` holding the guards of a table."""
OPERATIONS = ("insert", "update", "delete")
_MARK = "modora guard"
_CHANGED = re.compile(r"\{changed:([^}]*)\}")


@dataclass(frozen=True)
class Spec:
    """A guard of one table: the name of its trigger, when it looks, and what it refuses."""

    name: str
    operations: tuple[str, ...]
    condition: str


def expand(condition: str) -> tuple[str, list[str]]:
    """``condition`` with its ``{changed:a,b}`` written out, and the columns these name."""
    columns: list[str] = []

    def compare(match: re.Match[str]) -> str:
        names = [name.strip() for name in match[1].split(",") if name.strip()]
        columns.extend(names)
        return "(" + " OR ".join(f"OLD.{n} IS DISTINCT FROM NEW.{n}" for n in names) + ")"

    return _CHANGED.sub(compare, condition), columns


def _quote(cr: Cursor, name: str) -> str:
    return cr.connection.dialect.identifier_preparer.quote(name)


def _run(cr: Cursor, statement: str) -> None:
    """DDL made of identifiers and of conditions written by developers; no values are in it."""
    cr.execute(sa.text(statement.replace(":", r"\:")))


# ---------------------------------------------------------------- what there should be
def _sqlite(cr: Cursor, table: str, guard: Spec) -> dict[str, str]:
    """``{trigger: statement}``: one trigger for each operation."""
    return {
        f"{guard.name}_{operation}": (
            f"CREATE TRIGGER {_quote(cr, f'{guard.name}_{operation}')} BEFORE {operation.upper()}"
            f" ON {_quote(cr, table)} FOR EACH ROW WHEN ({guard.condition})"
            f" BEGIN SELECT RAISE(ABORT, '{GUARD}{guard.name}'); END"
        )
        for operation in guard.operations
    }


def _body(table: str, guard: Spec) -> str:
    """The function of a guard on PostgreSQL. It names what it is for, so comparing it is
    comparing the guard."""
    return (
        f"\n-- {_MARK}: {' '.join(guard.operations)} on {table}\n"
        "BEGIN\n"
        f"IF TG_OP = 'TRUNCATE' THEN\n{_refuse(guard)}"
        "END IF;\n"
        f"IF ({guard.condition}) THEN\n{_refuse(guard)}"
        "END IF;\n"
        "IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;\n"
        "RETURN NEW;\n"
        "END\n"
    )


def _refuse(guard: Spec) -> str:
    return (
        f"RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = '{guard.name}',"
        f" MESSAGE = '{GUARD}{guard.name}';\n"
    )


def _postgresql_triggers(guard: Spec) -> set[str]:
    names = {guard.name}
    if "delete" in guard.operations:  # TRUNCATE deletes without looking at rows
        names.add(f"{guard.name[-54:]}_truncate")
    return names


# ---------------------------------------------------------------- what there is
def _present(cr: Cursor) -> dict[str, tuple[str, set[str]]]:
    """What the database has: on SQLite ``{trigger: (its statement, {})}``, on PostgreSQL
    ``{function: (its body, {its triggers})}``."""
    found: dict[str, tuple[str, set[str]]] = {}
    if cr.dialect == "sqlite":
        query = (
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND instr(sql, :mark) > 0"
        )
        rows: Any = cr.execute(sa.text(query), {"mark": f"'{GUARD}"}).all()
        for name, statement in rows:
            found[name] = (statement, set())
        return found
    query = (
        "SELECT p.proname, p.prosrc, t.tgname FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace"
        " LEFT JOIN pg_trigger t ON t.tgfoid = p.oid"
        " WHERE n.nspname = current_schema() AND strpos(p.prosrc, :mark) > 0"
    )
    functions: Any = cr.execute(sa.text(query), {"mark": f"-- {_MARK}:"}).all()
    for name, body, trigger in functions:
        triggers = found.setdefault(name, (body, set()))[1]
        if trigger:
            triggers.add(trigger)
    return found


def _drop(cr: Cursor, name: str) -> None:
    if cr.dialect == "sqlite":
        _run(cr, f"DROP TRIGGER IF EXISTS {_quote(cr, name)}")
    else:  # its triggers go with the function
        _run(cr, f"DROP FUNCTION IF EXISTS {_quote(cr, name)}() CASCADE")


def sync_guards(cr: Cursor, tables: Iterable[sa.Table]) -> None:
    """Make, change and drop guards so that the database has those of ``tables``: all tables of
    the registry, since those of tables that are gone are dropped."""
    there = _present(cr)
    declared: list[tuple[str, Spec]] = [
        (table.name, guard) for table in tables for guard in table.info.get(INFO, ())
    ]
    wanted: dict[str, Any] = {}
    if cr.dialect == "sqlite":
        for table, guard in declared:
            wanted |= {name: (sql, set[str]()) for name, sql in _sqlite(cr, table, guard).items()}
    else:
        for table, guard in declared:
            wanted[guard.name] = (_body(table, guard), _postgresql_triggers(guard))
    for name in there:
        if there[name] != wanted.get(name):
            _drop(cr, name)
    if cr.dialect == "sqlite":
        for name, (statement, _none) in wanted.items():
            if there.get(name) != wanted[name]:
                _run(cr, statement)
        return
    for table, guard in declared:
        if there.get(guard.name) == wanted[guard.name]:
            continue
        function, on = _quote(cr, guard.name), _quote(cr, table)
        _run(
            cr,
            f"CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql"
            f" AS $guard${_body(table, guard)}$guard$",
        )
        events = " OR ".join(operation.upper() for operation in guard.operations)
        _run(
            cr,
            f"CREATE TRIGGER {function} BEFORE {events} ON {on}"
            f" FOR EACH ROW EXECUTE FUNCTION {function}()",
        )
        for name in _postgresql_triggers(guard) - {guard.name}:
            _run(
                cr,
                f"CREATE TRIGGER {_quote(cr, name)} BEFORE TRUNCATE ON {on}"
                f" FOR EACH STATEMENT EXECUTE FUNCTION {function}()",
            )


def lift_guards(cr: Cursor) -> None:
    """Take all guards away until the next :func:`sync_guards`: for what changes tables or fills
    new columns of rows that are final."""
    for name in _present(cr):
        _drop(cr, name)
