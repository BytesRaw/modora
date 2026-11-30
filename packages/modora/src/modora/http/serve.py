# SPDX-License-Identifier: Apache-2.0
"""Starting the HTTP server for ``modora run``.

Granian runs the application in production (``--workers N`` processes). ``--dev reload``
uses Uvicorn's reloader, which restarts the server when Python files change. Worker processes
build the application with :func:`modora.http.server.create_app`, which reads the resolved
configuration from the ``MODORA_SERVER_CONFIG`` environment variable set here.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from modora.config import Config
from modora.http.server import CONFIG_ENV
from modora.tools import json as fast_json

__all__ = ["serve"]

APP_FACTORY = "modora.http.server:create_app"
ServerKind = Literal["granian", "uvicorn"]


def serve(config: Config, *, server: ServerKind = "granian") -> None:
    """Serve the application until interrupted."""
    values = {name: list(v) if isinstance(v, tuple) else v for name, v in config.items()}
    os.environ[CONFIG_ENV] = fast_json.dumps(values).decode()
    host, port = str(config.http_host), int(config.http_port)
    workers = max(1, int(config.workers))
    reload = "reload" in config.dev
    log_level = str(config.log_level).lower()
    if server == "uvicorn" or reload:
        import uvicorn

        uvicorn.run(
            APP_FACTORY, factory=True, host=host, port=port, log_level=log_level,
            workers=None if reload else workers, reload=reload,
            reload_dirs=[str(Path(__file__).parents[1]), *map(str, config.addons_path)]
            if reload else None,
            proxy_headers=bool(config.proxy_mode),
        )  # fmt: skip
        return
    from granian import Granian
    from granian.constants import Interfaces
    from granian.log import LogLevels

    # a worker that dies (killed when memory runs out, a crash in native code) is replaced;
    # without this, Granian stops the whole server when any worker exits
    Granian(
        APP_FACTORY, address=host, port=port, interface=Interfaces.ASGI, workers=workers,
        factory=True, log_level=LogLevels(log_level), log_access=log_level == "debug",
        respawn_failed_workers=True,
    ).serve()  # fmt: skip
