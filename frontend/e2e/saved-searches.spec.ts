// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.9: a favourite and a user default survive a reload and apply to their user only. */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page, user: string) {
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(user);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function logOut(page: Page) {
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("form", { name: "Log in" })).toBeVisible();
}

async function openContactList(page: Page) {
  await page.goto("/web");
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Contacts");
  await page.locator(".md-switcher").getByRole("radio", { name: "List" }).click();
}

test("favourites and defaults are personal and survive a reload", async ({ page }) => {
  test.setTimeout(120_000); // three sign-ins and many screens, on a loaded machine
  page.on("pageerror", (error) => {
    throw error;
  });
  await login(page, "admin");
  await openContactList(page);
  const rows = page.locator("tr.md-record");
  await expect(rows.first()).toBeVisible();
  const all = await rows.count(); // earlier tests add contacts

  // filter on companies and save it as the default favourite
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await page.getByRole("checkbox", { name: "Companies" }).click();
  await page.getByLabel("Name of the search").fill("Only companies");
  await page.getByRole("checkbox", { name: "Default" }).check();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("checkbox", { name: /Only companies/ })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(rows).not.toHaveCount(all);
  const companies = await rows.count();

  // after a reload the default favourite applies
  await page.reload();
  await expect(page.locator(".md-facet")).toContainText("Only companies");
  await expect(rows).toHaveCount(companies);

  // a default job position, set from the field menu of a new contact
  await page.getByRole("button", { name: "New" }).click();
  await page.getByRole("textbox", { name: "Job position" }).fill("Buyer");
  await page.getByRole("textbox", { name: "Name" }).click(); // commit the value
  await page.locator(".md-row", { hasText: "Job position" }).hover();
  await page.locator(".md-row", { hasText: "Job position" }).getByRole("button", { name: "Field options" }).click();
  await page.getByRole("menuitem", { name: "Use this value as my default" }).click();
  await expect(page.getByRole("status")).toHaveText("Saved as the default.");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Discard" }).click();
  await page.reload();
  await page.getByRole("button", { name: "New" }).click();
  await expect(page.getByRole("textbox", { name: "Job position" })).toHaveValue("Buyer");

  // the demo user has neither
  await logOut(page);
  await login(page, "demo");
  await openContactList(page);
  await expect(page.locator(".md-facet")).toHaveCount(0);
  await expect(rows).toHaveCount(all);
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await expect(page.getByRole("checkbox", { name: /Only companies/ })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "New" }).click();
  await expect(page.getByRole("textbox", { name: "Job position" })).toHaveValue("");

  // clean up for the other tests: the admin's favourite and default go
  await logOut(page);
  await login(page, "admin");
  await openContactList(page);
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await page.getByRole("button", { name: "Delete Only companies" }).click();
  await expect(page.getByRole("checkbox", { name: /Only companies/ })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "New" }).click();
  await page.locator(".md-row", { hasText: "Job position" }).hover();
  await page.locator(".md-row", { hasText: "Job position" }).getByRole("button", { name: "Field options" }).click();
  await page.getByRole("menuitem", { name: "Clear my default" }).click();
  await expect(page.getByRole("status")).toHaveText("Default cleared.");
});
