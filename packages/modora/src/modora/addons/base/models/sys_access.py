# SPDX-License-Identifier: Apache-2.0
"""Access control: one model for model permissions and record rules.

Each ``sys.access`` row grants ``operations`` (letters ``c``\\ reate, ``r``\\ ead,
``u``\\ pdate = write, ``d``\\ elete = unlink) on ``model`` to the members of ``group_id`` (or
to every user when empty). An optional ``domain`` limits the rows to the records it matches.

For a user and an operation:

* the operation is allowed when at least one active row grants it to the user;
* the records allowed are the union of the granting rows' domains (a row without domain
  allows every record);
* a model without any row is closed to everyone but the superuser.

Domains are stored as text and evaluated safely with ``user`` (the ``auth.user`` record),
``uid``, ``company_ids`` and ``company_id`` available. A user's groups include the groups
they imply (``auth.group.implied_ids``).
"""

from __future__ import annotations

from typing import Any

from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.orm.domains import Node, parse
from modora.orm.models import any_of
from modora.tools.expr import ExpressionError, safe_eval

OPERATION_LETTERS = {"create": "c", "read": "r", "write": "u", "unlink": "d"}


class SysAccess(models.Model):
    _name = "sys.access"
    _description = "Access Rule"
    _order = "model, id"

    name = fields.Char(required=True)
    model = fields.Char(required=True, index=True)
    group_id = fields.Many2one("auth.group", ondelete="cascade", index=True)
    operations = fields.Char(default="r", required=True)
    domain = fields.Text()
    active = fields.Boolean(default=True)

    @api.constrains("operations", "domain")
    def _check_rule(self) -> None:
        for rule in self:
            if set(rule.operations or "") - set("crud"):
                raise ValidationError(
                    f"Access rule {rule.name}: operations use the letters c, r, u, d."
                )
            if rule.domain:
                try:
                    parse(safe_eval(rule.domain, _placeholders()))
                except (ExpressionError, ValueError) as exc:
                    raise ValidationError(
                        f"Access rule {rule.name}: invalid domain ({exc})."
                    ) from None

    @api.private
    def _user_group_ids(self, uid: int) -> set[int]:
        key = ("user_groups", uid)
        cache = self.env.transaction.access_cache
        if key not in cache:
            user = self.env["auth.user"].sudo().browse(uid).exists()
            cache[key] = user._effective_group_ids() if user else set()
        return cache[key]

    @api.private
    def _compute_access(
        self, model_name: str, uid: int, operation: str
    ) -> tuple[bool, Node | None]:
        """(allowed, record rule) for ``uid`` doing ``operation`` on ``model_name``."""
        letter = OPERATION_LETTERS[operation]
        rows = self.sudo().search_read(
            [("model", "=", model_name)], ["group_id", "operations", "domain"]
        )
        groups = self._user_group_ids(uid)
        granting = [
            row for row in rows
            if letter in (row["operations"] or "") and (not row["group_id"] or row["group_id"] in groups)
        ]  # fmt: skip
        if not granting:
            return False, None
        names = self._eval_names(uid)
        nodes = [
            parse(safe_eval(row["domain"], names)) if row["domain"] else parse([])
            for row in granting
        ]
        return True, any_of(nodes)

    def _eval_names(self, uid: int) -> dict[str, Any]:
        user = self.env["auth.user"].sudo().browse(uid)
        company_ids = list(self.env.context.get("allowed_company_ids") or [])
        if not company_ids and "company_ids" in user._fields and user.exists():
            company_ids = [user.company_id.id] if user.company_id else []
            company_ids += [i for i in user.company_ids.ids if i not in company_ids]
        return {
            "user": user,
            "uid": uid,
            "company_ids": company_ids,
            "company_id": company_ids[0] if company_ids else None,
        }


class _Placeholder:
    """Stands in for ``user`` when validating a rule domain: any attribute path resolves."""

    def __getattr__(self, name: str) -> Any:
        return _Placeholder()


def _placeholders() -> dict[str, Any]:
    return {"user": _Placeholder(), "uid": 1, "company_ids": [1], "company_id": 1}
