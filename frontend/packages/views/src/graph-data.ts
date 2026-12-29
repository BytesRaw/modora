// SPDX-License-Identifier: Apache-2.0
/** The points of a graph, from the groups of one question: the first grouping is the axis,
 * the second makes the series, or else each of several measures does. */

import { t } from "@modora/i18n";
import type { ChartData, ChartType } from "@modora/charts";
import type { Fields } from "@modora/core";
import { addTotals, adds, compareGroups, groupConditions, groupKey, type GroupRow, type Measure, measured, nextPeriod, type Totals } from "./analysis";
import { orDomains } from "./arch";
import { groupLabel } from "./groups";

/** Hues of the palette: more series than this are too many to tell apart. */
export const MOST_SERIES = 8;
/** Periods without records are drawn (as nothing) up to this many. */
const MOST_PERIODS = 400;

interface Bucket {
  keys: string[];
  value: unknown;
  label: string;
}

export interface GraphPoints extends ChartData {
  /** The conditions that select the records of a mark, on top of the search's domain. */
  conditions: (series: number, point: number) => unknown[];
}

/** The groups of a grouping in their order, every period between the first and last there. */
function buckets(groups: GroupRow[], spec: string, fields: Fields, fill: boolean): Bucket[] {
  const values = new Map<string, unknown>();
  for (const group of groups) values.set(groupKey(group[spec]), group[spec]);
  const period = spec.split(":")[1];
  if (fill && period) {
    const days = [...values.values()].filter((value): value is string => typeof value === "string").sort();
    const last = days[days.length - 1];
    const missing: string[] = [];
    let day = days[0];
    while (day && day < last && missing.length <= MOST_PERIODS) {
      day = nextPeriod(day, period);
      if (!values.has(groupKey(day))) missing.push(day);
    }
    if (missing.length <= MOST_PERIODS) for (const one of missing) values.set(groupKey(one), one);
  }
  return [...values]
    .sort(([, a], [, b]) => compareGroups(fields, spec, a, b))
    .map(([key, value]) => ({ keys: [key], value, label: groupLabel(fields, spec, value) }));
}

/** Keep the `most - 1` largest, in their order, and gather the rest as "Other". */
function fold(found: Bucket[], size: (key: string) => number, most: number): Bucket[] {
  if (found.length <= most) return found;
  const largest = new Set([...found].sort((a, b) => size(b.keys[0]) - size(a.keys[0])).slice(0, most - 1).map((one) => one.keys[0]));
  const rest = found.filter((one) => !largest.has(one.keys[0]));
  return [...found.filter((one) => largest.has(one.keys[0])), { keys: rest.map((one) => one.keys[0]), value: undefined, label: t("Other ({count})", { count: rest.length }) }];
}

export function graphPoints(options: {
  fields: Fields;
  groups: GroupRow[];
  groupings: string[];
  measures: Measure[];
  aggregates: string[];
  type: ChartType;
  cumulative?: boolean;
}): GraphPoints {
  const { fields, groups, groupings, aggregates, type } = options;
  const [measure] = options.measures;
  const [axis, split] = type === "pie" ? [groupings[0], undefined] : groupings;
  const cells = new Map<string, Totals>();
  const add = (id: string, row: GroupRow) => {
    let totals = cells.get(id);
    if (!totals) cells.set(id, (totals = {}));
    addTotals(totals, row, aggregates);
  };
  for (const row of groups) {
    const x = axis ? groupKey(row[axis]) : "";
    const s = split ? groupKey(row[split]) : "";
    add(`${s}|${x}`, row);
    add(`s:${s}`, row);
    add(`x:${x}`, row);
  }
  const size = (prefix: string) => (key: string) => Math.abs(measured(cells.get(`${prefix}:${key}`), measure) ?? 0);
  let points: Bucket[] = axis ? buckets(groups, axis, fields, type !== "pie") : [{ keys: [""], value: null, label: t("All") }];
  if (type === "pie") points = fold(points.filter((one) => size("x")(one.keys[0]) > 0), size("x"), MOST_SERIES);
  const series: Bucket[] = split ? fold(buckets(groups, split, fields, false), size("s"), MOST_SERIES) : [{ keys: [""], value: null, label: measure.label }];
  // several numbers of the same points stand side by side
  const beside = !split && type !== "pie" && options.measures.length > 1 ? options.measures : null;
  if (beside) series.splice(0, series.length, ...beside.map((one) => ({ keys: [""], value: null, label: one.label })));
  const cumulative = options.cumulative && adds(measure) && type !== "pie";

  const values = series.map((one, i) => {
    const shown = beside?.[i] ?? measure;
    const fills = adds(shown);
    let running = 0;
    return points.map((point) => {
      const totals: Totals = {};
      for (const s of one.keys) for (const x of point.keys) addTotals(totals, (cells.get(`${s}|${x}`) ?? {}) as Record<string, unknown>, aggregates);
      const value = measured(totals, shown);
      if (!cumulative) return value ?? (fills && type === "line" ? 0 : null);
      running += value ?? 0;
      return running;
    });
  });
  const conditionsOf = (spec: string | undefined, keys: string[]) => (spec ? orDomains(keys.map((key) => groupConditions(spec, key))) : []);
  return {
    time: Boolean(axis?.includes(":")),
    labels: points.map((one) => one.label),
    series: series.map((one, i) => ({ name: one.label, values: values[i], other: one.value === undefined })),
    otherPoint: points.findIndex((one) => one.value === undefined),
    conditions: (s, x) => {
      const inSeries = conditionsOf(split, series[s]?.keys ?? []);
      const at = points[x];
      if (!at) return inSeries;
      // a running total holds the periods before it too
      const inPoint = cumulative && axis?.includes(":") && typeof at.value === "string" ? [[axis.split(":")[0], "<", nextPeriod(at.value, axis.split(":")[1])]] : conditionsOf(axis, at.keys);
      return [...inPoint, ...inSeries];
    },
  };
}
