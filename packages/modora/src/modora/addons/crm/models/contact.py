# SPDX-License-Identifier: Apache-2.0
"""The deals of a contact, on its form."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from modora import ui, view
from modora.orm import fields, models


class ContactDeals(models.Model):
    _inherit = "contact.contact"

    deal_count = fields.Integer(string="Deals", compute="_compute_deal_count")

    def _compute_deal_count(self) -> None:
        """The deals about a person or an organization the user may see (two queries)."""
        saved = {c: c.id if type(c.id) is int else getattr(c.id, "origin", None) for c in self}
        ids = sorted({i for i in saved.values() if i})
        counts: dict[int, int] = defaultdict(int)
        deals = self.env["crm.deal"]
        if ids and deals._access_info("read")[0]:
            for name in ("contact_id", "organization_id"):
                for row in deals.read_group([(name, "in", ids)], [name], ["__count"]):
                    counts[row[name]] += row["__count"]
        for contact in self:
            contact.deal_count = counts[saved[contact] or 0]

    @view(id="contact_form_deals", inherit_id="contact.contact_form")
    def _view_form_deals(self) -> Any:
        return ui.inherit(ui.inside(
            ui.stat_buttons(),
            ui.stat_button("crm.action_contact_deals", type="action", string="Deals",
                           icon="star", count="deal_count"),
        ))  # fmt: skip
