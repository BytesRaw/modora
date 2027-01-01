# SPDX-License-Identifier: Apache-2.0
"""How the documents of the other companies look: a layout, a colour and a footer of their own."""

from modora.data import record

RECORDS = [
    record("base.company_harbour", "org.company",  # type: ignore[arg-type]
           document_layout="band", document_color="#0F5C6E",
           document_footer="Harbour Trading, HT-20417, office@harbour.example",
           sales_terms="Prices in euros, from our warehouse. Payment within 14 days."),
    record("base.company_harbour_jeddah", "org.company",  # type: ignore[arg-type]
           document_layout="band", document_color="#0F5C6E"),
]  # fmt: skip
