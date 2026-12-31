# Views: the `ui` reference

Views are defined in Python, in the model's class, by methods decorated with `@view` that
return a tree of `ui` nodes. They run when the module is installed or upgraded; the result
is checked against the model, stored, and sent to the web client as JSON.

```python
from modora import fields, models, ui, view


class LibraryBook(models.Model):
    _name = "library.book"
    ...

    @view(id="book_list", type="list")
    def _view_list(self):
        return ui.list(
            ui.field("title"),
            ui.field("author_id"),
            ui.field("pages", sum="Pages"),
            ui.field("state", widget="badge"),
        )
```

## `@view`

`@view(id, type=None, inherit_id=None, mode=None, priority=16)`

| Argument | Meaning |
|---|---|
| `id` | The view's external id within the module: `book_list` becomes `library.book_list`. |
| `type` | `list`, `form`, `search`, `kanban`, `pivot`, `graph`, `calendar`, `activity` or `dashboard`. An inheriting view takes the type of its parent. |
| `inherit_id` | The view to change: `"module.id"`, or `"id"` in the same module. |
| `mode` | `"extension"` (default with `inherit_id`): change the parent wherever it is shown. `"primary"`: a separate view that starts from the parent's. |
| `priority` | Among a model's primary views of one type, the lowest opens by default. |

A view method receives an empty recordset of its model (`self` holds no records) and is
never callable over RPC. A model without a view of some type gets a generated one with its
fields.

## Building nodes

Every `ui` function returns a node. Positional arguments are children; keyword arguments are
attributes. A trailing underscore is dropped (`class_` → `class`, `for_` → `for`) and `None`
values are left out. Attribute values are JSON values: strings, numbers, booleans, lists and
objects.

The tree is checked when the module is installed. An unknown tag or attribute, a field the
model does not have, a button calling a method that is not public, or two nodes with the same
tag and name fail the install with a message that names the view and the node:

```text
library.book_form: form > sheet > group[main] > field[nope]: library.book has no field 'nope'
```

## View types

### `ui.list`

`ui.list(*children, **attrs)`: one row per record, with `field` columns and `button`s.

| Attribute | Meaning |
|---|---|
| `string` | Title. |
| `editable` | `"top"` or `"bottom"`: a click edits the row in place and New adds one there (on phones and in groups they open in the form). |
| `text_rows` | Lines that hold a text across the table, such as headings and notes: `{"by": "kind", "text": "description", "headings": ["section"], "notes": ["note"]}`. `by` is a selection field and `text` the field with the text, both in the list (`by` with `column_invisible=True`). Each value gets a button beside *Add a line*. |
| `default_order` | Order of the rows: `"date desc, id desc"`. |
| `create`, `delete` | `False` hides the buttons. |
| `limit` | Records per page (default 80). |
| `parent` | For a stored view of lines: the model of the records that have them, for conditions on `parent.<field>`. |

In a list, a `field` also takes `sum` or `avg` (the label of a total under the column),
`optional` (`"show"` or `"hide"`: the user may toggle the column, also in the lines of a form) and `column_invisible` (an
expression on the parent record, for subviews).

### `ui.form`

`ui.form(*children, **attrs)`: one record. Usually a `header`, a `sheet`, and a `chatter`
for models with the `mail.thread` mixin.

```python
@view(id="book_form", type="form")
def _view_form(self):
    return ui.form(
        ui.header(
            ui.button("action_lend", string="Lend", class_="md-primary",
                      invisible="state != 'available'"),
            ui.field("state", widget="statusbar"),
        ),
        ui.sheet(
            ui.stat_buttons(
                ui.stat_button("library.action_book_loans", type="action", string="Loans",
                               icon="history", count="loan_count"),
            ),
            ui.group(
                ui.group(ui.field("title"), ui.field("author_id"), name="main"),
                ui.group(ui.field("pages"), ui.field("price"), name="details"),
            ),
            ui.notebook(
                ui.page("Loans",
                    ui.field("loan_ids",
                        ui.list(ui.field("date_start"), ui.field("date_due"), editable="bottom")),
                    name="loans"),
                ui.page("Notes", ui.field("notes", nolabel=True), name="notes"),
            ),
        ),
        ui.chatter(),
    )
```

| Attribute | Meaning |
|---|---|
| `string` | Title. |
| `create`, `edit`, `delete` | `False` disables the action. |

In a form, a `field` also takes `nolabel=True` (no label beside it).

### `ui.search`

`ui.search(*children)`: the search bar of lists and kanban views.

```python
@view(id="book_search", type="search")
def _view_search(self):
    return ui.search(
        ui.field("title"),
        ui.field("author_id"),
        ui.field("isbn", filter_domain="[('isbn', '=like', self + '%')]"),
        ui.filter("available", "Available", domain=[("state", "=", "available")]),
        ui.filter("long", "Long", domain=[("pages", ">", 500)]),
        ui.separator(),
        ui.filter("published", "Published", domain="[('published', '<=', today)]"),
        ui.group_by("author_id"),
        ui.group_by("state", "Status"),
    )
```

* A `field` is offered when the user types: `("<field>", "ilike", text)`, or its
  `filter_domain` with `self` standing for the text (`operator` changes `ilike`).
* A `filter` is a predefined domain. Filters next to each other are combined with OR; groups
  separated by `separator()` are combined with AND.
* A `group_by` groups the records by a stored field.

A window action can switch filters on at start with its context:
`action(..., context={"search_defaults": ["available"]})`.

### `ui.kanban`

`ui.kanban(*children, **attrs)`: cards; the children are the layout of one card.

```python
@view(id="book_kanban", type="kanban")
def _view_kanban(self):
    return ui.kanban(
        ui.field("cover", widget="image", options={"size": 64}),
        ui.div(ui.field("title"), name="title"),
        ui.field("author_id"),
        ui.field("tag_ids"),
        default_group_by="state",
    )
```

| Attribute | Meaning |
|---|---|
| `default_group_by` | Columns by a Many2one or selection field; cards move between columns by drag and drop. |
| `sum` | A stored number field, totalled on each column. |
| `progress` | A stored selection field: each column shows a bar of how its records are spread over the values. |
| `quick_create` | `False`: no New button on the columns. |
| `limit` | Cards a column loads at a time (default 40). |
| `default_order`, `create`, `string` | As for lists. |

### `ui.pivot`

`ui.pivot(*fields, **attrs)`: a table of groups with totals. Only `field` nodes, each with a
`role`:

| `role` | Meaning |
|---|---|
| `"row"` (default), `"column"` | Groups by the field, the first one outermost. Dates take an `interval`: `"year"`, `"quarter"`, `"month"` (default), `"week"` or `"day"`. |
| `"measure"` | Shows a stored number, by its `aggregate`: `"sum"` (default), `"avg"`, `"min"` or `"max"`. Without a measure the records are counted. |

```python
@view(id="book_pivot", type="pivot")
def _view_pivot(self):
    return ui.pivot(
        ui.field("author_id"),
        ui.field("published", role="column", interval="year"),
        ui.field("pages", role="measure"),
        default_order="pages desc",
    )
```

`default_order` names a measure of the view: how the rows are sorted. Users may change the
groupings and measures; the view says what they start with. As a tile of a dashboard, a pivot with
`limit=6` asks the database for its first six rows only; it needs a `default_order`.

### `ui.graph`

`ui.graph(*fields, **attrs)`: the same groups as a chart. The first `field` is the axis, a
second one makes the series (`role="group"`, the default), and `role="measure"` is what is
drawn: several measures stand side by side when there is no second grouping. `interval` and
`aggregate` are those of `ui.pivot`.

| Attribute | Meaning |
|---|---|
| `type` | `"bar"` (default), `"line"` or `"pie"`. |
| `stacked` | `False` puts the series side by side. |
| `cumulative` | `True` draws running totals. |

### `ui.calendar`

`ui.calendar(*fields, **attrs)`: records on the days and hours they happen. The children are
the `field`s shown on a record's card.

```python
@view(id="visit_calendar", type="calendar")
def _view_calendar(self):
    return ui.calendar(
        ui.field("user_id", filter=True),
        ui.field("place"),
        date_start="start", date_stop="stop", all_day="all_day", color="user_id",
    )
```

| Attribute | Meaning |
|---|---|
| `date_start` | The stored date or datetime field a record begins with. Required. |
| `date_stop` | The field of the same type it ends with: records can then be made longer and shorter. |
| `all_day` | A Boolean field, beside datetimes: the record takes whole days, stored as its first and last day at midnight UTC. |
| `color` | A Many2one, selection, integer or Boolean field that gives the colour. |
| `mode` | `"month"` (default), `"week"` or `"day"`: what opens first. |
| `quick_create` | `False`: a click on free room opens the form instead of asking for a name. |
| `create`, `edit`, `delete` | `False` takes the action away. |
| `limit` | Records shown at once (default 2,000). |

A `field` with `filter=True` (Many2one, Many2many, selection or Boolean) is offered above the
calendar, to hide some of its values.

### `ui.activity`

`ui.activity(*fields, **attrs)`: what there is to do about the records of a model with the
`mail.thread` mixin, a row per record and a column per kind of activity. The children are the
`field`s shown under a record's name. Attributes: `string`, `limit` (records per page, 80).
Without a declared view, naming `"activity"` in an action's `views` is enough.

### `ui.dashboard`

`ui.dashboard(*tiles, **attrs)`: numbers, charts and short lists on one page.

```python
@view(id="loan_dashboard", type="dashboard")
def _view_dashboard(self):
    return ui.dashboard(
        ui.kpi("Loans this month", date="date"),
        ui.kpi("Late", domain=[("state", "=", "late")], good="down"),
        ui.tile("Loans by month", ui.graph(ui.field("date")), date="date", last="12 months",
                width=2),
        ui.tile("New members", ui.list(ui.field("name"), limit=5), model="library.member",
                action="library.action_members"),
    )
```

Open it with an action whose `views` are `("dashboard",)`. An app whose first menu opens that
action has the dashboard as its home. Where a model has several, the action names one:
`action(..., views=("dashboard",), view="library.loan_dashboard")`. Give each number and tile a
`name`: the studio changes only those it can name.

`ui.kpi(title, **attrs)` is one number: how many records there are, or an `aggregate` of a
`measure`.

| Attribute | Meaning |
|---|---|
| `measure`, `aggregate` | A stored number field, and `"sum"` (default), `"avg"`, `"min"` or `"max"`. |
| `date`, `period` | A date field: the number is that of the running `"day"`, `"week"`, `"month"` (default), `"quarter"` or `"year"`, compared with the same stretch of the one before. |
| `good` | `"up"` (default) or `"down"`: which change is shown as a good one. |
| `icon` | An icon name. |

`ui.tile(title, view, **attrs)` holds one `ui.graph`, `ui.pivot` or `ui.list`.

| Attribute | Meaning |
|---|---|
| `date`, `last` | Only the records of the `last` days, weeks, months, quarters or years (`"30 days"`, `"12 months"`), the running one included. |
| `width` | 1 to 4 of the four columns. |

Both take `name` (for inheriting views), `model` (default: the view's), `domain` (a list, or an
expression with `uid` and `today`) and `action`: the external id of the action that lists the
records. Without one, a click lists the records of the view's own model.

## Content nodes

| Function | Where | Attributes |
|---|---|---|
| `ui.field(name, *subviews, **attrs)` | all (pivots and graphs: only those above) | `string`, `widget`, `options`, `invisible`, `readonly`, `required`, `domain`, `context`, `help`, `placeholder`, plus the per-view ones above; `views` and `mode` for One2many and Many2many fields in forms and kanban cards |
| `ui.button(name, **attrs)` | form, list, kanban | `string`, `type`, `action`, `class_`, `icon`, `invisible`, `context`, `confirm`, `help` |
| `ui.header(*children)` | form | `invisible` |
| `ui.stat_buttons(*buttons)` | form, first in the sheet | `invisible` |
| `ui.stat_button(name, **attrs)` | inside `stat_buttons` | `string`, `count`, `counts`, `icon`, `type`, `action`, `invisible`, `context`, `help` |
| `ui.sheet(*children)` | form | `class_` |
| `ui.group(*children)` | form | `name`, `string`, `col`, `invisible`, `class_` |
| `ui.notebook(*pages)` | form | `name`, `invisible`, `class_` |
| `ui.page(string, *children)` | inside a notebook | `name`, `invisible` |
| `ui.separator(string=None)` | form, search, kanban | `name`, `invisible` |
| `ui.label(for_)` | form | `string`, `invisible`, `class_` |
| `ui.div(*children)` | form, kanban | `name`, `invisible`, `class_` |
| `ui.chatter()` | form, after the sheet | `invisible` |
| `ui.filter(name, string)` | search | `domain`, `context`, `help`, `invisible` |
| `ui.group_by(field, string=None)` | search | `name` (default `group_by_<field>`), `invisible` |
| `ui.custom_fields()` | form, list, search | none: replaced by the model's custom fields (models with `_custom_fields = True`; form fields, optional list columns, or search fields and group-bys) |

`header` and `sheet` appear once, directly in the form; pages only inside notebooks.
`stat_buttons` appears once, in the sheet.

In the web client the header's buttons float in a bar above the form, with the Print menu
(the model's reports) and Delete, and its status field in a second bar beside it; the sheet
starts with the record's title and its related-record buttons; a bar with Save and Discard
floats at the bottom while there are unsaved changes.

### Fields

* **Relational subviews.** The children of a One2many or Many2many field in a form or kanban
  are the views used to show its records: `ui.field("loan_ids", ui.list(...), ui.form(...))`.
  They are views of the related model, so their fields are that model's.
* **`views`** names views that exist, by type: `views={"list": "library.loan_list", "form":
  "library.loan_form"}`. Each is a primary view of the related model; the install fails when it
  does not exist. Changes that other modules or the studio make to it show here too. A view in
  place wins over a named one, and a type with neither shows the model's default view (the
  first by `priority`, or one made from its fields).
* **`mode`** says which of `list` and `kanban` show the records, the first at once:
  `mode="list,kanban"`. Without it, the list. With both there is a switch, and each user's choice
  is kept. A board shows a card per line, laid out by the `ui.kanban` view; lines move by their
  handle there too when one of the views has the `handle` field. On phones lines are always
  cards: the board, or the columns of the list one below the other.
* **Many lines** show 80 at a time with a pager, or as many as the `limit` of their list. The rest
  are read when their page shows, so a record of thousands of lines opens as fast as a small one.
  `sum` and `avg` on a numeric column give its total under the lines. Totals come from the server
  and count every line, with the changes that are not saved yet.
* A One2many, and a Many2many with views or a `mode`, shows its records as lines; another
  Many2many shows tags. A view in place may use `parent.<field>`; one that is stored may too
  once it says whose lines it shows, `ui.form(..., parent="library.member")`. Opened alone, it
  has no parent: `parent.<field>` is then empty.
* **A line opens in its form**, over the form of its record (a page of its own on phones): with a
  click on the row, or, when the list has `editable`, with the button at the end of the row. A
  model without a form gets one with the list's columns. The form may have tabs, conditions and
  lines of its own. What is changed there is kept with the record, and saved or discarded with it.
* **`domain`** limits the records offered by a relational field; **`context`** is passed to
  the calls it makes (`{"default_author_id": …}` sets defaults of records created from it).
* **`options`** is an object of widget settings (below).

### Buttons

`ui.button("action_lend", string="Lend")` calls the public method `action_lend` of the model
on the form's record (or on the row of a list), after saving it. A method may return an
action for the client to open, or `True`.

While the call runs, the button shows a spinner and takes no other click, and the form's other
buttons wait too, so a method is not called twice by a double click. When it fails, the message
shows at the top of the form and the button works again. This is a help for the user, not a lock:
a method that must not run twice (a payment, a message sent) still checks the record's state.

| Attribute | Meaning |
|---|---|
| `type` | `"object"` (default): `name` is a method of the model. `"action"`: `name` is the external id of an action to open. |
| `action` | With `type="action"`: the external id of the action, when `name` is a name of the button's own (for others to find it by). |
| `class_` | `md-primary` for the main action of a form; `md-danger`, `md-success`, `md-link`. |
| `icon` | An icon name of the client (`print`, `check`, `mail`…), or a short text, such as a symbol, shown before the label. |
| `confirm` | A question the user must accept first. |
| `context` | Context keys for the call. |

An action (`type="action"`) opens or runs with the record of the button. A `server` action runs on
it: its groups and its condition are checked then, and a button whose action the user is not
offered is left out of the view. Its question (`confirm`) is asked when the button has none.

`ui.button` in a `ui.list` stands at the end of each row and works on that row.

### Related-record buttons

`ui.stat_button` shows an icon, a number and a label at the top of the sheet: the orders of a
customer, the people of a company. `count` names a field of the model (usually a computed
`Integer` counted for the whole batch with one `read_group`) whose value is the number; without
it the button shows its label alone. With `type="action"` and `counts=True` no field is needed:
the number is that of the records the action lists for this record, for the user who looks, and
all such numbers of a form take one request with one query per model. Clicking it works like a `button`: it saves the record,
then calls the method or opens the action.

```python
@view(id="book_form", type="form")
def _view_form(self):
    return ui.form(
        ui.sheet(
            ui.stat_buttons(
                ui.stat_button("library.action_book_loans", type="action", string="Loans",
                               icon="history", count="loan_count"),
                ui.stat_button("action_open_author", string="Author", icon="user",
                               invisible="not author_id"),
            ),
            ...
        ),
    )
```

An action opened from a form knows the record: its `domain` and `context`, written as
expression texts in the data file, use `active_id`. The record stays in the address
(`/web/books/7/book-loans`), so a reload shows the same records:

```python
action("action_book_loans", "Loans of the book", "library.loan", path="book-loans",
       domain="[('book_id', '=', active_id)]", context="{'default_book_id': active_id}")
```

Another module adds its button with view inheritance:

```python
@view(id="book_form_fines", inherit_id="library.book_form")
def _view_form_fines(self):
    return ui.inherit(
        ui.inside(ui.stat_buttons(),
                  ui.stat_button("library_fines.action_book_fines", type="action",
                                 string="Fines", icon="doc", count="fine_count")),
    )
```

## Expressions

`invisible`, `readonly`, `required` and `column_invisible` take `True`, `False` or an
**expression** evaluated on the record shown; `domain`, `filter_domain` and `context` take a
value or an expression that builds one:

```python
ui.button("action_lend", string="Lend", invisible="state != 'available'")
ui.field("date_due", readonly="state == 'returned'", required="days > 0")
ui.field("member_id", domain="[('company_id', '=', company_id)]")
ui.field("price", invisible="not pages or pages < 10")
```

Expressions are a small subset of Python, parsed when the module is installed (they are never
run as code) and evaluated in the browser:

| Element | Example |
|---|---|
| Literals | `'draft'`, `3`, `2.5`, `True`, `None`, `[1, 2]`, `{'key': 1}` |
| Fields of the record | `state`, `author_id` (an id or `False`), `tag_ids` (a list of ids) |
| The record holding a subview | `parent.state` |
| Other names | `id` (false for a new record), `uid` (the user's id), `today` (`'YYYY-MM-DD'`), `self` (the searched text, in `filter_domain`) |
| Logic | `not`, `and`, `or`, `a if test else b` |
| Comparisons | `==`, `!=`, `<`, `<=`, `>`, `>=` (chains too), `in`, `not in` |
| Arithmetic | `+`, `-`, `*`, `/`, `//`, `%`, unary `-` |
| Functions | `len(x)`, `context.get('key', default)`, `context['key']` |

Every name must be a field of the model (of the parent model for `parent.*`); the install
fails otherwise. Ordering compares two numbers or two strings only, and an operation on
unsuitable values (`1 / 0`, `1 + 'a'`) gives `null` instead of an error.

## Widgets

A field is shown by the widget named in `widget=`, else by the one for its type.

| Widget | For | Options |
|---|---|---|
| `char`, `email`, `phone`, `url` | Char: one line; the last three link to the address, number or site when read-only, and ask a phone for the keyboard that fits | `password: true` hides the text, also read-only |
| `text`, `html` | Text (several lines; Ctrl+Enter commits), Html (formatted, with a small toolbar; shown sanitized) | |
| `integer`, `float`, `monetary` | numbers in the user's format; arrow keys step, Shift steps by ten | |
| `float_time` | Float as hours and minutes (`8:30`; `1h 30m` and `90m` are understood) | |
| `boolean` | Boolean: a switch in forms, a check box in lists | |
| `checkbox` | Boolean as a check box in forms too | |
| `date`, `datetime` | dates, typed in the user's format or picked from a calendar (and a list of times) | shown in the user's language and time zone |
| `selection` | Selection | |
| `json` | Json | |
| `binary` | Binary: name and size, download, replace, remove, drop a file | `filename="<field>"` names the Char field holding the file's name; `accept` limits the file types |
| `image` | Binary holding an image, with a preview; initials of the record's name without one | `size` in pixels (default 96), `round: true`. A phone offers its camera |
| `many2one` | Many2one: search while typing; create the typed name, create and edit it in a dialog, search more in a dialog; open the record in a dialog | `no_create: true` leaves out creating, `no_quick_create: true` only the one-step "Create", `no_open: true` the open button |
| `many2one_avatar` | Many2one with the record's picture, or its initials | `image`: the comodel's image field (without it, initials only) |
| `many2many_tags` (default for Many2many) | Many2many as tags: search, create and search more as for `many2one`; Backspace in the empty input removes the last tag | `color_field`: the comodel's Integer field holding each tag's colour |
| `one2many`, `many2many_list` | x2many as a list of lines (its `ui.list` subview), edited in place with `editable` and else in their form; with a `handle` column, lines are moved by dragging (mouse or touch) or with the keyboard (Space lifts a line, the arrow keys move it, Space drops it; Alt+arrow moves it at once) | |
| `statusbar` | Selection, in a form header | `visible`: the keys to show; `clickable: true` lets the user change the state |
| `badge` | Selection or Char, as a coloured badge | |
| `priority` | Selection or Integer, as stars | `max` for an Integer (default 3) |
| `handle` | Integer `sequence` field in a list: drag rows to reorder | |

An unknown widget falls back to the type's widget. Modules can add their own widgets: see
[web client widgets](../guide/services.md#web-client-widgets).

## Inheriting views

A module changes another module's view with an extension view: `inherit_id` names the view,
and the method returns `ui.inherit(...)` with the changes, applied in order:

```python
class LibraryBookFine(models.Model):
    _inherit = "library.book"

    fine_total = fields.Float()

    @view(id="book_form_fines", inherit_id="library.book_form")
    def _view_form_fines(self):
        return ui.inherit(
            ui.after(ui.field("price"), ui.field("fine_total")),
            ui.inside(ui.header(), ui.button("action_reset_fines", string="Reset fines")),
            ui.attributes(ui.field("author_id"), readonly="state != 'available'"),
            ui.xpath("//page[@name='notes']", position="replace")(),
            ui.xpath("//page[@name='loans']//list", position="inside")(ui.field("fine")),
        )
```

| Change | Effect |
|---|---|
| `ui.before(target, *nodes)` | Insert nodes before the target. |
| `ui.after(target, *nodes)` | Insert nodes after the target. |
| `ui.inside(target, *nodes)` | Append nodes to the target's children. |
| `ui.replace(target, *nodes)` | Replace the target; with no nodes, remove it. |
| `ui.attributes(target, **attrs)` | Set attributes of the target. |
| `ui.xpath(expr, position="inside")(*nodes)` | Any XPath selection, for targets the others cannot name. |

A **target** is a node with only its tag and name: `ui.field("price")`,
`ui.group(name="main")`, `ui.label("price")`, `ui.header()`. It selects that node outside
relational subviews, and it must match exactly one node. Pages need a title when built, so
select them with `ui.xpath("//page[@name='notes']", …)`. Name the groups, pages and other containers your views have,
so that other modules can target them; never select by a visible string, since those are
translated.

An extension view changes its parent everywhere it is shown. With `mode="primary"` the view
is a separate view that starts from its parent's combined architecture and has its own
extensions; give it a lower `priority` to make it the model's default view of its type.

Views are combined when they are first read, in the order of their `priority` and creation,
then checked like any view: a change that breaks the parent (a field removed that another
module uses) fails the install that causes it.

## The JSON form

`Node.to_json()` gives the tree the client receives:

```json
{"tag": "field", "attrs": {"name": "state", "invisible": {"op": "!=", "args": [{"var": "state"}, {"lit": "draft"}]}}, "children": []}
```

Expressions arrive as JSON trees; the client evaluates them without parsing anything.
