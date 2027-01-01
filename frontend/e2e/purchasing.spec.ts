// SPDX-License-Identifier: Apache-2.0
/**
 * Purchasing (PLAN P29): answers of suppliers side by side become orders, a supplier answers
 * behind a private link without an account, on a phone, and a partly received order shows what is
 * missing. Approvals: decided in the notifications, also on a phone.
 */
import { type Browser, expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

async function login(page: Page, who = "admin") {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(who);
  await page.getByLabel("Password").fill(who);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

const form = (page: Page) => page.locator("form.md-form").last();
const step = (page: Page, name: string) => page.locator(".md-step[data-state=current]").filter({ hasText: name });
const fits = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const one = async (page: Page, model: string, field: string, value: string): Promise<number> => (await rpc(page.request, model, "search", [[[field, "=", value]]]))[0];

/** An order to `supplier` of chairs and lamps, not sent yet. */
async function order(page: Page, supplier: string, chairs: number): Promise<number> {
  const line = async (code: string, quantity: number, price: number) => ["create", 0, { product_id: await one(page, "catalog.product", "code", code), quantity, price }];
  const [id] = await rpc(page.request, "purchasing.order", "create", [
    [{ contact_id: await one(page, "contact.contact", "name", supplier), line_ids: [await line("CHAIR-01", chairs, 100), await line("LAMP-01", 5, 20)] }],
  ]);
  return id;
}

async function phone(browser: Browser): Promise<Page> {
  return (await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true })).newPage();
}

test("three suppliers are asked, compared and ordered from", async ({ page }) => {
  await login(page, "demo");
  await page.locator(".md-app-tile", { hasText: "Purchasing" }).click();
  await page.locator(".md-sidebar").getByRole("link", { name: "Requests", exact: true }).click();
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByLabel("What for").fill("Reading corner");
  const suppliers = page.getByRole("combobox", { name: "Suppliers" });
  for (const name of ["Atlas Furniture", "Cedar & Stone", "Nordlicht Papier"]) {
    await suppliers.fill(name);
    await page.getByRole("option", { name, exact: true }).click();
    await expect(page.getByRole("button", { name: `Remove ${name}` })).toBeVisible();
  }
  await page.getByRole("button", { name: "Add a line" }).click();
  const lines = page.locator(".md-record-table tbody tr");
  await lines.first().getByRole("combobox", { name: "Product" }).fill("LAMP-01");
  await page.getByRole("option", { name: /Desk lamp/ }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await page.getByRole("button", { name: "Compare without asking" }).click();

  // what is remembered of before is there; the others are typed in as they say it on the phone
  const table = page.getByRole("region", { name: "Compare the answers" });
  await expect(table.getByRole("button", { name: /Desk lamp from Atlas Furniture/ })).toContainText("Their last price");
  await expect(page.getByRole("button", { name: "Ask the suppliers" })).toBeVisible(); // nobody was written to yet
  const id = Number(page.url().split("/").pop());
  const cedar = await one(page, "contact.contact", "name", "Cedar & Stone");
  const answered = await rpc(page.request, "purchasing.order.line", "search", [[["order_id.request_id", "=", id], ["order_id.contact_id", "=", cedar]]]);
  expect(answered).toHaveLength(1);
  await rpc(page.request, "purchasing.order.line", "write", [{ price: 12, days: 9 }], answered);
  await page.reload();
  await expect(table.getByRole("button", { name: /from Cedar & Stone/ })).toContainText("Cheapest");
  await table.getByRole("button", { name: "Cheapest", exact: true }).click();
  await expect(table.getByRole("button", { name: /from Cedar & Stone/ })).toHaveAttribute("aria-pressed", "true");
  await expect(table.getByRole("status")).toContainText("1 of 1 chosen");
  // another answer can be pressed instead
  await table.getByRole("button", { name: /from Atlas Furniture/ }).click();
  await expect(table.getByRole("button", { name: /from Cedar & Stone/ })).toHaveAttribute("aria-pressed", "false");
  await table.getByRole("button", { name: /from Cedar & Stone/ }).click();
  await expect(table.getByRole("button", { name: /from Atlas Furniture/ })).toHaveAttribute("aria-pressed", "false");

  // on a phone the answers are below each other
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(table.getByRole("button", { name: /from Cedar & Stone/ })).toBeVisible();
  expect(await fits(page)).toBe(true);
  await page.setViewportSize({ width: 1280, height: 720 });
  await table.getByRole("button", { name: "Order what is chosen" }).click();
  await expect(step(page, "Ordered")).toBeVisible();
  await expect(table.getByRole("button", { name: /from Cedar & Stone/ })).toContainText("Ordered");
});

test("a supplier answers and confirms without an account, on a phone", async ({ page, browser }) => {
  await login(page);
  const id = await order(page, "Jonas Weber", 2);
  await rpc(page.request, "purchasing.order", "action_mark_asked", [], [id]);
  const { url } = await rpc(page.request, "purchasing.order", "action_open_online", [], [id]);
  const supplier = await phone(browser);
  await supplier.goto(`/link/${url.split("/link/")[1]}`);
  await expect(supplier.getByRole("heading", { level: 1 })).toContainText("Request P");
  expect(await fits(supplier)).toBe(true);
  await supplier.getByLabel(/^Price of one/).first().fill("95.50");
  await supplier.getByRole("checkbox", { name: "We do not have it" }).nth(1).check();
  await supplier.getByRole("button", { name: "Send the answer" }).click();
  await expect(supplier.getByRole("status")).toContainText("we have your answer");
  expect(await fits(supplier)).toBe(true);

  await page.goto(`/web/purchase-orders/${id}`);
  await expect(step(page, "Answered")).toBeVisible();
  await expect(form(page)).toContainText("191.00");
  await page.getByRole("button", { name: "Order", exact: true }).click();
  await expect(step(page, "Ordered")).toBeVisible();
  await supplier.reload();
  await supplier.locator("input[type=date]").first().fill(new Date(Date.now() + 10 * 86_400_000).toISOString().slice(0, 10));
  await supplier.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(supplier.getByRole("status")).toContainText("we are expecting it");
  await page.reload();
  await expect(page.locator(".md-chatter")).toContainText("Confirmed the order");
});

test("a partly received order shows what is missing", async ({ page }) => {
  await login(page);
  const id = await order(page, "Jonas Weber", 4);
  await rpc(page.request, "purchasing.order", "action_order", [], [id]);
  await page.goto(`/web/purchase-orders/${id}`);
  await page.getByRole("button", { name: "Receive", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: /Receive/ });
  const chairs = dialog.locator("tbody tr", { hasText: "Office chair" });
  await chairs.getByRole("cell").nth(-2).click();
  await dialog.locator("tbody input").last().fill("3");
  await page.keyboard.press("Tab");
  await dialog.getByRole("button", { name: "Receive", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Receive", exact: true })).toBeVisible(); // something is missing
  const missing = await rpc(page.request, "purchasing.order.line", "search_read", [[["order_id", "=", id], ["waiting", "=", true]], ["quantity_missing"]]);
  expect(missing.map((line: { quantity_missing: number }) => line.quantity_missing)).toEqual([expect.any(Number)]);
  await page.goto("/web/expected");
  await expect(page.locator("tr.md-record").first()).toBeVisible();
  await page.goto(`/web/purchase-orders/${id}`);
  await page.getByRole("tab", { name: "Received and billed" }).click();
  await page.getByRole("button", { name: "All is here" }).click();
  await expect(page.getByRole("button", { name: "Receive", exact: true })).toBeHidden();
});

test("an approval is given in the notifications, and on a phone", async ({ page, browser }) => {
  await login(page);
  await rpc(page.request, "mail.inbox", "mark_all_read", []);
  const demo = await (await browser.newContext()).newPage();
  await login(demo, "demo");
  const id = await order(demo, "Jonas Weber", 90); // 9,100: above the 5,000 of the demo rule
  const second = await order(demo, "Jonas Weber", 80);
  await demo.goto(`/web/purchase-orders/${id}`);
  await demo.getByRole("button", { name: "Order", exact: true }).click();
  await expect(form(demo)).toContainText("Waits for");

  await page.getByRole("button", { name: /^Inbox/ }).click();
  const inbox = page.getByRole("dialog", { name: "Notifications" });
  const approve = inbox.getByRole("button", { name: /^Approve: .*Jonas Weber/ }); // the demo data has others
  await approve.click();
  await expect(approve).toHaveCount(0);
  await demo.reload();
  await expect(step(demo, "Ordered")).toBeVisible();

  // refused on a phone, with the reason
  await rpc(demo.request, "purchasing.order", "action_order", [], [second]);
  const [request] = await rpc(page.request, "approval.request", "search", [[["res_id", "=", second], ["res_model", "=", "purchasing.order"]]]);
  const mobile = await phone(browser);
  await login(mobile);
  await mobile.goto(`/web/approvals/${request}`);
  await expect(mobile.getByRole("button", { name: "Approve", exact: true })).toBeVisible();
  expect(await fits(mobile)).toBe(true);
  await mobile.getByRole("button", { name: "More actions" }).click();
  await mobile.getByRole("dialog").getByRole("button", { name: "Refuse", exact: true }).click();
  await mobile.getByLabel("Why not?").fill("Too many chairs");
  await mobile.getByRole("dialog").getByRole("button", { name: "Refuse", exact: true }).click();
  await demo.goto(`/web/purchase-orders/${second}`);
  await expect(form(demo)).toContainText("Too many chairs");
});

test("the overview and the lists, also on a phone", async ({ page }) => {
  await login(page, "demo");
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/web/purchasing");
    await expect(page.getByText("Spent this month")).toBeVisible();
    expect(await fits(page), String(width)).toBe(true);
  }
  for (const path of ["purchase-requests", "purchase-orders", "expected", "purchase-receipts", "spending", "approvals"]) {
    await page.goto(`/web/${path}`);
    await expect(page.locator(".md-main")).toBeVisible();
    expect(await fits(page), path).toBe(true);
  }
});
