# SPDX-License-Identifier: Apache-2.0
"""JSON responses through :mod:`modora.tools.json` (orjson when available).

Values that JSON has no type for are converted on the way: recordsets become their ids,
``bytes`` become base64 text, sets become lists. :class:`RawJSON` passes bytes that already
are JSON (built by the database) through untouched.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from starlette.responses import Response

from modora.tools import json as fast_json

__all__ = ["RawJSON", "dumps", "json_default", "json_response"]

JSON_TYPE = "application/json"


class RawJSON:
    """JSON text returned as is (``bytes``)."""

    __slots__ = ("data",)

    def __init__(self, data: bytes) -> None:
        self.data = data


def json_default(value: Any) -> Any:
    """Convert a value JSON cannot represent (called by the encoder for those only)."""
    if hasattr(value, "_ids") and hasattr(value, "_name"):  # a recordset
        return [i for i in value._ids if type(i) is int]
    if isinstance(value, bytes | bytearray | memoryview):
        return base64.b64encode(bytes(value)).decode()
    if isinstance(value, set | frozenset):
        return list(value)
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(f"Type is not JSON serializable: {type(value).__name__}")


def dumps(value: Any) -> bytes:
    """``value`` as JSON bytes, with :func:`json_default` conversions."""
    if isinstance(value, RawJSON):
        return value.data
    return fast_json.dumps(value, non_str_keys=True, default=json_default)


def json_response(
    data: Any, status: int = 200, headers: Mapping[str, str] | None = None
) -> Response:
    return Response(dumps(data), status_code=status, headers=headers, media_type=JSON_TYPE)
