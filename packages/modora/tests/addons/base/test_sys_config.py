# SPDX-License-Identifier: Apache-2.0
"""P4.4: sys.config."""

import pytest

from modora.exceptions import ValidationError
from modora.orm.api import is_public_method


def test_get_set_param(env):
    config = env["sys.config"]
    assert config.get_param("test.key") is None
    assert config.get_param("test.key", "fallback") == "fallback"
    assert config.set_param("test.key", "one") is None
    assert config.get_param("test.key") == "one"
    assert config.set_param("test.key", 2) == "one"
    assert config.get_param("test.key") == "2"
    assert config.set_param("test.key", None) == "2"
    assert config.get_param("test.key") is None
    assert not config.search([("key", "=", "test.key")])


def test_params_are_private_and_unique(env):
    config = env["sys.config"]
    assert not is_public_method(type(config), "get_param")
    assert not is_public_method(type(config), "set_param")
    config.set_param("test.unique", "x")
    with pytest.raises(ValidationError, match="unique"):
        config.create({"key": "test.unique", "value": "y"})


def test_regular_users_read_params_through_code(env):
    demo = env.ref("base.user_demo")
    config = env(user=demo.id)["sys.config"]
    # get_param runs as superuser: code decides who may see values
    assert config.get_param("database.uuid")
