# Modora

Modora is an open-source (Apache-2.0) Python framework for **modular business
applications**. You describe models, views and access rules in Python, group them in
installable modules that can extend each other, and get a web client, an RPC and REST API,
background jobs, reports and email, on PostgreSQL or SQLite.

```python
from modora import api, fields, models, ui, view


class LibraryBook(models.Model):
    _name = "library.book"
    _description = "Book"

    title = fields.Char(required=True)
    author_id = fields.Many2one("library.author", required=True)
    pages = fields.Integer()
    price = fields.Float(digits=(16, 2))
    copies = fields.Integer(default=1)
    value = fields.Float(compute="_compute_value", store=True)

    @api.depends("price", "copies")
    def _compute_value(self):
        for book in self:
            book.value = book.price * book.copies

    @view(id="book_list", type="list")
    def _view_list(self):
        return ui.list(
            ui.field("title"),
            ui.field("author_id"),
            ui.field("value", sum="Total"),
        )
```

```bash
pip install modora
modora scaffold library && modora run -d demo --addons-path addons -i library
```

## What you get

* **An ORM built for batches.** Recordsets, an environment, computed fields with declared
  dependencies, domains, relational commands. Every operation works on many records with a
  fixed number of queries, and tests can assert it.
* **Modules that extend each other.** A module adds fields, methods, views and reports to
  another module's models without forking it. Each database installs the modules it needs.
* **Views in Python.** List, form, search and kanban views are trees of `ui` nodes next to
  the model, inheritable like the model, checked when the module is installed.
* **A web client and APIs included.** A React client that needs no build step, RPC and REST
  for every model, an OpenAPI document, WebSocket notifications.
* **Platform services in the database.** Jobs, scheduled actions, reports (PDF via Typst),
  email with templates, translations, import and export: no Redis, no message broker.
* **Business apps to start from.** [CRM](guide/crm.md), [catalogue](guide/catalogue.md),
  [sales](guide/sales.md), [purchasing](guide/purchasing.md), [approvals](guide/approvals.md),
  [accounting](guide/accounting.md), a calendar,
  [team chat](guide/discuss.md) and the assistant [Ora](guide/ai.md): each installed by itself, joined by
  small modules, in English and Arabic, and extended like any module of yours.
* **Changed in the browser.** [Fields, formulas, screens and dashboards](guide/shaping.md) without code.
* **Fast.** Granian, SQLAlchemy Core, orjson; JSON built by the database for large reads;
  [published benchmarks](benchmarks.md).

## Where to start

* New to Modora: [Getting started](getting-started.md) takes you from `pip install` to a
  module of your own with views, tests and an API.
* Writing an addon: the [step-by-step guide](guide/addon-authors.md), for developers and coding
  agents.
* Building modules: the [ORM](guide/orm.md), [module](guide/modules.md) and
  [view](reference/ui.md) guides, and [what users see](guide/client.md) in the web client.
* Selling, buying and the books: [sales](guide/sales.md), [purchasing](guide/purchasing.md) and
  [accounting](guide/accounting.md).
* Running it: [deployment](deployment.md), or [Docker](docker.md).

```{toctree}
:hidden:
:caption: Introduction

getting-started
```

```{toctree}
:hidden:
:caption: Guides

guide/addon-authors
guide/shaping
guide/orm
guide/lines
guide/modules
guide/customizable
reference/ui
guide/client
guide/discuss
guide/crm
guide/catalogue
guide/sales
guide/purchasing
guide/approvals
guide/accounting
guide/services
guide/ai
guide/testing
deployment
docker
```

```{toctree}
:hidden:
:caption: Reference

reference/http
reference/cli
reference/python/index
```

```{toctree}
:hidden:
:caption: Project

benchmarks
changelog
GitHub <https://github.com/BytesRaw/modora>
```
