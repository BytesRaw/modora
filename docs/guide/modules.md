# Modules

A Modora application is a set of **modules** (also called addons). A module is a Python
package with a manifest: it adds models, views, data, access rules, HTTP routes and
translations, and it may extend what other modules define. Each database installs the
modules it uses.

## Where modules come from

Modora finds modules in two places:

* **Installed Python distributions** that declare a `modora.addons` entry point. The
  built-in modules (`base`, `web`, `locale`, `contact`, `mail`) ship in the `modora` package
  itself. Others are separate packages: `uv add modora-acme-library`.
* **Addons folders** given with `--addons-path` (or the `addons_path` option). Each
  sub-folder with a `__manifest__.py` is a module. A module in an addons folder wins over an
  installed one of the same name, which is handy while developing.

Installing a package only makes its modules *available*. A database gets a module with
`modora module install <name>` (or `modora run -i <name>`, or `modora db init -i <name>`).

## Layout

`modora scaffold library` writes this layout (see [getting started](../getting-started.md)):

```text
library/
├── pyproject.toml           # packaging: not part of the module itself
├── README.md
├── __init__.py              # from . import models
├── __manifest__.py
├── models/                  # one file per model: fields, methods, views, reports
│   ├── __init__.py
│   └── book.py
├── data/menus.py            # actions and menus
├── security/sys.access.csv  # access rules
└── tests/test_book.py
```

Modules may also have:

| Folder | Contents |
|---|---|
| `data/`, `demo/` | Data files: records in Python or CSV. Demo files load only with `--with-demo`. |
| `security/` | Groups (`groups.py`) and access rules (`sys.access.csv`). |
| `controllers/` | HTTP routes (`@route`). Import them from `__init__.py`. |
| `static/` | Files served at `/web/static/<module>/…`: app icons, prebuilt web client widgets. |
| `i18n/` | Translations, `<lang>.po`. |
| `migrations/` | Upgrade scripts per version. |

**Everything that belongs to one model is in that model's class**: its fields, computed
fields, constraints and actions, its views (`@view`) and its printed reports (`@report`).
What belongs to the app (menus, actions, groups, access rules, sequences, templates) is in
data files.

## The manifest

`__manifest__.py` is a Python dict literal. It is read without being run.

```python
{
    "name": "Library",
    "version": "0.1.0",
    "summary": "Books, authors and loans",
    "category": "Services",
    "author": "Example Ltd",
    "website": "https://example.com",
    "license": "Apache-2.0",
    "application": True,
    "depends": ["contact"],
    "data": [
        "security/groups.py",
        "security/sys.access.csv",
        "data/sequences.py",
        "data/menus.py",
    ],
    "demo": ["demo/books.py"],
    "post_init": "set_defaults",
    "modora": ">=0.2",
}
```

| Key | Meaning |
|---|---|
| `name` | Display name (required). |
| `version` | The module's version (`1.2.0`). Raising it and running `modora module upgrade` runs the migrations of the new version. |
| `summary`, `description`, `category`, `author`, `website`, `license` | Information shown in the modules list. |
| `depends` | Modules that must be installed first. `base` is always installed. |
| `data` | Data files, loaded in this order on install and upgrade. |
| `demo` | Data files loaded only when demo data is requested. |
| `application` | Shown as an app. |
| `auto_install` | `True`: installed automatically once all of `depends` are installed. A list: once those modules are. |
| `connects` | One sentence on what the module changes, for a [connection](#connections) between the apps it depends on. |
| `switched_on` | Name of a function of the package, called with `env` when a connection is switched on again. |
| `installable` | `False` hides the module. |
| `modora` | The Modora versions the module works with: `">=0.2"`, `">=0.2,<0.4"`. Installing or upgrading it with another version is refused, naming the module; empty means any. |
| `pre_init`, `post_init`, `uninstall` | Names of functions of the module's package, called with `env`: before the tables are created, after the module's data is loaded, and before the module's data and tables are removed. |

Unknown keys and values of the wrong type are errors that name the file.

## Extending another module

A module that depends on another can change everything that module defines:

* **Models**: a class with `_inherit = "library.book"` adds fields, changes field
  parameters and overrides methods (call `super()`); see [inheritance](orm.md#inheritance).
* **Views**: a `@view` with `inherit_id` adds, moves, hides or changes nodes of a view; see
  [inheriting views](../reference/ui.md#inheriting-views).
* **Reports**: override the report method and call `super()`; see [reports](services.md#reports).
* **Records**: a data file may write on another module's record by its full external id
  (`record("library.action_books", "sys.action", name="Catalogue")`).
* **Controllers**: subclass the controller; see [controllers](#controllers).

Models are composed per database from the modules installed there, in dependency order.
Installing `library_fines` in one database changes nothing in another database on the same
server.

## Connections

A module that joins two apps and holds nothing else is a **connection**. Its manifest says in one sentence
what it changes:

```python
{
    "name": "Library and Sales",
    "version": "0.1.0",
    "depends": ["library", "sales"],
    "connects": "A book that is out of stock can be ordered for the reader.",
    "switched_on": "catch_up",
}
```

**Settings > Connections** offers it once both apps are installed; it never installs itself. An administrator
switches it off and on. Off, none of its code runs, and its views, menus, access rules and scheduled actions
are put aside, so the module needs no `if` for it. Its fields and records stay in the database. `switched_on`
is where it catches up with what happened meanwhile. `crm_sales` is a complete example.

## Data files

Data files create and update records when the module is installed or upgraded. A Python
data file defines `RECORDS`:

```python
# library/data/sequences.py
from modora.data import record

NOUPDATE = True                     # load on install; never overwrite on upgrade

RECORDS = [
    record("seq_loan", "sys.sequence", name="Loan", code="library.loan", prefix="L{year}-",
           padding=5),
]
```

```python
# library/demo/books.py
from modora.data import Command, record, ref

RECORDS = [
    record("author_le_guin", "library.author", name="Ursula K. Le Guin", birth_year=1929),
    record("book_earthsea", "library.book",
           title="A Wizard of Earthsea",
           author_id=ref("author_le_guin"),
           tag_ids=[Command.set([ref("tag_fantasy")])]),
]
```

| Helper | Use |
|---|---|
| `record(xml_id, model, **values)` | Create or update a record with that external id. |
| `ref(xml_id)` | The id of another record, anywhere in the values (also inside commands). |
| `Command.*` | One2many and Many2many values, as in [the ORM](orm.md#creating-reading-writing-deleting). |
| `action(xml_id, name, model, views=…, domain=…, context=…, path=…)` | A window action: opens a model in some views. `path` names it in web addresses (`/web/<path>`). `target="new"` opens it in a dialog over the page, for assistants and quick entry; a button there answers `{"type": "close"}` to close it. |
| `menu(xml_id, name, parent=…, action=…, sequence=…, groups=…, icon=…)` | A menu entry. A root menu is an app on the home screen; `icon` is an SVG of a module's `static/` folder (`library/icons/app.svg`). |
| `call(model, method, *args)` | Call a model method as superuser while loading. With `ref(…)` for the model, the method is that record's, and `as_user=ref(…)` runs it as that user: `call(ref("order_1"), "action_confirm", as_user=ref("base.user_demo"))`. |
| `delete(xml_id)` | Delete a record an earlier version created. |

External ids are `name` (in the current module) or `module.name` (in another one). Code finds
records by external id with `env.ref("library.book_earthsea")`.

On **install** every record is created. On **upgrade**, records are updated to the values in
the files, records the files no longer mention are deleted, and files with `NOUPDATE = True`
are skipped (their missing records are created again, and what is called on those runs again). The `password` of a user in a data file is only
used to create them. Use `NOUPDATE` for records that users
are expected to edit afterwards.

**CSV files** are named after their model (`sys.access.csv`, `library.tag.csv`). The `id`
column holds external ids; Many2one cells hold the target's external id; Many2many cells hold
external ids separated by spaces or commas. CSV is the format for large tables: consecutive
rows are created with one `INSERT`.

### Groups and access rules

Groups are `auth.group` records; a user in a group also has the groups it implies:

```python
# library/security/groups.py
from modora.data import Command, record, ref

RECORDS = [
    record("group_librarian", "auth.group", name="Library / Librarian", category="Library",
           implied_ids=[Command.set([ref("base.group_user")])]),
    record("base.group_admin", "auth.group",                # administrators are librarians
           implied_ids=[Command.link(ref("group_librarian"))]),
]
```

Access rules give groups operations on models, optionally limited by a domain. A model
without any rule is closed to everyone but the superuser:

```text
id,name,model,group_id,operations,domain
access_book_user,Books,library.book,base.group_user,r,
access_book_librarian,Books,library.book,group_librarian,crud,
access_loan_own,Own loans,library.loan,base.group_user,cr,"[('create_uid', '=', user.id)]"
access_loan_librarian,Loans,library.loan,group_librarian,crud,
```

The [ORM guide](orm.md#access-control) explains how rules combine.

`base` provides `base.group_user` (internal users), `base.group_admin` (administrators,
implies `group_user`) and `base.group_public` (anonymous visitors).

## Installing, upgrading and uninstalling

```bash
modora module install library -d mydb          # and the modules it depends on
modora module upgrade library -d mydb          # after changing its code or data
modora module upgrade -d mydb                  # every installed module
modora module uninstall library -d mydb        # and every module depending on it
modora module list -d mydb --installed
```

Each operation runs in one transaction. It imports the modules, builds the models, creates or
alters tables, columns, indexes and constraints to match the fields, stores the views, and
loads the data files. Uninstalling deletes the module's records and drops its tables and
columns. Other server processes notice the change and reload.

Changing a model's methods needs only a server restart; `modora run --dev reload` restarts
the server whenever a Python file changes. Changing fields, views, data or access rules needs
an upgrade of the module: restart with `modora run -u library` (the upgrade runs once, before
the server starts).

### Migrations

When a module's `version` grows, `modora module upgrade` runs the scripts of each newer
version, oldest first:

```text
library/migrations/
└── 0.2.0/
    ├── pre_rename_column.py      # before the schema is updated
    ├── post_fill_values.py       # after the schema and data
    └── end_cleanup.py            # after every module is upgraded
```

Each script defines `migrate(env, version)`, where `version` is the version installed before.
`pre_` scripts run before the tables are updated, so they should use SQL:

```python
# library/migrations/0.2.0/pre_title.py
from modora.tools import sql


def migrate(env, version):
    env.cr.execute(sql("UPDATE library_book SET name = 'Untitled' WHERE name IS NULL"))
```

A new required field and a new yes/no field with a constant default need no script: the records that
are there get the default. Other new fields start empty.

**An upgrade deletes what the code no longer has**: the columns of removed fields and the
tables of removed models. When one only changed its name, say so, and its data stays:

```python
# library/migrations/0.2.0/pre_names.py
from modora.modules import rename_field, rename_model


def migrate(env, version):
    rename_field(env, "library.book", "name", "title")
    rename_model(env, "library.lending", "library.loan")
```

`rename_field` keeps the column, attachments, default values and logged changes;
`rename_model` keeps the table, its relation tables and every row that names the model
(external ids, attachments, messages, access rules). Domains that users saved with the old
name are not rewritten. Raise the module's version, and check with
`modora module upgrade --dry-run`, which counts what would be deleted.

## Controllers

A controller adds HTTP routes for the databases where its module is installed:

```python
# library/controllers/main.py
from modora.http import Controller, request, route


class LibraryApi(Controller):
    @route("/library/available", type="json", auth="user", methods=["GET"])
    def available(self, limit: int = 20):
        books = request.env["library.book"].search([("state", "=", "available")], limit=limit)
        return books.read(["title", "author_id"])

    @route("/library/books/{book_id:int}/cover", type="http", auth="public", methods=["GET"])
    def cover(self, book_id: int):
        book = request.env["library.book"].sudo().browse(book_id).exists()
        ...
```

```python
# library/__init__.py
from . import controllers, models
```

| Option | Values |
|---|---|
| `type` | `"json"` (default): JSON in and out. `"http"`: query or form parameters in, any response out. |
| `auth` | `"user"` (default): a session or an API key. `"bearer"`: an API key only. `"public"`: anonymous visitors act as the public user. `"none"`: no database. |
| `methods` | Allowed HTTP methods. Default `POST` for JSON routes, `GET`, `HEAD`, `POST` for HTTP routes. |
| `csrf` | Whether browser sessions must send the CSRF token on unsafe methods. Default `True`. |

Handlers receive the path parameters, the query parameters and the keys of the JSON body (or
the form fields) that their signature accepts. `request.env` is the environment of the
request's user, `request.json` the body, `request.session` the browser session. Raise
`modora.http.NotFound`, `Forbidden`, `BadRequest` … for HTTP errors; ORM errors become
the matching status ([HTTP API](../reference/http.md#errors)).

Another module extends a route by subclassing the controller and overriding the method; an
override without `@route` keeps the route.

## Packaging a module

A module meant for others is a Python project whose folder **is** the module: the
`pyproject.toml` written by `modora scaffold` builds a wheel that installs the files as
`modora/addons/<name>/` and registers the entry point:

```toml
[project]
name = "modora-library"
version = "0.1.0"
dependencies = ["modora>=0.1"]

[project.entry-points."modora.addons"]
library = "modora.addons.library"

[build-system]
requires = ["hatchling>=1.27"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
include = ["**"]
exclude = ["/pyproject.toml", "/README.md"]
dev-mode-dirs = [".."]

[tool.hatch.build.targets.wheel.sources]
"" = "modora/addons/library/"
```

Name distributions `modora-<vendor>-<name>`, and list the distributions of the modules
yours depends on in `dependencies`. `uv build` makes the wheel; `uv add --editable ./library`
uses the source folder while you work on it.

One server process runs one version of each module's code for every database it serves.
Each database records the version it has installed and catches up with
`modora module upgrade`.
