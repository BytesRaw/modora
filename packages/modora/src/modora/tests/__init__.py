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
    "make_pdf",
    "make_png",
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


def make_pdf(*lines: str) -> bytes:
    """A small one-page PDF showing ``lines`` (plain ASCII), for tests that read documents."""

    def escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    shown = " ".join(f"({escape(line)}) Tj 0 -16 Td" for line in lines)
    content = f"BT /F1 12 Tf 72 720 Td {shown} ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    data = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        start,
    )
    return data


def make_png(
    width: int = 32, height: int = 32, rgb: tuple[int, int, int] = (40, 120, 200)
) -> bytes:
    """A valid PNG of one colour, for tests that set or show images."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    row = b"\x00" + bytes(rgb) * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )
