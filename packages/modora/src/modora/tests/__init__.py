# SPDX-License-Identifier: Apache-2.0
"""Test helpers for Modora and addon test suites.

:func:`assert_query_count` is the ORM's performance contract: a block that must run a fixed
number of SQL statements fails as soon as a change introduces N+1 queries.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from modora.db import Cursor

if TYPE_CHECKING:
    from modora.orm import Environment, Registry

__all__ = ["QueryCountError", "assert_query_count", "rollback_env"]


class QueryCountError(AssertionError):
    """A block ran more (or fewer) queries than its contract allows."""


@contextmanager
def assert_query_count(target: Any, expected: int, *, exact: bool = True) -> Iterator[None]:
    """Assert the block sends ``expected`` SQL statements on ``target`` (an env or a cursor).

    Statements are counted as the driver executes them: a batched insert of many rows counts
    one statement per page of rows (1000 by default).

    With ``exact=False`` the block may run fewer. Pending ORM writes are flushed before the
    block starts, so they are not counted against it.
    """
    cr: Cursor = target.cr if hasattr(target, "cr") else target
    if hasattr(target, "flush_all"):
        target.flush_all()
    before = cr.query_count
    yield
    ran = cr.query_count - before
    if ran > expected or (exact and ran != expected):
        raise QueryCountError(f"expected {expected} queries, ran {ran}")


@contextmanager
def rollback_env(
    registry: Registry, uid: int = 1, context: Mapping[str, Any] | None = None, su: bool = True
) -> Iterator[Environment]:
    """An environment in a transaction that is rolled back at the end of the block."""
    from modora.orm import Environment

    cr = registry.cursor()
    try:
        yield Environment(cr, uid, context, su)
    finally:
        cr.close()
