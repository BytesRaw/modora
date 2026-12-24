# SPDX-License-Identifier: Apache-2.0
"""P14.1: campaigns, sources and channels, and the mixin that fills them from a URL."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from modora.exceptions import ValidationError
from modora.modules.discovery import forget_addons
from modora.orm import Environment
from modora.tests import assert_query_count

VISITS = {
    "__manifest__.py": '{"name": "Visits", "depends": ["attribution"]}',
    "__init__.py": """
from modora.orm import models


class Visit(models.Model):
    _name = "test.visit"
    _inherit = "attribution.mixin"
""",
}


@pytest.fixture(scope="module")
def registry(install_modules, tmp_path_factory):
    folder = tmp_path_factory.mktemp("addons") / "visits_of_a_site"
    folder.mkdir()
    for name, text in VISITS.items():
        (folder / name).write_text(text)
    with install_modules("visits_of_a_site", addons_path=[folder.parent]) as registry:
        yield registry
    forget_addons(["visits_of_a_site"])


@pytest.fixture
def env(registry) -> Iterator[Environment]:
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def test_the_mixin_fills_attribution_from_a_url(env):
    url = ("https://shop.example/offer?utm_source=Newsletter&utm_medium=email"
           "&utm_campaign=Spring%20%20Sale&utm_content=button&utm_term=chairs")  # fmt: skip
    [values] = env["test.visit"]._attribution_values(
        [{"url": url, "referrer": "https://a.example"}]
    )
    visit = env["test.visit"].create(values)
    assert visit.campaign_id.name == "Spring Sale" and visit.campaign_id.key == "spring sale"
    assert visit.source_id.name == "Newsletter"  # the link says it, not the referrer
    assert visit.channel_id == env.ref("attribution.channel_email")
    assert (visit.attribution_content, visit.attribution_term) == ("button", "chairs")
    assert visit.attribution_url == url and visit.attribution_referrer == "https://a.example"


def test_names_are_matched_whatever_their_case_and_archived_ones_too(env):
    spring = env["attribution.campaign"].create({"name": "Spring", "active": False})
    rows = env["test.visit"]._attribution_values(
        [{"utm_campaign": "SPRING"}, {"url": "https://x.example/?utm_campaign=spring+"}]
    )
    assert [row["campaign_id"] for row in rows] == [spring.id, spring.id]


def test_the_referrer_is_the_source_without_parameters(env):
    seen = [
        {"url": "https://shop.example/", "referrer": "https://www.google.com/search"},
        {"url": "https://shop.example/", "referrer": "https://blog.example/post"},
        {"url": "https://shop.example/", "referrer": "https://shop.example/home"},
        {"url": "http://[bad", "referrer": "http://[bad"},
        {"url": None, "referrer": 5},
    ]
    rows = env["test.visit"]._attribution_values(seen)
    names = [env["attribution.source"].browse(row.get("source_id") or []).name for row in rows]
    assert names == ["google.com", "blog.example", None, None, None]
    assert rows[0]["channel_id"] == env.ref("attribution.channel_search").id
    assert rows[1]["channel_id"] == env.ref("attribution.channel_referral").id


def test_many_visits_take_the_statements_of_one(env):
    def visits(count: int, start: int) -> list[dict[str, str]]:
        return [{"utm_source": f"site {start + i}", "utm_campaign": "same"} for i in range(count)]

    model = env["test.visit"]
    model._attribution_values(visits(1, 0))
    for count, start in ((1, 100), (300, 1000)):
        with assert_query_count(env, 3):  # campaigns, sources, the new sources
            assert len(model._attribution_values(visits(count, start))) == count
            env.flush_all()


def test_keys_are_unique_and_an_emptied_one_is_the_name(env):
    source = env["attribution.source"].create({"name": "Fair 2027"})
    source.write({"key": "FAIR"})
    assert source.key == "fair"
    source.write({"key": False})
    assert source.key == "fair 2027"
    with pytest.raises(ValidationError, match="named the same"), env.cr.savepoint():
        env["attribution.source"].create({"name": "fair  2027"})
