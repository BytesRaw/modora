// SPDX-License-Identifier: Apache-2.0
/** PLAN P18.3: an action made in Settings runs on selected records and from a form, only on
 * the records it is for, and only for its groups. */
import { expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

const ACTION = "Mark as reviewed";
const PEOPLE = ["Reviewed Rita", "Reviewed Rob", "Reviewed Works"];

async function login(page: Page, user = "admin") {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(user);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function clean(page: Page) {
  for (const [model, domain] of [["sys.action", [["name", "=", ACTION]]], ["contact.contact", [["name", "in", PEOPLE]]]] as const) {
    const left: { id: number }[] = await rpc(page.request, model, "search_read", [domain, ["name"]]);
    if (left.length) await rpc(page.request, model, "unlink", [], left.map((record) => record.id));
  }
}

test("an action made in Settings runs on the records it is for", async ({ page, browser }) => {
  await login(page);
  await clean(page);
  try {
    await rpc(page.request, "contact.contact", "create", [PEOPLE.map((name) => ({ name, is_company: name.endsWith("Works") }))]);
    await page.locator(".md-app-tile", { hasText: "Settings" }).click();
    await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Actions on records" }).click();
    await page.getByRole("button", { name: "New" }).click();
    await page.getByRole("textbox", { name: "Name" }).fill(ACTION);
    await page.getByLabel("Model").selectOption({ label: "Contact" });
    await page.getByLabel("Question first").fill("Mark them?");
    const condition = page.getByRole("textbox", { name: "Only for records" });
    await condition.fill('[["is_company", "=", false]]');
    await condition.press("Tab");
    await page.getByRole("button", { name: "Add a line" }).click();
    const values = page.locator(".md-record-table tbody tr").first().getByRole("textbox", { name: "Values" });
    await values.fill('{"function": "Reviewed"}');
    await values.press("Tab");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("button", { name: "Save" })).toBeHidden();

    // on a selection: the company is left out
    await page.goto("/web/contacts?view=list");
    for (const name of PEOPLE) await page.getByRole("checkbox", { name: `Select ${name}` }).click();
    await page.getByRole("toolbar", { name: "Selection" }).getByRole("button", { name: "Actions" }).click();
    await page.getByRole("menuitem", { name: ACTION }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: ACTION }).click();
    await expect(page.getByText(`${ACTION}: 2 records, 1 left out`)).toBeVisible();

    // in forms: for a person, not for a company
    const found: { id: number; name: string; function: string }[] = await rpc(page.request, "contact.contact", "search_read", [[["name", "in", PEOPLE]], ["name", "function"]]);
    const by = Object.fromEntries(found.map((contact) => [contact.name, contact]));
    expect(by["Reviewed Rita"].function).toBe("Reviewed");
    expect(by["Reviewed Works"].function).toBeFalsy();
    await rpc(page.request, "contact.contact", "write", [{ function: false }], [by["Reviewed Rita"].id]);
    await page.goto(`/web/contacts/${by["Reviewed Rita"].id}`);
    await page.getByRole("button", { name: "More", exact: true }).click();
    await page.getByRole("menuitem", { name: ACTION }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: ACTION }).click();
    await expect(page.getByLabel("Job position")).toHaveValue("Reviewed");
    await page.goto(`/web/contacts/${by["Reviewed Works"].id}`);
    await page.getByRole("button", { name: "More", exact: true }).click();
    await expect(page.getByRole("menuitem", { name: "Duplicate" })).toBeVisible();
    await expect(page.getByRole("menuitem", { name: ACTION })).toHaveCount(0);

    // for administrators only: gone for the others
    const [made]: { id: number }[] = await rpc(page.request, "sys.action", "search_read", [[["name", "=", ACTION]], ["name"]]);
    const [group]: { res_id: number }[] = await rpc(page.request, "sys.external_id", "search_read", [[["module", "=", "base"], ["name", "=", "group_admin"]], ["res_id"]]);
    await rpc(page.request, "sys.action", "write", [{ group_ids: [["set", 0, [group.res_id]]] }], [made.id]);
    const other = await (await browser.newContext()).newPage();
    await login(other, "demo");
    await other.goto(`/web/contacts/${by["Reviewed Rita"].id}`);
    await other.getByRole("button", { name: "More", exact: true }).click();
    await expect(other.getByRole("menuitem", { name: "Copy link" })).toBeVisible();
    await expect(other.getByRole("menuitem", { name: ACTION })).toHaveCount(0);
    await other.context().close();
  } finally {
    await clean(page);
  }
});
