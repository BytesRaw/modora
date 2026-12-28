// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.8: one Settings page with a section per app; saving sets parameters and grants groups. */
import { expect, test } from "@playwright/test";

test("the settings page shows each app's section and applies changes", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  await page.locator(".md-app-tile", { hasText: "Settings" }).click();
  const sidebar = page.getByRole("navigation", { name: "Menu" });
  await sidebar.getByRole("link", { name: "General settings" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Settings");
  const sections = page.getByRole("navigation", { name: "Sections" });
  await expect(sections.getByRole("link")).toHaveText(["General", "Localization", "Email", "AI", "Discuss"]);
  // installed apps are ticked; the multi-currency group is not granted yet
  await expect(page.getByRole("switch", { name: "Contacts" })).toBeChecked();
  await expect(sidebar.getByRole("link", { name: "Currencies" })).toHaveCount(0);
  const multi = page.getByRole("switch", { name: "Multiple currencies" });
  await expect(multi).not.toBeChecked();

  await multi.check();
  await page.getByRole("textbox", { name: "Default sender" }).fill("hello@example.com");
  // wait for the save itself: the box shows the typed value before it, and a reload would cut it off
  const saved = page.waitForResponse((response) => response.url().includes("/rpc/sys.settings/execute"));
  await page.getByRole("button", { name: "Save", exact: true }).click();
  expect((await saved).ok()).toBe(true);
  // a fresh form shows what was saved
  await expect(page.getByRole("textbox", { name: "Default sender" })).toHaveValue("hello@example.com");
  await page.reload();
  await expect(page.getByRole("switch", { name: "Multiple currencies" })).toBeChecked();
  await expect(page.getByRole("textbox", { name: "Default sender" })).toHaveValue("hello@example.com");
  // internal users now have the group: the Currencies menu shows
  await sidebar.getByRole("link", { name: "Currencies" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Currencies");
});
