// SPDX-License-Identifier: Apache-2.0
/**
 * The CRM app (PLAN P14): deals made on the board, moved, won and lost with a reason, and the
 * deals of a contact.
 */
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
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

const column = (page: Page, label: string) => page.getByRole("region", { name: label, exact: true });
const card = (page: Page, label: string, name: string) => column(page, label).locator(".md-card", { hasText: name });
const step = (page: Page, name: string) => page.locator(".md-steps, [role=group], [role=radiogroup]").getByText(name, { exact: true }).first();

async function openBoard(page: Page) {
  await page.goto("/web");
  await page.locator(".md-app-tile", { hasText: "CRM" }).click();
  await page.locator(".md-sidebar").getByRole("link", { name: "Sales", exact: true }).click();
  await expect(column(page, "New")).toBeVisible();
}

test("a deal is made on the board, moved, and won with a reason", async ({ page }) => {
  await login(page);
  const name = `Deal ${Date.now().toString(36)}`;
  await openBoard(page);
  // a column for every stage, with what its deals are worth and what is likely to come of them
  const labels = await page.locator(".md-column").evaluateAll((all) => all.map((el) => el.getAttribute("aria-label")));
  expect(labels).toEqual(["New", "Qualified", "Proposal", "Negotiation", "Won", "Lost"]);
  await expect(column(page, "Proposal").locator(".md-column-sum")).toContainText("Weighted value");

  await column(page, "New").getByRole("button", { name: "New in New" }).click();
  await column(page, "New").getByRole("textbox").first().fill(name);
  await page.keyboard.press("Enter");
  await expect(card(page, "New", name)).toBeVisible();

  // by keyboard to the next stage
  await card(page, "New", name).focus();
  await page.keyboard.press("Space");
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Space");
  await expect(card(page, "Qualified", name)).toBeVisible();

  // its form: worth something, and one stage further by the status bar
  await card(page, "Qualified", name).click();
  await page.getByRole("textbox", { name: "One-off value" }).fill("1200");
  await step(page, "Proposal").click();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.locator(".md-sheet")).toContainText("Weighted value600.00");

  await page.getByRole("button", { name: "Won", exact: true }).first().click();
  const dialog = page.getByRole("dialog", { name: "Close deals" });
  await dialog.getByRole("combobox", { name: "Reason" }).fill("Best");
  await page.getByRole("option", { name: "Best fit" }).click();
  await dialog.getByRole("button", { name: "Close the deals" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Reopen" })).toBeVisible();

  const [deal] = await rpc(page.request, "crm.deal", "search_read", [[["name", "=", name]], ["id", "kind", "probability", "close_reason_id"]]);
  expect([deal.kind, deal.probability]).toEqual(["won", 100]);
  expect(deal.close_reason_id).toBeTruthy();
  const history = await rpc(page.request, "crm.deal.stage_change", "search_count", [[["deal_id", "=", deal.id]]]);
  expect(history).toBe(4); // made, qualified, proposed, won
  await rpc(page.request, "crm.deal", "unlink", [], [deal.id]);
});

test("a salesperson loses a deal, reopens it and finds it on its contact", async ({ page }) => {
  await login(page, "demo");
  const name = `Lost ${Date.now().toString(36)}`;
  const [contact] = await rpc(page.request, "contact.contact", "search", [[["name", "=", "Jonas Weber"]]]);
  const made = await rpc(page.request, "crm.deal", "create", [{ name, contact_id: contact, amount: 90 }]);
  const id: number = Array.isArray(made) ? made[0] : made;

  await page.goto(`/web/deals/${id}`);
  await page.getByRole("button", { name: "Lost", exact: true }).first().click();
  const dialog = page.getByRole("dialog", { name: "Close deals" });
  await dialog.getByRole("textbox", { name: "Why" }).fill("They moved abroad");
  await dialog.getByRole("button", { name: "Close the deals" }).click();
  await expect(page.getByRole("button", { name: "Reopen" })).toBeVisible();
  await page.getByRole("button", { name: "Reopen" }).click();
  await expect(page.getByRole("button", { name: "Won", exact: true }).first()).toBeVisible();

  // the contact shows it
  await page.goto(`/web/contacts/${contact}`);
  await page.getByRole("button", { name: /Deals/ }).click();
  await expect(page.locator("tr", { hasText: name })).toBeVisible();

  // configuration is for managers
  await page.goto("/web/my-deals");
  await expect(page.locator(".md-sidebar")).toContainText("My deals");
  await expect(page.locator(".md-sidebar")).not.toContainText("Close reasons");
  await rpc(page.request, "crm.deal", "write", [{ active: false }], [id]);
});

test("a website's form makes a deal, and the same person goes on in it", async ({ page, browser }) => {
  await login(page);
  const [form] = await rpc(page.request, "crm.capture_form", "search_read", [[["name", "=", "Talk to us"]], ["url", "entry_count"]]);
  const email = `v${Date.now().toString(36)}@visitor.example`;
  const source = `Site ${Date.now().toString(36)}`;
  const visitor = await browser.newContext();
  const site = await visitor.newPage();
  // another website: a server of its own, as browsers keep public pages away from local addresses
  const shop = createServer((_request, response) => {
    response.setHeader("content-type", "text/html");
    response.end(`<h1>A shop</h1><script async src="${form.url}.js"></script>`);
  }).listen(0);
  const { port } = shop.address() as AddressInfo;
  const shown = site.frameLocator("iframe");
  for (const [i, message] of ["Two desks, please", "And a chair"].entries()) {
    await site.goto(`http://localhost:${port}/?utm_source=${encodeURIComponent(source)}`);
    await expect(shown.getByRole("heading", { name: "Talk to us" })).toBeVisible();
    if (i === 0) {
      await shown.getByRole("button", { name: "Send" }).click();
      await expect(shown.getByText("Please fill this in.").first()).toBeVisible();
    }
    await shown.getByLabel("Your name").fill("Vera Visitor");
    await shown.getByLabel("Email").fill(email);
    await shown.getByLabel("How can we help?").fill(message);
    await shown.getByRole("checkbox").check();
    await shown.getByRole("button", { name: "Send" }).click();
    await expect(shown.getByText("We will answer you soon")).toBeVisible();
  }
  await visitor.close();
  shop.close();
  const deals = await rpc(page.request, "crm.deal", "search_read", [[["contact_id.email", "=", email], ["source_id.name", "=", source]], ["name"]]);
  expect(deals).toHaveLength(1);
  await openBoard(page);
  await card(page, "New", "Vera Visitor").first().click();
  await expect(page.locator(".md-sheet")).toContainText("Vera Visitor");
  await expect(page.getByText("Two desks, please").first()).toBeVisible();
  await rpc(page.request, "crm.deal", "unlink", [], deals.map((deal: { id: number }) => deal.id));
});

test("a call is logged, the customer is written to and invited to a meeting", async ({ page }) => {
  await login(page, "demo");
  const stamp = Date.now().toString(36);
  const one = (made: unknown) => (Array.isArray(made) ? made[0] : made) as number;
  const contact = one(await rpc(page.request, "contact.contact", "create", [{ name: `Mia ${stamp}`, email: `mia.${stamp}@reed.example` }]));
  const id = one(await rpc(page.request, "crm.deal", "create", [{ name: `Talk ${stamp}`, contact_id: contact, amount: 500 }]));
  await page.goto(`/web/deals/${id}`);

  await page.getByRole("button", { name: "Log a contact" }).click();
  const dialog = page.getByRole("dialog", { name: "Log a contact" });
  await dialog.getByRole("textbox", { name: "What was said" }).fill("They want it in green");
  // choosing what follows suggests a text; one that comes late does not replace what is typed
  let suggest = () => {};
  const held = new Promise<void>((resolve) => {
    suggest = resolve;
  });
  await page.route("**/rpc/crm.deal.log/onchange", async (route) => {
    await held;
    await route.continue();
  });
  await dialog.getByRole("combobox", { name: "Then" }).fill("Email");
  await page.locator("[role=option]", { hasText: "Email" }).first().click();
  await dialog.getByRole("textbox", { name: "About" }).fill("Send the green one");
  suggest();
  await expect(dialog.getByLabel("On", { exact: true })).not.toHaveValue("");
  await expect(dialog.getByRole("textbox", { name: "About" })).toHaveValue("Send the green one");
  await dialog.getByRole("button", { name: "Log", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const thread = page.getByRole("region", { name: "Discussion" });
  await expect(thread).toContainText("They want it in green");
  await expect(thread.getByRole("list", { name: "Activities" })).toContainText("Send the green one");

  // the customer does not follow the deal: writing to them is a choice
  await thread.getByText("Send message").click();
  await thread.getByRole("textbox", { name: "Message" }).fill("Green it is");
  await thread.getByRole("checkbox", { name: new RegExp(`Email Mia ${stamp}`) }).check();
  await thread.getByRole("button", { name: "Send", exact: true }).click();
  await expect(thread).toContainText(`To: Mia ${stamp}`);

  await page.getByRole("button", { name: /Meetings/ }).click();
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByRole("textbox", { name: "Title" }).fill(`Visit ${stamp}`);
  await expect(page.locator(".md-sheet")).toContainText(`mia.${stamp}@reed.example`);
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect.poll(async () => (await rpc(page.request, "crm.deal", "read", [["meeting_count", "next_meeting_reply"]], [id]))[0].next_meeting_reply).toBe("needs_action");
  await page.goto(`/web/deals/${id}`);
  await expect(page.locator(".md-sheet")).toContainText("No answer yet");
  await rpc(page.request, "crm.deal", "write", [{ active: false }], [id]);
});

test("the overview is the home, and the forecast stands beside the targets", async ({ page }) => {
  await login(page);
  await page.goto("/web");
  await page.locator(".md-app-tile", { hasText: "CRM" }).click();
  await expect(page.getByText("Weighted pipeline")).toBeVisible();
  const forecast = page.getByRole("region", { name: "Forecast" });
  for (const name of ["Weighted", "Commit", "Target"]) await expect(forecast.getByText(name, { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("region", { name: "Largest open deals" }).locator("tbody tr")).toHaveCount(5);
  await expect(page.locator(".md-error")).toHaveCount(0);

  await page.goto("/web/forecast");
  await expect(page.locator(".md-pivot")).toContainText("Weighted last week");

  // the stages of the funnel in their order
  await page.goto("/web/funnel");
  await expect(page.locator(".md-pivot")).toContainText("Went on (%)");
  const text = await page.locator(".md-pivot tbody").innerText();
  const places = ["New", "Qualified", "Proposal", "Negotiation", "Won"].map((stage) => text.indexOf(stage));
  expect(places.every((place) => place >= 0)).toBe(true);
  expect(places).toEqual([...places].sort((a, b) => a - b));
});

test("a price typed while the server is slow is the price", async ({ page }) => {
  await login(page);
  // the defaults of the new line come long after the product, the quantity and the price
  await page.route(/sales\.order\.line\/onchange/, async (route) => {
    const answer = await route.fetch();
    if ((route.request().postData() ?? "").includes("[],[")) await new Promise((done) => setTimeout(done, 2500));
    await route.fulfill({ response: answer });
  });
  const [customer] = await rpc(page.request, "contact.contact", "search", [[["name", "=", "Cedar & Stone"]]]);
  await page.goto("/web/quotations/new");
  await page.getByRole("combobox", { name: "Customer" }).fill("Cedar");
  await page.getByRole("option", { name: /Cedar & Stone/ }).first().click();
  await page.getByRole("button", { name: "Add a line" }).click();
  const row = page.locator(".md-record-table tbody tr").last();
  await row.getByRole("combobox", { name: "Product" }).fill("DESK-01");
  await page.getByRole("option", { name: /Standing desk/ }).click();
  await row.getByRole("textbox", { name: "Quantity" }).fill("3");
  await row.getByRole("textbox", { name: "Price" }).fill("400");
  await page.keyboard.press("Tab");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.locator(".md-form-title")).toHaveText(/^S\d{5}$/, { timeout: 15_000 });
  const number = await page.locator(".md-form-title").innerText();
  const [order] = await rpc(page.request, "sales.order", "search_read", [[["name", "=", number]], ["untaxed", "contact_id"]]);
  expect(order.untaxed).toBe(1200);
  expect(JSON.stringify(order.contact_id)).toContain(String(customer));
  const [line] = await rpc(page.request, "sales.order.line", "search_read", [[["order_id", "=", order.id]], ["price", "price_manual", "unit_id", "tax_ids"]]);
  expect(line).toMatchObject({ price: 400, price_manual: true });
  expect(line.unit_id).toBeTruthy(); // the late defaults took nothing away
  await rpc(page.request, "sales.order", "unlink", [], [order.id]);
});

test("a deal is quoted, and confirming the order wins it", async ({ page }) => {
  await login(page);
  const stamp = Date.now().toString(36);
  const [customer] = await rpc(page.request, "contact.contact", "search", [[["name", "=", "Cedar & Stone"]]]);
  const made = await rpc(page.request, "crm.deal", "create", [{ name: `Quote ${stamp}`, organization_id: customer, amount: 50 }]);
  const id: number = Array.isArray(made) ? made[0] : made;
  await page.goto(`/web/deals/${id}`);
  await page.getByRole("button", { name: "New quotation" }).click();
  await expect(page.getByRole("combobox", { name: "Customer" })).toHaveValue(/Cedar & Stone/);
  await expect(page.getByRole("combobox", { name: "Deal" })).toHaveValue(`Quote ${stamp}`);
  await page.getByRole("button", { name: "Add a line" }).click();
  const row = page.locator(".md-record-table tbody tr").last();
  await row.getByRole("combobox", { name: "Product" }).fill("DESK-01");
  await page.getByRole("option", { name: /Standing desk/ }).click();
  await row.getByRole("textbox", { name: "Quantity" }).fill("3");
  await row.getByRole("textbox", { name: "Price" }).fill("400");
  await page.keyboard.press("Tab");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.locator(".md-form-title")).toHaveText(/^S\d{5}$/);

  // worth the quotation, and won by it
  const deal = async () => (await rpc(page.request, "crm.deal", "read", [["value", "kind"]], [id]))[0];
  expect(await deal()).toMatchObject({ value: 1200, kind: "open" });
  await page.getByRole("button", { name: "Confirm", exact: true }).click();
  await expect(page.locator(".md-step[data-state=current]")).toContainText("Order");
  expect(await deal()).toMatchObject({ value: 1200, kind: "won" });
  await page.goto(`/web/deals/${id}`);
  await expect(page.getByRole("button", { name: /Orders/ })).toContainText("1");
  await expect(page.getByRole("region", { name: "Discussion" })).toContainText("Won by an order");
  const orders = await rpc(page.request, "sales.order", "search", [[["deal_id", "=", id]]]);
  await rpc(page.request, "sales.order", "action_cancel", [], orders);
  await rpc(page.request, "sales.order", "unlink", [], orders);
  await rpc(page.request, "crm.deal", "unlink", [], [id]);
});
