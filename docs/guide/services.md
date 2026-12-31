# Platform services

Modora's services live in the database: jobs, scheduled actions, the notification bus and
sessions need no other server. This page covers what modules use most.

## Sequences

`sys.sequence` gives gap-free numbers such as `L2026-00001`:

```python
# data/sequences.py
from modora.data import record

NOUPDATE = True
RECORDS = [
    record("seq_loan", "sys.sequence", name="Loan", code="library.loan", prefix="L{year}-",
           padding=5),
]
```

```python
@api.model
def create(self, vals_list):
    for vals in vals_list:
        if not vals.get("name"):
            vals["name"] = self.env["sys.sequence"].next_by_code("library.loan")
    return super().create(vals_list)
```

`create` overrides always receive a **list** of dicts. A number is taken by one
`UPDATE … RETURNING`, so concurrent transactions wait for each other and a rolled-back
transaction gives its number back. Placeholders in `prefix` and `suffix`: `{year}`, `{y}`,
`{month}`, `{day}`, `{doy}`, `{week}`, `{weekday}`, `{hour}`, `{minute}`, `{second}`. A
sequence of the current company wins over a shared one with the same code.

## System parameters

```python
config = self.env["sys.config"]
config.set_param("library.loan_days", "21")
days = int(config.get_param("library.loan_days", "21"))
config.set_param("library.loan_days", None)       # remove it
```

Both run as superuser and are not callable over RPC. Administrators edit parameters in
Settings › Technical › System parameters.

## Settings

Settings › **General settings** is one page with a section per app. It is the form of
`sys.settings`, a transient model that addons extend with fields declaring what they set:

```python
from modora import ui, view
from modora.orm import fields, models


class LibrarySettings(models.TransientModel):
    _inherit = "sys.settings"

    library_loan_days = fields.Integer(
        "Loan period (days)", config_param="library.loan_days"
    )
    group_library_fines = fields.Boolean(
        "Fines", implies_group="library.group_fines"
    )
    module_library_barcode = fields.Boolean(
        "Barcode scanners", installs_module="library_barcode"
    )

    @view(id="settings_form_library", inherit_id="base.settings_form")
    def _view_settings_form(self):
        return ui.inherit(
            ui.inside(
                ui.sheet(),
                ui.group(
                    ui.group(ui.field("library_loan_days"), name="library_loans"),
                    ui.group(ui.field("group_library_fines"),
                             ui.field("module_library_barcode"), name="library_options"),
                    string="Library", name="library",
                ),
            )
        )
```

- `config_param=` reads and writes a system parameter (its text form; an empty value, or zero
  for a number, removes it). Parameters whose key names a secret (`password`, `secret`,
  `token` …) are never sent to the browser, and saving the field empty keeps them.
- `implies_group=` (Boolean): internal users get the group (`base.group_user` implies it)
  while the field is set.
- `installs_module=` (Boolean): saving with the field set installs the module once the
  transaction commits, and the client reloads. Clearing it does not uninstall anything.

The form opens with the current state as defaults; **Save** creates the record and calls its
`execute()` method, which applies it (administrators only). Other fields work as usual, for
example a related field of the company with `readonly=False`
(`related="company_id.currency_id"`) writes through. `ui.form(..., settings=True)` marks the
page: the client lists the sheet's titled groups as sections and shows a fresh form after
each save. `base` has the General section (web address, audit retention, apps to install),
`locale` the company's country and currency and the *Multiple currencies* group, and `mail`
the outgoing (SMTP) and incoming (routes, IMAP) email parameters.

## Saved searches and default values

**Favourites.** The search menu of every list and kanban view has a *Favourites* part: apply a
saved search, or save the current one (its domain, grouping and context) under a name,
optionally as the default of the action (applied when it opens). Saved searches are
`sys.saved_search` records: personal (`user_id` set, the default) or, for administrators,
shared with every user (`user_id` empty). Each user has at most one default per action, and
their own default wins over a shared one. Code reads what a user sees with
`env["sys.saved_search"].get_saved(model, action_id)`. The export dialog keeps named lists of
fields the same way (`kind="export"`, `field_names`).

**Default values.** The `⋮` menu next to a form field's label makes the field's current value
the default for new records, for the user, or for everyone (administrators):

```python
defaults = env["sys.field_default"]
defaults.set_default("library.loan", "duration_days", 21)                  # this user
defaults.set_default("library.loan", "branch_id", branch.id, scope="company")
defaults.set_default("library.loan", "state", "draft", scope="all")       # everyone
defaults.clear_default("library.loan", "duration_days")
```

`default_get` applies them after the context's `default_<name>` keys and before the field's own
`default`: the user's default first, then the current company's, then the one for everyone.
Scalar and many2one fields can have one (a many2one default to a deleted record is ignored);
data files loaded by modules never get them. Defaults are read once per process and kept until
one changes (a stamp read with the registry sequence), so they cost no query per `create`.
Both models are listed in Settings › Technical.

## Custom fields

Administrators add fields to a model without code in Settings › Technical › Custom fields, on
models that allow it:

```python
class Member(models.Model):
    _name = "library.member"
    _custom_fields = True               # adds the JSON column `custom`

    def _view_form(self):
        return ui.form(ui.sheet(ui.group(ui.field("name"), ui.custom_fields())))
```

A custom field has a model (a link, `model_id`; code and data files may give its technical name as
`model`), a label, a technical name (`custom_` followed by lowercase letters, digits
and underscores; set from the label when empty) and a kind: every kind of field a module has, a
field of a linked record, or a formula. [Your own fields](shaping.md#your-own-fields) describes
them, and the rules a field can have (required, unique, read-only, a default, some groups only).
Its values are kept in the record's `custom` column (files as attachments), so adding or
removing one changes no table and restarts nothing: every server process picks up the change
with its next request. In code, a custom field is used like any other:

```python
members.search([("custom_level", "=", "gold")], order="custom_joined desc")
members.read_group([], ["custom_level"], ["__count"])
member.custom_level = "silver"
```

Forms show them where the view has `ui.custom_fields()`, lists as optional columns with amounts
added up, and search views as fields to search (text, selection, link) and to group by. Put it in
the list of the lines of a form too. Import and export include them.

A formula depends on what it reads, like a method with `@api.depends`, and its results are stored
in batches with the rest of the `custom` column. A new formula on more than 1,000 records is
computed by [jobs](#jobs) of 5,000. The `custom` column itself is private: read and write the
fields. Marking one *indexed* creates an index on PostgreSQL for fast filters and sorting on large
tables. The type, model, name and linked model cannot change later; deleting a field removes
its values from every record. Every record people fill in in the built-in apps allows custom
fields.

## Events and webhooks

**Webhooks** send model events to another system. In Settings › Technical › Webhooks, a webhook
names a model, the events it wants (records created, changed (optionally only some fields),
deleted, or custom events by name), the URL to POST them to and the fields whose current values
each event carries. The events of a change are written in the same transaction as the change
and sent afterwards by a job worker, so a change that rolls back sends nothing. Each request
carries up to *batch size* events:

```json
{"webhook": "CRM sync", "delivery": 42, "events": [
  {"id": "17-5", "event": "write", "model": "contact.contact", "record_id": 5,
   "fields": ["phone"], "date": "2026-12-10T21:04:11", "user_id": 2,
   "values": {"name": "Ada", "phone": "+44 20 7946 0000"}}
]}
```

The `Modora-Signature` header is `t=<unix time>,v1=<signature>`, where the signature is the
hex HMAC-SHA256 of `"<t>.<body>"` with the webhook's secret; a receiver checks it and the time,
and uses each event's `id` to ignore repeats. A request that fails (no connection, or an answer
other than 2xx) is tried again after 30 seconds, 2 minutes, 8 minutes and so on (at most every
6 hours) until *max attempts*, then marked failed. Settings › Technical › Webhook deliveries
lists every request with its status and error, and *Send again* retries one.

Code emits custom events; only webhooks that list the name receive them:

```python
env["sys.event"].emit(loans, "overdue", {"days": 3})
```

Nothing is recorded for a model no webhook listens to, and the events of a transaction are
written in one `INSERT` (with the job that sends them), however many records changed.

**Inbound webhooks** let another system call a method. Mark the method:

```python
from modora import api

class Loan(models.Model):
    _name = "library.loan"

    @api.automatable
    def receive_return(self, payload):
        loan = self.search([("code", "=", payload["code"])])
        loan.action_return()
        return loan.id
```

then add an inbound webhook (Settings › Technical › Inbound webhooks) for the model, the method
and the user it runs as. Its URL (`/web/hooks/<token>?db=<database>`) takes a JSON body signed
like outgoing requests with the hook's secret, calls the method with the body and answers
`{"result": …}`. Unsigned, wrongly signed or older than five minutes requests are refused (401).

## Automation rules

Settings › Automation › Automation rules does repetitive work without code. A rule has:

* a **trigger**: a record created, changed (optionally only when some fields change), created or
  changed, deleted, a custom event (`env["sys.event"].emit(records, "name")`), a time relative
  to a date field (for example one day after `date_deadline`, or two hours before
  `start`; negative offsets are before), or an inbound webhook (the rule's URL, called with a
  signed body `{"ids": [...]}`, signed like inbound webhooks above);
* a **condition**: a domain the records must match when the rule runs, written as JSON, for
  example `[["state", "=", "draft"], ["amount", ">", 1000]]`;
* **actions**, run in order on all the matching records at once: set values
  (`{"state": "open"}`), call a method marked `@api.automatable`, send the records to a webhook,
  and with the `mail` addon post a message, plan an activity, start a cadence or send an email
  template; with the `ai` addon, **Ask Ora** classifies the records into a field, fills fields
  or summarises them (see the AI guide).

Rules run on the job queue, after the change that triggered them is committed, in batches of
*batch size* records, with administrator rights. Time rules are checked every five minutes.
Each batch is a run listed in Settings › Automation › Runs with its records, duration and, if an
action failed, the error (the batch's changes are then undone). A run is *partly done* when an
action left some records out and said why (Ora gave no valid answer for them, or a budget ran
out); what it did is kept.

To run the same actions by hand, on the records someone selects or has open, make an action on
records instead: see [](shaping.md#actions-on-records).

A rule's own changes may trigger rules again, but never itself: a rule that sets a field it
watches runs once, and the second time is logged as stopped by the **loop guard**. The same
holds through other rules (A changes what B watches, B changes what A watches), and a chain
stops after five rules.

## Contacts

The `contact` addon keeps companies and people, with what most apps need from them:

* **Phone numbers** (`phone`, `mobile`, and the phone of extra addresses) are stored in
  international format (E.164, `+33123456789`) when they are valid numbers, read as national
  numbers of the contact's country, else of the current company's. Anything else (an
  extension, a note) is kept as typed. The client shows what is stored.
* **Addresses:** a contact's own address, plus any number of `contact.address` rows of type
  *delivery*, *billing* or *other* (Addresses tab). `contacts.address_get("delivery")` returns
  `{contact id: record}` for a whole batch in one query: the contact's first address of that
  type, else its company's (up the hierarchy), else the contact itself. Both kinds of record
  have the same address fields.
* **Company hierarchy:** a company's *Company* field names its parent company; *Group* shows the
  top of the hierarchy and the *Subsidiaries* tab the companies below. Domains reach a whole
  group with `("customer_id", "child_of", group_id)`.
* **Industries** (Contacts › Configuration › Industries) and a **tax id**, stored without
  spaces or separators (`FR40303265045`).
* **Bank accounts** (Bank accounts tab): an account number that looks like an IBAN is stored
  without spaces and checked (length per country and check digits); other account numbers are
  kept as entered. A BIC has 8 or 11 characters.

Checks are hooks a localisation addon extends, each returning the problems it finds:

```python
class ContactAddressNL(models.AbstractModel):
    _inherit = "contact.address.mixin"

    def _address_problems(self):
        problems = super()._address_problems()
        for record in self.filtered(lambda r: r.country_id.code == "NL" and r.zip):
            if not re.fullmatch(r"\d{4} ?[A-Z]{2}", record.zip):
                problems[record.id].append(f"{record.zip} is not a Dutch postcode.")
        return problems
```

`_tax_id_problems()` on `contact.contact` works the same way (`{id: problem}`); the built-in
rule only checks the characters and, when the tax id starts with a country prefix, that it
matches the contact's country.

## Personal data

A model whose records describe people sets `_personal_data = True` and says how to erase one
(`_erase_personal_data`); contacts do. Then:

* **Export:** `GET /web/personal-data/<model>/<id>` (a contact's *Export personal data* button)
  downloads a JSON file with the record's stored values, the records of its One2many fields
  (addresses, bank accounts) and every record that refers to it (orders, messages, followers,
  attachments …). Each export is written to the audit log.
* **Erasure:** *Erase personal data* (or `erase_personal_data(records)`) anonymises the record
  in place and cannot be undone. A contact becomes *Erased contact*, archived, with every
  personal field cleared and its addresses, bank accounts and attachments deleted. Records that
  refer to it keep doing so, so an order keeps its (anonymous) customer. Copies of its name,
  email address, phone numbers and street are replaced by `[erased]` in messages and inbox
  items, and its follower rows are removed. A contact linked to a user cannot be erased.

The erasure is written to the audit log without the erased values. The audit log, outbox
events and webhook deliveries are history: they are pruned after their retention period
(`audit.retention_days`, `events.retention_days`, 30 days for deliveries).

Another model that copies personal data implements `_erase_references(model, ids, texts)`.
It is called on every model for each erasure, and `sys_privacy.scrub()` replaces texts in
chosen columns with one statement.

## Search index

A model names the text columns its records are found by, and `Ctrl+K` in the web client finds
them by any part of these:

```python
class Contact(models.Model):
    _name = "contact.contact"
    _search_fields = ("name", "email", "phone", "mobile", "ref", "tax_id")
```

The database keeps the index, so it is right after every flush: a trigram index on PostgreSQL
(the `pg_trgm` extension, created when the database role may do so; without it the search reads
the table) and an FTS5 table on SQLite. Any text column of the model can be named, except
translated and per-company ones. The model needs a window action, which opens what is found, and
users see only the records they may read.

On PostgreSQL the same index makes `ilike` filters on these fields fast, the autocomplete of relation
fields included. A model with many records that others link to should name its name field here.

## Duplicates and merge

A model names the fields that identify its records and how to compare them:

```python
class Contact(models.Model):
    _name = "contact.contact"
    _duplicate_keys = {"email": "email", "phone": "phone", "mobile": "phone", "name": "name"}
```

* `email`: the same address, ignoring case and surrounding spaces;
* `phone`: the same number once spaces, dashes, dots, slashes and brackets are removed; all the
  fields of this kind compare with each other (a phone number matches a mobile number);
* `name`: on PostgreSQL, a trigram similarity of at least 0.6 (the `pg_trgm` extension, created
  when the database role may do so); elsewhere, or without the extension, the same name once
  lowercased and stripped of spaces and punctuation.

`records.find_duplicates()` returns `{id: {duplicate id: ["email", ...]}}` for a whole
recordset, in one query per kind of key, leaving out records the user cannot see (archived ones
included).

The `email` and `phone` keys are indexed. To find who some addresses or numbers belong to, ask
for all of them at once; whoever may see the records, since that is for code that takes data in:

```python
from modora.orm.duplicates import records_by_key

records_by_key(env["contact.contact"], "email", ["Ann@Example.com", "bo@example.com"])
# {"ann@example.com": [12], "bo@example.com": [40, 57]}
```

`merge_records(target, sources)` (`modora.addons.base.models.sys_merge`) moves everything that
points at the sources to the target and deletes them, with a fixed number of statements per
referencing table, whatever the number of rows:

* every stored Many2one to the model is repointed (a record that would then point at itself is
  cleared);
* every Many2many relation table gets the sources' pairs the target lacks;
* records attached through `res_model`/`res_id` (messages, followers, activities, attachments)
  follow; history (audit log, outbox events, jobs) keeps the old ids;
* the target's empty fields take the sources' values (oldest source first) and its Many2many
  fields the union of theirs.

A model whose rows could collide after a merge removes them first in `_merge_prepare` (a contact
following a record through both merged contacts keeps one follower row). Each merge is written
to the audit log (*Merge*).

In Contacts, a contact's **Merge duplicates** button opens an assistant with the contacts that
duplicate it, why they match and the one to keep (the oldest, by default).

## Files

`fields.Binary(attachment=True)` keeps each value in a `sys.attachment` record instead of a
column. Attachments can also be created directly, linked to any record:

```python
self.env["sys.attachment"].create({
    "name": "contract.pdf",
    "res_model": "library.member",
    "res_id": member.id,
    "content": pdf_bytes,
})
```

Contents are stored in the **file store**, the folder `<data_dir>/filestore/<database>/` or
[a bucket](../deployment.md#files-in-a-bucket), named by their SHA-256, so identical files are
stored once. Use `content` rather than a path: a bucket has none. Clients download files with `GET /web/content/<id>` and upload them with
`POST /web/upload` ([HTTP API](../reference/http.md#files)). Files no attachment uses any more
are deleted by a daily job, after a grace period.

## Jobs

Slow work (sending emails, generating documents, calling other services) runs in background
**jobs**, stored in the `sys.job` table and run by job workers:

```python
loans.with_delay().action_send_reminder()
loans.with_delay(priority=5, eta=timedelta(hours=1), queue="mail", max_retries=3,
                 description="Overdue reminders").action_send_reminder()
```

`with_delay()` returns a proxy: calling a method on it stores the call (the records, the
arguments as JSON values, the user, the company and the context) and returns the `sys.job`
record. The job runs after the transaction that queued it commits, as the user who queued it.

| Parameter | Meaning |
|---|---|
| `priority` | Lower runs first (default 10). |
| `eta` | A `datetime` or `timedelta`: not before then. |
| `queue` | A name; workers can be limited to some queues. |
| `max_retries` | Failures allowed before the job is marked `failed` (default 5). |
| `description` | Shown in Settings › Technical › Jobs. |

A failing job is retried after 10 s, 20 s, 40 s … (at most an hour apart); after
`max_retries` failures it is `failed`, with the traceback, until someone requeues it.
`UserError`s fail at once (they would fail again); raise
`modora.jobs.RetryableJobError(seconds=60)` to retry at a chosen time. A job's work and its
`done` state commit together.

### Calling another service

A process has a limited number of database connections, so none may wait for somebody else's
server. Call it inside `cr.outside()`, in jobs and in requests alike:

```python
def _send_to_carrier(self):
    for loan in self:
        url, payload = loan.carrier_id.url, loan._carrier_payload()   # 1. read what is needed
        with self.env.cr.outside():                                    # 2. commits, gives the
            answer = requests.post(url, json=payload, timeout=10)      #    connection back
        loan.tracking = answer.json()["tracking"]                      # 3. a new transaction
        self.env.cr.checkpoint()                                       #    committed at once
```

* The block commits what was done before it, and cannot use the database. Afterwards records are
  read again: others may have changed them.
* What was committed stays when something fails later, and a job runs again from its start. Note
  what is done and skip it the next time (`checkpoint()` commits it at once), as the `email_state`
  of messages does.
* In a savepoint and in tests nothing is committed; the block only checks that the database is not
  used in it.
* A client for a service starts with `modora.db.check_outside("the carrier")`, which warns when a
  connection is held. With the fixtures of `modora.tests` that warning fails the test.

Sending email, webhooks, sign-in providers and Ora work this way already.

Run workers with `modora jobs -d mydb --concurrency 4`, or as threads of the web server with
`modora run --job-workers 2` ([deployment](../deployment.md#job-workers)). On PostgreSQL
workers wake up as soon as a job is queued; on SQLite they poll every second.

## Scheduled actions

A `sys.cron` record calls a model method at an interval, through a job:

```python
# data/crons.py
from modora.data import record

NOUPDATE = True
RECORDS = [
    record("cron_overdue", "sys.cron", name="Library: overdue reminders",
           model="library.loan", method="_cron_send_reminders",
           interval_number=1, interval_type="days"),
]
```

```python
def _cron_send_reminders(self):
    self.search([("late", "=", True), ("state", "=", "open")]).action_send_reminder()
```

`interval_type` is `minutes`, `hours`, `days`, `weeks` or `months`. Each run is queued once,
whatever the number of worker processes; missed runs are skipped, not repeated. The method
may be private, and runs as `user_id` (default: the superuser). `run_now()` queues a run
immediately.

A method called every few minutes that mostly finds nothing can say when it is needed next, so
that a database nobody uses stays unloaded:

```python
def _next_hold(self):
    first = self.search([("hold_until", "!=", False)], order="hold_until", limit=1)
    return first.hold_until or None

@api.needed("_next_hold")
def _cron_release_holds(self):
    self.search([("hold_until", "<=", fields.Datetime.now())]).release()
```

`_next_hold` returns a moment, or `None` when there is nothing to do. Until then no run is queued, but
it is asked again after an hour at most. For what comes up sooner, call
`self.env["sys.cron"]._wake("library.loan", "_cron_release_holds")`.

## Teams and working time

`org.team` groups users who share work. Each member (`org.team.member`) has a role (member or
lead), a capacity (their share of the team's assignments: 1 is a full share, 0 none) and a
switch that takes them out of assignments; `team._assignable_members()` returns those who take
them. Teams, and working schedules, are in Settings › Users & Companies.

A working schedule (`org.schedule`) holds weekly working hours in a time zone, and holidays.
Deadlines and service levels count business time with it; times are UTC, as stored:

```python
schedule = env.ref("base.schedule_standard")          # Mon–Fri 08:00–12:00, 13:00–17:00
due = schedule.add_hours(fields.Datetime.now(), 8)    # one working day from now
spent = schedule.hours_between(ticket.create_date, ticket.close_date)
```

Working hours are local times in the schedule's time zone, so they follow daylight-saving
changes. A span crossing midnight is entered as two spans (22:00–24:00, then 00:00–06:00 the
next day). `env["org.schedule"]._default_schedule()` is the current company's schedule (its
*Working schedule* field), else the standard one; `team._schedule()` prefers the team's own.
The same arithmetic is available without the ORM in `modora.tools.worktime.WorkWeek`.

## Accounts and sign-in

Administrators invite users from the user form (**Send invitation**, which needs the `mail`
module) or hand over a link (`user.invite_link()`): the person opens it, chooses a password and
is signed in. **Forgot your password?** on the sign-in page emails a reset link. Both links are
single-use tokens (`auth.token`, stored hashed) valid for seven days and one hour; the address
in the email comes from the `web.base_url` system parameter.

Each user can turn on **two-factor sign-in** in their profile (a code from an authenticator
app: TOTP, RFC 6238) and add **passkeys** (WebAuthn: the device's fingerprint, face or PIN, or a
password manager), which sign in without a password. Administrators can turn two-factor sign-in
off for a user who lost their phone.

**Sign-in providers** (Settings › Users & Companies › Sign-in providers) let people sign in
with any OpenID Connect provider: give its issuer address, the client id and secret
(`provider.set_secret(...)`), and register `https://<your server>/auth/oidc/callback` as the
redirect address with the provider. The first time, a person is matched to the user with the
email address the provider confirms (`link_by_email`), or gets a new user (`create_users`).

Passkeys and provider redirects use the server's public address: set `web.base_url` when
Modora runs behind a proxy that changes the host name.

## Audit log

Settings › Technical › **Audit log** (`sys.audit`, administrators only) lists security-relevant
events with the user, the network address and what changed: sign-ins and sign-outs, failed
sign-ins (with the login that was tried), password and two-factor changes, group memberships,
access rules and API keys, system parameters (secret values masked), exports, and deletions of
users, companies and records of any model with `_audit = True`:

```python
class Loan(models.Model):
    _name = "library.loan"
    _audit = True                       # deleting loans is recorded
```

Events are written in the same transaction as the change, so an action that fails leaves no
event (failed sign-ins are the exception: they are kept). Code records its own events with
`env["sys.audit"]._log("setting", "Changed the loan period", values={...})`. Events older than
the `audit.retention_days` system parameter (365 by default) are deleted every day.

## Reports

A report is a model method decorated with `@report` that returns a document made of
components. It renders to PDF (with Typst) or HTML:

```python
from modora import models, report


class LibraryLoan(models.Model):
    _name = "library.loan"
    ...                                      # fields, methods and views

    @report(id="report_loan", name="Loan slip",
            filename=lambda loans: f"Loan-{loans[:1].book_id.title}.pdf")
    def report_loan(self):
        return report.document(
            report.header(report.columns(report.company_logo(),
                                         report.address(self.env.company))),
            report.footer(report.page_number()),
            report.for_each(self, lambda loan: report.page(
                report.title(f"Loan of {loan.book_id.title}"),
                report.fields(loan, ["date_start", "date_due", "state"]),
                report.spacer(6),
                report.text("Please return the book on time."),
            )),
        )
```

Installing the module adds the report to the form's **Print** menu of the model. Users print
it from there, and code renders it with
`env["sys.action"]._render_report(ids, "pdf")` → `(content, filename, mimetype)`.
Over HTTP: `GET /report/pdf/library.report_loan/3,4` (or `/report/html/…`); access rules
apply.

| Component | Use |
|---|---|
| `document(*parts)` | The whole document; `header` and `footer` repeat on every page. |
| `header`, `footer` | Page header and footer; `page_number()` inside. |
| `page(*parts, company=None)` | Starts a new page. With a `company`, it has the letterhead, colour and footer that company chose for its documents. |
| `block(*parts)` | Several parts, one under the other, where one is expected: a column of `columns`. |
| `for_each(records, fn)` | One part per record. |
| `title`, `heading`, `text` | Text. |
| `field(record, name, label=None)`, `fields(record, names)` | Labelled values, formatted for the user's language. |
| `table(records, cols, headers=None, span=None)` | A table of records; numbers aligned right. `span` is a function that returns `span(text, value)` for a record that is one text across the table, such as a heading. |
| `totals(record, names)` | Amounts, right-aligned under a table. |
| `columns(*parts)` | Parts side by side. |
| `image(data)`, `company_logo()` | Images (PNG, JPEG, GIF, SVG). |
| `address(record)` | The address fields the record has. |
| `spacer(size)`, `separator()` | Spacing. |

Values are formatted for the user's language and time zone, and never become markup. A
module extends a report by overriding its method and calling `super()`, or replaces it by
declaring a report with the same full id (`@report(id="library.report_loan", …)`).

## Mail

The `mail` module gives models a discussion thread. Add the `mail.thread` mixin and
`ui.chatter()` to the form:

```python
class LibraryLoan(models.Model):
    _name = "library.loan"
    _inherit = ["mail.thread"]
```

```python
loan.message_post("Reminder sent by phone.", message_type="note")       # internal note
loan.message_post("Your book is due on Friday.")                        # emailed to followers
loan.message_post_with_template("library.mail_overdue")                 # from a template
loan.activity_schedule("Call the member", "2027-01-15")                 # a to-do
```

`attachment_ids` sends files with a message or note: ids of attachments the user uploaded
(`POST /web/upload`), which become files of the record, or files of records they may read. The
composer of the chatter has a button for it, and takes files that are dropped or pasted.

```python
loan.files_add([scan.id])        # files of the record without a message (takes write access)
loan.file_delete(scan.id)        # who added it, or an administrator
loan.message_delete(note_id)     # its author, or an administrator; "Note deleted" stays
```

What went by email stays, with its files, and so do the logged changes: they are the history of
the record.

Followers are `contact.contact` records. A message (`comment`) is emailed to the followers
with an address and to its `recipient_ids`; a `note` is never emailed. Emails are sent by a
job (queue `mail`) after the transaction commits, and retried on failure.

**Tracking.** Fields declared with `tracking=True` log their changes on the thread:

```python
class Loan(models.Model):
    _name = "library.loan"
    _inherit = ["mail.thread"]

    state = fields.Selection(STATES, default="open", tracking=True)
    member_id = fields.Many2one("contact.contact", tracking=True)
```

Each flush logs one message per record whose tracked fields changed (from their value before
the first `write` since the last flush to their current value), with one `mail.message.change`
row per field. The rows keep the values typed (`old_char`/`new_char`, `old_integer`/
`new_integer`, `old_float`/`new_float`, `old_datetime`/`new_datetime`; a Many2one keeps the id
and the display name), so the history can be searched:

```python
env["mail.message.change"].search([("res_model", "=", "library.loan"),
                                   ("field_name", "=", "state"), ("new_char", "=", "late")])
```

The chatter shows each change as *old → new* with the field's label, in the reader's language,
and hides the fields the reader may not read. A batch write logs its changes with one insert
per 1,000 messages and per 1,000 changes. Values written by computations (not by `write`) and
the creation of a record are not tracked; one2many, many2many, binary and JSON fields cannot be.

**Activity kinds and cadences.** Activities have a kind (`mail.activity.kind`: email, call,
meeting or to-do, with an icon, a default summary and delay, and the kind to suggest next).
`mail.kind_todo`, `mail.kind_email`, `mail.kind_call`, `mail.kind_meeting` and
`mail.kind_follow_up` come with `mail`:

```python
loan.activity_schedule(kind="mail.kind_call")             # "Call", due tomorrow
```

A cadence (`mail.cadence`, Settings › Technical › Email › Cadences) is an ordered list of
steps, each an activity kind with a delay in days or business hours (counted in the company's
working schedule) and an assignee: whoever started the cadence, a user field of the record,
or a given user. Its domain says which records it applies to:

```python
cadence = env["mail.cadence"].create({
    "name": "Overdue loan", "model": "library.loan", "domain": "[('state', '=', 'late')]",
    "step_ids": [
        Command.create({"kind_id": env.ref("mail.kind_email").id, "summary": "Remind"}),
        Command.create({"kind_id": env.ref("mail.kind_call").id, "delay_count": 16,
                        "delay_unit": "business_hours", "assignee": "field",
                        "assignee_field": "user_id"}),
    ],
})
loans.cadence_start(cadence.id)       # the first step on every late loan, in one batch
loans.cadence_stop()                  # end it early
```

When a step's activity is done the next step is planned; a record that no longer matches the
domain leaves the cadence (when its step is done, or at the hourly check), and the chatter
logs each start, end and departure. Starting a cadence and doing a step's activities work in
batch: the same queries for ten records or a thousand.

**The inbox** (`mail.inbox`) lists what each user should look at: a mention, a record or
activity assigned to them, a message on a record they follow, an activity due. The bell in
the web client's top bar shows the unread count, kept live over the bus (`user:<id>`), and
opens the item's record. Mentions are explicit, so a name in the text alone mentions nobody:

```python
loan.message_post("Can you call them, @Demo?", mention_ids=[demo.id])
loan.with_user(demo).message_follow()     # the user's contact follows the record
```

The composer suggests users after `@` and sends their ids. A mention reaches only users who
can read the record. Tracked `auth.user` fields (`user_id = fields.Many2one("auth.user",
tracking=True)`) add an assignment item when they change, assigning an activity adds one, and
the hourly `mail.activity._cron_due` adds one per activity on its due date. Each user chooses
in their profile how to hear about items (`notify_by`): in the app only, one email per item,
or a daily digest email of the day's items (`mail.inbox._cron_digest`). Emails link to the
record through the `web.base_url` system parameter.

**Templates** are `mail.template` records. Subjects and bodies use
[minijinja](https://github.com/mitsuhiko/minijinja) syntax with `object` (the record),
`user`, `ctx` and the helpers `format_date`, `format_datetime`, `format_amount` and
`format_number`:

```python
# data/mail_templates.py
from modora.data import record

RECORDS = [
    record("mail_overdue", "mail.template", name="Library: overdue loan",
           model="library.loan",
           subject="{{ object.book_id.title }} is overdue",
           body_html="<p>Please return <strong>{{ object.book_id.title }}</strong>, "
                     "due on {{ format_date(object.date_due) }}.</p>",
           recipient_field="member_id",
           report="library.report_loan"),
]
```

`recipient_field` names the field holding the contacts to email; `report` attaches a
report as PDF. Values are escaped, and templates can read field values but not call methods.

**Sending** is configured per database with system parameters:

| Parameter | Values |
|---|---|
| `mail.transport` | `smtp`, `file` (write `.eml` files under `<data_dir>/mail/<database>/`, for development) or `none` |
| `mail.smtp_host`, `mail.smtp_port` | The SMTP server |
| `mail.smtp_encryption` | `none`, `starttls` or `ssl` |
| `mail.smtp_user`, `mail.smtp_password` | Credentials |
| `mail.default_from` | The sender address |

**Incoming email** reaches `mail.route._receive(raw)` from an IMAP mailbox (read every five
minutes by a scheduled action) or from `POST /mail/inbound`, for providers that forward
email over HTTP. Each email is handled once (by its `Message-ID`):

- **Replies** go to the record they answer. Outgoing emails carry a signed reply-to address
  (`reply+<model>-<id>-<signature>@<mail.inbound_domain>`), and a reply is also recognised by
  the `Message-ID`s it quotes (`In-Reply-To`, `References`). It is posted on the thread as an
  `email` message with its attachments, and the followers find it in their inbox.
- **Routes** (`mail.route`, Settings › Technical › Email › Routes) turn an address into new
  records: an email to `tickets@example.com` (or to `tickets` on any domain) creates a record
  of the route's model named after the subject, with the route's defaults and owner, and the
  sender (a contact, created if unknown) follows it. Override `_message_new(msg, route)` on
  a model to read more from the email.
- **Bounces** (delivery reports) mark the original message `failed` with the reason, and the
  contact's address as bounced (`email_bounced`, cleared when the address changes).
- Anything else is dropped.

| Parameter | Values |
|---|---|
| `mail.inbound_domain` | Where replies arrive, e.g. `in.example.com`; without it, outgoing emails carry no reply-to address |
| `mail.reply_alias` | The reply address's local part (default `reply`) |
| `mail.imap_host`, `mail.imap_port`, `mail.imap_encryption` | The IMAP server (`ssl`, the default, `starttls` or `none`) |
| `mail.imap_user`, `mail.imap_password`, `mail.imap_folder` | The mailbox (default folder `INBOX`); emails read are marked seen once processed |
| `mail.inbound_secret` | The key signing `POST /mail/inbound` requests |

`POST /mail/inbound` takes one raw email (`Content-Type: message/rfc822`) as its body, with
`X-Modora-Signature: sha256=<hex HMAC-SHA256 of the body keyed by mail.inbound_secret>`, and
answers `{"action": "reply" | "new" | "bounce" | "duplicate" | "dropped"}`. Tests read email
from `modora.tests.imap.ImapMailbox`, a small IMAP server.

## Calendar

The Calendar app (the `agenda` addon) keeps events and meetings. `agenda.event` can be about any record
(`res_model`, `res_id`), and contacts have a **Meetings** button. Make events from code like any
record; times are in UTC, `tz` is the time zone the hours are meant in:

```python
event = self.env["agenda.event"].create({
    "name": "Site visit",
    "start": "2027-03-01 09:00:00", "stop": "2027-03-01 10:30:00", "tz": "Europe/Paris",
    "res_model": self._name, "res_id": self.id,
    "attendee_ids": [Command.create({"contact_id": self.customer_id.id})],
})
event.action_invite()       # emails those who were not invited yet
```

- **Invitations** are calendar emails that mail programs answer with one click. The answers come
  back through [incoming email](#mail): set `mail.inbound_domain` and one of its two sources,
  otherwise invitations are sent but answers go to the organizer's own mailbox. A new time or
  place needs *Send invitations* again; after a new time everybody is asked anew. Cancelled
  events, and attendees taken off, are told by email.
- **Repeating**: `repeat` (`daily`, `weekly`, `monthly`, `monthly_weekday`, `yearly`, or `custom`
  with an RFC 5545 rule in `repeat_rule`), `repeat_every`, and an end (`repeat_end`, with
  `repeat_count` or `repeat_until`). Every occurrence is an event of its own, made a year ahead.
  Changes are of one event unless the values hold `"apply_to": "following"` or `"all"`.
- **Free or busy**: `env["agenda.event"].free_busy(contact_ids, start, stop)` returns the busy
  times of each contact, without titles. The form warns of attendees who are busy.
- **Reminders**: `remind` is the number of minutes before the start, as text (`"10"` unless chosen
  otherwise, `"none"` for no reminder). The organizer and the attendees who are users find it in their inbox and on
  their devices; a new time is another reminder. It needs a running job worker.
- **Calls**: with Discuss installed, `in_discuss` makes the meeting a call of the attendees who are
  users, in their direct chat. The reminder and `action_join_call()` open it.
- **Private** events show only to their organizer and attendees.
- **Meeting activities** (kinds of the category *Meeting*) make an event at the first free hour of
  the day, and move with it.
- **Calendar feed**: Calendar › Calendar feed creates a secret address that other calendar
  programs subscribe to. A new address ends the one before.

`modora.tools.rrule` (recurrence rules) and `modora.tools.ics` (calendar files) work without the
addon too.

## Notifications to browsers

The **bus** pushes messages to connected clients when the transaction that sends them
commits:

```python
self.env["sys.bus"]._send(f"user:{user.id}", "notification", {"title": "Export ready"})
```

A user may follow `user:<own id>`, `company:<id>` of their companies and `broadcast`; a module
allows more channels by overriding `sys.bus._check_channels`. Browsers receive messages over
`/websocket` ([HTTP API](../reference/http.md#websocket)); the web client's forms use it to
refresh the chatter.

## Translations

Code, views and data are written in English. Translations live in each module's
`i18n/<lang>.po` files (`fr.po` for every French, refined by `fr_CA.po`).

```python
from modora import _, _for, _lt
from modora.exceptions import UserError

raise UserError(_("Book %s is already lent.", book.title))     # the user's language
subject = _for(member.lang, "Your book is due")                 # the language of who reads it
REASONS = {"lost": _lt("Lost by the member")}                    # translated when shown
```

* `_()` translates with the catalog of the module it is called from, into the language of the
  caller's `self.env` (or of the HTTP request).
* `_lt()` is for module-level constants, translated when used.
* `_for()` takes the language of who will read the text: for emails and notifications.
* Field labels, help texts, selection labels and the `string`, `help`, `placeholder` and
  `confirm` attributes of views are translated automatically.
* `fields.Char(translate=True)` (also `Text`, `Html`) stores one text per language: records
  read and write the text of `env.lang`, and searches and sorting follow it.

```bash
modora i18n export library --lang fr -d mydb          # write or update i18n/fr.po
modora i18n import library --lang fr_FR -d mydb       # load data translations into a database
modora i18n check library --lang fr -d mydb           # list what is not translated (exit code 1)
```

Languages are activated in Settings; `en_US` is active by default. Each user chooses one in their
profile. **Arabic** comes with every built-in module.

Widgets and screens in TypeScript use `t` from `@modora/sdk`. The first argument is always a plain
string, which `modora i18n export` finds in the `client/` folder of the module:

```tsx
import { plural, rich, t } from "@modora/sdk";

t("Lend {title}", { title });
plural(count, "1 book", "{count} books");
rich("Open {screen} to change it.", { screen: <b>{name}</b> });
```

### Right to left

With Arabic, Hebrew, Persian or Urdu the pages and the PDFs run from right to left; a module has
nothing to do for its views and reports. For styles of your own:

* use `margin-inline-start`, `padding-inline`, `inset-inline-end` and `text-align: start` in place of
  left and right;
* in reports, align with `"start"` and `"end"`.

## Import and export

Every list view of the web client has **Import** (CSV, XLSX, XLS, ODS: a preview, a field for
each column, a test run) and **Export** (CSV or XLSX of the chosen fields). From code:

```python
rows = books.export_data(["title", "author_id", "author_id/birth_year", "tag_ids"])
result = env["library.book"].load(
    ["title", "author_id", "pages"],
    [["The Left Hand of Darkness", "Ursula K. Le Guin", "304"]],
)
# {"ids": [12], "created": 1, "updated": 0, "messages": []}
```

Columns are field paths: `author_id/birth_year` follows a relation, `id` is the external id,
`author_id/id` names a related record by external id. `load` resolves each relational column
with one query (by name, external id or id), creates new records in one call and updates rows
whose `id` names an existing record. It is all or nothing: any error writes nothing, and
every error is returned with its row and field.

Files have the times of the user's time zone, exported and imported. From code, times are in UTC:
`export_data(fields, local=True)` and `load(fields, rows, {"tz": "Asia/Riyadh"})` do as files do.

## Web client widgets

A module can add field widgets to the web client without rebuilding it. It ships an ES module
in `static/dist/` that registers the widget:

```js
// static/dist/library.js, built from TSX with react, react/jsx-runtime and @modora/web external
import { jsx } from "react/jsx-runtime";
import { registry } from "@modora/web";

function IsbnField({ value, readonly, onChange }) {
  return readonly
    ? jsx("code", { children: value ?? "" })
    : jsx("input", { value: value ?? "", onChange: (e) => onChange(e.target.value) });
}

registry.fields.add("isbn", IsbnField);
```

Every installed module's `static/dist/*.js` is loaded by the client at start; `react` and
`@modora/web` resolve to the client's own copies. Views then use the widget by name:
`ui.field("isbn", widget="isbn")`. A widget receives `value`, `onChange`, `readonly`,
`required`, `record`, `field` (its description), `attrs` (the node's attributes) and `mode`
(`form`, `list` or `kanban`). `tests/addons/widget_example` in the repository is a complete
example.

The same module can put a panel beside the app tiles of the home screen, for example a
summary of the user's work. Panels show in the order of their keys; one that renders nothing
takes no room:

```js
import { jsx } from "react/jsx-runtime";
import { HomePanel, registry } from "@modora/web";

registry.homePanels.add("library_due", () =>
  jsx(HomePanel, { title: "Books due back", children: "Nothing due this week." }),
);
```

It can also add a button to the form of every saved record, and whole screens. A form button
receives `model`, `id` and `label`; render nothing where it does not belong:

```js
registry.formTools.add("library", ({ model, id }) =>
  model === "library.book" ? jsx(Button, { onClick: () => print(id), children: "Label" }) : null,
);
registry.screens.add("library_map", LibraryMap);
```

A screen opens from an action of type `client` with its `tag`, and receives `action`, `id` (the
number after the action in the address), `query` and `onOpen(id)`:

```python
record("action_map", "sys.action", name="Map", type="client", tag="library_map", path="map")
```

A widget's stylesheet should use the client's design tokens, CSS custom properties named
`--md-*`, so it follows the theme (light or dark) and the user's glass setting: colours such
as `--md-text`, `--md-muted`, `--md-surface`, `--md-fill`, `--md-line`, `--md-primary` and
`--md-danger`, radii (`--md-radius-sm` … `--md-radius-2xl`), spacing (`--md-space-1` …
`--md-space-12`) and the type scale (`--md-text-xs` … `--md-text-2xl`). Each colour token is
one value for both themes, and every text colour has a contrast of at least 4.5:1 on every
surface it can sit on. Touch targets should be at least `--md-target` (44 px).
