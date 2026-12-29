# SPDX-License-Identifier: Apache-2.0
"""*Rights of a user*: what somebody may do with a model or one of its records, and which access
rule says so, so that "why can't they see it" has an answer in the client."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.addons.base.models.sys_access import OPERATION_LETTERS, _models
from modora.exceptions import AccessError
from modora.orm import api, fields, models
from modora.orm.domains import And, parse
from modora.tools.expr import safe_eval

ADMIN = "base.group_admin"
MAX_RULES = 12  # rules named one by one


class AuthRights(models.TransientModel):
    _name = "auth.rights"
    _description = "Rights of a User"
    _rec_name = "model"

    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              default=lambda self: self.env.user)  # fmt: skip
    model = fields.Selection(_models, "Records", required=True, default="auth.user")
    res_id = fields.Integer("Record id", help="One record, as its details show it. Empty: the "
                            "model as a whole.")  # fmt: skip
    record_name = fields.Char("Record", compute="_compute_rights")
    may_read = fields.Text("Read", compute="_compute_rights")
    may_create = fields.Text("Create", compute="_compute_rights")
    may_write = fields.Text("Change", compute="_compute_rights")
    may_unlink = fields.Text("Delete", compute="_compute_rights")
    hidden = fields.Text("Fields kept from them", compute="_compute_rights")

    @api.depends("user_id", "model", "res_id")
    def _compute_rights(self) -> None:
        if not self.env.su and not self.env.user.has_group(ADMIN):
            raise AccessError(_("Only administrators see the rights of others."))
        for rights in self:
            known = bool(rights.user_id and rights.model in self.env.registry)
            found = rights._explain() if known else {}
            for name in ("record_name", "may_read", "may_create", "may_write", "may_unlink",
                         "hidden"):  # fmt: skip
                rights[name] = found.get(name) or False

    @api.private
    def _explain(self) -> dict[str, str]:
        """The answers, one text per operation."""
        self.ensure_one()
        user = self.user_id.sudo()
        model = self.env[self.model].sudo().with_context(active_test=False)
        record = model.browse(self.res_id).exists() if self.res_id else model.browse([])
        if self.res_id and not record:
            return {"record_name": "There is no such record."}
        found = {"record_name": record.display_name if record else ""}
        rules = self.env["sys.access"].sudo().search([("model", "=", self.model)])
        for operation in OPERATION_LETTERS:
            found[f"may_{operation}"] = self._operation(user, record or model, rules, operation)
        theirs = self.env[self.model].with_user(user)
        kept = [
            f"{field.string} ({field.groups})" for field in model._fields.values()
            if field.groups and not field.private and not theirs._user_in_groups(field.groups)
        ]  # fmt: skip
        found["hidden"] = ", ".join(kept)
        return found

    @api.private
    def _operation(self, user: Any, record: Any, rules: Any, operation: str) -> str:
        letter = OPERATION_LETTERS[operation]
        about = [rule for rule in rules if letter in (rule.operations or "")]
        if not about:
            return "No. No access rule allows it to anybody."
        theirs = record.sudo(False).with_user(user)
        try:  # the answer the server gives, whatever is said about it below
            theirs.check_access(operation)
            allowed = True
        except AccessError:
            allowed = False
        groups = self.env["sys.access"].sudo()._user_group_ids(user.id)
        mine = [rule for rule in about if not rule.group_id or rule.group_id.id in groups]
        if not mine:
            names = ", ".join(sorted({rule.group_id.full_name for rule in about}))
            return _("No. {name} is in none of the groups that may: {groups}.",
                     name=user.name, groups=names)  # fmt: skip
        lines = []
        for rule in mine[:MAX_RULES]:
            reach = self._reach(user, record, rule)
            lines.append(f"• {rule.name}, {self._through(user, rule.group_id)}: {reach}")
        if len(mine) > MAX_RULES:
            lines.append("• " + _("and {count} more rules", count=len(mine) - MAX_RULES))
        if allowed and not record and all(rule.domain for rule in mine):
            head = _("Yes, for some records:")
        elif allowed:
            head = _("Yes:")
        else:
            head = _("No: none of these rules is for this record.") if record else _("No:")
        return "\n".join([head, *lines])

    @api.private
    def _through(self, user: Any, group: Any) -> str:
        """How ``user`` comes to be in ``group``."""
        if not group:
            return _("for every user")
        if group in user.group_ids:
            return _("for the group {group}", group=group.full_name)
        implied = self.env["sys.access"].sudo()._snapshot().implied
        by = [one.full_name for one in user.group_ids if group.id in implied.get(one.id, ())]
        return _("for the group {group} (part of {groups})",
                 group=group.full_name, groups=", ".join(sorted(by)))  # fmt: skip

    @api.private
    def _reach(self, user: Any, record: Any, rule: Any) -> str:
        if not rule.domain:
            return _("every record")
        text = _("only {domain}", domain=rule.domain.strip())
        if not record:
            return text
        node = parse(safe_eval(rule.domain, rule._eval_names(user.id)))
        inside = record.search_count(And((parse([("id", "=", record.id)]), node)))
        return f"{text}, which {'this record is' if inside else 'this record is not'}"

    @view(id="rights_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("user_id"), name="who"),
                    ui.group(ui.field("model"), ui.field("res_id"),
                             ui.field("record_name", invisible="not record_name"), name="what"),
                ),
                ui.group(ui.field("may_read"), ui.field("may_create"), ui.field("may_write"),
                         ui.field("may_unlink"), ui.field("hidden", invisible="not hidden"),
                         string="What they may do", name="rights"),
            ),
        )  # fmt: skip
