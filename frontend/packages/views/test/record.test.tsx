// SPDX-License-Identifier: Apache-2.0
/** The form record keeps what the user types while loads and saves are in flight. */
import type { ArchNode, Fields } from "@modora/core";
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: { method: string; options: { args?: unknown[] }; resolve: (value: unknown) => void }[] = [];
vi.mock("@modora/core", async (original) => ({
  ...(await original<typeof import("@modora/core")>()),
  // every RPC waits until the test answers it
  call: vi.fn((_model: string, method: string, options: { args?: unknown[] } = {}) => new Promise((resolve) => calls.push({ method, options, resolve }))),
  useSession: () => ({ uid: 2, tz: null }),
}));

const { useFormRecord } = await import("../src/record");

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

function mount(id: number | null = 8, fields: Fields = makeFields()) {
  return renderHook((props: { fields: Fields }) => useFormRecord({ model: "contact.contact", id, arch, fields: props.fields, models: { "contact.contact": props.fields }, context: {} }), {
    initialProps: { fields },
  });
}

beforeEach(() => {
  calls.length = 0;
});

describe("useFormRecord", () => {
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
});
