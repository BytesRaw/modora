# SPDX-License-Identifier: Apache-2.0
"""P15.2, P24.1, P25.1: a database of a released version upgrades to this checkout and loses nothing.

    uv run python tools/upgrade_check.py                       # from 0.3.0, SQLite
    uv run python tools/upgrade_check.py --from 0.1.0
    uv run python tools/upgrade_check.py --pg-url postgresql://modora:modora@localhost/modora_test

It installs the released package from PyPI (with the test addons of its tag) in an
environment of its own, creates a database with contacts, messages, files and orders, upgrades
it with this checkout's ``modora module upgrade``, and compares every record it wrote. From 0.2
on, that is every column of every table, read from the database itself (``EXPECTED`` lists what an
upgrade changes on purpose), with deals, chats, meetings and screens changed in the studio. Then it
installs the apps that are new since (``NEW_APPS``) beside them, compares again, and sells to a
contact of before. On PostgreSQL it works in a schema of its own, dropped at the end.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import secrets
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# the test addons of a release, from addons/ of its tag (tests/addons/ from 0.4 on)
ADDONS = {
    "0.1.0": ("shop", "shop_discount"),
    "0.2.0": ("shop", "shop_discount"),
    "0.3.0": ("shop", "shop_discount"),
}
MODULES = {
    "0.1.0": ("contact", "mail", "shop", "shop_discount"),
    "0.2.0": ("contact", "mail", "crm", "agenda", "discuss", "studio", "ai", "attribution",
              "discuss_ai", "shop", "shop_discount"),
    "0.3.0": ("contact", "mail", "crm", "agenda", "discuss", "studio", "ai", "attribution",
              "discuss_ai", "discuss_agenda", "shop", "shop_discount"),
}  # fmt: skip
# the apps that came after these releases
NEW_APPS = ("sales", "purchasing", "crm_sales", "accounting")

FILL = """
import json
contact = env["contact.contact"].create({"name": "Upgrade Ltd", "is_company": True,
    "email": "hello@upgrade.example", "phone": "+33 1 23 45 67 89"})
person = env["contact.contact"].create({"name": "Ada Example", "parent_id": contact.id,
    "email": "ada@upgrade.example"})
user = env["auth.user"].create({"name": "Uma User", "login": "uma", "password": "upgrade-me-1"})
user.write({"group_ids": [Command.link(env.ref("base.group_user").id)], "tz": "Europe/Paris"})
key = env(user=user.id)["sys.api_key"].sudo()._generate(user.id, "integration")
file = env["sys.attachment"].create({"name": "terms.txt", "content": b"The terms.",
    "res_model": "contact.contact", "res_id": contact.id})
env["sys.config"].set_param("upgrade.check", "kept")
for number in range(3):
    order = env["shop.order"].create({"customer_id": contact.id, "note": f"Order {number}",
        "line_ids": [Command.create({"product": "Pen", "quantity": 3, "price": 0.1}),
                     Command.create({"product": "Ink", "quantity": number + 1, "price": 7.35})]})
    if number:
        order.action_confirm()
order.message_subscribe([person.id])
order.message_post(body="First <message>", subject="Hello", attachment_ids=[file.id])
order.message_post(body="A note", message_type="note")
order.activity_schedule("Call Ada")
env.cr.commit()
print("KEY=" + key)
"""

# what 0.2 brought: deals, chats, meetings, and screens, fields and menus made in the browser
FILL_02 = """
person = env["contact.contact"].search([("email", "=", "ada@upgrade.example")])
user = env["auth.user"].search([("login", "=", "uma")])
boss = env["auth.user"].search([("login", "=", "admin")])
admin = env(user=boss.id, su=False)
deals = env["crm.deal"].create([
    {"name": "Upgrade: open", "contact_id": person.id, "amount": 1200.5, "user_id": user.id},
    {"name": "Upgrade: won", "contact_id": person.id, "amount": 10},
    {"name": "Upgrade: dated", "amount": 5}])
deals[1].stage_id = deals[1].pipeline_id.stage_ids.filtered(lambda s: s.kind == "won")[:1]
env.flush_all()
deals[2].write({"date_closed": "2026-12-01 08:00:00"})  # 0.2 let an open deal have one
deals[0].message_post(body="Asked for an offer")

rooms = admin["discuss.room"]
room = env["discuss.room"].browse(rooms.create_room("Upgrade room", "private", user_ids=[user.id]))
file = admin["sys.attachment"].create({"name": "plan.txt", "content": b"The plan."})
said = room.with_user(boss).post("Hello *all*", attachment_ids=[file.id])
room.with_user(user).post("Seen", reply_to=said["id"])
env["discuss.message"].browse(said["id"]).with_user(user).react("\U0001f44d")
env["discuss.message"].browse(said["id"]).with_user(boss).pin()
chat = env["discuss.room"].browse(rooms.open_direct([user.id]))
chat.with_user(boss).post("Just us")

env["agenda.event"].create({"name": "Upgrade meeting", "start": "2027-01-15 09:00:00",
    "stop": "2027-01-15 10:00:00", "place": "Room 1", "repeat": "none"})

studio = admin["studio.customization"]
made = studio.add_field("contact.contact", {"string": "Shoe size", "field_type": "number"})
person.write({made["name"]: 38})
phone = {"tag": "field", "name": "phone"}
one = studio.apply("contact.contact", "form", [
    {"op": "remove", "item": {"tag": "field", "name": "mobile"}},
    {"op": "change", "item": phone, "set": {"string": "Direct line"}},
    {"op": "add", "node": {"tag": "field", "attrs": {"name": made["name"]}}, "target": phone,
     "position": "after"}])
studio.apply("contact.contact", "form",
             [{"op": "remove", "item": {"tag": "field", "name": "website"}}], one["version"])
studio.apply("crm.deal", "list", [
    {"op": "change", "item": {"tag": "list"}, "set": {"default_order": "amount desc"}}])
env["studio.menu"].with_user(boss).apply({"add": [{"key": "new", "name": "Big contacts",
    "parent_id": None, "sequence": 90, "group_ids": [], "model": "contact.contact",
    "domain": [["is_company", "=", True]]}]})
env.cr.commit()
print("FILLED=yes")
"""

# the screens changed in the studio, as people see them
SCREENS = """
import json
def names(node, found):
    if node["tag"] == "field":
        found.append([node["attrs"]["name"], node["attrs"].get("string")])
    for child in node.get("children", []) if node["tag"] != "field" else []:
        names(child, found)
    return found
found = {}
for model, kind in (("contact.contact", "form"), ("crm.deal", "list")):
    arch = env[model].get_views([[None, kind]])["views"][kind]["arch"]
    found[f"{model} {kind}"] = {"fields": names(arch, []),
                                "order": arch["attrs"].get("default_order")}
states = env["studio.customization"].search([], order="id")
found["actions"] = {action.path: action.name for action in
                    env["sys.action"].search([("path", "!=", False)], order="id")}
found["states"] = [[s.view_id.model, s.state, s.version, s.change_count] for s in states]
found["files"] = {str(f.id): f.content.decode("latin-1") for f in
                  env["sys.attachment"].search([], order="id") if f.content}
print("SCREENS=" + json.dumps(found))
"""

AFTER_02 = """
boss = env["auth.user"].search([("login", "=", "admin")])
admin = env(user=boss.id, su=False)
deals = env["crm.deal"].search([], order="id")
assert all(bool(deal.date_closed) == (deal.kind != "open") for deal in deals), "closing dates"
deal = env["crm.deal"].search([("name", "=", "Upgrade: open")])
deal.stage_id = deal.pipeline_id.stage_ids.filtered(lambda s: s.kind == "won")[:1]
assert deal.kind == "won", deal.kind
room = env["discuss.room"].search([("name", "=", "Upgrade room")])
room.with_user(boss).post("After")
studio = admin["studio.customization"]
now = studio.load("contact.contact", "form")
undone = studio.undo("contact.contact", "form", now["version"])
assert len(undone["operations"]) == len(now["operations"]) - 1, undone["operations"]
size = env["sys.custom_field"].search([("string", "=", "Shoe size")])
assert size.model == size.model_id.name == "contact.contact", "the model of a custom field"
env.flush_all()
env.cr.rollback()
print("WORKS=yes")
"""

NEW_WORKS = """
contact = env["contact.contact"].search([("name", "=", "Upgrade Ltd")])
desk = env["catalog.product"].create({"name": "Desk", "price": 400})
deal = env["crm.deal"].search([("name", "=", "Upgrade: open")])
order = env["sales.order"].create({"contact_id": contact.id, "deal_id": deal.id or False,
    "line_ids": [("create", 0, {"product_id": desk.id, "quantity": 2})]})
assert order.untaxed == 800, order.untaxed
order.action_confirm()
assert order.state == "confirmed", order.state
if deal:
    assert (deal.kind, deal.value) == ("won", 800), (deal.kind, deal.value)
bought = env["purchasing.order"].create({"contact_id": contact.id,
    "line_ids": [("create", 0, {"product_id": desk.id, "quantity": 2, "price": 250})]})
bought.action_order()
assert bought.state == "ordered", bought.state
bank, rent = env["accounting.account"].create([
    {"code": "1200", "name": "Bank", "kind": "bank"}, {"code": "6100", "name": "Rent"}])
journal = env["accounting.journal"].create({"code": "GEN", "name": "General"})
entry = env["accounting.entry"].create({"journal_id": journal.id, "line_ids": [
    ("create", 0, {"account_id": rent.id, "debit": 5}),
    ("create", 0, {"account_id": bank.id, "credit": 5})]})
entry.action_post()
assert entry.number.endswith("/00001"), entry.number
assert not registry.sync_schema()
env.cr.rollback()
print("WORKS=yes")
"""

# columns an upgrade changes on purpose, by table ("*": rows may go too)
EXPECTED: dict[str, set[str]] = {
    "crm_deal": {"date_closed"},  # an open deal has none any more (AFTER_02 looks at the others)
    "auth_user": {"tz"},  # UTC was everybody's until they chose one (AFTER looks at it)
    # what describes the code of the modules
    "sys_model": {"modules"},
    "sys_model_field": {"help", "selection", "string", "type"},
    "sys_module": {"version"},
    "sys_registry_signal": {"sequence"},
    "sys_view": {"arch"},  # SCREENS compares the ones changed in the studio
    "sys_action": {"path"},  # the shop's orders gave `orders` to those of Sales (0.4)
}
# and what installing other modules does: the books of the modules, never a record of the user
INSTALLED = {
    "sys_module": {"state", "version"},
    "sys_model": {"modules"},
    "sys_registry_signal": {"sequence"},
    "sys_cron": {"nextcall"},
}
# fields that a screen shows since a release
NEW_FIELDS = {"contact.contact form": {"lang_id"}}

# what both versions are asked: the records of every table the older one filled, by id
READ = """
import json
wanted = {
    "contact.contact": ["name", "is_company", "email", "phone", "parent_id", "active"],
    "auth.user": ["login", "name", "active", "company_id"],
    "auth.group": ["name"],
    "org.company": ["name", "currency_id"],
    "sys.attachment": ["name", "res_model", "res_id", "content", "mimetype"],
    "mail.message": ["res_model", "res_id", "subject", "body", "message_type"],
    "mail.activity": ["res_model", "res_id", "summary", "date_deadline", "user_id"],
    "mail.follower": ["res_model", "res_id", "contact_id"],
    "shop.order": ["name", "customer_id", "state", "note", "amount_total", "currency_id"],
    "shop.order.line": ["order_id", "product", "quantity", "price", "subtotal"],
}
found = {}
for model, names in wanted.items():
    records = env[model].with_context(active_test=False).search([], order="id")
    rows = found[model] = {}
    for record in records:
        values = {}
        for name in names:
            value = record[name]
            if hasattr(value, "ids"):
                value = value.ids
            elif isinstance(value, float):
                value = round(value, 2)
            values[name] = str(value)
        if values.get("phone"):  # 0.2 writes numbers without spaces, and finds both forms
            values["phone"] = values["phone"].replace(" ", "")
        rows[str(record.id)] = values
found["parameter"] = env["sys.config"].get_param("upgrade.check")
print("DATA=" + json.dumps(found))
"""

AFTER = """
user = env["auth.user"].search([("login", "=", "uma")])
assert env["auth.user"]._authenticate("uma", "upgrade-me-1") == user.id, "password"
assert env["sys.api_key"]._authenticate(KEY) == user.id, "API key"
assert user in env.ref("base.group_user").user_ids, "group"
assert user.tz == "Europe/Paris", "a time zone that was chosen"
assert not env["auth.user"].search_count([("tz", "=", "UTC")]), "one that nobody chose"
missing = registry.sync_schema()
assert not missing, f"the schema is not that of the code: {missing}"
order = env["shop.order"].search([("state", "=", "draft"), ("note", "=", "Order 0")])
order.action_confirm()
assert order.state == "confirmed", order.state
order.message_post(body="After")
env.flush_all()
env.cr.rollback()
print("WORKS=yes")
"""


class Checker:
    def __init__(self, version: str, folder: Path, url: str) -> None:
        self.url = url
        self.env = {**os.environ, "MODORA_DATA_DIR": str(folder / "data")}
        self.env.pop("VIRTUAL_ENV", None)
        self.folder = folder
        names = ADDONS[version]
        archive = subprocess.run(
            ["git", "archive", f"v{version}", *(f"addons/{name}" for name in names)],
            cwd=ROOT, check=True, capture_output=True,
        ).stdout  # fmt: skip
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(folder / "old", filter="data")
        addons = [f"--with={folder / 'old/addons' / name}" for name in names]
        self.old = ["uv", "run", "--no-project", "--isolated", "--python", "3.14",
                    f"--with=modora[postgresql]=={version}", *addons, "modora"]  # fmt: skip
        self.new = ["uv", "run", "--no-sync", f"--project={ROOT}", "modora"]

    def run(self, command: list[str], *args: str, script: str | None = None) -> str:
        done = subprocess.run([*command, *args], cwd=self.folder, env=self.env, input=script,
                              capture_output=True, text=True)  # fmt: skip
        if done.returncode:
            sys.exit(
                f"failed: modora {' '.join(args[:2])}\n{done.stdout[-3000:]}\n{done.stderr[-5000:]}"
            )
        return done.stdout

    def shell(self, command: list[str], script: str, answer: str) -> str:
        output = self.run(command, "shell", "-d", self.url, script=script)
        for line in output.splitlines():
            if answer in line:
                return line.split(answer, 1)[1]
        sys.exit(f"no {answer} in the answer:\n{output[-3000:]}")


Tables = dict[str, dict[str, dict[str, str]]]


def read_tables(url: str) -> Tables:
    """Every row of every table by its id (rows without one, such as links: by all they hold)."""
    import sqlalchemy as sa

    from modora.db import Database

    database = Database(url)
    found: Tables = {}
    try:
        with database.engine.connect() as conn:
            inspector = sa.inspect(conn)
            for name in sorted(inspector.get_table_names()):
                if "__search" in name:  # the search index of SQLite, made anew from the records
                    continue
                columns = [sa.column(column["name"]) for column in inspector.get_columns(name)]
                table = sa.table(name, *columns)
                rows = found[name] = {}
                for row in conn.execute(sa.select(table)).mappings():
                    values = {column: repr(value) for column, value in row.items()}
                    rows[values.get("id") or json.dumps(values, sort_keys=True)] = values
    finally:
        database.dispose()
    return found


def _translated(before: str, after: str) -> bool:
    """Whether the text is now the source text of a field with one text per language."""
    text = ast.literal_eval(before) if before[:1] in "'\"" else before
    for read in (ast.literal_eval, json.loads):
        try:
            now = read(after)
            now = json.loads(now) if isinstance(now, str) else now
        except (ValueError, SyntaxError):
            continue
        if isinstance(now, dict):
            return now.get("en_US") == text
    return False


def differences(before: Tables, after: Tables, expect: dict[str, set[str]] = EXPECTED) -> list[str]:
    """What is gone or changed, except for what ``expect`` names: each kind once, with how
    often."""
    found: dict[tuple[str, str], list[str]] = {}
    for table, rows in before.items():
        expected = {"write_date", "write_uid", *expect.get(table, ())}
        for key, values in rows.items():
            now = after.get(table, {}).get(key)
            if now is None:
                if "*" not in expected:
                    found.setdefault((table, "gone"), []).append(f"{key} {values}"[:300])
                continue
            for column, value in values.items():
                new = now.get(column, "no such column")
                if column not in expected and new != value and not _translated(value, new):
                    change = f"{key}: {value[:120]} -> {new[:120]}"
                    found.setdefault((table, column), []).append(change)
    return [f"{table} {what} ({len(cases)}): {cases[0]}"
            for (table, what), cases in found.items()]  # fmt: skip


def check(version: str, folder: Path, url: str) -> None:
    checker = Checker(version, folder, url)
    whole = version != "0.1.0"
    installs = [part for name in MODULES[version] for part in ("-i", name)]
    checker.run(checker.old, "db", "init", "-d", url, *installs, "--with-demo")
    key = checker.shell(checker.old, FILL, "KEY=")
    if whole:
        checker.shell(checker.old, FILL_02, "FILLED=")
        screens = json.loads(checker.shell(checker.old, SCREENS, "SCREENS="))
        tables = read_tables(url)
        filled = sum(1 for rows in tables.values() if rows)
        print(f"{filled} tables, {sum(map(len, tables.values()))} rows, "
              f"{len(screens['files'])} files")  # fmt: skip
    before = json.loads(checker.shell(checker.old, READ, "DATA="))
    counts = {model: len(rows) for model, rows in before.items() if isinstance(rows, dict)}
    print(f"{version}: {counts}")
    if not all(counts.values()):
        sys.exit("a model without records checks nothing")

    preview = checker.run(checker.new, "module", "upgrade", "--dry-run", "-d", url)
    print(next((line for line in preview.splitlines() if line.startswith("creates:")),
               "creates: nothing"))  # fmt: skip
    if "drops: nothing" not in preview:
        sys.exit(f"the upgrade would delete data:\n{preview}")
    checker.run(checker.new, "module", "upgrade", "-d", url)

    after = json.loads(checker.shell(checker.new, READ, "DATA="))
    problems = []
    if after["parameter"] != before["parameter"]:
        problems.append("system parameter")
    for model in counts:
        for record, values in before[model].items():
            now = after[model].get(record)
            if now != values:
                problems.append(f"{model} {record}: {values} -> {now}")
    if whole:
        problems += differences(tables, read_tables(url))
        now = json.loads(checker.shell(checker.new, SCREENS, "SCREENS="))
        # every screen is still found by its address, except the shop's orders (see EXPECTED)
        lost = {path for path in screens.pop("actions") if path not in now["actions"]}
        problems += [f"no screen at {path}" for path in sorted(lost - {"orders"})]
        for screen, added in NEW_FIELDS.items():
            had = screens[screen]["fields"]
            now[screen]["fields"] = [
                one for one in now[screen]["fields"] if one[0] not in added or one in had
            ]
        problems += [f"screens: {key}: {screens[key]} -> {now[key]}"
                     for key in screens if key != "files" and screens[key] != now[key]]  # fmt: skip
        problems += [f"file {key}" for key, content in screens["files"].items()
                     if now["files"].get(key) != content]  # fmt: skip
    if problems:
        sys.exit("changed by the upgrade:\n" + "\n".join(problems))
    checker.shell(checker.new, f"KEY = {key!r}\n{AFTER}", "WORKS=")
    if whole:
        checker.shell(checker.new, AFTER_02, "WORKS=")
    again = checker.run(checker.new, "module", "upgrade", "--dry-run", "-d", url)
    if "creates:" in again or "drops: nothing" not in again:
        sys.exit(f"a second upgrade would change something:\n{again}")
    upgraded = read_tables(url)
    checker.run(checker.new, "module", "install", "-d", url, *NEW_APPS)
    problems = differences(upgraded, read_tables(url), INSTALLED)
    if problems:
        sys.exit(f"changed by installing {', '.join(NEW_APPS)}:\n" + "\n".join(problems))
    checker.shell(checker.new, NEW_WORKS, "WORKS=")
    print("upgraded: every record kept; sign-in, API key, orders and the new apps work")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--from", dest="version", default="0.3.0", choices=MODULES, help="released version"
    )
    parser.add_argument("--pg-url", help="a PostgreSQL database (default: a SQLite file)")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="modora-upgrade-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        if not options.pg_url:
            check(options.version, folder, f"sqlite:///{(folder / 'upgrade.db').as_posix()}")
            return
        import sqlalchemy as sa

        from modora.db import Database

        schema = f"upgrade_{secrets.token_hex(4)}"
        separator = "&" if "?" in options.pg_url else "?"
        database = Database(options.pg_url)
        with database.cursor() as cr:
            cr.execute(sa.schema.CreateSchema(schema))
        try:
            url = f"{options.pg_url}{separator}options=-csearch_path%3D{schema}"
            check(options.version, folder, url)
        finally:
            with database.cursor() as cr:
                cr.execute(sa.schema.DropSchema(schema, cascade=True))
            database.dispose()


if __name__ == "__main__":
    main()
