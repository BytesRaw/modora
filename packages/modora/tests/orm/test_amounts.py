# SPDX-License-Identifier: Apache-2.0
"""P15.4: ``Monetary`` amounts are rounded to their currency."""

from __future__ import annotations

import pytest

from modora.orm import Environment, api, fields, models
from modora.tests import assert_query_count


class Currency(models.Model):
    _name = "test.currency"

    name = fields.Char()
    places = fields.Integer()

    @api.private
    def _round_amounts(self, values):
        return [round(value, self.places) for value in values]

    @api.private
    def _amount_places(self):
        return None  # its own way of rounding


class Invoice(models.Model):
    _name = "test.invoice"

    currency_id = fields.Many2one("test.currency")
    line_ids = fields.One2many("test.invoice.line", "invoice_id")
    total = fields.Monetary(compute="_compute_total", store=True)
    fee = fields.Monetary(compute="_compute_fee")
    net = fields.Monetary(compute="_compute_fee")
    paid = fields.Monetary(currency_field="currency_id")
    unit = fields.Monetary(currency_field="currency_id", digits=(16, 4))
    own = fields.Monetary(per_company=True)

    @api.depends("line_ids.subtotal")
    def _compute_total(self):
        for invoice in self:
            invoice.total = sum(invoice.line_ids.mapped("subtotal"))

    @api.depends("total")
    def _compute_fee(self):
        for invoice in self:
            invoice.fee = invoice.total * 0.125
            invoice.net = invoice.total - invoice.fee


class InvoiceLine(models.Model):
    _name = "test.invoice.line"

    invoice_id = fields.Many2one("test.invoice", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="invoice_id.currency_id")
    quantity = fields.Float()
    price = fields.Monetary()
    subtotal = fields.Monetary(compute="_compute_subtotal", store=True)

    @api.depends("quantity", "price")
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.price


class Company(models.Model):
    _name = "org.company"

    name = fields.Char()


@pytest.fixture
def aenv(make_registry):
    registry = make_registry(Currency, Invoice, InvoiceLine, Company)
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        company = env["org.company"].create({"name": "Main"})
        yield env(context={"allowed_company_ids": company.ids})


@pytest.fixture
def money(aenv):
    return aenv["test.currency"].create(
        [{"name": "EUR", "places": 2}, {"name": "JPY", "places": 0}]
    )


def reread(record):
    record.env.flush_all()
    record.env.invalidate_all()
    return record


def test_written_amounts_are_rounded(aenv, money):
    eur, jpy = money
    first, second, bare = aenv["test.invoice"].create(
        [
            {"currency_id": eur.id, "paid": 0.1 + 0.2, "unit": 1.23456},
            {"currency_id": jpy.id, "paid": 10.55},
            {"paid": 10.555},
        ]
    )
    assert (first.paid, second.paid, bare.paid) == (0.3, 11.0, 10.555)  # no currency: as given
    assert first.unit == 1.2346  # digits= wins over the currency
    assert [r.paid for r in reread(first | second | bare)] == [0.3, 11.0, 10.555]
    (first | second).write({"paid": 7.777})
    assert [r.paid for r in reread(first | second)] == [7.78, 8.0]
    first.paid = 1.999
    assert reread(first).paid == 2.0


def test_computed_amounts_add_up(aenv, money):
    eur = money[0]
    invoice = aenv["test.invoice"].create(
        {
            "currency_id": eur.id,
            "line_ids": [
                ("create", 0, {"quantity": 3, "price": 0.333}),
                ("create", 0, {"quantity": 0.52, "price": 0.33}),
            ],
        }
    )
    reread(invoice)
    assert invoice.line_ids.mapped("price") == [0.33, 0.33]
    assert invoice.line_ids.mapped("subtotal") == [0.99, 0.17]
    assert invoice.total == 1.16
    # a compute method reads back what it assigned rounded, so the parts add up
    assert (invoice.fee, invoice.net) == (0.14, 1.02)


def test_changing_the_currency_rounds_what_was_entered(aenv, money):
    eur, jpy = money
    invoice = aenv["test.invoice"].create({"currency_id": eur.id, "paid": 10.55, "unit": 1.2345})
    reread(invoice).currency_id = jpy
    assert (reread(invoice).paid, invoice.unit) == (11.0, 1.2345)


def test_amounts_per_company(aenv, money):
    invoice = aenv["test.invoice"].create({"currency_id": money[0].id, "own": 1.234})
    assert reread(invoice).own == 1.23


def test_drafts_show_what_will_be_saved(aenv, money):
    draft = aenv["test.invoice"].new({"paid": 5.678, "currency_id": money[1].id})
    assert draft.paid == 6.0


def test_rounding_is_batched(aenv, money):
    invoices = aenv["test.invoice"].create(
        [{"currency_id": money[i % 2].id, "paid": 1.0} for i in range(500)]
    )
    aenv.flush_all()
    aenv.invalidate_all()
    # the invoices' currencies, the currencies, the update
    with assert_query_count(aenv.cr, 3):
        invoices.write({"paid": 2.345})
        aenv.flush_all()
