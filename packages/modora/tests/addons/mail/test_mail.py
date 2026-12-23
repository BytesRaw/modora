# SPDX-License-Identifier: Apache-2.0
"""P7.5: the mail addon: threads, followers, activities, templates and email through jobs."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

import modora.addons
from modora.exceptions import AccessError, UserError
from modora.modules.discovery import forget_addons
from modora.orm import Environment
from modora.tests import run_jobs
from modora.tests.smtp import SmtpSink
from modora.tools.html import html_to_text, sanitize_html, text_to_html
from modora.views.validation import ViewError

ADDON = {
    "__manifest__.py": """\
        {"name": "Mail test", "version": "0.1.0", "depends": ["mail"],
         "data": ["security/sys.access.csv", "data/templates.py"]}
    """,
    "__init__.py": "from . import models, reports\n",
    "models.py": """\
        from modora import fields, models, ui, view


        class Ticket(models.Model):
            _name = "mt.ticket"
            _inherit = ["mail.thread"]
            _description = "Ticket"

            name = fields.Char(required=True)
            contact_id = fields.Many2one("contact.contact")
            amount = fields.Float(digits=(16, 2))
            secret = fields.Char(groups="base.group_admin")

            @view(id="ticket_form", type="form")
            def _view_form(self):
                return ui.form(ui.sheet(ui.group(ui.field("name"), name="main")), ui.chatter())
    """,
    "reports.py": """\
        from modora import models, report


        class Ticket(models.Model):
            _inherit = "mt.ticket"

            @report(id="report_ticket", name="Ticket", filename=lambda t: f"Ticket {t.name}.pdf")
            def _report_ticket(self):
                return report.document(report.for_each(self, lambda t: report.page(
                    report.title(t.name))))
    """,
    "data/templates.py": """\
        from modora.data import record

        RECORDS = [
            record("template_ticket", "mail.template", name="Ticket", model="mt.ticket",
                   subject="Ticket {{ object.name }}",
                   body_html="<p>Hello {{ object.contact_id.name }}, total "
                             "{{ format_number(object.amount, 2) }} {{ object.note }}</p>",
                   email_to="extra@example.com", recipient_field="contact_id",
                   report="mailtest.report_ticket"),
        ]
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_ticket_user,Tickets,mt.ticket,base.group_user,crud,"[('create_uid', '=', uid)]"
    """,
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("mail_addons")
    for relative, content in ADDON.items():
        target = folder / "mailtest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["mailtest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("mailtest", with_demo=True, addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def sink(env):
    with SmtpSink() as sink:
        sink.configure(env)
        yield sink


def _ticket(env, **values):
    alice = env.ref("contact.person_alice")
    return env["mt.ticket"].create({"name": "T1", "contact_id": alice.id, **values})


# ---------------------------------------------------------------- html helpers


def test_sanitize_html():
    dirty = (
        '<p onclick="x()">Hi <b>there</b><script>alert(1)</script>'
        '<a href="javascript:alert(1)">bad</a> <a href="https://example.com">ok</a>'
        '<img src="http://tracker/x.png"><img src="https://cdn/x.png">'
        "<style>p{}</style><iframe src=x>in</iframe></p><div>open"
    )
    clean = sanitize_html(dirty)
    assert "<script" not in clean and "alert(1)" not in clean and "onclick" not in clean
    assert "<style" not in clean and "<iframe" not in clean and ">in<" not in clean
    assert ">bad</a>" in clean and "javascript" not in clean
    assert '<a href="https://example.com" rel="noopener noreferrer" target="_blank">ok</a>' in clean
    assert '<img src="https://cdn/x.png">' in clean and "http://tracker" not in clean
    assert "<img>" not in clean  # an image without an allowed source is dropped
    assert clean.endswith("<div>open</div>")
    assert text_to_html("a <b>\nb\n\nc") == "<p>a &lt;b&gt;<br>b</p><p>c</p>"
    assert html_to_text("<p>a<br>b</p><p>c &amp; d</p>") == "a\nb\nc & d"


# ---------------------------------------------------------------- threads


def test_post_notes_and_comments_to_followers(env, sink):
    ticket = _ticket(env)
    alice, bob = env.ref("contact.person_alice"), env.ref("contact.person_omar")
    bob.email = "bob@example.com"
    ticket.message_subscribe([alice.id, bob.id, alice.id])
    note_id = ticket.message_post("internal <b>only</b>", message_type="note")
    comment_id = ticket.message_post("Hello\n\nfollowers", subject="News")
    chatter = ticket.message_fetch()
    assert chatter["channel"] == f"mail.thread:mt.ticket:{ticket.id}"
    assert [m["id"] for m in chatter["messages"]] == [comment_id, note_id]
    note, comment = env["mail.message"].browse([note_id, comment_id])
    assert note.body == "<p>internal &lt;b&gt;only&lt;/b&gt;</p>" and not note.email_state
    assert comment.email_state == "outgoing"
    assert set(comment.recipient_ids) == {alice, bob}
    assert {f["name"] for f in chatter["followers"]} == {alice.display_name, bob.display_name}
    jobs = env["sys.job"].search([("model", "=", "mail.message"), ("record_ids", "!=", False)])
    assert run_jobs(env) >= 1
    assert sink.wait(1)
    assert comment.email_state == "sent"
    received = sink.received[-1]
    assert set(received.recipients) == {alice.email, "bob@example.com"}
    assert received.message["Subject"] == "News"
    text = received.message.get_body(("plain",)).get_content()
    assert "Hello" in text and "followers" in text
    assert jobs.filtered(lambda j: j.state == "done")
    ticket.message_unsubscribe([bob.id])
    assert [f["name"] for f in ticket.message_fetch()["followers"]] == [alice.display_name]


def test_failed_sending_is_retried_then_marked(env):
    env["sys.config"].set_param("mail.transport", "smtp")
    env["sys.config"].set_param("mail.smtp_host", "127.0.0.1")
    env["sys.config"].set_param("mail.smtp_port", "9")  # nothing listens there
    ticket = _ticket(env)
    ticket.message_subscribe([env.ref("contact.person_alice").id])
    message = env["mail.message"].browse(ticket.message_post("hi"))
    job = env["sys.job"].search([("model", "=", "mail.message")], order="id desc", limit=1)
    job.max_retries = 1
    run_jobs(env)
    assert (job.state, job.retry, message.email_state) == ("pending", 1, "outgoing")
    from datetime import timedelta

    from modora.orm.fields import Datetime

    run_jobs(env, now=Datetime.now() + timedelta(hours=1))
    assert job.state == "done"  # the last attempt records the failure on the message
    assert message.email_state == "failed" and message.email_error
    message.retry_send()
    assert message.email_state == "outgoing"


def test_template_with_report_attachment(env, sink):
    ticket = _ticket(env, name="T<2>", amount=1234.5)
    [message_id] = ticket.message_post_with_template("mailtest.template_ticket")
    message = env["mail.message"].browse(message_id)
    assert message.subject == "Ticket T<2>"
    assert message.body == "<p>Hello Alice Martin, total 1,234.50 </p>"  # unknown fields: empty
    assert message.email_to == "extra@example.com"
    assert message.recipient_ids == env.ref("contact.person_alice")
    [attachment] = message.attachment_ids
    assert attachment.name == "Ticket T_2_.pdf" and attachment.content.startswith(b"%PDF")
    run_jobs(env)
    assert sink.wait(1)
    received = sink.received[-1].message
    assert set(sink.received[-1].recipients) == {"alice@bluefin.example", "extra@example.com"}
    [part] = list(received.iter_attachments())
    assert part.get_filename() == "Ticket T_2_.pdf"
    assert part.get_content().startswith(b"%PDF")
    preview = env.ref("mailtest.template_ticket").preview(ticket.id)
    assert preview["subject"] == "Ticket T<2>"


def test_templates_see_field_values_only(env):
    ticket = _ticket(env, secret="s3cret")
    template = env.ref("mailtest.template_ticket")
    template.body_html = "{{ object.unlink }}|{{ object._fields }}|{{ object.name }}"
    assert template._render(ticket)["body_html"] == "||T1"
    template.body_html = "{{ object.secret }}"
    demo = env.ref("base.user_demo")
    as_demo = ticket.with_user(demo.id)
    assert template.with_user(demo.id).sudo()._render(as_demo.sudo())["body_html"] == "s3cret"
    template.body_html = "{% for i in range(10000000) %}x{% endfor %}"
    with pytest.raises(UserError, match="could not be rendered"):
        template._render(ticket)
    template.body_html = "{{ object.name"
    with pytest.raises(UserError):
        template._render(ticket)


def test_file_transport(env, registry):
    env["sys.config"].set_param("mail.transport", "file")
    ticket = _ticket(env)
    ticket.message_subscribe([env.ref("contact.person_alice").id])
    ticket.message_post("to a file")
    run_jobs(env)
    folder = Path(registry.data_dir) / "mail" / registry.database.name
    files = sorted(folder.glob("*.eml"))
    assert files and b"to a file" in files[-1].read_bytes()


def test_activities(env):
    ticket = _ticket(env)
    demo = env.ref("base.user_demo")
    [activity_id] = ticket.activity_schedule("Call back", "2000-01-01", user_id=demo.id)
    activity = env["mail.activity"].browse(activity_id)
    assert activity.state == "overdue"
    [entry] = ticket.message_fetch()["activities"]
    assert (entry["summary"], entry["state"], entry["user"]) == ("Call back", "overdue", demo.name)
    activity.action_done("Reached them")
    assert not activity.exists()
    [message] = ticket.message_fetch()["messages"]
    assert "Done: Call back" in message["body"] and "Reached them" in message["body"]
    assert message["message_type"] == "notification"


def test_thread_access_follows_the_record(env):
    demo = env.ref("base.user_demo")
    mine = env["mt.ticket"].with_user(demo.id).create({"name": "mine"})
    theirs = _ticket(env)
    mine.message_post("ok")
    assert len(mine.message_fetch()["messages"]) == 1
    with pytest.raises(AccessError):
        theirs.with_user(demo.id).message_post("nope")
    with pytest.raises(AccessError):
        theirs.with_user(demo.id).message_fetch()
    channels = env["sys.bus"].with_user(demo.id)._check_channels(
        [f"mail.thread:mt.ticket:{mine.id}", f"mail.thread:mt.ticket:{theirs.id}",
         "mail.thread:nope.model:1", "mail.thread:mt.ticket:x"]
    )  # fmt: skip
    assert channels == [f"mail.thread:mt.ticket:{mine.id}"]
    with pytest.raises(UserError):
        mine.message_post("x", message_type="email")


def test_unlink_removes_the_thread(env):
    ticket = _ticket(env)
    ticket.message_post("bye", message_type="note")
    ticket.message_subscribe([env.ref("contact.person_alice").id])
    ticket.activity_schedule("x")
    key = [("res_model", "=", "mt.ticket"), ("res_id", "=", ticket.id)]
    ticket.unlink()
    for model in ("mail.message", "mail.follower", "mail.activity"):
        assert not env[model].search(key)


def test_chatter_view(env):
    form = env["mt.ticket"].get_views([[None, "form"]])["views"]["form"]["arch"]
    assert [child["tag"] for child in form["children"]] == ["sheet", "chatter"]
    from modora import ui
    from modora.views.validation import validate

    with pytest.raises(ViewError, match=r"mail\.thread"):
        validate(ui.form(ui.chatter()), env.registry["contact.tag"], view="x.y")


def test_a_test_email_from_the_settings(env) -> None:
    admin = env.ref("base.user_admin")
    admin.email = "admin@example.com"
    settings = env["sys.settings"].with_user(admin)
    with SmtpSink() as smtp:
        page = settings.create({"mail_transport": "smtp", "mail_smtp_host": smtp.host,
                                "mail_smtp_port": smtp.port, "mail_smtp_encryption": "none",
                                "mail_default_from": "modora@example.com"})  # fmt: skip
        page.action_test_email()
        [sent] = smtp.messages
    assert "Test email from Modora" in str(sent)
    assert page.mail_test_result.startswith("Sent to admin@example.com")
    # nobody listens there any more: said in words, with the error itself behind them
    with pytest.raises(UserError, match=r"does not answer: .*ConnectionRefusedError"):
        page.action_test_email()
    page.mail_transport = "none"
    with pytest.raises(UserError, match="not sent"):
        page.action_test_email()
    admin.email = False
    with pytest.raises(UserError, match="no email address"):
        page.action_test_email()
    with pytest.raises(AccessError):
        page.with_user(env.ref("base.user_demo")).action_test_email()
