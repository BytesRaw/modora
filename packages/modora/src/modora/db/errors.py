# SPDX-License-Identifier: Apache-2.0
"""Database errors, independent of the driver.

:func:`translate` turns a SQLAlchemy/driver exception into one of the classes below, so code
can catch :class:`UniqueViolation` the same way on PostgreSQL and SQLite.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import exc as sa_exc

__all__ = [
    "CheckViolation",
    "ConnectionLost",
    "DataError",
    "DatabaseError",
    "DeadlockDetected",
    "ForeignKeyViolation",
    "IntegrityError",
    "LockNotAvailable",
    "NotNullViolation",
    "OperationalError",
    "PoolFull",
    "ProgrammingError",
    "SerializationFailure",
    "UniqueViolation",
    "is_retryable",
    "translate",
]


class DatabaseError(Exception):
    """Base class. ``constraint`` is the violated constraint's name when the driver reports it."""

    def __init__(self, message: str, *, constraint: str | None = None, orig: Any = None) -> None:
        super().__init__(message)
        self.constraint = constraint
        self.orig = orig


class IntegrityError(DatabaseError):
    pass


class UniqueViolation(IntegrityError):
    pass


class ForeignKeyViolation(IntegrityError):
    pass


class NotNullViolation(IntegrityError):
    pass


class CheckViolation(IntegrityError):
    pass


class OperationalError(DatabaseError):
    pass


class ConnectionLost(OperationalError):
    """The connection to the database broke (e.g. the server restarted); the pool has replaced
    its connections. Whether the transaction committed is unknown unless nothing was sent yet."""


class Unreachable(ConnectionLost):
    """No connection to the database could be made: nothing was done."""


class PoolFull(OperationalError):
    """Every connection of the pool stayed in use for as long as one may wait."""


class SerializationFailure(OperationalError):
    """Concurrent update conflict; the transaction can be retried."""


class DeadlockDetected(SerializationFailure):
    pass


class LockNotAvailable(OperationalError):
    """A lock could not be taken (``NOWAIT``, SQLite busy)."""


class ProgrammingError(DatabaseError):
    pass


class DataError(DatabaseError):
    pass


_PG_CODES: dict[str, type[DatabaseError]] = {
    "23505": UniqueViolation,
    "23503": ForeignKeyViolation,
    "23001": ForeignKeyViolation,  # restrict_violation: ON DELETE RESTRICT (PostgreSQL >= 18)
    "23502": NotNullViolation,
    "23514": CheckViolation,
    "40001": SerializationFailure,
    "40P01": DeadlockDetected,
    "55P03": LockNotAvailable,
}
_PG_CLASSES: dict[str, type[DatabaseError]] = {
    "22": DataError,
    "23": IntegrityError,
    "40": SerializationFailure,
    "42": ProgrammingError,
}
_SQLITE_NAMES: dict[str, type[DatabaseError]] = {
    "SQLITE_CONSTRAINT_UNIQUE": UniqueViolation,
    "SQLITE_CONSTRAINT_PRIMARYKEY": UniqueViolation,
    "SQLITE_CONSTRAINT_FOREIGNKEY": ForeignKeyViolation,
    "SQLITE_CONSTRAINT_NOTNULL": NotNullViolation,
    "SQLITE_CONSTRAINT_CHECK": CheckViolation,
    "SQLITE_BUSY": LockNotAvailable,
    "SQLITE_LOCKED": LockNotAvailable,
    "SQLITE_ERROR": ProgrammingError,  # SQL error: syntax, unknown table or column
}
_SA_FALLBACK: tuple[tuple[type[Exception], type[DatabaseError]], ...] = (
    (sa_exc.IntegrityError, IntegrityError),
    (sa_exc.OperationalError, OperationalError),
    (sa_exc.ProgrammingError, ProgrammingError),
    (sa_exc.DataError, DataError),
)
_SQLITE_CHECK_NAME = re.compile(r"CHECK constraint failed: (\w+)")
GUARD = "refused by "
"""How the message of a guard begins (:mod:`modora.orm.guards`); its name follows."""


def translate(exc: sa_exc.DBAPIError) -> DatabaseError:
    """Map a SQLAlchemy ``DBAPIError`` to a Modora :class:`DatabaseError`."""
    orig = exc.orig
    message = str(orig).strip() if orig is not None else str(exc)
    cls: type[DatabaseError] | None = None
    constraint: str | None = None

    sqlstate = getattr(orig, "sqlstate", None)  # psycopg 3
    if sqlstate:
        cls = _PG_CODES.get(sqlstate) or _PG_CLASSES.get(sqlstate[:2])
        diag = getattr(orig, "diag", None)
        constraint = getattr(diag, "constraint_name", None)
    else:
        name = getattr(orig, "sqlite_errorname", None)  # stdlib sqlite3
        if name:
            cls = _SQLITE_NAMES.get(name)
            if cls is None and name.startswith(("SQLITE_BUSY_", "SQLITE_LOCKED_")):
                cls = LockNotAvailable  # e.g. SQLITE_BUSY_SNAPSHOT: others wrote since we read
            if cls is CheckViolation and (match := _SQLITE_CHECK_NAME.search(message)):
                constraint = match.group(1)
            elif "FOREIGN KEY constraint failed" in message:  # RESTRICT reports a trigger error
                cls = ForeignKeyViolation
            elif name == "SQLITE_CONSTRAINT_TRIGGER" and message.startswith(GUARD):
                cls, constraint = CheckViolation, message.removeprefix(GUARD)

    if exc.connection_invalidated:
        cls = ConnectionLost
    if cls is None:
        cls = next((mine for theirs, mine in _SA_FALLBACK if isinstance(exc, theirs)), None)
    return (cls or DatabaseError)(message, constraint=constraint, orig=orig)


def is_retryable(exc: BaseException) -> bool:
    """Whether a transaction that failed with ``exc`` may succeed if run again."""
    return isinstance(exc, SerializationFailure | LockNotAvailable)
