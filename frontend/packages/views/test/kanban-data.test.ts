// SPDX-License-Identifier: Apache-2.0
import type { Fields } from "@modora/core";
import { expect, it } from "vitest";
import { boardColumns } from "../src/kanban-data";

const fields = {
  state: { type: "selection", selection: [["draft", "Draft"], ["done", "Done"]] },
  partner: { type: "many2one", relation: "contact.contact" },
  total: { type: "float" },
} as unknown as Fields;

it("has a column for every value of a selection, in its order", () => {
  const columns = boardColumns([{ state: "done", __count: 2, "total:sum": 5, __domain: [["x", "=", 1], ["state", "=", "done"]] }], { domain: [["x", "=", 1]], groupBy: "state", sums: ["total"], fields });
  expect(columns.map(({ label, count, sums }) => [label, count, ...sums])).toEqual([["Draft", 0, 0], ["Done", 2, 5]]);
  expect(columns[0].domain).toEqual([["x", "=", 1], ["state", "=", "draft"]]);
});

it("adds up the groups of the progress field", () => {
  const ann = { id: 7, display_name: "Ann" };
  const group = (partner: unknown, state: string, count: number, total: number) => ({ partner, state, __count: count, "total:sum": total, __domain: [["partner", "=", 7], ["state", "=", state]] });
  const columns = boardColumns([group(ann, "done", 1, 4), group({ ...ann }, "draft", 3, 6), group(null, "done", 2, 0)], { domain: [], groupBy: "partner", progress: "state", sums: ["total"], fields });
  expect(columns).toHaveLength(2);
  expect(columns[0]).toMatchObject({ label: "Ann", count: 4, sums: [10], domain: [["partner", "=", 7]] });
  expect(columns[0].parts).toEqual([{ key: "draft", label: "Draft", count: 3 }, { key: "done", label: "Done", count: 1 }]);
  expect(columns[1].count).toBe(2);
});

it("keeps a lane without records, with no part in its bar", () => {
  const columns = boardColumns([{ partner: { id: 7, display_name: "Ann" }, state: null, __count: 0, "total:sum": null, __domain: [["partner", "=", 7], ["state", "=", false]] }], { domain: [], groupBy: "partner", progress: "state", sums: ["total", "other"], fields });
  expect(columns).toMatchObject([{ label: "Ann", count: 0, sums: [0, 0], parts: [], domain: [["partner", "=", 7]] }]);
});
