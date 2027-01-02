# Modora Implementation Plan

> What comes next, in order, and in short what was built. The design is in [`ARCHITECTURE.md`](ARCHITECTURE.md), and what changed for users in [`CHANGELOG.md`](CHANGELOG.md).
>
> **Legend:** `- [ ]` todo · `- [~]` in progress · `- [x]` done · `- [-]` dropped (say why). Commits and comments refer to a task by its ID (`P25.2`). Work on the first unchecked task in order.

## Now

0.4.0 is published (2027-01-01). Its first fixes, 0.4.1, are ready on the branch `release/0.4`. **P31**, the ledger of 0.5.0, is being built; its design is ARCHITECTURE §5.14.

| Release | Theme | Phases | Status |
|---|---|---|---|
| **0.4.0** | Sell and buy | P25 Platform · P26 Fields without code · P27 Catalogue · P28 Sales · P29 Purchasing · P30 Release | published 2027-01-01 |
| **0.5.0** | Money | P31 Ledger · P32 Invoices and payments · P33 Reports and closing · P34 Countries and connections · P35 Release | P31 in progress |
| **0.6.0** | Goods and the counter | P36 Inventory · P37 Connections of stock · P38 Point of sale · P39 Release | |
| **0.7.0** | Online | P40 Portal · P41 Website · P42 Online shop · P43 Release | |

The order follows what depends on what: sales and purchasing need products and taxes, the point of sale needs invoices and payments, and the online shop needs all of them. When a release grows too large, its last phase moves to the next one; the release does not wait.

## Rules for every task

- **Done** means that its *Done when* line holds, on SQLite and PostgreSQL, with `assert_query_count` for batch operations, a Playwright test for new screens (also at a phone's width), user documentation in `docs/` and a `CHANGELOG.md` entry.
- **A phase starts with its design**: a section in ARCHITECTURE with its models, names, access groups and what it leaves out, committed before the code.
- **Every app ships complete**: groups and access rules, demo data, a dashboard, import and export, tools for Ora, and its place in Settings.
- **Clean-room (ARCHITECTURE §1.1):** everything is written from scratch. Trying other products as their users do is fine, to learn what people expect. Their source, data files, schemas and names are never read or copied.

## How the business apps fit together

**Small apps that work alone, joined by small modules.** An app needs only what the second column names. What two apps do together is a module of its own, which holds nothing else.

| App | Works with only | Joined by |
|---|---|---|
| `catalog` products, units, prices, taxes | `contact` | |
| `sales` | `catalog` | `crm_sales`, `sales_accounting`, `sales_inventory` |
| `purchasing` | `catalog` | `purchasing_accounting`, `purchasing_inventory` |
| `accounting` | `contact`, `catalog` (for its taxes) | |
| `inventory` | `catalog` | `inventory_accounting` |
| `pos` | `catalog`, `accounting` | `pos_inventory` |
| `portal`, `website` | `contact` | `sales_portal`, `accounting_portal`, `webshop` |

- **Switched on in Settings.** *Settings → Connections* shows the joins possible between the installed apps, each with a sentence on what it changes. Nothing is joined without being asked. Switching one off stops what it does and keeps what it made.
- **Simple first.** One way to do a common thing, defaults that suit a small company, and options hidden until they are switched on. Target: a new database makes its first order, invoice or sale at the counter within ten minutes, without reading a guide.

## Release 0.4.0: sell and buy

### P25: Platform
- [x] **P25.1 Example addons out of the way.** `shop`, `shop_discount` and `widget_example` are fixtures in `tests/addons/`; the guides and benchmarks move to the real apps as these arrive (P27 to P29). `crm_shop` goes with P28.4. *Done when:* `addons/` holds no example app, and the tests and the check of upgrades from 0.2 and 0.3 still pass.
- [x] **P25.2 One server, many host names.** Today a database is found by host only when it is named like it (`dbfilter = ^%d$`). New: a table of host names and databases (`modora host add|remove|list`), several names per database with a main one for links in emails, in effect without a restart. *Done when:* an unknown host gets a 404 that names no database; neither header, `?db=` nor cookie leads out of a host's database; and the proxy can ask whether a host is known before it gets a certificate.
- [x] **P25.3 Jobs for every database.** `modora jobs` and `job_workers` served one database, so the others sent no email and ran no scheduled actions. They serve all that the server serves, in fair turns, and databases nobody uses give their memory and connections back. Measured with 50: a wait of at most 1.9 s behind a full queue, 380 MB at most, 0.9 MB for each idle one. *Done when:* 50 databases on one server all run their jobs, a full queue in one does not delay another by more than a few seconds, and the memory of idle ones is measured.
- [x] **P25.4 `modora service`.** `install`, `uninstall`, `start`, `stop`, `status`, `logs` for the web server and the jobs: systemd on Linux, launchd on macOS, a service on Windows. `--print` shows the files without installing them. Runs as a user without special rights and starts again after a failure or a reboot. *Done when:* CI installs, restarts and removes it on all three systems, and the guide needs no unit written by hand.
- [x] **P25.5 Backups.** Scheduled per database, to a folder or a bucket, with how many to keep, files included, and a warning to administrators when one fails. *Done when:* `modora backup verify` restores the last one into a scratch database and compares it.
- [x] **P25.6 Languages and right-to-left.** The client mirrors for right-to-left languages, reports too; translations ship with the package, starting with Arabic. Done before the new apps, since each new screen would add to the work. *Done when:* the pictures of the main screens exist in Arabic, and CI reports texts that are not translated.

### P26: Fields without code
Custom fields had six types, only on contacts and deals, and computed nothing. Design: ARCHITECTURE §6.7.
- [x] **P26.1 Every type.** Whole number, decimal, amount in a currency, long and rich text, date and time, email, phone, web address, file, picture, several links (Many2many), the records that link here (One2many), and a field of a linked record. *Done when:* each type is made in the browser and works in forms, lists, filters, groups, import, export, REST and the studio.
- [x] **P26.2 Computed fields.** A formula over the record, its links and its lines (`sum(line_ids.quantity) * 2`, conditions, dates, texts), in the expression language of the views (§6.5), written with completion and a preview on a real record. What it depends on is read from the formula. Stored (filters, groups, totals) or live. It never runs Python; code stays with `allow_scripts`. *Done when:* a formula over lines changes while the form is edited, is the same on the server, recomputes 100,000 records in batches by a job, and a circle of formulas is refused with its path.
- [x] **P26.3 Every model, every rule.** Custom fields on all models of the business apps, their lines included; required, unique, read-only, default, visible to groups. *Done when:* a computed amount on the lines of a record adds up in their list, and all of it survives an upgrade and an export as an addon.

### P27: Catalogue
- [x] **P27.1 Exact amounts.** One set of helpers for rounding, tax and splitting an amount, used by every app. *Done when:* for 100,000 random documents in currencies with 0, 2 and 3 decimals, the parts add up to the total to the last digit in Python, in SQL and in the client.
- [x] **P27.2 Products.** Goods, services and bundles; variants by attributes (made when first used); categories, pictures, barcodes, codes of suppliers, units with conversions and packages. *Done when:* 100,000 products with variants are imported, and found by name, code or barcode in under 100 ms.
- [x] **P27.3 Taxes.** Percent, fixed, included in the price or not, groups, and rules that pick them by customer, country and product. They need no accounting. *Done when:* the same lines give the same tax in Python, in SQL and in the client, whatever their order.
- [x] **P27.4 Prices.** Price lists by customer, quantity, period and currency; discounts; the price of a line says which rule gave it. *Done when:* 1,000 lines are priced with a constant number of queries.

### P28: Sales
- [x] **P28.1 Quotations and orders.** Lines with sections, notes and optional items, templates, expiry, versions, cancelling, copying. Works alone: what was delivered and invoiced is ticked by hand until the joining modules do it. *Done when:* a quotation becomes a confirmed order in three clicks.
- [x] **P28.2 To the customer.** A printed layout per company, email, and a private link where the customer reads, asks, signs or declines without an account. *Done when:* a link expires, can be withdrawn, shows nothing else, and the signed document is kept unchanged.
- [x] **P28.3 Overview.** Orders by product, customer, person and time; margins; targets of teams. *Done when:* the dashboard opens within 1 s with a million order lines.
- [x] **P28.4 From the CRM.** `crm_sales`: quotations made from a deal give its value and win it. It replaces `crm_shop`, which is removed. *Done when:* the tests of `crm_shop` pass on it.
- [x] **P28.5 Connections in Settings.** The page and the way modules declare a join (see above). *Done when:* `crm_sales` is switched on, off and on again without losing data.

### P29: Purchasing
- [x] **P29.1 Requests and orders.** Ask several suppliers, compare their answers, order; prices and delivery times per supplier are remembered. *Done when:* three answers side by side become one order or two.
- [x] **P29.2 Approval.** By amount, category and team, with substitutes; from the inbox and the phone. Made as a general service, so that sales discounts and payments use it too. *Done when:* nobody approves their own request, and a changed order is asked for again.
- [x] **P29.3 Received and expected.** Receiving by hand without inventory, late deliveries, and spending by supplier. *Done when:* a partly received order shows what is missing.

### P30: Release 0.4.0
- [x] **P30.1** Upgrade from 0.3 checked record by record in CI, guides with new pictures, a security review of what is new (host names, links for customers, formulas), then PyPI and the container image. The same steps end every release.

## Release 0.5.0: money

### P31: Ledger
- [x] **P31.1 Accounts, journals, entries.** The database itself refuses an entry that does not balance. Posted entries cannot be changed or deleted, only reversed; numbers have no gaps; a chain of hashes shows any change made around the application. *Done when:* attempts through RPC, REST, import, scripts and merging all fail to change a posted entry.
- [x] **P31.2 Currencies and dimensions.** Rates by day, differences when paid and at the end of a period; projects, departments or cost centres on any line, with shares. *Done when:* an invoice in one currency paid in another leaves nothing open.
- [ ] **P31.3 Starting.** A guided start: country, year, chart of accounts, taxes, banks, opening balances and open invoices from a file. *Done when:* a company moves over from CSV files and its trial balance agrees with the old one.

### P32: Invoices and payments
- [ ] **P32.1 Invoices and credit notes.** Payment terms, discounts for early payment, deposits, recurring invoices, the private link of P28.2. *Done when:* 1,000 invoices are posted with a constant number of statements and printed by a job.
- [ ] **P32.2 Bills and expenses.** By hand, by email or from a photo or PDF, which Ora reads and a person confirms; doubles are noticed. *Done when:* a bill sent by email waits as a draft with supplier, lines and tax filled in.
- [ ] **P32.3 Payments.** In and out, partial, for several invoices, in advance, by cash or bank, and files for payments in bulk. *Done when:* each invoice shows what is open, and why.
- [ ] **P32.4 Bank.** Statements from CSV, OFX and CAMT.053; matches suggested with their reason, rules that learn from choices. *Done when:* a statement of 1,000 lines is imported twice without doubles, and the obvious lines are matched in one step.
- [ ] **P32.5 Late payers.** Reminders in steps, statements of account, credit limits. *Done when:* nobody is reminded of what they paid or dispute.

### P33: Reports and closing
- [ ] **P33.1 Reports.** Profit and loss, balance sheet, cash flow, trial balance, ledger, aged balances; compared by period, company and dimension, opened down to the entry, as PDF and spreadsheet. *Done when:* they agree with each other, and open within 2 s with 5 million lines.
- [ ] **P33.2 Tax return.** The amounts of a period by box, with their entries; closing it locks it. *Done when:* a late bill goes to the next period.
- [ ] **P33.3 Closing.** Lock dates, a list of what is left to do, year end, assets and costs spread over time. *Done when:* a locked period takes no entry from any app.

### P34: Countries and connections
- [ ] **P34.1 Country packages.** `accounting_<cc>` holds a chart, taxes, boxes of the return, legal texts and electronic invoices; a check says what a package lacks. *Done when:* a package is data and small hooks, and a guide shows how to write one.
- [ ] **P34.2 Electronic invoices.** Formats (UBL, and PDF with the data inside), signing, sending, answers and trying again as a service of `accounting`, and the first country built on it. *Done when:* documents pass that country's official validator, and an authority that does not answer delays no sale.
- [ ] **P34.3 Joined to orders.** `sales_accounting` and `purchasing_accounting`: invoice what was ordered or delivered, deposits, bills compared with order and receipt. *Done when:* an order invoiced in three parts adds up to its total.

### P35: Release 0.5.0
- [ ] **P35.1** As P30.1, and a practising accountant works through a month, from opening to closing.

## Release 0.6.0: goods and the counter

### P36: Inventory
- [ ] **P36.1 Movements.** Everything is a move from one place to another; what is in stock is their sum, never typed in. Warehouses, places, receipts, deliveries, transfers, returns, scrap. *Done when:* the sums agree with the moves after 100,000 random operations by several workers at once.
- [ ] **P36.2 Reserving.** By date and priority, what is available now and expected later. *Done when:* ten people selling the last piece at the same time sell it once, without waiting for each other on other products.
- [ ] **P36.3 Lots and serial numbers.** Expiry dates, first expired first out, and where a lot came from and went. *Done when:* a recall lists every customer of a lot in one step.
- [ ] **P36.4 Scanning.** Receiving, picking and counting on a phone with its camera or a scanner; labels. Counting without closing the warehouse. *Done when:* an order is picked with only the scanner.
- [ ] **P36.5 Ordering again.** Minimum stock, delivery times and past use give suggestions that explain themselves. *Done when:* a suggestion for 10,000 products takes under a minute and becomes orders by supplier.

### P37: Connections of stock
- [ ] **P37.1** `sales_inventory` and `purchasing_inventory`: deliveries and receipts from orders, in parts, returns, delivery straight from the supplier. *Done when:* changing a confirmed order changes what is still to be delivered, and only that.
- [ ] **P37.2** `inventory_accounting`: value by average cost or first in first out, extra costs such as freight, entries by move or by month. *Done when:* the value of the stock agrees with the ledger on any day.

### P38: Point of sale
- [ ] **P38.1 Registers and shifts.** A register has its products, price list, payment methods, printer and people. A shift opens with counted cash and closes with a count, differences and a report. Cashiers change by PIN. *Done when:* two cashiers share a register, and each sale names its person.
- [ ] **P38.2 Selling.** For touch, keyboard and scanner: search, quantities, discounts within a limit, customer, sales put on hold, split payments, change. *Done when:* a scanned article shows within 100 ms with 50,000 products, and a sale of five takes ten seconds.
- [ ] **P38.3 Every sale is an invoice.** The receipt is a simplified invoice with its own number, and becomes a full one when a customer is named. Per register, the ledger gets one entry per sale (default) or one per shift, for busy shops. *Done when:* both ways give the same accounts and taxes.
- [ ] **P38.4 Sell, return, buy.** A switch on the screen. *Return* starts from the receipt. *Buy* takes goods over the counter and pays from the drawer: it makes a supplier's bill, never a negative sale. It is off by default and has a right of its own. *Done when:* cash, stock and tax are right after a shift with all three.
- [ ] **P38.5 Without a connection.** Selling goes on for a shift with numbers from the register's own range, and is sent afterwards. *Done when:* a register offline for eight hours sends 1,000 sales with none lost, doubled or renumbered.
- [ ] **P38.6 Devices.** Receipt printers, drawers, scanners, scales, a customer's display, card terminals behind one interface. *Done when:* one printer and one terminal of a common make work, and a payment with no answer is settled before the next sale.
- [ ] **P38.7 With stock.** `pos_inventory`: sales leave the register's place. *Done when:* the shop sells on when the count says zero, and someone is told.

### P39: Release 0.6.0
- [ ] **P39.1** As P30.1, and a real shop uses a register for a week.

## Release 0.7.0: online

### P40: Portal
- [ ] **P40.1 People from outside.** A kind of user that has no access to anything until a module gives it, sees only what belongs to their contact or company, and never enters the back office. *Done when:* the access matrix runs for them against every model and route, and a new model is closed to them by default.
- [ ] **P40.2 Their documents.** Quotations, orders, invoices, deliveries, meetings and messages in one place, for customers and suppliers; a company manages its own people. *Done when:* a customer finds, signs and pays without help.
- [ ] **P40.3 Paying online.** One interface for providers with a first one built on it: cards on the provider's page, refunds, saved methods. Modora never sees a card number. *Done when:* a repeated, late or false message from the provider changes nothing twice.
- [ ] **P40.4 Guests.** In Discuss rooms and calls by invitation. *Done when:* a guest sees only that room, and only from when they joined.

### P41: Website
- [ ] **P41.1 Fast public pages.** Made on the server, without the back office's client, and cached until something on them changes. Limits on requests per visitor. *Done when:* a page is ready within 1 s on a slow phone, scores 95 or more for speed and accessibility in Lighthouse, and a rush of visitors does not slow the people at work.
- [ ] **P41.2 The builder.** Blocks dragged on the page itself: texts, pictures, columns, galleries, prices, questions, forms, and lists of records. Pages are data, like the studio's changes: drafts, versions, undo, publishing on a date. No HTML or script from an editor reaches a visitor unchecked. *Done when:* someone who never made a site builds and publishes three pages, on a computer and a phone.
- [ ] **P41.3 Look.** Themes with colours, fonts and layouts, menus, header and footer, ready templates; modules add blocks and themes. *Done when:* changing the theme keeps every page intact.
- [ ] **P41.4 Found and measured.** Titles and descriptions, sitemap, redirects when an address changes, languages, news; visits counted without cookies, joined to `attribution`. *Done when:* a form's visitor arrives in the CRM with their campaign.
- [ ] **P41.5 Several sites.** In one database, each with its host names (P25.2), look, languages and company. *Done when:* two sites share products and show different prices.

### P42: Online shop
- [ ] **P42.1 Buying.** Categories, filters, variants, search, basket, account or guest, address, delivery, payment (P40.3); each purchase is an order of `sales`. *Done when:* a purchase on a phone takes under two minutes, and what is in the basket survives signing in.
- [ ] **P42.2 Delivering.** Stock shown and reserved for a time, delivery methods with prices by place and weight, collecting in the shop, returns. *Done when:* a rush on one product sells no more than there is.

### P43: Release 0.7.0
- [ ] **P43.1** As P30.1, and a test of the public side by someone who did not build it.

## Later (not yet ordered)

- **Apps:** projects and timesheets · helpdesk on teams, schedules and cadences · subscriptions · email campaigns on `attribution` · manufacturing · employees and leave · restaurants in the point of sale.
- **Studio:** models of one's own (tables without a module) · gantt, map and hierarchy views.
- **Ora:** semantic search · drafting addons into a branch for a developer to review · using other MCP servers · voice.
- **Scale:** the workload of all 500 people on three servers (ARCHITECTURE §12.1): planned for 0.3, never measured · reading from replicas for reports · larger calls through a media server, and recording them with consent.

## Done

Every task with its *Done when* line and result: `git show 524b3cb:PLAN.md` (0.3), `git show v0.2.0:PLAN.md` (0.2), `git show v0.1.0:PLAN.md` (0.1). The work: `git log --grep 'P5.4'` (a commit may name a range, such as `P14.2-P14.4`).

| Release | Phases |
|---|---|
| **0.1.0** (2026-11-30) | P0 Decisions · P1 Tooling · P2 ORM · P3 Modules · P4 `base` and shell · P5 Server · P6 Views and client · P7 Services · P8 Reference apps · P9 Performance · P10 Release |
| **0.2.0** (2026-12-24) | P11 Platform foundations · P12 Ora · P13 Analysis and productivity · P14 CRM · P15 Release · P16 The glass look · P17 Discuss · P18 Shape it from the app |
| **0.3.0** (2026-12-28) | P19 Lines with views · P20 Scale out · P21 Phones · P22 Studio · P23 Calls · P24 Release |
| **0.4.0** (2027-01-01) | P25 Platform · P26 Fields without code · P27 Catalogue · P28 Sales · P29 Purchasing · P30 Release |
