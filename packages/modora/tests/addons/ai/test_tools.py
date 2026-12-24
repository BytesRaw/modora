# SPDX-License-Identifier: Apache-2.0
"""P12.5: fields marked ``ai=False``, methods marked ``@api.tool``, the models each company
lets Ora use, and the text of documents (extracted once per content)."""

from __future__ import annotations

import base64
import textwrap
from pathlib import Path

import pytest

import modora.addons
from modora.addons.ai.agent import Agent
from modora.addons.ai.models.chat import IMAGE_TOOLS
from modora.addons.ai.models.document import extract_text
from modora.addons.ai.tools import preview_images
from modora.ai import Document, Image
from modora.exceptions import AccessError, UserError
from modora.http import BadRequest
from modora.modules.discovery import forget_addons
from modora.orm import Environment
from modora.tests import assert_query_count, make_pdf, make_png

ADDON = {
    "__manifest__.py": """\
        {"name": "AI tools test", "version": "0.1.0", "depends": ["ai"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": '''\
        from modora import fields, models
        from modora.orm import api


        class Employee(models.Model):
            _name = "aitest.employee"
            _description = "Employee"

            name = fields.Char(required=True)
            title = fields.Char()
            salary = fields.Float(ai=False)
            manager_id = fields.Many2one("aitest.employee", string="Manager")
            photo = fields.Binary(attachment=True)

            @api.tool(confirm=True)
            def promote(self, title: str, raise_percent: int = 0) -> bool:
                """Give the employees a new title."""
                self.write({"title": title})
                return True

            @api.model
            @api.tool()
            def headcount(self, title: str | None = None) -> int:
                """Count the employees, optionally those with a title."""
                return self.search_count([("title", "=", title)] if title else [])

            @api.private
            @api.tool()
            def fire_everyone(self) -> None:
                """Never offered: private."""
    ''',
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_employee,Employees,aitest.employee,base.group_user,crud,
    """,
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("ai_tools_addons")
    for relative, content in ADDON.items():
        target = folder / "aitest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["aitest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("aitest", "contact", with_demo=True, addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    for key in [k for k in registry.cache if k.startswith("ai.")]:
        del registry.cache[key]
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.rollback()
        cr.close()


@pytest.fixture
def staff(env):
    boss = env["aitest.employee"].create({"name": "Bo", "title": "CEO", "salary": 9000})
    ann = env["aitest.employee"].create(
        {"name": "Ann", "title": "Clerk", "salary": 3000, "manager_id": boss.id}
    )
    return boss, ann


def _demo(env):
    return env(user=env.ref("base.user_demo").id, su=False)


def _tools(env):
    return {tool.name: tool for tool in env["ai.toolbox"]._tools()}


def test_fields_marked_ai_false_never_reach_the_model(env, staff):
    demo = _demo(env)
    tools = _tools(demo)
    _boss, ann = staff
    described = tools["describe_model"].run(demo, {"model": "aitest.employee"})
    assert "salary" not in described["fields"] and "title" in described["fields"]
    row = tools["read_record"].run(demo, {"model": "aitest.employee", "id": ann.id})
    assert "salary" not in row and row["manager_id"]["display_name"] == "Bo"
    model = {"model": "aitest.employee"}
    for tool, arguments in [
        ("search_records", {**model, "fields": ["salary"]}),
        ("search_records", {**model, "domain": [["salary", ">", 5000]]}),
        ("search_records", {**model, "domain": [["manager_id.salary", ">", 5000]]}),
        ("search_records", {**model, "domain": [["manager_id", "any", [["salary", ">", 1]]]]}),
        ("search_records", {**model, "order": "salary desc"}),
        ("group_records", {**model, "groupby": ["salary"]}),
        ("group_records", {**model, "groupby": ["title"], "aggregates": ["salary:sum"]}),
        ("read_record", {**model, "id": ann.id, "fields": ["salary"]}),
        ("update_records", {**model, "ids": [ann.id], "values": {"salary": 1}}),
        ("create_record", {**model, "values": {"name": "Eve", "salary": 1}}),
    ]:
        with pytest.raises(AccessError, match="not available to the assistant"):
            tools[tool].run(demo, arguments)
    # the rest works
    found = tools["search_records"].run(demo, {**model, "domain": [["title", "=", "Clerk"]],
                                               "fields": ["name", "manager_id"]})  # fmt: skip
    assert found["length"] == 1 and found["records"][0]["manager_id"]["display_name"] == "Bo"
    groups = tools["group_records"].run(demo, {**model, "groupby": ["title"]})
    assert {g["title"]: g["__count"] for g in groups["groups"]} == {"CEO": 1, "Clerk": 1}


def test_methods_marked_as_tools(env, staff):
    demo = _demo(env)
    tools = _tools(demo)
    promote, headcount = tools["aitest_employee_promote"], tools["aitest_employee_headcount"]
    assert "aitest_employee_fire_everyone" not in tools
    assert promote.confirm and not headcount.confirm
    assert promote.description == "Give the employees a new title."
    assert promote.parameters["required"] == ["ids", "title"]
    assert promote.parameters["properties"]["raise_percent"] == {"type": "integer", "default": 0}
    assert "ids" not in headcount.parameters["properties"]
    assert headcount.run(demo, {"title": "Clerk"}) == 1
    with pytest.raises(UserError, match="Invalid arguments"):
        promote.run(demo, {"ids": [staff[1].id], "title": 42})
    preview = promote.preview(demo, {"ids": [staff[1].id], "title": "Lead"})
    assert (
        preview == "Employee: Give the employees a new title. on Ann (title=Lead, raise_percent=0)"
    )


def test_lists_written_as_text_are_understood(env):
    demo = _demo(env)
    tool = _tools(demo)["search_records"]
    name = demo.user.login
    plain = tool.run(demo, {"model": "auth.user", "domain": [["login", "=", name]],
                             "fields": ["login"]})  # fmt: skip
    assert plain["length"] == 1
    for domain in (
        f'[["login", "=", "{name}"]]',  # the whole domain as text
        [f'["login", "=", "{name}"]'],  # its condition
        [f'["login", "=", "{name}"], ["active", "=", true]'],  # several in one
        ["|", f"['login', '=', '{name}']", '["login", "=", "nobody"]'],
    ):
        arguments = {"model": "auth.user", "domain": domain, "fields": "['login']"}
        assert tool.run(demo, arguments) == plain
        assert arguments["domain"] is domain  # what is logged stays what was sent
    with pytest.raises(AccessError):  # and checked like any other
        tool.run(demo, {"model": "auth.user", "domain": ['["password_hash", "=", "x"]']})
    with pytest.raises(BadRequest, match="invalid domain"):
        tool.run(demo, {"model": "auth.user", "domain": ["[__import__('os').getcwd()]"]})


def test_a_deleted_chat_is_gone_and_another_persons_is_refused(env):
    demo = _demo(env)
    chat = demo["ai.chat"].create({})
    assert chat.load_chat()["id"] == chat.id
    other = env["ai.chat"].create({"user_id": env.user.id})
    with pytest.raises(AccessError):
        demo["ai.chat"].browse(other.id).load_chat()
    gone = chat.id
    chat.unlink()
    assert demo["ai.chat"].browse(gone).load_chat() is None


def test_a_tool_method_runs_after_approval(env, staff):
    _boss, ann = staff
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake", "fake_script": [
        {"tool": "aitest_employee_headcount", "arguments": {"title": "Clerk"}},
        {"tool": "aitest_employee_promote", "arguments": {"ids": [ann.id], "title": "Lead"}},
        "Ann is now a lead.",
    ]})  # fmt: skip
    llm = env["ai.llm"].create({"name": "Scripted", "model_id": "fake-1", "kind": "fake",
                                "provider_id": provider.id})  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    demo = _demo(env)
    run_id = demo["ai.chat"].create({}).send("Promote our clerk")["run_id"]
    agent = Agent(env.registry, demo.uid, {}, run_id, cursor=env.cr)
    assert agent.run() == "waiting"
    assert ann.title == "Clerk"
    action = env["ai.action"].search([("run_id", "=", run_id)])
    action.with_user(demo.uid).approve()
    assert Agent(env.registry, demo.uid, {}, run_id, cursor=env.cr).run() == "done"
    assert ann.title == "Lead"
    [headcount] = provider._client().requests[1].messages[-1].tool_results
    assert headcount.content == "1"


def test_each_company_chooses_its_models(env):
    other = env["org.company"].create({"name": "Other Co"})
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake",
                                          "fake_script": ["hi"]})  # fmt: skip
    llm = env["ai.llm"].create({"name": "Elsewhere", "model_id": "fake-2", "kind": "fake",
                                "provider_id": provider.id, "company_ids": [other.id]})  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    demo = _demo(env)
    with pytest.raises(UserError, match="Ora is not set up yet"):
        demo["ai.llm"]._for_purpose("agent")
    chat = demo["ai.chat"].create({"llm_id": llm.id})
    with pytest.raises(UserError, match="not one of the models My Company lets Ora use"):
        chat.send("hello")
    llm.company_ids = [env.company.id]
    assert demo["ai.llm"]._for_purpose("agent") == llm


def test_document_texts_are_kept_by_checksum(env):
    pdf = make_pdf("Invoice 7", "Total due: 120 EUR")
    csv = b"product;quantity\nchair;4\n"
    files = env["sys.attachment"].create([
        {"name": "a.pdf", "mimetype": "application/pdf", "content": pdf},
        {"name": "copy.pdf", "mimetype": "application/pdf", "content": pdf},
        {"name": "stock.csv", "mimetype": "text/csv", "content": csv},
        {"name": "dot.png", "mimetype": "image/png", "content": base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")},
    ])  # fmt: skip
    parts = env["ai.document"]._parts(files)
    assert [type(p) for p in parts] == [Document, Document, Document, Image]
    assert "Total due: 120 EUR" in parts[0].text and parts[0].text == parts[1].text
    assert parts[2].text == "product\tquantity\nchair\t4"
    assert len(env["ai.document"].search([])) == 2  # one per content: the PDF and the CSV
    with assert_query_count(env, 1):  # known contents: one query for all their texts
        env["ai.document"]._texts([(f.checksum, b"", f.mimetype, f.name) for f in files[:3]])
    files[2].unlink()
    env.flush_all()
    assert env["ai.document"]._gc() == 1


def test_damaged_files_have_no_text():
    assert extract_text(b"%PDF-1.4 broken", "application/pdf") == ""
    assert extract_text(b"\x00\x01", "application/octet-stream") == ""
    assert extract_text("Grüße".encode(), "text/plain") == "Grüße"


GIF_1PX = "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"


def test_images_are_shown_not_their_bytes(env, staff):
    demo = _demo(env)
    tools = _tools(demo)
    _boss, ann = staff
    png = base64.b64encode(make_png(32, 24)).decode()
    arguments = {"model": "aitest.employee", "ids": [ann.id], "values": {"photo": png}}
    summary = tools["update_records"].preview(demo, arguments)
    assert (
        summary == "Change 1 Employee record(s):\nAnn: Photo: (empty) → PNG image, 32x24 px, "
        f"{len(make_png(32, 24))} bytes"
    )
    assert png not in summary
    [image] = preview_images(demo, arguments)
    assert image == {"label": "Photo", "src": f"data:image/png;base64,{png}"}
    assert {"create_record", "update_records"} == IMAGE_TOOLS
    tools["update_records"].run(demo, arguments)
    assert ann.photo == make_png(32, 24)
    # the old value is described too
    other = base64.b64encode(make_png(64, 64)).decode()
    again = {**arguments, "values": {"photo": other}}
    assert "Photo: PNG image, 32x24 px" in tools["update_records"].preview(demo, again)


def test_made_up_placeholder_images_are_refused(env, staff):
    demo = _demo(env)
    tools = _tools(demo)
    _boss, ann = staff
    for name in ("update_records", "create_record"):
        values = (
            {"photo": GIF_1PX} if name == "update_records" else {"name": "Eve", "photo": GIF_1PX}
        )
        arguments = {"model": "aitest.employee", "ids": [ann.id], "values": values}
        with pytest.raises(UserError, match="1x1 px placeholder, not a real image"):
            tools[name].preview(demo, arguments)
        with pytest.raises(UserError, match="placeholder"):
            tools[name].run(demo, arguments)
        assert preview_images(demo, arguments) == []
    bad = {"model": "aitest.employee", "ids": [ann.id], "values": {"photo": "not base64!"}}
    with pytest.raises(UserError, match="not valid base64"):
        tools["update_records"].preview(demo, bad)


def test_an_attached_file_sets_an_image(env, staff):
    demo = _demo(env)
    tools = _tools(demo)
    _boss, ann = staff
    content = make_png(48, 48)
    attachment = demo["sys.attachment"].create({
        "name": "ann.png", "res_model": "aitest.employee", "res_id": ann.id, "content": content,
    })  # fmt: skip
    arguments = {"model": "aitest.employee", "ids": [ann.id],
                 "values": {"photo": {"attachment_id": attachment.id}}}  # fmt: skip
    assert "PNG image, 48x48 px" in tools["update_records"].preview(demo, arguments)
    assert preview_images(demo, arguments)[0]["src"].startswith("data:image/png;base64,")
    tools["update_records"].run(demo, arguments)
    assert ann.photo == content
