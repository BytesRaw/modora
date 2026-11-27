# SPDX-License-Identifier: Apache-2.0
"""The ``sql()`` helper: raw SQL text with named bind parameters."""

from __future__ import annotations

from typing import Any

from sqlalchemy import TextClause, bindparam, text

__all__ = ["sql"]


def sql(query: str, /, **params: Any) -> TextClause:
    """Build a SQL statement with ``:name`` placeholders bound to ``params``.

    Values are always sent as bind parameters, never pasted into the SQL. A list or tuple value
    expands to a parenthesised list, so ``WHERE id IN :ids`` works with ``ids=[1, 2, 3]`` on
    every database::

        cr.execute(sql("SELECT id FROM shop_order WHERE state = :s AND id IN :ids",
                       s="draft", ids=[1, 2, 3]))
    """
    clause = text(query)
    if not params:
        return clause
    binds = [
        bindparam(name, list(value), expanding=True)
        if isinstance(value, list | tuple)
        else bindparam(name, value)
        for name, value in params.items()
    ]
    return clause.bindparams(*binds)
