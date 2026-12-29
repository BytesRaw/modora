// SPDX-License-Identifier: Apache-2.0
/** A choice in a form counts the first time. The keys here are real ones: a browser then sends
 * `input` and `change` one after the other, with a render of the form between them;
 * `selectOption` sends both at once, which hides what that render does to the list. */
import { expect, test } from "@playwright/test";

test("what is chosen in a list of a form stays, the first time", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  await page.goto("/web/custom-fields");
  await page.getByRole("button", { name: "New", exact: true }).click();
  const type = page.getByLabel("Type");
  await expect(type).toHaveValue("char");
  await type.focus();
  await page.keyboard.press("ArrowDown");
  await expect(type).toHaveValue("text");
  await page.getByRole("textbox", { name: "Label" }).focus();
  await expect(type).toHaveValue("text");
  // a required one that is empty: its empty choice goes once it is set
  await page.goto("/web/automation-rules");
  await page.getByRole("button", { name: "New", exact: true }).click();
  const model = page.getByLabel("Model");
  await expect(model).toHaveValue("");
  await model.focus();
  await page.keyboard.press("ArrowDown");
  await expect(model).not.toHaveValue("");
});
