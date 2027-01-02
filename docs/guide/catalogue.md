# The catalogue: products, prices and taxes

The Catalogue is a built-in app (`catalog`). It holds what you sell and buy, what it costs and how
it is taxed. It needs no accounting, and the apps for sales, purchasing and invoices use it.

```bash
modora module install catalog -d postgresql://…/mycompany
```

## Who does what

Everybody finds products and checks prices. Two groups in **Settings > Users** may do more:

| Group | May |
|---|---|
| Catalogue / Products | make and change products, and see what they cost |
| Catalogue / Prices and taxes | also change price lists, taxes, units and attributes |

Costs, suppliers and price rules with a margin (which would tell the cost) are hidden from everybody
else.

**Settings > Catalogue** switches on what not every company needs: *Variants*, *Packages* and *Price
lists*. It also holds the taxes that new products get and the default price list.

## Products

A product is a **good**, a **service** or a **bundle** of other products. Its *reference* is your own
number for it, and its *barcode* is the one a scanner reads; no two products or packages have the
same barcode.

- **Units.** Pieces, hours, kilograms, metres and more are there. A unit is a number of its base unit
  (a dozen is 12 pieces), and a line may use any unit with the same base: the price is converted.
- **Packages.** A box of five with a barcode of its own counts as five when it is scanned.
- **Suppliers.** Who supplies a product, their reference and name for it, their price from a quantity
  and the days they need.
- **Bundles** show what their parts cost one by one.

Find a product by any words of its name, its reference or its barcode, also the barcode of a package
or the reference of a supplier. What has exactly the code you typed comes first.

### Variants

A shirt in three colours and four sizes is one product with two **attributes**. On *Variants*, choose
which values it comes in and, where some cost more, an extra price.

```{image} ../_static/screens/product-form-light.png
:alt: A T-shirt with the attributes colour and size.
```

The twelve combinations are not made in advance. A variant is made **when it is first used**, for
example on the line of an order. *Choose a variant* on the product makes one earlier, to give it a
barcode or a picture. The name, category, unit, taxes and price come from the product and follow it. The
reference, barcode, cost and picture belong to the variant.

### Import and export

Products are one file. For variants, use the columns *Variant of* and *Options*:

| Variant of | Options | Reference | Barcode |
|---|---|---|---|
| T-shirt | Colour: Red, Size: L | TS-RL | 4006381333931 |
| T-shirt | Colour: Blue, Size: M | TS-BM | 4006381333948 |

Attributes and values that do not exist yet are made. *Variant of* takes a name, a reference or
`[REFERENCE] Name`, so that an export can be imported again.

## Taxes

A tax is a **percentage**, a **fixed amount** for each unit, or a **group** of other taxes. It is
added to the price or *in the price* already. *Taxed by later taxes* is for a tax that others
are paid on, such as an excise under a VAT.

A tax is computed on the sum of its lines, rounded once and shared out over them, so the lines
of a document always add up to its total, in any order.

**Tax rules** replace the taxes of a product: by customer, country, business or consumer, category or
product. The first rule that fits decides. An example is *Export: no tax* for customers abroad. Its
*text on documents* is printed. When a price contains a tax that the customer does not pay, they pay
the price without it.

## Price lists

A price list gives prices to the customers who have it; a person without one gets that of their company,
then the default one. Each of its rules is about a product, a category or everything, from a
quantity and for a period, and gives

- a **price**,
- a **discount** on the price of the product, shown on the line, or
- the **cost and a margin**, rounded if you like (to 0.5, for example).

One rule gives the price of a line: the one nearest to the product, then the one for the largest
quantity. Rules never add up. A price list may have a currency of its own; other prices are
converted at the rate of the day.

**Price check** in the menu shows what a customer pays for some products, and *why*: which rule gave the
price and which tax rule applied. A price you type yourself stays until *Update prices*.

```{image} ../_static/screens/price-check-light.png
:alt: Price check: two products for a customer, with the price, the discount, the taxes and the rule behind them.
```

Ora, the assistant, answers the same: "What does Bluefin pay for ten boxes of paper?"

## For developers

A document with prices inherits two mixins and gets customer, price list, prices, taxes and totals:

```python
from modora.orm import fields, models


class RentalOrder(models.Model):
    _name = "rental.order"
    _inherit = "catalog.document.mixin"
    _description = "Rental order"

    line_ids = fields.One2many("rental.order.line", "order_id")


class RentalOrderLine(models.Model):
    _name = "rental.order.line"
    _inherit = "catalog.line.mixin"
    _description = "Line of a rental order"
    _document_field = "order_id"

    order_id = fields.Many2one("rental.order", required=True, ondelete="cascade", index=True)
```

Everything that rounds, splits or taxes amounts uses the same helpers, so that Python, SQL and the
web client agree to the last digit:

| In | Use |
|---|---|
| Python | `modora.tools.amounts`: `multiply`, `add`, `split`, `convert`, `compute_taxes` |
| SQL | `modora.db.amounts`: `units`, `split_select`, `taxes_select` |
| The web client | `@modora/core`: `multiplyAmounts`, `addAmounts`, `splitAmount`, `computeTaxes` |

```python
from modora.tools import amounts

amounts.split(100, [1, 1, 1])     # [33.34, 33.33, 33.33]
amounts.multiply(3, 1.005)        # 3.02
amounts.convert(123.45, 1.2, 1)   # 102.88
```

`convert` takes the rate of the amount's own currency, then that of the other.
