# SPDX-License-Identifier: Apache-2.0
"""The CRM, installed once without demo data, and a sales team of three."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modora.orm import Command, Environment


@pytest.fixture(scope="session")
def crm_registry(install_modules):
    with install_modules("crm", with_demo=False) as registry:
        yield registry


@pytest.fixture
def env(crm_registry):
    cr = crm_registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def pipeline(env):
    return env.ref("crm.pipeline_sales")


@pytest.fixture
def stages(pipeline):
    """The stages of the first pipeline by name, lower case."""
    return SimpleNamespace(**{stage.name.lower(): stage for stage in pipeline.stage_ids})


@pytest.fixture
def people(env):
    """``own`` and ``mate`` see their deals, ``lead`` leads their team, ``all`` sees all."""

    def user(login: str, group: str):
        return env["auth.user"].create({
            "name": login.title(), "login": login, "email": f"{login}@example.com",
            "group_ids": [Command.set([env.ref(f"crm.{group}").id])],
        })  # fmt: skip

    found = SimpleNamespace(
        own=user("own", "group_own"), mate=user("mate", "group_own"),
        lead=user("lead", "group_team"), all=user("all", "group_all"),
        manager=user("manager", "group_manager"),
    )  # fmt: skip
    found.team = env["org.team"].create({
        "name": "Sales", "leader_id": found.lead.id,
        "member_ids": [Command.create({"user_id": found.own.id}),
                       Command.create({"user_id": found.mate.id})],
    })  # fmt: skip
    return found
