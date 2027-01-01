# Approvals

Approvals is a built-in app (`approvals`) that comes with [Sales](sales.md) and [Purchasing](purchasing.md). A rule
says what needs an approval and from whom. Without rules nobody is asked and nobody sees the app.

## Rules

**Settings > Approval rules**, for the group *Approvals / Manager*:

- **For**: a purchase order or a quotation.
- **From amount**, without taxes, in the currency of the company.
- **From discount**: any line with this discount, also when it is a lower price typed by hand.
- **Only for** product categories and teams. With categories, only the lines of these count.
- **Who approves**: people you name, or the leader of the team. Any one of them decides.

When several rules fit, one after the other is asked, in their order.

## Asking and deciding

You do not ask yourself: press **Order**, or **Send** or **Confirm** in Sales, as always. When a rule fits, the document
waits, and whoever decides gets a notification with **Approve** and **Refuse**, in the bell and on the phone; an email links to it. Once
approved, the document goes on by itself. A refusal needs a reason, which you see on the document.

```{image} ../_static/screens/approval-light.png
:alt: A purchase order that waits for an approval: its content, who decides, and the buttons Approve and Refuse.
```

- **Nobody approves their own request**, neither as an approver, nor as a substitute, nor as an administrator.
- **What waits is locked.** *Take the request back* to change it.
- **A change is asked for again.** The approval is for the content that was shown: another price, quantity or supplier
  needs a new one. A document that no rule fits any more goes out without.
- Whoever decides sees the content in the request, also when they may not open the document.

## Substitutes

While you are away, somebody else can decide for you: **Approvals > Substitutes**, with the first and the last day. The
request then goes to both of you. The log says who decided for whom.

## Documents of your own

The rental orders of the [catalogue guide](catalogue.md) ask for approvals too, once they inherit `approval.mixin`,
name the actions that wait, and ask at their start which records may go on:

```python
from modora.orm import fields, models


class RentalOrder(models.Model):
    _name = "rental.order"
    _inherit = ["rental.order", "approval.mixin"]
    _approval_actions = frozenset({"action_confirm"})

    confirmed = fields.Boolean(readonly=True)

    def action_confirm(self):
        ready = self._approved("action_confirm")  # the others are asked for now
        ready.confirmed = True
        return True
```

They appear among the documents of a rule by themselves. Call `_check_not_waiting()` where your document refuses changes.
What an approval is for is `_approval_content()`: when it changes, the approval is asked for again. A document with a
`user_id` is not approved by that user, and one with a `team_id` can go to the leader of the team.
