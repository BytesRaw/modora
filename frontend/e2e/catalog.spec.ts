// SPDX-License-Identifier: Apache-2.0
/**
 * The catalogue (PLAN P27): products found by name and by barcode, a variant made when it is
 * wanted, and the price check, which prices while it is filled in and says why; also on a phone.
 */
import { expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

async function login(page: Page, who = "admin") {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(who);
  await page.getByLabel("Password").fill(who);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

const rows = (page: Page) => page.locator(".md-list tbody tr");
const form = (page: Page) => page.locator("form.md-form").last();

test("a product is found by a word and by the barcode of its box", async ({ page }) => {
  await login(page, "demo");
  await page.locator(".md-app-tile", { hasText: "Catalogue" }).click();
  await page.locator(".md-sidebar").getByRole("link", { name: "Products", exact: true }).click();
  await expect(rows(page).filter({ hasText: "Standing desk" })).toBeVisible();
  await expect(rows(page).filter({ hasText: "T-shirt (Black, M)" })).toHaveCount(0); // products, not variants

  const found = await rpc(page.request, "catalog.product", "find_by_code", ["4006381334006"]);
  expect(found).toMatchObject({ name: "[PAPER-A4] Printer paper, 500 sheets", quantity: 5, package: "Box of 5" });

  // who only reads products sees neither costs nor suppliers, and no empty tab for them
  await rows(page).filter({ hasText: "Standing desk" }).click();
  await expect(page.getByRole("tab", { name: "Description" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Suppliers" })).toHaveCount(0);
  await expect(form(page)).not.toContainText("Cost");
});

test("a variant is made when somebody chooses it", async ({ page }) => {
  await login(page);
  const [shirt] = await rpc(page.request, "catalog.product", "search_read", [[["code", "=", "SHIRT"]], ["id", "variant_count"]]);
  await page.goto(`/web/products/${shirt.id}`);
  await page.getByRole("button", { name: "Choose a variant" }).click();
  const dialog = page.getByRole("dialog", { name: "Choose a variant" });
  const options = dialog.getByRole("combobox", { name: "Options" });
  for (const option of ["Colour: Blue", "Size: XL"]) {
    await options.fill(option.split(": ")[1]);
    await page.getByRole("option", { name: option }).click();
  }
  await expect(dialog).toContainText("16.00"); // 14, and 2 more for an XL
  await dialog.getByRole("button", { name: "Open", exact: true }).click();
  await expect(form(page)).toContainText("Colour: Blue, Size: XL");

  const variant = ["name", "=", "T-shirt (Blue, XL)"];
  const [made] = await rpc(page.request, "catalog.product", "search_read", [[variant], ["id", "price", "parent_id"]]);
  expect(made.price).toBe(16);
  await rpc(page.request, "catalog.product", "unlink", [], [made.id]);
});

test("the price check prices while it is filled in, and says why", async ({ page }) => {
  await login(page, "demo");
  await page.goto("/web/price-check");
  await page.getByRole("combobox", { name: "Customer" }).fill("Bluefin Logistics");
  await page.getByRole("option", { name: /^Bluefin Logistics/ }).first().click();
  await expect(page.getByRole("combobox", { name: "Price list" })).toHaveValue("Partners");

  await page.getByRole("button", { name: "Add a line" }).click();
  const line = page.locator(".md-record-table tbody tr").first();
  await line.getByRole("combobox", { name: "Product" }).fill("PAPER-A4");
  await page.getByRole("option", { name: /Printer paper/ }).click();
  await expect(line).toContainText("Partners: Office / Supplies, 10% off");
  await line.getByRole("textbox", { name: "Quantity" }).fill("50");
  await page.keyboard.press("Tab");
  await expect(line).toContainText("Partners: Printer paper, 500 sheets, from 50");
  await expect(line.getByRole("textbox", { name: "Unit price" })).toHaveValue("4.20");
  await expect(line).toContainText("241.50");
  await expect(line).toContainText("VAT 15%"); // the tax of the product, and in the totals
  await expect(form(page)).toContainText("31.50");
  await expect(form(page)).toContainText("VAT 15%");
});

test("on a phone, products are cards and the price check fits", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page, "demo");
  const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  for (const path of ["products", "price-check", "catalogue"]) {
    await page.goto(`/web/${path}`);
    await expect(page.locator(".md-list, .md-form, .md-dash-numbers").first()).toBeVisible();
    expect(await fits(), path).toBe(true);
  }
  await page.goto("/web/products");
  await page.getByText("Office chair").first().click();
  await expect(form(page)).toContainText("CHAIR-01");
  expect(await fits()).toBe(true);
});
