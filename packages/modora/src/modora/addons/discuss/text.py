# SPDX-License-Identifier: Apache-2.0
"""What people type, as HTML: links, mentions and light marks (``**bold**``, ``*italic*``,
``~~struck~~``, ``` `code` ```, ``> quote``, ``- list`` and fenced code).

Everything typed is escaped and only the tags written here are added, so the result needs no
sanitizer; the text itself is kept too, for editing and searching.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping

ALL = "all"
"""``@all``: every member of the room."""

_FENCE = re.compile(r"^```[^\n`]*\n(.*?)\n?```[ \t]*$", re.S | re.M)
_INLINE = re.compile(
    r"`(?P<code>[^`\n]+)`"
    r"|(?P<url>https?://[^\s<>\"]+|(?<![\w/])/web/[\w\-./]+)"
    r"|\*\*(?P<bold>[^\s*](?:[^*\n]*[^\s*])?)\*\*"
    r"|(?<![\w*])\*(?P<italic>[^\s*](?:[^*\n]*[^\s*])?)\*(?![\w*])"
    r"|~~(?P<struck>[^\s~](?:[^~\n]*[^\s~])?)~~"
)
RECORD = re.compile(r"^/web/(?:[\w\-.]+/)*?(?P<action>[a-z][\w\-]*)/(?P<id>\d+)$")
"""The address of a record in the client: the last action and the record open in it."""


def _trim(url: str) -> tuple[str, str]:
    """A link without the punctuation that ends the sentence around it, and that."""
    end = len(url)
    while end:
        last = url[end - 1]
        if last in ".,;:!?'" or (last == ")" and url.count(")", 0, end) > url.count("(", 0, end)):
            end -= 1
        else:
            break
    return url[:end], url[end:]


def links(text: str) -> list[str]:
    """The addresses in ``text``, code left out."""
    found = []
    for match in _INLINE.finditer(_FENCE.sub("", text)):
        if match["url"]:
            found.append(_trim(match["url"])[0])
        for name in ("bold", "italic", "struck"):
            if match[name]:
                found += links(match[name])
    return found


def _inline(text: str, names: Mapping[str, int | None], mention: re.Pattern[str] | None) -> str:
    out: list[str] = []
    last = 0

    def plain(part: str) -> None:
        if mention is None:
            out.append(html.escape(part, quote=False))
            return
        at = 0
        for found in mention.finditer(part):
            user = names[found[1]]
            out.append(html.escape(part[at : found.start()], quote=False))
            target = "" if user is None else f' data-user="{user}"'
            out.append(f'<span class="md-mention-name"{target}>@{html.escape(found[1])}</span>')
            at = found.end()
        out.append(html.escape(part[at:], quote=False))

    for match in _INLINE.finditer(text):
        plain(text[last : match.start()])
        last = match.end()
        if match["code"]:
            out.append(f"<code>{html.escape(match['code'], quote=False)}</code>")
        elif match["url"]:
            url, rest = _trim(match["url"])
            address = html.escape(url, quote=True)
            out.append(
                f'<a href="{address}" rel="noopener noreferrer" target="_blank">{address}</a>'
            )
            plain(rest)
        else:
            for name, tag in (("bold", "strong"), ("italic", "em"), ("struck", "s")):
                if match[name]:
                    out.append(f"<{tag}>{_inline(match[name], names, mention)}</{tag}>")
    plain(text[last:])
    return "".join(out)


def _blocks(text: str, names: Mapping[str, int | None], mention: re.Pattern[str] | None) -> str:
    """Paragraphs, quotes and lists of a text without fenced code."""
    out: list[str] = []
    kind, lines = "", [""]

    def close() -> None:
        shown = [_inline(line, names, mention) for line in lines]
        if kind == "li":
            out.append("<ul>" + "".join(f"<li>{line}</li>" for line in shown) + "</ul>")
        elif any(lines):
            body = "<br>".join(shown)
            out.append(f"<blockquote>{body}</blockquote>" if kind == "quote" else f"<p>{body}</p>")

    for line in text.strip("\n").split("\n"):
        if line.startswith("> ") or line == ">":
            now, line = "quote", line[2:]
        elif re.match(r"[-*] \S", line):
            now, line = "li", line[2:]
        else:
            now = "p" if line.strip() else ""
        if now != kind or not now:
            close()
            kind, lines = now, []
        if now:
            lines.append(line)
    close()
    return "".join(out)


def to_html(text: str, mentions: Mapping[int, str] | None = None, everyone: bool = False) -> str:
    """``text`` as HTML; ``mentions`` are the users mentioned with the names typed after
    ``@``, ``everyone`` whether ``@all`` is one too."""
    names: dict[str, int | None] = {name: uid for uid, name in (mentions or {}).items() if name}
    if everyone:
        names[ALL] = None
    mention = None
    if names:
        options = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
        mention = re.compile(rf"(?<![\w@])@({options})(?!\w)")
    out: list[str] = []
    last = 0
    for fence in _FENCE.finditer(text):
        out.append(_blocks(text[last : fence.start()], names, mention))
        out.append(f"<pre><code>{html.escape(fence[1], quote=False)}</code></pre>")
        last = fence.end()
    out.append(_blocks(text[last:], names, mention))
    return "".join(out)
