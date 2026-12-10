# SPDX-License-Identifier: Apache-2.0
"""The Email section of the Settings page: outgoing and incoming email parameters."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models

_ENCRYPTION = [("none", "None"), ("starttls", "STARTTLS"), ("ssl", "SSL/TLS")]


class SysSettingsMail(models.TransientModel):
    _inherit = "sys.settings"

    mail_transport = fields.Selection(
        [("smtp", "SMTP server"), ("file", "Files in the data folder"), ("none", "Do not send")],
        string="Send email through",
        config_param="mail.transport",
        help="SMTP (the default), .eml files in <data_dir>/mail for testing, or nothing.",
    )
    mail_smtp_host = fields.Char("SMTP server", config_param="mail.smtp_host")
    mail_smtp_port = fields.Integer(
        "SMTP port",
        config_param="mail.smtp_port",
        help="Default: 25, 587 with STARTTLS, 465 with SSL/TLS.",
    )
    mail_smtp_encryption = fields.Selection(
        _ENCRYPTION, string="SMTP encryption", config_param="mail.smtp_encryption"
    )
    mail_smtp_user = fields.Char("SMTP user", config_param="mail.smtp_user")
    mail_smtp_password = fields.Char(
        "SMTP password",
        config_param="mail.smtp_password",
        help="Never shown again once saved; leave empty to keep the current one.",
    )
    mail_default_from = fields.Char(
        "Default sender",
        config_param="mail.default_from",
        help="The From address of emails whose author has no address.",
    )
    mail_inbound_domain = fields.Char(
        "Incoming domain",
        config_param="mail.inbound_domain",
        help="The domain where replies and routes arrive (e.g. mail.example.com).",
    )
    mail_reply_alias = fields.Char(
        "Reply alias",
        config_param="mail.reply_alias",
        help="The mailbox part of reply addresses (default 'reply').",
    )
    mail_inbound_secret = fields.Char(
        "Inbound signing key",
        config_param="mail.inbound_secret",
        help="The key that signs POST /mail/inbound requests.",
    )
    mail_imap_host = fields.Char("IMAP server", config_param="mail.imap_host")
    mail_imap_port = fields.Integer(
        "IMAP port", config_param="mail.imap_port", help="Default: 993 with SSL/TLS, else 143."
    )
    mail_imap_encryption = fields.Selection(
        _ENCRYPTION, string="IMAP encryption", config_param="mail.imap_encryption"
    )
    mail_imap_user = fields.Char("IMAP user", config_param="mail.imap_user")
    mail_imap_password = fields.Char(
        "IMAP password",
        config_param="mail.imap_password",
        help="Never shown again once saved; leave empty to keep the current one.",
    )
    mail_imap_folder = fields.Char(
        "IMAP folder", config_param="mail.imap_folder", help="Default: INBOX."
    )

    @view(id="settings_form_mail", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        smtp = "mail_transport not in ('smtp', False)"  # hidden unless SMTP is used
        return ui.inherit(
            ui.inside(
                ui.sheet(),
                ui.group(
                    ui.group(
                        ui.field("mail_transport"), ui.field("mail_default_from"),
                        ui.field("mail_smtp_host", invisible=smtp),
                        ui.field("mail_smtp_port", invisible=smtp),
                        ui.field("mail_smtp_encryption", invisible=smtp),
                        ui.field("mail_smtp_user", invisible=smtp),
                        ui.field("mail_smtp_password", options={"password": True},
                                 placeholder="Unchanged when empty",
                                 invisible=smtp),
                        string="Outgoing", name="mail_outgoing",
                    ),
                    ui.group(
                        ui.field("mail_inbound_domain"), ui.field("mail_reply_alias"),
                        ui.field("mail_inbound_secret", options={"password": True},
                                 placeholder="Unchanged when empty"),
                        ui.field("mail_imap_host"), ui.field("mail_imap_port"),
                        ui.field("mail_imap_encryption"), ui.field("mail_imap_user"),
                        ui.field("mail_imap_password", options={"password": True},
                                 placeholder="Unchanged when empty"),
                        ui.field("mail_imap_folder"),
                        string="Incoming", name="mail_incoming",
                    ),
                    string="Email", name="mail",
                ),
            )
        )  # fmt: skip
