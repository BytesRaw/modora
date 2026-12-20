// SPDX-License-Identifier: Apache-2.0
/** A user who may only read a model's records gets a form to read, and no buttons that the
 * server would refuse; one who may change them gets the usual form. */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page, user: string) {
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(user);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

test("a user who may only read contact tags gets a form to read", async ({ page }) => {
  const refused: string[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/rpc/") && response.status() >= 400) refused.push(response.url());
  });
  await login(page, "demo");
  await page.goto("/web/contact-tags");
  const rows = page.locator("tr.md-record");
  await expect(rows.first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Export" })).toBeVisible();
  await expect(page.getByRole("button", { name: "New", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Import" })).toHaveCount(0);
  await rows.first().getByRole("checkbox").click();
  const selection = page.getByRole("toolbar", { name: "Selection" });
  await expect(selection).toContainText("1 selected");
  await expect(selection.getByRole("button", { name: "Delete" })).toHaveCount(0);

  await rows.first().locator("td").nth(1).click();
  const title = page.locator(".md-form-title");
  await expect(title).toBeVisible();
  const form = page.locator("form.md-form");
  await expect(form.getByRole("textbox")).toHaveCount(0);
  await expect(form.getByRole("button", { name: "Delete" })).toHaveCount(0);
  await expect(form.getByRole("button", { name: "Field options" })).toHaveCount(0);

  // a new record by its address: said at once, not when saving
  await page.goto("/web/contact-tags/new");
  await expect(page.getByRole("alert")).toContainText("not allowed to create");
  await expect(page.getByRole("button", { name: "Save" })).toHaveCount(0);
  // contacts are theirs to edit
  await page.goto("/web/contacts/new");
  await expect(page.getByRole("button", { name: "Save" })).toBeVisible();
  expect(refused).toEqual([]);
});

test("an administrator edits and deletes them", async ({ page }) => {
  await login(page, "admin");
  await page.goto("/web/contact-tags");
  await expect(page.getByRole("button", { name: "New", exact: true })).toBeVisible();
  await page.locator("tr.md-record").first().locator("td").nth(1).click();
  await expect(page.locator(".md-form-title")).toBeVisible();
  await expect(page.locator("form.md-form").getByRole("textbox").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Delete" })).toBeVisible();
});
