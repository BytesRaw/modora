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

__all__ = [
    "QueryCountError",
    "TransactionCase",
    "assert_query_count",
    "rollback_env",
    "run_jobs",
    "tagged",
]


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


def run_jobs(env: Environment, *, limit: int = 100, now: Any = None, crons: bool = False) -> int:
    """Run the due ``sys.job`` jobs that ``env``'s transaction sees (its own, uncommitted ones
    too), each in a savepoint, as a worker would; returns how many ran (done or failed).

    ``now`` (a datetime) runs jobs due by then, e.g. retries scheduled later; ``crons=True``
    first queues the due ``sys.cron`` actions.
    """
    from modora.jobs import perform, record_failure
    from modora.orm import SUPERUSER_ID, Environment
    from modora.orm.fields import Datetime

    cr = env.cr
    root = Environment(cr, SUPERUSER_ID, {}, su=True)
    if crons:
        root["sys.cron"]._schedule_due(now)
    ran = 0
    while ran < limit:
        root.flush_all()
        job = root["sys.job"].search(
            [("state", "=", "pending"), ("eta", "<=", now or Datetime.now())],
            order="priority, eta, id",
            limit=1,
        )
        if not job:
            break
        try:
            with cr.savepoint():
                perform(cr, job.id)
        except Exception as exc:
            record_failure(cr, job.id, exc)
        ran += 1
    env.invalidate_all()
    return ran


from modora.tests.case import TransactionCase, tagged  # noqa: E402  (uses the helpers above)
