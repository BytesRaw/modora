// SPDX-License-Identifier: Apache-2.0
/** Formatted text with a small toolbar (`RichTextEditor`) and its read-only form
 * (`RichText`). Both show HTML only after `sanitizeHtml`: an allowlist of tags and
 * attributes, parsed in an inert document, so stored HTML can never run a script or load
 * anything when shown or edited. */

import { t } from "@modora/i18n";
import { type KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { Button } from "./button";
import { cx } from "./cx";
import { BoldIcon, BulletsIcon, HeadingIcon, ItalicIcon, LinkIcon } from "./icons";
import { Field, TextInput } from "./input";
import { Dialog } from "./overlay";

const TAGS = new Set([
  "p", "br", "b", "strong", "i", "em", "u", "s", "ul", "ol", "li", "a", "h2", "h3", "h4",
  "blockquote", "code", "pre", "hr", "span", "div", "table", "thead", "tbody", "tr", "th", "td",
]);
/** Elements dropped with their content (anything else unknown keeps its text). */
const DROP = new Set(["script", "style", "iframe", "object", "embed", "template", "noscript", "svg", "math", "link", "meta", "base", "form", "input", "button", "textarea", "select"]);
const SAFE_URL = /^(https?:|mailto:|tel:|\/|#)/i;

/** HTML with only the allowed tags, `href` on links (http, https, mailto, tel, relative) and
 * no other attribute. */
export function sanitizeHtml(html: string): string {
  if (!html) return "";
  if (typeof DOMParser === "undefined") return "";
  const doc = new DOMParser().parseFromString(`<body>${html}</body>`, "text/html");
  const clean = (node: Node, into: Node) => {
    for (const child of Array.from(node.childNodes)) {
      if (child.nodeType === Node.TEXT_NODE) {
        into.appendChild(document.createTextNode(child.textContent ?? ""));
        continue;
      }
      if (child.nodeType !== Node.ELEMENT_NODE) continue;
      const element = child as Element;
      const tag = element.tagName.toLowerCase();
      if (DROP.has(tag)) continue;
      if (!TAGS.has(tag)) {
        clean(element, into); // unwrap: keep the text
        continue;
      }
      const copy = document.createElement(tag);
      if (tag === "a") {
        const href = element.getAttribute("href")?.trim() ?? "";
        if (SAFE_URL.test(href)) {
          copy.setAttribute("href", href);
          copy.setAttribute("rel", "noopener noreferrer nofollow");
          copy.setAttribute("target", "_blank");
        }
      }
      clean(element, copy);
      into.appendChild(copy);
    }
  };
  const out = document.createElement("div");
  clean(doc.body, out);
  return out.innerHTML;
}

/** Sanitized HTML, read-only. */
export function RichText({ html, className }: { html: string; className?: string }) {
  return <div className={cx("md-richtext", className)} dir="auto" dangerouslySetInnerHTML={{ __html: sanitizeHtml(html) }} />;
}

export interface RichTextEditorProps {
  label: string;
  value: string;
  /** Called with sanitized HTML when the editor loses focus (and on Ctrl+Enter). */
  onChange: (html: string) => void;
  placeholder?: string;
  disabled?: boolean;
  invalid?: boolean;
  minHeight?: number;
}

/** The address a link gets from what was typed: `example.com` is a web page and `ann@example.com`
 * an email; `null` when it is nothing a link may lead to. */
export function linkAddress(typed: string): string | null {
  const text = typed.trim();
  if (!text || /\s/.test(text)) return null;
  if (SAFE_URL.test(text)) return text;
  if (/^[^@/:]+@[^@/:]+\.[^@/:]+$/.test(text)) return `mailto:${text}`;
  return /^[^/?#:@]+\.[^/?#:@]+(:\d+)?([/?#]|$)/.test(text) ? `https://${text}` : null;
}

interface EditedLink {
  /** What the link takes the place of: the selected text, the link the caret is in, or a place. */
  range: Range;
  href: string;
  text: string;
  /** Whether it is a link already. */
  existing: boolean;
}

function LinkDialog({ link, onDone }: { link: EditedLink; onDone: (change: { href: string; text: string } | "remove" | null) => void }) {
  const [href, setHref] = useState(link.href);
  const [text, setText] = useState(link.text);
  const [wrong, setWrong] = useState(false);
  const apply = () => {
    const address = linkAddress(href);
    if (address) onDone({ href: address, text: text.trim() });
    else setWrong(true);
  };
  // the editor is part of a record's form: Enter is for the link, not for the form
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    event.stopPropagation();
    apply();
  };
  return (
    <Dialog
      open
      size="sm"
      title={link.existing ? t("Edit link") : t("Add a link")}
      onOpenChange={(open) => open || onDone(null)}
      actions={
        <>
          {link.existing ? (
            <Button variant="quiet" onClick={() => onDone("remove")}>
              {t("Remove link")}
            </Button>
          ) : null}
          <Button variant="quiet" onClick={() => onDone(null)}>
            {t("Cancel")}
          </Button>
          <Button variant="primary" disabled={!href.trim()} onClick={apply}>
            {link.existing ? t("Change") : t("Add")}
          </Button>
        </>
      }
    >
      <div className="md-rte-link" onKeyDown={onKeyDown}>
        <Field label={t("Address")}>
          <TextInput
            block
            inputMode="url"
            autoFocus
            autoComplete="off"
            aria-label={t("Address")}
            placeholder={t("https://example.com")}
            value={href}
            error={wrong ? t("Type a web address, an email address or a page of this site.") : undefined}
            onChange={(event) => {
              setHref(event.target.value);
              setWrong(false);
            }}
          />
        </Field>
        <Field label={t("Text")}>
          <TextInput block autoComplete="off" aria-label={t("Text")} placeholder={t("The address itself")} value={text} onChange={(event) => setText(event.target.value)} />
        </Field>
      </div>
    </Dialog>
  );
}

const COMMANDS = [
  { command: "bold", label: t("Bold"), icon: BoldIcon, keys: "Control+B" },
  { command: "italic", label: t("Italic"), icon: ItalicIcon, keys: "Control+I" },
  { command: "heading", label: t("Heading"), icon: HeadingIcon },
  { command: "insertUnorderedList", label: t("Bulleted list"), icon: BulletsIcon },
  { command: "createLink", label: t("Link"), icon: LinkIcon, keys: "Control+K" },
] as const;

export function RichTextEditor({ label, value, onChange, placeholder, disabled = false, invalid = false, minHeight = 96 }: RichTextEditorProps) {
  const area = useRef<HTMLDivElement>(null);
  const labelId = useId();
  const last = useRef<string | null>(null);

  // the stored value replaces the content unless it is what the editor itself sent
  useEffect(() => {
    const element = area.current;
    if (!element || value === last.current) return;
    element.innerHTML = sanitizeHtml(value);
    last.current = value;
  }, [value]);

  const commit = () => {
    const element = area.current;
    if (!element) return;
    const html = sanitizeHtml(element.innerHTML);
    const empty = !element.textContent?.trim() && !element.querySelector("li,hr");
    const next = empty ? "" : html;
    if (next !== (last.current ?? "")) {
      last.current = next;
      onChange(next);
    }
  };

  const [link, setLink] = useState<EditedLink | null>(null);
  /** What to do in the text once the dialog has let go of the focus. */
  const after = useRef<(() => void) | null>(null);
  useEffect(() => {
    if (link) return;
    after.current?.();
    after.current = null;
  }, [link]);

  const askLink = () => {
    const element = area.current;
    const selection = window.getSelection();
    if (!element || !selection) return;
    let range = selection.rangeCount ? selection.getRangeAt(0).cloneRange() : null;
    if (!range || !element.contains(range.commonAncestorContainer)) {
      range = document.createRange(); // never been in the text: at its end
      range.selectNodeContents(element);
      range.collapse(false);
    }
    const start = range.startContainer;
    const anchor = (start instanceof Element ? start : start.parentElement)?.closest("a");
    const existing = anchor && element.contains(anchor) ? anchor : null;
    if (existing) range.selectNodeContents(existing);
    setLink({ range, href: existing?.getAttribute("href") ?? "", text: range.toString(), existing: Boolean(existing) });
  };

  const setLinkTo = (change: { href: string; text: string } | "remove" | null) => {
    const asked = link;
    setLink(null);
    after.current = () => {
      const element = area.current;
      const selection = window.getSelection();
      if (!asked || !element) return;
      element.focus();
      if (!selection || !element.contains(asked.range.commonAncestorContainer)) return; // the text was replaced meanwhile
      selection.removeAllRanges();
      selection.addRange(asked.range);
      // commands of the browser, so that Ctrl+Z takes them back
      if (change === "remove") document.execCommand("unlink");
      else if (change && change.text === asked.text.trim() && change.text) document.execCommand("createLink", false, change.href);
      else if (change) {
        const made = document.createElement("a");
        made.setAttribute("href", change.href);
        made.textContent = change.text || change.href.replace(/^(mailto:|tel:)/i, "");
        document.execCommand("insertHTML", false, made.outerHTML);
      }
      if (change) commit(); // the dialog ended it: the form can be saved at once
    };
  };

  const run = (command: string) => {
    if (command === "createLink") return askLink();
    area.current?.focus();
    if (command === "heading") {
      const inHeading = document.queryCommandValue("formatBlock").toLowerCase() === "h3";
      document.execCommand("formatBlock", false, inHeading ? "p" : "h3");
    } else {
      document.execCommand(command);
    }
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (!(event.ctrlKey || event.metaKey)) return;
    const key = event.key.toLowerCase();
    if (key === "k") {
      event.preventDefault();
      run("createLink");
    } else if (key === "enter") {
      event.preventDefault();
      commit();
    }
  };

  return (
    <div className="md-rte" data-invalid={invalid || undefined} data-disabled={disabled || undefined}>
      <div className="md-rte-toolbar" role="toolbar" aria-label={t("Format {label}", { label })}>
        {COMMANDS.map(({ command, label: name, icon: Icon, ...rest }) => (
          <button
            key={command}
            type="button"
            className="md-rte-tool"
            aria-label={name}
            title={"keys" in rest ? `${name} (${rest.keys.replace("Control", "Ctrl")})` : name}
            disabled={disabled}
            onPointerDown={(event) => event.preventDefault()}
            onClick={() => run(command)}
          >
            <Icon size={18} />
          </button>
        ))}
      </div>
      <span id={labelId} className="md-visually-hidden">
        {label}
      </span>
      <div
        ref={area}
        className="md-rte-area md-richtext"
        role="textbox"
        aria-multiline="true"
        aria-labelledby={labelId}
        aria-invalid={invalid || undefined}
        aria-disabled={disabled || undefined}
        contentEditable={!disabled}
        suppressContentEditableWarning
        data-placeholder={placeholder}
        style={{ minHeight }}
        onBlur={commit}
        onKeyDown={onKeyDown}
      />
      {link ? <LinkDialog link={link} onDone={setLinkTo} /> : null}
    </div>
  );
}
