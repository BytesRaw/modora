# SPDX-License-Identifier: Apache-2.0
"""Giving memory back after heavy work.

An import of thousands of rows frees nearly all it took, but the C library keeps the freed
memory for later: a process stays as large as its largest request. :class:`FreeMemory` asks it
to return that memory to the system (``malloc_trim`` of glibc) once the heavy work is over.
Elsewhere (musl, macOS, Windows) it does nothing.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable

__all__ = ["FreeMemory"]


def _malloc_trim() -> Callable[[int], int] | None:
    if sys.platform != "linux":
        return None
    try:
        trim = ctypes.CDLL(None).malloc_trim
    except (OSError, AttributeError):  # another C library
        return None
    trim.argtypes, trim.restype = [ctypes.c_size_t], ctypes.c_int
    return trim


class FreeMemory:
    """Returns freed memory ``delay`` seconds after heavy work, so a run of heavy requests
    (an import in parts) is followed by a trim every ``delay`` seconds at most."""

    #: What counts as heavy: bytes that came in and went out, or seconds.
    SIZE = 256 * 1024
    SECONDS = 1.0

    def __init__(self, delay: float = 5.0, trim: Callable[[int], int] | None = None) -> None:
        self.delay = delay
        self._trim = trim or _malloc_trim()
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def after(self, *, size: int = 0, seconds: float = 0.0) -> None:
        """Some work is done: plan a trim when it was heavy."""
        if self._trim is None or (size < self.SIZE and seconds < self.SECONDS):
            return
        with self._lock:
            if self._timer is None:
                self._timer = threading.Timer(self.delay, self._run)
                self._timer.daemon = True
                self._timer.start()

    def _run(self) -> None:
        with self._lock:
            self._timer = None
        if self._trim is not None:
            self._trim(0)  # a few milliseconds, without the interpreter lock

    def close(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
