# Changelog

All notable changes to the `modora` package. Versions follow
[Semantic Versioning](https://semver.org/); before 1.0, a minor version (0.x.0) may change
public APIs and a patch version (0.x.y) only fixes bugs.

## [Unreleased]

### Added
- **Accounting** (P31.1), a new app: accounts, journals and entries. A posted entry has a number without gaps
  (`GEN/2027/00001`) and is never changed or deleted, only reversed: the app refuses it over every way in,
  and the database refuses it too, as it refuses an entry that does not balance. A chain of hashes shows
  changes made around both; it is checked every week and with a button. The guide
  *Accounting* tells more.
- **Other currencies and open items** in Accounting (P31.2): lines in any currency at the rate of their day,
  payments that settle invoices in full or in part, also in another currency than the invoice, and the gain
  or loss of the exchange booked by itself, when something is paid and at the end of a period.
- **Projects, departments and cost centres** (P31.2): dimensions of your own on any line, shared out in
  percent to the last cent, needed where you say so, with a report. `amounts.convert()` converts by two
  rates exactly.
- **Guards** (P31.1): `models.Guard("update", "OLD.state = 'closed' AND {changed:amount}", "…")` has the
  database refuse a change by what a row was before, on PostgreSQL and SQLite.

### Fixed
- The actions for selected records in lists (*Cancel orders*, *Mark as sent* …), the questions they ask,
  and the messages of some constraints were always in English. `modora i18n export` and `check` find them
  now, in your modules too, and the Arabic ones are there.
- `column_invisible` of a list of lines may ask the form it is in (`not parent.uses_currencies`): the server
  took it, and the browser always hid the column.

## [0.4.1] - 2027-01-02

Four bugs of 0.4.0. Nothing to do after installing it: restart the servers. If `modora module upgrade`
failed before, run it again.

### Fixed
- Removing a line, for example from a quotation or an order, could leave the old total on the order: what
  depends on deleted records was computed before they were gone. A total that is wrong already is corrected
  by the next change of a line.
- Once a connection had been switched off and on again, the next switch, installation or
  `modora module upgrade` failed (`'bool' object has no attribute 'items'`). Databases where this happened
  work again with this version.
- On SQLite, switching a connection, and installing, upgrading or uninstalling a module, failed when
  somebody saved something at the same moment. It waits for them now.
- The bell missed what arrived in the moment between opening a page and its live connection, until the
  next news or a reload.

## [0.4.0] - 2027-01-01

Sell and buy: a catalogue with prices and taxes, quotations that customers sign online, purchasing that
compares suppliers, and approvals. Fields and formulas of every kind are made without code, Modora
speaks Arabic from right to left, and one server serves many databases by name, with jobs, services and
backups for all of them.

**Upgrading from 0.3:** back up, install 0.4, look at `modora module upgrade --dry-run`, run
`modora module upgrade`, restart. Servers answer 503 until the upgrade ran. Upgrading from 0.1 and 0.2
works the same way. Worth knowing:

- The new apps are not installed by an upgrade. Install what you need under *Settings > Modules*, or with
  `modora module install sales purchasing`, and `crm_sales` to join the CRM and Sales.
- Modules written for 0.3 install unchanged. Add `"modora": ">=0.4"` to the manifest of one that uses
  what is new here.
- The new apps use the paths `products`, `quotations`, `orders`, `purchase-orders`, `approvals` and a few
  more. A module of yours with an action of the same path cannot be installed beside them: give it another.
- One `modora jobs` serves every database now. If you ran one for each, keep one.
- With `%h` or `%d` in `dbfilter`, a host without a database gets a 404 where it got a sign-in page.
- The `custom` column is no longer read or written over the APIs. Use the names of its fields
  (`custom_…`), as before.
- The names of countries and currencies have a text per language. SQL of your own that reads
  `locale_country.name` or `locale_currency.full_name` finds JSON there; the ORM and the APIs give the text.
- Private links to quotations and orders stand in the access log of your reverse proxy. The deployment
  guide shows how to leave them out.

### Added
- **Host names for databases** (P25.2): `modora host add acme.example.com acme` shows a database at a
  name, several names per database, without a restart. The main name is used in links. A proxy asks
  `/web/database/host?domain=…` before it gets a certificate.
- **`modora service`** (P25.4): `install`, `uninstall`, `start`, `stop`, `restart`, `status` and `logs`
  for the web server and the job workers, with systemd, launchd or as Windows services, under an account
  without special rights. `python -m modora` works like `modora`.
- **Backups** (P25.5): every day or week, with the files, to a folder or a bucket (`backup_to`), keeping
  as many as you say; set in Settings or with `modora backup schedule`. Administrators are told when one
  fails. `modora backup verify` restores one into a scratch database and compares every row and file;
  `now`, `list` and `restore` do the rest.
- **Jobs for every database** (P25.3): `modora jobs` and `job_workers` serve all databases with a host
  name or matching a `dbfilter` you set, in fair turns, where they served one. Databases nobody uses
  are unloaded after `db_idle` minutes (15), in web workers too.
- **Every kind of field without code** (P26.1): long and formatted text, whole numbers, amounts, date
  and time, email, phone, web address, file, picture, links to several records, the records that link
  here, and a field of a linked record; in Settings, in the studio and by asking Ora.
- **Formulas** (P26.2): `sum(line_ids.quantity) * 2`, conditions, dates and texts, over a record, its
  links and its lines, written with completion and a result on a real record. They follow what they
  read, also while a form is edited, and are stored for filters, groups and totals, or computed when
  read. They never run Python. A *Help* tab lists every function, example and field, and default values
  are completed while they are typed too.
- **Rules for custom fields, on every business record** (P26.3): required, unique, read-only, a default
  and *Visible to* groups. Lines, teams, companies, events, activities, pipelines and the rest take
  custom fields now, not only contacts and deals. All of it is in an export as an addon.
- **The model of a custom field is a link** (`model_id`): found by its label or its technical name, and
  opened from the form. `model` keeps the technical name; code and data files that give it work as
  before. Models are shown by their label, in the user's language. The same for the model that a link
  field points to (`relation_id`, beside `relation`).
- **Formulas as defaults** of custom fields: `now()`, `today + 30`, `add_months(today, 1)`, and after `=`
  in texts. `now` is in every formula, and both may have brackets. A wrong default says why.
- The name of a custom field gets `custom_` by itself. Its form shows the formula once *Computed by a
  formula* is on, and does not offer to change what cannot change.
- **Arabic, and right to left** (P25.6): the web client, messages, emails, notifications and PDFs are
  translated into Arabic and mirrored; Hebrew, Persian and Urdu mirror too. Activate the language in Settings,
  then choose it in your profile. Countries and currencies have their names in every active language.
- **The catalogue** (`catalog`, P27.2): goods, services and bundles, with categories, pictures, barcodes,
  units that convert, packages and suppliers. A product comes in attributes such as colour and size; a
  variant is made when it is first used. Found by name, reference or any barcode. Variants are imported
  with `Colour: Red, Size: L`. Variants, packages and price lists are switched on in Settings.
- **Taxes** (P27.3): percent or fixed, in the price or on top, groups, and rules by customer, country,
  business or consumer, category and product, with the text to print. No accounting needed.
- **Price lists** (P27.4): prices, discounts or a margin on the cost, by product, category, quantity,
  period and currency. *Price check* shows what a customer pays and which rule gave the price; Ora
  answers the same. `catalog.document.mixin` and `catalog.line.mixin` give any document such lines.
- **Exact amounts** (P27.1): `modora.tools.amounts`, `modora.db.amounts` and `@modora/core` round, split
  and tax alike in Python, SQL and the web client: parts always add up to their total.
- `_write_each` writes different values to many records in one go, and `_records_named` says by which
  names an import finds the records of a model.
- `t`, `plural`, `rich`, `isRtl` and `locale` in `@modora/sdk` for the texts of client modules, `_for(lang, …)`
  for texts somebody else reads, and `modora i18n check --lang ar` to list what is not translated.
- `@api.needed` lets a method called by a scheduled action say when it has something to do next (P25.3).
- **A new company switcher**: branches stand below their company, each with its logo or its colour, and one
  click shows a company alone, with its branches, or all companies. Any other choice is ticked and applied
  at once. Whoever creates a company may use it straight away, a company's form lists its users, and open
  pages learn of it without a reload.
- **More demo data**: two companies with branches in three currencies, each with its own deals, prices and
  taxes; exchange rates, holidays, addresses, bank accounts, campaigns, web form entries, email templates
  and shared searches. Sales, purchasing and the CRM come with quotations and orders of every company, a
  signed one, one in its second version, two that wait for an approval, answers of suppliers to compare, and
  custom fields with a formula.
- Data files can call a method on one record, as a user: `call(ref("…"), "method", as_user=ref("…"))`.
- **Sales** (P28.1), a built-in app: quotations with sections, notes and optional items, templates, days of
  validity, versions, and orders. What is delivered and invoiced is noted by hand until other apps do it.
- **Quotations online** (P28.2): the customer reads, asks, ticks optional items, signs or declines behind a
  private link, without an account. The signed document is kept unchanged, with its checksum.
- **Private links for any model** (`mail.link.mixin`, P28.2): they expire, can be withdrawn, are stored only as
  a fingerprint, and are masked in the server's log.
- **A printed layout per company** (P28.2): classic, a band in your colour, or plain for paper with a letterhead,
  with a footer. `report.page(…, company=…)` gives it to any document; `report.span` and `report.block` are new.
- **Sales overview** (P28.3): sales by product, customer, person and month, margins, and targets of people and
  teams; under a second with a million order lines. `org.target.mixin` gives other apps targets.
- **Purchasing** (P29.1), a built-in app: ask several suppliers, each in their language, see their answers side by
  side, and order from one or several. Suppliers answer and confirm behind a private link, without an account.
  Prices and delivery times are remembered for each supplier.
- **Approvals** (P29.2): rules by amount, discount, category and team say who approves quotations and purchases,
  with substitutes. Approve or refuse in the notifications or on a phone; the document then goes on by
  itself. Nobody approves their own request, and a changed document is asked for again. `approval.mixin`
  gives it to any document.
- **Received and expected** (P29.3): parts of an order come in receipts, what is missing or late is listed, and
  spending is shown by supplier, category and product; under a second with a million lines.
- Notifications can have buttons (`_buttons` of `mail.inbox`), and `widget="comparison"` shows answers side by side.
- **Connections** (P28.5): modules that join two apps (`connects` in the manifest) are switched on and off in
  *Settings > Connections* or with `modora module on|off`, and lose nothing. The first is `crm_sales` (P28.4):
  a deal makes quotations, is worth what they come to, and is won by the order.
- Lines of a form may hold headings and notes across the table (`text_rows`), and their `optional` columns can
  be chosen, as in other lists.
- `limit` on a pivot of a dashboard reads its first rows only, and `read_group_spec(count=False)` does not count
  the groups past the limit.
- Contacts have a language, for what is sent to them.

### Removed
- The example addon `crm_shop`; `crm_sales` replaces it (P28.4).

### Changed
- Amounts show the decimals of their currency (1.234 dinars), and numbers with more than two decimals those
  they have: a quantity of 1.00 or 0.125, not 1.000000 (P27.1).
- A tab of a form is left out for users who may read none of its fields.
- The `custom` column is private (P26): it is no longer read or written over the APIs; its fields are.
- Merging records moves the links in custom fields, and computes again what depended on a moved link (P26).
- Exporting customizations leaves out the windows and menus an app makes for its own records, such as those
  of a pipeline, which made the addon fail to install (P26.3).
- Emails, inbox items and notifications are in the language of who gets them (P25.6).
- `locale.country.name` and `locale.currency.full_name` have a text per language (P25.6); the upgrade converts them.
- `modora db dump` no longer reads whole files into memory, and writes tables of more than 2 GB (P25.5).
- If you set `dbfilter` and ran one `modora jobs` per database, one is enough now (P25.3); `modora jobs
  -d <name>` still serves that database alone.
- With `%h` or `%d` in `dbfilter`, a host without a database gets a 404 for every page (P25.2). It got
  the sign-in page of no database before.
- The example addons `shop`, `shop_discount`, `crm_shop` and `widget_example` moved from `addons/` to
  `tests/addons/` of the repository (P25.1). They were never published; databases and modules of your
  own are not affected.

### Fixed
- A chart or table of a dashboard with "last 6 months" ends with the running month. Targets and other records
  of later months were in it too.
- Tables in formatted texts have space between their columns.
- A price typed into a line stays when the server is slow. The answer about an earlier change could arrive after
  that of a later one and undo it: the price list's price came back, or a total was that of before. A form asks
  about one change after the other, and a price that comes with a new line is never replaced.
- A change in the form of a new record keeps the starting value of read-only fields, such as its status, and what
  is computed from them. It was taken away as soon as another field changed.
- A button of a quotation in the wrong status says so. It failed with an error of the server.
- Stored computed fields that read the same field of a parent record are computed in any order. On PostgreSQL this
  could end in endless recursion.
- The names of choices, and yes and no, are translated in messages and on pages for customers.
- Lines of documents made without a price keep the discount and the taxes that were given with them.
- A yes/no field that an upgrade adds gets its default in the records that were there. It stayed empty,
  which reads as no: after an upgrade to 0.3, buttons and reports made in Settings were missing from lists
  and forms. An upgrade repairs them.
- Access rules that read a stored computed field see its value at once. Creating a record together with its
  lines was refused when the rule of the lines used a field they take from the record.
- Related fields of a mixin follow what they are related to in the models that use the mixin.
- While data files load, an archived tax rule is not applied (P27.3).
- Reports print a quantity as 8.00, not 8.000000.
- The title of the page stays readable in the top bar of small laptops and tablets: the search box gives
  way first.
- Access rules that go by company follow a company that is changed within one transaction
  (`with_context(allowed_company_ids=…)`, `with_company`): the rule of the first one was used for all.
- A form shows and saves the records the server puts in a many2many field when another field changes, such
  as the taxes of the product just chosen; it kept what it showed before (P27.3).
- A number typed while the server's answer arrives stays; a default could replace it (P27.4).
- Lines edited in place leave room to read the chosen record and the amounts (P27.4).
- Searching texts on PostgreSQL stays fast on a connection that ran the same search before: the database
  then used one plan for every text, and could read the whole table (P27.2).
- Leaving a number field without typing keeps the decimals it does not show; it rounded them away.
- Totals below a list no longer show the noise of adding floats.
- A choice in a list of a form counts the first time: it went back to the old value, and only the
  second try stayed.
- Forms ask for every required field they show before they save: choices, dates, links and files too, and
  on records made before a custom field became required. They saved without it.
- A required custom field that a user may not see no longer stops them from creating records.
- A field that only the view requires has its star in the form too, while the condition holds.
- Job workers close all their connections when they stop or a database goes away (P25.6).
- Making a custom field with a formula no longer fails when another request comes at that moment.
- `modora run` waits up to 8 seconds for the jobs it is running when it stops; it cut them off.
- A scheduled action that is needed again starts at once; it could wait a second more (P25.6).

## [0.3.0] - 2026-12-28

Comfortable every day, on any screen and on more than one server: lines of a record as lists, boards
and forms, an app for phones and computers with notifications, buttons and more kinds of screens
made in the browser, calls, and several servers for many people.

**Upgrading from 0.2:** back up, install 0.3, look at `modora module upgrade --dry-run`, run
`modora module upgrade`, restart. Servers answer 503 until the upgrade ran. Upgrading from 0.1 works
the same way. Worth knowing:

- Modules written for 0.2 install unchanged. Add `"modora": ">=0.3"` to the manifest of one that
  uses what is new here.
- A One2many field without a view shows its lines, where it showed their number, and a Many2many
  field with a list and no `widget` shows that list, where it showed tags (`widget="many2many_tags"`).
- A list of lines without `editable` opens a line in its form. Add `editable="bottom"` to edit in
  place.
- An action cannot have `client`, `export`, `hooks`, `personal-data` or `ready` as its path.
- Code that calls another service while it holds a database connection fails in tests that use
  Modora's fixtures (`ConnectionHeld`): make the call inside `with cr.outside():`.
- `message_post` refuses files that another user uploaded.
- The upgrade clears the closing date of open deals, and the time zone of users who have UTC: they
  get that of their browser at the next visit. Who wants UTC chooses it in the profile again.
- The password of a user in a data file is used to create them, no longer at upgrades.
- Files other than pictures, sound, films, PDFs, JSON and plain texts download instead of opening in
  the browser.
- Days are those of the user's time zone, where many were those of UTC (see *Changed*). In your own
  modules write `fields.Date.today(self)` for `fields.Date.today()`, which stays the day in UTC. A
  program that groups by day or month over the API, or compares a datetime with a day
  (`"2026-01-01"`), gets the periods of its user; with a user in UTC nothing changes. Deals won
  before the upgrade keep the day they count on in the forecast.

### Security
- A file whose type was written in a certain way (`text/html,`) opened in the browser as a page of
  Modora, so a user could run a script as whoever opened it. The types that open in the browser are
  now a list of harmless ones; every other file downloads. 0.2 has the same fault.

### Added
- **Views of lines by name** (P19.2): a One2many or Many2many field can use views that exist
  (`views={"list": "shop.line_list"}`) beside those written in place, and `mode="list,kanban"` says
  which show. Without either it has the related model's own views, where it used to show only a
  number of records. `get_views` returns them all in one call.
- **A line in its form** (P19.3): a line opens in the form of its model, over the form of its
  record, with its tabs, conditions and lines of its own. Nothing is written until the record is
  saved, in one call. A stored view of lines may use `parent.<field>` once it names the model
  (`ui.form(..., parent="shop.order")`), and `onchange` takes the unsaved `parent` of a line.
- **Boards of lines** (P19.4): lines show as cards too, with a switch when `mode` names a list and a
  board, kept per user and field. They are added, changed, moved and removed as in the list, by
  mouse, touch and keyboard. On phones lines are always cards.
- **Many lines** (P19.5): a form reads the first 80 lines (or the `limit` of their list) and shows the
  rest by page. `sum` and `avg` columns of lines have their total under them, over every line and
  with unsaved changes. In `read_spec` a One2many or Many2many takes `"rest": true` (the lines after
  the `limit` come as ids) and `"totals": ["subtotal:sum"]`, and `onchange` takes `totals`.
- The people and addresses of a contact show as cards, with a switch to the list (P19.6), and a new
  guide, *Lines of a record*, builds a module with lines.
- Order lines of the shop have a form with notes and planned deliveries (`shop.delivery`).
- **Metrics** (P20.2): with the option `metrics_token`, `/web/metrics` reports requests, queries,
  database connections, jobs, live connections and memory of all worker processes in the
  Prometheus format.
- **Database connections** (P20.3): the options `db_pool_size`, `db_pool_overflow` and
  `db_pool_timeout`, and `cr.outside()` for code that calls another service: it gives the
  connection back while the service answers. `cr.checkpoint()` commits a step that must not be
  done twice. The test fixtures fail a test that holds a connection during such a call.
- **Files in a bucket** (P20.4): `file_store = s3://<bucket>/<prefix>` keeps the files of attachments
  in an S3-compatible service. Downloads go through the server or, with `file_downloads = signed`,
  to an address of the bucket that works for a minute. `modora filestore copy` moves a store and
  `modora filestore check` compares every file with its hash.
- **Several web servers** (P20.5): `docker/compose.cluster.yaml` runs two behind a proxy with a job
  server, PostgreSQL and a bucket, and the guides say how to upgrade them while people work and
  what happens when one disappears. `modora db init --if-needed` leaves an initialized database as
  it is. With `stop_delay` a server that stops tells the proxy first.
- The guide to production says how many servers a number of people needs (P20.7), from an hour of
  work by 80 people.
- `read_board` returns a board in one call: its columns with counts and sums, and the first cards of
  each (P20.6).
- `POST /rpc` answers several calls that read in one request (P20.7), and `call(..., {together:
  true})` in the web client sends the reads of one moment that way.
- `tools/bench/load.py` plays 500 people at work against any address (P20.1).
- **Phones** (P21.2 to P21.4): menus with their whole names and one sheet for everything else; *Save*
  and the main action at the bottom; lists as cards chosen by holding them; boards of one column at a
  time, whose cards also move by menu; the calendar as a day or an agenda; wide tables that keep their
  first column. Swipes and holds always have a button that does the same.
- Widgets `phone` and `url`, which link when read-only and ask for the fitting keyboard.
- **An installable app** (P21.5): Modora installs from the browser, opens at once from the device,
  says when it is offline and moves to a new release without losing what is being written. No record
  is stored on the device. Client code says what is not saved with `useUnsaved`.
- **The app on computers and tablets** (P21.7): *Install the app* also shows the steps for iPad and for
  Safari on a Mac. The installed app offers to turn notifications on and sends a first one at once;
  when a browser cannot, it says why and the server's log has it.
- **Notifications on devices** (P21.6): mentions, direct messages, activities and approvals reach a
  phone or computer while Modora is closed. The user chooses per kind, how much is said, and sees and
  removes the devices in the profile; quiet hours count. Modules send with `mail.device._tell`.
- **Buttons made in the browser** (P22.2): the studio adds buttons to forms and to the rows of lists,
  which change records, open a screen, print a report or open a link. They have groups, a condition
  and a question; the server checks groups and condition each time one runs. They are part of the
  screen's versions, survive upgrades and go along in an export.
- **Counters made in the browser** (P22.3): a number at the top of a form that counts the records with
  a link to this one, and opens them. Modules have them as `ui.stat_button(..., counts=True)`,
  without a computed field: one query per model for all counters of a form, with the reader's rights.
- **Lines in the studio** (P22.4): the list, the cards and the form of a One2many or Many2many field
  are changed where they are. A view that other fields or screens show too says which; it is changed
  for all of them, or the field gets one of its own.
- **Calendars, pivot tables, charts and dashboards in the studio** (P22.5): their dates, colours,
  rows, measures and tiles; records without such a view get one beside their list. *New menu* makes a
  dashboard of its own, whose tiles are about records of any kind and show each reader only what they
  may read. A window action names a view (`action(..., view="shop.order_overview")`) where a
  model has several.
- A screen that is being customized lies on a dotted board, so it does not look like the one in use.
- *Export customizations* writes all of these (P22.6), and the guide *Shape Modora from the app* builds
  a screen step by step.
- **Files open where they are**: pictures, films, sound, PDFs and texts of a message in Discuss, or in
  the history of a record, show over the page, one after the other, and no longer in another tab. Client
  code has `FileLinks` and `FileViewer` in `@modora/ui`.
- `ui.button` works in lists, at the end of each row. A button may name its action in `action`, beside
  a name of its own, and a button of the type `action` runs a `server` action on its record.
- Window and link actions have a `condition` too, and the address of a link takes values of the record
  (`{name}`) when the action says which model it is opened from (`from_model`).
- **Calls** (P23): up to four people of a room talk, see each other and share a screen, directly
  between their browsers or through a relay (TURN) the operator runs or rents. In direct chats the
  others ring, on every open page and on their devices; in rooms people join when they like. The
  call goes on in a small window while one works. It leaves a line in the room, and a missed one an
  item in the inbox. Settings hold the addresses of the relay and check that it works. The guides
  say how to use calls and how to run a relay.
- **Reminders of meetings** (P23.6): events have `remind` (10 minutes before unless chosen
  otherwise), told in the inbox and on devices. With *Call in Modora* (`discuss_agenda`, installed by
  itself with `discuss` and `agenda`) the reminder and the event lead to the call of the attendees.
- *Call* on contacts who are users of the database (P23.6).
- **Files in the chatter**: *Send message* and *Log note* take files, chosen, dropped or pasted, and
  a message may be files alone. They become files of the record, and pictures show small under the
  message. In the code: `useUploads` in `@modora/core`, `MessageFiles` in `@modora/ui`.
- **Larger pictures and texts** in the file viewer: with the wheel at the pointer (Ctrl and the wheel
  over a text), two fingers, buttons, or `+`, `-` and `0`; a large picture is moved by dragging or
  with the arrow keys. CSV files show as tables, and more kinds of plain text open.
- **Files of a record**: *Files* in the chatter lists all of them, from messages, emails and people,
  and adds some without a message (`files_add`).
- **Deleting in the chatter**: a file by who added it, and a note, or a message that was not emailed,
  by its author; administrators delete anybody's (`file_delete`, `message_delete`). Its place in the
  thread stays. Emails with their files, and logged changes, are never deleted from there.
- **The time zone of the browser**: a user without a time zone gets that of the browser they sign in
  with, so PDFs, emails, quiet hours and "today" agree with the times on the screen. It was UTC until
  somebody changed it in their profile.

### Changed
- **Days and months are those of the user.** Groups by day, week, month, quarter and year, charts,
  pivot tables and dashboards, a datetime compared with a day in a domain, exported and imported
  files, "today" (default dates, activities due, the year in the numbers of documents) and the day a
  won deal counts on in the forecast went by UTC. In Riyadh, a deal closed at 01:00 on 1 January
  counted in December. The API still gives and takes times in UTC. New: `env.zone`,
  `fields.Date.today(self)`, `export_data(..., local=True)` and the option `tz` of `load`.
- `modora` depends on `cryptography`, for the notifications on devices.
- `client`, `export`, `hooks`, `personal-data` and `ready` are reserved: an action cannot have one of
  them as its path.
- Signing out removes drafts, the records opened last and everything else about the user from the
  browser. A server that does not answer no longer leads to the login page.
- **The CRM asks less of the database** (P20.7): a board reads *Won* and *Lost* without going through
  every deal ever closed, and a deal moved within its pipeline is not scored again. An open deal
  has no closing date any more, also when one is given (`modora module upgrade` clears them).
- Each process keeps up to 10 connections to a database open and adds 5 under load, where it kept 5
  and added 10: the maximum is the same, and PostgreSQL does about a sixth less work with many people.
- **Searches by name use the search index** on PostgreSQL: `ilike` and `like` on a field of
  `_search_fields`, which includes the autocomplete of relation fields, no longer read the whole
  table (83 to 15 ms with 50,000 contacts).
- Emails, webhooks, sign-in providers, reading a mailbox and Ora no longer keep a database
  connection while they wait. What was done before the call is committed first: each email is
  marked as sent as soon as it has left, and a job that failed halfway does not send it again.
- The jobs of a job server that died run again within half a minute on PostgreSQL, where it took an
  hour.
- A server whose modules are older than the database (another server upgraded it) answers 503
  instead of working with the old code.
- A request that finds no free database connection is answered 503 with `Retry-After` after 3
  seconds, where it waited for 30 and failed.
- A request that keeps meeting other people's changes is answered 409 with a message to try again,
  where it was an internal error (500).
- A database that does not answer gives 503 with a message to try again, where it was an internal
  error (500).
- A page reloads less often while many others change records: at most every 15 seconds for records
  on the screen and every minute for others, after the first ones, where it was every 3 seconds.
- Opening a board takes one request instead of one per column and one more, and every request one or
  two queries less.
- Opening a record takes one request where it took three or four, a dashboard two for its tiles
  instead of ten, and loading a page six instead of thirteen. Who has a record open is said over the
  live connection.
- Asking whether a user is in a group needs no queries (`has_group`, fields with `groups=`), which
  halves the time of the request each page load makes.
- Records with many lines open, change and save with about a quarter less work.
- `modora run` takes less memory: the process that watches the workers no longer loads the framework
  (without `job_workers`), and memory is given back after large imports, exports and jobs.
- A Many2many field with a list and no `widget` shows that list; it used to show tags.
- A list of lines without `editable` opens its lines in their form; it used to edit them in place
  like the others. Add `editable="bottom"` to keep that.
- Only the fields of a line that were changed are written, where all its columns used to be.
- **Buttons wait for their call** (P19.1): a button of a form, a related-record button and a button
  on a card show that they are running, and take no other click until the call has ended, whether it
  succeeded or failed. The form's other buttons, Save and the pager wait with them.
- The link button of formatted text asks in a dialog of the client instead of the browser's own: the
  address and the text of the link. In a link it changes or removes it, and `example.com` or an
  email address is enough.

### Fixed
- The links to the sections of the settings page opened the page anew, at its top and without what
  had been typed. They now go to the section.
- `message_post` accepted a file that another user had uploaded and not sent; it is refused.
- On SQLite, a page's live connection ended when somebody else wrote as the page opened a record.
- The files of messages stayed behind when their record was deleted; on SQLite, which gives ids again,
  a new record could get them. They are deleted with it.
- On phones, lists with totals showed only the boxes to select records. Their cards show all fields
  again, numbers and dates with the name of their column, and the totals below them.
- The first live message after a server started, or after it lost its connection to PostgreSQL,
  could arrive up to 10 seconds late.
- On SQLite a request could lose to other writers at every attempt and answer 409. Once it has lost
  it waits for its turn to write.
- Activities, their notices, reminder emails and the assistant go by the same day as date fields. On
  a server in another time zone they were a day apart around midnight.
- On SQLite, a grouping by quarter failed when a record had no date.
- What was typed quickly in a new line, or in the form of a line, could be replaced by a default or a
  computed value that arrived before the field was left.
- Users who changed their own groups kept the rights of the old ones until the end of the same
  request.
- **Notifications on computers came a minute late**, or not at all, to who had just turned from Modora to
  another window, hidden or closed it. Their devices are told at once now (`sys.presence.looking`), and
  a window that is visible but not in use shows a notification too, not only a banner in the page.
- A page whose session had ended looked as usual, heard of nothing and asked the server again every half
  minute. It now says that you are signed out. `/websocket` opens and then closes a connection it
  refuses, so that a page can read the close code.
- An upgrade of a database with demo data set the password of the user `demo` again, which signed them
  out everywhere and ended the notifications of their devices. The password of a user in a data file is
  now only used to create them.
- The files of a message are in the order they were sent.
- A client that leaves while it sends something is a line in the log, no longer an error with a
  traceback.
- Buttons in a settings page did nothing: *Send a test email* sends it, and shows the result.
- A button pressed on a record that was not saved yet left the form with the values of a new record;
  it now shows the record it saved.
- The line's `onchange` runs when it is edited in place, and the totals of its record follow before
  it is saved. They stayed as they were until the save.
- A computed field goes back to its value when the change it came from is taken back.
- A line added in place has the defaults of its yes/no fields.
- A button on a kanban card says what went wrong, and the board shows what it changed.
- A banner that appeared under a mouse at rest stayed there, over the buttons below it, until the mouse
  moved away. It now leaves by itself; it waits when the mouse moves on it.

## [0.2.0] - 2026-12-24

The CRM, team chat, a calendar, the assistant Ora, changes made in the browser, and a new look for
the whole client; underneath, the platform services that apps share.

**Upgrading from 0.1:** back up, install 0.2, look at `modora module upgrade --dry-run`, run
`modora module upgrade`, restart. Servers answer 503 until the upgrade ran. Worth knowing:

- `Monetary` fields are rounded to their currency. A field that needs more decimals, such as a
  unit cost, sets `digits=`. Amounts already stored are rounded the next time they are written.
- Other sites can no longer show Modora in a frame, except for the CRM's embeddable forms.
- Add `"modora": ">=0.2"` to the manifest of a module that uses what is new here. Modora 0.1
  refuses a manifest that has the key.
- Phone numbers are stored in international form when they are written; the ones you have stay as
  they are, and are found either way.

### Added
- `GET /web/ready` (P15.5): whether the database can be used, for load balancers.
- Pages cannot be framed by other sites, and every response has `X-Content-Type-Options` (P15.6);
  `SECURITY.md` says how to report a vulnerability.
- Manifest key `modora` (P15.7): the Modora versions a module works with (`">=0.2"`), checked
  before it is installed or upgraded.
- `modora module upgrade --dry-run` (P15.8) shows what an upgrade would run, create and delete, and
  `rename_field` / `rename_model` keep the data of what a migration script renames.
- REST: records have an `ETag`; `PATCH` and `DELETE` with `If-Match` answer 412 instead of
  overwriting what somebody else changed (P15.9).
- An upgrade from the last release is checked on both databases in CI (P15.2).
- **Ora does what the user can do on their screens**: press the buttons of a form or a list, fill in
  dialogs (win or lose a deal, merge contacts), run actions made in Settings, post notes and emails,
  plan and finish activities, follow records, work in chat rooms, print, export and import, open any
  screen, and, for administrators, change settings, screens and menus. It has the user's rights only,
  and everything that changes or sends something waits for their approval. Addons need nothing for
  their buttons; `@api.tool(listed=True)` offers other methods.
- **CRM, deals and pipelines** (P14.2–P14.4): the built-in `crm` addon. A deal is one record from
  first contact to close, in pipelines with their own stages, boards and menus: what it is worth
  (one-off and recurring, in any currency), how likely it is, what comes next, and why it was won or
  lost. Stages have gates (required fields, a condition) and limits, every move is kept as data, and
  people see their own deals, their teams' or all. Ora can sum up a deal, say what to do next and
  leave a draft.
- **CRM, capture** (P14.5): deals come in by web forms (a page of their own, or one line of script on
  any website), by `POST /crm/intake` with an API key, and by email. Everybody is matched with the
  contacts and the open deals there are, so writing twice makes one deal. Forms need no cookies, keep
  the consent given, and stop programs and floods.
- **CRM, assignment** (P14.6): rules share the deals nobody owns out among the members of a team, by
  turns or to whom has the fewest, in proportion to their capacities and up to a limit; each deal
  tells which rule gave it. A team may have so many working hours to answer who came in, and owners
  and leaders are told when nobody did.
- **CRM, follow-ups and meetings** (P14.7): the stages of a pipeline start a cadence on the deals that
  enter and stop it when they leave; calls, emails and meetings are logged in a dialog that plans what
  follows; meetings are arranged from the deal, invite its contact and tell on the deal what the
  customer answered. Models say whom their records are about (`_message_contacts`), and the composer
  offers to email them.
- **CRM, scores** (P14.8): a deal has a score from 0 to 100 made of the points of score rules and of
  how likely it is to be won, learned every night from the closed deals of its pipeline; its form
  tells which factors gave or took how many points, and so does Ora.
- **CRM, forecast and targets** (P14.9): each deal has a forecast category (pipeline, best case,
  commit, closed); targets for salespeople and teams are shared out over months; one report puts
  what is won, committed and weighted beside the targets and the forecast of a week ago, which is
  kept every Monday.
- **CRM, analytics** (P14.10): how far deals get, how long stages take, and win rates by source,
  owner, reason and label, each a query over the deals and their stage history; the overview is the
  home of the app.
- **Quotations from deals** (P14.11): the example addon `addons/crm_shop` in the repository makes
  orders of the example shop from deals; a deal shows its orders, is worth what they come to and is
  won when one is confirmed. The reference for extending the CRM.
- **CRM at scale** (P14.12): measured with a million deals and two million contacts (the `pgcrm`
  suite of `tools/bench`, `docs/benchmarks.md`), with the indexes that takes. The board of a
  pipeline opens with its open deals and those closed in the last 30 days (filter *Current*).
- A guide to the CRM, for its users and for modules built on it.
- Graphs draw several measures side by side, and graphs and pivots keep the order of fields with
  `lanes`, such as stages. The query of a `QueryModel` may join the tables of many2many fields.
- Actions with `target="new"` open in a dialog over the page, and a button answers
  `{"type": "close"}` to close it. The status bar shows a `Many2one` field (the records of its
  domain), the badge a `Boolean` one, and records with activities have `activity_summary`.
- The `email` and `phone` keys of `_duplicate_keys` are indexed, and
  `modora.orm.duplicates.records_by_key` finds the records of any number of addresses in one indexed
  query. Incoming email finds its contacts that way.
- **Attribution** (P14.1): the built-in `attribution` addon keeps campaigns, sources and channels, and
  a mixin that fills them from the `utm_*` parameters of an address or from the referrer.
- `models.QueryModel`: a read-only model over a `SELECT`, for reports that join, union or aggregate
  other models, with domains, access rules, pivots and dashboards as on any model.
- Boards: `Many2one(lanes=...)` keeps a column for each record it names (the stages of a pipeline),
  in order and also when empty, and `ui.kanban(sum=[...])` totals several fields per column.
- **Studio, the layer of changes** (P18.5): the built-in `studio` addon keeps what the group
  *Customize screens* changes on a view as one extension applied after every module's, with
  versions, undo and *Back to the original*. An upgrade never fails because of a customization:
  what no longer fits is left out and administrators are told. `?studio=off` in the address shows
  every screen as the modules define it.
- **Customize a form in the browser** (P18.6): drag fields, groups and tabs, add existing fields or
  new ones, change labels, help, widgets and when something is hidden, read-only or required,
  remove and bring back; by pointer or keyboard, as a draft until *Save*. Open pages of other
  users show the change at once.
- **Customize lists, boards and searches** (P18.7): columns with their order, totals and first
  sorting; the fields of a card and what the board's columns stand for; the fields, filters and
  groupings of the search.
- **Arrange menus** (P18.7): rename, move, hide, limit to groups, and make new menus that open the
  records matching rules. Changes are put on top of the modules' menus and survive upgrades.
- **Export customizations** (P18.8), in Settings and as `modora studio export`: custom fields,
  screens, actions, automation rules and menus (scripts on request) as a normal addon, without
  database ids. `modora.data.Format` puts references into a text, such as a view's condition.
- **Errors in Settings** (P18.9): failed requests, jobs that gave up and errors of the browser,
  equal ones as one line with a count, the module, what to do and the trace; kept 30 days.
- **Rights of a user** (P18.9): what somebody may do with a model or one record, through which
  group, and which access rule says so.
- *Send a test email* in the email settings, which says in words why it failed.
- Guides: administrators' ([Shape Modora from the app](https://github.com/BytesRaw/modora/blob/main/docs/guide/shaping.md))
  and developers' (*Modules people customize*).
- `ui.move(target)` in an inheriting view puts a node that is already there somewhere else.
- **The data model in Settings** (P18.1): menus for models, fields, access rules, external ids
  and attachments under Technical › Data model. A model's form shows what belongs to it and
  opens its records (`/web/model-<name>` for any model); access rules are boxes to tick.
  Administrators can turn on developer details in their profile: where each field, view and
  action on the screen is defined.
- **What every record can do** (P18.2): a form's *More* menu duplicates, archives and restores
  the record, copies its link and shows who made and changed it (`record_details`). Copies
  leave out the fields the user may not see.
- **Actions on records** (P18.3): administrators add entries to the *Actions* menu of lists and
  the *More* menu of forms, made of the steps automation rules use, for chosen groups and
  records, run as the user or as the system. `sys.action` of type `server` holds them
  (`run(ids)`, `matching_actions`), `get_views` offers them as `record_actions`, and
  `sys.automation_run` logs each run.
- **Scripts** (P18.4): Python written in the client, as a step of an action or an automation
  rule or as a scheduled action, with a time limit, versions and *Try it*, which shows what would
  change and undoes it. Off unless the server's configuration has `allow_scripts = true`, and
  written only by members of *Write scripts* shortly after signing in.
- **Signing in again for what matters** (P18.4): code can ask that the user proved who they are
  within ten minutes (`require_confirmation`, `ConfirmIdentity`); the client asks for the
  password, or a passkey, and repeats the call.
- **Discuss, team chat** (P17): the built-in `discuss` app with open rooms, rooms by invitation
  and direct chats; mentions, answers, reactions, files, pinned messages, drafts and search;
  records shown as cards to those who may read them; who is online and who is typing; and per
  room what one is told about. It has a screen of its own and a panel beside any other screen,
  and every form gets a *Discuss* button. Settings > Discuss deletes old messages per kind of
  room. `discuss.room._post` posts from code.
- **Ora in rooms** (P17.7): `@Ora` in a room answers with what everybody in it may read
  (`discuss_ai`, installed by itself with `discuss` and `ai`), and sums up what one missed.
- **Quiet hours** (P17.5): a time of day without banners, in the profile.
- **For addons** (P17): actions of type `client` open a screen registered with
  `registry.screens`, `registry.formTools` adds a button to every record's form, the context key
  `access_audience` narrows rights to what several users may all do, `sys.presence` tells who is
  online, `sys.bus._revoke` takes a channel away from open connections, and `_export_references`
  adds to the export of personal data.
- **Calendar** (P13.10, the `agenda` addon), a new built-in app: events about any record, with attendees; invitations
  by email that mail programs answer, the answers showing on the event; repeated events (RFC 5545
  rules), changed one by one, from one on or all; who is free or busy; private events; meeting
  activities that make events; a personal feed for other calendar programs. Contacts have a
  Meetings button. `modora.tools.rrule` and `modora.tools.ics` read and write recurrence rules
  and calendar files.
- `ui.form(string=…)` titles a new record's form, and `create=False` leaves out its save bar.
- **Working together** (P13.9): open lists, boards and forms follow what others change, a form
  shows who else has the record open, and a save over a newer version is refused with the other
  user's changes shown. `save` takes the `version` a record was read with (`__version` of
  `read_spec`) and raises the new `ConflictError` (409).
- **Boards** (P13.7): columns show totals (`sum=`) and a progress bar by a selection field
  (`progress=`), load their cards page by page, fold (remembered per user) and take new cards by
  name. Every value of a selection has its column, and a card held at the edge scrolls the board.
- **Lists** (P13.6): rows of `editable` lists are edited in place; one field is set on all the
  selected records with one `write`; `@api.batch_action` offers a method for the selection;
  users choose their columns (kept in the new `sys.user_setting`) and can select every record
  the search finds.
- **Dashboards** (P13.5): `ui.dashboard` views with numbers (`ui.kpi`: a count, sum, average
  or extreme, compared with the period before), graphs, pivots and short lists (`ui.tile`),
  of one model or several, each read with one query. A click opens the records behind a number.
- **Activity view** (P13.4): records by kind of activity, late, today or planned; a cell
  finishes, changes or plans them. The bell counts the activities due besides the unread
  notices, live. Models with a thread are searched by `activity_state`, `activity_date` and
  `activity_user_ids`, and contacts now have a thread of their own.
- **Calendar** (P13.3): `ui.calendar` views show records on a month, or on the hours of a week
  or a day. Records move by mouse, touch and keyboard, get longer or shorter at their end, take
  the colour of a field and can be hidden by person, kind or status; a click or a drag on free
  room makes a new one.
- **Pivot tables and graphs** (P13.1, P13.2): `ui.pivot` and `ui.graph` views. A pivot groups
  on rows and columns with several levels (dates by day, week, month, quarter or year), shows
  any stored number as a sum, average, lowest or highest, folds, flips, sorts by a measure and
  downloads as XLSX; each header opened is one grouped query. A graph shows the same groups as
  bars, lines or a ring, stacked or cumulative, or as a table. A click on any number or mark
  opens the records behind it.
- **Loading a provider's models:** *Load models* on an AI provider asks the provider for its
  list of models (no tokens spent; it also checks the key and the address) and adds the chat
  models it doesn't run yet, or links the catalogue's entry of the same id; embedding, image,
  speech and safety models are left out. `modora.ai.Provider.models()` returns the list as
  `ModelInfo` for each protocol.
- **Building without code, and evals** (P12.9): `modora introspect` describes a
  database's models (fields, methods, views) as JSON; Ora's tools `create_custom_field` and
  `create_automation_rule` for administrators and `save_search` for everyone, each confirmed
  and audited; a step-by-step guide for addon authors and coding agents
  (`docs/guide/addon-authors.md`); and an eval suite (`tools/ai_evals.py`, run nightly) that
  scores each model provider on 23 business tasks.
- **Ora** knows today's date, the user and their company, and tells users who aren't
  administrators that an administrator makes custom fields and rules; the tools that write
  records say how links and lines are given; the shop's confirm, deliver and cancel actions are
  Ora tools, so confirming an order through Ora also sends its email.
- **`/mcp`, Ora's tools for external agents** (P12.8): a Model Context Protocol server
  (Streamable HTTP, stateless JSON answers) signed in with an API key whose user may use the
  assistant; read-only keys get the read-only tools only and cannot write, keys limited to some
  models stay within them; tools carry read-only and destructive annotations; changes are
  audited. `AiTool` gains `read_only` and `destructive`.
- **Ora in automation rules** (P12.7): an *Ask Ora* action that classifies records into a
  selection or boolean field, fills fields or summarises them (into a field or a note), in
  batches with the fast model, as the action's user and within the budgets, every answer
  checked against its JSON Schema before writing; `records.ai_extract(schema, sources)` for
  code; `modora.ai.schema.errors` checks JSON against a schema. Automation runs can be
  *partly done* when an action leaves records out (actions' `_apply` may return a note).
- **Ora in the web client** (P12.6): a side panel on every screen (top-bar button, Ctrl/⌘+J)
  that sends the open action, record or selection with the question, streams the answer with
  links to records, shows proposed changes as cards to approve or decline, reloads the views
  of changed models and lists the user's chats; `@Ora` in a chatter asks about that record and
  is answered there as a note. `screen`, `recordsChanged` and `onRecordsChanged` in
  `@modora/core`.
- **Ora's tools and documents** (P12.5): describe models and fields, search, group, find and
  read records, open them in the client, list and read attachments, and create, change or
  delete records after approval; public methods marked `@api.tool` (schema from type hints,
  `confirm=True` for side effects); fields marked `ai=False` (and private or group-restricted
  ones) never reach a provider; files sent with a question go natively to models that read
  PDFs and images, otherwise as text extracted once per content (`pypdf`, new dependency,
  BSD-3-Clause; spreadsheets through the import readers); each company chooses the models Ora
  may use. `modora.tests.make_pdf` builds small PDFs for tests.
- **Ora's agent loop** (P12.4): a turn runs as a job with no database transaction open while
  the model works (each step commits in a short transaction of its own), streams its answer
  over the bus, runs tools as the user through the RPC entry point, turns changes into pending
  actions (`ai.action`) the user approves or declines, stops at limits of steps, tool calls and
  time, logs every tool call on the run and audits approved changes (`via: ai`). Addons add
  tools through `ai.toolbox`; `Message.to_json()`/`from_json()` store conversations.
- **The `ai` addon** (P12.3): AI providers with write-only API keys (or a `MODORA_AI_*` server
  environment variable) and a test button, a model catalogue shipped as data (context windows,
  list prices, capabilities) with a default model per purpose, chats with Ora visible to their
  owner only, runs recording tokens, cost, duration and outcome of every model call, budgets per
  user or company (tokens or cost per day or month) checked before each call, Ora's bot user,
  the groups AI / User and AI / Manager, a Settings section, retention of runs and chats, and
  chats scrubbed by personal-data erasure.
- **AI providers** (P12.2): `modora.ai` with normalised messages (text, images, documents,
  tool calls and results), tools as JSON Schema, streaming events, structured output and
  token usage; the Anthropic Messages, OpenAI Chat Completions (and any OpenAI-compatible
  server) and Gemini protocols written on `httpx2` (new dependency, BSD-3-Clause); capability
  fallbacks, prompt caching, retries with back-off, a scripted `FakeProvider` and
  `tools/ai_check.py` to try a model server by hand.
- **Contacts, complete** (P11.14): phone numbers stored in E.164 (new dependency
  `phonenumbers`), address and tax id validation hooks, extra addresses
  (`contact.address`: delivery, billing, other, found with `address_get`), company
  hierarchies (a company's parent company, group and subsidiaries), industries, tax ids, and
  bank accounts with an IBAN check.
- **Personal data** (P11.14): models with `_personal_data = True` can export everything about
  a record (`/web/personal-data/<model>/<id>`, JSON) and erase it: the record is anonymised,
  copies of its names, addresses and numbers are removed from messages, and its attachments
  deleted; references keep pointing at the anonymous record. Contacts have both buttons.
- **Duplicates and merge** (P11.13): `_duplicate_keys` on a model (email, phone, name; names
  by trigram similarity on PostgreSQL), `find_duplicates()` for a whole recordset in one query
  per kind of key, and `merge_records(target, sources)`, which repoints every Many2one,
  Many2many and `res_model`/`res_id` reference set-wise, fills the target's empty fields and
  writes an audit entry. Contacts have a *Merge duplicates* assistant. Actions accept
  `target="main"` to open with a new breadcrumb trail.
- **Automation rules** (P11.12): `sys.automation_rule` with event, time and webhook triggers, a
  domain condition and actions (set values, call an `@api.automatable` method, send to a
  webhook; with `mail`: post a message, plan an activity, start a cadence, send a template),
  run in batches on the job queue with a run log and a loop guard. Never evaluated Python.
- **Outbox and webhooks** (P11.11): model events (create, write of chosen fields, unlink, custom
  events from `env["sys.event"].emit`) written to `sys.event` in the transaction of the change,
  only for models something subscribes to; `sys.webhook` sends them in signed batches
  (HMAC-SHA256 in `Modora-Signature`) with retries and a delivery log, and
  `sys.webhook.inbound` lets another system call a method marked `@api.automatable`.
- **Custom fields** (P11.10): models with `_custom_fields = True` keep administrator-defined
  fields (`sys.custom_field`: text, number, date, yes/no, selection, link) in a `custom` JSON
  column; they read, write, search, sort, group, import and export like stored fields, get an
  expression index on PostgreSQL when marked indexed, and show where a view places
  `ui.custom_fields()`. Adding one changes no table and needs no restart. Contacts allow them.
- **Saved searches and defaults** (P11.9): favourites in the search menu (`sys.saved_search`:
  personal or shared, one default per user and action, applied when the action opens), saved
  lists of export fields, and default field values per user, company or everyone
  (`sys.field_default`, set from a form field's menu and applied by `default_get` from a
  per-process snapshot, so without a query per `create`).
- **Settings page** (P11.8): `sys.settings`, a transient model addons extend with fields
  declaring what they set (`config_param=`, `implies_group=`, `installs_module=`), shown as
  Settings › General settings with a section per app; the email (SMTP, IMAP, routes) and
  localization (company country and currency, *Multiple currencies* group) settings live
  there. `ui.form(settings=True)` marks such a page; URL actions accept `target="self"`.
- **Audit log** (P11.7): `sys.audit` records sign-ins, failed sign-ins and sign-outs,
  password and two-factor changes, group and access changes, API keys, system parameters,
  exports and deletions on models with `_audit = True`, in the transaction of the change;
  listed in Settings › Technical › Audit log and pruned by a daily scheduled action
  (`audit.retention_days`).
- **Multi-company** (P11.6): `per_company=True` fields hold one value per company (JSON keyed
  by company id, read with the row; searched, sorted and grouped by the current company's
  value), `Many2one(same_company=True)` refuses links to another company's records (checked in
  batch), and a company switcher in the web client's top bar chooses the current company and
  the companies shown too (`POST /web/session/companies`, kept with the session).
- **Account lifecycle** (P11.5): invitations and password resets by email (single-use, expiring,
  hashed tokens) and the pages to choose the password; sign-in throttling per login and per
  address (429 with `Retry-After`); two-factor sign-in with authenticator app codes (TOTP);
  passkeys (WebAuthn) to sign in without a password; sign-in through OpenID Connect providers;
  read-only and model-limited API keys (`scope`, `allowed_models`). Signatures are checked in
  pure Python (`modora.tools.signatures`, `modora.tools.webauthn`, `modora.tools.totp`).
- `modora.tests.webauthn` (test keys and a virtual passkey authenticator).
- **Incoming email** (P11.4): `mail.route` addresses that create records from email, replies
  matched to their thread (quoted `Message-ID`s or a signed reply-to address that outgoing
  emails now carry when `mail.inbound_domain` is set), bounces marking the message failed and
  the contact's address bounced; read from IMAP by a scheduled action or posted to
  `POST /mail/inbound` (signed). `modora.tests.imap.ImapMailbox` for tests.
- **Inbox, mentions and notifications** (P11.3): `mail.inbox` items per user (mentions,
  assignments, messages on followed records, activities due) with the unread count pushed over
  the bus; the top bar's inbox, `@` mentions in the chatter composer
  (`message_post(mention_ids=…)`), a Follow button (`message_follow`, `message_unfollow`), and
  a per-user choice of in-app, email or daily digest notifications in the profile.
- **Activity kinds and cadences** (P11.2): `mail.activity.kind` (email, call, meeting, to-do;
  icon, default summary and delay in days or business hours, next kind to suggest) and
  `mail.cadence`, ordered steps of activities with assignee rules, started on records in one
  call (`records.cadence_start(cadence)`), moved on when a step is done and stopped when a
  record leaves the cadence's domain, all in batch. `activity_schedule(kind=…)`; marking
  activities done works in batch; the chatter plans activities by kind.
- **Teams and working time** (P11.15): `org.team` with members (role, capacity, taking
  assignments) and `org.schedule` (weekly hours in a time zone, holidays) with business-time
  arithmetic, `schedule.add_hours(start, hours)` and `schedule.hours_between(a, b)`, correct
  across weekends, holidays and daylight-saving changes (`modora.tools.worktime`); companies
  have a working schedule, `base.schedule_standard` is the default. Settings › Users &
  Companies › Teams and Working schedules; a `float_time` widget shows hours as `hh:mm`.
- New lines of an editable one2many list start with their model's defaults.
- **Change tracking** (P11.1): `tracking=True` on fields of `mail.thread` models logs one
  chatter message per record and flush, with the old and new value of each changed field in
  `mail.message.change` rows (typed, searchable); the chatter shows them as *old → new*. The
  shop example tracks an order's customer and status.
- **Documentation site** (`docs/`): getting started, guides to the ORM, modules, views,
  platform services, testing and deployment, the HTTP, command-line and Python API references.
- `modora scaffold <name> [folder] [--model …]`: a new module that is also a Python project,
  with a model (fields, a computed field, a constraint, actions, list/form/search views), its
  access rule, menus, tests and a README; it installs and its tests pass as generated.
- `modora.db.errors.ConnectionLost` and `Cursor.fetch_column()`.
- **Container image** (`Dockerfile`, published to `ghcr.io/bytesraw/modora` with each
  release for `linux/amd64` and `linux/arm64`): Granian, the built-in addons and the
  PostgreSQL driver, run as a non-root user with a health check; `docker/compose.yaml` runs it
  with PostgreSQL and a job worker. Documented in the new Docker page, with a production
  configuration guide (workers, connections, PostgreSQL settings, limits) in Deployment.
- `modora run -i …` takes the password of the `admin` user of a database it creates from
  `MODORA_ADMIN_PASSWORD`, like `modora db init`.

### Changed
- Fewer queries: what a query found under a user's access rule is not checked again until something is
  written, the rules of all models share what they know of the user, columns that computed fields
  read (`display_name`) come with the search, the names of all the records that the Many2one fields
  of a list or form link to come in one query, and conditions another part of a domain makes
  pointless are left out.
- The chatter has a shaded panel of its own, beside the form or below it, and its message box
  stands out from the form's fields. On phones its three buttons fit side by side.
- **The glass look, first part** (P16.1): the web client's colours, radii, spacing, type,
  shadows and motion are design tokens (`--md-*`) with one value for light and dark, checked
  for a contrast of at least 4.5:1 on every surface; floating bars and panels use a glass
  material over a wallpaper that follows the theme, and switching between light and dark is
  animated (not with reduced motion or slow graphics). Users choose clear or tinted glass in
  the user menu or their profile (`auth.user.glass`). The Inter font is served by the client.
- **Component library** (P16.2): `@modora/ui` holds the client's base components (buttons,
  segmented controls and tabs, text, number, duration and rich-text inputs, switches, check
  boxes, date picker, combobox and tags, editable tables with drag handles, file and image
  fields, avatars, status pills and steps, menus, dialogs, sheets and toasts), each usable by
  keyboard and screen reader. Addon widgets import them from `@modora/web`. `pnpm dev` serves a
  gallery of every component in each state, checked by screenshot tests in light and dark.
- **Field widgets on the library** (P16.3): text, number, duration, choice, date, rich-text,
  file and image fields use the new components. Numbers show in the user's format, dates and
  times are typed in the user's format or picked, Booleans are switches in forms, file fields
  show the file's name and size (read without its content: `read_spec` takes
  `{"size": true}` for a binary field), and an image field without a picture shows initials.
  Forms save the same values as before. A password field no longer shows its value read-only.
- **Relation widgets on the library** (P16.4): a Many2one searches while typing and offers to
  create the typed name, to create and edit it in a dialog, and to search more in a dialog; its
  open button shows the record in a dialog, so the form keeps its edits. `many2one_avatar`
  adds the record's picture or initials. Many2many tags take their colour from
  `options={"color_field": ...}`. One2many lines with a `handle` column move by mouse, touch
  or keyboard. New: `name_create(name)` on every model, and `display_name` can be searched.
- **The glass shell** (P16.5): the top bar is two glass capsules, the sidebar a glass
  panel and the views sit on a paper stage that scrolls on its own; the root menu shows the
  apps as glossy tiles on glass. On phones and tablets (up to 860 px) a bottom bar holds the
  app's first menus and a "Menu" button for the whole tree. Opening Ora moves the content
  aside on screens of 1240 px and wider. Addons can put panels beside the app tiles with
  `registry.homePanels` and the `HomePanel` component.
- **List and search on the library** (P16.6): the search is a glass capsule with its facets
  as chips and a panel of filters, group-bys and favourites; the views switch with a
  segmented control. A selection shows a floating bar with its count, Delete (or Select, when
  choosing records) and a button to clear it. The pager's range can be typed (`1-500`).
  Groups show their count as a pill. On phones, rows become cards. A browser test scrolls
  10,000 rows and compares the dropped frames with the previous look in the same run.
- **The form on the library** (P16.7): the header's buttons float in a glass bar with the
  Print menu and Delete, the status beside them; a save bar floats while there are unsaved
  changes; the notebook's tabs slide and follow the arrow keys; the chatter sits beside the
  sheet on wide screens. New view nodes `ui.stat_buttons` and `ui.stat_button`:
  related-record buttons with an icon, a count and a label. Contacts show the people of a
  company; the shop adds the customer's orders to the contact form by view inheritance and
  puts them on the order form. An action's `domain` and `context` may be expressions of
  `active_id`, the record it is opened from, kept in the address so a reload shows the same
  records. The shop order form drops its separate Print button (the Print menu prints).
- **The chatter on the library** (P16.8): message, note and activity are icon buttons that
  open up to icon and text, with a pill under the active one (the words always show below
  the sheet and on touch screens). Team notes are violet with a lock and "Team only". The
  activity composer picks the kind with icon buttons, the due date with the date picker and
  the user with the Many2one widget, and activities can be edited. New component
  `ToggleBar`.
- **Notifications on the library** (P16.9): the bell opens a glass panel with two tabs,
  Inbox and Activities (your activities per model as late, today and planned, then the due
  ones with Done and Tomorrow; Tomorrow's toast can undo it). A new inbox item arrives as a
  banner at the top right with Open and Mark as read: it leaves by itself, waits while the
  pointer is on it, is announced to screen readers and moves to the bottom rather than cover
  the field you are typing in. New components `BannerProvider`/`useBanner`; new methods
  `mail.activity.load_mine` and `action_tomorrow`.
- **Kanban on the library** (P16.10): columns and cards on the new look; a card moves to
  another column by mouse, by touch (press and hold, then drag) and by keyboard (Space, the
  arrow keys, Space; Escape cancels), with the lifted card following the pointer and the
  target column marked. Moves are announced to screen readers.
- **Ora on the library** (P16.11): the orb in the top bar (still, turning while Ora
  works) opens the panel, which grows out of it: a column beside the page from 1,240 px
  (never covering the field a proposed change is about), over the page below that, and a
  sheet from the bottom on phones. A first look with a large orb, answers that stream in
  with a caret, confirm cards with Approve and Decline, and the context line ("Sees: …")
  inside the question box. New component `Orb`.
- **The whole client on the library** (P16.12, M11): the sign-in pages, the profile, the
  user and company menus and the import and export dialogs moved too, and the client's old
  stylesheet is gone: every colour now comes from `@modora/ui`, and a test fails on a colour
  set anywhere else. The views, the profile and Ora's panel load when first shown, so the
  first page is smaller than before the glass look (about 186 kB compressed, was 194 kB).
  New components `Field` and `Logo`, check items in `Menu`; `Select` with `block={false}`
  now fits its content. `pnpm screens` compares every screen in light and dark with its
  picture and runs axe on it (no serious issue), and opens the same screens in Firefox and
  WebKit. New docs page: the web client, with screenshots.
- The web client has a tab icon (the Modora mark); browsers no longer ask for `/favicon.ico`.
- **The top bar, closer to the glass sample:** one trail of where the user is (the app, then
  the breadcrumbs of the open actions and record) instead of a second one on the stage; the
  search sits in the middle of the top bar (its tint without the blur; on its own row on
  phones); the stage's toolbar holds the view's buttons, the list's pager and an icon-only view
  switcher; a form has a pager through the records of the list or board it was opened from
  (unsaved changes are saved first); a sun or moon button turns the theme, and the user menu
  is a popover with the theme and the glass as segmented controls, the profile and logging
  out. New screens rise into the stage; the light or dark theme spreads from just below the
  wallpaper's sun or moon with a soft edge (it started near the bottom of the screen).
  Views fill the top bar through `ShellSlotsContext` of `@modora/core`.
- **Search everything with Ctrl+K** (P13.8): `Ctrl+K` (`⌘K`) or the magnifier in the top bar
  finds menus, actions and the records opened last, and any record by a part of its name, email,
  phone or reference. Models opt in with `_search_fields`; a search index in the database
  (PostgreSQL `pg_trgm`, SQLite FTS5) answers in some 30 ms among a million contacts, and access
  rules apply. With the `ai` addon the palette also asks Ora.
- **Lists keep what you set** (P13.11): going back with the browser's button or a breadcrumb,
  or reloading, finds a list or board with its filters, groupings, sorting, page, open groups
  and scrolled place; opening a menu starts afresh. Another search now starts at its first
  page. Addon views can keep values the same way with `useKept` of `@modora/core`.
- **Custom filters and groups** (P13.11): the search panel builds filters from rules (field,
  condition, value; all or any) and groups by any stored field, dates by year, quarter, month,
  week or day. Both combine with the view's own filters and are saved with favourites. Groups
  of dates show as "December 2026" or "Q4 2026", groups of yes/no fields as Yes and No.
  `fields_get` describes whether a field is `searchable`.
- **Read-only for those who may not edit:** `get_views` says what the user may do with each
  model's records (`access`), and the new `record_access` what they may do with a record where
  record rules decide. Forms the user may not change are shown to read, and *New*, *Import*,
  *Delete* and dragging are offered only to those who may use them. The server refused these
  before too, but only when saving.
- **Faster requests:** a verified session or API key is cached per process and checked
  against a session stamp read with the registry sequence (authentication drops from several
  milliseconds to about 0.2 ms per request); pooled PostgreSQL connections are pinged only
  after 30 s unused, and a request whose first statement finds its connection lost runs again.
- **Fewer queries:** `search_read_spec` reads the page's columns with the search, reading a
  one2many also loads the children's columns, and a search without limit returns its ids as
  one array on PostgreSQL.
- **Shop example:** the order list's sort order is served by a `(date, id)` index.
- The `install_modules` test fixture finds the addons of `MODORA_ADDONS_PATH` by default.

### Security
- A `Many2many` field could show linked records that the user's access rule, or the field's domain,
  leaves out when the condition follows a relation (`team_id.leader_id`): the related table was not
  joined to the records, so any of its rows met the condition.
- **Access hardening** (P12.1): attachments of a record are reached only by users who may
  read that record; fields hidden by `private=True` or `groups=` can no longer be sorted by,
  grouped by, aggregated or exported by other users; `exists` is no longer callable over RPC;
  `sys.cron.run_now`, `sys.automation_rule.action_check_now`,
  `sys.webhook.delivery.action_retry` and `message_post_with_template` check the caller's
  rights before elevating; webhook secrets and tokens are visible to administrators only. An
  access-matrix snapshot (`access_matrix.txt`) and an adversarial RPC/REST suite keep the
  boundary reviewed.

### Fixed
- **Amounts are rounded to their currency** (P15.4): a `Monetary` field took `0.9000000000000001`
  as given. It is rounded whenever it is written or computed, and when the currency changes;
  `digits=` gives a field its own precision (unit prices). `currency.round()` no longer rounds a
  half down because of binary noise (3 × 1.005).
- A database older than the installed code answered every request with an error 500 (P15.5): it
  answers 503 and says to run `modora module upgrade`, logged once, and goes on once that ran.
  `/web/health` no longer depends on a database.
- An upgraded SQLite database accepted empty values in new required columns, and later upgrades
  rebuilt every table that had got a new reference.
- On a slow connection, a value a form suggests could replace what had been typed meanwhile.
- Ora's panel showed an error when its chat had been deleted elsewhere: it starts a new one.
- Ora understands search conditions that a model writes as text, instead of failing a step.
- Upgrading a database with demo data took the groups other modules had given the demo user.
- Editing or making a record whose form shows a computed field about other records (the next
  activity, a number of related records, a currency's rate) no longer fails: for the draft of a
  record it has that record's value, and a record that does not exist yet matches nothing.
- `read_group` gives the average of a decimal field as a float on PostgreSQL too.
- Assigning a record to a many2one field gives `write` methods its id, as clients do, not the record.
- The method of a stored computed field may search or call `env.ref`: writing what is pending no
  longer starts the same computation again, without end.
- A required, translated field with a default can be created (its column gets the default as the
  text of the source language).
- The settings could not be opened or saved once a record chosen in them (such as Ora's model) was
  deleted.
- A button of a record opened in a dialog can answer with an action, and an action that opens the
  record already on the screen reads it again.
- A bus message sent while the server was answering a page's subscription could be lost.
- An empty `Json` field is `NULL` in the database, so `("data", "=", None)` finds it and `!=` leaves it
  out: it was stored as the JSON value `null`. Upgrading `base` (0.1.1) corrects existing rows.
- An error of the browser while a page starts, before the session is known, was not reported.
- A theme or a glass chosen right before the page is left or reloaded was not saved.
- A menu opened again right after choosing from it closed by itself.
- Ora's answer failed when something else wrote to the database at the same moment ("database is
  locked" on SQLite, a concurrent update on PostgreSQL): each step now tries again, like a request.
- What is typed in a script right after Enter or Tab stays in order.
- The chat's unread count could miss a message that arrived while the list of rooms was loading.
- `modora module upgrade shop` also upgrades the modules depending on `shop`: what they change in
  its records was overwritten until they were upgraded themselves.
- A search view may name a custom field, and a filter with a domain on a field that does not exist
  is refused when the view is saved.
- When a user saved a record twice within one second, a form opened before could save over the
  second change without showing it: `write_date`, the version of a record, now keeps
  microseconds. A form also no longer takes a new value of a field being edited from a reload
  that was already on its way.
- Upgrading modules added the attendees of the agenda's demo meetings and the lines of the
  shop's demo orders again. A contact now takes part in an event once.
- PostgreSQL's `pg_trgm` extension is installed in the `public` schema when possible. Where
  several databases of Modora share one PostgreSQL database in schemas of their own, dropping one
  took the search indexes of the others with it. Similar names are now also found when the
  extension is outside the search path.
- Defaults of One2many and Many2many fields were lost in new forms (or failed them); they now
  show and are saved. A required column left empty on a new row takes the field's default.
- Events of less than 45 minutes hid their title behind the time in the week.
- On SQLite, a request that read before another one wrote failed with "database is locked"
  instead of running again.
- Reading the children of a record left out a change of parent made in the same transaction
  and not written yet.
- The web client dropped the bus messages it had missed when it reconnected, and those that
  arrived while it began to follow another channel; it now gets each of them once.
- Another user's change no longer replaces the text being typed in a form.
- On narrow phones the pager, the columns and the view buttons no longer run off the screen.
- Links to a record go to an action with a form, never to a dashboard of the same model.
- On PostgreSQL, creating or writing several records at once with a JSON field holding a
  list failed or split the list (batched inserts and updates now keep it one value).
- `modora test --help` failed with a markup error.
- A form saved right after an edit that recomputes other fields (Save clicked while the
  `onchange` call was still running) stayed in edit mode with those fields unsaved; the save
  now waits for the call and sends its result.
- On phones, list rows shown as cards lost their check box (the selection cell counted as an
  empty column), and the record's name was squeezed into its place.
- The list's "select all" check box sat a few pixels left of the rows' check boxes.
- Suggestion lists, date pickers and menus opened inside a dialog showed beneath it; they are
  now above it.
- The choices of the search panel were announced as menu items without a menu; they are check
  boxes now.
- The view attributes `edit=False` (forms) and `delete=False` (lists) had no effect in the client.
- A card moved by keyboard could lose the focus when the board was slow to draw it in its new
  column.
- A card dragged to a column that the server refuses went back without a word; the reason shows.
- Closing the search panel and typing a search at once lost the focus to the panel's button,
  so that Enter opened the panel again.
- The fields every record has are labelled Created by, Created, Changed by and Changed
  (they read "Create uid", "Create date" and so on in exports and filters).
- The activity composer opened before its kinds had loaded: the row of kinds popped in above
  the focused summary, and Shift+Tab pressed meanwhile skipped it. It now opens with them.

## [0.1.0] - 2026-11-30

First public release: the framework and its built-in addons in one package.

### Added
- **ORM:** models declared as Python classes (`_name`, `_inherit`, `_inherits`, abstract and
  transient models), recordsets, the environment (`sudo`, `with_user`, `with_context`,
  `with_company`), a transaction cache with batch prefetch and buffered writes, CRUD with
  `Command`, domains compiled to SQL, `read_group`, computed, related and inverse fields with
  `@api.depends`, constraints, onchange, schema sync and access control (operations,
  record domains and field groups).
- **Module system:** manifests, dependencies, discovery through the `modora.addons` entry
  point and `--addons-path`, install, upgrade and uninstall with migration scripts, data
  files in Python and CSV, demo data.
- **Built-in addons:** `base`, `locale`, `contact`, `mail` and `web` (the React client, shipped
  prebuilt in the wheel).
- **HTTP server:** Granian and Starlette, sessions, RPC, a REST API with OpenAPI, API keys,
  file downloads and uploads, several databases on one server.
- **Views** defined in Python (`ui.*`), rendered by the web client.
- **Platform services:** background jobs, cron, PDF reports with Typst (`@report` methods),
  email, translations, the notification bus, import and export (CSV, XLSX).
- **Command line:** `modora db`, `module`, `shell`, `run`, `jobs`, `test`, `i18n`, `web` and
  `config`.
- **Databases:** PostgreSQL in production, SQLite for development and tests.

[Unreleased]: https://github.com/BytesRaw/modora/compare/v0.4.1...main
[0.4.1]: https://github.com/BytesRaw/modora/releases/tag/v0.4.1
[0.4.0]: https://github.com/BytesRaw/modora/releases/tag/v0.4.0
[0.3.0]: https://github.com/BytesRaw/modora/releases/tag/v0.3.0
[0.2.0]: https://github.com/BytesRaw/modora/releases/tag/v0.2.0
[0.1.0]: https://github.com/BytesRaw/modora/releases/tag/v0.1.0
