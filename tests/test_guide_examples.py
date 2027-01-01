# SPDX-License-Identifier: Apache-2.0
"""P15.1: every Python example of the guides runs.

The examples describe one scratch module, ``library``. Its models, views and data files are the
guides' own blocks, put together with what they leave out; the other examples run as they are
written on sample records. An example is found by a piece of its text, and one that no table
below names fails :func:`test_every_example_is_used`: a new one has to be made to run.

``shaping.md``, ``customizable.md`` and ``addon-authors.md`` have tests of their own
(``packages/modora/tests/cli``).
"""

from __future__ import annotations

import re
import textwrap
import unittest
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import modora.addons
import modora.ai
from modora import Command, _, api, fields, models, ui
from modora.addons.ai.models.provider import AiProvider
from modora.ai import FakeProvider, Message, Request, ToolCall
from modora.exceptions import UserError, ValidationError
from modora.modules.discovery import forget_addons
from modora.modules.manifest import load_manifest
from modora.orm import Environment, Registry
from modora.tests import run_jobs
from modora.tests.case import registry_provider

DOCS = Path(__file__).parents[1] / "docs"
GUIDES = ["guide/orm.md", "guide/modules.md", "guide/services.md", "guide/ai.md",
          "guide/discuss.md", "guide/crm.md", "guide/testing.md", "reference/ui.md",
          "deployment.md"]  # fmt: skip
BLOCK = re.compile(r"^```python\n(.*?)^```$", re.MULTILINE | re.DOTALL)

pytestmark = pytest.mark.skipif(not DOCS.exists(), reason="needs the repository's docs folder")


def blocks(guide: str) -> list[str]:
    [path] = [name for name in GUIDES if name.endswith(guide)]
    return BLOCK.findall((DOCS / path).read_text(encoding="utf-8"))


def example(name: str) -> str:
    """``"orm.md: a piece of its text"`` → the only example of the guide holding that text."""
    guide, _sep, piece = name.partition(": ")
    found = [code for code in blocks(guide) if piece in code]
    assert len(found) == 1, f"{len(found)} examples for {name!r}"
    return found[0]


# ---------------------------------------------------------------- the module

HEADER = """\
import re
from datetime import timedelta

from modora import Command, _, _lt, api, fields, models, report, ui, view
from modora.exceptions import UserError, ValidationError

STATES = [("draft", "Draft"), ("open", "Open"), ("late", "Late"), ("returned", "Returned")]
"""

#: What the examples take for granted, by the example it has to come before.
MISSING = {
    "orm.md: class LibraryLoanFine": """
class LoanFields(models.Model):
    _inherit = "library.loan"

    name = fields.Char()
    code = fields.Char()
    date = fields.Date(default=fields.Date.today)
    member_id = fields.Many2one("contact.contact")
    user_id = fields.Many2one("auth.user", tracking=True)
    branch_id = fields.Many2one("library.branch")
    duration_days = fields.Integer()
    hold_until = fields.Datetime()

    def release(self):
        self.write({"hold_until": False})

    def action_send_reminder(self):
        return True

    def _archive_related(self):
        self.mapped("book_id").write({"state": "lost"})


class Branch(models.Model):
    _name = "library.branch"
    _description = "Branch"

    name = fields.Char()


class Supplier(models.Model):
    _name = "library.supplier"
    _description = "Supplier"

    name = fields.Char()
    company_id = fields.Many2one("org.company")


class BookFields(models.Model):
    _name = "library.book"
    _inherit = ["library.book", "mail.thread"]

    loan_ids = fields.One2many("library.loan", "book_id")
    loan_count = fields.Integer(compute="_compute_loan_count")
    fine_count = fields.Integer(compute="_compute_loan_count")
    notes = fields.Text()

    @api.depends("loan_ids")
    def _compute_loan_count(self):
        for book in self:
            book.loan_count = book.fine_count = len(book.loan_ids)

    def action_lend(self):
        self.write({"state": "lent"})

    def action_open_author(self):
        return False

    def action_reset_fines(self):
        self.write({"fine_total": 0})


class Email(models.Model):
    _name = "library.email"
    _description = "Email"

    subject = fields.Char()
    body = fields.Text()
    budget = fields.Float()


class Visit(models.Model):
    _name = "library.visit"
    _description = "Visit"

    user_id = fields.Many2one("auth.user")
    place = fields.Char()
    start = fields.Datetime()
    stop = fields.Datetime()
    all_day = fields.Boolean()


class RentalOrder(models.Model):
    _name = "rental.order"
    _description = "Rental order"

    deal_id = fields.Many2one("crm.deal")
    currency_id = fields.Many2one("locale.currency")
    total = fields.Monetary()
""",
}

#: The models: ``(example, how it is used)``. ``None``: whole classes, else the model whose
#: attributes and methods it shows.
MODELS: list[tuple[str, str | None]] = [
    ("orm.md: class LibraryAuthor", None),
    ("orm.md: _title_author_idx", "library.index_sample"),
    ("orm.md: _kept = models.Guard", "library.index_sample"),
    ("orm.md: subtotal = fields.Monetary", "library.purchase"),
    ("orm.md: class Supply", None),
    ("orm.md: class LibraryLoan(models.Model)", None),
    ("orm.md: def _check_days", "library.loan"),
    ("orm.md: def _onchange_book", "library.loan"),
    ("orm.md: Called by a form button", "library.loan"),
    ("orm.md: def action_archive_all", "library.loan"),
    ("services.md: member_id = fields.Many2one", None),
    ("services.md: class LibraryLoan(models.Model):\n    _name = \"library.loan\"\n    _inherit", None),
    ("orm.md: class LibraryLoanFine", None),
    ("orm.md: class ReviewedMixin", None),
    ("orm.md: class LibraryMember", None),
    ("services.md: next_by_code", "library.loan"),
    ("services.md: class LibrarySettings", None),
    ("services.md: _custom_fields = True", None),
    ("services.md: def receive_return", None),
    ("services.md: class ContactAddressNL", None),
    ("services.md: _search_fields =", None),
    ("services.md: _duplicate_keys =", None),
    ("services.md: def _cron_send_reminders", "library.loan"),
    ("services.md: def _next_hold", "library.loan"),
    ("services.md: _audit = True", None),
    ("services.md: def _send_to_carrier", "library.loan"),
    ("services.md: def report_loan", None),
    ("ai.md: def action_send_reminder", None),
    ("ai.md: class Toolbox", None),
    ("discuss.md: def action_confirm", None),
    ("crm.md: class DealRentals", None),
    ("crm.md: class Ticket", None),
    ("ui.md: def _view_list", None),
    ("ui.md: ui.stat_button(\"library.action_book_loans\", type=\"action\", string=\"Loans\",\n"
     "                               icon=\"history\", count=\"loan_count\"),\n            ),",
     "library.book"),
    ("ui.md: def _view_search", "library.book"),
    ("ui.md: def _view_kanban", "library.book"),
    ("ui.md: def _view_pivot", "library.book"),
    ("ui.md: def _view_calendar", "library.visit"),
    ("ui.md: def _view_dashboard", "library.loan"),
    ("ui.md: action_open_author", "library.book"),
    ("ui.md: library_fines.action_book_fines", "library.book"),
    ("ui.md: class LibraryBookFine", None),
]  # fmt: skip

#: The data files: ``(file, example)``, in the order they are loaded.
DATA = [
    ("security/groups.py", "modules.md: group_librarian"),
    ("data/sequences.py", "services.md: seq_loan"),
    ("data/sequences_again.py", "modules.md: seq_loan"),
    ("data/crons.py", "services.md: cron_overdue"),
    ("data/mail_templates.py", "services.md: record(\"mail_overdue"),
    ("data/loans_action.py", "ui.md: action(\"action_book_loans\""),
    ("data/map.py", "services.md: library_map"),
    ("data/rooms.py", "discuss.md: room_sales\", \"discuss.room\""),
]  # fmt: skip
CODE = [
    ("__init__.py", "modules.md: from . import controllers, models"),
    ("controllers/main.py", "modules.md: class LibraryApi"),
    ("demo/books.py", "modules.md: author_le_guin"),
    ("__manifest__.py", 'modules.md: "post_init"'),
]
RECORDS_HEADER = "from modora.data import action, record, ref\n\nRECORDS = [\n{}\n]\n"
OWN_FILES = {
    "controllers/__init__.py": "from . import main\n",
    "security/fines.py": RECORDS_HEADER.format(
        'record("group_fines", "auth.group", name="Library / Fines"),\n'
        'record("tag_fantasy", "library.tag", name="Fantasy"),\n'
        'record("author_tolkien", "library.author", name="J. R. R. Tolkien"),\n'
        'action("action_members", "Members", "library.member", path="members"),\n'
        'action("action_book_fines", "Fines", "library.loan", path="book-fines"),\n'
    ),
}


def _extends(code: str, known: set[str]) -> str:
    """A guide shows ``_name = "library.loan"`` again and again: from the second time on, the
    class extends the model."""

    def again(match: re.Match[str]) -> str:
        name, parents = match[1], match[2]
        if name not in known:
            known.add(name)
            return match[0]
        if parents is None:
            return f'    _inherit = "{name}"\n'
        listed = parents.strip("[]")
        return f'    _name = "{name}"\n    _inherit = ["{name}", {listed}]\n'

    return re.sub(r'^    _name = "([\w.]+)"\n(?:    _inherit = (.+)\n)?', again, code, flags=re.M)


def _models_file() -> str:
    parts = [HEADER]
    known = {"contact.contact", "shop.order", "crm.deal"}
    for number, (name, model) in enumerate(MODELS):
        if name in MISSING:
            parts.append(_extends(MISSING[name], known))
        code = example(name).replace("library_fines.", "library.")
        code = code.replace("my_shop.", "library.").replace(
            "            ...\n        ),", "        ),"
        )
        if name == "orm.md: class Supply":
            code = code.partition("\nsupply.")[0]
        if name == "ui.md: action_open_author":
            code = code.replace('"book_form"', '"book_form_stats"')
        if name == "ui.md: class LibraryBookFine":
            code = code.replace('"book_form_fines"', '"book_form_fine_total"')
        if model is not None:
            verb = "_inherit" if model in known else "_name"
            extra = ""
            if verb == "_name":
                known.add(model)
                extra = OWN_FIELDS.get(model, "")
            body = textwrap.indent(extra + code, "    ")
            code = f'class Part(models.Model):\n    {verb} = "{model}"\n\n{body}'
        code = _extends(code, known) if model is None else code
        # several examples name their class the same: the last one would replace the others
        parts.append(re.sub(r"^class (\w+)\(", rf"class \g<1>{number}(", code, flags=re.M))
    return "\n\n".join(parts)


OWN_FIELDS = {
    "library.index_sample": 'title = fields.Char()\nauthor_id = fields.Many2one("library.author")\n'
    'book_id = fields.Many2one("library.book")\nstate = fields.Char()\nisbn = fields.Char()\n'
    "pages = fields.Integer()\n",
    "library.purchase": 'line_ids = fields.One2many("library.purchase.line", "purchase_id")\n',
}
PURCHASE_LINE = """

class PurchaseLine(models.Model):
    _name = "library.purchase.line"

    purchase_id = fields.Many2one("library.purchase")
    currency_id = fields.Many2one(related="purchase_id.currency_id")
    subtotal = fields.Monetary()
"""


def _write_module(folder: Path) -> None:
    def write(name: str, content: str) -> None:
        target = folder / "library" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    write("models.py", _models_file() + PURCHASE_LINE)
    for name, content in OWN_FILES.items():
        write(name, content)
    for name, wanted in [*DATA, *CODE]:
        code = example(wanted)
        if name.startswith("data/") and "RECORDS" not in code:
            code = RECORDS_HEADER.format(code.rstrip() + ",")
        write(name, code)
    init = folder / "library/__init__.py"
    init.write_text(init.read_text("utf-8") + "\n\ndef set_defaults(env):\n    pass\n", "utf-8")
    manifest = eval(example('modules.md: "post_init"'))
    manifest["depends"] = ["contact", "mail", "agenda", "ai", "discuss", "crm", "shop"]
    names = [name for name, _wanted in DATA]
    manifest["data"] = [names[0], "security/fines.py", "security/sys.access.csv", *names[1:]]
    write("__manifest__.py", repr(manifest))
    models_named = sorted(set(re.findall(r'^    _name = "((?:library|helpdesk)\.[\w.]+)"',
                                         _models_file() + PURCHASE_LINE, re.M)))  # fmt: skip
    rows = [
        f"access_{name.replace('.', '_')},{name},{name},base.group_user,crud,"
        for name in models_named if "mixin" not in name
    ]  # fmt: skip
    write("security/sys.access.csv", "\n".join(["id,name,model,group_id,operations,domain", *rows]))


@pytest.fixture(scope="module")
def registry(install_modules, tmp_path_factory) -> Iterator[Registry]:
    folder = tmp_path_factory.mktemp("guides")
    _write_module(folder)
    path = list(modora.addons.__path__)
    with install_modules("library", with_demo=True, addons_path=[folder]) as made:
        with made.environment() as env:
            run_jobs(env)  # those of the installation
        yield made
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["library"])


@pytest.fixture
def env(registry) -> Iterator[Environment]:
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.rollback()
        cr.close()


# ---------------------------------------------------------------- the statements


@pytest.fixture
def names(env, monkeypatch) -> dict[str, Any]:
    """The records and names the examples speak of."""
    author = env["library.author"].create({"name": "Ursula Kroeber"})
    books = env["library.book"].create([
        {"title": "Tehanu", "author_id": author.id, "pages": 252, "price": 8},
        {"title": "Always Coming Home", "author_id": author.id, "pages": 523, "price": 20},
        {"title": "Lavinia", "author_id": author.id, "pages": 279, "state": "lent"},
    ])  # fmt: skip
    contact = env["contact.contact"].create({"name": "Ann", "email": "ann@example.com"})
    lent = env["library.book"].create([
        {"title": f"Lent {number}", "author_id": author.id} for number in range(3)
    ])  # fmt: skip
    loans = env["library.loan"].create([
        {"book_id": book.id, "member_id": contact.id, "state": "late", "user_id": 1}
        for book in lent
    ])  # fmt: skip
    demo = env.ref("base.user_demo")
    order = env["shop.order"].create({"customer_id": contact.id})
    companies = env["org.company"].create([{"name": "Paris"}, {"name": "Lyon"}])
    env.flush_all()
    return {
        "env": env, "self": order, "author": author, "books": books, "book": books[0],
        "other": books[1], "risky": books[1], "isbn": "9780151", "a": books[:2], "b": books[1:],
        "tags": env["library.tag"].create([{"name": "Dragons"}, {"name": "Sea"}]),
        "loans": loans, "loan": loans[0], "demo": demo, "user": demo, "uid": demo.id,
        "company": companies[0], "paris": companies[0], "lyon": companies[1],
        "tag": env["library.tag"].create({"name": "Wind"}),
        "supply": env["library.supply"].create({}),
        "members": env["library.member"],
        "member": env["library.member"].create({"contact_id": contact.id}),
        "branch": env["library.branch"].create({"name": "Centre"}),
        "ticket": SimpleNamespace(create_date=fields.Datetime.now() - timedelta(days=3),
                                  close_date=fields.Datetime.now()),
        "pdf_bytes": b"%PDF-1.7", "room": env.ref("library.room_sales"),
        "emails": env["library.email"].create([{"subject": "Desks", "body": "We have 900 euros"}]),
        "Command": Command, "fields": fields, "models": models, "api": api, "ui": ui, "_": _,
        "timedelta": timedelta, "ValidationError": ValidationError, "UserError": UserError,
        "Message": Message, "Request": Request,
    }  # fmt: skip


def _custom_fields(names: dict[str, Any], _patch: Any) -> None:
    names["env"]["sys.custom_field"].create([
        {"model": "library.member", "string": "Level", "name": "custom_level",
         "field_type": "selection", "selection": "gold: Gold\nsilver: Silver"},
        {"model": "library.member", "string": "Joined", "name": "custom_joined",
         "field_type": "date"},
    ])  # fmt: skip
    names["env"].flush_all()


def _scripted(*script: Any) -> Callable[[dict[str, Any], Any], None]:
    """A model that answers with ``script``, for the examples that ask one."""

    def prepare(names: dict[str, Any], patch: Any) -> None:
        env = names["env"]
        fake = FakeProvider(list(script), repeat_last=True)
        patch.setattr(AiProvider, "_client", lambda self: fake)
        patch.setattr(modora.ai, "make_provider", lambda *args, **kwargs: fake)
        provider = env["ai.provider"].create({"name": "Scripted", "kind": "fake"})
        llm = env["ai.llm"].create({"name": "Fast", "model_id": "fast", "kind": "fake",
                                    "provider_id": provider.id})  # fmt: skip
        for purpose in ("fast", "smart"):
            env["sys.config"].set_param(f"ai.llm_{purpose}", str(llm.id))
        names["chat"] = env(user=names["uid"], su=False)["ai.chat"].create({"llm_id": llm.id})
        names["emails"] = names["emails"].with_user(names["uid"])
        names["fake"] = fake

    return prepare


def _extracted(request: Request) -> str:
    ids = [int(i) for i in re.findall(r'"id": ?(\d+)', request.messages[-1].text)]
    rows = [f'{{"id": {i}, "budget": 900.0, "decision_date": null}}' for i in ids]
    return f'{{"results": [{", ".join(rows)}]}}'


def _old_name(names: dict[str, Any], _patch: Any) -> None:
    from modora.tools import sql

    names["env"].cr.execute(sql("ALTER TABLE library_book ADD COLUMN name VARCHAR"))


def _files_and_a_note(names: dict[str, Any], _monkeypatch: Any) -> None:
    names["scan"] = names["env"]["sys.attachment"].create({"name": "scan.txt", "content": b"x"})
    names["note_id"] = names["loan"].message_post("Wrong loan", message_type="note")


Check = Callable[[dict[str, Any]], Any]
#: ``example: (what it needs, what is true afterwards)``.
STATEMENTS: dict[str, tuple[Callable[[dict[str, Any], Any], None] | None, Check]] = {
    "orm.md: the current user (auth.user": (None, lambda n: not n["books"]),
    "orm.md: # number of records": (None, lambda n: n["book"].title),
    "orm.md: a | b ": (None, lambda n: True),
    "orm.md: books.filtered(lambda": (None, lambda n: True),
    "orm.md: books.sudo()": (None, lambda n: True),
    "orm.md: # 1 query: the search": (None, lambda n: n["book"].title),
    "orm.md: The Dispossessed": (
        None, lambda n: not n["books"].exists() and n["copy"].exists().price == 12.5),
    "orm.md: The Lathe of Heaven": (
        None, lambda n: not n["other"].exists() and n["book"].tag_ids == n["tags"]
        and "The Lathe of Heaven" in n["author"].book_ids.mapped("title")),
    "orm.md: search_fetch(": (None, lambda n: True),
    "orm.md: # lent books, or available": (None, lambda n: True),
    "orm.md: read_group(": (None, lambda n: True),
    "orm.md: from modora.tools import sql": (None, lambda n: n["rows"][-1][1] >= 1),
    "orm.md: env.cr.savepoint()": (None, lambda n: n["risky"].isbn == n["isbn"]),
    "modules.md: pre_title.py": (_old_name, lambda n: n["migrate"](n["env"], "0.1.0") is None),
    "modules.md: pre_names.py": (None, lambda n: n["migrate"](n["env"], "0.1.0") is None),
    "services.md: \"library.loan_days\", \"21\"": (
        None, lambda n: n["days"] == 21 and not n["config"].get_param("library.loan_days")),
    "services.md: set_default(": (
        None, lambda n: "duration_days" not in n["env"]["library.loan"].default_get(
            ["duration_days"]) and n["env"]["library.loan"].default_get(["state"])),
    "services.md: custom_joined desc": (
        _custom_fields, lambda n: n["members"].search([("custom_level", "=", "silver")])
        == n["member"]),
    "services.md: \"overdue\", {\"days\": 3}": (None, lambda n: True),
    "services.md: records_by_key(env": (None, lambda n: True),
    "services.md: \"contract.pdf\"": (
        None, lambda n: n["env"]["sys.attachment"].search([("name", "=", "contract.pdf")])),
    "services.md: with_delay()": (
        None, lambda n: n["env"]["sys.job"].search([("name", "=", "Overdue reminders")])),
    "services.md: schedule_standard": (None, lambda n: n["due"] and n["spent"] > 0),
    "services.md: loan.files_add(": (
        _files_and_a_note, lambda n: not n["scan"].exists()
        and n["env"]["mail.message"].browse(n["note_id"]).deleted_date),
    "services.md: message_post_with_template": (
        None, lambda n: n["env"]["mail.activity"].search([("summary", "=", "Call the member")])),
    "services.md: \"new_char\", \"=\", \"late\"": (None, lambda n: True),
    "services.md: kind=\"mail.kind_call\"": (
        None, lambda n: n["env"]["mail.activity"].search([("res_model", "=", "library.loan")])),
    "services.md: cadence_start": (
        None, lambda n: n["env"]["mail.activity"].search_count([]) and n["cadence"].exists()),
    "services.md: mention_ids": (
        None, lambda n: n["env"]["mail.inbox"].search([("user_id", "=", n["demo"].id)])),
    "services.md: \"Site visit\"": (None, lambda n: n["event"].attendee_ids),
    "services.md: \"Export ready\"": (None, lambda n: True),
    "services.md: is already lent": (None, lambda n: True),
    "services.md: books.export_data": (
        None, lambda n: n["result"]["created"] == 1 and not n["result"]["messages"]),
    "ai.md: make_provider(": (
        _scripted(ToolCall("1", "find_order", {"reference": "S00042"}), "It is 120."),
        lambda n: n["result"].response.text == "It is 120."),
    "ai.md: _for_purpose(": (_scripted("Short."), lambda n: n["response"].text == "Short."),
    "ai.md: Agent(env.registry": (
        _scripted("Done."), lambda n: n["env"]["ai.run"].search([], limit=1).outcome == "done"),
    "ai.md: class Lead(": (_scripted(_extracted), lambda n: n["emails"].budget == 900),
    "discuss.md: access_audience": (None, lambda n: n["shared"].env.audience is not None),
    "crm.md: _capture(": (None, lambda n: n["deal"].contact_id.email == "ada@example.com"),
    "ui.md: ui.field(\"date_due\", readonly=": (None, lambda n: True),
    "deployment.md: mail.smtp_host": (
        None, lambda n: n["config"].get_param("mail.smtp_port") == "587"),
}  # fmt: skip
#: Examples shown for what they raise.
RAISES = {"services.md: is already lent": UserError}
#: Scripts that call another service with no database open.
OUTSIDE = ["ai.md: make_provider("]
TESTS = ["testing.md: class TestLoan", "testing.md: def test_list_reads_are_batched",
         "testing.md: def test_reminder_is_sent"]  # fmt: skip
ELSEWHERE = ["testing.md: install_modules", "modules.md: catch_up"]


@pytest.mark.parametrize("name", STATEMENTS)
def test_statements(name: str, names, monkeypatch) -> None:
    prepare, check = STATEMENTS[name]
    if prepare is not None:
        prepare(names, monkeypatch)
    code = example(name).replace("env.cr.commit()", "env.flush_all()")
    if name in RAISES:
        with pytest.raises(RAISES[name]):
            exec(compile(code, name, "exec"), names)
        return
    with names["env"].cr.outside() if name in OUTSIDE else nullcontext():
        exec(compile(code, name, "exec"), names)
    assert check(names), f"{name}: the example ran, and did not do what it says"
    names["env"].flush_all()


def test_per_company_values(names) -> None:
    code = example("orm.md: class Supply").partition("\n\nsupply.")[2]
    exec("supply." + code, names)
    assert names["supply"].with_company(names["paris"]).cost == 12
    assert names["supply"].with_company(names["lyon"]).cost == 0


def test_what_the_module_does(env, names) -> None:
    """The methods the guides show do what the text says."""
    loan, book = names["loan"], names["book"]
    assert loan.name.startswith("L20")  # numbered by the sequence
    assert loan.date_due == loan.date_start + timedelta(days=21)
    with pytest.raises(ValidationError, match="must be positive"):
        env["library.loan"].create({"book_id": book.id, "days": 0})
    late = env["library.loan"].create({"book_id": book.id, "date_start": "2020-01-01"})
    assert env["library.loan"].search([("late", "=", True)]) >= late
    late.code = "B-7"
    late.action_return()
    assert (late.state, late.fine, book.state) == ("fined", 2.0, "available")
    env["library.loan"]._cron_send_reminders()
    late.hold_until = "2020-02-01 12:00:00"
    assert env["library.loan"]._next_hold() == late.hold_until
    env["library.loan"]._cron_release_holds()
    assert env["library.loan"]._next_hold() is None
    assert late.action_archive_all() and book.state == "lost"
    assert env["library.loan"].receive_return({"code": "B-7"})

    content, filename, mimetype = env.ref("library.report_loan")._render_report(loan.ids, "pdf")
    assert content.startswith(b"%PDF") and mimetype == "application/pdf"
    assert filename == f"Loan-{loan.book_id.title}.pdf"

    usd = env["locale.currency"].search([("name", "=", "USD")])
    purchase = env["library.purchase"].create({
        "currency_id": usd.id, "unit_cost": 1.2345,
        "line_ids": [Command.create({"subtotal": 0.1}), Command.create({"subtotal": 0.2})],
    })  # fmt: skip
    assert (purchase.subtotal, purchase.tax, purchase.total) == (0.3, 0.05, 0.35)
    assert purchase.unit_cost == 1.2345

    review = env["library.review"].create({"book_id": book.id})
    review.action_review()
    assert review.reviewed_by and review.reviewed_on

    order = names["self"]
    order.write({"line_ids": [Command.create({"product": "Pen", "quantity": 1, "price": 2})]})
    order.action_confirm()
    assert env["discuss.message"].search([("room_id", "=", names["room"].id)])

    dutch = env["locale.country"].search([("code", "=", "NL")])
    with pytest.raises(ValidationError, match="not a Dutch postcode"):
        env["contact.contact"].create({"name": "Jan", "country_id": dutch.id, "zip": "12"})
    assert {"late_orders"} <= {tool.name for tool in env["ai.toolbox"]._tools()}
    assert env["library.member"]._view_form()
    ticket = env["helpdesk.ticket"].create({"contact_id": names["member"].contact_id.id})
    assert ticket._message_contacts() == {ticket.id: ticket.contact_id.ids}


def test_the_settings_page(env) -> None:
    settings = env["sys.settings"].create({"library_loan_days": 14, "group_library_fines": True})
    settings.execute()
    assert env["sys.config"].get_param("library.loan_days") == "14"
    assert env.ref("library.group_fines") in env.ref("base.group_user").implied_ids


def test_test_cases(registry) -> None:
    """The test class of the testing guide, with the tests shown further down."""
    main, *others = (example(name) for name in TESTS)
    code = "\n".join([main, *(textwrap.indent(other, "    ") for other in others)])
    namespace: dict[str, Any] = {"__name__": "modora.addons.library.tests.test_loan"}
    exec(compile(code, "testing.md", "exec"), namespace)
    token = registry_provider.set(lambda _module: registry)
    try:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(namespace["TestLoan"])
        result = unittest.TestResult()
        suite.run(result)
    finally:
        registry_provider.reset(token)
    assert not result.errors and not result.failures, [*result.errors, *result.failures]
    assert result.testsRun == 5 and not result.skipped

    exec(compile(example(ELSEWHERE[0]), "testing.md", "exec"), namespace)
    namespace["test_with_fixtures"](lambda *_args, **_kwargs: nullcontext(registry))


def test_the_manifest_of_a_connection(tmp_path) -> None:
    (tmp_path / "__manifest__.py").write_text(example(ELSEWHERE[1]), "utf-8")
    manifest = load_manifest(tmp_path)
    assert manifest.connects and manifest.depends == ("library", "sales")


def test_every_example_is_used() -> None:
    tables = [name for name, _model in MODELS]
    tables += [name for _file, name in [*DATA, *CODE]]
    tables += [*STATEMENTS, *TESTS, *ELSEWHERE]
    used = {(name.partition(": ")[0], example(name)) for name in tables}
    unused = [
        f"{guide}: {code.strip().splitlines()[0]}"
        for guide in GUIDES for code in blocks(guide.rpartition("/")[2])
        if (guide.rpartition("/")[2], code) not in used
    ]  # fmt: skip
    assert unused == []
