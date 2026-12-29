# SPDX-License-Identifier: Apache-2.0
"""How long messages are kept, and the servers calls need (Settings)."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.addons.discuss.models.call import (
    RELAY_ONLY_PARAM,
    RELAY_PARAM,
    RELAY_SECRET_PARAM,
    RELAY_USER_PARAM,
    server_list,
)
from modora.exceptions import ValidationError
from modora.orm import api, fields, models

KEEP = {kind: f"discuss.keep_{kind}_days" for kind in ("open", "private", "direct")}
"""The ``sys.config`` parameter of each kind of room (empty or 0: messages are kept)."""


class SysSettingsDiscuss(models.TransientModel):
    _inherit = "sys.settings"

    discuss_keep_open_days = fields.Integer(
        "Open rooms (days)", config_param=KEEP["open"], help="0: messages are kept for good."
    )
    discuss_keep_private_days = fields.Integer("Private rooms (days)", config_param=KEEP["private"])
    discuss_keep_direct_days = fields.Integer("Direct chats (days)", config_param=KEEP["direct"])
    discuss_relay_servers = fields.Char(
        "Relay servers", config_param=RELAY_PARAM,
        help="Addresses of a relay (TURN) or of a server that tells browsers their own address "
        "(STUN), separated by commas. Without any, calls connect within one network only.",
    )  # fmt: skip
    discuss_relay_secret = fields.Char(
        "Relay secret", config_param=RELAY_SECRET_PARAM,
        help="The secret shared with the relay (static-auth-secret of coturn), or the password "
        "of the user name below.",
    )  # fmt: skip
    discuss_relay_user = fields.Char(
        "Relay user name", config_param=RELAY_USER_PARAM,
        help="Only for a rented relay with a fixed user name and password. Leave it empty for a "
        "relay with a shared secret: every call then gets a password for a few hours.",
    )  # fmt: skip
    discuss_relay_only = fields.Boolean(
        "Always through the relay", config_param=RELAY_ONLY_PARAM,
        help="The people in a call then cannot see each other's network address.",
    )  # fmt: skip
    discuss_call_check = fields.Char("Will calls connect?", compute="_compute_call_check")

    def _compute_call_check(self) -> None:
        for settings in self:
            settings.discuss_call_check = False  # the widget looks, in the browser

    @api.constrains("discuss_relay_servers", "discuss_relay_secret", "discuss_relay_only")
    def _check_relay(self) -> None:
        for settings in self:
            try:
                found = server_list(settings.discuss_relay_servers)
            except ValueError as exc:
                raise ValidationError(
                    _("{exc} is no address of a relay: write turn:relay.example.com:3478.", exc=exc)
                ) from None
            relays = [address for address in found if address.lower().startswith("turn")]
            if settings.discuss_relay_only and not relays:
                raise ValidationError(_("Calls cannot go through a relay without one (turn:…)."))

    @view(id="settings_form_discuss", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(
            ui.inside(
                ui.sheet(),
                ui.group(
                    ui.group(
                        ui.field("discuss_keep_open_days"), ui.field("discuss_keep_private_days"),
                        ui.field("discuss_keep_direct_days"),
                        string="Delete messages after", name="discuss_keep",
                    ),
                    ui.group(
                        ui.field("discuss_relay_servers", placeholder="turn:relay.example.com:3478"),
                        ui.field("discuss_relay_secret"), ui.field("discuss_relay_user"),
                        ui.field("discuss_relay_only"),
                        ui.field("discuss_call_check", widget="call_check"),
                        string="Calls", name="discuss_calls",
                    ),
                    string="Discuss", name="discuss",
                ),
            )
        )  # fmt: skip
