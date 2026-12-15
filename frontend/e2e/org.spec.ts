// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.15: teams with members, and working schedules (hours shown as clock times). */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await login(page);
});

test("a team with members, and the standard schedule", async ({ page }) => {
  await page.goto("/web/teams/new");
  await page.getByRole("textbox", { name: "Name" }).fill("Inside sales");
  await page.getByRole("button", { name: "Add a line" }).click();
  const row = page.locator(".md-record-table tbody tr").last();
  await expect(row.getByLabel("Role")).toHaveValue("member"); // the line's defaults
  await row.getByRole("combobox", { name: "User" }).fill("Admin");
  await page.getByRole("option", { name: "Administrator" }).click();
  await row.getByLabel("Capacity").fill("0.5");
  await row.getByLabel("Capacity").press("Tab");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Inside sales");

  await page.goto("/web/teams");
  await expect(page.locator("tr.md-record", { hasText: "Inside sales" })).toContainText("1");

  await page.goto("/web/working-schedules");
  await page.locator("tr.md-record", { hasText: "Standard 40 hours" }).click();
  await expect(page.locator("#f-weekly_hours")).toContainText("40");
  const hours = page.locator(".md-record-table tbody tr");
  await expect(hours).toHaveCount(10);
  await expect(hours.first().getByLabel("From")).toHaveValue("08:00");
  await expect(hours.first().getByLabel("To")).toHaveValue("12:00");
});
