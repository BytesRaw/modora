# CRM: from first contact to close

The CRM is a built-in app (`crm`). A **deal** is one record from the first question of a customer
until it is won or lost: who it is with, what it is worth, what comes next and who works on it.
It uses the contacts, activities, cadences, teams, calendar and automation that the other apps
use too.

```bash
modora module install crm -d postgresql://…/mycompany
```

## Who sees which deals

Give people one of four groups in **Settings > Users**. Each includes the one before it:

| Group | Sees |
|---|---|
| Own deals | the deals they own |
| Team deals | also the deals of the teams they belong to or lead |
| All deals | all deals of their companies |
| Manager | also the configuration, and may delete |

Reports, history and scores follow the same rule: nobody finds a deal in a sum that they could not
open.

## Working on deals

```{image} ../_static/screens/deals-light.png
:alt: The board of deals: a column for each stage with its value and its weighted value.
```

- **Pipelines** have their own board, stages, currency and team. The board shows the open deals and
  those closed in the last 30 days; take the filter *Current* away to see all. Drag a deal to
  another stage, or use the status bar of its form. A stage may ask for fields or a condition
  first, and says what a deal lacks. After more than the days a stage allows, a deal is marked as
  *stale*.
- **Value.** A deal has a one-off and a recurring value in its own currency. Its *value* is what it
  is worth in the first year in your company's currency, and the *weighted value* is that times
  the probability.
- **Won** and **Lost** ask for a reason. Both can be reopened.
- **Log a contact** notes a call or meeting and plans what comes next in one step.
- **Email** the customer from the discussion: tick *Email …* below the text. Their answer comes
  back to the deal.
- **Meetings** made from a deal invite its contact, and the deal shows what they answered.
- **Score.** 0 to 100, from your score rules and from what closed deals taught; the form says why.

## Where deals come from

However somebody writes, they are found by email address, then by phone number. A person who has an
open deal goes on in it; anybody else gets a new one. *Reports > Entries* lists what came in and
what became of it.

**A form on your website.** Under *Configuration > Web forms*, choose the questions and paste the
line under *For your website* where the form should be:

```html
<script async src="https://erp.example.com/crm/form/6b1f….js"></script>
```

The campaign and source of the visitor's link (`utm_campaign`, `utm_source`, …) are kept on the
deal.

**Another program** posts to `/crm/intake` with an API key that may write `crm.deal`:

```bash
curl -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"email": "ada@example.com", "name": "Ada Byron", "message": "Two desks, please",
       "pipeline": "Sales", "amount": 900, "utm_source": "fair"}' \
  https://erp.example.com/crm/intake
```

It answers `[{"result": "new", "deal_id": 41, "contact_id": 87}]`. Send up to 100 at once as
`{"entries": [...]}`.

**Email.** An email route to deals (*Settings > Technical > Email > Routes*) turns messages to an address into
deals.

## Sharing deals out

*Configuration > Assignment rules* say which deals a team takes, and whether its members get them
by turns or by how many they have open. A member's capacity and working hours are those of the
team. The rules run when a deal comes in and every 15 minutes. When the team has a response time,
such a deal has a deadline within its working hours; the first call, message or meeting meets it,
and the owner is told when it passes.

A stage can start a **cadence**: activities and emails that follow each other until the deal
moves on.

## Forecast and reports

- **Forecast** shows per month what is closed, what is committed, the best case and the weighted
  value, beside the targets and last week's figures. *Configuration > Targets* sets them per person
  or team, for a month, quarter or year.
- **Funnel**: how many deals got to each stage and went on.
- **Time in stages**, and **Win rate** by source, campaign, owner, label or reason.
- The **Overview** is the home of the app.

## Building on it

A module extends the CRM like any other model. The built-in `crm_sales` is a complete example: it
makes quotations from deals.

**What a deal is worth** is the sum of `_amounts()`. Change it, and name what it depends on. Here the rental
orders of the [catalogue guide](catalogue.md) have a `deal_id`:

```python
class DealRentals(models.Model):
    _inherit = "crm.deal"

    rental_ids = fields.One2many("rental.order", "deal_id")

    @api.depends("amount", "recurring_amount", "recurring_period", "currency_id",
                 "company_id.currency_id", "rental_ids.total")
    def _compute_value(self):
        super()._compute_value()

    @api.private
    def _amounts(self):
        once, *others = super()._amounts()
        rentals = [(order.total, order.currency_id) for order in self.sudo().rental_ids]
        return [*(rentals or [once]), *others]
```

**Move a deal** by writing its `stage_id`; everything that follows (history, probability, cadence,
closing date) happens for the whole batch. Moving it to the won or lost stage of its pipeline closes
it; `action_won()` and `action_lost()` open the dialog that asks why. The conditions of a stage hold
for code too.

**Take in what came from outside** with `env["crm.deal"]._capture(entries, via)`. It checks no
access, so check who may call it. Each entry is a dict with an `email` or `phone`, and optionally
`name`, `organization`, `subject`, `message`, `pipeline_id` and `values` for a new deal:

```python
entries = env["crm.deal"]._capture(
    [{"email": "ada@example.com", "message": "Two desks, please"}], "api"
)
deal = entries.deal_id
```

**Say whom a record of yours is about** with `_message_contacts`. The composer then offers to email
them and meetings about the record invite them:

```python
class Ticket(models.Model):
    _name = "helpdesk.ticket"
    _inherit = "mail.thread"

    contact_id = fields.Many2one("contact.contact")

    @api.private
    def _message_contacts(self):
        return {ticket.id: ticket.contact_id.ids for ticket in self}
```

**Ora** can prepare a call with a deal and note an inquiry; see [Ora](ai.md) for tools of your own.
