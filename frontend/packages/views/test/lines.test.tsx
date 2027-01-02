// SPDX-License-Identifier: Apache-2.0
/** Lines of a record: in their form, in place, and what of them is sent (PLAN P19.3). */
import type { ArchNode, Fields } from "@modora/core";
import type { Row } from "@modora/fields";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const calls: { model: string; method: string; ids?: number[]; args: any[] }[] = [];
let answers: Record<string, unknown> = {};
vi.mock("@modora/core", async (original) => ({
  ...(await original<typeof import("@modora/core")>()),
  call: vi.fn(async (model: string, method: string, { ids, args = [] }: { ids?: number[]; args?: any[] } = {}) => {
    calls.push({ model, method, ids, args });
    return answers[method];
  }),
  useSession: () => ({ uid: 2, tz: null }),
  useUserSetting: (_name: string, fallback: unknown) => [fallback, () => undefined],
}));

const { call } = await import("@modora/core");
const { lineViews, readSpec, toWrite, unsavedValues } = await import("../src/arch");
const { askChange, missingFields } = await import("../src/record");
const { changedRow, useLineRecord } = await import("../src/line-record");
const { formOfColumns, LinesField } = await import("../src/lines");

const info = (type: string, extra: Record<string, unknown> = {}) =>
  ({ type, string: type, help: null, required: false, readonly: false, store: true, sortable: true, groupable: true, ...extra }) as Fields[string];
const node = (tag: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []): ArchNode => ({ tag, attrs, children });
const field = (name: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []) => node("field", { name, ...attrs }, children);

const PARTS: Fields = { weight: info("float") };
const LINES: Fields = {
  product: info("char", { string: "Product", required: true }),
  quantity: info("float", { on_change: true }),
  subtotal: info("float", { readonly: true }),
  note: info("text"),
  part_ids: info("one2many", { relation: "x.part", relation_field: "line_id" }),
};
const MODELS = { "x.line": LINES, "x.part": PARTS };
const FORM = node("form", {}, [field("product"), field("quantity"), field("note"), field("part_ids", {}, [node("list", {}, [field("weight")])])]);
const PARENT = { field: "order_id", id: 3, values: { name: "New" } };

beforeEach(() => {
  calls.length = 0;
  answers = {};
});
afterEach(cleanup);

const open = (row: Row) =>
  renderHook(() =>
    useLineRecord({ model: "x.line", row, arch: FORM, fields: LINES, models: MODELS, context: {}, shown: { product: {}, quantity: {}, subtotal: {} }, parent: PARENT, parentValues: { name: "New" } }),
  );

describe("what is sent of lines", () => {
  it("writes only the fields of a line that were changed", () => {
    const row: Row = { id: 4, product: "Pen", quantity: 1, note: "n" };
    expect(toWrite([changedRow(row, { quantity: 2 }), { id: 5, product: "Ink" }], "one2many", LINES, MODELS)).toEqual([["update", 4, { quantity: 2 }]]);
    // a row that does not say what changed is written whole, as before
    expect(toWrite([{ ...row, __state: "changed" }], "one2many", LINES, MODELS)).toEqual([["update", 4, { product: "Pen", quantity: 1, note: "n" }]]);
  });

  it("leaves untouched lines of a saved record to the server", () => {
    const order: Fields = { name: info("char"), line_ids: info("one2many", { relation: "x.line" }), total: info("float", { readonly: true }) };
    const values = { name: "A", total: 5, line_ids: [{ id: 4, product: "Pen" }] as Row[] };
    const names = Object.keys(order);
    expect(unsavedValues(3, values, names, order, MODELS)).toEqual({ name: "A" });
    // a change taken back is told
    expect(unsavedValues(3, values, names, order, MODELS, "line_ids")).toEqual({ name: "A", line_ids: [["set", 0, [4]]] });
    values.line_ids = [changedRow(values.line_ids[0], { product: "Ink" })];
    expect(unsavedValues(3, values, names, order, MODELS)).toEqual({ name: "A", line_ids: [["update", 4, { product: "Ink" }]] });
  });
});

describe("many lines", () => {
  it("sends the touched ones, whether the others were read or not", () => {
    const rows = [{ id: 4, product: "Pen" }, changedRow({ id: 5, product: "Ink" }, { product: "Red ink" }), 6, 7];
    expect(toWrite(rows, "one2many", LINES, MODELS, true)).toEqual([["update", 5, { product: "Red ink" }]]);
    // linked records: a saved record has them, a new one gets them
    expect(toWrite(rows, "many2many", LINES, MODELS, true)).toEqual([["update", 5, { product: "Red ink" }]]);
    expect(toWrite(rows, "many2many", LINES, MODELS)).toEqual([["link", 4, null], ["update", 5, { product: "Red ink" }], ["link", 6, null], ["link", 7, null]]);
    expect(toWrite([{ id: 4 }, 6], "many2many", LINES, MODELS, true)).toEqual([["set", 0, [4, 6]]]);
  });

  it("asks for the totals of the form's own lines, and for the first of them", () => {
    const list = node("list", { limit: 40 }, [field("sequence", { widget: "handle" }), field("subtotal", { sum: "Total" }), field("product", { sum: "no number" }), field("part_ids", {}, [node("list", {}, [field("weight", { avg: "Mean" })])])]);
    const order: Fields = { line_ids: info("one2many", { relation: "x.line" }) };
    const models = { ...MODELS, "x.line": { ...LINES, sequence: info("integer") } };
    const spec = readSpec(node("form", {}, [field("line_ids", {}, [list])]), order, models).line_ids;
    expect(spec).toMatchObject({ limit: 40, rest: true, totals: ["sequence:max", "subtotal:sum"] });
    expect(spec.fields?.part_ids).not.toHaveProperty("totals");
  });
});

describe("the views of lines", () => {
  const list = node("list", {}, [field("product"), field("part_ids")]);
  const board = node("kanban", {}, [node("div", {}, [field("quantity")]), field("part_ids", {}, [node("list", {}, [field("weight")])])]);
  const order: Fields = { line_ids: info("one2many", { relation: "x.line" }) };

  it("shows those of `mode`, in its order", () => {
    const tags = (mode?: string, views = [list, board, FORM]) => lineViews(field("line_ids", mode ? { mode } : {}, views)).map((view) => view.tag);
    expect(tags()).toEqual(["list"]);
    expect(tags("kanban,list")).toEqual(["kanban", "list"]);
    expect(tags("kanban", [list])).toEqual(["list"]);
    expect(tags(undefined, [board])).toEqual(["kanban"]);
    expect(tags(undefined, [])).toEqual([]);
  });

  it("reads what each of them shows, together", () => {
    const form = node("form", {}, [field("line_ids", { mode: "list,kanban" }, [list, board, FORM])]);
    expect(readSpec(form, order, MODELS).line_ids.fields).toMatchObject({ product: {}, quantity: {}, part_ids: { fields: { display_name: {}, weight: {} } } });
  });

  it("stops at a view that holds itself", () => {
    const people: Fields = { name: info("char"), child_ids: info("one2many", { relation: "x.person" }) };
    const cards = node("kanban", {}, [field("name")]);
    cards.children.push(field("child_ids", { mode: "kanban" }, [cards]));
    const spec = readSpec(node("form", {}, [field("child_ids", { mode: "kanban" }, [cards])]), people, { "x.person": people });
    expect(spec).toEqual({ child_ids: { fields: { name: {}, child_ids: { fields: { display_name: {} } } }, limit: 80, rest: true } });
  });
});

describe("a line in its form", () => {
  it("reads what the list does not show, and keeps the changes made in the list", async () => {
    answers = {
      read_spec: [{ id: 4, product: "Pen", quantity: 1, subtotal: 10, note: "Blue", part_ids: [{ id: 9, weight: 2 }] }],
      onchange: { value: { subtotal: 70 } },
    };
    const { result } = open(changedRow({ id: 4, product: "Pen", quantity: 1, subtotal: 10 }, { quantity: 7 }));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.values).toMatchObject({ product: "Pen", quantity: 7, subtotal: 70, note: "Blue" });
    expect(calls.find((c) => c.method === "onchange")?.args).toEqual([{ quantity: 7 }, [], ["subtotal"], PARENT]);
    expect(result.current.scope.parent).toEqual({ name: "New" });

    act(() => result.current.update("part_ids", [changedRow({ id: 9, weight: 2 }, { weight: 3 })]));
    const row = await result.current.finish();
    expect(toWrite([row], "one2many", LINES, MODELS)).toEqual([["update", 4, { quantity: 7, part_ids: [["update", 9, { weight: 3 }]] }]]);
    expect(row.note).toBe("Blue");
  });

  it("gives back the same line when it was only looked at", async () => {
    answers = { read_spec: [{ id: 4, product: "Pen", quantity: 1, subtotal: 10, note: false, part_ids: [] }] };
    const line: Row = { id: 4, product: "Pen", quantity: 1, subtotal: 10 };
    const { result } = open(line);
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(await result.current.finish()).toBe(line);
  });

  it("finishes a new line with what its last edit computes", async () => {
    answers = { onchange: { value: { quantity: 1, subtotal: 0 } } };
    const { result } = open({ id: 0, __key: "new_1", __state: "new", __changes: [] });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(calls[0]).toMatchObject({ method: "onchange", ids: [], args: [{}, [], expect.any(Array), PARENT] });
    act(() => result.current.update("product", "Desk"));
    answers = { onchange: { value: { subtotal: 90 } } };
    act(() => result.current.update("quantity", 3));
    const row = await act(() => result.current.finish());
    expect(row).toMatchObject({ __key: "new_1", __state: "new", product: "Desk", quantity: 3, subtotal: 90 });
    expect(toWrite([row], "one2many", LINES, MODELS)).toEqual([["create", 0, { product: "Desk", quantity: 3, note: false, part_ids: [["set", 0, []]] }]]);
  });

  it("asks for what is required, where it shows", () => {
    const scope = { values: { quantity: 0 }, parent: { state: "draft" } };
    const required = { op: "==", args: [{ var: "parent.state" }, { lit: "draft" }] };
    const form = node("form", {}, [node("sheet", {}, [field("product"), field("quantity", { required }), field("note", { required })]), node("group", { invisible: true }, [field("product")])]);
    expect(missingFields(form, LINES, { product: "", quantity: 0, note: null }, scope)).toEqual(["product", "note"]);
    expect(missingFields(form, LINES, { product: "Pen", quantity: 0, note: null }, { ...scope, parent: { state: "done" } })).toEqual([]);
  });

  it("is made from the list when its model has none", () => {
    const list = node("list", { editable: "bottom" }, [field("sequence", { widget: "handle" }), field("product"), field("note", { column_invisible: true })]);
    const [sheet] = formOfColumns(list).children;
    expect(sheet.children[0].children.map((child) => child.attrs.name)).toEqual(["product"]);
  });
});

describe("headings and notes among the lines", () => {
  const KINDS: Fields = {
    kind: info("selection", { selection: [["product", "Product"], ["section", "Section"], ["note", "Note"]] }),
    description: info("text", { string: "Description" }),
    quantity: info("float", { string: "Quantity" }),
  };
  const texts = { by: "kind", text: "description", headings: ["section"], notes: ["note"] };
  const list = node("list", { editable: "bottom", text_rows: texts }, [field("kind", { column_invisible: true }), field("description"), field("quantity")]);
  const ROWS: Row[] = [
    { id: 1, kind: "section", description: "Hardware", quantity: 0 },
    { id: 2, kind: "product", description: "A desk", quantity: 2 },
  ];

  const show = () => {
    const seen: { rows: Row[] } = { rows: ROWS };
    function Order() {
      const [rows, setRows] = useState(ROWS);
      seen.rows = rows;
      const props = {
        name: "line_ids",
        value: rows,
        field: info("one2many", { relation: "x.kind" }),
        attrs: { name: "line_ids" },
        readonly: false,
        required: false,
        invalid: false,
        mode: "form",
        record: { model: "x.order", id: 3, values: {}, scope: { values: {} } },
        models: { "x.kind": KINDS },
        subviews: { list },
        domain: [],
        context: {},
        onChange: (next: any) => setRows((before) => (typeof next === "function" ? next(before) : next)),
      };
      return <LinesField {...(props as any)} />;
    }
    render(<Order />);
    return seen;
  };

  it("fill the table with their text", () => {
    show();
    const heading = screen.getByDisplayValue("Hardware").closest("td")!;
    expect(heading.colSpan).toBe(2);
    expect(heading.className).toBe("md-line-heading");
    expect(heading.closest("tr")!.querySelectorAll("td.md-num")).toHaveLength(0);
    expect(screen.getByDisplayValue("A desk").closest("tr")!.querySelectorAll("td.md-num")).toHaveLength(1);
  });

  it("are added with a button of their own", async () => {
    answers = { onchange: { value: {} } };
    const seen = show();
    fireEvent.click(screen.getByRole("button", { name: "Note" }));
    await waitFor(() => expect(seen.rows).toHaveLength(3));
    expect(seen.rows[2]).toMatchObject({ kind: "note", __state: "new" });
    expect(toWrite(seen.rows, "one2many", KINDS, {})).toEqual([["create", 0, expect.objectContaining({ kind: "note" })]]);
    expect(screen.getByPlaceholderText("Note").closest("td")!.className).toBe("md-line-note");
  });
});

describe("optional columns of lines", () => {
  const list = node("list", {}, [field("product"), field("quantity"), field("note", { optional: "hide" }), field("subtotal", { optional: "show" })]);
  const show = (view: ArchNode, values: Record<string, unknown> = {}) => {
    const props = {
      name: "line_ids", value: [{ id: 1, product: "Pen", quantity: 1, note: "blue", subtotal: 3 }], field: info("one2many", { relation: "x.line" }), attrs: { name: "line_ids" },
      readonly: true, required: false, invalid: false, mode: "form", record: { model: "x.order", id: 3, values, scope: { values } }, models: MODELS, subviews: { list: view }, domain: [], context: {}, onChange: () => undefined,
    };
    render(<LinesField {...(props as any)} />);
    return screen.getAllByRole("columnheader").map((header) => header.textContent);
  };

  it("start as the view says, and can be chosen", () => {
    expect(show(list).filter(Boolean)).toEqual(["Product", "float", "float"]);
    expect(screen.queryByText("blue")).toBeNull();
    expect(screen.getByRole("button", { name: "Columns" })).toBeTruthy();
  });

  it("are not offered where the view has none", () => {
    show(node("list", {}, [field("product"), field("note")]));
    expect(screen.getByText("blue")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Columns" })).toBeNull();
  });

  it.each([[true, "blue"], [false, null]])("are hidden by what the record says: %s", (noted, text) => {
    show(node("list", {}, [field("product"), field("note", { column_invisible: { op: "not", args: [{ var: "parent.noted" }] } })]), { noted });
    expect(screen.queryByText("blue")?.textContent ?? null).toBe(text);
  });
});

describe("a set of records the server changes", () => {
  const fields: Fields = { product: info("char"), tax_ids: info("many2many", { relation: "x.tax" }), part_ids: info("one2many", { relation: "x.part" }) };
  const spec = { product: {}, tax_ids: { fields: { display_name: {} } }, part_ids: { fields: { weight: {} } } };
  const of = { model: "x.line", id: null, fields, models: MODELS, spec, context: {} };
  const VAT = { id: 1, display_name: "VAT" };

  it("is shown, and sent with the next change", async () => {
    answers = { onchange: { value: { tax_ids: [1], part_ids: [7] } }, read_spec: [VAT] };
    // the lines being edited stay as they are, the taxes of the product come
    expect(await askChange(of, {}, ["product"], { product: "Pen", tax_ids: [], part_ids: [] })).toEqual({ tax_ids: [VAT] });
    answers.onchange = { value: { tax_ids: [] } };
    expect(await askChange(of, {}, ["product"], { product: "Pen", tax_ids: [VAT] })).toEqual({ tax_ids: [] });
  });

  it("stays when it is the same, or edited in place", async () => {
    answers = { onchange: { value: { tax_ids: [1] } } };
    expect(await askChange(of, {}, ["product"], { tax_ids: [VAT] })).toEqual({});
    expect(await askChange(of, {}, ["product"], { tax_ids: [{ id: 2, __state: "changed" }] })).toEqual({});
    expect(calls.map((call) => call.method)).toEqual(["onchange", "onchange"]); // nothing is read
  });
});

describe("answers that arrive while the user types", () => {
  /** An answer of the server that comes when the test says so. */
  const later = () => {
    let come: (value: unknown) => void = () => undefined;
    answers.onchange = new Promise((resolve) => (come = resolve));
    return async (value: Values) => act(async () => come({ value }));
  };
  type Values = Record<string, unknown>;

  it("leaves what is typed in a new line alone", async () => {
    const list = node("list", { editable: "bottom" }, [field("product"), field("quantity"), field("note")]);
    const order: Fields = { line_ids: info("one2many", { relation: "x.line", relation_field: "order_id" }) };
    let rows: Row[] = [];
    function Order() {
      const [value, setValue] = useState<Row[]>([]);
      rows = value;
      const props = { name: "line_ids", value, field: order.line_ids, attrs: { name: "line_ids" }, readonly: false, required: false, invalid: false, mode: "form", subviews: { list }, domain: [], context: {}, models: { "x.order": order, ...MODELS }, record: { model: "x.order", id: null, values: { line_ids: value }, scope: { values: {} } }, onChange: setValue };
      return <LinesField {...(props as any)} />;
    }
    render(<Order />);
    const answer = later();
    fireEvent.click(screen.getByRole("button", { name: "Add a line" }));
    const quantity = await screen.findByLabelText("float");
    fireEvent.input(quantity, { target: { value: "4" } });
    await answer({ quantity: 1, note: "by default" }); // the defaults, before the 4 is entered
    expect(rows[0].note).toBe("by default");
    answers.onchange = { value: {} };
    fireEvent.blur(quantity);
    await waitFor(() => expect(rows[0].quantity).toBe(4));
  });

  it("leaves what is typed in the form of a line alone", async () => {
    answers.read_spec = [{ id: 4, product: "Pen", quantity: 1, subtotal: 5, note: "n", part_ids: [] }];
    const { result } = open({ id: 4, product: "Pen", quantity: 1, subtotal: 5 });
    await waitFor(() => expect(result.current.loading).toBe(false));
    const answer = later();
    act(() => result.current.update("quantity", 2));
    act(() => result.current.typing(true, "note"));
    await answer({ note: "computed", subtotal: 10 });
    expect(result.current.values).toMatchObject({ note: "n", subtotal: 10 });
    act(() => result.current.typing(false));
  });

  /** A question of the form of a line or a record, answered when the test says so. */
  const questions = () => {
    const open: { changed: string[]; values: Values; come: (value: Values) => Promise<void> }[] = [];
    vi.mocked(call).mockImplementation(((_model: string, method: string, { args = [] }: { args?: any[] } = {}) => {
      if (method !== "onchange") return Promise.resolve(answers[method]);
      return new Promise<unknown>((resolve) => open.push({ values: args[0], changed: args[1], come: (value) => act(async () => resolve({ value })) }));
    }) as typeof call);
    return open;
  };

  it("asks about one change after the other, so an old answer undoes nothing newer", async () => {
    const before = vi.mocked(call).getMockImplementation()!;
    const asked = questions();
    try {
      const list = node("list", { editable: "bottom" }, [field("product"), field("quantity"), field("price"), field("typed")]);
      const lines: Fields = { product: info("text", { on_change: true }), quantity: info("float", { on_change: true }), price: info("float", { on_change: true }), typed: info("char") };
      const order: Fields = { line_ids: info("one2many", { relation: "x.line", relation_field: "order_id" }) };
      let rows: Row[] = [];
      function Order() {
        const [value, setValue] = useState<Row[]>([]);
        rows = value;
        const props = { name: "line_ids", value, field: order.line_ids, attrs: { name: "line_ids" }, readonly: false, required: false, invalid: false, mode: "form", subviews: { list }, domain: [], context: {}, models: { "x.order": order, "x.line": lines }, record: { model: "x.order", id: null, values: { line_ids: value }, scope: { values: {} } }, onChange: setValue };
        return <LinesField {...(props as any)} />;
      }
      render(<Order />);
      fireEvent.click(screen.getByRole("button", { name: "Add a line" }));
      const [quantity, price] = await screen.findAllByLabelText("float");
      const enter = (input: HTMLElement, value: string) => {
        fireEvent.input(input, { target: { value } });
        fireEvent.blur(input);
      };
      enter(quantity, "2");
      enter(quantity, "3");
      enter(price, "400");
      expect(asked.map((one) => one.changed)).toEqual([[]]); // the defaults are still on their way
      await asked[0].come({ quantity: 1, price: 0, typed: "no" });
      // asked with what was answered, and not for a quantity that is not there any more
      expect(asked[1]).toMatchObject({ changed: ["quantity"], values: { quantity: 3, typed: "no" } });
      expect(asked).toHaveLength(2);
      await asked[1].come({ price: 420, typed: "no" });
      expect(asked[2]).toMatchObject({ changed: ["price"], values: { quantity: 3, price: 400 } });
      await asked[2].come({ typed: "yes" });
      expect(rows[0]).toMatchObject({ quantity: 3, price: 400, typed: "yes" });
      expect(asked).toHaveLength(3);
    } finally {
      vi.mocked(call).mockImplementation(before);
    }
  });

  it("does the same in the form of a line", async () => {
    answers.read_spec = [{ id: 4, product: "Pen", quantity: 1, subtotal: 5, note: "n", part_ids: [] }];
    const before = vi.mocked(call).getMockImplementation()!;
    const { result } = open({ id: 4, product: "Pen", quantity: 1, subtotal: 5 });
    await waitFor(() => expect(result.current.loading).toBe(false));
    const asked = questions();
    try {
      act(() => result.current.update("quantity", 2));
      act(() => result.current.update("quantity", 3));
      expect(asked).toHaveLength(1);
      await asked[0].come({ subtotal: 10, note: "two" });
      expect(asked[1]).toMatchObject({ values: { quantity: 3, note: "two" } });
      await asked[1].come({ subtotal: 15 });
      expect(result.current.values).toMatchObject({ quantity: 3, subtotal: 15, note: "two" });
    } finally {
      vi.mocked(call).mockImplementation(before);
    }
  });
});
