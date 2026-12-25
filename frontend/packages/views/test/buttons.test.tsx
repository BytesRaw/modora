// SPDX-License-Identifier: Apache-2.0
/** Buttons of views wait for their call (PLAN P19.1). */
import type { ArchNode, Fields } from "@modora/core";
import { ConfirmProvider, ToastProvider } from "@modora/ui";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const calls: { method: string; ids?: number[] }[] = [];
/** Ends the call of the button that waits. */
let end: { ok: (value?: unknown) => void; fail: (message: string) => void };
let name = "Nadia";
vi.mock("@modora/core", async (original) => ({
  ...(await original<typeof import("@modora/core")>()),
  call: vi.fn(async (_model: string, method: string, { ids }: { ids?: number[] } = {}) => {
    calls.push({ method, ids });
    if (method === "read_spec" || method === "save") return [{ id: 8, name, display_name: name }];
    if (method === "onchange") return { value: { name: "A default" } };
    if (method === "read_group_spec") return { groups: [], length: 0 };
    if (method === "search_read_spec") return { length: 1, records: [{ id: 8, name, display_name: name }] };
    if (!method.startsWith("action_")) return null;
    return new Promise((resolve, reject) => {
      end = { ok: resolve, fail: (message) => reject(new Error(message)) };
    });
  }),
  useSession: () => ({ uid: 2, tz: null }),
}));

const { FormView } = await import("../src/form");
const { KanbanView } = await import("../src/kanban");

const info = (type: string) => ({ type, string: type, help: null, required: false, readonly: false, store: true, sortable: true, groupable: true }) as Fields[string];
const node = (tag: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []): ArchNode => ({ tag, attrs, children });
const FIELDS: Fields = { name: { ...info("char"), string: "Name" }, display_name: info("char") };
const MODELS = { "contact.tag": FIELDS };
const CONTEXT = {};

const show = (ui: ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ToastProvider>
        <ConfirmProvider>{ui}</ConfirmProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
const ARCH = [
  node("header", {}, [node("button", { name: "action_go", string: "Go" }), node("button", { name: "action_other", string: "Other" })]),
  node("sheet", {}, [
    node("stat_buttons", {}, [node("stat_button", { name: "action_stat", string: "Related" })]),
    node("field", { name: "name" }),
    node("button", { name: "action_body", string: "In the body" }),
  ]),
];
const form = (id: number | null = 8, attrs = {}) =>
  show(<FormView model="contact.tag" id={id} arch={node("form", attrs, ARCH)} fields={FIELDS} models={MODELS} context={CONTEXT} />);
const button = (label: string) => screen.getByRole("button", { name: label }) as HTMLButtonElement;
const count = (method: string) => calls.filter((made) => made.method === method).length;

beforeEach(() => {
  calls.length = 0;
  name = "Nadia";
});
afterEach(cleanup);
configure({ asyncUtilTimeout: 4000 }); // a loaded machine renders a form in more than the usual second

describe("a form's button", () => {
  it.each([
    ["Go", "action_go"],
    ["Related", "action_stat"],
    ["In the body", "action_body"],
  ])("runs once until its call has ended: %s", async (label, method) => {
    form();
    await waitFor(() => button(label));
    fireEvent.click(button(label));
    fireEvent.click(button(label));
    await waitFor(() => expect(count(method)).toBe(1));
    expect(button(label).getAttribute("aria-busy")).toBe("true");
    expect(button(label).disabled).toBe(true);
    expect(button("Other").disabled).toBe(true);
    expect(button("Other").getAttribute("aria-busy")).toBeNull();
    fireEvent.click(button(label));
    end.fail("Not today.");
    await waitFor(() => expect(button(label).disabled).toBe(false));
    expect(screen.getByRole("alert").textContent).toContain("Not today.");
    expect(button("Other").disabled).toBe(false);
    expect(count(method)).toBe(1);

    fireEvent.click(button(label));
    await waitFor(() => expect(count(method)).toBe(2));
    end.ok(true);
    await waitFor(() => expect(button(label).disabled).toBe(false));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("on a new record saves it, then shows that record", async () => {
    form(null);
    await waitFor(() => expect((screen.getByRole("textbox", { name: /Name/ }) as HTMLInputElement).value).toBe("A default"));
    fireEvent.click(button("Go"));
    await waitFor(() => expect(count("action_go")).toBe(1));
    expect(calls.find((made) => made.method === "action_go")?.ids).toEqual([8]);
    name = "Changed by the button";
    end.ok(true);
    await waitFor(() => expect(screen.getByRole("heading", { name: "Changed by the button" })).toBeTruthy());
    expect(count("onchange")).toBe(1); // the defaults are not read again
  });

  it("in a settings page runs on the settings being edited", async () => {
    form(null, { settings: true });
    await waitFor(() => button("In the body"));
    fireEvent.click(button("In the body"));
    fireEvent.click(button("In the body"));
    await waitFor(() => expect(count("action_body")).toBe(1));
    expect(button("Save").disabled).toBe(true);
    expect(calls.find((made) => made.method === "action_body")?.ids).toEqual([8]);
    end.fail("No address.");
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("No address."));
    expect(button("In the body").disabled).toBe(false);
    expect(button("Save").disabled).toBe(false);
  });
});

describe("a card's button", () => {
  it("runs once until its call has ended, and says what went wrong", async () => {
    show(
      <KanbanView
        model="contact.tag"
        arch={node("kanban", {}, [node("field", { name: "name" }), node("button", { name: "action_go", string: "Go" })])}
        fields={FIELDS}
        models={MODELS}
        domain={[]}
        context={CONTEXT}
        groupBy={[]}
        onOpen={() => undefined}
      />,
    );
    await waitFor(() => button("Go"));
    fireEvent.click(button("Go"));
    fireEvent.click(button("Go"));
    await waitFor(() => expect(count("action_go")).toBe(1));
    expect(button("Go").disabled).toBe(true);
    end.fail("Not today.");
    await waitFor(() => expect(button("Go").disabled).toBe(false));
    expect(screen.getByText("Not today.")).toBeTruthy();

    const reads = count("search_read_spec");
    fireEvent.click(button("Go"));
    await waitFor(() => expect(count("action_go")).toBe(2));
    end.ok(true);
    await waitFor(() => expect(count("search_read_spec")).toBe(reads + 1)); // the board shows the change
  });
});
