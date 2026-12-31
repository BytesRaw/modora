# SPDX-License-Identifier: Apache-2.0
"""Merging duplicate records (PLAN P11.13).

:func:`merge_records` moves everything that points at the ``sources`` to the ``target``, then
deletes the sources, with a constant number of statements per referencing table:

* every stored Many2one to the model (``UPDATE … SET col = target WHERE col IN sources``);
* every Many2many relation table holding the model (the missing pairs are added for the
  target, then the sources' pairs deleted);
* every model with a ``res_model``/``res_id`` pair (messages, followers, activities,
  attachments other than the sources' own binary fields …);
* empty fields of the target take the first value the sources have (by id), and its
  Many2many fields the union of theirs.

A referencing model may drop rows that would collide with the target's first
(:meth:`~modora.orm.models.BaseModel._merge_prepare`). The merge is recorded in the audit log.
Links in custom fields move too, and what is computed from a moved link is computed again.
Per-company Many2one values (JSON, without foreign key) are not repointed: they read as empty
once their record is gone.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from modora import _
from modora.addons.base.models.sys_audit import audit
from modora.data import Command
from modora.db.functions import in_ids
from modora.exceptions import UserError
from modora.orm import custom_fields

#: Models whose ``res_model``/``res_id`` rows are history and keep pointing at the old record.
KEEP_REFERENCES = frozenset({"sys.audit", "sys.event", "sys.job", "sys.external_id"})


def merge_records(target: Any, sources: Any) -> Any:
    """Merge ``sources`` into ``target`` (records of the same model) and delete them; returns
    the target."""
    target.ensure_one()
    sources = sources - target
    if not sources:
        raise UserError(_("Choose at least two different records to merge."))
    if sources._name != target._name:
        raise UserError(_("Only records of the same model can be merged."))
    env = target.env
    target.check_access("write")
    sources.check_access("unlink")
    model_name = target._name
    target_id = target.id
    source_ids = sorted(sources.ids)
    _fill_target(target, sources)
    env.flush_all()
    root = env(su=True)
    cr = env.cr
    registry = env.registry
    moved: list[tuple[Any, Any]] = []  # links others are computed from, and their records
    for field in registry.fields_referencing.get(model_name, ()):
        other = root[field.model_name]
        if other._abstract:  # a mix-in has no records: the models that use it are here themselves
            continue
        if field.keyed:
            if field.entered:
                other._merge_prepare(model_name, field.name, target_id, source_ids)
                other.flush_model()
                moved.append((field, _merge_custom(field, other, target_id, source_ids)))
            continue
        if field.type in ("many2one", "many2many") and registry.field_triggers.get(field):
            linked = other.with_context(active_test=False).search([(field.name, "in", source_ids)])
            moved.append((field, linked))
        if field.type == "many2one" and field.column:
            other._merge_prepare(model_name, field.name, target_id, source_ids)
            other.flush_model()
            table = other._sa_table
            column = table.c[field.name]
            cr.execute(
                sa.update(table).where(in_ids(column, source_ids)).values({column: target_id})
            )
            if field.model_name == model_name:  # the target cannot point at itself
                cr.execute(
                    sa.update(table)
                    .where(table.c.id == target_id, column == target_id)
                    .values({column: None})
                )
        elif field.type == "many2many" and field.relation in registry.relation_tables:
            _merge_relation(cr, registry.relation_tables[field.relation], field.column2,
                            field.column1, target_id, source_ids)  # fmt: skip
    for name, cls in registry.models.items():
        fields = cls._fields
        if name in KEEP_REFERENCES or cls._abstract or not (
            "res_model" in fields and "res_id" in fields and fields["res_id"].column
        ):  # fmt: skip
            continue
        other = root[name]
        other._merge_prepare(model_name, "res_id", target_id, source_ids)
        other.flush_model()
        table = other._sa_table
        condition = sa.and_(table.c.res_model == model_name, in_ids(table.c.res_id, source_ids))
        if "res_field" in fields:  # the sources' own binary fields go with them
            condition = sa.and_(condition, table.c.res_field.is_(None))
        cr.execute(sa.update(table).where(condition).values(res_id=target_id))
    env.invalidate_all(flush=False)
    for field, linked in moved:
        if linked := linked.exists():
            linked._modified([field.name])
        for lines in registry.inverse_one2many.get(field, ()):
            root[model_name].browse(target_id)._modified([lines.name])
    names = ", ".join(f"#{i}" for i in source_ids)
    audit(env, {"event": "merge", "model": model_name, "res_id": target_id,
                "description": f"Merged {names} into #{target_id}",
                "values": {"target": target_id, "sources": source_ids}})  # fmt: skip
    sources.with_env(env).unlink()
    return target


def _merge_custom(field: Any, other: Any, target_id: int, source_ids: list[int]) -> Any:
    """Point the custom link ``field`` of ``other``'s records to the target; returns those that
    changed."""
    records = other.browse(custom_fields.records_linking(field, other, source_ids))
    cache = other.env.transaction.cache[field]
    gone = set(source_ids)
    for record in records:
        if field.type == "many2one":
            cache[record.id] = target_id
        else:
            ids = custom_fields.from_json(
                field, (record[custom_fields.COLUMN] or {}).get(field.name)
            )
            cache[record.id] = tuple(dict.fromkeys(target_id if i in gone else i for i in ids))
    custom_fields.keep(records, [field])
    other.flush_model()
    return records


def _merge_relation(
    cr: Any, table: sa.Table, mine: str, other: str, target_id: int, source_ids: list[int]
) -> None:
    """Give the target the pairs of the sources it lacks, then drop the sources' pairs."""
    rel = table.alias("rel")
    existing = table.alias("existing")
    missing = (
        sa.select(rel.c[other], sa.literal(target_id))
        .where(in_ids(rel.c[mine], source_ids))
        .where(~sa.exists().where(existing.c[other] == rel.c[other], existing.c[mine] == target_id))
        .distinct()
    )
    cr.execute(sa.insert(table).from_select([other, mine], missing))
    cr.execute(sa.delete(table).where(in_ids(table.c[mine], source_ids)))


def _fill_target(target: Any, sources: Any) -> None:
    """Empty fields of the target take the sources' first value; Many2many fields join."""
    vals: dict[str, Any] = {}
    ordered = sources.sorted(lambda r: r.id)
    for name, field in target._fields.items():
        if (
            not field.entered or name in ("id", "active")
            or name in ("create_uid", "create_date", "write_uid", "write_date")
            or field.type in ("one2many", "binary") or field.readonly or field.private
        ):  # fmt: skip
            continue
        if field.type == "many2many":
            joined = target[name] | ordered.mapped(name)
            if joined != target[name]:
                vals[name] = [Command.set(joined.ids)]
            continue
        if target[name] or field.type in ("boolean", "integer", "float", "monetary"):
            continue  # set, or no way to tell "empty" from a value
        for source in ordered:
            if source[name]:
                vals[name] = field.convert_to_write(source[name], source)
                break
    if vals:
        target.write(vals)
