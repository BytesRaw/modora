# SPDX-License-Identifier: Apache-2.0
"""P7.4: report components rendered to PDF (Typst) and HTML, report actions and the
``/report`` route."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import modora.addons
from modora import report as r
from modora.config import Config
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.modules.discovery import forget_addons
from modora.orm import Environment

ADDON = {
    "__manifest__.py": """\
        {"name": "Report test", "version": "0.1.0", "depends": ["base"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models, reports\n",
    "models.py": """\
        from modora import api, fields, models


        class Invoice(models.Model):
            _name = "rep.invoice"
            _description = "Invoice"

            name = fields.Char(required=True)
            date = fields.Date()
            state = fields.Selection([("draft", "Draft"), ("paid", "Paid")], default="draft")
            note = fields.Text()
            line_ids = fields.One2many("rep.invoice.line", "invoice_id")
            amount = fields.Float(digits=(16, 2), compute="_compute_amount", store=True)

            @api.depends("line_ids.price")
            def _compute_amount(self):
                for invoice in self:
                    invoice.amount = sum(invoice.line_ids.mapped("price"))


        class InvoiceLine(models.Model):
            _name = "rep.invoice.line"
            _description = "Invoice line"

            invoice_id = fields.Many2one("rep.invoice", required=True, ondelete="cascade")
            product = fields.Char()
            quantity = fields.Integer(default=1)
            price = fields.Float(digits=(16, 2))
    """,
    "reports.py": """\
        from modora import models, report


        class Invoice(models.Model):
            _inherit = "rep.invoice"

            @report(id="report_invoice", name="Invoice",
                    filename=lambda invoices: f"Invoice-{invoices.name}.pdf")
            def report_invoice(self):
                return report.document(
                    report.header(report.company_logo(),
                                  report.text(self.env.company.name, bold=True)),
                    report.footer(report.page_number()),
                    report.for_each(self, lambda inv: report.page(
                        report.title(inv.name),
                        report.fields(inv, ["date", "state"]),
                        report.text(inv.note or ""),
                        report.table(inv.line_ids, cols=["product", "quantity", "price"]),
                        report.totals(inv, ["amount"]),
                    )),
                )

            @report(id="report_note", name="Note")
            def _report_note(self):
                return report.document(report.for_each(self, lambda inv: report.text(inv.note)))
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_invoice_admin,Invoices,rep.invoice,base.group_admin,crud,
        access_line_admin,Invoice lines,rep.invoice.line,base.group_admin,crud,
    """,
}

EXTENSION = {
    "__manifest__.py": """\
        {"name": "Report extension", "version": "0.1.0", "depends": ["reptest"]}
    """,
    "__init__.py": "from . import reports\n",
    "reports.py": """\
        from modora import models, report


        class Invoice(models.Model):
            _inherit = "rep.invoice"

            def report_invoice(self):
                tree = super().report_invoice()
                tree.children.append(report.text("Thank you for your business"))
                return tree

            @report(id="reptest.report_note", name="Short note", filename="note.pdf")
            def _report_short_note(self):
                return report.document(report.text("short"))
    """,
}

NASTY = 'Quote " backslash \\ hash #set page(paper: "a6") ] [ $x$ <b>bold</b> *star* @ref'


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("report_addons")
    for name, files in (("reptest", ADDON), ("reptest_ext", EXTENSION)):
        for relative, content in files.items():
            target = folder / name / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["reptest", "reptest_ext"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules(
        "reptest", "reptest_ext", with_demo=True, addons_path=[addons]
    ) as registry:
        with registry.environment() as env:
            env.ref("base.user_admin").write({"password": "admin-pw"})
            env["rep.invoice"].create({
                "name": "INV/001", "date": "2026-03-01", "note": NASTY,
                "line_ids": [("create", 0, {"product": "Pen", "quantity": 3, "price": 1234.5}),
                             ("create", 0, {"product": NASTY, "price": 2})],
            })  # fmt: skip
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def _invoice(env):
    return env["rep.invoice"].search([("name", "=", "INV/001")])


def test_typst_source_keeps_text_as_text(env):
    invoice = _invoice(env)
    tree = r.document(r.text(NASTY), r.table(invoice.line_ids, cols=["product", "price"]))
    source, images = r.typst_source(tree, env)
    assert images == {}
    assert '#set page(paper: \\"a6\\")' in source  # inside a string literal, escaped
    assert "1,234.50" in source
    pdf = r.render_pdf(tree, env)
    assert pdf.startswith(b"%PDF")


def test_html_is_escaped(env):
    invoice = _invoice(env)
    page = r.render_html(r.document(r.page(r.title(invoice.name), r.text(NASTY))), env)
    assert "<b>bold</b>" not in page and "&lt;b&gt;bold&lt;/b&gt;" in page
    assert "<h1>INV/001</h1>" in page


def test_components(env):
    invoice = _invoice(env)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>'
    tree = r.document(
        r.header(r.image(svg, width=10)),
        r.columns(r.address(env.company), r.fields(invoice, ["name", "date", "state"])),
        r.separator(), r.spacer(), r.heading("Lines", 2),
        r.field(invoice, "amount", label=True), r.totals(invoice, ["amount"]),
    )  # fmt: skip
    source, images = r.typst_source(tree, env)
    assert list(images) == ["image0.svg"]
    assert '"Mar 1, 2026"' in source and '"Draft"' in source and '"Amount: 1,236.50"' in source
    assert r.render_pdf(tree, env).startswith(b"%PDF")
    html = r.render_html(tree, env)
    assert "data:image/svg+xml;base64," in html
    with pytest.raises(ValueError, match="no field"):
        r.typst_source(r.table(invoice.line_ids, cols=["nope"]), env)


@pytest.mark.parametrize("layout", ["classic", "band", "plain"])
def test_the_letterhead_of_a_company(env, layout):
    company = env.company
    company.write({"name": "Ledger & <Co>", "document_layout": layout, "phone": "+44 20",
                   "document_color": "#F2C200", "document_footer": "Bank: 12\nLine two"})  # fmt: skip
    doc = r.document(r.page(r.text("Body"), company=company))
    assert r.render_pdf(doc, env).startswith(b"%PDF")
    page = r.render_html(doc, env)
    assert "Body" in page and "<Co>" not in page
    shown = layout != "plain"  # the paper has the rest
    assert ("Ledger &amp; &lt;Co&gt;" in page) is shown
    assert ("Bank: 12<br>Line two" in page) is shown
    if layout == "band":
        assert "background:#F2C200;color:#000000" in page  # black is read on yellow


def test_a_text_across_a_table(env):
    invoice = env["rep.invoice"].create({
        "name": "INV", "line_ids": [
            ("create", 0, {"product": "Tools & <more>", "price": 0}),
            ("create", 0, {"product": "Hammer", "price": 12.5}),
        ],
    })  # fmt: skip
    doc = r.document(r.table(
        invoice.line_ids, ["product", "quantity", "price"], None,
        lambda line: None if line.price else r.span(line.product, "12.50", bold=True),
    ))  # fmt: skip
    page = r.render_html(doc, env)
    assert '<td colspan="2"><b>Tools &amp; &lt;more&gt;</b></td>' in page
    assert r.render_pdf(doc, env).startswith(b"%PDF")


def test_right_to_left(env):
    invoice = _invoice(env).with_context(lang="ar_SA")
    env["org.company"].browse(1).write({"email": "office@acme.example", "phone": "+966 11 000"})
    tree = r.document(
        r.title("فاتورة"), r.columns(r.address(invoice.env.company), r.text("مرحبا")),
        r.table(invoice.line_ids, cols=["product", "quantity", "price"]),
        r.fields(invoice.env.company, ["name", "phone"]),
    )  # fmt: skip
    source, _images = r.typst_source(tree, invoice.env)
    assert 'strong("الهاتف"), box(text(dir: ltr, "+966 11 000"))' in source  # the plus stays
    assert 'lang: "ar"' in source and "dir: rtl" in source and "Noto Naskh Arabic" in source
    assert "align: right" not in source  # sides follow the direction: start and end
    english, _images = r.typst_source(tree, env)
    assert "dir: rtl" not in english
    pdf = r.render_pdf(tree, invoice.env)
    assert pdf.startswith(b"%PDF") and b"NotoNaskhArabic" in pdf  # the letters are there
    html = r.render_html(tree, invoice.env)
    assert '<html lang="ar-SA" dir="rtl">' in html and '<bdi dir="ltr">+966 11 000</bdi>' in html
    assert '<html lang="en-US" dir="ltr">' in r.render_html(tree, env)


def test_report_action_and_rendering(env):
    action = env.ref("reptest.report_invoice")
    assert (action.type, action.res_model, action.report) == (
        "report", "rep.invoice", "reptest.report_invoice",
    )  # fmt: skip
    note = env.ref("reptest.report_note")
    reports = sorted(env["sys.action"].load_reports("rep.invoice"), key=lambda a: a["id"])
    assert reports == [
        {"id": action.id, "name": "Invoice", "report": "reptest.report_invoice"},
        {"id": note.id, "name": "Short note", "report": "reptest.report_note"},
    ]
    invoice = _invoice(env)
    content, filename, mimetype = action._render_report(invoice.ids, "pdf")
    assert content.startswith(b"%PDF") and filename == "Invoice-INV_001.pdf"
    assert mimetype == "application/pdf"
    html, filename, mimetype = action._render_report(invoice.ids, "html")
    assert b"INV/001" in html and filename.endswith(".html") and mimetype.startswith("text/html")


def test_report_route(registry, addons):
    config = Config.load({"addons_path": [str(addons)]}, environ={})
    registries = Registries(addons_path=[addons])
    server = Server(
        config, databases=StaticDatabases({"r": registry.database}), registries=registries
    )
    try:
        with TestClient(server.app(), headers={"X-Modora-Database": "r"}) as client:
            with registry.environment() as env:
                invoice_id = _invoice(env).id
            url = f"/report/pdf/reptest.report_invoice/{invoice_id}"
            assert client.get(url).status_code == 401
            login = client.post(
                "/web/session/login", json={"login": "admin", "password": "admin-pw"}
            )
            assert login.status_code == 200
            response = client.get(url)
            assert response.status_code == 200, response.text
            assert response.content.startswith(b"%PDF")
            assert response.headers["content-type"] == "application/pdf"
            assert "Invoice-INV_001.pdf" in response.headers["content-disposition"]
            html = client.get(f"/report/html/reptest.report_invoice/{invoice_id}?download=1")
            assert html.status_code == 200
            assert html.headers["content-disposition"].startswith("attachment")
            assert "default-src 'none'" in html.headers["content-security-policy"]
            assert client.get(f"/report/pdf/reptest.nope/{invoice_id}").status_code == 404
            assert client.get(f"/report/doc/reptest.report_invoice/{invoice_id}").status_code == 422
            assert client.get("/report/pdf/reptest.report_invoice/x").status_code == 400
        with TestClient(server.app(), headers={"X-Modora-Database": "r"}) as client:
            demo = client.post("/web/session/login", json={"login": "demo", "password": "demo"})
            assert demo.status_code == 200
            assert client.get(url).status_code == 403  # no read access to invoices
    finally:
        registries.close()


def test_report_namespace():
    import modora
    import modora.report as module
    from modora import report

    assert report is modora.report and report is r
    assert report.document is module.document and report.report is module.report
    method = report(id="report_x", name="X")(lambda self: None)
    assert method._report.id == "report_x" and method._api_private
    with pytest.raises(ValueError, match="lowercase"):
        report(id="Report X", name="X")


def test_report_methods(env):
    from modora.orm.api import is_public_method
    from modora.report import registry_reports

    model = type(env["rep.invoice"])
    assert not is_public_method(model, "report_invoice")  # an override keeps it private
    reports = registry_reports(env.registry)
    assert reports["reptest.report_invoice"].module == "reptest"
    replaced = reports["reptest.report_note"]
    assert (replaced.module, replaced.method, replaced.name) == (
        "reptest_ext", "_report_short_note", "Short note",
    )  # fmt: skip
    invoice = _invoice(env)
    html, _name, _type = env.ref("reptest.report_invoice")._render_report(invoice.ids, "html")
    assert b"INV/001" in html and b"Thank you for your business" in html  # super() extension
    content, filename, _type = env.ref("reptest.report_note")._render_report(invoice.ids, "html")
    assert b"short" in content and filename == "note.html"
    with pytest.raises(ValueError, match=r"prints rep\.invoice,"):
        replaced.build(env["rep.invoice.line"])
