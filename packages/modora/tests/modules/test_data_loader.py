# SPDX-License-Identifier: Apache-2.0
"""P3.4: data files (Python RECORDS, CSV), external ids, update vs noupdate, demo data."""

import pytest

from modora.modules import DataError
from modora.tests import assert_query_count

CATALOG_MODELS = """
from modora import fields, models


class Shelf(models.Model):
    _name = "catalog.shelf"

    name = fields.Char(required=True)
    code = fields.Char()
    sequence = fields.Integer()
    active = fields.Boolean(default=True)
    group_ids = fields.Many2many("auth.group")
    note = fields.Json()


class Item(models.Model):
    _name = "catalog.item"

    name = fields.Char(required=True)
    shelf_id = fields.Many2one("catalog.shelf", ondelete="cascade")
    price = fields.Float()
"""


def catalog(write_addon, *, version="0.1.0", data=None, demo=None):
    files = {"__init__.py": "from . import models", "models.py": CATALOG_MODELS}
    files.update(data or {})
    files.update(demo or {})
    manifest = {
        "version": version,
        "depends": ["base"],
        "data": list(data or {}),
        "demo": list(demo or {}),
    }
    return write_addon("catalog", manifest, files)


SHELVES = """
from modora.data import Command, record, ref

RECORDS = [
    record("group_staff", "auth.group", name="Catalog Staff"),
    record("shelf_a", "catalog.shelf", name="Shelf A", code="A", sequence=1,
           group_ids=[Command.set([ref("group_staff")])], note={"floor": 1}),
    record("shelf_b", "catalog.shelf", {"name": "Shelf B"}, code="B", sequence=2),
    record("item_pen", "catalog.item", name="Pen", shelf_id=ref("catalog.shelf_a"), price=1.5),
]
"""

FIXED = """
from modora.data import record

NOUPDATE = True
RECORDS = [record("shelf_fixed", "catalog.shelf", name="Fixed", code="F")]
"""


def test_records_refs_and_updates(make_loader, write_addon):
    catalog(write_addon, data={"data/shelves.py": SHELVES, "data/fixed.py": FIXED})
    loader = make_loader()
    loader.init()
    registry = loader.install(["catalog"])
    with registry.environment() as env:
        shelf_a = env.ref("catalog.shelf_a")
        assert shelf_a.group_ids == env.ref("catalog.group_staff")
        assert shelf_a.note == {"floor": 1}
        assert env.ref("catalog.item_pen").shelf_id == shelf_a
        assert env.ref("catalog.shelf_b").code == "B"
        xid = env["sys.external_id"].search(
            [("module", "=", "catalog"), ("name", "=", "shelf_fixed")]
        )
        assert xid.noupdate
        # users edit both records
        shelf_a.write({"code": "edited"})
        env.ref("catalog.shelf_fixed").write({"code": "edited"})

    registry = make_loader().upgrade(["catalog"])
    with registry.environment() as env:
        assert env.ref("catalog.shelf_a").code == "A"  # updatable data is reset
        assert env.ref("catalog.shelf_fixed").code == "edited"  # noupdate data is kept
        assert env["catalog.shelf"].search_count([]) == 3  # nothing duplicated


def test_noupdate_records_missing_on_upgrade_are_created(make_loader, write_addon):
    catalog(write_addon, data={"data/fixed.py": FIXED})
    loader = make_loader()
    loader.init()
    with loader.install(["catalog"]).environment() as env:
        env.ref("catalog.shelf_fixed").unlink()
    with make_loader().upgrade(["catalog"]).environment() as env:
        assert env.ref("catalog.shelf_fixed").name == "Fixed"


def test_obsolete_records_are_deleted_on_upgrade(make_loader, write_addon):
    catalog(write_addon, data={"data/shelves.py": SHELVES})
    loader = make_loader()
    loader.init()
    loader.install(["catalog"])
    smaller = SHELVES.replace(
        '    record("shelf_b", "catalog.shelf", {"name": "Shelf B"}, code="B", sequence=2),\n', ""
    )
    catalog(write_addon, version="0.2.0", data={"data/shelves.py": smaller})
    with make_loader().upgrade(["catalog"]).environment() as env:
        assert env.ref("catalog.shelf_b", raise_if_not_found=False) is None
        assert env["catalog.shelf"].search_count([("name", "=", "Shelf B")]) == 0
        assert env.ref("catalog.shelf_a")


def test_references_across_modules(make_loader, write_addon):
    catalog(write_addon, data={"data/shelves.py": SHELVES})
    write_addon(
        "catalog_extra",
        {"depends": ["catalog"], "data": ["data.py"]},
        {"data.py": """
            from modora.data import record, ref

            RECORDS = [
                record("item_ink", "catalog.item", name="Ink", shelf_id=ref("catalog.shelf_b")),
                record("catalog.shelf_a", "catalog.shelf", name="Shelf A (extended)"),
            ]
            """},
    )  # fmt: skip
    loader = make_loader()
    loader.init()
    with loader.install(["catalog_extra"]).environment() as env:
        assert env.ref("catalog_extra.item_ink").shelf_id == env.ref("catalog.shelf_b")
        assert env.ref("catalog.shelf_a").name == "Shelf A (extended)"  # another module's record
    with loader.uninstall(["catalog_extra"]).environment() as env:
        assert env.ref("catalog.shelf_a")  # owned by catalog: kept
        assert env.ref("catalog_extra.item_ink", raise_if_not_found=False) is None


def test_csv_files(make_loader, write_addon):
    csv_data = (
        "id,name,code,sequence,active,group_ids,note\n"
        'shelf_x,Shelf X,X,5,true,base_group_a base_group_b,"{""k"": 2}"\n'
        "shelf_y,Shelf Y,,,0,,\n"
    )
    groups = """
        from modora.data import record
        RECORDS = [record("base_group_a", "auth.group", name="A"),
                   record("base_group_b", "auth.group", name="B")]
        """
    items = "id,name,shelf_id,price\nitem_x,Thing,shelf_x,2.5\nitem_y,Other,,\n"
    catalog(
        write_addon,
        data={"data/groups.py": groups, "data/catalog.shelf.csv": csv_data,
              "data/catalog.item.csv": items},
    )  # fmt: skip
    loader = make_loader()
    loader.init()
    with loader.install(["catalog"]).environment() as env:
        shelf_x = env.ref("catalog.shelf_x")
        assert (shelf_x.code, shelf_x.sequence, shelf_x.active) == ("X", 5, True)
        assert shelf_x.note == {"k": 2}
        assert set(shelf_x.group_ids.mapped("name")) == {"A", "B"}
        shelf_y = env.ref("catalog.shelf_y")
        assert (shelf_y.code, shelf_y.sequence, shelf_y.active) == (None, 0, False)
        item = env.ref("catalog.item_x")
        assert (item.shelf_id, item.price) == (shelf_x, 2.5)
        assert not env.ref("catalog.item_y").shelf_id


def test_csv_loads_new_rows_in_batches(make_loader, write_addon):
    rows = "".join(f"shelf_{i},Shelf {i},C{i}\n" for i in range(300))
    catalog(write_addon, data={"data/catalog.shelf.csv": "id,name,code\n" + rows})
    loader = make_loader()
    loader.init()
    registry = loader.install(["catalog"])
    with registry.environment() as env:
        assert env["catalog.shelf"].search_count([]) == 300
        from modora.modules.data_loader import DataLoader
        from modora.modules.loader import LOADING

        env = env(context={LOADING: True})  # as the loader runs data files
        data = DataLoader(env, "catalog", "init")
        path = loader.addons["catalog"].path / "data/catalog.shelf.csv"
        new_rows = "".join(f"more_{i},More {i},M{i}\n" for i in range(300))
        path.write_text("id,name,code\n" + new_rows, encoding="utf-8")
        data._module_xids("catalog")  # external ids of the module: one query, done before
        with assert_query_count(env, 2):  # insert rows + insert external ids
            data.load_file(path)
        assert env["catalog.shelf"].search_count([("name", "=like", "More %")]) == 300


def test_call_and_delete(make_loader, write_addon):
    calls = """
        from modora.data import call, delete, record, ref

        RECORDS = [
            record("shelf_tmp", "catalog.shelf", name="Temporary"),
            call("catalog.shelf", "create", {"name": "Made by call", "code": "CALL"}),
            delete("shelf_tmp"),
            delete("never_existed"),
        ]
        """
    catalog(write_addon, data={"data/calls.py": calls})
    loader = make_loader()
    loader.init()
    with loader.install(["catalog"]).environment() as env:
        assert env["catalog.shelf"].search([]).mapped("name") == ["Made by call"]
        assert env.ref("catalog.shelf_tmp", raise_if_not_found=False) is None


def test_calls_on_a_record_as_a_user(make_loader, write_addon):
    """A button of a record is pressed while it loads; again only when an upgrade makes the
    record anew."""
    calls = """
        from modora.data import call, record, ref

        NOUPDATE = True
        RECORDS = [
            record("access_shelf", "sys.access", name="Shelves", model="catalog.shelf",
                   group_id=ref("base.group_user"), operations="crud"),
            record("shelf_a", "catalog.shelf", name="A"),
            call(ref("shelf_a"), "write", {"code": "CALLED"}, as_user=ref("base.user_admin")),
        ]
        """
    catalog(write_addon, data={"data/calls.py": calls})
    loader = make_loader()
    loader.init()
    with loader.install(["catalog"]).environment() as env:
        shelf = env.ref("catalog.shelf_a")
        assert (shelf.code, shelf.write_uid) == ("CALLED", env.ref("base.user_admin"))
        shelf.code = "edited"
    with make_loader().upgrade(["catalog"]).environment() as env:
        assert env.ref("catalog.shelf_a").code == "edited"
        env.ref("catalog.shelf_a").unlink()
    with make_loader().upgrade(["catalog"]).environment() as env:
        assert env.ref("catalog.shelf_a").code == "CALLED"


def test_demo_data(make_loader, write_addon):
    demo = 'from modora.data import record\nRECORDS = [record("demo_shelf", "catalog.shelf", name="Demo")]\n'
    catalog(write_addon, demo={"demo/shelves.py": demo})
    loader = make_loader()
    loader.init()
    with loader.install(["catalog"]).environment() as env:
        assert env.ref("catalog.demo_shelf", raise_if_not_found=False) is None
    loader.uninstall(["catalog"])
    with loader.install(["catalog"], with_demo=True).environment() as env:
        assert env.ref("catalog.demo_shelf").name == "Demo"
        assert env["sys.module"].search([("name", "=", "catalog")]).demo
    with make_loader().upgrade(["catalog"]).environment() as env:  # demo kept on upgrade
        assert env.ref("catalog.demo_shelf")


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("RECORDS = 3", "must define RECORDS"),
        ("from modora.data import record\nRECORDS = [record('a', 'catalog.nope')]",
         "unknown model 'catalog.nope'"),
        ("from modora.data import record, ref\n"
         "RECORDS = [record('a', 'catalog.item', name='x', shelf_id=ref('missing'))]",
         "a: external id catalog.missing not found"),
        ("from modora.data import record\nRECORDS = [record('a', 'catalog.shelf', code='no name')]",
         "a: ValidationError: Field 'Name'"),
        ("from modora.data import record\n"
         "RECORDS = [record('a', 'catalog.shelf', name='x'), record('a', 'catalog.shelf', name='y')]",
         "defined twice"),
        ("from modora.data import record\nRECORDS = [record('bad.id.x', 'catalog.shelf', name='x')]",
         "invalid external id"),
    ],
)  # fmt: skip
def test_errors_name_the_file_and_record(make_loader, write_addon, content, message):
    catalog(write_addon, data={"data/bad.py": content})
    loader = make_loader()
    loader.init()
    with pytest.raises(DataError) as info:
        loader.install(["catalog"])
    assert message in str(info.value)
    assert "bad.py" in str(info.value)


def test_csv_errors(make_loader, write_addon):
    catalog(write_addon, data={"data/catalog.shelf.csv": "id,name,colour\nx,X,red\n"})
    loader = make_loader()
    loader.init()
    with pytest.raises(DataError, match=r"unknown field.*colour"):
        loader.install(["catalog"])
    catalog(write_addon, data={"data/catalog.shelf.csv": "id,name,sequence\nx,X,many\n"})
    loader = make_loader()
    with pytest.raises(DataError, match=r"line 2 \(x\)"):
        loader.install(["catalog"])


def test_an_upgrade_leaves_the_demo_user_alone(make_loader):
    """Setting their password again would sign them out, and forget their devices."""
    loader = make_loader()
    with loader.init(with_demo=True).environment() as env:
        user = env.ref("base.user_demo")
        user.write({"password": "their own"})
        session, _token = env["sys.session"]._open(user.id)
        env.cr.commit()
    with loader.upgrade(["base"]).environment() as env:
        assert env["sys.session"].browse(session.id).exists()
        assert env["auth.user"]._authenticate("demo", "their own") == user.id
