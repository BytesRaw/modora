// SPDX-License-Identifier: Apache-2.0
/** Links in formatted text: asked for in a dialog of the client, changed and removed there, and
 * saved with the record. */
import { expect, test } from "@playwright/test";
import { rpc } from "./rpc";

test("a link is added, changed and removed in the notes of a deal", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  page.on("dialog", (dialog) => {
    throw new Error(`a popup of the browser: ${dialog.message()}`);
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-app-tile").first()).toBeVisible();
  const made = await rpc(page.request, "crm.deal", "create", [{ name: `Links ${Date.now().toString(36)}`, description: "<p>Read the plan today</p>" }]);
  const id: number = Array.isArray(made) ? made[0] : made;
  const saved = async () => (await rpc(page.request, "crm.deal", "read", [["description"]], [id]))[0].description as string;
  try {
    await page.goto(`/web/model-crm.deal/${id}`);
    await page.getByRole("tab", { name: "Notes" }).click();
    const notes = page.locator(".md-rte-area");
    const text = notes.locator("p").first();
    await expect(text).toHaveText("Read the plan today");
    // the selected words become the link
    await text.evaluate((p) => {
      (p.parentElement as HTMLElement).focus();
      const range = document.createRange();
      range.setStart(p.firstChild as Text, 9);
      range.setEnd(p.firstChild as Text, 13);
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
    });
    await page.getByRole("toolbar", { name: /^Format/ }).getByRole("button", { name: "Link" }).click();
    const dialog = page.getByRole("dialog", { name: "Add a link" });
    await expect(dialog.getByRole("textbox", { name: "Address" })).toBeFocused();
    await expect(dialog.getByRole("textbox", { name: "Text" })).toHaveValue("plan");
    await page.keyboard.type("example.com/plan");
    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/link.png` });
    await page.keyboard.press("Enter");
    await expect(dialog).toHaveCount(0);
    const link = notes.getByRole("link");
    await expect(link).toHaveText("plan");
    await expect(link).toHaveAttribute("href", "https://example.com/plan");
    await expect(text).toHaveText("Read the plan today");
    await expect(notes).toBeFocused();
    // taken back and made again, as any other change of the text
    await page.keyboard.press("Control+z");
    await expect(link).toHaveCount(0);
    await page.keyboard.press("Control+Shift+z");
    await expect(link).toHaveCount(1);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(saved).toContain('href="https://example.com/plan"');

    // the caret in the link: another address and text, on a phone too
    await page.setViewportSize({ width: 390, height: 844 });
    await link.evaluate((a) => {
      (a.closest(".md-rte-area") as HTMLElement).focus();
      window.getSelection()?.collapse(a.firstChild, 2);
    });
    await page.keyboard.press("Control+k");
    const edited = page.getByRole("dialog", { name: "Edit link" });
    await expect(edited.getByRole("textbox", { name: "Address" })).toHaveValue("https://example.com/plan");
    if (process.env.MODORA_SHOTS) await page.waitForTimeout(500).then(() => page.screenshot({ path: `${process.env.MODORA_SHOTS}/link-phone.png` }));
    await edited.getByRole("textbox", { name: "Address" }).fill("ann@example.com");
    await edited.getByRole("textbox", { name: "Text" }).fill("mail to Ann");
    await edited.getByRole("button", { name: "Change" }).click();
    await expect(link).toHaveAttribute("href", "mailto:ann@example.com");
    await expect(text).toHaveText("Read the mail to Ann today");
    await page.setViewportSize({ width: 1280, height: 720 });
    await link.evaluate((a) => window.getSelection()?.collapse(a.firstChild, 2));
    await page.keyboard.press("Control+k");
    await edited.getByRole("button", { name: "Remove link" }).click();
    await expect(link).toHaveCount(0);
    await expect(text).toHaveText("Read the mail to Ann today");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    // (the browser writes some spaces as &nbsp;, as it does while typing)
    await expect.poll(async () => (await saved()).replaceAll(/&nbsp;|\u00a0/g, " ")).toBe("<p>Read the mail to Ann today</p>");
  } finally {
    await rpc(page.request, "crm.deal", "unlink", [], [id]);
  }
});
