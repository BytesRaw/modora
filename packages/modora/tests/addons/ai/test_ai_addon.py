# SPDX-License-Identifier: Apache-2.0
"""P12.3: the ``ai`` addon: providers with write-only keys, the model catalogue, chats seen by
their owner only, runs with usage and cost, budgets checked before each call, settings,
retention and personal-data erasure."""

from __future__ import annotations

from datetime import timedelta

import pytest

from modora.addons.ai.agent import Agent
from modora.exceptions import AccessError, UserError
from modora.orm import Environment, fields
from modora.tests import assert_query_count


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("ai", "contact", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.rollback()
        cr.close()


def ask(chat, text):
    """Send ``text`` and run the turn at once on the test's cursor; returns the answer."""
    result = chat.send(text)
    env = chat.env
    Agent(env.registry, env.uid, dict(env.context), result["run_id"], cursor=env.cr).run()
    chat.invalidate_recordset()
    answers = chat.message_ids.filtered(lambda m: m.role == "assistant")
    return answers[-1].content if answers else None


@pytest.fixture
def fake(env):
    """A scripted provider and its model, chosen as the assistant's model."""
    for key in [k for k in env.registry.cache if k.startswith("ai.provider:")]:
        del env.registry.cache[key]  # ids come back after a rollback
    provider = env["ai.provider"].create(
        {"name": "Scripted", "kind": "fake", "fake_script": ["Hello!", "Second answer"]}
    )
    llm = env["ai.llm"].create({
        "name": "Scripted model", "model_id": "fake-1", "kind": "fake",
        "provider_id": provider.id, "price_input": 1.0, "price_output": 2.0,
    })  # fmt: skip
    env["sys.config"].set_param("ai.llm_agent", str(llm.id))
    return provider, llm


@pytest.fixture
def users(env):
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    plain = env["auth.user"].create({
        "name": "Plain", "login": "plain", "group_ids": [env.ref("base.group_user").id],
    })  # fmt: skip
    return admin, demo, plain


def test_install_ships_the_catalogue_ora_and_groups(env, users):
    admin, demo, _plain = users
    llms = env["ai.llm"].with_context(active_test=False).search([])
    assert {"claude-opus-5-5", "gpt-5.4-mini"} <= set(llms.mapped("model_id"))
    opus = env.ref("ai.llm_claude_opus")
    assert opus.context_window == 1_000_000 and opus.price_input == 4.0
    assert not env.ref("ai.llm_gemini_flash").active  # unverified figures ship inactive
    ora = env.ref("ai.user_ora")
    assert ora.name == "Ora" and not ora.active
    assert demo.has_group("ai.group_user") and not demo.has_group("ai.group_manager")
    assert admin.has_group("ai.group_manager")


def test_the_api_key_is_write_only(env, users):
    _admin, demo, _plain = users
    manager = env["auth.user"].create({
        "name": "AI manager", "login": "aimanager",
        "group_ids": [env.ref("ai.group_manager").id],
    })  # fmt: skip
    provider = (
        env["ai.provider"]
        .with_user(manager)
        .create({"name": "Anthropic", "kind": "anthropic", "new_api_key": "sk-secret"})
    )
    assert provider.sudo().api_key == "sk-secret"
    assert provider.read(["has_key"])[0]["has_key"] is True
    with pytest.raises(AccessError):
        provider.read(["api_key"])
    with pytest.raises(AccessError):
        provider.search([("api_key", "=", "sk-secret")])
    assert not provider.read(["new_api_key"])[0]["new_api_key"]
    provider.write({"new_api_key": False, "name": "Renamed"})  # empty keeps the key
    assert provider.sudo().api_key == "sk-secret"
    # plain users see neither providers nor their keys
    with pytest.raises(AccessError):
        env["ai.provider"].with_user(demo).search([])
    with pytest.raises(UserError, match="MODORA_AI_"):
        provider.write({"key_env": "HOME"})
    provider.write({"key_env": "MODORA_AI_TEST_KEY"})
    assert provider._key() == "sk-secret"  # a stored key wins


def test_key_from_the_server_environment(env, monkeypatch):
    provider = env["ai.provider"].create(
        {"name": "From env", "kind": "openai", "key_env": "MODORA_AI_TEST_KEY"}
    )
    assert provider._key() is None
    monkeypatch.setenv("MODORA_AI_TEST_KEY", "from-env")
    assert provider._key() == "from-env"
    client = provider._client()
    assert client.api_key == "from-env" and provider._client() is client  # kept per process
    provider.base_url = "http://localhost:8080/v1"
    assert provider._client() is not client  # rebuilt once the record changes


def test_a_pasted_key_is_cleaned_or_refused(env, monkeypatch):
    provider = env["ai.provider"].create(
        {"name": "Pasted", "kind": "openai", "new_api_key": "  xai-abc123\n"}
    )
    assert provider.sudo().api_key == "xai-abc123"  # blanks around it dropped
    with pytest.raises(UserError, match="a space at character 11: it looks like more than"):
        provider.write({"new_api_key": "xai-abc123 Team:\xa0default"})
    with pytest.raises(UserError, match="not plain ASCII at character 5"):
        provider.write({"new_api_key": "xai-\u00e9abc"})
    assert provider.sudo().api_key == "xai-abc123"
    # a key stored before this check, or taken from the environment, is refused when used
    provider.sudo().api_key = "xai-abc123 Team:\xa0default"
    with pytest.raises(UserError, match="The API key of Pasted has a space at character 11"):
        provider.action_test()
    provider.sudo().api_key = False
    provider.key_env = "MODORA_AI_TEST_KEY"
    monkeypatch.setenv("MODORA_AI_TEST_KEY", "sk-\u00e9x")
    with pytest.raises(UserError, match="not plain ASCII at character 4"):
        provider._client()


def test_a_chat_records_its_run(env, users, fake):
    _admin, demo, _plain = users
    provider, llm = fake
    chat = env["ai.chat"].with_user(demo).create({})
    assert ask(chat, "What is a recordset?") == "Hello!"
    assert chat.name == "What is a recordset?"
    assert chat.message_ids.mapped("role") == ["user", "assistant"]
    [run] = env["ai.run"].search([("chat_id", "=", chat.id)])
    assert run.user_id == demo and run.llm_id == llm and run.outcome == "done"
    assert run.input_tokens == 10 and run.output_tokens == 5 and run.tokens == 15
    assert run.cost == pytest.approx((10 * 1.0 + 5 * 2.0) / 1_000_000)
    # the history goes back to the model
    assert ask(chat, "And a domain?") == "Second answer"
    request = provider._client().requests[-1]
    assert [m.role for m in request.messages] == ["user", "assistant", "user"]
    assert "Ora" in (request.system or "")
    with pytest.raises(UserError, match="Write a question"):
        ask(chat, "  ")


def test_chats_are_seen_by_their_owner_only(env, users, fake):
    admin, demo, plain = users
    mine = env["ai.chat"].with_user(demo).create({"name": "Mine"})
    ask(mine, "hello")
    theirs = env["ai.chat"].with_user(admin).create({"name": "Admin's"})
    assert env["ai.chat"].with_user(demo).search([]) == mine.with_user(demo)
    # administrators have no way around it either
    assert env["ai.chat"].with_user(admin).search([]) == theirs
    for user in (admin, plain):
        with pytest.raises(AccessError):
            mine.with_user(user).read(["name"])
        with pytest.raises(AccessError):
            ask(mine.with_user(user), "hi")
        assert not env["ai.chat.message"].with_user(user).search([("chat_id", "=", mine.id)])
    with pytest.raises(AccessError):
        mine.with_user(demo).write({"user_id": admin.id})
    forced = env["ai.chat"].with_user(demo).create({"user_id": admin.id})
    assert forced.user_id == demo


def test_runs_are_read_by_their_user_and_managers(env, users, fake):
    admin, demo, plain = users
    ask(env["ai.chat"].with_user(demo).create({}), "one")
    ask(env["ai.chat"].with_user(plain).create({}), "two")
    assert env["ai.run"].with_user(demo).search([]).mapped("user_id") == demo
    assert env["ai.run"].with_user(admin).search([]).mapped("user_id") == demo | plain
    with pytest.raises(AccessError):
        env["ai.run"].with_user(demo).search([]).write({"tokens": 0})


def test_users_without_the_group_cannot_ask(env, users, fake):
    _admin, demo, _plain = users
    settings = env["sys.settings"].create({"ai_everyone": False})
    settings.execute()
    env.invalidate_all()
    assert not demo.has_group("ai.group_user")
    with pytest.raises(AccessError):
        env["ai.chat"].with_user(demo).create({})


@pytest.mark.parametrize("scope", ["user", "company"])
def test_a_user_over_budget_is_refused(env, users, fake, scope):
    _admin, demo, _plain = users
    budget = env["ai.budget"].create({
        "company_id": env.company.id, "user_id": demo.id if scope == "user" else False,
        "period": "month", "max_tokens": 20,
    })  # fmt: skip
    chat = env["ai.chat"].with_user(demo).create({})
    ask(chat, "first")  # 15 tokens: under the limit before the call
    ask(chat, "second")  # 15 + 25: still under before this one
    runs = env["ai.run"].search([("user_id", "=", demo.id)])
    whose = "Your" if scope == "user" else "My Company's"
    with pytest.raises(UserError) as caught:
        ask(chat, "third")
    message = str(caught.value)
    assert message.startswith(f"{whose} AI budget for this month is used up")
    assert f"{sum(runs.mapped('tokens')):,} of 20 tokens" in message
    assert "Ask an AI manager to raise it" in message
    assert env["ai.run"].search_count([("user_id", "=", demo.id)]) == len(runs)  # no new run
    budget.max_tokens = 0
    budget.max_cost = 0.01
    ask(chat, "now within the cost")


def test_budgets_count_the_period(env, users, fake):
    _admin, demo, plain = users
    env["ai.budget"].create({"user_id": demo.id, "period": "day", "max_cost": 1.0})
    old = fields.Datetime.now() - timedelta(days=40)
    env["ai.run"].create({"user_id": demo.id, "company_id": env.company.id, "date": old,
                          "tokens": 10**6, "cost": 100.0, "outcome": "done"})  # fmt: skip
    env["ai.run"].create({"user_id": plain.id, "company_id": env.company.id,
                          "date": fields.Datetime.now(), "tokens": 10**6, "cost": 100.0,
                          "outcome": "done"})  # fmt: skip
    ask(env["ai.chat"].with_user(demo).create({}), "old and other users' runs do not count")
    usage = env["ai.budget"]._usage(env.company.id, demo.id)
    assert usage["day", "mine"][0] == 15 and usage["day", "all"][0] == 10**6 + 15


def test_the_budget_check_is_two_queries(env, users, fake):
    _admin, demo, _plain = users
    env["ai.budget"].create({"user_id": demo.id, "max_tokens": 10**9})
    env["ai.budget"].create({"period": "day", "max_cost": 10**6})
    for _ in range(30):
        env["ai.run"].create({"user_id": demo.id, "company_id": env.company.id, "tokens": 5})
    budgets = env["ai.budget"].with_user(demo)
    with assert_query_count(env, 2):
        budgets._check()


def test_settings_name_ora_and_choose_models(env, users, fake):
    _provider, llm = fake
    fast = env.ref("ai.llm_claude_haiku")
    settings = env["sys.settings"].create(
        {"ai_ora_name": "Iris", "ai_llm_agent": llm.id, "ai_llm_fast": fast.id}
    )
    settings.execute()
    assert env.ref("ai.user_ora").name == "Iris"
    assert env["ai.llm"]._for_purpose("agent") == llm
    shown = env["sys.settings"].default_get(["ai_ora_name", "ai_llm_fast"])
    assert shown == {"ai_ora_name": "Iris", "ai_llm_fast": fast.id} | {
        k: v for k, v in shown.items() if k not in ("ai_ora_name", "ai_llm_fast")
    }
    chat = env["ai.chat"].create({})
    ask(chat, "hi")
    assert "Iris" in fake[0]._client().requests[-1].system


def test_no_provider_gives_a_clear_message(env, users):
    _admin, demo, _plain = users
    chat = env["ai.chat"].with_user(demo).create({})
    with pytest.raises(UserError, match="Ora is not set up yet"):
        ask(chat, "hello")


def test_the_provider_test_button(env, fake):
    provider, _llm = fake
    provider.action_test()
    assert provider.last_test.startswith("OK, Scripted model answered 'Hello!'")
    # no models yet: the test checks the connection by listing them
    empty = env["ai.provider"].create({"name": "Empty", "kind": "fake"})
    empty.action_test()
    assert empty.last_test == (
        "Connected: Empty lists 1 chat models. Load models to add them, then test again to "
        "ask the first one."
    )
    keyless = env["ai.provider"].create({"name": "Keyless", "kind": "gemini"})
    with pytest.raises(UserError, match="Keyless has no API key"):
        keyless.action_test()


def test_the_provider_test_lists_the_models_when_there_are_none(env, monkeypatch):
    import httpx2 as httpx

    def refuse(request):
        return httpx.Response(400, json=[{"error": {"message": "API key not valid."}}])

    _serving(monkeypatch, env, refuse)
    provider = env["ai.provider"].create({"name": "Gemini", "kind": "gemini",
                                          "base_url": "https://gemini.example/v1beta"})  # fmt: skip
    provider.action_test()
    assert provider.last_test == "Failed: gemini: HTTP 400: API key not valid."


def test_checks_try_once_and_briefly(env):
    provider = env["ai.provider"].create({"name": "Slow", "kind": "openai",
                                          "new_api_key": "sk-test", "timeout": 600})  # fmt: skip
    kept = provider._client()
    assert kept.max_retries == 4 and kept._client.timeout.read == 600
    check = provider._client(check=True)
    assert check is not kept and provider._client() is kept  # a check's client is not kept
    assert check.max_retries == 0 and check._client.timeout.read == 30
    check.close()


def test_a_busy_provider_is_not_checked(registry):
    with registry.cursor() as cr:
        if cr.dialect != "postgresql":
            pytest.skip("row locks: PostgreSQL only")
        provider_id = (
            Environment(cr, 1, {}, su=True)["ai.provider"]
            .create({"name": "Busy", "kind": "fake", "fake_script": ["OK"]})
            .id
        )
    saving, checking = registry.cursor(), registry.cursor()
    try:
        env = Environment(saving, 1, {}, su=True)
        env["ai.provider"].browse(provider_id).write({"name": "Saving"})
        env.flush_all()  # a save of the form holds the row
        provider = Environment(checking, 1, {}, su=True)["ai.provider"].browse(provider_id)
        with pytest.raises(UserError, match="This provider is busy"):
            provider.action_test()
        with pytest.raises(UserError, match="This provider is busy"):
            provider.action_load_models()
        saving.rollback()
        checking.rollback()
        provider.action_test()  # free again
        assert provider.last_test.startswith("OK,") or provider.last_test.startswith("Connected")
    finally:
        saving.close()
        checking.rollback()
        checking.close()
        with registry.cursor() as cr:
            Environment(cr, 1, {}, su=True)["ai.provider"].browse(provider_id).unlink()


def test_the_provider_test_names_the_model_that_failed(env, monkeypatch):
    import httpx2 as httpx

    _serving(monkeypatch, env, lambda request: httpx.Response(404, text="404 page not found"))
    provider = env["ai.provider"].create({"name": "Hosted", "kind": "openai",
                                          "base_url": "https://llm.example/v1"})  # fmt: skip
    env["ai.llm"].create({"name": "Coder", "model_id": "acme/coder-15b", "kind": "openai",
                          "provider_id": provider.id})  # fmt: skip
    provider.action_test()
    assert provider.last_test.startswith(
        "Failed: Coder: openai: HTTP 404: 404 page not found (no chat model 'acme/coder-15b'"
    )


def _serving(monkeypatch, env, answer):
    """Providers of this test list their models through ``answer(request)``."""
    import httpx2 as httpx

    from modora.ai import make_provider

    def client(provider, check=False):
        transport = httpx.MockTransport(answer)
        return make_provider(provider.kind, api_key="sk-test", base_url=provider.base_url,
                             client=httpx.Client(transport=transport))  # fmt: skip

    monkeypatch.setattr(type(env["ai.provider"]), "_client", client)


def test_load_models_adds_the_chat_models_the_provider_lists(env, users, monkeypatch):
    import httpx2 as httpx

    listed = {"data": [{"id": "gpt-5.4-mini"}, {"id": "acme/chat-70b", "context_length": 131072},
                       {"id": "acme/chat-70b"}, {"id": "acme/embed-2"}]}  # fmt: skip
    _serving(monkeypatch, env, lambda request: httpx.Response(200, json=listed))
    company = env.company
    provider = env["ai.provider"].create({"name": "Acme", "kind": "openai",
                                          "base_url": "https://acme.example/v1",
                                          "company_id": company.id})  # fmt: skip
    catalogue = env.ref("ai.llm_gpt_5_4_mini")
    provider.action_load_models()
    models = provider.llm_ids
    assert sorted(models.mapped("model_id")) == ["acme/chat-70b", "gpt-5.4-mini"]
    new = models.filtered(lambda m: m.model_id == "acme/chat-70b")
    assert new.kind == "openai" and new.context_window == 131072 and new.active
    assert new.company_ids == company and "set its prices" in new.note
    assert catalogue.provider_id == provider and catalogue.price_input == 0.75  # linked, kept
    assert provider.last_test == ("Loaded 1 new models, linked 1 of the catalogue; 0 already "
                                  "there; left out 1 that are not chat models.")  # fmt: skip
    # again: nothing new, nothing twice
    provider.action_load_models()
    assert len(provider.llm_ids) == 2
    assert provider.last_test.startswith("Loaded 0 new models; 2 already there")
    # a test can use them now
    assert provider.llm_ids.filtered("active")[:1]


def test_load_models_notes_a_failure_and_needs_write_access(env, users, monkeypatch):
    import httpx2 as httpx

    _serving(monkeypatch, env, lambda request: httpx.Response(
        401, json={"error": {"message": "Incorrect API key provided."}}))  # fmt: skip
    provider = env["ai.provider"].create({"name": "Acme", "kind": "openai",
                                          "base_url": "https://acme.example/v1"})  # fmt: skip
    provider.action_load_models()
    assert provider.last_test.startswith("Loading the models failed: openai: HTTP 401")
    assert not provider.llm_ids
    _admin, demo, _plain = users
    with pytest.raises(AccessError):
        provider.with_user(demo).action_load_models()


def test_load_models_of_a_scripted_provider(env):
    provider = env["ai.provider"].create({"name": "Script", "kind": "fake", "fake_script": ["OK"]})
    provider.action_load_models()
    assert provider.llm_ids.mapped("model_id") == ["scripted"]
    provider.action_test()
    assert provider.last_test.startswith("OK, scripted answered")


def test_retention(env, users, fake):
    _admin, demo, _plain = users
    chat = env["ai.chat"].with_user(demo).create({})
    ask(chat, "hello")
    old = fields.Datetime.now() - timedelta(days=500)
    run = env["ai.run"].create({"user_id": demo.id, "company_id": env.company.id, "date": old})
    stale = env["ai.chat"].create({"name": "Stale", "last_date": old})
    env.flush_all()
    assert env["ai.run"]._gc() == 1 and not run.exists()
    assert env["ai.chat"]._gc() == 0  # chats are kept unless a retention is set
    env["sys.config"].set_param("ai.chat_retention_days", "30")
    assert env["ai.chat"]._gc() == 1
    assert not stale.exists() and chat.exists()


def test_removed_users_take_their_chats_and_erasure_scrubs_the_rest(env, users, fake):
    admin, _demo, plain = users
    contact = plain._contacts()
    contact.write({"name": "Dana Erasure", "email": "dana@example.com"})
    mine = env["ai.chat"].with_user(plain).create({})
    ask(mine, "my question")
    run = env["ai.run"].search([("chat_id", "=", mine.id)])
    other = env["ai.chat"].with_user(admin).create({})
    ask(other, "What did Dana Erasure order? Mail dana@example.com")
    plain.unlink()
    assert not mine.exists()
    assert run.exists() and not run.user_id  # the usage still counts for the company
    contact.action_erase_personal_data()
    other.invalidate_recordset()
    text = other.message_ids[0].content
    assert "Dana Erasure" not in text and "dana@example.com" not in text
    assert "[erased]" in text
    assert "Dana" not in other.name


def test_settings_forget_a_model_deleted_since(env, fake):
    """The parameter keeps the id of a deleted model: the page opens and saves without it."""
    _provider, llm = fake
    asked = ["ai_llm_agent", "ai_llm_fast"]
    assert env["sys.settings"].default_get(asked)["ai_llm_agent"] == llm.id
    llm.unlink()
    assert env["sys.settings"].default_get(asked)["ai_llm_agent"] is False
    env["sys.settings"].create({}).execute()
    assert env["sys.config"].get_param("ai.llm_agent") is None
