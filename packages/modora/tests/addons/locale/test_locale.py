# SPDX-License-Identifier: Apache-2.0
"""P4.3: the locale addon (countries, states, currencies, rates)."""

from datetime import date

import pytest

from modora.exceptions import ValidationError
from modora.orm import Environment


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("locale") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def test_countries_and_states(env):
    countries = env["locale.country"]
    assert countries.search_count([]) >= 249
    france = env.ref("locale.country_FR")
    assert (france.name, france.code3, france.numeric_code) == ("France", "FRA", "250")
    assert france.currency_id == env.ref("locale.currency_EUR")
    california = env.ref("locale.state_US_CA")
    assert (california.name, california.code) == ("California", "CA")
    assert california.country_id.code == "US"
    assert len(env.ref("locale.country_US").state_ids) >= 50
    found = env["locale.country.state"].search(
        [("country_id.code", "=", "US"), ("code", "=", "TX")]
    )
    assert found.name == "Texas"


def test_names_in_other_languages(env):
    germany, euro = env.ref("locale.country_DE"), env.ref("locale.currency_EUR")
    arabic, french = (
        env["sys.lang"].with_context(active_test=False).search([("code", "=", code)])
        for code in ("ar_SA", "fr_FR")
    )
    germany.with_context(lang="fr_FR").name = "Germanie"  # given by hand
    (arabic | french).active = True
    assert germany.with_context(lang="ar_SA").name == "ألمانيا"
    assert germany.with_context(lang="fr_FR").name == "Germanie"
    assert euro.with_context(lang="ar_SA").full_name == "يورو"
    assert (germany.name, euro.full_name) == ("Germany", "Euro")
    found = env["locale.country"].with_context(lang="ar_SA").search([("name", "=", "ألمانيا")])
    assert found == germany
    assert arabic._load_translations(["locale"]) == 0  # nothing new


def test_currencies(env):
    currencies = env["locale.currency"]
    assert set(currencies.search([]).mapped("name")) == {"EUR", "USD"}  # active ones
    everything = currencies.with_context(active_test=False)
    assert everything.search_count([]) >= 150
    jpy, kwd, eur = (env.ref(f"locale.currency_{code}") for code in ("JPY", "KWD", "EUR"))
    assert (jpy.decimal_places, kwd.decimal_places, eur.decimal_places) == (0, 3, 2)
    assert (eur.symbol, eur.full_name, eur.numeric_code) == ("€", "Euro", "978")
    assert eur.round(2.675) == 2.68  # half away from zero, not binary-float rounding
    assert jpy.round(1234.5) == 1235
    assert eur.round(3 * 1.005) == 3.02  # the noise of binary floats is no half rounded down
    assert eur._round_amounts([0.1 + 0.2, 12345678901234.56, 0.0]) == [0.3, 12345678901234.56, 0.0]
    assert eur.is_zero(0.004)
    assert eur.format(1234.5) == "€\N{NO-BREAK SPACE}1,234.50"
    chf = env.ref("locale.currency_CHF")
    chf.rounding = 0.05
    assert chf.round(1.02) == 1.0


def test_company_currency(env):
    company = env.ref("base.main_company")
    assert company.currency_id == env.ref("locale.currency_USD")
    new = env["org.company"].create({"name": "Second"})
    assert new.currency_id.name == "USD"


def test_rates_and_conversion(env):
    usd, eur = env.ref("locale.currency_USD"), env.ref("locale.currency_EUR")
    company = env.ref("base.main_company")
    rates = env["locale.currency.rate"]
    rates.create(
        [
            {"currency_id": eur.id, "date": "2026-01-01", "rate": 0.9},
            {"currency_id": eur.id, "date": "2026-06-01", "rate": 0.8},
            {"currency_id": eur.id, "date": "2026-03-01", "rate": 0.5, "company_id": company.id},
        ]
    )
    other = env["org.company"].create({"name": "No rates of its own"})
    on = date(2026, 4, 1)
    # the company's rate wins over the newer shared one
    assert usd.convert(100, eur, company, on) == 50.0
    assert usd.convert(100, eur, other, on) == 90.0
    assert usd.convert(100, eur, other, date(2026, 7, 1)) == 80.0
    assert eur.convert(80, usd, other, date(2026, 7, 1)) == 100.0
    assert usd.convert(100, eur, other, date(2025, 1, 1)) == 100.0  # no rate yet: 1
    assert usd.convert(10.004, usd) == 10.0
    assert eur.with_company(other).with_context(date="2026-02-01").rate == 0.9
    with pytest.raises(ValidationError, match="positive"):
        rates.create({"currency_id": eur.id, "rate": 0})


def test_uninstall_removes_locale(install_modules):
    from modora.modules import Loader

    with install_modules("locale") as registry:
        loader = Loader(registry.database, data_dir=registry.data_dir)
        remaining = loader.uninstall(["locale"])
        assert "locale.country" not in remaining
        with remaining.environment() as env:
            assert not env["sys.external_id"].search_count([("module", "=", "locale")])
            assert "currency_id" not in env["org.company"]._fields
