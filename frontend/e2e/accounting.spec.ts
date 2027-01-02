// SPDX-License-Identifier: Apache-2.0
/**
 * Accounting (PLAN P31): an entry is written, posted and taken back in the browser, a journal is
 * checked, and the same screens fit a phone.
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
const one = async (page: Page, model: string, field: string, value: string): Promise<number> => (await rpc(page.request, model, "search", [[[field, "=", value]]]))[0];

/** A draft of 75 for the office, paid by the bank. */
async function draft(page: Page, memo: string): Promise<number> {
  const line = async (code: string, side: "debit" | "credit") => ["create", 0, { account_id: await one(page, "accounting.account", "code", code), [side]: 75 }];
  const values = { memo, journal_id: await one(page, "accounting.journal", "code", "GEN"), line_ids: [await line("6300", "debit"), await line("1200", "credit")] };
  const [id] = await rpc(page.request, "accounting.entry", "create", [[values]]);
  return id;
}

test("an entry is written, posted and taken back", async ({ page }) => {
  await login(page, "demo");
  await page.locator(".md-app-tile", { hasText: "Accounting" }).click();
  await expect(page.getByText("Bank and cash")).toBeVisible();
  await page.locator(".md-sidebar").getByRole("link", { name: "Entries", exact: true }).click();
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByLabel("What for").fill("Paper and pens");
  const lines = page.locator(".md-record-table tbody tr");
  for (const [index, code] of ["6300", "1200"].entries()) {
    await page.getByRole("button", { name: "Add a line" }).click();
    await lines.nth(index).getByRole("combobox", { name: "Account" }).fill(code);
    await page.getByRole("option", { name: new RegExp(`^${code} `) }).click();
    if (index === 0) await lines.nth(0).getByLabel("Debit").fill("42.50");
  }
  await expect(lines.nth(1).getByLabel("Credit")).toHaveValue("42.50"); // what was missing
  await page.getByRole("button", { name: "Save" }).click();
  await page.getByRole("button", { name: "Post", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button").last().click();
  await expect(step(page, "Posted")).toBeVisible();
  await expect(form(page)).toContainText(/GEN\/20\d\d\/\d{5}/);
  await expect(page.getByRole("button", { name: "Add a line" })).toBeHidden(); // final

  await page.getByRole("button", { name: "Reverse", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Reverse" });
  await dialog.getByLabel("Reason").fill("Wrong account");
  await dialog.getByRole("button", { name: "Reverse", exact: true }).click();
  await expect(form(page)).toContainText(/Reversal of GEN.*Wrong account/);
  await expect(step(page, "Posted")).toBeVisible();
});

test("posted entries are refused over the API too, and a journal is checked", async ({ page }) => {
  await login(page);
  const id = await draft(page, "For the check");
  await rpc(page.request, "accounting.entry", "action_post", [], [id]);
  const info = await (await page.request.get("/web/session/info")).json();
  const answer = await page.request.post("/rpc/accounting.entry/write", { headers: { "X-CSRF-Token": info.csrf_token }, data: { ids: [id], args: [{ memo: "Other" }] } });
  expect(answer.status()).toBe(400);
  await page.goto(`/web/journals/${await one(page, "accounting.journal", "code", "GEN")}`);
  await page.getByRole("button", { name: "Check the entries" }).click();
  await expect(page.locator("tr.md-record").first()).toContainText("As posted");
});

test("an entry is posted on a phone, where every screen fits", async ({ browser }) => {
  test.slow(); // six screens
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true })).newPage();
  await login(page);
  const id = await draft(page, "On the phone");
  for (const path of ["accounting", "journal-entries", "ledger", "accounts", "journals", "entry-checks"]) {
    await page.goto(`/web/${path}`);
    await expect(page.locator(".md-content, main").first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(await fits(page), path).toBe(true);
  }
  await page.goto(`/web/journal-entries/${id}`);
  await expect(page.getByLabel("What for")).toHaveValue("On the phone");
  expect(await fits(page)).toBe(true);
  await page.getByRole("button", { name: "Post", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button").last().click();
  await expect(form(page)).toContainText(/GEN\/20\d\d\/\d{5}/);
});

/** An entry posted over the API: its first line of the contact on `account`, in euros. */
async function posted(page: Page, memo: string, account: string, other: string, euros: number, contact: number): Promise<number> {
  const euro = await one(page, "locale.currency", "name", "EUR");
  const line = async (code: string, amount: number) => ["create", 0, { account_id: await one(page, "accounting.account", "code", code), foreign_currency_id: euro, foreign_amount: amount }];
  const values = { memo, contact_id: contact, journal_id: await one(page, "accounting.journal", "code", "GEN"), line_ids: [await line(account, euros), await line(other, -euros)] };
  const [id] = await rpc(page.request, "accounting.entry", "create", [[values]]);
  await rpc(page.request, "accounting.entry", "action_post", [], [id]);
  return id;
}

for (const phone of [false, true]) {
  test(`a payment settles an invoice, and it can be undone${phone ? ", on a phone" : ""}`, async ({ page }) => {
    if (phone) await page.setViewportSize({ width: 390, height: 844 });
    await login(page, "demo");
    const mark = `Advice ${phone ? "on a phone" : "at a desk"} ${Date.now()}`;
    // a contact that is there: one with posted entries stays, and other tests count them
    const contact = await one(page, "contact.contact", "name", "Bluefin Logistics");
    await posted(page, mark, "1400", "4100", 200, contact);
    await posted(page, `${mark}, paid`, "1200", "1400", 150, contact);

    await page.goto("/web/open-items");
    await page.getByRole("searchbox").or(page.getByPlaceholder("Search…")).first().fill(mark);
    await page.keyboard.press("Enter");
    const rows = page.getByRole("row").filter({ hasText: mark });
    await expect(rows).toHaveCount(2);
    if (phone) {
      expect(await fits(page)).toBe(true);
      return;
    }
    for (const row of await rows.all()) await row.getByRole("checkbox").click();
    await page.getByRole("button", { name: "Actions" }).last().click();
    await page.getByRole("menuitem", { name: "Settle" }).click();
    const dialog = page.getByRole("dialog", { name: "Settle" });
    await expect(dialog).toContainText(/150\.00 settled, .*50\.00 stays open/);
    await dialog.getByRole("button", { name: "Settle", exact: true }).click();
    await expect(form(page)).toContainText("In its currency");
    await expect(form(page)).toContainText("150.00");

    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await page.getByRole("alertdialog").getByRole("button").last().click();
    await expect(page.getByRole("heading", { name: "Open items" })).toBeVisible();
    await expect(rows).toHaveCount(2); // also the payment, which had nothing left
    await expect(page.getByRole("alert")).toHaveCount(0);
  });
}

test("costs of a posted line go to another project", async ({ page }) => {
  await login(page, "demo");
  const line = (await rpc(page.request, "accounting.dimension.share", "search_read", [[["line_id.entry_id.memo", "=", "Plans and drawings"]], ["line_id"]]))[0].line_id;
  await page.goto(`/web/ledger/${Array.isArray(line) ? line[0] : (line.id ?? line)}`);
  const shares = page.locator(".md-record-table tbody tr");
  await expect(shares.first()).toBeVisible();
  await shares.first().getByRole("combobox").first().fill("Rooftop");
  await page.getByRole("option", { name: /Rooftop garden/ }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("button", { name: "Save" })).toBeHidden();
  await page.reload();
  await expect(shares.first().getByRole("combobox").first()).toHaveValue(/Rooftop garden/);
});
