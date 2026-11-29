# SPDX-License-Identifier: Apache-2.0
"""Demo companies, people and tags."""

from modora.data import Command, record, ref

RECORDS = [
    record("tag_customer", "contact.tag", name="Customer", color=1),
    record("tag_supplier", "contact.tag", name="Supplier", color=2),
    record("tag_vip", "contact.tag", name="VIP", color=3),
    record("company_bluefin", "contact.contact", name="Bluefin Logistics", is_company=True,
           email="hello@bluefin.example", phone="+33 1 23 45 67 89", street="12 Quai des Docks",
           zip="13002", city="Marseille", country_id=ref("locale.country_FR"),
           tag_ids=[Command.set([ref("tag_customer"), ref("tag_vip")])]),
    record("company_cedar", "contact.contact", name="Cedar & Stone", is_company=True,
           email="office@cedarstone.example", street="88 Market Street", zip="94105",
           city="San Francisco", country_id=ref("locale.country_US"),
           tag_ids=[Command.set([ref("tag_supplier")])]),
    record("company_dune", "contact.contact", name="Dune Analytics", is_company=True,
           email="contact@dune.example", city="Riyadh", country_id=ref("locale.country_SA"),
           tag_ids=[Command.set([ref("tag_customer")])]),
    record("person_alice", "contact.contact", name="Alice Martin", parent_id=ref("company_bluefin"),
           function="Operations Manager", email="alice@bluefin.example", city="Marseille",
           country_id=ref("locale.country_FR")),
    record("person_omar", "contact.contact", name="Omar Haddad", parent_id=ref("company_dune"),
           function="Data Engineer", email="omar@dune.example", city="Riyadh",
           country_id=ref("locale.country_SA")),
    record("person_mei", "contact.contact", name="Mei Lin", parent_id=ref("company_cedar"),
           function="Buyer", email="mei@cedarstone.example", city="San Francisco",
           country_id=ref("locale.country_US"), tag_ids=[Command.set([ref("tag_vip")])]),
    record("person_jonas", "contact.contact", name="Jonas Weber", email="jonas@example.org",
           phone="+49 30 1234567", city="Berlin", country_id=ref("locale.country_DE")),
]  # fmt: skip
