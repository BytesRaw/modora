// SPDX-License-Identifier: Apache-2.0
/** What a pivot and a graph make of the groups the server gives. */
import type { Fields } from "@modora/core";
import { describe, expect, it } from "vitest";
import { addTotals, aggregatesOf, COUNT, groupConditions, type GroupRow, measure, measured, nextPeriod } from "../src/analysis";
import { graphPoints } from "../src/graph-data";
import { buildPivot, firstLoad, isLoaded, type Load, loadConditions, loadGroupings, openHeader, shownColumns, shownRows } from "../src/pivot-data";

const info = (type: string, label: string, extra: Record<string, unknown> = {}) => ({ type, string: label, store: true, searchable: true, sortable: true, groupable: true, ...extra }) as unknown as Fields[string];
const FIELDS: Fields = {
  state: info("selection", "Status", { selection: [["draft", "Draft"], ["done", "Done"]] }),
  date: info("date", "Date"),
  partner_id: info("many2one", "Customer", { relation: "contact.contact" }),
  total: info("float", "Total"),
};
const TOTAL = measure(FIELDS, "total");
const ann = { id: 1, display_name: "Ann" };
const bob = { id: 2, display_name: "Bob" };
const row = (values: Record<string, unknown>): GroupRow => ({ __count: 1, __domain: [], ...values });

describe("measures", () => {
  it("averages from sums and counts, so totals are right", () => {
    const average = measure(FIELDS, "total", "avg");
    const specs = aggregatesOf([average]);
    expect(specs).toEqual(["__count", "total:sum", "total:count"]);
    const totals = addTotals(addTotals({}, { "total:sum": 10, "total:count": 1 }, specs), { "total:sum": 20, "total:count": 4 }, specs);
    expect(measured(totals, average)).toBe(6);
  });

  it("knows the period after one", () => {
    expect(nextPeriod("2026-12-31", "day")).toBe("2027-01-01");
    expect(nextPeriod("2026-12-28", "week")).toBe("2027-01-04");
    expect(nextPeriod("2026-12-01", "month")).toBe("2027-01-01");
    expect(nextPeriod("2026-10-01", "quarter")).toBe("2027-01-01");
    expect(nextPeriod("2026-01-01", "year")).toBe("2027-01-01");
    expect(groupConditions("date:month", '"2026-02-01"')).toEqual([["date", ">=", "2026-02-01"], ["date", "<", "2026-03-01"]]);
    expect(groupConditions("partner_id", "null")).toEqual([["partner_id", "=", false]]);
  });
});

describe("a pivot", () => {
  const rows = ["partner_id", "date:month"];
  const columns = ["state"];
  const first: GroupRow[] = [
    row({ partner_id: ann, state: "done", "total:sum": 5 }),
    row({ partner_id: ann, state: "draft", "total:sum": 1 }),
    row({ partner_id: bob, state: "draft", "total:sum": 9 }),
  ];
  const second: GroupRow[] = [
    row({ "date:month": "2026-02-01", state: "draft", "total:sum": 1 }),
    row({ "date:month": "2026-01-01", state: "done", "total:sum": 5 }),
  ];
  const build = (loads: Load[], results: (GroupRow[] | undefined)[], extra: Partial<Parameters<typeof buildPivot>[0]> = {}) =>
    buildPivot({ fields: FIELDS, rows, columns, loads, results, aggregates: aggregatesOf([TOTAL]), closed: new Set(), sort: null, measures: [TOTAL], ...extra });

  it("adds the totals up and orders both axes", () => {
    const table = build([firstLoad(rows, columns)], [first]);
    expect(shownRows(table.rows).map((one) => one.label)).toEqual(["Total", "Ann", "Bob"]);
    expect(shownColumns(table.columns).leaves.map((one) => one.label)).toEqual(["Draft", "Done", "Total"]);
    expect(measured(table.cell(table.rows, table.columns), TOTAL)).toBe(15);
    expect(measured(table.cell(table.rows.children[0], table.columns), TOTAL)).toBe(6);
    expect(table.cell(table.rows.children[1], table.columns.children[1])).toBeUndefined();
  });

  it("sorts the rows by a measure of a column", () => {
    const table = build([firstLoad(rows, columns)], [first], { sort: { measure: TOTAL.key, column: [], desc: true } });
    expect(table.rows.children.map((one) => one.label)).toEqual(["Bob", "Ann"]);
  });

  it("opens a header with one question that keeps the totals as they were", () => {
    const loads = openHeader([firstLoad(rows, columns)], "r", ["1"]);
    expect(isLoaded(loads, "r", ["1"])).toBe(true);
    expect(isLoaded(loads, "r", ["2"])).toBe(false);
    expect(loadGroupings(loads[1], rows, columns)).toEqual(["date:month", "state"]);
    expect(loadConditions(loads[1], rows, columns)).toEqual([["partner_id", "=", 1]]);
    const table = build(loads, [first, second]);
    expect(shownRows(table.rows)).toHaveLength(5);
    expect(table.rows.children[0].children.map((one) => one.value)).toEqual(["2026-01-01", "2026-02-01"]);
    expect(measured(table.cell(table.rows, table.columns), TOTAL)).toBe(15);
    expect(measured(table.cell(table.rows.children[0].children[0], table.columns), TOTAL)).toBe(5);
    // folded again: the numbers stay loaded
    expect(shownRows(build(loads, [first, second], { closed: new Set(['r:["1"]']) }).rows)).toHaveLength(3);
  });

  it("shows only the total without groupings", () => {
    const table = buildPivot({ fields: FIELDS, rows: [], columns: [], loads: [firstLoad([], [])], results: [[row({ "total:sum": 3 })]], aggregates: ["__count", "total:sum"], closed: new Set(), sort: null, measures: [TOTAL] });
    expect(shownRows(table.rows)).toHaveLength(1);
    expect(shownColumns(table.columns).leaves).toHaveLength(1);
    expect(measured(table.cell(table.rows, table.columns), TOTAL)).toBe(3);
  });
});

describe("a graph", () => {
  const groups = [
    row({ "date:month": "2026-01-01", state: "draft", "total:sum": 2 }),
    row({ "date:month": "2026-04-01", state: "draft", "total:sum": 3 }),
    row({ "date:month": "2026-04-01", state: "done", "total:sum": 4 }),
  ];
  const options = { fields: FIELDS, groups, groupings: ["date:month", "state"], measures: [TOTAL], aggregates: aggregatesOf([TOTAL]) };

  it("draws the periods without records too", () => {
    const points = graphPoints({ ...options, type: "bar" });
    expect(points.labels).toHaveLength(4);
    expect(points.series.map((one) => one.values)).toEqual([[2, null, null, 3], [null, null, null, 4]]);
    expect(points.conditions(1, 3)).toEqual(["&", ["date", ">=", "2026-04-01"], ["date", "<", "2026-05-01"], ["state", "=", "done"]]);
  });

  it("runs totals, and opens all the periods in one", () => {
    const points = graphPoints({ ...options, type: "line", cumulative: true });
    expect(points.series[0].values).toEqual([2, 2, 2, 5]);
    expect(points.conditions(0, 1)).toEqual([["date", "<", "2026-03-01"], ["state", "=", "draft"]]);
  });

  it("draws several measures side by side when nothing else makes the series", () => {
    const both = { ...options, measures: [TOTAL, COUNT], aggregates: aggregatesOf([TOTAL, COUNT]), type: "bar" as const };
    const counted = groups.map((one) => ({ ...one, __count: 1 }));
    const points = graphPoints({ ...both, groups: counted, groupings: ["date:month"] });
    expect(points.series.map((one) => [one.name, one.values])).toEqual([[TOTAL.label, [2, null, null, 7]], [COUNT.label, [1, null, null, 2]]]);
    expect(points.conditions(1, 0)).toEqual(["&", ["date", ">=", "2026-01-01"], ["date", "<", "2026-02-01"]]);
    expect(graphPoints({ ...both, groups: counted }).series.map((one) => one.name)).toEqual(graphPoints({ ...options, type: "bar" }).series.map((one) => one.name));
  });

  it("gathers what is past eight pieces", () => {
    const many = Array.from({ length: 12 }, (_, i) => row({ partner_id: { id: i + 1, display_name: `C${String(i + 1).padStart(2, "0")}` }, __count: i + 1 }));
    const points = graphPoints({ fields: FIELDS, groups: many, groupings: ["partner_id"], measures: [COUNT], aggregates: ["__count"], type: "pie" });
    expect(points.labels).toHaveLength(8);
    expect(points.labels[7]).toBe("Other (5)");
    expect(points.series[0].values[7]).toBe(1 + 2 + 3 + 4 + 5);
    expect(points.otherPoint).toBe(7);
    expect(points.conditions(0, 0)).toEqual([["partner_id", "=", 6]]);
    expect(points.conditions(0, 7).filter(Array.isArray)).toHaveLength(5);
  });
});
