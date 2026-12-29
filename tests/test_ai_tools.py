# SPDX-License-Identifier: Apache-2.0
"""PLAN P12.5: Ora's tools on the ``shop`` app.

* As a plain user (``mallory``) every tool is refused what the adversarial suite of P12.1
  refuses through RPC: unreadable and unwritable models, other users' records, hidden fields
  (read, searched, sorted, grouped, through relations), attachments of unreadable records.
* Ora answers a question from a PDF attached to an order (scripted model).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from modora.addons.ai.agent import Agent
from modora.data import Command
from modora.exceptions import AccessError, UserError
from modora.http.errors import NotFound
from modora.orm import Environment, Registry
from modora.tests import make_pdf

REFUSED = (UserError, NotFound)  # AccessError is a UserError
TEXT = "Delivery promised for 14 March 2027 by truck"


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules("shop", "ai", with_demo=True) as registry:
        with registry.environment() as env:
            _prepare(env)
        yield registry


def _prepare(env: Environment) -> None:
    shop_user = env.ref("shop.group_shop_user")
    clerk = env["auth.user"].create({"name": "Clerk", "login": "clerk",
                                     "group_ids": [Command.set([shop_user.id])]})  # fmt: skip
    env["auth.user"].create({"name": "Mallory", "login": "mallory",
                             "group_ids": [Command.set([env.ref("base.group_user").id])]})  # fmt: skip
    as_clerk = env(user=clerk.id, su=False)
    order = as_clerk["shop.order"].create(
        {"customer_id": env["contact.contact"].search([], limit=1).id, "note": "Clerk's order"}
    )
    as_clerk["sys.attachment"].create({
        "name": "delivery.pdf", "res_model": "shop.order", "res_id": order.id,
        "mimetype": "application/pdf", "content": make_pdf("Order confirmation", TEXT),
    })  # fmt: skip


@pytest.fixture
def env(registry) -> Iterator[Environment]:
    for key in [k for k in registry.cache if k.startswith("ai.provider:")]:
        del registry.cache[key]
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.rollback()
        cr.close()


def _as(env: Environment, login: str) -> Environment:
    return env(user=env["auth.user"].search([("login", "=", login)]).id, su=False)


def _tools(env: Environment) -> dict:
    return {tool.name: tool for tool in env["ai.toolbox"]._tools()}


def _refused(tool, env, arguments) -> None:
    with env.cr.savepoint(), pytest.raises(REFUSED):
        tool.run(env, arguments)


def _concrete(env: Environment) -> list[str]:
    return sorted(name for name, cls in env.registry.models.items()
                  if not cls._abstract and not cls._transient)  # fmt: skip


def _a_column(env: Environment, model: str) -> str | None:
    for name, field in env.registry[model]._fields.items():
        usable = field.column and not field.private and not field.groups
        if usable and field.type != "binary" and name != "id":
            return name
    return None


def test_read_tools_refuse_unreadable_models(env):
    mallory = _as(env, "mallory")
    tools = _tools(mallory)
    denied = [m for m in _concrete(env) if not mallory[m]._access_info("read")[0]]
    assert {"shop.order", "sys.config", "ai.provider"} <= set(denied)
    listed = {row["model"] for row in tools["list_models"].run(mallory, {})}
    assert not listed & set(denied) and "contact.contact" in listed
    for model in denied:
        record = env[model].with_context(active_test=False).search([], limit=1)
        record_id = record.id or 1
        column = _a_column(env, model)
        _refused(tools["describe_model"], mallory, {"model": model})
        _refused(tools["search_records"], mallory, {"model": model})
        _refused(tools["find_records"], mallory, {"model": model, "name": "a"})
        _refused(tools["read_record"], mallory, {"model": model, "id": record_id})
        _refused(tools["list_attachments"], mallory, {"model": model, "id": record_id})
        _refused(tools["open_record"], mallory, {"model": model, "id": record_id})
        if column:
            _refused(tools["group_records"], mallory, {"model": model, "groupby": [column]})


def test_change_tools_refuse_what_the_user_may_not_change(env):
    mallory = _as(env, "mallory")
    tools = _tools(mallory)
    for operation, tool_name, arguments in [
        ("create", "create_record", lambda model, ids: {"model": model, "values": {"name": "x"}}),
        (
            "write",
            "update_records",
            lambda model, ids: {"model": model, "ids": ids, "values": {"name": "x"}},
        ),
        ("unlink", "delete_records", lambda model, ids: {"model": model, "ids": ids}),
    ]:
        tool = tools[tool_name]
        assert tool.confirm  # never run without the user's approval
        denied = [m for m in _concrete(env) if not mallory[m]._access_info(operation)[0]]
        assert "sys.config" in denied and "shop.order" in denied
        for model in denied:
            record = env[model].with_context(active_test=False).search([], limit=1)
            values = arguments(model, [record.id or 1])
            with env.cr.savepoint(), pytest.raises(REFUSED):
                tool.preview(mallory, values)
            _refused(tool, mallory, values)  # even if it were approved


def test_hidden_fields_never_reach_the_model(env):
    mallory = _as(env, "mallory")
    tools = _tools(mallory)
    hidden = []
    for model in _concrete(env):
        if not mallory[model]._access_info("read")[0]:
            continue
        for name, field in env.registry[model]._fields.items():
            if field.private or (field.groups and not mallory[model]._user_in_groups(field.groups)):
                hidden.append((model, name))
    assert ("auth.user", "password_hash") in hidden
    for model, name in hidden:
        record_id = env[model].search([], limit=1).id or 1
        for arguments in (
            {"model": model, "fields": [name]},
            {"model": model, "domain": [[name, "!=", False]]},
            {"model": model, "order": f"{name} desc"},
        ):
            _refused(tools["search_records"], mallory, arguments)
        _refused(tools["read_record"], mallory, {"model": model, "id": record_id,
                                                  "fields": [name]})  # fmt: skip
        _refused(tools["group_records"], mallory, {"model": model, "groupby": [name]})
        _refused(tools["group_records"], mallory, {"model": model, "groupby": ["id"],
                                                    "aggregates": [f"{name}:max"]})  # fmt: skip
        described = tools["describe_model"].run(mallory, {"model": model})
        assert name not in described["fields"]
        if record := mallory[model].search([], limit=1):
            try:
                with env.cr.savepoint():
                    row = tools["read_record"].run(mallory, {"model": model, "id": record.id})
            except AccessError:  # it names a record she may not see (the order of a line)
                continue
            assert name not in row
    # through a relation
    _refused(
        tools["search_records"],
        mallory,
        {"model": "contact.contact", "domain": [["create_uid.password_hash", "!=", False]]},
    )


def test_other_users_records_and_their_files_stay_hidden(env):
    mallory = _as(env, "mallory")
    tools = _tools(mallory)
    order = env["shop.order"].search([("note", "=", "Clerk's order")])
    attachment = env["sys.attachment"].search([("res_model", "=", "shop.order"),
                                               ("res_id", "=", order.id)])  # fmt: skip
    _refused(tools["list_attachments"], mallory, {"model": "shop.order", "id": order.id})
    _refused(tools["read_attachment"], mallory, {"id": attachment.id})
    assert not env["ai.document"].search([])  # nothing was read for the attacker


def _scripted(env: Environment, *steps, pdf: bool = False):
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake",
                                          "fake_script": list(steps)})  # fmt: skip
    llm = env["ai.llm"].create({"name": "Scripted", "model_id": "fake-1", "kind": "fake",
                                "provider_id": provider.id, "supports_pdf": pdf})  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    return provider


def test_ora_answers_from_a_pdf_attached_to_an_order(env):
    clerk = _as(env, "clerk")
    order = env["shop.order"].search([("note", "=", "Clerk's order")])
    attachment = env["sys.attachment"].search([("res_model", "=", "shop.order"),
                                               ("res_id", "=", order.id)])  # fmt: skip
    provider = _scripted(
        env,
        {"tool": "list_attachments", "arguments": {"model": "shop.order", "id": order.id}},
        {"tool": "read_attachment", "arguments": {"id": attachment.id}},
        "The delivery is promised for 14 March 2027, by truck.",
    )
    chat = clerk["ai.chat"].create({})
    run_id = chat.send(f"When is the delivery of {order.name}?")["run_id"]
    assert Agent(env.registry, clerk.uid, {}, run_id, cursor=env.cr).run() == "done"
    chat.invalidate_recordset()
    assert chat.message_ids[-1].content == "The delivery is promised for 14 March 2027, by truck."
    requests = provider._client().requests
    assert "delivery.pdf" in requests[1].messages[-1].tool_results[0].content
    assert TEXT in requests[2].messages[-1].tool_results[0].content  # the PDF's text
    # the text is read once, then kept by checksum
    [document] = env["ai.document"].search([])
    assert document.checksum == attachment.checksum and TEXT in document.text


def test_a_pdf_sent_with_a_question(env):
    clerk = _as(env, "clerk")
    order = env["shop.order"].search([("note", "=", "Clerk's order")])
    attachment = env["sys.attachment"].search([("res_model", "=", "shop.order"),
                                               ("res_id", "=", order.id)])  # fmt: skip
    for pdf in (True, False):
        provider = _scripted(env, "Noted.", pdf=pdf)
        chat = clerk["ai.chat"].create({})
        run_id = chat.send("Summarise this file", attachment_ids=[attachment.id])["run_id"]
        outcome = Agent(env.registry, clerk.uid, {}, run_id, cursor=env.cr).run()
        assert outcome == "done", env["ai.run"].browse(run_id).error
        [question] = provider._client().requests[-1].messages
        if pdf:  # a model that reads PDFs gets the file itself
            assert [type(p).__name__ for p in question.parts] == ["Text", "Document"]
        else:  # others get its text
            assert TEXT in question.text
    # a user who may not read the file cannot send it
    mallory = _as(env, "mallory")
    with env.cr.savepoint(), pytest.raises(UserError):
        mallory["ai.chat"].create({}).send("Read this", attachment_ids=[attachment.id])
