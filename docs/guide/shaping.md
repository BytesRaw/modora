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
takes custom fields adds [one of yours](#your-own-fields).

An **access rule** says who may read, create, change and delete the records of a model. The
rights of a user are the sum of the rules of their groups; *Only records* limits a rule to the
records of a condition. A change takes effect at the user's next click.

### Developer details

Turn on *Developer details* in your profile (administrators only) and a small button appears
beside every field and in the top bar. Point at it to see the technical name, the type and the
module; click a name to open the definition.

## Your own fields

Contacts, deals, pipelines, events, activities, teams, companies and the other records of the
apps, their lines included, take fields you make: in Settings › Technical › **Custom fields**, or
with *New field…* while you [customize a screen](#customizing-screens). A field works at once, for
everybody: in forms, lists, filters, groups, totals, import and export, rules and the API.

| Kind | Holds |
|---|---|
| Text, Long text, Formatted text | a line, a paragraph, a text with headings and lists |
| Whole number, Number, Amount | an amount is rounded to the currency of the record, else of the company |
| Yes/No, Selection | selection: one option per line, `high: High` or only `High` |
| Date, Date and time | |
| Email address, Phone number, Web address | shown as a link that writes, calls or opens |
| File, Picture | |
| Link to a record, Links to several records | choose what it links to |
| Records that link here | choose the other records and which of their links points here |
| Field of a linked record | the way to it: `customer_id.email`. It follows its source and is not edited |

### Formulas

```{image} ../_static/screens/formula-light.png
:alt: A custom field of orders with the formula round(total * 0.3, 2), its result for a real order, and the help below.
```

Text, number, amount, yes/no, selection, date, contact detail and link fields can be **computed**.
Switch on *Computed by a formula* where the field is made, and write it there: names are completed while you type (<kbd>Ctrl</kbd>+<kbd>Space</kbd>
shows them all), by their label or their technical name, and below stands the result for a real
record, or what is wrong.

```text
sum(line_ids.quantity) * 2
amount_total * 0.1 if amount_total > 1000 else 0
sum(line.quantity * line.price for line in line_ids if line.quantity > 1)
customer_id.name + ', ' + customer_id.city
date + 14
'late' if deadline < today else 'on time'
```

- A dot follows a link: `customer_id.country_id.code`. After a list it takes the value of every
  line: `line_ids.quantity`.
- `+ - * / // %`, comparisons, `and`, `or`, `not`, `in`, and *a* `if` *condition* `else` *b*. A text
  stands in quotes. A date plus a number is so many days later; one date minus another is a number
  of days.
- An empty date, or a division by zero, gives an empty result. An empty text adds nothing.

| Function | |
|---|---|
| `sum`, `avg`, `min`, `max`, `count` | of a list, or with `for … in … if …`; `min` and `max` also of several values |
| `any`, `all` | whether one, or every one, of a list is true |
| `round(x, 2)`, `floor`, `ceil`, `abs` | |
| `text(x, 2)`, `upper`, `lower`, `len`, `join(tag_ids.name, ', ')` | |
| `date(2026, 12, 31)`, `date(moment)`, `year`, `month`, `day`, `weekday`, `add_months(date, 3)` | Monday is 1 |

The **Help** tab of a custom field (*Settings › Technical › Custom fields*) lists all of this with
the fields of the chosen records. For a field people fill in, it shows what a default value can use.

The result changes while a form is edited, and whenever something it reads changes: a line, the
customer, another formula. It is **stored**, so it can be filtered, grouped and added up; for a
table of more than 1,000 records it is computed in the background, and the field says *Being
computed* until that is done. For `today` and `now` choose **Compute when read**: always right, but not for
filters and groups. Formulas that need each other are refused, with the way they go in a circle.

A formula is not Python: it can only read, and only what you may read yourself, because everybody
who sees the field sees its result.

### Rules of a field

- **Required**: people cannot save a record without it. A record from before is asked for it the next
  time its form is saved. Rules and other work of the server that do not know it go on.
- **Read-only**: shown, not edited in forms and lists.
- **Unique**: no two records have the same value; a copy of a record leaves it empty.
- **Default**: the value of new records: `20`, `yes`, `2026-12-31`, or a formula that needs no
  record, such as `today`, `now()`, `today + 30`, `now() + 1/24` (in an hour) or
  `add_months(today, 1)`. In a text a formula begins with `=`: `= 'Y' + text(year(today))`.
  What fits is offered while you type, and below stands what a new record would get now.
- **Visible to**: only these groups see the field, find by it, or change it.

Kind, technical name and what a field links to stay as they were made. Deleting a field deletes its
values, after you changed the formulas that read it. When an upgrade takes away something a field
needs, the field keeps its values, read-only, and says in Settings why it does not work.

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
- *Rights*: those of the user who clicks, so it can change only what they may change, or the system,
  for a step the user has no right to take otherwise. Choose the groups with care then;
- *Question first*: text to confirm before it runs.

It runs once on the whole selection. When a step fails nothing is changed, and the *Runs* page
of the action, like Settings › Automation › Runs, says why.

## Scripts

For what the steps above cannot do, Settings › Automation › **Scripts** holds Python written in
the client. Look for a step first: a script is code, and somebody has to maintain it.

Scripts are **off** until two people agree:

1. the operator of the server sets `allow_scripts = true` in its configuration (see
   [Deployment](../deployment.md#scripts)). Nothing in the database can do that;
2. an administrator puts the author in the group *Write scripts*. Administrators are not in it
   by themselves.

Whoever writes a script can do whatever the server can, so saving or trying one asks for the
password again when you signed in more than ten minutes ago, every version is kept, and the
audit log says who wrote what. A script cannot be written in any other way: not with an API key,
an import, an automation rule or Ora.

A script gets `records` (the ones it runs on), `env` (every model), `log(...)` (a line in the run
log), `UserError` (raise it to stop with a message for the user), and `today()`, `now()`, `date`,
`datetime`, `timedelta` and `Decimal`:

```python
silent = records.filtered(lambda contact: not contact.email and not contact.phone)
if not silent:
    raise UserError("Choose contacts without an email address and a phone number.")
silent.write({"active": False})
log(len(silent), "contacts archived")
```

Imports, private names (`_like_this`) and the database cursor are refused when you save. That
catches mistakes; it is no protection against an author who means harm.

```{warning}
A script is **not in a sandbox**. Its author can read and change every record of the database,
whatever their own rights, and through it reach the files and the network the server can reach.
So: leave `allow_scripts` off where nobody needs it, and always on a server open to the public;
put in *Write scripts* only people you would give a login to the server; have them use two-factor
codes or a passkey; and look at Settings › Technical › Audit log now and then, where
every saved version stands with its author. A module is reviewed, tested and kept under version
control: a script that grows belongs in one.
```

**Try it**, below the code, runs what is in the editor on records you choose, shows what it
logged and every record it would create, change or delete with the values before and after, and
undoes all of it.

A script runs from three places:

- an **action on records**, as a step *Run a script*;
- an **automation rule**, as the same kind of step;
- a **scheduled action** (Settings › Technical › Scheduled actions): choose the script instead
  of a model and method. `records` is then empty; the script searches what it needs.

It has the rights of what runs it: the user of an action, the system for a rule, the *Run as*
user of a scheduled action. Each run is all or nothing, is stopped after the script's time limit
(10 seconds unless you change it), and is listed in Settings › Automation › Runs with what it
logged.

*Versions*, beside the code, opens any earlier version and restores it. Scripts are archived, not
deleted.

## Customizing screens

With the module **Studio** installed, members of the group *Customize screens* (administrators
have it) see a small gear beside the name of the screen they are on. It opens the screen itself
as an editor. What you change is for **every user**, on every database screen of that kind; what
one person arranges for themselves (their columns, their favourites) stays theirs.

### Forms

- **Choose** a part of the form by pressing its name: a field, a group, a tab, a line or a
  button. Its settings show beside the form: its label, its help, the text shown while it is
  empty, how it is shown, and when it is hidden, read-only or required: never, always, or *when*
  the record matches rules you pick, like in a custom filter.
- **Move** it by dragging, with *Move up* and *Move down*, or with <kbd>Alt</kbd>+<kbd>↑</kbd> and
  <kbd>Alt</kbd>+<kbd>↓</kbd>.
- **Remove** it with *Remove* or <kbd>Delete</kbd>. Nothing is lost: it is listed under
  *Removed*, with *Bring back*. Removing a field from a form deletes no data.
- **Add** groups, tabs, lines, buttons, counters and the fields that are not on the form. New parts go beside the
  part you chose last. *New field…* asks for a label and a kind, or a formula, and makes [the
  field](#your-own-fields); it can then be used in filters, exports and rules like any other.

### Buttons

*Button…* asks for a label and what the button does:

- **Change the record**: it sets fields to values you choose, runs something the module offers for
  this (a method made for it), or both. Making such buttons needs the right to make actions
  (administrators have it).
- **Open a screen**: the records of a model, all of them, those of this record, or those matching
  rules.
- **Print a report** of the record.
- **Open a link**: an address, in which `{name}` stands for the record's name and any other field
  for its value: `https://example.com/search?q={name}`.
- **Run an action that exists**: one made in Settings.

A new button goes to the bar above the form, or after the part you chose last. *New button…* on
the gear of a list puts one at the end of every row. Its settings are its icon, its looks, a
question it *asks first*, and two that protect what it does:

- **Only for** some groups: others do not see it.
- **On** some records: those matching rules, like *Reference is not set*. On others it is not there.

Both are checked when the button is pressed, not only when it is shown, so nobody gets around them.
A button changes records with the rights of whoever presses it, unless you switch on *Also for
people who may not change these records*: then say who it is for.

### Counters

*Counter…* adds a number to the top of the form: how many records have a link to this one, such as
the meetings of a contact. Pressing it opens them. You choose what it counts from the links that
exist, and rules if only some count. Everybody sees the number of records they may read, which is
what the list then shows.

### Lines

A field that shows lines, such as the people of a company, has a section *Its lines* in its
settings: whether they show as a list, as cards or both, and the view of each kind.

- **Change…** opens the list, the cards or the form of a line, still in the same editor: add
  columns, hide one when a line matches rules, say whether lines are changed in the list itself
  and may be added or deleted. The path above the form leads back.
- A view that says it is *shared* shows in other places too, and they are named. **Everywhere…**
  changes it for all of them. **Change it here only…** gives this field a view of its own, which
  starts as a copy; *As everywhere* takes that back.
- Where a module offers several views, choose which one the field uses.

### Lists, boards and search

The gear of a list or a board has two sides: its **Columns** (or the **Card**), and its
**Search**.

- **Columns of a list**: put them in order, take them off, add others, and choose for each its
  label, a total under it, and whether it shows at first or waits in the column menu. *Sorted by*
  is the order the list opens in.
- **Card of a board**: the fields on it, in order; what the board is sorted by, and which field
  its columns stand for.
- **Search**: the fields searched while one types, the filters and the groupings. *New filter…*
  asks for a name and rules, like a custom filter; everyone finds it in the search panel.

### Calendars, pivot tables and charts

Beside a list or board, *Other views of these records* adds what they do not have yet: a board, a
calendar, a pivot table or a chart. Everyone then finds it in the switch at the top right, on
every screen that lists these records. Each is changed with its own gear:

- **Calendar**: the field an entry *starts at*, and if you like the one it ends at, its colours and
  the fields on it. A field can also filter, at the side of the calendar.
- **Pivot table**: the rows, the columns and the numbers.
- **Chart**: bars, lines or a pie, what it is grouped by (dates by day, week, month, quarter or
  year), and the number it draws.

*Offered beside the list*, switched off, takes the view away again.

### Dashboards

*New menu…* (see below) makes a dashboard when you choose *A new dashboard*. It starts with one
number. The gear on it adds others, and charts, pivot tables and lists, each about records of any
kind:

- *Which records* it counts: all, or only those matching rules.
- A **number** is how many there are, or a field added up. Given a date field it is that of the
  running week, month, quarter or year, and says how it compares with the one before.
- A **chart or list** is one to four columns wide, and may be only of the last weeks or months.
  *Change its chart…* opens it like any other chart.

Everybody sees the numbers of the records *they* may read. A tile about records somebody may not
read at all is not on their dashboard. Pressing a number or a title lists what is behind it.

### Menus

Settings › Technical › **Arrange menus**, or the small gear at the foot of the menu, shows every
menu of every app. Rename one, drag it (or use <kbd>Alt</kbd> and the arrow keys) to another
place or below another menu, hide it, or show it only to some groups. *New menu…* opens the
records of a model, all or only those matching rules; without a model it is a heading for
others. *A new dashboard* opens one of its own instead.

Hiding a menu does not protect its records: who may see them is up to the access rules.

### An example, from a bare form to a finished screen

In the Contacts app, *Configuration › Industries* opens a list, and each industry has a form with
three fields. This makes it a screen worth opening. Open an industry and press the gear.

1. **How many contacts there are.** Press *Counter…*, choose *Contact (Industry)* under *Counts*,
   give it the label "Contacts" and press *Add the counter*.
2. **A look at the web.** *Close the settings* of the counter (the × beside them) and press
   *Button…*. Write "Look it up" as its label, choose *Open a link* under *What it does*, enter
   the *Address* `https://example.com/search?q={name}` and press *Add the button*.
3. **A better label, in a better place.** Press the field *Full name* on the form, change its
   *Label* to "Description" and press *Move down*.
4. **Save.** Press *Save*: everyone has this form now. The counter says how many contacts the
   industry has; press it to see them.
5. **A column for the people of a company.** Open a company, press the gear, then the field
   *Contacts* on the form. Under *Its lines*, press *Change…* beside *List*, press *Website* among
   the *Fields not shown*, and *Save*.
6. **An overview.** Press *Arrange the menus* at the foot of the menu, then *New menu…*: name it
   "Overview", let it open *Contact*, choose *A new dashboard*, press *Add the menu* and *Save*.
7. **Its numbers and charts.** Open the new menu and press the gear. *New chart or list…* with the
   title "By industry", grouped by *Industry*, then *Add*, and *Save*.

What you made is ready for [another database](#take-it-to-another-database).

### Saving

Nothing changes for anybody until you press **Save**; then everyone sees it at once, also on
pages already open. **Undo** takes back your last step and, when nothing is unsaved, the last
saved change. **Back to the original** shows the screen as its module defines it, and can be
undone too.

Hiding a field on a form is not a way to keep it secret: whoever may read the record can still
get its value. Use access rules for that.

### What an upgrade does

Your changes are kept apart from the modules' own screens and put on top of them, so upgrading a
module never fails because of them and never overwrites them. If a change is about something the
new version no longer has, that one change is switched off, the others stay, and administrators
find a message in their inbox. The editor lists it, with *Forget*; without that it returns by
itself when the thing it is about returns.

Settings › Technical › **Customized screens** lists every screen that was changed, by whom, and
its versions.

If a screen is so changed that you cannot use it, add `?studio=off` to its address: this tab then
shows every screen as the modules define it, until you press *Show them*.

## Take it to another database

What you made in one database (a test system, say) can become a normal module and be installed in
others. Settings › Technical › **Export customizations** asks for a name, tells what the module
will hold and what stays here, and downloads it as a zip file. The same on the server:

```bash
modora studio export our_customizations addons -d test
modora module install our_customizations -d production --addons-path addons
```

- **In it**: custom fields with their formulas and rules, changed screens with their buttons, counters and lines, the views added
  to records, dashboards, actions on records, automation rules and menus.
  Scripts only when you ask for them (`--scripts`), by members of *Write scripts*; in the other
  database they run only if its server allows scripts.
- **Not in it**: records, access rules, the addresses and secrets of webhooks, and versions.
- **Left out, and told**: whatever names a record that exists only here, such as a rule for one
  tag you made. The files refer to records by their external ids, never by a number, since the
  same number is something else in another database.

The files are plain Python data files, so a developer can go on from there: rename things, add
code, and keep the module under version control. In the other database it is a module like any
other: it is upgraded with `modora module upgrade`, and its screens can be customized again.
Install it in **another** database, not in the one it came from: there everything exists already.

## When something goes wrong

### Errors

Settings › **Errors** lists what failed: requests, jobs that gave up, and errors in somebody's
browser. The same error is one line, with how often it happened, when first and last, and who ran
into it last. Open it to see what they were doing, which module the code belongs to, what to do,
and under *Details* the full trace to send to the module's author.

*Done* puts an error aside. If it happens again it is back, with its count. Errors are deleted 30
days after they were last seen. What a user typed wrong, or may not do, is no error and is not
listed. A user who sees "Internal server error" is here, at the time it happened.

### An email that does not arrive

Settings › General settings › Email › **Send a test email** saves the settings and sends one to
your own address. When that fails it says why: no answer from the server, a wrong password, a
sender it does not accept. When it works but the emails of a record do not, look at the message on
the record (it says *failed*, and why) and at Settings › Technical › Jobs.

### "I cannot see it"

Settings › Users & Companies › **Rights of a user** answers for one person and one kind of record:
what they may read, create, change and delete, through which group, and which access rule says so.
Give the id of a record (*Record details* in its menu shows it) to ask about that one: each rule
then says whether the record is among those it is for. *Fields kept from them* are the ones only
other groups see.

If they may read it and still do not find it: is a filter on, is the record archived, is the menu
hidden (*Arrange menus*), or the field removed from the screen (`?studio=off` shows it without
changes)?
