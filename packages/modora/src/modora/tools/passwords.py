# SPDX-License-Identifier: Apache-2.0
"""Password hashing with Argon2id (``argon2-cffi``, RFC 9106 parameters).

:func:`verify` takes the same time whether or not a user exists (pass ``None`` as the hash),
and reports when a stored hash uses outdated parameters so it can be replaced.
"""

from __future__ import annotations

import functools

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

__all__ = ["hash_password", "verify"]

_HASHER = PasswordHasher()  # parameters only: safe to share between threads


def hash_password(password: str) -> str:
    """A salted Argon2id hash of ``password`` (``$argon2id$v=19$…``)."""
    if not isinstance(password, str) or not password:
        raise ValueError("a password must be a non-empty string")
    return _HASHER.hash(password)


@functools.cache
def _dummy_hash() -> str:
    return _HASHER.hash("not a password")


def verify(hashed: str | None, password: str) -> tuple[bool, str | None]:
    """``(valid, new_hash)``: whether ``password`` matches ``hashed``, and a fresh hash to
    store when the old one uses outdated parameters (else ``None``).

    With ``hashed=None`` (unknown user, no password set) the check still runs against a dummy
    hash, so response times do not reveal which logins exist.
    """
    if not isinstance(password, str) or not password:
        return False, None
    try:
        _HASHER.verify(hashed or _dummy_hash(), password)
    except (VerificationError, InvalidHashError):
        return False, None
    if not hashed:
        return False, None
    if _HASHER.check_needs_rehash(hashed):
        return True, _HASHER.hash(password)
    return True, None
