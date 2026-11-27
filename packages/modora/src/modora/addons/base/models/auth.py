# SPDX-License-Identifier: Apache-2.0
"""Users and groups (minimal for access control; extended by PLAN P4.1)."""

from __future__ import annotations

from modora.orm import fields, models


class AuthGroup(models.Model):
    _name = "auth.group"
    _description = "User Group"
    _order = "name, id"

    name = fields.Char(required=True)
    user_ids = fields.Many2many("auth.user", string="Users")


class AuthUser(models.Model):
    _name = "auth.user"
    _description = "User"
    _order = "name, id"

    name = fields.Char(required=True)
    login = fields.Char(required=True, index=True)
    active = fields.Boolean(default=True)
    group_ids = fields.Many2many("auth.group", string="Groups")

    _login_unique = models.UniqueIndex("login", message="Another user already has this login.")
