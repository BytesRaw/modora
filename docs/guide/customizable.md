# Modules people customize

Administrators change screens, menus and fields of your module in the client
([Shape Modora from the app](shaping.md)). You upgrade the module. This page says what happens
when both do, why, and how to write a module that makes it easy.

## What survives an upgrade

| Made in the client | Kept as | On an upgrade of your module |
|---|---|---|
| Custom fields, formulas included | `sys.custom_field`, values in the record's `custom` column | untouched; one that reads a field you removed keeps its values, read-only, and tells why |
| Changed screens | operations in `studio.customization`, made into one extension applied last | made again on your new view |
| Changed menus | what is different, in `studio.menu` | put on your new menus |
| Actions on records, automation rules, scripts | records of their own | untouched |
| Access rules an administrator changed | your own `sys.access` record | **written again** from your CSV file |

Two ideas are behind the table:

- **Your records stay yours.** The client never edits a view or a menu your module defines; it
  keeps the difference elsewhere. So an upgrade can rewrite them, as always, and nothing is lost.
- **A change is about something with a name.** "Put `priority` after `name`" is looked up in the
  view as it is now. When the name is still there, the change fits, wherever you moved it. When it
  is gone, that one change is left out, the others stay, and administrators find a message in
  their inbox. An upgrade never fails because of a customization.

Access rules are the exception: they are records of your module. An administrator who needs
another rule adds one, or puts yours in the archive; put rules you expect them to edit in a file
with `NOUPDATE = True`.

## An example

A module with one model:

```python
# desk/__manifest__.py
{"name": "Desk", "version": "0.1.0", "depends": ["web"], "data": ["security/sys.access.csv"]}
```

```python
# desk/__init__.py
from . import models
```

```text
# desk/security/sys.access.csv
id,name,model,group_id,operations,domain
access_ticket,Tickets,desk.ticket,base.group_user,crud,
```

```python
# desk/models.py
from modora import fields, models, ui, view


class Ticket(models.Model):
    _name = "desk.ticket"
    _description = "Ticket"
    _custom_fields = True  # administrators may add fields

    name = fields.Char(required=True)
    phone = fields.Char()
    note = fields.Text()

    @view(id="ticket_form", type="form")
    def _view_form(self):
        return ui.form(ui.sheet(
            ui.group(ui.field("name"), ui.field("phone"), name="main"),
            ui.group(ui.field("note"), name="more"),
        ))
```

An administrator adds a field and changes two others. In a test, call what the client calls:

```python
# customize
studio = env["studio.customization"]
made = studio.add_field("desk.ticket", {"string": "Floor", "field_type": "number"})
studio.apply("desk.ticket", "form", [
    {"op": "add", "node": {"tag": "field", "attrs": {"name": made["name"]}},
     "target": {"tag": "field", "name": "name"}, "position": "after"},
    {"op": "change", "item": {"tag": "field", "name": "note"}, "set": {"string": "What happened"}},
    {"op": "change", "item": {"tag": "field", "name": "phone"}, "set": {"string": "Call back"}},
])
```

Version 0.2.0 moves the note, adds a field and has no phone any more:

```python
# desk 0.2.0/models.py
from modora import fields, models, ui, view


class Ticket(models.Model):
    _name = "desk.ticket"
    _description = "Ticket"
    _custom_fields = True  # administrators may add fields

    name = fields.Char(required=True)
    urgent = fields.Boolean()
    note = fields.Text()

    @view(id="ticket_form", type="form")
    def _view_form(self):
        return ui.form(ui.sheet(
            ui.group(ui.field("note"), name="first"),
            ui.group(ui.field("name"), ui.field("urgent"), name="main"),
        ))
```

After `modora module upgrade desk` the form has your new field and place for the note, the
administrator's field after the name and their label for the note; only the change of the phone is
switched off:

```python
# after the upgrade
arch = env["desk.ticket"].get_views([[None, "form"]])["views"]["form"]["arch"]
first, main = arch["children"][0]["children"]
assert first["children"][0]["attrs"]["string"] == "What happened"
assert [one["attrs"]["name"] for one in main["children"]] == ["name", "custom_floor", "urgent"]
[broken] = env["studio.customization"].search([("model", "=", "desk.ticket")]).broken
assert "phone" in broken["change"]
```

## Make it easy

- **Keep names.** Fields, groups, pages, buttons and filters are found by `name`. Give every
  `ui.group` and `ui.page` one. Moving a thing costs nobody anything; renaming it is taking it away.
- **Rename a field in two versions.** Add the new field, copy the values in a
  [migration](modules.md#migrations), take the old one off your views but leave it on the model
  for a version, and tell people. Customizations and rules that name it go on until then.
- **Take custom fields**: `_custom_fields = True` on the models people will want them on, and say
  where they go with `ui.custom_fields()` in your form, list and search, and in the list of its
  lines. Without the latter people
  place them by hand.
- **Mark what may be called.** `@api.automatable` offers a method to rules and actions; it is then
  part of what your module promises, like a field.
- **Look at both.** `?studio=off` in the address shows your screen without customizations: do this
  before you look for a bug in your view.

## From the client to code

`modora studio export` ([more](shaping.md#take-it-to-another-database)) writes what was customized
as a module. Its views are ordinary extensions with `xpath` nodes, its records are named by
external ids. A condition that names a record is a text with a reference in it, which you may
write yourself too:

```python
from modora.data import Format, Ref

Format("industry_id == {0}", [Ref("contact.industry_energy")])
```

In a database with that module installed its changes are your module's, applied before those made
there. Move them into your own views when they should be for everyone.
