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

import threading
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from modora.addons.base.models.sys_audit import audit
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.orm.domains import Node, parse
from modora.orm.models import any_of
from modora.tools.expr import ExpressionError, safe_eval

OPERATION_LETTERS = {"create": "c", "read": "r", "write": "u", "unlink": "d"}
_SNAPSHOT = "access.snapshot"
_STAMP_ID = 2  # row of sys_registry_signal counting access changes (1: the registry sequence)
_SIGNAL = sa.table(
    "sys_registry_signal", sa.column("id", sa.Integer), sa.column("sequence", sa.Integer)
)


@dataclass
class AccessSnapshot:
    """The access rules and group memberships of a database, as of one access stamp.

    Kept per registry and shared by the transactions of a process: a transaction reads the
    stamp (one small query) and reuses the snapshot while it is current, instead of reading
    the rules and walking the implied groups again. Creating, changing or deleting rules,
    groups or users bumps the stamp when the transaction commits (and that transaction itself
    reads what it changed), so every process reloads the snapshot.
    """

    rules: dict[str, list[tuple[int | None, str, str | None]]]
    implied: dict[int, frozenset[int]]
    users: dict[int, frozenset[int]] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


def _has_stamp(env: Any) -> bool:
    """Whether the database keeps an access stamp (registries built by the module loader do;
    a bare test registry does not, and then nothing is shared between transactions)."""
    cache = env.registry.cache
    found = cache.get("access.has_stamp")
    if found is None:
        found = cache["access.has_stamp"] = sa.inspect(env.cr.connection).has_table(
            "sys_registry_signal"
        )
    return bool(found)


def read_stamp(cr: Any) -> int:
    """The database's access stamp (0 before the first change)."""
    signals = getattr(cr, "signals", None)
    if signals is not None:  # read with the registry sequence at the start of the request
        return signals.get(_STAMP_ID, 0)
    value = cr.execute(sa.select(_SIGNAL.c.sequence).where(_SIGNAL.c.id == _STAMP_ID)).scalar()
    return int(value or 0)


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

    # ------------------------------------------------------------ snapshot
    @api.private
    def _snapshot(self) -> AccessSnapshot:
        """The current access snapshot (see :class:`AccessSnapshot`)."""
        tx = self.env.transaction.access_cache
        found = tx.get(("snapshot",))
        if found is not None:
            return found
        registry = self.env.registry
        if tx.get(("access_changed",)) or not _has_stamp(self.env):
            snapshot = self._load_snapshot()  # what this transaction sees
        else:
            stamp = read_stamp(self.env.cr)
            cached = registry.cache.get(_SNAPSHOT)
            if cached is not None and cached[0] == stamp:
                snapshot = cached[1]
            else:
                snapshot = self._load_snapshot()
                registry.cache[_SNAPSHOT] = (stamp, snapshot)
        tx[("snapshot",)] = snapshot
        return snapshot

    @api.private
    def _load_snapshot(self) -> AccessSnapshot:
        rows = self.sudo().search_read([], ["model", "group_id", "operations", "domain"])
        rules: dict[str, list[tuple[int | None, str, str | None]]] = {}
        for row in rows:
            rules.setdefault(row["model"], []).append(
                (row["group_id"] or None, row["operations"] or "", row["domain"] or None)
            )
        implied_field = self.env["auth.group"]._fields["implied_ids"]
        relation = self.env.registry.relation_tables[implied_field.relation]
        edges: dict[int, set[int]] = {}
        stmt = sa.select(relation.c[implied_field.column1], relation.c[implied_field.column2])
        pairs: Any = self.env.cr.execute(stmt).all()
        for group_id, implied_id in pairs:
            edges.setdefault(group_id, set()).add(implied_id)
        closure: dict[int, frozenset[int]] = {}
        for start in edges:
            seen, todo = {start}, [start]
            while todo:
                for nxt in edges.get(todo.pop(), ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        todo.append(nxt)
            closure[start] = frozenset(seen)
        return AccessSnapshot(rules, closure)

    @api.private
    def _access_changed(self) -> None:
        """Rules, groups or memberships changed: this transaction reads them afresh, and the
        stamp is bumped at commit so every process reloads its snapshot."""
        cr = self.env.cr
        tx = self.env.transaction.access_cache
        tx.clear()
        tx[("access_changed",)] = True
        self.env.registry.cache.pop(_SNAPSHOT, None)
        if _has_stamp(self.env) and not cr.precommit.data.get(_SNAPSHOT):
            cr.precommit.data[_SNAPSHOT] = True
            registry = self.env.registry

            def bump() -> None:
                stmt = (
                    sa.update(_SIGNAL)
                    .where(_SIGNAL.c.id == _STAMP_ID)
                    .values(sequence=_SIGNAL.c.sequence + 1)
                )
                if cr.execute(stmt).rowcount == 0:  # type: ignore[attr-defined]
                    cr.execute(sa.insert(_SIGNAL).values(id=_STAMP_ID, sequence=1))
                registry.cache.pop(_SNAPSHOT, None)

            cr.precommit.add(bump)

    def create(self, vals_list: Any) -> Any:  # type: ignore[override]
        records = super().create(vals_list)
        self._access_changed()
        records._audit_rules("Created", {})
        return records

    def write(self, vals: Any) -> bool:  # type: ignore[override]
        self._access_changed()
        before = {rule.id: rule._audit_values() for rule in self.sudo()}
        result = super().write(vals)
        self._audit_rules("Changed", before)
        return result

    def unlink(self) -> bool:
        self._access_changed()
        audit(self.env, *(
            {"event": "access", "model": self._name, "res_id": rule.id,
             "description": f"Deleted access rule {rule.name!r}", "values": rule._audit_values()}
            for rule in self.sudo()
        ))  # fmt: skip
        return super().unlink()

    @api.private
    def _audit_values(self) -> dict[str, Any]:
        self.ensure_one()
        return {"model": self.model, "group": self.group_id.full_name or None,
                "operations": self.operations, "domain": self.domain or None,
                "active": self.active}  # fmt: skip

    @api.private
    def _audit_rules(self, verb: str, before: dict[int, dict[str, Any]]) -> None:
        rows = []
        for rule in self.sudo():
            new = rule._audit_values()
            old = before.get(rule.id, {})
            changed = {k: {"old": old.get(k), "new": v} for k, v in new.items() if old.get(k) != v}
            if changed:
                rows.append({"event": "access", "model": self._name, "res_id": rule.id,
                             "description": f"{verb} access rule {rule.name!r}",
                             "values": changed})  # fmt: skip
        audit(self.env, *rows)

    @api.private
    def _user_group_ids(self, uid: int) -> set[int]:
        """The user's groups with the groups they imply (from the snapshot)."""
        snapshot = self._snapshot()
        found = snapshot.users.get(uid)
        if found is None:
            user = self.env["auth.user"].sudo().browse(uid).exists()
            direct = user.group_ids.ids if user else []
            found = frozenset().union(*(snapshot.implied.get(g, {g}) for g in direct))
            found = found | frozenset(direct)
            with snapshot.lock:
                snapshot.users[uid] = found
        return set(found)

    @api.private
    def _compute_access(
        self, model_name: str, uid: int, operation: str
    ) -> tuple[bool, Node | None]:
        """(allowed, record rule) for ``uid`` doing ``operation`` on ``model_name``."""
        letter = OPERATION_LETTERS[operation]
        rows = self._snapshot().rules.get(model_name, [])
        groups = self._user_group_ids(uid)
        granting = [
            (group, domain) for group, operations, domain in rows
            if letter in operations and (not group or group in groups)
        ]  # fmt: skip
        if not granting:
            return False, None
        if any(not domain for _group, domain in granting):
            return True, None  # a rule without domain allows every record
        names = self._eval_names(uid)
        nodes = [
            parse(safe_eval(domain, names)) if domain else parse([]) for _group, domain in granting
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
