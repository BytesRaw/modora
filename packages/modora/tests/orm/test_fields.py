# SPDX-License-Identifier: Apache-2.0
"""P2.2: field types, conversions Python ↔ cache ↔ database, column mapping."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from modora import fields, models
from modora.exceptions import ValidationError
from modora.orm import Environment


class Everything(models.Model):
    _name = "test.everything"

    char = fields.Char()
    short = fields.Char(size=3)
    text = fields.Text()
    html = fields.Html()
    integer = fields.Integer()
    float_ = fields.Float()
    rounded = fields.Float(digits=(10, 2))
    amount = fields.Monetary()
    flag = fields.Boolean()
    day = fields.Date()
    moment = fields.Datetime()
    kind = fields.Selection([("a", "A"), ("b", "B")])
    payload = fields.Json()
    blob = fields.Binary()
    partner_id = fields.Many2one("test.partner")
    partner_ids = fields.Many2many("test.partner")


class Partner(models.Model):
    _name = "test.partner"

    name = fields.Char()
    thing_ids = fields.One2many("test.everything", "partner_id")


@pytest.fixture
def tenv(make_registry):
    registry = make_registry(Everything, Partner)
    with registry.cursor() as cr:
        yield Environment(cr, 1, {}, su=True)


def roundtrip(env, values):
    """Create a record, then read it back from the database (not from the cache)."""
    record = env["test.everything"].create(values)
    env.invalidate_all()
    return env["test.everything"].browse(record.id)


@pytest.mark.parametrize(
    ("name", "written", "read_back"),
    [
        ("char", "  hello  ", "hello"),
        ("char", 42, "42"),
        ("text", "line 1\nline 2", "line 1\nline 2"),
        ("html", "<p>x</p>", "<p>x</p>"),
        ("integer", 7, 7),
        ("integer", "12", 12),
        ("float_", 1.5, 1.5),
        ("rounded", 1.23456, 1.23),
        ("amount", 99.99, 99.99),
        ("flag", True, True),
        ("flag", 0, False),
        ("day", "2026-11-27", date(2026, 11, 27)),
        ("day", datetime(2026, 1, 2, 23, 59), date(2026, 1, 2)),
        ("moment", "2026-11-27 10:30:00", datetime(2026, 11, 27, 10, 30)),
        (
            "moment",
            datetime(2026, 11, 27, 13, 30, tzinfo=timezone(timedelta(hours=3))),
            datetime(2026, 11, 27, 10, 30),
        ),
        ("moment", date(2026, 3, 1), datetime(2026, 3, 1)),
        ("kind", "b", "b"),
        ("payload", {"a": [1, 2, {"b": None}], "c": "é"}, {"a": [1, 2, {"b": None}], "c": "é"}),
        ("payload", [1, "two"], [1, "two"]),
        ("blob", b"\x00\x01binary", b"\x00\x01binary"),
        ("blob", "aGVsbG8=", b"hello"),
    ],
)
def test_scalar_roundtrip(tenv, name, written, read_back):
    record = roundtrip(tenv, {name: written})
    assert record[name] == read_back
    assert type(record[name]) is type(read_back)


@pytest.mark.parametrize(
    ("name", "empty"),
    [
        ("char", None),
        ("text", None),
        ("integer", 0),
        ("float_", 0.0),
        ("flag", False),
        ("day", None),
        ("moment", None),
        ("kind", None),
        ("payload", None),
        ("blob", None),
    ],
)
def test_empty_values(tenv, name, empty):
    record = roundtrip(tenv, {})
    assert record[name] == empty
    record.write({name: None if name == "payload" else False})  # False is a JSON value
    tenv.invalidate_all()
    assert record[name] == empty


def test_empty_recordset_reads_empty_values(tenv):
    empty = tenv["test.everything"]
    assert empty.char is None
    assert empty.integer == 0
    assert empty.partner_id == tenv["test.partner"]
    assert not empty.partner_ids


def test_relational_roundtrip(tenv):
    p1, p2 = tenv["test.partner"].create([{"name": "P1"}, {"name": "P2"}])
    record = roundtrip(tenv, {"partner_id": p1.id, "partner_ids": [p1.id, p2.id]})
    assert record.partner_id == p1
    assert record.partner_id.name == "P1"
    assert record.partner_ids == p1 | p2
    assert p1.thing_ids == record
    record.partner_id = p2  # a record is accepted too
    assert record.partner_id == p2
    record.partner_id = False
    assert not record.partner_id
    assert record.read(["partner_id", "partner_ids"]) == [
        {"id": record.id, "partner_id": None, "partner_ids": [p1.id, p2.id]}
    ]


def test_column_types(tenv):
    table = tenv["test.everything"]._sa_table
    kinds = {name: type(column.type) for name, column in table.c.items()}
    assert kinds["char"] is sa.String
    assert kinds["text"] is sa.Text
    assert kinds["integer"] is sa.Integer
    assert kinds["float_"] is sa.Float
    assert kinds["rounded"] is sa.Numeric
    assert kinds["amount"] is sa.Numeric
    assert kinds["flag"] is sa.Boolean
    assert kinds["day"] is sa.Date
    assert kinds["moment"] is sa.DateTime
    assert kinds["partner_id"] is sa.Integer
    assert table.c.short.type.length == 3
    assert "partner_ids" not in table.c
    (fk,) = table.c.partner_id.foreign_keys
    assert fk.column.table.name == "test_partner"
    assert fk.ondelete == "SET NULL"
    rel = tenv.registry.relation_tables["test_everything_test_partner_rel"]
    assert set(rel.c.keys()) == {"test_everything_id", "test_partner_id"}


def test_validation(tenv):
    model = tenv["test.everything"]
    with pytest.raises(ValidationError, match="invalid value"):
        model.create({"kind": "zzz"})
    with pytest.raises(ValidationError, match="at most 3"):
        model.create({"short": "abcd"})
    with pytest.raises(ValueError, match="invalid field"):
        model.create({"nope": 1})


def test_datetime_now_is_naive_utc():
    now = fields.Datetime.now()
    assert now.tzinfo is None
    assert abs(now - datetime.now(UTC).replace(tzinfo=None)) < timedelta(seconds=5)
    assert fields.Date.today() == datetime.now(UTC).date()


def test_field_metadata(tenv):
    model = tenv["test.everything"]
    field = model._fields["partner_id"]
    assert field.string == "Partner"
    assert field.relational and field.comodel_name == "test.partner"
    assert repr(field) == "test.everything.partner_id"
    assert type(model).partner_id is field  # class access returns the field
    assert model._fields["float_"].string == "Float"
    with pytest.raises(TypeError, match="unknown parameter"):
        fields.Char(nonsense=True)
    assert fields.Char(translate=True)._args == {"translate": True}  # translated (P7.6)


def test_singleton_access(tenv):
    records = tenv["test.everything"].create([{"char": "a"}, {"char": "b"}])
    with pytest.raises(ValueError, match="single record"):
        records.char  # noqa: B018
    assert records.mapped("char") == ["a", "b"]


def test_a_record_is_assigned_as_its_id(make_registry):
    """Models that override ``write`` find the same values as when a client writes."""
    seen = []

    class Owner(models.Model):
        _name = "asg.owner"

        name = fields.Char()

    class Thing(models.Model):
        _name = "asg.thing"

        owner_id = fields.Many2one("asg.owner")

        def write(self, vals):
            seen.append(vals["owner_id"])
            return super().write(vals)

    with make_registry(Owner, Thing).cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        owner, thing = env["asg.owner"].create({"name": "Ada"}), env["asg.thing"].create({})
        thing.owner_id = owner
        assert thing.owner_id == owner
        thing.owner_id = env["asg.owner"]
        assert seen == [owner.id, None] and not thing.owner_id


def test_today_is_the_day_where_the_user_is(make_registry, monkeypatch):
    from modora.orm import fields as orm_fields

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2025, 12, 31, 22, 0, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(orm_fields, "datetime", Clock)

    class Note(models.Model):
        _name = "t.note"
        day = fields.Date(default=fields.Date.today)

    with make_registry(Note).cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        here = env["t.note"].with_context(tz="Asia/Riyadh")
        assert env["t.note"].create({}).day == date(2025, 12, 31)
        assert here.create({}).day == date(2026, 1, 1)
        assert fields.Date.today() == fields.Date.today(env) == date(2025, 12, 31)
        assert fields.Date.today(here) == fields.Date.today(here.env) == date(2026, 1, 1)
        assert fields.Date.today(here.with_context(tz="America/New_York")) == date(2025, 12, 31)
        assert fields.Date.today(here.with_context(tz="No/Where")) == date(2025, 12, 31)
