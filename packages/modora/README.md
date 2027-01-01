# Modora

**Modora** is an open-source (Apache-2.0) Python framework for modular business applications.
You declare models as Python classes, extend them from other modules without forking them, and
work with whole recordsets at a time. Modora handles caching, batch fetching, computed fields,
access control and the database schema for you, and serves it all over HTTP (sessions, RPC and
a REST API with OpenAPI) with a built-in web client.

> **Status: pre-alpha.** APIs may change between minor releases. The framework, its web client and
> the built-in apps (contacts, CRM, catalogue, sales, purchasing, approvals, accounting, calendar, team chat,
> the assistant Ora, the studio) run on SQLite and PostgreSQL. See the [plan](https://github.com/BytesRaw/modora/blob/main/PLAN.md) for
> what is next.

## Install

Modora needs Python 3.13 or newer.

```bash
pip install modora                 # SQLite works out of the box
pip install "modora[postgresql]"   # adds psycopg's binary driver for PostgreSQL
```

Or with [uv](https://docs.astral.sh/uv/): `uv add modora`.

## Why Modora

- **Modular by design.** Modules declare models; other modules extend them in place
  (`_inherit`) and override methods with `super()`. Each database composes its own classes
  from the modules installed in it.
- **Batch first.** Every ORM operation works on recordsets with a constant number of queries:
  reading `order.customer_id.name` over 10,000 orders runs one query, not 10,000.
- **Computed fields with declared dependencies.** `@api.depends("line_ids.subtotal")`
  recomputes exactly the records that changed, across relations, in batches.
- **One database, no extra services.** PostgreSQL in production, SQLite for development and
  tests.
- **Fast runtime.** SQLAlchemy Core, orjson, Granian and Typst, kept fast by performance
  contracts and CI benchmarks.

## A taste of the ORM

```python
from modora import Command, api, fields, models
from modora.orm import Registry


class Order(models.Model):
    _name = "shop.order"

    name = fields.Char(required=True, default="New")
    line_ids = fields.One2many("shop.order.line", "order_id")
    amount_total = fields.Float(compute="_compute_amount_total", store=True)

    @api.depends("line_ids.subtotal")
    def _compute_amount_total(self):
        for order in self:
            order.amount_total = sum(order.line_ids.mapped("subtotal"))


class OrderLine(models.Model):
    _name = "shop.order.line"

    order_id = fields.Many2one("shop.order", required=True, ondelete="cascade")
    quantity = fields.Float(default=1.0)
    price = fields.Float()
    subtotal = fields.Float(compute="_compute_subtotal", store=True)

    @api.depends("quantity", "price")
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.price


registry = Registry.build("sqlite:///shop.db", [Order, OrderLine])
registry.sync_schema()

with registry.environment() as env:  # one transaction, committed on exit
    order = env["shop.order"].create({
        "line_ids": [Command.create({"quantity": 3, "price": 2.5})],
    })
    assert order.amount_total == 7.5
```

## Command line

```bash
modora db init --with-demo -i crm_sales   # ./modora.db with CRM, catalogue, sales and demo data
modora module list                     # available and installed modules
modora shell                           # Python shell with `env`
modora run                             # serve it at http://127.0.0.1:8069
modora db dump backup.zip              # portable archive (SQLite ⇄ PostgreSQL)
```

Start a module of your own: `scaffold` writes a model with views, menus, access rules and tests
that install and pass as generated.

```bash
modora scaffold library --model library.book                  # addons/library
modora run -d library --addons-path addons -i library          # create, install, serve
modora test -d test_library --addons-path addons --tags /library
```

## Links

- Source and full README: <https://github.com/BytesRaw/modora>
- Architecture: <https://github.com/BytesRaw/modora/blob/main/ARCHITECTURE.md>
- Issues: <https://github.com/BytesRaw/modora/issues>
- Changelog: <https://github.com/BytesRaw/modora/blob/main/CHANGELOG.md>
- Contributing: <https://github.com/BytesRaw/modora/blob/main/CONTRIBUTING.md>

Licensed under the Apache License 2.0.
