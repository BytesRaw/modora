# SPDX-License-Identifier: Apache-2.0
"""The process that starts, watches and replaces the worker processes of ``modora run``.

It only needs the HTTP server's supervisor, so ``modora run`` ends by turning into this file
run as a script (same process id): it imports nothing of Modora, and takes a third of the
memory. ``modora.http.serve`` calls :func:`supervise` directly where that is not possible.
"""

from __future__ import annotations

import json
import os

CONFIG_ENV = "MODORA_SERVER_CONFIG"
"""The environment variable with the resolved configuration, for the worker processes."""
APP_FACTORY = "modora.http.server:create_app"


def supervise(host: str, port: int, workers: int, log_level: str) -> None:
    """Serve the application with Granian until interrupted."""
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


def supervise_configured() -> None:
    """:func:`supervise` with the configuration of :data:`CONFIG_ENV`."""
    config = json.loads(os.environ[CONFIG_ENV])
    supervise(
        str(config["http_host"]), int(config["http_port"]), max(1, int(config["workers"])),
        str(config["log_level"]).lower(),
    )  # fmt: skip


if __name__ == "__main__":
    supervise_configured()
