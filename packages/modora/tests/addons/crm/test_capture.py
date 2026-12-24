# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""P14.5: deals from web forms, the API and email, without duplicates."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage

import pytest
from starlette.testclient import TestClient

from modora.addons.base.models.sys_privacy import erase_personal_data
from modora.config import Config
from modora.exceptions import AccessError, UserError, ValidationError
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.orm import Command, Environment

ADA = {"name": "Ada Byron", "email": "ada@ledger.example", "message": "We need a ledger."}


def email_from(sender: str, subject: str, body: str = "Hello") -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "sales@modora.example", subject
    msg["Message-ID"] = f"<{abs(hash((sender, subject, body)))}@mail.example>"
    msg.set_content(body)
    return bytes(msg)


@pytest.fixture
def form(env, pipeline):
    return env["crm.capture_form"].create({"name": "Talk to us", "pipeline_id": pipeline.id})


# ---------------------------------------------------------------- matching
def test_twice_by_form_and_once_by_email_is_one_deal(env, form, pipeline):
    """The *Done when* of P14.5."""
    env["mail.route"].create({"address": "sales@modora.example", "model": "crm.deal",
                              "defaults": f"{{'pipeline_id': {pipeline.id}}}"})  # fmt: skip
    first = form._submit({**ADA, "url": "https://shop.example/?utm_source=News"})
    again = form._submit({**ADA, "email": " ADA@Ledger.example", "message": "Any news?"})
    result = env["mail.route"]._receive(email_from("Ada <ada@ledger.example>", "Our ledger"))
    deal = first.deal_id
    env.invalidate_all()
    assert (first.result, again.result) == ("new", "added")
    assert again.deal_id == deal and result["res_id"] == deal.id
    contact = env["contact.contact"].search([("email", "=ilike", "ada@ledger.example")])
    assert deal.contact_id == contact and len(contact) == 1
    assert env["crm.deal"].search_count([("contact_id", "=", contact.id)]) == 1
    assert deal.entry_ids.mapped("via") == ["email", "form", "form"]
    assert (deal.name, deal.source_id.name, deal.kind) == ("Ada Byron", "News", "open")
    assert not deal.user_id and deal.pipeline_id == pipeline
    bodies = " ".join(m["body"] for m in deal.message_fetch()["messages"])
    assert "We need a ledger." in bodies and "Any news?" in bodies and "Hello" in bodies


def test_who_it_is(env, people):
    deals, contacts = env["crm.deal"], env["contact.contact"]
    acme = contacts.create({"name": "Acme", "is_company": True, "email": "info@acme.example",
                            "phone": "+442079460001"})  # fmt: skip
    bob = contacts.create({"name": "Bob", "phone": "+44 20 7946 0002", "parent_id": acme.id})
    eve = contacts.create({"name": "Eve", "phone": "+442079460003", "email": "eve@x.example"})
    entries = deals._capture([
        {"phone": "0044 20 7946 0002", "name": "Robert"},  # by phone, however it is written
        {"phone": "+442079460003", "email": "adam@x.example"},  # another address: not Eve
        {"phone": "+442079460001", "name": "Desk"},  # the number of a company is nobody's
        {"email": "info@acme.example"},
        {"email": "carl@new.example", "organization": "New Ltd"},
        {"email": "CARL@new.example", "organization": "New Ltd"},
        {"email": "dora@x.example", "organization": "Acme"},
    ], "api")  # fmt: skip
    who = entries.mapped("contact_id")
    assert entries[0].contact_id == bob and bob.name == "Bob"  # a stranger changes nothing
    assert entries[0].deal_id.organization_id == acme
    assert entries[1].contact_id != eve and entries[1].contact_id.email == "adam@x.example"
    assert entries[2].contact_id not in (acme | bob | eve)
    assert entries[3].contact_id == acme and entries[3].deal_id.organization_id == acme
    assert entries[4].contact_id == entries[5].contact_id and len(who) == 6
    assert entries[4].deal_id == entries[5].deal_id  # also within one batch
    assert entries.mapped("result")[4:6] == ["new", "added"]
    assert entries[4].contact_id.parent_id.name == "New Ltd"
    assert entries[6].contact_id.parent_id == acme  # found by its name
    with pytest.raises(UserError, match="email address or a phone"):
        deals._capture([{"name": "Nobody"}], "api")
    with pytest.raises(UserError, match="not an email address"):
        deals._capture([{"email": "nobody"}], "api")


def test_which_deal_it_is(env, pipeline, people):
    other = env["crm.pipeline"].create({"name": "Partners"})
    deals = env["crm.deal"]
    one = deals._capture([{**ADA, "pipeline_id": pipeline.id}], "api").deal_id
    two = deals._capture([{**ADA, "pipeline_id": other.id}], "api").deal_id
    assert two != one and two.pipeline_id == other
    assert deals._capture([ADA], "api").deal_id == two  # no pipeline named: the latest
    two._close("lost")
    assert deals._capture([ADA], "api").deal_id == one
    one._close("won")
    third = deals._capture([ADA], "api").deal_id
    assert third not in (one | two) and third.contact_id == one.contact_id
    third.user_id = people.own
    deals._capture([{**ADA, "message": "Still there?"}], "api")
    [item] = env["mail.inbox"].search([("user_id", "=", people.own.id), ("res_id", "=", third.id),
                                       ("res_model", "=", "crm.deal"), ("kind", "=", "message")])  # fmt: skip
    assert item.summary == "Ada Byron wrote again on Ada Byron" and "Still there?" in item.body


def test_strangers_are_not_told_what_a_stage_needs(env, stages, form):
    field = env["sys.model.field"].search([("model", "=", "crm.deal"), ("name", "=", "amount")])
    stages.new.required_field_ids = [Command.set(field.ids)]
    assert form._submit(ADA).deal_id.stage_id == stages.new
    with pytest.raises(ValidationError, match="Not ready"):
        env["crm.deal"].create({"name": "By hand"})


def test_many_entries_take_as_many_queries_as_few(env, pipeline, people):
    deals = env["crm.deal"]

    def batch(prefix: str, size: int):
        known = [{"email": f"{prefix}{i}@x.example", "name": f"{prefix} {i}", "user_id":
                  people.own.id, "organization": f"{prefix} Ltd"} for i in range(size)]  # fmt: skip
        deals._capture(known, "api")
        fresh = [{"email": f"{prefix}-{i}@y.example", "message": "Hi",
                  "utm_source": f"s{i % 3}"} for i in range(size)]  # fmt: skip
        return [{**entry, "message": "Again"} for entry in known] + fresh

    deals._capture([{"email": "warm@x.example", "utm_source": "s0"}], "api")
    counts = []
    for prefix, size in (("few", 3), ("many", 200)):
        rows = batch(prefix, size)
        env.flush_all()
        env.invalidate_all()
        start = env.cr.query_count
        entries = deals._capture(rows, "api")
        env.flush_all()
        counts.append(env.cr.query_count - start)
        assert entries.mapped("result") == ["added"] * size + ["new"] * size
    assert counts[1] <= counts[0] + 6, counts  # more rows than one statement takes parameters


def test_erased_people_leave_no_entry(env, form):
    entry = form._submit({**ADA, "phone": "+442079460009"})
    deal, contact = entry.deal_id, entry.contact_id
    assert entry.display_name == "Ada Byron"
    erase_personal_data(contact)
    assert not (entry.name or entry.email or entry.phone or entry.message)
    assert entry.result == "new" and "Ada" not in deal.name


def test_a_form_has_to_ask_how_to_reach_people(env, form):
    with env.cr.savepoint(), pytest.raises(ValidationError, match="same thing twice"):
        form.write({"field_ids": [Command.create({"label": "Email again", "asks": "email"})]})
    env.invalidate_all()
    ways = form.field_ids.filtered(lambda f: f.asks in ("email", "phone"))
    with pytest.raises(ValidationError, match="email address or a phone"):
        form.write({"field_ids": [Command.delete(way.id) for way in ways]})


def test_only_managers_make_forms_and_entries_follow_their_deal(env, form, people):
    entry = form._submit(ADA)
    entries = env["crm.capture_entry"]
    assert not entries.with_user(people.own).search([("id", "=", entry.id)])
    entry.deal_id.user_id = people.own
    assert entries.with_user(people.own).search([("id", "=", entry.id)]) == entry
    with pytest.raises(AccessError):
        entry.with_user(people.manager).write({"name": "Someone else"})
    with pytest.raises(AccessError):
        form.with_user(people.all).write({"name": "Mine"})
    form.with_user(people.manager).write({"name": "Ours"})


def test_ora_notes_an_inquiry(env, people):
    deals = env["crm.deal"].with_user(people.own)
    result = deals.record_inquiry(email="ada@ledger.example", name="Ada", subject="A ledger",
                                  message="How much?", amount=500)  # fmt: skip
    deal = deals.browse(result["deal_id"])
    assert (deal.name, deal.user_id, deal.amount) == ("A ledger", people.own, 500)
    assert deal.entry_ids.via == "ora"
    nobody = env["auth.user"].create({"name": "Out", "login": "out"})
    with pytest.raises(AccessError):
        env["crm.deal"].with_user(nobody).record_inquiry(email="x@y.example")


# ---------------------------------------------------------------- over HTTP
@pytest.fixture(scope="module")
def site(install_modules):
    """A served database of its own, as requests commit: ``(client, registry, form values)``."""
    with install_modules("crm") as registry:
        with registry.cursor() as cr:
            env = Environment(cr, 1, {"lang": "en_US"}, su=True)
            form = env["crm.capture_form"].create({
                "name": "Talk <to> us", "consent": "Keep my details.", "field_ids": [
                    Command.create({"label": "Email", "asks": "email", "required": True}),
                    Command.create({"label": "Name", "asks": "name"}),
                    Command.create({"label": "Size", "kind": "choice", "choices": "Small\nLarge"}),
                    Command.create({"label": "What?", "asks": "message"}),
                ],
            })  # fmt: skip
            path, size = f"/crm/form/{form.token}", form.field_ids[2]._input()
        registries = Registries(data_dir=registry.data_dir)
        server = Server(Config.load({}, environ={}), registries=registries,
                        databases=StaticDatabases({"site": registry.database}))  # fmt: skip
        try:
            with TestClient(server.app()) as client:
                yield client, registry, path, size
        finally:
            registries.close()


@pytest.fixture
def seen(site):
    """An environment that sees what requests committed."""
    cr = site[1].cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def test_the_page_of_a_form(site, seen):
    client, _registry, path, size = site
    page = client.get(f"{path}?utm_source=Fair", headers={"referer": "https://ads.example/x"})
    assert page.status_code == 200 and "Talk &lt;to&gt; us" in page.text
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "set-cookie" not in page.headers
    assert "<script" not in page.text
    hidden = dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', page.text))
    assert "utm_source=Fair" in hidden["url"] and hidden["referrer"] == "https://ads.example/x"

    sent = {**hidden, "email": "not one", "name": '"><script>', size: "Huge"}
    wrong = client.post(path, data=sent)
    assert wrong.status_code == 422
    for told in ("not an email address", "choose one", "tick this box", "&gt;&lt;script&gt;"):
        assert told in wrong.text
    assert "<script>" not in wrong.text

    ok = {**hidden, "email": "zoe@fair.example", "name": "Zoë", size: "Large", "consent": "1"}
    thanks = client.post(path, data=ok)
    assert thanks.status_code == 200 and "Thank you" in thanks.text
    [entry] = seen["crm.capture_entry"].search([("email", "=", "zoe@fair.example")])
    assert entry.answers == {"Size": "Large"} and entry.consent == "Keep my details."
    assert entry.deal_id.source_id.name == "Fair" and entry.deal_id.contact_id.name == "Zoë"
    assert client.get("/crm/form/unknown").status_code == 404


def test_the_script_for_websites(site):
    client, _registry, path, _size = site
    script = client.get(f"{path}.js")
    assert script.headers["content-type"].startswith("text/javascript")
    assert 'createElement("iframe")' in script.text
    frame = client.get(path, params={"embed": "1", "url": "https://shop.example/?utm_source=Shop",
                                     "referrer": "https://find.example/"})  # fmt: skip
    [nonce] = re.findall(r"script-src 'nonce-([^']+)'", frame.headers["content-security-policy"])
    assert f'<script nonce="{nonce}">' in frame.text
    assert 'name="url" value="https://shop.example/?utm_source=Shop"' in frame.text
    assert client.get("/crm/form/unknown.js").status_code == 404


def test_programs_are_kept_out(site, seen):
    client, registry, path, _size = site
    trapped = client.post(path, data={"email": "bot@x.example", "consent": "1", "website": "spam"})
    assert trapped.status_code == 200 and "Thank you" in trapped.text  # none the wiser
    assert not seen["crm.capture_entry"].search([("email", "=", "bot@x.example")])
    answers = [client.post(path, data={"email": "many@x.example", "consent": "1"}).status_code
               for _i in range(25)]  # fmt: skip
    assert answers[0] == 200 and answers[-1] == 429
    with registry.cursor() as cr:  # the next test starts afresh
        Environment(cr, 1, {}, su=True)["auth.throttle"].search([]).unlink()


def test_a_double_click_is_one_contact(site, seen):
    client, _registry, path, _size = site
    data = {"email": "twice@x.example", "name": "Twice", "consent": "1"}
    with ThreadPoolExecutor(4) as pool:
        answers = [pool.submit(client.post, path, data=data) for _i in range(4)]
    assert [answer.result().status_code for answer in answers] == [200] * 4
    contacts = seen["contact.contact"].search([("email", "=", "twice@x.example")])
    assert len(contacts) == 1
    assert seen["crm.deal"].search_count([("contact_id", "=", contacts.id)]) == 1


def test_visitors_with_the_same_new_source_at_once(site, seen):
    client, _registry, path, _size = site
    # from an address each: entries of one address wait for each other
    visitors = [TestClient(client.app, client=(f"192.0.2.{i}", 5000)) for i in range(4)]
    for turn in range(3):  # whoever comes second does not see the first one's source yet
        with ThreadPoolExecutor(4) as pool:
            answers = [pool.submit(visitor.post, path, data={
                "email": f"at-once-{turn}-{i}@x.example", "name": "Fan", "consent": "1",
                "utm_source": f"fair-{turn}", "url": f"https://x.example/?utm_source=fair-{turn}",
            }) for i, visitor in enumerate(visitors)]  # fmt: skip
        assert [answer.result().status_code for answer in answers] == [200] * 4
    seen.cr.rollback()
    sources = seen["attribution.source"].search([("key", "=like", "fair-%")])
    assert len(sources) == 3
    assert seen["crm.deal"].search_count([("source_id", "in", sources.ids)]) == 12


def test_the_api(site, seen):
    client, _registry, _path, _size = site
    seller = seen["auth.user"].create({
        "name": "Site", "login": "site",
        "group_ids": [Command.set([seen.ref("crm.group_own").id])],
    })  # fmt: skip

    def key(**options):
        return seen["sys.api_key"]._generate(seller.id, f"site {options}", **options)

    allowed, other, reader = key(), key(allowed_models="contact.contact"), key(scope="read")
    seen.cr.commit()

    def send(token, body):
        return client.post("/crm/intake", json=body, headers={"Authorization": f"Bearer {token}"})

    entry = {"email": "api@x.example", "subject": "Ten desks", "amount": 900, "pipeline": "Sales",
             "utm_campaign": "Autumn"}  # fmt: skip
    [first] = send(allowed, entry).json()
    both = send(allowed, {"entries": [entry, {"phone": "+442079460055"}]}).json()
    assert first["result"] == "new" and both[0] == {**first, "result": "added"}
    deal = seen["crm.deal"].browse(first["deal_id"])
    assert (deal.name, deal.amount, deal.campaign_id.name) == ("Ten desks", 900, "Autumn")
    assert not deal.user_id and deal.create_uid == seller
    for body in ({"email": "x"}, {"nome": "x"}, {"entries": []}, {**entry, "pipeline": "None"}):
        refused = send(allowed, body)
        assert refused.status_code in (400, 422), refused.text
    assert send(other, entry).status_code == 403 and send(reader, entry).status_code == 403
    assert client.post("/crm/intake", json=entry).status_code == 401
