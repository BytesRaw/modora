# SPDX-License-Identifier: Apache-2.0
"""Type stub of the compiled module (src/lib.rs)."""

from collections.abc import Iterable, Sequence
from typing import Any

__version__: str

def encode_rows(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> bytes: ...
