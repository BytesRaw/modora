# Modora

**Modora** is an open-source (Apache-2.0) Python framework for modular business applications.
You declare models as Python classes, extend them from other modules without forking them, and
work with whole recordsets at a time. Modora handles caching, batch fetching, computed fields,
access control and the database schema for you.

![The sales overview: sold this month, sales by month beside the targets, products and customers](https://raw.githubusercontent.com/BytesRaw/modora/main/docs/_static/screens/sales-overview-light.png)

> **Status: pre-alpha.** The framework, its web client and the built-in apps run on SQLite and
> PostgreSQL. APIs may still change between minor releases; see [`PLAN.md`](PLAN.md) and [`CHANGELOG.md`](CHANGELOG.md).

## The apps that come with it

| App | What it does |
|---|---|
| Contacts | people and companies, addresses, duplicates and merging |
| CRM | deals on a board, web forms, assignment, cadences, forecast |
| Catalogue | products with variants, units, taxes and price lists |
| Sales | quotations that customers read and sign online, orders, targets |
| Purchasing | asking several suppliers, comparing their answers, receipts |
| Approvals | who approves what, with substitutes, from a phone too |
| Accounting | accounts, journals, and entries that stay as they were posted; open items, other currencies, projects |
| Calendar · Discuss | meetings with invitations · team chat with calls |
| Ora | an assistant that finds, explains and proposes, and changes only what you approve |
| Studio | fields, formulas, screens, buttons and dashboards made in the browser |

Each is installed by itself, and [connections](docs/guide/modules.md#connections) join them. English and
Arabic (right to left) are included. With `modora db init demo -i crm_sales -i purchasing --with-demo` you
get most of them with sample data.

## Install

Modora needs Python 3.13 or newer. It is published on [PyPI](https://pypi.org/project/modora/)
with its built-in addons and the prebuilt web client:

```bash
pip install modora                 # SQLite works out of the box
pip install "modora[postgresql]"   # adds psycopg's binary driver for PostgreSQL
```

Or with [uv](https://docs.astral.sh/uv/): `uv add modora`. To work on Modora itself, see the
quick start below.

## Your first module

```bash
modora scaffold library --model library.book                  # addons/library
modora run -d library --addons-path addons -i library          # http://127.0.0.1:8069
modora test -d test_library --addons-path addons --tags /library
```

`scaffold` writes an addon that is also a Python project: `pyproject.toml`, the manifest, a
model with its fields, computed field, constraint, actions and list, form and search views in
one class, its access rule, a menu, tests and a README. `run -i` creates the SQLite database
`library.db`, installs the module and prints the admin password.

## Why Modora

- **Modular by design.** Modules declare models; other modules extend them in place
  (`_inherit`) and override methods with `super()`. Each database composes its own classes
  from the modules installed in it, so two databases on one server can run different apps.
- **Batch first.** Every ORM operation works on recordsets with a constant number of queries.
  Reading `order.customer_id.name` in a loop over 10,000 orders runs one query, not 10,000.
- **Computed fields with declared dependencies.** `@api.depends("line_ids.subtotal")`
  recomputes exactly the records that changed, across relations, in batches.
- **One database, no extra services.** PostgreSQL in production, SQLite for development and
  tests. Jobs, scheduled actions, sessions and the notification bus live in the database too.
- **Fast runtime.** SQLAlchemy Core (never its ORM), orjson, Granian, Typst. Performance
  contracts (`assert_query_count`, CI benchmarks) keep it that way; the numbers are in
  [docs/benchmarks.md](docs/benchmarks.md).
- **Clean-room and Apache-2.0.** Written from scratch, with no open-core split.

## A taste of the ORM

```python
from modora import api, fields, models
from modora.exceptions import UserError


class Order(models.Model):
    _name = "shop.order"
    _description = "Shop Order"
    _order = "date desc, id desc"

    name = fields.Char(required=True, default="New")
    date = fields.Datetime(default=fields.Datetime.now)
    line_ids = fields.One2many("shop.order.line", "order_id")
    state = fields.Selection([("draft", "Draft"), ("confirmed", "Confirmed")], default="draft")
    amount_total = fields.Float(compute="_compute_amount_total", store=True)

    @api.depends("line_ids.subtotal")
    def _compute_amount_total(self):
        for order in self:
            order.amount_total = sum(order.line_ids.mapped("subtotal"))

    def action_confirm(self):
        self.write({"state": "confirmed"})


class OrderLine(models.Model):
    _name = "shop.order.line"

    order_id = fields.Many2one("shop.order", required=True, ondelete="cascade")
    product = fields.Char(required=True)
    quantity = fields.Float(default=1.0)
    price = fields.Float()
    subtotal = fields.Float(compute="_compute_subtotal", store=True)

    @api.depends("quantity", "price")
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.price
```

```python
from modora import Command
from modora.orm import Registry

registry = Registry.build("sqlite:///shop.db", [Order, OrderLine])
registry.sync_schema()

with registry.environment() as env:          # one transaction, committed on exit
    order = env["shop.order"].create({
        "line_ids": [Command.create({"product": "Pen", "quantity": 3, "price": 2.5})],
    })
    assert order.amount_total == 7.5
    env["shop.order"].search([("amount_total", ">", 5)]).action_confirm()
```

A second module can extend the order without touching the original code:

```python
class OrderDiscount(models.Model):
    _inherit = "shop.order"

    discount = fields.Float()

    def action_confirm(self):
        if self.filtered(lambda o: o.discount > 50):
            raise UserError("Discounts above 50% need approval.")
        return super().action_confirm()
```

## Quick start (development)

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.13+ for you.

```bash
git clone https://github.com/BytesRaw/modora.git
cd modora
uv sync                  # virtual environment with dev tools
uv run pytest            # test suite on SQLite
uv run modora --help     # command-line interface
```

Create a database and work with it from the shell:

```bash
uv run modora db init --with-demo -i locale   # ./modora.db with base, locale and demo data
uv run modora module list                     # available and installed modules
uv run modora shell                           # Python shell with `env` (IPython if installed)
uv run modora db dump backup.zip              # portable archive (SQLite ⇄ PostgreSQL)
```

`db init` prints the admin password it generated (or takes `--admin-password`). Serve the
database over HTTP and call a model method:

```bash
uv run modora run                             # http://127.0.0.1:8069 (Granian)
curl -s -c jar -H "Content-Type: application/json" \
  -d '{"login": "demo", "password": "demo"}' http://127.0.0.1:8069/web/session/login
```

Programs use API keys instead of sessions: a logged-in user calls `sys.api_key/generate` over
RPC (or, in `modora shell`, `env["sys.api_key"]._generate(env.ref("base.user_admin").id,
"my script")`), then sends `Authorization: Bearer <key>` to `/rpc/<model>/<method>` or
`/api/v1/<model>` (OpenAPI document at `/api/v1/openapi.json`).

To run the tests on PostgreSQL as well:

```bash
export MODORA_TEST_PG_URL=postgresql://modora:modora@localhost:5432/modora_test
uv run pytest --db=pg
```

## Documentation

- [`docs/`](docs/index.md): the documentation site (getting started, ORM, modules, views,
  services, testing, deployment, HTTP and CLI reference, Python API). Build it with
  `uv run --group docs sphinx-build -W docs docs/_build/html`.
- [`ARCHITECTURE.md`](ARCHITECTURE.md): the design (ORM semantics, module system, views, APIs)
- [`PLAN.md`](PLAN.md): what was built and what comes next
- [`CONTRIBUTING.md`](CONTRIBUTING.md): clean-room rule, DCO sign-off and the dev workflow

## License

Apache License 2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
