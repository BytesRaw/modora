# SPDX-License-Identifier: Apache-2.0
"""P11.14: phone numbers, address and tax id checks, addresses, hierarchy, industries and bank
accounts of contacts."""

from __future__ import annotations

import pytest

from modora.addons.contact.models.checks import (
    format_iban,
    iban_problem,
    normalize_phone,
    tax_id_problem,
)
from modora.exceptions import ValidationError
from modora.orm import Environment
from modora.tests import assert_query_count


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def test_check_functions():
    assert normalize_phone("020 7946 0000", "GB") == "+442079460000"
    assert normalize_phone("0033 1 23 45 67 89") == "+33123456789"
    assert normalize_phone("+1 (202) 555-0143", "FR") == "+12025550143"
    assert normalize_phone("ext. 12", "FR") == "ext. 12"  # not a number: kept as typed
    assert normalize_phone("  ") is None
    assert iban_problem("FR76 3000 6000 0112 3456 7890 189") is None
    assert iban_problem("GB82 WEST 1234 5698 7654 32") is None
    assert "check digits" in str(iban_problem("FR76 3000 6000 0112 3456 7890 188"))
    assert "27 characters" in str(iban_problem("FR76 3000 6000 0112 3456 7890 18"))
    assert format_iban("fr7630006000011234567890189") == "FR76 3000 6000 0112 3456 7890 189"
    assert tax_id_problem("FR 40 303 265 045", "FR") is None
    assert tax_id_problem("EL094259216", "GR") is None
    assert "starts with DE" in str(tax_id_problem("FR40303265045", "DE"))
    assert "4 to 20" in str(tax_id_problem("x!", None))


def test_phones_are_stored_in_e164(env):
    fr = env.ref("locale.country_FR")
    gb = env.ref("locale.country_GB")
    a, b = env["contact.contact"].create([
        {"name": "Paris office", "country_id": fr.id, "phone": "01 23 45 67 89"},
        {"name": "London office", "country_id": gb.id, "mobile": "07400 123456"},
    ])  # fmt: skip
    assert (a.phone, b.mobile) == ("+33123456789", "+447400123456")
    (a | b).write({"phone": "06 12 34 56 78"})  # each read in its own country
    assert a.phone == "+33612345678"
    assert b.phone == "06 12 34 56 78"  # not a valid British number: kept
    a.write({"country_id": gb.id, "phone": "020 7946 0000"})
    assert a.phone == "+442079460000"


def test_phone_normalisation_in_constant_queries(env):
    fr = env.ref("locale.country_FR").id
    env["contact.contact"].create({"name": "Warm", "country_id": fr, "phone": "0123456789"})
    counts = []
    for size in (10, 1000):
        vals = [{"name": f"P{i}", "country_id": fr, "phone": f"01 23 45 {i % 100:02d} 00"}
                for i in range(size)]  # fmt: skip
        env.flush_all()
        start = env.cr.query_count
        with assert_query_count(env.cr, 12, exact=False):
            env["contact.contact"].create(vals)
            env.flush_all()
        counts.append(env.cr.query_count - start)
    assert counts[0] == counts[1]


def test_address_and_tax_id_checks(env):
    contacts = env["contact.contact"]
    texas = env["locale.country.state"].search(
        [("country_id.code", "=", "US"), ("code", "=", "TX")], limit=1
    )
    with pytest.raises(ValidationError, match="is not a state of"), env.cr.savepoint():
        contacts.create({"name": "Lost", "state_id": texas.id,
                         "country_id": env.ref("locale.country_FR").id})  # fmt: skip
    with pytest.raises(ValidationError, match="starts with FR"), env.cr.savepoint():
        contacts.create({"name": "Wrong tax", "tax_id": "DE123456789",
                         "country_id": env.ref("locale.country_FR").id})  # fmt: skip
    ok = contacts.create({"name": "Right tax", "tax_id": "fr 40-303.265.045",
                          "country_id": env.ref("locale.country_FR").id})  # fmt: skip
    assert ok.tax_id == "FR40303265045"


def test_addresses_hierarchy_and_industry(env):
    contacts = env["contact.contact"]
    industry = env.ref("contact.industry_software")
    group = contacts.create({"name": "Northwind Group", "is_company": True,
                             "industry_id": industry.id})  # fmt: skip
    branch = contacts.create({"name": "Northwind France", "is_company": True,
                              "parent_id": group.id})  # fmt: skip
    person = contacts.create({"name": "Lina", "parent_id": branch.id})
    loner = contacts.create({"name": "Solo"})
    assert branch.root_company_id == group and person.root_company_id == group
    assert group.subsidiary_ids == branch and not loner.root_company_id
    env["contact.address"].create([
        {"contact_id": group.id, "type": "billing", "street": "1 Group Way", "city": "Leeds"},
        {"contact_id": branch.id, "type": "delivery", "street": "5 Quai", "city": "Lyon",
         "phone": "04 72 00 00 00", "country_id": env.ref("locale.country_FR").id},
    ])  # fmt: skip
    people = person | branch | loner
    with assert_query_count(env, 3, exact=False):
        billing = people.address_get("billing")
    assert billing[person.id].city == "Leeds"  # the group's
    assert billing[loner.id] == loner  # no address: the contact itself
    delivery = people.address_get("delivery")
    assert delivery[person.id].city == "Lyon" and delivery[person.id].phone == "+33472000000"
    with pytest.raises(ValidationError, match="cannot belong to itself"), env.cr.savepoint():
        group.parent_id = person.parent_id
        env.flush_all()


def test_bank_accounts(env):
    contact = env["contact.contact"].create({"name": "Banked"})
    account = env["contact.bank_account"].create({
        "contact_id": contact.id, "acc_number": "fr76 3000 6000 0112 3456 7890 189",
        "bic": "agrifrpp", "bank_name": "Crédit",
    })  # fmt: skip
    assert account.acc_number == "FR7630006000011234567890189" and account.acc_type == "iban"
    assert account.display_name == "FR76 3000 6000 0112 3456 7890 189 (Crédit)"
    assert account.bic == "AGRIFRPP"
    other = env["contact.bank_account"].create({"contact_id": contact.id,
                                                "acc_number": "000123456789"})  # fmt: skip
    assert other.acc_type == "bank"
    with pytest.raises(ValidationError, match="check digits"), env.cr.savepoint():
        env["contact.bank_account"].create({"contact_id": contact.id,
                                            "acc_number": "FR7630006000011234567890188"})  # fmt: skip
    with pytest.raises(ValidationError, match="not a BIC"), env.cr.savepoint():
        other.bic = "XYZ"
        env.flush_all()
    assert contact.bank_ids == account | other
