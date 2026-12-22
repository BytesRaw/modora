# SPDX-License-Identifier: Apache-2.0
"""The personal calendar feed: a secret address calendar programs read a user's events at."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any

from modora import ui, view
from modora.addons.agenda.calendar import feed
from modora.orm import api, fields, models

BACK = timedelta(days=90)
"""How long past events stay in a feed."""
LIMIT = 5_000
ABOUT = (
    "Your events in another calendar program: create an address here and subscribe to it there. "
    "Whoever has the address can read your events, so keep it to yourself."
)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AgendaFeed(models.Model):
    _name = "agenda.feed"
    _description = "Calendar feed"
    _rec_name = "user_id"

    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade")
    digest = fields.Char(required=True, private=True, index=True)

    _user_unique = models.UniqueIndex("user_id", message="A user has one feed.")

    @api.private
    def _renew(self) -> str:
        """A new secret for the current user; the address used before stops working."""
        token = secrets.token_urlsafe(32)
        su = self.sudo()
        su.search([("user_id", "=", self.env.uid)]).unlink()
        su.create({"user_id": self.env.uid, "digest": _digest(token)})
        return token

    @api.private
    def _calendar(self, token: str, host: str) -> str | None:
        """The calendar file behind a secret; ``None`` when it opens nothing. It holds what its
        user may read: the events they take part in and did not decline."""
        found = self.sudo().search([("digest", "=", _digest(token))])
        user = found.user_id
        if not user or not user.active:
            return None
        events = self.env["agenda.event"].with_user(user).search(
            [("attendee_ids", "any", [("user_id", "=", user.id), ("reply", "!=", "declined")]),
             ("state", "=", "confirmed"), ("until", ">=", fields.Datetime.now() - BACK)],
            limit=LIMIT,
        )  # fmt: skip
        return str(feed(events, f"{user.name} - Modora", host))


class AgendaFeedLink(models.TransientModel):
    _name = "agenda.feed.link"
    _description = "Calendar feed"

    about = fields.Text(readonly=True, default=ABOUT)
    url = fields.Char(string="Address", readonly=True)

    def _compute_display_name(self) -> None:
        for link in self:
            link.display_name = "Calendar feed"

    def action_renew(self) -> dict[str, Any]:
        """Make a new address; the one made before stops working."""
        self.ensure_one()
        token = self.env["agenda.feed"]._renew()
        self.url = f"{self.env.user._base_url().rstrip('/')}/agenda/feed/{token}.ics"
        action = self.env["sys.action"].load_action("agenda.action_feed")
        return {**action, "res_id": self.id}

    @view(id="feed_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(ui.group(
                    ui.field("about", nolabel=True),
                    ui.field("url", invisible="not url"),
                    name="feed",
                )),
                ui.div(ui.button("action_renew", string="Create a new address", class_="primary",
                                 confirm="An address made before stops working. Go on?")),
            ),
            string="Calendar feed", create=False,
        )  # fmt: skip
