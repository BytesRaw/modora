// SPDX-License-Identifier: Apache-2.0
/**
 * The form on the component library (PLAN P16.7): related-record buttons (`ui.stat_button`),
 * one of them added to the contact form by the shop module through view inheritance; the
 * actions they open take the form's record as `active_id`, also after a reload; the save bar
 * and the notebook's tabs.
 */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

test("related-record buttons open the records of the form's record", async ({ page }) => {
  await login(page);
  const suffix = Date.now().toString(36);
  const company = await rpc(page.request, "contact.contact", "create", [{ name: `Stat Co ${suffix}`, is_company: true }]);
  const people = await rpc(page.request, "contact.contact", "create", [
    [
      { name: `Ann ${suffix}`, parent_id: company },
      { name: `Ben ${suffix}`, parent_id: company },
    ],
  ]);
  try {
    await page.goto(`/web/contacts/${company}`);
    const related = page.getByRole("group", { name: "Related records" });
    // the contact module's button, and those of the shop and of Sales, added through view inheritance
    await expect(related.getByRole("button", { name: /2\s*Contacts/ })).toBeVisible();
    await expect(related.getByRole("button", { name: /0\s*Orders/ })).toHaveCount(2);

    await related.getByRole("button", { name: /Contacts/ }).click();
    await expect(page).toHaveURL(new RegExp(`/web/contacts/${company}/company-contacts`));
    await expect(page.locator("tr.md-record")).toHaveCount(2);
    // the address keeps the record: the same list after a reload, with its breadcrumb
    await page.reload();
    await expect(page.locator("tr.md-record")).toHaveCount(2);
    await expect(page.locator(".md-breadcrumbs")).toContainText(`Stat Co ${suffix}`);
    // a new contact from there belongs to the company (the action's context)
    await page.getByRole("button", { name: "New", exact: true }).click();
    await expect(page.getByRole("combobox", { name: "Company" })).toHaveValue(`Stat Co ${suffix}`);

    // the save bar floats while there are changes
    await page.getByRole("textbox", { name: "Name" }).fill(`Cy ${suffix}`);
    const bar = page.getByRole("region", { name: "Unsaved changes" });
    await expect(bar).toContainText("New record");
    await bar.getByRole("button", { name: "Save" }).click();
    await expect(bar).toBeHidden();
    await expect(page.locator(".md-form-title")).toHaveText(`Stat Co ${suffix}, Cy ${suffix}`);
    await page.getByRole("textbox", { name: "Job position" }).fill("Buyer");
    await page.getByRole("textbox", { name: "Job position" }).press("Tab");
    await expect(bar).toContainText("Unsaved changes");
    await bar.getByRole("button", { name: "Discard" }).click();
    await expect(bar).toBeHidden();
    await expect(page.getByRole("textbox", { name: "Job position" })).toHaveValue("");

    // the notebook's tabs move with the arrow keys
    await page.goto(`/web/contacts/${company}`);
    const contactsTab = page.getByRole("tab", { name: "Contacts" });
    await contactsTab.click();
    await contactsTab.press("ArrowRight");
    await expect(page.getByRole("tab", { name: "Addresses" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("tab", { name: "Addresses" })).toBeFocused();
  } finally {
    const ids = await rpc(page.request, "contact.contact", "search", [[["name", "like", suffix]]]);
    await rpc(page.request, "contact.contact", "unlink", [], ids);
  }
  expect(people).toHaveLength(2);
});
