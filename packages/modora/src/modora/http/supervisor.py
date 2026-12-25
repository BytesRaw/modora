# SPDX-License-Identifier: Apache-2.0
"""The process that starts, watches and replaces the worker processes of ``modora run``.

It only needs the HTTP server's supervisor, so ``modora run`` ends by turning into this file
run as a script (same process id): it imports nothing of Modora, and takes a third of the
memory. ``modora.http.serve`` calls :func:`supervise` directly where that is not possible.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

CONFIG_ENV = "MODORA_SERVER_CONFIG"
"""The environment variable with the resolved configuration, for the worker processes."""
METRICS_ENV = "MODORA_METRICS_DIR"
"""The folder in which the worker processes count (``modora.metrics``), if they do."""
STOPPING_ENV = "MODORA_STOPPING_FILE"
"""A file that exists once the server is about to stop (with the option ``stop_delay``)."""
APP_FACTORY = "modora.http.server:create_app"


def supervise(host: str, port: int, workers: int, log_level: str, stop_delay: int = 0) -> None:
    """Serve the application with Granian until interrupted, and then for ``stop_delay`` seconds
    more, in which ``/web/ready`` answers 503: a proxy that asks sends its requests elsewhere
    before the connections close. A second signal stops at once."""
    from granian import Granian
    from granian.constants import Interfaces
    from granian.log import LogLevels

    # a worker that dies (killed when memory runs out, a crash in native code) is replaced;
    # without this, Granian stops the whole server when any worker exits
    server = Granian(
        APP_FACTORY, address=host, port=port, interface=Interfaces.ASGI, workers=workers,
        factory=True, log_level=LogLevels(log_level), log_access=log_level == "debug",
        respawn_failed_workers=True,
    )  # fmt: skip
    if stop_delay <= 0:
        server.serve()
        return
    stop = server.signal_handler_interrupt
    with tempfile.TemporaryDirectory(prefix="modora-run-") as folder:
        stopping = Path(folder, "stopping")

        def leave(*_: Any) -> None:
            if stopping.exists():
                stop()
                return
            stopping.touch()
            timer = threading.Timer(stop_delay, stop)
            timer.daemon = True
            timer.start()

        os.environ[STOPPING_ENV] = str(stopping)
        server.signal_handler_interrupt = leave  # type: ignore[method-assign]
        server.serve()


def supervise_configured() -> None:
    """:func:`supervise` with the configuration of :data:`CONFIG_ENV`."""
    config = json.loads(os.environ[CONFIG_ENV])
    try:
        supervise(
            str(config["http_host"]), int(config["http_port"]), max(1, int(config["workers"])),
            str(config["log_level"]).lower(), int(config["stop_delay"]),
        )  # fmt: skip
    finally:
        remove_metrics()


def remove_metrics() -> None:
    """The server has stopped: remove the folder of :data:`METRICS_ENV`."""
    folder = os.environ.pop(METRICS_ENV, None)
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    supervise_configured()
