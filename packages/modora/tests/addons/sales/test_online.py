# SPDX-License-Identifier: Apache-2.0
# pyright: reportOptionalMemberAccess=false
"""Quotations by email and behind private links: reading, asking, signing, declining."""

from __future__ import annotations

import base64
import re
import struct
import zlib
from datetime import timedelta
from hashlib import sha256
from html import unescape

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.exceptions import AccessError, UserError
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.orm import Command, Environment, fields
from modora.tests.smtp import SmtpSink


@pytest.fixture(scope="module")
def site(install_modules):
    """A served database of its own, as requests commit: ``(client, registry)``."""
    with install_modules("sales") as registry:
        registries = Registries(data_dir=registry.data_dir)
        server = Server(Config.load({}, environ={}), registries=registries,
                        databases=StaticDatabases({"site": registry.database}))  # fmt: skip
        try:
            with TestClient(server.app()) as client:
                yield client, registry
        finally:
            registries.close()


@pytest.fixture
def env(site):
    """An environment that sees what requests committed; ``env.cr.commit()`` shows them its own."""
    cr = site[1].cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def client(site):
    return site[0]


@pytest.fixture
def sent(env, quote, shop):
    """A quotation that was sent, with a link to it: ``sent(…) -> (order, path, link)``."""

    def make(*lines, **values):
        order = quote(*lines, user_id=env.uid, **values)
        order.action_mark_sent()
        link, address = order._link_issue(shop.alice)
        env.cr.commit()
        return order, "/link/" + address.partition("/link/")[2], link

    return make


def seen_values(page: str) -> dict[str, str]:
    """The hidden values a browser sends back with a signature."""
    form = page.partition('value="sign">')[2].partition("</form>")[0]
    return dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', form))


def png(width: int = 60, height: int = 20) -> str:
    """A white picture, as the pad of the page sends its drawing."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    head = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    rows = (b"\0" + b"\xff" * width) * height
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head)
    data += chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(data).decode()


def refresh(env):
    env.cr.commit()
    env.invalidate_all()


# ---------------------------------------------------------------- the link
def test_the_page_shows_the_quotation_and_nothing_else(env, client, sent, quote, shop):
    order, path, link = sent(
        (shop.desk, 1), {"kind": "note", "description": "Mind <the> gap"}, intro="Hello & welcome"
    )  # fmt: skip
    other = quote(contact_id=shop.bob.id)
    env.cr.commit()
    answer = client.get(path)
    page = answer.text
    assert answer.status_code == 200
    for text in (order.name, "Desk", "Mind &lt;the&gt; gap", "Hello &amp; welcome", "Alice"):
        assert text in page
    for text in ("Bob", other.name, "Margin", "alice@example.com", "250"):
        assert text not in page
    headers = answer.headers
    assert headers["cache-control"] == "no-store" and headers["referrer-policy"] == "no-referrer"
    assert "noindex" in headers["x-robots-tag"]
    assert "default-src 'none'" in headers["content-security-policy"]
    assert "set-cookie" not in headers
    assert client.get(path + "/document").content.startswith(b"%PDF")
    client.get(path)
    refresh(env)
    assert (link.open_count, order.link_count) == (2, 1)
    # the database does not hold the address
    token = path.removeprefix("/link/").partition("?")[0]
    assert token not in str(link.read()) and link.token_hash != token


def test_the_log_does_not_tell_addresses(client, sent, caplog):
    _order, path, _link = sent()
    with caplog.at_level("INFO", logger="modora.http"):
        client.post(path + "/nothing", data={})
    assert "/link/" in caplog.text and path.partition("?")[0] not in caplog.text


def test_links_end(env, client, sent):
    order, path, link = sent()
    unknown = client.get("/link/" + "x" * 43)
    assert unknown.status_code == 404
    link.expires = fields.Datetime.now() - timedelta(seconds=1)
    env.cr.commit()
    for call in (client.get(path), client.get(path + "/document"),
                 client.post(path, data={"action": "ask", "message": "Hi"})):  # fmt: skip
        assert call.status_code == 404 and call.text == unknown.text
    again, address = order._link_issue(order.contact_id)
    env.cr.commit()
    path = "/link/" + address.partition("/link/")[2]
    assert client.get(path).status_code == 200
    order.action_withdraw_links()
    env.cr.commit()
    assert client.get(path).status_code == 404 and not again.works
    refresh(env)
    assert order.link_count == 0


def test_drafts_are_not_shown(env, client, sent):
    order, path, _link = sent()
    order.action_revise()
    env.cr.commit()
    page = client.get(path).text
    assert "being prepared" in page and "Desk" not in page
    assert client.get(path + "/document").status_code == 404
    data = {"action": "sign", "name": "Alice Ames", "version": "2"}
    assert client.post(path, data=data).status_code == 422


# ---------------------------------------------------------------- what customers do
def test_asking(env, client, sent):
    order, path, _link = sent()
    answer = client.post(path, data={"action": "ask", "message": "Is it <b>oak</b>?"})
    assert answer.status_code == 200 and "We have your message" in answer.text
    refresh(env)
    body = order.message_fetch()["messages"][0]["body"]
    assert "Is it &lt;b&gt;oak&lt;/b&gt;?" in body and "Alice" in body
    assert client.post(path, data={"action": "ask", "message": " "}).status_code == 422
    assert client.post(path, data={"action": "action_cancel"}).status_code == 422


def test_choosing_options_and_signing(env, client, sent, shop):
    order, path, _link = sent(
        (shop.desk, 1), {"product_id": shop.lamp.id, "quantity": 2, "optional": True}
    )  # fmt: skip
    option = order.line_ids[1]
    old = seen_values(client.get(path).text)
    answer = client.post(path, data={"action": "choose", f"option_{option.id}": "1"})
    page = answer.text
    assert answer.status_code == 200 and "checked" in page
    refresh(env)
    assert option.chosen and order.total == 552
    # the screen of before the choice signs nothing
    data = {"action": "sign", "name": "Alice Ames"}
    stale = client.post(path, data={**old, **data})
    assert stale.status_code == 422 and "changed in the meantime" in stale.text
    assert 'value="Alice Ames"' in stale.text
    given = seen_values(page)
    assert client.post(path, data={**given, **data, "name": " "}).status_code == 422
    assert client.post(path, data={**given, **data, "drawing": "data:x"}).status_code == 422
    signed = client.post(path, data={**given, **data, "drawing": png()})
    assert signed.status_code == 200 and "Signed by Alice Ames" in signed.text
    refresh(env)
    assert order.state == "confirmed" and order.is_signed
    signature = order.signature_ids
    assert (signature.name, signature.total, signature.contact_id) == (
        "Alice Ames", 552, shop.alice,
    )  # fmt: skip
    assert signature.checksum == sha256(signature.document).hexdigest()
    # twice does nothing more
    assert client.post(path, data={**given, **data}).status_code == 422
    refresh(env)
    assert len(order.signature_ids) == 1
    copy = env["mail.message"].search(
        [("res_model", "=", "sales.order"), ("res_id", "=", order.id),
         ("message_type", "=", "email")]
    )  # fmt: skip
    assert copy.recipient_ids == shop.alice and len(copy.attachment_ids) == 1
    assert client.get(path + "/document").content == signature.document


def test_a_signed_document_stays(env, client, sent, shop):
    order, path, _link = sent()
    data = {"action": "sign", "name": "Alice Ames", **seen_values(client.get(path).text)}
    assert client.post(path, data=data).status_code == 200
    refresh(env)
    signature, kept = order.signature_ids, order.signature_ids.document
    files = env["sys.attachment"].search(
        [("res_model", "=", "sales.signature"), ("res_id", "=", signature.id)]
    )  # fmt: skip
    assert files
    for change in (
        lambda: signature.write({"name": "Mallory"}),
        lambda: signature.write({"document": b"%PDF other"}),
        lambda: signature.unlink(),
        lambda: files.write({"name": "x"}),
        lambda: files.unlink(),
    ):
        with pytest.raises(UserError), env.cr.savepoint():
            change()
        env.invalidate_all()
    shop.desk.name = "Table"
    env.company.name = "Another name"
    order.action_revise()
    order.line_ids[0].price = 1
    env.flush_all()
    env.invalidate_all()
    assert signature.document == kept and signature._is_intact()
    assert not order.is_signed, "the new version is not signed"
    order.action_cancel()
    with pytest.raises(UserError, match="was signed"):
        order.unlink()


def test_declining(env, client, sent):
    order, path, _link = sent()
    answer = client.post(path, data={"action": "decline", "reason": "Too dear"})
    assert "Thank you for telling us" in answer.text
    refresh(env)
    assert (order.state, order.decline_reason) == ("declined", "Too dear")
    assert not order.signature_ids


def test_an_expired_quotation_is_read_but_not_signed(env, client, sent):
    order, path, _link = sent(valid_until=fields.Date.today(env["sales.order"]))
    given = seen_values(client.get(path).text)
    order.valid_until -= timedelta(days=1)
    env.cr.commit()
    page = client.get(path).text
    assert "has expired" in page and 'value="sign"' not in page
    data = {"action": "sign", "name": "Alice Ames", **given}
    assert client.post(path, data=data).status_code == 422


def test_too_many_messages_are_refused(env, client, sent):
    _order, path, _link = sent()
    codes = [client.post(path, data={"action": "ask", "message": f"No {i}"}).status_code
             for i in range(31)]  # fmt: skip
    assert codes[0] == 200 and codes[-1] == 429


# ---------------------------------------------------------------- sending
def test_sending_by_email(env, client, quote, shop):
    order = quote(user_id=env.uid)
    wizard = env["sales.send"].with_context(active_id=order.id).create({})
    assert wizard.contact_ids == shop.alice and order.name in wizard.subject
    assert "Dear Alice" in wizard.body and "1,012.00" in wizard.body
    wizard.contact_ids = shop.alice | shop.bob
    with SmtpSink() as smtp:
        config = env["sys.config"]
        config.set_param("mail.smtp_host", smtp.host)
        config.set_param("mail.smtp_port", str(smtp.port))
        wizard.action_send()
        assert order.state == "sent"
        messages = env["mail.message"].search(
            [("res_model", "=", "sales.order"), ("res_id", "=", order.id),
             ("message_type", "=", "email")]
        )  # fmt: skip
        links = env["mail.link"].search([("res_id", "=", order.id)])
        assert len(messages) == len(links) == 2 and all(links.mapped("pending"))
        messages._send()
        env.flush_all()
        mails = smtp.messages
    assert {mail["To"] for mail in mails} == {
        "Alice <alice@example.com>", "Bob <bob@example.com>",
    }  # fmt: skip
    env.cr.commit()
    env.invalidate_all()
    assert not any(links.mapped("pending")), "the address is gone once the email left"
    addresses = []
    for mail in mails:
        html = mail.get_body(("html",)).get_content()
        addresses.append(unescape(re.search(r'href="([^"]*/link/[^"]*)"', html).group(1)))
        assert [part.get_content_type() for part in mail.iter_attachments()] == ["application/pdf"]
    assert len(set(addresses)) == 2
    for address in addresses:
        token = address.partition("/link/")[2]
        assert client.get("/link/" + token).status_code == 200
        assert not any(token[:43] in message.body for message in messages)


def test_sending_needs_an_address(env, quote, shop):
    shop.alice.email = False
    order = quote()
    wizard = env["sales.send"].with_context(active_id=order.id).create({})
    assert not wizard.contact_ids
    with pytest.raises(UserError, match="Choose who"):
        wizard.action_send()
    wizard.contact_ids = shop.alice
    with pytest.raises(UserError, match="no email address"):
        wizard.action_send()
    assert order.state == "draft"


def test_only_who_may_write_the_order_makes_links(env, quote, people):
    order = quote(user_id=people.anna.id)
    order.action_mark_sent()
    stranger = env["auth.user"].create({
        "name": "Eve", "login": "eve", "group_ids": [
            Command.set([env.ref("sales.group_own").id])],
    })  # fmt: skip
    mine = order.with_user(people.anna)
    assert "/link/" in mine.action_open_online()["url"]
    assert mine.env["mail.link"].search([]).res_id == order.id
    with pytest.raises(AccessError):
        order.with_user(stranger).action_open_online()
    assert not env(user=stranger.id, su=False)["mail.link"].search([])
