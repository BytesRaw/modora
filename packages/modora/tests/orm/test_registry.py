# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
# (models are composed at runtime; extension methods and super() calls are dynamic)
"""P2.3: model classes, registry composition, _inherit / mixins / _inherits."""

import pytest

from modora import fields, models
from modora.orm import Environment, Registry

# ---- three "modules" extending one model -------------------------------------------------


class Base(models.Model):  # module "sale"
    _name = "test.doc"
    _description = "Document"

    name = fields.Char(required=True)
    state = fields.Selection([("draft", "Draft"), ("done", "Done")], default="draft")

    def describe(self) -> list[str]:
        return ["base"]

    def action_done(self) -> list[str]:
        self.write({"state": "done"})
        return ["base"]


class Discount(models.Model):  # module "sale_discount"
    _inherit = "test.doc"

    discount = fields.Float()
    name = fields.Char(required=False, default="Draft doc")  # redefine: merged with the original
    state = fields.Selection(selection_add=[("cancel", "Cancelled")])

    def describe(self) -> list[str]:
        return [*super().describe(), "discount"]

    def action_done(self) -> list[str]:
        return ["discount", *super().action_done()]


class Loyalty(models.Model):  # module "sale_loyalty"
    _inherit = "test.doc"

    points = fields.Integer()

    def describe(self) -> list[str]:
        return [*super().describe(), "loyalty"]


# ---- mixins ------------------------------------------------------------------------------


class Timestamps(models.AbstractModel):
    _name = "mixin.stamped"

    stamp = fields.Char(default="stamped")

    def who(self) -> str:
        return "stamped"


class Archivable(models.AbstractModel):
    _name = "mixin.archivable"

    active = fields.Boolean(default=True)

    def who(self) -> str:
        return "archivable+" + super().who()


class Ticket(models.Model):
    _name = "test.ticket"
    _inherit = ("mixin.archivable", "mixin.stamped")

    name = fields.Char()

    def who(self) -> str:
        return "ticket+" + super().who()


class StampedExtension(models.AbstractModel):  # extending a mixin reaches its users
    _inherit = "mixin.stamped"

    stamp_note = fields.Char()


# ---- delegation --------------------------------------------------------------------------


class Person(models.Model):
    _name = "test.person"

    name = fields.Char(required=True)
    email = fields.Char()


class Employee(models.Model):
    _name = "test.employee"
    _inherits = {"test.person": "person_id"}  # noqa: RUF012

    person_id = fields.Many2one("test.person", required=True, ondelete="cascade")
    badge = fields.Char()


def open_env(registry: Registry):
    cr = registry.cursor()
    return cr, Environment(cr, 1, {}, su=True)


def test_extension_chain_resolves_super(make_registry):
    registry = make_registry(Base, Discount, Loyalty)
    cr, env = open_env(registry)
    with cr:
        doc = env["test.doc"].create({})
        assert doc.name == "Draft doc"  # default from the extension
        assert doc.describe() == ["base", "discount", "loyalty"]
        assert doc.action_done() == ["discount", "base"]
        assert doc.state == "done"
        assert set(env["test.doc"]._fields) >= {"name", "state", "discount", "points"}
        selection = env["test.doc"]._fields["state"].get_values(doc)
        assert [key for key, _label in selection] == ["draft", "done", "cancel"]
        mro = type(doc).__mro__
        assert mro.index(Loyalty) < mro.index(Discount) < mro.index(Base)


def test_field_override_merges_arguments(make_registry):
    registry = make_registry(Base, Discount)
    field = registry["test.doc"]._fields["name"]
    assert field.required is False
    assert field.default == "Draft doc"
    assert registry["test.doc"]._sa_table.c.name.nullable


def test_two_registries_coexist(new_database):
    with new_database() as db1, new_database() as db2:
        full = Registry(db1, [Base, Discount, Loyalty])
        small = Registry(db2, [Base])
        full.sync_schema()
        small.sync_schema()
        assert full["test.doc"] is not small["test.doc"]
        assert "discount" in full["test.doc"]._fields
        assert "discount" not in small["test.doc"]._fields
        # definitions are shared and never modified
        assert "discount" not in Base.__dict__
        with full.cursor() as cr_full, small.cursor() as cr_small:
            env_full = Environment(cr_full, 1, {}, su=True)
            env_small = Environment(cr_small, 1, {}, su=True)
            assert env_full["test.doc"].create({"name": "x"}).describe() == [
                "base",
                "discount",
                "loyalty",
            ]
            small_doc = env_small["test.doc"].create({"name": "x"})
            assert small_doc.describe() == ["base"]
            assert "discount" not in small_doc.read()[0]


def test_mixins(make_registry):
    registry = make_registry(Timestamps, Archivable, Ticket, StampedExtension)
    cr, env = open_env(registry)
    with cr:
        ticket = env["test.ticket"].create({"name": "T"})
        assert ticket.who() == "ticket+archivable+stamped"
        assert ticket.stamp == "stamped"
        assert ticket.active is True
        assert "stamp_note" in ticket._fields  # added to the mixin after the model was defined
        assert registry["mixin.stamped"]._abstract
        assert not hasattr(registry["mixin.stamped"], "_sa_table")
        assert {"create_uid", "create_date", "write_uid", "write_date"} <= set(ticket._fields)
        # the model has its own table, not one named after a mixin
        assert registry["test.ticket"]._table == "test_ticket"
        assert registry["test.ticket"]._sa_table.name == "test_ticket"


def test_inherits_delegation(make_registry):
    registry = make_registry(Person, Employee)
    cr, env = open_env(registry)
    with cr:
        employee = env["test.employee"].create({"name": "Dana", "email": "d@x.io", "badge": "B1"})
        person = employee.person_id
        assert person.name == "Dana"
        assert employee.name == "Dana"
        employee.write({"email": "dana@x.io"})
        assert person.email == "dana@x.io"
        assert env["test.employee"].search([("name", "=", "Dana")]) == employee
        copy = employee.copy()
        assert copy.person_id != person
        assert copy.name == "Dana"
        employee_table = registry["test.employee"]._sa_table
        assert "name" not in employee_table.c


@pytest.mark.parametrize(
    ("definitions", "message"),
    [
        ([Discount], "unknown model"),
        ([Base, Base], "already defined"),
        ([models.Model], "base class"),
    ],
)
def test_composition_errors(make_registry, definitions, message):
    with pytest.raises(TypeError, match=message):
        make_registry(*definitions, sync=False)


def test_unknown_comodel(make_registry):
    class Broken(models.Model):
        _name = "test.broken"
        partner_id = fields.Many2one("test.nowhere")

    with pytest.raises(TypeError, match="unknown comodel"):
        make_registry(Broken, sync=False)


def test_create_receives_a_list_in_overrides(make_registry):
    seen = []

    class Recorder(models.Model):
        _inherit = "test.doc"

        def create(self, vals_list):
            seen.append(type(vals_list))
            return super().create(vals_list)

    registry = make_registry(Base, Recorder)
    cr, env = open_env(registry)
    with cr:
        record = env["test.doc"].create({"name": "a"})
        records = env["test.doc"].create([{"name": "b"}, {"name": "c"}])
        assert len(record) == 1 and len(records) == 2
        assert seen == [list, list]


def test_recordsets_need_an_environment():
    with pytest.raises(TypeError, match="environment"):
        Base()
