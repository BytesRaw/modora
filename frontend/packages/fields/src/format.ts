// SPDX-License-Identifier: Apache-2.0
/** Display formats of field values. */

import { locale, t } from "@modora/i18n";
import type { FieldInfo } from "@modora/core";


/** A server datetime (UTC, `YYYY-MM-DDTHH:MM:SS` or with a space) as a Date. */
export function parseDatetime(value: string): Date {
  return new Date(`${value.replace(" ", "T")}Z`);
}

/** A local `datetime-local` input value → server datetime (UTC). */
export function toServerDatetime(local: string): string {
  const date = new Date(local);
  return date.toISOString().slice(0, 19).replace("T", " ");
}

/** A server datetime → `datetime-local` input value. */
export function toLocalInput(value: string): string {
  const date = parseDatetime(value);
  const offset = date.getTimezoneOffset() * 60000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}

// One formatter per locale and precision (building one costs far more than using it).
const numberFormats = new Map<string, Intl.NumberFormat>();

/** `value` with `digits` decimals, and up to `most` where it has them. */
export function formatNumber(value: number, digits?: number, most = digits): string {
  const lang = locale();
  const key = `${lang}|${digits ?? ""}|${most ?? ""}`;
  let format = numberFormats.get(key);
  if (!format) {
    format = new Intl.NumberFormat(lang, {
      minimumFractionDigits: digits ?? 0,
      maximumFractionDigits: most ?? 20,
    });
    numberFormats.set(key, format);
  }
  return format.format(value);
}

const MOST = 6;

/**
 * The decimals a number of `field` shows: at least, at most. A field that keeps more than two
 * shows those a value has (a quantity of 1.00 or 0.125), and so does an amount without digits
 * of its own: its currency decides how many it has (1.234 dinars), on the server.
 */
export function decimalsOf(field: FieldInfo | undefined): [number, number] {
  if (field?.type === "integer") return [0, 0];
  const digits = field?.digits?.[1];
  if (digits !== undefined) return [Math.min(digits, 2), digits];
  return [2, field?.type === "monetary" ? MOST : 2];
}

export function selectionLabel(field: FieldInfo, value: unknown): string {
  if (value === null || value === undefined || value === false) return "";
  const item = field.selection?.find(([key]) => key === value);
  return item ? item[1] : String(value);
}

/** The text a value shows as, for lists and read-only fields. */
export function formatValue(field: FieldInfo, value: unknown): string {
  if (value === null || value === undefined || value === false) return "";
  switch (field.type) {
    case "integer":
      return formatNumber(Number(value), 0);
    case "float":
    case "monetary":
      return formatNumber(Number(value), ...decimalsOf(field));
    case "boolean":
      return value ? "✓" : "";
    case "date": // as the date picker shows it: "Dec 15, 2026"
      return new Date(`${value}T00:00:00`).toLocaleDateString(locale(), { dateStyle: "medium" });
    case "datetime":
      return parseDatetime(String(value)).toLocaleString(locale(), { dateStyle: "medium", timeStyle: "short" });
    case "selection":
      return selectionLabel(field, value);
    case "many2one":
      return typeof value === "object"
        ? String((value as { display_name?: string }).display_name ?? "")
        : String(value);
    case "one2many":
    case "many2many":
      return Array.isArray(value)
        ? t("{removed} records", { removed: value.filter((row) => row?.__state !== "removed").length })
        : "";
    case "json":
      return JSON.stringify(value);
    case "binary":
      return "";
    default:
      return String(value);
  }
}
