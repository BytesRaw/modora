# Sales: quotations and orders

Sales is a built-in app (`sales`). You write a quotation, the customer reads and signs it online, and it
becomes an order. It works on its own: the CRM, stock and accounting are not needed.

```bash
modora module install sales -d postgresql://…/mycompany
```

## Who does what

| Group | Sees |
|---|---|
| Sales / Own orders | the quotations and orders where they are the salesperson |
| Sales / Team orders | those of their team too |
| Sales / All orders | all of the companies they may use |
| Sales / Manager | all, and also templates, targets, costs and margins |

Set them in **Settings > Users**. **Settings > Sales** holds how long quotations are valid, the terms
printed on them and the text of the email.

## From quotation to order

1. **New** in *Quotations*: choose the customer and add products. Prices, discounts and taxes come from the
   [catalogue](catalogue.md); a price you type stays yours.
2. **Send** emails it with the printed document and a private link.
3. **Confirm** makes it an order. A customer who signs online does this step for you.

```{image} ../_static/screens/quotation-form-light.png
:alt: A quotation that was sent: customer, lines under two headings, an optional item, taxes, margin and total.
```

*Section* and *Note* add headings and texts among the lines. A section shows the total of what follows it.
A line marked **Optional** is offered beside the rest: it counts once the customer takes it.

A quotation that you send often is worth a **template**: *Save as template* keeps its lines, texts and days
of validity. Choose the template in a new quotation, and its lines come in.

### Changing what was sent

What a customer has in hand does not change under them: a quotation that was sent is locked. **Change** makes
a new version of it. The old one stays under *Versions*, with its printed document, and can be put back. Until
you send the new version, the customer's page says that one is on its way.

A signed order cannot be deleted. Cancel it instead.

### Approvals

A large amount or discount can wait for somebody's approval before it goes to the customer: see
[Approvals](approvals.md). The customer never sees that a quotation waits.

### Delivered and invoiced

Until an app for stock or invoices does it, tell the order yourself: type the quantities under *Delivered and
invoiced*, or use *All is delivered* and *All is invoiced*. *To deliver* and *To invoice* find what is left.

## What the customer sees

The private link opens one quotation and nothing else. No account is needed, and it works on a phone and
without scripts. The customer can

- read it and open it as a PDF,
- tick optional items, which updates the total,
- ask a question, which arrives in the discussion of the quotation,
- sign with their name and, if they like, a drawn signature, or decline and say why.

```{image} ../_static/screens/phone-quotation-online-light.png
:alt: The page of the customer on a phone: the quotation with its lines and amounts.
:width: 320px
```

A link works until the quotation expires, or until the day you choose. **Private links** on the quotation
lists them, with when each was opened, and **Withdraw** ends one at once. An address is shown once: only a
fingerprint of it is stored. *Customer's page* makes a new link, to send any other way.

When the customer signs, the order is confirmed and the document is stored with the signature, the time, the
address it came from and a checksum. Nobody can change or delete it. This is a simple electronic signature:
it shows who had the link, and does not prove who they are.

## The printed layout

**Settings > Companies** has a layout for each company, under *Documents*: classic, a band in your colour, or
plain for paper that has a letterhead. The colour and the footer (bank, registration, tax number) are there
too. Documents are printed in the language of the customer.

## Overview, reports and targets

*Overview* shows what was sold this month and its margin, open quotations, those that wait for an answer, and
sales by month, product, customer and salesperson. *Products sold* and *Sales and targets* are tables you
can turn, filter and export. A manager sets the **targets** of people and teams, by month, quarter or year.

```{image} ../_static/screens/sales-overview-light.png
:alt: The sales overview: sold this month, margin, sales by month beside the targets, products and customers.
```

Amounts are without taxes, in the currency of the company, at the rate of the day of the order. The dashboard
opens in under a second with a million order lines ([benchmarks](../benchmarks.md)).

## With the CRM

Install `crm_sales`, or switch on *CRM and Sales* in **Settings > Connections**. Then

- a deal has *New quotation* and shows its orders,
- a deal is worth its confirmed orders, or its latest quotation until there is one (*Worth its orders* on the
  deal turns this off),
- confirming an order wins the deal, unless its pipeline says otherwise.

Switched off, what it made stays, and is there again when you switch it on.

## Building on it

**What happens when an order is confirmed**, by a colleague or a signature, is `_confirmed(who)`, for all the
orders at once:

```python
from modora import api, models


class SalesOrder(models.Model):
    _inherit = "sales.order"

    @api.private
    def _confirmed(self, who):
        super()._confirmed(who)
        self._message_log_many(dict.fromkeys(self.ids, "<p>Call to plan the delivery.</p>"))
```

**A private link for your own model** needs `mail.link.mixin` and three hooks: `_link_page` (the page),
`_link_document` (the file) and `_link_action` (what a button of the page does). `record._link_issue(contact,
expires)` makes a link and returns it with its address. The hooks run with all rights, for that one record, so
show only what the customer may see.
