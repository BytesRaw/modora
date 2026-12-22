// SPDX-License-Identifier: Apache-2.0
import type { ArchNode, Fields } from "@modora/core";
import { expect, it } from "vitest";
import { chosenColumns, toggleColumn } from "../src/columns";
import { bulkFields } from "../src/list-edit";

const column = (name: string, attrs: Record<string, unknown> = {}): ArchNode => ({ tag: "field", attrs: { name, ...attrs }, children: [] });
const names = (nodes: ArchNode[]) => nodes.map((node) => node.attrs.name);

it("shows the columns the user chose, and always the first", () => {
  const columns = [column("sequence", { widget: "handle" }), column("name"), column("date"), column("count", { optional: "hide" })];
  expect(names(chosenColumns(columns, {}))).toEqual(["sequence", "name", "date"]);
  let choice = toggleColumn(columns[3], {}, true);
  choice = toggleColumn(columns[2], choice, false);
  expect(choice).toEqual({ show: ["count"], hide: ["date"] });
  expect(names(chosenColumns(columns, choice))).toEqual(["sequence", "name", "count"]);
  // back again: nothing is kept, so a later change of the view shows
  choice = toggleColumn(columns[2], toggleColumn(columns[3], choice, false), true);
  expect(choice).toEqual({ show: [], hide: [] });
  expect(names(chosenColumns(columns, { hide: ["name", "gone"] }))).toContain("name");
});

it("offers for many records only what can be written", () => {
  const info = (type: string, more = {}) => ({ type, string: type, readonly: false, store: true, ...more });
  const fields = { name: info("char"), total: info("float", { readonly: true }), lines: info("one2many"), label: info("char", { store: false }), state: info("selection"), seq: info("integer") } as unknown as Fields;
  const columns = [column("name"), column("total"), column("lines"), column("label"), column("state", { readonly: true }), column("seq", { widget: "handle" }), column("gone")];
  expect(names(bulkFields(columns, fields))).toEqual(["name"]);
});
