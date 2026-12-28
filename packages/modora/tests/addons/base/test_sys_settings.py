# SPDX-License-Identifier: Apache-2.0
"""P11.8: the settings framework (``sys.settings``)."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError
from modora.orm import Environment, fields, models
from modora.tests import assert_query_count


def _env(registry, uid=1):
    return Environment(registry.cursor(), uid, {}, su=uid == 1)


def test_field_options_are_checked():
    class Bad(models.TransientModel):
        _name = "test.bad_settings"

    with pytest.raises(TypeError, match="needs a Boolean field"):
        fields.Char(implies_group="x").setup_base(Bad, "flag")
    with pytest.raises(TypeError, match="only one of"):
        fields.Boolean(implies_group="x", installs_module="y").setup_base(Bad, "flag")
    with pytest.raises(TypeError, match="scalar or many2one"):
        fields.Json(config_param="x").setup_base(Bad, "flag")


def test_parameters_read_and_write(env):
    config = env["sys.config"]
    config.set_param("web.base_url", "https://erp.example.com")
    config.set_param("audit.retention_days", "30")
    with assert_query_count(env, 2):  # parameters, modules
        defaults = env["sys.settings"].default_get(
            ["web_base_url", "audit_retention_days", "module_contact", "module_locale"]
        )
    assert defaults == {
        "web_base_url": "https://erp.example.com",
        "audit_retention_days": 30,
        "module_contact": False,
        "module_locale": False,
    }
    settings = env["sys.settings"].create({"web_base_url": "https://new.example.com"})
    assert settings.audit_retention_days == 30  # the current value, as a default
    settings.write({"audit_retention_days": 0})
    assert settings.execute() is None  # nothing to install
    assert config.get_param("web.base_url") == "https://new.example.com"
    assert config.get_param("audit.retention_days") is None  # zero: the code's default


def test_only_administrators(env):
    demo = env.ref("base.user_demo")
    with pytest.raises(AccessError):
        env["sys.settings"].with_user(demo).create({})
    settings = env["sys.settings"].create({})
    with pytest.raises(AccessError):
        settings.with_user(demo).execute()
    admin = env.ref("base.user_admin")
    assert settings.with_user(admin).execute() is None


def test_settings_view_has_sections(env):
    arch = env["sys.settings"].get_views([(None, "form")])["views"]["form"]["arch"]
    assert arch["attrs"]["settings"] is True
    sheet = next(node for node in arch["children"] if node["tag"] == "sheet")
    assert [node["attrs"]["name"] for node in sheet["children"]] == ["general", "backup"]


def test_locale_and_mail_settings_install_and_grant(install_modules):
    """Saving installs a module and grants a group; mail and locale settings live there."""
    with install_modules("locale", with_demo=True) as registry:
        env = _env(registry)
        try:
            arch = env["sys.settings"].get_views([(None, "form")])["views"]["form"]["arch"]
            sheet = next(node for node in arch["children"] if node["tag"] == "sheet")
            assert [n["attrs"]["name"] for n in sheet["children"]] == [
                "general",
                "backup",
                "locale",
            ]
            euro = env.ref("locale.currency_EUR")
            admin = env.ref("base.user_admin")
            settings = env["sys.settings"].with_user(admin).create({})
            assert settings.company_currency_id == env.ref("locale.currency_USD")
            assert settings.module_locale and not settings.module_mail
            assert not settings.group_multi_currency
            settings.write({"group_multi_currency": True, "module_mail": True,
                            "company_currency_id": euro.id})  # fmt: skip
            action = settings.execute()
            assert action == {"type": "url", "url": "/web/settings", "target": "self"}
            demo = env.ref("base.user_demo")
            assert demo.has_group("locale.group_multi_currency")
            assert env.company.currency_id == euro
            env.cr.commit()  # installs mail after the commit
        finally:
            env.cr.close()
        rows = registry.loader.installed()
        assert {"mail", "contact"} <= set(rows)
        registry = registry.loader.registry()
        env = _env(registry)
        try:
            settings = env["sys.settings"].create({})
            assert settings.module_mail and settings.group_multi_currency
            arch = env["sys.settings"].get_views([(None, "form")])["views"]["form"]["arch"]
            sheet = next(node for node in arch["children"] if node["tag"] == "sheet")
            assert [n["attrs"]["name"] for n in sheet["children"]] == [
                "general",
                "backup",
                "locale",
                "mail",
            ]
            settings.write({"mail_smtp_host": "smtp.example.com", "mail_smtp_port": 2525,
                            "mail_smtp_password": "hunter2", "mail_transport": "smtp",
                            "group_multi_currency": False})  # fmt: skip
            settings.execute()
            config = env["sys.config"]
            assert config.get_param("mail.smtp_host") == "smtp.example.com"
            assert config.get_param("mail.smtp_port") == "2525"
            assert config.get_param("mail.smtp_password") == "hunter2"
            assert not env.ref("base.user_demo").has_group("locale.group_multi_currency")
            again = env["sys.settings"].create({})
            assert again.mail_smtp_port == 2525 and again.mail_transport == "smtp"
            assert not again.mail_smtp_password  # secrets are never read back
            again.execute()  # saving it empty keeps the secret
            assert config.get_param("mail.smtp_password") == "hunter2"
        finally:
            env.cr.close()
