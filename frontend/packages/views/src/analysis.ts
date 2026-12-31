// SPDX-License-Identifier: Apache-2.0
/** What the pivot, the graph and the dashboards share: measures, groups read with one
 * `read_group_spec` per question, and totals added up from them. The groups carry what adds
 * up (sums, counts, extremes; an average is a sum and a count), so a total never needs a
 * query of its own. */

import { t } from "@modora/i18n";
import { type ArchNode, call, type FieldInfo, type Fields } from "@modora/core";
import { decimalsOf, formatNumber } from "@modora/fields";
import { fieldNodes } from "./arch";
import { groupLabel } from "./groups";

export type Aggregate = "count" | "sum" | "avg" | "min" | "max";

export interface Measure {
  /** `__count`, or `<field>:<aggregate>`. */
  key: string;
  field: string | null;
  aggregate: Aggregate;
  label: string;
}

/** Aggregates of a set of records that can be added to those of another set. */
export type Totals = Record<string, number | null>;

export interface GroupRow {
  __count: number;
  __domain: unknown[];
  [spec: string]: unknown;
}

export const COUNT: Measure = { key: "__count", field: null, aggregate: "count", label: t("Count") };
/** Groups one question may return: past it the numbers would be cut short, so none show. */
export const MOST_GROUPS = 20_000;

const NUMBERS = new Set(["integer", "float", "monetary"]);
const WORDS: Record<string, string> = { avg: "average", min: "lowest", max: "highest" };

export function measure(fields: Fields, field: string, aggregate: Aggregate = "sum", label?: string): Measure {
  const name = label ?? fields[field]?.string ?? field;
  return { key: `${field}:${aggregate}`, field, aggregate, label: WORDS[aggregate] && !label ? `${name} (${WORDS[aggregate]})` : name };
}

/** The groupings of a view, as `read_group` takes them, for the `role`s asked for. */
export function groupingsOf(arch: ArchNode, fields: Fields, role: string, fallback = false): string[] {
  return fieldNodes(arch)
    .filter((node) => fields[node.attrs.name] && (node.attrs.role === role || (fallback && node.attrs.role === undefined)))
    .map((node) => {
      const name = node.attrs.name as string;
      const type = fields[name].type;
      return type === "date" || type === "datetime" ? `${name}:${node.attrs.interval ?? "month"}` : name;
    });
}

/** The measures a view starts with (the count when it names none). */
export function measuresOf(arch: ArchNode, fields: Fields): Measure[] {
  const found = fieldNodes(arch)
    .filter((node) => fields[node.attrs.name] && node.attrs.role === "measure")
    .map((node) => measure(fields, node.attrs.name, node.attrs.aggregate ?? "sum", node.attrs.string));
  return found.length ? found : [COUNT];
}

/** Every measure the user may choose: those of the view first, the count, then the sums of
 * the other stored numbers. */
export function availableMeasures(arch: ArchNode, fields: Fields): Measure[] {
  const own = measuresOf(arch, fields).filter((one) => one.key !== COUNT.key);
  const taken = new Set(own.map((one) => one.field));
  const others = Object.entries(fields)
    .filter(([name, field]) => name !== "id" && NUMBERS.has(field.type) && field.sortable && !taken.has(name))
    .map(([name]) => measure(fields, name))
    .sort((a, b) => a.label.localeCompare(b.label));
  return [...own, COUNT, ...others];
}

/** What to ask the server for these measures. */
export function aggregatesOf(measures: Measure[]): string[] {
  const specs = new Set(["__count"]);
  for (const { field, aggregate } of measures) {
    if (!field) continue;
    if (aggregate === "avg") specs.add(`${field}:sum`).add(`${field}:count`);
    else specs.add(`${field}:${aggregate}`);
  }
  return [...specs];
}

/** Add the aggregates of `row` to `into`. */
export function addTotals(into: Totals, row: Record<string, unknown>, aggregates: string[]): Totals {
  for (const spec of aggregates) {
    const value = row[spec];
    if (value === null || value === undefined) continue;
    const number = Number(value);
    const before = into[spec];
    if (before === null || before === undefined) into[spec] = number;
    else if (spec.endsWith(":min")) into[spec] = Math.min(before, number);
    else if (spec.endsWith(":max")) into[spec] = Math.max(before, number);
    else into[spec] = before + number;
  }
  return into;
}

/** The value of a measure in a set of records; `null` when there is none. */
export function measured(totals: Totals | undefined, { key, field, aggregate }: Measure): number | null {
  if (!totals) return null;
  if (aggregate === "avg") {
    const count = totals[`${field}:count`];
    return count ? (totals[`${field}:sum`] ?? 0) / count : null;
  }
  return totals[key] ?? null;
}

/** Whether values of this measure can be stacked, and added up along an axis. */
export function adds({ aggregate }: Measure): boolean {
  return aggregate === "sum" || aggregate === "count";
}

export function formatMeasure(value: number | null | undefined, { field, aggregate }: Measure, fields: Fields): string {
  if (value === null || value === undefined) return "";
  const info: FieldInfo | undefined = field ? fields[field] : undefined;
  if (!info || (info.type === "integer" && aggregate !== "avg")) return formatNumber(value, 0);
  return formatNumber(value, ...decimalsOf(info.type === "integer" ? undefined : info));
}

/** One question: the groups of `domain`, or an error when there are too many to show. */
export async function loadGroups(
  model: string,
  domain: unknown[],
  groupby: string[],
  aggregates: string[],
  context: Record<string, unknown>,
  /** Only the first of them in this order: the server sorts, and leaves out the rest. */
  top?: { limit: number; order: string } | null,
): Promise<GroupRow[]> {
  const { groups } = await call<{ groups: GroupRow[] }>(model, "read_group_spec", {
    args: [domain, groupby, aggregates],
    kwargs: top ? { ...top, count: false } : { limit: MOST_GROUPS },
    context,
    together: true,
  });
  if (groups.length >= MOST_GROUPS) throw new Error(t("Too many groups to show. Filter the records, or group them more coarsely."));
  return groups;
}

// ------------------------------------------------------------------ groups

/** A group's value as text that stays the same when it loads again (a record: its id). */
export function groupKey(value: unknown): string {
  return JSON.stringify(value && typeof value === "object" ? ((value as { id?: number }).id ?? value) : (value ?? null));
}

/** The first day of the period after the one starting on `start` (`YYYY-MM-DD`). */
export function nextPeriod(start: string, period: string): string {
  const [year, month, day] = start.slice(0, 10).split("-").map(Number);
  const next =
    period === "day"
      ? Date.UTC(year, month - 1, day + 1)
      : period === "week"
        ? Date.UTC(year, month - 1, day + 7)
        : Date.UTC(year, month - 1 + ({ month: 1, quarter: 3, year: 12 }[period] ?? 1), 1);
  return new Date(next).toISOString().slice(0, 10);
}

/** The conditions that select the records of a group, from its key. */
export function groupConditions(spec: string, key: string): unknown[] {
  const [name, period] = spec.split(":");
  const value = JSON.parse(key) as unknown;
  if (value === null) return [[name, "=", false]];
  if (period) return [[name, ">=", value], [name, "<", nextPeriod(String(value), period)]];
  return [[name, "=", value]];
}

/** The order of two values of a grouping: dates and numbers as they are, choices in the
 * order the field lists them, names by the alphabet, nothing last. */
export function compareGroups(fields: Fields, spec: string, a: unknown, b: unknown): number {
  const none = (value: unknown) => value === null || value === undefined || value === false;
  const field = fields[spec.split(":")[0]];
  if (field?.type !== "boolean" && (none(a) || none(b))) return Number(none(a)) - Number(none(b));
  if (field?.type === "selection") {
    const place = (value: unknown) => {
      const at = field.selection?.findIndex(([key]) => key === value) ?? -1;
      return at < 0 ? Number.MAX_SAFE_INTEGER : at;
    };
    return place(a) - place(b);
  }
  if (typeof a === "number" && typeof b === "number") return a - b;
  // stages and the like come with their place
  const [first, second] = [a, b].map((value) => (value as { place?: number }).place);
  if (first !== undefined && second !== undefined) return first - second;
  if (typeof a === "boolean" || typeof b === "boolean") return Number(b === true) - Number(a === true);
  if (spec.includes(":") || field?.type === "date" || field?.type === "datetime") return String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0;
  return groupLabel(fields, spec, a).localeCompare(groupLabel(fields, spec, b));
}
