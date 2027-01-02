// SPDX-License-Identifier: Apache-2.0
/**
 * Sales (PLAN P28): a quotation becomes an order in three clicks, a customer reads, chooses and
 * signs behind a private link without an account, also on a phone, and the overview.
 */
import { expect, type Page, test } from "@playwright/test";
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

/** A quotation that was sent: a desk, and two lamps to choose. */
async function sent(page: Page): Promise<number> {
  const product = async (code: string) => (await rpc(page.request, "catalog.product", "search", [[["code", "=", code]]]))[0];
  const [customer] = await rpc(page.request, "contact.contact", "search", [[["name", "=", "Jonas Weber"]]]);
  const lines = [
    ["create", 0, { kind: "section", description: "Your office" }],
    ["create", 0, { product_id: await product("DESK-01") }],
    ["create", 0, { product_id: await product("LAMP-01"), quantity: 2, optional: true }],
  ];
  const [id] = await rpc(page.request, "sales.order", "create", [[{ contact_id: customer, line_ids: lines }]]);
  await rpc(page.request, "sales.order", "action_mark_sent", [], [id]);
  return id;
}

/** The address of a new private link to it, from this server. */
async function link(page: Page, id: number): Promise<string> {
  const { url } = await rpc(page.request, "sales.order", "action_open_online", [], [id]);
  return `/link/${url.split("/link/")[1]}`;
}

test("a quotation is written, sent and confirmed", async ({ page }) => {
  await login(page, "demo");
  await page.locator(".md-app-tile", { hasText: "Sales" }).click();
  await page.locator(".md-sidebar").getByRole("link", { name: "Quotations", exact: true }).click();
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByRole("combobox", { name: "Customer" }).fill("Jonas Weber");
  await page.getByRole("option", { name: /^Jonas Weber/ }).first().click();
  await page.getByRole("button", { name: "Add a line" }).click();
  const lines = page.locator(".md-record-table tbody tr");
  await lines.first().getByRole("combobox", { name: "Product" }).fill("CHAIR-01");
  await page.getByRole("option", { name: /Office chair/ }).click();
  await expect(lines.first()).toContainText("189.00");
  await page.getByRole("button", { name: "Section", exact: true }).click();
  await page.getByPlaceholder("Section").fill("Chairs");
  await expect(form(page)).toContainText("217.35"); // with its tax
  await page.getByRole("button", { name: "Save" }).click();

  // three clicks: Send, Send, Confirm
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Send" });
  await expect(dialog).toContainText("Jonas Weber");
  await dialog.getByRole("button", { name: "Send", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(step(page, "Sent")).toBeVisible();
  await expect(page.locator(".md-chatter")).toContainText("Read it online");
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(step(page, "Order")).toBeVisible();

  await page.getByRole("tab", { name: "Delivered and invoiced" }).click();
  await page.getByRole("button", { name: "All is delivered" }).click();
  await expect(page.getByRole("button", { name: "All is delivered" })).toBeHidden();
});

test("a customer chooses, asks and signs without an account, on a phone", async ({ page, browser }) => {
  await login(page);
  const id = await sent(page);
  const address = await link(page, id);

  const stranger = await browser.newContext({ viewport: { width: 390, height: 844 } }); // no session
  const online = await stranger.newPage();
  await online.goto(address);
  await expect(online.getByRole("heading", { level: 1 })).toContainText("Quotation S");
  await expect(online.locator(".totals")).toContainText("$483.00");
  expect(await fits(online)).toBe(true);
  await expect(online.getByRole("button", { name: "Update the total" })).toBeHidden(); // done by the script
  await online.getByRole("checkbox", { name: /Desk lamp/ }).check();
  await expect(online.locator(".totals")).toContainText("$574.77");

  await online.getByLabel("Your message").fill("Is it <oak>?");
  await online.getByRole("button", { name: "Send" }).click();
  await expect(online.getByRole("status")).toContainText("We have your message");

  await online.getByLabel("Your full name").fill("Jonas Weber");
  const pad = online.locator("canvas");
  await pad.scrollIntoViewIfNeeded();
  const box = (await pad.boundingBox())!;
  await online.mouse.move(box.x + 30, box.y + 80);
  await online.mouse.down();
  await online.mouse.move(box.x + 180, box.y + 30, { steps: 6 });
  await online.mouse.up();
  await online.getByRole("button", { name: "Sign and order" }).click();
  await expect(online.getByRole("status")).toContainText("Thank you for your order.");
  await expect(online.getByRole("button", { name: "Sign and order" })).toHaveCount(0);
  expect(await fits(online)).toBe(true);
  const pdf = await stranger.request.get(`${address}/document`);
  expect((await pdf.body()).subarray(0, 4).toString()).toBe("%PDF");

  await page.goto(`/web/quotations/${id}`);
  await expect(step(page, "Order")).toBeVisible();
  await expect(page.locator(".md-chatter")).toContainText("Is it <oak>?");
  await page.getByRole("tab", { name: "Signatures" }).click();
  await expect(form(page)).toContainText("Jonas Weber");

  // withdrawn, it opens nothing any more
  await page.getByRole("button", { name: /Private links/ }).click();
  const withdraw = page.locator(".md-list").getByRole("button", { name: "Withdraw" });
  await expect(withdraw).toHaveCount(1); // this order's, not those of others
  await withdraw.click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Withdraw" }).click();
  await expect(withdraw).toHaveCount(0);
  expect((await online.goto(address))!.status()).toBe(404);
  await expect(online.locator("main")).not.toContainText("Desk");
  await stranger.close();
});

test("what was sent is changed as a new version", async ({ page }) => {
  await login(page);
  const id = await sent(page);
  await page.goto(`/web/quotations/${id}`);
  await page.getByRole("button", { name: "Change", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Change" }).click();
  await expect(step(page, "Quotation")).toBeVisible();
  await page.getByRole("tab", { name: "Versions" }).click();
  await expect(form(page)).toContainText("483.00");
  await rpc(page.request, "sales.order", "unlink", [], [id]);
});

test("the overview, also on a phone", async ({ page }) => {
  await login(page, "demo");
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/web/sales");
    await expect(page.getByText("Sold this month")).toBeVisible();
    await expect(page.getByText("Sales and targets").first()).toBeVisible();
    await expect(page.locator(".md-main")).toContainText("The first 6"); // of the products
    expect(await fits(page), String(width)).toBe(true);
  }
  for (const path of ["quotations", "orders"]) {
    await page.goto(`/web/${path}`);
    await expect(page.locator(".md-list").first()).toBeVisible();
    expect(await fits(page), path).toBe(true);
  }
});

test("the connection with the CRM is switched off and on in Settings", async ({ page }) => {
  await login(page);
  const joined = async () => "order_count" in (await rpc(page.request, "crm.deal", "fields_get", []));
  const card = page.locator(".md-card", { hasText: "CRM and Sales" });
  await page.goto("/web/connections");
  await expect(card).toContainText("A deal makes quotations");
  await card.getByRole("button", { name: "Switch off" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Switch off" }).click();
  // the page loads itself again once it is done
  await expect(card.getByRole("button", { name: "Switch on" })).toBeVisible({ timeout: 30_000 });
  expect(await joined()).toBe(false);
  await card.getByRole("button", { name: "Switch on" }).click();
  await expect(card.getByRole("button", { name: "Switch off" })).toBeVisible({ timeout: 30_000 });
  expect(await joined()).toBe(true);
});
