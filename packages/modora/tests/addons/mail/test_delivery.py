# SPDX-License-Identifier: Apache-2.0
"""P20.3: emails are sent without a database connection, and what was sent stays noted. Real
commits: this module has a database of its own."""

from __future__ import annotations

import smtplib

import pytest

from modora.addons.mail import transport
from modora.exceptions import UserError
from modora.jobs import JobRunner
from modora.modules import Registries
from modora.orm import Environment
from modora.tests.smtp import SmtpSink


@pytest.fixture
def registry(install_modules):
    with install_modules("mail") as registry:
        yield registry


@pytest.fixture
def runner(registry):
    registries = Registries()
    runner = JobRunner(registries, [registry.database])
    runner.run_pending()
    yield runner
    registries.close()


def test_a_failure_does_not_send_earlier_emails_again(registry, runner, monkeypatch):
    held = []
    real = transport._send
    refuse = ["second@example.com"]

    def send(host, port, encryption, user, password, message):
        held.append(registry.database.engine.pool.checkedout())
        if message["To"] in refuse:
            raise smtplib.SMTPServerDisconnected("gone")
        real(host, port, encryption, user, password, message)

    monkeypatch.setattr(transport, "_send", send)
    with SmtpSink() as smtp:
        with registry.environment() as env:
            env["sys.config"].set_param("mail.smtp_host", smtp.host)
            env["sys.config"].set_param("mail.smtp_port", str(smtp.port))
            messages = env["mail.message"].create([
                {"res_model": "auth.user", "res_id": 1, "email_state": "outgoing", "email_to": address, "subject": address,
                 "email_from": "modora@example.com", "body": "<p>Hi</p>"}
                for address in ("first@example.com", "second@example.com")
            ])  # fmt: skip
            job = messages.with_delay(queue="mail")._send()
        assert runner.run_pending() == 1
        with registry.environment() as env:
            messages, job = messages.with_env(env), job.with_env(env)
            assert messages.mapped("email_state") == ["sent", "outgoing"]
            assert job.state == "pending" and job.retry == 1
            job.eta = "2020-01-01 00:00:00"
        refuse.clear()
        assert runner.run_pending() == 1
        assert [mail["To"] for mail in smtp.messages] == [
            "first@example.com", "second@example.com",
        ]  # fmt: skip
    assert held == [0, 0, 0]  # no connection was in use while a mail server was asked


def test_settings_are_kept_only_when_the_test_email_leaves(registry):
    cr = registry.cursor()
    cr.releasable = True  # like a request
    try:
        env = Environment(cr, 1, {}, su=True)
        admin = env.ref("base.user_admin")
        admin.email = "admin@example.com"
        with SmtpSink() as smtp:
            values = {"mail_transport": "smtp", "mail_smtp_host": smtp.host,
                      "mail_smtp_port": smtp.port, "mail_smtp_encryption": "none"}  # fmt: skip
            page = env["sys.settings"].with_user(admin).create(values)
        with pytest.raises(UserError, match="does not answer"):
            page.action_test_email()  # nobody listens there any more
        cr.rollback()
        assert not env["sys.config"].get_param("mail.smtp_port")
        with SmtpSink() as smtp:
            page = (
                env["sys.settings"].with_user(admin).create({**values, "mail_smtp_port": smtp.port})
            )
            page.action_test_email()
            assert len(smtp.messages) == 1
            assert page.mail_test_result.startswith("Sent to")
            assert env["sys.config"].get_param("mail.smtp_port") == str(smtp.port)
    finally:
        cr.close()
