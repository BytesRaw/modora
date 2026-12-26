# SPDX-License-Identifier: Apache-2.0
"""P5.5: the model methods the web client calls (fields_get, get_views, spec reads, save,
onchange, name_search, read_group_spec)."""

from datetime import date

import pytest

from modora.exceptions import AccessError
from modora.orm import Command
from modora.tests import assert_query_count
from modora.tools.tabular import read_table


@pytest.fixture
def shop(env):
    env["web.order"].search([("name", "=like", "SPEC-%")]).unlink()
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    orders = env["web.order"].create(
        [
            {"name": "SPEC-1", "partner_id": admin.id, "date": date(2026, 1, 5), "amount": 3,
             "line_ids": [Command.create({"product": p, "price": i, "sequence": 10 - i})
                          for i, p in enumerate(["a", "b", "c"], 1)]},
            {"name": "SPEC-2", "partner_id": demo.id, "date": date(2026, 1, 20), "amount": 4,
             "line_ids": [Command.create({"product": "d", "price": 5})]},
            {"name": "SPEC-3", "partner_id": admin.id, "date": date(2026, 3, 1), "amount": 5,
             "state": "done"},
        ]
    )  # fmt: skip
    env.cr.commit()
    return orders


def test_fields_get(env):
    described = env["web.order"].fields_get()
    assert described["name"]["type"] == "char" and described["name"]["required"] is True
    assert described["state"]["selection"] == [["draft", "Draft"], ["done", "Done"]]
    assert described["partner_id"]["relation"] == "auth.user"
    assert described["line_ids"]["relation_field"] == "order_id"
    assert described["amount"]["digits"] == [16, 2]
    assert described["total"]["readonly"] is True and described["total"]["store"] is True
    assert described["label"]["sortable"] is False and described["notes"]["groupable"] is False
    assert described["state"]["groupable"] is True
    # stored fields and computed ones with a search method can be used in a domain
    assert described["state"]["searchable"] and described["line_ids"]["searchable"]
    assert described["display_name"]["searchable"] is True
    assert described["label"]["searchable"] is False
    assert described["create_date"]["string"] == "Created"
    assert described["write_uid"]["string"] == "Changed by"
    demo = env["web.order"].with_user(env.ref("base.user_demo"))
    assert "secret" not in demo.fields_get()  # groups="base.group_admin"
    assert "password_hash" not in env["auth.user"].fields_get()  # private
    assert env["web.order"].fields_get(["name"], ["type"]) == {"name": {"type": "char"}}


def test_get_views(env):
    result = env["web.order"].get_views([[None, "list"], [False, "form"], [None, "search"]])
    views = result["views"]
    assert set(views) == {"list", "form", "search"}
    listed = [node["attrs"]["name"] for node in views["list"]["arch"]["children"]]
    assert listed[0] == "name" and "line_ids" not in listed and len(listed) <= 7
    form = [node["attrs"]["name"] for node in views["form"]["arch"]["children"]]
    assert "line_ids" in form and "create_date" not in form
    assert views["search"]["arch"]["children"][0]["attrs"] == {"name": "name"}
    assert views["form"]["arch"]["attrs"]["string"] == "Web Order"
    assert result["models"]["web.order"]["fields"]["name"]["type"] == "char"
    with pytest.raises(ValueError, match="unknown view type"):
        env["web.order"].get_views([[None, "gantt"]])


def test_access_for_the_client(env, shop):
    """``get_views`` says what the user may do with each model's records, and
    ``record_access`` where a record rule decides."""

    def access(user, model):
        return env[model].with_user(user).get_views([[None, "form"]])["models"][model]["access"]

    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    assert access(admin, "auth.user") == {"create": True, "write": True, "unlink": True}
    assert access(demo, "auth.user") == {"create": False, "write": False, "unlink": False}
    assert demo.with_user(demo).record_access() == {"write": False, "unlink": False}
    # the same rule for reading and the rest: every record the user sees is theirs to change
    assert access(demo, "sys.api_key") == {"create": True, "write": True, "unlink": True}

    # orders are read by all and changed by their partner
    try:
        env["sys.access"].search([("model", "=", "web.order")]).unlink()
        group = env.ref("base.group_user").id
        own = "[('partner_id', '=', uid)]"
        env["sys.access"].create(
            [
                {"name": "Read", "model": "web.order", "group_id": group, "operations": "r"},
                {"name": "Own", "model": "web.order", "group_id": group, "operations": "cu",
                 "domain": own},
            ]
        )  # fmt: skip
        assert access(demo, "web.order") == {"create": True, "write": "some", "unlink": False}
        others, own_order, _ = (order.with_user(demo) for order in shop)
        assert own_order.record_access() == {"write": True, "unlink": False}
        with assert_query_count(env.cr, 1):
            assert others.record_access() == {"write": False, "unlink": False}
        assert (others + own_order).record_access()["write"] is False
    finally:
        env.cr.rollback()  # the other tests use the usual rules
        env.invalidate_all()


def test_read_spec(env, shop):
    spec = {
        "name": {},
        "partner_id": {"fields": {"display_name": {}, "login": {}}},
        "line_ids": {"fields": {"product": {}, "price": {}}},
    }
    env.invalidate_all()
    # orders, their lines (with the lines' columns), partners (with the name display_name
    # needs): one query each, whatever the number of records
    with assert_query_count(env, 3):
        rows = shop.read_spec(spec)
    first = rows[0]
    assert first["partner_id"] == {"id": env.ref("base.user_admin").id,
                                   "display_name": "Administrator", "login": "admin"}  # fmt: skip
    assert [line["product"] for line in first["line_ids"]] == ["c", "b", "a"]  # line order
    assert rows[2]["line_ids"] == []
    plain = shop[:1].read_spec({"partner_id": {}, "line_ids": {}})[0]
    assert plain["partner_id"] == env.ref("base.user_admin").id  # read() format
    assert plain["line_ids"] == shop[0].line_ids.ids
    limited = shop[:1].read_spec(
        {"line_ids": {"fields": {"product": {}}, "limit": 2, "order": "product"}}
    )[0]
    assert [line["product"] for line in limited["line_ids"]] == ["a", "b"]
    assert shop[:1].read_spec({"id": {}}) == [{"id": shop[0].id}]
    with pytest.raises(ValueError, match="invalid field"):
        shop.read_spec({"nope": {}})


def test_many_lines_are_read_by_page(env, shop):
    """The first lines, the ids of the rest and totals over all of them: the same queries for an
    order of 5 lines and of 5,000."""
    orders = env["web.order"].create(
        [
            {"name": f"Many {count}", "line_ids": [
                ("create", 0, {"product": f"p{n}", "price": 0.1, "sequence": n})
                for n in range(count)]}
            for count in (5, 5000)
        ]
    )  # fmt: skip
    totals = ["subtotal:sum", "price:avg", "sequence:max"]
    lines = {"product": {}, "subtotal": {}}
    spec = {
        "name": {},
        "line_ids": {"fields": lines, "limit": 80, "rest": True, "totals": totals},
    }
    env.flush_all()
    found = []
    for order in orders:
        env.invalidate_all()
        with assert_query_count(env, 2):  # the order, its lines
            [row] = order.read_spec(spec)
        found.append(row)
    few, many = found
    assert few["__totals"] == {
        "line_ids": {"subtotal:sum": 0.5, "price:avg": 0.1, "sequence:max": 4}
    }
    assert many["__totals"]["line_ids"] == {
        "subtotal:sum": 500, "price:avg": 0.1, "sequence:max": 4999,
    }  # fmt: skip
    ids = orders[1].line_ids.ids
    assert [line["id"] for line in many["line_ids"][:80]] == ids[:80]
    assert many["line_ids"][80:] == ids[80:]
    env.invalidate_all()
    with assert_query_count(env, 2):
        assert orders.read_spec(spec) == found
    empty = orders.browse().create({"name": "None"})
    assert empty.read_spec(spec)[0]["__totals"]["line_ids"]["subtotal:sum"] == 0
    with pytest.raises(ValueError, match="invalid total"):
        orders.read_spec({"line_ids": {"fields": {}, "totals": ["product:sum"]}})

    # a form sends the lines it touched: the totals count the others too
    changes = [("update", ids[200], {"price": 5}), ("delete", ids[0]),
               ("create", 0, {"product": "new", "price": 1})]  # fmt: skip
    answer = orders[1].onchange(
        {"line_ids": changes}, "line_ids", ["line_ids"], totals={"line_ids": totals[:1]}
    )
    assert answer["totals"] == {"line_ids": {"subtotal:sum": 505.8}}
    assert orders[1].line_ids.ids == ids
    with pytest.raises(ValueError, match="no lines"):
        orders[1].onchange({}, "name", ["name"], totals={"name": ["id:sum"]})

    # totals tell nothing of lines the user may not read
    try:
        env["sys.access"].search([("model", "=", "web.order.line")]).unlink()
        env.flush_all()
        order = orders[1].with_user(env.ref("base.user_demo"))
        with pytest.raises(AccessError):
            order.onchange({"name": "A"}, "name", ["name"], totals={"line_ids": totals[:1]})
    finally:
        env.cr.rollback()
        env.invalidate_all()


def test_search_read_spec(env, shop):
    domain = [("name", "=like", "SPEC-%")]
    page = env["web.order"].search_read_spec({"name": {}}, domain, limit=2, order="name desc")
    assert page["length"] == 3
    assert [row["name"] for row in page["records"]] == ["SPEC-3", "SPEC-2"]
    rest = env["web.order"].search_read_spec({"name": {}}, domain, offset=2, limit=2)
    assert rest == {"length": 3, "records": [{"id": shop[2].id, "name": "SPEC-3"}]}
    capped = env["web.order"].search_read_spec({"name": {}}, domain, limit=1, count_limit=2)
    assert capped["length"] == 2


def test_save(client, login, rpc, env, shop):
    login(client)
    created = rpc(client, "web.order", "save", args=[
        {"name": "SPEC-new", "line_ids": [["create", 0, {"product": "x", "price": 2}]]},
        {"name": {}, "total": {}, "line_ids": {"fields": {"product": {}}}},
    ])  # fmt: skip
    assert created[0]["name"] == "SPEC-new" and created[0]["total"] == 2
    assert [line["product"] for line in created[0]["line_ids"]] == ["x"]
    saved = rpc(client, "web.order", "save", ids=[shop[0].id], args=[{"amount": 9.99}])
    assert saved == [{"id": shop[0].id}]
    env.invalidate_all()
    assert shop[0].amount == 9.99


def test_onchange_over_rpc(client, login, rpc):
    login(client)
    result = rpc(client, "web.order", "onchange",
                 args=[{"name": "x", "quantity": 1}, ["quantity"], ["notes", "quantity"]])  # fmt: skip
    assert result == {"value": {}, "warnings": []}
    result = rpc(client, "web.order", "onchange",
                 args=[{"name": "x", "quantity": 500}, ["quantity"], ["notes", "quantity"]])  # fmt: skip
    assert result["value"] == {"notes": "bulk"}
    assert result["warnings"] == [{"title": "Bulk", "message": "Large quantity"}]
    defaults = rpc(client, "web.order", "onchange", args=[{}, [], ["state", "name"]])
    assert defaults["value"]["state"] == "draft"


def test_name_search(env, shop):
    found = env["web.order"].name_search("SPEC-", limit=2)
    assert [name for _id, name in found] == ["SPEC-1", "SPEC-2"]
    assert env["web.order"].name_search("SPEC-3") == [[shop[2].id, "SPEC-3"]]
    scoped = env["web.order"].name_search("SPEC", domain=[("state", "=", "done")])
    assert scoped == [[shop[2].id, "SPEC-3"]]
    assert env["sys.session"].name_search(limit=1) is not None  # no name field: no filter


def test_name_create_and_display_name_search(client, login, rpc, env, shop):
    login(client)
    created = rpc(client, "web.order", "name_create", args=["SPEC-quick"])
    order = env["web.order"].browse(created[0])
    assert created == [order.id, "SPEC-quick"] and order.state == "draft"  # with defaults
    # a relation's "Search more…" filters on the display name: the name field underneath
    found = env["web.order"].search([("display_name", "ilike", "spec-quick")])
    assert found == order
    with pytest.raises(ValueError, match="no name field"):
        env["sys.session"].name_create("x")
    with pytest.raises(ValueError, match="a name is needed"):
        env["web.order"].name_create("  ")
    order.unlink()
    env.cr.commit()


def test_read_group_spec(env, shop):
    domain = [("name", "=like", "SPEC-%")]
    result = env["web.order"].read_group_spec(domain, ["partner_id"], ["__count", "amount:sum"])
    admin = env.ref("base.user_admin")
    groups = {g["partner_id"]["id"]: g for g in result["groups"]}
    assert groups[admin.id]["partner_id"]["display_name"] == "Administrator"
    assert groups[admin.id]["__count"] == 2 and groups[admin.id]["amount:sum"] == 8
    assert result["length"] == 2
    group_domain = groups[admin.id]["__domain"]
    assert env["web.order"].search(group_domain) == shop[0] | shop[2]
    months = env["web.order"].read_group_spec(domain, ["date:month"])["groups"]
    assert [(g["date:month"], g["__count"]) for g in months] == [
        (date(2026, 1, 1), 2), (date(2026, 3, 1), 1),
    ]  # fmt: skip
    january = months[0]["__domain"]
    assert env["web.order"].search(january) == shop[0] | shop[1]
    paged = env["web.order"].read_group_spec(domain, ["state"], limit=1)
    assert len(paged["groups"]) == 1 and paged["length"] == 2


def test_pivot_expansion_is_one_grouped_query(env, shop):
    """Opening a row of a two by two pivot (PLAN P13.1): one grouping query, and the names of
    its Many2one groups in one more."""
    orders = env["web.order"]
    orders.read_group_spec([], ["state"])  # access rules and the like are cached now
    domain = [("name", "=like", "SPEC-%"), ("state", "=", "draft")]
    levels = ["date:month", "quantity", "date:year"]
    with assert_query_count(env, 1):
        groups = orders.read_group_spec(domain, levels, ["__count", "amount:sum"])["groups"]
    assert sum(g["__count"] for g in groups) == orders.search_count(domain)


def test_default_grouped_views(env):
    views = env["web.order"].get_views([[None, "pivot"], [None, "graph"]])["views"]
    for kind in ("pivot", "graph"):
        arch = views[kind]["arch"]
        assert arch["tag"] == kind
        assert [node["attrs"]["name"] for node in arch["children"]] == ["state"]


def test_default_calendar_view(env):
    described = env["web.order"].get_views([[None, "calendar"]])
    arch = described["views"]["calendar"]["arch"]
    assert arch["tag"] == "calendar"
    field = described["models"]["web.order"]["fields"][arch["attrs"]["date_start"]]
    assert field["type"] in ("date", "datetime")
    # the field a typed name goes to, for quick create
    assert described["models"]["web.order"]["rec_name"] == "name"


def test_pivot_export(client, login, rpc):
    info = login(client)
    body = {
        "model": "web.order", "title": "Orders",
        "header": [[["2026", 2], ["", 1]], [["Jan", 1], ["Feb", 1], ["Total", 1]]],
        "rows": [["Total", 0, [1, None, 1]], ["=Draft", 1, [1.5, None, 1.5]]],
    }  # fmt: skip
    headers = {"X-CSRF-Token": info["csrf_token"]}
    response = client.post("/web/export/pivot", json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert "Orders.xlsx" in response.headers["content-disposition"]
    rows = read_table(response.content, filename="p.xlsx")
    assert rows[1:] == [["", "Jan", "Feb", "Total"], ["Total", 1, "", 1], ["=Draft", 1.5, "", 1.5]]
    for wrong in ({"rows": [["x"]]}, {"header": [[["a", 0]]]}, {"model": "no.such"}):
        refused = client.post("/web/export/pivot", json={**body, **wrong}, headers=headers)
        assert refused.status_code == 400


def test_dashboard_of_the_client(env):
    """P13.5: tiles of models the user may not read, or of fields hidden from them, are left
    out; a short list needs no query to count."""
    arch = env["web.order"].get_views([[None, "dashboard"]])["views"]["dashboard"]["arch"]
    assert arch["tag"] == "dashboard" and [c["tag"] for c in arch["children"]] == ["kpi"]
    from modora import ui

    board = ui.dashboard(
        ui.kpi("Orders"),
        ui.kpi("Users", model="auth.user"),
        ui.tile("Parameters", ui.list(ui.field("key")), model="sys.config"),
    ).to_json()
    demo = env["web.order"].with_user(env.ref("base.user_demo"))
    models = {"web.order": demo._client_model()}
    shown = demo._client_arch(board, models, {})["children"]
    names = [child["attrs"]["string"] for child in shown]
    assert "Orders" in names and "Parameters" not in names
    assert "sys.config" not in models
    whole = env["web.order"]._client_arch(board, models, {})["children"]
    assert [child["attrs"]["string"] for child in whole] == ["Orders", "Users", "Parameters"]
    assert "key" in models["sys.config"]["fields"]
    with assert_query_count(env, 1):
        page = env["web.order"].search_read_spec({"name": {}}, limit=1, count_limit=0)
    assert page["length"] == len(page["records"])


def test_batch_actions(env):
    """P13.6: lists offer the methods marked with ``@api.batch_action`` to who may use them."""

    def offered(user):
        views = env["web.order"].with_user(user).get_views([[None, "list"], [None, "form"]])
        return [action["name"] for action in views["models"]["web.order"]["batch_actions"]]

    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    assert offered(admin) == ["action_done", "action_audit"]
    assert offered(demo) == ["action_done"]  # the other one is for administrators
    listed = env["web.order"].get_views([[None, "list"]])["models"]["web.order"]
    assert listed["batch_actions"][0] == {
        "name": "action_done", "string": "Mark as done", "icon": "check", "confirm": "Done?",
    }  # fmt: skip
    form = env["web.order"].get_views([[None, "form"]])["models"]["web.order"]
    assert "batch_actions" not in form


def test_editing_many_records_is_one_write(env):
    """P13.6: a field set on 1,000 records of a list is one ``write`` and one UPDATE."""
    orders = env["web.order"].create([{"name": f"MANY-{i}"} for i in range(1000)])
    env.flush_all()
    env.invalidate_all()
    with assert_query_count(env, 1):
        orders.write({"notes": "checked"})
        env.flush_all()
    env.invalidate_all()
    assert env["web.order"].search_count([("notes", "=", "checked")]) == 1000
    env.cr.rollback()


# ---------------------------------------------------------------- P18.2: what every record can do
def test_a_record_is_duplicated_with_the_users_rights(client, login, rpc, env):
    order = env["web.order"].create(
        {"name": "Original", "secret": "hidden", "quantity": 3,
         "line_ids": [("create", 0, {"product": "Pen", "price": 1.5})]}
    )  # fmt: skip
    env.cr.commit()
    login(client, "demo", "demo")
    [copy_id] = rpc(client, "web.order", "copy", ids=[order.id])
    env.invalidate_all()
    copy = env["web.order"].browse(copy_id)
    assert (copy.name, copy.quantity) == ("Original", 3)
    assert not copy.line_ids  # a One2many is copied only with copy=True
    assert not copy.secret  # the user may not see it, so it is not copied behind their back
    assert copy.create_uid.login == "demo"


def test_record_details_say_who_and_when(client, login, rpc, env):
    user = env.ref("base.user_demo")
    login(client, "demo", "demo")
    details = rpc(client, "auth.user", "record_details", ids=[user.id])
    assert details["external_ids"] == ["base.user_demo"]
    assert (details["id"], details["model"]) == (user.id, "auth.user")
    assert details["create_uid"] and details["create_date"]
    hidden = env["sys.config"].search([], limit=1)
    response = client.post("/rpc/sys.config/record_details", json={"ids": [hidden.id]})
    assert response.status_code == 403


def test_a_board_reads_columns_it_shows_whole_together(env, shop):
    """P20.7: each column has its records in the board's order, whether it shows some or all."""
    orders = env["web.order"]
    partners = env["auth.user"].create(
        [{"name": f"WHOLE {n}", "login": f"whole-{n}"} for n in range(4)]
    )
    for n, partner in enumerate(partners):  # 1, 2, 3 and 4 orders
        orders.create(
            [{"name": f"WHOLE-{n}{i}", "amount": (i * 7) % 5, "partner_id": partner.id,
              "state": "draft" if i % 2 else "done"} for i in range(n + 1)]
        )  # fmt: skip
    orders.create([{"name": f"WHOLE-N{i}", "amount": i} for i in range(2)])  # without a partner
    domain = [("name", "=like", "WHOLE-%")]
    for order in ("amount desc, id", "name", None):
        for limit in (1, 2, 3, 10):
            for groupby in (["partner_id"], ["state"], ["partner_id", "state"], ["date:month"]):
                name = groupby[0].partition(":")[0]
                board = orders.read_board({"name": {}}, domain, groupby, limit=limit, order=order)
                for column in board["columns"]:
                    leaf = (name, "=", column["value"] or False)
                    page = orders.search_read_spec(
                        {"name": {}}, [*domain, leaf], limit=limit, order=order
                    )
                    assert column["records"] == page["records"], (order, limit, groupby)
                every = orders.search(domain).mapped(name) if name == "partner_id" else None
                if every is not None:
                    values = [column["value"] for column in board["columns"]]
                    assert sorted(filter(None, values)) == sorted(every.ids) and None in values


def test_a_board_is_one_request(env, shop):
    """P20.6: the groups and the first cards of every column, in a query for all the cards."""
    orders = env["web.order"]
    orders.create([{"name": f"SPEC-B{n}", "amount": n, "state": "done"} for n in range(4)])
    domain = [("name", "=like", "SPEC-%")]
    spec = {"name": {}, "amount": {}, "partner_id": {"fields": {"display_name": {}}}}
    groups = orders.read_group_spec(domain, ["state"], ["__count", "amount:sum"], lanes=True)
    env.invalidate_all()
    with assert_query_count(env, 3, exact=False):  # groups, cards, the names of the partners
        board = orders.read_board(
            spec, domain, ["state"], ["__count", "amount:sum"], limit=3, order="amount desc, id"
        )
    assert board["groups"] == groups["groups"]
    assert {column["value"] for column in board["columns"]} == {"draft", "done"}
    for column in board["columns"]:
        page = orders.search_read_spec(
            spec, [*domain, ("state", "=", column["value"])], limit=3, order="amount desc, id"
        )
        assert column["records"] == page["records"]
    folded = orders.read_board(spec, domain, ["state"], folded=["done"])
    assert [column["value"] for column in folded["columns"]] == ["draft"]
    by_partner = orders.read_board({"id": {}}, domain, ["partner_id"])["columns"]
    assert {column["value"] for column in by_partner} == {
        order.partner_id.id or None for order in orders.search(domain)
    }
    by_month = orders.read_board({"id": {}}, domain, ["date:month", "state"])["columns"]
    assert sum(len(column["records"]) for column in by_month) == orders.search_count(domain)
    assert orders.read_board(spec, [("name", "=", "nothing")], ["state"])["columns"] == []
    with pytest.raises(ValueError, match="a board needs"):
        orders.read_board(spec, domain, ["state"], limit=0)
