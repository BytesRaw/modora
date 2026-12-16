// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.12: an automation rule made in Settings sets a value on new contacts, with a run log. */
import { expect, test } from "@playwright/test";

test("an automation rule acts on new contacts and logs its runs", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  // Settings › Automation › Automation rules: new people get a job position
  await page.locator(".md-app-tile", { hasText: "Settings" }).click();
  await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Automation rules" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Automation rules");
  await page.getByRole("button", { name: "New" }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("Tag new people");
  await page.getByLabel("Model").selectOption({ label: "Contact" });
  await page.getByLabel("Trigger").selectOption({ label: "Record created" });
  await page.getByRole("textbox", { name: "Condition" }).fill('[["is_company", "=", false]]');
  await page.getByRole("textbox", { name: "Condition" }).press("Tab");
  await page.getByRole("button", { name: "Add a line" }).click();
  const line = page.locator(".md-record-table tbody tr").first();
  await line.getByRole("textbox", { name: "Values" }).fill('{"function": "Prospect"}');
  await line.getByRole("textbox", { name: "Values" }).press("Tab");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("button", { name: "Save" })).toBeHidden();

  // a new person: the job worker runs the rule
  await page.goto("/web/contacts/new");
  await page.getByLabel("Name", { exact: true }).fill("Automated Annie");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);
  const contactUrl = page.url();
  await expect(async () => {
    await page.reload();
    await expect(page.getByLabel("Job position")).toHaveValue("Prospect", { timeout: 1000 });
  }).toPass({ timeout: 20_000 });

  // the run log
  await page.goto("/web/automation-runs");
  await expect(page.locator("tr.md-record", { hasText: "Tag new people" }).first()).toContainText("Done");

  // removed again, with the contact (later tests count contacts)
  await page.goto(contactUrl);
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page).toHaveURL(/\/web\/contacts$/);
  await page.goto("/web/automation-rules");
  await page.locator("tr.md-record", { hasText: "Tag new people" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.locator("tr.md-record", { hasText: "Tag new people" })).toHaveCount(0);
});
