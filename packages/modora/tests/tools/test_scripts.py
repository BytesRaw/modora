# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from modora.tools import scripts


def _run(source: str, seconds: float = 5, **names: Any) -> dict[str, Any]:
    found: dict[str, Any] = {}
    scripts.run(scripts.compile_script(source), {**names, "found": found}, seconds)
    return found


@pytest.mark.parametrize(
    ("source", "problem"),
    [
        ("import os", "Line 1: import"),
        ("x = 1\nfrom os import path", "Line 2: import"),
        ("records._write({})", "Line 1: _write is private"),
        ("().__class__", "Line 1: __class__ is private"),
        ("__builtins__", "Line 1: __builtins__ is private"),
        ("env.cr.commit()", "Line 1: the database cursor"),
        ("class A: pass", "Line 1: classes"),
        ("x = 1\nif x:\nfor", "Line 3:"),
        ("open('/etc/passwd')", "Line 1: open is not defined"),
        ("record.write({})", "Line 1: record is not defined"),
        ("a\0b", ""),
    ],
)
def test_what_a_script_may_not_contain(source: str, problem: str) -> None:
    problems = scripts.check(source, {"env": 1, "records": 1})
    assert problems
    assert any(problem in found for found in problems), problems


def test_ordinary_code_passes_and_runs() -> None:
    source = """
def double(value, *more, **named):
    return value * 2

total = 0
for index, _name in enumerate(items):
    try:
        total += double(index)
    except (ValueError, KeyError) as exc:
        raise ValueError(str(exc))
squares = {n: n * n for n in range(3) if (m := n) >= 0}
match items:
    case [first, *rest]:
        found.update(first=first, rest=rest)
found.update(total=total, squares=squares, text=", ".join(x.upper() for x in items))
"""
    assert scripts.check(source, {"items": 1, "found": 1}) == []
    assert _run(source, items=["a", "b", "c"]) == {
        "first": "a", "rest": ["b", "c"], "total": 6, "squares": {0: 0, 1: 1, 2: 4},
        "text": "A, B, C",
    }  # fmt: skip


@pytest.mark.parametrize(
    "source",
    [
        "while True: pass",
        "while True:\n    try:\n        x = 1\n    except Exception:\n        pass",
        "while True:\n    try:\n        x = 1\n    except:\n        pass",
        "def f():\n    while True:\n        x = 1\nf()",
        "all(True for _ in forever)",
        "[1 for _ in forever]",
        "any(map(lambda _: False, forever))",
    ],
)
def test_an_endless_loop_is_stopped(source: str) -> None:
    def forever() -> Any:
        while True:
            yield 1

    started = time.monotonic()
    with pytest.raises(scripts.ScriptTimeout):
        _run(source, 0.2, forever=forever())
    assert time.monotonic() - started < 3


def test_the_limit_is_of_the_thread_and_ends_with_the_script() -> None:
    code = scripts.compile_script("for _ in range(1000): found.append(1)")
    stopped: list[bool] = []

    def endless() -> None:
        with pytest.raises(scripts.ScriptTimeout):
            _run("while True: pass", 0.5)
        stopped.append(True)

    slow = threading.Thread(target=endless)
    slow.start()
    found: list[int] = []
    for _ in range(20):
        scripts.run(code, {"found": found}, 5)
    assert len(found) == 20_000
    slow.join()
    assert stopped
    scripts.run(code, {"found": found}, 5)  # the same code again, after the other stopped


def test_a_script_started_by_another_stops_with_it() -> None:
    inner = scripts.compile_script("while True: pass")
    started = time.monotonic()
    with pytest.raises(scripts.ScriptTimeout):
        _run("inner()", 0.2, inner=lambda: scripts.run(inner, {}, 60))
    assert time.monotonic() - started < 3


def test_the_line_of_an_error() -> None:
    with pytest.raises(ZeroDivisionError) as caught:
        _run("def f():\n    return 1 / 0\n\nf()")
    assert scripts.error_line(caught.value.__traceback__) == 2
