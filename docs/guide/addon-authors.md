# Writing an addon, step by step

This guide is the working order for writing an addon (a module of your own) next to the ones
a database already has. It is written for developers and for the coding agents they work with:
every step is a command whose output says what to do next. The [module](modules.md),
[ORM](orm.md) and [view](../reference/ui.md) guides are the reference behind it.

## First: does it need an addon?

Some changes are data, made in the running system by an administrator, or by asking
[Ora](ai.md):

| Wish | Way |
|---|---|
| One more field on contacts (any model with `_custom_fields = True`) | [Custom field](services.md#custom-fields) |
| "When this happens, set that, write a note, plan an activity" | [Automation rule](services.md#automation-rules) |
| A filter or grouping used every day | [Saved search](services.md#saved-searches-and-default-values) |
| New models, computed values, buttons, screens, reports, access rules, checks | **An addon** |

A running server never loads code written from inside it. An addon is written in files, outside
the server, tested on a database of its own, and installed like any other module.

## 1. Look at what is there

`modora introspect` describes the models of a database as JSON: read it instead of guessing
names. Use a development database with the modules the addon will build on:

```bash
modora db init -d dev -i contact --with-demo
modora introspect -d dev -m contact.contact -o contact.json
```

| Question | Where |
|---|---|
| Which models are there, and from which modules? | `modora introspect -d dev`: `models`, each with its `modules` |
| What are the fields of a model? | `models.<name>.fields`: `type`, `string`, `help`, `relation`, `selection`, `required`, `compute` and `store`, `groups` |
| Which methods may a client call? | `methods` with `"public": true`; `tool`, `automatable` and `readonly` mark what else may use them |
| Which methods can I override? | add `--private` for those starting with `_` |
| Which view do I extend, and what are its groups called? | `views` (`id`, `type`); `--arch` adds the combined tree, where groups and pages have their `name` |
| What did one module add? | `--addon <module>`: the models it defines or extends |

For example, the groups and pages of the contact form that another module can target:

```bash
modora introspect -d dev -m contact.contact --arch | jq -r \
  '.models[].views[] | select(.type == "form" and .arch) | .arch | .. | objects
   | select(.tag == "group" or .tag == "page") | "\(.tag) \(.attrs.name)"'
```

## 2. Generate the skeleton

```bash
modora scaffold visits --model visits.visit
```

`addons/visits` now installs and passes its own tests. Change it piece by piece and keep it that
way. The example below records visits to customers: a new model, two fields on contacts, a tab
in the contact form, and a tool for Ora.

## 3. Write it

**The manifest** names what the addon builds on (`depends`) and the files to load, in order:

```python
# visits/__manifest__.py
{
    "name": "Visits",
    "version": "0.1.0",
    "summary": "Visits to customers, planned and done",
    "license": "Apache-2.0",
    "application": True,
    "depends": ["contact"],
    "data": [
        "security/sys.access.csv",
        "data/menus.py",
    ],
}
```

**The model** holds everything about it: fields, computes, checks, actions and views.

```python
# visits/models/visit.py
from modora import _, api, fields, models, ui, view
from modora.exceptions import UserError


class Visit(models.Model):
    _name = "visits.visit"
    _description = "Visit"
    _order = "date desc, id desc"

    contact_id = fields.Many2one("contact.contact", string="Customer", required=True,
                                 index=True, ondelete="cascade")
    date = fields.Date(default=fields.Date.today, required=True, index=True)
    user_id = fields.Many2one("auth.user", string="Visitor", default=lambda self: self.env.uid)
    state = fields.Selection([("planned", "Planned"), ("done", "Done")], string="Status",
                             default="planned", required=True)
    report = fields.Text(help="What was discussed, and what was promised to the customer.")

    @api.depends("contact_id.name", "date")
    def _compute_display_name(self):
        for visit in self:
            visit.display_name = f"{visit.contact_id.name}, {visit.date}"

    @api.tool(confirm=True)
    def action_done(self):
        """Mark planned visits as done. Their report must be written first."""
        missing = self.filtered(lambda visit: not visit.report)
        if missing:
            raise UserError(_("Write the report first: %s.",
                              ", ".join(missing.mapped("display_name"))))
        self.write({"state": "done"})
        return True

    @view(id="visit_list", type="list")
    def _view_list(self):
        return ui.list(ui.field("date"), ui.field("contact_id"), ui.field("user_id"),
                       ui.field("state", widget="badge"))

    @view(id="visit_form", type="form")
    def _view_form(self):
        return ui.form(
            ui.header(
                ui.button("action_done", string="Mark done", class_="md-primary",
                          invisible="state != 'planned'"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.group(ui.field("contact_id"), ui.field("date"), ui.field("user_id"),
                         name="main"),
                ui.field("report", readonly="state == 'done'"),
            ),
        )

    @view(id="visit_search", type="search")
    def _view_search(self):
        return ui.search(
            ui.field("contact_id"),
            ui.filter("planned", "Planned", domain=[("state", "=", "planned")]),
            ui.group_by("user_id"),
        )
```

**Extending another module's model** takes `_inherit` alone, and its view an `inherit_id`:

```python
# visits/models/contact.py
from modora import api, fields, models, ui, view


class Contact(models.Model):
    _inherit = "contact.contact"

    visit_ids = fields.One2many("visits.visit", "contact_id", string="Visits")
    last_visit = fields.Date(compute="_compute_last_visit", store=True, index=True)

    @api.depends("visit_ids.date", "visit_ids.state")
    def _compute_last_visit(self):
        for contact in self:
            done = contact.visit_ids.filtered(lambda visit: visit.state == "done")
            contact.last_visit = max(done.mapped("date"), default=False)

    @view(id="contact_form_visits", inherit_id="contact.contact_form")
    def _view_form_visits(self):
        return ui.inherit(
            ui.inside(ui.group(name="channels"), ui.field("last_visit", readonly=True)),
            ui.xpath("//page[@name='contacts']", position="after")(
                ui.page("Visits",
                        ui.field("visit_ids",
                                 ui.list(ui.field("date"), ui.field("user_id"),
                                         ui.field("state")),
                                 nolabel=True),
                        name="visits"),
            ),
        )
```

```python
# visits/models/__init__.py
from . import contact, visit

__all__ = ["contact", "visit"]
```

**Access rules.** A model without a rule is closed to everyone but the superuser. Here every
internal user reads the visits and changes their own:

```text
# visits/security/sys.access.csv
id,name,model,group_id,operations,domain
access_visit_read,Visits: read,visits.visit,base.group_user,r,
access_visit_own,Visits: own,visits.visit,base.group_user,cud,"[('user_id', '=', uid)]"
access_visit_admin,Visits: all,visits.visit,base.group_admin,crud,
```

**Tests** say what the addon promises: its rules, who may do what, and how many queries a
batch takes.

```python
# visits/tests/test_visit.py
from datetime import date

from modora.exceptions import AccessError, UserError
from modora.tests import TransactionCase, tagged


@tagged("visits")
class TestVisit(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contact = cls.env["contact.contact"].create({"name": "Acme", "is_company": True})
        cls.visits = cls.env["visits.visit"].create([
            {"contact_id": cls.contact.id, "date": date(2027, 3, day)} for day in (1, 8)
        ])

    def test_a_done_visit_needs_a_report(self):
        with self.assertRaises(UserError):
            self.visits.action_done()
        self.visits.write({"report": "They want a second machine."})
        self.visits[0].action_done()
        self.assertEqual(self.contact.last_visit, date(2027, 3, 1))
        self.visits[1].action_done()
        self.assertEqual(self.contact.last_visit, date(2027, 3, 8))

    def test_users_change_their_own_visits_only(self):
        mine = self.env["visits.visit"].with_user(self.ref("base.user_demo"))
        own = mine.create({"contact_id": self.contact.id, "report": "ok"})
        own.action_done()
        self.assertEqual(len(mine.browse(self.visits.ids).mapped("date")), 2)   # may read all
        with self.assertRaises(AccessError):
            mine.browse(self.visits.ids).write({"report": "not mine"})

    def test_the_contact_form_shows_the_visits(self):
        views = self.env["contact.contact"].get_views([[None, "form"]])
        self.assertIn("visit_ids", str(views["views"]["form"]["arch"]))

    def test_last_visits_are_computed_in_one_go(self):
        contacts = self.env["contact.contact"].create([{"name": f"C{i}"} for i in range(30)])
        self.env["visits.visit"].create([
            {"contact_id": contact.id, "state": "done"} for contact in contacts
        ])
        self.env.flush_all()
        self.env.invalidate_all()
        with self.assertQueryCount(1):
            self.assertTrue(all(contacts.mapped("last_visit")))
```

## 4. Run it

```bash
modora test -d test_visits --addons-path addons --tags /visits
```

The command creates the database, installs the addon and runs its tests; it exits with 1 when
one fails. After a change of fields, views, data or access rules the database must catch up:
upgrade it (`modora module upgrade visits -d test_visits --addons-path addons`), or drop it
(`modora db drop test_visits --yes`) and let the next run create it again. Run the tests on
PostgreSQL too before shipping SQL of your own (`-d postgresql://…/test_visits`).

Then use it as a user would:

```bash
modora run -d dev --addons-path addons -i visits --dev reload
```

`modora introspect -d dev --addons-path addons --addon visits` shows what the addon added: compare
it with what you meant to add.

## 5. Check it before it ships

* **Batches.** Every method works on `self` with many records: one `write` for all of them, no
  search or `create` inside a loop. An `assertQueryCount` test holds it there.
* **Access.** Each new model has rows in `sys.access.csv`, and a test acts as a plain user. A
  public method (no leading `_`) can be called by any signed-in user over the API: one that uses
  `sudo()` calls `self.check_access(...)` first, and helpers start with `_` or carry
  `@api.private`.
* **Secrets.** `private=True` for values nobody reads back, `groups=` for values of some groups,
  `ai=False` for values that must not reach a model provider.
* **Help texts.** `help=` on fields whose meaning is not in their label: people see it as a
  tooltip, and Ora reads it to choose the right field.
* **Tools.** Ora finds the buttons of your forms and `@api.batch_action` methods by itself; their
  docstrings tell it, and the user who approves, what they do. Mark a button's method that only
  opens a dialog or a record `@api.readonly`, so that it needs no approval. Use
  `@api.tool(confirm=True)` for what Ora does often, and `@api.tool(confirm=True, listed=True)`
  for a public method no button calls.
* **Names.** Groups and pages in views have a `name`, so that other modules can extend them.
  A model's `_name` starts with the module's name (`visits.visit`).
* **Versions.** Raise `version` for a change that needs a
  [migration](modules.md#migrations), and test the upgrade on a copy of real data.
* **Clean.** No network call, email or file outside the module at import or install time; slow
  work and everything sent out goes through a [job](services.md#jobs).

## Working with a coding agent

An agent does well when it can look things up and check its own work. Give it:

* **The addon's folder** and a development database it may drop, never a production one.
* **The commands** above. They need no browser, and their exit status tells success.
* **A read-only key**, if it needs to see real records: an API key with the *read-only* scope at
  [`/mcp`](ai.md#external-agents-mcp), of a user who may see just those records.

A text to start from, for the instructions file your agent reads (`AGENTS.md` or similar):

```text
This repository holds Modora addons in addons/<name>/. Guides: https://github.com/BytesRaw/modora
(docs/guide/addon-authors.md first, then modules.md, orm.md and ../reference/ui.md).

- Before using a model, read it: modora introspect -d dev --addons-path addons -m <model> --arch
  Never guess names of fields, methods, views or groups.
- New addon: modora scaffold <name> --model <name>.<thing>, then edit.
- Change other modules from your own addon (_inherit, inherit_id); never edit their files.
- Work on recordsets: no query inside a loop.
- Every new model has access rules and a test as a plain user (base.user_demo).
- Public methods are the API: check access before sudo(); helpers start with "_".
- After each change: modora test -d test_<name> --addons-path addons --tags /<name>
  After changing fields, views, data or rules: modora db drop test_<name> --yes first.
- Done means: the tests pass, they cover the new behaviour, and
  modora introspect --addon <name> shows only what was asked for.
- Use the databases dev and test_* only.
```

## When something fails

| Message or symptom | Usual cause |
|---|---|
| `module '…' is not available (check the addons path)` | `--addons-path` is missing: it names the folder *holding* the addon's folder. |
| The change does not show | Fields, views, data and access rules need an upgrade: `modora run -u <name>`. |
| "Not allowed" on a new model, for administrators too | Its rows in `sys.access.csv` are missing, or the file is not in the manifest's `data`. |
| An install fails naming a view | The view names a field the model lacks, or an inherited view's target matches no node, or several: look at the tree with `--arch`. |
| A stored compute does not follow | `@api.depends` lacks a path: name the fields read, through relations too (`visit_ids.state`). |
| `assertQueryCount` fails by as many queries as records | A query inside a loop: read through the whole recordset, or aggregate in the database. |
