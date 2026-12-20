// SPDX-License-Identifier: Apache-2.0
/** Forms, lists and boards offer what the user may do (`access` of `get_views`). */
import type { Access, ArchNode, Fields } from "@modora/core";
import { ConfirmProvider, ToastProvider } from "@modora/ui";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const calls: string[] = [];
let rights = { write: false, unlink: false };
const ROW = { id: 8, name: "Nadia", sequence: 1, display_name: "Nadia" };
vi.mock("@modora/core", async (original) => ({
  ...(await original<typeof import("@modora/core")>()),
  call: vi.fn(async (_model: string, method: string) => {
    calls.push(method);
    if (method === "record_access") return rights;
    if (method === "read_spec" || method === "save") return [ROW];
    if (method === "onchange") return { value: {} };
    if (method === "search_read_spec") return { length: 1, records: [ROW] };
    return null;
  }),
  useSession: () => ({ uid: 2, tz: null }),
}));

const { FormView } = await import("../src/form");
const { ListView } = await import("../src/list");

const info = (type: string) => ({ type, string: type, help: null, required: false, readonly: false, store: true, sortable: true, groupable: true }) as Fields[string];
const node = (tag: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []): ArchNode => ({ tag, attrs, children });
const FIELDS: Fields = { name: { ...info("char"), string: "Name" }, sequence: info("integer"), display_name: info("char") };
const MODELS = { "contact.tag": FIELDS };
const READ: Access = { create: false, write: false, unlink: false };
const OWN: Access = { create: true, write: "some", unlink: "some" };

const show = (ui: ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ToastProvider>
        <ConfirmProvider>{ui}</ConfirmProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
const CONTEXT = {};
const form = (access?: Access, id: number | null = 8, attrs = {}) =>
  show(
    <FormView
      model="contact.tag"
      id={id}
      arch={node("form", attrs, [node("sheet", {}, [node("group", {}, [node("field", { name: "name" })])])])}
      fields={FIELDS}
      models={MODELS}
      context={CONTEXT}
      access={access}
    />,
  );
const box = () => screen.queryByRole("textbox", { name: /Name/ }) as HTMLInputElement | null;
const button = (name: string) => screen.queryByRole("button", { name });
const loaded = () => waitFor(() => expect(screen.getByRole("heading", { name: "Nadia" })).toBeTruthy());

beforeEach(() => {
  calls.length = 0;
  rights = { write: false, unlink: false };
});
afterEach(cleanup);
configure({ asyncUtilTimeout: 4000 }); // a loaded machine renders a form in more than the usual second

describe("a form", () => {
  it("is editable with the rights, without asking about the record", async () => {
    form({ create: true, write: true, unlink: true });
    await loaded();
    expect(box()).toBeTruthy();
    expect(button("Delete")).toBeTruthy();
    expect(button("Field options")).toBeTruthy();
    expect(calls).not.toContain("record_access");
  });

  it("only shows the record without them", async () => {
    form(READ);
    await loaded();
    expect(box()).toBeNull();
    expect(button("Delete")).toBeNull();
    expect(button("Field options")).toBeNull();
    expect(button("Save")).toBeNull();
  });

  it("asks about the record when a rule decides, and again after a save", async () => {
    form(OWN);
    await loaded();
    expect(calls).toContain("record_access");
    expect(box()).toBeNull();
    expect(button("Delete")).toBeNull();
    cleanup();

    rights = { write: true, unlink: false };
    form(OWN);
    await loaded();
    expect(button("Delete")).toBeNull();
    fireEvent.change(box() as HTMLInputElement, { target: { value: "Nadia R." } });
    fireEvent.blur(box() as HTMLInputElement);
    rights = { write: false, unlink: false };
    fireEvent.click(button("Save") as HTMLElement);
    await waitFor(() => expect(box()).toBeNull());
  });

  it("follows the view's edit=False for saved records", async () => {
    form(undefined, 8, { edit: false });
    await loaded();
    expect(box()).toBeNull();
    cleanup();
    form(undefined, null, { edit: false });
    await waitFor(() => expect(box()).toBeTruthy());
  });

  it("says so when the user may not create records", async () => {
    form(READ, null);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("not allowed to create"));
    expect(button("Save")).toBeNull();
  });
});

describe("a list", () => {
  const list = (access?: Access, attrs = {}) =>
    show(
      <ListView
        model="contact.tag"
        arch={node("list", attrs, [node("field", { name: "sequence", widget: "handle" }), node("field", { name: "name" })])}
        fields={FIELDS}
        models={MODELS}
        domain={[]}
        context={CONTEXT}
        groupBy={[]}
        onOpen={() => undefined}
        access={access}
      />,
    );
  // jsdom lays nothing out: give the virtual rows a window to show in
  beforeEach(() => {
    vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(600);
    vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(600);
  });
  afterEach(() => vi.restoreAllMocks());
  const select = async () => fireEvent.click(await screen.findByRole("checkbox", { name: "Select Nadia" }));
  const draggable = () => document.querySelector("tr.md-record")?.getAttribute("draggable");

  it("deletes and reorders only with the rights", async () => {
    list();
    await select();
    expect(button("Delete")).toBeTruthy();
    expect(draggable()).toBe("true");
    cleanup();

    list(READ);
    await select();
    expect(screen.getByText("1 selected")).toBeTruthy();
    expect(button("Delete")).toBeNull();
    expect(draggable()).toBe("false");
    cleanup();

    list(undefined, { delete: false });
    await select();
    expect(button("Delete")).toBeNull();
  });
});
