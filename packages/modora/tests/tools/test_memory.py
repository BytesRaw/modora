# SPDX-License-Identifier: Apache-2.0
"""Memory is given back after heavy work, once for a run of it."""

import sys
import threading
import time

import pytest

from modora.tools.memory import FreeMemory


def test_only_heavy_work_plans_a_trim():
    trimmed = threading.Event()
    calls = []

    def trim(pad: int) -> int:
        calls.append(pad)
        trimmed.set()
        return 1

    memory = FreeMemory(delay=0.05, trim=trim)
    memory.after(size=1000, seconds=0.01)
    assert memory._timer is None
    for _ in range(20):  # one trim for all of them
        memory.after(size=FreeMemory.SIZE)
    assert trimmed.wait(5)
    time.sleep(0.1)
    assert calls == [0]
    trimmed.clear()
    memory.after(seconds=2.0)  # and again after the next heavy work
    assert trimmed.wait(5)
    memory.after(seconds=2.0)
    memory.close()
    time.sleep(0.1)
    assert calls == [0, 0]


@pytest.mark.skipif(sys.platform != "linux", reason="malloc_trim is of glibc")
def test_the_c_library_is_asked():
    memory = FreeMemory(delay=0.01)
    if memory._trim is None:
        pytest.skip("not glibc")
    assert memory._trim(0) in (0, 1)
