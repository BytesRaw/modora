// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.7: sign-ins, failed sign-ins and setting changes are listed in Settings › Technical › Audit log. */
import { expect, test } from "@playwright/test";

test("the audit log lists sign-ins and setting changes", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("not the password");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  // a system parameter changed in Settings
  await page.goto("/web/system-parameters/new");
  await page.getByRole("textbox", { name: "Key" }).fill("e2e.audited");
  await page.getByRole("textbox", { name: "Value" }).fill("on");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("e2e.audited");

  await page.goto("/web");
  await page.locator(".md-app-tile", { hasText: "Settings" }).click();
  const sidebar = page.getByRole("navigation", { name: "Menu" });
  await sidebar.getByRole("link", { name: "Audit log" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Audit log");
  const rows = page.locator("tr.md-record");
  await expect(rows.filter({ hasText: "Set parameter e2e.audited" })).toHaveCount(1);
  await expect(rows.filter({ hasText: "admin signed in" }).first()).toBeVisible();
  await expect(rows.filter({ hasText: "Wrong login or password" }).first()).toContainText("Failed sign-in");
  // an event opens read-only, with what changed
  await rows.filter({ hasText: "Set parameter e2e.audited" }).click();
  await expect(page.locator("#f-values")).toContainText("e2e.audited");
  await expect(page.getByRole("button", { name: "Save" })).toHaveCount(0);
});
