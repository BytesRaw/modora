# SPDX-License-Identifier: Apache-2.0
"""HTTP test fixtures: two databases served by one :class:`Server`, with test addons.

* ``one``: ``base`` (demo data) + ``webshop``;
* ``two``: the same + ``webshop_ext``, which extends a ``webshop`` controller.

``client`` is a Starlette test client on that server (``X-Modora-Database: one`` by default);
``login(client, "demo", "demo")`` opens a session and returns the session info.
"""

from __future__ import annotations

import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

import modora.addons
from modora.config import Config
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.modules.discovery import forget_addons
from modora.orm import Registry

ADMIN_PASSWORD = "admin-secret"

WEBSHOP = {
    "__manifest__.py": """\
        {"name": "Web shop", "version": "0.1.0", "depends": ["base"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import controllers, models\n",
    "models.py": """\
        from modora import api, fields, models


        class WebOrder(models.Model):
            _name = "web.order"
            _description = "Web Order"
            _order = "id"

            name = fields.Char(required=True)
            state = fields.Selection(
                [("draft", "Draft"), ("done", "Done")], default="draft", required=True
            )
            amount = fields.Float(digits=(16, 2))
            ratio = fields.Float()
            quantity = fields.Integer()
            paid = fields.Boolean()
            date = fields.Date()
            deadline = fields.Datetime()
            notes = fields.Text()
            data = fields.Json()
            partner_id = fields.Many2one("auth.user", ondelete="set null")
            line_ids = fields.One2many("web.order.line", "order_id")
            document = fields.Binary(attachment=True)
            raw = fields.Binary()
            secret = fields.Char(groups="base.group_admin")
            total = fields.Float(compute="_compute_total", store=True)
            label = fields.Char(compute="_compute_label")

            @api.depends("line_ids.subtotal")
            def _compute_total(self):
                for order in self:
                    order.total = sum(order.line_ids.mapped("subtotal"))

            @api.depends("name", "state")
            def _compute_label(self):
                for order in self:
                    order.label = f"{order.name} ({order.state})"

            @api.onchange("quantity")
            def _onchange_quantity(self):
                if self.quantity and self.quantity > 100:
                    self.notes = "bulk"
                    return {"warning": {"title": "Bulk", "message": "Large quantity"}}

            @api.batch_action("Mark as done", icon="check", confirm="Done?", sequence=1)
            def action_done(self):
                self.write({"state": "done"})
                return True

            @api.batch_action("Audit", groups="base.group_admin", access="read")
            def action_audit(self):
                return len(self)

            def find_drafts(self):
                return self.search([("state", "=", "draft")])

            @api.automatable
            def receive_order(self, payload):
                return self.create({"name": payload["name"], "quantity": payload.get("qty", 1)})

            @api.private
            def hidden(self):
                return "hidden"

            def _internal(self):
                return "internal"


        class WebOrderLine(models.Model):
            _name = "web.order.line"
            _description = "Web Order Line"
            _order = "sequence, id"

            order_id = fields.Many2one("web.order", required=True, ondelete="cascade")
            sequence = fields.Integer(default=10)
            product = fields.Char(required=True)
            price = fields.Float()
            subtotal = fields.Float(compute="_compute_subtotal", store=True)

            @api.depends("price")
            def _compute_subtotal(self):
                for line in self:
                    line.subtotal = line.price
    """,
    "controllers.py": """\
        import threading

        from modora.db.errors import SerializationFailure
        from modora.exceptions import UserError
        from modora.http import Controller, request, route

        ATTEMPTS = {}
        SERVICE = {"answers": threading.Event(), "waiting": 0, "lock": threading.Lock()}


        class Shop(Controller):
            @route("/shop/hello/{name}", type="json", auth="public", methods=["GET"])
            def hello(self, name, greeting="Hello"):
                return {"text": f"{greeting} {name}", "uid": request.uid}

            @route("/shop/orders", type="json", auth="user")
            def orders(self, state="draft"):
                return request.env["web.order"].search_read([("state", "=", state)], ["name"])

            @route("/shop/page", type="http", auth="public", methods=["GET", "POST"])
            def page(self, x="1"):
                return f"<p>{x}</p>"

            @route("/shop/fail", type="json", auth="user")
            def fail(self, name):
                request.env["web.order"].create({"name": name})
                raise UserError("Rolled back")

            @route("/shop/retry", type="json", auth="user")
            def retry(self, key, failures=1):
                ATTEMPTS[key] = ATTEMPTS.get(key, 0) + 1
                request.env["web.order"].create({"name": f"{key}-{ATTEMPTS[key]}"})
                if ATTEMPTS[key] <= failures:
                    raise SerializationFailure("concurrent update")
                return ATTEMPTS[key]

            @route("/shop/service", type="json", auth="user")
            def service(self, name, conflict=False):
                order = request.env["web.order"].create({"name": name})
                with request.env.cr.outside():
                    with SERVICE["lock"]:
                        SERVICE["waiting"] += 1
                    answered = SERVICE["answers"].wait(20)
                    with SERVICE["lock"]:
                        SERVICE["waiting"] -= 1
                order.notes = f"answered: {answered}"
                if conflict:
                    raise SerializationFailure("concurrent update")
                return order.id

            @route("/shop/bearer", type="json", auth="bearer", methods=["GET"])
            def bearer(self):
                return request.uid

            @route("/shop/nocsrf", type="json", auth="user", csrf=False)
            def nocsrf(self):
                return "ok"

            @route("/shop/crash", type="json", auth="public", methods=["GET"])
            def crash(self):
                raise RuntimeError("boom")
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_order_user,Orders,web.order,base.group_user,crud,
        access_line_user,Order lines,web.order.line,base.group_user,crud,
    """,
    # a prebuilt widget module, loaded by the web client (ARCHITECTURE §10)
    "static/dist/webshop.js": """\
        import { registry } from "@modora/web";
        registry.fields.add("shop_stars", () => null);
    """,
    "static/src/notes.txt": "not served from dist\n",
}

WEBSHOP_EXT = {
    "__manifest__.py": """\
        {"name": "Web shop extension", "version": "0.1.0", "depends": ["webshop"]}
    """,
    "__init__.py": "from . import controllers\n",
    "controllers.py": """\
        from modora.addons.webshop.controllers import Shop
        from modora.http import route


        class ShopExtended(Shop):
            def hello(self, name, greeting="Hello"):
                result = super().hello(name, greeting)
                result["extended"] = True
                return result

            @route(methods=["GET", "POST"])
            def bearer(self):
                return super().bearer()

            @route("/shop/added", type="json", auth="public", methods=["GET"])
            def added(self):
                return "added"
    """,
}


def write_addon(folder: Path, name: str, files: dict[str, str]) -> None:
    for relative, content in files.items():
        target = folder / name / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")


@pytest.fixture(scope="session")
def http_addons(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    folder = tmp_path_factory.mktemp("http_addons")
    write_addon(folder, "webshop", WEBSHOP)
    write_addon(folder, "webshop_ext", WEBSHOP_EXT)
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["webshop", "webshop_ext"])


def _prepare(registry: Registry) -> None:
    with registry.environment() as env:
        env.ref("base.user_admin").write({"password": ADMIN_PASSWORD})


@pytest.fixture(scope="module")
def databases(install_modules, http_addons) -> Iterator[dict[str, Registry]]:
    with (
        install_modules("webshop", with_demo=True, addons_path=[http_addons]) as one,
        install_modules("webshop_ext", with_demo=True, addons_path=[http_addons]) as two,
    ):
        _prepare(one)
        _prepare(two)
        for registry in (one, two):
            # the server reads the last seconds again: not what the installation told the users
            with registry.environment() as env:
                env["sys.bus"].search([]).unlink()
        yield {"one": one, "two": two}


@pytest.fixture(scope="module")
def server(databases, http_addons, tmp_path_factory) -> Iterator[Server]:
    data_dir = databases["one"].data_dir
    config = Config.load({"addons_path": [str(http_addons)], "data_dir": str(data_dir)}, environ={})
    catalogue = StaticDatabases({name: r.database for name, r in databases.items()}, default="")
    registries = Registries(addons_path=[http_addons], data_dir=data_dir)
    yield Server(config, databases=catalogue, registries=registries)
    registries.close()


@pytest.fixture
def client(server: Server) -> Iterator[TestClient]:
    with TestClient(server.app(), headers={"X-Modora-Database": "one"}) as test_client:
        yield test_client


@pytest.fixture
def env(databases):
    """Superuser environment on database ``one`` that commits at the end of the test."""
    with databases["one"].environment() as environment:
        yield environment


@pytest.fixture
def api_key(databases) -> Callable[..., str]:
    """``api_key("admin")``: a new API key of a user of database ``one``."""

    def make(login: str = "admin", db: str = "one", **values: Any) -> str:
        with databases[db].environment() as env:
            user = env["auth.user"].with_context(active_test=False).search([("login", "=", login)])
            return env["sys.api_key"]._generate(user.id, f"test key of {login}", **values)

    return make


@pytest.fixture
def login() -> Callable[..., dict[str, Any]]:
    """``login(client, "demo", "demo")``: open a session; later requests of ``client`` send
    its cookie and CSRF token. Returns the session info."""

    def do_login(client: TestClient, login: str = "demo", password: str = "demo") -> Any:
        response = client.post("/web/session/login", json={"login": login, "password": password})
        assert response.status_code == 200, response.text
        info = response.json()
        client.headers["X-CSRF-Token"] = info["csrf_token"]
        return info

    return do_login


@pytest.fixture
def rpc() -> Callable[..., Any]:
    """``rpc(client, "web.order", "search_read", kwargs={...})``: the result (status 200)."""

    def call(client: TestClient, model: str, method: str, **body: Any) -> Any:
        response = client.post(f"/rpc/{model}/{method}", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    return call
