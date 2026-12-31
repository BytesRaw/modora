# SPDX-License-Identifier: Apache-2.0
"""The frame of the pages behind private links. What goes into it is HTML already."""

from __future__ import annotations

from html import escape

STYLE = """
:root{--ink:#1d2430;--soft:#5b6575;--line:#d5dae2;--paper:#fff;--ground:#f3f5f8;--act:#1f3a5f;
--on-act:#fff;--bad:#b3261e;--good:#146c43}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;font:16px/1.5 system-ui,sans-serif;color:var(--ink);background:var(--ground)}
main{max-width:52rem;margin:0 auto;padding:1.5rem 1rem 4rem}
.sheet{background:var(--paper);border:1px solid var(--line);border-radius:12px;
padding:clamp(1rem,4vw,2.25rem);margin-bottom:1rem}
h1{font-size:1.6rem;line-height:1.25;margin:0 0 .25rem;text-wrap:balance}
h2{font-size:1.15rem;margin:0 0 .75rem}
p{margin:0 0 1rem}.soft{color:var(--soft)}.text{white-space:pre-line}
.head{display:flex;flex-wrap:wrap;gap:1rem 2rem;justify-content:space-between;
margin-bottom:1.5rem}
.head img{max-height:3.5rem;max-width:12rem}
.facts{display:grid;grid-template-columns:auto 1fr;gap:.2rem 1rem;margin:0 0 1.25rem}
.facts dt{color:var(--soft)}.facts dd{margin:0}
table{width:100%;border-collapse:collapse;margin:0 0 1rem}
th{font-size:.85rem;color:var(--soft);text-align:start;font-weight:600}
th,td{padding:.55rem .4rem;border-bottom:1px solid var(--line);vertical-align:top}
.num{text-align:end;white-space:nowrap}
.section td{font-weight:700;padding-top:1.25rem}.note td{color:var(--soft)}
td small{display:block;color:var(--soft);white-space:pre-line}
.totals{margin-inline-start:auto;width:min(100%,20rem)}
.totals tr:last-child>*{font-weight:700;font-size:1.15rem;border:0;color:var(--ink)}
label{display:block;font-weight:600;margin-bottom:.3rem}
.tick{display:flex;gap:.6rem;font-weight:400;align-items:flex-start;padding:.6rem 0;
border-bottom:1px solid var(--line);margin:0}
.tick input{width:1.25rem;height:1.25rem;flex:none;margin:.15rem 0 0}.tick b{margin-inline-start:auto}
input[type=text],input[type=number],input[type=date],textarea{width:100%;font:inherit;color:inherit;background:var(--paper);
border:1px solid var(--line);border-radius:8px;padding:.6rem .7rem;margin-bottom:1rem}
textarea{min-height:5rem;resize:vertical}
fieldset{border:1px solid var(--line);border-radius:8px;padding:1rem;margin:0 0 1rem;min-width:0}
legend{font-weight:700;padding:0 .4rem}fieldset small{display:block;color:var(--soft)}
.answer{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:0 1rem}
.answer>small,.answer>p,.answer>.tick{grid-column:1/-1;border:0}.answer>p{margin-bottom:.5rem}
canvas{display:block;width:100%;height:9rem;border:1px dashed var(--soft);border-radius:8px;
background:#fff;touch-action:none;margin-bottom:.5rem}
:focus-visible{outline:2px solid var(--act);outline-offset:2px}
button,.button{font:inherit;font-weight:600;color:var(--on-act);background:var(--act);
border:1px solid var(--act);border-radius:8px;padding:.65rem 1.25rem;cursor:pointer;
display:inline-block;text-decoration:none;min-height:2.75rem}
.quiet{background:none;color:var(--act)}
.row{display:flex;flex-wrap:wrap;gap:.75rem;align-items:center}
.told,.bad{border-radius:8px;padding:.75rem 1rem;margin:0 0 1rem;border:1px solid}
.told{color:var(--good)}.bad{color:var(--bad)}
summary{cursor:pointer;font-weight:600;padding:.4rem 0}
@media (max-width:36rem){.wide{display:none}}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--ink:#e8ebf0;--soft:#a3adbd;
--line:#3d4655;--paper:#1c222c;--ground:#12161d;--act:#9dbbff;--on-act:#10182b;--bad:#ff9d94;
--good:#7fd6a4}.head img{background:#fff;border-radius:6px;padding:.3rem}}
"""


def link_page(title: str, body: str, *, lang: str | None, told: str = "", problem: str = "",
              script: str = "", nonce: str = "") -> str:  # fmt: skip
    """A whole page around ``body``, with what an action answered above it."""
    from modora.tools.i18n import direction

    said = f'<p class="told" role="status">{escape(told)}</p>' if told else ""
    said += f'<p class="bad" role="alert">{escape(problem)}</p>' if problem else ""
    code = f'<script nonce="{nonce}">{script}</script>' if script else ""
    return (
        f'<!doctype html><html lang="{escape((lang or "en").replace("_", "-"))}" '
        f'dir="{direction(lang or "en_US")}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex, nofollow">'
        f"<title>{escape(title)}</title><style>{STYLE}</style></head>"
        f"<body><main>{said}{body}</main>{code}</body></html>"
    )
