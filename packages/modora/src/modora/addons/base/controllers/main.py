# SPDX-License-Identifier: Apache-2.0
"""Routes that work without a database: health check and database list."""

from __future__ import annotations

from typing import Any

from modora import __version__
from modora.http import Controller, Forbidden, request, route


class Server(Controller):
    @route("/web/health", type="json", auth="none", methods=["GET"])
    def health(self) -> dict[str, Any]:
        """``{"status": "ok"}`` while the server answers (for load balancers)."""
        return {"status": "ok", "version": __version__}

    @route("/web/database/list", type="json", auth="none", methods=["GET", "POST"])
    def database_list(self) -> list[str]:
        """The databases this host may use (``list_db`` must be enabled)."""
        if not request.server.config.list_db:
            raise Forbidden("Listing databases is disabled")
        return request.server.allowed_databases(request.host)
