# SPDX-License-Identifier: Apache-2.0
"""Fast JSON: orjson when it is installed, else the standard library.

orjson does not support free-threaded Python builds, so on those the stdlib ``json`` module
is used with the same behavior for the types Modora serializes (dates and times as ISO
strings, UUIDs as strings, compact separators, UTF-8 bytes out).
"""

from __future__ import annotations

import datetime as _dt
import json as _json
import uuid as _uuid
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


def dumps(value: Any, *, indent: bool = False, non_str_keys: bool = False) -> bytes:
    """``value`` as UTF-8 JSON bytes; ``indent`` uses two spaces, ``non_str_keys`` allows
    dict keys that are not strings (numbers, dates, UUIDs …)."""
    if _orjson is not None:
        option = (_orjson.OPT_INDENT_2 if indent else 0) | (
            _orjson.OPT_NON_STR_KEYS if non_str_keys else 0
        )
        return _orjson.dumps(value, option=option)
    if non_str_keys:
        value = _stringify_keys(value)
    text = _json.dumps(
        value,
        default=_default,
        ensure_ascii=False,
        indent=2 if indent else None,
        separators=(",", ": ") if indent else (",", ":"),
    )
    return text.encode()


def loads(data: bytes | bytearray | memoryview | str) -> Any:
    """Parse JSON from bytes or text."""
    if _orjson is not None:
        return _orjson.loads(data)
    if isinstance(data, memoryview):
        data = bytes(data)
    return _json.loads(data)
