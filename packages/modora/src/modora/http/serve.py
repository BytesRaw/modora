# SPDX-License-Identifier: Apache-2.0
"""Starting the HTTP server for ``modora run``.

Granian runs the application in production (``--workers N`` processes). ``--dev reload``
uses Uvicorn's reloader, which restarts the server when Python files change. Worker processes
build the application with :func:`modora.http.server.create_app`, which reads the resolved
configuration from the ``MODORA_SERVER_CONFIG`` environment variable set here. The process that
watches them is :mod:`modora.http.supervisor`.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Literal, NoReturn

from modora.config import Config
from modora.http import supervisor
from modora.http.supervisor import (
    APP_FACTORY,
    CONFIG_ENV,
    METRICS_ENV,
    remove_metrics,
    supervise_configured,
)
from modora.tools import json as fast_json

__all__ = ["serve"]

ServerKind = Literal["granian", "uvicorn"]


def serve(config: Config, *, server: ServerKind = "granian", replace: bool = False) -> None:
    """Serve the application until interrupted. With ``replace``, this process has nothing else
    to do and may turn into the supervisor of the workers (it then does not return)."""
    values = {name: list(v) if isinstance(v, tuple) else v for name, v in config.items()}
    os.environ[CONFIG_ENV] = fast_json.dumps(values).decode()
    if config.metrics_token:  # what its processes count, for whichever of them is asked
        os.environ[METRICS_ENV] = tempfile.mkdtemp(prefix="modora-metrics-")
    host, port = str(config.http_host), int(config.http_port)
    workers = max(1, int(config.workers))
    reload = "reload" in config.dev
    log_level = str(config.log_level).lower()
    if server == "uvicorn" or reload:
        import uvicorn

        try:
            uvicorn.run(
                APP_FACTORY, factory=True, host=host, port=port, log_level=log_level,
                workers=None if reload else workers, reload=reload,
                reload_dirs=[str(Path(__file__).parents[1]), *map(str, config.addons_path)]
                if reload else None,
                proxy_headers=bool(config.proxy_mode),
            )  # fmt: skip
        finally:
            remove_metrics()
        return
    if replace and os.name == "posix":
        become_supervisor()
    supervise_configured()


def become_supervisor() -> NoReturn:
    """Go on as :mod:`modora.http.supervisor`, a process without the framework. The arguments of
    ``modora run`` stay visible in process lists."""
    script = str(Path(supervisor.__file__).resolve())
    flags = subprocess._args_from_interpreter_flags()  # type: ignore[attr-defined]
    sys.stdout.flush()
    sys.stderr.flush()
    # -P: the folder of the script is no place to import from
    os.execv(sys.executable, [sys.executable, *flags, "-P", script, "modora", *sys.argv[1:]])
