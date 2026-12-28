# SPDX-License-Identifier: Apache-2.0
"""P12.10: Ora does what the user's screens offer, and nothing they do not: buttons, dialogs,
messages, rooms, files, screens and settings, each with the user's own rights."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest

from modora.addons.ai import actions
from modora.addons.ai.agent import Agent
from modora.addons.base.models.sys_settings import is_secret
from modora.exceptions import AccessError, MissingError, UserError
from modora.http import BadRequest
from modora.orm import Environment, api, fields

FRONTEND = Path(__file__).parents[5] / "frontend"


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("crm", "discuss_ai", "studio", "agenda", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.rollback()
        cr.close()


@pytest.fixture
def demo(env):
    return env(user=env.ref("base.user_demo").id, su=False)


@pytest.fixture
def admin(env):
    return env(user=env.ref("base.user_admin").id, su=False)


class Ora:
    """Ora's tools as the agent uses them: a change is previewed, then run once approved."""

    def __init__(self, env):
        self.env = env
        self.tools = {tool.name: tool for tool in env["ai.toolbox"]._tools()}
        self.asked: list[str] = []

    def __call__(self, name, /, **arguments):
        tool = self.tools[name]
        if tool.confirm:
            self.asked.append(tool.preview(self.env, dict(arguments)))
        return tool.run(self.env, dict(arguments))

    def actions(self, model, *ids):
        found = self("list_actions", model=model, ids=list(ids))
        return {entry["action"]: entry for entry in found["actions"]}


# ---------------------------------------------------------------- buttons and dialogs
def test_the_actions_are_those_of_the_users_screen(demo):
    ora, deals = Ora(demo), demo["crm.deal"]
    open_, won = (deals.search([("kind", "=", kind)], limit=1) for kind in ("open", "won"))
    offered = ora.actions("crm.deal", open_.id)
    assert offered["action_lost"]["run_with"] == "open_action"
    assert offered["message_post"]["run_with"] == "run_action"
    assert "body" in offered["message_post"]["arguments"]
    assert "action_reopen" not in offered  # its button is hidden on an open deal
    reopen = ora.actions("crm.deal", won.id)
    assert "action_reopen" in reopen and "action_won" not in {
        name for name in reopen if name not in api.batch_actions(type(deals))
    }
    with pytest.raises(UserError, match="not offered"):
        ora("run_action", model="crm.deal", ids=[open_.id], action="action_reopen")
    with pytest.raises(UserError, match="not offered"):  # public, but on no screen
        ora("run_action", model="crm.deal", ids=[open_.id], action="tell_answer_is_late")
    assert not ora.asked
    ora("run_action", model="crm.deal", ids=[won.id], action="action_reopen")
    assert won.kind == "open" and won.name in ora.asked[0]


def test_losing_a_deal_takes_one_approval(demo):
    ora = Ora(demo)
    deal = demo["crm.deal"].search([("kind", "=", "open")], limit=1)
    dialog = ora("open_action", model="crm.deal", ids=[deal.id], action="action_lost")
    assert dialog["dialog"] == "crm.deal.close" and deal.kind == "open"
    assert dialog["fields"]["outcome"]["value"] == "lost"
    reason = demo["crm.close_reason"].search([("outcome", "=", "lost")], limit=1)
    offered = {name for _id, name in dialog["fields"]["reason_id"]["choices"]}  # as its list
    assert reason.name in offered and offered == set(
        demo["crm.close_reason"].search([("outcome", "=", "lost")]).mapped("name")
    )
    again = dialog["submit_dialog"]
    assert again == {"model": "crm.deal", "ids": [deal.id], "action": "action_lost",
                     "button": "action_close", "values": {}}  # fmt: skip
    for wrong in ({"reason_id": "price"}, {"reason_id": 10**6}):  # refused before the user is asked
        with (
            pytest.raises((BadRequest, MissingError)),
            demo.cr.savepoint(),
        ):
            ora("submit_dialog", **{**again, "values": wrong})
    assert not ora.asked and not demo["crm.deal.close"].search_count([])
    ora("submit_dialog", **{**again, "values": {"reason_id": reason.id, "note": "Too dear"}})
    demo.invalidate_all()
    assert deal.kind == "lost" and deal.close_reason_id == reason
    [asked] = ora.asked  # names, not numbers
    assert deal.name in asked and reason.name in asked and "Lost" in asked and "Too dear" in asked


def test_a_dialog_is_refused_as_on_the_screen(demo):
    ora, deal = Ora(demo), demo["crm.deal"].search([("kind", "=", "open")], limit=1)
    for arguments, message in [
        ({"dialog": "crm.deal", "button": "action_won"}, "not a dialog"),
        ({"model": "crm.deal", "ids": [deal.id], "action": "message_follow"}, "opens no dialog"),
        ({"dialog": "crm.deal.close", "button": "unlink"}, "Buttons: action_close"),
        ({"dialog": "crm.deal.close", "button": "action_close", "values": {"x": 1}}, "no field"),
    ]:
        with pytest.raises(UserError, match=message):
            ora("submit_dialog", **arguments)
    with pytest.raises(AccessError):
        ora("submit_dialog", dialog="agenda.feed.link", button="action_renew")


def test_merging_contacts(demo):
    ora, contacts = Ora(demo), demo["contact.contact"]
    kept, twin = (contacts.create([{"name": n, "email": "x@twin.example"}]) for n in ("Al", "Al B"))
    dialog = ora("open_action", model="contact.contact", ids=[kept.id],
                 action="action_merge_duplicates")  # fmt: skip
    assert "Al B" in dialog["fields"]["reasons"]["value"]
    assert {i for i, _name in dialog["fields"]["target_id"]["choices"]} == {kept.id, twin.id}
    ora("submit_dialog", **dialog["submit_dialog"])
    assert not twin.exists() and kept.exists()


# ---------------------------------------------------------------- the user's rights
def test_each_user_gets_their_own_offers(env, demo, admin):
    assert "read_settings" not in Ora(demo).tools and "read_settings" in Ora(admin).tools
    group = env.ref("crm.group_all")
    deal = env["crm.deal"].search([], limit=1)
    env.ref("base.user_demo").write({"group_ids": [("unlink", group.id)]})
    demo.invalidate_all()
    ora = Ora(env(user=demo.uid, su=False))
    for tool, arguments in [
        ("list_actions", {}), ("open_action", {"action": "action_won"}),
        ("run_action", {"action": "message_post", "arguments": {"body": "x"}}),
        ("print_records", {}),
    ]:  # fmt: skip
        with pytest.raises(AccessError):
            ora(tool, model="crm.deal", ids=[deal.id], **arguments)
    with pytest.raises(AccessError):
        ora("read_messages", model="crm.deal", id=deal.id)
    with pytest.raises(AccessError):  # its methods check for themselves
        ora("open_action", model="studio.menu", action="load")


def test_an_action_of_settings_keeps_to_its_groups(env, demo, admin):
    values = {"name": "Mark hot", "type": "server", "res_model": "contact.contact",
              "method": "message_follow"}  # fmt: skip
    action = env["sys.action"].create([values])
    contact = demo["contact.contact"].search([], limit=1)
    name = f"action:{action.id}"
    ora = Ora(demo)
    assert ora.actions("contact.contact", contact.id)[name]["label"] == "Mark hot"
    done = ora("run_action", model="contact.contact", ids=[contact.id], action=name)
    assert done["state"] == "done" and done["count"] == 1
    action.write({"group_ids": [("set", 0, [env.ref("base.group_admin").id])]})
    assert name not in Ora(demo).actions("contact.contact", contact.id)
    assert name in Ora(admin).actions("contact.contact", contact.id)


def test_what_stays_in_the_users_own_hands(env, admin):
    ora = Ora(admin)
    for model in ("ai.action", "sys.api_key", "auth.passkey", "sys.script"):
        assert ora("list_actions", model=model)["actions"] == []
        with pytest.raises(AccessError, match="left to the user"):
            ora("run_action", model=model, ids=[1], action="approve")
    assert "action_totp_reset" not in ora.actions("auth.user", env.ref("base.user_demo").id)
    with pytest.raises(AccessError):
        ora("create_record", model="sys.script", values={"name": "x", "code": "pass"})


# ---------------------------------------------------------------- messages and rooms
def test_messages_and_activities(env, demo):
    ora = Ora(demo)
    deal = demo["crm.deal"].search([("kind", "=", "open")], limit=1)
    admin = env.ref("base.user_admin")
    on = {"model": "crm.deal", "ids": [deal.id]}
    ora("run_action", **on, action="message_post",
        arguments={"body": "Call back in May", "message_type": "note", "mention_ids": [admin.id]})  # fmt: skip
    assert "Call back in May" in ora.asked[0] and admin.name in ora.asked[0]
    ora("run_action", **on, action="message_post", arguments={"body": "Hello"})
    assert (
        "message_type: comment" in ora.asked[1] and "emailed" in ora.asked[1]
    )  # said, not left out
    day = (fields.Date.today() + timedelta(3)).isoformat()
    ora("run_action", **on, action="activity_schedule",
        arguments={"summary": "Call", "date_deadline": day})  # fmt: skip
    read = ora("read_messages", model="crm.deal", id=deal.id)
    assert [m["text"] for m in read["messages"] if m["text"] in ("Hello", "Call back in May")] == [
        "Call back in May", "Hello"]  # fmt: skip
    [planned] = [a for a in read["activities"] if a["summary"] == "Call"]
    assert planned["date_deadline"] == day
    ora("run_action", model="mail.activity", ids=[planned["id"]], action="action_done",
        arguments={"feedback": "Reached"})  # fmt: skip
    assert not demo["mail.activity"].browse(planned["id"]).exists()
    with pytest.raises(UserError, match="Say on which"):
        ora("run_action", model="crm.deal", action="message_post", arguments={"body": "x"})
    assert "external id" in ora.actions("crm.deal", deal.id)["activity_schedule"]["help"]
    with pytest.raises(UserError, match="Unknown arguments"):
        ora("run_action", **on, action="message_post", arguments={"text": "x"})


def test_rooms(env, demo):
    ora = Ora(demo)
    assert "discuss.room" in {m["model"] for m in ora("list_models", search="room")}
    room = ora("run_action", model="discuss.room", action="create_room",
               arguments={"name": "Offers", "user_ids": [env.ref("base.user_admin").id]})["result"]  # fmt: skip
    ora("run_action", model="discuss.room", ids=[room], action="post", arguments={"text": "Hi"})
    found = ora("open_action", model="discuss.room", ids=[room], action="members")["result"]
    assert found["length"] == 2
    [message] = env["discuss.message"].search([("room_id", "=", room), ("text", "=", "Hi")])
    assert message.author_id.id == demo.uid


def test_an_answer_for_a_room_leaves_out_what_is_personal(env, demo):
    tools = env["ai.toolbox"]._tools()
    personal = {tool.name for tool in tools if tool.personal}
    assert personal == {"open_action", "open_screen", "open_record", "read_settings"}
    room = demo["discuss.room"].create_room("Plans")
    question = demo["discuss.room"].browse(room).post("@Ora hello")
    chat = env["ai.chat"].create([{"room_id": room, "question_id": question["id"],
                                   "user_id": demo.uid}])  # fmt: skip
    offered = {tool.name for tool in chat._turn_tools(tools)}
    assert {"list_actions", "read_messages", "print_records"} <= offered
    assert not offered & (personal | {"run_action", "submit_dialog", "change_settings"})


# ---------------------------------------------------------------- a whole turn
def test_a_turn_asks_acts_and_opens(env):
    demo = env.ref("base.user_demo")
    deal = env["crm.deal"].search([("kind", "=", "open")], limit=1)
    provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake", "fake_script": [
        {"tool": "run_action", "arguments": {
            "model": "crm.deal", "ids": [deal.id], "action": "message_post",
            "arguments": {"body": "Seen", "message_type": "note"}}},
        {"tool": "open_screen", "arguments": {"name": "Win rate"}}, "Noted."]})  # fmt: skip
    llm = env["ai.llm"].create({"name": "Scripted model", "model_id": "fake-1", "kind": "fake",
                                "provider_id": provider.id})  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    chat = env["ai.chat"].with_user(demo).create([{}])

    def turn(run_id):
        run = env["ai.run"].browse(run_id)
        outcome = Agent(env.registry, demo.id, {"lang": "en_US"}, run.id, cursor=env.cr).run()
        env.invalidate_all()
        return outcome

    run_id = chat.send("Note that I saw it, and show me our win rate")["run_id"]
    assert turn(run_id) == "waiting"
    messages = env["mail.message"]
    seen = [("res_model", "=", "crm.deal"), ("res_id", "=", deal.id), ("body", "ilike", "Seen")]
    [action] = env["ai.action"].search([("run_id", "=", run_id)])
    assert deal.name in action.summary and not messages.search(seen)
    action.with_user(demo).approve()
    assert turn(run_id) == "done"
    assert messages.search(seen).author_id == demo
    pushed = [row["message"] for row in env.cr.precommit.data["sys.bus"]]
    assert any(
        m["type"].endswith("open") and m["payload"]["url"].startswith("/web/") for m in pushed
    )


# ---------------------------------------------------------------- files, screens, settings
def test_export_and_import(env, demo):
    ora, contacts = Ora(demo), demo["contact.contact"]
    [made] = contacts.create([{"name": "Zed Export", "email": "zed@example.com"}])
    file = ora("export_records", model="contact.contact", fields=["name", "email"], format="csv",
               domain=[["id", "=", made.id]])  # fmt: skip
    assert file["records"] == 1 and "Zed Export" in demo["sys.attachment"].browse(
        file["attachment_id"]).content.decode()  # fmt: skip
    sheet = demo["sys.attachment"].create({"name": "new.csv", "mimetype": "text/csv",
                                           "content": b"Name,Email,Colour\nIna,i@x.example,red\n"})  # fmt: skip
    done = ora("import_file", model="contact.contact", attachment_id=sheet.id)
    assert done["created"] == 1 and contacts.browse(done["ids"]).email == "i@x.example"
    assert "1 rows" in ora.asked[-1] and "Colour → (left out)" in ora.asked[-1]
    bad = demo["sys.attachment"].create({"name": "bad.csv", "mimetype": "text/csv",
                                         "content": b"Name,Country\nIna,Atlantis\n"})  # fmt: skip
    before = contacts.search_count([])
    with pytest.raises(UserError, match="Atlantis"):  # refused before the user is asked
        ora("import_file", model="contact.contact", attachment_id=bad.id,
            fields=["name", "country_id"])  # fmt: skip
    assert len(ora.asked) == 2 and contacts.search_count([]) == before


def test_screens_and_search(demo, admin):
    ora = Ora(demo)
    screens = ora("open_screen")["screens"]
    assert any(name.startswith("CRM / ") for name in screens)
    assert not any(name.startswith("Settings / ") and "Users" in name for name in screens)
    assert ora("open_screen", name="Win rate")["open"].startswith("/web/")
    assert len(Ora(admin)("open_screen")["screens"]) > len(screens)
    deal = demo["crm.deal"].search([], limit=1)
    assert deal.name in str(ora("search_everything", text=deal.name))


def test_settings(env, admin):
    ora = Ora(admin)
    known = ora("read_settings")
    assert known["audit_retention_days"]["type"] == "integer"
    secret = [f.name for f in env["sys.settings"]._settings_fields()
              if is_secret(f)]  # fmt: skip
    assert secret and not set(secret) & set(known)
    with pytest.raises(UserError, match="left to the user"):
        ora("change_settings", values={secret[0]: "x"})
    env["sys.config"].set_param("web.base_url", "https://kept.example")
    ora("change_settings", values={"audit_retention_days": 90})
    assert env["sys.config"].get_param("audit.retention_days") == "90"
    assert env["sys.config"].get_param("web.base_url") == "https://kept.example"
    assert "→ 90" in ora.asked[-1] and "kept" not in ora.asked[-1]


def test_an_administrator_changes_a_screen(admin):
    ora = Ora(admin)
    assert "studio.menu" in {m["model"] for m in ora("list_models")}
    on = {"model": "studio.customization"}
    ora("run_action", **on, action="add_field", arguments={
        "model": "contact.contact", "values": {"string": "Shoe size", "field_type": "number"}})  # fmt: skip
    assert "Shoe size" in ora.asked[0]
    loaded = ora("open_action", **on, action="load",
                 arguments={"model": "contact.contact", "view_type": "form"})  # fmt: skip
    assert loaded["result"]["view_id"]


def test_ora_installs_an_app_and_goes_on(install_modules):
    with install_modules("ai") as registry:
        with registry.environment() as env:
            provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake", "fake_script": [
                {"tool": "change_settings", "arguments": {"values": {"module_agenda": True}}},
                {"tool": "list_models", "arguments": {}}, "The calendar is on."]})  # fmt: skip
            llm = env["ai.llm"].create({"name": "Scripted model", "model_id": "fake-1",
                                        "kind": "fake", "provider_id": provider.id})  # fmt: skip
            env["sys.config"].set_param("ai.llm_agent", str(llm.id))
            admin = env.ref("base.user_admin")
            uid = admin.id
            run_id = env["ai.chat"].with_user(admin).create([{}]).send("Turn on the calendar")["run_id"]  # fmt: skip
        assert Agent(registry, uid, {}, run_id).run() == "waiting"
        with registry.environment() as env:
            [action] = env["ai.action"].search([("run_id", "=", run_id)])
            assert "Calendar: off → on" in action.summary
            action.with_user(uid).approve()
        assert Agent(registry, uid, {}, run_id).run() == "done"
        with registry.environment() as env:
            state = env["sys.module"].search([("name", "=", "agenda")]).state
            assert state == "installed" and env["ai.run"].browse(run_id).outcome == "done"


# ---------------------------------------------------------------- nothing is left out
#: What the web client calls that Ora does with another tool, or the client alone needs.
ELSEWHERE = {
    "ai.chat": "talking to Ora",
    "mail.device": "own hands", "auth.passkey": "own hands",
    "auth.user.change_password": "own hands",
    "auth.user.totp_begin": "own hands", "auth.user.totp_disable": "own hands",
    "auth.user.totp_enable": "own hands", "sys.script.try_code": "own hands",
    "discuss.message.cards": "client", "discuss.room.can_mention": "client",
    "discuss.room.history": "read_room", "discuss.room.typing": "client",
    "sys.action.count_related": "client",
    "sys.action.load_action": "open_action", "sys.action.load_reports": "list_actions",
    "sys.action.matching_actions": "list_actions", "sys.action.run": "run_action",
    "sys.bus.announce": "client", "sys.import": "import_file",
    "sys.menu.load_menus": "open_screen", "sys.model.describe": "describe_model",
    "sys.saved_search": "save_search", "sys.search.find": "search_everything",
    "sys.search.names": "client", "sys.user_setting": "client",
}  # fmt: skip
GENERIC = {"create", "write", "unlink", "read", "search_read", "name_search", "search"}
_CALL = re.compile(r'\bcall(?:<.*?>)?\(\s*"([a-z_.]+)",\s*"([a-z_]+)"', re.S)


def test_ora_reaches_everything_the_client_does(registry):
    """A method the web client calls is generic, listed for Ora, or explained above: a new
    one fails here until Ora can do it too."""
    if not FRONTEND.is_dir():
        pytest.skip("no client sources")
    calls = set()
    for source in FRONTEND.glob("*/*/src/**/*.ts*"):
        if ".test." not in source.name:
            calls.update(_CALL.findall(source.read_text(encoding="utf-8")))
    assert len(calls) > 40
    missing = []
    for model, method in sorted(calls):
        if method in GENERIC or model in ELSEWHERE or f"{model}.{method}" in ELSEWHERE:
            continue
        cls = registry.models.get(model)
        if cls is None or api.tool_options(cls, method) is None:
            missing.append(f"{model}.{method}")
    assert not missing, "mark them @api.tool(listed=True) or explain them in ELSEWHERE"


def test_ora_is_offered_every_button(env, admin):
    """The buttons of all views and the actions on selected records are offered (to a user
    who may use them all), but for those left to the user."""
    missing = []
    wanted: dict[str, set[str]] = {}
    for view in env["sys.view"].search([]):
        cls = env.registry.models.get(view.model)
        if cls is None or cls._transient:
            continue
        for name in re.findall(r'"tag": ?"(?:stat_)?button", ?"attrs": ?\{[^}]*?"name": ?"([a-z_]+)"',
                               str(view.arch).replace("'", '"')):  # fmt: skip
            wanted.setdefault(view.model, set()).add(name)
    for model, cls in env.registry.models.items():
        if not cls._abstract and not cls._transient and api.batch_actions(cls):
            wanted.setdefault(model, set()).update(api.batch_actions(cls))
    assert {"crm.deal", "agenda.event", "contact.contact"} <= set(wanted)
    for model, names in sorted(wanted.items()):
        if actions._kept(model):
            continue
        offered = actions.offers(admin, model, [])
        missing += [f"{model}.{name}" for name in sorted(names - set(offered))
                    if not actions._kept(model, name)]  # fmt: skip
    assert not missing
