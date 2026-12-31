# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
# (models are composed at runtime; extension methods and super() calls are dynamic)
"""P2.3: model classes, registry composition, _inherit / mixins / _inherits."""

import pytest
import sqlalchemy as sa

from modora import fields, models
from modora.exceptions import UserError
from modora.orm import Environment, Registry
from modora.tests import assert_query_count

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


class OwnedMixin(models.AbstractModel):
    _name = "mixin.owned"

    stamp_id = fields.Many2one("owner.stamp")
    stamp_name = fields.Char(related="stamp_id.name")


class OwnerStamp(models.Model):
    _name = "owner.stamp"

    name = fields.Char()


class OwnedThing(models.Model):
    _name = "owned.thing"
    _inherit = "mixin.owned"


def test_related_fields_of_a_mixin_follow_in_the_models_that_use_it(make_registry):
    registry = make_registry(OwnerStamp, OwnedMixin, OwnedThing)
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        stamp = env["owner.stamp"].create({"name": "One"})
        thing = env["owned.thing"].create({"stamp_id": stamp.id})
        assert thing.stamp_name == "One"
        stamp.name = "Two"  # the mixin itself has no table to look in
        assert thing.stamp_name == "Two"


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


# ---------------------------------------------------------------- query models
def _sales_models():
    class Country(models.Model):
        _name = "t.country"
        _order = "name"

        name = fields.Char()

    class Sale(models.Model):
        _name = "t.sale"
        _custom_fields = False

        country_id = fields.Many2one("t.country", lanes="_countries")
        amount = fields.Float()

        def _countries(self, domain):
            return self.env["t.country"].search([])

    class Report(models.QueryModel):
        _name = "t.sale.report"
        _description = "Sales"

        country_id = fields.Many2one("t.country")
        amount = fields.Float()
        label = fields.Char(compute="_compute_label")

        @classmethod
        def _query(cls, tables):
            sale = tables["t.sale"]
            return sa.select(
                sa.func.min(sale.c.id).label("id"), sale.c.country_id,
                sa.func.sum(sale.c.amount).label("amount"),
            ).group_by(sale.c.country_id)  # fmt: skip

        def _compute_label(self):
            for row in self:
                row.label = f"{row.country_id.name}: {row.amount:g}"

    return Country, Sale, Report


def test_query_model_reads_like_any_other_and_is_read_only(make_registry):
    registry = make_registry(*_sales_models())
    assert "t_sale_report" not in registry.metadata.tables
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        france, spain = env["t.country"].create([{"name": "France"}, {"name": "Spain"}])
        env["t.sale"].create([
            {"country_id": france.id, "amount": 10}, {"country_id": france.id, "amount": 5},
            {"country_id": spain.id, "amount": 7},
        ])  # fmt: skip
        report = env["t.sale.report"]
        with assert_query_count(env, 1):
            rows = report.search_read([("amount", ">", 8)], ["amount"])
        assert [row["amount"] for row in rows] == [15.0]
        assert report.search([("country_id.name", "=", "Spain")]).label == "Spain: 7"
        assert report.read_group([], [], ["amount:sum"]) == [{"amount:sum": 22.0}]
        groups = report.read_group([], ["country_id"], ["amount:max"])
        assert {g["country_id"]: g["amount:max"] for g in groups} == {france.id: 15, spain.id: 7}
        row = report.search([], limit=1)
        for change in (lambda: report.create({}), lambda: row.write({"amount": 1}), row.unlink):
            with pytest.raises(UserError, match="cannot be changed"):
                change()
        spain.unlink()  # nothing tries to update the report


def test_query_model_selects_every_field(make_registry):
    class Short(models.QueryModel):
        _name = "t.short"

        amount = fields.Float()

        @classmethod
        def _query(cls, tables):
            return sa.select(sa.literal(1).label("id"))

    with pytest.raises(TypeError, match="selects no amount"):
        make_registry(Short)


def test_lanes_keep_empty_columns_in_order(make_registry):
    registry = make_registry(*_sales_models())
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        spain, france = env["t.country"].create([{"name": "Spain"}, {"name": "France"}])
        env["t.sale"].create([{"country_id": spain.id, "amount": 7}, {"amount": 1}])
        spec = ([], ["country_id"], ["__count", "amount:sum"])
        plain = env["t.sale"].read_group_spec(*spec)["groups"]
        assert [(g["country_id"] or {}).get("place") for g in plain].count(0) == 1  # its order
        assert len(plain) == 2
        groups = env["t.sale"].read_group_spec(*spec, lanes=True)["groups"]
        shown = [
            (g["country_id"] and g["country_id"]["display_name"], g["__count"]) for g in groups
        ]
        assert shown == [("France", 0), ("Spain", 1), (None, 1)]
        assert groups[0]["__domain"] == [("country_id", "=", france.id)]
