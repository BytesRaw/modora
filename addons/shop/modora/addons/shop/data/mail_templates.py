# SPDX-License-Identifier: Apache-2.0
"""The confirmation email (minijinja), with the printed order attached."""

from modora.data import record

BODY = """\
<p>Hello {{ object.customer_id.name }},</p>
<p>Your order <strong>{{ object.name }}</strong> of {{ format_date(object.date) }} is confirmed.
The total is <strong>{{ format_amount(object.amount_total, object.currency_id) }}</strong>.</p>
<ul>
{% for line in object.line_ids %}  <li>{{ format_number(line.quantity) }} x {{ line.product }}</li>
{% endfor %}</ul>
<p>You will find the order attached. Thank you!</p>
<p>{{ object.company_id.name }}</p>
"""

RECORDS = [
    record("mail_order_confirmation", "mail.template", name="Shop: order confirmation",
           model="shop.order", subject="Order {{ object.name }} confirmed",
           body_html=BODY, recipient_field="customer_id", report="shop.report_order"),
]  # fmt: skip
