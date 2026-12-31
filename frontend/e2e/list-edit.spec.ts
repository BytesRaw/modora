// SPDX-License-Identifier: Apache-2.0
/** PLAN P13.6: rows edited in place, one field set on many records, batch actions and the
 * columns a user chose. */
import { expect, type Page, test } from "@playwright/test";

test.use({ locale: "en-US" });

async function login(page: Page) {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function rpc(page: Page, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await page.request.get("/web/session/info")).json();
  const response = await page.request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

test("rows are added and edited in place", async ({ page }) => {
  await login(page);
  await page.goto("/web/industries");
  const row = (name: string) => page.locator("tr.md-record", { hasText: name });
  const editing = page.locator("tr.md-editing");
  await expect(row("Agriculture")).toBeVisible();
  const mark = `Zz${Date.now().toString(36)}`;
  try {
    // New adds a row at the end; Enter saves it and starts another
    await page.getByRole("button", { name: "New", exact: true }).click();
    await expect(editing.getByRole("textbox", { name: "Name", exact: true })).toBeFocused();
    await page.keyboard.type(`${mark} one`);
    await page.keyboard.press("Enter");
    await expect(row(`${mark} one`)).toBeVisible();
    await expect(editing).toHaveCount(1);
    // an untouched row leaves nothing behind
    await page.keyboard.press("Escape");
    await expect(editing).toHaveCount(0);

    // a click edits the cell clicked, a click elsewhere saves
    await row(`${mark} one`).locator("td[data-column=full_name]").click();
    await expect(editing.getByRole("textbox", { name: "Full name" })).toBeFocused();
    await page.keyboard.type("The first");
    await page.locator(".md-breadcrumbs").click();
    await expect(editing).toHaveCount(0);
    await expect(row(`${mark} one`)).toContainText("The first");

    // a refused row stays open and says why; Escape gives it up
    await row(`${mark} one`).locator("td[data-column=name]").click();
    await editing.getByRole("textbox", { name: "Name", exact: true }).fill("Agriculture");
    await page.keyboard.press("Enter");
    await expect(page.locator(".md-toast")).toContainText("must be unique");
    await expect(editing).toHaveCount(1);
    await page.keyboard.press("Escape");
    await expect(row(`${mark} one`)).toBeVisible();

    // the record itself is one click away
    await row(`${mark} one`).getByRole("button", { name: `Open ${mark} one` }).click();
    await expect(page.locator(".md-form-title")).toHaveText(`${mark} one`);
  } finally {
    await rpc(page, "contact.industry", "unlink", [], await rpc(page, "contact.industry", "search", [[["name", "=like", `${mark}%`]]]));
  }
});

test("many records change with one write, and run an action together", async ({ page }) => {
  await login(page);
  const mark = `Bulk ${Date.now().toString(36)}`;
  const [customer] = await rpc(page, "contact.contact", "create", [[{ name: mark }]]);
  const ids = await rpc(page, "shop.order", "create", [
    [1, 2, 3].map((i) => ({ customer_id: customer, line_ids: [["create", 0, { product: `P${i}`, quantity: i, price: 2 }]] })),
  ]);
  try {
    await page.goto("/web/shop-orders");
    await page.getByRole("searchbox").fill(mark);
    await page.getByRole("listbox", { name: "Search in" }).getByText("Customer").click();
    await expect(page.locator("tr.md-record")).toHaveCount(3);
    await page.getByRole("checkbox", { name: "Select all" }).click();
    const bar = page.getByRole("toolbar", { name: "Selection" });
    await expect(bar).toContainText("3 selected");

    const writes: number[] = [];
    page.on("request", (request) => {
      if (request.url().endsWith("/rpc/shop.order/write")) writes.push((request.postDataJSON() as { ids: number[] }).ids.length);
    });
    await bar.getByRole("button", { name: "Edit" }).click();
    const dialog = page.getByRole("dialog", { name: "Edit 3 records" });
    await dialog.getByRole("combobox", { name: "Field" }).selectOption({ label: "Status" });
    await expect(dialog.getByRole("button", { name: "Change" })).toBeDisabled();
    await dialog.getByRole("combobox", { name: "Status" }).selectOption({ label: "Confirmed" });
    await dialog.getByRole("button", { name: "Change" }).click();
    await expect(page.locator(".md-toast")).toContainText("Status changed on 3 records");
    await expect(page.locator("tr.md-record", { hasText: "Confirmed" })).toHaveCount(3);
    expect(writes).toEqual([3]);

    // the model's own action, on all of them in one call
    await page.getByRole("checkbox", { name: "Select all" }).click();
    await bar.getByRole("button", { name: "Actions" }).click();
    await page.getByRole("menuitem", { name: "Mark as done" }).click();
    await expect(page.locator("tr.md-record", { hasText: "Done" })).toHaveCount(3);
    await expect(bar).toBeHidden();

    // refused: it says why, nothing changes
    await page.getByRole("checkbox", { name: "Select all" }).click();
    await bar.getByRole("button", { name: "Actions" }).click();
    await page.getByRole("menuitem", { name: "Confirm", exact: true }).click();
    await expect(page.locator(".md-toast").last()).toContainText("Only draft orders can be confirmed");
  } finally {
    await rpc(page, "shop.order", "unlink", [], ids);
    await rpc(page, "contact.contact", "unlink", [], [customer]);
  }
});

test("the columns a user chose stay chosen", async ({ page }) => {
  await login(page);
  await page.goto("/web/shop-orders");
  const header = (name: string) => page.locator(".md-list th", { hasText: name });
  await expect(header("Customer")).toBeVisible();
  await expect(header("Lines")).toHaveCount(0);
  await page.getByRole("button", { name: "Columns" }).click();
  await page.getByRole("menuitemcheckbox", { name: "Lines" }).click();
  await page.getByRole("menuitemcheckbox", { name: "Customer" }).click();
  // compared by value: PostgreSQL keeps the keys of stored JSON in an order of its own
  await expect
    .poll(async () => Object.values(await rpc(page, "sys.user_setting", "get_mine")))
    .toContainEqual({ show: ["line_count"], hide: ["customer_id"] });
  await expect(header("Lines")).toBeVisible();
  await expect(header("Customer")).toHaveCount(0);
  await page.reload();
  await expect(header("Lines")).toBeVisible();
  await expect(header("Customer")).toHaveCount(0);
  await page.getByRole("button", { name: "Columns" }).click();
  const forgotten = page.waitForResponse((response) => response.url().endsWith("/rpc/sys.user_setting/set_mine"));
  await page.getByRole("menuitem", { name: "Back to the usual columns" }).click();
  await forgotten;
  await expect(header("Customer")).toBeVisible();
});
