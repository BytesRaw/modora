# SPDX-License-Identifier: Apache-2.0
"""Commands for writing One2many and Many2many fields.

A command is a tuple ``(operation, id, values)`` with a string operation, so it is readable in
Python and survives a JSON round trip as ``["create", 0, {...}]``::

    order.write({"line_ids": [
        Command.create({"product": "Pen"}),
        Command.update(7, {"quantity": 2}),
        Command.delete(8),
    ]})
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

__all__ = ["Command", "CommandTuple", "normalize_commands"]

CommandTuple = tuple[str, Any, Any]

OPERATIONS = frozenset({"create", "update", "delete", "unlink", "link", "clear", "set"})


class Command:
    """Factories for x2many write commands."""

    @staticmethod
    def create(values: Mapping[str, Any]) -> CommandTuple:
        """Create a new related record from ``values`` and link it."""
        return ("create", 0, dict(values))

    @staticmethod
    def update(record_id: int, values: Mapping[str, Any]) -> CommandTuple:
        """Write ``values`` on the related record ``record_id``."""
        return ("update", record_id, dict(values))

    @staticmethod
    def delete(record_id: int) -> CommandTuple:
        """Remove the link and delete the related record."""
        return ("delete", record_id, None)

    @staticmethod
    def unlink(record_id: int) -> CommandTuple:
        """Remove the link only (One2many: clear the inverse field, or delete if it is required)."""
        return ("unlink", record_id, None)

    @staticmethod
    def link(record_id: int) -> CommandTuple:
        """Add a link to an existing record."""
        return ("link", record_id, None)

    @staticmethod
    def clear() -> CommandTuple:
        """Remove all links (like ``unlink`` on every related record)."""
        return ("clear", 0, None)

    @staticmethod
    def set(record_ids: Iterable[int]) -> CommandTuple:
        """Replace all links by ``record_ids``."""
        return ("set", 0, list(record_ids))


def normalize_commands(value: Any) -> list[CommandTuple]:
    """Turn a written x2many value into a list of command tuples.

    Accepts commands (tuples or JSON lists), a list of ids, a recordset, or ``None``/``False``
    (which clears the field).
    """
    if value is None or value is False:
        return [Command.clear()]
    if hasattr(value, "_ids") and hasattr(value, "env"):  # a recordset
        return [Command.set(value.ids)]
    if not isinstance(value, list | tuple):
        raise ValueError(f"invalid x2many value: {value!r}")
    if all(isinstance(item, int) and not isinstance(item, bool) for item in value):
        return [Command.set(value)]
    commands: list[CommandTuple] = []
    for item in value:
        if not isinstance(item, list | tuple) or not item or item[0] not in OPERATIONS:
            raise ValueError(f"invalid x2many command: {item!r}")
        op = item[0]
        record_id = item[1] if len(item) > 1 else 0
        payload = item[2] if len(item) > 2 else None
        commands.append((op, record_id, payload))
    return commands
