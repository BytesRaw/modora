# modora-crm-shop

Quotations from deals (PLAN P14.11): a deal of the CRM makes orders of the shop, shows them and
is worth what they come to, and confirming one wins the deal, unless its pipeline says otherwise.

It is also the reference for extending the CRM from another module: it adds fields to
`crm.deal`, `crm.pipeline` and `shop.order`, changes what a deal is worth through the `_amounts`
hook, reacts to `action_confirm` through `super()`, and inherits the forms of all three. Neither
the CRM nor the shop knows about it.
