# SPDX-License-Identifier: Apache-2.0
"""P25.5: a backup that failed is told to every administrator, by email whatever they chose."""

from __future__ import annotations

from modora.orm import Environment, fields


def test_administrators_are_warned(install_modules):
    with install_modules("mail") as registry:
        cr = registry.cursor()
        try:
            env = Environment(cr, 1, {}, su=True)
            admin = env.ref("base.user_admin")
            admin.write({"email": "admin@example.com", "notify_by": "inbox"})
            env["auth.user"].create({"name": "U", "login": "u", "email": "u@example.com"})
            row = env["sys.backup"].create(
                {"date": fields.Datetime.now(), "state": "failed", "error": "the disk is full"}
            )
            env["sys.backup"]._warn(row)
            item = env["mail.inbox"].search([("kind", "=", "warning")])
            assert item.user_id == admin
            assert item.summary == "The backup failed: the disk is full"
            assert item.email_state == "pending"
            assert env["sys.job"].search([("model", "=", "mail.inbox"), ("method", "=", "_email")])
        finally:
            cr.close()
