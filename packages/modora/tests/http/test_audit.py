# SPDX-License-Identifier: Apache-2.0
"""P11.7: sign-ins, failed sign-ins and sign-outs reach the audit log."""

from __future__ import annotations

from .conftest import ADMIN_PASSWORD


def _last(env, event):
    env.invalidate_all()
    return env["sys.audit"].search([("event", "=", event)], order="id desc", limit=1)


def test_sign_in_events(client, login, env):
    response = client.post("/web/session/login", json={"login": "admin", "password": "nope"})
    assert response.status_code == 401
    failed = _last(env, "login_failed")  # kept although the request failed
    assert (failed.login, failed.description, failed.user_id.id) == (
        "admin", "Wrong login or password", None
    )  # fmt: skip
    assert failed.address
    env.cr.commit()
    info = login(client, "admin", ADMIN_PASSWORD)
    signed_in = _last(env, "login")
    assert (signed_in.user_id.id, signed_in.login) == (info["uid"], "admin")
    env.cr.commit()
    assert client.post("/web/session/logout", json={}).status_code == 200
    signed_out = _last(env, "logout")
    assert signed_out.user_id.id == info["uid"] and signed_out.description == "admin signed out"
    env.cr.commit()
