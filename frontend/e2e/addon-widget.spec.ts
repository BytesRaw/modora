// SPDX-License-Identifier: Apache-2.0
/** PLAN P6.7: an addon ships a widget as a prebuilt module, without rebuilding the client. */
import { expect, test } from "@playwright/test";

test("the widget_example addon's color_swatch widget", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  const loaded: string[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/web/static/widget_example/")) loaded.push(response.url());
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await page.getByRole("button", { name: "Configuration" }).click();
  await page.getByRole("menuitem", { name: "Tags" }).click();
  expect(loaded).toEqual([expect.stringMatching(/\/dist\/widget_example\.js$/)]);

  // the list shows one swatch per tag, in the tag's colour
  const vip = page.locator("tr.md-record", { hasText: "VIP" });
  await expect(vip.locator(".example-swatch")).toHaveAttribute("data-color", "3");

  // the form edits the colour with the widget
  await vip.click();
  await page.getByRole("radio", { name: "Colour 5" }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("radio", { name: "Colour 5" })).toHaveAttribute("aria-checked", "true");
  await page.locator(".md-breadcrumbs").getByRole("button", { name: "Contact tags" }).click();
  await expect(vip.locator(".example-swatch")).toHaveAttribute("data-color", "5");
});
