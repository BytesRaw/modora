# SPDX-License-Identifier: Apache-2.0
"""``GET /agenda/feed/<secret>.ics``: a user's events for other calendar programs. The secret in
the address is the only key, as those programs cannot sign in."""

from __future__ import annotations

from typing import Any

from modora.http import Controller, NotFound, request, route


class Feed(Controller):
    @route("/agenda/feed/{name}", type="http", auth="public", methods=["GET"], csrf=False)
    def feed(self, name: str) -> Any:
        """The calendar file of the user whose secret this is (404 otherwise)."""
        token = name.removesuffix(".ics")
        host = (request.headers.get("host") or "modora").split(":")[0]
        text = request.env["agenda.feed"].sudo()._calendar(token, host)
        if text is None:
            raise NotFound("No such calendar")
        return request.make_response(
            text, media_type="text/calendar; charset=utf-8",
            headers={"Cache-Control": "private, no-store", "Content-Disposition": "inline"},
        )  # fmt: skip
