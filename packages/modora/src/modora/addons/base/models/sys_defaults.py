# SPDX-License-Identifier: Apache-2.0
"""Saved searches and default values (PLAN P11.9).

* ``sys.field_default``: the default value of a field for one user, for a company's users, or
  for everyone. ``default_get`` applies them after the context's ``default_<name>`` keys and
  before the field's own default: the user's own default first, then the company's, then the
  global one. They are read once per process into a snapshot kept behind a stamp
  (``sys_registry_signal`` row 4), bumped when a default changes, so applying them costs no
  query per ``create``.
* ``sys.saved_search``: favourites of an action, personal (``user_id`` set) or shared with
  everyone (``user_id`` empty), with at most one default per user and action (a personal
  default wins over a shared one); ``kind="export"`` rows are saved lists of fields to export.
* ``sys.user_setting``: how a user arranged the client (the columns of a list, the folded
  columns of a board), by name, so it follows them to every browser.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import AccessError, ValidationError
from modora.orm import api, fields, models
from modora.tools import json

_STAMP_ID = 4  # row of sys_registry_signal counting changes of field defaults
_SIGNAL = sa.table(
    "sys_registry_signal", sa.column("id", sa.Integer), sa.column("sequence", sa.Integer)
)
_SNAPSHOT = "field_defaults.snapshot"
_STAMP_MEMO = "field_defaults.stamp"
_LOADING = "module_loading"  # modora.modules.loader.LOADING (data files get no user defaults)

#: Field types a default can be set for from the client.
DEFAULT_TYPES = frozenset(
    {"char", "text", "html", "selection", "integer", "float", "monetary", "boolean", "date",
     "datetime", "many2one"}
)  # fmt: skip

#: Longest ``sys.user_setting`` value, as JSON text.
MAX_SETTING = 20_000


@dataclass
class DefaultsSnapshot:
    """Every field default of a database: ``{model: [(field, value, user id, company id)]}``."""

    rows: dict[str, list[tuple[str, Any, int | None, int | None]]]
    lock: threading.Lock = field(default_factory=threading.Lock)


def _read_stamp(cr: Any) -> int:
    """The defaults stamp: from the signals read at the start of the request, else read once
    per transaction (kept in the pre-commit scratch data, dropped at commit and rollback)."""
    signals = getattr(cr, "signals", None)
    if signals is not None:
        return signals.get(_STAMP_ID, 0)
    memo = cr.precommit.data.get(_STAMP_MEMO)
    if memo is None:
        stmt = sa.select(_SIGNAL.c.sequence).where(_SIGNAL.c.id == _STAMP_ID)
        memo = cr.precommit.data[_STAMP_MEMO] = int(cr.execute(stmt).scalar() or 0)
    return memo


def field_defaults(model: Any) -> dict[str, Any]:
    """The defaults of ``sys.field_default`` that apply to ``model``'s environment (user and
    company), by field name, in write format. Empty while modules load."""
    env = model.env
    if "sys.field_default" not in env.registry or env.context.get(_LOADING):
        return {}
    snapshot = env["sys.field_default"]._snapshot()
    rows = snapshot.rows.get(model._name)
    if not rows:
        return {}
    uid, company = env.uid, env.company.id if env.company else None
    best: dict[str, tuple[int, Any]] = {}
    for name, value, user_id, company_id in rows:
        if user_id is not None and user_id != uid:
            continue
        if company_id is not None and company_id != company:
            continue
        rank = (2 if user_id is not None else 0) + (1 if company_id is not None else 0)
        if name not in best or rank > best[name][0]:
            best[name] = (rank, value)
    result: dict[str, Any] = {}
    for name, (_rank, value) in best.items():
        target = model._fields.get(name)
        if target is None or target.type not in DEFAULT_TYPES:
            continue  # the field went away with its module
        result[name] = value
    relational = {n: v for n, v in result.items() if model._fields[n].type == "many2one" and v}
    for name, value in relational.items():  # a default pointing to a deleted record is dropped
        comodel = env[model._fields[name].comodel_name].sudo()
        if not comodel.browse(value).exists():
            result.pop(name)
    return result


def _json_value(target: Any, value: Any, record: Any) -> Any:
    """``value`` (write format) as a JSON value of field ``target``."""
    if value is None or value is False:
        return False
    if target.type == "many2one":
        if isinstance(value, dict):
            value = value.get("id")
        if isinstance(value, list | tuple):
            value = value[0] if value else False
        if hasattr(value, "id"):
            value = value.id
        if not isinstance(value, int):
            raise ValidationError(
                _("{target}: a default must be a record id.", target=target.string)
            )
        return value
    cached = target.convert_to_cache(value, record)
    if isinstance(cached, datetime):
        return cached.isoformat(sep=" ")
    if isinstance(cached, date):
        return cached.isoformat()
    return cached


class SysFieldDefault(models.Model):
    _name = "sys.field_default"
    _description = "Default Value"
    _order = "model, field_name, id"

    model = fields.Char(required=True, index=True)
    field_name = fields.Char(string="Field", required=True)
    value = fields.Json(help="The default, in the format create() takes (ids for relations).")
    user_id = fields.Many2one(
        "auth.user", ondelete="cascade", index=True, help="Empty: for every user."
    )
    company_id = fields.Many2one("org.company", ondelete="cascade", help="Empty: in every company.")

    @api.constrains("model", "field_name")
    def _check_field(self) -> None:
        for row in self:
            if row.model not in self.env.registry:
                raise ValidationError(_("Unknown model {model!r}.", model=row.model))
            target = self.env[row.model]._fields.get(row.field_name)
            if target is None or target.type not in DEFAULT_TYPES or not target.saved:
                raise ValidationError(
                    _(
                        "{model}.{field_name} cannot have a default value.",
                        model=row.model,
                        field_name=row.field_name,
                    )
                )
            if not target.entered or target.private:
                raise ValidationError(
                    _(
                        "{model}.{field_name} is set by the server.",
                        model=row.model,
                        field_name=row.field_name,
                    )
                )

    # the snapshot of every process must reload: bump the stamp at commit
    def create(self, vals_list: Any) -> Any:
        rows = super().create(vals_list)
        self._defaults_changed()
        return rows

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        self._defaults_changed()
        return result

    def unlink(self) -> bool:
        result = super().unlink()
        self._defaults_changed()
        return result

    @api.private
    def _defaults_changed(self) -> None:
        from modora.addons.base.models.sys_access import _has_stamp

        cr = self.env.cr
        tx = self.env.transaction.access_cache
        tx.pop(("field_defaults",), None)
        tx[("field_defaults_changed",)] = True
        registry = self.env.registry
        registry.cache.pop(_SNAPSHOT, None)
        if not _has_stamp(self.env) or cr.precommit.data.get(_SNAPSHOT):
            return
        cr.precommit.data[_SNAPSHOT] = True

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

    @api.private
    def _snapshot(self) -> DefaultsSnapshot:
        """Every default, read once per stamp and process (see the module docstring)."""
        from modora.addons.base.models.sys_access import _has_stamp

        tx = self.env.transaction.access_cache
        found = tx.get(("field_defaults",))
        if found is not None:
            return found
        registry = self.env.registry
        if tx.get(("field_defaults_changed",)) or not _has_stamp(self.env):
            snapshot = self._load_snapshot()  # what this transaction sees
        else:
            stamp = _read_stamp(self.env.cr)
            cached = registry.cache.get(_SNAPSHOT)
            if cached is not None and cached[0] == stamp:
                snapshot = cached[1]
            else:
                snapshot = self._load_snapshot()
                registry.cache[_SNAPSHOT] = (stamp, snapshot)
        tx[("field_defaults",)] = snapshot
        return snapshot

    @api.private
    def _load_snapshot(self) -> DefaultsSnapshot:
        table = self._sa_table
        stmt = sa.select(
            table.c.model, table.c.field_name, table.c.value, table.c.user_id, table.c.company_id
        )
        rows: dict[str, list[tuple[str, Any, int | None, int | None]]] = {}
        value_field = self._fields["value"]
        for row in self.env.cr.execute(stmt).all():
            value = value_field.convert_from_column(row.value)
            rows.setdefault(row.model, []).append(
                (row.field_name, value, row.user_id, row.company_id)
            )
        return DefaultsSnapshot(rows)

    # ------------------------------------------------------------ client API
    @api.model
    @api.tool(confirm=True, listed=True)
    def set_default(self, model: str, field_name: str, value: Any, scope: str = "user") -> bool:
        """Make ``value`` the default of ``model.field_name`` for the current user
        (``scope="user"``), the users of the current company (``"company"``) or everyone
        (``"all"``; both administrators only). ``False``/``None`` removes that default."""
        if scope not in ("user", "company", "all"):
            raise ValueError("scope is 'user', 'company' or 'all'")
        if scope != "user" and not (self.env.su or self.env.user.has_group("base.group_admin")):
            raise AccessError(_("Only administrators set defaults for other users."))
        if model not in self.env.registry:
            raise ValidationError(_("Unknown model {model!r}.", model=model))
        records = self.env[model]
        records.check_access("create")
        target = records._fields.get(field_name)
        if target is None or target.type not in DEFAULT_TYPES:
            raise ValidationError(
                _(
                    "{model}.{field_name} cannot have a default value.",
                    model=model,
                    field_name=field_name,
                )
            )
        user_id = self.env.uid if scope == "user" else None
        company_id = self.env.company.id if scope == "company" else None
        su = self.sudo()
        existing = su.search([
            ("model", "=", model), ("field_name", "=", field_name),
            ("user_id", "=", user_id or False), ("company_id", "=", company_id or False),
        ])  # fmt: skip
        stored = _json_value(target, value, records)
        if stored is False and target.type != "boolean":
            existing.unlink()
            return True
        if existing:
            existing.write({"value": stored})
        else:
            su.create({"model": model, "field_name": field_name, "value": stored,
                       "user_id": user_id, "company_id": company_id})  # fmt: skip
        return True

    @api.model
    @api.tool(confirm=True, listed=True)
    def clear_default(self, model: str, field_name: str, scope: str = "user") -> bool:
        """Remove the default ``set_default`` would set with the same ``scope``."""
        return self.set_default(model, field_name, None, scope)

    @view(id="field_default_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("model"), ui.field("field_name"), ui.field("value"), ui.field("user_id"),
            ui.field("company_id"),
        )  # fmt: skip


class SysSavedSearch(models.Model):
    _name = "sys.saved_search"
    _description = "Saved Search"
    _order = "sequence, name, id"

    name = fields.Char(required=True)
    kind = fields.Selection(
        [("search", "Search"), ("export", "Export fields")], default="search", required=True
    )
    model = fields.Char(required=True, index=True)
    action_id = fields.Many2one(
        "sys.action", ondelete="cascade", help="The action the search belongs to (any action of "
        "the model when empty)."
    )  # fmt: skip
    user_id = fields.Many2one(
        "auth.user", ondelete="cascade", index=True, default=lambda self: self.env.uid,
        help="Empty: shared with every user.",
    )  # fmt: skip
    domain = fields.Json(help="The search's domain.")
    group_by = fields.Json(help="Fields to group by, in order.")
    context = fields.Json(help="Context keys of the search.")
    field_names = fields.Json(string="Fields", help="Export lists: the fields to export.")
    is_default = fields.Boolean(
        string="Default", help="Applied when the action opens (one per user and action)."
    )
    sequence = fields.Integer(default=10)

    @api.constrains("user_id", "kind")
    def _check_shared(self) -> None:
        if self.env.su or self.env.user.has_group("base.group_admin"):
            return
        for row in self:
            if row.user_id.id != self.env.uid:
                raise AccessError(_("Only administrators share saved searches."))

    def create(self, vals_list: Any) -> Any:
        rows = super().create(vals_list)
        rows.filtered("is_default")._unset_other_defaults()
        return rows

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        if vals.get("is_default") or {"user_id", "action_id", "model"} & set(vals):
            self.filtered("is_default")._unset_other_defaults()
        return result

    @api.private
    def _unset_other_defaults(self) -> None:
        """Keep one default per user (or shared) and action: these ones."""
        for row in self:
            others = self.sudo().search([
                ("id", "!=", row.id), ("is_default", "=", True), ("kind", "=", row.kind),
                ("model", "=", row.model), ("action_id", "=", row.action_id.id or False),
                ("user_id", "=", row.user_id.id or False),
            ])  # fmt: skip
            if others:
                others.write({"is_default": False})

    @api.model
    @api.readonly
    def get_saved(self, model: str, action_id: int | None = None, kind: str = "search") -> Any:
        """The saved searches (or export lists) of ``model`` the user sees, for ``action_id``
        (and those of no action): personal ones first, the default marked."""
        rows = self.search_read(
            [("model", "=", model), ("kind", "=", kind),
             ("action_id", "in", [action_id or False, False]),
             "|", ("user_id", "=", self.env.uid), ("user_id", "=", False)],
            ["name", "action_id", "user_id", "domain", "group_by", "context", "field_names",
             "is_default"],
        )  # fmt: skip
        rows.sort(key=lambda row: (not row["user_id"], 0))
        default = next((row for row in rows if row["is_default"] and row["user_id"]), None)
        default = default or next((row for row in rows if row["is_default"]), None)
        for row in rows:
            row["shared"] = not row.pop("user_id")
            row["is_default"] = row is default
        return rows

    @view(id="saved_search_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("kind"), ui.field("model"), ui.field("action_id"),
            ui.field("user_id"), ui.field("is_default"),
        )  # fmt: skip

    @view(id="saved_search_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("kind"), ui.field("model"),
                             ui.field("action_id"), name="main"),
                    ui.group(ui.field("user_id"), ui.field("is_default"), ui.field("sequence"),
                             name="sharing"),
                ),
                ui.group(ui.field("domain"), ui.field("group_by"), ui.field("context"),
                         ui.field("field_names"), name="content"),
            )
        )  # fmt: skip


class SysUserSetting(models.Model):
    _name = "sys.user_setting"
    _description = "User Setting"
    _order = "name, id"

    name = fields.Char(required=True, help="What it is about, e.g. `columns:shop.order:12`.")
    user_id = fields.Many2one(
        "auth.user", ondelete="cascade", required=True, default=lambda self: self.env.uid
    )
    value = fields.Json()

    _user_name_unique = models.UniqueIndex("user_id", "name")

    @api.model
    @api.readonly
    def get_mine(self) -> dict[str, Any]:
        """The current user's settings, by name."""
        rows = self.sudo().search([("user_id", "=", self.env.uid)])
        return {row.name: row.value for row in rows}

    @api.model
    def set_mine(self, name: str, value: Any) -> bool:
        """Keep ``value`` (JSON) as the current user's setting ``name``; ``None`` forgets it."""
        if not isinstance(name, str) or not name or len(name) > 200:
            raise ValidationError(_("A setting's name has 1 to 200 characters."))
        if len(json.dumps(value)) > MAX_SETTING:
            raise ValidationError(_("This setting is too large."))
        # its own rows only, whatever the user's rights on the model
        own = self.sudo()
        row = own.search([("user_id", "=", self.env.uid), ("name", "=", name)], limit=1)
        if value is None:
            row.unlink()
        elif row:
            row.write({"value": value})
        else:
            own.create({"name": name, "user_id": self.env.uid, "value": value})
        return True
