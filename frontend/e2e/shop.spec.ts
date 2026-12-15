// SPDX-License-Identifier: Apache-2.0
/**
 * PLAN P8.3 (M3) in the browser: create a shop order, confirm it, print it, and see the
 * confirmation email go out through a job worker (`modora run --job-workers 1`; the test
 * server writes emails to files).
 */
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

test("order → confirm → PDF → email", async ({ page }) => {
  await page.locator(".md-app-tile", { hasText: "Shop" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Orders");
  await expect(page.locator("tr.md-record")).toHaveCount(3); // the demo orders

  // a new order with two lines
  await page.getByRole("button", { name: "New", exact: true }).click();
  const customer = page.getByRole("combobox", { name: "Customer" });
  await customer.fill("Alice");
  await page.getByRole("option", { name: "Bluefin Logistics, Alice Martin" }).click();
  for (const [product, quantity, price] of [["Pen", "3", "2.5"], ["Notebook", "2", "4"]]) {
    await page.getByRole("button", { name: "Add a line" }).click();
    const row = page.locator(".md-record-table tbody tr").last();
    await row.getByLabel("Product").fill(product);
    await row.getByLabel("Quantity").fill(quantity);
    await row.getByLabel("Unit price").fill(price);
    await row.getByLabel("Unit price").press("Tab");
  }
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText(/^SO\d{5}$/);
  const name = (await page.locator(".md-form-title").textContent()) ?? "";
  await expect(page.locator("#f-amount_total")).toContainText("15.50");

  // confirm: the status moves on and the confirmation email appears in the chatter
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByRole("button", { name: "Mark done" })).toBeVisible();
  // the status is tracked: its change is logged in the chatter (P11.1)
  await expect(page.locator(".md-message-changes li[data-field='state']")).toContainText("Draft → Confirmed (Status)");
  const email = page.locator(".md-message-email");
  await expect(email).toContainText(`Order ${name} confirmed`);
  await expect(email).toContainText(`Order-${name}.pdf`);

  // the job worker sends it; the chatter follows through the bus
  await expect(email.locator(".md-email-sent")).toHaveText("Sent", { timeout: 20_000 });

  // print: the Print menu opens the PDF
  await page.getByRole("button", { name: "Print" }).click();
  // a new tab asks for the PDF (headless browsers download it instead of showing it)
  const asked = page.context().waitForEvent("request", (request) => request.url().includes("/report/pdf/"));
  await page.getByRole("menuitem", { name: "Order" }).click();
  const href = new URL((await asked).url()).pathname + new URL((await asked).url()).search;
  expect(href).toMatch(/^\/report\/pdf\/shop\.report_order\/\d+/);
  const pdf = await page.request.get(href);
  expect(pdf.status()).toBe(200);
  expect(pdf.headers()["content-type"]).toBe("application/pdf");
  expect((await pdf.body()).subarray(0, 4).toString()).toBe("%PDF");

  // a note in the chatter stays internal
  await page.getByRole("button", { name: "Log note" }).click();
  await page.getByRole("textbox", { name: "Note" }).fill("Pack with care");
  await page.getByRole("button", { name: "Log", exact: true }).click();
  await expect(page.locator(".md-message-note")).toContainText("Pack with care");

  // an activity for later, then done: it is logged in the chatter
  await page.getByRole("button", { name: "Activity" }).click();
  await page.getByRole("toolbar", { name: "Activity kind" }).getByRole("button", { name: "Call" }).click();
  await page.getByLabel("Activity summary").fill("Call the customer");
  await page.getByRole("button", { name: "Schedule" }).click();
  const activity = page.locator(".md-activity", { hasText: "Call the customer" });
  await expect(activity).toBeVisible();
  await expect(activity.locator(".md-activity-kind")).toHaveText("Call"); // its kind (P11.2)
  await activity.getByRole("button", { name: "Done" }).click();
  await expect(activity).toBeHidden();
  await expect(page.locator(".md-message-notification").first()).toContainText("Done: Call the customer");
});
