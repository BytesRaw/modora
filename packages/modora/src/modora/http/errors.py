# SPDX-License-Identifier: Apache-2.0
"""HTTP errors, and the status code of every error a handler can raise.

Controllers raise :class:`HTTPError` subclasses (``raise NotFound()``) or ORM errors; the
server turns both into responses with :func:`describe`: ``AccessError`` → 403,
``MissingError`` → 404, ``ConflictError`` → 409, ``ValidationError`` → 422, other ``UserError`` → 400, database
integrity errors → 409, a database or file store that does not answer → 503, anything else → 500 (logged, details hidden).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from modora.db import errors as db_errors
from modora.exceptions import (
    AccessError,
    ConfirmIdentity,
    ConflictError,
    MissingError,
    UserError,
    ValidationError,
)
from modora.tools.filestore import StoreError

__all__ = [
    "BadRequest",
    "Conflict",
    "ErrorInfo",
    "Forbidden",
    "HTTPError",
    "LengthRequired",
    "MethodNotAllowed",
    "NotFound",
    "PayloadTooLarge",
    "PreconditionFailed",
    "ServiceUnavailable",
    "Unauthorized",
    "UnsupportedMediaType",
    "describe",
]


class HTTPError(Exception):
    """An error with an HTTP status; ``message`` is shown to the client."""

    status = 500
    default_message = "Internal server error"

    def __init__(
        self, message: str | None = None, *, headers: Mapping[str, str] | None = None
    ) -> None:
        self.message = message or self.default_message
        self.headers = dict(headers or {})
        super().__init__(self.message)


class BadRequest(HTTPError):
    status = 400
    default_message = "Bad request"


class Unauthorized(HTTPError):
    status = 401
    default_message = "Authentication required"


class Forbidden(HTTPError):
    status = 403
    default_message = "Forbidden"


class NotFound(HTTPError):
    status = 404
    default_message = "Not found"


class MethodNotAllowed(HTTPError):
    status = 405
    default_message = "Method not allowed"

    def __init__(self, allowed: Iterable[str], message: str | None = None) -> None:
        super().__init__(message, headers={"Allow": ", ".join(sorted(allowed))})


class Conflict(HTTPError):
    status = 409
    default_message = "The operation conflicts with existing data"


class LengthRequired(HTTPError):
    status = 411
    default_message = "The request needs a Content-Length header"


class PreconditionFailed(HTTPError):
    """The record is not the one the client's ``If-Match`` names: it changed since."""

    status = 412
    default_message = "The record was changed since you read it"


class PayloadTooLarge(HTTPError):
    status = 413
    default_message = "Request body too large"


class UnsupportedMediaType(HTTPError):
    status = 415
    default_message = "Unsupported content type"


class TooManyRequests(HTTPError):
    status = 429
    default_message = "Too many requests"


class ServiceUnavailable(HTTPError):
    status = 503
    default_message = "Service unavailable"


@dataclass(frozen=True, slots=True)
class ErrorInfo:
    """What a client is told about an error."""

    status: int
    type: str
    message: str
    headers: Mapping[str, str]
    expected: bool
    """False for unexpected errors (500), which are logged with their traceback."""
    data: Any = None
    """More for the client than the message (:class:`~modora.exceptions.ConflictError`)."""


def describe(exc: BaseException) -> ErrorInfo:
    """Status, type name and client message for ``exc``."""
    name = type(exc).__name__
    if isinstance(exc, HTTPError):
        expected = exc.status < 500 or exc.status == ServiceUnavailable.status
        return ErrorInfo(exc.status, name, exc.message, exc.headers, expected)
    if isinstance(exc, ConfirmIdentity):
        return ErrorInfo(403, "ConfirmIdentity", exc.message, {}, True)
    if isinstance(exc, AccessError):
        return ErrorInfo(403, "AccessError", exc.message, {}, True)
    if isinstance(exc, MissingError):
        return ErrorInfo(404, "MissingError", exc.message, {}, True)
    if isinstance(exc, ValidationError):
        return ErrorInfo(422, "ValidationError", exc.message, {}, True)
    if isinstance(exc, ConflictError):
        return ErrorInfo(409, "ConflictError", exc.message, {}, True, exc.data)
    if isinstance(exc, UserError):
        return ErrorInfo(400, name, exc.message, {}, True)
    if isinstance(exc, db_errors.PoolFull):
        message = "The server is busy. Try again in a moment."
        return ErrorInfo(503, "ServiceUnavailable", message, {"Retry-After": "2"}, True)
    if isinstance(exc, db_errors.Unreachable):
        message = "The database cannot be reached right now. Try again in a moment."
        return ErrorInfo(503, "ServiceUnavailable", message, {"Retry-After": "5"}, False)
    if isinstance(exc, db_errors.ConnectionLost):  # when it broke says whether it was saved
        message = "The connection to the database broke. See what was saved, then try again."
        return ErrorInfo(503, "ServiceUnavailable", message, {}, False)
    if isinstance(exc, StoreError):  # logged: somebody has to look at it
        message = "Files cannot be read or stored right now. Try again in a moment."
        return ErrorInfo(503, "ServiceUnavailable", message, {"Retry-After": "10"}, False)
    if db_errors.is_retryable(exc):  # tried again already, or partly committed (cr.outside)
        message = "Others are changing the same data right now. Try again in a moment."
        return ErrorInfo(409, "Conflict", message, {}, True)
    if isinstance(exc, db_errors.IntegrityError):
        message = Conflict.default_message
        if exc.constraint:
            message = f"{message} ({exc.constraint})"
        return ErrorInfo(409, name, message, {}, True)
    return ErrorInfo(500, "ServerError", HTTPError.default_message, {}, False)
