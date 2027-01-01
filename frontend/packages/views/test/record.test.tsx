// SPDX-License-Identifier: Apache-2.0
/** The form record keeps what the user types while loads and saves are in flight. */
import type { ArchNode, Fields } from "@modora/core";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const calls: { method: string; options: { args?: unknown[] }; resolve: (value: unknown) => void; reject: (error: Error) => void }[] = [];
vi.mock("@modora/core", async (original) => ({
  ...(await original<typeof import("@modora/core")>()),
  // every RPC waits until the test answers it
  call: vi.fn((_model: string, method: string, options: { args?: unknown[] } = {}) => new Promise((resolve, reject) => calls.push({ method, options, resolve, reject }))),
  useSession: () => ({ uid: 2, tz: null }),
}));

const { useFormRecord } = await import("../src/record");
const { recordsChanged, RpcError } = await import("@modora/core");

const info = (type: string, extra: Record<string, unknown> = {}) =>
  ({ type, string: type, help: null, required: false, readonly: false, store: true, sortable: true, groupable: true, ...extra }) as Fields[string];
const node = (tag: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []): ArchNode => ({ tag, attrs, children });
const arch = node("form", {}, [node("field", { name: "name" }), node("field", { name: "phone" })]);
const makeFields = (): Fields => ({ name: info("char"), phone: info("char"), display_name: info("char", { readonly: true }) });
const row = (extra: Record<string, unknown> = {}) => ({ id: 8, name: "Nadia", phone: false, display_name: "Nadia", ...extra });

/** Answer the oldest pending call of `method`. */
async function answer(method: string, value: unknown) {
  const index = calls.findIndex((c) => c.method === method);
  expect(index, `a pending ${method} call`).toBeGreaterThanOrEqual(0);
  const [pending] = calls.splice(index, 1);
  await act(async () => pending.resolve(value));
}

/** Fail the oldest pending call of `method`. */
async function refuse(method: string, error: Error) {
  const [pending] = calls.splice(calls.findIndex((c) => c.method === method), 1);
  await act(async () => pending.reject(error));
}

function mount(id: number | null = 8, fields: Fields = makeFields()) {
  return renderHook((props: { fields: Fields }) => useFormRecord({ model: "contact.contact", id, arch, fields: props.fields, models: { "contact.contact": props.fields }, context: {} }), {
    initialProps: { fields },
  });
}

afterEach(cleanup);
beforeEach(() => {
  calls.length = 0;
});

describe("useFormRecord", () => {
  it("does not save without a required field, and says which, until it is filled in", async () => {
    const fields: Fields = { ...makeFields(), tier: info("selection", { required: true, custom: true, string: "Tier" }), code: info("char", { required: true }) };
    const form = node("form", {}, [
      node("field", { name: "name" }),
      node("field", { name: "code" }),
      node("notebook", {}, [node("page", {}, [node("field", { name: "tier", string: "Level" })])]),
      node("field", { name: "phone", required: { op: "==", args: [{ var: "name" }, { lit: "Nadia Karim" }] } }),
    ]);
    const open = (id: number | null) => renderHook(() => useFormRecord({ model: "contact.contact", id, arch: form, fields, models: {}, context: {} }));
    const { result } = open(8);
    await answer("read_spec", [row({ tier: false, code: "A" })]);
    // nothing was changed: a button of the form works
    await act(async () => expect(await result.current.save()).toBe(8));
    act(() => result.current.update("name", "Nadia Karim"));
    await act(async () => expect(await result.current.save()).toBeNull());
    expect(result.current.missing).toEqual(["tier", "phone"]);
    expect(result.current.error).toBe("To fill in: Level, char.");
    act(() => result.current.update("phone", "1"));
    expect(result.current.missing).toEqual(["tier"]);
    act(() => result.current.update("tier", "gold"));
    expect(result.current.error).toBeNull();
    let saved: Promise<unknown> = Promise.resolve();
    act(() => {
      saved = result.current.save();
    });
    await answer("save", [row({ name: "Nadia Karim", phone: "1", tier: "gold", code: "A" })]);
    expect(await saved).toBe(8);
    cleanup();

    // the server may fill in the code of a new record, but not what people made required
    const fresh = open(null).result;
    await answer("onchange", { value: { name: false, code: false, tier: false, phone: false } });
    await act(async () => expect(await fresh.current.save()).toBeNull());
    expect(fresh.current.missing).toEqual(["tier"]);
  });

  it("shows and saves the rows and tags a default puts in a new form", async () => {
    const lines: Fields = {
      contact_id: info("many2one", { relation: "contact.contact" }),
      reply: info("char", { required: true }),
      note: info("char"),
    };
    const tags: Fields = { display_name: info("char", { readonly: true }) };
    const fields: Fields = {
      ...makeFields(),
      line_ids: info("one2many", { relation: "x.line" }),
      tag_ids: info("many2many", { relation: "x.tag" }),
    };
    const list = node("list", {}, ["contact_id", "reply", "note"].map((name) => node("field", { name })));
    const form = node("form", {}, [node("field", { name: "line_ids" }, [list]), node("field", { name: "tag_ids" })]);
    const models = { "contact.contact": fields, "x.line": lines, "x.tag": tags };
    const { result } = renderHook(() => useFormRecord({ model: "contact.contact", id: null, arch: form, fields, models, context: {} }));
    await answer("onchange", { value: { line_ids: [{ contact_id: 5 }], tag_ids: [3] } });
    await answer("read", [{ id: 5, display_name: "Alice" }]);
    await answer("read_spec", [{ id: 3, display_name: "VIP" }]);
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.values.line_ids).toMatchObject([{ __state: "new", contact_id: { id: 5, display_name: "Alice" }, note: null }]);
    expect(result.current.values.tag_ids).toEqual([{ id: 3, display_name: "VIP" }]);
    act(() => void result.current.save());
    const [save] = calls.filter((c) => c.method === "save");
    // a required column left empty takes the server's default
    expect(save.options.args?.[0]).toMatchObject({ line_ids: [["create", 0, { contact_id: 5, note: null }]], tag_ids: [["set", 0, [3]]] });
    expect(JSON.stringify(save.options.args?.[0])).not.toContain("reply");
  });

  it("does not reload when the parent passes equal field descriptions again", async () => {
    const { result, rerender } = mount();
    await answer("read_spec", [row()]);
    expect(result.current.values.name).toBe("Nadia");
    rerender({ fields: makeFields() }); // a new object with the same content
    rerender({ fields: makeFields() });
    expect(calls).toHaveLength(0);
  });

  it("keeps edits made while a reload is in flight", async () => {
    const { result } = mount();
    await answer("read_spec", [row()]);
    let reload!: Promise<void>;
    act(() => {
      reload = result.current.reload();
    });
    act(() => result.current.update("phone", "+33 6 00 00 00 01"));
    await answer("read_spec", [row({ name: "Nadia R." })]);
    await act(() => reload);
    expect(result.current.values.phone).toBe("+33 6 00 00 00 01");
    expect(result.current.values.name).toBe("Nadia R.");
    expect(result.current.dirty).toBe(true);
  });

  it("applies only the latest of overlapping loads", async () => {
    const { result } = mount();
    await answer("read_spec", [row()]);
    act(() => {
      result.current.reload();
      result.current.reload();
    });
    const [older, newer] = calls.splice(0, 2);
    await act(async () => newer.resolve([row({ name: "newer" })]));
    await act(async () => older.resolve([row({ name: "older" })]));
    expect(result.current.values.name).toBe("newer");
    expect(result.current.loading).toBe(false);
  });

  it("keeps edits made while a save is in flight, and the form stays dirty", async () => {
    const { result } = mount();
    await answer("read_spec", [row()]);
    act(() => result.current.update("name", "Nadia Rahman"));
    let saving!: Promise<number | null>;
    act(() => {
      saving = result.current.save();
    });
    act(() => result.current.update("phone", "+33 6 00 00 00 01"));
    await answer("save", [row({ name: "Nadia Rahman", display_name: "Nadia Rahman" })]);
    expect(await saving).toBe(8);
    expect(result.current.values.name).toBe("Nadia Rahman");
    expect(result.current.values.phone).toBe("+33 6 00 00 00 01");
    expect(result.current.dirty).toBe(true);
  });

  it("a saved edit leaves the form clean", async () => {
    const { result } = mount();
    await answer("read_spec", [row()]);
    act(() => result.current.update("phone", "+33"));
    let saving!: Promise<number | null>;
    act(() => {
      saving = result.current.save();
    });
    await answer("save", [row({ phone: "+33" })]);
    await act(() => saving);
    await waitFor(() => expect(result.current.dirty).toBe(false));
  });

  it("a late onchange does not take the place of what was entered or is being typed since", async () => {
    const fields = { ...makeFields(), name: info("char", { on_change: true }), email: info("char"), city: info("char") };
    const form = node("form", {}, ["name", "phone", "email", "city"].map((name) => node("field", { name })));
    const models = { "contact.contact": fields };
    const { result } = renderHook(() => useFormRecord({ model: "contact.contact", id: 8, arch: form, fields, models, context: {} }));
    await answer("read_spec", [row({ email: false, city: false })]);
    act(() => result.current.update("phone", "before"));
    act(() => result.current.update("name", "Nadia Rahman"));
    act(() => result.current.update("email", "mine@example.com")); // entered while it computes
    act(() => result.current.typing(true, "city")); // and still in this one
    await answer("onchange", { value: { phone: "suggested", email: "suggested@example.com", city: "Lisbon" } });
    expect(result.current.values).toMatchObject({ phone: "suggested", email: "mine@example.com", city: false });
  });

  it("asks about one change after the other, and forgets those of a form that is discarded", async () => {
    const fields = { ...makeFields(), name: info("char", { on_change: true }), phone: info("char", { on_change: true }) };
    const { result } = mount(8, fields);
    await answer("read_spec", [row()]);
    act(() => result.current.update("name", "Nadia R"));
    act(() => result.current.update("phone", "1"));
    expect(calls.map((c) => c.options.args?.[1])).toEqual([["name"]]);
    await answer("onchange", { value: {} });
    expect(calls.map((c) => c.options.args?.[1])).toEqual([["phone"]]);
    act(() => result.current.update("name", "Nadia K"));
    act(() => result.current.discard());
    await answer("onchange", { value: { name: "Computed" } });
    expect(calls).toHaveLength(0);
    expect(result.current.values.name).toBe("Nadia");
    expect(result.current.dirty).toBe(false);
  });

  it("a save waits for the onchange of an edit made just before, and sends its result", async () => {
    const fields = { ...makeFields(), name: info("char", { on_change: true }) };
    const { result } = mount(8, fields);
    await answer("read_spec", [row()]);
    act(() => result.current.update("name", "Nadia Rahman"));
    let saving!: Promise<number | null>;
    act(() => {
      saving = result.current.save(); // clicked before the onchange answered
    });
    expect(calls.map((c) => c.method)).toEqual(["onchange"]);
    await answer("onchange", { value: { phone: "+33 6 00 00 00 02" } });
    await waitFor(() => expect(calls.map((c) => c.method)).toEqual(["save"]));
    expect(calls[0].options.args?.[0]).toEqual({ name: "Nadia Rahman", phone: "+33 6 00 00 00 02" });
    await answer("save", [row({ name: "Nadia Rahman", phone: "+33 6 00 00 00 02" })]);
    expect(await saving).toBe(8);
    await waitFor(() => expect(result.current.dirty).toBe(false));
  });

  it("sends the version it read, and shows what others saved first", async () => {
    const { result } = mount();
    await answer("read_spec", [{ ...row(), __version: "v1" }]);
    expect(result.current.values.__version).toBeUndefined();
    act(() => result.current.update("phone", "1"));
    // others changed it: the form keeps what it knows and says so
    act(() => recordsChanged(["contact.contact"], [8]));
    expect(calls).toHaveLength(0);
    expect(result.current.stale).toBe(true);
    let saved!: Promise<number | null>;
    act(() => {
      saved = result.current.save();
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].options.args?.[2]).toBe("v1");
    const theirs = { ...row({ name: "Nadia R.", phone: "2" }), __version: "v2" };
    await refuse("save", new RpcError("Demo changed it", "ConflictError", 409, { user: "Demo", values: theirs }));
    expect(await saved).toBeNull();
    expect(result.current.conflict?.changes).toEqual([
      { name: "name", value: "Nadia R.", edited: false },
      { name: "phone", value: "2", edited: true },
    ]);

    // saving the user's fields too: only those, over the version seen now
    let resolved!: Promise<number | null>;
    await act(async () => {
      resolved = result.current.resolve("mine");
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].options.args?.[0]).toEqual({ phone: "1" });
    expect(calls[0].options.args?.[2]).toBe("v2");
    await answer("save", [{ ...row({ name: "Nadia R.", phone: "1" }), __version: "v3" }]);
    expect(await resolved).toBe(8);
    expect(result.current.conflict).toBeNull();
    expect(result.current.values).toMatchObject({ name: "Nadia R.", phone: "1" });
    expect(result.current.dirty).toBe(false);
  });

  it("saves again when the newer version changed nothing it shows", async () => {
    const { result } = mount();
    await answer("read_spec", [{ ...row(), __version: "v1" }]);
    act(() => result.current.update("phone", "1"));
    let saved!: Promise<number | null>;
    act(() => {
      saved = result.current.save();
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    await refuse("save", new RpcError("Demo changed it", "ConflictError", 409, { user: "Demo", values: { ...row(), __version: "v2" } }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].options.args?.[2]).toBe("v2");
    await answer("save", [{ ...row({ phone: "1" }), __version: "v3" }]);
    expect(await saved).toBe(8);
  });

  it("reloads for the changes of others when nothing is being edited", async () => {
    mount();
    await answer("read_spec", [row()]);
    act(() => recordsChanged(["contact.contact"], [9])); // another record
    expect(calls).toHaveLength(0);
    act(() => recordsChanged(["contact.contact"], [8]));
    expect(calls.map((c) => c.method)).toEqual(["read_spec"]);
    calls.length = 0;
  });

  it("does not take a newer value of an edited field from a reload that was on its way", async () => {
    const { result } = mount();
    await answer("read_spec", [{ ...row(), __version: "v1" }]);
    act(() => recordsChanged(["contact.contact"], [8]));
    act(() => result.current.update("phone", "1"));
    await answer("read_spec", [{ ...row({ phone: "2" }), __version: "v2" }]);
    expect(result.current.stale).toBe(true);
    expect(result.current.loading).toBe(false);
    act(() => void result.current.save());
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].options.args?.[2]).toBe("v1"); // refused by the server: the user sees "2" first
  });

  it("takes a reload that was on its way when it changes other fields only", async () => {
    const { result } = mount();
    await answer("read_spec", [{ ...row(), __version: "v1" }]);
    act(() => recordsChanged(["contact.contact"], [8]));
    act(() => result.current.update("phone", "1"));
    await answer("read_spec", [{ ...row({ name: "Nadia R." }), __version: "v2" }]);
    expect(result.current.stale).toBe(false);
    expect(result.current.values).toMatchObject({ name: "Nadia R.", phone: "1" });
  });

  it("waits with the changes of others while text is being typed", async () => {
    const { result } = mount();
    await answer("read_spec", [row()]);
    act(() => result.current.typing(true));
    act(() => recordsChanged(["contact.contact"], [8]));
    expect(calls).toHaveLength(0);
    expect(result.current.stale).toBe(true);
    act(() => result.current.typing(false)); // left as it was
    expect(calls.map((c) => c.method)).toEqual(["read_spec"]);
  });
});
