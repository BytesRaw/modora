// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.13: a contact entered twice is found as a duplicate and merged into one. */
import { expect, test } from "@playwright/test";

test("duplicate contacts are found and merged", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  // the same person, entered twice
  const ids: string[] = [];
  for (const [name, email, city] of [
    ["Merle Duplicate", "merle@dup.example", ""],
    ["Merle D.", "MERLE@dup.example", "Lisbon"],
  ]) {
    await page.goto("/web/contacts/new");
    await page.getByLabel("Name", { exact: true }).fill(name);
    await page.getByLabel("Email").fill(email);
    if (city) await page.getByLabel("City").fill(city);
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);
    ids.push(page.url().split("/").pop()!);
  }

  // the assistant finds the other one by its email and keeps the oldest
  await page.goto(`/web/contacts/${ids[0]}`);
  await page.getByRole("button", { name: "Merge duplicates" }).click();
  await expect(page.locator(".md-breadcrumbs")).toContainText("Merge contacts");
  const form = page.getByRole("form", { name: "Merge contacts" });
  await expect(form).toContainText("Merle D.: same email");
  await page.getByRole("button", { name: "Merge", exact: true }).click();
  const question = page.getByRole("alertdialog", { name: "Merge?" });
  await expect(question).toContainText("The other contacts are deleted once merged.");
  await question.getByRole("button", { name: "Merge" }).click();

  // back on the kept contact, with the city of the merged one
  await expect(page).toHaveURL(new RegExp(`/web/contacts/${ids[0]}$`));
  await expect(page.getByLabel("City")).toHaveValue("Lisbon");
  await page.goto("/web/contacts");
  await expect(page.locator(".md-card", { hasText: "Merle" })).toHaveCount(1);

  // removed again (later tests count contacts)
  await page.goto(`/web/contacts/${ids[0]}`);
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page).toHaveURL(/\/web\/contacts$/);
});
