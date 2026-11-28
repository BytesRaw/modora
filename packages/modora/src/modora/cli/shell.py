# SPDX-License-Identifier: Apache-2.0
"""The interactive shell of ``modora shell``.

IPython or ptpython are used when installed (``--interface``), else the standard Python console.
When standard input is not a terminal, it is run as a script instead, so
``echo 'print(env["auth.user"].search_count([]))' | modora shell`` works in scripts.
"""

from __future__ import annotations

import code
import sys
from collections.abc import Mapping
from typing import Any

__all__ = ["BANNER", "INTERFACES", "start"]

INTERFACES = ("auto", "ipython", "ptpython", "python")

BANNER = """\
Modora shell on {database} ({count} modules) as {user}.
  env       Environment (superuser): env["model.name"], env.ref("module.name"), env.user
  registry  the database's registry    Command, fields, models, api, sql
Changes are rolled back on exit unless you call env.cr.commit().
"""


def start(namespace: Mapping[str, Any], interface: str = "auto", banner: str = "") -> None:
    """Run the shell with ``namespace`` (or the script on standard input)."""
    namespace = dict(namespace)
    if not sys.stdin.isatty():
        source = sys.stdin.read()
        exec(compile(source, "<stdin>", "exec"), namespace)
        return
    if interface not in INTERFACES:
        raise ValueError(f"unknown shell interface {interface!r} (use {', '.join(INTERFACES)})")
    if interface in ("auto", "ipython"):
        try:
            from IPython import start_ipython  # pyright: ignore[reportMissingImports]
        except ImportError:
            if interface == "ipython":
                raise
        else:
            print(banner)
            start_ipython(argv=[], user_ns=namespace)
            return
    if interface in ("auto", "ptpython"):
        try:
            from ptpython.repl import embed  # pyright: ignore[reportMissingImports]
        except ImportError:
            if interface == "ptpython":
                raise
        else:
            print(banner)
            embed(globals=namespace, locals=namespace)
            return
    try:
        import readline
        import rlcompleter

        readline.set_completer(rlcompleter.Completer(namespace).complete)
        readline.parse_and_bind("tab: complete")
    except ImportError:  # Windows without pyreadline
        pass
    code.interact(banner=banner, local=namespace, exitmsg="")
