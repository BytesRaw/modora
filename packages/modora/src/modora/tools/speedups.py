# SPDX-License-Identifier: Apache-2.0
"""Native speedups and their pure-Python twins (ARCHITECTURE §12, PLAN P9.3, P9.4)::

    from modora.tools.speedups import encode_rows

A function uses the native implementation of ``modora-speedups`` only when it is installed
*and* measured faster than the Python one (``NATIVE_FASTER``); ``IMPLEMENTATIONS`` says which
one each function uses. ``MODORA_NO_SPEEDUPS=1`` forces Python everywhere, and
``MODORA_SPEEDUPS=all`` forces the native ones where they exist (for comparing).

Measured (docs/benchmarks.md): ``encode_rows`` of 10,000 rows of 6 columns takes 15.8 ms in
Python (dicts + orjson, itself SIMD Rust) and 22.3 ms native, so it stays in Python.
"""

from __future__ import annotations

import os
from typing import Any

from modora.tools import _py_speedups

NATIVE_FASTER: frozenset[str] = frozenset()
"""Functions whose native implementation measured faster (none yet)."""

_native: Any = None
if not os.environ.get("MODORA_NO_SPEEDUPS"):
    try:
        import modora_speedups as _native  # type: ignore[import-not-found,no-redef]
    except ImportError:
        _native = None

_force = os.environ.get("MODORA_SPEEDUPS") == "all"


def _pick(name: str) -> tuple[Any, str]:
    native = getattr(_native, name, None) if _native is not None else None
    if native is not None and (_force or name in NATIVE_FASTER):
        return native, "rust"
    return getattr(_py_speedups, name), "python"


encode_rows, _encode_rows_impl = _pick("encode_rows")

IMPLEMENTATIONS: dict[str, str] = {"encode_rows": _encode_rows_impl}
NATIVE_AVAILABLE = _native is not None

__all__ = ["IMPLEMENTATIONS", "NATIVE_AVAILABLE", "NATIVE_FASTER", "encode_rows"]
