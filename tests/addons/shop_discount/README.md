# modora-shop-discount

The modularity showcase of Modora (PLAN P8.2): a second module that extends `shop.order`
without touching the `shop` code. It adds a discount field and computed amounts, extends the
total's computation and the confirmation (large discounts need a shop manager) through
`super()`, adds the discount to the printed order's totals, and inherits the list, form and
search views.
