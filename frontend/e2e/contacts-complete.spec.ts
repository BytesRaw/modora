// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.14: a company with its industry, tax id, addresses and bank account; its phone in
 * E.164; its personal data exported, then erased. */
import { expect, test } from "@playwright/test";

test("a contact's details are edited, exported and erased", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  await page.goto("/web/contacts/new");
  await page.getByLabel("Is a company").check();
  await page.getByLabel("Name", { exact: true }).fill("Quayside Analytics");
  await page.getByRole("combobox", { name: "Industry" }).fill("Software");
  await page.getByRole("option", { name: "Software and IT" }).click();
  await page.getByRole("combobox", { name: "Country" }).fill("Franc");
  await page.getByRole("option", { name: "France", exact: true }).click();
  await page.getByLabel("Tax ID").fill("fr 40 303 265 045");
  await page.getByLabel("Phone").fill("01 23 45 67 89");
  await page.getByLabel("Phone").press("Tab");

  // a delivery address and a bank account, edited in the form
  await page.getByRole("tab", { name: "Addresses" }).click();
  await page.getByRole("button", { name: "Add a line" }).click();
  const address = page.getByRole("dialog");
  await address.getByLabel("Street", { exact: true }).fill("4 Quai Rambaud");
  await address.getByLabel("City").fill("Lyon");
  await address.getByRole("button", { name: "Done", exact: true }).click();
  await page.getByRole("tab", { name: "Bank accounts" }).click();
  await page.getByRole("button", { name: "Add a line" }).click();
  const account = page.locator(".md-record-table tbody tr").first();
  await account.getByLabel("Account number").fill("FR76 3000 6000 0112 3456 7890 189");
  await account.getByLabel("Account number").press("Tab");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);
  const url = page.url();

  // stored normalised
  await expect(page.getByLabel("Phone")).toHaveValue("+33123456789");
  await expect(page.getByLabel("Tax ID")).toHaveValue("FR40303265045");
  await page.getByRole("tab", { name: "Bank accounts" }).click();
  await expect(page.locator(".md-record-table tbody tr").first().getByLabel("Account number")).toHaveValue(
    "FR7630006000011234567890189",
  );
  await page.getByRole("tab", { name: "Addresses" }).click();
  const addresses = page.locator("[data-field='address_ids']").getByRole("article");
  await expect(addresses).toContainText("4 Quai Rambaud");
  await expect(addresses).toContainText("Lyon");

  // a wrong IBAN is refused
  await page.getByRole("tab", { name: "Bank accounts" }).click();
  await page.getByRole("button", { name: "Add a line" }).click();
  const wrong = page.locator(".md-record-table tbody tr").last();
  await wrong.getByLabel("Account number").fill("FR76 3000 6000 0112 3456 7890 188");
  await wrong.getByLabel("Account number").press("Tab");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText(/check digits are wrong/)).toBeVisible();
  await page.getByRole("button", { name: "Discard" }).click();

  // the export opens a download of the contact's data
  const answered = page.context().waitForEvent("response", (r) => r.url().includes("/web/personal-data/"));
  await page.getByRole("button", { name: "Export personal data" }).click();
  const response = await answered;
  expect(response.status()).toBe(200);
  const exported = await page.request.get(response.url()); // the download's content, read again
  expect(exported.headers()["content-disposition"]).toContain("attachment");
  expect((await exported.json()).values.tax_id).toBe("FR40303265045");

  // erased: anonymous, without its addresses and accounts
  await page.getByRole("button", { name: "Erase personal data" }).click();
  const question = page.getByRole("alertdialog", { name: "Erase this contact's personal data everywhere?" });
  await expect(question).toContainText("This cannot be undone.");
  await question.getByRole("button", { name: "Erase personal data" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Erased contact");
  await expect(page.getByLabel("Phone")).toHaveValue("");
  await page.getByRole("tab", { name: "Addresses" }).click();
  await expect(addresses).toHaveCount(0);

  // removed (later tests count contacts)
  await page.goto(url);
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page).toHaveURL(/\/web\/contacts$/);
});
