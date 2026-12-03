# Getting started

This page takes you from nothing to a running app with your own module: a database, the web
client, a model with views, its tests and its API.

## Install

Modora needs Python 3.13 or later. With [uv](https://docs.astral.sh/uv/):

```bash
uv init myapp && cd myapp
uv add modora
```

or with pip, in a virtual environment:

```bash
pip install modora
```

The package contains the framework, the web client (already built: no Node.js needed) and the
built-in modules. SQLite is enough to start; for PostgreSQL see [deployment](deployment.md).
The commands below are written without `uv run`: prefix them with it (`uv run modora …`)
when you use uv, or activate the environment.

```bash
modora --version
```

## Create a database and start the server

```bash
modora db init demo -i contact --with-demo --admin-password admin
modora run -d demo
```

`db init` creates the SQLite database `demo.db` in the current folder, installs `base` and
the `contact` module with their demo data, and sets the password of the `admin` user. Without
`--admin-password` it prints a random one.

Open <http://localhost:8069> and sign in as `admin`. The **Contacts** app lists the demo
contacts, and **Settings** lists users, companies and modules.

`-d` takes a database name or a URL (`sqlite:///path/to/file.db`,
`postgresql://user:password@host/dbname`). A name is looked up next to the configured
database, so `demo` means `./demo.db` by default.

## Create a module

Your application is made of modules. Create one with a first model:

```bash
modora scaffold library --model library.book
```

```text
created addons/library (10 files, model library.book)
```

The new `addons/library` folder holds:

| File | Contents |
|---|---|
| `__manifest__.py` | The module's name, version, dependencies and data files. |
| `models/book.py` | The `library.book` model: fields, a computed total, a constraint, two actions, and its list, form and search views. |
| `security/sys.access.csv` | An access rule: internal users may create, read, update and delete books. |
| `data/menus.py` | The window action and the menus of the Library app. |
| `tests/test_book.py` | Tests, including a performance contract on the number of queries. |
| `pyproject.toml`, `README.md` | Packaging, to publish the module as a Python distribution later. |

The model is a class with fields and methods; views are methods that return a tree of `ui`
nodes:

```python
class LibraryBook(models.Model):
    _name = "library.book"
    _description = "Book"
    _order = "date desc, id desc"

    name = fields.Char(required=True)
    date = fields.Date(default=fields.Date.today, required=True)
    state = fields.Selection(STATES, string="Status", default="draft", required=True)
    quantity = fields.Integer(default=1)
    unit_price = fields.Float(digits=(16, 2))
    total = fields.Float(compute="_compute_total", store=True, digits=(16, 2))
    notes = fields.Text()

    @api.depends("quantity", "unit_price")
    def _compute_total(self) -> None:
        for record in self:
            record.total = record.quantity * record.unit_price

    def action_done(self) -> bool:
        """Mark draft records as done."""
        ...

    @view(id="book_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"),
            ui.field("date"),
            ui.field("total", sum="Total"),
            ui.field("state", widget="badge"),
        )
```

## Install it

Stop the server (Ctrl+C) and start it again with the module installed:

```bash
modora run -d demo --addons-path addons -i library
```

`--addons-path` tells Modora where to find modules that are not installed as Python packages;
`-i` installs a module into the database before serving. The home screen now has a
**Library** app: create a few books, mark one done, filter and group the list.

Change the module, then make the database follow:

* A method's code: restart the server. With `--dev reload` it restarts by itself when a
  Python file changes.
* Fields, views, data files or access rules: upgrade the module, with
  `modora run -d demo --addons-path addons -u library` or `modora module upgrade library -d demo --addons-path addons`.

## Run its tests

```bash
modora test -d test_library --addons-path addons --tags /library
```

```text
test_reads_are_batched (modora.addons.library.tests.test_book.TestLibraryBook.test_reads_are_batched) ... ok
test_total (modora.addons.library.tests.test_book.TestLibraryBook.test_total) ... ok
...
Ran 5 tests in 0.075s

OK
```

`modora test` creates the database `test_library` when it does not exist, installs the
module, and runs its tests. Each test runs in a transaction that is rolled back. See
[testing](guide/testing.md).

## Try the shell

`modora shell` opens Python with `env` bound to a database, as superuser:

```bash
modora shell -d demo --addons-path addons
```

```python
>>> book = env["library.book"].create({"name": "Dune", "quantity": 2, "unit_price": 9.5})
>>> book.total
19.0
>>> env["library.book"].search_count([("state", "=", "draft")])
1
>>> env.cr.commit()     # nothing is saved without it
```

## Call the API

Every model is reachable over HTTP. Scripts and other programs authenticate with an API
key; create one for the admin user in the shell (it is shown only once):

```python
>>> env["sys.api_key"].with_user(env.ref("base.user_admin")).generate("my script")
'modora_gQeSI-KvIDOm2SPYikT96V5IAwVTdVMBQdjzjr5d75s'
>>> env.cr.commit()
```

Then call model methods with `/rpc`, or use the REST endpoints:

```bash
export MODORA_API_KEY=modora_…
curl -s http://localhost:8069/rpc/library.book/search_read \
  -H "Authorization: Bearer $MODORA_API_KEY" -H "Content-Type: application/json" \
  -d '{"kwargs": {"domain": [["state", "=", "draft"]], "fields": ["name", "total"]}}'
```

```json
[{"id": 1, "name": "Dune", "total": 19}]
```

```bash
curl -s "http://localhost:8069/api/v1/library.book?fields=name,state&limit=5" \
  -H "Authorization: Bearer $MODORA_API_KEY"
```

The [HTTP API reference](reference/http.md) describes both.

## Where to go next

* [The ORM](guide/orm.md): models, fields, recordsets, searching, computed fields, inheritance.
* [Modules](guide/modules.md): manifests, data files, access rules, upgrades, controllers.
* [Views](reference/ui.md): every `ui.*` builder, expressions and view inheritance.
* [Platform services](guide/services.md): jobs, cron, reports, mail, translations.
* [Deployment](deployment.md): PostgreSQL, workers, a reverse proxy, backups.
