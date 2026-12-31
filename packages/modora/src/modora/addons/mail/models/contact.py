# SPDX-License-Identifier: Apache-2.0
"""Contacts have a discussion thread, with activities, and remember that their email address
bounced (set by incoming delivery reports)."""

from __future__ import annotations

from typing import Any, ClassVar

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models


class ContactMail(models.Model):
    _inherit: ClassVar[list[str]] = ["contact.contact", "mail.thread"]

    email_bounced = fields.Datetime(string="Email bounced", readonly=True, copy=False,
                                    help="When an email to this address last bounced; "
                                    "cleared when the address changes.")  # fmt: skip

    lang_id = fields.Many2one("sys.lang", string="Language", ondelete="set null",
                              help="Of what is sent to them: emails, documents and private "
                              "links. Empty: that of whoever sends it.")  # fmt: skip

    @view(id="contact_form_lang", inherit_id="contact.contact_form")
    def _view_form_lang(self) -> Any:
        return ui.inherit(ui.after(ui.field("website"), ui.field("lang_id")))

    def write(self, vals: dict[str, Any]) -> bool:
        if "email" in vals and "email_bounced" not in vals:
            vals = {**vals, "email_bounced": False}
        return super().write(vals)

    @api.private
    def _message_contacts(self) -> dict[int, list[int]]:
        return {contact.id: [contact.id] for contact in self}

    @api.private
    def _erase_personal_data(self) -> None:
        users = (
            self.env["auth.user"]
            .sudo()
            .with_context(active_test=False)
            .search([("contact_id", "in", self.ids)])
        )
        if users:
            names = ", ".join(sorted(users.mapped("login")))
            raise UserError(
                _("These contacts belong to users ({names}): remove the users first.", names=names)
            )
        super()._erase_personal_data()

    @view(id="contact_form_mail", inherit_id="contact.contact_form")
    def _view_form_mail(self) -> Any:
        return ui.inherit(ui.after(ui.sheet(), ui.chatter()))

    @view(id="contact_search_mail", inherit_id="contact.contact_search")
    def _view_search_mail(self) -> Any:
        return ui.inherit(
            ui.xpath("/search", position="inside")(
                ui.separator(),
                ui.filter("my_activities", "My activities",
                          domain="[('activity_user_ids', 'in', [uid])]"),
                ui.filter("activities_late", "Late activities",
                          domain="[('activity_state', '=', 'overdue')]"),
                ui.filter("activities_today", "Activities today",
                          domain="[('activity_state', '=', 'today')]"),
            )
        )  # fmt: skip

    @view(id="contact_activity", type="activity")
    def _view_activity(self) -> Any:
        return ui.activity(ui.field("email"))
