# SPDX-License-Identifier: Apache-2.0
"""Custom fields defined by administrators (ARCHITECTURE §6.7, :mod:`modora.orm.custom_fields`).

A row adds a typed field to a model that opts in (``_custom_fields = True``); its values live
in the model's ``custom`` JSON column, so adding, changing or removing one runs no DDL on the
table and rebuilds no registry: the transaction installs the new definitions in its registry at
once, and other processes do on their next request (a stamp bumped at commit). A field with a
formula is computed; for large tables a job goes through the records. Marking a field indexed or
unique creates an index on its values. Deleting a field removes its values.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import api, fields, formulas, models
from modora.orm import custom_fields as cf
from modora.tools.i18n import registry_catalog

KINDS = [
    ("char", "Text"),
    ("text", "Long text"),
    ("html", "Formatted text"),
    ("integer", "Whole number"),
    ("number", "Number"),
    ("monetary", "Amount"),
    ("boolean", "Yes/No"),
    ("selection", "Selection"),
    ("date", "Date"),
    ("datetime", "Date and time"),
    ("email", "Email address"),
    ("phone", "Phone number"),
    ("url", "Web address"),
    ("binary", "File"),
    ("image", "Picture"),
    ("many2one", "Link to a record"),
    ("many2many", "Links to several records"),
    ("one2many", "Records that link here"),
    ("related", "Field of a linked record"),
]
AT_ONCE = 1000
"""Records whose formula is computed while the field is saved; for more, jobs do it."""
BATCH = 5000
"""Records one job computes a formula for, before it queues the next."""

_FIXED = ("model_id", "model", "name", "field_type", "relation_id", "relation", "inverse_name",
          "related")  # fmt: skip
_LINKS = (("model_id", "model"), ("relation_id", "relation"))
"""The links to a model, each with the field that keeps its technical name."""
_PROGRESS = frozenset({"calculating", "calculation"})
SETTINGS = (
    "string", "field_type", "help", "selection", "relation", "inverse_name", "related",
    "currency_field", "formula", "live", "required", "readonly", "unique", "default_value",
    "group_ids",
)  # fmt: skip
"""What people say about a new field, besides its model and its technical name."""


def _one_of(kinds: Iterable[str]) -> str:
    return f"field_type in [{', '.join(map(repr, sorted(kinds)))}]"


_BY_FORMULA = f"(by_formula and {_one_of(cf.FORMULA_KINDS)})"
"""It is computed; the switch may still be on from another type."""
_ENTERED = f"field_type in ['related', 'one2many'] or {_BY_FORMULA}"

_NO_HELP = (
    f"not model or not ({_BY_FORMULA} or field_type == 'related' or {_one_of(cf.DEFAULT_KINDS)})"
)
"""Neither a formula nor a default value is written for the field."""


def _is(*kinds: str) -> str:
    """The condition that the field is of none of ``kinds`` (for ``invisible``)."""
    return _one_of(kinds).replace(" in ", " not in ", 1)


class SysCustomField(models.Model):
    _name = "sys.custom_field"
    _description = "Custom Field"
    _order = "model, sequence, id"
    _rec_name = "string"

    model_id = fields.Many2one(
        "sys.model", ondelete="set null", index=True, default=lambda self: self._default_model(),
        help="The records that get the field.",
    )  # fmt: skip
    model = fields.Char(
        "Model name", required=True, index=True, help="The technical name of the model. It stays "
        "when the module of the model is uninstalled, and the field is back when it is again."
    )  # fmt: skip
    string = fields.Char("Label", required=True)
    name = fields.Char(
        "Technical name", help="Lowercase letters, digits and underscores; custom_ is put before "
        "it. Set from the label when empty. It cannot change later.",
    )  # fmt: skip
    field_type = fields.Selection(KINDS, string="Type", required=True, default="char")
    help = fields.Text("Tooltip")
    selection = fields.Text(
        "Options", help="Selection fields: one option per line, 'value: Label' or 'Label'."
    )
    relation_id = fields.Many2one(
        "sys.model", string="Linked model", ondelete="set null", index=True,
        help="The records the field links to.",
    )  # fmt: skip
    relation = fields.Char("Linked model name", help="The technical name of the linked model.")
    inverse_name = fields.Char(
        "Linked by", help="The field of the linked model that points to these records."
    )
    related = fields.Char(
        "Field to show", help="The way to it through the links, such as customer_id.email."
    )
    currency_field = fields.Char(
        "Currency", help="The field with the currency the amount is rounded to. Empty: the "
        "currency of the record, else that of the company.",
    )  # fmt: skip
    by_formula = fields.Boolean(
        "Computed by a formula", compute="_compute_by_formula", readonly=False,
        help="The value is worked out from other fields, and nobody enters it.",
    )  # fmt: skip
    may_compute = fields.Boolean(compute="_compute_by_formula")
    formula = fields.Text(
        help="Computes the value, for example sum(line_ids.quantity) * 2. Such a field cannot be "
        "edited."
    )
    live = fields.Boolean(
        "Compute when read", help="The value is always that of the moment, so the formula may use "
        "today. Records cannot be filtered or grouped by it.",
    )  # fmt: skip
    required = fields.Boolean(help="People cannot save a record without it.")
    readonly = fields.Boolean("Read-only", help="Shown, but not edited in forms and lists.")
    unique = fields.Boolean(help="Two records cannot have the same value.")
    default_value = fields.Char(
        "Default",
        help="The value of new records, such as 20, yes or 2026-12-31, or a formula: "
        "today, now(), today + 30, add_months(today, 1). In a text, a formula begins with =.",
    )
    group_ids = fields.Many2many(
        "auth.group", relation="sys_custom_field_group_rel", column1="field_id",
        column2="group_id", string="Visible to", help="Only these groups see it. Empty: everyone.",
    )  # fmt: skip
    indexed = fields.Boolean(
        help="Faster filters and sorting on large tables (an index on PostgreSQL)."
    )
    sequence = fields.Integer(default=10)
    calculating = fields.Boolean(
        "Being computed", readonly=True, copy=False,
        help="A job is going through the records; those not done yet are empty or as they were.",
    )  # fmt: skip
    calculation = fields.Integer(readonly=True, copy=False, private=True)
    problem = fields.Char("Does not work", compute="_compute_problem")

    _name_unique = models.UniqueIndex(
        "model", "name", message="A model has one custom field of each name."
    )

    def _default_model(self) -> Any:
        """The model *Add a field* was chosen on (a ``sys.model`` id in the context)."""
        chosen = self.env.context.get("field_of_model")
        if not isinstance(chosen, int):
            return None
        model = self.env["sys.model"].browse(chosen).exists()
        return model if cf.takes_fields(self.env.registry, model.name) else None

    @api.onchange("model_id")
    def _onchange_model(self) -> None:
        self.model = self.model_id.name

    @api.onchange("relation_id")
    def _onchange_relation(self) -> None:
        self.relation = self.relation_id.name

    @api.private
    def _name_models(self, vals_list: list[dict[str, Any]]) -> None:
        """Say in ``vals_list`` both the links to the models and their names, given one of
        the two."""
        registry, models = self.env.registry, self.env["sys.model"].sudo()
        for vals in vals_list:
            if not vals.get("model_id") and not vals.get("model"):
                vals["model_id"] = self.default_get(["model_id"]).get("model_id")
        named = {str(vals[name]) for vals in vals_list for _link, name in _LINKS if vals.get(name)}
        ids = {row.name: row.id for row in models.search([("name", "in", sorted(named))])}
        for vals in vals_list:
            for link, name in _LINKS:
                if vals.get(link):
                    vals[link] = getattr(vals[link], "id", vals[link])
                    vals[name] = models.browse(vals[link]).name
                elif vals.get(name):
                    vals[link] = ids.get(vals[name])
            if vals.get("model") and not cf.takes_fields(registry, vals["model"]):
                raise UserError(_("New fields cannot be added to these records."))
            if vals.get("relation") and not cf.takes_links(registry, vals["relation"]):
                raise UserError(_("Custom fields cannot link to these records."))

    @api.model
    @api.private
    def _linkable(self) -> list[list[str]]:
        """``[[name, label]]`` of the models a field may link to, by label."""
        registry = self.env.registry
        terms = registry_catalog(registry, self.env.lang)
        found = [
            [name, terms.get(cls._description or "", cls._description or name)]
            for name, cls in registry.models.items() if cf.takes_links(registry, name)
        ]  # fmt: skip
        return sorted(found, key=lambda row: row[1].lower())

    @api.private
    def _link_models(self) -> None:
        """Link the fields to their models by name: the loader does when the models change, as
        those of an uninstalled module are gone, and new ones when it is installed again."""
        self.flush_model()
        table, models = self._sa_table, self.env["sys.model"]._sa_table
        for link, name in _LINKS:
            found = sa.select(models.c.id).where(models.c.name == table.c[name]).scalar_subquery()
            changed = table.c[link].is_distinct_from(found)
            self.env.cr.execute(sa.update(table).where(changed).values({link: found}))
        self.invalidate_model()

    def _compute_by_formula(self) -> None:
        """Whether the field has a formula, which people say before they write it (so it does
        not depend on it), and whether it may have one: not when it holds what they entered."""
        for row in self:
            row.by_formula = bool(row.formula)
            [id_] = row._ids
            made = getattr(id_, "origin", id_)  # the field a form is open on
            row.may_compute = not made or bool(row.formula or row.sudo().calculation)

    @api.private
    def _settle_formula(self, vals: dict[str, Any]) -> None:
        """Take what people say about a formula out of ``vals``: without one, it goes."""
        if "by_formula" not in vals:
            return
        kind = vals.get("field_type") or self.field_type or "char"
        if not vals.pop("by_formula") or kind not in cf.FORMULA_KINDS:
            vals["formula"] = False
        elif not str(vals.get("formula") or self.formula or "").strip():
            raise ValidationError(_("Write the formula."))

    @api.depends("model", "name")
    def _compute_problem(self) -> None:
        """Why the field does not work any more: what it needs went with a module."""
        built = self.env.registry.custom.built
        for row in self:
            found = built.get((row.model or "", row.name or ""))
            row.problem = found.problem if found is not None else None

    @api.constrains("name", "field_type", "selection", "unique", "formula")
    def _check_definition(self) -> None:
        for row in self:
            if not cf.valid_name(row.name or ""):
                raise ValidationError(_("Custom field name {row!r}: use custom_ followed by lowercase letters, digits and underscores.", row=row.name))  # fmt: skip
            target = self.env.registry[row.model]
            existing = target._fields.get(row.name)
            if existing is not None and not existing.custom:
                raise ValidationError(
                    _("{model} already has a field {row}.", model=row.model, row=row.name)
                )
            if row.field_type == "selection" and not cf.parse_selection(row.selection or ""):
                raise ValidationError(_("Custom field {row}: give the options.", row=row.string))
            if row.unique and (row.field_type not in cf.UNIQUE_KINDS or row.formula):
                raise ValidationError(
                    _("Custom field {row}: this kind cannot be unique.", row=row.string)
                )

    # ------------------------------------------------------------ changes
    @api.private
    def _name_for(self, label: str) -> str:
        """The technical name made from a label, or from a name without ``custom_``."""
        slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
        if not slug[:1].isalpha():
            slug = f"field_{slug}".strip("_")  # a label in another script, or a number
        return f"{cf.PREFIX}{slug}"[:63]

    @api.private
    def _clear_unused(self, vals: dict[str, Any], kind: str | None) -> None:
        """Drop from ``vals`` what a field of this kind does not have."""
        formula = bool(vals.get("formula")) and kind in cf.FORMULA_KINDS
        unused = {
            "selection": kind != "selection",
            "relation_id": kind not in cf.RELATIONS,
            "relation": kind not in cf.RELATIONS,
            "inverse_name": kind != "one2many",
            "related": kind != "related",
            "currency_field": kind != "monetary",
            "formula": not formula,
            "live": not formula and kind != "related",
            "required": formula or kind in ("one2many", "related", "boolean"),
            "readonly": formula or kind in ("one2many", "related"),
            "default_value": formula or kind not in cf.DEFAULT_KINDS,
            "indexed": kind not in cf.INDEXED_KINDS and kind != "related",
        }
        for name, unwanted in unused.items():
            if unwanted and name in vals:
                vals[name] = False

    def create(self, vals_list: Any) -> Any:
        for vals in vals_list:
            name = str(vals.get("name") or vals.get("string") or "").strip()
            if name and not (vals.get("name") and name.startswith(cf.PREFIX)):
                name = self._name_for(name)
            if name:
                vals["name"] = name
            self._settle_formula(vals)
            self._clear_unused(vals, vals.get("field_type") or "char")
        self._name_models(vals_list)
        rows = super().create(vals_list)
        rows._check_author()
        rows._changed(indexes=rows.filtered("indexed"), unique=rows.filtered("unique"))
        rows._calculate()
        return rows

    def write(self, vals: Any) -> bool:
        if _PROGRESS.issuperset(vals):  # the jobs tell how far they are
            return super().write(vals)
        vals = dict(vals)
        for row in self[:1]:
            row._settle_formula(vals)
        fixed = [key for key in _FIXED if key in vals]
        for row in self:
            if any(
                getattr(vals[key] or None, "id", vals[key] or None)
                != getattr(row[key] or None, "id", row[key] or None)
                for key in fixed
            ):
                raise ValidationError(_("Custom field {row}: its model, name, type and linked model cannot change.", row=row.string))  # fmt: skip
            if vals.get("formula") and not row.formula and not row.calculation:
                raise ValidationError(_("Custom field {row}: it holds values people entered. Make a new field for the formula.", row=row.string))  # fmt: skip
        before = {row.id: (row.formula, row.live, row.indexed, row.unique) for row in self}
        result = super().write(vals)
        if "formula" in vals:
            self._check_author()
        none = self.browse()
        changed: dict[str, Any] = {"index": none, "drop": none, "unique": none, "free": none}
        again = none
        for row in self:
            formula, live, indexed, unique = before[row.id]
            stored = not row.live
            if row.indexed and stored and not (indexed and not live):
                changed["index"] |= row
            elif indexed and not live and not (row.indexed and stored):
                changed["drop"] |= row
            if row.unique and not unique:
                changed["unique"] |= row
            elif unique and not row.unique:
                changed["free"] |= row
            if row.formula != formula or live != row.live:
                again |= row
        self._changed(indexes=changed["index"], dropped=changed["drop"], unique=changed["unique"],
                      freed=changed["free"])  # fmt: skip
        for row in again.filtered("live"):
            self.env[row.model].flush_model()
            cf.strip_values(self.env[row.model], [row.name])
            self.env[row.model].invalidate_model()
        again._calculate()
        return result

    def unlink(self) -> bool:
        registry = self.env.registry
        gone = {(row.model, row.name) for row in self}
        self.flush_model()
        left = [d for d in cf.load(registry, self.env.cr) if d.key not in gone]
        known = registry.custom.built
        labels = {d.key: d.string for d in left}
        users = [
            labels[key] for key, problem in cf.problems(registry, left).items()
            if key in known and known[key].problem != problem
        ]  # fmt: skip
        if users and not self.env.context.get("module_uninstall"):
            raise UserError(
                _(
                    "{fields} would no longer work: it reads what you are deleting. Change or "
                    "delete it first.",
                    fields=", ".join(users),
                )
            )
        by_model: dict[str, list[str]] = {}
        for row in self:
            by_model.setdefault(row.model, []).append(row.name)
        indexed = [(row.model, row.name) for row in self if row.indexed]
        unique = [(row.model, row.name) for row in self if row.unique]
        result = super().unlink()
        for model, names in by_model.items():
            if model in registry:
                self.env[model].flush_model()
                cf.strip_values(self.env[model], names)
                self.env[model].invalidate_model()
                self.env["sys.attachment"].sudo().search(
                    [("res_model", "=", model), ("res_field", "in", names)]
                ).unlink()
        self._changed(dropped_names=indexed, freed_names=unique)
        return result

    @api.private
    def _changed(
        self,
        indexes: Any = (),
        dropped: Any = (),
        unique: Any = (),
        freed: Any = (),
        dropped_names: Sequence[tuple[str, str]] = (),
        freed_names: Sequence[tuple[str, str]] = (),
    ) -> None:
        """Check the definitions, install them in this registry now, and in every process
        after the commit; create or drop the indexes on their values."""
        env = self.env
        cr = env.cr
        self.flush_model()
        registry = env.registry
        env.flush_all()  # results of the fields as they were
        definitions = cf.load(registry, cr)
        problems = cf.problems(registry, definitions)
        for row in self.exists():
            if problem := problems.get((row.model, row.name)):
                raise ValidationError(f"{row.string}: {problem}")
        cf.reload(registry, cr)
        self._drop_indexes([*dropped_names, *((r.model, r.name) for r in dropped)], False)
        self._drop_indexes([*freed_names, *((r.model, r.name) for r in freed)], True)
        for row in unique:
            self._check_repeated(row)
        for rows, only in ((indexes, False), (unique, True)):
            for row in rows:
                model = env[row.model]
                field = model._fields.get(row.name)
                if field is None or not field.keyed:
                    continue
                statement = cf.create_index_statement(model, field, only)
                if statement:
                    cr.execute(sa.text(statement))
        if not cr.precommit.data.get("custom_fields.bump"):
            cr.precommit.data["custom_fields.bump"] = True

            def bump() -> None:
                cf.bump_stamp(cr)
                cf.release(registry)  # now, as a commit that fails runs no hook

            cr.precommit.add(bump)
            cr.postrollback.add(lambda: cf.release(registry))

    @api.private
    def _drop_indexes(self, names: Sequence[tuple[str, str]], unique: bool) -> None:
        for model_name, name in names:
            if model_name in self.env.registry:
                statement = cf.drop_index_statement(self.env[model_name], name, unique)
                if statement:
                    self.env.cr.execute(sa.text(statement))

    @api.private
    def _check_repeated(self, row: Any) -> None:
        model = self.env[row.model]
        model.flush_model()
        found = cf.repeated_values(model, model._fields[row.name])
        if found:
            raise ValidationError(
                _(
                    "{field} cannot be unique: more than one record has {values}.",
                    field=row.string,
                    values=", ".join(str(value) for value in found),
                )
            )

    # ------------------------------------------------------------ formulas
    @api.private
    def _calculate(self) -> None:
        """Compute the stored formulas of these fields for all records: now when they are few,
        else by jobs, 5,000 records each."""
        registry = self.env.registry
        for row in self:
            field = registry[row.model]._fields.get(row.name)
            if field is None or field.formula is None or not field.keyed:
                if row.calculating:
                    row.sudo().write({"calculating": False})
                continue
            number = row.calculation + 1
            table = self.env[row.model]._sa_table
            count = self.env.cr.execute(sa.select(sa.func.count()).select_from(table)).scalar()
            many = (count or 0) > AT_ONCE
            row.sudo().write({"calculation": number, "calculating": many})
            if many:
                row._calculate_later(0, number)
            else:
                row._calculate_batch(0, AT_ONCE)

    @api.private
    def _calculate_later(self, after: int, number: int) -> None:
        name = _("Compute {field} of {model}", field=self.string,
                 model=self.env[self.model]._description)  # fmt: skip
        self.sudo().with_delay(description=name, priority=20)._calculate_from(after, number)

    @api.private
    def _calculate_from(self, after: int, number: int) -> None:
        """(job) Compute the formula for the next records, and queue the rest."""
        row = self.exists()
        if not row or row.calculation != number:
            return  # deleted, or changed since: another job is at it
        last = row._calculate_batch(after, BATCH)
        if last is None:
            row.sudo().write({"calculating": False})
        else:
            row._calculate_later(last, number)

    @api.private
    def _calculate_batch(self, after: int, size: int) -> int | None:
        """Compute the formula for ``size`` records after id ``after``; returns the last id,
        ``None`` when there are no more."""
        model = self.env(su=True)[self.model]
        field = model._fields.get(self.name)
        if field is None or field.formula is None or not field.keyed:
            return None
        table = model._sa_table
        stmt = sa.select(table.c.id).where(table.c.id > after).order_by(table.c.id).limit(size)
        ids = list(self.env.cr.execute(stmt).scalars().all())
        records = model.browse(ids)
        records._mark_to_compute(field, set())
        records._modified([self.name])  # and the formulas that read it
        self.env.flush_all()
        return ids[-1] if len(ids) == size else None

    @api.private
    def _check_author(self) -> None:
        """A field shows what its formula reads to whoever sees the field, so whoever makes it
        must be able to read all of that."""
        if self.env.su:
            return
        self.flush_model()
        registry = self.env.registry
        built = cf.build(registry, cf.load(registry, self.env.cr))
        for row in self:
            field = built[row.model, row.name].made
            if field is not None and (problem := self._unreadable(field)):
                raise AccessError(f"{row.string}: {problem}")

    @api.private
    def _unreadable(self, field: Any) -> str | None:
        """What this user may not read of what ``field`` is computed from."""
        for step in cf.reads(self.env.registry, field):
            model = self.env[step.model_name]
            if not model._access_info("read")[0] or (
                step.groups and not model._user_in_groups(step.groups)
            ):
                return _("You may not read “{field}”, which it uses.", field=step.string)
        return None

    @api.model
    @api.private
    def _new_field(self, model: str, values: dict[str, Any]) -> Any:
        """Make a field of ``model`` from :data:`SETTINGS`, with a technical name that is
        free."""
        if not cf.takes_fields(self.env.registry, model):
            raise UserError(_("New fields cannot be added to these records."))
        if set(values) - set(SETTINGS) or not str(values.get("string") or "").strip():
            raise ValidationError(_("A new field needs a label."))
        base = self._name_for(str(values["string"]))
        name, number = base, 1
        while name in self.env.registry[model]._fields:  # another field with this label
            number += 1
            name = f"{base[:58]}_{number}"
        return self.create({**values, "model": model, "name": name})

    @api.private
    def _check_may_define(self) -> None:
        if not self._access_info("write")[0]:
            raise AccessError(_("Only administrators add custom fields."))

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def formula_help(
        self,
        model: str,
        source: str = "",
        cursor: int | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """What helps to write a formula for ``model``: ``{"start", "items"}`` that may follow
        at ``cursor``, the ``problem`` of the formula as it is, or its ``preview`` on a record
        (``{"record", "name", "value", "kind"}``). ``options``: the ``field_type``, ``relation``
        and ``live`` of the field, the ``record_id`` to show, ``path`` when only the way to a
        field is asked for, and ``default`` when ``source`` is the value of new records."""
        self._check_may_define()
        registry = self.env.registry
        if not cf.takes_fields(registry, model):
            raise UserError(_("New fields cannot be added to these records."))
        options = options or {}
        source = str(source or "")
        found: dict[str, Any] = {"start": 0, "items": [], "problem": None, "preview": None}

        def fields_of(name: str) -> Any:
            return registry[name]._fields

        if options.get("default"):
            return {**found, **self._default_help(model, source, cursor, options)}
        if cursor is not None:
            terms = registry_catalog(registry, self.env.lang)
            found.update(formulas.suggest(source, cursor, model, fields_of, terms))
            if options.get("path"):
                found["items"] = [item for item in found["items"] if item["kind"] == "field"]
        if not source.strip():
            return found
        kind = str(options.get("field_type") or ("related" if options.get("path") else "char"))
        name = str(options.get("name") or "preview")
        name = name if name.startswith(cf.PREFIX) else self._name_for(name)
        definition = cf.Definition(
            model=model, name=name, kind=kind, string=str(options.get("string") or name),
            formula=None if kind == "related" else source,
            related=source if kind == "related" else None,
            relation=options.get("relation") or None, live=bool(options.get("live")),
            selection=cf.parse_selection(str(options.get("selection") or "")),
        )  # fmt: skip
        others = [d for d in cf.load(registry, self.env.cr) if d.key != definition.key]
        built = cf.build(registry, [*others, definition])[definition.key]
        found["problem"] = built.problem or (built.made and self._unreadable(built.made))
        if found["problem"]:
            found["problem"] = str(found["problem"])
        if found["problem"] or built.made is None or built.made.formula is None:
            return found
        records: Any = self.env[model].with_context(active_test=False)
        chosen = options.get("record_id")
        record = records.browse(chosen).exists() if isinstance(chosen, int) else None
        record = record or records.search([], order="id desc", limit=1)
        if record:
            record.check_access("read")
            formula = built.made.formula
            value = formula.evaluate(record.sudo())[0]
            shown = value.display_name if hasattr(value, "_ids") else value
            found["preview"] = {"record": record.id, "name": record.display_name, "value": shown,
                                "kind": formula.kind.name}  # fmt: skip
        return found

    def _default_help(
        self, model: str, source: str, cursor: int | None, options: dict[str, Any]
    ) -> dict[str, Any]:
        """:meth:`formula_help` for a default value; its ``preview`` is what a new record would
        get now, if a formula says it."""
        kind = str(options.get("field_type") or "char")
        if kind not in cf.DEFAULT_KINDS:
            return {}
        choices = cf.parse_selection(str(options.get("selection") or ""))
        found: dict[str, Any] = {}
        formula = source.lstrip().startswith("=")
        if cursor is not None:
            if formula or kind not in cf.TEXT_DEFAULTS:
                found = formulas.suggest(source, cursor, model, lambda _model: {}, {}, alone=True)
            if not formula:
                plain = {"boolean": [("yes", _("Yes")), ("no", _("No"))], "selection": choices}
                typed = source[:cursor].strip().lower()
                values = [
                    {"insert": value, "label": label, "detail": "", "kind": "value"}
                    for value, label in plain.get(kind, ())
                    if typed in value.lower() or typed in label.lower()
                ]
                if values:  # they take the place of all that was typed
                    more = found["items"] if found and not found["start"] else []
                    found = {"start": 0, "items": [*values, *more]}
        if not source.strip():
            return found
        definition = cf.Definition(model=model, name=cf.PREFIX, kind=kind, string="",
                                   default=source, selection=choices)  # fmt: skip
        try:
            given = cf.checked_default(definition)
        except formulas.FormulaError as problem:
            return {**found, "problem": str(problem)}
        if callable(given):
            value = given(self.env[model])
            if kind == "selection":
                value = dict(choices).get(str(value))
            shown = formulas.FIELD_KINDS[cf.KINDS[kind][0].type].name
            found["preview"] = {"record": 0, "name": "", "value": value, "kind": shown}
        return found

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def formula_guide(self, model: str, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """All that may be written in a formula for ``model``: ``{"note", "sections": [{"title",
        "rows": [{"code", "text"}]}]}``, with the fields it may read. ``options``: ``default``
        for the value of new records, which reads no field, with its ``field_type``, and
        ``path`` when only the way to a field is asked for."""
        self._check_may_define()
        registry = self.env.registry
        if not cf.takes_fields(registry, model):
            raise UserError(_("New fields cannot be added to these records."))
        options = options or {}
        if options.get("default"):
            note = _("A value, or a formula. It cannot read other fields, because a new record "
                     "is still empty.")  # fmt: skip
            if options.get("field_type") in cf.TEXT_DEFAULTS:
                note += " " + _("In a text, a formula begins with =, such as {example}.",
                                example="= 'Y' + text(year(today))")  # fmt: skip
            return {"note": note, "sections": formulas.guide(alone=True)}
        rows = formulas.field_rows(
            model, lambda name: registry[name]._fields, registry_catalog(registry, self.env.lang)
        )
        sections = [] if options.get("path") else formulas.guide()
        note = _("A dot after a link leads to the fields of the linked record.")
        return {"note": note, "sections": [*sections, {"title": _("Fields"), "rows": rows}]}

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def fields_for(self, model: str, use: str, relation: str | None = None) -> list[list[str]]:
        """``[[name, label]]`` of the fields a definition may name: ``use`` is ``"inverse"``
        (links of ``relation`` to ``model``) or ``"currency"`` (of ``model``)."""
        self._check_may_define()
        registry = self.env.registry
        terms = registry_catalog(registry, self.env.lang)
        source = (relation if use == "inverse" else model) or ""
        if source not in registry or model not in registry:
            return []
        found = []
        for name, field in registry[source]._fields.items():
            if field.type != "many2one" or field.per_company or field.private:
                continue
            if not (field.column or (field.keyed and field.formula is None)):
                continue
            wanted = (
                field.comodel_name == model if use == "inverse"
                else hasattr(registry[field.comodel_name], "_round_amounts")
            )  # fmt: skip
            if wanted:
                found.append([name, terms.get(field.string, field.string)])
        return found

    # ------------------------------------------------------------ views
    @view(id="custom_field_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("model_id"), ui.field("string"), ui.field("name"), ui.field("field_type"),
            ui.field("model", optional="hide"), ui.field("formula", optional="hide"),
            ui.field("required", optional="hide"), ui.field("indexed", optional="hide"),
            ui.field("problem"),
        )  # fmt: skip

    @view(id="custom_field_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(ui.field("problem", invisible="not problem"),
                         ui.field("calculating", invisible="not calculating"),
                         name="state", invisible="not problem and not calculating"),
                ui.group(
                    ui.group(
                        ui.field("model_id", required=True, readonly="id",
                                 invisible="id and not model_id", options={"no_create": True},
                                 domain="[('takes_custom_fields', '=', True)]"),
                        # of an uninstalled module: its name is all there is
                        ui.field("model", readonly=True, invisible="not id or model_id"),
                        ui.field("string"), ui.field("field_type", readonly="id"),
                        ui.field("relation_id", readonly="id", options={"no_create": True},
                                 invisible=f"{_is(*cf.RELATIONS)} or (id and not relation_id)",
                                 required="field_type in ['many2one', 'many2many', 'one2many']",
                                 domain="[('takes_links', '=', True)]"),
                        ui.field("relation", readonly=True,
                                 invisible=f"{_is(*cf.RELATIONS)} or not id or relation_id"),
                        ui.field("inverse_name", widget="model_field", invisible=_is("one2many"),
                                 options={"use": "inverse"}, readonly="id",
                                 required="field_type == 'one2many'"),
                        ui.field("related", widget="formula", options={"path": True},
                                 invisible=_is("related"), readonly="id",
                                 required="field_type == 'related'"),
                        ui.field("selection", invisible=_is("selection"),
                                 required="field_type == 'selection'",
                                 placeholder="high: High\nlow: Low"),
                        ui.field("currency_field", widget="model_field",
                                 invisible=_is("monetary"), options={"use": "currency"}),
                        ui.field("by_formula",
                                 invisible=f"{_is(*cf.FORMULA_KINDS)} or not may_compute"),
                        ui.field("live", invisible=f"field_type != 'related' and not {_BY_FORMULA}"),
                        name="main",
                    ),
                    ui.group(
                        ui.field("name", placeholder="Set from the label", readonly="id"),
                        ui.field("help"), ui.field("group_ids"), ui.field("sequence"),
                        name="options",
                    ),
                ),
                ui.group(
                    ui.field("formula", widget="formula", required=_BY_FORMULA,
                             placeholder="sum(line_ids.quantity) * 2"),
                    string="Formula", name="formula",
                    invisible=f"not {_BY_FORMULA}",
                ),
                ui.notebook(
                    ui.page(
                        "Rules",
                        ui.group(
                            ui.group(ui.field("default_value", widget="formula",
                                              options={"default": True},
                                              invisible=_is(*cf.DEFAULT_KINDS),
                                              placeholder="20, now() or today + 30"),
                                     ui.field("required", invisible="field_type == 'boolean'"),
                                     ui.field("readonly"), name="rules_values"),
                            ui.group(ui.field("unique", invisible=_is(*cf.UNIQUE_KINDS)),
                                     ui.field("indexed", invisible=_is(*cf.INDEXED_KINDS)),
                                     name="rules_tables"),
                            name="rules",
                        ),
                        name="rules_page", invisible=_ENTERED,
                    ),
                    # what may be written, as the engine of the formulas says it (the widget
                    # reads the whole definition; a field has one place in a form)
                    ui.page("Help", ui.field("may_compute", widget="formula_guide", nolabel=True),
                            name="help_page", invisible=_NO_HELP),
                    name="more",
                ),
            )
        )  # fmt: skip

    @view(id="custom_field_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("string"),
            ui.field("model_id", filter_domain="[('model_id.display_name', 'ilike', self)]"),
            ui.filter("computed", string="With a formula", domain=[("formula", "!=", False)]),
            ui.group_by("model_id"), ui.group_by("field_type"),
        )  # fmt: skip
