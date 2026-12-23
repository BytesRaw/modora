# Shape Modora from the app

What an administrator can look up and change in a running database, without writing a module.
Everything here is in Settings, and every change survives an upgrade.

## Look inside: the data model

Settings › Technical › **Data model** lists what the installed modules define:

- **Models**: each kind of record, the module that defines it and those that extend it. A
  model's form shows its fields, custom fields, views, access rules and automation rules; the
  *Records* button opens its records, whether or not a menu does.
- **Fields**: every field of every model, with its type and the module it comes from.
- **Custom fields**, **Access rules**, **External ids** (the names modules give to records) and
  **Attachments**.

Models and fields are read-only, because the code defines them. *Add a field* on a model that
takes custom fields adds one of yours.

An **access rule** says who may read, create, change and delete the records of a model. The
rights of a user are the sum of the rules of their groups; *Only records* limits a rule to the
records of a condition. A change takes effect at the user's next click.

### Developer details

Turn on *Developer details* in your profile (administrators only) and a small button appears
beside every field and in the top bar. Point at it to see the technical name, the type and the
module; click a name to open the definition.

## What every record can do

The **More** button of a form offers what the user's rights allow:

- *Duplicate*: a copy of the record, opened at once. Fields that must differ, such as a number
  from a sequence, are not copied, nor are fields the user may not see.
- *Archive* and *Restore*: an archived record leaves lists and searches but is kept.
- *Copy link*: the address of the record.
- *Record details*: its id and external ids, who made it and who changed it last.

## Actions on records

Settings › Automation › **Actions on records** adds your own entries to the *Actions* menu of a
list and the *More* menu of a form: "Mark as reviewed", "Hand over to support". An action has:

- a **model**, and where it shows: in lists, in forms or both;
- **steps**, the same as the actions of [automation rules](services.md#automation-rules): set
  values, call a method marked `@api.automatable`, post a message, plan an activity, send an
  email template, call a webhook, ask Ora;
- *Only for records*: a condition. A form shows the action only when its record meets it; in a
  list the other selected records are left out, and the message says how many;
- *Groups*: who sees it and may run it. Without any, everyone who can open the records;
- *Runs as*: the user who clicks, so it can change only what they may change, or the system,
  for a step the user has no right to take otherwise. Choose the groups with care then;
- *Question first*: text to confirm before it runs.

It runs once on the whole selection. When a step fails nothing is changed, and the *Runs* page
of the action, like Settings › Automation › Runs, says why.
