# SPDX-License-Identifier: Apache-2.0
"""P11.3: the inbox: mentions, assignments, followed records and due activities, live unread
counts, and email or daily digest notifications."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

import modora.addons
from modora.exceptions import AccessError, UserError
from modora.modules.discovery import forget_addons
from modora.orm import Environment, fields
from modora.tests import assert_query_count, run_jobs
from modora.tests.smtp import SmtpSink

ADDON = {
    "__manifest__.py": """\
        {"name": "Inbox test", "version": "0.1.0", "depends": ["mail"],
         "data": ["security/sys.access.csv", "data/actions.py"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models


        class Task(models.Model):
            _name = "ibx.task"
            _inherit = ["mail.thread"]
            _description = "Task"

            name = fields.Char(required=True)
            user_id = fields.Many2one("auth.user", string="Assignee", tracking=True)
    """,
    "data/actions.py": """\
        from modora.data import action

        RECORDS = [action("action_tasks", "Tasks", "ibx.task", path="tasks")]
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_task_user,Tasks,ibx.task,base.group_user,crud,"['|', ('user_id', '=', uid), ('create_uid', '=', uid)]"
        access_task_admin,Tasks,ibx.task,base.group_admin,crud,
    """,
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("inbox_addons")
    for relative, content in ADDON.items():
        target = folder / "inboxtest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["inboxtest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("inboxtest", with_demo=True, addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def users(env):
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    admin.email, demo.email = "admin@example.com", "demo@example.com"
    return admin, demo


def _items(env, user):
    return env["mail.inbox"].search([("user_id", "=", user.id)])


def _pushed(env, uid):
    """The unread counts queued on the user's bus channel in this transaction."""
    return [
        row["message"]["payload"]["unread"]
        for row in env.cr.precommit.data.get("sys.bus", [])
        if row["channel"] == f"user:{uid}" and row["message"]["type"] == "mail.inbox/changed"
    ]


def test_mentions_reach_users_who_may_read(env, users):
    admin, demo = users
    task = env["ibx.task"].with_user(admin).create({"name": "Fix the roof", "user_id": demo.id})
    private = env["ibx.task"].with_user(admin).create({"name": "Budget"})
    task.with_user(admin).message_post("@Demo can you check?", mention_ids=[demo.id])
    private.with_user(admin).message_post("@Demo secret", mention_ids=[demo.id])
    [item] = _items(env, demo).filtered(lambda i: i.kind == "mention")
    assert item.res_id == task.id and item.summary == "Administrator mentioned you"
    assert "can you check" in item.body and item.url == f"/web/tasks/{task.id}"
    assert _pushed(env, demo.id)[-1] == len(_items(env, demo))  # the live counter

    data = env["mail.inbox"].with_user(demo).load()
    assert data["unread"] == len(_items(env, demo))
    assert data["items"][0]["kind"] == "mention"
    assert data["items"][0]["author"] == "Administrator"
    env["mail.inbox"].with_user(demo).browse(item.id).mark_read()
    assert env["mail.inbox"].with_user(demo).unread_count() == data["unread"] - 1
    # nobody reads or marks another user's items
    with pytest.raises(AccessError):
        env["mail.inbox"].with_user(demo).browse(_items(env, admin).ids or [0]).read(["summary"])
    env["mail.inbox"].with_user(demo).mark_all_read()
    assert env["mail.inbox"].with_user(demo).unread_count() == 0


def test_items_are_in_the_language_of_who_reads_them(env, users):
    admin, demo = users
    env["sys.lang"].with_context(active_test=False).search([("code", "=", "ar_SA")]).active = True
    demo.lang = "ar_SA"
    task = env["ibx.task"].with_user(admin).create({"name": "Fix the roof"})
    task.with_user(admin).write({"user_id": demo.id})  # who may then read it
    env.flush_all()
    task.with_user(admin).message_post("@Demo can you check?", mention_ids=[demo.id])
    items = _items(env, demo)
    mention = items.filtered(lambda i: i.kind == "mention")
    assert mention.summary == "أشار إليك Administrator"  # and the author reads English
    assert mention._who() == "أشار إليك Administrator"
    page = mention._build_email(demo, "x").get_body(("html",))
    assert page is not None and "dir='rtl'" in page.get_content()
    [assigned] = items.filtered(lambda i: i.kind == "assignment")
    assert assigned.summary == "أُسند إليك Fix the roof"


def test_followers_assignments_and_due_activities(env, users):
    admin, demo = users
    task = env["ibx.task"].with_user(demo).create({"name": "Order paint"})
    task.with_user(demo).message_follow()
    assert task.with_user(demo).message_fetch()["following"]
    assert demo.contact_id.email == "demo@example.com"

    task.with_user(admin).message_post("Paint arrives Monday", message_type="note")
    task.with_user(demo).message_post("Thanks")  # no item for one's own message
    kinds = _items(env, demo).mapped("kind")
    assert kinds == ["message"]

    # a mentioned follower gets one item: the mention
    task.with_user(admin).message_post("@Demo please confirm", mention_ids=[demo.id])
    assert sorted(_items(env, demo).mapped("kind")) == ["mention", "message"]

    # assignments: a tracked user field, and an activity planned by someone else
    task.with_user(admin).write({"user_id": admin.id})
    env.flush_all()
    assert not _items(env, admin)  # assigned to oneself
    task.with_user(admin).write({"user_id": demo.id})
    env.flush_all()
    task.with_user(admin).activity_schedule("Buy brushes", "2000-01-01", user_id=demo.id)
    assigned = _items(env, demo).filtered(lambda i: i.kind == "assignment")
    assert sorted(assigned.mapped("summary")) == [
        "Administrator: Buy brushes", "Order paint was assigned to you",
    ]  # fmt: skip

    # due activities, once each
    assert env["mail.activity"]._cron_due() == 1
    assert env["mail.activity"]._cron_due() == 0
    assert _items(env, demo).filtered(lambda i: i.kind == "activity").summary == "Due: Buy brushes"

    task.with_user(demo).message_unfollow()
    assert not task.with_user(demo).message_fetch()["following"]


def test_my_activities_for_the_bell(env, users):
    """P16.9: the bell's Activities tab: the user's activities soonest first with the record's
    name and address; names only of records the user may read; Tomorrow moves the date."""
    from datetime import timedelta

    admin, demo = users
    mine = env["ibx.task"].with_user(demo).create({"name": "Paint the fence"})
    other = env["ibx.task"].with_user(admin).create({"name": "Secret budget"})
    today = fields.Date.today()
    mine.with_user(demo).activity_schedule("Buy paint", today.isoformat(), user_id=demo.id)
    mine.with_user(demo).activity_schedule("Call the painter", "2000-01-01", user_id=demo.id)
    mine.with_user(demo).activity_schedule("For the admin", today.isoformat(), user_id=admin.id)
    other.activity_schedule("Hidden record", (today + timedelta(days=3)).isoformat(),
                            user_id=demo.id)  # fmt: skip
    rows = env["mail.activity"].with_user(demo).load_mine()
    assert [r["summary"] for r in rows] == ["Call the painter", "Buy paint", "Hidden record"]
    assert [r["state"] for r in rows] == ["overdue", "today", "planned"]
    assert rows[0]["record_name"] == "Paint the fence"
    assert rows[0]["url"] == f"/web/tasks/{mine.id}"
    assert rows[0]["model_label"] == "Task"
    assert rows[2]["record_name"] == ""  # the demo user may not read the admin's task

    late = env["mail.activity"].with_user(demo).browse(rows[0]["id"])
    late.action_tomorrow()
    assert late.date_deadline == today + timedelta(days=1)
    assert late.state == "planned"


def _text(message) -> str:
    body = message.get_body(("plain",))
    assert body is not None
    return body.get_content()


def test_email_and_daily_digest(env, users):
    admin, demo = users
    with SmtpSink() as sink:
        sink.configure(env)
        env["sys.config"].set_param("web.base_url", "https://erp.example.com/")
        demo.with_user(demo).update_preferences({"notify_by": "email"})
        task = env["ibx.task"].with_user(admin).create({"name": "Tiles", "user_id": demo.id})
        task.with_user(admin).message_post("@Demo hello", mention_ids=[demo.id])
        [item] = _items(env, demo)
        assert item.email_state == "pending"
        run_jobs(env)
        assert sink.wait(1)
        message = sink.received[-1].message
        assert message["To"] == "Demo User <demo@example.com>"
        assert message["Subject"] == "Administrator mentioned you"
        assert f"https://erp.example.com/web/tasks/{task.id}" in _text(message)
        assert item.email_state == "sent"

        # a follower already emailed the message itself gets no second email
        task.with_user(demo).message_follow()
        task.with_user(admin).message_post("For the followers")
        followed = _items(env, demo).filtered(lambda i: i.kind == "message")
        assert followed.email_state == "none"

        run_jobs(env)  # the followers' email of that message
        assert sink.wait(2)

        # the digest: one email a day with every pending item
        task.with_user(demo).message_unfollow()
        demo.with_user(demo).update_preferences({"notify_by": "digest"})
        received = len(sink.received)
        task.with_user(admin).message_post("@Demo one", mention_ids=[demo.id])
        task.with_user(admin).message_post("@Demo two", mention_ids=[demo.id])
        run_jobs(env)
        assert len(sink.received) == received  # nothing sent at once
        assert env["mail.inbox"]._cron_digest() == 1
        assert sink.wait(received + 1)
        digest = sink.received[-1].message
        assert digest["Subject"] == "2 new notifications"
        assert _text(digest).count("mentioned you") == 2
        task.with_user(admin).message_post("@Demo three", mention_ids=[demo.id])
        assert env["mail.inbox"]._cron_digest() == 0  # already sent today
        demo.sudo().digest_date = "2000-01-01"
        assert env["mail.inbox"]._cron_digest() == 1  # the next day


def test_preference_is_self_writeable(env, users):
    _admin, demo = users
    demo.with_user(demo).update_preferences({"notify_by": "digest"})
    assert demo.notify_by == "digest"
    with pytest.raises(AccessError):
        demo.with_user(demo).update_preferences({"digest_date": "2000-01-01"})


def test_invitation_and_reset_emails(env, users):
    """P11.5: with mail, invitations and password resets go out by email."""
    _admin, demo = users
    env["sys.config"].set_param("web.base_url", "https://erp.example.com")
    with SmtpSink() as sink:
        sink.configure(env)
        assert demo.action_invite()
        env["auth.user"]._request_reset("DEMO@example.com")
        assert sink.wait(2)
    invite, reset = (_text(item.message) for item in sink.received)
    assert sink.received[0].message["Subject"] == "Your invitation"
    assert "https://erp.example.com/web/login?token=" in invite and "Your login: demo" in invite
    assert sink.received[1].message["Subject"] == "Reset your password"
    token = reset.split("token=", 1)[1].split()[0]
    user, data = env["auth.token"]._consume(token, ["reset"])
    assert (user, data["purpose"]) == (demo, "reset")


def test_files_sent_with_a_message(env, users):
    admin, demo = users
    task = env["ibx.task"].with_user(admin).create({"name": "Fix the roof", "user_id": demo.id})
    task.with_user(demo).message_follow()
    files = env["sys.attachment"].with_user(admin)
    photo, plan = files.create([{"name": "roof.png", "content": b"x"},
                                {"name": "plan.txt", "content": b"y"}])  # fmt: skip
    message_id = task.with_user(admin).message_post(attachment_ids=[photo.id, plan.id])
    # whoever reads the record reads them now, and nobody else
    assert [(f.res_model, f.res_id) for f in photo | plan] == [("ibx.task", task.id)] * 2
    [message] = task.with_user(demo).message_fetch()["messages"]
    assert message["id"] == message_id
    assert [f["name"] for f in message["attachments"]] == ["roof.png", "plan.txt"]
    assert photo.with_user(demo).read(["name"])
    # without a word, the inbox names them
    assert "roof.png, plan.txt" in _items(env, demo)[:1].body

    # a file of another record is shared as it is; one a colleague has not sent is refused
    other = env["ibx.task"].with_user(admin).create({"name": "Budget"})
    other.with_user(admin).message_post("Again", message_type="note", attachment_ids=[photo.id])
    assert photo.res_id == task.id
    draft = files.create({"name": "draft.txt", "content": b"z"})
    with pytest.raises(AccessError, match="Only files you uploaded"):
        task.with_user(demo).message_post("Mine", attachment_ids=[draft.id])
    assert not draft.res_model


def _file(env, user, name="plan.txt"):
    return env["sys.attachment"].with_user(user).create({"name": name, "content": b"x"})


def test_files_of_a_record_without_a_message(env, users):
    admin, demo = users
    task = env["ibx.task"].with_user(admin).create({"name": "Roof", "user_id": demo.id})
    hers = task.with_user(demo)
    plan = _file(env, demo)
    hers.files_add([plan.id])
    data = hers.message_fetch()
    assert data["messages"] == [] and data["can_attach"]
    [shown] = data["files"]
    assert (shown["name"], shown["author"], shown["deletable"]) == ("plan.txt", "Demo User", True)

    # what somebody else added: administrators delete it, others do not
    bid = _file(env, admin, "bid.txt")
    task.message_post(message_type="note", attachment_ids=[bid.id])
    assert {f["name"]: f["deletable"] for f in hers.message_fetch()["files"]} == {
        "bid.txt": False, "plan.txt": True}  # fmt: skip
    with pytest.raises(AccessError, match="Only who added"):
        hers.file_delete(bid.id)
    task.file_delete(plan.id)
    assert not plan.exists()
    with pytest.raises(UserError, match="no longer here"):
        hers.file_delete(plan.id)

    # a file of another record is not this record's to add or delete
    other = env["ibx.task"].with_user(admin).create({"name": "Budget"})
    with pytest.raises(UserError, match="no longer here"):
        other.file_delete(bid.id)
    with pytest.raises(UserError, match="Only files you uploaded"):
        other.files_add([bid.id])
    with pytest.raises(AccessError):
        other.with_user(demo).files_add([_file(env, demo).id])


def test_a_note_is_taken_back(env, users):
    admin, demo = users
    task = env["ibx.task"].with_user(admin).create({"name": "Roof", "user_id": demo.id})
    hers = task.with_user(demo)
    mine, kept = _file(env, admin, "secret.txt"), _file(env, admin, "kept.txt")
    note = task.message_post(
        "@Demo the code is 1234", message_type="note", mention_ids=[demo.id],
        attachment_ids=[mine.id, kept.id],
    )  # fmt: skip
    task.message_post("Again", message_type="note", attachment_ids=[kept.id])
    unread = len(_items(env, demo).filtered(lambda i: not i.is_read))
    shown = {m["id"]: m["deletable"] for m in hers.message_fetch()["messages"]}
    assert not shown[note]
    with pytest.raises(AccessError, match="Only its author"):
        hers.message_delete(note)
    task.message_delete(note)
    [left] = [m for m in hers.message_fetch()["messages"] if m["id"] == note]
    assert left["deleted"] and not left["deletable"]
    assert (left["body"], left["attachments"], left["author"]) == ("", [], "Administrator")
    assert not mine.exists() and kept.exists()  # another note shows that one
    assert not _items(env, demo).filtered(lambda i: "1234" in (i.body or ""))
    assert _pushed(env, demo.id)[-1] == unread - 1
    with pytest.raises(UserError, match="no longer here"):
        task.message_delete(note)
    # one's own, by who is no administrator
    own = hers.message_post("Oops", message_type="note")
    assert hers.message_delete(own)


def test_emails_and_changes_stay(env, users):
    admin, demo = users
    task = env["ibx.task"].with_user(admin).create({"name": "Roof", "user_id": demo.id})
    task.with_user(demo).message_follow()  # they get it by email
    offer = _file(env, admin, "offer.txt")
    sent = task.message_post("The offer", attachment_ids=[offer.id])
    task.user_id = admin.id
    env.flush_all()
    data = task.message_fetch()
    assert {m["message_type"] for m in data["messages"]} == {"comment", "notification"}
    assert not any(m["deletable"] for m in data["messages"])
    assert not data["files"][0]["deletable"]
    for message in data["messages"]:
        with pytest.raises(UserError, match="history"):
            task.message_delete(message["id"])
    for delete in (lambda: task.file_delete(offer.id), offer.unlink):
        with pytest.raises(UserError, match="sent by email"):
            delete()
    # all of it goes with the record, so that no later one can have its files
    gone = env["ibx.task"].with_user(admin).create({"name": "Gone"})
    scan = _file(env, admin, "scan.txt")
    gone.files_add([scan.id])
    gone.unlink()
    assert not scan.exists()
    # one that could not be sent has reached nobody
    env["mail.message"].browse(sent).email_state = "failed"
    task.message_delete(sent)
    assert not offer.exists()


def test_reading_a_thread_costs_the_same_with_many_files(env, users):
    admin, _demo = users
    task = env["ibx.task"].with_user(admin).create({"name": "Roof"})

    def post(*names):
        for name in names:
            task.message_post(
                name, message_type="note", attachment_ids=[_file(env, admin, name).id]
            )
        env.flush_all()
        env.invalidate_all()

    post("0.txt")
    before = env.cr.query_count
    task.message_fetch()
    once = env.cr.query_count - before
    post("1.txt", "2.txt", "3.txt")
    with assert_query_count(env, once):
        assert len(task.message_fetch()["files"]) == 4
