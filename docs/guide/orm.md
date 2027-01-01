# The ORM

Modora's ORM maps Python classes to database tables and works on **recordsets**: ordered sets
of records of one model, bound to an **environment** (a database cursor, a user and a
context). Everything in this guide works the same on PostgreSQL and SQLite.

The examples build a small library app: authors, books and loans.

## Models

A model is a class with a `_name` and fields. It is defined in an addon (see the
[module guide](modules.md)) and becomes a table when the addon is installed.

```python
from modora import api, fields, models


class LibraryAuthor(models.Model):
    _name = "library.author"
    _description = "Author"
    _order = "name"

    name = fields.Char(required=True, index=True)
    birth_year = fields.Integer()
    book_ids = fields.One2many("library.book", "author_id", string="Books")
    book_count = fields.Integer(compute="_compute_book_count")

    @api.depends("book_ids")
    def _compute_book_count(self):
        for author in self:
            author.book_count = len(author.book_ids)


class LibraryBook(models.Model):
    _name = "library.book"
    _description = "Book"
    _order = "title, id"
    _rec_name = "title"

    title = fields.Char(required=True)
    isbn = fields.Char(size=17, copy=False)
    author_id = fields.Many2one("library.author", required=True, ondelete="restrict")
    author_name = fields.Char(related="author_id.name")
    tag_ids = fields.Many2many("library.tag")
    pages = fields.Integer()
    price = fields.Float(digits=(16, 2))
    state = fields.Selection(
        [("available", "Available"), ("lent", "Lent"), ("lost", "Lost")],
        default="available", required=True,
    )
    published = fields.Date()
    cover = fields.Binary(attachment=True)

    _isbn_unique = models.UniqueIndex("isbn", message="Another book has this ISBN.")
    _pages_positive = models.Constraint("pages >= 0", "A book cannot have negative pages.")


class LibraryTag(models.Model):
    _name = "library.tag"
    _description = "Book tag"

    name = fields.Char(required=True)
```

The table is the model name with dots replaced by underscores (`library_book`), or `_table`.
Every model has the columns `id`, `create_uid`, `create_date`, `write_uid` and `write_date`
(set `_log_access = False` to leave out the last four), and a computed `display_name`.

| Attribute | Meaning |
|---|---|
| `_name` | The model name, `<app>.<entity>` in lowercase with dots. |
| `_description` | A human-readable name. |
| `_order` | Default order of searches: `"date desc, id desc"`. Default `id`. |
| `_rec_name` | The field shown as the record's name (`display_name`). Default `name` when the model has one. |
| `_inherit` | Extend a model, or build a new one from mixins (below). |
| `_inherits` | Delegation to another model (below). |
| `_table` | Table name, when the default does not suit. |
| `_parent_name` | The Many2one used by `child_of` / `parent_of`. Default `parent_id`. |

Three kinds of model exist:

| Class | Table | Use |
|---|---|---|
| `models.Model` | yes | Business records |
| `models.TransientModel` | yes, old rows deleted hourly | Wizards and dialogs |
| `models.AbstractModel` | no | Mixins: fields and methods shared by several models |

### Indexes and SQL constraints

`index=True` on a field creates an index on its column. Model attributes declare the others:

```python
_title_author_idx = models.Index("title", "author_id")
_open_loans_idx = models.Index("book_id", where="state = 'open'")       # partial index
_isbn_unique = models.UniqueIndex("isbn", message="Another book has this ISBN.")
_pages_positive = models.Constraint("pages >= 0", "A book cannot have negative pages.")
```

PostgreSQL uses a partial index only for searches whose condition it recognises, so write
`where` as the ORM asks: `active IS TRUE` for `("active", "=", True)`, not `active`.

They are named `<table>_<attribute>` (without the leading underscore). When the database
rejects a row, the `message` is raised as a `ValidationError`.

### Guards

A constraint looks at one row as it will be. A `Guard` also sees the row as it was, and other tables. The database
refuses the change, whether it comes from the ORM or not:

```python
_final = models.Guard(
    "update", "OLD.state = 'returned' AND {changed:book_id}", "A returned loan keeps its book."
)
_kept = models.Guard("delete", "OLD.state = 'returned'", "A returned loan is not deleted.")
```

The first argument is `"insert"`, `"update"` or `"delete"`, the second the condition under which the change is
refused: `OLD` is the row before, `NEW` the row after, and `{changed:a,b}` holds when one of these columns is
different. Write conditions that PostgreSQL and SQLite both understand. Guards are triggers. They are created and
changed with the schema, and put aside while an upgrade fills new columns and an archive is loaded. Use them for what
must never happen, and tell people earlier and in more detail in your methods.

## Fields

| Field | Python value | Notes |
|---|---|---|
| `Char(size=None, trim=True)` | `str` | `size` limits the length; values are stripped unless `trim=False` |
| `Text`, `Html` | `str` | Long text; `Html` is shown formatted by the web client |
| `Integer` | `int` | |
| `Float(digits=None)` | `float` | `digits=(16, 2)` stores an exact `NUMERIC(16, 2)` |
| `Monetary(currency_field="currency_id")` | `float` | An amount, stored as `NUMERIC` and [rounded to its currency](#amounts) |
| `Boolean` | `bool` | |
| `Date`, `Datetime` | `date`, `datetime` | Datetimes are naive UTC; people see them in [their own time](#days-and-time-zones) |
| `Selection(selection)` | `str` | `[(key, label), …]`, or the name of a method returning them |
| `Json` | any JSON value; empty is `None` | `jsonb` on PostgreSQL |
| `Binary(attachment=False)` | `bytes` | With `attachment=True` the bytes live in the file store, not in the table |
| `Many2one(comodel, ondelete="set null")` | recordset (0 or 1 record) | Foreign key; `ondelete` is `set null`, `restrict` or `cascade` |
| `One2many(comodel, inverse_name)` | recordset | The records whose Many2one `inverse_name` points here |
| `Many2many(comodel, relation=None, column1=None, column2=None)` | recordset | Through a relation table |

### Amounts

A `Monetary` field is rounded to the currency its `currency_field` names (default:
`currency_id`), whenever it is written, computed or changed in a form, and again when the
record's currency changes. Totals therefore add up to the cent, and a compute method reads
back the rounded value of what it just assigned:

```python
currency_id = fields.Many2one("locale.currency", required=True)
subtotal = fields.Monetary(compute="_compute_total", store=True)
tax = fields.Monetary(compute="_compute_total", store=True)
total = fields.Monetary(compute="_compute_total", store=True)
unit_cost = fields.Monetary(digits=(16, 4))  # four decimals, whatever the currency

@api.depends("line_ids.subtotal")
def _compute_total(self):
    for order in self:
        order.subtotal = sum(order.line_ids.mapped("subtotal"))
        order.tax = order.subtotal * 0.15
        order.total = order.subtotal + order.tax
```

A record without a currency keeps the amount as given. For amounts that are in no field, use
`currency.round(amount)`; compare them with `currency.is_zero(a - b)`.

Parameters every field accepts:

| Parameter | Meaning |
|---|---|
| `string` | Label (default: from the field name). Also the first positional argument of most fields. |
| `help` | Tooltip text. |
| `required`, `readonly` | Constraints for clients; `required` also makes the column `NOT NULL`. |
| `index` | Create an index on the column. |
| `default` | A value, or a function receiving the model: `default=lambda self: self.env.user`. |
| `copy` | Whether `copy()` duplicates the value (default true, except for One2many and computed fields). |
| `groups` | Comma-separated external ids of groups that may read and write the field. |
| `private` | Only code running as superuser reads, writes or searches it (secrets). |
| `compute`, `store`, `inverse`, `search`, `depends`, `precompute` | Computed fields, below. |
| `related` | A path such as `"author_id.name"`, below. |
| `translate` | One text per language (`Char`, `Text`, `Html`); see [translations](services.md#translations). |
| `per_company` | One value per company (scalar and Many2one fields): records read and write the value of `env.company`. |
| `same_company` | `Many2one` only: the linked record must belong to the record's company, or to none. |
| `domain`, `context` | Relational fields: the records a client may pick, and the context it uses. |

Empty values read as `None` for text, dates, selections and JSON, `0` or `0.0` for numbers,
`False` for booleans and an empty recordset for relations. Writing `False` or `None` clears a
field.

## Environment and recordsets

Server code reaches models through an **environment**, `self.env` inside model methods,
`request.env` in controllers and `env` in `modora shell`:

```python
books = env["library.book"]            # an empty recordset of the model
env.user                               # the current user (auth.user record)
env.company                            # the current company (org.company record)
env.lang                               # the language of the context, e.g. "en_US"
env.context                            # a read-only dict
env.ref("library.author_tolkien")      # the record with that external id
env.cr                                 # the cursor (one transaction)
```

A recordset is an ordered, immutable collection of records of one model:

```python
books = env["library.book"].search([("state", "=", "available")])
len(books)                             # number of records
for book in books:                     # each item is a recordset of one record
    print(book.title, book.author_id.name)
book = books[0]                        # one record; books[:3] is a recordset
books.ids                              # [3, 7, 9]
env["library.book"].browse([3, 7])     # recordset from ids, without a query
book.ensure_one()                      # raises unless exactly one record
books.exists()                         # those not deleted meanwhile
```

Reading or assigning a field (`book.title`) needs a recordset of exactly one record. For
several records, loop over them or use `mapped()`; to write the same values on all of them,
use `write()`.

Recordsets combine like sets, and keep their order:

```python
a | b                                  # union
a & b                                  # intersection
a - b                                  # difference
a == b                                 # same model and same ids (order ignored)
book in books                          # membership
```

Helpers that work on the whole recordset:

```python
books.filtered(lambda b: b.pages > 300)        # or filtered("tag_ids"): records with a value
books.filtered_domain([("pages", ">", 300)])   # a domain, checked in one query
books.mapped("author_id")                      # recordset of the authors (no duplicates)
books.mapped("author_id.name")                 # list of the names of those authors
books.mapped(lambda b: b.price * 2)
books.sorted("pages", reverse=True)            # or sorted(key=lambda b: …)
books.grouped("author_id")                     # {author: books of that author, …}
```

### Several companies

A user works in their default company and may be allowed others (`company_ids`). The web
client's company switcher picks the current company (`env.company`) and the companies whose
records are shown too (`env.companies`, from the context's `allowed_company_ids`): the company
alone, with its branches, all of them, or any choice. Whoever creates a company may work in it;
others are added on the company's form or on their own.

```python
class Supply(models.Model):
    _name = "library.supply"

    company_id = fields.Many2one("org.company")
    cost = fields.Float(per_company=True)                 # one cost per company
    supplier_id = fields.Many2one("library.supplier", same_company=True)

supply.with_company(paris).cost = 12.0                     # Paris's cost only
supply.with_company(lyon).cost                              # Lyon's cost (0.0 if none)
```

A `per_company` value is stored with the row (JSON keyed by company id), so reading it costs
no query of its own, and searching or sorting on it uses the current company's value.
`same_company=True` refuses (with a `ValidationError`) a link to a record of another company,
checked for the whole batch on `create` and `write`.

### Changing the environment

Each of these returns the same records in another environment:

```python
books.sudo()                           # as superuser: no access checks
books.with_user(user)                  # as another user
books.with_context(lang="fr_FR")       # with context keys added
books.with_company(company)            # with another current company
```

### Reading is batched

Reading a field on one record of a recordset loads it for every record of the recordset
(the *prefetch* set) in one query, so loops do not cost one query per record:

```python
for book in env["library.book"].search([]):    # 1 query: the search
    print(book.title, book.author_id.name)      # 1 query for the books' columns,
                                                # 1 query for all their authors' names
```

Values are cached for the transaction. Writes are buffered in the cache and sent to the
database in batches before the next search, before a commit, or when you call
`env.flush_all()`.

## Creating, reading, writing, deleting

```python
author = env["library.author"].create({"name": "Ursula K. Le Guin", "birth_year": 1929})
books = env["library.book"].create([                       # one INSERT for both
    {"title": "A Wizard of Earthsea", "author_id": author.id, "pages": 183},
    {"title": "The Dispossessed", "author_id": author.id, "pages": 387},
])

books.write({"state": "lent"})                             # one UPDATE for all of them
books[0].price = 12.5                                      # assignment writes too

data = books.read(["title", "pages"])                      # [{"id": …, "title": …, "pages": …}, …]
copy = books[0].copy({"title": "A Wizard of Earthsea (2nd)"})
books.unlink()                                             # delete
```

`create` takes a dict or a list of dicts and returns the new records. Relational values in
`create` and `write`:

* Many2one: an id or a record (`False` clears it).
* One2many and Many2many: a list of **commands**, built with `Command`:

```python
from modora import Command

author.write({"book_ids": [
    Command.create({"title": "The Lathe of Heaven"}),    # create a book and link it
    Command.update(book.id, {"pages": 184}),             # write on a linked record
    Command.link(other.id),                              # link an existing record
]})
author.write({"book_ids": [Command.delete(other.id)]})   # remove the link and delete the record
book.write({"tag_ids": [Command.link(tag.id)]})
book.write({"tag_ids": [Command.unlink(tag.id)]})        # remove the link, keep the record
book.write({"tag_ids": [Command.set(tags.ids)]})         # replace every link
book.write({"tag_ids": [Command.clear()]})               # remove every link
book.write({"tag_ids": tags.ids})                        # a plain list of ids means "set"
```

For a One2many, `unlink` deletes the child when its inverse Many2one is required, and clears
it otherwise.

## Searching

`search` takes a **domain**, a list of conditions:

```python
env["library.book"].search([("pages", ">", 300)])
env["library.book"].search([("author_id.name", "ilike", "guin")], order="pages desc", limit=10)
env["library.book"].search_count([("state", "=", "lent")])
env["library.book"].search_read([("state", "=", "lent")], ["title", "author_id"])
env["library.book"].search_fetch([("state", "=", "lent")], ["title", "pages"])  # search + load
```

A condition is `(field_path, operator, value)`. Conditions are joined with AND unless
prefixed with `"|"` (OR) or `"!"` (NOT), in prefix notation:

```python
# lent books, or available books with more than 300 pages
["|", ("state", "=", "lent"), "&", ("state", "=", "available"), ("pages", ">", 300)]
```

| Operator | Meaning |
|---|---|
| `=`, `!=`, `<`, `<=`, `>`, `>=` | Comparison. `("field", "=", False)` matches empty values. |
| `in`, `not in` | The value is a list. |
| `like`, `ilike` | Contains the text (`ilike`: case-insensitive). |
| `=like`, `=ilike` | SQL pattern with `%` and `_`. |
| `child_of`, `parent_of` | Hierarchies, through `_parent_name`. |
| `any`, `not any` | A relational field with at least one (no) record matching a sub-domain: `("book_ids", "any", [("pages", ">", 500)])`. |

Field paths follow relations (`"author_id.name"`, `"book_ids.tag_ids.name"`); the ORM turns
them into joins or subqueries. Domains sent by clients are data, never run as code.

### Grouping

`read_group` aggregates in SQL:

```python
env["library.book"].read_group(
    [("state", "!=", "lost")],
    groupby=["author_id"],
    aggregates=["__count", "pages:sum", "price:avg"],
)
# [{"author_id": 4, "__count": 2, "pages:sum": 570, "price:avg": 11.0}, …]
```

`groupby` items are stored fields, with `:day`, `:week`, `:month`, `:quarter` or `:year` for
dates (`"published:year"`). Aggregate functions: `sum`, `avg`, `min`, `max`, `count`,
`count_distinct`, `bool_and`, `bool_or`.

### Days and time zones

A `Datetime` is a moment, stored in UTC and in UTC everywhere in code and in the API. A day begins
at another moment in each time zone, so what is about days goes by the time zone of the user,
`env.zone` (from `context["tz"]`; UTC when nobody's is known, as in most scheduled actions):

* `fields.Date.today(self)` is the day where the user is, and `default=fields.Date.today` gives
  that day too. `fields.Date.today()` without anything is the day in UTC;
* the periods of `read_group` (`"create_date:month"`), of pivot tables, charts and dashboards;
* a datetime compared with a day in a domain: `("create_date", ">=", "2026-01-01")` finds what was
  made since that day began for the user. With a time, `"2026-01-01 00:00:00"`, it is UTC.

For somebody else's day, take their zone: `fields.Date.today(self.with_context(tz=user.tz))`.
`modora.tools.timezones` has `to_local`, `to_utc` and `day_start` for the rest.

## Computed fields

A computed field is set by a method that receives **all** the records to compute:

```python
class LibraryLoan(models.Model):
    _name = "library.loan"
    _description = "Loan"

    book_id = fields.Many2one("library.book", required=True)
    state = fields.Selection([("open", "Open"), ("returned", "Returned")], default="open")
    date_start = fields.Date(default=fields.Date.today, required=True)
    date_due = fields.Date(compute="_compute_date_due", store=True, readonly=False)
    days = fields.Integer(default=21)
    late = fields.Boolean(compute="_compute_late", search="_search_late")

    @api.depends("date_start", "days")
    def _compute_date_due(self):
        for loan in self:
            loan.date_due = loan.date_start + timedelta(days=loan.days)

    @api.depends("date_due")
    def _compute_late(self):
        today = fields.Date.today(self)
        for loan in self:
            loan.late = bool(loan.date_due and loan.date_due < today)

    def _search_late(self, operator, value):
        if (operator, value) in (("=", True), ("!=", False)):
            return [("date_due", "<", fields.Date.today(self))]
        return ["|", ("date_due", "=", False), ("date_due", ">=", fields.Date.today(self))]
```

* `@api.depends` lists the field paths the method reads. When one of them changes, the field
  is recomputed, also through relations (`"line_ids.subtotal"`).
* A **stored** field (`store=True`) has a column: it can be searched, sorted and grouped,
  and is recomputed when its dependencies change, in one batch at the next flush.
* A non-stored field is computed when read and cached for the transaction. It is searchable
  only with a `search` method, which returns a domain for `(operator, value)`.
* `readonly=False` on a stored computed field lets users override the value; `inverse` names
  a method that writes a changed value back to the fields it is computed from.
* `precompute=True` computes a stored field before the record is inserted, which saves an
  `UPDATE` right after the `INSERT`.

A **related** field is a computed field following a path: `related="author_id.name"`. It is
read-only unless declared `readonly=False` (then writing it writes the target record), and
searchable through the path. `store=True` makes it a stored field.

## Constraints and onchange

```python
@api.constrains("date_start", "days")
def _check_days(self):
    for loan in self:
        if loan.days <= 0:
            raise ValidationError(f"Loan of {loan.book_id.title}: days must be positive.")
```

`@api.constrains` methods run after `create` and `write` change one of the named fields, on
all the changed records; raising `ValidationError` rolls the operation back.

`@api.onchange` methods run in the web client's forms, on an in-memory record, when a field
changes. They may set other fields and return a warning:

```python
@api.onchange("book_id")
def _onchange_book(self):
    if self.book_id.state == "lost":
        return {"warning": {"title": "Lost book", "message": "This book is marked lost."}}
```

A line of a record sees the record it is in as it stands in the form, changes that are not saved
yet included: `self.loan_id.member_id` works in a line's method before the loan exists.

A new form begins with the fields' defaults. Defaults of One2many fields are commands and show as
new rows: `{"line_ids": [Command.create({"book_id": 7})]}`.

## Methods and actions

A model method receives a recordset as `self` and should work on all of it:

```python
def action_return(self):
    """Called by a form button on the selected loans."""
    self.write({"state": "returned"})
    self.mapped("book_id").write({"state": "available"})
    return True
```

* Methods whose names do not start with `_` are **public**: clients may call them over RPC.
  The access rules still apply to what the method reads and writes, as the calling user. Mark
  other methods `@api.private`, or start their name with `_`.
* `@api.model` documents a method whose `self` is the model, not records.
* `@api.automatable` lets administrators call the method without code: from inbound
  webhooks and automation rules (see the services guide), as the user they choose.
* `@api.batch_action("Mark as done", icon="check")` offers a public method in the model's lists,
  for the records the user selected: it gets all of them in one call. `confirm="Sure?"` asks
  first, `groups="shop.group_manager"` limits who sees it, and `access="read"` offers it to users
  who may not change the records. The method may return an action to open.
* `@api.tool()` offers a public method to the assistant Ora as a tool; its type hints and
  docstring describe it to the model. Use `@api.tool(confirm=True)` when it changes data or
  sends something out: Ora proposes the call and the user approves it (see the AI guide).
  With `listed=True` Ora finds it among the actions of the records instead of in every request.
* Errors for users are exceptions from `modora.exceptions`: `UserError` (a message),
  `ValidationError` (invalid values), `AccessError`, `MissingError`,
  `ConflictError` (somebody else changed the record meanwhile).

## Inheritance

### Extending a model from another module

A class with `_inherit` and no `_name` adds fields and methods to an existing model. The
model is assembled from every installed module's definitions, in dependency order, so
`super()` runs through all of them:

```python
class LibraryLoanFine(models.Model):
    _inherit = "library.loan"

    fine = fields.Float(digits=(16, 2))
    state = fields.Selection(selection_add=[("fined", "Fined")])   # extend a selection

    def action_return(self):
        result = super().action_return()
        late = self.filtered("late")
        late.write({"state": "fined", "fine": 2.0})
        return result
```

Give each class a distinct Python name within a module: a module's models are the classes
bound at module level, so a second `class LibraryBook` replaces the first.

Redefining a field merges the new parameters into the existing definition:
`title = fields.Char(required=False)`. Each database composes its own classes from the
modules **it** has installed, so two databases on one server may have different extensions.

### Mixins

`_inherit` together with `_name` creates a new model with the fields and methods of the
listed ones, usually abstract models:

```python
class ReviewedMixin(models.AbstractModel):
    _name = "library.mixin.reviewed"
    _description = "Reviewed records"

    reviewed_by = fields.Many2one("auth.user")
    reviewed_on = fields.Datetime()

    def action_review(self):
        self.write({"reviewed_by": self.env.user.id, "reviewed_on": fields.Datetime.now()})


class LibraryReview(models.Model):
    _name = "library.review"
    _inherit = ["library.mixin.reviewed"]
    _description = "Review"

    book_id = fields.Many2one("library.book", required=True)
    text = fields.Text()
```

The `mail.thread` mixin of the `mail` addon is an example: it gives a model messages,
followers and activities ([mail](services.md#mail)).

### Delegation

`_inherits` makes each record point to a record of another model whose fields it shows as its
own; creating one creates the other:

```python
class LibraryMember(models.Model):
    _name = "library.member"
    _inherits = {"contact.contact": "contact_id"}
    _description = "Member"

    contact_id = fields.Many2one("contact.contact", required=True, ondelete="cascade")
    card_number = fields.Char()
```

## Access control

The ORM checks access for the environment's user in `search`, `read`, `create`, `write` and
`unlink`. Rules are records of `sys.access`, usually loaded from a CSV file of the module:

```text
id,name,model,group_id,operations,domain
access_book_user,Books,library.book,base.group_user,r,
access_book_librarian,Books,library.book,group_librarian,crud,
access_loan_own,Own loans,library.loan,base.group_user,cr,"[('create_uid', '=', user.id)]"
```

* `operations` holds the letters `c`reate, `r`ead, `u`pdate and `d`elete.
* A row without `group_id` applies to every user. A model without any row is closed to
  everyone but the superuser.
* An operation is allowed when one of the user's rows grants it, on the union of those rows'
  `domain`s (an empty domain: every record). Domains can use `user`, `uid` and `company_ids`.
* `sudo()` skips the checks in trusted server code.
* The web client follows the rules: a user who may not write a record gets its form to read, and
  *New*, *Import* and *Delete* show only where they are allowed. The `create=False`,
  `edit=False` and `delete=False` attributes of a view take them away from everyone.
* `groups=` on a field restricts it to some groups; `private=True` to superuser code. Such a
  field cannot be read, exported, searched on, sorted by or grouped by by other users, through
  a relation or not. Give `groups=` to sensitive values and `private=True` to secrets.
* `ai=False` on a field keeps it from the assistant: Ora never reads, searches, groups,
  describes or writes it, so its values are never sent to a model provider (salaries, health
  data). Private fields are kept from it too.
* An attachment of a record (`res_model`, `res_id`) is reached only by users who may read that
  record, unless it is `public`.

Groups are `auth.group` records; a group's `implied_ids` are granted with it. See
[security files](modules.md#groups-and-access-rules).

### The public API is the boundary

Every public method of a model can be called over RPC by any signed-in user, and the
assistant Ora acts with exactly the user's API rights. So a public method that elevates with
`sudo()` must check the caller first:

```python
def action_archive_all(self):
    self.check_access("write")             # the caller's rights, before elevating
    self.sudo()._archive_related()
    return True
```

Two tests keep this reviewed: `packages/modora/tests/addons/test_access_matrix.py` fails when a
new public method calls `sudo()` until it is listed with the reason it is safe, and compares
`access_matrix.txt` (every model × group: operations, record rules and hidden fields) with the
current rules, so any change to access shows in review. After a deliberate change, rewrite the
snapshot with `MODORA_UPDATE_SNAPSHOTS=1 uv run pytest packages/modora/tests/addons/test_access_matrix.py`
and commit it. `tests/test_access_adversarial.py` makes a plain user try to read, write
and search outside their rights through RPC and REST.

## SQL

When the ORM does not fit, run SQL with `sql()` and bind parameters:

```python
from modora.tools import sql

env.flush_all()                         # send pending writes before reading tables
rows = env.cr.execute(sql(
    "SELECT author_id, count(*) FROM library_book WHERE state = :state GROUP BY author_id",
    state="lent",
)).fetchall()

env.cr.execute(sql("UPDATE library_book SET state = 'lost' WHERE id IN :ids", ids=[3, 7]))
env["library.book"].invalidate_model(["state"])   # forget the cached values you changed
```

`cr.execute` takes `sql()` text or a SQLAlchemy Core statement, never a plain string, and the
named binds work on both databases (list values expand for `IN :ids`). `env.cr.dialect` is
`"postgresql"` or `"sqlite"` for the rare statement that differs.

## Transactions

An HTTP request, a job and a CLI command each run in one transaction: committed at the end,
rolled back on an error. A request or job that fails on a conflicting concurrent write
(a serialization failure or lock timeout) runs again, up to five times. In `modora shell`
nothing is committed until you call `env.cr.commit()`.

Inside a transaction, `env.cr.savepoint()` gives a nested part that can fail on its own:

```python
try:
    with env.cr.savepoint():
        risky.write({"isbn": isbn})
except ValidationError:
    pass                                 # the rest of the transaction goes on
```

## Performance rules

* Work on recordsets, not on records one at a time: `books.write(vals)`, not a loop of
  writes; `create([...])` with a list.
* Read through the recordset you have (`books.mapped("author_id.name")`); the prefetch loads
  each field for all of them at once.
* Push aggregation to the database: `read_group`, `search_count`.
* Store computed fields that are searched, sorted or grouped, and index the fields you
  search on.
* Write performance contracts in tests with `assertQueryCount` ([testing](testing.md)): the
  number of queries of a batch operation must not grow with the number of records.
