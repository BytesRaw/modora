# Accounting: accounts, journals and entries

Accounting is a built-in app (`accounting`). It keeps the ledger: accounts, journals, and entries whose debit and
credit are equal. What is posted stays as it was posted. Invoices, payments, bank statements and reports build on
it in the next releases.

```bash
modora module install accounting -d postgresql://…/mycompany
```

## Who does what

| Group | May |
|---|---|
| Accounting / Read | see accounts, entries and checks, e.g. an auditor |
| Accounting / Bookkeeper | also write, post and reverse entries |
| Accounting / Manager | also change accounts and journals, and check the entries |

Set them in **Settings > Users**. Everybody sees the books of the companies they may use, and nobody else sees any.
**Settings > Accounting** holds the month the fiscal year begins in, and where exchange differences are booked.

## Begin

1. **Accounts**: a code, a name and a *kind*, which says where the account stands in the reports. Codes sort the
   accounts. You can import the list from a file.
2. **Configuration > Journals**: one for each sort of entry, such as *General* (`GEN`) or *Bank* (`BNK`). The code
   begins the numbers of its entries.

## Write and post an entry

**New** in *Entries*. Say what it is for, then add lines with an account and a debit or a credit. A new line proposes
what is missing to balance. Lines on accounts of customers and suppliers need to know whose they are: choose the
contact on the line, or once for the whole entry.

**Post** makes the entry final and gives it a number like `GEN/2027/00001`. Numbers have no gaps: they are given when
an entry is posted, one after the other for each journal and fiscal year. Drafts have no number and can be changed
or deleted. Select several drafts in the list to post them at once.

```{image} ../_static/screens/entry-form-light.png
:alt: A posted entry with its number, its lines, and the totals of debit and credit.
```

## Correct a posted entry

A posted entry is never changed or deleted. **Reverse** posts the opposite on the day you choose. With *Make a draft to
correct* you also get a copy to change and post. Each entry is reversed once, and both show the other.

You can still write in the discussion of a posted entry, attach files, and rename accounts and journals.

## What is open, and what is settled

What customers owe, and what you owe suppliers, stays *open* until something settles it. **Open items** lists it, and
the overview adds it up by contact. An account says itself whether its lines are followed like this (*Lines are
settled*): on for customers and suppliers, and useful for an account where money is under way.

To settle an invoice, select it and its payment in *Open items* and choose **Actions > Settle**. You see first what
happens: how much of each line is settled and what stays open. The oldest invoice is paid first, so one payment can
settle several invoices, and several payments one.

**Settled** lists what was settled. Open one to see its parts, or **Undo** it: the lines are open again. An entry with
settled lines can be reversed after that. Reversing an entry settles it with its opposite.

## Other currencies

Activate the currencies and enter their rates in **Settings > Currencies**. Lines then have two more columns: the
amount *in that currency* (above zero for a debit, below for a credit) and the currency. Debit and credit follow at
the rate of the day, and you can correct them, for example to what the bank took. A day without a rate is refused,
never guessed.

Rates change between an invoice and its payment. When you settle the two, Modora books the difference to *Exchange
gains* or *Exchange losses* by itself. Choose these accounts once in **Settings > Accounting**. It also works when an
invoice in one currency is paid in another:

| | In dollars | In the books (euros) |
|---|---:|---:|
| Invoice in May, 1 € = 1.25 $ | 1,000.00 | 800.00 |
| Payment in June in euros, 1 € = 1.20 $ | | -833.33 |
| Exchange gain, booked by *Settle* | | 33.33 |
| **Open** | **0.00** | **0.00** |

If the bank used another rate than yours, a little is left over. Choose *Is an exchange difference* in the dialog, and
it is booked as one too.

**Value other currencies** is for the end of a month or year: it values what is open, and your bank accounts in other
currencies, at the rate of that day. It shows the differences first, then books them on that day and takes them back
on the next. Running it twice books nothing twice.

## Projects, departments, cost centres

Create a *dimension* in **Configuration > Dimensions**, such as *Project*, with its values. Entries then have a column
for them. Several values of one dimension share a line equally; open the line to enter other percentages. The parts
always add up to the line, to the last cent.

A dimension can be *needed* on lines of income and costs, so nobody forgets it. **By project** shows the amounts of
each value by account.

Who a cost belongs to may be corrected on a posted line: it changes nothing of what was booked. Each change is
recorded.

## Is everything as it was posted?

Three things keep entries as they are:

- **The app** says why it refuses, whoever asks: in the browser, over the APIs, in an import, a script or a merge.
- **The database** refuses it too: also an entry that does not balance, and statements typed in by hand.
- **The chain.** Each posted entry carries a hash of what was booked and of the entry before it. Somebody with full
  rights to the database could take the guards away, but then the hashes no longer fit.

**Check the entries** on a journal computes the chain again. It also runs every week, and tells the managers what
does not fit: a changed entry, a missing one, one that does not balance. See *Configuration > Checks*.

Write the *last hash* down outside Modora from time to time, for example with the yearly accounts. As long as a check
finds that entry with that hash, nothing before it was changed.

## Ledger and overview

*Ledger* lists the lines of all entries. Filter it by account, contact or period, turn it into a table, or export it.
An account and a contact have a button to their own lines. *Overview* shows drafts, the balances of bank and cash,
what customers owe and suppliers wait for, entries by month and the largest costs.

Ora can look up balances and what is open, and prepare drafts. Posting, reversing and settling stay in your hands.

## Building on it

A module that books something makes a draft and posts it with `_post()`, after it has checked that the user may do
what it stands for. This one books the takings of a day:

```python
from modora import fields, models, ui, view
from modora.orm import Command


class Takings(models.Model):
    _name = "till.takings"
    _description = "Takings of a day"

    date = fields.Date(required=True, default=fields.Date.today)
    amount = fields.Float(required=True)
    till_id = fields.Many2one("accounting.account", required=True)
    income_id = fields.Many2one("accounting.account", required=True)
    journal_id = fields.Many2one("accounting.journal", required=True)
    entry_id = fields.Many2one("accounting.entry", readonly=True, ondelete="restrict")

    def action_book(self):
        """Post an entry for each of these days."""
        self.check_access("write")
        open_ones = self.filtered(lambda day: not day.entry_id)
        entries = self.env["accounting.entry"].sudo().create([
            {
                "date": day.date, "journal_id": day.journal_id.id, "memo": "Takings",
                "line_ids": [
                    Command.create({"account_id": day.till_id.id, "debit": day.amount}),
                    Command.create({"account_id": day.income_id.id, "credit": day.amount}),
                ],
            }
            for day in open_ones
        ])
        entries._post()
        for day, entry in zip(open_ones, entries, strict=True):
            day.entry_id = entry

    @view(id="takings_form", type="form")
    def _view_form(self):
        return ui.form(
            ui.header(ui.button("action_book", string="Book", invisible="entry_id")),
            ui.sheet(ui.group(
                ui.field("date"), ui.field("amount"), ui.field("till_id"),
                ui.field("income_id"), ui.field("journal_id"), ui.field("entry_id"),
            )),
        )
```

When the module knows what a payment is for, `entries._settle_with(payments)` lets their open lines settle each
other, account by account and contact by contact.

`_post()` takes many entries in a constant number of statements. To do something whenever an entry is posted, extend
`_posted()` of `accounting.entry`: it runs in the same transaction, with the entries just posted. To protect rows of
your own in the same way, see [Guards](orm.md#guards).
