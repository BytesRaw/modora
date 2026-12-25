# Lines of a record

An order has lines, a company has contact persons, a project has tasks. Such records belong to
another one: they are shown, changed and saved with it. A One2many field holds them, and the form
of the record shows them as rows or cards. This page builds a small module, `rental`, that uses
all of it.

## The models

An agreement has lines, and a line has returns, lines of its own. The Many2one to the record that
holds them is `required`, and `ondelete="cascade"` deletes the lines with it.

```python
# rental/models.py
from modora import api, fields, models, ui, view


class RentalAgreement(models.Model):
    _name = "rental.agreement"
    _description = "Rental agreement"

    name = fields.Char(required=True)
    state = fields.Selection([("draft", "Draft"), ("signed", "Signed")], default="draft")
    line_ids = fields.One2many("rental.line", "agreement_id", string="Lines")
    total = fields.Float(compute="_compute_total", store=True)

    @api.depends("line_ids.amount")
    def _compute_total(self):
        for agreement in self:
            agreement.total = sum(agreement.line_ids.mapped("amount"))

    @view(id="agreement_form", type="form")
    def _view_form(self):
        return ui.form(
            ui.sheet(
                ui.group(ui.field("name"), ui.field("state"), ui.field("total")),
                ui.field(
                    "line_ids",
                    ui.list(
                        ui.field("sequence", widget="handle"),
                        ui.field("item"),
                        ui.field("days"),
                        ui.field("rate"),
                        ui.field("amount", sum="Total"),
                        editable="bottom",
                    ),
                    ui.kanban(
                        ui.div(ui.field("item"), class_="md-card-title"),
                        ui.div(ui.field("days"), ui.field("amount"), class_="md-card-meta"),
                    ),
                    mode="list,kanban",
                    readonly="state != 'draft'",
                ),
            ),
        )


class RentalLine(models.Model):
    _name = "rental.line"
    _description = "Rental line"
    _order = "sequence, id"

    agreement_id = fields.Many2one("rental.agreement", required=True, ondelete="cascade")
    sequence = fields.Integer(default=10)
    item = fields.Char(required=True)
    days = fields.Integer(default=1)
    rate = fields.Float()
    amount = fields.Float(compute="_compute_amount", store=True)
    return_ids = fields.One2many("rental.return", "line_id", string="Returns")

    @api.depends("days", "rate")
    def _compute_amount(self):
        for line in self:
            line.amount = line.days * line.rate

    @view(id="line_form", type="form")
    def _view_form(self):
        return ui.form(
            ui.sheet(
                ui.group(ui.field("item"), ui.field("days"), ui.field("rate")),
                ui.notebook(
                    ui.page(
                        "Returns",
                        ui.field("return_ids", ui.list(ui.field("date"), ui.field("note"))),
                        invisible="parent.state != 'signed'",
                    ),
                ),
            ),
            parent="rental.agreement",
        )


class RentalReturn(models.Model):
    _name = "rental.return"
    _description = "Return"

    line_id = fields.Many2one("rental.line", required=True, ondelete="cascade")
    date = fields.Date(required=True, default=fields.Date.today)
    note = fields.Char()
```

```python
# rental/__manifest__.py
{"name": "Rental", "version": "0.1.0", "depends": ["base"], "data": ["security/sys.access.csv"]}
```

```python
# rental/__init__.py
from . import models
```

```text
# rental/security/sys.access.csv
id,name,model,group_id,operations
access_agreement,Agreements,rental.agreement,base.group_user,crud
access_line,Lines,rental.line,base.group_user,crud
access_return,Returns,rental.return,base.group_user,crud
```

## In the list, or in a form

A line opens in the form of its model, over the form of its record. With `editable="bottom"` the
rows of the list are edited where they are, and a button at the end of a row opens the form for
the rest. Use it for lines that are typed quickly and have few fields; leave it out for lines like
contact persons, where a click opens the form.

Everything stays in the browser until the record is saved. A line, its returns and the agreement
are written in one call, and *Discard* leaves nothing behind.

`parent.<field>` is the record that holds the line, as it is on the screen: the page *Returns*
shows once the agreement is signed. A view that is stored on its own, like `line_form`, says with
`parent="rental.agreement"` which model that is, and the install checks the fields.

## Rows or cards

`mode="list,kanban"` gives the lines a switch between a list and a board. The first is shown until
a user chooses the other, and the choice stays. With `mode="kanban"` there is only the board. On
phones lines are always cards; without a board the columns of the list are shown on them, so a
list is enough to start with.

A field with `widget="handle"` lets people move the lines, in the list and on the board. It is an
integer that comes first in the model's `_order`.

A view that exists already can be used by its name instead of one written in place:
`ui.field("line_ids", views={"form": "rental.line_form"})`. A type without either has the model's
default view. The [`ui` reference](../reference/ui.md) has every attribute.

## Computed values and totals

While a line is edited the server computes what depends on it, for the line and for its record:
`amount`, then `total`. The compute methods and `@api.onchange` methods see every line, also those
the browser did not read, with the changes that are not saved yet. Write them for all lines, as
above, and nothing more is needed.

`sum="Total"` (or `avg`) on a column puts its total under the lines. It counts every line too.

The same call is there for scripts and other clients. Commands say what changes, the rest of the
lines are those of the record:

```python
# ask what a change brings
agreement = env["rental.agreement"].create(
    {"name": "Lifts", "line_ids": [("create", 0, {"item": "Lift", "days": 2, "rate": 50.0})]}
)
answer = agreement.onchange(
    {"line_ids": [("create", 0, {"item": "Crane", "days": 1, "rate": 300.0})]},
    ["line_ids"],
    ["total"],
    totals={"line_ids": ["amount:sum"]},
)
assert answer["value"]["total"] == 400.0
assert answer["totals"] == {"line_ids": {"amount:sum": 400.0}}
assert agreement.total == 100.0  # nothing is saved
```

## Many lines

A form reads the first 80 lines, or the `limit` of the list, and the others when their page is
shown. A record with thousands of lines opens with as many queries as one with five, and saving
sends only the lines that were touched. Reading by page is open to other clients as well:

```python
# read the first lines, and totals of all
[row] = agreement.read_spec(
    {
        "name": {},
        "line_ids": {
            "fields": {"item": {}, "amount": {}},
            "limit": 80,
            "rest": True,  # the lines after them, as ids
            "totals": ["amount:sum"],
        },
    }
)
assert row["line_ids"][0]["item"] == "Lift"
assert row["__totals"] == {"line_ids": {"amount:sum": 100.0}}
```

For records that people look for on their own, such as the orders of a customer, a related-record
button that opens a list with its search is better than lines.
