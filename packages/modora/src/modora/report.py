# SPDX-License-Identifier: Apache-2.0
"""Reports: component trees rendered to PDF (Typst) or HTML (ARCHITECTURE §9.2, PLAN P7.4).

A report is a method of a model, decorated with :func:`report`, that runs on the records to
print and returns a tree of components::

    from modora import models, report

    class ShopOrder(models.Model):
        _inherit = "shop.order"

        @report(id="report_order", name="Order",
                filename=lambda orders: f"Order-{orders.name}.pdf")
        def report_order(self):
            return report.document(
                report.header(report.company_logo(), report.address(self.env.company)),
                report.for_each(self, lambda o: report.page(
                    report.title(o.name),
                    report.fields(o, ["customer_id", "date"]),
                    report.table(o.line_ids, cols=["product", "quantity", "price", "subtotal"]),
                    report.totals(o, ["amount_total"]),
                )),
            )

``report`` is both the decorator and the namespace of the components (:class:`Reports`).
A later module extends a report by overriding its method and calling ``super()``.

Installing the addon stores a ``sys.action`` of type ``report`` with the external id
``<module>.<id>``; the web client lists it in the form's *Print* menu, and
``GET /report/<pdf|html>/<module.id>/<ids>`` renders it as the user (so access rules apply).

Values are formatted for the user's language (:mod:`modora.tools.formatting`). Text never
becomes Typst markup or HTML: it is passed as Typst string literals and HTML-escaped, so
record values cannot change the layout or inject anything.

In a language written from right to left the page is mirrored: columns, tables and what is
aligned ``left`` (the start of a line) or ``right`` (its end).
"""

from __future__ import annotations

import base64
import html
import re
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from modora.orm.models import BaseModel

__all__ = [
    "Node",
    "ReportDefinition",
    "Reports",
    "address",
    "block",
    "collect_reports",
    "columns",
    "company_logo",
    "document",
    "field",
    "fields",
    "footer",
    "for_each",
    "header",
    "heading",
    "image",
    "namespace",
    "page",
    "page_number",
    "render_html",
    "render_pdf",
    "report",
    "separator",
    "spacer",
    "span",
    "table",
    "text",
    "title",
    "totals",
]

F = TypeVar("F", bound=Callable[..., Any])


def format_field(record: BaseModel, name: str) -> str:
    """:func:`modora.tools.formatting.format_field`, imported when a report renders, so that
    ``import modora`` (which exports :data:`namespace` as ``report``) does not load Babel."""
    from modora.tools.formatting import format_field as format_

    return format_(record, name)


_FONTS = Path(__file__).parent / "fonts"
"""Letters that Typst's own typefaces do not have (Arabic)."""

_SIDES = {"left": "start", "center": "center", "right": "end"}

_NUMERIC = {"integer", "float", "monetary"}


def _q(value: Any) -> str:
    """A Typst string literal."""
    text = "" if value is None else str(value)
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "")
    return '"' + text.replace("\n", "\\n").replace("\t", "\\t") + '"'


def _label(record: BaseModel, name: str) -> str:
    """The label of a field in the language of the report."""
    from modora.tools.i18n import registry_catalog

    label = record._fields[name].string or name
    lang = record.env.lang
    return registry_catalog(record.env.registry, lang).get(label, label) if lang else label


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


@dataclass
class _Context:
    """What rendering collects: image files (Typst) and the language."""

    images: dict[str, bytes] = dataclass_field(default_factory=dict)
    lang: str = "en_US"

    @property
    def direction(self) -> str:
        from modora.tools.i18n import direction

        return direction(self.lang)

    def _aside(self, value: str) -> bool:
        """Whether ``value`` has to be kept apart: signs and digits alone (a phone number, a
        negative amount) turn around between words that run from right to left."""
        return self.direction == "rtl" and not any(c.isalpha() for c in value)

    def value(self, value: str) -> str:
        """The Typst expression of a value."""
        return f"box(text(dir: ltr, {_q(value)}))" if self._aside(value) else _q(value)

    def html_value(self, value: str) -> str:
        return f'<bdi dir="ltr">{_e(value)}</bdi>' if self._aside(value) else _e(value)

    def add_image(self, data: bytes) -> str:
        name = f"image{len(self.images)}.{_image_kind(data)}"
        self.images[name] = data
        return name


def _image_kind(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"GIF8":
        return "gif"
    head = data[:512].lstrip().lower()
    if head.startswith(b"<?xml") or head.startswith(b"<svg") or b"<svg" in head:
        return "svg"
    raise ValueError("unsupported image (PNG, JPEG, GIF or SVG)")


class Node:
    """A report component."""

    def typst(self, ctx: _Context) -> str:
        raise NotImplementedError

    def html(self, ctx: _Context) -> str:
        raise NotImplementedError


def _flatten(children: Iterable[Any]) -> list[Node]:
    flat: list[Node] = []
    for child in children:
        if child is None or child is False:
            continue
        if isinstance(child, Node):
            flat.append(child)
        elif isinstance(child, list | tuple):
            flat.extend(_flatten(child))
        else:
            flat.append(Text(str(child)))
    return flat


class _Container(Node):
    def __init__(self, *children: Any) -> None:
        self.children = _flatten(children)

    def typst(self, ctx: _Context) -> str:
        return "\n".join(child.typst(ctx) for child in self.children)

    def html(self, ctx: _Context) -> str:
        return "".join(child.html(ctx) for child in self.children)


class _Lines(_Container):
    """Texts under each other as the lines of one paragraph."""

    def typst(self, ctx: _Context) -> str:
        return f"#block[#set par(spacing: 0.65em)\n{super().typst(ctx)}]\n"


class Text(Node):
    def __init__(self, value: Any, *, bold: bool = False, size: float | None = None,
                 align: str | None = None, muted: bool = False,
                 ltr: bool = False) -> None:  # fmt: skip
        self.value = value
        self.ltr = ltr
        self.bold = bold
        self.size = size
        self.align = align
        self.muted = muted

    def typst(self, ctx: _Context) -> str:
        args = []
        if self.bold:
            args.append('weight: "bold"')
        if self.size:
            args.append(f"size: {float(self.size)}pt")
        if self.muted:
            args.append("fill: luma(90)")
        if self.ltr:
            args.append("dir: ltr")
        body = f"text({', '.join([*args, _q(self.value)])})"
        if self.ltr:  # as a word of the line, which starts on the side of the page
            body = f"box({body})"
        if self.align in _SIDES:
            body = f"align({_SIDES[self.align]}, {body})"
        return f"#{body};\n"

    def html(self, ctx: _Context) -> str:
        style = []
        if self.bold:
            style.append("font-weight:bold")
        if self.size:
            style.append(f"font-size:{float(self.size)}pt")
        if self.muted:
            style.append("color:#5a5a5a")
        if self.align in _SIDES:
            style.append(f"text-align:{_SIDES[self.align]}")
        value = f'<bdi dir="ltr">{_e(self.value)}</bdi>' if self.ltr else _e(self.value)
        return f'<p style="{";".join(style)}">{value}</p>'


class Heading(Node):
    def __init__(self, value: Any, level: int = 2) -> None:
        self.value = value
        self.level = max(1, min(int(level), 4))

    def typst(self, ctx: _Context) -> str:
        return f"#heading(level: {self.level}, {_q(self.value)});\n"

    def html(self, ctx: _Context) -> str:
        return f"<h{self.level}>{_e(self.value)}</h{self.level}>"


class Image(Node):
    def __init__(self, data: bytes | None, width: float | None = 40) -> None:
        self.data = data
        self.width = width

    def typst(self, ctx: _Context) -> str:
        if not self.data:
            return ""
        name = ctx.add_image(self.data)
        width = f", width: {float(self.width)}mm" if self.width else ""
        return f'#image("{name}"{width});\n'

    def html(self, ctx: _Context) -> str:
        if not self.data:
            return ""
        kind = _image_kind(self.data)
        mime = {"jpg": "image/jpeg", "svg": "image/svg+xml"}.get(kind, f"image/{kind}")
        uri = f"data:{mime};base64,{base64.b64encode(self.data).decode()}"
        width = f' style="width:{float(self.width)}mm"' if self.width else ""
        return f'<img src="{uri}" alt=""{width}>'


class Spacer(Node):
    def __init__(self, height: float = 4) -> None:
        self.height = float(height)

    def typst(self, ctx: _Context) -> str:
        return f"#v({self.height}mm)\n"

    def html(self, ctx: _Context) -> str:
        return f'<div style="height:{self.height}mm"></div>'


class Separator(Node):
    def typst(self, ctx: _Context) -> str:
        return "#line(length: 100%, stroke: 0.5pt + luma(160))\n"

    def html(self, ctx: _Context) -> str:
        return "<hr>"


class PageNumber(Node):
    def typst(self, ctx: _Context) -> str:
        return '#align(end, context text(size: 8pt, counter(page).display("1 / 1", both: true)))\n'

    def html(self, ctx: _Context) -> str:
        return ""


class Columns(_Container):
    def typst(self, ctx: _Context) -> str:
        if not self.children:
            return ""
        cells = ", ".join(f"[{child.typst(ctx)}]" for child in self.children)
        widths = ", ".join("1fr" for _ in self.children)
        return f"#grid(columns: ({widths},), column-gutter: 8mm, {cells})\n"

    def html(self, ctx: _Context) -> str:
        cells = "".join(f'<div class="col">{child.html(ctx)}</div>' for child in self.children)
        return f'<div class="columns">{cells}</div>'


class Page(_Container):
    """Content that starts on a new page, with a company in its printed layout."""

    def __init__(self, *children: Any, company: BaseModel | None = None) -> None:
        super().__init__(*children)
        self.layout = _Layout(company) if company else None

    def typst(self, ctx: _Context) -> str:
        return (self.layout.typst(ctx) if self.layout else "") + super().typst(ctx)

    def html(self, ctx: _Context) -> str:
        return self.layout.html(ctx, super().html(ctx)) if self.layout else super().html(ctx)


class _Layout:
    """How the documents of a company look (``org.company``: layout, colour and footer)."""

    def __init__(self, company: BaseModel) -> None:
        self.company = company.sudo()
        self.kind = self.company.document_layout or "classic"
        self.color = self.company.document_color or "#1F3A5F"
        red, green, blue = (int(self.color[i : i + 2], 16) for i in (1, 3, 5))
        # what is read on the colour: white, or black on a light one
        self.ink = "#000000" if (299 * red + 587 * green + 114 * blue) / 1000 > 150 else "#FFFFFF"

    def _about(self) -> list[str]:
        company = self.company
        place = " ".join(
            str(company[n]) for n in ("zip", "city") if n in company._fields and company[n]
        )
        lines = [company[n] for n in ("street", "street2") if n in company._fields and company[n]]
        lines += [place] if place else []
        lines.append(" · ".join(company[n] for n in ("phone", "email", "website") if company[n]))
        return [line for line in lines if line]

    def typst(self, ctx: _Context) -> str:
        if self.kind == "plain":  # the paper has the rest
            return "#set page(margin: (x: 18mm, top: 48mm, bottom: 32mm), header: [], footer: [])\n"
        band, company = self.kind == "band", self.company
        logo = ""
        if company.logo:
            name = ctx.add_image(company.logo)
            logo = f'#box(height: 15mm, image("{name}", height: 15mm, fit: "contain"))'
        ink = f"rgb({_q(self.ink)})" if band else "luma(70)"
        about = "".join(
            f"#linebreak()#text(size: 8pt, fill: {ink}, {_q(line)})" for line in self._about()
        )
        name_ = f'#text(size: 12pt, weight: "bold", fill: {ink if band else "black"}, {_q(company.name)})'
        header = (
            f"#grid(columns: (1fr, 1fr), align: (start + horizon, end + horizon), [{logo}], "
            f"[#set par(leading: 0.45em);{name_}{about}])"
        )
        color = f"rgb({_q(self.color)})"
        if band:  # in the middle of the colour
            header = f"#block(width: 100%, height: 30mm, align(horizon)[{header}])"
        else:
            header += f"#v(-1mm)#line(length: 100%, stroke: 1pt + {color})"
        footer = (
            "#set text(size: 8pt, fill: luma(70));#grid(columns: (1fr, auto), column-gutter: 6mm, "
            f'text({_q(company.document_footer)}), context counter(page).display("1 / 1", both: true))'
        )
        background = (
            f"#place(top, rect(width: 100%, height: 30mm, fill: {color}))"
            f"#place(bottom, rect(width: 100%, height: 3mm, fill: {color}))"
        ) if band else ""  # fmt: skip
        return (
            f"#set page(margin: (x: 18mm, top: 42mm, bottom: 28mm), header-ascent: 12mm, "
            f"background: [{background}], header: [{header}], footer: [{footer}])\n"
            f"#show heading: set text(fill: {color})\n"
        )

    def html(self, ctx: _Context, body: str) -> str:
        if self.kind == "plain":
            return f'<div style="height:30mm"></div>{body}'
        band, company = self.kind == "band", self.company
        logo = Image(company.logo, None).html(ctx).replace("<img ", '<img class="logo" ')
        about = "".join(f"<br><small>{_e(line)}</small>" for line in self._about())
        style = (
            f"background:{self.color};color:{self.ink}" if band else f"border-color:{self.color}"
        )
        footer = _e(company.document_footer).replace("\n", "<br>")
        return (
            f'<div class="letterhead {self.kind}" style="{style}"><div>{logo}</div>'
            f"<div><b>{_e(company.name)}</b>{about}</div></div>"
            f'<div style="--accent:{self.color}" class="letter">{body}</div>'
            f"<footer><small>{footer}</small></footer>"
        )


class Header(_Container):
    """Shown at the top of every page."""


class Footer(_Container):
    """Shown at the bottom of every page."""


class Span:
    """A row of a table that is a text across it, with a value at its end."""

    def __init__(self, value: Any, amount: str = "", *, bold: bool = False) -> None:
        self.value = value
        self.amount = amount
        self.bold = bold

    def typst(self, ctx: _Context, columns: int) -> str:
        style = 'weight: "bold", ' if self.bold else "fill: luma(70), "
        ends = bool(self.amount) and columns > 1
        text = f"table.cell(colspan: {columns - ends}, align: start, text({style}{_q(self.value)}))"
        return f"{text}, strong({ctx.value(self.amount)})" if ends else text

    def html(self, ctx: _Context, columns: int) -> str:
        ends = bool(self.amount) and columns > 1
        text = _e(self.value).replace("\n", "<br>")
        text = f"<b>{text}</b>" if self.bold else text
        amount = f'<td class="num"><b>{ctx.html_value(self.amount)}</b></td>' if ends else ""
        return f'<tr><td colspan="{columns - ends}">{text}</td>{amount}</tr>'


class Table(Node):
    def __init__(
        self,
        records: BaseModel,
        cols: Sequence[str],
        headers: Sequence[str] | None = None,
        span: Callable[[Any], Span | None] | None = None,
    ) -> None:
        self.span = span
        self.records = records
        self.cols = list(cols)
        self.headers = list(headers) if headers else None

    def _model_fields(self) -> list[Any]:
        model_fields = self.records._fields
        for name in self.cols:
            if name not in model_fields:
                raise ValueError(f"{self.records._name} has no field {name!r}")
        return [model_fields[name] for name in self.cols]

    def _labels(self) -> list[str]:
        if self.headers:
            return self.headers
        self._model_fields()  # the names are right
        return [_label(self.records, name) for name in self.cols]

    def _rows(self) -> list[Span | list[str]]:
        spans = [self.span(record) if self.span else None for record in self.records]
        return [
            span or [format_field(record, name) for name in self.cols]
            for record, span in zip(self.records, spans, strict=True)
        ]

    def typst(self, ctx: _Context) -> str:
        model_fields = self._model_fields()
        numeric = [f.type in _NUMERIC for f in model_fields]
        widths = ", ".join("auto" if num else "1fr" for num in numeric)
        aligns = ", ".join("end" if num else "start" for num in numeric)
        header = ", ".join(f"strong({_q(label)})" for label in self._labels())
        cells = ",\n  ".join(
            row.typst(ctx, len(self.cols)) if isinstance(row, Span)
            else ", ".join(ctx.value(cell) for cell in row)
            for row in self._rows()
        )  # fmt: skip
        body = f",\n  {cells}" if cells else ""
        return (
            f"#table(columns: ({widths},), align: ({aligns},), stroke: none, inset: 5pt,\n"
            f"  table.header({header}), table.hline(stroke: 0.6pt){body}\n)\n"
        )

    def html(self, ctx: _Context) -> str:
        numeric = [f.type in _NUMERIC for f in self._model_fields()]
        head = "".join(
            f'<th class="{"num" if num else ""}">{_e(label)}</th>'
            for label, num in zip(self._labels(), numeric, strict=True)
        )
        rows = "".join(
            row.html(ctx, len(numeric)) if isinstance(row, Span)
            else "<tr>"
            + "".join(
                f'<td class="{"num" if num else ""}">{ctx.html_value(cell)}</td>'
                for cell, num in zip(row, numeric, strict=True)
            )
            + "</tr>"
            for row in self._rows()
        )  # fmt: skip
        return f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"


class Pairs(Node):
    """Label/value pairs of one record's fields (``fields`` and ``totals``)."""

    def __init__(self, record: BaseModel, names: Sequence[str], *, totals: bool = False) -> None:
        record.ensure_one()
        self.record = record
        self.names = list(names)
        self.totals = totals

    def _pairs(self) -> list[tuple[str, str]]:
        return [(_label(self.record, name), format_field(self.record, name)) for name in self.names]

    def typst(self, ctx: _Context) -> str:
        cells = ", ".join(
            f"strong({_q(label)}), {ctx.value(value)}" for label, value in self._pairs()
        )
        if self.totals:
            return (
                f"#align(end, table(columns: (auto, auto), align: (start, end), "
                f"stroke: none, inset: 4pt, {cells}))\n"
            )
        return f"#grid(columns: (auto, 1fr), column-gutter: 6mm, row-gutter: 0.65em, {cells})\n"

    def html(self, ctx: _Context) -> str:
        rows = "".join(
            f'<tr><th>{_e(label)}</th><td class="{"num" if self.totals else ""}">{ctx.html_value(value)}</td></tr>'
            for label, value in self._pairs()
        )
        css = "totals" if self.totals else "pairs"
        return f'<table class="{css}">{rows}</table>'


class Document(_Container):
    """The root: pages, plus the header and footer shown on each."""

    def __init__(self, *children: Any, paper: str = "a4") -> None:
        super().__init__(*children)
        self.paper = paper

    def _parts(self) -> tuple[list[Node], list[Node], list[Node]]:
        headers: list[Node] = [c for c in self.children if isinstance(c, Header)]
        footers: list[Node] = [c for c in self.children if isinstance(c, Footer)]
        body = [c for c in self.children if not isinstance(c, Header | Footer)]
        return headers, footers, body

    def typst(self, ctx: _Context) -> str:
        headers, footers, body = self._parts()
        header = "".join(h.typst(ctx) for h in headers)
        footer = "".join(f.typst(ctx) for f in footers)
        lines = [
            f"#set page(paper: {_q(self.paper)}, margin: (x: 18mm, top: {32 if header else 20}mm, "
            f"bottom: {22 if footer else 18}mm), header: [{header}], footer: [{footer}])",
            f"#set text(size: 10pt, lang: {_q(ctx.lang.partition('_')[0])}, "
            f'dir: {ctx.direction}, font: ("Libertinus Serif", "Noto Naskh Arabic"))',
            # the two typefaces have other heights: lines of the same one, whatever the letters
            *(["#set text(top-edge: 0.66em)"] if ctx.direction == "rtl" else []),
            "#set par(justify: false)",
        ]
        pages_seen = False
        for child in body:
            if isinstance(child, Page):
                if pages_seen:  # with a layout of its own, a page starts by itself
                    lines.append("#pagebreak(weak: true)" if child.layout else "#pagebreak()")
                pages_seen = True
            lines.append(child.typst(ctx))
        return "\n".join(lines) + "\n"

    def html(self, ctx: _Context) -> str:
        headers, footers, body = self._parts()
        header = "".join(h.html(ctx) for h in headers)
        footer = "".join(f.html(ctx) for f in footers)
        sections: list[list[Node]] = [[]]
        for child in body:
            if isinstance(child, Page) and sections[-1]:
                sections.append([])
            sections[-1].append(child)
        pages = "".join(
            f'<section class="page"><header>{header}</header>'
            f"{''.join(c.html(ctx) for c in section)}<footer>{footer}</footer></section>"
            for section in sections
        )
        return (
            f'<!doctype html><html lang="{_e(ctx.lang.replace("_", "-"))}" dir="{ctx.direction}">'
            '<head><meta charset="utf-8"><style>' + _CSS + "</style>"
            f"</head><body>{pages}</body></html>"
        )


_CSS = (
    "body{font-family:Georgia,serif;font-size:10pt;color:#111;margin:0;background:#eee}"
    ".page{background:#fff;max-width:180mm;margin:8mm auto;padding:14mm 16mm}"
    "table{border-collapse:collapse;width:100%;margin:3mm 0}th,td{text-align:start;padding:4px}"
    "thead th{border-bottom:1px solid #333}.num{text-align:end}"
    "table.totals{width:auto;margin-inline-start:auto}table.pairs{width:auto}"
    "table.pairs th{padding-inline-end:6mm}.columns{display:flex;gap:8mm}.col{flex:1}hr{border:0;border-top:1px solid #aaa}"
    ".letterhead{display:flex;justify-content:space-between;gap:8mm;margin-bottom:8mm}"
    ".letterhead>div:last-child{text-align:end}.letterhead .logo{max-height:16mm;max-width:60mm}"
    ".letterhead.classic{border-bottom:2px solid;padding-bottom:3mm}.letterhead.band{padding:6mm}"
    ".letter h1,.letter h2{color:var(--accent)}td{white-space:pre-line}"
    "header,footer{color:#333}h1{font-size:16pt}p{margin:1mm 0}"
)


# ---------------------------------------------------------------- component functions


def document(*children: Any, paper: str = "a4") -> Document:
    """The root of a report: pages (and headers and footers repeated on each)."""
    return Document(*children, paper=paper)


def header(*children: Any) -> Header:
    """Content at the top of every page."""
    return Header(*children)


def footer(*children: Any) -> Footer:
    """Content at the bottom of every page (``page_number()`` shows ``n / total``)."""
    return Footer(*children)


def page(*children: Any, company: BaseModel | None = None) -> Page:
    """Content starting on a new page. ``company``: in its printed layout, with its logo,
    address, colour and footer (*Settings → Companies → Documents*)."""
    return Page(*children, company=company)


def block(*children: Any) -> _Container:
    """Children one under the other, where one is expected: a column of :func:`columns`."""
    return _Container(*children)


def for_each(records: Iterable[Any], render: Callable[[Any], Any]) -> list[Node]:
    """``render(record)`` for each record (typically one ``page`` each)."""
    return _flatten(render(record) for record in records)


def title(value: Any) -> Heading:
    return Heading(value, 1)


def heading(value: Any, level: int = 2) -> Heading:
    return Heading(value, level)


def text(value: Any, *, bold: bool = False, size: float | None = None,
         align: str | None = None, muted: bool = False) -> Text:  # fmt: skip
    """A paragraph of plain text; ``align`` is ``left``, ``center`` or ``right``, mirrored in
    languages written from right to left."""
    return Text(value, bold=bold, size=size, align=align, muted=muted)


def field(record: BaseModel, name: str, *, label: bool = False, bold: bool = False) -> Text:
    """One formatted field value (``label=True``: ``Label: value``)."""
    value = format_field(record, name)
    if label:
        value = f"{_label(record, name)}: {value}"
    return Text(value, bold=bold)


def fields(record: BaseModel, names: Sequence[str]) -> Pairs:
    """Labels and values of a record's fields, in two columns."""
    return Pairs(record, names)


def totals(record: BaseModel, names: Sequence[str]) -> Pairs:
    """Labels and values aligned right, below a table."""
    return Pairs(record, names, totals=True)


def table(records: BaseModel, cols: Sequence[str], headers: Sequence[str] | None = None,
          span: Callable[[Any], Span | None] | None = None) -> Table:  # fmt: skip
    """One row per record, one column per field (numbers aligned right). ``span`` answers for a
    record that is a text across the table, such as a heading, with :func:`span`."""
    return Table(records, cols, headers, span)


def span(value: Any, amount: str = "", *, bold: bool = False) -> Span:
    """A row that is a text across a :func:`table`, with an ``amount`` at its end."""
    return Span(value, amount, bold=bold)


def columns(*children: Any) -> Columns:
    """Children side by side, in equal columns."""
    return Columns(*children)


def image(data: bytes | None, width: float | None = 40) -> Image:
    """A PNG, JPEG, GIF or SVG image (``width`` in millimetres)."""
    return Image(data, width)


def company_logo(company: BaseModel | None = None, width: float = 35) -> Image:
    """The logo of ``company`` (default: the current company), if it has one."""
    if company is None:
        return _Lazy(None, width)
    return Image(company.logo if company else None, width)


class _Lazy(Image):
    """``company_logo()`` without a company: filled in with ``env.company`` when rendered."""


def address(record: BaseModel | None) -> Columns | Text | _Container:
    """Name and address lines of a contact or company (the fields it has)."""
    if not record:
        return _Container()
    record.ensure_one()
    available = record._fields
    lines: list[Node] = [Text(record.display_name, bold=True)]
    lines.extend(
        Text(record[name]) for name in ("street", "street2") if name in available and record[name]
    )
    place = " ".join(
        str(record[name]) for name in ("zip", "city") if name in available and record[name]
    )
    if "state_id" in available and record.state_id:
        place = (
            f"{place}, {record.state_id.display_name}" if place else record.state_id.display_name
        )
    if place:
        lines.append(Text(place))
    if "country_id" in available and record.country_id:
        lines.append(Text(record.country_id.display_name))
    lines.extend(
        Text(record[name], muted=True, ltr=True)
        for name in ("email", "phone")
        if name in available and record[name]
    )
    return _Lines(*lines)


def spacer(height: float = 4) -> Spacer:
    return Spacer(height)


def separator() -> Separator:
    return Separator()


def page_number() -> PageNumber:
    return PageNumber()


# ---------------------------------------------------------------- rendering


def _fill_logos(node: Node, company: Any) -> None:
    for child in getattr(node, "children", ()):
        if isinstance(child, _Lazy):
            child.data = company.logo if company else None
        _fill_logos(child, company)


def _root(tree: Any, env: Any) -> Document:
    root = tree if isinstance(tree, Document) else Document(tree)
    _fill_logos(root, env.company if env is not None else None)
    return root


def _context(env: Any) -> _Context:
    return _Context(lang=(env.lang if env is not None else None) or "en_US")


def typst_source(tree: Any, env: Any = None) -> tuple[str, dict[str, bytes]]:
    """The Typst source of a component tree and the image files it uses."""
    ctx = _context(env)
    return _root(tree, env).typst(ctx), ctx.images


def render_pdf(tree: Any, env: Any = None) -> bytes:
    """Render a component tree to PDF with Typst."""
    import typst

    source, images = typst_source(tree, env)
    # Windows cannot delete a file a handle still holds: never fail a report on cleanup
    with tempfile.TemporaryDirectory(prefix="modora-report-", ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        for name, data in images.items():
            (root / name).write_bytes(data)
        main = root / "main.typ"
        main.write_text(source, encoding="utf-8")
        return typst.compile(str(main), root=str(root), font_paths=[str(_FONTS)])  # type: ignore[return-value]


def render_html(tree: Any, env: Any = None) -> str:
    """Render a component tree to a standalone HTML page (preview, email bodies)."""
    return _root(tree, env).html(_context(env))


# ---------------------------------------------------------------- definitions


@dataclass(frozen=True, slots=True)
class _ReportSpec:
    id: str
    name: str
    filename: str | Callable[[Any], str] | None


@dataclass
class ReportDefinition:
    """A ``@report`` method found in a model definition of a registry."""

    id: str
    """The ``id`` given to ``@report``: a name in the module, or a full external id."""
    model: str
    name: str
    method: str
    """The method's name: it is called on the records to print, so a later module's override
    of it (with ``super()``) changes the report."""
    filename: str | Callable[[Any], str] | None = None
    module: str | None = None

    @property
    def xml_id(self) -> str:
        return self.id if "." in self.id else f"{self.module}.{self.id}"

    def build(self, docs: BaseModel) -> Any:
        if docs._name != self.model:
            raise ValueError(f"report {self.xml_id} prints {self.model}, not {docs._name}")
        return getattr(docs, self.method)()

    def render(self, docs: BaseModel, format: str = "pdf") -> bytes:
        """The report of ``docs`` as PDF bytes or UTF-8 HTML."""
        tree = self.build(docs)
        if format == "pdf":
            return render_pdf(tree, docs.env)
        if format == "html":
            return render_html(tree, docs.env).encode()
        raise ValueError(f"unknown report format {format!r} (pdf or html)")

    def filename_for(self, docs: BaseModel, format: str = "pdf") -> str:
        name = self.filename(docs) if callable(self.filename) and len(docs) == 1 else None
        if name is None and isinstance(self.filename, str):
            name = self.filename
        stem = (name or self.name).rsplit(".", 1)[0] if name else self.name
        for char in '/\\:*?"<>|\n\r':  # a file name, not a path
            stem = stem.replace(char, "_")
        return f"{stem}.{format}"


_ID = re.compile(r"([a-z_][a-z0-9_]*\.)?[a-z_][a-z0-9_]*\Z")


def report(
    *,
    id: str,
    name: str,
    filename: str | Callable[[Any], str] | None = None,
) -> Callable[[F], F]:
    """Declare a report method: ``@report(id="report_order", name="Order")``.

    The method belongs to a model class (``_name`` or ``_inherit``), runs on the records to
    print and returns a component tree. ``id`` is the report's name in its module (external id
    ``<module>.<id>``), or the full external id of another module's report to replace it.
    ``filename`` is a name or a function of the records (used when printing one record).
    Report methods are never callable over RPC.
    """
    if not isinstance(id, str) or not _ID.match(id):
        raise ValueError(f"@report id {id!r}: use lowercase letters, digits and underscores")
    spec = _ReportSpec(id, name, filename)

    def decorate(method: F) -> F:
        method._report = spec  # type: ignore[attr-defined]
        method._api_private = True  # type: ignore[attr-defined]
        return method

    return decorate


def collect_reports(registry: Any) -> list[ReportDefinition]:
    """The ``@report`` methods of a registry's models, in module order (a later module's
    report with the same external id replaces the earlier one)."""
    from modora.orm.registry import module_of

    order = {name: index for index, name in enumerate(registry.modules)}
    found: list[tuple[int, ReportDefinition]] = []
    places: dict[tuple[str, str | None], str] = {}
    for model in registry.values():
        for definition in model._definitions:
            module = definition.__dict__.get("_module") or module_of(definition)
            for attr, value in definition.__dict__.items():
                spec = getattr(value, "_report", None)
                if not isinstance(spec, _ReportSpec):
                    continue
                where = f"{definition.__qualname__}.{attr}"
                if not module:
                    raise ValueError(f"{where}: a report must be defined in an addon")
                if model._abstract:
                    raise ValueError(f"{where}: {model._name} is abstract and cannot have reports")
                found_def = ReportDefinition(
                    spec.id, model._name, spec.name, attr, spec.filename, module
                )
                key = (found_def.xml_id, module)
                if key in places:
                    raise ValueError(
                        f"{where}: report {found_def.xml_id} is already defined by {places[key]}"
                    )
                places[key] = where
                found.append((order.get(module, len(order)), found_def))
    found.sort(key=lambda item: item[0])  # stable: definition order within a module
    return [definition for _index, definition in found]


def registry_reports(registry: Any) -> dict[str, ReportDefinition]:
    """The reports of a registry's modules by external id (a later module's report with the
    same external id replaces the earlier one)."""
    reports = registry.cache.get("reports")
    if reports is None:
        reports = {definition.xml_id: definition for definition in collect_reports(registry)}
        registry.cache["reports"] = reports
    return reports


def report_records(env: Any, module: str) -> list[Any]:
    """Data operations storing the reports of ``module`` as ``sys.action`` records."""
    from modora.data import record

    return [
        record(
            definition.xml_id,
            "sys.action",
            name=definition.name,
            type="report",
            res_model=definition.model,
            report=definition.xml_id,
            view_mode=False,
        )
        for definition in collect_reports(env.registry)
        if definition.module == module
    ]


# ---------------------------------------------------------------- namespace


class Reports:
    """``from modora import report``: the ``@report(...)`` decorator and the components under
    one name (``report.document``, ``report.table`` …). ``from modora import report as r``
    with ``@r.report(...)`` works too."""

    __slots__ = ()

    def __call__(
        self, *, id: str, name: str, filename: str | Callable[[Any], str] | None = None
    ) -> Callable[[F], F]:
        return report(id=id, name=name, filename=filename)

    report = staticmethod(report)
    address = staticmethod(address)
    block = staticmethod(block)
    columns = staticmethod(columns)
    company_logo = staticmethod(company_logo)
    document = staticmethod(document)
    field = staticmethod(field)
    fields = staticmethod(fields)
    footer = staticmethod(footer)
    for_each = staticmethod(for_each)
    header = staticmethod(header)
    heading = staticmethod(heading)
    image = staticmethod(image)
    page = staticmethod(page)
    page_number = staticmethod(page_number)
    separator = staticmethod(separator)
    spacer = staticmethod(spacer)
    span = staticmethod(span)
    table = staticmethod(table)
    text = staticmethod(text)
    title = staticmethod(title)
    totals = staticmethod(totals)
    render_html = staticmethod(render_html)
    render_pdf = staticmethod(render_pdf)
    typst_source = staticmethod(typst_source)


namespace = Reports()
"""What ``from modora import report`` gives."""
