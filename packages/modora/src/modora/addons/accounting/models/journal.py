# SPDX-License-Identifier: Apache-2.0
"""Journals: entries of one sort, numbered one after the other."""

from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models

KINDS = [("general", "General"), ("sale", "Sales"), ("purchase", "Purchases"), ("bank", "Bank"),
         ("cash", "Cash")]  # fmt: skip
CHAIN = ("last_position", "last_hash")
"""The end of the chain, which only posting moves."""


class AccountingJournal(models.Model):
    _name = "accounting.journal"
    _description = "Journal"
    _order = "sequence, id"
    _custom_fields = True
    _audit = True

    name = fields.Char(required=True)
    code = fields.Char(required=True, size=8,
                       help="Begins the numbers of its entries, e.g. GEN.")  # fmt: skip
    kind = fields.Selection(KINDS, string="Kind", required=True, default="general")
    company_id = fields.Many2one("org.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company.id or False,
                                 ondelete="restrict")  # fmt: skip
    account_id = fields.Many2one("accounting.account", string="Account", ondelete="restrict",
                                 same_company=True,
                                 help="Of this bank account or cash box.")  # fmt: skip
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    last_position = fields.Integer(string="Posted entries", readonly=True, copy=False)
    last_hash = fields.Char(string="Last hash", readonly=True, copy=False,
                            help="Of the entry posted last: it stands for all entries of the "
                                 "journal as they are.")  # fmt: skip

    _code_unique = models.UniqueIndex("company_id", "code",
                                      message="The company has a journal with this code.")  # fmt: skip

    @api.constrains("code")
    def _check_code(self) -> None:
        for journal in self:
            if not re.fullmatch(r"[A-Z0-9]{1,8}", journal.code or ""):
                raise ValidationError(_("The code of a journal is 1 to 8 capital letters and "
                                        "digits."))  # fmt: skip

    def create(self, vals_list: Any) -> Any:
        return super().create([
            {**vals, **({"code": vals["code"].strip().upper()} if vals.get("code") else {}),
             "last_position": 0, "last_hash": False}
            for vals in vals_list
        ])  # fmt: skip

    def write(self, vals: Any) -> bool:
        self.check_access("write")
        vals = {name: value for name, value in vals.items() if name not in CHAIN}
        if not vals:
            return True
        if vals.get("code"):
            vals["code"] = vals["code"].strip().upper()
        for journal in self.sudo().filtered("last_position"):
            if ("code" in vals and vals["code"] != journal.code) or (
                "company_id" in vals and vals["company_id"] != journal.company_id.id
            ):
                raise UserError(_("{journal} has posted entries: its code and its company stay. "
                                  "Its name can change.", journal=journal.name))  # fmt: skip
        return super().write(vals)

    @api.private
    def _take_turns(self) -> Any:
        """These journals with the end of their chains, for a posting. Another posting in one of
        them waits until this one is over, and is then run again with what it left."""
        journals = self.sudo().sorted("id")
        table = journals._sa_table
        self.env.cr.execute(
            sa.select(table.c.id).where(table.c.id.in_(journals.ids)).order_by(table.c.id)
            .with_for_update()
        )  # fmt: skip
        journals.invalidate_recordset(CHAIN)
        return journals

    def action_check(self) -> dict[str, Any]:
        """Compute the chains of these journals again, and show what was found."""
        self.check_access("write")
        self.env["accounting.check"]._order_check(self)
        return self.env["sys.action"].load_action("accounting.action_checks")

    @view(id="journal_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("code"), ui.field("name"),
            ui.field("kind"), ui.field("account_id", optional="show"),
            ui.field("last_position"), ui.field("company_id", optional="hide"),
            ui.custom_fields(),
        )  # fmt: skip

    @view(id="journal_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_check", string="Check the entries",
                                invisible="not last_position")),
            ui.sheet(
                ui.stat_buttons(ui.stat_button(
                    "accounting.action_journal_entries", type="action", string="Entries",
                    icon="list", counts=True,
                )),
                ui.group(
                    ui.group(ui.field("name", placeholder="General"),
                             ui.field("code", placeholder="GEN", readonly="last_position > 0"),
                             ui.field("kind"),
                             ui.field("account_id", invisible="kind not in ('bank', 'cash')",
                                      domain="[('company_id', '=', company_id)]"),
                             name="main"),
                    ui.group(ui.field("company_id", readonly="last_position > 0"),
                             ui.field("active"), ui.field("last_position"),
                             ui.field("last_hash", invisible="not last_hash"),
                             ui.custom_fields(), name="details"),
                ),
            ),
        )  # fmt: skip

    @view(id="journal_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name", filter_domain="['|', ('code', '=ilike', self), "
                                           "('name', 'ilike', self)]"),
            ui.field("kind"), ui.custom_fields(),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("kind"),
        )  # fmt: skip
