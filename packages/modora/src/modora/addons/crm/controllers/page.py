# SPDX-License-Identifier: Apache-2.0
"""The pages of web forms, as HTML. Everything that is not markup of this file is escaped."""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any

from modora import _

STYLE = """
:root{--ink:#1d2430;--soft:#5b6575;--line:#c9d0da;--paper:#fff;--ground:#f3f5f8;--act:#2456d6;
--on-act:#fff;--bad:#b3261e}
*{box-sizing:border-box}
body{margin:0;font:16px/1.5 system-ui,sans-serif;color:var(--ink);background:var(--ground)}
main{max-width:34rem;margin:0 auto;padding:2.5rem 1.25rem}
form,.done{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:1.75rem}
h1{font-size:1.5rem;line-height:1.25;margin:0 0 .5rem;text-wrap:balance}
p{margin:0 0 1.25rem;color:var(--soft);white-space:pre-line}
.field{margin:0 0 1.1rem}
label,legend{display:block;font-weight:600;margin-bottom:.3rem}
.tick{display:flex;gap:.6rem;align-items:flex-start;font-weight:400}
.tick input{width:1.15rem;height:1.15rem;margin:.2rem 0 0;flex:none}
input[type=text],input[type=email],input[type=tel],textarea,select{width:100%;font:inherit;
color:inherit;background:var(--paper);border:1px solid var(--line);border-radius:8px;
padding:.6rem .7rem}
textarea{min-height:7rem;resize:vertical}
:focus-visible{outline:2px solid var(--act);outline-offset:1px}
:is(input,textarea,select)[aria-invalid=true]{border-color:var(--bad)}
.bad{color:var(--bad);font-size:.9rem;margin:.3rem 0 0}
.star{color:var(--soft);font-weight:400}
button{font:inherit;font-weight:600;color:var(--on-act);background:var(--act);border:0;
border-radius:8px;padding:.7rem 1.4rem;cursor:pointer}
.trap{position:absolute;left:-200vw;width:1px;height:1px;overflow:hidden}
.embed{background:none}
.embed main{max-width:none;padding:2px}
"""
DARK = """
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--ink:#e8ebf0;--soft:#a3adbd;
--line:#3d4655;--paper:#1c222c;--ground:#12161d;--act:#8fb0ff;--on-act:#10182b;--bad:#ff9d94}}
"""
HEIGHT = (
    "new ResizeObserver(function(){parent.postMessage({modoraFormHeight:"
    'document.body.scrollHeight},"*")}).observe(document.body)'
)
COMPLETE = {"name": "name", "email": "email", "phone": "tel", "organization": "organization"}


def form_page(form: Any, values: Mapping[str, Any], problems: Mapping[str, str], *, embed: bool,
              nonce: str, action: str) -> str:  # fmt: skip
    """The form, with what was filled in and what is wrong with it."""
    parts = [f"<h1>{escape(form.name)}</h1>"]
    if form.intro:
        parts.append(f"<p>{escape(form.intro)}</p>")
    if problems.get(""):
        parts.append(f'<p class="bad" role="alert">{escape(problems[""])}</p>')
    parts += [_question(field, values, problems) for field in form.field_ids]
    if form.consent:
        parts.append(_box("consent", form.consent, values, problems, required=True))
    hidden = {"url": values.get("url"), "referrer": values.get("referrer"),
              "embed": "1" if embed else ""}  # fmt: skip
    for name, value in hidden.items():
        if isinstance(value, str) and value:
            parts.append(f'<input type="hidden" name="{name}" value="{escape(value[:500])}">')
    parts.append(
        f'<div class="trap" aria-hidden="true"><label>{escape(_("Leave this empty"))}'
        '<input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>'
        f'<button type="submit">{escape(form.button)}</button>'
    )
    # the browser's own checks are left out: they would speak another language than the page
    body = f'<form method="post" action="{escape(action)}" novalidate>{"".join(parts)}</form>'
    return _document(form, body, embed, nonce)


def thanks_page(form: Any, *, embed: bool, nonce: str, action: str) -> str:
    body = (
        f'<div class="done" role="status"><h1>{escape(form.name)}</h1>'
        f"<p>{escape(form.thanks)}</p></div>"
    )
    return _document(form, body, embed, nonce)


def _question(field: Any, values: Mapping[str, Any], problems: Mapping[str, str]) -> str:
    name, shown = field._input(), field._shown()
    if shown == "check":
        return _box(name, field.label, values, problems, required=field.required)
    value = values.get(name)
    value = value if isinstance(value, str) else ""
    attributes = f'id="{name}" name="{name}"{_wrong(name, problems)}'
    if field.required:
        attributes += ' aria-required="true"'
    if shown == "long":
        control = f"<textarea {attributes}>{escape(value)}</textarea>"
    elif shown == "choice":
        options = "".join(
            f"<option{' selected' if choice == value else ''}>{escape(choice)}</option>"
            for choice in field._choices()
        )
        control = f'<select {attributes}><option value=""></option>{options}</select>'
    else:
        complete = COMPLETE.get(field.asks, "off")
        control = (
            f'<input type="{shown}" {attributes} autocomplete="{complete}" value="{escape(value)}">'
        )
    optional = "" if field.required else f' <span class="star">({escape(_("optional"))})</span>'
    return (
        f'<div class="field"><label for="{name}">{escape(field.label)}{optional}</label>'
        f"{control}{_problem(name, problems)}</div>"
    )


def _box(name: str, label: str, values: Mapping[str, Any], problems: Mapping[str, str], *,
         required: bool) -> str:  # fmt: skip
    checked = " checked" if values.get(name) else ""
    needed = ' aria-required="true"' if required else ""
    return (
        f'<div class="field"><label class="tick"><input type="checkbox" name="{name}" value="1"'
        f"{checked}{needed}{_wrong(name, problems)}><span>{escape(label)}</span></label>"
        f"{_problem(name, problems)}</div>"
    )


def _wrong(name: str, problems: Mapping[str, str]) -> str:
    return f' aria-invalid="true" aria-describedby="{name}-bad"' if name in problems else ""


def _problem(name: str, problems: Mapping[str, str]) -> str:
    if name not in problems:
        return ""
    return f'<p class="bad" id="{name}-bad">{escape(problems[name])}</p>'


def _document(form: Any, body: str, embed: bool, nonce: str) -> str:
    language = escape((form.env.context.get("lang") or "en").replace("_", "-"))
    # a frame has the colours of a light page: it cannot know those of the page around it
    style = STYLE if embed else STYLE + DARK
    script = f'<script nonce="{nonce}">{HEIGHT}</script>' if embed else ""
    return (
        f'<!doctype html><html lang="{language}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(form.name)}</title><style>{style}</style></head>"
        f"<body{' class=embed' if embed else ''}><main>{body}</main>{script}</body></html>"
    )
