// SPDX-License-Identifier: Apache-2.0
/**
 * The language of the client (ARCHITECTURE §9.4). Texts are written in English where they are
 * used, and looked up in the translations of the page's language:
 *
 *     t("Save")
 *     t("Delete {name}?", { name })
 *     plural(count, "1 record", "{count} records")
 *     rich("Open {screen} to change it.", { screen: <b>{title}</b> })
 *
 * The translations are loaded before the rest of the client runs (`loadLanguage`), so constants
 * of modules may use `t()` too. Another language is another page load. Their source is
 * `i18n/<lang>.po` of the addon whose code has the text (`web` for the client itself), read out
 * of the code by `modora i18n export`: the first argument is always a plain string.
 */
import { cloneElement, createElement, Fragment, isValidElement, type ReactNode } from "react";

/** What the server sends for a language: a text, or the plural forms of one. */
export type Terms = Record<string, string | string[]>;
type Values = Record<string, unknown>;

const SOURCE = "en_US";
const KEY = "modora.lang";
const FORMS = ["zero", "one", "two", "few", "many", "other"];

let language = SOURCE;
let terms: Terms = {};
let formOf: (count: number) => number = (count) => (count === 1 ? 0 : 1);

/** A value inside a sentence. From right to left, one with Latin letters is kept apart from the
 * words around it (isolated), so that its own signs stay on its side: "#General". */
const inside = (value: unknown) => {
  const text = String(value ?? "");
  return isRtl() && /[A-Za-z\u00c0-\u024f]/.test(text) ? `\u2068${text}\u2069` : text;
};

const fill = (text: string, values?: Values) =>
  values ? text.replace(/\{(\w+)\}/g, (all, name) => (name in values ? inside(values[name]) : all)) : text;

/** `source` in the language of the page, with the named values put in. */
export function t(source: string, values?: Values): string {
  const found = terms[source];
  return fill(typeof found === "string" ? found : source, values);
}

/** The text for a number of things: `one` for a single one, else `many`, which has `{count}`; other
 * languages have as many forms as they need. */
export function plural(count: number, one: string, many: string, values?: Values): string {
  const forms = terms[one];
  const text = Array.isArray(forms) ? forms[Math.min(formOf(count), forms.length - 1)] : count === 1 ? one : many;
  return fill(text, { count: formatCount(count), ...values });
}

/** A sentence with elements in it. */
export function rich(source: string, values: Record<string, ReactNode>): ReactNode {
  const text = t(source);
  const parts = text.split(/\{(\w+)\}/).map((part, i): ReactNode => {
    if (i % 2 === 0) return part;
    if (!(part in values)) return `{${part}}`;
    const value = values[part];
    return isValidElement(value) ? cloneElement(value, { key: i }) : value;
  });
  return createElement(Fragment, null, ...parts);
}

/** The code of the page's language, like `ar_SA`. */
export const currentLanguage = () => language;

/** Whether the page runs from right to left. */
export const isRtl = () => typeof document !== "undefined" && document.documentElement.dir === "rtl";

/** A key as it means along a line: from right to left the arrow to the left goes forward, so it is
 * given as `ArrowRight`, and the other way round. */
export function lineKey(key: string): string {
  if (!isRtl()) return key;
  return key === "ArrowLeft" ? "ArrowRight" : key === "ArrowRight" ? "ArrowLeft" : key;
}

/** The locale of dates and numbers: the browser's for English (British dates for who has them),
 * else that of the language, with the calendar and the digits the server and PDFs use. */
export function locale(): string {
  if (language !== SOURCE) return `${language.replace("_", "-")}-u-ca-gregory-nu-latn`;
  return typeof navigator !== "undefined" ? navigator.language : "en-US";
}

const counts = new Map<string, Intl.NumberFormat>();
function formatCount(count: number): string {
  const tag = locale();
  let format = counts.get(tag);
  if (!format) counts.set(tag, (format = new Intl.NumberFormat(tag)));
  return format.format(count);
}

/** Use a language from now on. Texts made before keep theirs. */
export function setLanguage(code: string, found: Terms, direction: "ltr" | "rtl" = "ltr"): void {
  language = code;
  terms = found;
  if (code === SOURCE) formOf = (count) => (count === 1 ? 0 : 1);
  else {
    const rules = new Intl.PluralRules(code.replace("_", "-"));
    const known = FORMS.filter((form) => (rules.resolvedOptions().pluralCategories as string[]).includes(form));
    formOf = (count) => {
      const form = rules.select(count);
      return form === "other" ? FORMS.length : known.indexOf(form); // the last one there is
    };
  }
  if (typeof document !== "undefined") {
    document.documentElement.lang = code.replace("_", "-");
    document.documentElement.dir = direction;
  }
}

function remembered(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

/** Remember the language of the user who signed in; returns whether the page has to be loaded
 * again to show it. */
export function rememberLanguage(code: string | null | undefined): boolean {
  const wanted = code || SOURCE;
  const had = remembered();
  try {
    localStorage.setItem(KEY, wanted);
  } catch {
    return false; // it would be forgotten again: the page stays as it is
  }
  // a language without translations is shown in English, and is not tried again
  return wanted !== language && had !== wanted;
}

/** Load the language chosen last on this device, else that of the browser, before anything is
 * shown. Without a connection the copy of the last time serves. */
export async function loadLanguage(): Promise<void> {
  const wanted = remembered() ?? navigator.language.replace("-", "_");
  if (/^en(_|$)/.test(wanted)) return;
  const address = `/web/translations/${encodeURIComponent(wanted)}`;
  const ask = async (cache: RequestCache) => {
    const answer = await fetch(address, { cache });
    if (!answer.ok) throw new Error(String(answer.status));
    return (await answer.json()) as { lang: string; direction: "ltr" | "rtl"; terms: Terms };
  };
  try {
    const found = await ask("no-cache").catch(() => ask("force-cache"));
    setLanguage(found.lang, found.terms, found.direction);
  } catch {
    // English
  }
}
