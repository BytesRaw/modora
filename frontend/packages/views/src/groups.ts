// SPDX-License-Identifier: Apache-2.0
/** Groupings as `read_group` takes them, `<field>` or `<field>:<period>` for dates, and the
 * words they show as. */

import { locale, t } from "@modora/i18n";
import type { FieldInfo, Fields } from "@modora/core";
import { formatValue } from "@modora/fields";

/** The periods dates group by. */
export const PERIODS = [
  { value: "year", label: t("Year") },
  { value: "quarter", label: t("Quarter") },
  { value: "month", label: t("Month") },
  { value: "week", label: t("Week") },
  { value: "day", label: t("Day") },
];

export function isDate(field: FieldInfo | undefined): boolean {
  return field?.type === "date" || field?.type === "datetime";
}

/** The grouping a field gets when the user picks it: dates by month. */
export function defaultSpec(fields: Fields, name: string): string {
  return isDate(fields[name]) ? `${name}:month` : name;
}

/** The name of a grouping: "Country", "Order date: Month". */
export function specLabel(fields: Fields, spec: string): string {
  const [name, period] = spec.split(":");
  const label = fields[name]?.string ?? name;
  const words = PERIODS.find((one) => one.value === period)?.label;
  return words ? `${label}: ${words}` : label;
}

/** A period by its first day: "2026", "Q4 2026", "December 2026", "Week 51, 2026". */
function periodLabel(period: string, start: string): string {
  const [year, month, day] = start.slice(0, 10).split("-").map(Number);
  if (!year || !month || !day) return start;
  if (period === "year") return String(year);
  if (period === "quarter") return `Q${Math.floor((month - 1) / 3) + 1} ${year}`;
  const date = new Date(year, month - 1, day);
  if (period === "month") return date.toLocaleDateString(locale(), { month: "long", year: "numeric" });
  if (period === "week") {
    // ISO weeks: the week belongs to the year of its Thursday
    const thursday = new Date(year, month - 1, day + 3);
    const days = Math.round((Date.UTC(thursday.getFullYear(), thursday.getMonth(), thursday.getDate()) - Date.UTC(thursday.getFullYear(), 0, 1)) / 86_400_000);
    return t("Week {days}, {getFullYear}", { days: Math.floor(days / 7) + 1, getFullYear: thursday.getFullYear() });
  }
  return date.toLocaleDateString(locale(), { dateStyle: "medium" });
}

/** The heading of the group `value` of grouping `spec`. */
export function groupLabel(fields: Fields, spec: string, value: unknown): string {
  const [name, period] = spec.split(":");
  const field = fields[name];
  if (field?.type === "boolean" && typeof value === "boolean") return value ? t("Yes") : t("No");
  if (value === null || value === undefined || value === false) return t("None");
  if (field?.type === "many2one") return String((value as { display_name?: string }).display_name ?? "");
  if (period) return periodLabel(period, String(value));
  return field ? formatValue(field, value) || String(value) : String(value);
}
