// SPDX-License-Identifier: Apache-2.0
/** The answers of suppliers side by side (`widget="comparison"`): what can be pressed, and what it sends. */
import type { FieldProps } from "@modora/fields";
import { ToastProvider } from "@modora/ui";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

const calls: unknown[][] = [];
vi.mock("@modora/core", async (original) => ({
  ...(await original<typeof import("@modora/core")>()),
  call: vi.fn(async (_model: string, method: string, { args }: { args: unknown[] }) => {
    calls.push([method, ...args]);
    return true;
  }),
}));

const { ComparisonField } = await import("../src/comparison");

const cell = (line: number, values = {}) => ({ order: line, line, kind: "given", total: `$${line}.00`, price: "$1.00", days: 1, remark: "", picked: false, ordered: false, open: true, ...values });
const supplier = (id: number, name: string) => ({ id, name, number: `P${id}`, state: "answered", status: "Answered", note: "", offers: "1 of 1", total: "$9.00", days: 3 });
const TABLE = {
  suppliers: [supplier(1, "North"), supplier(2, "South")],
  rows: [
    { id: 1, label: "Paper", quantity: "5 Piece", cells: [cell(11, { cheapest: true }), cell(12, { picked: true, kind: "remembered", days: 4 })] },
    { id: 2, label: "Ink", quantity: "1 Piece", cells: [cell(21, { kind: "refused", remark: "In May" }), cell(22, { ordered: true })] },
    { id: 3, label: "Pens", quantity: "1 Piece", cells: [cell(31), cell(32, { open: false })] },
  ],
  open: true,
  picked: "2 of 3 chosen",
  ready: true,
};

const reload = vi.fn(async () => {});
const show = (value: unknown) =>
  render(
    <ToastProvider>
      <ComparisonField {...({ value, record: { id: 7, model: "purchasing.request", link: { reload } } } as unknown as FieldProps)} />
    </ToastProvider>,
  );
const answer = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}:`) }) as HTMLButtonElement;

afterEach(() => {
  cleanup();
  calls.length = 0;
  reload.mockClear();
});

it("chooses an answer, and none when it is pressed again", async () => {
  show(TABLE);
  expect(answer("Paper from North").getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(answer("Paper from North"));
  await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(answer("Paper from South").disabled).toBe(false));
  fireEvent.click(answer("Paper from South"));
  await waitFor(() => expect(reload).toHaveBeenCalledTimes(2));
  expect(calls).toEqual([["action_pick", 11, true], ["action_pick", 12, false]]);
  expect(answer("Paper from South").textContent).toContain("4 days");
  expect(answer("Paper from South").textContent).toContain("Their last price");
  expect(answer("Paper from North").textContent).toContain("1 day");
});

it("offers no choice of what is ordered, refused or waits", () => {
  show(TABLE);
  expect(answer("Ink from South").disabled).toBe(true);
  expect(answer("Ink from South").textContent).toContain("Ordered");
  expect(screen.queryByRole("button", { name: /^Ink from North/ })).toBeNull();
  expect(screen.getByText("In May")).toBeTruthy();
  expect(answer("Pens from South").disabled).toBe(true);
});

it("chooses the best and orders only what is chosen", async () => {
  const { unmount } = show(TABLE);
  fireEvent.click(screen.getByRole("button", { name: "One supplier" }));
  await waitFor(() => expect(calls).toEqual([["action_pick_best", "single"]]));
  await waitFor(() => expect((screen.getByRole("button", { name: "Order what is chosen" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Order what is chosen" }));
  await waitFor(() => expect(calls[1]).toEqual(["action_order"]));
  unmount();
  show({ ...TABLE, ready: false });
  expect((screen.getByRole("button", { name: "Order what is chosen" }) as HTMLButtonElement).disabled).toBe(true);
  cleanup();
  show({ ...TABLE, open: false }); // closed: to look at
  expect(screen.queryByRole("button", { name: "Cheapest" })).toBeNull();
  expect(answer("Paper from North").disabled).toBe(true);
});
