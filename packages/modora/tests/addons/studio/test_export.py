# SPDX-License-Identifier: Apache-2.0
"""P18.8: who may export customizations, and what the form tells."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError
from modora.orm import Command, Environment

REMOVE = [{"op": "remove", "item": {"tag": "field", "name": "website"}}]


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact", "studio") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def test_the_form_tells_what_it_holds(env) -> None:
    admin = env.ref("base.user_admin")
    form = env["studio.export"].with_user(admin).create({})
    assert "nothing to export" in form.content
    env["studio.customization"].apply("contact.contact", "form", REMOVE)
    form = env["studio.export"].with_user(admin).create({"title": "Ours", "name": "ours"})
    assert form.content == "Changed screens: 1"
    assert form.action_download()["url"] == f"/studio/export/{form.id}"
    form.name = "Ours!"
    assert "Invalid module name" in form.content


def test_administrators_only_and_scripts_for_their_group(env) -> None:
    env["studio.customization"].apply("contact.contact", "form", REMOVE)
    groups = [env.ref("studio.group_studio").id]
    ann = env["auth.user"].create(
        {"name": "Ann", "login": "ann", "group_ids": [Command.set(groups)]}
    )
    with pytest.raises(AccessError):
        env["studio.export"].with_user(ann).create({})
    admin = env.ref("base.user_admin")
    form = env["studio.export"].with_user(admin).create({"scripts": True})
    with pytest.raises(AccessError, match="Write scripts"):
        form.action_download()
    admin.group_ids = [Command.link(env.ref("base.group_script").id)]
    assert form.action_download()["type"] == "url"
