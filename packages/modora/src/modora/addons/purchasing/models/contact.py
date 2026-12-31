# SPDX-License-Identifier: Apache-2.0
"""What was bought from a contact, on its form."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import models


class ContactPurchases(models.Model):
    _inherit = "contact.contact"

    @view(id="contact_form_purchasing", inherit_id="contact.contact_form")
    def _view_form_purchasing(self) -> Any:
        return ui.inherit(ui.inside(
            ui.stat_buttons(),
            ui.stat_button("purchasing.action_contact_orders", type="action", string="Purchases",
                           icon="box", counts=True),
        ))  # fmt: skip
