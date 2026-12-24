# SPDX-License-Identifier: Apache-2.0
"""Routes that work without a database: health check and database list."""

from __future__ import annotations

from typing import Any

from modora import __version__
from modora.http import Controller, Forbidden, request, route


class Server(Controller):
    @route("/web/health", type="json", auth="none", methods=["GET"])
    def health(self) -> dict[str, Any]:
        """``{"status": "ok"}`` while the process answers, whatever the state of its databases
        (a restart would not help them)."""
        return {"status": "ok", "version": __version__}

    @route("/web/ready", type="json", auth="none", methods=["GET"])
    def ready(self) -> dict[str, Any]:
        """``{"status": "ok"}`` when requests can be served; 503 with the reason while the
        database cannot be reached or waits for ``modora module upgrade``."""
        request.server.check_ready(request.httprequest)
        return {"status": "ok"}

    @route("/web/database/list", type="json", auth="none", methods=["GET", "POST"])
    def database_list(self) -> list[str]:
        """The databases this host may use (``list_db`` must be enabled)."""
        if not request.server.config.list_db:
            raise Forbidden("Listing databases is disabled")
        return request.server.allowed_databases(request.host)
