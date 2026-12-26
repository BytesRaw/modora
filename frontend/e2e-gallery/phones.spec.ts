// SPDX-License-Identifier: Apache-2.0
/** The main screens on a phone as designed (PLAN P21.1): their pictures at 360 and 412 pixels,
 * nothing cut or wider than the screen, targets large enough for a thumb, and enough contrast in
 * both themes. */
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const SCREENS = ["home", "you", "menus", "list", "filters", "choosing", "board", "move", "record", "more", "editing", "calendar", "agenda", "pivot", "dashboard", "chat"];

for (const screen of SCREENS) {
  test(`phone: ${screen}`, async ({ page }) => {
    page.on("pageerror", (error) => {
      throw error;
    });
    for (const [width, height] of [[360, 740], [412, 860]]) {
      await page.setViewportSize({ width, height });
      await page.goto(`phones.html?theme=light#${screen}`);
      await page.evaluate(() => document.fonts.ready);
      await expect(page.locator(`[data-screen="${screen}"]`)).toBeVisible();
      const wrong = await page.evaluate(() => {
        const found: string[] = [];
        const say = (e: Element) => e.getAttribute("aria-label") || e.textContent || e.className;
        if (document.documentElement.scrollWidth > window.innerWidth) found.push("wider than the screen");
        for (const e of document.querySelectorAll("button")) {
          const box = e.getBoundingClientRect();
          if (box.width < 44 || box.height < 44) found.push(`small: ${say(e)} ${Math.round(box.width)} × ${Math.round(box.height)}`);
          if (box.right > window.innerWidth && !e.closest(".ph-columns")) found.push(`outside: ${say(e)}`);
        }
        for (const e of document.querySelectorAll("h1, h2, .ph-row > span:not([class]), .ph-bottom button")) {
          if (e.scrollWidth > e.clientWidth) found.push(`cut: ${say(e)}`);
        }
        return found;
      });
      expect(wrong).toEqual([]);
      await expect(page).toHaveScreenshot(`phone-${screen}-${width}.png`);
    }
    for (const theme of ["light", "dark"]) {
      await page.goto(`phones.html?theme=${theme}&again#${screen}`);
      await expect(page.locator(`[data-screen="${screen}"]`)).toBeVisible();
      const { violations } = await new AxeBuilder({ page }).withRules(["color-contrast", "button-name"]).analyze();
      expect(violations.flatMap((v) => v.nodes.map((n) => `${theme}: ${v.id}: ${n.target.join(" ")}`))).toEqual([]);
    }
  });
}
