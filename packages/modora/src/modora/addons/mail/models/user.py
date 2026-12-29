# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Users in ``mail``: their own contact (to follow records) and how they hear about their inbox."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from modora import _
from modora.addons.mail.models.device import TEXTS
from modora.addons.mail.models.inbox import NOTIFY_CHOICES
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.tools.timezones import to_local, zone


class AuthUserMail(models.Model):
    _inherit = "auth.user"

    contact_id = fields.Many2one("contact.contact", string="Contact", ondelete="set null",
                                 help="The user's own contact: records they follow list it.")  # fmt: skip
    notify_by = fields.Selection(NOTIFY_CHOICES, string="Notifications", default="inbox",
                                 help="How the user hears about new inbox items.")  # fmt: skip
    quiet_from = fields.Float("Quiet from", digits=(4, 2),
                              help="No banners from this hour of the user's day (18.5: half past "
                              "six in the evening); the inbox fills as usual.")  # fmt: skip
    quiet_to = fields.Float("Quiet until", digits=(4, 2),
                            help="The same hour as the beginning: no quiet hours.")  # fmt: skip
    push_off = fields.Json(string="Not sent to devices",
                           help="Kinds of notifications the user's devices are not told of.")  # fmt: skip
    push_text = fields.Selection(TEXTS, string="On devices",
                                 help="How much a notification says on the user's devices.")  # fmt: skip
    digest_date = fields.Date(string="Last digest", readonly=True)

    @api.private
    def _self_writeable(self) -> frozenset[str]:
        return super()._self_writeable() | {
            "notify_by", "quiet_from", "quiet_to", "push_off", "push_text",
        }  # fmt: skip

    @api.constrains("quiet_from", "quiet_to")
    def _check_quiet_hours(self) -> None:
        for user in self:
            if not (0 <= (user.quiet_from or 0) <= 24 and 0 <= (user.quiet_to or 0) <= 24):
                raise ValidationError(_("Quiet hours are between 0:00 and 24:00."))

    @api.constrains("push_off")
    def _check_push_off(self) -> None:
        known = {name for name, _label in self.env["mail.device"]._push_kinds()}
        for user in self:
            off = user.push_off or []
            if not isinstance(off, list) or any(name not in known for name in off):
                raise ValidationError(
                    _("Notifications are of the kinds {known}.", known=", ".join(sorted(known)))
                )

    @api.private
    def _today(self) -> date:
        """The day it is where the user is."""
        return fields.Date.today(self.with_context(tz=self.tz))

    @api.private
    def _is_quiet(self, now: datetime | None = None) -> bool:
        """Whether it is a quiet hour for the user (``now`` in UTC)."""
        begin, end = self.quiet_from or 0.0, self.quiet_to or 0.0
        if begin == end:
            return False
        here = to_local(now or fields.Datetime.now(), zone(self.tz))
        hour = here.hour + here.minute / 60
        return begin <= hour < end if begin < end else hour >= begin or hour < end

    @api.private
    def _session_values(self) -> dict[str, Any]:
        begin, end = self.quiet_from or 0.0, self.quiet_to or 0.0
        return {**super()._session_values(), "quiet": [begin, end] if begin != end else None}

    @api.private
    def _contacts(self) -> Any:
        """The users' contacts, created for those who have none (one ``create``)."""
        su = self.sudo()
        missing = su.filtered(lambda user: not user.contact_id)
        if missing:
            created = su.env["contact.contact"].create(
                [{"name": user.name, "email": user.email or False} for user in missing]
            )
            for user, contact in zip(missing, created, strict=True):
                user.contact_id = contact
        return su.mapped("contact_id")

    @api.private
    def _account_email(self, subject: str, text: str) -> bool:
        """Email this user an account message (invitation, password reset) at once."""
        import email.utils
        from email.message import EmailMessage

        from modora.addons.mail.transport import deliver

        self.ensure_one()
        if not self.email:
            return False
        sender = self.env["mail.message"].sudo()._default_sender()
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = email.utils.formataddr((self.name or "", self.email))
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=False)
        domain = (sender.rsplit("@", 1)[-1].strip("> ") or "localhost").lower()
        msg["Message-ID"] = email.utils.make_msgid(domain=domain)
        msg.set_content(text)
        deliver(self.env, msg)
        return True
