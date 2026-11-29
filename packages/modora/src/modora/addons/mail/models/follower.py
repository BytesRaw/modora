# SPDX-License-Identifier: Apache-2.0
"""Followers: the contacts who receive a record's comments by email."""

from __future__ import annotations

from modora.orm import fields, models


class MailFollower(models.Model):
    _name = "mail.follower"
    _description = "Follower"
    _order = "id"

    res_model = fields.Char(string="Model", required=True, index=True)
    res_id = fields.Integer(string="Record", required=True, index=True)
    contact_id = fields.Many2one("contact.contact", string="Contact", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip

    _unique = models.UniqueIndex(
        "res_model", "res_id", "contact_id", message="The contact already follows this record."
    )
