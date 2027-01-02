# SPDX-License-Identifier: Apache-2.0
"""P2.8: computed fields, dependency chains, related, inverse, search, precompute."""

from itertools import pairwise

import pytest
import sqlalchemy as sa

from modora import Command, api, fields, models
from modora.orm import Environment
from modora.tests import assert_query_count


class Region(models.Model):
    _name = "geo.region"

    name = fields.Char()
    tax_rate = fields.Float(default=0.0)


class Customer(models.Model):
    _name = "geo.customer"

    name = fields.Char()
    region_id = fields.Many2one("geo.region")
    region_name = fields.Char(related="region_id.name", store=True)  # stored related
    invoice_ids = fields.One2many("geo.invoice", "customer_id")
    total_invoiced = fields.Float(compute="_compute_total", store=True)
    invoice_count = fields.Integer(compute="_compute_count")  # not stored
    tag_ids = fields.Many2many("geo.tag")
    tag_names = fields.Char(compute="_compute_tag_names", store=True)

    @api.depends("invoice_ids.total")
    def _compute_total(self):
        for customer in self:
            customer.total_invoiced = sum(customer.invoice_ids.mapped("total"))

    @api.depends("invoice_ids")
    def _compute_count(self):
        for customer in self:
            customer.invoice_count = len(customer.invoice_ids)

    @api.depends("tag_ids.name")
    def _compute_tag_names(self):
        for customer in self:
            customer.tag_names = ",".join(sorted(customer.tag_ids.mapped("name")))


class Tag(models.Model):
    _name = "geo.tag"

    name = fields.Char()


class Invoice(models.Model):
    _name = "geo.invoice"

    customer_id = fields.Many2one("geo.customer", ondelete="cascade")
    region_id = fields.Many2one(related="customer_id.region_id", string="Region")
    line_ids = fields.One2many("geo.invoice.line", "invoice_id")
    untaxed = fields.Float(compute="_compute_amounts", store=True)
    tax = fields.Float(compute="_compute_amounts", store=True)
    total = fields.Float(compute="_compute_amounts", store=True)
    reference = fields.Char(
        compute="_compute_reference", inverse="_inverse_reference", search="_search_reference"
    )
    code = fields.Char()
    label = fields.Char(compute="_compute_label", store=True, precompute=True)

    # a deep path: invoice -> customer -> region -> tax_rate
    @api.depends("line_ids.amount", "customer_id.region_id.tax_rate")
    def _compute_amounts(self):
        for invoice in self:
            untaxed = sum(invoice.line_ids.mapped("amount"))
            rate = invoice.customer_id.region_id.tax_rate
            invoice.untaxed = untaxed
            invoice.tax = untaxed * rate
            invoice.total = untaxed * (1 + rate)

    @api.depends("code")
    def _compute_reference(self):
        for invoice in self:
            invoice.reference = f"INV/{invoice.code}" if invoice.code else None

    def _inverse_reference(self):
        for invoice in self:
            invoice.code = (invoice.reference or "").removeprefix("INV/") or None

    def _search_reference(self, operator, value):
        return [("code", operator, value.removeprefix("INV/"))]

    @api.depends("code")
    def _compute_label(self):
        for invoice in self:
            invoice.label = f"Invoice {invoice.code or '?'}"


class InvoiceLine(models.Model):
    _name = "geo.invoice.line"

    invoice_id = fields.Many2one("geo.invoice", ondelete="cascade")
    quantity = fields.Float(default=1)
    price = fields.Float()
    amount = fields.Float(compute="_compute_amount", store=True)
    # dependency on a related field of the parent
    region_name = fields.Char(related="invoice_id.customer_id.region_id.name", readonly=False)

    @api.depends("quantity", "price")
    def _compute_amount(self):
        for line in self:
            line.amount = line.quantity * line.price


@pytest.fixture
def genv(make_registry):
    registry = make_registry(Region, Customer, Tag, Invoice, InvoiceLine)
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


@pytest.fixture
def world(genv):
    north = genv["geo.region"].create({"name": "North", "tax_rate": 0.1})
    customer = genv["geo.customer"].create({"name": "C1", "region_id": north.id})
    invoice = genv["geo.invoice"].create(
        {
            "customer_id": customer.id,
            "code": "001",
            "line_ids": [
                Command.create({"quantity": 2, "price": 10}),
                Command.create({"quantity": 1, "price": 5}),
            ],
        }
    )
    return north, customer, invoice


def stored(env, model, field, record):
    """The value in the database (after flushing)."""
    env.flush_all()
    table = env[model]._sa_table
    return env.cr.execute(sa.select(table.c[field]).where(table.c.id == record.id)).scalar_one()


def test_stored_compute_chain(genv, world):
    _north, customer, invoice = world
    assert invoice.untaxed == 25
    assert invoice.total == pytest.approx(27.5)
    assert customer.total_invoiced == pytest.approx(27.5)
    assert stored(genv, "geo.invoice", "total", invoice) == pytest.approx(27.5)
    assert stored(genv, "geo.customer", "total_invoiced", customer) == pytest.approx(27.5)


def test_recompute_through_x2many(genv, world):
    _north, customer, invoice = world
    invoice.line_ids[0].quantity = 4  # line.amount -> invoice.total -> customer.total_invoiced
    assert invoice.untaxed == 45
    assert customer.total_invoiced == pytest.approx(49.5)
    invoice.write({"line_ids": [Command.create({"price": 100})]})
    assert customer.total_invoiced == pytest.approx(159.5)
    invoice.line_ids[-1].unlink()
    assert customer.total_invoiced == pytest.approx(49.5)
    assert stored(genv, "geo.customer", "total_invoiced", customer) == pytest.approx(49.5)


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("alone", [True, False])
def test_deleted_records_no_longer_count(genv, world, known, alone):
    """Also when nothing was read before, as in a request that only deletes a line, alone or by
    saving the form of its invoice."""
    _north, customer, invoice = world
    invoice.write({"line_ids": [Command.create({"price": 100})]})
    genv.flush_all()
    line = invoice.line_ids[-1]
    if not known:
        genv.invalidate_all()
    if alone:
        genv["geo.invoice.line"].browse(line.id).unlink()
    else:
        invoice.write({"line_ids": [Command.delete(line.id)]})
    genv.flush_all()
    genv.invalidate_all()
    assert invoice.untaxed == 25
    assert customer.total_invoiced == pytest.approx(27.5)


def test_what_goes_with_a_deleted_record_is_not_computed(genv, world):
    """The lines go with their invoice, and the total of the customer is that of the others."""
    _north, customer, invoice = world
    other = invoice.copy()
    genv.flush_all()
    genv.invalidate_all()
    invoice.line_ids[0].quantity = 9  # pending, on a record that goes away
    invoice.unlink()
    genv.flush_all()
    genv.invalidate_all()
    assert customer.total_invoiced == pytest.approx(other.total)


def test_recompute_through_many2one_path(genv, world):
    north, customer, invoice = world
    north.tax_rate = 0.5  # region -> customers -> invoices (reverse lookups)
    assert invoice.tax == pytest.approx(12.5)
    assert customer.total_invoiced == pytest.approx(37.5)
    south = genv["geo.region"].create({"name": "South", "tax_rate": 0})
    customer.region_id = south  # the middle of the path changes
    assert invoice.total == 25
    assert invoice.region_id == south


def test_moving_children_updates_both_parents(genv, world):
    _north, customer, invoice = world
    other = genv["geo.invoice"].create(
        {"customer_id": customer.id, "line_ids": [Command.create({"price": 1})]}
    )
    line = invoice.line_ids[0]
    line.invoice_id = other
    assert invoice.untaxed == 5
    assert other.untaxed == 21


def test_non_stored_compute(genv, world):
    _north, customer, _invoice = world
    assert customer.invoice_count == 1
    genv["geo.invoice"].create({"customer_id": customer.id})
    assert customer.invoice_count == 2
    assert "invoice_count" not in genv["geo.customer"]._sa_table.c


def test_many2many_dependency(genv, world):
    _north, customer, _invoice = world
    red, blue = genv["geo.tag"].create([{"name": "red"}, {"name": "blue"}])
    customer.tag_ids = red | blue
    assert customer.tag_names == "blue,red"
    blue.name = "azure"
    assert customer.tag_names == "azure,red"
    customer.write({"tag_ids": [Command.unlink(red.id)]})
    assert customer.tag_names == "azure"


def test_related_fields(genv, world):
    north, customer, invoice = world
    line = invoice.line_ids[0]
    assert line.region_name == "North"
    assert customer.region_name == "North"
    north.name = "Northern"
    assert line.region_name == "Northern"
    assert customer.region_name == "Northern"
    assert stored(genv, "geo.customer", "region_name", customer) == "Northern"
    assert genv["geo.invoice.line"].search([("region_name", "=", "Northern")]) == invoice.line_ids
    assert genv["geo.customer"].search([("region_name", "=", "Northern")]) == customer


def test_related_inverse(genv, world):
    north, customer, invoice = world
    line = invoice.line_ids[0]
    line.region_name = "Renamed"  # readonly=False: writes through to the region
    assert north.name == "Renamed"
    assert customer._fields["region_name"].readonly  # related fields are read-only by default


def test_inverse_and_search(genv, world):
    _north, _customer, invoice = world
    assert invoice.reference == "INV/001"
    invoice.reference = "INV/042"
    assert invoice.code == "042"
    assert invoice.reference == "INV/042"
    assert genv["geo.invoice"].search([("reference", "=", "INV/042")]) == invoice
    created = genv["geo.invoice"].create({"reference": "INV/777"})
    assert created.code == "777"


def test_precompute_avoids_an_update(genv):
    invoices = genv["geo.invoice"]
    with assert_query_count(genv, 1):  # the INSERT carries the precomputed label
        invoice = invoices.create({"code": "X"})
    assert genv.transaction.cache[invoices._fields["label"]][invoice.id] == "Invoice X"
    assert stored(genv, "geo.invoice", "label", invoice) == "Invoice X"


def test_compute_batches(genv):
    region = genv["geo.region"].create({"name": "R", "tax_rate": 0})
    customers = genv["geo.customer"].create(
        [{"name": f"C{i}", "region_id": region.id} for i in range(30)]
    )
    genv["geo.invoice"].create(
        [{"customer_id": c.id, "line_ids": [Command.create({"price": 2})]} for c in customers]
    )
    genv.flush_all()
    calls = []
    original = Customer._compute_total

    def counting(self):
        calls.append(len(self))
        return original(self)

    Customer._compute_total = counting
    try:
        region.tax_rate = 0.5
        genv.flush_all()
    finally:
        Customer._compute_total = original
    assert calls == [30]  # one call for all customers
    assert set(customers.mapped("total_invoiced")) == {3.0}


def test_explicit_value_for_a_computed_field(genv, world):
    _north, customer, _invoice = world
    customer.write({"total_invoiced": 999})
    assert customer.total_invoiced == 999
    assert stored(genv, "geo.customer", "total_invoiced", customer) == 999


def test_registry_rejects_bad_dependencies(make_registry):
    class Broken(models.Model):
        _name = "geo.broken"

        value = fields.Integer(compute="_compute_value")

        @api.depends("nope.name")
        def _compute_value(self):
            pass

    with pytest.raises(TypeError, match="no field 'nope'"):
        make_registry(Broken, sync=False)


def test_a_stored_compute_may_search(make_registry):
    """Searching writes what is pending, except the values being computed right now."""

    class Rate(models.Model):
        _name = "srch.rate"

        name = fields.Char()
        factor = fields.Float()

    class Line(models.Model):
        _name = "srch.line"

        kind = fields.Char()
        amount = fields.Float()
        total = fields.Float(compute="_compute_total", store=True)

        @api.depends("kind", "amount")
        def _compute_total(self):
            for line in self:
                rate = self.env["srch.rate"].search([("name", "=", line.kind)], limit=1)
                line.total = line.amount * (rate.factor or 1.0)

    registry = make_registry(Rate, Line)
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        env["srch.rate"].create({"name": "double", "factor": 2})
        lines = env["srch.line"].create([{"kind": "double", "amount": i} for i in (1, 2, 3)])
        env.flush_all()
        lines.write({"amount": 5})
        env.flush_all()
        env.invalidate_all()
        assert lines.mapped("total") == [10, 10, 10]


class Place(models.Model):
    _name = "test.place"

    name = fields.Char()
    parent_id = fields.Many2one("test.place")
    full_name = fields.Char(compute="_compute_full_name", store=True)

    @api.depends("name", "parent_id.full_name")
    def _compute_full_name(self) -> None:
        for place in self:
            above = place.parent_id.full_name
            place.full_name = f"{above}/{place.name}" if above else place.name


def test_a_tree_is_computed_whatever_the_order_of_its_records(make_registry):
    """Children that wait for their name before their parents do."""
    registry = make_registry(Place)
    cr = registry.cursor()
    try:
        env = Environment(cr, 1, su=True)
        places = env["test.place"].create([{"name": str(i)} for i in range(12)])
        env.flush_all()
        for child, parent in pairwise(places):
            child.parent_id = parent  # each below the one after it: the last is the root
        env.flush_all()
        env.invalidate_all()
        whole = "/".join(str(i) for i in range(11, -1, -1))
        assert places[0].full_name == whole
        places.write({"name": "x"})  # all of them wait at once
        env.flush_all()
        env.invalidate_all()
        assert places.mapped("full_name")[0] == "/".join("x" * 12)
        assert len(places[5].full_name.split("/")) == 7
    finally:
        cr.close()
