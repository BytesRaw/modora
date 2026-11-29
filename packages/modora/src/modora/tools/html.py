# SPDX-License-Identifier: Apache-2.0
"""HTML helpers: an allow-list sanitizer and plain text ⇄ HTML conversions.

:func:`sanitize_html` keeps formatting tags and drops everything that can run code or load
content from elsewhere: ``<script>``/``<style>``/``<iframe>`` (with their content), event
handler and ``style`` attributes, and links whose scheme is not ``http``, ``https`` or
``mailto`` (images: ``https`` and inline ``data:image/…``, except SVG). Message bodies are
sanitized when stored, so clients may show them as HTML.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

__all__ = ["html_to_text", "sanitize_html", "text_to_html"]

_ALLOWED: dict[str, set[str]] = {
    "a": {"href", "title", "target", "rel"},
    "abbr": {"title"},
    "b": set(), "blockquote": set(), "br": set(), "code": set(), "div": set(), "em": set(),
    "h1": set(), "h2": set(), "h3": set(), "h4": set(), "h5": set(), "h6": set(), "hr": set(),
    "i": set(), "li": set(), "ol": set(), "p": set(), "pre": set(), "s": set(), "small": set(),
    "span": set(), "strong": set(), "sub": set(), "sup": set(), "u": set(), "ul": set(),
    "table": set(), "thead": set(), "tbody": set(), "tfoot": set(), "tr": set(),
    "th": {"colspan", "rowspan"}, "td": {"colspan", "rowspan"},
    "img": {"src", "alt", "width", "height", "title"},
}  # fmt: skip
_VOID = {"br", "hr", "img"}
_DROP_CONTENT = {"script", "style", "iframe", "object", "embed", "template", "noscript", "title"}
_LINK_SCHEMES = ("http:", "https:", "mailto:")
_IMAGE_DATA = re.compile(r"^data:image/(png|jpe?g|gif|webp);base64,[a-z0-9+/=\s]*$", re.I)


def _safe_url(value: str, *, image: bool) -> bool:
    url = re.sub(r"[\x00-\x20]+", "", value).lower()
    if image:
        return url.startswith("https:") or bool(_IMAGE_DATA.match(value.strip()))
    if url.startswith(("/", "#", "?")) and not url.startswith("//"):
        return True  # relative to the server
    return url.startswith(_LINK_SCHEMES)


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open: list[str] = []
        self.dropping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DROP_CONTENT:
            self.dropping += 1
            return
        if self.dropping or tag not in _ALLOWED:
            return
        kept = []
        for name, value in attrs:
            if name not in _ALLOWED[tag] or value is None:
                continue
            if name in ("href", "src") and not _safe_url(value, image=tag == "img"):
                continue
            kept.append(f' {name}="{html.escape(value, quote=True)}"')
        if tag == "img" and not any(a.startswith(" src=") for a in kept):
            return
        if tag == "a":
            kept = [a for a in kept if not a.startswith((" rel=", " target="))]
            kept.append(' rel="noopener noreferrer" target="_blank"')
        self.out.append(f"<{tag}{''.join(kept)}>")
        if tag not in _VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag in self.open and tag not in _VOID and self.open[-1] == tag:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROP_CONTENT:
            self.dropping = max(0, self.dropping - 1)
            return
        if self.dropping or tag not in self.open:
            return
        while self.open:
            last = self.open.pop()
            self.out.append(f"</{last}>")
            if last == tag:
                break

    def handle_data(self, data: str) -> None:
        if not self.dropping:
            self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        self.close()
        while self.open:
            self.out.append(f"</{self.open.pop()}>")
        return "".join(self.out)


def sanitize_html(value: str | None) -> str:
    """``value`` with only allowed tags, attributes and URLs (see the module docstring)."""
    if not value:
        return ""
    parser = _Sanitizer()
    parser.feed(value)
    return parser.result()


def text_to_html(text: str | None) -> str:
    """Plain text as HTML paragraphs (blank lines) and line breaks, escaped."""
    if not text:
        return ""
    paragraphs = re.split(r"\n\s*\n", text.strip())
    return "".join(
        "<p>" + "<br>".join(html.escape(line) for line in part.splitlines()) + "</p>"
        for part in paragraphs
    )


def html_to_text(value: str | None) -> str:
    """The text of an HTML fragment (for plain-text email parts), blocks on their own lines."""
    if not value:
        return ""
    value = re.sub(r"(?i)<br\s*/?>", "\n", value)
    value = re.sub(r"(?i)</(p|div|h[1-6]|li|tr|table|blockquote)>", "\n", value)
    value = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", value)
    value = re.sub(r"<[^>]+>", "", value)
    lines = [line.strip() for line in html.unescape(value).splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
