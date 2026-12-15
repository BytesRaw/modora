# SPDX-License-Identifier: Apache-2.0
"""Logging setup shared by the command line and the HTTP worker processes.

Every line goes to standard error (the service manager's journal in production) as
``<time> <pid> <LEVEL> <logger> <db> <uid>: <message>``; ``<db>`` and ``<uid>`` come from
the HTTP request being handled in the thread (``-`` outside one). Libraries that log each
outgoing call at ``info`` (the HTTP client) are kept at ``warning``.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from modora.config import Config, ConfigError

__all__ = ["QUIET_LOGGERS", "RequestContextFilter", "setup_logging"]

FORMAT = "%(asctime)s %(process)d %(levelname)s %(name)s %(db)s %(uid)s: %(message)s"
QUIET_LOGGERS = ("httpx2", "httpx", "httpcore", "hpack")
"""Loggers kept at ``warning`` unless ``log_level`` is ``debug``."""


class StderrHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Writes to the current ``sys.stderr`` (which test runners replace per command)."""

    @property
    def stream(self) -> Any:  # type: ignore[override]
        return sys.stderr

    @stream.setter
    def stream(self, value: Any) -> None:
        pass


class RequestContextFilter(logging.Filter):
    """Adds ``db`` and ``uid`` of the thread's HTTP request to each record."""

    def filter(self, record: logging.LogRecord) -> bool:
        from modora.http.request import current_request

        req = current_request.get()
        record.db = (req.db if req is not None else None) or "-"
        uid = req.uid if req is not None else None
        record.uid = f"uid={uid}" if uid else "-"
        return True


def setup_logging(config: Config) -> None:
    """Send log records of ``config.log_level`` and above to standard error. Safe to call
    more than once (the CLI, then each HTTP worker process)."""
    level = getattr(logging, str(config.log_level).upper(), None)
    if not isinstance(level, int):
        raise ConfigError(f"log_level: unknown level {config.log_level!r}")
    root = logging.getLogger()
    handler = next((h for h in root.handlers if isinstance(h, StderrHandler)), None)
    if handler is None:
        handler = StderrHandler()
        handler.setFormatter(logging.Formatter(FORMAT))
        handler.addFilter(RequestContextFilter())
        root.addHandler(handler)
    root.setLevel(level)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(level if level <= logging.DEBUG else logging.WARNING)
