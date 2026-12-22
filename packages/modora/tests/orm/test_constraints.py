# SPDX-License-Identifier: Apache-2.0
"""P2.9: @api.constrains, SQL constraints and indexes, @api.onchange and onchange()."""

import pytest

from modora import Command, api, fields, models
from modora.exceptions import ValidationError
from modora.orm import Environment


class Product(models.Model):
    _name = "cat.product"

    name = fields.Char(required=True)
    code = fields.Char()
    company = fields.Integer(default=1)
    price = fields.Float()
    cost = fields.Float()
    margin = fields.Float(compute="_compute_margin")
    category = fields.Selection([("goods", "Goods"), ("service", "Service")], default="goods")
    unit = fields.Char()

    _code_unique = models.UniqueIndex(
        "code", "company", message="Product codes must be unique per company."
    )
    _price_positive = models.Constraint("price >= 0", "The price cannot be negative.")
    _name_index = models.Index("name", "category")

    @api.depends("price", "cost")
    def _compute_margin(self):
        for product in self:
            product.margin = product.price - product.cost

    @api.constrains("price", "cost")
    def _check_margin(self):
        for product in self:
            if product.price and product.cost > product.price * 10:
                raise ValidationError(f"{product.name}: the cost is far above the price.")

    @api.onchange("category")
    def _onchange_category(self):
        if self.category == "service":
            self.unit = "hour"
            return {"warning": {"title": "Service", "message": "Services are sold by the hour."}}
        self.unit = "piece"
        return None


class Basket(models.Model):
    _name = "cat.basket"

    name = fields.Char(default="Basket")
    line_ids = fields.One2many("cat.basket.line", "basket_id")
    total = fields.Float(compute="_compute_total", store=True)

    @api.depends("line_ids.amount")
    def _compute_total(self):
        for basket in self:
            basket.total = sum(basket.line_ids.mapped("amount"))


class BasketLine(models.Model):
    _name = "cat.basket.line"

    basket_id = fields.Many2one("cat.basket", ondelete="cascade")
    product_id = fields.Many2one("cat.product")
    quantity = fields.Float(default=1)
    price = fields.Float()
    amount = fields.Float(compute="_compute_amount", store=True)

    @api.depends("quantity", "price")
    def _compute_amount(self):
        for line in self:
            line.amount = line.quantity * line.price

    @api.onchange("product_id")
    def _onchange_product(self):
        if self.product_id:
            self.price = self.product_id.price


@pytest.fixture
def cenv(make_registry):
    registry = make_registry(Product, Basket, BasketLine)
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def test_python_constraint(cenv):
    products = cenv["cat.product"]
    with pytest.raises(ValidationError, match="far above"):
        products.create({"name": "Bad", "price": 1, "cost": 100})
    product = products.create({"name": "Good", "price": 10, "cost": 5})
    with pytest.raises(ValidationError, match="far above"):
        product.write({"cost": 500})
    product.write({"name": "Renamed"})  # not a constrained field: no check


def test_constraint_on_lines(env, data):
    order = env["shop.order"].create({"customer_id": data["alice"].id})
    with pytest.raises(ValidationError, match="no lines"):
        order.action_confirm()
    assert data["orders"][0].action_confirm()


def test_sql_check_constraint(cenv):
    with pytest.raises(ValidationError, match="cannot be negative"), cenv.cr.savepoint():
        cenv["cat.product"].create({"name": "Negative", "price": -1})


def test_unique_index(cenv):
    products = cenv["cat.product"]
    products.create({"name": "A", "code": "X1"})
    products.create({"name": "B", "code": "X1", "company": 2})  # other company: fine
    with pytest.raises(ValidationError, match="unique per company"), cenv.cr.savepoint():
        products.create({"name": "C", "code": "X1"})
    b = products.search([("name", "=", "B")])
    with pytest.raises(ValidationError, match="unique per company"), cenv.cr.savepoint():
        b.write({"company": 1})
        cenv.flush_all()


def test_indexes_exist(cenv):
    import sqlalchemy as sa

    names = {index["name"] for index in sa.inspect(cenv.cr.connection).get_indexes("cat_product")}
    assert {"cat_product_code_unique", "cat_product_name_index"} <= names


def test_onchange_new_record(cenv):
    result = cenv["cat.product"].onchange(
        {"name": "Consulting"}, [], ["name", "category", "unit", "margin"]
    )
    assert result["value"]["category"] == "goods"  # default applied
    assert result["value"]["unit"] == "piece"  # onchange ran for the defaults
    result = cenv["cat.product"].onchange(
        {"name": "Consulting", "category": "service", "unit": "piece"},
        "category",
        ["unit", "category"],
    )
    assert result["value"] == {"unit": "hour"}
    assert result["warnings"] == [{"title": "Service", "message": "Services are sold by the hour."}]
    assert not cenv["cat.product"].search([])  # nothing written


def test_onchange_recomputes_dependents(cenv):
    result = cenv["cat.product"].onchange(
        {"name": "P", "price": 10, "cost": 4}, "price", ["margin"]
    )
    assert result["value"] == {"margin": 6}


def test_onchange_on_lines(cenv):
    pen = cenv["cat.product"].create({"name": "Pen", "price": 3})
    values = {"line_ids": [Command.create({"product_id": pen.id, "quantity": 2, "price": 3})]}
    result = cenv["cat.basket"].onchange(values, "line_ids", ["total"])
    assert result["value"] == {"total": 6}  # computed over the in-memory lines
    line = cenv["cat.basket.line"].onchange(
        {"product_id": pen.id, "quantity": 2}, "product_id", ["price", "amount"]
    )
    assert line["value"] == {"price": 3, "amount": 6}


def test_onchange_gives_the_rows_of_defaults(cenv):
    """A default may put lines in a new form: those not saved yet come as their values."""
    pen = cenv["cat.product"].create({"name": "Pen", "price": 3})
    lines = [Command.create({"product_id": pen.id, "quantity": 2, "price": 3})]
    basket = cenv["cat.basket"].with_context(default_line_ids=lines)
    value = basket.onchange({}, [], ["line_ids", "total"])["value"]
    assert value == {
        "line_ids": [{"product_id": pen.id, "quantity": 2, "price": 3, "amount": 6}],
        "total": 6,
    }


def test_onchange_existing_record(cenv):
    product = cenv["cat.product"].create(
        {"name": "Desk", "price": 100, "cost": 50, "category": "goods"}
    )
    result = product.onchange({"cost": 80}, "cost", ["margin", "name"])
    assert result["value"] == {"margin": 20}
    assert product.cost == 50  # the real record is untouched


def test_constrains_unknown_field(make_registry):
    class Broken(models.Model):
        _name = "cat.broken"

        @api.constrains("nope")
        def _check(self):
            pass

    with pytest.raises(TypeError, match="unknown field"):
        make_registry(Broken, sync=False)
    with pytest.raises(ValueError, match="field names"):
        api.constrains("a.b")
