# Purchasing: requests, orders and receipts

Purchasing is a built-in app (`purchasing`). You ask several suppliers, see their answers side by side, order
from the best, and see what is still to come. It needs no stock and no accounting.

```bash
modora module install purchasing -d postgresql://…/mycompany
```

## Who does what

| Group | Sees |
|---|---|
| Purchasing / Own orders | the requests and orders where they are the buyer |
| Purchasing / Team orders | those of their team too |
| Purchasing / All orders | all of the companies they may use |
| Purchasing / Manager | all, and may delete them |

Set them in **Settings > Users**. **Settings > Purchasing** holds how long suppliers have to answer and the
terms printed on orders.

## Ask, compare, order

1. **New** in *Requests*: say what you need and choose the suppliers.
2. **Ask the suppliers** sends each their own request, in their language, with a private link. Nobody sees the
   others. **Compare without asking** sends nothing: compare the prices you know, or type what you hear on
   the phone.
3. The answers appear side by side. Press the one you want in each row, or let *Cheapest*, *One supplier* or
   *Fastest* choose.
4. **Order what is chosen** makes one order for each supplier. The answers you did not choose are closed.

```{image} ../_static/screens/purchase-compare-light.png
:alt: A request with the answers of three suppliers side by side; the cheapest and the fastest of each row are marked.
```

Amounts are compared without taxes and in the currency of your company. A supplier who has not answered yet
shows *Their last price*, when there is one.

You can order without a request as well: **New** in *Orders*, then **Order**.

### Prices and days are remembered

An order keeps the price and the days of each supplier on the product (*Suppliers*). The next request or order
starts with them. Without a price of the supplier, a line starts with the cost of the product.

## What the supplier sees

The private link opens one request or order and nothing else, without an account and on a phone. The supplier can

- give prices and days, say that they do not have something, and leave a remark,
- change the answer until you order,
- confirm the order with the day it comes and their own number,
- ask a question, which arrives in the discussion of the order.

**Supplier's page** makes a new link, to send any other way.

## What came, and what is missing

**Receive** on an order asks what came. Type less than was ordered, and the rest stays *still to come*. Every
receipt is kept with its day, its delivery note and who received it. *All is here* takes the rest at once, also
for many orders in the list.

*Still to come* lists what is missing, by the day it is expected. That is the day the supplier confirmed, or the
day of the order plus the days of the line. What is late is marked, and **Ask about it** writes to the supplier.

*All is billed* notes that the bill is here, until an app for bills does it.

## Overview and reports

*Overview* shows what was spent this month, what is late, open requests, and spending by month, supplier,
category and product. *Spending* is a table you can turn, filter and export, with the days suppliers were late.
Amounts are without taxes, in the currency of the company, at the rate of the day of the order. The overview
opens in under a second with a million lines ([benchmarks](../benchmarks.md)).

## Approvals

Large orders can wait for somebody's approval first: see [Approvals](approvals.md). A supplier never sees
that an order waits.

## Building on it

**What happens when something came** is `_receive(quantities, day, reference)`, for all the orders at once. An app
for stock extends it:

```python
from modora import api, models


class PurchasingOrder(models.Model):
    _inherit = "purchasing.order"

    @api.private
    def _receive(self, quantities, day=None, reference=""):
        receipts = super()._receive(quantities, day, reference)
        self._message_log_many(dict.fromkeys(self.ids, "<p>Put it on the shelf.</p>"))
        return receipts
```
