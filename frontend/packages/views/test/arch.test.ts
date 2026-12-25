// SPDX-License-Identifier: Apache-2.0
import type { ArchNode, Fields } from "@modora/core";
import { describe, expect, it } from "vitest";
import { andDomains, expressionNames, fieldNodes, orDomains, readSpec, toWrite } from "../src/arch";

const node = (tag: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []): ArchNode => ({
  tag,
  attrs,
  children,
});

const info = (type: string, extra: Record<string, unknown> = {}) =>
  ({ type, string: type, help: null, required: false, readonly: false, store: true, sortable: true, groupable: true, ...extra }) as Fields[string];

const fields: Fields = {
  name: info("char"),
  state: info("selection"),
  partner_id: info("many2one", { relation: "contact.contact" }),
  tag_ids: info("many2many", { relation: "tag" }),
  line_ids: info("one2many", { relation: "line" }),
  image: info("binary"),
  display_name: info("char", { readonly: true, store: false }),
  total: info("float", { readonly: true }),
};
const models = { order: fields, line: { product: info("char"), price: info("float") }, tag: {} };

const form = node("form", {}, [
  node("sheet", {}, [
    node("field", { name: "name", readonly: { op: "==", args: [{ var: "state" }, { lit: "done" }] } }),
    node("field", { name: "partner_id", options: { no_create: true } }),
    node("field", { name: "tag_ids", widget: "many2many_tags" }),
    node("field", { name: "image" }),
    node("field", { name: "line_ids" }, [node("list", {}, [node("field", { name: "product" }), node("field", { name: "price" })])]),
  ]),
]);

describe("arch helpers", () => {
  it("finds field nodes outside subviews", () => {
    expect(fieldNodes(form).map((n) => n.attrs.name)).toEqual(["name", "partner_id", "tag_ids", "image", "line_ids"]);
  });

  it("collects expression names, not options", () => {
    expect(expressionNames(form)).toEqual(["state"]);
  });

  it("builds a read specification", () => {
    expect(readSpec(form, fields, models)).toEqual({
      name: {},
      partner_id: { fields: { display_name: {} } },
      tag_ids: { fields: { display_name: {} } },
      image: { size: true }, // a binary field: its size, not its content
      line_ids: { fields: { product: {}, price: {} }, limit: 80, rest: true },
      state: {},
      display_name: {},
    });
  });

  it("reads a tag's colour field when the widget names one", () => {
    const tags = node("form", {}, [
      node("field", { name: "tag_ids", widget: "many2many_tags", options: { color_field: "color" } }),
    ]);
    expect(readSpec(tags, fields, models).tag_ids).toEqual({ fields: { display_name: {}, color: {} } });
  });

  it("converts values to write commands", () => {
    expect(toWrite({ id: 4, display_name: "A" }, "many2one", undefined, models)).toBe(4);
    expect(toWrite(null, "many2one", undefined, models)).toBe(false);
    expect(toWrite([{ id: 1 }, { id: 2 }], "many2many", models.tag, models)).toEqual([["set", 0, [1, 2]]]);
    const rows = [
      { id: 7, product: "Pen", price: 2 },
      { id: 8, product: "Ink", price: 3, __state: "changed" },
      { id: 9, product: "Old", __state: "removed" },
      { id: 0, __key: "new_1", product: "Pad", price: 1, __state: "new" },
    ];
    expect(toWrite(rows, "one2many", models.line, models)).toEqual([
      ["update", 8, { product: "Ink", price: 3 }],
      ["delete", 9, null],
      ["create", 0, { product: "Pad", price: 1 }],
    ]);
  });

  it("combines domains", () => {
    const a = [["state", "=", "draft"]];
    const b = [["name", "ilike", "x"], ["total", ">", 0]];
    expect(andDomains(a, [], b)).toEqual(["&", ["state", "=", "draft"], "&", ["name", "ilike", "x"], ["total", ">", 0]]);
    expect(orDomains([a, b])).toEqual(["|", ["state", "=", "draft"], "&", ["name", "ilike", "x"], ["total", ">", 0]]);
    expect(orDomains([["!", ["state", "=", "x"]] as unknown[]])).toEqual(["!", ["state", "=", "x"]]);
    expect(andDomains()).toEqual([]);
  });
});
