# SPDX-License-Identifier: Apache-2.0
"""What purchasing adds to companies and the Settings page."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models


class Company(models.Model):
    _inherit = "org.company"

    purchasing_answer_days = fields.Integer(string="Suppliers answer within (days)", default=7,
                                            help="0: no day is named.")  # fmt: skip
    purchasing_terms = fields.Text(string="Terms of purchase orders", help="Printed at the end.")

    _purchasing_days_positive = models.Constraint("purchasing_answer_days >= 0",
                                                  "Days to answer are 0 or more.")  # fmt: skip


class SysSettings(models.TransientModel):
    _inherit = "sys.settings"

    purchasing_answer_days = fields.Integer(related="company_id.purchasing_answer_days",
                                            readonly=False)  # fmt: skip
    purchasing_terms = fields.Text(related="company_id.purchasing_terms", readonly=False)

    @view(id="settings_form_purchasing", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(ui.inside(ui.sheet(), ui.group(
            ui.group(ui.field("purchasing_answer_days"), ui.field("purchasing_terms"),
                     name="purchasing_defaults"),
            string="Purchasing", name="purchasing",
        )))  # fmt: skip
