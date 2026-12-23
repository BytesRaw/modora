# SPDX-License-Identifier: Apache-2.0
"""Check and run the Python that administrators write in the client (``sys.script``).

* :func:`check` finds what a script may not contain: imports, classes, names and attributes
  that start with an underscore (private methods and Python's internals) and the database
  cursor. It catches mistakes when a script is saved. **It is no sandbox**: whoever may write
  scripts can do what the server can, which is why the server's configuration must allow them.
* :func:`run` runs a compiled script and stops it after a number of seconds. The time is
  checked by :mod:`sys.monitoring` on the script's own code only (each line, jump and call), so
  the rest of the server runs at full speed. One long call into the server (a slow query) is
  not interrupted here; the caller limits queries through the database.
"""

from __future__ import annotations

import ast
import builtins
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from types import CodeType, TracebackType
from typing import Any

__all__ = ["BUILTINS", "ScriptTimeout", "check", "compile_script", "error_line", "run"]

FILENAME = "<script>"

BUILTINS: dict[str, Any] = {
    name: getattr(builtins, name)
    for name in (
        "abs", "all", "any", "bool", "bytes", "chr", "dict", "divmod", "enumerate", "filter",
        "float", "frozenset", "hash", "int", "isinstance", "len", "list", "map", "max", "min",
        "next", "ord", "pow", "range", "repr", "reversed", "round", "set", "slice", "sorted",
        "str", "sum", "tuple", "zip",
        "ArithmeticError", "AttributeError", "Exception", "IndexError", "KeyError",
        "LookupError", "StopIteration", "TypeError", "ValueError", "ZeroDivisionError",
    )
}  # fmt: skip
"""The Python functions and errors a script can use."""

_REFUSED = {
    ast.Import: "import is not available; use the names listed below the code",
    ast.ImportFrom: "import is not available; use the names listed below the code",
    ast.ClassDef: "classes are not available",
    ast.AsyncFunctionDef: "async is not available",
    ast.AsyncFor: "async is not available",
    ast.AsyncWith: "async is not available",
    ast.Await: "async is not available",
}


class ScriptTimeout(BaseException):
    """The script ran longer than it may. Not an ``Exception``, so that ``except Exception``
    in a script does not swallow it."""


def check(source: str, names: Mapping[str, Any] | None = None) -> list[str]:
    """What is wrong with ``source`` (``"Line 3: …"``), empty when it may be saved. ``names``
    are the names it gets besides :data:`BUILTINS`; with them, unknown names are found too."""
    try:
        tree = ast.parse(source, FILENAME)
        compile(source, FILENAME, "exec", dont_inherit=True)
    except SyntaxError as exc:
        return [f"Line {exc.lineno or 1}: {exc.msg}"]
    except (ValueError, RecursionError, MemoryError) as exc:
        return [f"This is not a script: {exc}"]
    found: dict[tuple[int, str], None] = {}
    for line, message in _problems(tree, names):
        found[line, message] = None
    return [f"Line {line}: {message}" for line, message in sorted(found)]


def _problems(tree: ast.AST, names: Mapping[str, Any] | None) -> Iterator[tuple[int, str]]:
    bound = _bound_names(tree)
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 1)
        if message := _REFUSED.get(type(node)):
            yield line, message
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                yield line, f"{node.attr} is private"
            elif node.attr == "cr":
                yield line, "the database cursor is not available; work with records"
        elif isinstance(node, ast.Name):
            if node.id.startswith("__"):
                yield line, f"{node.id} is private"
            elif (
                names is not None and isinstance(node.ctx, ast.Load)
                and node.id not in bound and node.id not in names and node.id not in BUILTINS
            ):  # fmt: skip
                yield line, f"{node.id} is not defined"


def _bound_names(tree: ast.AST) -> set[str]:
    """The names the script defines anywhere (assigned, arguments, functions, handlers)."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            found.add(node.id)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
        elif (
            isinstance(node, ast.FunctionDef | ast.ExceptHandler | ast.MatchAs | ast.MatchStar)
            and node.name
        ):
            found.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            found.add(node.rest)
    return found


def compile_script(source: str) -> CodeType:
    """The code object of ``source``, watched for the time limit of :func:`run`."""
    code = compile(source, FILENAME, "exec", dont_inherit=True)
    _watch(code)
    return code


# ---------------------------------------------------------------- the time limit
_running = threading.local()  # .deadline: when the script running in this thread must stop
_install = threading.Lock()
_TOOL = "modora scripts"


def _tool() -> int:
    """The id of this module among the tools of ``sys.monitoring`` (registered once)."""
    monitoring = sys.monitoring
    with _install:
        for number in (4, 3, 5, 2, 0, 1):  # 0, 1, 2 and 5 have usual owners: taken last
            if monitoring.get_tool(number) == _TOOL:
                return number
        for number in (4, 3, 5, 2, 0, 1):
            if monitoring.get_tool(number) is None:
                monitoring.use_tool_id(number, _TOOL)
                events = monitoring.events
                for event in (events.PY_START, events.LINE, events.JUMP):
                    monitoring.register_callback(number, event, _on_event)
                return number
    raise RuntimeError("Scripts cannot run: other tools watch this Python process.")


def _on_event(*_: Any) -> None:
    deadline = getattr(_running, "deadline", None)
    if deadline is not None and time.monotonic() > deadline:
        raise ScriptTimeout


def _watch(code: CodeType) -> None:
    events = sys.monitoring.events
    wanted = events.PY_START | events.LINE | events.JUMP
    tool = _tool()
    todo = [code]
    while todo:
        found = todo.pop()
        sys.monitoring.set_local_events(tool, found, wanted)
        todo.extend(const for const in found.co_consts if isinstance(const, CodeType))


def run(code: CodeType, names: Mapping[str, Any], seconds: float) -> None:
    """Run ``code`` with ``names`` and :data:`BUILTINS`; raises :class:`ScriptTimeout` after
    ``seconds``. A script started by another one also stops when that one must."""
    outer = getattr(_running, "deadline", None)
    deadline = time.monotonic() + seconds
    _running.deadline = deadline if outer is None else min(deadline, outer)
    try:
        exec(code, {**names, "__builtins__": dict(BUILTINS)})  # the point of a script
    finally:
        _running.deadline = outer


def error_line(traceback: TracebackType | None) -> int | None:
    """The line of the script an error came from: the last of its lines in ``traceback``."""
    line = None
    while traceback is not None:
        if traceback.tb_frame.f_code.co_filename == FILENAME:
            line = traceback.tb_lineno
        traceback = traceback.tb_next
    return line
