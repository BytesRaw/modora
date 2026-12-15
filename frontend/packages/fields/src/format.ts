// SPDX-License-Identifier: Apache-2.0
/** Display formats of field values. */

import type { FieldInfo } from "@modora/core";

const locale = () => (typeof navigator !== "undefined" ? navigator.language : "en-US");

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

export function formatNumber(value: number, digits?: number): string {
  const lang = locale();
  const key = `${lang}|${digits ?? ""}`;
  let format = numberFormats.get(key);
  if (!format) {
    format = new Intl.NumberFormat(lang, {
      minimumFractionDigits: digits ?? 0,
      maximumFractionDigits: digits ?? 20,
    });
    numberFormats.set(key, format);
  }
  return format.format(value);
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
      return formatNumber(Number(value), field.digits?.[1] ?? 2);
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
        ? `${value.filter((row) => row?.__state !== "removed").length} records`
        : "";
    case "json":
      return JSON.stringify(value);
    case "binary":
      return "";
    default:
      return String(value);
  }
}
