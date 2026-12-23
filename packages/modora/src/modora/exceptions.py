# SPDX-License-Identifier: Apache-2.0
"""Exceptions raised by business code and the ORM.

:class:`UserError` and its subclasses carry messages meant for end users; the server turns
them into readable error dialogs instead of internal-error responses.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "AccessError",
    "ConfirmIdentity",
    "ConflictError",
    "MissingError",
    "UserError",
    "ValidationError",
]


class UserError(Exception):
    """A business rule was violated; the message is shown to the user."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ValidationError(UserError):
    """Field values are invalid (constraints, required fields, wrong selection value)."""


class AccessError(UserError):
    """The current user may not perform the operation."""


class ConfirmIdentity(AccessError):
    """The user may do this, but only after signing in again (their session was opened or
    confirmed too long ago). The web client asks for it and repeats the call."""


class ConflictError(UserError):
    """Somebody else changed the record meanwhile. ``data`` goes to the client with the message
    (the values the record has now)."""

    def __init__(self, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.data = data


class MissingError(UserError):
    """The records do not exist (any more)."""
