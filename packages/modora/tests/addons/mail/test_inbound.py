# SPDX-License-Identifier: Apache-2.0
"""P11.4: incoming email: replies matched to their thread, routes creating records (from IMAP
and from ``POST /mail/inbound``), bounces."""

from __future__ import annotations

import textwrap
from datetime import timedelta
from email.message import EmailMessage
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import modora.addons
from modora.addons.mail.controllers.inbound import SIGNATURE_HEADER, sign
from modora.addons.mail.models.route import reply_address
from modora.config import Config
from modora.exceptions import ValidationError
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.modules.discovery import forget_addons
from modora.orm import Environment
from modora.orm.fields import Datetime
from modora.tests import assert_query_count, run_jobs
from modora.tests.imap import ImapMailbox
from modora.tests.smtp import SmtpSink

ADDON = {
    "__manifest__.py": """\
        {"name": "Inbound test", "version": "0.1.0", "depends": ["mail"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models


        class Ticket(models.Model):
            _name = "inb.ticket"
            _inherit = ["mail.thread"]
            _description = "Ticket"

            name = fields.Char(required=True)
            kind = fields.Selection([("question", "Question"), ("support", "Support")],
                                    default="question")
            user_id = fields.Many2one("auth.user", string="Owner")


        class Plain(models.Model):
            _name = "inb.plain"
            _description = "Without messages"

            name = fields.Char()
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_ticket_user,Tickets,inb.ticket,base.group_user,crud,
    """,
}
DOMAIN = "in.example.com"


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("inbound_addons")
    for relative, content in ADDON.items():
        target = folder / "inboundtest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["inboundtest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("inboundtest", with_demo=True, addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        env = Environment(cr, 1, {"lang": "en_US"}, su=True)
        env["sys.config"].set_param("mail.inbound_domain", DOMAIN)
        yield env
    finally:
        cr.close()


def email_bytes(
    sender: str, to: str, subject: str, body: str, message_id: str, **headers: str
) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    for name, value in headers.items():
        msg[name.replace("_", "-")] = value
    msg.set_content(body)
    return bytes(msg)


def _emails(record) -> list[dict]:
    return [m for m in record.message_fetch()["messages"] if m["message_type"] == "email"]


def test_replies_land_in_their_chatter(env):
    admin = env.ref("base.user_admin")
    alice = env["contact.contact"].create({"name": "Alice Martin", "email": "alice@example.com"})
    ticket = env["inb.ticket"].create({"name": "Printer jams"})
    other = env["inb.ticket"].create({"name": "Other"})
    ticket.message_subscribe([alice.id])
    ticket.with_user(admin).message_follow()
    with SmtpSink() as sink:
        sink.configure(env)
        ticket.with_user(admin).message_post("Could you send a photo?")
        run_jobs(env)
        assert sink.wait(1)
    sent = sink.received[-1].message
    assert sent["Reply-To"].addresses[0].addr_spec == reply_address(env, "inb.ticket", ticket.id)
    assert sent["Reply-To"].addresses[0].addr_spec.startswith(f"reply+inb.ticket-{ticket.id}-")

    # a reply quoting the Message-ID, with a photo
    reply = EmailMessage()
    reply["From"] = "Alice Martin <Alice@Example.com>"
    reply["To"] = "someone@elsewhere.example"
    reply["Subject"] = "Re: Printer jams"
    reply["Message-ID"] = "<r1@mail.example.com>"
    reply["In-Reply-To"] = sent["Message-ID"]
    reply.set_content("Here it is.")
    reply.add_attachment(b"\x89PNG...", maintype="image", subtype="png", filename="jam.png")
    route = env["mail.route"]
    assert route._receive(bytes(reply)) == {
        "action": "reply", "model": "inb.ticket", "res_id": ticket.id,
        "message_id": env["mail.message"].search([("message_id", "=", "<r1@mail.example.com>")]).id,
    }  # fmt: skip
    [message] = _emails(ticket)
    assert message["author"] == "Alice Martin <Alice@Example.com>"
    assert "Here it is." in message["body"]
    [file] = message["attachments"]
    assert (file["name"], file["mimetype"]) == ("jam.png", "image/png") and file["size"] > 0
    # the following admin finds it in the inbox
    [item] = env["mail.inbox"].search([("user_id", "=", admin.id), ("kind", "=", "message")])
    assert item.summary == "Alice Martin wrote on Printer jams"

    # the same email again is skipped
    assert route._receive(bytes(reply)) == {"action": "duplicate"}

    # a reply without references, to the signed reply-to address
    to = sent["Reply-To"].addresses[0].addr_spec
    raw = email_bytes("alice@example.com", to, "Again", "Second answer", "<r2@mail.example.com>")
    assert route._receive(raw)["res_id"] == ticket.id
    # a reply to a reply (its Message-ID is known too)
    raw = email_bytes("bob@example.com", "x@example.com", "Re", "Third", "<r3@mail.example.com>",
                      In_Reply_To="<r2@mail.example.com>")  # fmt: skip
    assert route._receive(raw)["res_id"] == ticket.id
    assert len(_emails(ticket)) == 3

    # a forged signature, or another record's id under this signature, is not a thread
    forged = to.replace(f"-{ticket.id}-", f"-{other.id}-")
    raw = email_bytes("eve@example.com", forged, "Hi", "Forged", "<r4@mail.example.com>")
    assert route._receive(raw) == {"action": "dropped"}
    assert not _emails(other)


def test_fetching_rests_without_a_mailbox(env):
    """P25.3"""
    env["sys.cron"].search([]).write({"active": False})
    cron = env["sys.cron"].with_context(active_test=False).search([("method", "=", "_cron_fetch")])
    cron.write({"active": True, "nextcall": Datetime.now()})
    assert env["sys.cron"]._schedule_due() == 0
    assert cron.nextcall > Datetime.now() + timedelta(minutes=50)
    env["sys.config"].set_param("mail.imap_host", "imap.example")
    assert cron.nextcall <= Datetime.now()
    assert env["sys.cron"]._schedule_due() == 1
    assert cron.nextcall <= Datetime.now() + timedelta(minutes=5)


def test_route_creates_records_from_imap(env):
    demo = env.ref("base.user_demo")
    env["mail.route"].create([
        {"address": "Tickets@In.Example.com", "model": "inb.ticket", "user_id": demo.id,
         "defaults": "{'kind': 'support'}"},
        {"address": "help", "model": "inb.ticket"},
    ])  # fmt: skip
    with ImapMailbox() as mailbox:
        mailbox.configure(env)
        mailbox.add(
            email_bytes(
                "New Customer <new@customer.example>",
                f"tickets@{DOMAIN}",
                "Cannot log in",
                "Since this morning.",
                "<n1@customer.example>",
            )
        )
        mailbox.add(email_bytes("a@b.example", "help@other.example", "Help", "Please",
                                "<n2@b.example>"))  # fmt: skip
        mailbox.add(email_bytes("spam@x.example", "nobody@x.example", "Buy", "Now",
                                "<n3@x.example>"))  # fmt: skip
        assert env["mail.route"]._cron_fetch() == 3
        assert mailbox.seen() == []  # marked once the transaction commits
        env.cr.postcommit.run()
        assert mailbox.seen() == [1, 2, 3]
        assert env["mail.route"]._cron_fetch() == 0

    ticket = env["inb.ticket"].search([("name", "=", "Cannot log in")])
    assert (ticket.kind, ticket.user_id, ticket.create_uid) == ("support", demo, demo)
    [message] = _emails(ticket)
    assert "Since this morning." in message["body"]
    sender = env["contact.contact"].search([("email", "=", "new@customer.example")])
    assert sender.name == "New Customer"
    assert sender.id in [f["contact_id"] for f in ticket.message_fetch()["followers"]]
    # a route by local part takes any domain; defaults apply only where given
    helped = env["inb.ticket"].search([("name", "=", "Help")])
    assert (helped.kind, helped.user_id.id) == ("question", None)
    assert not env["inb.ticket"].search([("name", "=", "Buy")])


def test_bounce_marks_the_message_and_the_address(env):
    bob = env["contact.contact"].create({"name": "Bob", "email": "bob@example.com"})
    ticket = env["inb.ticket"].create({"name": "Invoice"})
    with SmtpSink() as sink:
        sink.configure(env)
        message_id = ticket.message_post("Your invoice", recipient_ids=[bob.id])
        run_jobs(env)
        assert sink.wait(1)
    message = env["mail.message"].browse(message_id)
    assert message.email_state == "sent"
    report = textwrap.dedent(f"""\
        From: MAILER-DAEMON@mx.example.com
        To: noreply@example.com
        Subject: Undelivered Mail Returned to Sender
        Message-ID: <bounce-1@mx.example.com>
        MIME-Version: 1.0
        Content-Type: multipart/report; report-type=delivery-status; boundary="B"

        --B
        Content-Type: text/plain

        Your message could not be delivered.

        --B
        Content-Type: message/delivery-status

        Reporting-MTA: dns; mx.example.com

        Final-Recipient: rfc822; Bob@Example.com
        Action: failed
        Status: 5.1.1
        Diagnostic-Code: smtp; 550 5.1.1 User unknown

        --B
        Content-Type: text/rfc822-headers

        Message-ID: {message.message_id}
        Subject: Your invoice

        --B--
    """).replace("\n", "\r\n")
    result = env["mail.route"]._receive(report.encode())
    assert result == {
        "action": "bounce",
        "messages": [message.id],
        "addresses": ["bob@example.com"],
    }
    assert message.email_state == "failed"
    assert message.email_error == "Bounced: bob@example.com (550 5.1.1 User unknown)"
    assert bob.email_bounced
    bob.email = "robert@example.com"
    assert not bob.email_bounced


def test_route_checks(env):
    with pytest.raises(ValidationError, match="have no messages"):
        env["mail.route"].create({"address": "plain", "model": "inb.plain"})
    with pytest.raises(ValidationError, match="invalid defaults"):
        env["mail.route"].create({"address": "x", "model": "inb.ticket", "defaults": "[1]"})


def test_receiving_many_emails_queries(env):
    """Each email costs the same queries, however many came before."""
    env["mail.route"].create({"address": "bulk", "model": "inb.ticket"})

    def receive(n: int) -> None:
        raw = email_bytes("same@sender.example", f"bulk@{DOMAIN}", f"Subject {n}", "Body",
                          f"<bulk{n}@sender.example>")  # fmt: skip
        env["mail.route"]._receive(raw)
        env.flush_all()

    receive(0)
    before = env.cr.query_count
    receive(1)
    first = env.cr.query_count - before
    with assert_query_count(env, first):
        receive(2)
    with assert_query_count(env, first):
        receive(3)


@pytest.fixture
def client(registry, addons):
    config = Config.load(
        {"addons_path": [str(addons)], "data_dir": str(registry.data_dir)}, environ={}
    )
    catalogue = StaticDatabases({"inb": registry.database}, default="")
    registries = Registries(addons_path=[addons], data_dir=registry.data_dir)
    server = Server(config, databases=catalogue, registries=registries)
    try:
        with TestClient(server.app(), headers={"X-Modora-Database": "inb"}) as test_client:
            yield test_client
    finally:
        registries.close()


def test_http_inbound(registry, client):
    with registry.environment() as env:
        env["sys.config"].set_param("mail.inbound_secret", "s3cret")
        route = env["mail.route"].create({"address": "web-intake", "model": "inb.ticket"})
    raw = email_bytes("web@sender.example", f"web-intake@{DOMAIN}", "From the web", "Hello",
                      "<h1@sender.example>")  # fmt: skip
    try:
        headers = {"Content-Type": "message/rfc822"}
        response = client.post("/mail/inbound", content=raw, headers=headers)
        assert response.status_code == 403
        bad = {**headers, SIGNATURE_HEADER: sign("wrong", raw)}
        assert client.post("/mail/inbound", content=raw, headers=bad).status_code == 403
        good = {**headers, SIGNATURE_HEADER: sign("s3cret", raw)}
        response = client.post("/mail/inbound", content=raw, headers=good)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["action"] == "new"
        again = client.post("/mail/inbound", content=raw, headers=good)
        assert again.json() == {"action": "duplicate"}
        with registry.environment() as env:
            ticket = env["inb.ticket"].browse(result["res_id"])
            assert ticket.name == "From the web"
            assert "Hello" in _emails(ticket)[0]["body"]
    finally:
        with registry.environment() as env:
            env["inb.ticket"].search([("name", "=", "From the web")]).unlink()
            env["mail.route"].browse(route.id).unlink()
            env["sys.config"].set_param("mail.inbound_secret", None)
