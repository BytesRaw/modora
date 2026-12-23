// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.11: a webhook defined in Settings logs a delivery for a contact change, retried on failure. */
import { expect, test } from "@playwright/test";

test("a webhook logs its deliveries and retries a failing endpoint", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  // Settings › Technical › Webhooks: contacts created, sent to an endpoint that is down
  await page.locator(".md-app-tile", { hasText: "Settings" }).click();
  await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Webhooks", exact: true }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Webhooks");
  await page.getByRole("button", { name: "New" }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("CRM sync");
  await page.getByRole("textbox", { name: "URL" }).fill("http://127.0.0.1:9/hook");
  await page.getByLabel("Model").selectOption({ label: "Contact" });
  await page.getByRole("switch", { name: "Created" }).check();
  await page.getByRole("textbox", { name: "Values sent" }).fill("name, email");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("button", { name: "Save" })).toBeHidden();
  await expect(page.locator("#f-secret")).not.toBeEmpty();

  // a new contact: the job worker tries to deliver it
  await page.goto("/web/contacts/new");
  await page.getByLabel("Name", { exact: true }).fill("Webhook Watcher");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);

  // the delivery log shows the failed attempt and the next try
  await page.goto("/web/webhook-deliveries");
  const row = page.locator("tr.md-record", { hasText: "CRM sync" });
  await expect(async () => {
    await page.reload();
    await expect(row.first()).toContainText("Pending", { timeout: 5_000 });
    await expect(row.first()).toContainText("1", { timeout: 5_000 });
  }).toPass({ timeout: 30_000 });
  await row.first().click();
  await expect(page.locator("#f-error")).not.toBeEmpty();
  await expect(page.locator("#f-events")).toContainText("Webhook Watcher");
  await expect(page.getByRole("button", { name: "Send again" })).toBeVisible();

  // removed again, with its deliveries
  await page.goto("/web/webhooks");
  await page.locator("tr.md-record", { hasText: "CRM sync" }).click();
  await page.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.locator("tr.md-record", { hasText: "CRM sync" })).toHaveCount(0);
});
