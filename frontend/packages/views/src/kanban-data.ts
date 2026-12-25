// SPDX-License-Identifier: Apache-2.0
/** The columns of a board from one grouped query: counts, totals and the parts of the
 * progress bar. */

import type { Fields } from "@modora/core";
import { groupLabel } from "./groups";

type Values = Record<string, any>;

export interface BoardColumn {
  /** Stays the same when the groups load again. */
  key: string;
  value: unknown;
  label: string;
  /** Selects the column's records. */
  domain: unknown[];
  count: number;
  /** The totals of the board's `sum` fields, in their order. */
  sums: number[];
  /** The progress bar: the column's records by a selection field, in its order. */
  parts: { key: string; label: string; count: number }[];
}

interface Options {
  domain: unknown[];
  groupBy: string;
  progress?: string;
  sums: string[];
  fields: Fields;
}

/** What tells a column from the others: its value, a Many2one by id. */
export const columnKey = (value: unknown) => JSON.stringify(value && typeof value === "object" ? ((value as { id?: number }).id ?? value) : value || null);

/** The groups of `read_group_spec` by the column's field, and by `progress` when given, as
 * columns. Every value of a selection has its column, in the selection's order, so a card can
 * be moved to one that is empty; the server does the same for a Many2one with lanes. */
export function boardColumns(groups: Values[], { domain, groupBy, progress, sums, fields }: Options): BoardColumn[] {
  const columns = new Map<string, BoardColumn>();
  const selection = fields[groupBy]?.selection;
  const column = (value: unknown, of: unknown[]): BoardColumn => {
    const key = columnKey(value);
    let found = columns.get(key);
    if (!found) {
      found = { key, value, label: groupLabel(fields, groupBy, value), domain: of, count: 0, sums: sums.map(() => 0), parts: [] };
      columns.set(key, found);
    }
    return found;
  };
  for (const [value] of selection ?? []) column(value, [...domain, [groupBy, "=", value]]);
  for (const group of groups) {
    // the last condition of a group is the one of the progress field
    const of = column(group[groupBy], progress ? group.__domain.slice(0, -1) : group.__domain);
    of.count += group.__count;
    sums.forEach((name, index) => {
      of.sums[index] += Number(group[`${name}:sum`] ?? 0);
    });
    if (progress && group.__count) of.parts.push({ key: String(group[progress] ?? ""), label: groupLabel(fields, progress, group[progress]), count: group.__count });
  }
  const order = (fields[progress ?? ""]?.selection ?? []).map(([value]) => value);
  for (const one of columns.values()) one.parts.sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
  return [...columns.values()];
}
