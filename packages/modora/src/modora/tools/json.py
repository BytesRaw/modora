# SPDX-License-Identifier: Apache-2.0
"""Fast JSON: orjson when it is installed, else the standard library.

orjson does not support free-threaded Python builds, so on those the stdlib ``json`` module
is used with the same behavior for the types Modora serializes (dates and times as ISO
strings, UUIDs as strings, compact separators, UTF-8 bytes out).
"""

from __future__ import annotations

import datetime as _dt
import json as _json
import math
import uuid as _uuid
from collections.abc import Callable
from typing import Any

try:
    import orjson as _orjson
except ImportError:  # pragma: no cover - only on builds without orjson (free-threaded)
    _orjson = None

__all__ = ["HAVE_ORJSON", "JSONDecodeError", "dumps", "loads"]

HAVE_ORJSON = _orjson is not None
JSONDecodeError = _json.JSONDecodeError  # orjson's decode error is a subclass of this one


def _default(value: Any) -> Any:
    if isinstance(value, _dt.datetime | _dt.date | _dt.time):
        return value.isoformat()
    if isinstance(value, _uuid.UUID):
        return str(value)
    raise TypeError(f"Type is not JSON serializable: {type(value).__name__}")


def _stringify_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            (k if isinstance(k, str) else _key(k)): _stringify_keys(v) for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [_stringify_keys(v) for v in value]
    return value


def _key(key: Any) -> str:
    if key is None or isinstance(key, bool | int | float):
        return _json.dumps(key)
    return _default(key)


def dumps(
    value: Any,
    *,
    indent: bool = False,
    non_str_keys: bool = False,
    default: Callable[[Any], Any] | None = None,
) -> bytes:
    """``value`` as UTF-8 JSON bytes; ``indent`` uses two spaces, ``non_str_keys`` allows
    dict keys that are not strings (numbers, dates, UUIDs …). ``default`` converts values of
    other types to serializable ones (it is only called for those values)."""
    if _orjson is not None:
        option = (_orjson.OPT_INDENT_2 if indent else 0) | (
            _orjson.OPT_NON_STR_KEYS if non_str_keys else 0
        )
        return _orjson.dumps(value, default=default, option=option)
    if non_str_keys:
        value = _stringify_keys(value)
    fallback: Callable[[Any], Any] = _default
    if default is not None:

        def chained(item: Any) -> Any:
            try:
                return _default(item)
            except TypeError:
                return default(item)

        fallback = chained

    options: dict[str, Any] = {
        "default": fallback,
        "ensure_ascii": False,
        "indent": 2 if indent else None,
        "separators": (",", ": ") if indent else (",", ":"),
        "allow_nan": False,
    }
    try:
        text = _json.dumps(value, **options)
    except ValueError as exc:  # NaN or infinity: written as null, like orjson does
        if "Out of range float" not in str(exc):
            raise
        text = _json.dumps(_finite(value), **options)
    return text.encode()


def _finite(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_finite(v) for v in value]
    return value


def loads(data: bytes | bytearray | memoryview | str | float) -> Any:
    """Parse JSON from bytes or text.

    Numbers pass through unchanged: SQLite gives ``JSON`` columns numeric affinity, so a
    stored JSON number reads back already converted.
    """
    if isinstance(data, int | float):
        return data
    if _orjson is not None:
        return _orjson.loads(data)
    if isinstance(data, memoryview):
        data = bytes(data)
    return _json.loads(data)
