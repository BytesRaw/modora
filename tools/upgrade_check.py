# SPDX-License-Identifier: Apache-2.0
"""P15.2: a database of a released version upgrades to this checkout and loses nothing.

    uv run python tools/upgrade_check.py                       # SQLite
    uv run python tools/upgrade_check.py --pg-url postgresql://modora:modora@localhost/modora_test

It installs the released package from PyPI (with the example addons of its tag) in an
environment of its own, creates a database with contacts, messages, files and orders, upgrades
it with this checkout's ``modora module upgrade``, and compares every record it wrote. On
PostgreSQL it works in a schema of its own, dropped at the end.
"""

from __future__ import annotations

import argparse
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
MODULES = ("contact", "mail", "shop", "shop_discount")

FILL = """
import json
contact = env["contact.contact"].create({"name": "Upgrade Ltd", "is_company": True,
    "email": "hello@upgrade.example", "phone": "+33 1 23 45 67 89"})
person = env["contact.contact"].create({"name": "Ada Example", "parent_id": contact.id,
    "email": "ada@upgrade.example"})
user = env["auth.user"].create({"name": "Uma User", "login": "uma", "password": "upgrade-me-1"})
user.write({"group_ids": [Command.link(env.ref("base.group_user").id)]})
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
        tag = f"v{version}"
        archive = subprocess.run(
            ["git", "archive", tag, "addons/shop", "addons/shop_discount"],
            cwd=ROOT, check=True, capture_output=True,
        ).stdout  # fmt: skip
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(folder / "old", filter="data")
        addons = [f"--with={folder / 'old/addons' / name}" for name in ("shop", "shop_discount")]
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


def check(version: str, folder: Path, url: str) -> None:
    checker = Checker(version, folder, url)
    installs = [part for name in MODULES for part in ("-i", name)]
    checker.run(checker.old, "db", "init", "-d", url, *installs, "--with-demo")
    key = checker.shell(checker.old, FILL, "KEY=")
    before = json.loads(checker.shell(checker.old, READ, "DATA="))
    counts = {model: len(rows) for model, rows in before.items() if isinstance(rows, dict)}
    print(f"{version}: {counts}")
    if not all(counts.values()):
        sys.exit("a model without records checks nothing")

    preview = checker.run(checker.new, "module", "upgrade", "--dry-run", "-d", url)
    print(preview[preview.index("creates:") :].splitlines()[0])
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
    if problems:
        sys.exit("changed by the upgrade:\n" + "\n".join(problems[:30]))
    checker.shell(checker.new, f"KEY = {key!r}\n{AFTER}", "WORKS=")
    again = checker.run(checker.new, "module", "upgrade", "--dry-run", "-d", url)
    if "creates:" in again or "drops: nothing" not in again:
        sys.exit(f"a second upgrade would change something:\n{again}")
    print("upgraded: every record kept, sign-in, API key and orders work")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="version", default="0.1.0", help="released version")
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
