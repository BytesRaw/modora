# SPDX-License-Identifier: Apache-2.0
"""An email template to start from."""

from modora.data import record

RECORDS = [
    record("template_welcome", "mail.template", name="Welcome", model="contact.contact",
           subject="Welcome, {{ object.name }}", email_to="{{ object.email }}",
           body_html="<p>Dear {{ object.name }},</p><p>Thank you for your trust. Answer this "
                     "email whenever you need something.</p><p>{{ user.name }}</p>"),
]  # fmt: skip
