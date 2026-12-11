// SPDX-License-Identifier: Apache-2.0
/** PLAN P12.3: an administrator configures a model provider in the browser. */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page) {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

test("an administrator configures a provider and tests it", async ({ page }) => {
  await login(page);
  // a provider with a key: the key is stored and never shown again
  await page.goto("/web/ai-providers/new");
  await page.getByRole("textbox", { name: "Name" }).fill("Vendor API");
  await page.getByLabel("Protocol").selectOption({ label: "OpenAI-compatible (chat completions)" });
  await page.getByLabel("API key").fill("sk-test-secret");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Vendor API");
  await expect(page.getByRole("checkbox", { name: "Key set" })).toBeChecked();
  await expect(page.getByLabel("API key")).toHaveValue("");
  await expect(page.getByText("sk-test-secret")).toHaveCount(0);

  // a scripted provider, a model that runs on it, and a test call
  await page.goto("/web/ai-providers/new");
  await page.getByRole("textbox", { name: "Name" }).fill("Office server");
  await page.getByLabel("Protocol").selectOption({ label: "Scripted (tests and demos)" });
  await page.getByLabel("Script").fill('["Ready to help."]');
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Office server");
  const provider = page.url();

  await page.goto("/web/ai-models/new");
  await page.getByRole("textbox", { name: "Name" }).fill("Office model");
  await page.getByRole("textbox", { name: "Model id" }).fill("office-1");
  await page.getByLabel("Protocol").selectOption({ label: "Scripted (tests and demos)" });
  await page.getByRole("combobox", { name: "Provider" }).fill("Office");
  await page.getByRole("option", { name: "Office server" }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Office model");

  await page.goto(provider);
  await page.getByRole("button", { name: "Test" }).click();
  await expect(page.getByText("OK, Office model answered 'Ready to help.'")).toBeVisible();

  // the usage of the test is recorded
  await page.goto("/web/ai-usage");
  await expect(page.getByRole("gridcell", { name: "Office model" }).first()).toBeVisible();
});
