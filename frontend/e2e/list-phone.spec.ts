// SPDX-License-Identifier: Apache-2.0
/** Lists on phones: each record is a card as wide as the list, also above a row of totals and in
 * groups. */
import { expect, type Locator, type Page, test } from "@playwright/test";

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
});

/** The card fills the list, its name can be read, and nothing scrolls sideways. */
async function fills(page: Page, card: Locator) {
  await expect(card).toBeVisible();
  const title = card.locator('td[data-part="title"]');
  const [list, box] = [await page.locator(".md-list").first().boundingBox(), await card.boundingBox()];
  expect(box!.width).toBeGreaterThan(list!.width - 4);
  expect(await title.evaluate((cell) => cell.scrollWidth - cell.clientWidth)).toBeLessThanOrEqual(1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
}

test("the cards of a list with totals show their fields, and the totals say of what", async ({ page }) => {
  await page.goto("/web/deals?view=list");
  await fills(page, page.locator("tr.md-record").first());
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/list-phone-${test.info().title.length}.png` });
  // numbers say what they are: a phone has no column titles
  const value = page.locator("tr.md-record").first().locator('td[data-column="value"]');
  await expect(value).toHaveAttribute("data-label", "Value");
  expect(await value.evaluate((cell) => getComputedStyle(cell, "::before").content)).toBe('"Value"');
  const total = page.locator(".md-list tfoot .md-total").first();
  await expect(total).toBeVisible();
  await expect(total).toHaveAttribute("data-label", "Value");
  expect((await total.boundingBox())!.width).toBeGreaterThan(250);

  if (process.env.SHOTS) {
    await total.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${process.env.SHOTS}/list-phone-totals.png` });
  }

  // a card opens its record
  await page.locator("tr.md-record").first().tap();
  await expect(page.locator(".md-form-line")).toBeVisible();
});

test("the cards in a group and the words of an empty list have the same width", async ({ page }) => {
  await page.goto("/web/deals?view=list");
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await page.getByRole("checkbox", { name: "Stage", exact: true }).click();
  await page.keyboard.press("Escape");
  await page.locator(".md-group-header").first().click();
  await fills(page, page.locator("tr.md-record").first());
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/list-phone-${test.info().title.length}.png` });

  await page.goto("/web/contacts?view=list");
  await page.getByLabel("Search", { exact: true }).last().fill("nobody has this name");
  await page.keyboard.press("Enter");
  const empty = page.locator(".md-list .md-empty");
  await expect(empty).toBeVisible();
  expect((await empty.boundingBox())!.width).toBeGreaterThan(300);
});
