# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Emails that carry a calendar: invitations, updates and cancellations."""

from __future__ import annotations

from email.message import EmailMessage

from modora.orm import api, fields, models


class MailMessageAgenda(models.Model):
    _inherit = "mail.message"

    calendar_method = fields.Char(string="Calendar method", readonly=True, copy=False)
    calendar = fields.Text(readonly=True, copy=False,
                           help="The calendar file sent with the email.")  # fmt: skip

    @api.private
    def _build_email(self) -> EmailMessage:
        """The calendar goes in twice, as calendar programs want it: as another form of the
        text, which shows the buttons to reply, and as a file."""
        msg = super()._build_email()
        if self.calendar and self.calendar_method:
            for part in msg.walk():
                if part.get_content_type() == "multipart/alternative":
                    part.add_alternative(  # type: ignore[attr-defined]
                        self.calendar, subtype="calendar", params={"method": self.calendar_method}
                    )
                    break
            msg.add_attachment(
                self.calendar.encode(), maintype="application", subtype="ics",
                filename="invite.ics",
            )  # fmt: skip
        return msg
