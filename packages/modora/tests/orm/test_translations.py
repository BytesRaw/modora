# SPDX-License-Identifier: Apache-2.0
"""P7.6: ``translate=True`` fields: one text per language, searched and ordered per language."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from modora.orm import Environment, fields, models


def _product_model(translate: bool) -> type:
    class Product(models.Model):
        _name = "tr.product"
        _description = "Product"
        _order = "name, id"

        name = fields.Char(required=True, translate=translate)
        notes = fields.Text(translate=translate)
        code = fields.Char()

    return Product


@pytest.fixture
def registry(make_registry):
    return make_registry(_product_model(True))


def _env(registry, cr, lang=None):
    return Environment(cr, 1, {"lang": lang} if lang else {}, su=True)


def test_values_per_language(registry):
    with registry.cursor() as cr:
        en = _env(registry, cr, "en_US")
        fr = _env(registry, cr, "fr_FR")
        chair = en["tr.product"].create({"name": "Chair", "code": "C1"})
        table = fr["tr.product"].create({"name": "Table (fr)"})
        assert chair.with_env(fr).name == "Chair"  # no French text: the source
        chair.with_env(fr).write({"name": "Chaise"})
        assert (chair.name, chair.with_env(fr).name) == ("Chair", "Chaise")
        assert _env(registry, cr)["tr.product"].browse(chair.id).name == "Chair"
        assert table.with_env(en).name == "Table (fr)"  # created in French: also the source
        cr.commit()
        en.invalidate_all()
        row = cr.execute(sa.text("SELECT name FROM tr_product WHERE id = :id"), {"id": chair.id})
        stored = row.scalar()
        stored = stored if isinstance(stored, dict) else __import__("json").loads(stored)
        assert stored == {"en_US": "Chair", "fr_FR": "Chaise"}
        assert fr["tr.product"].browse(chair.id).read(["name"])[0]["name"] == "Chaise"
        chair.with_env(en).write({"name": "Armchair"})  # the source changes, French stays
        assert (chair.with_env(en).name, chair.with_env(fr).name) == ("Armchair", "Chaise")
        chair.write({"name": {"en_US": "Seat", "de_DE": "Sitz"}})  # all texts at once
        assert chair.with_context(lang="de_DE").name == "Sitz"
        assert chair.with_env(fr).name == "Seat"
        chair.with_env(fr).write({"notes": False})
        assert chair.notes is None
        assert en["tr.product"].fields_get(["name", "code"]) == {
            "name": {**en["tr.product"].fields_get(["name"])["name"], "translate": True},
            "code": en["tr.product"].fields_get(["code"])["code"],
        }
        assert "translate" not in en["tr.product"].fields_get(["code"])["code"]


def test_search_and_order_use_the_language(registry):
    with registry.cursor() as cr:
        en = _env(registry, cr, "en_US")
        fr = _env(registry, cr, "fr_FR")
        products = en["tr.product"].create(
            [{"name": "Apple"}, {"name": "Banana"}, {"name": "Cherry"}]
        )
        apple, banana, cherry = products
        apple.with_env(fr).name = "Pomme"
        cherry.with_env(fr).name = "Cerise"
        assert en["tr.product"].search([("name", "ilike", "pomme")]) == en["tr.product"]
        assert fr["tr.product"].search([("name", "ilike", "pomme")]).ids == [apple.id]
        assert fr["tr.product"].search([("name", "=", "Banana")]).ids == [banana.id]  # fallback
        assert fr["tr.product"].search([("name", "in", ["Cerise", "Apple"])]).ids == [cherry.id]
        assert [p.name for p in fr["tr.product"].search([])] == ["Banana", "Cerise", "Pomme"]
        assert [p.name for p in en["tr.product"].search([])] == ["Apple", "Banana", "Cherry"]
        assert fr["tr.product"].name_search("cer") == [[cherry.id, "Cerise"]]


def test_a_text_field_becomes_translated(make_registry, database):
    plain = make_registry(_product_model(False))
    with plain.cursor() as cr:
        _env(plain, cr)["tr.product"].create([{"name": "Lamp"}, {"name": "Desk", "notes": "oak"}])
    translated = make_registry(_product_model(True))
    translated.sync_schema()  # idempotent
    with translated.cursor() as cr:
        fr = _env(translated, cr, "fr_FR")
        lamp, desk = fr["tr.product"].search([], order="id")
        assert (lamp.name, desk.notes) == ("Lamp", "oak")
        lamp.name = "Lampe"
        assert lamp.with_context(lang="en_US").name == "Lamp"


def test_only_text_fields_translate(make_registry):
    class Bad(models.Model):
        _name = "tr.bad"
        _description = "Bad"
        count = fields.Integer(translate=True)

    with pytest.raises(TypeError, match="only Char, Text and Html"):
        make_registry(Bad)
