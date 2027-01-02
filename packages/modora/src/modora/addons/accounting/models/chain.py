# SPDX-License-Identifier: Apache-2.0
"""The chain of hashes over the posted entries of a journal (ARCHITECTURE §5.14).

The hash of an entry covers what was booked and the hash of the entry before it, so a change, a
gap or an exchange anywhere shows from there on. :func:`digest` is the recipe. It works on rows
as the database has them, and is the same when an entry is posted and when it is checked.

**Never change a recipe**: the hashes of entries that are posted already would not fit. A column
added to what is sealed is left out while it is empty, so older entries keep their hash; for
anything else write a second recipe beside this one, and choose by what the hash begins with.
"""

from __future__ import annotations

import json  # not modora.tools.json: the text has to be the same with every library
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Any

import sqlalchemy as sa

from modora.db.functions import in_ids
from modora.tools.amounts import exact

RECIPE = "1:"
ENTRY = (
    "number", "position", "fiscal_year", "number_in_year", "date", "journal_id", "company_id",
    "contact_id", "reference", "memo", "reverses_id", "posted_by", "posted_on",
)  # fmt: skip
"""What is sealed of an entry, besides its state."""
LINE = ("account_id", "contact_id", "text", "debit", "credit", "foreign_currency_id",
        "foreign_amount")  # fmt: skip
"""What is sealed of a line."""
COPIES = ("date", "state", "journal_id", "company_id")
"""What a line repeats of its entry."""


def _plain(value: Any) -> Any:
    if isinstance(value, float | Decimal):
        number = exact(value)
        return format(number.normalize(), "f") if number else None
    if isinstance(value, date | datetime):
        return value.isoformat()
    return value or None


def _filled(row: Mapping[str, Any], names: Iterable[str]) -> dict[str, Any]:
    return {name: value for name in names if (value := _plain(row.get(name))) is not None}


def digest(before: str | None, entry: Mapping[str, Any], lines: Iterable[Mapping[str, Any]]) -> str:
    """The hash of ``entry`` with its ``lines``, after an entry with the hash ``before``."""
    content = {
        "before": before or "",
        "entry": {"id": entry["id"], **_filled(entry, ENTRY)},
        "lines": [
            {"id": line["id"], **_filled(line, LINE)}
            for line in sorted(lines, key=lambda x: x["id"])
        ],
    }
    text = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return RECIPE + sha256(text.encode()).hexdigest()


def lines_of(env: Any, entry_ids: list[int]) -> dict[int, list[Any]]:
    """``{entry id: its lines}`` as the database has them, in one query."""
    table = env["accounting.entry.line"]._sa_table
    columns = [table.c[name] for name in dict.fromkeys(("id", "entry_id", *LINE, *COPIES))]
    found: dict[int, list[Any]] = defaultdict(list)
    for row in env.cr.execute(
        sa.select(*columns).where(in_ids(table.c.entry_id, entry_ids))
    ).mappings():
        found[row["entry_id"]].append(row)
    return found
