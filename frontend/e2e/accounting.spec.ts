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
