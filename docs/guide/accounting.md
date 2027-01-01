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
**Settings > Accounting** holds the month the fiscal year begins in.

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
entries by month and the largest costs.

Ora can look up balances and prepare drafts. Posting and reversing stay in your hands.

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

`_post()` takes many entries in a constant number of statements. To do something whenever an entry is posted, extend
`_posted()` of `accounting.entry`: it runs in the same transaction, with the entries just posted. To protect rows of
your own in the same way, see [Guards](orm.md#guards).
