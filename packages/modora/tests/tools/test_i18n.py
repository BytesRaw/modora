# SPDX-License-Identifier: Apache-2.0
"""P7.6: code, interface and data translations from addon ``.po`` files; export and import."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest
from typer.testing import CliRunner

import modora.addons
from modora.modules.discovery import forget_addons
from modora.orm import Environment
from modora.tools.i18n import (
    LazyTranslation,
    _,
    _for,
    catalog,
    client_catalog,
    direction,
    export_po,
    extract_terms,
    import_po,
    read_po,
    untranslated,
)

PO_HEADER = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'

ADDON = {
    "__manifest__.py": """\
        {"name": "Translated", "version": "0.1.0", "depends": ["base"],
         "data": ["data/menus.py"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import _, _for, _lt, api, fields, models, ui, view
        from modora.exceptions import UserError

        GREETING = _lt("Good morning")
        KEPT = "A note that is done stays."


        class Note(models.Model):
            _name = "tx.note"
            _description = "Note"

            name = fields.Char(string="Title", required=True, help="What the note is about")
            _once = models.UniqueIndex("name", message="There is a note of this title.")
            _named = models.Constraint("name <> ''", "A note has a title.")
            _kept = models.Guard("delete", "OLD.state = 'done'", KEPT)
            state = fields.Selection([("draft", "Draft"), ("done", "Done")], default="draft")

            @api.batch_action("Finish", confirm="Finish these notes?")
            def action_finish(self):
                self.write({"state": "done"})

            def greet(self, name):
                return _("Hello %s", name)

            def tell(self, lang):
                return _for(lang, "Told to {name}", name="Ana")

            def greet_named(self, name):
                return _("Hello {name}, again", name=name)

            def fail(self):
                raise UserError(_("Not allowed"))

            def constant(self):
                return str(GREETING)

            @view(id="note_form", type="form")
            def _view_form(self):
                return ui.form(ui.sheet(ui.group(
                    ui.field("name", placeholder="Type a title"), string="Main", name="main")))
    """,
    "data/menus.py": """\
        from modora.data import action, menu

        RECORDS = [
            action("action_notes", "Notes", "tx.note"),
            menu("menu_notes", "Notes", action="action_notes"),
        ]
    """,
    "i18n/fr.po": PO_HEADER
    + textwrap.dedent("""\
        msgid "Hello %s"
        msgstr "Bonjour %s"

        msgid "Hello {name}, again"
        msgstr "Re-bonjour {name}"

        msgid "Not allowed"
        msgstr "Interdit"

        msgid "Told to {name}"
        msgstr "Dit à {name}"

        msgid "There is a note of this title."
        msgstr "Une note a déjà ce titre."

        #: client/client/index.tsx
        msgid "Pin it"
        msgstr "Épingler"

        #: client/client/index.tsx
        msgid "1 pin"
        msgid_plural "{count} pins"
        msgstr[0] "{count} épingle"
        msgstr[1] "{count} épingles"

        msgid "Finish"
        msgstr "Terminer"

        msgid "Finish these notes?"
        msgstr "Terminer ces notes ?"

        msgid "A note that is done stays."
        msgstr "Une note terminée reste."

        msgid "Good morning"
        msgstr "Bonjour (matin)"

        msgid "Title"
        msgstr "Titre"

        msgid "What the note is about"
        msgstr "Le sujet de la note"

        msgid "Done"
        msgstr "Fait"

        msgid "Main"
        msgstr "Principal"

        msgid "Type a title"
        msgstr "Saisir un titre"

        msgid "Notes"
        msgstr "Remarques"
    """),
    "i18n/fr_CA.po": PO_HEADER + 'msgid "Not allowed"\nmsgstr "Pas permis"\n',
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("i18n_addons")
    for relative, content in ADDON.items():
        target = folder / "txtest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["txtest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("txtest", addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def test_catalogs_merge_language_variants(registry):
    assert catalog("txtest", "fr_FR")["Not allowed"] == "Interdit"
    assert catalog("txtest", "fr_CA")["Not allowed"] == "Pas permis"
    assert catalog("txtest", "fr_CA")["Title"] == "Titre"
    assert catalog("txtest", "en_US") == {} and catalog("txtest", "de_DE") == {}


def test_code_strings(env):
    notes = env["tx.note"]
    fr = notes.with_context(lang="fr_FR")
    assert notes.greet("Ana") == "Hello Ana"
    assert fr.greet("Ana") == "Bonjour Ana"
    assert fr.greet_named("Ana") == "Re-bonjour Ana"
    from modora.exceptions import UserError

    with pytest.raises(UserError, match="Interdit"):
        fr.fail()
    assert _("Hello %s", "x") == "Hello x"  # outside an addon: the source
    assert notes.constant() == "Good morning"  # lazy, no request: the source


def test_texts_for_somebody_else(env):
    assert env["tx.note"].tell("fr_FR") == "Dit à Ana"
    assert env["tx.note"].with_context(lang="fr_FR").tell("en_US") == "Told to Ana"
    assert _for(None, "Told to {name}", name="x") == "Told to x"


def test_messages_of_constraints(env):
    from modora.exceptions import ValidationError

    env["tx.note"].create({"name": "One"})
    with pytest.raises(ValidationError, match=r"Une note a déjà ce titre\."):
        env["tx.note"].with_context(lang="fr_FR").create({"name": "One"})


def test_messages_of_guards_and_bulk_actions(env):
    from modora.exceptions import ValidationError

    notes = env["tx.note"].with_context(lang="fr_FR")
    note = notes.create({"name": "Two", "state": "done"})
    with pytest.raises(ValidationError, match=r"Une note terminée reste\."), env.cr.savepoint():
        note.unlink()
    [action] = notes.get_views([[None, "list"]])["models"]["tx.note"]["batch_actions"]
    assert (action["string"], action["confirm"]) == ("Terminer", "Terminer ces notes ?")
    terms = extract_terms(env, "txtest")
    for text in (
        "Finish",
        "Finish these notes?",
        "A note has a title.",
        "A note that is done stays.",
    ):
        assert terms[text] == ["code:models.py"]


def test_client_texts(env):
    assert client_catalog(["txtest"], "fr_FR") == {
        "Pin it": "Épingler",
        "1 pin": ["{count} épingle", "{count} épingles"],
    }
    assert client_catalog(["txtest"], "de_DE") == {} == client_catalog(["txtest"], "../fr")
    terms = extract_terms(env, "web")  # the client's own, in a checkout
    assert terms["Save"][0].startswith("client/")
    assert ("1 record", "{count} records") in terms
    assert [direction(lang) for lang in ("ar_SA", "he_IL", "fr_FR", "en_US")] == ["rtl", "rtl", "ltr", "ltr"]  # fmt: skip


def test_untranslated(env):
    missing = untranslated(env, "txtest", "fr")
    assert "Draft" in missing and "Done" not in missing and "Told to {name}" not in missing
    assert missing["Draft"] == ["field:tx.note.state"]


def test_lazy_strings_follow_the_request(registry):
    from modora.http.request import current_request

    class FakeRequest:
        def __init__(self) -> None:
            self.context = {"lang": "fr_FR"}

    lazy = LazyTranslation("Good morning", "txtest")
    token = current_request.set(FakeRequest())  # type: ignore[arg-type]
    try:
        assert str(lazy) == "Bonjour (matin)" and f"{lazy}!" == "Bonjour (matin)!"
    finally:
        current_request.reset(token)
    assert str(lazy) == "Good morning" and lazy.source == "Good morning"


def test_interface_strings(env):
    fr = env(context={"lang": "fr_FR"})
    described = fr["tx.note"].fields_get(["name", "state"])
    assert described["name"]["string"] == "Titre"
    assert described["name"]["help"] == "Le sujet de la note"
    assert described["state"]["selection"] == [["draft", "Draft"], ["done", "Fait"]]
    arch = fr["tx.note"].get_views([[None, "form"]])["views"]["form"]["arch"]
    group = arch["children"][0]["children"][0]
    assert group["attrs"]["string"] == "Principal"
    assert group["children"][0]["attrs"]["placeholder"] == "Saisir un titre"
    english = env["tx.note"].get_views([[None, "form"]])["views"]["form"]["arch"]
    assert english["children"][0]["children"][0]["attrs"]["string"] == "Main"


def test_data_translations_follow_active_languages(env):
    menu = env.ref("txtest.menu_notes")
    assert menu.with_context(lang="fr_FR").name == "Notes"  # French is not active yet
    french = env["sys.lang"].with_context(active_test=False).search([("code", "=", "fr_FR")])
    french.active = True
    assert menu.with_context(lang="fr_FR").name == "Remarques"
    assert env.ref("txtest.action_notes").with_context(lang="fr_FR").name == "Remarques"
    assert menu.with_context(lang="en_US").name == "Notes"
    tree = env["sys.menu"].with_context(lang="fr_FR").load_menus()
    assert "Remarques" in [node["name"] for node in tree]


def test_export_and_import(env, tmp_path):
    terms = extract_terms(env, "txtest")
    assert terms["Hello %s"] == ["code:models.py"]
    assert "view:txtest.note_form" in terms["Type a title"]
    assert "field:tx.note.name" in terms["Title"] and "field:tx.note.state" in terms["Done"]
    assert set(terms["Notes"]) == {
        "model:sys.action,name:txtest.action_notes", "model:sys.menu,name:txtest.menu_notes",
    }  # fmt: skip
    target = export_po(env, "txtest", "fr", tmp_path / "fr.po")
    exported = target.read_text(encoding="utf-8")
    assert "#: code:models.py\n" in exported
    assert 'msgid "Hello %s"\nmsgstr ""' in exported  # a new file: untranslated
    (tmp_path / "fr.po").write_text(
        exported.replace('msgid "Notes"\nmsgstr ""', 'msgid "Notes"\nmsgstr "Carnets"'),
        encoding="utf-8",
    )
    assert read_po(tmp_path / "fr.po") == {"Notes": "Carnets"}
    kept = export_po(env, "txtest", "fr", tmp_path / "fr.po")  # keeps the translation
    assert read_po(kept) == {"Notes": "Carnets"}
    assert import_po(env, "txtest", "fr_FR", tmp_path / "fr.po") == 2
    assert env.ref("txtest.menu_notes").with_context(lang="fr_FR").name == "Carnets"
    assert import_po(env, "txtest", "fr_FR", tmp_path / "fr.po") == 0  # nothing changes


def test_i18n_commands(registry, addons, tmp_path):
    from urllib.parse import quote

    from modora.cli import app

    database = registry.database
    url = database.url.render_as_string(hide_password=False).replace("+psycopg", "")
    if database.schema:
        url += "?options=" + quote(f"-csearch_path={database.schema}")
    runner = CliRunner()
    out = tmp_path / "txtest-fr.po"
    common = ["-d", url, "--addons-path", str(addons)]
    result = runner.invoke(
        app, ["i18n", "export", "txtest", "--lang", "fr", *common, "-o", str(out)], env={}
    )
    assert result.exit_code == 0, result.output
    assert 'msgid "Hello %s"' in out.read_text(encoding="utf-8")
    result = runner.invoke(app, ["i18n", "import", "txtest", "--lang", "fr_FR", *common], env={})
    assert result.exit_code == 0, result.output
    assert "translated value(s) of txtest loaded for fr_FR" in result.output
    result = runner.invoke(app, ["i18n", "check", "txtest", "--lang", "fr", *common], env={})
    assert result.exit_code == 1
    assert "txtest: 'Draft' (field:tx.note.state)" in result.output
    assert "'Done'" not in result.output
