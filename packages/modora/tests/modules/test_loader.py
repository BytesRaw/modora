# SPDX-License-Identifier: Apache-2.0
"""P3.3: the module loader (install, upgrade, uninstall, hooks, registry signalling)."""

import importlib

import pytest
from starlette.testclient import TestClient

from modora.modules import (
    DatabaseNewer,
    DatabaseNotInitialized,
    DatabaseOutdated,
    ModuleError,
    Registries,
    read_sequence,
)
from modora.modules.loader import _bump_sequence
from modora.orm import SUPERUSER_ID
from modora.tools import sql

LIBRARY_MODELS = """
from modora import fields, models


class Book(models.Model):
    _name = "library.book"
    _description = "Book"

    name = fields.Char(required=True)
    pages = fields.Integer()
    reader_group_ids = fields.Many2many("auth.group", string="Reader groups")


class User(models.Model):
    _inherit = "auth.user"

    favourite_book_id = fields.Many2one("library.book")
    library_card = fields.Char(index=True)
"""

LIBRARY_DATA = """
from modora.data import Command, record, ref

RECORDS = [
    record("group_librarian", "auth.group", name="Librarian"),
    record("book_intro", "library.book", name="Introduction", pages=120,
           reader_group_ids=[Command.link(ref("group_librarian"))]),
]
"""

LIBRARY_HOOKS = """
from . import models

CALLS = []


def before(env):
    CALLS.append(("pre_init", "library_book" in env.registry.metadata.tables))


def after(env):
    CALLS.append(("post_init", env["library.book"].search_count([])))


def goodbye(env):
    CALLS.append(("uninstall", env["library.book"].search_count([])))
"""


@pytest.fixture
def library(write_addon):
    return write_addon(
        "library",
        {
            "depends": ["base"],
            "data": ["data/books.py", "security/sys.access.csv"],
            "pre_init": "before",
            "post_init": "after",
            "uninstall": "goodbye",
        },
        {
            "__init__.py": LIBRARY_HOOKS,
            "models.py": LIBRARY_MODELS,
            "data/books.py": LIBRARY_DATA,
            "security/sys.access.csv": (
                "id,name,model,group_id,operations\n"
                "access_book,Books,library.book,group_librarian,crud\n"
            ),
        },
    )


def test_init_creates_base(make_loader, table_names):
    loader = make_loader()
    assert not loader.is_initialized()
    with pytest.raises(DatabaseNotInitialized, match="modora db init"):
        loader.installed()
    registry = loader.init()
    assert registry.modules == ("base", "web")  # web: auto_install
    assert {"sys_module", "sys_model", "auth_user", "sys_registry_signal"} <= table_names()
    with registry.environment() as env:
        root = env["auth.user"].with_context(active_test=False).browse(SUPERUSER_ID)
        assert root.login == "__system__"
        assert env.ref("base.user_root") == root
        base = env["sys.module"].search([("name", "=", "base")])
        assert (base.state, base.version) == (
            "installed", loader.addons["base"].manifest.version)  # fmt: skip
        model = env["sys.model"].search([("name", "=", "auth.user")])
        assert model.table == "auth_user"
        assert {"login", "group_ids", "create_uid"} <= set(model.field_ids.mapped("name"))
    assert set(loader.installed()) == {"base", "web"}
    with pytest.raises(ModuleError, match="already initialized"):
        loader.init()


def test_install_uninstall_reinstall_leaves_nothing(
    make_loader, library, table_names, column_names
):
    loader = make_loader()
    loader.init()
    tables_before = table_names()
    user_columns_before = column_names("auth_user")

    registry = loader.install(["library"])
    assert registry.modules == ("base", "library", "web")
    assert {"library_book", "auth_group_library_book_rel"} <= table_names()
    assert {"favourite_book_id", "library_card"} <= column_names("auth_user")
    with registry.environment() as env:
        book = env.ref("library.book_intro")
        assert book.reader_group_ids == env.ref("library.group_librarian")
        access = env.ref("library.access_book")
        assert (access.model, access.group_id.name) == ("library.book", "Librarian")
        assert env["sys.model.field"].search_count([("module", "=", "library")]) > 0
        assert env["sys.module"].search([("name", "=", "library")]).state == "installed"

    def leftovers():
        with loader.registry().environment() as env:
            return {
                "xids": env["sys.external_id"].search_count([("module", "=", "library")]),
                "groups": env["auth.group"].search_count([("name", "=", "Librarian")]),
                "access": env["sys.access"].search_count([("model", "=", "library.book")]),
                "models": env["sys.model"].search_count([("name", "=like", "library.%")]),
                "fields": env["sys.model.field"].search_count([("module", "=", "library")]),
            }

    for _round in range(2):  # install → uninstall → reinstall → uninstall
        registry = loader.uninstall(["library"])
        assert registry.modules == ("base", "web")
        assert table_names() == tables_before
        assert column_names("auth_user") == user_columns_before
        assert leftovers() == dict.fromkeys(leftovers(), 0)
        registry = loader.install(["library"])
        with registry.environment() as env:
            assert env.ref("library.book_intro").pages == 120
            assert env["auth.group"].search_count([("name", "=", "Librarian")]) == 1
    loader.uninstall(["library"])
    assert table_names() == tables_before


def test_hooks_run_in_order(make_loader, library):
    loader = make_loader()
    loader.init()
    loader.install(["library"])
    package = importlib.import_module("modora.addons.library")

    assert package.CALLS == [("pre_init", True), ("post_init", 1)]
    loader.uninstall(["library"])
    assert package.CALLS[-1] == ("uninstall", 1)


def test_dependencies_and_dependents(make_loader, write_addon, table_names):
    write_addon("aa", {"depends": ["base"]}, {"__init__.py": MODEL.format(name="aa.thing")})
    write_addon("bb", {"depends": ["aa"]}, {"__init__.py": MODEL.format(name="bb.thing")})
    loader = make_loader()
    loader.init()
    registry = loader.install(["bb"])  # pulls aa in
    assert registry.modules == ("base", "aa", "web", "bb")
    assert {"aa_thing", "bb_thing"} <= table_names()
    registry = loader.uninstall(["aa"])  # takes bb with it
    assert registry.modules == ("base", "web")
    assert not {"aa_thing", "bb_thing"} & table_names()
    with pytest.raises(ModuleError, match="base module cannot be uninstalled"):
        loader.uninstall(["base"])
    with pytest.raises(ModuleError, match="'aa' is not installed"):
        loader.uninstall(["aa"])
    with pytest.raises(ModuleError, match="'zz' is not available"):
        loader.install(["zz"])


MODEL = """
from modora import fields, models


class Thing(models.Model):
    _name = "{name}"

    name = fields.Char()
"""


def test_auto_install(make_loader, write_addon):
    write_addon("left", {"depends": ["base"]})
    write_addon("right", {"depends": ["base"]})
    write_addon("bridge", {"depends": ["left", "right"], "auto_install": True})
    loader = make_loader()
    loader.init()
    assert loader.install(["left"]).modules == ("base", "left", "web")
    assert loader.install(["right"]).modules == ("base", "left", "right", "web", "bridge")


def test_not_installable(make_loader, write_addon):
    write_addon("frozen", {"installable": False})
    loader = make_loader()
    loader.init()
    with pytest.raises(ModuleError, match="'frozen' is not installable"):
        loader.install(["frozen"])


def test_upgrade_drops_removed_fields_and_models(
    make_loader, write_addon, table_names, column_names
):
    source = (
        MODEL.format(name="evo.thing")
        + "    size = fields.Integer()\n"
        + ("\n\nclass Gone(models.Model):\n    _name = 'evo.gone'\n")
    )
    write_addon("evo", {"depends": ["base"]}, {"__init__.py": source})
    loader = make_loader()
    loader.init()
    loader.install(["evo"])
    assert "size" in column_names("evo_thing")
    assert "evo_gone" in table_names()

    write_addon("evo", {"depends": ["base"], "version": "0.2.0"},
                {"__init__.py": MODEL.format(name="evo.thing") + "    weight = fields.Float()\n"})  # fmt: skip
    loader = make_loader()
    registry = loader.upgrade(["evo"])
    assert column_names("evo_thing") >= {"name", "weight"}
    assert "size" not in column_names("evo_thing")
    assert "evo_gone" not in table_names()
    assert loader.installed()["evo"].version == "0.2.0"
    with registry.environment() as env:
        assert not env["sys.model"].search([("name", "=", "evo.gone")])
        assert not env["sys.model.field"].search(
            [("model", "=", "evo.thing"), ("name", "=", "size")]
        )


def test_upgrade_installs_new_dependencies(make_loader, write_addon):
    write_addon("core_x", {"depends": ["base"]})
    write_addon("app_x", {"depends": ["base"]})
    loader = make_loader()
    loader.init()
    loader.install(["app_x"])
    write_addon("app_x", {"depends": ["core_x"], "version": "0.2.0"})
    loader = make_loader()
    assert loader.upgrade(["app_x"]).modules == ("base", "core_x", "web", "app_x")
    assert set(loader.installed()) == {"base", "core_x", "web", "app_x"}


def test_upgrade_keeps_what_dependents_change(make_loader, write_addon):
    """The module above changes a record of the one below: its data comes last again."""
    head = (
        "from modora.data import Record\nRECORDS = [Record({!r}, 'auth.group', {{'name': {!r}}})]"
    )
    write_addon("below", {"depends": ["base"], "data": ["data.py"]},
                {"data.py": head.format("group_one", "Below")})  # fmt: skip
    write_addon("above", {"depends": ["below"], "data": ["data.py"]},
                {"data.py": head.format("below.group_one", "Above")})  # fmt: skip
    loader = make_loader()
    loader.init()
    loader.install(["above"])
    registry = loader.upgrade(["below"])
    with registry.environment() as env:
        assert env.ref("below.group_one").name == "Above"


def test_registry_sequence_signals_other_processes(make_loader, write_addon):
    write_addon("sig", {"depends": ["base"]}, {"__init__.py": MODEL.format(name="sig.thing")})
    loader = make_loader()
    loader.init()
    registries = Registries(addons_path=[make_loader().addons["sig"].path.parent])
    first = registries.get(loader.database)
    assert registries.get(loader.database) is first  # unchanged: same registry
    assert "sig.thing" not in first
    other = make_loader()  # another process installs a module
    other.install(["sig"])
    with loader.database.cursor() as cr:
        assert read_sequence(cr) == first.sequence + 1
    second = registries.get(loader.database)
    assert second is not first
    assert "sig.thing" in second


def test_modules_for_another_modora_are_refused(make_loader, write_addon, caplog):
    write_addon("gadget", {"depends": ["base"], "modora": ">=99"})
    loader = make_loader()
    loader.init()
    with pytest.raises(ModuleError, match=r"module 'gadget' 0\.1\.0 needs Modora >=99"):
        loader.install(["gadget"])
    write_addon("gadget", {"depends": ["base"], "modora": ">=0.1"})
    make_loader().install(["gadget"])
    write_addon("gadget", {"depends": ["base"], "modora": "<0.1"})  # Modora was updated
    with pytest.raises(ModuleError, match=r"needs Modora <0\.1"):
        make_loader().upgrade()
    assert "gadget" in make_loader().registry().modules  # what runs goes on, with a warning
    assert any("needs Modora <0.1" in r.getMessage() for r in caplog.records)


GROWN = """
from modora import fields, models


class Thing(models.Model):
    _name = "sig.thing"

    name = fields.Char()
    size = fields.Integer()
"""


def test_a_server_older_than_the_database_stops_serving_it(make_loader, write_addon, addons_dir):
    """Of several servers, one is still on the old code when another has upgraded."""
    from modora.config import Config
    from modora.http import Server, StaticDatabases

    model = {"__init__.py": MODEL.format(name="sig.thing")}
    write_addon("sig", {"depends": ["base"], "version": "1.9.0"}, model)
    old = make_loader()
    old.init(["sig"])
    registries = Registries(addons_path=[addons_dir])
    server = Server(
        Config.load({"addons_path": [str(addons_dir)]}, environ={}),
        databases=StaticDatabases({"db": old.database}, default="db"), registries=registries,
    )  # fmt: skip
    client = TestClient(server.app())
    assert client.get("/web/ready").status_code == 200
    with old.database.cursor() as cr:  # what an upgrade by newer code leaves
        cr.execute(sql("UPDATE sys_module SET version = '1.10.0' WHERE name = 'sig'"))
        _bump_sequence(cr)
    with pytest.raises(DatabaseNewer, match=r"newer code \(sig 1\.10\.0, here 1\.9\.0\)"):
        old.registry()
    response = client.get("/web/ready")
    assert response.status_code == 503
    assert "is newer than the server" in response.json()["error"]["message"]


def test_a_database_older_than_the_code_waits_for_its_upgrade(
    make_loader, write_addon, addons_dir, tmp_path, caplog
):
    from modora.config import Config
    from modora.http import Server, StaticDatabases
    from modora.jobs import JobRunner

    write_addon("sig", {"depends": ["base"]}, {"__init__.py": MODEL.format(name="sig.thing")})
    make_loader().init(["sig"])
    write_addon("sig", {"depends": ["base"]}, {"__init__.py": GROWN})  # new code is deployed
    loader = make_loader()
    with pytest.raises(DatabaseOutdated, match=r"sig_thing\.size.*modora module upgrade"):
        loader.registry()
    registries = Registries(addons_path=[addons_dir], data_dir=tmp_path / "data")
    config = Config.load({"addons_path": [str(addons_dir)]}, environ={})
    databases = StaticDatabases({"db": loader.database}, default="db")
    client = TestClient(Server(config, databases=databases, registries=registries).app())
    for _ in range(2):
        for path in ("/web/ready", "/web/session/info", "/web"):
            response = client.get(path)
            assert response.status_code == 503, path
            error = response.json()["error"]
            assert error["type"] == "ServiceUnavailable"
            assert "modora module upgrade" in error["message"]
            assert "sig_thing" not in error["message"]  # details are for the log
    assert client.get("/web/health").json()["status"] == "ok"
    page = client.get("/web", headers={"Accept": "text/html"})
    assert page.status_code == 503
    assert page.headers["content-type"].startswith("text/plain")
    runner = JobRunner(registries, [loader.database])
    runner._follow_targets()
    (served,) = runner._served.values()
    served.running, served.ready = 1, True
    assert runner._work_on(served) is False  # jobs wait too
    assert not served.ready
    served.listener.close()
    lines = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(lines) == 1  # not one per request
    assert "sig_thing.size" in lines[0].getMessage()

    make_loader().upgrade()  # by another process: the server follows
    assert client.get("/web/ready").json() == {"status": "ok"}
    assert "size" in registries.get(loader.database)["sig.thing"]._fields


SIGNAL_ADDON = """
from modora import fields, models
from modora.http import Controller, route


class Thing(models.Model):
    _name = "sig.thing"

    name = fields.Char()


class Ping(Controller):
    @route("/sig/ping", type="http", auth="public")
    def ping(self):
        return "pong"
"""


def _http_server(loader, addons_dir, tmp_path):
    from modora.config import Config
    from modora.http.server import Server, StaticDatabases

    config = Config.load(
        {"addons_path": [str(addons_dir)], "data_dir": str(tmp_path / "data")}, environ={}
    )
    server = Server(
        config,
        databases=StaticDatabases({"db": loader.database}, default="db"),
        registries=Registries(addons_path=[addons_dir], data_dir=tmp_path / "data"),
    )
    client = TestClient(server.app())
    with loader.registry().environment() as env:
        env.ref("base.user_admin").write({"password": "admin-pw"})
    info = client.post("/web/session/login", json={"login": "admin", "password": "admin-pw"})
    client.headers["X-CSRF-Token"] = info.json()["csrf_token"]
    return server, client


def test_requests_follow_modules_installed_by_other_processes(
    make_loader, write_addon, addons_dir, tmp_path
):
    write_addon(
        "sig",
        {"depends": ["base"], "data": ["sys.access.csv"]},
        {"__init__.py": SIGNAL_ADDON,
         "sys.access.csv": "id,name,model,group_id,operations,domain\naccess_thing,Things,sig.thing,,r,\n"},
    )  # fmt: skip
    loader = make_loader()
    loader.init()
    server, client = _http_server(loader, addons_dir, tmp_path)
    count = {"args": [[]]}
    assert client.post("/rpc/sig.thing/search_count", json=count).status_code == 404
    assert client.get("/sig/ping").status_code == 404
    built = server.registries.peek(loader.database)

    make_loader().install(["sig"])  # another process

    # the request finds the new sequence in its own transaction and is served on a rebuilt
    # registry; a path only the new module serves is checked before routing gives up
    response = client.post("/rpc/sig.thing/search_count", json=count)
    assert response.status_code == 200, response.text
    assert response.json() == 0
    assert server.registries.peek(loader.database) is not built
    assert client.get("/sig/ping").text == "pong"


def test_a_request_runs_one_transaction(
    make_loader, write_addon, addons_dir, tmp_path, monkeypatch
):
    from modora.db import Database

    loader = make_loader()
    loader.init()
    _server, client = _http_server(loader, addons_dir, tmp_path)
    client.post("/rpc/auth.user/search_count", json={"args": [[]]})  # registries built
    opened = []
    original = Database.cursor
    monkeypatch.setattr(
        Database, "cursor", lambda self, **kw: opened.append(1) or original(self, **kw)
    )
    assert client.post("/rpc/auth.user/search_count", json={"args": [[]]}).status_code == 200
    assert len(opened) == 1  # the registry sequence is read in the request's transaction


def test_install_failure_rolls_back(make_loader, write_addon):
    write_addon(
        "broken",
        {"depends": ["base"], "data": ["data.py"]},
        {"__init__.py": MODEL.format(name="broken.thing"),
         "data.py": "from modora.data import record\nRECORDS = [record('x', 'broken.nope')]\n"},
    )  # fmt: skip
    loader = make_loader()
    loader.init()
    with pytest.raises(Exception, match=r"unknown model 'broken\.nope'"):
        loader.install(["broken"])
    assert set(loader.installed()) == {"base", "web"}
