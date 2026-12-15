// SPDX-License-Identifier: Apache-2.0
/** Formatted text with a small toolbar (`RichTextEditor`) and its read-only form
 * (`RichText`). Both show HTML only after `sanitizeHtml`: an allowlist of tags and
 * attributes, parsed in an inert document, so stored HTML can never run a script or load
 * anything when shown or edited. */

import { type KeyboardEvent, useEffect, useId, useRef } from "react";
import { cx } from "./cx";
import { BoldIcon, BulletsIcon, HeadingIcon, ItalicIcon, LinkIcon } from "./icons";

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
  return <div className={cx("md-richtext", className)} dangerouslySetInnerHTML={{ __html: sanitizeHtml(html) }} />;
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

const COMMANDS = [
  { command: "bold", label: "Bold", icon: BoldIcon, keys: "Control+B" },
  { command: "italic", label: "Italic", icon: ItalicIcon, keys: "Control+I" },
  { command: "heading", label: "Heading", icon: HeadingIcon },
  { command: "insertUnorderedList", label: "Bulleted list", icon: BulletsIcon },
  { command: "createLink", label: "Link", icon: LinkIcon, keys: "Control+K" },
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

  const run = (command: string) => {
    area.current?.focus();
    if (command === "heading") {
      const inHeading = document.queryCommandValue("formatBlock").toLowerCase() === "h3";
      document.execCommand("formatBlock", false, inHeading ? "p" : "h3");
    } else if (command === "createLink") {
      const href = window.prompt("Link address (https://…)");
      if (href && SAFE_URL.test(href.trim())) document.execCommand("createLink", false, href.trim());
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
      <div className="md-rte-toolbar" role="toolbar" aria-label={`Format ${label}`}>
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
    </div>
  );
}
