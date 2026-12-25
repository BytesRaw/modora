// SPDX-License-Identifier: Apache-2.0
/** PLAN P19.1: a view's button shows that it is running and takes no second click until its
 * call has ended, whether it succeeded or failed. */
import { expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

/** Holds the calls of a method until `release`; `fail` answers the next one with an error. */
async function hold(page: Page, model: string, method: string) {
  const held = { calls: 0, release: () => undefined as void, fail: false };
  await page.route(`**/rpc/${model}/${method}`, async (route) => {
    held.calls += 1;
    await new Promise<void>((done) => {
      held.release = done;
    });
    if (held.fail) await route.fulfill({ status: 422, json: { error: { type: "UserError", message: "Not today." } } });
    else await route.continue();
  });
  return held;
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
});

test("a header button and a related-record button wait for their call", async ({ page }) => {
  const [customer] = await rpc(page.request, "contact.contact", "search", [[["name", "=", "Alice Martin"]]]);
  const [order] = await rpc(page.request, "shop.order", "create", [[{ customer_id: customer, line_ids: [["create", 0, { product: "Pen", quantity: 1, price: 2 }]] }]]);
  try {
    await page.goto(`/web/shop.action_orders/${order}`);
    const confirm = page.getByRole("button", { name: "Confirm" });
    const call = await hold(page, "shop.order", "action_confirm");

    call.fail = true;
    await confirm.dblclick();
    await expect(confirm).toHaveAttribute("aria-busy", "true");
    await expect(confirm).toBeDisabled();
    await expect(page.getByRole("button", { name: "Cancel" })).toBeDisabled(); // the others wait too
    await expect.poll(() => call.calls).toBe(1);
    call.release();
    await expect(page.getByRole("alert")).toContainText("Not today.");

    // after the error it works again, and once more only once
    call.fail = false;
    await expect(confirm).toBeEnabled();
    await confirm.dblclick();
    await expect.poll(() => call.calls).toBe(2);
    await expect(confirm).toBeDisabled();
    call.release();
    await expect(page.getByRole("button", { name: "Mark done" })).toBeEnabled();
    await expect(page.getByRole("alert")).toHaveCount(0);
    expect(call.calls).toBe(2);

    const open = await hold(page, "shop.order", "action_view_customer");
    const related = page.getByRole("group", { name: "Related records" }).getByRole("button", { name: "Customer", exact: true });
    await related.dblclick();
    await expect(related).toHaveAttribute("aria-busy", "true");
    await expect(related).toBeDisabled();
    await expect.poll(() => open.calls).toBe(1);
    open.release();
    await expect(page.locator(".md-form-title")).toHaveText(/Alice Martin/);
    expect(open.calls).toBe(1);
  } finally {
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await rpc(page.request, "shop.order", "unlink", [], [order]);
  }
});

test("a button in a settings page runs, once, and shows its result", async ({ page }) => {
  await page.goto("/web/settings");
  await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "General settings" }).click();
  const [admin] = await rpc(page.request, "auth.user", "search_read", [[["login", "=", "admin"]], ["email"]]);
  await rpc(page.request, "auth.user", "write", [{ email: "admin@example.com" }], [admin.id]);
  const send = page.getByRole("button", { name: "Send a test email" });
  const call = await hold(page, "sys.settings", "action_test_email");
  try {
    await send.dblclick();
    await expect(send).toBeDisabled();
    await expect.poll(() => call.calls).toBe(1);
    call.release();
    await expect(page.getByText(/Written to a file in the data folder/)).toBeVisible();
    await expect(send).toBeEnabled();
    expect(call.calls).toBe(1);
  } finally {
    await rpc(page.request, "auth.user", "write", [{ email: admin.email }], [admin.id]);
  }
});
