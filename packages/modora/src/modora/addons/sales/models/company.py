# SPDX-License-Identifier: Apache-2.0
"""What sales adds to companies and the Settings page."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models


class Company(models.Model):
    _inherit = "org.company"

    sales_valid_days = fields.Integer(string="Quotations are valid for (days)", default=30,
                                      help="0: without an end.")  # fmt: skip
    sales_terms = fields.Text(string="Terms of quotations", help="Printed at the end.")
    sales_mail_template_id = fields.Many2one(
        "mail.template", string="Email of quotations", ondelete="set null",
        domain=[("model", "=", "sales.order")],
        help="Empty: a short text in the language of the customer.",
    )  # fmt: skip

    _sales_valid_positive = models.Constraint("sales_valid_days >= 0",
                                              "Days of validity are 0 or more.")  # fmt: skip


class SysSettings(models.TransientModel):
    _inherit = "sys.settings"

    sales_valid_days = fields.Integer(related="company_id.sales_valid_days", readonly=False)
    sales_terms = fields.Text(related="company_id.sales_terms", readonly=False)
    sales_mail_template_id = fields.Many2one(related="company_id.sales_mail_template_id",
                                             readonly=False)  # fmt: skip
    document_layout = fields.Selection(related="company_id.document_layout", readonly=False,
                                       string="Printed layout")  # fmt: skip
    document_color = fields.Char(related="company_id.document_color", readonly=False)
    document_footer = fields.Text(related="company_id.document_footer", readonly=False)

    @view(id="settings_form_sales", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(ui.inside(ui.sheet(), ui.group(
            ui.group(ui.field("sales_valid_days"), ui.field("sales_terms"),
                     ui.field("sales_mail_template_id", domain="[('model', '=', 'sales.order')]",
                              context="{'default_model': 'sales.order'}"),
                     name="sales_defaults"),
            ui.group(ui.field("document_layout"),
                     ui.field("document_color", placeholder="#1F3A5F"),
                     ui.field("document_footer"), name="sales_documents"),
            string="Sales", name="sales",
        )))  # fmt: skip
