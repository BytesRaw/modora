// SPDX-License-Identifier: Apache-2.0
/** One test for each picture of the guides, named like its file in `docs/_static/screens/`. */
import { join } from "node:path";
import { expect, type Page, test } from "@playwright/test";

const FOLDER = join(import.meta.dirname, "../../docs/_static/screens");

async function login(page: Page, who: string) {
  await page.goto("/web");
  await page.getByLabel("Login").fill(who);
  await page.getByLabel("Password").fill(who);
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

async function idOf(page: Page, model: string, field: string, value: string): Promise<number> {
  const [id] = await rpc(page, model, "search", [[[field, "=", value]], 0, 1]);
  expect(id, `${model} ${value}`).toBeTruthy();
  return id;
}

const contactForm = async (page: Page) => {
  await page.goto(`/web/contacts/${await idOf(page, "contact.contact", "name", "Bluefin Logistics")}`);
  await expect(page.locator(".md-form-title, .md-topline .md-crumb-here").filter({ hasText: "Bluefin Logistics" }).first()).toBeVisible();
};
const contactList = async (page: Page) => {
  await page.goto("/web/contacts?view=list");
  await expect(page.locator("tr.md-record").first()).toBeVisible();
};
const lastSale = async (page: Page): Promise<string> => {
  const [entry] = await rpc(page, "accounting.entry", "search_read", [[["journal_id.code", "=", "SAL"], ["state", "=", "posted"]], ["number"], 0, 1]);
  return entry.number;
};
const offices = (page: Page) => idOf(page, "sales.order", "customer_reference", "Second floor");

const PICTURES: Record<string, (page: Page) => Promise<void>> = {
  "home-light": async (page) => {
    await page.goto("/web");
    await expect(page.locator(".md-app-tile").first()).toBeVisible();
  },
  "contacts-list-light": contactList,
  "contacts-kanban-dark": async (page) => {
    await page.goto("/web/contacts?view=kanban");
    await expect(page.locator(".md-card").first()).toBeVisible();
  },
  "contact-form-light": contactForm,
  "phone-form-light": contactForm,
  "ora-light": async (page) => {
    await contactForm(page);
    await page.getByRole("button", { name: "Ask Ora" }).click();
    await expect(page.getByText("What can I do for you?")).toBeVisible();
  },
  "notifications-dark": async (page) => {
    await page.goto("/web");
    await page.getByRole("button", { name: /^Inbox/ }).click();
    await expect(page.getByRole("dialog", { name: "Notifications" }).getByRole("button", { name: "Approve" }).first()).toBeVisible();
  },
  "profile-light": async (page) => {
    await page.goto("/web");
    await page.getByRole("button", { name: "User menu" }).click();
    await page.getByRole("button", { name: "My profile" }).click();
    await expect(page.getByRole("dialog", { name: "My profile" })).toBeVisible();
  },
  "import-dark": async (page) => {
    await contactList(page);
    await page.getByRole("button", { name: "Import", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Import Contacts" });
    await dialog.getByLabel("File to import").setInputFiles({
      name: "contacts.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("Name,Email,Notes\nAda Lane,ada@example.com,first\nBo Stone,bo@example.com,second\n"),
    });
    await expect(dialog.getByLabel("Field for Name")).toHaveValue("name");
  },
  "discuss-light": async (page) => {
    const rooms: { id: number; name: string }[] = await rpc(page, "discuss.room", "overview");
    await page.goto(`/web/discuss/${rooms.find((room) => room.name === "General")?.id}`);
    await expect(page.getByRole("log", { name: "Messages" }).getByText("I will take care of the leaflets.")).toBeVisible();
    await page.getByRole("button", { name: "About this conversation" }).click();
  },
  "arabic-light": async (page) => {
    const arabic = await rpc(page, "sys.lang", "search", [[["code", "=", "ar_SA"], ["active", "in", [true, false]]]]);
    await rpc(page, "sys.lang", "write", [{ active: true }], arabic);
    await rpc(page, "auth.user", "write", [{ lang: "ar_SA" }], [await idOf(page, "auth.user", "login", "demo")]);
    await page.context().clearCookies();
    await login(page, "demo");
    await page.goto(`/web/quotations/${await offices(page)}`);
    await expect(page.locator("html[dir=rtl]")).toBeAttached();
    await expect(page.getByText("[DESK-01]").first()).toBeVisible();
  },
  "product-form-light": async (page) => {
    await page.goto(`/web/products/${await idOf(page, "catalog.product", "code", "SHIRT")}`);
    await page.getByRole("tab", { name: "Variants" }).click();
    await expect(page.getByText("Colour: Blue").first()).toBeVisible();
  },
  "price-check-light": async (page) => {
    const contact_id = await idOf(page, "contact.contact", "name", "Bluefin Logistics");
    const products = await Promise.all(["PAPER-A4", "CHAIR-01"].map((code) => idOf(page, "catalog.product", "code", code)));
    const line_ids = products.map((product_id) => ["create", 0, { product_id, quantity: 3 }]);
    const [id] = await rpc(page, "catalog.price_check", "create", [[{ contact_id, line_ids }]]);
    await page.goto(`/web/price-check/${id}`);
    await expect(page.getByText("VAT 15%").first()).toBeVisible();
  },
  "quotation-form-light": async (page) => {
    await page.goto(`/web/quotations/${await offices(page)}`);
    await expect(page.getByText("[DESK-01] Standing desk").first()).toBeVisible();
  },
  "phone-quotation-online-light": async (page) => {
    const { url } = await rpc(page, "sales.order", "action_open_online", [], [await offices(page)]);
    await page.goto(`/link/${url.split("/link/")[1]}`);
    await expect(page.getByRole("button", { name: "Sign and order" })).toBeVisible();
  },
  "sales-overview-light": async (page) => {
    await page.goto("/web/sales");
    await expect(page.locator(".md-chart-bar, .md-chart path").first()).toBeVisible();
  },
  "purchase-compare-light": async (page) => {
    await page.goto(`/web/purchase-requests/${await idOf(page, "purchasing.request", "subject", "New meeting rooms")}`);
    await expect(page.getByRole("region", { name: "Compare the answers" }).getByText("Cheapest").nth(1)).toBeVisible();
  },
  "approval-light": async (page) => {
    await page.goto(`/web/approvals/${await idOf(page, "approval.request", "res_model", "purchasing.order")}`);
    await expect(page.getByRole("button", { name: "Approve" }).first()).toBeVisible();
  },
  "entry-form-light": async (page) => {
    await page.goto(`/web/journal-entries/${await idOf(page, "accounting.entry", "number", await lastSale(page))}`);
    await expect(page.getByText("4000 Sales of goods")).toBeVisible();
  },
  "deals-light": async (page) => {
    await page.goto("/web/deals?view=kanban");
    await expect(page.locator(".md-card").first()).toBeVisible();
  },
  "formula-light": async (page) => {
    await page.goto(`/web/custom-fields/${await idOf(page, "sys.custom_field", "name", "custom_deposit")}`);
    await expect(page.getByText("round(total * 0.3, 2)").first()).toBeVisible();
  },
};

/** Long forms are shown whole: the size of their window. */
const SIZES: Record<string, [number, number]> = {
  "quotation-form-light": [1600, 1260],
  "arabic-light": [1600, 1260],
  "purchase-compare-light": [1440, 1200],
  "product-form-light": [1440, 1060],
  "entry-form-light": [1440, 1160],
};

for (const [name, open] of Object.entries(PICTURES)) {
  const [width, height] = SIZES[name] ?? (name.startsWith("phone-") ? [390, 844] : [1440, 900]);
  test.describe(name, () => {
    test.use({
      colorScheme: name.endsWith("-dark") ? "dark" : "light",
      locale: "en-US",
      timezoneId: "UTC",
      viewport: { width, height },
    });
    test("picture", async ({ page }) => {
      await login(page, "admin");
      await open(page);
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(800); // the glass and what slides in
      await page.screenshot({ path: join(FOLDER, `${name}.png`), animations: "disabled", caret: "hide" });
    });
  });
}
