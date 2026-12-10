// SPDX-License-Identifier: Apache-2.0
/** PLAN P7.7: export the contacts list to a file and import contacts from a CSV file. */
import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";

async function openContactList(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await page.locator(".md-switcher").getByRole("button", { name: "List" }).click();
  await expect(page.locator("tr.md-record").first()).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await openContactList(page);
});

test("export contacts as CSV", async ({ page }) => {
  await page.getByRole("button", { name: "Export" }).click();
  const dialog = page.getByRole("dialog", { name: "Export Contacts" });
  await expect(dialog.getByRole("checkbox", { name: "Display name", exact: true })).toBeChecked();
  // a saved list of fields (P11.9) comes back the next time
  await dialog.getByRole("checkbox", { name: "Email", exact: true }).uncheck();
  await dialog.getByLabel("List name").fill("Names only");
  await dialog.getByRole("button", { name: "Save list" }).click();
  await dialog.getByRole("button", { name: "Close" }).click();
  await page.getByRole("button", { name: "Export" }).click();
  await expect(dialog.getByRole("checkbox", { name: "Email", exact: true })).toBeChecked();
  await dialog.getByLabel("Saved field lists").selectOption({ label: "Names only" });
  await expect(dialog.getByRole("checkbox", { name: "Email", exact: true })).not.toBeChecked();
  await expect(dialog.getByRole("checkbox", { name: "Display name", exact: true })).toBeChecked();
  await dialog.getByLabel("Format").selectOption("csv");
  const [download] = await Promise.all([page.waitForEvent("download"), dialog.getByRole("button", { name: "Export" }).click()]);
  expect(download.suggestedFilename()).toMatch(/\.csv$/);
  const content = readFileSync((await download.path()) as string, "utf-8");
  expect(content.split("\r\n")[0]).toContain("Display name");
  expect(content).toContain("Alice Martin");
  expect(content.split("\r\n")[0]).not.toContain("Email");
});

test("import contacts from a CSV file with a mapping preview", async ({ page }) => {
  const before = await page.locator("tr.md-record").count();
  await page.getByRole("button", { name: "Import" }).click();
  const dialog = page.getByRole("dialog", { name: "Import Contacts" });
  const csv = "Name,Email,Country,Unrelated\nImported One,one@import.example,France,x\nImported Two,,Atlantis,y\n";
  await dialog.getByLabel("File to import").setInputFiles({ name: "contacts.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  await expect(dialog.getByText("2 row(s) to import")).toBeVisible();
  await expect(dialog.getByLabel("Field for Name")).toHaveValue("name");
  await expect(dialog.getByLabel("Field for Unrelated")).toHaveValue("");
  // the unknown country is reported with its row, and nothing is imported
  await dialog.getByRole("button", { name: "Test" }).click();
  await expect(dialog.getByRole("alert")).toContainText("Row 3");
  // skip the country column: the test passes, then the import
  await dialog.getByLabel("Field for Country").selectOption("");
  await dialog.getByRole("button", { name: "Test" }).click();
  await expect(dialog.getByRole("status")).toContainText("2 record(s) would be created");
  await dialog.getByRole("button", { name: "Import", exact: true }).click();
  await expect(dialog.getByRole("status")).toContainText("2 record(s) created");
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(page.locator("tr.md-record")).toHaveCount(before + 2);
  await expect(page.locator("tr.md-record", { hasText: "Imported One" })).toBeVisible();
});
