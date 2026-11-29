# SPDX-License-Identifier: Apache-2.0
"""Pure-Python implementations of the native speedups (``modora-speedups``).

Each function here has a Rust twin in ``packages/modora-speedups``; both pass the same tests
(``tests/tools/test_speedups.py``). Use them through :mod:`modora.tools.speedups`.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any

from modora.tools import json as fast_json

__all__ = ["encode_rows"]


def encode_rows(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> bytes:
    """Rows (values in ``columns`` order) as a JSON array of objects."""
    names = list(columns)
    objects = []
    for index, row in enumerate(rows):
        if len(row) != len(names):
            raise ValueError(f"row {index} has {len(row)} values for {len(names)} columns")
        objects.append(dict(zip(names, row, strict=True)))
    try:
        return fast_json.dumps(objects)
    except TypeError as exc:
        if "64-bit" not in str(exc):  # orjson stops at 64-bit integers; json does not
            raise
        return json.dumps(_plain(objects), ensure_ascii=False, separators=(",", ":")).encode()


def _plain(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if value is None or isinstance(value, str | int):
        return value
    raise TypeError(f"cannot encode {type(value).__name__} as JSON")
