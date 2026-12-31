# SPDX-License-Identifier: Apache-2.0
"""The quotations and orders of a contact, on its form."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import models


class ContactOrders(models.Model):
    _inherit = "contact.contact"

    @view(id="contact_form_sales", inherit_id="contact.contact_form")
    def _view_form_sales(self) -> Any:
        return ui.inherit(ui.inside(
            ui.stat_buttons(),
            ui.stat_button("sales.action_contact_orders", type="action", string="Orders",
                           icon="cart", counts=True),
        ))  # fmt: skip
