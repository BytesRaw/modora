# SPDX-License-Identifier: Apache-2.0
"""Routes that work without a database: health check and database list."""

from __future__ import annotations

from typing import Any

from modora import _, __version__
from modora.http import Controller, Forbidden, NotFound, request, route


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

    @route("/web/database/host", type="json", auth="none", methods=["GET"])
    def host(self, domain: str = "") -> dict[str, Any]:
        """200 when ``domain`` has a database here, else 404. A proxy that gets certificates when
        they are first needed asks this before it does."""
        if not request.server.knows_host(domain):
            raise NotFound("Nothing is served at this address")
        return {"status": "ok"}

    @route("/web/database/list", type="json", auth="none", methods=["GET", "POST"])
    def database_list(self) -> list[str]:
        """The databases this host may use (``list_db`` must be enabled)."""
        if not request.server.config.list_db:
            raise Forbidden(_("Listing databases is disabled"))
        return request.server.allowed_databases(request.host)
