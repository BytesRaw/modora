// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.10: an administrator adds a field to contacts in Settings, then filters and groups by it. */
import { expect, test } from "@playwright/test";

test("a custom field is added, filled, searched and grouped without a restart", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  // Settings › Technical › Custom fields: a text field on contacts
  await page.locator(".md-app-tile", { hasText: "Settings" }).click();
  await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Custom fields" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Custom fields");
  await page.getByRole("button", { name: "New" }).click();
  // the model is found by the name people know or by its technical one, and can be opened
  const model = page.getByRole("combobox", { name: "Model" });
  await expect(page.locator("label.md-required", { hasText: "Model" })).toBeVisible();
  await model.fill("contact.con");
  const offered = page.getByRole("listbox", { name: "Model" }).getByRole("option");
  await expect(offered).toHaveText(["Contact"]); // not the wizards of contacts
  await offered.first().click();
  await expect(model).toHaveValue("Contact");
  await page.getByRole("textbox", { name: "Label" }).fill("Loyalty tier");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("textbox", { name: "Technical name" })).toHaveValue("custom_loyalty_tier");
  await page.getByRole("button", { name: "Contact", exact: true }).click();
  const about = page.getByRole("dialog", { name: "Contact" });
  await expect(about.getByText("contact.contact", { exact: true }).first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(about).toBeHidden();

  // the contact form and list show it at once
  await page.goto("/web");
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await page.locator(".md-switcher").getByRole("radio", { name: "List" }).click();
  const rows = page.locator("tr.md-record");
  await expect(rows.first()).toBeVisible();
  await expect(page.locator("thead")).toContainText("Loyalty tier");
  for (const index of [0, 1]) {
    await rows.nth(index).click();
    await page.getByRole("textbox", { name: "Loyalty tier" }).fill("Gold");
    await page.getByRole("textbox", { name: "Loyalty tier" }).press("Tab");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("button", { name: "Save" })).toBeHidden();
    await page.goBack();
    await expect(rows.first()).toBeVisible();
  }

  // a search on the field
  const search = page.getByLabel("Search", { exact: true });
  await search.fill("Gold");
  await page.getByRole("option", { name: /Search Loyalty tier for: Gold/ }).click();
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toContainText("Gold");
  await page.getByRole("button", { name: "Remove facet" }).click();

  // grouped by the field
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await page.getByRole("checkbox", { name: "Loyalty tier" }).click();
  await page.keyboard.press("Escape");
  await expect(page.locator(".md-group-header", { hasText: "Gold" }).locator(".md-group-count")).toHaveText("2");

  // removed again: the column goes and later tests see the contacts as before
  await page.goto("/web/custom-fields");
  await page.locator("tr.md-record", { hasText: "Loyalty tier" }).click();
  await page.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.locator("tr.md-record", { hasText: "Loyalty tier" })).toHaveCount(0);
  await page.goto("/web/contacts");
  await page.locator(".md-switcher").getByRole("radio", { name: "List" }).click();
  await expect(rows.first()).toBeVisible();
  await expect(page.locator("thead")).not.toContainText("Loyalty tier");
});
