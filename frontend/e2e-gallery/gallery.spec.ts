// SPDX-License-Identifier: Apache-2.0
/** Every component in the gallery, in light and dark, against its picture (PLAN P16.2), and
 * the gallery at phone width without sideways scrolling. */
import { expect, type Page, test } from "@playwright/test";

const SECTIONS = ["material", "buttons", "choices", "inputs", "status", "dates", "relations", "files", "layers", "feedback",
  "fields-text", "fields-numbers", "fields-choices", "fields-dates", "fields-files"];

async function open(page: Page, theme: string, width = 1280) {
  await page.setViewportSize({ width, height: 900 });
  await page.emulateMedia({ colorScheme: theme === "dark" ? "dark" : "light", reducedMotion: "reduce" });
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto(`gallery.html?theme=${theme}`);
  await page.evaluate(() => document.fonts.ready);
  await expect(page.locator("[data-gallery]").first()).toBeVisible();
}

for (const theme of ["light", "dark"]) {
  test.describe(theme, () => {
    for (const section of SECTIONS) {
      test(section, async ({ page }) => {
        await open(page, theme);
        const box = page.locator(`[data-gallery="${section}"]`);
        await box.scrollIntoViewIfNeeded();
        await expect(box).toHaveScreenshot(`${section}-${theme}.png`);
      });
    }

    test("menu, dialog and confirm", async ({ page }) => {
      await open(page, theme);
      await page.locator('[data-gallery="layers"]').getByRole("button", { name: "Print" }).click();
      const menu = page.getByRole("menu", { name: "Print" });
      await expect(menu).toBeVisible();
      await expect(menu).toHaveScreenshot(`menu-${theme}.png`);
      await page.keyboard.press("Escape");
      await page.getByRole("button", { name: "Open dialog" }).click();
      const dialog = page.getByRole("dialog", { name: "Discard changes?" });
      await expect(dialog).toBeVisible();
      await expect(dialog).toHaveScreenshot(`dialog-${theme}.png`);
      await page.keyboard.press("Escape");
      await page.getByRole("button", { name: "Delete 3" }).click();
      const confirm = page.getByRole("alertdialog", { name: "Delete 3 orders?" });
      await expect(confirm.getByRole("button", { name: "Cancel" })).toBeFocused();
      await expect(confirm).toHaveScreenshot(`confirm-${theme}.png`);
    });

    test("combobox list", async ({ page }) => {
      await open(page, theme);
      const input = page.getByRole("combobox", { name: "Salesperson" });
      await input.click();
      await input.fill("a");
      const list = page.getByRole("listbox", { name: "Salesperson" });
      await expect(list.getByRole("option")).toHaveCount(3);
      await expect(list).toHaveScreenshot(`combobox-${theme}.png`);
    });
  });
}

for (const width of [360, 720]) {
  test(`no sideways scrolling at ${width} px`, async ({ page }) => {
    await open(page, "light", width);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBe(0);
  });
}
